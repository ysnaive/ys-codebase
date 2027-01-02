#!/usr/bin/env python3
"""職責：純標準庫啟動器，負責初始化、自更新、微內核確定性自癒與CLI委派。
信任：Honest-but-Buggy；防誤操作、路徑穿越、Zip Slip與雜湊損毀。
不變量：寫入前持跨進程排他鎖，非人類環境之修改須顯式 --allow-bootstrap-mutation。
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import IO, Callable, Final, Iterator, Mapping, NoReturn, Optional, Sequence

__version__: Final[str] = "2.0.1.0"
BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2

DEFAULT_PROVIDER_URL = "https://dl.ysnaive.com/yscb"
DEFAULT_SELF_UPDATE_URL = "https://dl.ysnaive.com/yscb/yscb.py"
DEFAULT_YSCB_ROOT_REL = ".yscb"
HOST_CONFIG_FILENAME = "yscb.config.json"
HOST_LOCAL_CONFIG_FILENAME = "yscb.config.local.json"
_MAX_JSON_BYTES = 8 * 1024 * 1024
_MAX_ZIP_BYTES = 128 * 1024 * 1024
_MAX_ZIP_SINGLE_BYTES = 32 * 1024 * 1024
_MAX_CONFIG_TEMPLATE_BYTES = 64 * 1024 * 1024
_MAX_ZIP_TOTAL_BYTES = _MAX_ZIP_BYTES * 2
_MAX_ZIP_ENTRIES = 4096
_MAX_HTTP_REDIRECTS = 5
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
_DISALLOWED_REPARSE_TAGS = frozenset({_IO_REPARSE_TAG_SYMLINK, _IO_REPARSE_TAG_MOUNT_POINT})
_WIN_SYNCHRONIZE: Final[int] = 0x00100000
_WIN_PROCESS_QUERY_LIMITED_INFORMATION: Final[int] = 0x00001000
_WIN_ERROR_ACCESS_DENIED: Final[int] = 5
_WIN_WAIT_TIMEOUT: Final[int] = 0x00000102
_BOOT_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BOOT_FALSY_ENV_TOKENS = frozenset({"", "0", "false", "no", "off"})
_TRUTHY_OFFLINE_VALUES = frozenset({"1", "true", "yes", "on"})
_BOOT_CI_BOOL_ENV_KEYS: Final[frozenset[str]] = frozenset({
    "CI", "GITHUB_ACTIONS", "GITLAB_CI", "TF_BUILD", "BUILDKITE",
    "CIRCLECI", "TRAVIS",
})
_BOOT_CI_NONEMPTY_ENV_KEYS: Final[frozenset[str]] = frozenset({
    "JENKINS_URL", "BITBUCKET_BUILD_NUMBER",
})
_BOOT_AGENT_ENV_KEYS = frozenset({
    "ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_SESSION", "AGY_AGENT", "AGY_SESSION", "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SSE_PORT",
    "CODEX_SANDBOX", "CODEX_THREAD_ID", "CODEX_CI", "AIDER_SESSION",
    "CURSOR_AGENT", "WINDSURF_AGENT", "GEMINI_CLI", "OPENCODE",
})
_WIN_ILLEGAL_ZIP_CHARS = frozenset('<>:"|?*\x00')
_NON_FSYNCABLE_ERRNOS = frozenset({
    errno.EINVAL, errno.EROFS, errno.EBADF, errno.EPERM,
    errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP,
})
_WIN_RESERVED_STEMS = frozenset({
    "con", "prn", "aux", "nul", "clock$", "conin$", "conout$",
    *(f"com{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
    *(f"lpt{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
})
_GLOBAL_LAUNCHER_FLAGS = frozenset({"-h", "--help", "--json", "--cold", "--profile", "--profile-mem"})
_BOOT_INT64_MAX = (1 << 63) - 1
_BOOT_MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_BOOT_RESERVED_NON_MODULE_IDS = frozenset({"locks", "wheels", "daemon", "project", "logs", "config.local", "storage.local"})
_BOOT_SEMVER4_RE = re.compile(
    r"^(?:v|V)?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:\.(?P<rev>0|[1-9]\d*|build))?"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


class _BootstrapPayloadFormatError(ValueError):
    """索引或側車格式異常；標記壞UTF-8或JSON供回退。"""


class _BootstrapNonFallbackError(RuntimeError):
    """不可回退異常基底；雜湊不符或撤回禁降級鏡像。"""


class _BootstrapBadArchiveError(_BootstrapNonFallbackError):
    """封裝歸檔損毀異常；取代頂層zipfile.BadZipFile供延遲匯入捕捉。"""


class _BootstrapTransportError(OSError):
    """網路傳輸異常；取代頂層urllib/http.client例外並攜帶HTTP狀態碼。"""

    def __init__(self, message: str, *, http_status: Optional[int] = None) -> None:
        super().__init__(message)
        self.http_status = http_status


class _BootstrapSecurityError(_BootstrapNonFallbackError):
    """啟動安全違規；映射退出碼4。"""


class _BootstrapConfigTypeError(ValueError):
    """組態型別異常；標記非字串損毀欄位。"""


def _is_boot_offline_env() -> bool:
    """入無->掃YSCB_OFFLINE真值->回bool"""
    return any(
        k.upper() == "YSCB_OFFLINE" and v.strip().lower() in _TRUTHY_OFFLINE_VALUES
        for k, v in os.environ.items()
    )


def _reconfigure_utf8_standard_streams() -> None:
    """入無->重設標準流UTF-8替換->回None"""
    for std_st in (sys.stdout, sys.stderr):
        if isinstance(std_st, io.TextIOWrapper):
            try:
                std_st.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _is_boot_broken_pipe(exc: OSError) -> bool:
    """入OSError->判定是否為BrokenPipe/EPIPE或Win32管道關閉EINVAL->回bool"""
    return isinstance(exc, BrokenPipeError) or exc.errno == errno.EPIPE or (os.name == "nt" and exc.errno == errno.EINVAL)


def _silence_boot_closed_pipe(stream: IO[str]) -> None:
    """入輸出流->若底層fd為真實OS管道則dup2導向devnull並排空緩衝，防Py_FinalizeEx二次BrokenPipeError->回None"""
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


def _write_stream(stream: IO[str], msg: str) -> None:
    """入串流與訊息->安全輸出並靜默處理斷管（含排空緩衝防rc=120）->回None"""
    try:
        stream.write(msg if msg.endswith("\n") else f"{msg}\n")
        stream.flush()
    except OSError as exc:
        if _is_boot_broken_pipe(exc):
            _silence_boot_closed_pipe(stream)
            return
        raise


def _reject_nonfinite_json_constant(token: str) -> NoReturn:
    """入token->禁NaN與Infinity->必拋ValueError"""
    raise ValueError(f"Non-standard JSON constant {token!r} is forbidden.")


def _loads_strict_json(text: str) -> object:
    """入text->禁非有限常數解JSON->回物件或拋錯"""
    return json.loads(text, parse_constant=_reject_nonfinite_json_constant)


def _dumps_strict_json(obj: object, *, indent: Optional[int] = None) -> str:
    """入obj,indent->禁NaN轉JSON->回str或拋錯"""
    return json.dumps(obj, indent=indent, ensure_ascii=False, allow_nan=False)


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
    """入模式與結果->印JSON封套或人類訊息->回int"""
    if json_mode:
        doc: dict[str, object] = {
            "ok": ok,
            "value": value if ok else None,
            "error": None if ok else {
                "code": error_code,
                "message": human_msg,
                "remediation": remediation,
                "source_task": None,
            },
            "event_diagnostics": [],
            "teardown_diagnostics": [],
            "executed_hot": False,
        }
        _write_stream(sys.stdout, _dumps_strict_json(doc))
        return exit_code
    _write_stream(sys.stdout if ok else sys.stderr, human_msg)
    return exit_code


def _boot_err(
    json_mode: bool,
    msg: str,
    error_code: str = "business_failure",
    *,
    exit_code: int = 1,
    remediation: Optional[str] = None,
) -> int:
    """入錯誤詳情->簡化輸出失敗封套->回退出碼"""
    return _emit_bootstrap_result(
        json_mode=json_mode, ok=False, human_msg=msg,
        error_code=error_code, remediation=remediation, exit_code=exit_code,
    )


def _emit_bootstrap_help(help_txt: str, command_path: list[str], *, json_mode: bool) -> int:
    """入說明與旗標->印說明封套或文字->回0"""
    if json_mode:
        return _emit_bootstrap_result(
            json_mode=True, ok=True, human_msg="",
            value={"help": help_txt, "command_path": command_path}, exit_code=0,
        )
    _write_stream(sys.stdout, help_txt)
    return 0


def _utc_now_iso() -> str:
    """入無->取UTC時間->回ISO8601字串"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compare_boot_prerelease(left: str, right: str) -> int:
    """入左右碼->逐段比數值與字典序->回int"""
    l_parts, r_parts = left.split("."), right.split(".")
    for l_seg, r_seg in zip(l_parts, r_parts):
        if l_seg == r_seg:
            continue
        l_num, r_num = l_seg.isdigit(), r_seg.isdigit()
        if l_num and r_num:
            return 1 if int(l_seg) > int(r_seg) else -1
        if l_num != r_num:
            return -1 if l_num else 1
        return 1 if l_seg > r_seg else -1
    return 0 if len(l_parts) == len(r_parts) else (1 if len(l_parts) > len(r_parts) else -1)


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
        if bool(self.prerelease) != bool(other.prerelease):
            return -1 if self.prerelease else 1
        if self.prerelease:
            pre_cmp = _compare_boot_prerelease(self.prerelease, other.prerelease)
            if pre_cmp != 0:
                return pre_cmp
        if self.is_build != other.is_build:
            return -1 if self.is_build else 1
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
    m = _BOOT_SEMVER4_RE.fullmatch(ver_str.strip())
    if m is None:
        raise ValueError(f"Invalid SemVer4 version string: {ver_str!r}")
    major, minor, patch = int(m.group("major")), int(m.group("minor")), int(m.group("patch"))
    raw_rev, prerelease = m.group("rev"), m.group("pre") or ""
    is_build = raw_rev == "build"
    revision = 0 if (raw_rev is None or is_build) else int(raw_rev)
    if is_build and prerelease:
        raise ValueError(f"SemVer4 build version cannot have prerelease: {ver_str!r}")
    if any(v > _BOOT_INT64_MAX for v in (major, minor, patch, revision)):
        raise ValueError(f"SemVer4 component exceeds int64: {ver_str!r}")
    if prerelease and any(seg.isdigit() and len(seg) > 1 and seg.startswith("0") for seg in prerelease.split(".")):
        raise ValueError(f"Leading zero forbidden in SemVer4 prerelease: {ver_str!r}")
    return _BootSemVer4(major, minor, patch, revision, is_build, prerelease)


def _is_stat_reparse_or_symlink(st: os.stat_result) -> bool:
    """入lstat結果->判符號連結或Windows Symlink/Mount Point重解析點->回bool"""
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        return bool(st.st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT) and (
            st.st_reparse_tag in _DISALLOWED_REPARSE_TAGS
        )
    return False


