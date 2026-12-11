#!/usr/bin/env python3
"""職責：純標準庫啟動器，負責初始化、自更新、微內核自癒與CLI委派。
信任：參數、組態、HTTP與Zip視為不可信，全程零信任驗證。
不變量：寫入前依序取四把跨進程鎖，防連結、UNC、SSRF與非人類誤寫。
"""

from __future__ import annotations

import ast
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import errno
from http.client import HTTPConnection, HTTPException, HTTPMessage, HTTPSConnection
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time
from typing import IO, Callable, Final, Iterator, Mapping, NoReturn, Optional, Sequence

if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt
else:
    import fcntl
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlparse
import urllib.request
import uuid
import zipfile
import zlib

DEFAULT_PROVIDER_URL = "https://raw.githubusercontent.com/ysnaive/ys-codebase/releases"
DEFAULT_SELF_UPDATE_URL = "https://raw.githubusercontent.com/ysnaive/ys-codebase/releases/yscb.py"
DEFAULT_YSCB_ROOT_REL = ".yscb"
HOST_CONFIG_FILENAME = "yscb.config.json"
HOST_LOCAL_CONFIG_FILENAME = "yscb.config.local.json"
_MAX_JSON_BYTES = 8 * 1024 * 1024
_MAX_ZIP_BYTES = 128 * 1024 * 1024
_MAX_ZIP_SINGLE_BYTES = 32 * 1024 * 1024
_MAX_CONFIG_TEMPLATE_BYTES = 64 * 1024 * 1024
_MAX_ZIP_TOTAL_BYTES = _MAX_ZIP_BYTES * 2
_ZIP_RATIO_CHECK_MIN_BYTES = 1024 * 1024
_MAX_ZIP_COMPRESSION_RATIO = 200
_MAX_ZIP_ENTRIES = 4096
_MAX_HTTP_REDIRECTS = 5
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
_DISALLOWED_REPARSE_TAGS = frozenset({_IO_REPARSE_TAG_SYMLINK, _IO_REPARSE_TAG_MOUNT_POINT})
_BOOT_FALSY_ENV_TOKENS = frozenset({"", "0", "false", "no", "off"})
_BOOT_CI_ENV_KEYS = frozenset(
    {
        "CI",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "TF_BUILD",
        "BUILDKITE",
        "CIRCLECI",
        "TRAVIS",
        "JENKINS_URL",
        "BITBUCKET_BUILD_NUMBER",
    }
)
_BOOT_AGENT_ENV_KEYS = frozenset(
    {
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_TRAJECTORY_ID",
        "ANTIGRAVITY_SESSION",
        "AGY_AGENT",
        "AGY_SESSION",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_SSE_PORT",
        "CODEX_SANDBOX",
        "CODEX_THREAD_ID",
        "CODEX_CI",
        "AIDER_SESSION",
        "CURSOR_AGENT",
        "WINDSURF_AGENT",
        "GEMINI_CLI",
        "OPENCODE",
    }
)
_POSIX_SYS_ROOT_LINKS = frozenset({"tmp", "var", "etc", "run"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_WIN_ILLEGAL_ZIP_CHARS = frozenset('<>:"|?*\x00')
_NON_FSYNCABLE_ERRNOS = frozenset(
    {
        errno.EINVAL,
        errno.EROFS,
        errno.EBADF,
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        errno.EOPNOTSUPP,
    }
)
_TRUTHY_OFFLINE_VALUES = frozenset({"1", "true", "yes", "on"})


def _is_boot_offline_env() -> bool:
    """入無->掃YSCB_OFFLINE真值->回bool"""
    for k, v in os.environ.items():
        if isinstance(k, str) and isinstance(v, str) and k.upper() == "YSCB_OFFLINE":
            if v.strip().lower() in _TRUTHY_OFFLINE_VALUES:
                return True
    return False
_WIN_RESERVED_STEMS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        "clock$",
        "conin$",
        "conout$",
        *(f"com{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
        *(f"lpt{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
    }
)
_GLOBAL_LAUNCHER_FLAGS = frozenset({"-h", "--help", "--json", "--cold", "--profile", "--profile-mem"})
_NOFOLLOW_READ_FLAGS = os.O_RDONLY | (
    os.O_BINARY if os.name == "nt" else (os.O_NOFOLLOW | os.O_NONBLOCK)
)
_NOFOLLOW_EXCL_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (
    os.O_BINARY if os.name == "nt" else os.O_NOFOLLOW
)


class _BootstrapPayloadFormatError(ValueError):
    """索引或側車格式異常；標記壞UTF-8或JSON供回退。"""


class _BootstrapNonFallbackError(RuntimeError):
    """不可回退異常基底；雜湊不符或撤回禁降級鏡像。"""


class _BootstrapSecurityError(_BootstrapNonFallbackError):
    """啟動安全違規；連結越界或SSRF映射退出碼4。"""


class _BootstrapConfigTypeError(ValueError):
    """組態型別異常；標記非字串非空損毀欄位。"""



def _reconfigure_utf8_standard_streams() -> None:
    """入無->重設標準流UTF-8替換->回None"""
    for std_st in (sys.stdout, sys.stderr):
        if isinstance(std_st, io.TextIOWrapper):
            try:
                std_st.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _sanitize_boot_utf8(text: str) -> str:
    """入字串->替換孤立代理碼位為U+FFFD保合法UTF-8->回str"""
    if not _has_boot_lone_surrogate(text):
        return text
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)


def _has_boot_lone_surrogate(text: str) -> bool:
    """入字串->驗是否含POSIX孤立代理碼位->回bool"""
    try:
        text.encode("utf-8")
        return False
    except UnicodeEncodeError:
        return True


def _is_boot_broken_pipe(exc: OSError) -> bool:
    """入OSError->判定是否為BrokenPipe/EPIPE或Win32管道關閉EINVAL->回bool"""
    if isinstance(exc, BrokenPipeError):
        return True
    return exc.errno == errno.EPIPE or (os.name == "nt" and exc.errno == errno.EINVAL)


def _silence_boot_closed_pipe(stream: object) -> None:
    """入串流->若底層fd為OS管道則dup2至devnull並沖空緩衝防終止階段二次報錯->回None"""
    if not isinstance(stream, io.IOBase):
        return
    try:
        fd = stream.fileno()
        if type(fd) is not int or fd < 0 or os.isatty(fd):
            return
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            return
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, fd)
        finally:
            os.close(devnull_fd)
        stream.flush()
    except (AttributeError, io.UnsupportedOperation, OSError, ValueError):
        return


def _write_err(msg: str) -> None:
    """入msg->寫stderr並攔截斷管導向devnull排空->回None"""
    try:
        sys.stderr.write(msg if msg.endswith("\n") else f"{msg}\n")
        sys.stderr.flush()
    except OSError as exc:
        if _is_boot_broken_pipe(exc):
            _silence_boot_closed_pipe(sys.stderr)
            return
        raise


def _write_out(msg: str) -> None:
    """入msg->寫stdout並攔截斷管導向devnull排空->回None"""
    try:
        sys.stdout.write(msg if msg.endswith("\n") else f"{msg}\n")
        sys.stdout.flush()
    except OSError as exc:
        if _is_boot_broken_pipe(exc):
            _silence_boot_closed_pipe(sys.stdout)
            return
        raise


@dataclass(slots=True)
class _BootCliNode:
    """啟動命令樹節點；存子命令別名與選項型別。"""
    children: dict[str, _BootCliNode] = field(default_factory=dict)
    alias_to_child: dict[str, str] = field(default_factory=dict)
    opt_types: dict[str, str] = field(default_factory=dict)
    is_cfg_set: bool = False


_BUILTIN_BOOT_COMMANDS: Final[tuple[tuple[tuple[str, ...], tuple[str, ...], dict[str, str], bool], ...]] = (
    (("init",), (), {"--provider": "str", "--yscb-root": "str", "--fix": "bool", "--offline": "bool", "--no-offline": "bool", "--ignore-sha256": "bool"}, False),
    (("self-update",), (), {"--url": "str", "--sha256": "str", "--offline": "bool", "--no-offline": "bool", "--ignore-sha256": "bool"}, False),
    (("install",), (), {"--provider": "str", "--force": "bool", "-f": "bool", "--offline": "bool", "--ignore-sha256": "bool"}, False),
    (("update",), (), {"--provider": "str", "--offline": "bool", "--ignore-sha256": "bool"}, False),
    (("restore",), (), {"--provider": "str", "--force": "bool", "-f": "bool", "--offline": "bool", "--ignore-sha256": "bool"}, False),
    (("remove",), ("rm",), {"--clean": "bool", "--force": "bool", "-f": "bool"}, False),
    (("purge",), (), {"--force": "bool", "-f": "bool"}, False),
    (("config", "set"), (), {"--local": "bool", "--no-local": "bool"}, True),
    (("config", "unset"), (), {"--local": "bool", "--no-local": "bool"}, False),
    (("contributes", "check"), (), {"--strict": "bool", "--no-strict": "bool"}, False),
    (("contributes", "inspect"), (), {"--provenance": "bool", "--no-provenance": "bool"}, False),
    (("fs", "spaces"), (), {"--owner": "str"}, False),
    (("fs", "ls"), (), {"--pattern": "str"}, False),
    (("fs", "diff"), (), {"--consumer": "str"}, False),
    (("fs", "scan"), (), {"--force": "bool", "-f": "bool"}, False),
    (("fs", "clean"), (), {"--consumer": "str"}, False),
    (("fs", "ack-cursor"), (), {"--space": "str", "--consumer": "str", "--from-gen": "int", "--to-gen": "int", "--config-hash": "str", "--merkle-root": "str"}, False),
    (("env", "check"), (), {"--deep": "bool", "--no-deep": "bool"}, False),
    (("env", "repair"), (), {"--offline": "bool", "--no-offline": "bool"}, False),
    (("env", "gc"), (), {"--all": "bool", "--no-all": "bool"}, False),
    (("daemon", "start"), (), {"--console": "bool", "--detach": "bool", "-d": "bool", "--supervisor": "bool"}, False),
    (("daemon", "stop"), (), {"--force": "bool", "-f": "bool"}, False),
    (("list",), (), {"--remote": "bool", "--no-remote": "bool"}, False),
)


def _seed_builtin_boot_cli_tree() -> _BootCliNode:
    """入無->建內建啟動命令樹->回_BootCliNode"""
    root = _BootCliNode()
    for cmd_path, aliases, opts, is_cfg_set in _BUILTIN_BOOT_COMMANDS:
        cur = root
        for seg_idx, seg in enumerate(cmd_path):
            child = cur.children.get(seg)
            if child is None:
                child = _BootCliNode()
                cur.children[seg] = child
            if seg_idx == len(cmd_path) - 1:
                child.opt_types.update(opts)
                child.is_cfg_set = is_cfg_set
                for al in aliases:
                    if al not in cur.children and al not in cur.alias_to_child:
                        cur.alias_to_child[al] = seg
            cur = child
    return root


def _is_boot_trailing_global_tail(tokens: Sequence[str], start_idx: int) -> bool:
    """入權杖與索引->驗尾端純全域旗標->回bool"""
    if start_idx >= len(tokens) or "--" in tokens[start_idx:]:
        return False
    if tokens[start_idx] == "--json" and "--json" in tokens[start_idx + 1 :]:
        return False
    pos = start_idx
    while pos < len(tokens):
        tok = tokens[pos]
        low = tok.lower()
        if (
            tok in ("-h", "--help", "--json", "--cold", "--offline", "--no-offline", "--profile", "--profile-mem")
            or low.startswith(("--approve=", "--host-dir=", "--offline="))
        ):
            pos += 1
            continue
        if low in ("--approve", "--host-dir") and pos + 1 < len(tokens):
            pos += 2
            continue
        return False
    return True


def _lookup_boot_value_option_type(tok: str, node: _BootCliNode) -> Optional[str]:
    """入tok,node->查帶值非布林選項->回str或None"""
    if not tok.startswith("-") or tok == "--" or "=" in tok:
        return None
    low = tok.lower()
    if low == "--approve":
        return "approve"
    tp = node.opt_types.get(tok)
    if tp is not None and tp != "bool":
        return tp
    return None


def _iter_non_value_bootstrap_tokens(
    args: Sequence[str],
    boot_root: Optional[_BootCliNode] = None,
) -> list[str]:
    """入參數與樹->跳過選項與組態值->回list"""
    root = boot_root if boot_root is not None else _seed_builtin_boot_cli_tree()
    raw = list(args)
    dd_idx = raw.index("--") if "--" in raw else len(raw)
    pre_dd = raw[:dd_idx]
    out: list[str] = []
    cur = root
    in_cmd_prefix = True
    cfg_pos_count = 0
    idx = 0
    while idx < len(pre_dd):
        tok = pre_dd[idx]
        low = tok.lower()
        if (
            cur.is_cfg_set
            and cfg_pos_count == 2
            and not (tok in ("-h", "--help", "--json") and _is_boot_trailing_global_tail(raw, idx))
            and tok not in ("--cold", "--profile", "--profile-mem", "--local", "--no-local")
            and not low.startswith(("--approve", "--host-dir"))
        ):
            cfg_pos_count += 1
            idx += 1
            continue
        if low == "--host-dir":
            if idx + 1 < len(pre_dd) and not pre_dd[idx + 1].strip().startswith("-"):
                idx += 2
            else:
                idx += 1
            continue
        if low.startswith("--host-dir="):
            idx += 1
            continue
        opt_tp = _lookup_boot_value_option_type(tok, cur)
        if opt_tp is not None:
            if opt_tp == "approve":
                out.append(tok)
                if idx + 1 < len(pre_dd) and not pre_dd[idx + 1].strip().startswith("-"):
                    idx += 2
                else:
                    idx += 1
                continue
            if idx + 1 < len(pre_dd):
                nxt_tok = pre_dd[idx + 1]
                nxt_low = nxt_tok.lower()
                tail_global = _is_boot_trailing_global_tail(raw, idx + 1)
                is_reserved_non_val = (
                    nxt_tok in ("--help", "--cold", "--profile", "--profile-mem")
                    or (nxt_tok in ("-h", "--json") and tail_global)
                    or nxt_low == "--approve"
                    or nxt_low.startswith("--approve=")
                    or ((nxt_low == "--host-dir" or nxt_low.startswith("--host-dir=")) and tail_global)
                    or nxt_tok in cur.opt_types
                    or (nxt_tok.startswith("--no-") and f"--{nxt_tok[5:]}" in cur.opt_types and cur.opt_types[f"--{nxt_tok[5:]}"] == "bool")
                )
                if not is_reserved_non_val and (opt_tp in ("str", "list[str]") or not nxt_tok.startswith("-")):
                    idx += 2
                    continue
            idx += 1
            continue
        if in_cmd_prefix:
            if tok.startswith("-"):
                if tok not in ("-h", "--help", "--json", "--cold", "--profile", "--profile-mem", "--offline", "--no-offline") and not low.startswith(("--approve=", "--offline=")):
                    in_cmd_prefix = False
                out.append(tok)
                idx += 1
                continue
            canon_seg = tok if tok in cur.children else cur.alias_to_child.get(tok, tok)
            if canon_seg in cur.children:
                cur = cur.children[canon_seg]
                out.append(tok)
                idx += 1
                continue
            in_cmd_prefix = False
        if not tok.startswith("-") and cur.is_cfg_set:
            cfg_pos_count += 1
        out.append(tok)
        idx += 1
    return out


def _has_cli_json_flag(
    args: Sequence[str],
    boot_root: Optional[_BootCliNode] = None,
) -> bool:
    """入參數與樹->查非值權杖含--json->回bool"""
    return "--json" in _iter_non_value_bootstrap_tokens(args, boot_root)


def _reject_nonfinite_json_constant(token: str) -> NoReturn:
    """入token->禁NaN與Infinity->必拋ValueError"""
    raise ValueError(f"Non-standard JSON constant {token!r} is forbidden.")


def _loads_strict_json(text: str) -> object:
    """入text->禁非有限常數解JSON->回物件或拋錯"""
    return json.loads(text, parse_constant=_reject_nonfinite_json_constant)


def _sanitize_boot_json_value(val: object) -> object:
    """入任意JSON相容值->遞迴清洗字串孤立代理碼位->回乾淨物件"""
    if isinstance(val, str):
        return _sanitize_boot_utf8(val)
    if isinstance(val, dict):
        return {(_sanitize_boot_utf8(k) if isinstance(k, str) else k): _sanitize_boot_json_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_sanitize_boot_json_value(item) for item in val]
    if isinstance(val, tuple):
        return [_sanitize_boot_json_value(item) for item in val]
    return val


def _dumps_strict_json(obj: object, *, indent: Optional[int] = None) -> str:
    """入obj,indent->清洗孤立代理並禁NaN轉JSON->回str或拋錯"""
    return json.dumps(_sanitize_boot_json_value(obj), indent=indent, ensure_ascii=False, allow_nan=False)


def _emit_bootstrap_result(
    *,
    json_mode: bool,
    ok: bool,
    human_msg: str,
    value: object = None,
    error_code: str = "business_failure",
    remediation: Optional[str] = None,
    exit_code: int = 0,
) -> int:
    """入模式與結果->印JSON封套或訊息->回int"""
    clean_msg = _sanitize_boot_utf8(human_msg)
    clean_rem = _sanitize_boot_utf8(remediation) if isinstance(remediation, str) else None
    if json_mode:
        if ok:
            doc: dict[str, object] = {
                "ok": True,
                "value": value,
                "error": None,
                "event_diagnostics": [],
                "teardown_diagnostics": [],
                "coalesced": False,
                "executed_hot": False,
            }
        else:
            doc = {
                "ok": False,
                "value": None,
                "error": {
                    "code": error_code,
                    "message": clean_msg,
                    "remediation": clean_rem,
                    "source_task": None,
                },
                "event_diagnostics": [],
                "teardown_diagnostics": [],
                "coalesced": False,
                "executed_hot": False,
            }
        _write_out(_dumps_strict_json(doc))
        return exit_code
    if ok:
        _write_out(clean_msg)
    else:
        _write_err(clean_msg)
    return exit_code


def _emit_bootstrap_help(help_txt: str, command_path: list[str], *, json_mode: bool) -> int:
    """入說明與旗標->印說明封套或文字->回0"""
    if json_mode:
        return _emit_bootstrap_result(
            json_mode=True,
            ok=True,
            human_msg="",
            value={"help": help_txt, "command_path": command_path},
            exit_code=0,
        )
    _write_out(help_txt)
    return 0


def _utc_now_iso() -> str:
    """入無->取UTC時間->回ISO8601字串"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_BOOT_INT64_MAX = (1 << 63) - 1
_BOOT_MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_BOOT_RESERVED_NON_MODULE_IDS = frozenset({"locks", "wheels", "daemon", "project", "logs"})
_BOOT_SEMVER4_RE = re.compile(
    r"^(?:v|V)?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:\.(?P<rev>0|[1-9]\d*|build))?"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


def _compare_boot_prerelease(left: str, right: str) -> int:
    """入左右碼->逐段比數值與字典序->回int"""
    l_parts = left.split(".")
    r_parts = right.split(".")
    for l_seg, r_seg in zip(l_parts, r_parts):
        if l_seg == r_seg:
            continue
        l_num = l_seg.isdigit()
        r_num = r_seg.isdigit()
        if l_num and r_num:
            return 1 if int(l_seg) > int(r_seg) else -1
        if l_num and not r_num:
            return -1
        if not l_num and r_num:
            return 1
        return 1 if l_seg > r_seg else -1
    if len(l_parts) == len(r_parts):
        return 0
    return 1 if len(l_parts) > len(r_parts) else -1


@dataclass(frozen=True, slots=True, order=True)
class _BootVersionTriple:
    """凍結可排序主次修補三元組；供同系列比對。"""
    major: int
    minor: int
    patch: int


@dataclass(frozen=True, slots=True)
class _BootIndexEntryInfo:
    """凍結索引條目；存狀態、撤回、雜湊與檔名。"""
    status: str
    yanked: bool
    sha256: Optional[str]
    filenames: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _BootSemVer4:
    """啟動器四段版本；凍結實作預發行build修訂序。"""
    major: int
    minor: int
    patch: int
    revision: int
    is_build: bool
    prerelease: str

    @property
    def triple(self) -> _BootVersionTriple:
        """入self->取主次修補號->回_BootVersionTriple"""
        return _BootVersionTriple(self.major, self.minor, self.patch)

    def compare_precedence(self, other: _BootSemVer4) -> int:
        """入other->依三元組預發行修訂比序->回int"""
        if self.triple != other.triple:
            return 1 if self.triple > other.triple else -1
        if not self.prerelease and other.prerelease:
            return 1
        if self.prerelease and not other.prerelease:
            return -1
        if self.prerelease and other.prerelease:
            pre_cmp = _compare_boot_prerelease(self.prerelease, other.prerelease)
            if pre_cmp != 0:
                return pre_cmp
        if not self.is_build and other.is_build:
            return 1
        if self.is_build and not other.is_build:
            return -1
        if self.revision != other.revision:
            return 1 if self.revision > other.revision else -1
        return 0

    def __lt__(self, other: _BootSemVer4) -> bool:
        """入other->比較版本小於->回bool"""
        return self.compare_precedence(other) < 0

    def __le__(self, other: _BootSemVer4) -> bool:
        """入other->比較版本小於等於->回bool"""
        return self.compare_precedence(other) <= 0

    def canonical_str(self) -> str:
        """入self->依規則格式化->回標準版本str"""
        if self.is_build:
            return f"{self.major}.{self.minor}.{self.patch}.build"
        if self.prerelease:
            rev_part = f".{self.revision}" if self.revision != 0 else ""
            return f"{self.major}.{self.minor}.{self.patch}{rev_part}-{self.prerelease}"
        return f"{self.major}.{self.minor}.{self.patch}.{self.revision}"


def _parse_semver4(ver_str: str) -> _BootSemVer4:
    """入字串->驗四段正則int64禁前導零->回版本或拋錯"""
    clean = ver_str.strip()
    m = _BOOT_SEMVER4_RE.fullmatch(clean)
    if m is None:
        raise ValueError(f"Invalid SemVer4 version string: {ver_str!r}")
    major = int(m.group("major"))
    minor = int(m.group("minor"))
    patch = int(m.group("patch"))
    raw_rev = m.group("rev")
    prerelease = m.group("pre") or ""
    is_build = raw_rev == "build"
    revision = 0 if (raw_rev is None or is_build) else int(raw_rev)
    if is_build and prerelease:
        raise ValueError(f"SemVer4 build version cannot have prerelease: {ver_str!r}")
    if any(v > _BOOT_INT64_MAX for v in (major, minor, patch, revision)):
        raise ValueError(f"SemVer4 component exceeds int64: {ver_str!r}")
    if prerelease and any(
        seg.isdigit() and len(seg) > 1 and seg.startswith("0") for seg in prerelease.split(".")
    ):
        raise ValueError(f"Leading zero forbidden in SemVer4 prerelease: {ver_str!r}")
    return _BootSemVer4(major, minor, patch, revision, is_build, prerelease)


def _is_reparse_or_symlink(path: Path) -> bool:
    """入path->lstat檢連結或重解析點->回bool"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        return bool(st.st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT) and (
            st.st_reparse_tag in _DISALLOWED_REPARSE_TAGS
        )
    return False


def _safe_stream_isatty(stream: Optional[IO[str]]) -> bool:
    """入stream->安全查isatty->回bool"""
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _is_boot_env_truthy(val: Optional[str]) -> bool:
    """入val->比對假值集判真->回bool"""
    return val is not None and val.strip().lower() not in _BOOT_FALSY_ENV_TOKENS


def _detect_bootstrap_nonhuman_reason(extra_agent_prefixes: tuple[str, ...] = ()) -> Optional[str]:
    """入前綴->依5層優先序判環境->回str或None"""
    env_items = tuple(os.environ.items())
    upper_pfxs = tuple(p.strip().upper() for p in extra_agent_prefixes if isinstance(p, str) and p.strip())
    is_agent_env = False
    is_ci_env = False
    for k, v in env_items:
        if not (isinstance(k, str) and isinstance(v, str) and _is_boot_env_truthy(v)):
            continue
        uk = k.upper()
        if uk in _BOOT_AGENT_ENV_KEYS or any(uk.startswith(pfx) for pfx in upper_pfxs):
            is_agent_env = True
        if uk in _BOOT_CI_ENV_KEYS:
            is_ci_env = True

    alias_map = {
        "agent": "agent",
        "ai_agent": "agent",
        "ci": "ci",
        "ci_pipeline": "ci_pipeline",
        "non_tty": "non_tty",
        "noninteractive": "non_tty",
        "human": "human",
        "human_tty": "human",
    }
    rank_map = {"agent": 5, "ci": 4, "ci_pipeline": 4, "__unknown__": 3, "non_tty": 2, "human": 1}
    explicit_tok = ""
    if "YSCB_CALLER_MODE" in os.environ and os.environ["YSCB_CALLER_MODE"].strip():
        norm_exact = os.environ["YSCB_CALLER_MODE"].strip().lower().replace("-", "_")
        explicit_tok = alias_map.get(norm_exact, "__unknown__")
    else:
        best_rank = 0
        for k, v in env_items:
            if isinstance(k, str) and isinstance(v, str) and k.upper() == "YSCB_CALLER_MODE" and v.strip():
                cand = alias_map.get(v.strip().lower().replace("-", "_"), "__unknown__")
                rk = rank_map.get(cand, 0)
                if rk > best_rank:
                    best_rank = rk
                    explicit_tok = cand
    if explicit_tok == "agent":
        return "agent"
    if explicit_tok in ("ci", "ci_pipeline") and not is_agent_env:
        return "ci_pipeline"
    if explicit_tok == "non_tty":
        return "non_tty"
    if explicit_tok == "__unknown__":
        if is_agent_env:
            return "agent"
        if is_ci_env:
            return "ci_pipeline"
        return "non_tty"
    if is_agent_env:
        return "agent"
    if is_ci_env:
        return "ci_pipeline"
    for k, v in env_items:
        if isinstance(k, str) and isinstance(v, str) and k.upper() == "TERM" and v.strip().lower() == "dumb":
            return "non_tty"
    if not (_safe_stream_isatty(sys.stdin) and _safe_stream_isatty(sys.stdout)):
        return "non_tty"
    return None


def _extract_boot_layer_agent_prefixes(doc: Optional[Mapping[str, object]]) -> tuple[bool, Optional[tuple[str, ...]]]:
    """入doc->取agent_env_prefixes陣列->回(bool,元組)"""
    if not isinstance(doc, Mapping):
        return (True, None)
    has_invalid = False
    cand: object = None
    has_key = False
    if "security" in doc:
        sec_obj = doc["security"]
        if isinstance(sec_obj, Mapping):
            if "agent_env_prefixes" in sec_obj:
                cand = sec_obj["agent_env_prefixes"]
                has_key = True
        else:
            has_invalid = True
    if "security.agent_env_prefixes" in doc:
        cand = doc["security.agent_env_prefixes"]
        has_key = True
    if not has_key:
        return (has_invalid, None)
    if not isinstance(cand, list) or any(type(item) is not str for item in cand):
        return (True, None)
    return (has_invalid, tuple(item.strip() for item in cand if type(item) is str and item.strip()))


def _read_boot_security_state(
    host_dir: Optional[Path] = None,
    yscb_root_override: Optional[str] = None,
) -> tuple[bool, tuple[str, ...]]:
    """入目錄->讀雙層組態Agent前綴->回(bool,元組)"""
    try:
        base_dir = host_dir if host_dir is not None else Path.cwd()
        _assert_safe_local_path(base_dir, allow_missing_leaf=False)
    except (OSError, ValueError, RuntimeError):
        return (True, ())

    corrupt = False
    eff_rel: Optional[str] = (
        yscb_root_override.strip()
        if isinstance(yscb_root_override, str) and yscb_root_override.strip()
        else None
    )
    for host_fn in (HOST_LOCAL_CONFIG_FILENAME, HOST_CONFIG_FILENAME):
        p_host = base_dir / host_fn
        try:
            _assert_safe_local_path(p_host, allow_missing_leaf=True)
            if not os.path.lexists(p_host):
                continue
            h_doc = _read_json_file(p_host)
        except (OSError, UnicodeDecodeError, ValueError, RuntimeError):
            corrupt = True
            continue
        if not isinstance(h_doc, dict):
            corrupt = True
            continue
        if eff_rel is None and "yscb_root" in h_doc:
            if type(h_doc["yscb_root"]) is str and str(h_doc["yscb_root"]).strip():
                eff_rel = str(h_doc["yscb_root"]).strip()
            elif h_doc["yscb_root"] is not None:
                corrupt = True

    target_rel = eff_rel or DEFAULT_YSCB_ROOT_REL
    try:
        eff_root = _resolve_yscb_root_path(base_dir, target_rel)
    except (OSError, ValueError, RuntimeError):
        return (True, ())

    proj_pfxs: Optional[tuple[str, ...]] = None
    loc_pfxs: Optional[tuple[str, ...]] = None
    for is_local, rel_parts in (
        (False, ("config", "core", "config.project.json")),
        (True, (".config.local", "core", "config.local.json")),
    ):
        p_cfg = eff_root.joinpath(*rel_parts)
        try:
            _assert_safe_local_path(p_cfg, allow_missing_leaf=True)
            if not os.path.lexists(p_cfg):
                continue
            doc = _read_json_file(p_cfg)
        except (OSError, UnicodeDecodeError, ValueError, RuntimeError):
            corrupt = True
            continue
        bad_layer, extracted = _extract_boot_layer_agent_prefixes(doc if isinstance(doc, Mapping) else None)
        if bad_layer:
            corrupt = True
        if extracted is not None:
            if is_local:
                loc_pfxs = extracted
            else:
                proj_pfxs = extracted
    resolved_pfxs = loc_pfxs if loc_pfxs is not None else (proj_pfxs if proj_pfxs is not None else ())
    return (corrupt, resolved_pfxs)


def _check_bootstrap_mutation_gate(
    cmd_label: str,
    *,
    allow_mutation: bool,
    json_mode: bool,
    host_dir: Optional[Path] = None,
    yscb_root_override: Optional[str] = None,
) -> Optional[int]:
    """入命令與旗標->非人類或損毀時阻斷寫入->回4或None"""
    if allow_mutation:
        return None
    corrupt_cfg, boot_pfxs = _read_boot_security_state(
        host_dir,
        yscb_root_override=yscb_root_override,
    )
    nonhuman = _detect_bootstrap_nonhuman_reason(boot_pfxs)
    if nonhuman is None and corrupt_cfg:
        nonhuman = "corrupt_security_config"
    if nonhuman is None:
        return None
    return _emit_bootstrap_result(
        json_mode=json_mode,
        ok=False,
        human_msg=(
            f"Refusing '{cmd_label}' in non-interactive or automated caller mode ({nonhuman}) "
            "without explicit '--allow-bootstrap-mutation'."
        ),
        error_code="security_gated",
        remediation=(
            f"Run '{cmd_label}' interactively from a human TTY, or re-run with "
            "'--allow-bootstrap-mutation' after explicit human approval."
        ),
        exit_code=4,
    )


def _is_allowed_posix_root_symlink(cur: Path) -> bool:
    """入cur->驗POSIX根下root系統連結->回bool"""
    if os.name == "nt" or cur.parent != Path("/") or cur.name not in _POSIX_SYS_ROOT_LINKS:
        return False
    try:
        lst = os.lstat(cur)
        rst = os.stat(cur)
    except OSError:
        return False
    return lst.st_uid == 0 and stat.S_ISDIR(rst.st_mode)


def _split_raw_tail_segments(raw_tail: str) -> list[str]:
    """入路徑尾->正規化斜線切段->回list"""
    norm = raw_tail.replace("\\", "/") if os.name == "nt" else raw_tail
    return [seg for seg in norm.split("/") if seg]


def _assert_safe_local_path(path: Path, *, allow_missing_leaf: bool = False) -> None:
    """入path->禁NUL、UNC與連結穿越->回None或拋錯"""
    raw_str = str(path)
    if "\x00" in raw_str:
        raise _BootstrapSecurityError(f"Refusing NUL character in bootstrapper path: {path!r}")
    if raw_str.startswith(("\\\\", "//")) or path.drive.startswith("\\\\"):
        raise _BootstrapSecurityError(f"Refusing remote UNC path in bootstrapper: {path}")
    if (path.drive or path.anchor) and not path.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative path in bootstrapper: {path}")

    if path.is_absolute():
        anchor_str = path.anchor
        if not anchor_str:
            raise ValueError(f"Empty path: {path}")
        cur = Path(anchor_str)
        raw_segs = _split_raw_tail_segments(raw_str[len(anchor_str) :])
    else:
        cwd = Path.cwd()
        _assert_safe_local_path(cwd, allow_missing_leaf=False)
        cur = cwd
        raw_segs = _split_raw_tail_segments(raw_str)

    for idx, seg in enumerate(raw_segs):
        if ":" in seg or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in seg):
            raise _BootstrapSecurityError(f"Refusing unsafe segment {seg!r} in bootstrapper path: {path}")
        is_leaf = idx == len(raw_segs) - 1
        if seg == ".":
            if _is_reparse_or_symlink(cur) and not _is_allowed_posix_root_symlink(cur):
                raise _BootstrapSecurityError(f"Refusing symlink or reparse point in path: {cur}")
            if os.path.lexists(cur) and not cur.is_dir():
                raise _BootstrapSecurityError(f"Refusing dot traversal across non-directory in path: {cur}")
            continue
        if seg == "..":
            if not os.path.lexists(cur):
                raise _BootstrapSecurityError(f"Refusing parent traversal across non-existent directory '{cur}' in path: {path}")
            if _is_reparse_or_symlink(cur):
                if _is_allowed_posix_root_symlink(cur):
                    cur = cur.resolve()
                else:
                    raise _BootstrapSecurityError(f"Refusing parent traversal across symlink or reparse point: {cur}")
            if not cur.is_dir():
                raise _BootstrapSecurityError(f"Refusing parent traversal across non-directory: {cur}")
            parent = cur.parent
            if _is_reparse_or_symlink(parent) and not _is_allowed_posix_root_symlink(parent):
                raise _BootstrapSecurityError(f"Refusing symlink or reparse parent directory in path: {parent}")
            cur = parent
            continue

        if os.path.lexists(cur) and not cur.is_dir():
            raise _BootstrapSecurityError(f"Refusing child traversal across non-directory in path: {cur}")
        nxt = cur / seg
        if not os.path.lexists(nxt):
            cur = nxt
            if allow_missing_leaf or not is_leaf:
                continue
            break
        if _is_reparse_or_symlink(nxt):
            if _is_allowed_posix_root_symlink(nxt):
                cur = nxt
                continue
            raise _BootstrapSecurityError(f"Refusing symlink or reparse point in path: {nxt}")
        if not is_leaf and not nxt.is_dir():
            raise _BootstrapSecurityError(f"Refusing child traversal across non-directory in path: {nxt}")
        cur = nxt