def _is_reparse_or_symlink(path: Path) -> bool:
    """入path->lstat檢連結或Windows Symlink/Mount Point重解析點->回bool"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return _is_stat_reparse_or_symlink(st)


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
    """入前綴->依5層優先序判呼叫端環境->回str或None"""
    env_items = tuple(os.environ.items())
    upper_pfxs = tuple(p.strip().upper() for p in extra_agent_prefixes if isinstance(p, str) and p.strip())
    is_agent_env = False
    is_ci_env = False
    for k, v in env_items:
        uk = k.upper()
        if uk in _BOOT_CI_NONEMPTY_ENV_KEYS and isinstance(v, str) and v.strip() and _is_boot_env_truthy(v):
            is_ci_env = True
        if not _is_boot_env_truthy(v):
            continue
        if uk in _BOOT_AGENT_ENV_KEYS or any(uk.startswith(pfx) for pfx in upper_pfxs):
            is_agent_env = True
        if uk in _BOOT_CI_BOOL_ENV_KEYS:
            is_ci_env = True

    alias_map = {
        "agent": "agent", "ai_agent": "agent", "ci": "ci", "ci_pipeline": "ci_pipeline",
        "non_tty": "non_tty", "noninteractive": "non_tty", "human": "human", "human_tty": "human",
    }
    rank_map = {"agent": 5, "ci": 4, "ci_pipeline": 4, "__unknown__": 3, "non_tty": 2, "human": 1}
    explicit_tok = ""
    if "YSCB_CALLER_MODE" in os.environ and os.environ["YSCB_CALLER_MODE"].strip():
        explicit_tok = alias_map.get(os.environ["YSCB_CALLER_MODE"].strip().lower().replace("-", "_"), "__unknown__")
    else:
        best_rank = 0
        for k, v in env_items:
            if k.upper() == "YSCB_CALLER_MODE" and v.strip():
                cand = alias_map.get(v.strip().lower().replace("-", "_"), "__unknown__")
                rk = rank_map.get(cand, 0)
                if rk > best_rank:
                    best_rank, explicit_tok = rk, cand

    if explicit_tok == "agent":
        return "agent"
    if explicit_tok in ("ci", "ci_pipeline") and not is_agent_env:
        return "ci_pipeline"
    if explicit_tok == "non_tty":
        return "non_tty"
    if explicit_tok == "__unknown__":
        return "agent" if is_agent_env else ("ci_pipeline" if is_ci_env else "non_tty")
    if is_agent_env:
        return "agent"
    if is_ci_env:
        return "ci_pipeline"
    if any(k.upper() == "TERM" and v.strip().lower() == "dumb" for k, v in env_items):
        return "non_tty"
    if not (_safe_stream_isatty(sys.stdin) and _safe_stream_isatty(sys.stdout)):
        return "non_tty"
    return None


def _extract_boot_layer_agent_prefixes(doc: Optional[Mapping[str, object]]) -> tuple[bool, Optional[tuple[str, ...]]]:
    """入doc->取agent_env_prefixes陣列->回(是否損毀,前綴元組)"""
    if not isinstance(doc, Mapping):
        return (True, None)
    has_invalid, has_key = False, False
    cand: object = None
    if "security" in doc:
        sec_obj = doc["security"]
        if isinstance(sec_obj, Mapping):
            if "agent_env_prefixes" in sec_obj:
                cand, has_key = sec_obj["agent_env_prefixes"], True
        else:
            has_invalid = True
    if "security.agent_env_prefixes" in doc:
        cand, has_key = doc["security.agent_env_prefixes"], True
    if not has_key:
        return (has_invalid, None)
    if not isinstance(cand, list) or any(type(item) is not str for item in cand):
        return (True, None)
    return (has_invalid, tuple(item.strip() for item in cand if type(item) is str and item.strip()))


def _read_boot_security_state(
    host_dir: Optional[Path] = None,
    yscb_root_override: Optional[str] = None,
) -> tuple[bool, tuple[str, ...]]:
    """入目錄->讀雙層組態Agent前綴->回(是否損毀,前綴元組)"""
    try:
        base_dir = host_dir if host_dir is not None else Path.cwd()
        _assert_safe_local_path(base_dir)
    except (OSError, ValueError, RuntimeError):
        return (True, ())

    corrupt = False
    eff_rel = yscb_root_override.strip() if isinstance(yscb_root_override, str) and yscb_root_override.strip() else None
    for host_fn in (HOST_LOCAL_CONFIG_FILENAME, HOST_CONFIG_FILENAME):
        p_host = base_dir / host_fn
        try:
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

    try:
        eff_root = _resolve_yscb_root_path(base_dir, eff_rel or DEFAULT_YSCB_ROOT_REL)
    except (OSError, ValueError, RuntimeError):
        return (True, ())

    proj_pfxs: Optional[tuple[str, ...]] = None
    loc_pfxs: Optional[tuple[str, ...]] = None
    for is_local, rel_parts in (
        (False, ("config", "core", "config.project.json")),
        (True, ("config.local", "core", "config.local.json")),
    ):
        p_cfg = eff_root.joinpath(*rel_parts)
        try:
            if not os.path.lexists(p_cfg):
                continue
            doc = _read_json_file(p_cfg)
        except (OSError, UnicodeDecodeError, ValueError, RuntimeError):
            corrupt = True
            continue
        bad_layer, extracted = _extract_boot_layer_agent_prefixes(doc if isinstance(doc, Mapping) else None)
        corrupt = corrupt or bad_layer
        if extracted is not None:
            if is_local:
                loc_pfxs = extracted
            else:
                proj_pfxs = extracted
    return (corrupt, loc_pfxs if loc_pfxs is not None else (proj_pfxs or ()))


def _check_bootstrap_mutation_gate(
    cmd_label: str,
    *,
    allow_mutation: bool,
    json_mode: bool,
    host_dir: Optional[Path] = None,
    yscb_root_override: Optional[str] = None,
) -> Optional[int]:
    """入命令與旗標->非人類或組態損毀時阻斷寫入->回4或None"""
    if allow_mutation:
        return None
    corrupt_cfg, boot_pfxs = _read_boot_security_state(host_dir, yscb_root_override=yscb_root_override)
    nonhuman = _detect_bootstrap_nonhuman_reason(boot_pfxs) or ("corrupt_security_config" if corrupt_cfg else None)
    if nonhuman is None:
        return None
    return _boot_err(
        json_mode,
        f"Refusing '{cmd_label}' in non-interactive or automated caller mode ({nonhuman}) without explicit '--allow-bootstrap-mutation'.",
        "security_gated",
        exit_code=4,
        remediation=f"Run '{cmd_label}' interactively from a human TTY, or re-run with '--allow-bootstrap-mutation' after explicit human approval.",
    )


def _assert_safe_local_path(path: Path, *, allow_missing_leaf: bool = False) -> None:
    """入path->攔截NUL、控制字元、UNC、半限定路徑與顯式symlink->回None或拋錯"""
    raw_str = str(path)
    if "\x00" in raw_str or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_str):
        raise _BootstrapSecurityError(f"Refusing unsafe characters in bootstrapper path: {path!r}")
    if raw_str.startswith(("\\\\", "//")) or path.drive.startswith("\\\\"):
        raise _BootstrapSecurityError(f"Refusing remote UNC path in bootstrapper: {path}")
    if (path.drive or path.anchor) and not path.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative path: {path}")
    if _is_reparse_or_symlink(path):
        raise _BootstrapSecurityError(f"Refusing symlink or reparse point in path: {path}")
    if allow_missing_leaf and not os.path.lexists(path):
        parent = path.parent
        if parent != path and _is_reparse_or_symlink(parent):
            raise _BootstrapSecurityError(f"Refusing symlink or reparse parent directory: {parent}")


def _read_nofollow_regular_bytes(path: Path, max_bytes: int) -> bytes:
    """入path,上限->驗常規非連結檔案並限額讀取->回bytes或拋錯"""
    _assert_safe_local_path(path)
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise _BootstrapSecurityError(f"Refusing non-regular or symlink file: {path}")
    if st.st_size > max_bytes:
        raise RuntimeError(f"Payload exceeded {max_bytes} bytes: {path}")
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RuntimeError(f"Payload exceeded {max_bytes} bytes: {path}")
    return data


@contextmanager
def _bootstrap_exclusive_locks(roots: Sequence[Path], timeout_sec: float = 30.0) -> Iterator[None]:
    """入多個根路徑->依normcase排序去重逐一加鎖防死鎖->回管理器"""
    unique = sorted({os.path.normcase(str(r)): r for r in roots}.items(), key=lambda item: item[0])
    with ExitStack() as stack:
        for _key, root_p in unique:
            stack.enter_context(_bootstrap_exclusive_lock(root_p, timeout_sec=timeout_sec))
        yield


@contextmanager
def _bootstrap_exclusive_lock(yscb_root: Path, timeout_sec: float = 30.0) -> Iterator[None]:
    """入yscb_root->以標準檔案鎖(bootstrap.lock + installer.lock)互斥->回管理器或拋錯"""
    _assert_safe_local_path(yscb_root, allow_missing_leaf=True)
    lock_dir = yscb_root / ".cache" / "locks"
    _assert_safe_local_path(lock_dir, allow_missing_leaf=True)
    lock_dir.mkdir(parents=True, exist_ok=True)
    open_flags = os.O_RDWR | os.O_CREAT | (os.O_BINARY if os.name == "nt" else 0)
    deadline = time.monotonic() + max(0.5, timeout_sec)
    acquired: list[tuple[int, bool]] = []
    try:
        for lock_name in ("bootstrap.lock", "installer.lock"):
            lock_file = lock_dir / lock_name
            _assert_safe_local_path(lock_file, allow_missing_leaf=True)
            if os.path.lexists(lock_file) and not stat.S_ISREG(os.lstat(lock_file).st_mode):
                raise _BootstrapSecurityError(f"Refusing non-regular lock file: {lock_file}")
            fd = os.open(str(lock_file), open_flags, 0o600)
            os.set_inheritable(fd, False)
            acquired.append((fd, False))
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired[-1] = (fd, True)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"Timed out acquiring lock '{lock_file}'.")
                    time.sleep(0.02)
        yield
    finally:
        for fd, is_locked in reversed(acquired):
            try:
                if is_locked:
                    try:
                        if os.name == "nt":
                            import msvcrt

                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _replace_with_nt_retry(src: Path, dst: Path) -> None:
    """入src,dst->退避重試原子替換->回None或拋錯"""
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
    """入target->非連結補寫權->回None"""
    if _is_reparse_or_symlink(target):
        return
    try:
        st = os.lstat(target)
        mode = stat.S_IMODE(st.st_mode)
        os.chmod(target, (mode | stat.S_IRWXU) if stat.S_ISDIR(st.st_mode) else (mode | stat.S_IRUSR | stat.S_IWUSR))
    except OSError:
        pass


def _rmtree_safe(target: Path, *, ignore_errors: bool = False) -> None:
    """入target->純標準庫後序迭代禁穿透刪連結或刪目錄樹->回None或拋錯"""
    try:
        root_st = os.lstat(target)
    except FileNotFoundError:
        return
    except OSError:
        if not ignore_errors:
            raise
        return

    def _remove_link(link_p: Path) -> None:
        for attempt in range(2):
            try:
                os.unlink(link_p)
                return
            except FileNotFoundError:
                return
            except OSError:
                try:
                    os.rmdir(link_p)
                    return
                except FileNotFoundError:
                    return
                except OSError:
                    if attempt == 0:
                        _grant_owner_writable_nonsymlink(link_p.parent)
                        continue
                    if not ignore_errors:
                        raise

    def _remove_nonsymlink(item_p: Path, *, is_dir: bool) -> None:
        rm_fn = os.rmdir if is_dir else os.unlink
        max_attempts = 4 if os.name == "nt" else 2
        for attempt in range(max_attempts):
            try:
                rm_fn(item_p)
                return
            except FileNotFoundError:
                return
            except OSError as exc:
                if attempt == 0:
                    _grant_owner_writable_nonsymlink(item_p.parent)
                    _grant_owner_writable_nonsymlink(item_p)
                    continue
                if os.name == "nt" and isinstance(exc, PermissionError) and attempt + 1 < max_attempts:
                    time.sleep(0.015 * (2**attempt))
                    continue
                if not ignore_errors:
                    raise

    if _is_stat_reparse_or_symlink(root_st):
        _remove_link(target)
        return
    if not stat.S_ISDIR(root_st.st_mode):
        _remove_nonsymlink(target, is_dir=False)
        return

    # Why: 後序迭代搭配逐層 lstat 避免新版移除 shutil.rmtree(..., onerror=...) 與舊版 Windows 穿透 NTFS Junction。
    stack: list[tuple[Path, bool]] = [(target, False)]
    while stack:
        cur, expanded = stack.pop()
        if expanded:
            _remove_nonsymlink(cur, is_dir=True)
            continue
        try:
            cur_st = os.lstat(cur)
        except FileNotFoundError:
            continue
        except OSError:
            if not ignore_errors:
                raise
            continue
        if _is_stat_reparse_or_symlink(cur_st):
            _remove_link(cur)
            continue
        if not stat.S_ISDIR(cur_st.st_mode):
            _remove_nonsymlink(cur, is_dir=False)
            continue

        stack.append((cur, True))
        entries: list[Path] = []
        for scan_attempt in range(2):
            try:
                with os.scandir(cur) as it:
                    for ent in it:
                        entries.append(Path(ent.path))
                break
            except FileNotFoundError:
                entries = []
                break
            except PermissionError:
                if scan_attempt == 0:
                    _grant_owner_writable_nonsymlink(cur)
                    continue
                if not ignore_errors:
                    raise
                entries = []
                break
            except OSError:
                if not ignore_errors:
                    raise
                entries = []
                break

        for child in entries:
            try:
                ch_st = os.lstat(child)
            except FileNotFoundError:
                continue
            except OSError:
                if not ignore_errors:
                    raise
                continue
            if _is_stat_reparse_or_symlink(ch_st):
                _remove_link(child)
            elif stat.S_ISDIR(ch_st.st_mode):
                stack.append((child, False))
            else:
                _remove_nonsymlink(child, is_dir=False)


def _atomic_write_bytes(
    dest: Path,
    data: bytes,
    *,
    preserve_mode: bool = True,
    explicit_mode: Optional[int] = None,
) -> None:
    """入dest,data->寫暫存fsync並原子替換->回None或拋錯"""
    import uuid

    _assert_safe_local_path(dest, allow_missing_leaf=True)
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
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError as fsync_exc:
                if fsync_exc.errno not in _NON_FSYNCABLE_ERRNOS:
                    raise
        if os.name != "nt":
            try:
                os.chmod(tmp, explicit_mode if explicit_mode is not None else (orig_mode if orig_mode is not None else 0o644))
            except OSError:
                pass
        _replace_with_nt_retry(tmp, dest)
    finally:
        if os.path.lexists(tmp):
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_json(dest: Path, payload: Mapping[str, object], *, explicit_mode: Optional[int] = None) -> None:
    """入dest,payload->序列化原子寫入->回None或拋錯"""
    _atomic_write_bytes(dest, (_dumps_strict_json(payload, indent=2) + "\n").encode("utf-8"), explicit_mode=explicit_mode)


def _read_json_file(path: Path) -> Optional[dict[str, object]]:
    """入path->讀JSON物件->回dict或None或拋錯"""
    _assert_safe_local_path(path, allow_missing_leaf=True)
    if not os.path.lexists(path):
        return None
    raw = _read_nofollow_regular_bytes(path, _MAX_JSON_BYTES)
    parsed = _loads_strict_json(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return parsed


def _validate_http_url(url: str) -> None:
    """入URL->驗http/https協定、合法主機、禁內嵌憑證與無控制字元->回None或拋錯"""
    from urllib.parse import urlparse

    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise _BootstrapSecurityError(f"Control characters forbidden in URL: {url!r}")
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower()
    if scheme not in ("http", "https") or not host:
        raise _BootstrapSecurityError(f"Unsupported or invalid HTTP(S) URL: {url!r}")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise _BootstrapSecurityError(f"Embedded credentials are forbidden in URL: {url!r}")
    if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        raise _BootstrapSecurityError(f"Plaintext HTTP is only allowed for loopback hosts (use HTTPS): {url!r}")


def _close_http_stream_quietly(stream: object) -> None:
    """入回應流或HTTPError->靜默關閉底層Socket句柄防ResourceWarning->回None"""
    close_fn = getattr(stream, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except OSError:
            pass


def _build_safe_http_opener() -> object:
    """入無->按需建立限制重導向次數與協定之HTTP Opener->回OpenerDirector"""
    from urllib.parse import urljoin
    import urllib.request

    class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        def __init__(self) -> None:
            super().__init__()
            self._redirect_count = 0

        def redirect_request(
            self,
            req: urllib.request.Request,
            fp: object,
            code: int,
            msg: str,
            headers: Mapping[str, str],
            newurl: str,
        ) -> Optional[urllib.request.Request]:
            """入請求、重導向碼與目標URL -> 驗證跳轉上限與協定安全性 -> 回新Request或拋安全異常。"""
            self._redirect_count += 1
            if self._redirect_count > _MAX_HTTP_REDIRECTS:
                _close_http_stream_quietly(fp)
                raise _BootstrapSecurityError(f"Exceeded max HTTP redirects ({_MAX_HTTP_REDIRECTS}).")
            resolved_url = urljoin(req.full_url, newurl)
            try:
                _validate_http_url(resolved_url)
            except BaseException:
                _close_http_stream_quietly(fp)
                raise
            return super().redirect_request(req, fp, code, msg, headers, resolved_url)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _SafeRedirectHandler())


def _resolve_local_source_path(clean_source: str, host_dir: Path) -> Path:
    """入file://或本機來源與host_dir->解析為安全本機Path->回Path或拋錯"""
    if clean_source.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse
        import urllib.request

        parsed_u = urlparse(clean_source)
        if (parsed_u.netloc or "").lower() not in ("", "localhost", "127.0.0.1", "[::1]"):
            raise _BootstrapSecurityError(f"Refusing non-local file:// authority '{parsed_u.netloc}': {clean_source}")
        if parsed_u.params or parsed_u.query or parsed_u.fragment:
            raise _BootstrapNonFallbackError(f"Malformed file:// URL with query/fragment: {clean_source}")
        raw_u_path = parsed_u.path
        if os.name == "nt" and raw_u_path.startswith("//"):
            raise _BootstrapSecurityError(f"Refusing UNC file:// path in bootstrapper: {clean_source}")
        local_p = Path(urllib.request.url2pathname(unquote(raw_u_path)))
        if not local_p.is_absolute():
            raise _BootstrapSecurityError(f"Refusing non-absolute file:// URL path: {clean_source}")
    else:
        cand = Path(clean_source)
        if (cand.drive or cand.anchor) and not cand.is_absolute():
            raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative bootstrap source: {clean_source}")
        local_p = cand if cand.is_absolute() else (host_dir / cand)
    _assert_safe_local_path(local_p, allow_missing_leaf=True)
    return local_p


def _fetch_bytes_from_source(source: str, host_dir: Path, max_bytes: int) -> bytes:
    """入HTTP/file來源或本機路徑、host_dir與上限->限時下載或本機讀取->回bytes或拋錯"""
    clean = source.strip()
    if clean.lower().startswith(("http://", "https://")):
        from http.client import HTTPException
        from urllib.error import HTTPError, URLError
        import urllib.request

        _validate_http_url(clean)
        opener = _build_safe_http_opener()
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
        except HTTPError as exc:
            status_code = int(exc.code)
            err_msg = str(exc)
            _close_http_stream_quietly(exc)
            raise _BootstrapTransportError(err_msg, http_status=status_code) from exc
        except (URLError, HTTPException) as exc:
            raise _BootstrapTransportError(f"HTTP transport error fetching '{clean}': {exc}") from exc
    local_p = _resolve_local_source_path(clean, host_dir)
    _assert_safe_local_path(local_p)
    return _read_nofollow_regular_bytes(local_p.resolve(), max_bytes)