def _read_nofollow_regular_bytes(path: Path, max_bytes: int) -> bytes:
    """入path,上限->禁連結驗inode限額讀->回bytes或拋錯"""
    _assert_safe_local_path(path, allow_missing_leaf=False)
    if _is_reparse_or_symlink(path):
        raise _BootstrapSecurityError(f"Refusing symlink or reparse point file: {path}")
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise RuntimeError(f"Unable to stat file '{path}': {exc}") from exc
    if not stat.S_ISREG(lst.st_mode):
        raise _BootstrapSecurityError(f"Refusing non-regular file: {path}")
    if lst.st_size > max_bytes:
        raise RuntimeError(f"Payload exceeded {max_bytes} bytes: {path}")

    fd = os.open(str(path), _NOFOLLOW_READ_FLAGS)
    try:
        os.set_inheritable(fd, False)
        if os.name == "nt":
            _assert_safe_local_path(path, allow_missing_leaf=False)
            if _is_reparse_or_symlink(path):
                raise _BootstrapSecurityError(f"Refusing symlink or reparse point file: {path}")
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise _BootstrapSecurityError(f"Refusing non-regular file descriptor: {path}")
        if fst.st_size > max_bytes:
            raise RuntimeError(f"Payload exceeded {max_bytes} bytes: {path}")
        if (lst.st_ino and fst.st_ino and lst.st_ino != fst.st_ino) or (
            lst.st_dev and fst.st_dev and lst.st_dev != fst.st_dev
        ):
            raise _BootstrapSecurityError(f"File identity changed during open: {path}")
        if os.name != "nt":
            os.set_blocking(fd, True)
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise RuntimeError(f"Payload exceeded {max_bytes} bytes: {path}")
            chunks.append(buf)
        if os.name == "nt":
            _assert_safe_local_path(path, allow_missing_leaf=False)
            if _is_reparse_or_symlink(path):
                raise _BootstrapSecurityError(f"Refusing symlink or reparse point file after read: {path}")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _open_verified_boot_lock_fd(lock_file: Path, open_flags: int) -> int:
    """入鎖檔Path與旗標->驗無連結常規檔開啟不可繼承fd->回int或拋錯"""
    _assert_safe_local_path(lock_file, allow_missing_leaf=True)
    if _is_reparse_or_symlink(lock_file):
        raise _BootstrapSecurityError(f"Refusing symlinked lock file: {lock_file}")
    try:
        lst = os.lstat(lock_file)
    except FileNotFoundError:
        lst = None
    except OSError as exc:
        raise RuntimeError(f"Failed to inspect lock file '{lock_file}': {exc}") from exc
    if lst is not None and (stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode)):
        raise _BootstrapSecurityError(f"Refusing non-regular lock file: {lock_file}")
    try:
        fd = os.open(str(lock_file), open_flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP or _is_reparse_or_symlink(lock_file):
            raise _BootstrapSecurityError(f"Refusing symlinked lock file: {lock_file}") from exc
        raise
    try:
        os.set_inheritable(fd, False)
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or (os.name == "nt" and _is_reparse_or_symlink(lock_file)):
            raise _BootstrapSecurityError(f"Refusing non-regular or symlinked lock file: {lock_file}")
        return fd
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _try_acquire_boot_lock_once(lock_file: Path, fd: int, open_flags: int) -> tuple[bool, bool]:
    """入鎖檔Path與fd->Win32經.xchg閘門加鎖或POSIX加鎖驗inode->回(是否成功,是否需重開)"""
    if os.name == "nt":
        xchg_file = Path(f"{lock_file}.xchg")
        xchg_fd = _open_verified_boot_lock_fd(xchg_file, open_flags)
        xchg_locked = False
        try:
            os.lseek(xchg_fd, 0, os.SEEK_SET)
            msvcrt.locking(xchg_fd, msvcrt.LK_NBLCK, 1)
            xchg_locked = True
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return (True, False)
        except OSError:
            return (False, False)
        finally:
            if xchg_locked:
                try:
                    os.lseek(xchg_fd, 0, os.SEEK_SET)
                    msvcrt.locking(xchg_fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            try:
                os.close(xchg_fd)
            except OSError:
                pass
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return (False, False)
    try:
        f_st = os.fstat(fd)
        p_st = os.lstat(lock_file)
        if stat.S_ISREG(p_st.st_mode) and (f_st.st_dev, f_st.st_ino) == (p_st.st_dev, p_st.st_ino):
            return (True, False)
    except OSError:
        pass
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    return (False, True)


@contextmanager
def _bootstrap_exclusive_locks(roots: Sequence[Path], timeout_sec: float = 30.0) -> Iterator[None]:
    """入多個根路徑與逾時->依normcase字典序去重排序逐一取得排他鎖防ABBA死鎖->回管理器"""
    ordered_unique: list[tuple[str, Path]] = []
    seen_keys: set[str] = set()
    for r in roots:
        rk = os.path.normcase(str(r))
        if rk not in seen_keys:
            seen_keys.add(rk)
            ordered_unique.append((rk, r))
    ordered_unique.sort(key=lambda item: item[0])
    with ExitStack() as stack:
        for _rk, root_p in ordered_unique:
            stack.enter_context(_bootstrap_exclusive_lock(root_p, timeout_sec=timeout_sec))
        yield


@contextmanager
def _bootstrap_exclusive_lock(yscb_root: Path, timeout_sec: float = 30.0) -> Iterator[None]:
    """入根與逾時->依序取四鎖(含Win32 .xchg與POSIX inode核對)逆序釋放->回管理器或拋錯"""
    _assert_safe_local_path(yscb_root, allow_missing_leaf=True)
    lock_dir = yscb_root / ".cache" / "locks"
    _assert_safe_local_path(lock_dir, allow_missing_leaf=True)
    lock_dir.mkdir(parents=True, exist_ok=True)
    _assert_safe_local_path(lock_dir, allow_missing_leaf=False)
    lock_names = ("bootstrap.lock", "installer.lock", "tx_orchestrator.lock", "package_engine.lock")
    open_flags = os.O_RDWR | os.O_CREAT | (os.O_BINARY if os.name == "nt" else os.O_NOFOLLOW)
    deadline = time.monotonic() + max(0.5, timeout_sec)
    acquired_fds: list[tuple[int, bool]] = []
    try:
        for lock_name in lock_names:
            lock_file = lock_dir / lock_name
            fd = _open_verified_boot_lock_fd(lock_file, open_flags)
            acquired_fds.append((fd, False))
            while True:
                locked_ok, need_reopen = _try_acquire_boot_lock_once(lock_file, fd, open_flags)
                if locked_ok:
                    acquired_fds[-1] = (fd, True)
                    break
                if need_reopen:
                    acquired_fds.pop()
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"Timed out acquiring lock '{lock_file}'.")
                    fd = _open_verified_boot_lock_fd(lock_file, open_flags)
                    acquired_fds.append((fd, False))
                    continue
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Timed out acquiring lock '{lock_file}'.")
                time.sleep(0.02)
        yield
    finally:
        for fd, is_locked in reversed(acquired_fds):
            try:
                if is_locked:
                    if os.name == "nt":
                        try:
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        except OSError:
                            pass
                    else:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_UN)
                        except OSError:
                            pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _replace_with_nt_retry(src: Path, dst: Path) -> None:
    """入src,dst->退避重試替換補寫權->回None或拋錯"""
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if dst.exists() and not _is_reparse_or_symlink(dst) and dst.is_file():
                try:
                    os.chmod(dst, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            if attempt >= 5:
                raise
            time.sleep(0.015 * (2**attempt))


def _grant_owner_writable_nonsymlink(target: Path) -> None:
    """入target->非連結補讀寫權->回None"""
    if _is_reparse_or_symlink(target):
        return
    try:
        st = os.lstat(target)
    except OSError:
        return
    mode = stat.S_IMODE(st.st_mode)
    desired = (mode | stat.S_IRWXU) if stat.S_ISDIR(st.st_mode) else (mode | stat.S_IRUSR | stat.S_IWUSR)
    try:
        os.chmod(target, desired)
    except OSError:
        pass


def _rmtree_safe(target: Path, *, ignore_errors: bool = False) -> None:
    """入target->禁穿透刪連結或刪樹->回None或拋錯"""
    if not target.exists() and not _is_reparse_or_symlink(target):
        return
    if _is_reparse_or_symlink(target):
        try:
            target.unlink()
        except OSError:
            try:
                os.rmdir(target)
            except OSError:
                if not ignore_errors:
                    raise
        return

    _grant_owner_writable_nonsymlink(target)

    def _on_rm_error(func: Callable[[str], object], fpath: str, _exc_info: object) -> None:
        fp = Path(fpath)
        if not _is_reparse_or_symlink(fp):
            _grant_owner_writable_nonsymlink(fp.parent)
            _grant_owner_writable_nonsymlink(fp)
            try:
                func(fpath)
                return
            except OSError:
                pass
        if not ignore_errors:
            raise PermissionError(f"Unable to remove locked or protected path: {fpath}")

    shutil.rmtree(target, onerror=_on_rm_error)


def _atomic_write_bytes(
    dest: Path,
    data: bytes,
    *,
    preserve_mode: bool = True,
    explicit_mode: Optional[int] = None,
) -> None:
    """入dest,data與選配權限->禁連結寫暫存fsync替換->回None或拋錯"""
    _assert_safe_local_path(dest, allow_missing_leaf=True)
    if _is_reparse_or_symlink(dest):
        raise _BootstrapSecurityError(f"Refusing atomic write onto symlink or reparse target: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    orig_mode: Optional[int] = None
    if explicit_mode is None and preserve_mode and os.name != "nt":
        try:
            st_dest = os.lstat(dest)
            if stat.S_ISREG(st_dest.st_mode):
                orig_mode = stat.S_IMODE(st_dest.st_mode)
        except OSError:
            orig_mode = None

    tmp = dest.parent / f".{dest.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    try:
        fd = os.open(str(tmp), _NOFOLLOW_EXCL_WRITE_FLAGS, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError as fsync_exc:
                if fsync_exc.errno not in _NON_FSYNCABLE_ERRNOS:
                    raise
        if os.name != "nt":
            target_mode = explicit_mode if explicit_mode is not None else (orig_mode if orig_mode is not None else 0o644)
            try:
                os.chmod(tmp, target_mode)
            except OSError:
                pass
        _replace_with_nt_retry(tmp, dest)
    finally:
        if os.path.lexists(tmp):
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_json(
    dest: Path,
    payload: Mapping[str, object],
    *,
    explicit_mode: Optional[int] = None,
) -> None:
    """入dest,payload與選配權限->序列化原子寫入->回None或拋錯"""
    encoded = (_dumps_strict_json(payload, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(dest, encoded, explicit_mode=explicit_mode)


def _read_json_file(path: Path) -> Optional[dict[str, object]]:
    """入path->禁連結限額讀JSON物件->回dict或None或拋錯"""
    _assert_safe_local_path(path, allow_missing_leaf=True)
    if not os.path.lexists(path):
        return None
    if _is_reparse_or_symlink(path):
        raise _BootstrapSecurityError(f"Refusing symlink or reparse configuration file: {path}")
    raw = _read_nofollow_regular_bytes(path, _MAX_JSON_BYTES)
    parsed = _loads_strict_json(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return parsed


def _classify_ip_tier(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """入IP->解映射隧道分四級網路->回str"""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return _classify_ip_tier(ip_obj.ipv4_mapped)
        if ip_obj in ipaddress.IPv6Network("64:ff9b:1::/48"):
            return "forbidden"
        if ip_obj in ipaddress.IPv6Network("64:ff9b::/96"):
            nat_v4 = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)
            nat_tier = _classify_ip_tier(nat_v4)
            return "forbidden" if nat_tier in ("forbidden", "loopback") else nat_tier
        if ip_obj.sixtofour is not None:
            return _classify_ip_tier(ip_obj.sixtofour)
        if ip_obj.teredo is not None:
            srv_tier = _classify_ip_tier(ip_obj.teredo[0])
            cli_tier = _classify_ip_tier(ip_obj.teredo[1])
            if "forbidden" in (srv_tier, cli_tier) or {srv_tier, cli_tier} == {"loopback", "private_lan"}:
                return "forbidden"
            if "loopback" in (srv_tier, cli_tier):
                return "loopback"
            if "private_lan" in (srv_tier, cli_tier):
                return "private_lan"
            return "public"
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj == ipaddress.IPv4Address("100.100.100.200"):
            return "forbidden"
        if ip_obj in ipaddress.IPv4Network("100.64.0.0/10"):
            return "private_lan"
    if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
        return "forbidden"
    if ip_obj.is_loopback:
        return "loopback"
    if ip_obj.is_reserved:
        return "forbidden"
    if ip_obj.is_global:
        return "public"
    return "private_lan"


def _allowed_dest_tiers_for_origin(origin_tier: str) -> frozenset[str]:
    """入來源等級->算單向允許目標集->回frozenset"""
    if origin_tier == "loopback":
        return frozenset({"loopback", "public"})
    if origin_tier == "private_lan":
        return frozenset({"private_lan", "public"})
    if origin_tier == "public":
        return frozenset({"public"})
    return frozenset()


def _is_loopback_http_host(raw_host: str) -> bool:
    """入主機->驗localhost或純迴路IP->回bool"""
    clean = raw_host.strip().lower().strip("[]")
    if not clean:
        return False
    if clean == "localhost" or clean.endswith(".localhost"):
        return True
    try:
        ip_obj = ipaddress.ip_address(clean.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return False
    return ip_obj.is_loopback


def _classify_host_origin_tier(hostname: str) -> str:
    """入hostname->解析全IP驗等級純淨->回str"""
    clean = hostname.strip().lower().strip("[]")
    if not clean:
        return "forbidden"
    if clean in _LOOPBACK_HOSTS or clean.endswith(".localhost"):
        return "loopback"
    try:
        ip_lit = ipaddress.ip_address(clean.split("%", 1)[0])
        if isinstance(ip_lit, ipaddress.IPv6Address) and ip_lit.ipv4_mapped is not None:
            mapped_tier = _classify_ip_tier(ip_lit.ipv4_mapped)
            return "forbidden" if mapped_tier == "loopback" else mapped_tier
        return _classify_ip_tier(ip_lit)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(clean, None, type=socket.SOCK_STREAM)
    except OSError:
        return "public"
    if not infos:
        return "public"
    tiers: set[str] = set()
    for info in infos:
        addr_raw = info[4][0]
        if not isinstance(addr_raw, str):
            return "forbidden"
        try:
            tiers.add(_classify_ip_tier(ipaddress.ip_address(addr_raw.split("%", 1)[0])))
        except ValueError:
            return "forbidden"
    if "forbidden" in tiers or "loopback" in tiers or len(tiers) > 1:
        return "forbidden"
    if "private_lan" in tiers:
        return "private_lan"
    return "public"


def _resolve_and_verify_endpoints(
    host: str,
    port: int,
    allowed_tiers: frozenset[str],
) -> list[tuple[int, int, int, tuple[object, ...], str]]:
    """入主機埠與允許集->解析DNS驗IP合規->回list或拋錯"""
    clean = host.strip().lower().strip("[]")
    if not clean:
        raise RuntimeError("Empty target host in HTTP(S) connection.")
    infos = socket.getaddrinfo(clean, port, 0, socket.SOCK_STREAM)
    if not infos:
        raise RuntimeError(f"Unable to resolve host '{host}'.")
    verified: list[tuple[int, int, int, tuple[object, ...], str]] = []
    for af, socktype, proto, _canon, sa in infos:
        addr_raw = sa[0]
        if not isinstance(addr_raw, str):
            raise RuntimeError(f"Unsupported socket address for host '{host}'.")
        try:
            ip_obj = ipaddress.ip_address(addr_raw.split("%", 1)[0])
        except ValueError as exc:
            raise RuntimeError(f"Invalid resolved IP '{addr_raw}' for host '{host}'.") from exc
        tier = _classify_ip_tier(ip_obj)
        if tier not in allowed_tiers:
            raise _BootstrapSecurityError(
                f"Refusing connection to '{host}' ({addr_raw}, tier={tier}); allowed tiers={sorted(allowed_tiers)}."
            )
        verified.append((af, socktype, proto, sa, tier))
    return verified


def _open_verified_tcp_socket(
    host: str,
    port: int,
    timeout: Optional[float],
    source_address: Optional[tuple[str, int]],
    allowed_tiers: frozenset[str],
) -> tuple[socket.socket, str]:
    """入主機埠與允許集->連已驗IP端點->回(socket,str)或拋錯"""
    endpoints = _resolve_and_verify_endpoints(host, port, allowed_tiers)
    last_err: Optional[OSError] = None
    for af, socktype, proto, sa, conn_tier in endpoints:
        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(af, socktype, proto)
            if timeout is not None:
                sock.settimeout(timeout)
            if source_address is not None:
                sock.bind(source_address)
            sock.connect(sa)
            return (sock, conn_tier)
        except OSError as exc:
            last_err = exc
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    if last_err is not None:
        raise last_err
    raise OSError(f"Failed to connect to '{host}:{port}'.")


class _HttpTierBudget:
    """重導向等級預算器；保存允許集並單調收緊。"""
    __slots__ = ("_allowed_tiers",)

    def __init__(self, initial_tiers: frozenset[str]) -> None:
        """入初始集->設允許網路等級->回None"""
        self._allowed_tiers = initial_tiers

    @property
    def allowed_tiers(self) -> frozenset[str]:
        """入self->讀允許等級集->回frozenset"""
        return self._allowed_tiers

    def narrow(self, next_tiers: frozenset[str]) -> None:
        """入下一跳集->交集收緊允許等級->回None"""
        self._allowed_tiers = self._allowed_tiers & next_tiers


class _PinnedHttpConnection(HTTPConnection):
    """防重綁定HTTP連線；禁隧道僅連已驗迴路。"""
    def __init__(
        self,
        host: str,
        port: Optional[int] = None,
        timeout: Optional[float] = None,
        source_address: Optional[tuple[str, int]] = None,
        blocksize: int = 8192,
        *,
        tier_budget: _HttpTierBudget,
    ) -> None:
        """入主機埠與預算->建HTTP連線->回None"""
        if timeout is None:
            super().__init__(host, port=port, source_address=source_address, blocksize=blocksize)
        else:
            super().__init__(host, port=port, timeout=timeout, source_address=source_address, blocksize=blocksize)
        self._tier_budget = tier_budget
        self._pinned_tunnel_host: Optional[str] = None

    def set_tunnel(self, host: str, port: Optional[int] = None, headers: Optional[Mapping[str, str]] = None) -> None:
        """入目標->記隧道供connect攔截->回None"""
        self._pinned_tunnel_host = host
        super().set_tunnel(host, port=port, headers=headers)

    def connect(self) -> None:
        """入self->拒隧道僅連已驗迴路->回None或拋錯"""
        if self._pinned_tunnel_host is not None:
            raise _BootstrapSecurityError("HTTP CONNECT proxy tunneling is forbidden in bootstrapper.")
        sock, conn_tier = _open_verified_tcp_socket(
            self.host,
            self.port,
            self.timeout,
            self.source_address,
            self._tier_budget.allowed_tiers & frozenset({"loopback"}),
        )
        self._tier_budget.narrow(_allowed_dest_tiers_for_origin(conn_tier))
        self.sock = sock


class _PinnedHttpsConnection(HTTPSConnection):
    """防重綁定HTTPS連線；禁隧道釘選IP行SNI握手。"""
    def __init__(
        self,
        host: str,
        port: Optional[int] = None,
        *,
        tier_budget: _HttpTierBudget,
        timeout: Optional[float] = None,
        source_address: Optional[tuple[str, int]] = None,
        context: Optional[ssl.SSLContext] = None,
        blocksize: int = 8192,
    ) -> None:
        """入主機埠與預算->建TLS連線->回None"""
        eff_ctx = context if context is not None else ssl.create_default_context()
        if timeout is None:
            super().__init__(
                host,
                port=port,
                source_address=source_address,
                context=eff_ctx,
                blocksize=blocksize,
            )
        else:
            super().__init__(
                host,
                port=port,
                timeout=timeout,
                source_address=source_address,
                context=eff_ctx,
                blocksize=blocksize,
            )
        self._tier_budget = tier_budget
        self._ssl_ctx = eff_ctx
        self._pinned_tunnel_host: Optional[str] = None

    def set_tunnel(self, host: str, port: Optional[int] = None, headers: Optional[Mapping[str, str]] = None) -> None:
        """入目標->記隧道供connect攔截->回None"""
        self._pinned_tunnel_host = host
        super().set_tunnel(host, port=port, headers=headers)

    def connect(self) -> None:
        """入self->拒隧道連已驗IP行TLS握手->回None或拋錯"""
        if self._pinned_tunnel_host is not None:
            raise _BootstrapSecurityError("HTTP CONNECT proxy tunneling is forbidden in bootstrapper.")
        raw_sock, conn_tier = _open_verified_tcp_socket(
            self.host,
            self.port,
            self.timeout,
            self.source_address,
            self._tier_budget.allowed_tiers,
        )
        self._tier_budget.narrow(_allowed_dest_tiers_for_origin(conn_tier))
        try:
            sni_host = self.host.strip("[]")
            self.sock = self._ssl_ctx.wrap_socket(raw_sock, server_hostname=sni_host)
        except BaseException:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise


class _PinnedHttpHandler(urllib.request.HTTPHandler):
    """自訂HTTP處理器；注入預算器開釘選連線。"""
    def __init__(self, tier_budget: _HttpTierBudget) -> None:
        """入預算器->建HTTPHandler->回None"""
        super().__init__()
        self._tier_budget = tier_budget

    def http_open(self, req: urllib.request.Request) -> object:
        """入req->開釘選HTTP連線->回回應或拋錯"""
        return self.do_open(
            lambda host, **kw: _PinnedHttpConnection(host, tier_budget=self._tier_budget, **kw),
            req,
        )


class _PinnedHttpsHandler(urllib.request.HTTPSHandler):
    """自訂HTTPS處理器；注入預算器開釘選TLS連線。"""
    def __init__(self, tier_budget: _HttpTierBudget) -> None:
        """入預算器->建HTTPSHandler->回None"""
        super().__init__()
        self._tier_budget = tier_budget

    def https_open(self, req: urllib.request.Request) -> object:
        """入req->開釘選HTTPS連線->回回應或拋錯"""
        return self.do_open(
            lambda host, **kw: _PinnedHttpsConnection(host, tier_budget=self._tier_budget, **kw),
            req,
        )


def _validate_http_url(url: str) -> None:
    """入url->禁控制字元憑證與非迴路HTTP->回None或拋錯"""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise _BootstrapSecurityError(f"Control characters forbidden in remote URL: {url!r}")
    parsed = urlparse(url)
    _ = parsed.port
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        raise _BootstrapNonFallbackError(f"Unsupported or malformed remote URL: {url}")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise _BootstrapSecurityError("Embedded credentials forbidden in remote bootstrapper URL.")
    if scheme == "http" and not _is_loopback_http_host(host):
        raise _BootstrapSecurityError(f"Refusing insecure non-HTTPS URL: {url}")


# Why: 逐跳攔截 HTTP 重導向，阻斷 HTTPS 降級、嵌入式憑證與公網轉內網之 SSRF 跳板攻擊。
class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """安全重導向器；限跳數禁降級並逐跳收緊預算。"""
    def __init__(self, *, tier_budget: _HttpTierBudget) -> None:
        """入預算器->設跳數0綁定預算->回None"""
        super().__init__()
        self._tier_budget = tier_budget
        self._redirect_count = 0

    @staticmethod
    def _close_redirect_fp(fp: Optional[IO[bytes]]) -> None:
        """入fp->安全關流忽略OSError->回None"""
        if fp is not None:
            try:
                fp.close()
            except OSError:
                pass

    @classmethod
    def _reject_redirect(cls, message: str, fp: Optional[IO[bytes]] = None) -> NoReturn:
        """入訊息與fp->關流拋不可回退異常->必拋錯"""
        cls._close_redirect_fp(fp)
        raise _BootstrapNonFallbackError(message)

    @classmethod
    def _reject_security_redirect(cls, message: str, fp: Optional[IO[bytes]] = None) -> NoReturn:
        """入訊息與fp->關流拋安全異常->必拋錯"""
        cls._close_redirect_fp(fp)
        raise _BootstrapSecurityError(message)

    def _precheck_redirect_headers(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        headers: HTTPMessage,
    ) -> None:
        """入標頭->預檢Location控制字元與憑證->回None或拋錯"""
        raw_loc = headers.get("location")
        if raw_loc is None:
            raw_loc = headers.get("uri")
        if raw_loc is None:
            return
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_loc):
            self._reject_security_redirect("Control characters forbidden in HTTP redirect Location header.", fp=fp)
        target_raw = raw_loc.strip()
        try:
            raw_parsed = urlparse(target_raw)
            _ = raw_parsed.port
            joined_url = urljoin(req.full_url, target_raw)
            dst_parsed = urlparse(joined_url)
            _ = dst_parsed.port
        except ValueError as exc:
            self._reject_redirect(f"Malformed redirect target URL '{target_raw}': {exc}", fp=fp)
        if raw_parsed.scheme and raw_parsed.scheme.lower() not in ("http", "https"):
            self._reject_security_redirect(f"Unsupported HTTP redirect scheme in '{target_raw}'.", fp=fp)
        dst_scheme = dst_parsed.scheme.lower()
        dst_host = (dst_parsed.hostname or "").lower()
        if dst_scheme not in ("http", "https") or not dst_host:
            self._reject_redirect(f"Unsupported HTTP redirect scheme or host in '{joined_url}'.", fp=fp)
        if dst_parsed.username is not None or dst_parsed.password is not None or "@" in (dst_parsed.netloc or ""):
            self._reject_security_redirect("Embedded credentials forbidden in HTTP redirect URL.", fp=fp)

    def http_error_301(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage) -> Optional[IO[bytes]]:
        """入301回應->預檢標頭委派重導向->回流或拋錯"""
        self._precheck_redirect_headers(req, fp, headers)
        return super().http_error_301(req, fp, code, msg, headers)

    def http_error_302(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage) -> Optional[IO[bytes]]:
        """入302回應->預檢標頭委派重導向->回流或拋錯"""
        self._precheck_redirect_headers(req, fp, headers)
        return super().http_error_302(req, fp, code, msg, headers)

    def http_error_303(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage) -> Optional[IO[bytes]]:
        """入303回應->預檢標頭委派重導向->回流或拋錯"""
        self._precheck_redirect_headers(req, fp, headers)
        return super().http_error_303(req, fp, code, msg, headers)

    def http_error_307(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage) -> Optional[IO[bytes]]:
        """入307重導向請求與標頭 -> 先執行Location標頭安全預檢再委派父類處理重導向 -> 回開啟之回應流或None。"""
        self._precheck_redirect_headers(req, fp, headers)
        return super().http_error_307(req, fp, code, msg, headers)

    def http_error_308(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage) -> Optional[IO[bytes]]:
        """入308重導向請求與標頭 -> 先執行Location標頭安全預檢再委派父類處理重導向 -> 回開啟之回應流或None。"""
        self._precheck_redirect_headers(req, fp, headers)
        return super().http_error_308(req, fp, code, msg, headers)

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        """入原請求、回應流、狀態碼與新URL -> 限制重導向次數、阻擋HTTPS降級與跨網段SSRF跳轉 -> 回新Request或拋錯。"""
        self._redirect_count += 1
        if self._redirect_count > _MAX_HTTP_REDIRECTS:
            self._close_redirect_fp(fp)
            raise URLError(f"Exceeded maximum HTTP redirects ({_MAX_HTTP_REDIRECTS}) at '{newurl}'.")
        try:
            _validate_http_url(newurl)
            src_parsed = urlparse(req.full_url)
            dst_parsed = urlparse(newurl)
        except _BootstrapSecurityError as exc:
            self._reject_security_redirect(str(exc), fp=fp)
        except (ValueError, RuntimeError) as exc:
            self._reject_redirect(str(exc), fp=fp)
        if src_parsed.scheme.lower() == "https" and dst_parsed.scheme.lower() != "https":
            self._reject_security_redirect(f"Refusing HTTPS-to-HTTP redirect downgrade: {newurl}", fp=fp)
        dst_host = (dst_parsed.hostname or "").lower()
        dst_tier = _classify_host_origin_tier(dst_host)
        if dst_tier not in self._tier_budget.allowed_tiers:
            self._reject_security_redirect(
                f"Refusing insecure redirect to disallowed host '{dst_host}' (tier={dst_tier}).",
                fp=fp,
            )
        self._tier_budget.narrow(_allowed_dest_tiers_for_origin(dst_tier))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_safe_http_opener(initial_url: str) -> urllib.request.OpenerDirector:
    """入初始URL -> 依來源網段計算允許目標層級預算並組裝無Proxy之DNS釘選HTTP/HTTPS與安全重導向Opener -> 回OpenerDirector。"""
    parsed = urlparse(initial_url)
    host_only = (parsed.hostname or "").lower()
    origin_tier = _classify_host_origin_tier(host_only)
    allowed_tiers = _allowed_dest_tiers_for_origin(origin_tier)
    if not allowed_tiers:
        raise _BootstrapSecurityError(f"Refusing connection to forbidden host '{host_only}'.")
    budget = _HttpTierBudget(allowed_tiers)
    http_h = _PinnedHttpHandler(budget)
    https_h = _PinnedHttpsHandler(budget)
    redirect_handler = _SafeRedirectHandler(tier_budget=budget)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), http_h, https_h, redirect_handler)


def _fetch_bytes_from_source(source: str, host_dir: Path, max_bytes: int) -> bytes:
    """入HTTP/file來源或本機路徑、host_dir與位元組上限 -> 經防SSRF限時下載或無連結本機讀取取得內容 -> 回bytes或拋錯。"""
    clean = source.strip()
    lower = clean.lower()
    if lower.startswith(("http://", "https://")):
        _validate_http_url(clean)
        opener = _build_safe_http_opener(clean)
        req = urllib.request.Request(clean, headers={"User-Agent": "yscb-bootstrap/2.0"})
        try:
            with opener.open(req, timeout=15.0) as resp:
                chunks: list[bytes] = []
                total = 0
                dl_deadline = time.monotonic() + 45.0
                while True:
                    if time.monotonic() > dl_deadline:
                        raise TimeoutError(f"Bootstrap remote download exceeded deadline: {clean}")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError(f"Remote payload exceeded {max_bytes} bytes: {clean}")
                    chunks.append(chunk)
                return b"".join(chunks)
        except HTTPException as exc:
            raise URLError(f"HTTP protocol error fetching '{clean}': {exc}") from exc
    if lower.startswith("file://"):
        parsed_u = urlparse(clean)
        if (parsed_u.netloc or "").lower() not in ("", "localhost", "127.0.0.1", "[::1]"):
            raise _BootstrapSecurityError(f"Refusing non-local file:// authority '{parsed_u.netloc}': {clean}")
        if parsed_u.params or parsed_u.query or parsed_u.fragment:
            raise _BootstrapNonFallbackError(f"Malformed file:// URL with query/fragment: {clean}")
        raw_u_path = parsed_u.path
        if os.name == "nt":
            if raw_u_path.startswith("//"):
                raise _BootstrapSecurityError(f"Refusing UNC file:// path in bootstrapper: {clean}")
            dec_u_path = unquote(raw_u_path)
            if (
                "\x00" in dec_u_path
                or "|" in dec_u_path
                or re.match(r"^/[A-Za-z]:/", dec_u_path) is None
                or ":" in dec_u_path[3:]
            ):
                raise _BootstrapSecurityError(f"Invalid Windows drive file:// path in bootstrapper: {clean}")
            raw_u_path = re.sub(r"^/([A-Za-z])%3[Aa]/", r"/\1:/", raw_u_path)
        elif raw_u_path.startswith("//"):
            raw_u_path = "/" + raw_u_path.lstrip("/")
        local_p = Path(urllib.request.url2pathname(raw_u_path))
        if not local_p.is_absolute():
            raise _BootstrapSecurityError(f"Refusing non-absolute file:// URL path: {clean}")
    else:
        cand = Path(clean)
        if (cand.drive or cand.anchor) and not cand.is_absolute():
            raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative bootstrap source: {clean}")
        local_p = cand if cand.is_absolute() else (host_dir / cand)
    _assert_safe_local_path(local_p)
    resolved_p = local_p.resolve()
    return _read_nofollow_regular_bytes(resolved_p, max_bytes)


def _validate_safe_archive_name(raw_name: str) -> str:
    """入原始歸檔檔名 -> 驗.zip副檔名、無路徑穿越、無控制字元且非Windows保留裝置名 -> 回乾淨檔名或拋錯。"""
    clean = raw_name.strip()
    if (
        not clean
        or len(clean) > 255
        or not clean.lower().endswith(".zip")
        or clean.startswith(".")
        or clean.endswith((".", " "))
        or any(ch in _WIN_ILLEGAL_ZIP_CHARS or ch in ("/", "\\", "?", "#") or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean)
    ):
        raise _BootstrapNonFallbackError(f"Unsafe archive filename in core/index.json: {raw_name!r}")
    stem = clean[:-4].split(".", 1)[0].rstrip(". ").lower()
    if not stem or stem in _WIN_RESERVED_STEMS:
        raise _BootstrapNonFallbackError(f"Invalid or reserved archive filename in core/index.json: {raw_name!r}")
    return clean


def _join_provider_subpath(provider: str, *parts: str) -> str:
    """入provider基底與子路徑片段 -> 逐段攔截穿越與非法字元後拼接URL或本機路徑（無I/O） -> 回完整來源位置字串。"""
    raw_clean = provider.strip()
    safe_parts: list[str] = []
    for part in parts:
        seg = part.strip()
        if (
            not seg
            or seg in (".", "..")
            or "/" in seg
            or "\\" in seg
            or ":" in seg
            or "?" in seg
            or "#" in seg
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in seg)
        ):
            raise _BootstrapNonFallbackError(f"Unsafe provider subpath segment: {part!r}")
        safe_parts.append(seg)
    lower = raw_clean.lower()
    if lower.startswith(("http://", "https://", "file://")):
        url_base = raw_clean.rstrip("/\\")
        rel = "/".join(safe_parts)
        return f"{url_base}/{rel}"
    return str(Path(raw_clean).joinpath(*safe_parts))


def _select_core_release_from_index(
    idx_doc: Mapping[str, object],
    pinned_version: Optional[str],
) -> tuple[str, Optional[str], tuple[str, ...]]:
    """入core索引字典與選配釘選版號 -> 篩選未撤回穩定版或精確匹配版並解析預期SHA256與候選檔名 -> 回(版號, sha256, 檔名元組)。"""
    raw_releases = idx_doc.get("releases")
    releases = raw_releases if isinstance(raw_releases, Mapping) else {}
    raw_versions = idx_doc.get("versions")
    ver_list: list[str] = []
    if isinstance(raw_versions, list):
        ver_list.extend(str(v) for v in raw_versions if isinstance(v, str))
    for k in releases.keys():
        if isinstance(k, str) and k not in ver_list:
            ver_list.append(k)

    def _entry_info(ver_s: str, sv_obj: _BootSemVer4) -> _BootIndexEntryInfo:
        rec = releases.get(ver_s)
        if not isinstance(rec, Mapping):
            rec = releases.get(sv_obj.canonical_str())
        default_names: list[str] = []
        for cand_stem in (ver_s.lstrip("vV"), sv_obj.canonical_str(), f"{sv_obj.major}.{sv_obj.minor}.{sv_obj.patch}" if (not sv_obj.is_build and not sv_obj.prerelease and sv_obj.revision == 0) else ""):
            if cand_stem:
                cand_zip = _validate_safe_archive_name(f"{cand_stem}.zip")
                if cand_zip not in default_names:
                    default_names.append(cand_zip)
        if not isinstance(rec, Mapping):
            return _BootIndexEntryInfo("active", False, None, tuple(default_names))
        status = str(rec.get("status", "active"))
        yanked = bool(rec.get("yanked", False))
        sha = str(rec["sha256"]).lower() if isinstance(rec.get("sha256"), str) and rec.get("sha256") else None
        explicit_fn = rec.get("filename") or rec.get("archive")
        if explicit_fn:
            fnames = (_validate_safe_archive_name(str(explicit_fn)),)
        else:
            fnames = tuple(default_names)
        return _BootIndexEntryInfo(status, yanked, sha, fnames)

    if pinned_version is None:
        stable_cands: list[tuple[_BootSemVer4, str, Optional[str], tuple[str, ...]]] = []
        pre_cands: list[tuple[_BootSemVer4, str, Optional[str], tuple[str, ...]]] = []
        for v_str in ver_list:
            try:
                sv = _parse_semver4(v_str)
            except ValueError:
                continue
            if sv.is_build:
                continue
            e_inf = _entry_info(v_str, sv)
            status, yanked, sha, fnames = e_inf.status, e_inf.yanked, e_inf.sha256, e_inf.filenames
            if status == "active" and not yanked:
                if sv.prerelease:
                    pre_cands.append((sv, sv.canonical_str(), sha, fnames))
                else:
                    stable_cands.append((sv, sv.canonical_str(), sha, fnames))
        chosen_pool = stable_cands if stable_cands else pre_cands
        if not chosen_pool:
            raise RuntimeError("No active non-yanked 'core' release found in provider index.json.")
        chosen_pool.sort(key=lambda item: item[0])
        _sv, best_ver, best_sha, best_fnames = chosen_pool[-1]
        return (best_ver, best_sha, best_fnames)

    pin_sv = _parse_semver4(pinned_version)
    explicitly_pruned = False
    for v_str in ver_list:
        try:
            cand_sv = _parse_semver4(v_str)
        except ValueError:
            continue
        if cand_sv != pin_sv:
            continue
        e_inf = _entry_info(v_str, cand_sv)
        status, yanked, sha, fnames = e_inf.status, e_inf.yanked, e_inf.sha256, e_inf.filenames
        if status == "active" and not yanked:
            return (cand_sv.canonical_str(), sha, fnames)
        if yanked:
            raise _BootstrapNonFallbackError(f"Pinned core version '{pinned_version}' is yanked; refusing blind downgrade.")
        if status == "pruned":
            explicitly_pruned = True
    if pin_sv.is_build:
        raise _BootstrapNonFallbackError(
            f"Pinned development build core version '{pinned_version}' is unavailable and cannot fallback to release versions."
        )

    same_triplet: list[tuple[_BootSemVer4, str, Optional[str], tuple[str, ...]]] = []
    for v_str in ver_list:
        try:
            sv = _parse_semver4(v_str)
        except ValueError:
            continue
        if sv.is_build or sv.prerelease != pin_sv.prerelease or sv.triple != pin_sv.triple:
            continue
        if not explicitly_pruned and sv <= pin_sv:
            continue
        e_inf = _entry_info(v_str, sv)
        status, yanked, sha, fnames = e_inf.status, e_inf.yanked, e_inf.sha256, e_inf.filenames
        if status == "active" and not yanked:
            same_triplet.append((sv, sv.canonical_str(), sha, fnames))
    if same_triplet:
        same_triplet.sort(key=lambda item: item[0])
        _sv, fb_ver, fb_sha, fb_fnames = same_triplet[-1]
        return (fb_ver, fb_sha, fb_fnames)

    raise RuntimeError(
        f"Pinned core version '{pinned_version}' is unavailable and no active same-triplet release exists."
    )


class _BootstrapZipCollisionTracker:
    """啟動期Zip解壓前之大小寫摺疊目錄一致性與檔案/目錄路徑碰撞偵測器；限單次解壓局部使用。"""

    def __init__(self) -> None:
        """入self -> 初始化摺疊目錄映射與摺疊檔案映射空字典 -> 回None。"""
        self._dirs_by_folded: dict[str, tuple[str, str]] = {}
        self._files_by_folded: dict[str, str] = {}

    def register(self, parts: list[str], *, is_dir: bool, raw_name: str) -> None:
        """入路徑分段串列、是否目錄與原始項目名 -> 逐層檢查祖先目錄大小寫一致與檔目碰撞並登記 -> 衝突拋_BootstrapNonFallbackError。"""
        dir_depth_end = len(parts) + 1 if is_dir else len(parts)
        for depth in range(1, dir_depth_end):
            dir_slice = parts[:depth]
            exact_dir = "/".join(dir_slice)
            folded_dir = "/".join(seg.casefold() for seg in dir_slice)
            prev_file = self._files_by_folded.get(folded_dir)
            if prev_file is not None:
                raise _BootstrapNonFallbackError(f"Archive file/directory path collision between {prev_file!r} and {raw_name!r}.")
            prev_dir = self._dirs_by_folded.get(folded_dir)
            if prev_dir is not None:
                prev_exact, prev_raw = prev_dir
                if prev_exact != exact_dir:
                    raise _BootstrapNonFallbackError(f"Case-inconsistent directory path between {prev_raw!r} and {raw_name!r}.")
            else:
                self._dirs_by_folded[folded_dir] = (exact_dir, raw_name)

        if not is_dir:
            folded_file = "/".join(seg.casefold() for seg in parts)
            if folded_file in self._files_by_folded:
                raise _BootstrapNonFallbackError(f"Duplicate or case-colliding archive entry: {raw_name!r}.")
            if folded_file in self._dirs_by_folded:
                raise _BootstrapNonFallbackError(f"Directory/file path collision on archive entry: {raw_name!r}.")
            self._files_by_folded[folded_file] = raw_name


def _validate_zip_member_segments(raw_filename: str) -> list[str]:
    """入Zip項目原始路徑字串 -> 攔截絕對路徑、反斜線、NTFS串流冒號、特殊點段與Windows保留名 -> 回乾淨分段串列。"""
    if not raw_filename or any(ch in _WIN_ILLEGAL_ZIP_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_filename):
        raise _BootstrapNonFallbackError(f"Illegal character or NTFS stream ':' in archive entry: {raw_filename!r}")
    if "\\" in raw_filename or raw_filename.startswith("/"):
        raise _BootstrapNonFallbackError(f"Absolute or backslash archive entry rejected: {raw_filename!r}")
    trimmed = raw_filename[:-1] if raw_filename.endswith("/") else raw_filename
    if not trimmed:
        raise _BootstrapNonFallbackError(f"Invalid root-only directory entry in archive: {raw_filename!r}")
    parts = trimmed.split("/")
    for seg in parts:
        if not seg or seg in (".", "..") or seg.endswith((".", " ")):
            raise _BootstrapNonFallbackError(f"Unsafe archive path segment rejected: {raw_filename!r}")
        stem = seg.split(".", 1)[0].rstrip(". ").lower()
        if stem in _WIN_RESERVED_STEMS:
            raise _BootstrapNonFallbackError(f"Reserved Windows device name in archive entry: {raw_filename!r}")
    return parts


def _validate_and_extract_zip(zip_bytes: bytes, staging_dir: Path) -> None:
    """入Zip位元組與staging目錄 -> 預檢項目數、壓縮法、特殊連結屬性、大小寫碰撞與解壓總量上限後安全解壓 -> 回None或拋錯。"""
    _assert_safe_local_path(staging_dir, allow_missing_leaf=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = staging_dir.parent / f".core_dl_{os.getpid()}_{uuid.uuid4().hex[:8]}.zip"
    try:
        _atomic_write_bytes(tmp_zip, zip_bytes)
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise _BootstrapNonFallbackError(f"Archive entry count exceeds limit ({_MAX_ZIP_ENTRIES}).")
            collision_tracker = _BootstrapZipCollisionTracker()
            declared_total = 0
            for info in infos:
                if info.flag_bits & 0x1:
                    raise _BootstrapNonFallbackError(f"Encrypted archive entry rejected: {info.filename!r}")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise _BootstrapNonFallbackError(f"Unsupported compression method {info.compress_type} on {info.filename!r}")
                parts = _validate_zip_member_segments(info.filename)
                is_dir_entry = info.is_dir() or info.filename.endswith("/")
                if not is_dir_entry and info.compress_type == zipfile.ZIP_STORED and info.file_size != info.compress_size:
                    raise _BootstrapNonFallbackError(f"Mismatched stored archive size on {info.filename!r}")
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(unix_mode) or stat.S_ISFIFO(unix_mode) or stat.S_ISCHR(unix_mode) or stat.S_ISBLK(unix_mode) or stat.S_ISSOCK(unix_mode):
                    raise _BootstrapNonFallbackError(f"Special or symlink archive entry rejected: {info.filename!r}")
                if info.create_system == 0 and (info.external_attr & _FILE_ATTRIBUTE_REPARSE_POINT) != 0:
                    raise _BootstrapNonFallbackError(f"Windows reparse point archive entry rejected: {info.filename!r}")
                collision_tracker.register(parts, is_dir=is_dir_entry, raw_name=info.filename)
                if not is_dir_entry:
                    if info.file_size > _MAX_ZIP_SINGLE_BYTES:
                        raise _BootstrapNonFallbackError(f"Archive entry {info.filename!r} exceeds single-file size limit.")
                    declared_total += max(0, info.file_size)
                    if declared_total > _MAX_ZIP_TOTAL_BYTES:
                        raise _BootstrapNonFallbackError("Archive uncompressed size exceeds safety ceiling.")

            resolved_root = staging_dir.resolve()
            actual_total_bytes = 0
            for info in infos:
                parts = _validate_zip_member_segments(info.filename)
                if not parts:
                    continue
                is_dir_entry = info.is_dir() or info.filename.endswith("/")
                raw_target = staging_dir.joinpath(*parts)
                _assert_safe_local_path(raw_target, allow_missing_leaf=True)
                target_p = raw_target.resolve()
                if resolved_root not in target_p.parents and target_p != resolved_root:
                    raise _BootstrapNonFallbackError(f"Archive member escaped staging root: {info.filename!r}")
                if is_dir_entry:
                    target_p.mkdir(parents=True, exist_ok=True)
                    continue
                target_p.parent.mkdir(parents=True, exist_ok=True)
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                file_mode = 0o755 if (os.name != "nt" and bool(unix_mode & 0o111)) else 0o644
                fd = os.open(str(target_p), _NOFOLLOW_EXCL_WRITE_FLAGS, file_mode)
                try:
                    if os.name != "nt" and file_mode == 0o755:
                        try:
                            os.fchmod(fd, 0o755)
                        except OSError:
                            pass
                    dst_f = os.fdopen(fd, "wb")
                except BaseException:
                    os.close(fd)
                    raise
                entry_bytes = 0
                with dst_f, zf.open(info, "r") as src_f:
                    while True:
                        chunk = src_f.read(65536)
                        if not chunk:
                            break
                        entry_bytes += len(chunk)
                        actual_total_bytes += len(chunk)
                        if entry_bytes > _MAX_ZIP_SINGLE_BYTES:
                            raise _BootstrapNonFallbackError(f"Decompressed archive entry {info.filename!r} exceeded {_MAX_ZIP_SINGLE_BYTES} bytes.")
                        if actual_total_bytes > _MAX_ZIP_TOTAL_BYTES:
                            raise _BootstrapNonFallbackError(f"Decompressed archive exceeded {_MAX_ZIP_TOTAL_BYTES} total bytes.")
                        if entry_bytes >= _ZIP_RATIO_CHECK_MIN_BYTES and (
                            info.compress_size <= 0
                            or entry_bytes > info.compress_size * _MAX_ZIP_COMPRESSION_RATIO
                        ):
                            raise _BootstrapNonFallbackError(f"Archive entry {info.filename!r} exceeded {_MAX_ZIP_COMPRESSION_RATIO}:1 compression ratio.")
                        dst_f.write(chunk)
    except (zlib.error, EOFError, NotImplementedError) as exc:
        raise _BootstrapNonFallbackError(f"Corrupted archive stream: {exc}") from exc
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass


def _deploy_configurable_templates(staging_dir: Path, yscb_root: Path) -> None:
    """入staging目錄與yscb_root -> 將configurable下模板去.tmpl後不覆蓋既有設定原子寫入config/core並清模板目錄 -> 回None。"""
    cfg_src = staging_dir / "configurable"
    if cfg_src.is_dir() and not _is_reparse_or_symlink(cfg_src):
        cfg_dst_root = yscb_root / "config" / "core"
        _assert_safe_local_path(cfg_dst_root, allow_missing_leaf=True)
        for tmpl_file in sorted(cfg_src.rglob("*")):
            if not tmpl_file.is_file() or _is_reparse_or_symlink(tmpl_file):
                continue
            rel_p = tmpl_file.relative_to(cfg_src).as_posix()
            out_rel = rel_p[:-5] if rel_p.endswith(".tmpl") else rel_p
            if not out_rel or out_rel.endswith("/"):
                raise _BootstrapNonFallbackError(
                    f"Invalid configurable template target derived from '{rel_p}'."
                )
            out_parts = _validate_zip_member_segments(out_rel)
            dest_p = cfg_dst_root.joinpath(*out_parts)
            _assert_safe_local_path(dest_p, allow_missing_leaf=True)
            if not dest_p.exists():
                _atomic_write_bytes(dest_p, _read_nofollow_regular_bytes(tmpl_file, _MAX_CONFIG_TEMPLATE_BYTES))
        _rmtree_safe(cfg_src)

    ignore_marker = staging_dir / ".yscbignore"
    if os.path.lexists(ignore_marker):
        _rmtree_safe(ignore_marker, ignore_errors=True)
    for stray_tmpl in sorted(staging_dir.rglob("*.tmpl")):
        if stray_tmpl.is_file() and not _is_reparse_or_symlink(stray_tmpl):
            stray_tmpl.unlink(missing_ok=True)


def _has_cached_mirror_archive(
    mirror_core_dir: Path,
    canon_ver: str,
    rec_obj: Optional[Mapping[str, object]],
) -> bool:
    """入鏡像core目錄、標準版號與發行紀錄 -> 無連結檢查鏡像目錄下是否存在對應之常規.zip快取檔 -> 存在回True，否則回False。"""
    cand_names: list[str] = []
    if isinstance(rec_obj, Mapping):
        raw_fn = rec_obj.get("filename") or rec_obj.get("archive")
        if type(raw_fn) is str and raw_fn.strip():
            try:
                cand_names.append(_validate_safe_archive_name(raw_fn))
            except RuntimeError:
                return False
    try:
        std_fn = _validate_safe_archive_name(f"{canon_ver}.zip")
        if std_fn not in cand_names:
            cand_names.append(std_fn)
    except RuntimeError:
        pass
    for fn in cand_names:
        zp = mirror_core_dir / fn
        if zp.is_file() and not _is_reparse_or_symlink(zp):
            return True
    return False


def _persist_verified_core_mirror(
    mirror_core_dir: Path,
    idx_doc: Mapping[str, object],
    selected_ver: str,
    archive_name: str,
    zip_bytes: bytes,
    actual_sha: str,
) -> None:
    """入鏡像core目錄、索引、版號、檔名、Zip位元組與實測SHA256 -> 原子寫入歸檔、.sha256與合併後index.json快取 -> 回None。"""
    mirror_core_dir.mkdir(parents=True, exist_ok=True)
    std_zip_name = f"{selected_ver}.zip"
    _atomic_write_bytes(mirror_core_dir / std_zip_name, zip_bytes)
    _atomic_write_bytes(
        mirror_core_dir / f"{std_zip_name}.sha256",
        f"{actual_sha}  {std_zip_name}\n".encode("utf-8"),
    )
    if archive_name != std_zip_name:
        _atomic_write_bytes(mirror_core_dir / archive_name, zip_bytes)
        _atomic_write_bytes(
            mirror_core_dir / f"{archive_name}.sha256",
            f"{actual_sha}  {archive_name}\n".encode("utf-8"),
        )

    try:
        prev_idx = _read_json_file(mirror_core_dir / "index.json")
    except (OSError, ValueError, RuntimeError):
        prev_idx = None

    merged_rels: dict[str, object] = {}
    version_map: dict[str, _BootSemVer4] = {}
    if isinstance(prev_idx, Mapping):
        prev_rels = prev_idx.get("releases")
        if isinstance(prev_rels, Mapping):
            for raw_k, raw_v in prev_rels.items():
                if type(raw_k) is not str or not isinstance(raw_v, Mapping):
                    continue
                try:
                    sv_k = _parse_semver4(raw_k)
                except ValueError:
                    continue
                canon_k = sv_k.canonical_str()
                if canon_k != selected_ver and _has_cached_mirror_archive(mirror_core_dir, canon_k, raw_v):
                    kept_rec = dict(raw_v)
                    kept_rec["version"] = canon_k
                    merged_rels[canon_k] = kept_rec
                    version_map[canon_k] = sv_k
        prev_vers = prev_idx.get("versions")
        if isinstance(prev_vers, list):
            for item_v in prev_vers:
                if type(item_v) is not str:
                    continue
                try:
                    sv_v = _parse_semver4(item_v)
                except ValueError:
                    continue
                canon_v = sv_v.canonical_str()
                if canon_v != selected_ver and (
                    canon_v in merged_rels or _has_cached_mirror_archive(mirror_core_dir, canon_v, None)
                ):
                    version_map[canon_v] = sv_v

    remote_rels = idx_doc.get("releases")
    remote_src: Optional[Mapping[str, object]] = None
    if isinstance(remote_rels, Mapping):
        cand_direct = remote_rels.get(selected_ver)
        if isinstance(cand_direct, Mapping):
            remote_src = cand_direct
        else:
            for rk, rv in remote_rels.items():
                if type(rk) is not str or not isinstance(rv, Mapping):
                    continue
                try:
                    if _parse_semver4(rk).canonical_str() == selected_ver:
                        remote_src = rv
                        break
                except ValueError:
                    continue

    cur_rec: dict[str, object] = {}
    if isinstance(remote_src, Mapping):
        for allowed_k in ("dependencies", "urgency", "type", "summary"):
            if allowed_k in remote_src:
                cur_rec[allowed_k] = remote_src[allowed_k]
    cur_rec["version"] = selected_ver
    cur_rec["sha256"] = actual_sha
    cur_rec["filename"] = std_zip_name
    cur_rec["status"] = "active"
    cur_rec["yanked"] = False
    merged_rels[selected_ver] = cur_rec
    version_map[selected_ver] = _parse_semver4(selected_ver)

    sorted_vers = [k for k, _sv in sorted(version_map.items(), key=lambda item: item[1])]
    mirror_idx: dict[str, object] = {
        "module_id": "core",
        "versions": sorted_vers,
        "releases": merged_rels,
    }
    _atomic_write_json(mirror_core_dir / "index.json", mirror_idx)


def _read_core_posix_exec_mode(src_path: Path) -> int:
    """入來源Path->於POSIX讀取執行權限位元->回0o755或0o644"""
    if os.name == "nt":
        return 0o644
    try:
        st = os.lstat(src_path)
    except OSError:
        return 0o644
    return 0o755 if bool(st.st_mode & 0o111) else 0o644


def _write_nofollow_core_bytes(dst_path: Path, payload: bytes, *, mode: int = 0o644) -> None:
    """入目標Path與位元組->禁連結獨占建立並寫入->回None或拋錯"""
    fd = os.open(str(dst_path), _NOFOLLOW_EXCL_WRITE_FLAGS, mode)
    try:
        if os.name != "nt" and mode == 0o755:
            try:
                os.fchmod(fd, 0o755)
            except OSError:
                pass
        out_f = os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise
    with out_f:
        out_f.write(payload)
        out_f.flush()


def _shares_physical_core_file(cand_path: Path, peer_paths: tuple[Path, ...]) -> bool:
    """入候選Path與對照組->非連結比對samefile->回bool"""
    if _is_reparse_or_symlink(cand_path):
        return False
    for peer in peer_paths:
        if not os.path.lexists(peer) or _is_reparse_or_symlink(peer):
            continue
        try:
            if os.path.samefile(cand_path, peer):
                return True
        except OSError:
            continue
    return False


def _remove_core_path_safe(target: Path) -> None:
    """入目標Path->安全移除連結、目錄或正規檔不穿透->回None"""
    if not os.path.lexists(target):
        return
    if _is_reparse_or_symlink(target):
        _rmtree_safe(target)
        return
    if target.is_dir():
        _rmtree_safe(target)
        return
    _grant_owner_writable_nonsymlink(target.parent)
    _grant_owner_writable_nonsymlink(target)
    target.unlink()


def _prepare_inplace_core_file_dest(dst_path: Path, *, reject_symlinks: bool = True) -> None:
    """入目標檔Path->防連結、清大小寫別名並解除唯讀位->回None或拋錯"""
    parent_dir = dst_path.parent
    if _is_reparse_or_symlink(parent_dir):
        if reject_symlinks:
            raise _BootstrapSecurityError(f"Refusing symlink parent directory during core sync: {parent_dir}")
        return
    target_name = dst_path.name
    target_fold = target_name.casefold()
    _grant_owner_writable_nonsymlink(parent_dir)
    try:
        with os.scandir(parent_dir) as it:
            for ent in it:
                if ent.name != target_name and ent.name.casefold() == target_fold:
                    ent_p = Path(ent.path)
                    if _is_reparse_or_symlink(ent_p):
                        if reject_symlinks:
                            raise _BootstrapSecurityError(
                                f"Refusing symlink case-alias during core sync: {ent_p}"
                            )
                        _remove_core_path_safe(ent_p)
                        continue
                    if os.path.lexists(dst_path) and _shares_physical_core_file(ent_p, (dst_path,)):
                        _grant_owner_writable_nonsymlink(ent_p)
                        try:
                            ent_p.unlink()
                        except OSError:
                            pass
    except OSError:
        pass
    if os.path.lexists(dst_path):
        if _is_reparse_or_symlink(dst_path):
            if reject_symlinks:
                raise _BootstrapSecurityError(f"Refusing symlink or reparse file during core sync: {dst_path}")
            _remove_core_path_safe(dst_path)
        elif dst_path.is_dir():
            _rmtree_safe(dst_path)
        else:
            _grant_owner_writable_nonsymlink(dst_path)


def _ensure_core_subdir_clearing_files(
    base_dir: Path,
    rel_dir: str,
    *,
    reject_symlinks: bool = True,
) -> Path:
    """入基底目錄與相對子目錄->防連結清阻擋檔並正名建目->回目錄Path"""
    if not rel_dir or rel_dir == ".":
        return base_dir
    cur = base_dir
    for part in Path(rel_dir).parts:
        parent_dir = cur
        next_cur = parent_dir / part
        if os.path.lexists(next_cur):
            if _is_reparse_or_symlink(next_cur):
                if reject_symlinks:
                    raise _BootstrapSecurityError(
                        f"Refusing symlink or reparse directory during core sync: {next_cur}"
                    )
                _remove_core_path_safe(next_cur)
            elif not next_cur.is_dir():
                _grant_owner_writable_nonsymlink(parent_dir)
                _grant_owner_writable_nonsymlink(next_cur)
                next_cur.unlink()
            elif parent_dir.is_dir():
                part_fold = part.casefold()
                matched_actual: Optional[Path] = None
                try:
                    with os.scandir(parent_dir) as it:
                        for ent in it:
                            if ent.name != part and ent.name.casefold() == part_fold:
                                ent_p = Path(ent.path)
                                if _is_reparse_or_symlink(ent_p):
                                    if reject_symlinks:
                                        raise _BootstrapSecurityError(
                                            f"Refusing symlink directory alias during core sync: {ent_p}"
                                        )
                                    continue
                                if _shares_physical_core_file(ent_p, (next_cur,)):
                                    matched_actual = ent_p
                                    break
                except OSError:
                    matched_actual = None
                if matched_actual is not None and not _is_reparse_or_symlink(matched_actual):
                    _grant_owner_writable_nonsymlink(parent_dir)
                    _grant_owner_writable_nonsymlink(matched_actual)
                    case_tmp = parent_dir / f".yscb_case_{os.getpid()}_{uuid.uuid4().hex[:8]}"
                    if os.path.lexists(case_tmp):
                        _remove_core_path_safe(case_tmp)
                    os.replace(matched_actual, case_tmp)
                    try:
                        os.replace(case_tmp, next_cur)
                    except BaseException:
                        if os.path.lexists(case_tmp) and not os.path.lexists(matched_actual):
                            try:
                                os.replace(case_tmp, matched_actual)
                            except OSError:
                                pass
                        raise
                _grant_owner_writable_nonsymlink(next_cur)
        _grant_owner_writable_nonsymlink(parent_dir)
        next_cur.mkdir(exist_ok=True)
        cur = next_cur
    return cur


def _is_handle_locked_core_dir_rename(err: OSError, parent_dir: Path, target_dir: Path) -> bool:
    """入OSError與雙目錄->驗寫入權與同目錄寫入探針判控制代碼鎖定->回bool"""
    if not isinstance(err, PermissionError) and err.errno not in (
        errno.EACCES,
        errno.EBUSY,
        errno.EPERM,
    ):
        return False
    if _is_reparse_or_symlink(parent_dir) or _is_reparse_or_symlink(target_dir):
        return False
    if not parent_dir.is_dir() or not target_dir.is_dir():
        return False
    req_mode = os.W_OK if os.name == "nt" else (os.W_OK | os.X_OK)
    if not os.access(parent_dir, req_mode) or not os.access(target_dir, req_mode):
        return False

    tok = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    probe_src = target_dir / f".yscb_probe_src_{tok}"
    probe_dst = target_dir / f".yscb_probe_dst_{tok}"
    try:
        _write_nofollow_core_bytes(probe_src, b"1", mode=0o600)
        os.replace(probe_src, probe_dst)
        probe_dst.unlink()
        return True
    except OSError:
        return False
    finally:
        for cand in (probe_src, probe_dst):
            if os.path.lexists(cand):
                try:
                    cand.unlink()
                except OSError:
                    pass


def _backup_existing_core_files(target_dir: Path, backup_dir: Path) -> tuple[set[str], set[str]]:
    """入既有與備份目錄->拒連結備份所有正規檔與目錄清單->回(檔案集,目錄集)"""
    existing_rels: set[str] = set()
    existing_dirs: set[str] = set()
    backup_dir.mkdir(parents=True, exist_ok=True)
    for cur_root_s, dirs, files in os.walk(str(target_dir), followlinks=False):
        cur_p = Path(cur_root_s)
        kept_dirs: list[str] = []
        for d_name in dirs:
            d_p = cur_p / d_name
            if _is_reparse_or_symlink(d_p):
                raise _BootstrapSecurityError(
                    f"Refusing symlink or reparse directory inside live core during backup: {d_p}"
                )
            if d_name.startswith((".old_", ".staging_", ".backup_core_", ".yscb_probe_")):
                continue
            kept_dirs.append(d_name)
        dirs[:] = kept_dirs
        rel_dir = "" if cur_p == target_dir else os.path.relpath(cur_root_s, str(target_dir))
        if rel_dir:
            existing_dirs.add(rel_dir.replace("\\", "/"))
        for fname in files:
            src_p = cur_p / fname
            if _is_reparse_or_symlink(src_p):
                raise _BootstrapSecurityError(
                    f"Refusing symlink or reparse file inside live core during backup: {src_p}"
                )
            if fname.startswith((".yscb_probe_", ".yscb_tmp_", ".yscb_restore_")):
                continue
            raw_bytes = _read_nofollow_regular_bytes(src_p, _MAX_ZIP_TOTAL_BYTES)
            rel_item = os.path.join(rel_dir, fname) if rel_dir else fname
            existing_rels.add(rel_item.replace("\\", "/"))
            dst_bak = backup_dir / rel_item
            dst_bak.parent.mkdir(parents=True, exist_ok=True)
            _write_nofollow_core_bytes(dst_bak, raw_bytes, mode=_read_core_posix_exec_mode(src_p))
    return (existing_rels, existing_dirs)


def _restore_core_files_from_backup(
    target_dir: Path,
    backup_dir: Path,
    existing_rels: set[str],
    existing_dirs: set[str],
    sync_tok: str,
) -> None:
    """入目標與備份目錄及清單->原子寫回備份並清除新建殘留檔與空目錄->回None"""
    for saved_dir in sorted(existing_dirs):
        try:
            _ensure_core_subdir_clearing_files(target_dir, saved_dir.replace("/", os.sep), reject_symlinks=False)
        except OSError:
            pass
    existing_by_fold: dict[str, list[Path]] = {}
    for rel_key in existing_rels:
        existing_by_fold.setdefault(rel_key.casefold(), []).append(target_dir / rel_key.replace("/", os.sep))
    for idx, norm_rel in enumerate(sorted(existing_rels)):
        os_rel = norm_rel.replace("/", os.sep)
        bak_p = backup_dir / os_rel
        dst_p = target_dir / os_rel
        try:
            bak_bytes = _read_nofollow_regular_bytes(bak_p, _MAX_ZIP_TOTAL_BYTES)
        except (OSError, RuntimeError):
            continue
        rel_parent = os.path.dirname(os_rel)
        tmp_f = dst_p.parent / f".yscb_restore_{os.getpid()}_{sync_tok}_{idx}"
        try:
            _ensure_core_subdir_clearing_files(target_dir, rel_parent, reject_symlinks=False)
            _prepare_inplace_core_file_dest(dst_p, reject_symlinks=False)
            _write_nofollow_core_bytes(tmp_f, bak_bytes, mode=_read_core_posix_exec_mode(bak_p))
            _replace_with_nt_retry(tmp_f, dst_p)
        except OSError:
            pass
        finally:
            if os.path.lexists(tmp_f):
                try:
                    tmp_f.unlink()
                except OSError:
                    pass
    for cur_root_s, dirs, files in os.walk(str(target_dir), followlinks=False):
        cur_p = Path(cur_root_s)
        kept_dirs: list[str] = []
        for d_name in dirs:
            d_p = cur_p / d_name
            if _is_reparse_or_symlink(d_p):
                try:
                    _remove_core_path_safe(d_p)
                except OSError:
                    pass
            else:
                kept_dirs.append(d_name)
        dirs[:] = kept_dirs
        rel_dir = "" if cur_p == target_dir else os.path.relpath(cur_root_s, str(target_dir))
        for fname in files:
            norm_rel = (os.path.join(rel_dir, fname) if rel_dir else fname).replace("\\", "/")
            if norm_rel in existing_rels:
                continue
            extra_p = cur_p / fname
            if _is_reparse_or_symlink(extra_p):
                try:
                    _remove_core_path_safe(extra_p)
                except OSError:
                    pass
                continue
            peers = tuple(existing_by_fold.get(norm_rel.casefold(), ()))
            if _shares_physical_core_file(extra_p, peers):
                continue
            _grant_owner_writable_nonsymlink(cur_p)
            _grant_owner_writable_nonsymlink(extra_p)
            try:
                extra_p.unlink()
            except OSError:
                pass
    existing_dir_paths = tuple(target_dir / d.replace("/", os.sep) for d in existing_dirs)
    for cur_root_s, dirs, _files in os.walk(str(target_dir), topdown=False, followlinks=False):
        cur_p = Path(cur_root_s)
        for d_name in dirs:
            d_p = cur_p / d_name
            rel_d = os.path.relpath(str(d_p), str(target_dir)).replace("\\", "/")
            if rel_d in existing_dirs:
                continue
            if _is_reparse_or_symlink(d_p):
                try:
                    _remove_core_path_safe(d_p)
                except OSError:
                    pass
                continue
            if _shares_physical_core_file(d_p, existing_dir_paths):
                continue
            try:
                if not os.listdir(d_p):
                    _grant_owner_writable_nonsymlink(d_p.parent)
                    _grant_owner_writable_nonsymlink(d_p)
                    os.rmdir(d_p)
            except OSError:
                pass


def _sync_core_dir_in_place_with_rollback(
    staging_dir: Path,
    target_dir: Path,
    backup_dir: Path,
) -> None:
    """入暫存、目標與備份目錄->拒連結備份後逐檔原子覆寫、清理多餘舊檔並於異常時完整回滾->回None或拋錯"""
    _assert_safe_local_path(staging_dir, allow_missing_leaf=False)
    _assert_safe_local_path(target_dir, allow_missing_leaf=False)
    _assert_safe_local_path(backup_dir, allow_missing_leaf=True)
    if (
        _is_reparse_or_symlink(staging_dir)
        or _is_reparse_or_symlink(target_dir)
        or _is_reparse_or_symlink(backup_dir)
    ):
        raise _BootstrapSecurityError(
            f"Refusing symlink or reparse directory during in-place core sync: {target_dir}"
        )
    if os.path.lexists(backup_dir):
        _remove_core_path_safe(backup_dir)

    sync_tok = uuid.uuid4().hex[:8]
    try:
        existing_rels, existing_dirs = _backup_existing_core_files(target_dir, backup_dir)
        try:
            staged_rels: set[str] = set()
            staged_dirs: set[str] = set()
            file_seq = 0
            for cur_root_s, s_dirs, s_files in os.walk(str(staging_dir), followlinks=False):
                cur_p = Path(cur_root_s)
                for d_name in s_dirs:
                    d_p = cur_p / d_name
                    if _is_reparse_or_symlink(d_p):
                        raise _BootstrapSecurityError(f"Refusing symlink directory in staged core: {d_p}")
                rel_dir = "" if cur_p == staging_dir else os.path.relpath(cur_root_s, str(staging_dir))
                if rel_dir:
                    staged_dirs.add(rel_dir.replace("\\", "/"))
                _ensure_core_subdir_clearing_files(target_dir, rel_dir)
                for fname in s_files:
                    src_p = cur_p / fname
                    if _is_reparse_or_symlink(src_p):
                        raise _BootstrapSecurityError(f"Refusing symlink file in staged core: {src_p}")
                    rel_item = os.path.join(rel_dir, fname) if rel_dir else fname
                    staged_rels.add(rel_item.replace("\\", "/"))
                    src_bytes = _read_nofollow_regular_bytes(src_p, _MAX_ZIP_TOTAL_BYTES)
                    dst_p = target_dir / rel_item
                    file_seq += 1
                    tmp_dst = dst_p.parent / f".yscb_tmp_{os.getpid()}_{sync_tok}_{file_seq}"
                    try:
                        _prepare_inplace_core_file_dest(dst_p)
                        _write_nofollow_core_bytes(tmp_dst, src_bytes, mode=_read_core_posix_exec_mode(src_p))
                        _replace_with_nt_retry(tmp_dst, dst_p)
                    finally:
                        if os.path.lexists(tmp_dst):
                            try:
                                tmp_dst.unlink()
                            except OSError:
                                pass

            staged_by_fold: dict[str, list[Path]] = {}
            for s_rel in staged_rels:
                staged_by_fold.setdefault(s_rel.casefold(), []).append(target_dir / s_rel.replace("/", os.sep))
            for cur_root_s, dirs, files in os.walk(str(target_dir), followlinks=False):
                cur_p = Path(cur_root_s)
                for d_name in dirs:
                    d_p = cur_p / d_name
                    if _is_reparse_or_symlink(d_p):
                        raise _BootstrapSecurityError(
                            f"Refusing symlink or reparse directory inside live core during prune: {d_p}"
                        )
                rel_dir = "" if cur_p == target_dir else os.path.relpath(cur_root_s, str(target_dir))
                for fname in files:
                    obs_p = cur_p / fname
                    if _is_reparse_or_symlink(obs_p):
                        raise _BootstrapSecurityError(
                            f"Refusing symlink or reparse file inside live core during prune: {obs_p}"
                        )
                    norm_rel = (os.path.join(rel_dir, fname) if rel_dir else fname).replace("\\", "/")
                    if norm_rel in staged_rels:
                        continue
                    peers = tuple(staged_by_fold.get(norm_rel.casefold(), ()))
                    if _shares_physical_core_file(obs_p, peers):
                        continue
                    _grant_owner_writable_nonsymlink(cur_p)
                    _grant_owner_writable_nonsymlink(obs_p)
                    obs_p.unlink()

            staged_dir_paths = tuple(target_dir / sd.replace("/", os.sep) for sd in staged_dirs)
            for cur_root_s, dirs, _files in os.walk(str(target_dir), topdown=False, followlinks=False):
                cur_p = Path(cur_root_s)
                for d_name in dirs:
                    d_p = cur_p / d_name
                    if _is_reparse_or_symlink(d_p):
                        raise _BootstrapSecurityError(
                            f"Refusing symlink or reparse directory inside live core during prune: {d_p}"
                        )
                    rel_d = os.path.relpath(str(d_p), str(target_dir)).replace("\\", "/")
                    if rel_d not in staged_dirs:
                        if _shares_physical_core_file(d_p, staged_dir_paths):
                            continue
                        try:
                            if not os.listdir(d_p):
                                _grant_owner_writable_nonsymlink(d_p.parent)
                                _grant_owner_writable_nonsymlink(d_p)
                                os.rmdir(d_p)
                        except OSError:
                            pass
        except BaseException:
            _restore_core_files_from_backup(target_dir, backup_dir, existing_rels, existing_dirs, sync_tok)
            raise
    finally:
        if os.path.lexists(backup_dir):
            _rmtree_safe(backup_dir, ignore_errors=True)


def _deploy_core_from_provider(
    host_dir: Path,
    yscb_root: Path,
    provider: str,
    *,
    pinned_version: Optional[str],
    ignore_sha256: bool = False,
) -> str:
    """入雙根、provider與釘選版號 -> 拉取core索引與歸檔、驗SHA256、安全解壓驗manifest、寫鏡像並原子替換.modules/core -> 回已部署版號字串。"""
    _assert_safe_local_path(yscb_root, allow_missing_leaf=True)
    idx_loc = _join_provider_subpath(provider, "core", "index.json")
    idx_bytes = _fetch_bytes_from_source(idx_loc, host_dir, _MAX_JSON_BYTES)
    try:
        idx_doc = _loads_strict_json(idx_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _BootstrapPayloadFormatError(f"Malformed core/index.json payload: {exc}") from exc
    if not isinstance(idx_doc, dict):
        raise _BootstrapPayloadFormatError("Invalid core/index.json: root must be a JSON object.")

    selected_ver, expected_sha, archive_names = _select_core_release_from_index(idx_doc, pinned_version)
    zip_bytes: Optional[bytes] = None
    archive_name = archive_names[0]
    zip_loc = _join_provider_subpath(provider, "core", archive_name)
    last_fetch_exc: Optional[BaseException] = None
    for cand_arc in archive_names:
        cand_loc = _join_provider_subpath(provider, "core", cand_arc)
        try:
            zip_bytes = _fetch_bytes_from_source(cand_loc, host_dir, _MAX_ZIP_BYTES)
            archive_name = cand_arc
            zip_loc = cand_loc
            break
        except (FileNotFoundError, HTTPError) as exc:
            if isinstance(exc, HTTPError) and exc.code != 404:
                raise
            last_fetch_exc = exc
            continue
    if zip_bytes is None:
        if last_fetch_exc is not None:
            raise last_fetch_exc
        raise RuntimeError(f"Core archive not found for version {selected_ver}.")
    actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()

    if not ignore_sha256:
        if expected_sha is None:
            sha_loc = f"{zip_loc}.sha256"
            try:
                sha_raw = _fetch_bytes_from_source(sha_loc, host_dir, 4096).decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise _BootstrapPayloadFormatError(f"Malformed core sha256 sidecar: {exc}") from exc
            expected_sha = sha_raw.split()[0].lower() if sha_raw else ""
        if not expected_sha or actual_sha != expected_sha.lower():
            raise _BootstrapNonFallbackError(
                f"SHA-256 mismatch for core {selected_ver}: expected {expected_sha!r}, got {actual_sha!r}"
            )

    modules_dir = yscb_root / ".modules"
    _assert_safe_local_path(modules_dir, allow_missing_leaf=True)
    modules_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = modules_dir / f".staging_core_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    backup_dir = modules_dir / f".backup_core_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    target_dir = modules_dir / "core"
    inner_tmp: Optional[Path] = None

    try:
        _validate_and_extract_zip(zip_bytes, staging_dir)
        mf_path = staging_dir / "manifest.json"
        if not mf_path.is_file():
            nested_core = staging_dir / "core"
            if (nested_core / "manifest.json").is_file():
                inner_tmp = modules_dir / f".inner_core_{os.getpid()}_{uuid.uuid4().hex[:8]}"
                _replace_with_nt_retry(nested_core, inner_tmp)
                _rmtree_safe(staging_dir)
                _replace_with_nt_retry(inner_tmp, staging_dir)
                inner_tmp = None
                mf_path = staging_dir / "manifest.json"
        if not mf_path.is_file():
            raise _BootstrapNonFallbackError("Extracted core archive is missing manifest.json.")
        if not _is_installed_core_healthy(staging_dir, selected_ver):
            raise _BootstrapNonFallbackError(f"Extracted core archive failed health or version check for {selected_ver}.")

        _deploy_configurable_templates(staging_dir, yscb_root)

        mirror_root = yscb_root / ".mirror"
        mirror_core_dir = mirror_root / "core"
        _assert_safe_local_path(mirror_core_dir, allow_missing_leaf=True)
        is_from_same_mirror = False
        if not provider.strip().lower().startswith(("http://", "https://", "file://")):
            prov_cand = Path(provider.strip())
            prov_resolved = (prov_cand if prov_cand.is_absolute() else (host_dir / prov_cand)).resolve()
            is_from_same_mirror = prov_resolved == mirror_root.resolve()
        if not is_from_same_mirror:
            _persist_verified_core_mirror(
                mirror_core_dir,
                idx_doc,
                selected_ver,
                archive_name,
                zip_bytes,
                actual_sha,
            )

        ep_probe = yscb_root / ".cache" / "daemon" / "daemon.json"
        _assert_safe_local_path(ep_probe, allow_missing_leaf=True)
        if ep_probe.is_file() and not _is_reparse_or_symlink(ep_probe):
            _try_stop_online_daemon_after_core_fix(yscb_root, staging_dir)

        synced_in_place = False
        if _is_reparse_or_symlink(target_dir):
            _rmtree_safe(target_dir)
        elif target_dir.exists():
            _assert_safe_local_path(target_dir)
            try:
                _replace_with_nt_retry(target_dir, backup_dir)
            except OSError as rename_err:
                if _is_handle_locked_core_dir_rename(rename_err, modules_dir, target_dir):
                    # Why: Windows 下目錄被進程控制代碼鎖定無法整夾重命名時，降級為同目錄逐檔原子覆寫並具異常完整回滾。
                    _sync_core_dir_in_place_with_rollback(staging_dir, target_dir, backup_dir)
                    synced_in_place = True
                else:
                    raise
        if not synced_in_place:
            try:
                _replace_with_nt_retry(staging_dir, target_dir)
            except BaseException:
                if backup_dir.exists() and not target_dir.exists():
                    _replace_with_nt_retry(backup_dir, target_dir)
                raise
    finally:
        if backup_dir.exists() and target_dir.exists():
            _rmtree_safe(backup_dir, ignore_errors=True)
        if inner_tmp is not None and inner_tmp.exists():
            _rmtree_safe(inner_tmp, ignore_errors=True)
        if staging_dir.exists():
            _rmtree_safe(staging_dir, ignore_errors=True)

    return selected_ver


def _load_host_configs(
    host_dir: Path,
    *,
    tolerate_corrupt: bool = False,
) -> tuple[Optional[dict[str, object]], Optional[dict[str, object]]]:
    """入host_dir與tolerate_corrupt旗標 -> 無連結讀取yscb.config.json與yscb.config.local.json，依旗標拋錯或容錯回None -> 回雙組態元組。"""
    try:
        base_cfg = _read_json_file(host_dir / HOST_CONFIG_FILENAME)
    except ValueError as exc:
        if not tolerate_corrupt:
            msg = str(exc)
            raise ValueError(msg if HOST_CONFIG_FILENAME in msg else f"{HOST_CONFIG_FILENAME}: {msg}") from exc
        base_cfg = None
    try:
        local_cfg = _read_json_file(host_dir / HOST_LOCAL_CONFIG_FILENAME)
    except ValueError as exc:
        if not tolerate_corrupt:
            msg = str(exc)
            raise ValueError(msg if HOST_LOCAL_CONFIG_FILENAME in msg else f"{HOST_LOCAL_CONFIG_FILENAME}: {msg}") from exc
        local_cfg = None
    return (base_cfg, local_cfg)


def _try_extract_safe_yscb_root_rel(
    cfg_doc: Optional[Mapping[str, object]],
    host_dir: Path,
    *,
    tolerate_invalid: bool,
) -> Optional[str]:
    """入選配組態映射、host_dir與容錯旗標 -> 提取純字串yscb_root並在容錯模式下驗證路徑無穿越無連結 -> 回路徑字串或None。"""
    if not isinstance(cfg_doc, Mapping) or "yscb_root" not in cfg_doc:
        return None
    raw_v = cfg_doc.get("yscb_root")
    if type(raw_v) is not str:
        return None
    cand = raw_v.strip()
    if not cand:
        return None
    if not tolerate_invalid:
        return cand
    try:
        _ = _resolve_yscb_root_path(host_dir, cand)
        return cand
    except (OSError, ValueError, RuntimeError):
        return None


def _sanitize_local_host_config_for_fix(
    latest_local: Optional[dict[str, object]],
    host_dir: Path,
    *,
    explicit_yscb_root_rel: Optional[str],
    explicit_provider: Optional[str] = None,
) -> dict[str, object]:
    """入既有local組態、host_dir與顯式覆寫參數 -> 於init --fix期間剔除損毀或已被覆寫之yscb_root與default_provider欄位 -> 回乾淨字典。"""
    if latest_local is None:
        return {}
    cleaned: dict[str, object] = {
        k: v for k, v in latest_local.items() if k in ("yscb_root", "default_provider")
    }
    if "yscb_root" in cleaned:
        if explicit_yscb_root_rel is not None or _try_extract_safe_yscb_root_rel(cleaned, host_dir, tolerate_invalid=True) is None:
            cleaned.pop("yscb_root", None)
    if "default_provider" in cleaned:
        raw_lp = cleaned["default_provider"]
        if (
            explicit_provider is not None
            or type(raw_lp) is not str
            or not raw_lp.strip()
            or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_lp)
        ):
            cleaned.pop("default_provider", None)
        else:
            try:
                cleaned["default_provider"] = _normalize_bootstrap_local_source(raw_lp, host_dir, host_dir)
            except (OSError, ValueError, RuntimeError):
                cleaned.pop("default_provider", None)
    return cleaned


def _extract_config_str_field(
    cfg_doc: Optional[Mapping[str, object]],
    key: str,
    *,
    label: str,
    tolerate_invalid: bool = False,
) -> str:
    """入選配組態映射、鍵名、標籤與容錯旗標 -> 提取修剪純字串欄位，非字串時依容錯旗標回空字串或拋型別錯 -> 回str。"""
    if not isinstance(cfg_doc, Mapping) or key not in cfg_doc:
        return ""
    raw_v = cfg_doc[key]
    if raw_v is None:
        return ""
    if type(raw_v) is str:
        return raw_v.strip()
    if tolerate_invalid:
        return ""
    raise _BootstrapConfigTypeError(
        f"Configuration field '{label}' must be a string or null, got {type(raw_v).__name__}."
    )


def _extract_core_install_record(
    base_cfg: Optional[Mapping[str, object]],
    *,
    tolerate_invalid: bool = False,
) -> Optional[Mapping[str, object]]:
    """入選配基底組態與容錯旗標 -> 驗證並提取installed_modules.core物件映射 -> 回Mapping或None，型別損毀拋錯。"""
    if not isinstance(base_cfg, Mapping) or "installed_modules" not in base_cfg:
        return None
    raw_im = base_cfg["installed_modules"]
    if raw_im is None:
        return None
    if not isinstance(raw_im, Mapping):
        if tolerate_invalid:
            return None
        raise _BootstrapConfigTypeError("Configuration field 'installed_modules' must be a JSON object.")
    if "core" not in raw_im or raw_im["core"] is None:
        return None
    raw_core = raw_im["core"]
    if not isinstance(raw_core, Mapping):
        if tolerate_invalid:
            return None
        raise _BootstrapConfigTypeError("Configuration field 'installed_modules.core' must be a JSON object.")
    return raw_core


def _extract_strict_yscb_root_rel(
    base_cfg: Optional[Mapping[str, object]],
    local_cfg: Optional[Mapping[str, object]],
) -> str:
    """入基底與本地組態映射 -> 按local優先於base提取非空純字串yscb_root，未設回預設'.yscb' -> 回路徑字串或拋ValueError。"""
    for cfg_src in (local_cfg, base_cfg):
        if isinstance(cfg_src, Mapping) and "yscb_root" in cfg_src:
            raw_v = cfg_src["yscb_root"]
            if type(raw_v) is not str or not raw_v.strip():
                raise ValueError("Configuration field 'yscb_root' must be a non-empty string.")
            return raw_v.strip()
    return DEFAULT_YSCB_ROOT_REL


def _resolve_yscb_root_path(host_dir: Path, raw_yscb_root: str) -> Path:
    """入host_dir與原始yscb_root字串 -> 攔截半限定磁碟機、父目錄穿越與symlink後解析最終絕對路徑 -> 回安全Path。"""
    cand = Path(raw_yscb_root.strip() or DEFAULT_YSCB_ROOT_REL)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative yscb_root: {raw_yscb_root!r}")
    if not cand.is_absolute() and any(seg == ".." or ":" in seg for seg in cand.parts):
        raise _BootstrapSecurityError(f"Refusing parent-traversing relative yscb_root: {raw_yscb_root!r}")
    raw_target = cand if cand.is_absolute() else (host_dir / cand)
    _assert_safe_local_path(raw_target, allow_missing_leaf=True)
    resolved = raw_target.resolve()
    _assert_safe_local_path(resolved, allow_missing_leaf=True)
    return resolved


def _normalize_bootstrap_local_source(raw_source: str, host_dir: Path, caller_cwd: Path) -> str:
    """入原始來源字串、host_dir與caller_cwd -> 分流驗證HTTP/HTTPS、本地file://或無連結檔案系統路徑並正規化 -> 回標準來源字串。"""
    clean = raw_source.strip()
    if not clean:
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean):
        raise _BootstrapSecurityError(f"Control characters forbidden in bootstrap source: {raw_source!r}")
    lower = clean.lower()
    if lower.startswith(("http://", "https://")):
        _validate_http_url(clean)
        return clean
    if lower.startswith("file://"):
        parsed_u = urlparse(clean)
        if (parsed_u.netloc or "").lower() not in ("", "localhost", "127.0.0.1", "[::1]"):
            raise _BootstrapSecurityError(f"Refusing non-local file:// authority '{parsed_u.netloc}': {clean}")
        if parsed_u.params or parsed_u.query or parsed_u.fragment:
            raise _BootstrapNonFallbackError(f"Malformed file:// URL with query/fragment: {clean}")
        raw_u_path = parsed_u.path
        if os.name == "nt":
            if raw_u_path.startswith("//"):
                raise _BootstrapSecurityError(f"Refusing UNC file:// path in bootstrapper: {clean}")
            dec_u_path = unquote(raw_u_path)
            if (
                "\x00" in dec_u_path
                or "|" in dec_u_path
                or re.match(r"^/[A-Za-z]:/", dec_u_path) is None
                or ":" in dec_u_path[3:]
            ):
                raise _BootstrapSecurityError(f"Invalid Windows drive file:// path in bootstrapper: {clean}")
            raw_u_path = re.sub(r"^/([A-Za-z])%3[Aa]/", r"/\1:/", raw_u_path)
        elif raw_u_path.startswith("//"):
            raw_u_path = "/" + raw_u_path.lstrip("/")
        local_u_p = Path(urllib.request.url2pathname(raw_u_path))
        if not local_u_p.is_absolute():
            raise _BootstrapSecurityError(f"Refusing non-absolute file:// URL path: {clean}")
        _assert_safe_local_path(local_u_p, allow_missing_leaf=True)
        _assert_safe_local_path(local_u_p.resolve(), allow_missing_leaf=True)
        return clean
    cand = Path(clean)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative bootstrap source: {clean}")
    if cand.is_absolute():
        _assert_safe_local_path(cand, allow_missing_leaf=True)
        _assert_safe_local_path(cand.resolve(), allow_missing_leaf=True)
        return clean
    if caller_cwd == host_dir:
        cand_from_host = host_dir / cand
        _assert_safe_local_path(cand_from_host, allow_missing_leaf=True)
        _assert_safe_local_path(cand_from_host.resolve(), allow_missing_leaf=True)
        return clean
    cand_from_cwd = caller_cwd / cand
    _assert_safe_local_path(cand_from_cwd, allow_missing_leaf=True)
    resolved_src = cand_from_cwd.resolve()
    _assert_safe_local_path(resolved_src, allow_missing_leaf=True)
    try:
        rel_inside = resolved_src.relative_to(host_dir).as_posix()
        return f"./{rel_inside}" if rel_inside != "." else "./"
    except ValueError:
        return str(resolved_src)


_ISOLATED_DAEMON_STOP_SNIPPET: Final[str] = (
    "from pathlib import Path; import sys; "
    "from core.execution.daemon import DaemonStopControl, query_daemon_control; "
    "from core.execution.rpc import FrameKind, probe_daemon_endpoint; "
    "from core.foundation import DataclassCodec, HostPath; "
    "r = HostPath(Path(sys.argv[1])); c = HostPath(Path(sys.argv[1]) / '.cache'); "
    "p = DataclassCodec.encode_object(DaemonStopControl(force=False, core_handoff=False)); "
    "(query_daemon_control(c, r, FrameKind.CONTROL_STOP, p, timeout_ms=3000) "
    "if probe_daemon_endpoint(c, r) is not None else None)"
)


def _is_pid_alive_bootstrap(pid: int) -> bool:
    """入整數PID -> 於Windows經OpenProcess/WaitForSingleObject或於POSIX經kill(pid,0)探測進程存活 -> 存活回True，否則回False。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_proc = kernel32.OpenProcess
        open_proc.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        open_proc.restype = wintypes.HANDLE
        wait_single = kernel32.WaitForSingleObject
        wait_single.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        wait_single.restype = wintypes.DWORD
        close_h = kernel32.CloseHandle
        close_h.argtypes = (wintypes.HANDLE,)
        close_h.restype = wintypes.BOOL
        handle = open_proc(0x00100000 | 0x00001000, False, pid)
        if not handle:
            return int(ctypes.get_last_error()) == 5
        try:
            wait_rc = wait_single(handle, 0)
            return int(wait_rc) == 0x00000102
        finally:
            close_h(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _remove_stale_daemon_endpoint_if_safe(ep_file: Path) -> None:
    """入端點檔Path -> 驗證路徑無symlink後安全移除殘留之過期daemon.json -> 回None。"""
    _assert_safe_local_path(ep_file, allow_missing_leaf=True)
    if os.path.lexists(ep_file) and not _is_reparse_or_symlink(ep_file):
        try:
            ep_file.unlink(missing_ok=True)
        except OSError:
            pass


def _try_stop_online_daemon_after_core_fix(yscb_root: Path, verified_core_dir: Optional[Path] = None) -> None:
    """入yscb_root與選配已驗證core目錄 -> 若線上Daemon存活則以乾淨環境衍生子進程執行daemon stop並清理失聯端點檔 -> 回None。"""
    ep_file = yscb_root / ".cache" / "daemon" / "daemon.json"
    _assert_safe_local_path(ep_file, allow_missing_leaf=True)
    if not ep_file.is_file() or _is_reparse_or_symlink(ep_file):
        return
    old_pid = 0
    try:
        ep_doc = _read_json_file(ep_file)
        if isinstance(ep_doc, Mapping) and type(ep_doc.get("pid")) is int:
            old_pid = int(ep_doc["pid"])
    except _BootstrapNonFallbackError:
        raise
    except (OSError, ValueError, RuntimeError):
        old_pid = 0
    if old_pid <= 0 or not _is_pid_alive_bootstrap(old_pid):
        _remove_stale_daemon_endpoint_if_safe(ep_file)
        return
    eff_core = verified_core_dir if verified_core_dir is not None else (yscb_root / ".modules" / "core")
    if not eff_core.is_dir() or _is_reparse_or_symlink(eff_core):
        return
    sub_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    sub_env["PYTHONPATH"] = str(eff_core.resolve())
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONIOENCODING"] = "utf-8"
    sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
    sub_env["PYTHONNOUSERSITE"] = "1"
    sub_env["PYTHONSAFEPATH"] = "1"
    safe_path_flags = ("-P",) if sys.version_info >= (3, 11) else ()
    win_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        _ = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-s",
                *safe_path_flags,
                "-c",
                _ISOLATED_DAEMON_STOP_SNIPPET,
                str(yscb_root),
            ],
            cwd=str(yscb_root),
            stdin=subprocess.DEVNULL,
            env=sub_env,
            capture_output=True,
            timeout=5.0,
            check=False,
            creationflags=win_flags,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    wait_deadline = time.monotonic() + 4.0
    while time.monotonic() < wait_deadline:
        ep_gone = not os.path.lexists(ep_file)
        pid_gone = old_pid <= 0 or not _is_pid_alive_bootstrap(old_pid)
        if pid_gone:
            if not ep_gone:
                _remove_stale_daemon_endpoint_if_safe(ep_file)
            break
        time.sleep(0.025)


def _handle_init(
    argv: Sequence[str],
    host_dir: Path,
    caller_cwd: Path,
    *,
    json_mode: bool = False,
) -> int:
    """入init子命令argv、host_dir、caller_cwd與json_mode -> 解析參數、取installer獨占鎖部署或修復core並原子寫入宿主組態 -> 回退出碼int。"""
    provider_arg: Optional[str] = None
    yscb_root_rel: Optional[str] = None
    fix_mode = False
    ignore_sha = False
    allow_mutation = False
    cli_offline = False

    idx = 0
    while idx < len(argv):
        tok = argv[idx]
        if tok == "--":
            if idx + 1 < len(argv):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg=f"Unexpected positional argument for 'yscb init': {argv[idx + 1]}",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            break
        if tok in ("-h", "--help"):
            return _emit_bootstrap_help(
                "Usage: yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--offline] [--fix] [--ignore-sha256] [--allow-bootstrap-mutation]\n",
                ["init"],
                json_mode=json_mode,
            )
        if tok in ("--json", "--cold", "--profile", "--profile-mem"):
            idx += 1
            continue
        if tok == "--approve" or tok.startswith("--approve="):
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg="Bootstrap primitive 'yscb init' uses '--allow-bootstrap-mutation' instead of '--approve'.",
                error_code="security_gated",
                remediation="Re-run with '--allow-bootstrap-mutation' after explicit human approval.",
                exit_code=4,
            )
        matched_off, off_val = _parse_offline_cli_token(tok)
        if matched_off:
            if off_val is None:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg=f"Invalid boolean literal for '--offline=': {tok.split('=', 1)[1]!r}",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            cli_offline = off_val
            idx += 1
            continue
        if tok == "--fix":
            fix_mode = True
            idx += 1
            continue
        if tok == "--ignore-sha256":
            ignore_sha = True
            idx += 1
            continue
        if tok == "--allow-bootstrap-mutation":
            allow_mutation = True
            idx += 1
            continue
        if tok.startswith("--provider="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--provider' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            provider_arg = val
            idx += 1
            continue
        if tok == "--provider":
            if idx + 1 >= len(argv) or not argv[idx + 1].strip() or argv[idx + 1].strip().startswith("-"):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--provider' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            provider_arg = argv[idx + 1].strip()
            idx += 2
            continue
        if tok.startswith("--yscb-root="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--yscb-root' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            yscb_root_rel = val
            idx += 1
            continue
        if tok == "--yscb-root":
            if idx + 1 >= len(argv) or not argv[idx + 1].strip() or argv[idx + 1].strip().startswith("-"):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--yscb-root' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            yscb_root_rel = argv[idx + 1].strip()
            idx += 2
            continue
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unknown option for 'yscb init': {tok}",
            error_code="codec_validation_failed",
            exit_code=2,
        )

    if fix_mode:
        gate_rc = _check_bootstrap_mutation_gate(
            "yscb init --fix",
            allow_mutation=allow_mutation,
            json_mode=json_mode,
            host_dir=host_dir,
            yscb_root_override=yscb_root_rel,
        )
        if gate_rc is not None:
            return gate_rc

    cfg_path = host_dir / HOST_CONFIG_FILENAME
    try:
        existing, local_cfg = _load_host_configs(host_dir, tolerate_corrupt=fix_mode)
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unsafe host configuration path: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Error reading host configuration: {exc}",
            error_code="config_invalid",
            exit_code=1,
        )

    if ignore_sha and not fix_mode:
        gate_sha_rc = _check_bootstrap_mutation_gate(
            "yscb init --ignore-sha256",
            allow_mutation=allow_mutation,
            json_mode=json_mode,
            host_dir=host_dir,
            yscb_root_override=yscb_root_rel,
        )
        if gate_sha_rc is not None:
            return gate_sha_rc

    if (existing is not None or local_cfg is not None) and not fix_mode and (
        provider_arg is not None or yscb_root_rel is not None or ignore_sha
    ):
        gate_rc = _check_bootstrap_mutation_gate(
            "yscb init (overwrite existing workspace)",
            allow_mutation=allow_mutation,
            json_mode=json_mode,
            host_dir=host_dir,
            yscb_root_override=yscb_root_rel,
        )
        if gate_rc is not None:
            return gate_rc

    if not fix_mode and (existing is not None or local_cfg is not None):
        try:
            if yscb_root_rel is None:
                _ = _extract_strict_yscb_root_rel(existing, local_cfg)
            _ = _extract_config_str_field(existing, "default_provider", label="default_provider")
            _ = _extract_config_str_field(local_cfg, "default_provider", label="local.default_provider")
            chk_core_rec = _extract_core_install_record(existing)
            _ = _extract_config_str_field(chk_core_rec, "version", label="installed_modules.core.version")
            _ = _extract_config_str_field(chk_core_rec, "provider", label="installed_modules.core.provider")
        except ValueError as exc:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Invalid host configuration: {exc}",
                error_code="config_invalid",
                exit_code=1,
            )

    if existing is not None and not fix_mode and provider_arg is None and yscb_root_rel is None:
        try:
            raw_root = _extract_strict_yscb_root_rel(existing, local_cfg)
            yscb_root = _resolve_yscb_root_path(host_dir, raw_root)
            core_rec_chk = _extract_core_install_record(existing)
            pinned_chk = _extract_config_str_field(core_rec_chk, "version", label="installed_modules.core.version")
            local_prov_chk = _extract_config_str_field(local_cfg, "default_provider", label="local.default_provider")
            core_prov_chk = _extract_config_str_field(core_rec_chk, "provider", label="installed_modules.core.provider")
            base_prov_chk = _extract_config_str_field(existing, "default_provider", label="default_provider")
        except _BootstrapSecurityError as exc:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Unsafe workspace root: {exc}",
                error_code="security_gated",
                exit_code=4,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Unsafe workspace root: {exc}",
                error_code="config_invalid",
                exit_code=1,
            )
        prov_chk = local_prov_chk or core_prov_chk or base_prov_chk
        existing_core_dir = yscb_root / ".modules" / "core"
        if pinned_chk and prov_chk and _is_installed_core_healthy(existing_core_dir, pinned_chk):
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=True,
                human_msg=f"Workspace already initialized at {yscb_root} (pass --fix to repair).",
                value={"yscb_root": str(yscb_root), "already_initialized": True},
                exit_code=0,
            )
        if not prov_chk:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=(
                    f"Existing {HOST_CONFIG_FILENAME} is missing a valid provider for 'core'. "
                    "Pass '--fix' or '--provider=<url_or_path>' to repair."
                ),
                error_code="config_invalid",
                remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'.",
                exit_code=1,
            )
        pinned_valid = False
        if pinned_chk:
            try:
                _ = _parse_semver4(pinned_chk)
                pinned_valid = True
            except ValueError:
                pinned_valid = False
        if not pinned_valid:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=(
                    f"Existing {HOST_CONFIG_FILENAME} is missing a valid pinned SemVer4 version for 'core'. "
                    "Pass '--fix' to repair."
                ),
                error_code="config_invalid",
                remediation="Run 'python yscb.py init --fix'.",
                exit_code=1,
            )

    persisted_root_rel = (
        yscb_root_rel
        or _try_extract_safe_yscb_root_rel(existing, host_dir, tolerate_invalid=fix_mode)
        or DEFAULT_YSCB_ROOT_REL
    )
    eff_root_rel = (
        yscb_root_rel
        or _try_extract_safe_yscb_root_rel(local_cfg, host_dir, tolerate_invalid=fix_mode)
        or persisted_root_rel
    )
    norm_provider_arg: Optional[str] = None
    if provider_arg is not None:
        try:
            norm_provider_arg = _normalize_bootstrap_local_source(provider_arg, host_dir, caller_cwd)
        except _BootstrapSecurityError as exc:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Unsafe provider path '{provider_arg}': {exc}",
                error_code="security_gated",
                exit_code=4,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Invalid provider '{provider_arg}': {exc}",
                error_code="package_integrity_error",
                exit_code=1,
            )
    offline_active = cli_offline or _is_boot_offline_env()

    def _sanitize_provider_for_fix(raw_prov: str) -> str:
        if not raw_prov:
            return ""
        if not fix_mode:
            return raw_prov
        try:
            return _normalize_bootstrap_local_source(raw_prov, host_dir, host_dir)
        except (OSError, ValueError, RuntimeError):
            return ""

    def _compute_init_providers(
        base_doc: Optional[Mapping[str, object]],
        loc_doc: Optional[Mapping[str, object]],
    ) -> tuple[str, str, str]:
        base_dflt = _sanitize_provider_for_fix(
            _extract_config_str_field(
                base_doc,
                "default_provider",
                label="default_provider",
                tolerate_invalid=fix_mode,
            )
        )
        raw_c_d = _extract_core_install_record(base_doc, tolerate_invalid=fix_mode)
        core_prov = _sanitize_provider_for_fix(
            _extract_config_str_field(
                raw_c_d,
                "provider",
                label="installed_modules.core.provider",
                tolerate_invalid=fix_mode,
            )
        )
        loc_dflt = _sanitize_provider_for_fix(
            _extract_config_str_field(
                loc_doc,
                "default_provider",
                label="local.default_provider",
                tolerate_invalid=fix_mode,
            )
        )
        allow_fallback = (base_doc is None) or fix_mode
        fallback_url = DEFAULT_PROVIDER_URL if allow_fallback else ""
        top_persisted = norm_provider_arg or base_dflt or core_prov or fallback_url
        core_persisted = norm_provider_arg or core_prov or base_dflt or fallback_url
        fetch_eff = norm_provider_arg or loc_dflt or core_prov or base_dflt or fallback_url
        return (top_persisted, core_persisted, fetch_eff)

    def _resolve_existing_workspace_root_opt(
        base_doc: Optional[Mapping[str, object]],
        loc_doc: Optional[Mapping[str, object]],
    ) -> Optional[Path]:
        prev_rel = (
            _try_extract_safe_yscb_root_rel(loc_doc, host_dir, tolerate_invalid=True)
            or _try_extract_safe_yscb_root_rel(base_doc, host_dir, tolerate_invalid=True)
        )
        if not prev_rel:
            return None
        try:
            return _resolve_yscb_root_path(host_dir, prev_rel)
        except (OSError, ValueError, RuntimeError):
            return None

    try:
        yscb_root = _resolve_yscb_root_path(host_dir, eff_root_rel)
        init_prev_root = _resolve_existing_workspace_root_opt(existing, local_cfg)
        lock_roots: list[Path] = [yscb_root]
        if init_prev_root is not None and init_prev_root != yscb_root:
            lock_roots.append(init_prev_root)
        for _lock_attempt in range(3):
            locked_norm_set = {os.path.normcase(str(p)) for p in lock_roots}
            with _bootstrap_exclusive_locks(lock_roots):
                latest_existing, latest_local = _load_host_configs(host_dir, tolerate_corrupt=fix_mode)
                sanitized_local: dict[str, object] = {}
                eff_local_for_init: Optional[Mapping[str, object]] = latest_local
                if fix_mode:
                    sanitized_local = _sanitize_local_host_config_for_fix(
                        latest_local,
                        host_dir,
                        explicit_yscb_root_rel=yscb_root_rel,
                        explicit_provider=norm_provider_arg,
                    )
                    eff_local_for_init = sanitized_local
                persisted_root_rel = (
                    yscb_root_rel
                    or _try_extract_safe_yscb_root_rel(latest_existing, host_dir, tolerate_invalid=fix_mode)
                    or DEFAULT_YSCB_ROOT_REL
                )
                locked_eff_root_rel = (
                    yscb_root_rel
                    or _try_extract_safe_yscb_root_rel(eff_local_for_init, host_dir, tolerate_invalid=fix_mode)
                    or persisted_root_rel
                )
                locked_yscb_root = _resolve_yscb_root_path(host_dir, locked_eff_root_rel)
                latest_prev_root = _resolve_existing_workspace_root_opt(latest_existing, latest_local)
                needed_roots: list[Path] = [locked_yscb_root]
                if latest_prev_root is not None and latest_prev_root != locked_yscb_root:
                    needed_roots.append(latest_prev_root)
                if not all(os.path.normcase(str(p)) in locked_norm_set for p in needed_roots):
                    if _lock_attempt < 2:
                        yscb_root = locked_yscb_root
                        lock_roots = needed_roots
                        continue
                    raise RuntimeError(
                        "Workspace yscb_root changed concurrently during bootstrap lock acquisition; retry command."
                    )
                yscb_root = locked_yscb_root
                # Why: 鎖外預檢後可能遭並發行程搶先初始化或更新安全組態，必須於排他鎖內針對最新狀態重驗突變閘門與欄位型別。
                if fix_mode:
                    locked_fix_rc = _check_bootstrap_mutation_gate(
                        "yscb init --fix",
                        allow_mutation=allow_mutation,
                        json_mode=json_mode,
                        host_dir=host_dir,
                        yscb_root_override=yscb_root_rel,
                    )
                    if locked_fix_rc is not None:
                        return locked_fix_rc
                if ignore_sha and not fix_mode:
                    locked_sha_rc = _check_bootstrap_mutation_gate(
                        "yscb init --ignore-sha256",
                        allow_mutation=allow_mutation,
                        json_mode=json_mode,
                        host_dir=host_dir,
                        yscb_root_override=yscb_root_rel,
                    )
                    if locked_sha_rc is not None:
                        return locked_sha_rc
                if (latest_existing is not None or latest_local is not None) and not fix_mode and (
                    provider_arg is not None or yscb_root_rel is not None or ignore_sha
                ):
                    locked_gate_rc = _check_bootstrap_mutation_gate(
                        "yscb init (overwrite existing workspace)",
                        allow_mutation=allow_mutation,
                        json_mode=json_mode,
                        host_dir=host_dir,
                        yscb_root_override=yscb_root_rel,
                    )
                    if locked_gate_rc is not None:
                        return locked_gate_rc
                if not fix_mode and (latest_existing is not None or latest_local is not None):
                    try:
                        if yscb_root_rel is None:
                            _ = _extract_strict_yscb_root_rel(latest_existing, latest_local)
                        _ = _extract_config_str_field(latest_existing, "default_provider", label="default_provider")
                        _ = _extract_config_str_field(latest_local, "default_provider", label="local.default_provider")
                        lk_chk_core = _extract_core_install_record(latest_existing)
                        _ = _extract_config_str_field(lk_chk_core, "version", label="installed_modules.core.version")
                        _ = _extract_config_str_field(lk_chk_core, "provider", label="installed_modules.core.provider")
                    except ValueError as exc:
                        return _emit_bootstrap_result(
                            json_mode=json_mode,
                            ok=False,
                            human_msg=f"Invalid host configuration: {exc}",
                            error_code="config_invalid",
                            exit_code=1,
                        )
                persisted_provider, persisted_core_provider, eff_provider = _compute_init_providers(
                    latest_existing,
                    eff_local_for_init,
                )
                pinned_core_ver: Optional[str] = None
                if not fix_mode and latest_existing is not None:
                    raw_inst_lk = latest_existing.get("installed_modules")
                    raw_core_lk = raw_inst_lk.get("core") if isinstance(raw_inst_lk, Mapping) else None
                    if isinstance(raw_core_lk, Mapping) and type(raw_core_lk.get("version")) is str:
                        cand_ver = str(raw_core_lk["version"]).strip()
                        if cand_ver:
                            pinned_core_ver = cand_ver
                    if not eff_provider:
                        return _emit_bootstrap_result(
                            json_mode=json_mode,
                            ok=False,
                            human_msg=(
                                f"Existing {HOST_CONFIG_FILENAME} is missing a valid provider for 'core'. "
                                "Pass '--fix' or '--provider=<url_or_path>' to repair."
                            ),
                            error_code="config_invalid",
                            remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'.",
                            exit_code=1,
                        )
                    if provider_arg is None and yscb_root_rel is None:
                        lk_pinned_ok = False
                        if pinned_core_ver is not None:
                            try:
                                _ = _parse_semver4(pinned_core_ver)
                                lk_pinned_ok = True
                            except ValueError:
                                lk_pinned_ok = False
                        if not lk_pinned_ok:
                            return _emit_bootstrap_result(
                                json_mode=json_mode,
                                ok=False,
                                human_msg=(
                                    f"Existing {HOST_CONFIG_FILENAME} is missing a valid pinned SemVer4 version for 'core'. "
                                    "Pass '--fix' to repair."
                                ),
                                error_code="config_invalid",
                                remediation="Run 'python yscb.py init --fix'.",
                                exit_code=1,
                            )
                    if (
                        provider_arg is None
                        and yscb_root_rel is None
                        and pinned_core_ver is not None
                        and _is_installed_core_healthy(yscb_root / ".modules" / "core", pinned_core_ver)
                    ):
                        return _emit_bootstrap_result(
                            json_mode=json_mode,
                            ok=True,
                            human_msg=f"Workspace already initialized at {yscb_root} (pass --fix to repair).",
                            value={"yscb_root": str(yscb_root), "already_initialized": True},
                            exit_code=0,
                        )
                mirror_root = yscb_root / ".mirror"
                mirror_idx_file = mirror_root / "core" / "index.json"
                _assert_safe_local_path(mirror_idx_file, allow_missing_leaf=True)
                has_safe_mirror = mirror_idx_file.is_file() and not _is_reparse_or_symlink(mirror_idx_file)
                deploy_provider = eff_provider
                if offline_active and eff_provider.lower().startswith(("http://", "https://")):
                    if provider_arg is None and has_safe_mirror:
                        deploy_provider = str(mirror_root)
                    else:
                        return _emit_bootstrap_result(
                            json_mode=json_mode,
                            ok=False,
                            human_msg=f"Offline mode is active; refusing remote provider '{eff_provider}'.",
                            error_code="transport_lost",
                            exit_code=1,
                        )
                eff_pin_for_init = None if fix_mode else pinned_core_ver
                try:
                    deployed_ver = _deploy_core_from_provider(
                        host_dir,
                        yscb_root,
                        deploy_provider,
                        pinned_version=eff_pin_for_init,
                        ignore_sha256=ignore_sha,
                    )
                except (_BootstrapNonFallbackError, zipfile.BadZipFile):
                    raise
                except _BootstrapPayloadFormatError as fmt_exc:
                    if provider_arg is None and has_safe_mirror and deploy_provider != str(mirror_root):
                        deployed_ver = _deploy_core_from_provider(
                            host_dir,
                            yscb_root,
                            str(mirror_root),
                            pinned_version=eff_pin_for_init,
                            ignore_sha256=ignore_sha,
                        )
                    else:
                        raise fmt_exc
                except (OSError, RuntimeError, HTTPError, URLError, HTTPException) as primary_exc:
                    if provider_arg is None and has_safe_mirror and deploy_provider != str(mirror_root):
                        deployed_ver = _deploy_core_from_provider(
                            host_dir,
                            yscb_root,
                            str(mirror_root),
                            pinned_version=eff_pin_for_init,
                            ignore_sha256=ignore_sha,
                        )
                    else:
                        raise primary_exc
                core_proj_cfg = yscb_root / "config" / "core" / "config.project.json"
                _assert_safe_local_path(core_proj_cfg, allow_missing_leaf=True)
                rewrite_core_proj = not core_proj_cfg.exists()
                preserved_proj_doc: Optional[dict[str, object]] = None
                if not rewrite_core_proj and fix_mode:
                    try:
                        proj_doc = _read_json_file(core_proj_cfg)
                    except ValueError:
                        proj_doc = None
                    if not isinstance(proj_doc, dict):
                        rewrite_core_proj = True
                    elif "project_root" not in proj_doc:
                        preserved_proj_doc = dict(proj_doc)
                        rewrite_core_proj = True
                    else:
                        raw_pr = proj_doc["project_root"]
                        if raw_pr is not None and (
                            type(raw_pr) is not str
                            or not raw_pr.strip()
                            or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_pr)
                        ):
                            preserved_proj_doc = dict(proj_doc)
                            rewrite_core_proj = True
                if rewrite_core_proj:
                    next_proj_doc = dict(preserved_proj_doc) if preserved_proj_doc is not None else {}
                    next_proj_doc["project_root"] = "./"
                    _atomic_write_json(core_proj_cfg, next_proj_doc)
                if latest_existing is not None and fix_mode:
                    out_doc: dict[str, object] = {
                        k: v
                        for k, v in latest_existing.items()
                        if k in ("yscb_root", "default_provider", "installed_modules")
                    }
                else:
                    out_doc = dict(latest_existing) if latest_existing is not None else {}
                out_doc["yscb_root"] = persisted_root_rel
                out_doc["default_provider"] = persisted_provider
                inst_raw = out_doc.get("installed_modules")
                inst_map: dict[str, object] = {}
                if isinstance(inst_raw, dict):
                    for mod_k, mod_v in inst_raw.items():
                        if not fix_mode:
                            inst_map[mod_k] = mod_v
                        elif (
                            type(mod_k) is str
                            and mod_k == mod_k.strip()
                            and mod_k != "core"
                            and mod_k not in _BOOT_RESERVED_NON_MODULE_IDS
                            and _BOOT_MODULE_ID_RE.fullmatch(mod_k) is not None
                            and isinstance(mod_v, dict)
                            and all(
                                type(mod_v.get(req_f)) is str
                                and str(mod_v[req_f]).strip()
                                and not any(ord(c) < 0x20 or ord(c) == 0x7F for c in str(mod_v[req_f]))
                                for req_f in ("version", "provider", "installed_at")
                            )
                        ):
                            try:
                                parsed_mv = _parse_semver4(str(mod_v["version"]).strip())
                            except ValueError:
                                continue
                            clean_mod_prov = _sanitize_provider_for_fix(str(mod_v["provider"]).strip())
                            if not clean_mod_prov:
                                continue
                            inst_map[mod_k] = {
                                "version": parsed_mv.canonical_str(),
                                "provider": clean_mod_prov,
                                "installed_at": str(mod_v["installed_at"]).strip(),
                            }
                inst_map["core"] = {
                    "version": deployed_ver,
                    "provider": persisted_core_provider,
                    "installed_at": _utc_now_iso(),
                }
                out_doc["installed_modules"] = inst_map
                _atomic_write_json(cfg_path, out_doc)
                local_cfg_path = host_dir / HOST_LOCAL_CONFIG_FILENAME
                if fix_mode and os.path.lexists(local_cfg_path):
                    _assert_safe_local_path(local_cfg_path)
                    if latest_local is None or sanitized_local != latest_local:
                        _atomic_write_json(local_cfg_path, sanitized_local, explicit_mode=0o600)
                break
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Security violation initializing workspace: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except _BootstrapConfigTypeError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Invalid host configuration: {exc}",
            error_code="config_invalid",
            exit_code=1,
        )
    except (HTTPError, URLError, HTTPException, TimeoutError, ConnectionError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Network transport error initializing workspace: {exc}",
            error_code="transport_lost",
            exit_code=1,
        )
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Error initializing workspace: {exc}",
            error_code="package_integrity_error",
            exit_code=1,
        )

    return _emit_bootstrap_result(
        json_mode=json_mode,
        ok=True,
        human_msg=f"Initialized YS-Codebase workspace at {yscb_root} with core {deployed_ver}.",
        value={
            "yscb_root": str(yscb_root),
            "core_version": deployed_ver,
            "already_initialized": False,
        },
        exit_code=0,
    )


def _handle_self_update(
    argv: Sequence[str],
    host_dir: Path,
    caller_cwd: Path,
    script_path: Path,
    *,
    json_mode: bool = False,
) -> int:
    """入self-update子命令argv、雙目錄、腳本路徑與json_mode -> 驗證審批與離線限制、拉取驗雜湊與AST語法後原子替換yscb.py -> 回退出碼int。"""
    target_url = DEFAULT_SELF_UPDATE_URL
    expected_sha: Optional[str] = None
    ignore_sha = False
    allow_mutation = False
    cli_offline = False

    idx = 0
    while idx < len(argv):
        tok = argv[idx]
        if tok == "--":
            if idx + 1 < len(argv):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg=f"Unexpected positional argument for 'yscb self-update': {argv[idx + 1]}",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            break
        if tok in ("-h", "--help"):
            return _emit_bootstrap_help(
                "Usage: yscb self-update [--url=<url_or_path>] [--sha256=<hex>] [--offline] [--ignore-sha256] [--allow-bootstrap-mutation]\n",
                ["self-update"],
                json_mode=json_mode,
            )
        if tok in ("--json", "--cold", "--profile", "--profile-mem"):
            idx += 1
            continue
        matched_off, off_val = _parse_offline_cli_token(tok)
        if matched_off:
            if off_val is None:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg=f"Invalid boolean literal for '--offline=': {tok.split('=', 1)[1]!r}",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            cli_offline = off_val
            idx += 1
            continue
        if tok == "--approve" or tok.startswith("--approve="):
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg="Bootstrap primitive 'yscb self-update' uses '--allow-bootstrap-mutation' instead of '--approve'.",
                error_code="security_gated",
                remediation="Re-run with '--allow-bootstrap-mutation' after explicit human approval.",
                exit_code=4,
            )
        if tok == "--ignore-sha256":
            ignore_sha = True
            idx += 1
            continue
        if tok == "--allow-bootstrap-mutation":
            allow_mutation = True
            idx += 1
            continue
        if tok.startswith("--url="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--url' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            target_url = val
            idx += 1
            continue
        if tok == "--url":
            if idx + 1 >= len(argv) or not argv[idx + 1].strip() or argv[idx + 1].strip().startswith("-"):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--url' requires a non-empty value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            target_url = argv[idx + 1].strip()
            idx += 2
            continue
        if tok.startswith("--sha256="):
            val = tok.split("=", 1)[1].strip().lower()
            if not val:
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--sha256' requires a non-empty hex value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            expected_sha = val
            idx += 1
            continue
        if tok == "--sha256":
            if idx + 1 >= len(argv) or not argv[idx + 1].strip() or argv[idx + 1].strip().startswith("-"):
                return _emit_bootstrap_result(
                    json_mode=json_mode,
                    ok=False,
                    human_msg="Option '--sha256' requires a non-empty hex value.",
                    error_code="codec_validation_failed",
                    exit_code=2,
                )
            expected_sha = argv[idx + 1].strip().lower()
            idx += 2
            continue
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unknown option for 'yscb self-update': {tok}",
            error_code="codec_validation_failed",
            exit_code=2,
        )

    script_host_dir = script_path.parent.resolve()
    gate_rc = _check_bootstrap_mutation_gate(
        "yscb self-update",
        allow_mutation=allow_mutation,
        json_mode=json_mode,
        host_dir=script_host_dir,
    )
    if gate_rc is not None:
        return gate_rc
    if host_dir.resolve() != script_host_dir:
        alt_gate_rc = _check_bootstrap_mutation_gate(
            "yscb self-update",
            allow_mutation=allow_mutation,
            json_mode=json_mode,
            host_dir=host_dir,
        )
        if alt_gate_rc is not None:
            return alt_gate_rc

    offline_active = cli_offline or _is_boot_offline_env()
    try:
        eff_target_url = _normalize_bootstrap_local_source(target_url, host_dir, caller_cwd)
        if offline_active and eff_target_url.lower().startswith(("http://", "https://")):
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=f"Offline mode is active; refusing remote self-update URL '{eff_target_url}'.",
                error_code="transport_lost",
                exit_code=1,
            )
        script_bytes = _fetch_bytes_from_source(eff_target_url, host_dir, 4 * 1024 * 1024)
        if not ignore_sha:
            if expected_sha is None:
                sha_raw = _fetch_bytes_from_source(f"{eff_target_url}.sha256", host_dir, 4096).decode("utf-8").strip()
                expected_sha = sha_raw.split()[0].lower() if sha_raw else ""
            actual_sha = hashlib.sha256(script_bytes).hexdigest().lower()
            if not expected_sha or actual_sha != expected_sha:
                raise RuntimeError(
                    f"SHA-256 verification failed for yscb.py: expected {expected_sha!r}, got {actual_sha!r}"
                )
        src_text = script_bytes.decode("utf-8")
        parsed_ast = ast.parse(src_text, filename="yscb.py")
        has_main = any(isinstance(n, ast.FunctionDef) and n.name == "main" for n in parsed_ast.body)
        if not has_main:
            raise RuntimeError("Downloaded yscb.py failed structural AST validation (missing main()).")
        lock_root: Optional[Path] = None
        for cand_hd in (script_host_dir, host_dir.resolve()):
            try:
                b_cfg, l_cfg = _load_host_configs(cand_hd, tolerate_corrupt=True)
                if isinstance(b_cfg, Mapping):
                    cand_r = _resolve_yscb_root_path(cand_hd, _extract_strict_yscb_root_rel(b_cfg, l_cfg))
                    if cand_r.is_dir() and not _is_reparse_or_symlink(cand_r):
                        lock_root = cand_r
                        break
            except (OSError, ValueError, RuntimeError):
                continue
        if lock_root is not None:
            with _bootstrap_exclusive_lock(lock_root):
                _atomic_write_bytes(script_path, script_bytes)
        else:
            _atomic_write_bytes(script_path, script_bytes)
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Self-update blocked by security policy: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except (HTTPError, URLError, HTTPException, TimeoutError, ConnectionError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Self-update network error: {exc}",
            error_code="transport_lost",
            exit_code=1,
        )
    except (OSError, ValueError, SyntaxError, RuntimeError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Self-update failed: {exc}",
            error_code="package_integrity_error",
            exit_code=1,
        )

    return _emit_bootstrap_result(
        json_mode=json_mode,
        ok=True,
        human_msg=f"Updated launcher script at {script_path}.",
        value={"script_path": str(script_path), "updated": True},
        exit_code=0,
    )


def _is_installed_core_healthy(core_dir: Path, expected_ver: str) -> bool:
    """入core安裝目錄與預期版號 -> 無連結核驗manifest版號及foundation/surface必要套件結構齊備 -> 完好回True，否則回False。"""
    try:
        _assert_safe_local_path(core_dir, allow_missing_leaf=True)
    except RuntimeError:
        return False
    if _is_reparse_or_symlink(core_dir):
        return False
    mf_path = core_dir / "manifest.json"
    pkg_dir = core_dir / "core"
    pkg_init = pkg_dir / "__init__.py"
    idx_path = core_dir / "tasks.index.json"
    required_sub_dirs = (
        pkg_dir / "foundation",
        pkg_dir / "surface",
        pkg_dir / "surface" / "cli",
        pkg_dir / "surface" / "bootstrap",
    )
    required_sub_inits = tuple(d / "__init__.py" for d in required_sub_dirs)
    if (
        _is_reparse_or_symlink(mf_path)
        or _is_reparse_or_symlink(pkg_dir)
        or _is_reparse_or_symlink(pkg_init)
        or any(_is_reparse_or_symlink(d) for d in required_sub_dirs)
        or any(_is_reparse_or_symlink(f) for f in required_sub_inits)
        or (os.path.lexists(idx_path) and _is_reparse_or_symlink(idx_path))
    ):
        return False
    if not mf_path.is_file() or not pkg_init.is_file() or not all(f.is_file() for f in required_sub_inits):
        return False
    try:
        mf_doc = _read_json_file(mf_path)
    except (OSError, ValueError, RuntimeError):
        return False
    if mf_doc is None:
        return False
    raw_mf_id = mf_doc.get("id")
    raw_mf_ver = mf_doc.get("version")
    if type(raw_mf_id) is not str or raw_mf_id.strip() != "core":
        return False
    if type(raw_mf_ver) is not str or not raw_mf_ver.strip():
        return False
    disk_ver = raw_mf_ver.strip()
    try:
        exp_sv = _parse_semver4(expected_ver)
        dsk_sv = _parse_semver4(disk_ver)
    except ValueError:
        return False
    if exp_sv == dsk_sv:
        return True
    if exp_sv.is_build and dsk_sv.is_build and exp_sv.triple == dsk_sv.triple:
        return True
    return False


def _parse_offline_cli_token(tok: str) -> tuple[bool, Optional[bool]]:
    """入單一CLI旗標字串 -> 解析--offline/--no-offline/--offline=<bool>語法（無I/O） -> 回(是否匹配, 布林值或None)。"""
    tok_low = tok.lower()
    if tok_low == "--offline":
        return (True, True)
    if tok_low == "--no-offline":
        return (True, False)
    if tok_low.startswith("--offline="):
        raw_v = tok.split("=", 1)[1].strip().lower()
        if raw_v in _TRUTHY_OFFLINE_VALUES:
            return (True, True)
        if raw_v in ("0", "false", "no", "off"):
            return (True, False)
        return (True, None)
    return (False, None)


def _has_cli_offline_flag(
    args: Sequence[str],
    boot_root: Optional[_BootCliNode] = None,
) -> bool:
    """入argv與選配啟動命令樹 -> 掃描非選項值Token依最後出現之offline旗標決定離線狀態 -> 回bool。"""
    state = False
    for tok in _iter_non_value_bootstrap_tokens(args, boot_root):
        matched, val = _parse_offline_cli_token(tok)
        if matched and val is not None:
            state = val
    return state


# Why: 微內核載入前強制核驗釘選版號與目錄完整性，缺失時持跨進程鎖由鏡像或來源確定性自癒，拒絕盲猜版號。
def _ensure_deterministic_core_present(
    host_dir: Path,
    base_cfg: Mapping[str, object],
    local_cfg: Optional[Mapping[str, object]],
    yscb_root: Path,
    *,
    cli_offline: bool = False,
    json_mode: bool = False,
) -> tuple[Optional[Path], int]:
    """入host_dir、雙組態、yscb_root與離線/JSON旗標 -> 核驗已安裝core健康度，缺失時持鎖依優先序由來源或本地鏡像自動復原 -> 回(core路徑, 退出碼)。"""
    try:
        core_rec = _extract_core_install_record(base_cfg)
        if core_rec is None:
            rc = _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=(
                    "Error: yscb.config.json is missing installed_modules['core']. "
                    "Refusing to guess core version; run 'python yscb.py init --fix'."
                ),
                error_code="config_invalid",
                remediation="Run 'python yscb.py init --fix'.",
                exit_code=1,
            )
            return (None, rc)
        pinned_ver = _extract_config_str_field(core_rec, "version", label="installed_modules.core.version")
        local_provider = _extract_config_str_field(local_cfg, "default_provider", label="local.default_provider")
        persisted_provider = (
            _extract_config_str_field(core_rec, "provider", label="installed_modules.core.provider")
            or _extract_config_str_field(base_cfg, "default_provider", label="default_provider")
        )
    except _BootstrapConfigTypeError as exc:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Invalid host configuration: {exc}",
            error_code="config_invalid",
            remediation="Run 'python yscb.py init --fix'.",
            exit_code=1,
        )
        return (None, rc)
    eff_provider = local_provider or persisted_provider

    core_dir = yscb_root / ".modules" / "core"
    if pinned_ver and _is_installed_core_healthy(core_dir, pinned_ver):
        return (yscb_root, 0)

    mirror_root = yscb_root / ".mirror"
    has_mirror_index = _has_safe_mirror_core_index(mirror_root)
    offline_active = cli_offline or _is_boot_offline_env()
    if offline_active and eff_provider.strip().lower().startswith(("http://", "https://")):
        if has_mirror_index:
            eff_provider = str(mirror_root)
        else:
            rc = _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg=(
                    f"Error: Offline mode is active and '.mirror/core/index.json' is missing; "
                    f"refusing remote provider '{eff_provider}'."
                ),
                error_code="transport_lost",
                remediation="Disable offline mode or populate '.mirror/core/'.",
                exit_code=1,
            )
            return (None, rc)

    if not pinned_ver or not eff_provider:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=(
                "Error: Missing deterministic 'version' or 'provider' for 'core' in yscb.config.json. "
                "Run 'python yscb.py init --fix --provider=<url_or_path>' to repair."
            ),
            error_code="config_invalid",
            remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'.",
            exit_code=1,
        )
        return (None, rc)

    try:
        for _lock_attempt in range(3):
            with _bootstrap_exclusive_lock(yscb_root):
                refreshed_base, refreshed_local = _load_host_configs(host_dir)
                if refreshed_base is None:
                    rc = _emit_bootstrap_result(
                        json_mode=json_mode,
                        ok=False,
                        human_msg=(
                            f"Workspace configuration {HOST_CONFIG_FILENAME} was removed during bootstrap; "
                            "run 'python yscb.py init' first."
                        ),
                        error_code="config_invalid",
                        remediation="Run 'python yscb.py init' first.",
                        exit_code=1,
                    )
                    return (None, rc)
                locked_root_rel = _extract_strict_yscb_root_rel(refreshed_base, refreshed_local)
                locked_yscb_root = _resolve_yscb_root_path(host_dir, locked_root_rel)
                if locked_yscb_root != yscb_root:
                    if _lock_attempt < 2:
                        yscb_root = locked_yscb_root
                        core_dir = yscb_root / ".modules" / "core"
                        mirror_root = yscb_root / ".mirror"
                        continue
                    raise RuntimeError(
                        "Workspace yscb_root changed concurrently during bootstrap lock acquisition; retry command."
                    )
                core_dir = yscb_root / ".modules" / "core"
                mirror_root = yscb_root / ".mirror"

                ref_core = _extract_core_install_record(refreshed_base)
                if ref_core is None:
                    rc = _emit_bootstrap_result(
                        json_mode=json_mode,
                        ok=False,
                        human_msg=(
                            "Error: yscb.config.json is missing installed_modules['core']. "
                            "Refusing to guess core version; run 'python yscb.py init --fix'."
                        ),
                        error_code="config_invalid",
                        remediation="Run 'python yscb.py init --fix'.",
                        exit_code=1,
                    )
                    return (None, rc)
                pinned_ver = _extract_config_str_field(ref_core, "version", label="installed_modules.core.version")
                persisted_provider = (
                    _extract_config_str_field(ref_core, "provider", label="installed_modules.core.provider")
                    or _extract_config_str_field(refreshed_base, "default_provider", label="default_provider")
                )
                ref_local_prov = _extract_config_str_field(
                    refreshed_local,
                    "default_provider",
                    label="local.default_provider",
                )
                eff_provider = ref_local_prov or persisted_provider
                if pinned_ver and _is_installed_core_healthy(core_dir, pinned_ver):
                    return (yscb_root, 0)
                has_mirror_now = _has_safe_mirror_core_index(mirror_root)
                if offline_active and eff_provider.strip().lower().startswith(("http://", "https://")):
                    if has_mirror_now:
                        eff_provider = str(mirror_root)
                    else:
                        rc = _emit_bootstrap_result(
                            json_mode=json_mode,
                            ok=False,
                            human_msg=(
                                f"Error: Offline mode is active and '.mirror/core/index.json' is missing; "
                                f"refusing remote provider '{eff_provider}'."
                            ),
                            error_code="transport_lost",
                            remediation="Disable offline mode or populate '.mirror/core/'.",
                            exit_code=1,
                        )
                        return (None, rc)
                if not pinned_ver or not eff_provider:
                    rc = _emit_bootstrap_result(
                        json_mode=json_mode,
                        ok=False,
                        human_msg=(
                            "Error: Missing deterministic 'version' or 'provider' for 'core' in yscb.config.json. "
                            "Run 'python yscb.py init --fix --provider=<url_or_path>' to repair."
                        ),
                        error_code="config_invalid",
                        remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'.",
                        exit_code=1,
                    )
                    return (None, rc)
                try:
                    restored_ver = _deploy_core_from_provider(
                        host_dir,
                        yscb_root,
                        eff_provider,
                        pinned_version=pinned_ver,
                        ignore_sha256=False,
                    )
                except (_BootstrapNonFallbackError, zipfile.BadZipFile):
                    raise
                except _BootstrapPayloadFormatError as fmt_exc:
                    is_remote_http = eff_provider.strip().lower().startswith(("http://", "https://"))
                    if is_remote_http and has_mirror_now and eff_provider != str(mirror_root):
                        restored_ver = _deploy_core_from_provider(
                            host_dir,
                            yscb_root,
                            str(mirror_root),
                            pinned_version=pinned_ver,
                            ignore_sha256=False,
                        )
                    else:
                        raise fmt_exc
                except (OSError, RuntimeError, HTTPError, URLError, HTTPException) as primary_exc:
                    if has_mirror_now and eff_provider != str(mirror_root):
                        restored_ver = _deploy_core_from_provider(
                            host_dir,
                            yscb_root,
                            str(mirror_root),
                            pinned_version=pinned_ver,
                            ignore_sha256=False,
                        )
                    else:
                        raise primary_exc
                if _parse_semver4(restored_ver) != _parse_semver4(pinned_ver):
                    cfg_path = host_dir / HOST_CONFIG_FILENAME
                    base_doc = _read_json_file(cfg_path)
                    if not isinstance(base_doc, dict):
                        raise _BootstrapConfigTypeError(f"Missing or invalid {HOST_CONFIG_FILENAME} during version pin update.")
                    raw_im = base_doc.get("installed_modules")
                    im_dict: dict[str, object] = dict(raw_im) if isinstance(raw_im, dict) else {}
                    prev_core = im_dict.get("core")
                    updated_core: dict[str, object] = dict(prev_core) if isinstance(prev_core, dict) else {}
                    updated_core["version"] = restored_ver
                    if persisted_provider and "provider" not in updated_core:
                        updated_core["provider"] = persisted_provider
                    updated_core["installed_at"] = _utc_now_iso()
                    im_dict["core"] = updated_core
                    base_doc["installed_modules"] = im_dict
                    _atomic_write_json(cfg_path, base_doc)
                break
        return (yscb_root, 0)
    except _BootstrapSecurityError as exc:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Security violation restoring '.modules/core': {exc}",
            error_code="security_gated",
            remediation="Inspect workspace symlinks and provider URL security.",
            exit_code=4,
        )
        return (None, rc)
    except _BootstrapConfigTypeError as exc:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Invalid host configuration: {exc}",
            error_code="config_invalid",
            remediation="Run 'python yscb.py init --fix'.",
            exit_code=1,
        )
        return (None, rc)
    except (HTTPError, URLError, HTTPException, TimeoutError, ConnectionError) as exc:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=(
                f"Network error restoring missing '.modules/core' ({pinned_ver}) from configured provider '{eff_provider}': {exc}\n"
                "Remediation: Check network/mirror availability or run 'python yscb.py init --fix'."
            ),
            error_code="transport_lost",
            remediation="Check network/mirror availability or run 'python yscb.py init --fix'.",
            exit_code=1,
        )
        return (None, rc)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        rc = _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=(
                f"Error restoring missing '.modules/core' ({pinned_ver}) from configured provider '{eff_provider}': {exc}\n"
                "Remediation: Check network/mirror availability or run 'python yscb.py init --fix'."
            ),
            error_code="package_integrity_error",
            remediation="Check network/mirror availability or run 'python yscb.py init --fix'.",
            exit_code=1,
        )
        return (None, rc)


def _delegate_to_microkernel(
    argv: Sequence[str],
    host_dir: Path,
    yscb_root: Path,
    caller_cwd: Path,
    script_path: Path,
    *,
    json_mode: bool = False,
    boot_start_ns: Optional[int] = None,
) -> int:
    """入argv、雙根、cwd、腳本路徑與啟動時間 -> 淨化sys.path載入.modules/core微內核、注入惰性會話工廠並轉發cli.main -> 回退出碼int。"""
    core_dir = yscb_root / ".modules" / "core"
    try:
        init_py = core_dir / "core" / "__init__.py"
        _assert_safe_local_path(init_py, allow_missing_leaf=False)
        if not init_py.is_file() or _is_reparse_or_symlink(init_py):
            raise _BootstrapNonFallbackError(f"Missing or non-regular microkernel __init__.py: {init_py}")
        idx_file = core_dir / "tasks.index.json"
        if os.path.lexists(idx_file) and _is_reparse_or_symlink(idx_file):
            raise _BootstrapSecurityError(f"Refusing symlinked tasks.index.json: {idx_file}")

        core_mod_root = str(core_dir.resolve())
        if os.environ.get("_YSCB_TEST_SANDBOX", "").strip().lower() not in ("1", "true", "yes", "on"):
            script_parent_norm = os.path.normcase(str(script_path.parent.resolve()))
            core_root_norm = os.path.normcase(core_mod_root)
            cleaned_sys_path: list[str] = []
            for entry_p in sys.path:
                if entry_p == "":
                    continue
                try:
                    entry_norm = os.path.normcase(str(Path(entry_p).resolve()))
                except OSError:
                    entry_norm = os.path.normcase(entry_p)
                if entry_norm == script_parent_norm and entry_norm != core_root_norm:
                    continue
                cleaned_sys_path.append(entry_p)
            sys.path[:] = cleaned_sys_path
        if sys.path[:1] != [core_mod_root]:
            if core_mod_root in sys.path:
                sys.path.remove(core_mod_root)
            sys.path.insert(0, core_mod_root)

        from core.foundation import HostPath
        from core.surface.cli import main as microkernel_cli_main, register_cli_kernel_factory

        script_hp = HostPath(script_path)
        host_hp = HostPath(host_dir)
        root_hp = HostPath(yscb_root)
        cwd_hp = HostPath(caller_cwd)
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unsafe microkernel path in '{core_dir}': {exc}",
            error_code="security_gated",
            remediation="Run 'python yscb.py init --fix' to repair.",
            exit_code=4,
        )
    except (OSError, ValueError, RuntimeError, ImportError, SyntaxError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=(
                f"Corrupted or unsafe microkernel installation in '{core_dir}': {exc}\n"
                "Run 'python yscb.py init --fix' to repair."
            ),
            error_code="package_integrity_error",
            remediation="Run 'python yscb.py init --fix' to repair.",
            exit_code=1,
        )

    def _lazy_open_kernel_session(h_dir: HostPath, y_root: HostPath, force_cold: bool):
        from core.surface.bootstrap import WorkspaceKernelFactory

        return WorkspaceKernelFactory.open_cli_session(
            h_dir,
            y_root,
            force_cold,
            yscb_script_path=script_hp,
        )

    def _lazy_builtin_indices():
        from core.surface.bootstrap import WorkspaceKernelFactory

        return WorkspaceKernelFactory.builtin_cli_indices()

    register_cli_kernel_factory(
        _lazy_open_kernel_session,
        builtin_indices_fn=_lazy_builtin_indices,
    )

    return int(
        microkernel_cli_main(
            list(argv),
            host_dir=host_hp,
            yscb_root=root_hp,
            caller_cwd=cwd_hp,
            kernel_factory=_lazy_open_kernel_session,
            boot_start_ns=boot_start_ns,
        )
    )


_BOOT_PRIMITIVE_PREFIX_FLAGS: Final[frozenset[str]] = frozenset(
    {"--provider", "--yscb-root", "--url", "--sha256", "--approve"}
)


def _try_load_workspace_boot_cli_tree(candidate_host_dir: Optional[Path]) -> _BootCliNode:
    """入候選host_dir -> 植入內建啟動命令樹並無連結嘗試載入工作區已安裝模組tasks.index.json擴充選項認知 -> 回根_BootCliNode。"""
    root = _seed_builtin_boot_cli_tree()
    if candidate_host_dir is None or _has_boot_lone_surrogate(str(candidate_host_dir)):
        return root
    try:
        _assert_safe_local_path(candidate_host_dir, allow_missing_leaf=False)
        resolved_hd = candidate_host_dir.resolve()
        _assert_safe_local_path(resolved_hd, allow_missing_leaf=False)
        if not resolved_hd.is_dir():
            return root
        base_cfg, local_cfg = _load_host_configs(resolved_hd, tolerate_corrupt=True)
        if not isinstance(base_cfg, Mapping):
            return root
        raw_root = _extract_strict_yscb_root_rel(base_cfg, local_cfg)
        yscb_root = _resolve_yscb_root_path(resolved_hd, raw_root)
        modules_dir = yscb_root / ".modules"
        if not modules_dir.is_dir() or _is_reparse_or_symlink(modules_dir):
            return root
        inst_map = base_cfg.get("installed_modules")
        mod_names: list[str] = ["core"]
        if isinstance(inst_map, Mapping):
            for mk in sorted(k for k in inst_map.keys() if type(k) is str and k != "core"):
                mod_names.append(mk)
    except (OSError, ValueError, RuntimeError):
        return root

    reserved_roots: set[str] = {"init", "self-update", *root.children.keys(), *root.alias_to_child.keys()}
    for mod_name in mod_names:
        if not mod_name or "/" in mod_name or "\\" in mod_name or ".." in mod_name:
            continue
        mod_dir = modules_dir / mod_name
        idx_file = mod_dir / "tasks.index.json"
        try:
            if not mod_dir.is_dir() or _is_reparse_or_symlink(mod_dir) or _is_reparse_or_symlink(idx_file):
                continue
            idx_doc = _read_json_file(idx_file)
        except (OSError, ValueError, RuntimeError):
            continue
        if not isinstance(idx_doc, Mapping):
            continue
        is_core = mod_name == "core"
        raw_tasks = idx_doc.get("tasks")
        if not isinstance(raw_tasks, list):
            continue
        if is_core:
            mount_node = root
        else:
            if mod_name in reserved_roots:
                continue
            mount_node = root.children.get(mod_name)
            if mount_node is None:
                mount_node = _BootCliNode()
                root.children[mod_name] = mount_node
            raw_mod_aliases = idx_doc.get("module_aliases")
            if isinstance(raw_mod_aliases, list):
                for ma in raw_mod_aliases:
                    if type(ma) is str and ma and ma not in reserved_roots and ma not in root.children and ma not in root.alias_to_child:
                        root.alias_to_child[ma] = mod_name
        for t_doc in raw_tasks:
            if not isinstance(t_doc, Mapping) or t_doc.get("exposure") != "cli_and_sdk":
                continue
            raw_cp = t_doc.get("command_path")
            if not isinstance(raw_cp, list) or not all(type(s) is str and s for s in raw_cp):
                continue
            opts_map: dict[str, str] = {}
            raw_opts = t_doc.get("options")
            if isinstance(raw_opts, list):
                for o_doc in raw_opts:
                    if not isinstance(o_doc, Mapping):
                        continue
                    ln = o_doc.get("long_name")
                    tp = o_doc.get("type") if "type" in o_doc else o_doc.get("type_name")
                    sh = o_doc.get("short")
                    if type(ln) is str and ln and type(tp) is str and tp:
                        opts_map[f"--{ln}"] = tp
                    if type(sh) is str and sh and type(tp) is str and tp:
                        opts_map[f"-{sh}"] = tp
            if not raw_cp:
                if not is_core:
                    mount_node.opt_types.update(opts_map)
                continue
            cur = mount_node
            for s_idx, seg in enumerate(raw_cp):
                ch_node = cur.children.get(seg)
                if ch_node is None:
                    ch_node = _BootCliNode()
                    cur.children[seg] = ch_node
                if s_idx == len(raw_cp) - 1:
                    ch_node.opt_types.update(opts_map)
                    raw_als = t_doc.get("aliases")
                    if isinstance(raw_als, list):
                        for al in raw_als:
                            if type(al) is str and al and al not in cur.children and al not in cur.alias_to_child:
                                if not (cur is root and not is_core and al in reserved_roots):
                                    cur.alias_to_child[al] = seg
                cur = ch_node
        if is_core:
            reserved_roots.update(root.children.keys())
            reserved_roots.update(root.alias_to_child.keys())
    return root


def _probe_boot_cli_tree_for_argv(
    raw_args: Sequence[str],
    *,
    host_dir_override: Optional[Path],
    script_path: Path,
) -> _BootCliNode:
    """入原始argv、選配host_dir覆寫與腳本路徑 -> 預掃描--host-dir或向上探索宿主目錄以載入對應啟動命令樹 -> 回_BootCliNode。"""
    if host_dir_override is not None:
        return _try_load_workspace_boot_cli_tree(host_dir_override)
    dd_idx = list(raw_args).index("--") if "--" in raw_args else len(raw_args)
    pre_dd = list(raw_args[:dd_idx])
    candidates: list[Path] = []
    i = 0
    while i < len(pre_dd):
        tok = pre_dd[i]
        low = tok.lower()
        if low.startswith("--host-dir="):
            v = tok.split("=", 1)[1].strip()
            if v and not _has_boot_lone_surrogate(v):
                candidates.append(Path(v))
            i += 1
            continue
        if low == "--host-dir" and i + 1 < len(pre_dd):
            v = pre_dd[i + 1].strip()
            if v and not v.startswith("-") and not _has_boot_lone_surrogate(v):
                candidates.append(Path(v))
                i += 2
                continue
        i += 1
    if candidates:
        for cand_p in candidates:
            try:
                _assert_safe_local_path(cand_p, allow_missing_leaf=False)
                cfg_p = cand_p / HOST_CONFIG_FILENAME
                if not _is_reparse_or_symlink(cfg_p) and stat.S_ISREG(os.lstat(str(cfg_p)).st_mode):
                    return _try_load_workspace_boot_cli_tree(cand_p)
            except (OSError, ValueError, RuntimeError):
                continue
        return _try_load_workspace_boot_cli_tree(candidates[0])
    env_hd = os.environ.get("_YSCB_HOST_DIR", "").strip()
    if env_hd and not _has_boot_lone_surrogate(env_hd):
        return _try_load_workspace_boot_cli_tree(Path(env_hd))
    return _try_load_workspace_boot_cli_tree(script_path.parent)


def _has_safe_mirror_core_index(mirror_root: Path) -> bool:
    """入鏡像根目錄 -> 無連結檢查mirror/core/index.json存在且為常規檔案 -> 完好回True，否則回False。"""
    mirror_core = mirror_root / "core"
    mirror_idx = mirror_core / "index.json"
    if (
        _is_reparse_or_symlink(mirror_root)
        or _is_reparse_or_symlink(mirror_core)
        or _is_reparse_or_symlink(mirror_idx)
    ):
        return False
    try:
        st = os.lstat(str(mirror_idx))
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def _has_later_cfg_value_token(tokens: Sequence[str], start_idx: int) -> bool:
    """入Token序列與起始索引 -> 檢查config set後續位置是否仍存在實際設定值Token以防誤吃--host-dir -> 回bool。"""
    j = start_idx
    while j < len(tokens):
        cand = tokens[j]
        low = cand.lower()
        if cand in ("-h", "--help", "--json", "--cold", "--profile", "--profile-mem", "--local", "--no-local") or low.startswith("--approve="):
            j += 1
            continue
        if low == "--approve":
            j += 2
            continue
        return True
    return False


def _extract_host_dir_flag(
    args: Sequence[str],
    boot_root: Optional[_BootCliNode] = None,
) -> tuple[Optional[str], list[str]]:
    """入原始argv與選配啟動命令樹 -> 上下文感知精確剝離--host-dir及其路徑值並攔截缺值或重複衝突 -> 回(覆寫路徑或None, 淨化參數串列)。"""
    root = boot_root if boot_root is not None else _seed_builtin_boot_cli_tree()
    raw_list = list(args)
    dd_idx = raw_list.index("--") if "--" in raw_list else len(raw_list)
    pre_dd = raw_list[:dd_idx]
    post_dd = raw_list[dd_idx:]
    found_host: Optional[str] = None
    cleaned: list[str] = []
    cur = root
    in_cmd_prefix = True
    cfg_pos_count = 0
    idx = 0
    while idx < len(pre_dd):
        tok = pre_dd[idx]
        low = tok.lower()
        is_hd_eq = low.startswith("--host-dir=")
        is_hd_sp = low == "--host-dir"
        if (
            cur.is_cfg_set
            and cfg_pos_count == 2
            and tok not in ("-h", "--help", "--json", "--cold", "--profile", "--profile-mem", "--local", "--no-local")
            and not low.startswith("--approve")
        ):
            if not (is_hd_eq or is_hd_sp):
                cleaned.append(tok)
                cfg_pos_count += 1
                idx += 1
                continue
            after_hd_idx = (idx + 1) if is_hd_eq else (idx + 2)
            if found_host is not None and not _has_later_cfg_value_token(pre_dd, after_hd_idx):
                cleaned.append(tok)
                cfg_pos_count += 1
                idx += 1
                continue

        if is_hd_eq:
            val = tok.split("=", 1)[1].strip()
            if not val:
                raise RuntimeError("Global '--host-dir' option requires a non-empty directory path.")
            if found_host is not None:
                raise RuntimeError("Duplicate '--host-dir' option is not allowed.")
            found_host = val
            idx += 1
            continue
        if is_hd_sp:
            if idx + 1 >= len(pre_dd) or not pre_dd[idx + 1].strip() or pre_dd[idx + 1].strip().startswith("-"):
                raise RuntimeError("Missing or empty value for global '--host-dir' option.")
            if found_host is not None:
                raise RuntimeError("Duplicate '--host-dir' option is not allowed.")
            found_host = pre_dd[idx + 1].strip()
            idx += 2
            continue
        opt_tp = _lookup_boot_value_option_type(tok, cur)
        if opt_tp is not None:
            cleaned.append(tok)
            if idx + 1 < len(pre_dd):
                nxt_cand = pre_dd[idx + 1]
                nxt_low = nxt_cand.lower()
                is_nxt_hd = nxt_low == "--host-dir" or nxt_low.startswith("--host-dir=")
                if is_nxt_hd:
                    can_consume_literal_hd = (
                        opt_tp in ("str", "list[str]")
                        and nxt_low.startswith("--host-dir=")
                        and (found_host is not None or any(t.lower() == "--host-dir" or t.lower().startswith("--host-dir=") for t in pre_dd[idx + 2 :]))
                    )
                    if not can_consume_literal_hd:
                        raise RuntimeError(f"Option '{tok}' requires a value before '{nxt_cand}'.")
                elif opt_tp == "approve" and nxt_cand.strip().startswith("-"):
                    idx += 1
                    continue
                elif nxt_cand in cur.opt_types or (
                    nxt_cand.startswith("--no-")
                    and f"--{nxt_cand[5:]}" in cur.opt_types
                    and cur.opt_types[f"--{nxt_cand[5:]}"] == "bool"
                ):
                    idx += 1
                    continue
                elif opt_tp not in ("str", "list[str]") and nxt_cand.startswith("-"):
                    idx += 1
                    continue
                cleaned.append(nxt_cand)
                idx += 2
                continue
            idx += 1
            continue
        if in_cmd_prefix:
            if tok.startswith("-"):
                if tok not in ("-h", "--help", "--json", "--cold", "--profile", "--profile-mem", "--offline", "--no-offline") and not low.startswith(("--approve=", "--offline=")):
                    in_cmd_prefix = False
                cleaned.append(tok)
                idx += 1
                continue
            canon_seg = tok if tok in cur.children else cur.alias_to_child.get(tok, tok)
            if canon_seg in cur.children:
                cur = cur.children[canon_seg]
                cleaned.append(tok)
                idx += 1
                continue
            in_cmd_prefix = False
        if not tok.startswith("-") and cur.is_cfg_set:
            cfg_pos_count += 1
        cleaned.append(tok)
        idx += 1
    return (found_host, [*cleaned, *post_dd])


def _extract_bootstrap_primitive(args: Sequence[str]) -> tuple[Optional[str], list[str]]:
    """入淨化後參數序列 -> 跳過前置旗標判定首個子命令是否為init或self-update啟動器原語 -> 回(原語名或None, 子參數串列)。"""
    dd_idx = list(args).index("--") if "--" in args else len(args)
    pre_dd = list(args[:dd_idx])
    i = 0
    while i < len(pre_dd):
        tok = pre_dd[i]
        tok_low = tok.lower()
        if tok_low in _BOOT_PRIMITIVE_PREFIX_FLAGS:
            if i + 1 < len(pre_dd) and not pre_dd[i + 1].startswith("-") and pre_dd[i + 1] not in ("init", "self-update"):
                i += 2
                continue
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if tok in ("init", "self-update"):
            sub_args = [*pre_dd[:i], *pre_dd[i + 1 :], *list(args[dd_idx:])]
            return (tok, sub_args)
        return (None, [])
    return (None, [])


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    host_dir_override: Optional[Path] = None,
) -> int:
    """入選配argv與host_dir_override -> 統一執行UTF-8流重設、孤立代理與中斷防護、啟動器原語分流及微內核CLI委派 -> 回進程退出碼int。"""
    json_mode = False
    try:
        boot_start_ns = time.perf_counter_ns()
        _reconfigure_utf8_standard_streams()
        raw_args = [str(a) for a in (argv if argv is not None else sys.argv[1:])]
        dd_pos = raw_args.index("--") if "--" in raw_args else len(raw_args)
        json_mode = "--json" in raw_args[:dd_pos]
        boot_tree = _probe_boot_cli_tree_for_argv(
            raw_args,
            host_dir_override=host_dir_override,
            script_path=Path(__file__),
        )
        json_mode = _has_cli_json_flag(raw_args, boot_tree)
        if any(_has_boot_lone_surrogate(tok) for tok in raw_args):
            return _emit_bootstrap_result(
                json_mode=json_mode,
                ok=False,
                human_msg="Error: CLI argument contains invalid non-UTF-8 byte sequence.",
                error_code="codec_validation_failed",
                exit_code=2,
            )
        return _main_body(raw_args, boot_tree=boot_tree, json_mode=json_mode, host_dir_override=host_dir_override, boot_start_ns=boot_start_ns)
    except KeyboardInterrupt:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg="Interrupted.",
            error_code="task_cancelled",
            exit_code=130,
        )


def _main_body(
    raw_args: list[str],
    *,
    boot_tree: _BootCliNode,
    json_mode: bool,
    host_dir_override: Optional[Path],
    boot_start_ns: int,
) -> int:
    """入已驗UTF-8之raw_args、啟動命令樹、json_mode與啟動時戳 -> 執行--host-dir剝離、原語分流、core自癒與CLI委派 -> 回退出碼int。"""
    try:
        cli_host_dir, args = _extract_host_dir_flag(raw_args, boot_tree)
    except RuntimeError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Error: {exc}",
            error_code="codec_validation_failed",
            exit_code=2,
        )

    prim_cmd, prim_args = _extract_bootstrap_primitive(args)
    raw_script = Path(__file__)
    try:
        _assert_safe_local_path(raw_script, allow_missing_leaf=False)
        script_path = raw_script.resolve()
        raw_cwd = Path.cwd()
        _assert_safe_local_path(raw_cwd, allow_missing_leaf=False)
        caller_cwd = raw_cwd.resolve()

        env_internal_host = os.environ.get("_YSCB_HOST_DIR", "").strip()
        explicit_host_requested = (
            host_dir_override is not None or cli_host_dir is not None or bool(env_internal_host)
        )
        if host_dir_override is not None:
            raw_host_dir = host_dir_override
        elif cli_host_dir is not None:
            raw_host_dir = Path(cli_host_dir)
        elif env_internal_host:
            raw_host_dir = Path(env_internal_host)
        else:
            raw_host_dir = script_path.parent
        allow_missing_host = prim_cmd == "init"
        _assert_safe_local_path(raw_host_dir, allow_missing_leaf=allow_missing_host)
        host_dir = raw_host_dir.resolve()
        _assert_safe_local_path(host_dir, allow_missing_leaf=allow_missing_host)
        if os.path.lexists(host_dir) and not host_dir.is_dir():
            raise _BootstrapSecurityError(f"Host workspace path exists and is not a directory: {host_dir}")
        if explicit_host_requested and not allow_missing_host and not os.path.lexists(host_dir):
            raise FileNotFoundError(f"Host workspace directory does not exist: {host_dir}")
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unsafe host or script path: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Invalid host or working directory ({exc})",
            error_code="config_invalid",
            exit_code=1,
        )
    if prim_cmd == "init":
        return _handle_init(prim_args, host_dir, caller_cwd, json_mode=json_mode)
    if prim_cmd == "self-update":
        return _handle_self_update(prim_args, host_dir, caller_cwd, script_path, json_mode=json_mode)

    try:
        base_cfg, local_cfg = _load_host_configs(host_dir)
    except _BootstrapSecurityError as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unsafe host configuration file: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Error reading host configuration ({exc})\nRun 'python yscb.py init --fix' to repair.",
            error_code="config_invalid",
            remediation="Run 'python yscb.py init --fix' to repair.",
            exit_code=1,
        )

    dd_idx_args = args.index("--") if "--" in args else len(args)
    pre_dd_args = args[:dd_idx_args]
    if base_cfg is None:
        if not pre_dd_args or any(a in ("-h", "--help") for a in pre_dd_args) or all(
            a in _GLOBAL_LAUNCHER_FLAGS for a in pre_dd_args
        ):
            return _emit_bootstrap_help(
                "YS-Codebase 2.0 Launcher (uninitialized workspace)\n\n"
                "Bootstrap Commands:\n"
                "  yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--fix]\n"
                "  yscb self-update [--url=<url_or_path>] [--sha256=<hex>]\n",
                [],
                json_mode=json_mode,
            )
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=(
                f"Workspace is not initialized in '{host_dir}' (missing {HOST_CONFIG_FILENAME}).\n"
                "Run 'python yscb.py init' first."
            ),
            error_code="config_invalid",
            remediation="Run 'python yscb.py init' first.",
            exit_code=1,
        )

    raw_root: Optional[str] = None
    try:
        raw_root = _extract_strict_yscb_root_rel(base_cfg, local_cfg)
        yscb_root = _resolve_yscb_root_path(host_dir, raw_root)
    except _BootstrapSecurityError as exc:
        root_hint = f" '{raw_root}'" if raw_root is not None else ""
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Unsafe workspace root{root_hint}: {exc}",
            error_code="security_gated",
            exit_code=4,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        root_hint = f" '{raw_root}'" if raw_root is not None else ""
        return _emit_bootstrap_result(
            json_mode=json_mode,
            ok=False,
            human_msg=f"Invalid workspace root{root_hint}: {exc}",
            error_code="config_invalid",
            exit_code=1,
        )

    verified_root, restore_rc = _ensure_deterministic_core_present(
        host_dir,
        base_cfg,
        local_cfg,
        yscb_root,
        cli_offline=_has_cli_offline_flag(args, boot_tree),
        json_mode=json_mode,
    )
    if verified_root is None:
        return restore_rc

    return _delegate_to_microkernel(
        args,
        host_dir,
        verified_root,
        caller_cwd,
        script_path,
        json_mode=json_mode,
        boot_start_ns=boot_start_ns,
    )


if __name__ == "__main__":
    raise SystemExit(main())