def _validate_safe_archive_name(raw_name: str) -> str:
    """入原始歸檔檔名->驗.zip副檔名、無路徑穿越與非Windows保留名->回乾淨檔名或拋錯"""
    clean = raw_name.strip()
    if (
        not clean or len(clean) > 255 or not clean.lower().endswith(".zip")
        or clean.startswith(".") or clean.endswith((".", " "))
        or any(ch in _WIN_ILLEGAL_ZIP_CHARS or ch in ("/", "\\", "?", "#") or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean)
    ):
        raise _BootstrapNonFallbackError(f"Unsafe archive filename in core/index.json: {raw_name!r}")
    stem = clean[:-4].split(".", 1)[0].rstrip(". ").lower()
    if not stem or stem in _WIN_RESERVED_STEMS:
        raise _BootstrapNonFallbackError(f"Invalid or reserved archive filename in core/index.json: {raw_name!r}")
    return clean


def _join_provider_subpath(provider: str, *parts: str) -> str:
    """入provider基底與子路徑片段->驗證無穿越後拼接URL或本機路徑->回來源字串"""
    raw_clean = provider.strip()
    safe_parts: list[str] = []
    for part in parts:
        seg = part.strip()
        if (
            not seg or seg in (".", "..") or any(ch in "/\\:?#" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in seg)
        ):
            raise _BootstrapNonFallbackError(f"Unsafe provider subpath segment: {part!r}")
        safe_parts.append(seg)
    if raw_clean.lower().startswith(("http://", "https://", "file://")):
        base_url = raw_clean.rstrip("/\\")
        joined_parts = "/".join(safe_parts)
        return f"{base_url}/{joined_parts}"
    return str(Path(raw_clean).joinpath(*safe_parts))


def _select_core_release_from_index(
    idx_doc: Mapping[str, object],
    pinned_version: Optional[str],
) -> tuple[str, Optional[str], tuple[str, ...]]:
    """入core索引與選配釘選版號->篩選未撤回穩定版或精確/同三元組補位版->回(版號,sha256,檔名元組)"""
    raw_releases = idx_doc.get("releases")
    releases = raw_releases if isinstance(raw_releases, Mapping) else {}
    ver_list: list[str] = [str(v) for v in idx_doc.get("versions", []) if isinstance(v, str)] if isinstance(idx_doc.get("versions"), list) else []
    for k in releases.keys():
        if isinstance(k, str) and k not in ver_list:
            ver_list.append(k)

    def _entry_info(ver_s: str, sv_obj: _BootSemVer4) -> _BootIndexEntryInfo:
        rec = releases.get(ver_s) if isinstance(releases.get(ver_s), Mapping) else releases.get(sv_obj.canonical_str())
        default_names: list[str] = []
        triple_stem = f"{sv_obj.major}.{sv_obj.minor}.{sv_obj.patch}" if (not sv_obj.is_build and not sv_obj.prerelease and sv_obj.revision == 0) else ""
        for cand_stem in (ver_s.lstrip("vV"), sv_obj.canonical_str(), triple_stem):
            if cand_stem:
                cand_zip = _validate_safe_archive_name(f"{cand_stem}.zip")
                if cand_zip not in default_names:
                    default_names.append(cand_zip)
        if not isinstance(rec, Mapping):
            return _BootIndexEntryInfo("active", False, None, tuple(default_names))
        sha = str(rec["sha256"]).lower() if isinstance(rec.get("sha256"), str) and rec.get("sha256") else None
        explicit_fn = rec.get("filename") or rec.get("archive")
        fnames = (_validate_safe_archive_name(str(explicit_fn)),) if explicit_fn else tuple(default_names)
        return _BootIndexEntryInfo(str(rec.get("status", "active")), bool(rec.get("yanked", False)), sha, fnames)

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
            if e_inf.status == "active" and not e_inf.yanked:
                (pre_cands if sv.prerelease else stable_cands).append((sv, sv.canonical_str(), e_inf.sha256, e_inf.filenames))
        chosen_pool = stable_cands or pre_cands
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
        if e_inf.status == "active" and not e_inf.yanked:
            return (cand_sv.canonical_str(), e_inf.sha256, e_inf.filenames)
        if e_inf.yanked:
            raise _BootstrapNonFallbackError(f"Pinned core version '{pinned_version}' is yanked; refusing blind downgrade.")
        if e_inf.status == "pruned":
            explicitly_pruned = True
    if pin_sv.is_build:
        raise _BootstrapNonFallbackError(f"Pinned development build core version '{pinned_version}' is unavailable and cannot fallback to release versions.")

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
        if e_inf.status == "active" and not e_inf.yanked:
            same_triplet.append((sv, sv.canonical_str(), e_inf.sha256, e_inf.filenames))
    if same_triplet:
        same_triplet.sort(key=lambda item: item[0])
        _sv, fb_ver, fb_sha, fb_fnames = same_triplet[-1]
        return (fb_ver, fb_sha, fb_fnames)
    raise RuntimeError(f"Pinned core version '{pinned_version}' is unavailable and no active same-triplet release exists.")


def _validate_zip_member_segments(raw_filename: str) -> list[str]:
    """入Zip項目路徑->攔截絕對路徑、反斜線、..、非法字元與Windows保留名->回分段串列"""
    if not raw_filename or any(ch in _WIN_ILLEGAL_ZIP_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_filename):
        raise _BootstrapNonFallbackError(f"Illegal character in archive entry: {raw_filename!r}")
    if "\\" in raw_filename or raw_filename.startswith("/"):
        raise _BootstrapNonFallbackError(f"Absolute or backslash archive entry rejected: {raw_filename!r}")
    trimmed = raw_filename[:-1] if raw_filename.endswith("/") else raw_filename
    if not trimmed:
        raise _BootstrapNonFallbackError(f"Invalid root-only directory entry in archive: {raw_filename!r}")
    parts = trimmed.split("/")
    for seg in parts:
        if not seg or seg in (".", "..") or seg.endswith((".", " ")):
            raise _BootstrapNonFallbackError(f"Unsafe archive path segment rejected: {raw_filename!r}")
        if seg.split(".", 1)[0].rstrip(". ").lower() in _WIN_RESERVED_STEMS:
            raise _BootstrapNonFallbackError(f"Reserved Windows device name in archive entry: {raw_filename!r}")
    return parts


def _validate_and_extract_zip(zip_bytes: bytes, staging_dir: Path) -> None:
    """入Zip位元組與staging目錄->防Zip Slip、symlink、大小寫衝突與解壓超限後安全解壓->回None"""
    import zipfile
    import zlib

    _assert_safe_local_path(staging_dir, allow_missing_leaf=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    resolved_root = staging_dir.resolve()
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise _BootstrapNonFallbackError(f"Archive entry count exceeds limit ({_MAX_ZIP_ENTRIES}).")
            seen_files: set[str] = set()
            actual_total = 0
            for info in infos:
                if info.flag_bits & 0x1:
                    raise _BootstrapNonFallbackError(f"Encrypted archive entry rejected: {info.filename!r}")
                parts = _validate_zip_member_segments(info.filename)
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(unix_mode) or (info.create_system == 0 and (info.external_attr & _FILE_ATTRIBUTE_REPARSE_POINT) != 0):
                    raise _BootstrapNonFallbackError(f"Symlink archive entry rejected: {info.filename!r}")
                target_p = staging_dir.joinpath(*parts).resolve()
                if resolved_root not in target_p.parents and target_p != resolved_root:
                    raise _BootstrapNonFallbackError(f"Archive member escaped staging root: {info.filename!r}")
                if info.is_dir() or info.filename.endswith("/"):
                    target_p.mkdir(parents=True, exist_ok=True)
                    continue
                folded = "/".join(p.casefold() for p in parts)
                if folded in seen_files:
                    raise _BootstrapNonFallbackError(f"Duplicate or case-colliding archive entry: {info.filename!r}.")
                seen_files.add(folded)
                target_p.parent.mkdir(parents=True, exist_ok=True)
                entry_bytes = 0
                with open(target_p, "wb") as dst_f, zf.open(info, "r") as src_f:
                    while True:
                        chunk = src_f.read(65536)
                        if not chunk:
                            break
                        entry_bytes += len(chunk)
                        actual_total += len(chunk)
                        if entry_bytes > _MAX_ZIP_SINGLE_BYTES or actual_total > _MAX_ZIP_TOTAL_BYTES:
                            raise _BootstrapNonFallbackError(f"Decompressed archive entry {info.filename!r} exceeded size limit.")
                        if entry_bytes >= 1024 * 1024 and (info.compress_size <= 0 or entry_bytes > info.compress_size * 200):
                            raise _BootstrapNonFallbackError(f"Archive entry {info.filename!r} exceeded 200:1 compression ratio.")
                        dst_f.write(chunk)
                if os.name != "nt" and bool(unix_mode & 0o111):
                    try:
                        os.chmod(target_p, 0o755)
                    except OSError:
                        pass
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise _BootstrapBadArchiveError(f"Corrupted archive stream: {exc}") from exc


def _deploy_configurable_templates(staging_dir: Path, yscb_root: Path) -> None:
    """入staging與yscb_root->部署configurable/*.tmpl至config/core並清殘留模板->回None"""
    cfg_src = staging_dir / "configurable"
    if cfg_src.is_dir() and not _is_reparse_or_symlink(cfg_src):
        cfg_dst_root = yscb_root / "config" / "core"
        for tmpl_file in sorted(cfg_src.rglob("*")):
            if not tmpl_file.is_file() or _is_reparse_or_symlink(tmpl_file):
                continue
            rel_p = tmpl_file.relative_to(cfg_src).as_posix()
            out_rel = rel_p[:-5] if rel_p.endswith(".tmpl") else rel_p
            if not out_rel or out_rel.endswith("/"):
                raise _BootstrapNonFallbackError(f"Invalid configurable template target derived from '{rel_p}'.")
            dest_p = cfg_dst_root.joinpath(*_validate_zip_member_segments(out_rel))
            if not dest_p.exists():
                _atomic_write_bytes(dest_p, _read_nofollow_regular_bytes(tmpl_file, _MAX_CONFIG_TEMPLATE_BYTES))
        _rmtree_safe(cfg_src)
    ignore_marker = staging_dir / ".yscbignore"
    if os.path.lexists(ignore_marker):
        _rmtree_safe(ignore_marker, ignore_errors=True)
    for stray_tmpl in sorted(staging_dir.rglob("*.tmpl")):
        if stray_tmpl.is_file() and not _is_reparse_or_symlink(stray_tmpl):
            stray_tmpl.unlink(missing_ok=True)


def _has_cached_mirror_archive(mirror_core_dir: Path, canon_ver: str, rec_obj: Optional[Mapping[str, object]]) -> bool:
    """入鏡像目錄與版號->檢查對應.zip快取檔是否存在->回bool"""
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
    return any((mirror_core_dir / fn).is_file() and not _is_reparse_or_symlink(mirror_core_dir / fn) for fn in cand_names)


def _persist_verified_core_mirror(
    mirror_core_dir: Path,
    idx_doc: Mapping[str, object],
    selected_ver: str,
    archive_name: str,
    zip_bytes: bytes,
    actual_sha: str,
) -> None:
    """入鏡像目錄、索引與驗證通過之歸檔->原子寫入歸檔、.sha256與index.json->回None"""
    mirror_core_dir.mkdir(parents=True, exist_ok=True)
    std_zip_name = f"{selected_ver}.zip"
    for fname in ({std_zip_name, archive_name}):
        _atomic_write_bytes(mirror_core_dir / fname, zip_bytes)
        _atomic_write_bytes(mirror_core_dir / f"{fname}.sha256", f"{actual_sha}  {fname}\n".encode("utf-8"))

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

    remote_rels = idx_doc.get("releases")
    remote_src: Optional[Mapping[str, object]] = None
    if isinstance(remote_rels, Mapping):
        direct = remote_rels.get(selected_ver)
        if isinstance(direct, Mapping):
            remote_src = direct
        else:
            for rk, rv in remote_rels.items():
                if type(rk) is str and isinstance(rv, Mapping):
                    try:
                        if _parse_semver4(rk).canonical_str() == selected_ver:
                            remote_src = rv
                            break
                    except ValueError:
                        continue

    cur_rec: dict[str, object] = {
        k: remote_src[k] for k in ("dependencies", "urgency", "type", "summary")
        if isinstance(remote_src, Mapping) and k in remote_src
    }
    cur_rec.update({
        "version": selected_ver, "sha256": actual_sha,
        "filename": std_zip_name, "status": "active", "yanked": False,
    })
    merged_rels[selected_ver] = cur_rec
    version_map[selected_ver] = _parse_semver4(selected_ver)
    sorted_vers = [k for k, _sv in sorted(version_map.items(), key=lambda item: item[1])]
    _atomic_write_json(mirror_core_dir / "index.json", {"module_id": "core", "versions": sorted_vers, "releases": merged_rels})


def _precompile_dir_bytecode(staging_dir: Path, final_dir: Path) -> None:
    """入暫存與目標目錄->靜默預編雙階pyc供-B子程序快取命中->回None"""
    import py_compile
    import warnings

    staging_raw = str(staging_dir)
    final_raw = str(final_dir)
    stack: list[str] = [staging_raw]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        while stack:
            cur_dir = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    entries = list(it)
            except OSError:
                continue
            for ent in entries:
                if ent.name == "__pycache__" or ent.is_symlink() or _is_reparse_or_symlink(Path(ent.path)):
                    continue
                try:
                    if ent.is_dir(follow_symlinks=False):
                        stack.append(ent.path)
                    elif ent.name.endswith(".py") and ent.is_file(follow_symlinks=False):
                        rel_py = os.path.relpath(ent.path, staging_raw)
                        final_py = os.path.join(final_raw, rel_py)
                        for opt_lvl in (0, 1):
                            py_compile.compile(
                                ent.path,
                                dfile=final_py,
                                doraise=False,
                                optimize=opt_lvl,
                                quiet=2,
                            )
                except OSError:
                    continue


def _deploy_core_from_provider(
    host_dir: Path,
    yscb_root: Path,
    provider: str,
    *,
    pinned_version: Optional[str],
    ignore_sha256: bool = False,
) -> str:
    """入雙根、provider與釘選版號->拉取驗雜湊解壓寫鏡像並原子替換.modules/core->回版號"""
    _assert_safe_local_path(yscb_root, allow_missing_leaf=True)
    idx_bytes = _fetch_bytes_from_source(_join_provider_subpath(provider, "core", "index.json"), host_dir, _MAX_JSON_BYTES)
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
            archive_name, zip_loc = cand_arc, cand_loc
            break
        except (FileNotFoundError, _BootstrapTransportError) as exc:
            if isinstance(exc, _BootstrapTransportError) and exc.http_status != 404:
                raise
            last_fetch_exc = exc
    if zip_bytes is None:
        if last_fetch_exc is not None:
            raise last_fetch_exc
        raise RuntimeError(f"Core archive not found for version {selected_ver}.")

    import hashlib
    import uuid

    actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
    if not ignore_sha256:
        if expected_sha is None:
            try:
                sha_raw = _fetch_bytes_from_source(f"{zip_loc}.sha256", host_dir, 4096).decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise _BootstrapPayloadFormatError(f"Malformed core sha256 sidecar: {exc}") from exc
            expected_sha = sha_raw.split()[0].lower() if sha_raw else ""
        if not expected_sha or actual_sha != expected_sha.lower():
            raise _BootstrapNonFallbackError(f"SHA-256 mismatch for core {selected_ver}: expected {expected_sha!r}, got {actual_sha!r}")

    modules_dir = yscb_root / ".modules"
    modules_dir.mkdir(parents=True, exist_ok=True)
    tok = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    staging_dir, backup_dir, target_dir = modules_dir / f".staging_core_{tok}", modules_dir / f".backup_core_{tok}", modules_dir / "core"
    inner_tmp: Optional[Path] = None
    try:
        _validate_and_extract_zip(zip_bytes, staging_dir)
        if not (staging_dir / "manifest.json").is_file() and (staging_dir / "core" / "manifest.json").is_file():
            inner_tmp = modules_dir / f".inner_core_{tok}"
            _replace_with_nt_retry(staging_dir / "core", inner_tmp)
            _rmtree_safe(staging_dir)
            _replace_with_nt_retry(inner_tmp, staging_dir)
            inner_tmp = None
        if not (staging_dir / "manifest.json").is_file():
            raise _BootstrapNonFallbackError("Extracted core archive is missing manifest.json.")
        if not _is_installed_core_healthy(staging_dir, selected_ver):
            raise _BootstrapNonFallbackError(f"Extracted core archive failed health or version check for {selected_ver}.")
        _deploy_configurable_templates(staging_dir, yscb_root)
        _precompile_dir_bytecode(staging_dir, target_dir)

        mirror_root = yscb_root / ".mirror"
        is_same_mirror = (
            not provider.strip().lower().startswith(("http://", "https://", "file://"))
            and (Path(provider.strip()) if Path(provider.strip()).is_absolute() else (host_dir / provider.strip())).resolve() == mirror_root.resolve()
        )
        if not is_same_mirror:
            _persist_verified_core_mirror(mirror_root / "core", idx_doc, selected_ver, archive_name, zip_bytes, actual_sha)

        ep_probe = yscb_root / ".cache" / "daemon" / "daemon.json"
        _assert_safe_local_path(ep_probe.parent, allow_missing_leaf=True)
        if ep_probe.is_file() and not _is_reparse_or_symlink(ep_probe):
            _try_stop_online_daemon_after_core_fix(yscb_root, staging_dir)

        if _is_reparse_or_symlink(target_dir):
            _rmtree_safe(target_dir)
        elif target_dir.exists():
            _replace_with_nt_retry(target_dir, backup_dir)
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
    """入host_dir->讀取yscb.config.json與yscb.config.local.json->回雙組態元組"""
    out: list[Optional[dict[str, object]]] = []
    for fname in (HOST_CONFIG_FILENAME, HOST_LOCAL_CONFIG_FILENAME):
        try:
            out.append(_read_json_file(host_dir / fname))
        except ValueError as exc:
            if not tolerate_corrupt:
                msg = str(exc)
                raise ValueError(msg if fname in msg else f"{fname}: {msg}") from exc
            out.append(None)
    return (out[0], out[1])


def _try_extract_safe_yscb_root_rel(cfg_doc: Optional[Mapping[str, object]], host_dir: Path, *, tolerate_invalid: bool) -> Optional[str]:
    """入組態與host_dir->提取純字串yscb_root並在容錯模式驗證->回str或None"""
    if not isinstance(cfg_doc, Mapping) or type(cfg_doc.get("yscb_root")) is not str:
        return None
    cand = str(cfg_doc["yscb_root"]).strip()
    if not cand or not tolerate_invalid:
        return cand or None
    try:
        _resolve_yscb_root_path(host_dir, cand)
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
    """入local組態->於init --fix剔除損毀或已被覆寫欄位->回乾淨字典"""
    if latest_local is None:
        return {}
    cleaned: dict[str, object] = {k: v for k, v in latest_local.items() if k in ("yscb_root", "default_provider")}
    if "yscb_root" in cleaned and (explicit_yscb_root_rel is not None or _try_extract_safe_yscb_root_rel(cleaned, host_dir, tolerate_invalid=True) is None):
        cleaned.pop("yscb_root", None)
    if "default_provider" in cleaned:
        raw_lp = cleaned["default_provider"]
        if explicit_provider is not None or type(raw_lp) is not str or not raw_lp.strip():
            cleaned.pop("default_provider", None)
        else:
            try:
                cleaned["default_provider"] = _normalize_bootstrap_local_source(raw_lp, host_dir, host_dir)
            except (OSError, ValueError, RuntimeError):
                cleaned.pop("default_provider", None)
    return cleaned


def _extract_config_str_field(cfg_doc: Optional[Mapping[str, object]], key: str, *, label: str, tolerate_invalid: bool = False) -> str:
    """入組態與鍵名->提取修剪純字串欄位->回str或拋型別錯"""
    if not isinstance(cfg_doc, Mapping) or key not in cfg_doc or cfg_doc[key] is None:
        return ""
    raw_v = cfg_doc[key]
    if type(raw_v) is str:
        return raw_v.strip()
    if tolerate_invalid:
        return ""
    raise _BootstrapConfigTypeError(f"Configuration field '{label}' must be a string or null, got {type(raw_v).__name__}.")


def _extract_core_install_record(base_cfg: Optional[Mapping[str, object]], *, tolerate_invalid: bool = False) -> Optional[Mapping[str, object]]:
    """入基底組態->驗證並提取installed_modules.core物件映射->回Mapping或None"""
    if not isinstance(base_cfg, Mapping) or base_cfg.get("installed_modules") is None:
        return None
    raw_im = base_cfg["installed_modules"]
    if not isinstance(raw_im, Mapping):
        if tolerate_invalid:
            return None
        raise _BootstrapConfigTypeError("Configuration field 'installed_modules' must be a JSON object.")
    raw_core = raw_im.get("core")
    if raw_core is None:
        return None
    if not isinstance(raw_core, Mapping):
        if tolerate_invalid:
            return None
        raise _BootstrapConfigTypeError("Configuration field 'installed_modules.core' must be a JSON object.")
    return raw_core


def _extract_strict_yscb_root_rel(base_cfg: Optional[Mapping[str, object]], local_cfg: Optional[Mapping[str, object]]) -> str:
    """入雙組態->依local優先於base提取非空純字串yscb_root->回str或拋ValueError"""
    for cfg_src in (local_cfg, base_cfg):
        if isinstance(cfg_src, Mapping) and "yscb_root" in cfg_src:
            raw_v = cfg_src["yscb_root"]
            if type(raw_v) is not str or not raw_v.strip():
                raise ValueError("Configuration field 'yscb_root' must be a non-empty string.")
            return raw_v.strip()
    return DEFAULT_YSCB_ROOT_REL


def _resolve_yscb_root_path(host_dir: Path, raw_yscb_root: str) -> Path:
    """入host_dir與yscb_root字串->攔截父穿越與symlink後解析絕對路徑->回Path"""
    cand = Path(raw_yscb_root.strip() or DEFAULT_YSCB_ROOT_REL)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative yscb_root: {raw_yscb_root!r}")
    if not cand.is_absolute() and any(seg == ".." or ":" in seg for seg in cand.parts):
        raise _BootstrapSecurityError(f"Refusing parent-traversing relative yscb_root: {raw_yscb_root!r}")
    raw_target = cand if cand.is_absolute() else (host_dir / cand)
    _assert_safe_local_path(raw_target, allow_missing_leaf=True)
    return raw_target.resolve()


def _normalize_bootstrap_local_source(raw_source: str, host_dir: Path, caller_cwd: Path) -> str:
    """入來源字串與雙目錄->驗證HTTP(S)/file://或本機路徑並正規化->回str"""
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
        _ = _resolve_local_source_path(clean, host_dir)
        return clean
    cand = Path(clean)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise _BootstrapSecurityError(f"Refusing half-qualified drive or root-relative bootstrap source: {clean}")
    if cand.is_absolute():
        _assert_safe_local_path(cand, allow_missing_leaf=True)
        return clean
    if caller_cwd == host_dir:
        _assert_safe_local_path(host_dir / cand, allow_missing_leaf=True)
        return clean
    resolved_src = (caller_cwd / cand).resolve()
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
    "p = DataclassCodec.encode_object(DaemonStopControl(force=False)); "
    "(query_daemon_control(c, r, FrameKind.CONTROL_STOP, p, timeout_ms=3000) "
    "if probe_daemon_endpoint(c, r) is not None else None)"
)


def _is_pid_alive_bootstrap(pid: int) -> bool:
    """入PID->跨平台探測進程是否存活->回bool"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes, k32.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
        k32.WaitForSingleObject.argtypes, k32.WaitForSingleObject.restype = (wintypes.HANDLE, wintypes.DWORD), wintypes.DWORD
        k32.CloseHandle.argtypes, k32.CloseHandle.restype = (wintypes.HANDLE,), wintypes.BOOL
        handle = k32.OpenProcess(
            _WIN_SYNCHRONIZE | _WIN_PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            pid,
        )
        if not handle:
            return int(ctypes.get_last_error()) == _WIN_ERROR_ACCESS_DENIED
        try:
            return int(k32.WaitForSingleObject(handle, 0)) == _WIN_WAIT_TIMEOUT
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _try_stop_online_daemon_after_core_fix(yscb_root: Path, verified_core_dir: Optional[Path] = None) -> None:
    """入yscb_root與驗證後core目錄->嘗試通知線上Daemon優雅停機並清理失效端點->回None"""
    ep_file = yscb_root / ".cache" / "daemon" / "daemon.json"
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
        try:
            ep_file.unlink(missing_ok=True)
        except OSError:
            pass
        return
    eff_core = verified_core_dir if verified_core_dir is not None else (yscb_root / ".modules" / "core")
    if not eff_core.is_dir() or _is_reparse_or_symlink(eff_core):
        return
    sub_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    sub_env.update({
        "PYTHONPATH": str(eff_core.resolve()), "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1",
    })
    import subprocess

    safe_flags = ("-P",) if sys.version_info >= (3, 11) else ()
    win_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-s", *safe_flags, "-c", _ISOLATED_DAEMON_STOP_SNIPPET, str(yscb_root)],
            cwd=str(yscb_root), stdin=subprocess.DEVNULL, env=sub_env,
            capture_output=True, timeout=5.0, check=False, creationflags=win_flags,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if not _is_pid_alive_bootstrap(old_pid):
            if os.path.lexists(ep_file) and not _is_reparse_or_symlink(ep_file):
                try:
                    ep_file.unlink(missing_ok=True)
                except OSError:
                    pass
            break
        time.sleep(0.025)


def _is_installed_core_healthy(core_dir: Path, expected_ver: str) -> bool:
    """入core目錄與預期版號->核驗manifest版號及核心套件結構齊備->回bool"""
    try:
        _assert_safe_local_path(core_dir, allow_missing_leaf=True)
    except RuntimeError:
        return False
    mf_path, pkg_dir = core_dir / "manifest.json", core_dir / "core"
    required_files = (
        mf_path, pkg_dir / "__init__.py", pkg_dir / "foundation" / "__init__.py",
        pkg_dir / "surface" / "__init__.py", pkg_dir / "surface" / "cli" / "__init__.py",
        pkg_dir / "surface" / "bootstrap" / "__init__.py",
    )
    if any(_is_reparse_or_symlink(p) or not p.is_file() for p in required_files):
        return False
    idx_path = core_dir / "tasks.index.json"
    if os.path.lexists(idx_path) and _is_reparse_or_symlink(idx_path):
        return False
    try:
        mf_doc = _read_json_file(mf_path)
    except (OSError, ValueError, RuntimeError):
        return False
    if mf_doc is None or type(mf_doc.get("id")) is not str or str(mf_doc["id"]).strip() != "core":
        return False
    raw_ver = mf_doc.get("version")
    if type(raw_ver) is not str or not raw_ver.strip():
        return False
    try:
        exp_sv, dsk_sv = _parse_semver4(expected_ver), _parse_semver4(raw_ver.strip())
    except ValueError:
        return False
    return (exp_sv.triple == dsk_sv.triple) if exp_sv.is_build else (exp_sv == dsk_sv)


def _has_safe_mirror_core_index(mirror_root: Path) -> bool:
    """入鏡像根目錄->檢查.mirror/core/index.json為非連結常規檔->回bool"""
    idx = mirror_root / "core" / "index.json"
    return idx.is_file() and not any(_is_reparse_or_symlink(p) for p in (mirror_root, mirror_root / "core", idx))


def _parse_offline_cli_token(tok: str) -> tuple[bool, Optional[bool]]:
    """入CLI旗標->解析--offline/--no-offline/--offline=<bool>->回(匹配,布林或None)"""
    low = tok.lower()
    if low == "--offline":
        return (True, True)
    if low == "--no-offline":
        return (True, False)
    if low.startswith("--offline="):
        raw_v = tok.split("=", 1)[1].strip().lower()
        if raw_v in _TRUTHY_OFFLINE_VALUES:
            return (True, True)
        if raw_v in ("0", "false", "no", "off"):
            return (True, False)
        return (True, None)
    return (False, None)


def _consume_value_opt(argv: Sequence[str], idx: int, opt_name: str) -> tuple[bool, Optional[str], int]:
    """入argv與索引->解析--opt=val或--opt val->回(匹配,非空值或None,下一個索引)"""
    tok = argv[idx]
    prefix = f"{opt_name}="
    if tok.startswith(prefix):
        val = tok[len(prefix) :].strip()
        return (True, val or None, idx + 1)
    if tok == opt_name:
        if idx + 1 >= len(argv) or not argv[idx + 1].strip() or argv[idx + 1].strip().startswith("-"):
            return (True, None, idx + 1)
        return (True, argv[idx + 1].strip(), idx + 2)
    return (False, None, idx)


def _deploy_with_mirror_fallback(
    host_dir: Path,
    yscb_root: Path,
    provider: str,
    *,
    pinned_version: Optional[str],
    ignore_sha256: bool,
    allow_mirror_fallback: bool,
) -> str:
    """入部署參數->優先自provider部署，可容錯失敗且允許時退回本地鏡像->回已部署版號"""
    mirror_root = yscb_root / ".mirror"
    can_fb = allow_mirror_fallback and _has_safe_mirror_core_index(mirror_root) and provider != str(mirror_root)
    try:
        return _deploy_core_from_provider(host_dir, yscb_root, provider, pinned_version=pinned_version, ignore_sha256=ignore_sha256)
    except (_BootstrapNonFallbackError, _BootstrapBadArchiveError):
        raise
    except _BootstrapPayloadFormatError:
        if can_fb and provider.strip().lower().startswith(("http://", "https://")):
            return _deploy_core_from_provider(host_dir, yscb_root, str(mirror_root), pinned_version=pinned_version, ignore_sha256=ignore_sha256)
        raise
    except (OSError, RuntimeError, _BootstrapTransportError):
        if can_fb:
            return _deploy_core_from_provider(host_dir, yscb_root, str(mirror_root), pinned_version=pinned_version, ignore_sha256=ignore_sha256)
        raise


@dataclass(frozen=True, slots=True)
class _BootstrapCommonFlags:
    """引導指令共用旗標解析結果（不可變）。"""

    ignore_sha: bool
    allow_mutation: bool
    cli_offline: bool
    remaining: tuple[str, ...]
    exit_code: Optional[int] = None


def _parse_bootstrap_common_flags(
    argv: Sequence[str],
    *,
    cmd_name: str,
    usage_line: str,
    value_opts: frozenset[str],
    json_mode: bool,
) -> _BootstrapCommonFlags:
    """解析 init / self-update 共用前導旗標與 --help/--approve/--offline 防呆；回傳不可變結構。"""
    ignore_sha = allow_mutation = cli_offline = False
    remaining: list[str] = []
    idx = 0
    while idx < len(argv):
        tok = argv[idx]
        if tok in value_opts:
            remaining.append(tok)
            if idx + 1 < len(argv):
                remaining.append(argv[idx + 1])
                idx += 2
                continue
            idx += 1
            continue
        if tok == "--":
            if idx + 1 < len(argv):
                rc = _boot_err(json_mode, f"Unexpected positional argument for 'yscb {cmd_name}': {argv[idx + 1]}", "codec_validation_failed", exit_code=2)
                return _BootstrapCommonFlags(ignore_sha, allow_mutation, cli_offline, (), exit_code=rc)
            break
        if tok in ("-h", "--help"):
            rc = _emit_bootstrap_help(usage_line, [cmd_name], json_mode=json_mode)
            return _BootstrapCommonFlags(ignore_sha, allow_mutation, cli_offline, (), exit_code=rc)
        if tok in ("--json", "--cold", "--profile", "--profile-mem"):
            idx += 1
            continue
        if tok == "--approve" or tok.startswith("--approve="):
            rc = _boot_err(
                json_mode,
                f"Bootstrap primitive 'yscb {cmd_name}' uses '--allow-bootstrap-mutation' instead of '--approve'.",
                "security_gated",
                exit_code=4,
                remediation="Re-run with '--allow-bootstrap-mutation' after explicit human approval.",
            )
            return _BootstrapCommonFlags(ignore_sha, allow_mutation, cli_offline, (), exit_code=rc)
        m_off, off_val = _parse_offline_cli_token(tok)
        if m_off:
            if off_val is None:
                rc = _boot_err(json_mode, f"Invalid boolean literal for '--offline=': {tok.split('=', 1)[1]!r}", "codec_validation_failed", exit_code=2)
                return _BootstrapCommonFlags(ignore_sha, allow_mutation, cli_offline, (), exit_code=rc)
            cli_offline, idx = off_val, idx + 1
            continue
        if tok == "--ignore-sha256":
            ignore_sha, idx = True, idx + 1
            continue
        if tok == "--allow-bootstrap-mutation":
            allow_mutation, idx = True, idx + 1
            continue
        remaining.append(tok)
        idx += 1
    return _BootstrapCommonFlags(ignore_sha, allow_mutation, cli_offline, tuple(remaining))


@dataclass(frozen=True, slots=True)
class _InitCliOptions:
    """凍結 init 子命令旗標解析結果。"""

    provider_arg: Optional[str]
    yscb_root_rel: Optional[str]
    fix_mode: bool
    ignore_sha: bool
    allow_mutation: bool
    cli_offline: bool
    exit_code: Optional[int] = None


def _parse_init_options(argv: Sequence[str], *, json_mode: bool) -> _InitCliOptions:
    """入init參數->解析共旗標與--fix/--provider/--yscb-root->回不可變結構"""
    common = _parse_bootstrap_common_flags(
        argv,
        cmd_name="init",
        usage_line="Usage: yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--offline] [--fix] [--ignore-sha256] [--allow-bootstrap-mutation]\n",
        value_opts=frozenset({"--provider", "--yscb-root"}),
        json_mode=json_mode,
    )
    if common.exit_code is not None:
        return _InitCliOptions(None, None, False, common.ignore_sha, common.allow_mutation, common.cli_offline, exit_code=common.exit_code)
    provider_arg: Optional[str] = None
    yscb_root_rel: Optional[str] = None
    fix_mode = False
    rem = common.remaining
    idx = 0
    while idx < len(rem):
        tok = rem[idx]
        if tok == "--fix":
            fix_mode, idx = True, idx + 1
            continue
        m_p, p_val, nxt_i = _consume_value_opt(rem, idx, "--provider")
        if m_p:
            if p_val is None:
                rc = _boot_err(json_mode, "Option '--provider' requires a non-empty value.", "codec_validation_failed", exit_code=2)
                return _InitCliOptions(None, None, fix_mode, common.ignore_sha, common.allow_mutation, common.cli_offline, exit_code=rc)
            provider_arg, idx = p_val, nxt_i
            continue
        m_r, r_val, nxt_i = _consume_value_opt(rem, idx, "--yscb-root")
        if m_r:
            if r_val is None:
                rc = _boot_err(json_mode, "Option '--yscb-root' requires a non-empty value.", "codec_validation_failed", exit_code=2)
                return _InitCliOptions(None, None, fix_mode, common.ignore_sha, common.allow_mutation, common.cli_offline, exit_code=rc)
            yscb_root_rel, idx = r_val, nxt_i
            continue
        rc = _boot_err(json_mode, f"Unknown option for 'yscb init': {tok}", "codec_validation_failed", exit_code=2)
        return _InitCliOptions(None, None, fix_mode, common.ignore_sha, common.allow_mutation, common.cli_offline, exit_code=rc)
    return _InitCliOptions(provider_arg, yscb_root_rel, fix_mode, common.ignore_sha, common.allow_mutation, common.cli_offline)


def _try_already_initialized_init_result(
    latest_existing: Mapping[str, object],
    yscb_root: Path,
    pinned_core_ver: Optional[str],
    *,
    json_mode: bool,
) -> Optional[int]:
    """入現有組態與核心版號->驗已初始化核心健康度，健康時輸出已完成結果，否則回None或錯誤碼"""
    try:
        if not pinned_core_ver:
            raise ValueError("missing")
        _parse_semver4(pinned_core_ver)
    except ValueError:
        return _boot_err(
            json_mode,
            f"Existing {HOST_CONFIG_FILENAME} is missing a valid pinned SemVer4 version for 'core'. Pass '--fix' to repair.",
            "config_invalid",
            remediation="Run 'python yscb.py init --fix'.",
        )
    if not _is_installed_core_healthy(yscb_root / ".modules" / "core", pinned_core_ver):
        return None
    im_raw = latest_existing.get("installed_modules")
    pending_mods = sorted(
        str(k)
        for k in (im_raw.keys() if isinstance(im_raw, dict) else ())
        if isinstance(k, str)
        and k != "core"
        and not (yscb_root / ".modules" / k / "manifest.json").is_file()
    )
    pending_hint = (
        f" Pending modules ({', '.join(pending_mods[:4])}): run 'python yscb.py restore' to materialize."
        if pending_mods
        else ""
    )
    return _emit_bootstrap_result(
        json_mode=json_mode,
        ok=True,
        human_msg=f"Workspace already initialized at {yscb_root} (pass --fix to repair).{pending_hint}",
        value={"yscb_root": str(yscb_root), "already_initialized": True, "pending_modules": pending_mods},
        exit_code=0,
    )


def _handle_init(argv: Sequence[str], host_dir: Path, caller_cwd: Path, *, json_mode: bool = False) -> int:
    """入init參數與雙目錄->驗權限持鎖部署或修復core並寫入組態->回退出碼"""
    opts = _parse_init_options(argv, json_mode=json_mode)
    if opts.exit_code is not None:
        return opts.exit_code
    provider_arg, yscb_root_rel = opts.provider_arg, opts.yscb_root_rel
    fix_mode, ignore_sha, allow_mutation, cli_offline = opts.fix_mode, opts.ignore_sha, opts.allow_mutation, opts.cli_offline

    if fix_mode or ignore_sha:
        gate_rc = _check_bootstrap_mutation_gate(
            "yscb init --fix" if fix_mode else "yscb init --ignore-sha256",
            allow_mutation=allow_mutation, json_mode=json_mode, host_dir=host_dir, yscb_root_override=yscb_root_rel,
        )
        if gate_rc is not None:
            return gate_rc

    cfg_path = host_dir / HOST_CONFIG_FILENAME
    try:
        existing, local_cfg = _load_host_configs(host_dir, tolerate_corrupt=fix_mode)
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Unsafe host configuration path: {exc}", "security_gated", exit_code=4)
    except (OSError, ValueError, RuntimeError) as exc:
        return _boot_err(json_mode, f"Error reading host configuration: {exc}", "config_invalid", exit_code=1)

    if (existing is not None or local_cfg is not None) and not fix_mode and (provider_arg is not None or yscb_root_rel is not None or ignore_sha):
        gate_rc = _check_bootstrap_mutation_gate("yscb init (overwrite existing workspace)", allow_mutation=allow_mutation, json_mode=json_mode, host_dir=host_dir, yscb_root_override=yscb_root_rel)
        if gate_rc is not None:
            return gate_rc

    norm_provider_arg: Optional[str] = None
    if provider_arg is not None:
        try:
            norm_provider_arg = _normalize_bootstrap_local_source(provider_arg, host_dir, caller_cwd)
        except _BootstrapSecurityError as exc:
            return _boot_err(json_mode, f"Unsafe provider path '{provider_arg}': {exc}", "security_gated", exit_code=4)
        except (OSError, ValueError, RuntimeError) as exc:
            return _boot_err(json_mode, f"Invalid provider '{provider_arg}': {exc}", "package_integrity_error", exit_code=1)

    def _sanitize_prov(raw_prov: str) -> str:
        if not raw_prov or not fix_mode:
            return raw_prov
        try:
            return _normalize_bootstrap_local_source(raw_prov, host_dir, host_dir)
        except (OSError, ValueError, RuntimeError):
            return ""

    offline_active = cli_offline or _is_boot_offline_env()
    try:
        if not fix_mode and (existing is not None or local_cfg is not None):
            if yscb_root_rel is None:
                _extract_strict_yscb_root_rel(existing, local_cfg)
            _extract_config_str_field(existing, "default_provider", label="default_provider")
            _extract_config_str_field(local_cfg, "default_provider", label="local.default_provider")
            chk_core = _extract_core_install_record(existing)
            _extract_config_str_field(chk_core, "version", label="installed_modules.core.version")
            _extract_config_str_field(chk_core, "provider", label="installed_modules.core.provider")

        persisted_root_rel = yscb_root_rel or _try_extract_safe_yscb_root_rel(existing, host_dir, tolerate_invalid=fix_mode) or DEFAULT_YSCB_ROOT_REL
        eff_root_rel = yscb_root_rel or _try_extract_safe_yscb_root_rel(local_cfg, host_dir, tolerate_invalid=fix_mode) or persisted_root_rel
        yscb_root = _resolve_yscb_root_path(host_dir, eff_root_rel)
        lock_roots: list[Path] = [yscb_root]
        prev_rel = _try_extract_safe_yscb_root_rel(local_cfg, host_dir, tolerate_invalid=True) or _try_extract_safe_yscb_root_rel(existing, host_dir, tolerate_invalid=True)
        if prev_rel:
            try:
                prev_root = _resolve_yscb_root_path(host_dir, prev_rel)
                if prev_root != yscb_root:
                    lock_roots.append(prev_root)
            except (OSError, ValueError, RuntimeError):
                pass

        with _bootstrap_exclusive_locks(lock_roots):
            latest_existing, latest_local = _load_host_configs(host_dir, tolerate_corrupt=fix_mode)
            if (latest_existing is not None or latest_local is not None) and not fix_mode and (provider_arg is not None or yscb_root_rel is not None or ignore_sha):
                gate_rc = _check_bootstrap_mutation_gate("yscb init (overwrite existing workspace)", allow_mutation=allow_mutation, json_mode=json_mode, host_dir=host_dir, yscb_root_override=yscb_root_rel)
                if gate_rc is not None:
                    return gate_rc
            sanitized_local = _sanitize_local_host_config_for_fix(latest_local, host_dir, explicit_yscb_root_rel=yscb_root_rel, explicit_provider=norm_provider_arg) if fix_mode else {}
            eff_local = sanitized_local if fix_mode else latest_local
            persisted_root_rel = yscb_root_rel or _try_extract_safe_yscb_root_rel(latest_existing, host_dir, tolerate_invalid=fix_mode) or DEFAULT_YSCB_ROOT_REL
            eff_root_rel = yscb_root_rel or _try_extract_safe_yscb_root_rel(eff_local, host_dir, tolerate_invalid=fix_mode) or persisted_root_rel
            yscb_root = _resolve_yscb_root_path(host_dir, eff_root_rel)

            base_dflt = _sanitize_prov(_extract_config_str_field(latest_existing, "default_provider", label="default_provider", tolerate_invalid=fix_mode))
            core_rec = _extract_core_install_record(latest_existing, tolerate_invalid=fix_mode)
            core_prov = _sanitize_prov(_extract_config_str_field(core_rec, "provider", label="installed_modules.core.provider", tolerate_invalid=fix_mode))
            loc_dflt = _sanitize_prov(_extract_config_str_field(eff_local, "default_provider", label="local.default_provider", tolerate_invalid=fix_mode))
            fb_url = DEFAULT_PROVIDER_URL if (latest_existing is None or fix_mode) else ""
            persisted_provider = norm_provider_arg or base_dflt or core_prov or fb_url
            persisted_core_provider = norm_provider_arg or core_prov or base_dflt or fb_url
            eff_provider = norm_provider_arg or loc_dflt or core_prov or base_dflt or fb_url

            pinned_core_ver: Optional[str] = None
            if not fix_mode and latest_existing is not None:
                raw_v = _extract_config_str_field(core_rec, "version", label="installed_modules.core.version")
                pinned_core_ver = raw_v or None
                if not eff_provider:
                    return _boot_err(json_mode, f"Existing {HOST_CONFIG_FILENAME} is missing a valid provider for 'core'. Pass '--fix' or '--provider=<url_or_path>' to repair.", "config_invalid", remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'.")
                if provider_arg is None and yscb_root_rel is None:
                    already_rc = _try_already_initialized_init_result(
                        latest_existing, yscb_root, pinned_core_ver, json_mode=json_mode
                    )
                    if already_rc is not None:
                        return already_rc

            mirror_root = yscb_root / ".mirror"
            deploy_provider = eff_provider
            if offline_active and eff_provider.lower().startswith(("http://", "https://")):
                if provider_arg is None and _has_safe_mirror_core_index(mirror_root):
                    deploy_provider = str(mirror_root)
                else:
                    return _boot_err(json_mode, f"Offline mode is active; refusing remote provider '{eff_provider}'.", "transport_lost")

            deployed_ver = _deploy_with_mirror_fallback(
                host_dir, yscb_root, deploy_provider,
                pinned_version=None if fix_mode else pinned_core_ver,
                ignore_sha256=ignore_sha, allow_mirror_fallback=(provider_arg is None),
            )
            _sync_init_workspace_configs(
                host_dir, cfg_path, yscb_root, latest_existing, latest_local, sanitized_local,
                persisted_root_rel=persisted_root_rel, persisted_provider=persisted_provider,
                persisted_core_provider=persisted_core_provider, deployed_ver=deployed_ver,
                fix_mode=fix_mode, sanitize_prov=_sanitize_prov,
            )
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Security violation initializing workspace: {exc}", "security_gated", exit_code=4)
    except _BootstrapConfigTypeError as exc:
        return _boot_err(json_mode, f"Invalid host configuration: {exc}", "config_invalid")
    except (_BootstrapTransportError, TimeoutError, ConnectionError) as exc:
        return _boot_err(json_mode, f"Network transport error initializing workspace: {exc}", "transport_lost")
    except (OSError, ValueError, RuntimeError, _BootstrapBadArchiveError) as exc:
        return _boot_err(json_mode, f"Error initializing workspace: {exc}", "package_integrity_error")

    return _emit_bootstrap_result(
        json_mode=json_mode, ok=True,
        human_msg=f"Initialized YS-Codebase workspace at {yscb_root} with core {deployed_ver}.",
        value={"yscb_root": str(yscb_root), "core_version": deployed_ver, "already_initialized": False},
        exit_code=0,
    )


def _sync_init_workspace_configs(
    host_dir: Path,
    cfg_path: Path,
    yscb_root: Path,
    latest_existing: Optional[dict[str, object]],
    latest_local: Optional[dict[str, object]],
    sanitized_local: dict[str, object],
    *,
    persisted_root_rel: str,
    persisted_provider: str,
    persisted_core_provider: str,
    deployed_ver: str,
    fix_mode: bool,
    sanitize_prov: Callable[[str], str],
) -> None:
    """入組態上下文->原子同步config.project.json、yscb.config.json與local組態->回None"""
    core_proj_cfg = yscb_root / "config" / "core" / "config.project.json"
    rewrite_proj = not core_proj_cfg.exists()
    preserved_proj: Optional[dict[str, object]] = None
    if not rewrite_proj and fix_mode:
        try:
            proj_doc = _read_json_file(core_proj_cfg)
        except ValueError:
            proj_doc = None
        if not isinstance(proj_doc, dict):
            rewrite_proj = True
        elif "project_root" not in proj_doc or (
            proj_doc["project_root"] is not None
            and (type(proj_doc["project_root"]) is not str or not str(proj_doc["project_root"]).strip())
        ):
            preserved_proj, rewrite_proj = dict(proj_doc), True
    if rewrite_proj:
        next_proj = dict(preserved_proj) if preserved_proj is not None else {}
        next_proj["project_root"] = "./"
        _atomic_write_json(core_proj_cfg, next_proj)

    if latest_existing is not None and fix_mode:
        out_doc: dict[str, object] = {k: v for k, v in latest_existing.items() if k in ("yscb_root", "default_provider", "installed_modules")}
    else:
        out_doc = dict(latest_existing) if latest_existing is not None else {}
    out_doc["yscb_root"], out_doc["default_provider"] = persisted_root_rel, persisted_provider

    inst_map: dict[str, object] = {}
    inst_raw = out_doc.get("installed_modules")
    if isinstance(inst_raw, dict):
        for mod_k, mod_v in inst_raw.items():
            if not fix_mode:
                inst_map[mod_k] = mod_v
            elif (
                type(mod_k) is str and mod_k == mod_k.strip() and mod_k != "core"
                and mod_k not in _BOOT_RESERVED_NON_MODULE_IDS and _BOOT_MODULE_ID_RE.fullmatch(mod_k) is not None
                and isinstance(mod_v, dict)
                and all(type(mod_v.get(f)) is str and str(mod_v[f]).strip() for f in ("version", "provider", "installed_at"))
            ):
                try:
                    parsed_mv = _parse_semver4(str(mod_v["version"]).strip())
                except ValueError:
                    continue
                clean_prov = sanitize_prov(str(mod_v["provider"]).strip())
                if clean_prov:
                    inst_map[mod_k] = {"version": parsed_mv.canonical_str(), "provider": clean_prov, "installed_at": str(mod_v["installed_at"]).strip()}
    inst_map["core"] = {"version": deployed_ver, "provider": persisted_core_provider, "installed_at": _utc_now_iso()}
    out_doc["installed_modules"] = inst_map
    _atomic_write_json(cfg_path, out_doc)

    local_cfg_path = host_dir / HOST_LOCAL_CONFIG_FILENAME
    if fix_mode and os.path.lexists(local_cfg_path) and (latest_local is None or sanitized_local != latest_local):
        _atomic_write_json(local_cfg_path, sanitized_local, explicit_mode=0o600)


def _resolve_configured_self_update_url(host_dir: Path, script_host_dir: Path) -> str:
    """入雙目錄->自工作區組態推導伴隨yscb.py來源，未配置時回預設URL->回來源字串"""
    for cand_hd in (host_dir.resolve(), *(() if script_host_dir == host_dir.resolve() else (script_host_dir,))):
        try:
            b_cfg, l_cfg = _load_host_configs(cand_hd, tolerate_corrupt=True)
            if not isinstance(b_cfg, Mapping):
                continue
            local_prov = _extract_config_str_field(l_cfg, "default_provider", label="local.default_provider")
            core_rec = _extract_core_install_record(b_cfg)
            core_prov = _extract_config_str_field(core_rec, "provider", label="installed_modules.core.provider")
            base_prov = _extract_config_str_field(b_cfg, "default_provider", label="default_provider")
            eff_prov = (local_prov or core_prov or base_prov).strip()
            if not eff_prov:
                continue
            derived = _join_provider_subpath(eff_prov, "yscb.py")
            if derived.lower().startswith(("http://", "https://", "file://")):
                return derived
            cand_p = Path(derived)
            return str(cand_p if cand_p.is_absolute() else (cand_hd / cand_p))
        except _BootstrapSecurityError:
            raise
        except (OSError, ValueError, RuntimeError):
            continue
    return DEFAULT_SELF_UPDATE_URL


def _handle_self_update(
    argv: Sequence[str],
    host_dir: Path,
    caller_cwd: Path,
    script_path: Path,
    *,
    json_mode: bool = False,
) -> int:
    """入self-update參數->驗審批拉取驗雜湊與AST後原子替換yscb.py->回退出碼"""
    common = _parse_bootstrap_common_flags(
        argv,
        cmd_name="self-update",
        usage_line="Usage: yscb self-update [--url=<url_or_path>] [--sha256=<hex>] [--offline] [--ignore-sha256] [--allow-bootstrap-mutation]\n",
        value_opts=frozenset({"--url", "--sha256"}),
        json_mode=json_mode,
    )
    if common.exit_code is not None:
        return common.exit_code
    target_url: Optional[str] = None
    expected_sha: Optional[str] = None
    ignore_sha, allow_mutation, cli_offline = common.ignore_sha, common.allow_mutation, common.cli_offline

    rem = common.remaining
    idx = 0
    while idx < len(rem):
        tok = rem[idx]
        m_u, u_val, nxt_i = _consume_value_opt(rem, idx, "--url")
        if m_u:
            if u_val is None:
                return _boot_err(json_mode, "Option '--url' requires a non-empty value.", "codec_validation_failed", exit_code=2)
            target_url, idx = u_val, nxt_i
            continue
        m_s, s_val, nxt_i = _consume_value_opt(rem, idx, "--sha256")
        if m_s:
            if s_val is None:
                return _boot_err(json_mode, "Option '--sha256' requires a non-empty hex value.", "codec_validation_failed", exit_code=2)
            cand_sha = s_val.lower()
            if not _BOOT_HEX64_RE.fullmatch(cand_sha):
                return _boot_err(json_mode, "Option '--sha256' must be a 64-character lowercase hexadecimal digest.", "codec_validation_failed", exit_code=2)
            expected_sha, idx = cand_sha, nxt_i
            continue
        return _boot_err(json_mode, f"Unknown option for 'yscb self-update': {tok}", "codec_validation_failed", exit_code=2)

    script_host_dir = script_path.parent.resolve()
    for gate_hd in (script_host_dir, *(() if host_dir.resolve() == script_host_dir else (host_dir,))):
        gate_rc = _check_bootstrap_mutation_gate("yscb self-update", allow_mutation=allow_mutation, json_mode=json_mode, host_dir=gate_hd)
        if gate_rc is not None:
            return gate_rc

    offline_active = cli_offline or _is_boot_offline_env()
    try:
        resolved_target = (
            _normalize_bootstrap_local_source(target_url, host_dir, caller_cwd)
            if target_url is not None
            else _resolve_configured_self_update_url(host_dir, script_host_dir)
        )
        eff_url = resolved_target
        if offline_active and eff_url.lower().startswith(("http://", "https://")):
            return _boot_err(json_mode, f"Offline mode is active; refusing remote self-update URL '{eff_url}'.", "transport_lost")
        script_bytes = _fetch_bytes_from_source(eff_url, host_dir, 4 * 1024 * 1024)
        if not ignore_sha:
            import hashlib

            if expected_sha is None:
                sha_raw = _fetch_bytes_from_source(f"{eff_url}.sha256", host_dir, 4096).decode("utf-8").strip()
                expected_sha = sha_raw.split()[0].lower() if sha_raw else ""
            actual_sha = hashlib.sha256(script_bytes).hexdigest().lower()
            if not expected_sha or actual_sha != expected_sha:
                raise RuntimeError(f"SHA-256 verification failed for yscb.py: expected {expected_sha!r}, got {actual_sha!r}")
        import ast

        parsed_ast = ast.parse(script_bytes.decode("utf-8"), filename="yscb.py")
        if not any(isinstance(n, ast.FunctionDef) and n.name == "main" for n in parsed_ast.body):
            raise RuntimeError("Downloaded yscb.py failed structural AST validation (missing main()).")
        lock_root: Optional[Path] = None
        seen_roots: list[Path] = []
        for cand_hd in (script_host_dir, host_dir.resolve()):
            try:
                b_cfg, l_cfg = _load_host_configs(cand_hd, tolerate_corrupt=True)
                if isinstance(b_cfg, Mapping):
                    cand_r = _resolve_yscb_root_path(cand_hd, _extract_strict_yscb_root_rel(b_cfg, l_cfg))
                    if cand_r.is_dir() and not _is_reparse_or_symlink(cand_r):
                        if lock_root is None:
                            lock_root = cand_r
                        if cand_r not in seen_roots:
                            seen_roots.append(cand_r)
            except (OSError, ValueError, RuntimeError):
                continue
        if lock_root is not None:
            with _bootstrap_exclusive_lock(lock_root):
                _atomic_write_bytes(script_path, script_bytes)
        else:
            _atomic_write_bytes(script_path, script_bytes)
        for cand_r in seen_roots:
            cache_dir = cand_r / ".cache"
            core_cache_dir = cache_dir / "core"
            upd_cache = core_cache_dir / "update_check.json"
            if (
                not _is_reparse_or_symlink(cache_dir)
                and not _is_reparse_or_symlink(core_cache_dir)
                and not _is_reparse_or_symlink(upd_cache)
                and upd_cache.is_file()
            ):
                try:
                    upd_cache.unlink()
                except OSError:
                    pass
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Self-update blocked by security policy: {exc}", "security_gated", exit_code=4)
    except (_BootstrapTransportError, TimeoutError, ConnectionError) as exc:
        return _boot_err(json_mode, f"Self-update network error: {exc}", "transport_lost")
    except (OSError, ValueError, SyntaxError, RuntimeError) as exc:
        return _boot_err(json_mode, f"Self-update failed: {exc}", "package_integrity_error")

    return _emit_bootstrap_result(json_mode=json_mode, ok=True, human_msg=f"Updated launcher script at {script_path}.", value={"script_path": str(script_path), "updated": True}, exit_code=0)


def _ensure_deterministic_core_present(
    host_dir: Path,
    base_cfg: Mapping[str, object],
    local_cfg: Optional[Mapping[str, object]],
    yscb_root: Path,
    *,
    cli_offline: bool = False,
    json_mode: bool = False,
) -> tuple[Optional[Path], int]:
    """入雙組態與yscb_root->核驗core健康度，缺失時持鎖依確定性版號與來源還原->回(root,退出碼)"""
    try:
        core_rec = _extract_core_install_record(base_cfg)
        if core_rec is None:
            return (None, _boot_err(json_mode, "Error: yscb.config.json is missing installed_modules['core']. Refusing to guess core version; run 'python yscb.py init --fix'.", "config_invalid", remediation="Run 'python yscb.py init --fix'."))
        pinned_ver = _extract_config_str_field(core_rec, "version", label="installed_modules.core.version")
        local_prov = _extract_config_str_field(local_cfg, "default_provider", label="local.default_provider")
        persisted_prov = _extract_config_str_field(core_rec, "provider", label="installed_modules.core.provider") or _extract_config_str_field(base_cfg, "default_provider", label="default_provider")
    except _BootstrapConfigTypeError as exc:
        return (None, _boot_err(json_mode, f"Invalid host configuration: {exc}", "config_invalid", remediation="Run 'python yscb.py init --fix'."))

    eff_provider = local_prov or persisted_prov
    core_dir = yscb_root / ".modules" / "core"
    if pinned_ver and _is_installed_core_healthy(core_dir, pinned_ver):
        return (yscb_root, 0)

    offline_active = cli_offline or _is_boot_offline_env()
    try:
        with _bootstrap_exclusive_lock(yscb_root):
            ref_base, ref_local = _load_host_configs(host_dir)
            if ref_base is None:
                return (None, _boot_err(json_mode, f"Workspace configuration {HOST_CONFIG_FILENAME} was removed during bootstrap; run 'python yscb.py init' first.", "config_invalid", remediation="Run 'python yscb.py init' first."))
            yscb_root = _resolve_yscb_root_path(host_dir, _extract_strict_yscb_root_rel(ref_base, ref_local))
            core_dir, mirror_root = yscb_root / ".modules" / "core", yscb_root / ".mirror"
            ref_core = _extract_core_install_record(ref_base)
            if ref_core is None:
                return (None, _boot_err(json_mode, "Error: yscb.config.json is missing installed_modules['core']. Refusing to guess core version; run 'python yscb.py init --fix'.", "config_invalid", remediation="Run 'python yscb.py init --fix'."))
            pinned_ver = _extract_config_str_field(ref_core, "version", label="installed_modules.core.version")
            persisted_prov = _extract_config_str_field(ref_core, "provider", label="installed_modules.core.provider") or _extract_config_str_field(ref_base, "default_provider", label="default_provider")
            eff_provider = _extract_config_str_field(ref_local, "default_provider", label="local.default_provider") or persisted_prov
            if pinned_ver and _is_installed_core_healthy(core_dir, pinned_ver):
                if isinstance(base_cfg, dict):
                    base_cfg.clear()
                    base_cfg.update(ref_base)
                if isinstance(local_cfg, dict) and isinstance(ref_local, dict):
                    local_cfg.clear()
                    local_cfg.update(ref_local)
                return (yscb_root, 0)
            if offline_active and eff_provider.strip().lower().startswith(("http://", "https://")):
                if _has_safe_mirror_core_index(mirror_root):
                    eff_provider = str(mirror_root)
                else:
                    return (None, _boot_err(json_mode, f"Error: Offline mode is active and '.mirror/core/index.json' is missing; refusing remote provider '{eff_provider}'.", "transport_lost", remediation="Disable offline mode or populate '.mirror/core/'."))
            if not pinned_ver or not eff_provider:
                return (None, _boot_err(json_mode, "Error: Missing deterministic 'version' or 'provider' for 'core' in yscb.config.json. Run 'python yscb.py init --fix --provider=<url_or_path>' to repair.", "config_invalid", remediation="Run 'python yscb.py init --fix --provider=<url_or_path>'."))
            try:
                sys.stderr.write(f"[yscb] Core runtime missing or outdated; restoring core@{pinned_ver}...\n")
                sys.stderr.flush()
            except OSError:
                pass
            restored_ver = _deploy_with_mirror_fallback(
                host_dir, yscb_root, eff_provider,
                pinned_version=pinned_ver, ignore_sha256=False, allow_mirror_fallback=True,
            )
            if _parse_semver4(restored_ver) != _parse_semver4(pinned_ver):
                cfg_path = host_dir / HOST_CONFIG_FILENAME
                base_doc = _read_json_file(cfg_path)
                if not isinstance(base_doc, dict):
                    raise _BootstrapConfigTypeError(f"Missing or invalid {HOST_CONFIG_FILENAME} during version pin update.")
                im_dict: dict[str, object] = dict(base_doc["installed_modules"]) if isinstance(base_doc.get("installed_modules"), dict) else {}
                updated_core: dict[str, object] = dict(im_dict["core"]) if isinstance(im_dict.get("core"), dict) else {}
                updated_core["version"] = restored_ver
                if persisted_prov and "provider" not in updated_core:
                    updated_core["provider"] = persisted_prov
                updated_core["installed_at"] = _utc_now_iso()
                im_dict["core"], base_doc["installed_modules"] = updated_core, im_dict
                _atomic_write_json(cfg_path, base_doc)
                if isinstance(base_cfg, dict):
                    base_cfg.clear()
                    base_cfg.update(base_doc)
            elif isinstance(base_cfg, dict):
                base_cfg.clear()
                base_cfg.update(ref_base)
            if isinstance(local_cfg, dict) and isinstance(ref_local, dict):
                local_cfg.clear()
                local_cfg.update(ref_local)
        return (yscb_root, 0)
    except _BootstrapSecurityError as exc:
        return (None, _boot_err(json_mode, f"Security violation restoring '.modules/core': {exc}", "security_gated", exit_code=4, remediation="Inspect workspace symlinks and provider URL security."))
    except _BootstrapConfigTypeError as exc:
        return (None, _boot_err(json_mode, f"Invalid host configuration: {exc}", "config_invalid", remediation="Run 'python yscb.py init --fix'."))
    except (_BootstrapTransportError, TimeoutError, ConnectionError) as exc:
        return (None, _boot_err(json_mode, f"Network error restoring missing '.modules/core' ({pinned_ver}) from configured provider '{eff_provider}': {exc}\nRemediation: Check network/mirror availability or run 'python yscb.py init --fix'.", "transport_lost", remediation="Check network/mirror availability or run 'python yscb.py init --fix'."))
    except (OSError, ValueError, RuntimeError, _BootstrapBadArchiveError) as exc:
        return (None, _boot_err(json_mode, f"Error restoring missing '.modules/core' ({pinned_ver}) from configured provider '{eff_provider}': {exc}\nRemediation: Check network/mirror availability or run 'python yscb.py init --fix'.", "package_integrity_error", remediation="Check network/mirror availability or run 'python yscb.py init --fix'."))


def _check_core_bootstrap_protocol(core_dir: Path, json_mode: bool) -> Optional[int]:
    """入core目錄與json旗標->驗證CORE_BOOTSTRAP_PROTOCOL_VERSION一致->缺失或不符回錯誤碼2否則回None"""
    cli_mod = sys.modules.get("core.surface.cli")
    core_proto: object = None
    if cli_mod is not None:
        cli_ns = vars(cli_mod)
        if "CORE_BOOTSTRAP_PROTOCOL_VERSION" in cli_ns:
            core_proto = cli_ns["CORE_BOOTSTRAP_PROTOCOL_VERSION"]
        elif callable(cli_ns.get("__getattr__")):
            try:
                core_proto = cli_ns["__getattr__"]("CORE_BOOTSTRAP_PROTOCOL_VERSION")
            except (AttributeError, ImportError):
                core_proto = None
    if type(core_proto) is not int or core_proto != BOOTSTRAP_PROTOCOL_VERSION:
        remed = "Run 'python yscb.py self-update' or 'python yscb.py init --fix' to align launcher and core versions."
        return _boot_err(
            json_mode,
            f"Bootstrap protocol version mismatch: launcher yscb.py expects protocol v{BOOTSTRAP_PROTOCOL_VERSION}, "
            f"but installed core at '{core_dir}' declares {core_proto!r}.\nRemediation: {remed}",
            "config_invalid",
            exit_code=2,
            remediation=remed,
        )
    return None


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
    """入argv、雙根與腳本路徑->載入.modules/core微內核並轉發core.surface.cli.main->回退出碼"""
    core_dir = yscb_root / ".modules" / "core"
    try:
        init_py = core_dir / "core" / "__init__.py"
        _assert_safe_local_path(init_py)
        if not init_py.is_file() or _is_reparse_or_symlink(init_py):
            raise _BootstrapNonFallbackError(f"Missing or non-regular microkernel __init__.py: {init_py}")
        idx_file = core_dir / "tasks.index.json"
        if os.path.lexists(idx_file) and _is_reparse_or_symlink(idx_file):
            raise _BootstrapSecurityError(f"Refusing symlinked tasks.index.json: {idx_file}")

        core_mod_root = str(core_dir.resolve())
        if os.environ.get("_YSCB_TEST_SANDBOX", "").strip().lower() not in _TRUTHY_OFFLINE_VALUES:
            script_parent_norm = os.path.normcase(str(script_path.parent.resolve()))
            core_root_norm = os.path.normcase(core_mod_root)
            cleaned_sys_path: list[str] = []
            for entry_p in sys.path:
                if not entry_p:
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

        script_hp, host_hp, root_hp, cwd_hp = HostPath(script_path), HostPath(host_dir), HostPath(yscb_root), HostPath(caller_cwd)

        def _try_render_fast_help(argv_list: list[str]) -> Optional[int]:
            dd_idx = argv_list.index("--") if "--" in argv_list else len(argv_list)
            pre_dd = argv_list[:dd_idx]
            is_fast_help = (not argv_list) or (
                ("-h" in pre_dd or "--help" in pre_dd)
                and all(not tok.startswith("-") or tok in ("-h", "--help", "--json", "--cold") for tok in pre_dd)
            )
            if not is_fast_help:
                return None
            try:
                from core.foundation import YscbError
                from core.surface.cli import (
                    CliRouteKind,
                    HelpRenderer,
                    WorkspaceTasksIndexCache,
                    detect_caller_environment,
                    extract_global_flags,
                    resolve_cli_invocation,
                )
            except (ImportError, AttributeError):
                return None
            proto_rc = _check_core_bootstrap_protocol(core_dir, json_mode)
            if proto_rc is not None:
                return proto_rc
            corrupt_sec, sec_prefixes = _read_boot_security_state(host_dir=host_dir)
            if corrupt_sec:
                return None
            try:
                fast_indices = WorkspaceTasksIndexCache(root_hp, builtin_indices=(), host_dir=host_hp).load_all()
                if not any(m.module_id.value == "core" for m in fast_indices):
                    return None
                fast_flags = extract_global_flags(argv_list)
                fast_route = resolve_cli_invocation(fast_flags, fast_indices)
                if fast_route.kind != CliRouteKind.HELP:
                    return None
                fast_caller = detect_caller_environment(
                    env=os.environ,
                    stdin_stream=sys.stdin,
                    stdout_stream=sys.stdout,
                    extra_agent_env_prefixes=sec_prefixes,
                )
                fast_help_txt = HelpRenderer(fast_caller.mode).render_node(fast_route.node)
                return _emit_bootstrap_help(
                    fast_help_txt,
                    list(fast_route.node.canonical_path),
                    json_mode=fast_flags.json_output,
                )
            except YscbError:
                return None

        fast_rc = _try_render_fast_help(list(argv))
        if fast_rc is not None:
            return fast_rc

        from core.surface.cli import main as microkernel_cli_main, register_cli_kernel_factory

        proto_err = _check_core_bootstrap_protocol(core_dir, json_mode)
        if proto_err is not None:
            return proto_err
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Unsafe microkernel path in '{core_dir}': {exc}", "security_gated", exit_code=4, remediation="Run 'python yscb.py init --fix' to repair.")
    except (OSError, ValueError, RuntimeError, ImportError, SyntaxError) as exc:
        return _boot_err(json_mode, f"Corrupted or unsafe microkernel installation in '{core_dir}': {exc}\nRun 'python yscb.py init --fix' to repair.", "package_integrity_error", remediation="Run 'python yscb.py init --fix' to repair.")

    def _lazy_open_kernel_session(h_dir: HostPath, y_root: HostPath, force_cold: bool):
        from core.surface.bootstrap import WorkspaceKernelFactory
        return WorkspaceKernelFactory.open_cli_session(h_dir, y_root, force_cold, yscb_script_path=script_hp)

    def _lazy_builtin_indices():
        from core.surface.bootstrap import WorkspaceKernelFactory
        return WorkspaceKernelFactory.builtin_cli_indices()

    register_cli_kernel_factory(_lazy_open_kernel_session, builtin_indices_fn=_lazy_builtin_indices)
    return int(microkernel_cli_main(list(argv), host_dir=host_hp, yscb_root=root_hp, caller_cwd=cwd_hp, boot_start_ns=boot_start_ns))


_BOOT_LAUNCHER_VALUE_FLAGS: Final[frozenset[str]] = frozenset({
    "--provider", "--yscb-root", "--url", "--sha256", "--approve", "--host-dir",
})
_BOOT_GLOBAL_BOOL_FLAGS: Final[frozenset[str]] = frozenset({
    "-h", "--help", "--json", "--cold", "--profile", "--profile-mem",
    "--offline", "--no-offline", "--fix", "--ignore-sha256",
    "--allow-bootstrap-mutation", "--version",
})


def _scan_bootstrap_flags(args: Sequence[str]) -> tuple[bool, bool]:
    """入argv->輕量掃描--前之--json與--offline旗標（跳過啟動器帶值選項與config set值位）->回(json_mode,offline)"""
    dd_idx = list(args).index("--") if "--" in args else len(args)
    pre_dd = args[:dd_idx]
    json_mode = False
    offline_state = False
    is_cfg_set = len(pre_dd) >= 2 and pre_dd[0] == "config" and pre_dd[1] == "set"
    pos_after_cfg = 0
    idx = 0
    while idx < len(pre_dd):
        tok = pre_dd[idx]
        low = tok.lower()
        if is_cfg_set and idx >= 2 and not tok.startswith("-"):
            pos_after_cfg += 1
            idx += 1
            continue
        if is_cfg_set and pos_after_cfg == 2 and tok not in ("-h", "--help", "--local", "--no-local", "--cold", "--profile", "--profile-mem") and not low.startswith(("--approve", "--host-dir")):
            if tok == "--json" and idx == len(pre_dd) - 1:
                json_mode = True
            else:
                pos_after_cfg += 1
            idx += 1
            continue
        if low in _BOOT_LAUNCHER_VALUE_FLAGS:
            idx += 2 if (idx + 1 < len(pre_dd) and not pre_dd[idx + 1].startswith("-")) else 1
            continue
        if tok == "--json":
            json_mode = True
        else:
            m_off, off_val = _parse_offline_cli_token(tok)
            if m_off and off_val is not None:
                offline_state = off_val
        idx += 1
    return (json_mode, offline_state)


def _extract_host_dir_flag(args: Sequence[str]) -> tuple[Optional[str], list[str]]:
    """入argv->剝離--前之--host-dir及其路徑值並攔截空值或重複->回(路徑或None,淨化argv)"""
    raw_list = list(args)
    dd_idx = raw_list.index("--") if "--" in raw_list else len(raw_list)
    pre_dd, post_dd = raw_list[:dd_idx], raw_list[dd_idx:]
    found_host: Optional[str] = None
    cleaned: list[str] = []
    idx = 0
    while idx < len(pre_dd):
        tok = pre_dd[idx]
        low = tok.lower()
        if low in _BOOT_LAUNCHER_VALUE_FLAGS and low != "--host-dir":
            cleaned.append(tok)
            if idx + 1 < len(pre_dd):
                nxt = pre_dd[idx + 1]
                nxt_low = nxt.lower()
                if nxt_low != "--host-dir" and not (
                    nxt_low.startswith("--host-dir=")
                    and found_host is None
                    and not any(t.lower() == "--host-dir" or t.lower().startswith("--host-dir=") for t in pre_dd[idx + 2 :])
                ):
                    cleaned.append(nxt)
                    idx += 2
                    continue
            idx += 1
            continue
        if low.startswith("--host-dir="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                raise RuntimeError("Global '--host-dir' option requires a non-empty directory path.")
            if found_host is not None:
                raise RuntimeError("Duplicate '--host-dir' option is not allowed.")
            found_host = val
            idx += 1
            continue
        if low == "--host-dir":
            if idx + 1 >= len(pre_dd) or not pre_dd[idx + 1].strip() or pre_dd[idx + 1].strip().startswith("-"):
                raise RuntimeError("Missing or empty value for global '--host-dir' option.")
            if found_host is not None:
                raise RuntimeError("Duplicate '--host-dir' option is not allowed.")
            found_host = pre_dd[idx + 1].strip()
            idx += 2
            continue
        if low.startswith("--") and "=" not in low and low not in _BOOT_GLOBAL_BOOL_FLAGS and idx + 1 < len(pre_dd):
            nxt = pre_dd[idx + 1]
            nxt_low = nxt.lower()
            has_later_host = any(t.lower() == "--host-dir" or t.lower().startswith("--host-dir=") for t in pre_dd[idx + 2 :])
            if nxt_low.startswith("--host-dir=") and (found_host is not None or has_later_host):
                cleaned.append(tok)
                cleaned.append(nxt)
                idx += 2
                continue
        cleaned.append(tok)
        idx += 1
    return (found_host, [*cleaned, *post_dd])


def _extract_bootstrap_primitive(args: Sequence[str]) -> tuple[Optional[str], list[str]]:
    """入淨化argv->跳過前置旗標判定首個子命令是否為init或self-update->回(原語或None,子參數)"""
    dd_idx = list(args).index("--") if "--" in args else len(args)
    pre_dd = list(args[:dd_idx])
    i = 0
    while i < len(pre_dd):
        tok, low = pre_dd[i], pre_dd[i].lower()
        if low in ("--provider", "--yscb-root", "--url", "--sha256", "--approve"):
            i += 2 if (i + 1 < len(pre_dd) and not pre_dd[i + 1].startswith("-") and pre_dd[i + 1] not in ("init", "self-update")) else 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if tok in ("init", "self-update"):
            return (tok, [*pre_dd[:i], *pre_dd[i + 1 :], *list(args[dd_idx:])])
        return (None, [])
    return (None, [])


def main(argv: Optional[Sequence[str]] = None, *, host_dir_override: Optional[Path] = None) -> int:
    """入選配argv與host_dir_override->執行UTF-8流重設、原語分流及微內核CLI委派->回退出碼"""
    json_mode = False
    try:
        boot_start_ns = time.perf_counter_ns()
        _reconfigure_utf8_standard_streams()
        raw_args = [str(a) for a in (argv if argv is not None else sys.argv[1:])]
        json_mode, cli_offline = _scan_bootstrap_flags(raw_args)
        return _main_body(raw_args, json_mode=json_mode, cli_offline=cli_offline, host_dir_override=host_dir_override, boot_start_ns=boot_start_ns)
    except KeyboardInterrupt:
        return _boot_err(json_mode, "Interrupted.", "task_cancelled", exit_code=130)


_DEFAULT_ENV_VERIFY_INTERVAL_SEC: Final[int] = 21600
_LAZY_VERIFY_BYPASS_CMDS: Final[frozenset[str]] = frozenset(
    {
        "init",
        "self-update",
        "restore",
        "install",
        "update",
        "remove",
        "rm",
        "purge",
        "rollback",
        "reload",
        "doctor",
        "status",
        "env",
        "daemon",
    }
)


def _safe_stat_mtime_size(path: Path) -> tuple[int, int]:
    """入路徑->非連結lstat取(mtime_ns,size)，缺失或異常回(0,0)->回二元組"""
    try:
        if not os.path.lexists(path) or _is_reparse_or_symlink(path):
            return (0, 0)
        st = os.lstat(path)
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def _capture_env_verify_stats(host_dir: Path, yscb_root: Path) -> dict[str, object]:
    """入雙根路徑->O(1)抓取宿主組態/.modules/core組態stat與py_tag->回dict"""
    h_mt, h_sz = _safe_stat_mtime_size(host_dir / HOST_CONFIG_FILENAME)
    hl_mt, hl_sz = _safe_stat_mtime_size(host_dir / HOST_LOCAL_CONFIG_FILENAME)
    m_mt, _ = _safe_stat_mtime_size(yscb_root / ".modules")
    cp_mt, _ = _safe_stat_mtime_size(yscb_root / "config" / "core" / "config.project.json")
    cl_mt, _ = _safe_stat_mtime_size(yscb_root / "config.local" / "core" / "config.local.json")
    return {
        "schema_version": 1,
        "host_mtime_ns": h_mt,
        "host_size": h_sz,
        "host_local_mtime_ns": hl_mt,
        "host_local_size": hl_sz,
        "modules_mtime_ns": m_mt,
        "core_proj_mtime_ns": cp_mt,
        "core_loc_mtime_ns": cl_mt,
        "py_tag": f"py{sys.version_info.major}{sys.version_info.minor}",
    }


def _read_lazy_verify_core_policy(yscb_root: Path) -> tuple[int, bool]:
    """入yscb_root->讀取core雙層組態之env_verify_interval_sec與auto_restore_on_drift（損毀時Fail-Closed關閉自動還原）->回(interval,auto_restore)"""
    interval_sec = _DEFAULT_ENV_VERIFY_INTERVAL_SEC
    auto_restore = True
    for rel in (("config", "core", "config.project.json"), ("config.local", "core", "config.local.json")):
        p = yscb_root.joinpath(*rel)
        if not os.path.lexists(p):
            continue
        if _is_reparse_or_symlink(p) or not p.is_file():
            return (_DEFAULT_ENV_VERIFY_INTERVAL_SEC, False)
        try:
            doc = _read_json_file(p)
        except (OSError, ValueError, RuntimeError):
            return (_DEFAULT_ENV_VERIFY_INTERVAL_SEC, False)
        if not isinstance(doc, dict):
            return (_DEFAULT_ENV_VERIFY_INTERVAL_SEC, False)
        raw_iv = doc.get("env_verify_interval_sec")
        if raw_iv is not None:
            if type(raw_iv) is int:
                interval_sec = raw_iv
            else:
                return (_DEFAULT_ENV_VERIFY_INTERVAL_SEC, False)
        raw_ar = doc.get("auto_restore_on_drift")
        if raw_ar is not None:
            if type(raw_ar) is bool:
                auto_restore = raw_ar
            else:
                return (_DEFAULT_ENV_VERIFY_INTERVAL_SEC, False)
    return (interval_sec, auto_restore)


def _detect_local_env_drift_stdlib(
    base_cfg: Mapping[str, object],
    local_cfg: Optional[Mapping[str, object]],
    yscb_root: Path,
    py_tag: str,
) -> list[str]:
    """入雙組態與yscb_root->純標準庫本地核驗installed_modules與Tier1 .venv就緒度->回異常摘要清單"""
    raw_im = base_cfg.get("installed_modules")
    if isinstance(local_cfg, Mapping) and isinstance(local_cfg.get("installed_modules"), Mapping):
        merged_im: dict[str, object] = dict(raw_im) if isinstance(raw_im, Mapping) else {}
        merged_im.update(local_cfg["installed_modules"])
    elif isinstance(raw_im, Mapping):
        merged_im = dict(raw_im)
    else:
        return []
    expected: dict[str, str] = {}
    for mid, rec in merged_im.items():
        if type(mid) is str and isinstance(rec, Mapping) and type(rec.get("version")) is str and rec["version"]:
            expected[mid] = str(rec["version"])
    mod_root = yscb_root / ".modules"
    drifts: list[str] = []
    required_venv_groups: set[str] = set()
    for mid, exp_ver in sorted(expected.items()):
        mf_path = mod_root / mid / "manifest.json"
        if not os.path.lexists(mf_path) or _is_reparse_or_symlink(mf_path) or not mf_path.is_file():
            drifts.append(f"{mid}:missing")
            continue
        try:
            mf_doc = _read_json_file(mf_path)
        except (OSError, ValueError, RuntimeError):
            drifts.append(f"{mid}:corrupt_manifest")
            continue
        if not isinstance(mf_doc, dict) or type(mf_doc.get("version")) is not str:
            drifts.append(f"{mid}:corrupt_manifest")
            continue
        disk_ver = str(mf_doc["version"])
        try:
            exp_t = _parse_semver4(exp_ver)
            disk_t = _parse_semver4(disk_ver)
            ver_ok = (exp_t.triple == disk_t.triple) if exp_t.is_build else (exp_t == disk_t)
        except ValueError:
            ver_ok = disk_ver == exp_ver
        if not ver_ok:
            drifts.append(f"{mid}:{disk_ver}!={exp_ver}")
            continue
        pip_deps = mf_doc.get("pip_dependencies")
        if isinstance(pip_deps, dict) and pip_deps:
            raw_grp = mf_doc.get("venv_group")
            grp = str(raw_grp) if type(raw_grp) is str and raw_grp else f"mod_{mid}"
            required_venv_groups.add(grp)
    if required_venv_groups:
        ready_groups: set[str] = set()
        venv_root = yscb_root / ".venv"
        if venv_root.is_dir() and not _is_reparse_or_symlink(venv_root):
            try:
                with os.scandir(venv_root) as it:
                    for ent in it:
                        if ent.name.startswith(".") or ent.is_symlink() or not ent.is_dir(follow_symlinks=False):
                            continue
                        env_p = Path(ent.path)
                        meta_p = env_p / ".yscb_env_meta.json"
                        if not (env_p / "pyvenv.cfg").is_file() or not meta_p.is_file() or _is_reparse_or_symlink(meta_p):
                            continue
                        try:
                            meta_doc = _read_json_file(meta_p)
                        except (OSError, ValueError, RuntimeError):
                            continue
                        if (
                            isinstance(meta_doc, dict)
                            and meta_doc.get("complete") is True
                            and meta_doc.get("py_tag") == py_tag
                            and type(meta_doc.get("group")) is str
                        ):
                            ready_groups.add(str(meta_doc["group"]))
            except OSError:
                pass
        for grp in sorted(required_venv_groups - ready_groups):
            drifts.append(f"{grp}:venv_missing")
    return drifts


def _write_env_verify_stamp(yscb_root: Path, stats: Mapping[str, object], interval_sec: int) -> None:
    """入yscb_root、stat與週期->原子落盤懶驗證印記檔（唯讀環境靜默略過）->回None"""
    stamp_path = yscb_root / ".cache" / "core" / "env_verify_stamp.json"
    try:
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(stats)
        payload["interval_sec"] = interval_sec
        payload["verified_at"] = time.time()
        _atomic_write_json(stamp_path, payload)
    except (OSError, ValueError, RuntimeError):
        pass


def _maybe_lazy_verify_and_auto_restore(
    args: Sequence[str],
    host_dir: Path,
    base_cfg: Mapping[str, object],
    local_cfg: Optional[Mapping[str, object]],
    yscb_root: Path,
    caller_cwd: Path,
    script_path: Path,
    *,
    cli_offline: bool,
    json_mode: bool,
    boot_start_ns: int,
) -> Optional[int]:
    """入參數與工作區->執行3-stat+TTL雙觸發懶驗證，必要時委派core restore自癒->失敗回非零退出碼否則回None"""
    pre_dd = list(args[: args.index("--")]) if "--" in args else list(args)
    if not pre_dd or any(tok in ("-h", "--help", "--version") for tok in pre_dd):
        return None
    first_cmd: Optional[str] = None
    cmd_idx = 0
    while cmd_idx < len(pre_dd):
        tok = pre_dd[cmd_idx]
        low = tok.lower()
        if low in _BOOT_LAUNCHER_VALUE_FLAGS:
            cmd_idx += 2 if (cmd_idx + 1 < len(pre_dd) and not pre_dd[cmd_idx + 1].startswith("-")) else 1
            continue
        if not tok or tok.startswith("-"):
            cmd_idx += 1
            continue
        first_cmd = tok
        break
    if first_cmd is None or first_cmd in _LAZY_VERIFY_BYPASS_CMDS:
        return None

    stats = _capture_env_verify_stats(host_dir, yscb_root)
    stamp_path = yscb_root / ".cache" / "core" / "env_verify_stamp.json"
    if os.path.lexists(stamp_path) and not _is_reparse_or_symlink(stamp_path) and stamp_path.is_file():
        try:
            prev = _read_json_file(stamp_path)
        except (OSError, ValueError, RuntimeError):
            prev = None
        if isinstance(prev, dict) and all(prev.get(k) == v for k, v in stats.items()):
            raw_iv = prev.get("interval_sec", _DEFAULT_ENV_VERIFY_INTERVAL_SEC)
            raw_at = prev.get("verified_at", 0.0)
            if type(raw_iv) is int and isinstance(raw_at, (int, float)):
                if raw_iv < 0 or (time.time() - float(raw_at)) < raw_iv:
                    return None

    interval_sec, auto_restore = _read_lazy_verify_core_policy(yscb_root)
    drifts = _detect_local_env_drift_stdlib(base_cfg, local_cfg, yscb_root, str(stats["py_tag"]))
    if not drifts:
        _write_env_verify_stamp(yscb_root, stats, interval_sec)
        return None
    if not auto_restore:
        return None

    summary = ", ".join(drifts[:4]) + (f" (+{len(drifts) - 4} more)" if len(drifts) > 4 else "")
    try:
        sys.stderr.write(f"[yscb] Environment drift detected ({summary}); running automatic 'restore'...\n")
        sys.stderr.flush()
    except OSError:
        pass
    restore_argv = ["restore", *(["--offline"] if cli_offline else [])]
    saved_stdout = sys.stdout
    try:
        sys.stdout = sys.stderr
        restore_rc = _delegate_to_microkernel(
            restore_argv,
            host_dir,
            yscb_root,
            caller_cwd,
            script_path,
            json_mode=False,
            boot_start_ns=boot_start_ns,
        )
    finally:
        sys.stdout = saved_stdout
    if restore_rc != 0:
        if json_mode:
            err_code = (
                "security_gated" if restore_rc == 4
                else ("codec_validation_failed" if restore_rc == 2
                      else ("task_cancelled" if restore_rc == 130
                            else ("task_timeout" if restore_rc == 124 else "business_failure")))
            )
            remed = "Run 'python yscb.py restore' manually (with approval if gated) or inspect stderr details."
            return _boot_err(
                True,
                f"Automatic environment restore failed (drift: {summary}; exit_code={restore_rc}).",
                err_code,
                exit_code=restore_rc,
                remediation=remed,
            )
        return restore_rc
    _write_env_verify_stamp(yscb_root, _capture_env_verify_stats(host_dir, yscb_root), interval_sec)
    return None


def _main_body(
    raw_args: list[str],
    *,
    json_mode: bool,
    cli_offline: bool,
    host_dir_override: Optional[Path],
    boot_start_ns: int,
) -> int:
    """入raw_args與旗標->執行--host-dir剝離、原語分流、core自癒與CLI委派->回退出碼"""
    try:
        cli_host_dir, args = _extract_host_dir_flag(raw_args)
    except RuntimeError as exc:
        return _boot_err(json_mode, f"Error: {exc}", "codec_validation_failed", exit_code=2)

    prim_cmd, prim_args = _extract_bootstrap_primitive(args)
    try:
        raw_script, raw_cwd = Path(__file__), Path.cwd()
        _assert_safe_local_path(raw_script)
        _assert_safe_local_path(raw_cwd)
        script_path, caller_cwd = raw_script.resolve(), raw_cwd.resolve()

        env_internal_host = os.environ.get("_YSCB_HOST_DIR", "").strip()
        explicit_host = host_dir_override is not None or cli_host_dir is not None or bool(env_internal_host)
        raw_host_dir = (
            host_dir_override if host_dir_override is not None
            else (Path(cli_host_dir) if cli_host_dir is not None else (Path(env_internal_host) if env_internal_host else script_path.parent))
        )
        allow_missing_host = prim_cmd == "init"
        _assert_safe_local_path(raw_host_dir, allow_missing_leaf=allow_missing_host)
        host_dir = raw_host_dir.resolve()
        if os.path.lexists(host_dir) and not host_dir.is_dir():
            raise _BootstrapSecurityError(f"Host workspace path exists and is not a directory: {host_dir}")
        if explicit_host and not allow_missing_host and not os.path.lexists(host_dir):
            raise FileNotFoundError(f"Host workspace directory does not exist: {host_dir}")
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Unsafe host or script path: {exc}", "security_gated", exit_code=4)
    except (OSError, ValueError, RuntimeError) as exc:
        return _boot_err(json_mode, f"Invalid host or working directory ({exc})", "config_invalid")

    if prim_cmd == "init":
        return _handle_init(prim_args, host_dir, caller_cwd, json_mode=json_mode)
    if prim_cmd == "self-update":
        return _handle_self_update(prim_args, host_dir, caller_cwd, script_path, json_mode=json_mode)

    try:
        base_cfg, local_cfg = _load_host_configs(host_dir)
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Unsafe host configuration file: {exc}", "security_gated", exit_code=4)
    except (OSError, ValueError, RuntimeError) as exc:
        return _boot_err(json_mode, f"Error reading host configuration ({exc})\nRun 'python yscb.py init --fix' to repair.", "config_invalid", remediation="Run 'python yscb.py init --fix' to repair.")

    pre_dd_args = args[: args.index("--")] if "--" in args else args
    if base_cfg is None:
        if not pre_dd_args or any(a in ("-h", "--help") for a in pre_dd_args) or all(a in _GLOBAL_LAUNCHER_FLAGS for a in pre_dd_args):
            return _emit_bootstrap_help(
                "YS-Codebase 2.0 Launcher (uninitialized workspace)\n\n"
                "Bootstrap Commands:\n"
                "  yscb init [--provider=<url_or_path>] [--yscb-root=<rel>] [--fix]\n"
                "  yscb self-update [--url=<url_or_path>] [--sha256=<hex>]\n",
                [], json_mode=json_mode,
            )
        return _boot_err(json_mode, f"Workspace is not initialized in '{host_dir}' (missing {HOST_CONFIG_FILENAME}).\nRun 'python yscb.py init' first.", "config_invalid", remediation="Run 'python yscb.py init' first.")

    raw_root: Optional[str] = None
    try:
        raw_root = _extract_strict_yscb_root_rel(base_cfg, local_cfg)
        yscb_root = _resolve_yscb_root_path(host_dir, raw_root)
    except _BootstrapSecurityError as exc:
        return _boot_err(json_mode, f"Unsafe workspace root{f' {raw_root!r}' if raw_root else ''}: {exc}", "security_gated", exit_code=4)
    except (OSError, ValueError, RuntimeError) as exc:
        return _boot_err(json_mode, f"Invalid workspace root{f' {raw_root!r}' if raw_root else ''}: {exc}", "config_invalid")

    cfg_stat_before = _safe_stat_mtime_size(host_dir / HOST_CONFIG_FILENAME)
    verified_root, restore_rc = _ensure_deterministic_core_present(host_dir, base_cfg, local_cfg, yscb_root, cli_offline=cli_offline, json_mode=json_mode)
    if verified_root is None:
        return restore_rc
    if _safe_stat_mtime_size(host_dir / HOST_CONFIG_FILENAME) != cfg_stat_before:
        try:
            refreshed_base, refreshed_local = _load_host_configs(host_dir)
        except _BootstrapSecurityError as exc:
            return _boot_err(json_mode, f"Unsafe host configuration file: {exc}", "security_gated", exit_code=4)
        except (OSError, ValueError, RuntimeError) as exc:
            return _boot_err(json_mode, f"Error reloading host configuration ({exc})\nRun 'python yscb.py init --fix' to repair.", "config_invalid", remediation="Run 'python yscb.py init --fix' to repair.")
        if refreshed_base is not None:
            base_cfg, local_cfg = refreshed_base, refreshed_local
    lazy_rc = _maybe_lazy_verify_and_auto_restore(
        args,
        host_dir,
        base_cfg,
        local_cfg,
        verified_root,
        caller_cwd,
        script_path,
        cli_offline=cli_offline,
        json_mode=json_mode,
        boot_start_ns=boot_start_ns,
    )
    if lazy_rc is not None:
        return lazy_rc
    return _delegate_to_microkernel(args, host_dir, verified_root, caller_cwd, script_path, json_mode=json_mode, boot_start_ns=boot_start_ns)


if __name__ == "__main__":
    raise SystemExit(main())
