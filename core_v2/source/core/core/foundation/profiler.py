"""階層式執行效能剖析器、常駐記憶體探測守衛、機密脫敏引擎與 3+1 JSONL 飛行日誌路由器。

【職責邊界】
- 負責：提供無全域單例之階層式執行追蹤樹（`Profiler`、`ProfilerSession`、`NullProfiler`、`ProfilerNodeSnapshot`、`MemoryTrackingGuard`、`render_profiler_tree`）、跨進程子樹反序列化與雙重計時扣除合併、跨平台進程常駐記憶體（RSS）探測並統一轉為 KiB（`read_process_rss_kb`）、遙測結構與 CLI 參數機密遮罩（`is_sensitive_key`、`redact_sensitive_value`、`redact_cli_args`）、耗時百分位環形緩衝（`ProfilerRingBuffer`）及 3+1 JSONL 飛行日誌路由（`FlightLogRouter`）。
- 不負責：底層跨進程單檔鎖與輪替實作（委派 `observability.LogRotator`）、通用業務模型編解碼（歸屬 `codec.py`）。

【信任等級】
- 外部與不可信輸入邊界：`redact_cli_args` 與 `redact_sensitive_value` 執行非變異脫敏與深度截斷；`decode_profiler_snapshot` 與 `read_recent_perf` 強制樹深／節點上限且遇損毀 fail-open；`FlightLogRouter` 攔截 Symlink 與重解析點且寫盤異常一律 fail-open 保護主命令。
- 內部受信任區：私有節點與統計計算僅操作已校驗結構。

【並發與資源生命週期不變量】
- 零模組級可變全域狀態；`ProfilerSession` 以 `threading.local` 隔離各執行緒活躍堆疊、以 `RLock` 保護共享節點樹，並於鎖外採樣呼叫端 frame 且顯式解除參照防循環；`MemoryTrackingGuard` 嚴守 `tracemalloc` 啟動所有權冪等；`FlightLogRouter` 於測試沙盒預設靜默且支援確定性 `close()`。
"""

from __future__ import annotations

from collections import deque
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import inspect
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
import tracemalloc
from types import MappingProxyType
from typing import ClassVar, Final, Mapping, Optional, Protocol, Sequence, cast

from core.foundation.errors import ErrorCode, YscbError, sanitize_utf8_text
from core.foundation.observability import LogLevel, LogRotator, _obs_is_reparse_stat
from core.foundation.primitives import (
    FORCE_FLIGHT_LOGS_ENV_KEY,
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    MAX_USER_JSON_DEPTH,
    TEST_SANDBOX_ENV_KEY,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    clone_strict_json_object,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _WinProcessMemoryCounters(ctypes.Structure):
        """Win32 PROCESS_MEMORY_COUNTERS 結構映射。Post-init Invariants：欄位順序與寬度嚴格對齊 psapi/kernel32 C ABI。"""

        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        )

    _PROF_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PROF_GET_CURRENT_PROC = _PROF_K32.GetCurrentProcess
    _PROF_GET_CURRENT_PROC.argtypes = ()
    _PROF_GET_CURRENT_PROC.restype = wintypes.HANDLE
    _PROF_K32_MEM_INFO = _PROF_K32.K32GetProcessMemoryInfo
    _PROF_K32_MEM_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_WinProcessMemoryCounters),
        wintypes.DWORD,
    )
    _PROF_K32_MEM_INFO.restype = wintypes.BOOL
else:
    import resource

_REDACTED_LITERAL: Final[str] = "[REDACTED]"
_MAX_CALLERS_PER_NODE: Final[int] = 16
_LEGACY_TEST_SANDBOX_ENV_KEY: Final[str] = "YSCB_TEST_SANDBOX"
_TRUTHY_ENV_STRINGS: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_SENSITIVE_KEY_TOKENS: Final[tuple[str, ...]] = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "api_key",
    "apikey",
    "api-key",
    "access_key",
    "access-key",
    "encryption_key",
    "encryption-key",
    "signing_key",
    "signing-key",
    "master_key",
    "master-key",
    "session_key",
    "session-key",
    "auth",
    "credential",
    "cookie",
    "bearer",
    "private_key",
    "private-key",
    "_yscb_",
)
_SENSITIVE_CLI_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--approve",
        "--token",
        "--secret",
        "--password",
        "--passwd",
        "--passphrase",
        "--api-key",
        "--apikey",
        "--access-key",
        "--encryption-key",
        "--signing-key",
        "--master-key",
        "--session-key",
        "--auth",
        "--credential",
        "--cookie",
        "--bearer",
        "--private-key",
        "-token",
        "-secret",
        "-password",
        "-passwd",
        "-passphrase",
        "-apikey",
        "-api-key",
        "-auth",
        "-bearer",
    }
)
_KNOWN_NON_VALUE_CONFIG_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--local",
        "--json",
        "--help",
        "-h",
        "--cold",
        "--profile",
        "--profile-mem",
        "--offline",
        "--no-daemon",
        "--force-daemon",
    }
)
_TWO_TOKEN_GLOBAL_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--host-dir",
        "--workspace",
        "--locale",
        "--cwd",
    }
)
_KNOWN_EQ_GLOBAL_OR_CONFIG_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--local",
        "--approve",
        "--host-dir",
        "--workspace",
        "--locale",
        "--cwd",
    }
)
_URL_CRED_RE: Final[re.Pattern[str]] = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s?#]+)@")
_BEARER_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\bBearer\s+\S+")
_DATE_STR_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DAEMON_LOG_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^daemon_\d{8}_\d{6}_\d+_[A-Za-z0-9_-]+\.jsonl$")
_BOOT_SAFE_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_-]+")


# 跨平台進程常駐記憶體 (RSS) 探測（統一正規化為 KiB，異常一律 fail-open 回傳 0）
def _read_linux_rss_kb() -> int:
    """輸入前提：無參數，預期於 Linux 環境呼叫。核心轉換與 I/O：優先讀取 `/proc/self/status` 之 `VmRSS`（KiB），失敗則退回 `/proc/self/statm` 乘以分頁大小轉為 KiB。回傳保證與拋錯條件：回傳非負純 `int`，任何異常均 fail-open 回傳 `0`。"""
    try:
        status_text = Path("/proc/self/status").read_text(encoding="utf-8", errors="ignore")
        for line in status_text.splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1])
    except OSError:
        pass
    try:
        statm_parts = Path("/proc/self/statm").read_text(encoding="utf-8", errors="ignore").split()
        if len(statm_parts) >= 2 and statm_parts[1].isdigit():
            page_size = os.sysconf("SC_PAGE_SIZE")
            return max(0, (int(statm_parts[1]) * int(page_size)) // 1024)
    except (OSError, ValueError, AttributeError):
        pass
    return 0


def _read_windows_rss_kb() -> int:
    """輸入前提：無參數，非 Windows 立即短路。核心轉換與 I/O：透過 `K32GetProcessMemoryInfo` 讀取 `WorkingSetSize` 並整除 `1024` 轉為 KiB。回傳保證與拋錯條件：回傳非負純 `int`，失敗時 fail-open 回傳 `0`。"""
    if not IS_WINDOWS:
        return 0
    try:
        counters = _WinProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        handle = _PROF_GET_CURRENT_PROC()
        if _PROF_K32_MEM_INFO(handle, ctypes.byref(counters), counters.cb):
            return max(0, int(counters.WorkingSetSize) // 1024)
    except OSError:
        pass
    return 0


def read_process_rss_kb() -> int:
    """輸入前提：無參數，跨平台隨時可呼叫。核心轉換與 I/O：Windows 委派 `_read_windows_rss_kb`，Linux 優先讀 `/proc` 失敗退回 `getrusage`，macOS 將 `ru_maxrss`（Bytes）整除 `1024`、其餘 POSIX 原值保留為 KiB。回傳保證與拋錯條件：回傳非負純 `int`（KiB），絕不拋出例外。"""
    if IS_WINDOWS:
        return _read_windows_rss_kb()
    if sys.platform.startswith("linux"):
        linux_rss = _read_linux_rss_kb()
        if linux_rss > 0:
            return linux_rss
    try:
        max_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (OSError, ValueError):
        return 0
    if max_rss <= 0:
        return 0
    # Why: macOS getrusage.ru_maxrss 單位為 Bytes，而 Linux 與 BSD 為 KiB，必須按平台正規化
    return max_rss // 1024 if sys.platform == "darwin" else max_rss


# 結構化遙測欄位、內嵌憑證與亂序 CLI 命令列參數之非變異機密脫敏引擎
def _is_sensitive_key(key: str) -> bool:
    """輸入前提：`key` 為內部已確認之純 `str`。核心轉換：去除空白轉小寫後比對是否包含 `_SENSITIVE_KEY_TOKENS` 任一機密特徵子字串。回傳保證與拋錯條件：命中回傳 `True`，否則回傳 `False`；不拋出例外。"""
    lowered = key.strip().lower()
    if not lowered:
        return False
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def is_sensitive_key(key: str) -> bool:
    """輸入前提：`key` 預期為純 `str`。核心轉換：先以 `require_pure_str` 執行公開邊界校驗，再委派 `_is_sensitive_key` 比對。回傳保證與拋錯條件：回傳純 `bool`；非純 `str` 拋出 `ValueError`。"""
    require_pure_str(key, "is_sensitive_key.key")
    return _is_sensitive_key(key)


_URL_QUERY_PARAM_RE: Final[re.Pattern[str]] = re.compile(r"([?&])([A-Za-z0-9_.-]+)=([^&#\s]*)")
_CLEAN_CLI_ASSIGN_LHS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_.-]+$")


def _scrub_url_query_param(match: re.Match[str]) -> str:
    """輸入前提：`match` 為 `_URL_QUERY_PARAM_RE` 匹配物件。核心轉換：檢查查詢參數名是否命中 `_is_sensitive_key`，命中則將值替換為 `'[REDACTED]'`。回傳保證與拋錯條件：回傳脫敏後片段 `str`，不拋出例外。"""
    sep, param_key, _param_val = match.group(1), match.group(2), match.group(3)
    if _is_sensitive_key(param_key):
        return f"{sep}{param_key}={_REDACTED_LITERAL}"
    return match.group(0)


def _replace_lone_surrogates_ufffd(text: str) -> str:
    """輸入前提：`text` 為純 `str`。核心轉換：偵測孤立代理碼位（U+D800..U+DFFF）並逐一替換為 `U+FFFD`（避免轉成 `'?'` 干擾 URL 與鍵值遮罩正則），再經 `sanitize_utf8_text` 保底合法 UTF-8。回傳保證與拋錯條件：回傳合法 UTF-8 `str`，不拋出例外。"""
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        text = "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)
    return sanitize_utf8_text(text)


def _scrub_inline_secrets(text: str) -> str:
    """輸入前提：`text` 為純 `str`。核心轉換：先將孤立代理碼位轉為 `U+FFFD` 保底合法 UTF-8，再依序遮罩 URL `user:pass@`、`Bearer <token>` 與敏感查詢參數值，不變異原輸入。回傳保證與拋錯條件：回傳完成洗滌且合法 UTF-8 之新 `str`，不拋出例外。"""
    clean_text = _replace_lone_surrogates_ufffd(text)
    scrubbed = _URL_CRED_RE.sub(r"\1[REDACTED]@", clean_text)
    scrubbed = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", scrubbed)
    return _URL_QUERY_PARAM_RE.sub(_scrub_url_query_param, scrubbed)


def _redact_value_recursive(value: JsonValue, *, key_hint: str, depth: int) -> JsonValue:
    """輸入前提：`value` 為任意巢狀 `JsonValue`，`key_hint` 為欄位鍵名，`depth` 為當前深度。核心轉換：超深立即回傳 `'[REDACTED]'`；命中敏感鍵時保留 `None`/`''` 並遮罩非空值，遞迴處理容器與字串內嵌機密且不變異原容器。回傳保證與拋錯條件：回傳脫敏後 `JsonValue` 副本，不拋出例外。"""
    if depth > MAX_USER_JSON_DEPTH:
        return _REDACTED_LITERAL
    if _is_sensitive_key(key_hint):
        if value is None:
            return None
        if isinstance(value, str) and not value:
            return ""
        return _REDACTED_LITERAL
    if isinstance(value, Mapping):
        out_map: MutableJsonObject = {}
        for k, v in value.items():
            k_str = k if type(k) is str else str(k)
            out_map[k_str] = _redact_value_recursive(v, key_hint=k_str, depth=depth + 1)
        return out_map
    if isinstance(value, list):
        return [_redact_value_recursive(item, key_hint="", depth=depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value_recursive(item, key_hint="", depth=depth + 1) for item in value)
    if isinstance(value, str):
        return _scrub_inline_secrets(value)
    return value


def redact_sensitive_value(value: JsonValue, *, key_hint: str = "") -> JsonValue:
    """輸入前提：`value` 為待脫敏 `JsonValue`，`key_hint` 為選填純 `str`。核心轉換：校驗 `key_hint` 後啟動 `_redact_value_recursive` 深層非變異脫敏。回傳保證與拋錯條件：回傳安全 `JsonValue`；`key_hint` 非純 `str` 拋出 `ValueError`。"""
    require_pure_str(key_hint, "redact_sensitive_value.key_hint")
    return _redact_value_recursive(value, key_hint=key_hint, depth=0)


def _is_truthy_local_flag_tokens(raw_args: tuple[str, ...]) -> bool:
    """輸入前提：`raw_args` 為純字串元組。核心轉換：掃描 `'--'` 前最後一次出現之 `--local` / `--no-local` / `--local=<val>` 判定最終本地寫入旗標狀態。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    after_dd = False
    state = False
    for tok in raw_args:
        if not after_dd and tok == "--":
            after_dd = True
            continue
        if after_dd:
            continue
        low = tok.lower()
        if low == "--local":
            state = True
        elif low == "--no-local":
            state = False
        elif low.startswith("--local="):
            rhs = low.split("=", 1)[1].strip()
            state = rhs not in ("0", "false", "no", "off", "")
    return state


def _next_unfilled_cfg_slot(filled: set[str]) -> Optional[str]:
    """輸入前提：`filled` 為已填槽位集合。核心轉換：依 `('module', 'key', 'value')` 順序回傳首個未填槽位名。回傳保證與拋錯條件：回傳槽位 `str` 或 `None`，不拋出例外。"""
    for cand in ("module", "key", "value"):
        if cand not in filled:
            return cand
    return None


def redact_cli_args(args: Sequence[str]) -> tuple[str, ...]:
    """輸入前提：`args` 為純 `str` 序列。核心轉換：轉不可變元組並分兩階段預判 `config set` 亂序槽位與 `--local` 模式，遮罩敏感雙詞旗標值、`--flag=secret`、`key=secret` 及行內憑證。回傳保證與拋錯條件：回傳等長脫敏 `tuple[str, ...]`；含非純 `str` 時拋出 `ValueError`。"""
    if isinstance(args, (str, bytes, bytearray)):
        raise ValueError("redact_cli_args.args must be a non-string Sequence[str]")
    cleaned_in = tuple(
        _replace_lone_surrogates_ufffd(s) if type(s) is str else s
        for s in args
    )
    raw_args = require_typed_tuple(cleaned_in, str, "redact_cli_args.args")
    out: list[str] = []
    redact_next = False
    skip_next_flag_val = False
    seen_config = False
    in_config_set = False
    cfg_secret_key = False
    expect_named_cfg_key = False
    expect_named_cfg_val = False
    filled_cfg_slots: set[str] = set()
    after_double_dash = False
    has_local_flag = _is_truthy_local_flag_tokens(raw_args)
    scan_dd = False
    scan_in_cfg_set = False
    scan_seen_cfg = False
    scan_slots: set[str] = set()
    scan_skip_val = False
    scan_expect_key = False
    for raw_t in raw_args:
        if scan_expect_key:
            if _is_sensitive_key(raw_t):
                cfg_secret_key = True
            scan_expect_key = False
            continue
        if scan_skip_val:
            scan_skip_val = False
            if scan_dd or re.fullmatch(r"^--?[A-Za-z][A-Za-z0-9_-]*$", raw_t) is None:
                continue
        if not scan_dd and raw_t == "--":
            scan_dd = True
            continue
        tl = raw_t.lower()
        if not scan_dd:
            if tl in _KNOWN_NON_VALUE_CONFIG_FLAGS or tl == "--no-local":
                continue
            if scan_in_cfg_set and tl in ("--module", "--key", "--value"):
                if tl == "--module":
                    scan_skip_val = True
                    scan_slots.add("module")
                elif tl == "--key":
                    scan_expect_key = True
                    scan_slots.add("key")
                else:
                    scan_skip_val = True
                    scan_slots.add("value")
                continue
            if scan_in_cfg_set and tl.startswith(("--module=", "--key=", "--value=")):
                lhs_s, _, rhs_s = raw_t.partition("=")
                lhs_sl = lhs_s.lower()
                if lhs_sl == "--module":
                    scan_slots.add("module")
                elif lhs_sl == "--key":
                    if _is_sensitive_key(rhs_s):
                        cfg_secret_key = True
                    scan_slots.add("key")
                elif lhs_sl == "--value":
                    scan_slots.add("value")
                continue
            if tl in _TWO_TOKEN_GLOBAL_VALUE_FLAGS:
                scan_skip_val = True
                continue
            if raw_t.startswith("-") and "=" in raw_t:
                continue
            if (
                tl in _SENSITIVE_CLI_FLAGS
                or (raw_t.startswith("--") and _is_sensitive_key(raw_t[2:]))
                or (len(raw_t) > 2 and raw_t.startswith("-") and not raw_t.startswith("--") and _is_sensitive_key(raw_t[1:]))
            ):
                scan_skip_val = True
                continue
        is_pos_s = scan_dd or not raw_t.startswith("-")
        if scan_in_cfg_set and is_pos_s:
            nxt_s = _next_unfilled_cfg_slot(scan_slots)
            if nxt_s is not None:
                if nxt_s == "key" and _is_sensitive_key(raw_t):
                    cfg_secret_key = True
                scan_slots.add(nxt_s)
                continue
        if is_pos_s:
            if raw_t == "core.config.set":
                scan_in_cfg_set = True
                scan_slots.clear()
            elif scan_seen_cfg and raw_t == "set":
                scan_in_cfg_set = True
                scan_slots.clear()
            else:
                scan_seen_cfg = raw_t == "config"
    for tok in raw_args:
        if redact_next:
            out.append(_REDACTED_LITERAL)
            tok_l = tok.lower()
            is_next_sens_flag = (
                not after_double_dash
                and re.fullmatch(r"^--?[A-Za-z][A-Za-z0-9_-]*$", tok) is not None
                and (
                    tok_l in _SENSITIVE_CLI_FLAGS
                    or (tok.startswith("--") and _is_sensitive_key(tok[2:]))
                    or (len(tok) > 2 and tok.startswith("-") and not tok.startswith("--") and _is_sensitive_key(tok[1:]))
                )
            )
            redact_next = is_next_sens_flag
            continue
        if expect_named_cfg_val:
            if has_local_flag or cfg_secret_key:
                out.append(_REDACTED_LITERAL)
            else:
                out.append(_scrub_inline_secrets(tok))
            expect_named_cfg_val = False
            continue
        if expect_named_cfg_key:
            if _is_sensitive_key(tok):
                cfg_secret_key = True
            out.append(_scrub_inline_secrets(tok))
            expect_named_cfg_key = False
            continue
        if skip_next_flag_val:
            out.append(_scrub_inline_secrets(tok))
            skip_next_flag_val = False
            continue
        if not after_double_dash and tok == "--":
            after_double_dash = True
            out.append(tok)
            continue
        tok_lower = tok.lower()
        next_cfg_slot = _next_unfilled_cfg_slot(filled_cfg_slots) if in_config_set else None
        is_pending_cfg_secret_val = (
            in_config_set
            and next_cfg_slot == "value"
            and (cfg_secret_key or has_local_flag)
        )
        if not after_double_dash:
            if tok_lower in _KNOWN_NON_VALUE_CONFIG_FLAGS or tok_lower == "--no-local":
                out.append(tok)
                continue
            if in_config_set and tok_lower in ("--module", "--key", "--value"):
                out.append(tok)
                if tok_lower == "--module":
                    skip_next_flag_val = True
                    filled_cfg_slots.add("module")
                elif tok_lower == "--key":
                    expect_named_cfg_key = True
                    filled_cfg_slots.add("key")
                else:
                    expect_named_cfg_val = True
                    filled_cfg_slots.add("value")
                continue
            if in_config_set and tok_lower.startswith(("--module=", "--key=", "--value=")):
                lhs_c, _, rhs_c = tok.partition("=")
                lhs_cl = lhs_c.lower()
                if lhs_cl == "--module":
                    filled_cfg_slots.add("module")
                elif lhs_cl == "--key":
                    if _is_sensitive_key(rhs_c):
                        cfg_secret_key = True
                    filled_cfg_slots.add("key")
                elif lhs_cl == "--value":
                    filled_cfg_slots.add("value")
                if lhs_cl == "--value" and (has_local_flag or cfg_secret_key):
                    out.append(f"{lhs_c}={_REDACTED_LITERAL}")
                else:
                    out.append(f"{lhs_c}={_scrub_inline_secrets(rhs_c)}")
                continue
            if tok_lower in _TWO_TOKEN_GLOBAL_VALUE_FLAGS:
                out.append(tok)
                skip_next_flag_val = True
                continue
            if tok.startswith("-") and "=" in tok:
                lhs, _, rhs = tok.partition("=")
                lhs_lower = lhs.lower()
                if lhs_lower in _SENSITIVE_CLI_FLAGS:
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                    continue
                if lhs_lower in _KNOWN_EQ_GLOBAL_OR_CONFIG_FLAGS:
                    out.append(f"{lhs}={_scrub_inline_secrets(rhs)}")
                    continue
                if not is_pending_cfg_secret_val and _is_sensitive_key(lhs.lstrip("-")):
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                    continue
        if is_pending_cfg_secret_val:
            out.append(_REDACTED_LITERAL)
            filled_cfg_slots.add("value")
            continue
        if not after_double_dash and (
            tok_lower in _SENSITIVE_CLI_FLAGS
            or (tok.startswith("--") and _is_sensitive_key(tok[2:]))
            or (len(tok) > 2 and tok.startswith("-") and not tok.startswith("--") and _is_sensitive_key(tok[1:]))
        ):
            out.append(tok)
            redact_next = True
            continue
        is_positional = after_double_dash or not tok.startswith("-")
        if in_config_set and is_positional and next_cfg_slot is not None:
            if next_cfg_slot == "key" and _is_sensitive_key(tok):
                cfg_secret_key = True
            filled_cfg_slots.add(next_cfg_slot)
            out.append(_scrub_inline_secrets(tok))
            continue
        if "=" in tok and not after_double_dash:
            lhs, _, rhs = tok.partition("=")
            if lhs.startswith("-"):
                out.append(f"{_scrub_inline_secrets(lhs)}={_scrub_inline_secrets(rhs)}")
            elif _CLEAN_CLI_ASSIGN_LHS_RE.fullmatch(lhs) is not None:
                if _is_sensitive_key(lhs):
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                else:
                    out.append(f"{lhs}={_scrub_inline_secrets(rhs)}")
            elif "://" not in lhs and "?" not in lhs and "/" not in lhs and " " not in lhs and _is_sensitive_key(lhs):
                out.append(f"{_scrub_inline_secrets(lhs)}={_REDACTED_LITERAL}")
            else:
                out.append(_scrub_inline_secrets(tok))
            continue
        if is_positional:
            if tok == "core.config.set":
                in_config_set = True
                filled_cfg_slots.clear()
            elif seen_config and tok == "set":
                in_config_set = True
                filled_cfg_slots.clear()
            elif tok == "config":
                seen_config = True
        out.append(_scrub_inline_secrets(tok))
    return tuple(out)


# 剖析樹不可變節點快照、防 DoS 受限反序列化與瀑布式文字表渲染器
@dataclass(frozen=True, slots=True)
class ProfilerNodeSnapshot:
    """階層式效能剖析樹之不可變單節點快照值物件。Post-init Invariants：`name` 為非空純 `str`、`calls` 為非負 int64 純 `int`、`self_ms`/`total_ms` 為有限非負 `float`、`alloc_kb` 為有限 `float`，`callers` 與 `children` 為凍結 `tuple`。"""

    name: str
    self_ms: float
    total_ms: float
    calls: int
    alloc_kb: float = 0.0
    callers: tuple[str, ...] = ()
    children: tuple[ProfilerNodeSnapshot, ...] = ()

    def __post_init__(self) -> None:
        """輸入前提：由 `dataclass` 建構後自動觸發。核心轉換：校驗所有欄位型別、非負與有限浮點約束，並將 `callers` 與 `children` 正規化為不可變 `tuple` 寫回。回傳保證與拋錯條件：通過回傳 `None`；欄位違規時拋出 `ValueError`。"""
        require_pure_str(self.name, "ProfilerNodeSnapshot.name", non_empty=True)
        self_val = safe_real_to_float(self.self_ms, label="ProfilerNodeSnapshot.self_ms")
        total_val = safe_real_to_float(self.total_ms, label="ProfilerNodeSnapshot.total_ms")
        alloc_val = safe_real_to_float(self.alloc_kb, label="ProfilerNodeSnapshot.alloc_kb")
        if not math.isfinite(self_val) or self_val < 0.0:
            raise ValueError(f"ProfilerNodeSnapshot.self_ms must be finite and >= 0, got {self.self_ms!r}")
        if not math.isfinite(total_val) or total_val < 0.0:
            raise ValueError(f"ProfilerNodeSnapshot.total_ms must be finite and >= 0, got {self.total_ms!r}")
        if not math.isfinite(alloc_val):
            raise ValueError(f"ProfilerNodeSnapshot.alloc_kb must be finite, got {self.alloc_kb!r}")
        require_pure_int(self.calls, "ProfilerNodeSnapshot.calls", min_val=0, max_val=INT64_MAX)
        clean_callers = require_typed_tuple(self.callers, str, "ProfilerNodeSnapshot.callers")
        clean_children = require_typed_tuple(self.children, ProfilerNodeSnapshot, "ProfilerNodeSnapshot.children")
        object.__setattr__(self, "self_ms", self_val)
        object.__setattr__(self, "total_ms", total_val)
        object.__setattr__(self, "alloc_kb", alloc_val)
        object.__setattr__(self, "callers", clean_callers)
        object.__setattr__(self, "children", clean_children)


def _encode_profiler_snapshot(snap: ProfilerNodeSnapshot) -> MutableJsonObject:
    """輸入前提：`snap` 為合法 `ProfilerNodeSnapshot`。核心轉換：遞迴將節點與子樹轉換為標準 JSON 相容之 `MutableJsonObject`。回傳保證與拋錯條件：回傳新字典，不拋出例外。"""
    return {
        "name": snap.name,
        "self_ms": snap.self_ms,
        "total_ms": snap.total_ms,
        "calls": snap.calls,
        "alloc_kb": snap.alloc_kb,
        "callers": list(snap.callers),
        "children": [_encode_profiler_snapshot(ch) for ch in snap.children],
    }


def _check_existing_snapshot_bounds(
    node: ProfilerNodeSnapshot,
    *,
    depth: int,
    max_depth: int,
    max_nodes: int,
    counter: list[int],
) -> bool:
    """輸入前提：`node` 為既有快照，`depth`、`max_depth`、`max_nodes` 與單元素計數器 `counter` 為邊界參數。核心轉換：遞迴走訪並累計節點數，檢查是否超過深度或總節點上限。回傳保證與拋錯條件：合規回傳 `True`，超限短路回傳 `False`。"""
    if depth > max_depth:
        return False
    counter[0] += 1
    if counter[0] > max_nodes:
        return False
    for ch in node.children:
        if not _check_existing_snapshot_bounds(
            ch, depth=depth + 1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
        ):
            return False
    return True


def _decode_snapshot_node(
    raw: object,
    *,
    depth: int,
    max_depth: int,
    max_nodes: int,
    counter: list[int],
) -> Optional[ProfilerNodeSnapshot]:
    """輸入前提：`raw` 為不可信物件，附帶深度、節點上限與計數器。核心轉換：驗證深度、節點數與 `callers <= 64` 上限，遞迴解碼子節點並建構 `ProfilerNodeSnapshot`。回傳保證與拋錯條件：成功回傳快照，任何格式或越界錯誤皆 fail-open 回傳 `None`。"""
    if depth > max_depth or not isinstance(raw, Mapping):
        return None
    counter[0] += 1
    if counter[0] > max_nodes:
        return None
    raw_callers = raw.get("callers", ())
    raw_children = raw.get("children", ())
    if not isinstance(raw_callers, (list, tuple)) or len(raw_callers) > 64:
        return None
    if not isinstance(raw_children, (list, tuple)):
        return None
    decoded_children: list[ProfilerNodeSnapshot] = []
    for ch_raw in raw_children:
        ch_snap = _decode_snapshot_node(
            ch_raw, depth=depth + 1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
        )
        if ch_snap is None:
            return None
        decoded_children.append(ch_snap)
    try:
        return ProfilerNodeSnapshot(
            name=cast(str, raw.get("name")),
            self_ms=cast(float, raw.get("self_ms")),
            total_ms=cast(float, raw.get("total_ms")),
            calls=cast(int, raw.get("calls")),
            alloc_kb=cast(float, raw.get("alloc_kb", 0.0)),
            callers=cast(tuple[str, ...], raw_callers),
            children=tuple(decoded_children),
        )
    except (ValueError, TypeError):
        return None


def decode_profiler_snapshot(
    raw: object,
    *,
    max_depth: int = 32,
    max_nodes: int = 512,
) -> Optional[ProfilerNodeSnapshot]:
    """輸入前提：`raw` 為 `None`、`ProfilerNodeSnapshot` 或不可信 `Mapping`；`max_depth` 與 `max_nodes` 為合法範圍純 `int`。核心轉換：驗證上限參數後對既有快照查驗邊界或委派 `_decode_snapshot_node` 受限解碼。回傳保證與拋錯條件：回傳合法快照或 fail-open 回傳 `None`；上限參數本身非法時拋出 `ValueError`。"""
    require_pure_int(max_depth, "decode_profiler_snapshot.max_depth", min_val=1, max_val=256)
    require_pure_int(max_nodes, "decode_profiler_snapshot.max_nodes", min_val=1, max_val=100000)
    if raw is None:
        return None
    counter = [0]
    if isinstance(raw, ProfilerNodeSnapshot):
        return (
            raw
            if _check_existing_snapshot_bounds(
                raw, depth=1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
            )
            else None
        )
    return _decode_snapshot_node(raw, depth=1, max_depth=max_depth, max_nodes=max_nodes, counter=counter)


@dataclass(frozen=True, slots=True)
class _TreeRow:
    """樹狀瀑布表渲染過程使用之私有單行預格式化字串值物件。Post-init Invariants：7 個欄位皆為已格式化 `str` 且實例凍結。"""
    label: str
    pct_str: str
    total_str: str
    self_str: str
    calls_str: str
    alloc_str: str
    callers_str: str


def _collect_tree_rows(
    node: ProfilerNodeSnapshot,
    *,
    prefix: str,
    connector: str,
    parent_total_ms: Optional[float],
    include_mem: bool,
    include_callers: bool,
    rows: list[_TreeRow],
) -> None:
    """輸入前提：`node` 為合法快照，搭配縮排前綴、父耗時與顯示旗標收集至 `rows`。核心轉換：計算佔父耗時百分比（防除以零），建立 `_TreeRow` 並遞迴展開子節點連接線。回傳保證與拋錯條件：原地擴充 `rows` 並回傳 `None`，不拋出例外。"""
    if parent_total_ms is None:
        pct = 100.0 if node.total_ms > 0.0 else 0.0
    elif parent_total_ms > 0.0:
        pct = (node.total_ms / parent_total_ms) * 100.0
    else:
        pct = 0.0
    rows.append(
        _TreeRow(
            label=f"{prefix}{connector}{node.name}",
            pct_str=f"{pct:5.1f}%",
            total_str=f"{node.total_ms:8.2f}",
            self_str=f"{node.self_ms:8.2f}",
            calls_str=f"{node.calls:5d}",
            alloc_str=f"{node.alloc_kb:+9.1f}" if include_mem else "",
            callers_str=", ".join(node.callers) if include_callers else "",
        )
    )
    child_count = len(node.children)
    for idx, ch in enumerate(node.children):
        is_last = idx == child_count - 1
        next_prefix = prefix + ("" if not connector else ("   " if connector == "\\- " else "|  "))
        next_conn = "\\- " if is_last else "|- "
        _collect_tree_rows(
            ch,
            prefix=next_prefix,
            connector=next_conn,
            parent_total_ms=node.total_ms,
            include_mem=include_mem,
            include_callers=include_callers,
            rows=rows,
        )


def render_profiler_tree(
    root: ProfilerNodeSnapshot,
    *,
    include_mem: bool = False,
    include_callers: bool = True,
) -> str:
    """輸入前提：`root` 為 `ProfilerNodeSnapshot`，`include_mem` 與 `include_callers` 為純 `bool`。核心轉換：展開樹狀列、計算對齊欄寬並組裝多行 ASCII 瀑布表。回傳保證與拋錯條件：回傳格式化表格 `str`；參數型別錯誤時拋出 `ValueError`。"""
    if not isinstance(root, ProfilerNodeSnapshot):
        raise ValueError(f"render_profiler_tree requires ProfilerNodeSnapshot, got {root!r}")
    require_pure_bool(include_mem, "render_profiler_tree.include_mem")
    require_pure_bool(include_callers, "render_profiler_tree.include_callers")
    rows: list[_TreeRow] = []
    _collect_tree_rows(
        root,
        prefix="",
        connector="",
        parent_total_ms=None,
        include_mem=include_mem,
        include_callers=include_callers,
        rows=rows,
    )
    scope_width = max(len("Scope"), *(len(row.label) for row in rows))
    header_parts = [
        f"{'Scope':<{scope_width}}",
        f"{'%Parent':>7}",
        f"{'Total ms':>8}",
        f"{'Self ms':>8}",
        f"{'Calls':>5}",
    ]
    if include_mem:
        header_parts.append(f"{'Alloc KB':>9}")
    if include_callers:
        header_parts.append("Callers")
    header = "  ".join(header_parts)
    lines = [header, "-" * max(len(header), scope_width + 38)]
    for row in rows:
        cols = [
            f"{row.label:<{scope_width}}",
            f"{row.pct_str:>7}",
            row.total_str,
            row.self_str,
            row.calls_str,
        ]
        if include_mem:
            cols.append(row.alloc_str)
        if include_callers and row.callers_str:
            cols.append(row.callers_str)
        lines.append("  ".join(cols).rstrip())
    return "\n".join(lines)


# Profiler 協定、零開銷 NullProfiler 與執行緒局部堆疊計時會話 ProfilerSession
class Profiler(Protocol):
    """階層式執行計時、跨階段子樹合併與記憶體歸因之 `Protocol` 介面協定。Post-init Invariants：所有實作體皆支援多執行緒安全進出 `with` 區塊。"""

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`。核心轉換：協定簽章宣告，建立絕對或當前路徑下之計時上下文管理器。回傳保證與拋錯條件：回傳 `AbstractContextManager[None]`；非純 `str` 時實作體拋出 `ValueError`。"""
        ...

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path` 為必填非空相對路徑純 `str`，`name`、`caller` 為選填純 `str`。核心轉換：協定簽章宣告，強制掛載於當前執行緒活躍節點下。回傳保證與拋錯條件：回傳 `AbstractContextManager[None]`；路徑為空或型別錯誤時拋出 `ValueError`。"""
        ...

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：`subtree` 為 `ProfilerNodeSnapshot`，`mount_path` 為選填純 `str`。核心轉換：協定簽章宣告，合併外部子樹並扣除父層重複計時。回傳保證與拋錯條件：回傳 `None`；參數型別錯誤時拋出 `ValueError`。"""
        ...

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：協定簽章宣告，擷取當前累積剖析樹之不可變快照。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        ...

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：協定簽章宣告，查詢當前執行緒活躍剖析路徑。回傳保證與拋錯條件：回傳 `'/'` 串接路徑或 `''`，不拋出例外。"""
        ...


class _NullScopeGuard(AbstractContextManager[None]):
    """供 `NullProfiler` 使用之零開銷無狀態空操作上下文管理器。Post-init Invariants：`__slots__ = ()` 不持有任何鎖或參照，進出區塊零副作用。"""
    __slots__ = ()

    def __enter__(self) -> None:
        """輸入前提：`with` 進入時自動呼叫。核心轉換：空操作。回傳保證與拋錯條件：固定回傳 `None`，不拋出例外。"""
        return None

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：`with` 離開時自動傳入例外三元組。核心轉換：空操作。回傳保證與拋錯條件：回傳 `None`（不吞除業務例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)


class NullProfiler:
    """當效能剖析未啟用時注入之零開銷空操作 `Profiler` 實作體（Null Object Pattern）。Post-init Invariants：不配置任何節點樹、鎖或執行緒局部狀態，所有計時範疇進出皆為常數時間空操作。"""

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：接受與 `Profiler.scope` 相同之選填路徑與呼叫端參數。核心轉換：忽略參數並直接回傳無狀態 `_NullScopeGuard()`。回傳保證與拋錯條件：回傳空操作上下文管理器，不拋出例外。"""
        _ = (path, name, caller)
        return _NullScopeGuard()

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：接受與 `Profiler.scope_relative` 相同之參數。核心轉換：忽略參數並回傳 `_NullScopeGuard()`。回傳保證與拋錯條件：回傳空操作上下文管理器，不拋出例外。"""
        _ = (path, name, caller)
        return _NullScopeGuard()

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：接受外部子樹快照與選填掛載路徑。核心轉換：空操作直接丟棄，不累積任何計時。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        _ = (subtree, mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：建構並回傳零耗時、零呼叫次數之空白 `'Root'` `ProfilerNodeSnapshot`。回傳保證與拋錯條件：回傳合法空白根快照，不拋出例外。"""
        return ProfilerNodeSnapshot(name="Root", self_ms=0.0, total_ms=0.0, calls=0)

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：固定回傳空路徑字串 `''`。回傳保證與拋錯條件：回傳 `''`，不拋出例外。"""
        return ""


def _capture_caller_site(skip_frames: int = 3) -> Optional[str]:
    """輸入前提：`skip_frames` 為向上跳過之呼叫堆疊層數（預設 `3` 以跳過剖析器內部包裝層）。核心轉換：透過 `inspect.currentframe()` 擷取呼叫端 `'檔名:行號'`，並於 `finally` 顯式 `del frame` 破除堆疊訊框循環參照。回傳保證與拋錯條件：回傳簡短來源座標 `str` 或 `None`，不拋出例外。"""
    frame = inspect.currentframe()
    try:
        for _ in range(skip_frames):
            if frame is None:
                return None
            frame = frame.f_back
        if frame is None:
            return None
        filename = frame.f_code.co_filename
        lineno = frame.f_lineno
        base = os.path.basename(filename) if filename else "<unknown>"
        return f"{base}:{lineno}"
    finally:
        del frame


@dataclass(slots=True)
class _ProfilerNode:
    """剖析會話內部可變累積樹節點（記錄自身奈秒耗時、呼叫數、自身淨配置位元組、呼叫端列表與子節點字典）。Post-init Invariants：所有對實例欄位與 `children` 之讀寫皆受所屬 `_ProfilerState._lock` (`RLock`) 保護。"""
    name: str
    full_path: str
    self_ns: int = 0
    calls: int = 0
    self_alloc_bytes: int = 0
    callers: list[str] = field(default_factory=list)
    children: dict[str, _ProfilerNode] = field(default_factory=dict)


@dataclass(slots=True)
class _ActiveScopeFrame:
    """單一執行緒活躍 `with profiler.scope(...)` 區塊之執行期堆疊訊框，追蹤進入時刻、起始記憶體與子層已消耗之耗時／配置量以精確扣除計算 `self_ns`。Post-init Invariants：僅由所屬執行緒之 `_ThreadScopeLocal.stack` 讀寫，無跨執行緒競爭。"""
    node: _ProfilerNode
    start_ns: int
    nested_child_ns: int = 0
    start_alloc_bytes: Optional[int] = None
    nested_child_alloc_bytes: int = 0


class _ThreadScopeLocal(threading.local):
    """繼承自 `threading.local` 之執行緒局部活躍剖析堆疊容器。Post-init Invariants：每個執行緒獨立擁有 `self.stack: list[_ActiveScopeFrame]`，確保多執行緒並行計時互不串線。"""
    def __init__(self) -> None:
        """輸入前提：由 `threading.local` 於各執行緒首次存取時自動觸發。核心轉換：初始化空活躍訊框堆疊 `self.stack = []`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self.stack: list[_ActiveScopeFrame] = []


@dataclass(frozen=True, slots=True)
class _SnapshotAccum:
    """將內部可變 `_ProfilerNode` 遞迴轉為不可變 `ProfilerNodeSnapshot` 時向上回傳累計總奈秒與總配置位元組之暫態輔助值物件。Post-init Invariants：實例凍結不可變。"""
    snap: ProfilerNodeSnapshot
    total_ns: int
    total_alloc_bytes: int


def _parse_scope_segments(path: Optional[str], name: Optional[str], *, require_path: bool) -> list[str]:
    """輸入前提：`path` 與 `name` 為選填純 `str`，`require_path` 控制是否強制 `path` 非空。核心轉換／檢查：校驗純 `str` 後按 `'/'` 切分去除首尾空白並過濾空段，最後追加非空 `name` 區段。回傳保證與拋錯條件：回傳乾淨區段 `list[str]`；型別不符或必填卻為空時拋出 `ValueError`。"""
    segs: list[str] = []
    if path is not None:
        require_pure_str(path, "profiler scope path", non_empty=require_path)
        for raw_seg in path.split("/"):
            cleaned = raw_seg.strip()
            if cleaned:
                segs.append(cleaned)
    if name is not None:
        clean_name = require_pure_str(name, "profiler scope name").strip()
        if clean_name:
            segs.append(clean_name)
    return segs


def _get_or_create_node(anchor: _ProfilerNode, segments: Sequence[str]) -> _ProfilerNode:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`，`anchor` 為起始節點，`segments` 為非空區段序列。核心轉換：沿 `segments` 逐層查找或原地建立子 `_ProfilerNode` 並維護 `'/'` 串接之 `full_path`。回傳保證與拋錯條件：回傳末端目標 `_ProfilerNode`，不拋出例外。"""
    cur = anchor
    for seg in segments:
        nxt = cur.children.get(seg)
        if nxt is None:
            child_path = f"{cur.full_path}/{seg}" if cur.full_path else seg
            nxt = _ProfilerNode(name=seg, full_path=child_path)
            cur.children[seg] = nxt
        cur = nxt
    return cur


def _record_node_caller(node: _ProfilerNode, caller_tag: str) -> None:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`。核心轉換：在呼叫端標籤非空、尚未記錄且未達單節點上限 `_MAX_CALLERS_PER_NODE`（16）時追加至 `node.callers`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not caller_tag:
        return
    if caller_tag not in node.callers and len(node.callers) < _MAX_CALLERS_PER_NODE:
        node.callers.append(caller_tag)


def _merge_node_recursive(target: _ProfilerNode, src: ProfilerNodeSnapshot) -> None:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`，`target` 為目標內部節點，`src` 為待合併之不可變快照。核心轉換：累加 `self_ns`、`calls`、扣除子節點後之自身淨記憶體增量與呼叫端標籤，並遞迴合併所有子節點。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    target.self_ns += int(round(src.self_ms * 1_000_000.0))
    target.calls += src.calls
    child_alloc_kb = sum(ch.alloc_kb for ch in src.children)
    target.self_alloc_bytes += int(round((src.alloc_kb - child_alloc_kb) * 1024.0))
    for caller_tag in src.callers:
        _record_node_caller(target, caller_tag)
    for child_snap in src.children:
        child_node = _get_or_create_node(target, (child_snap.name,))
        _merge_node_recursive(child_node, child_snap)


def _build_snapshot_accum(node: _ProfilerNode) -> _SnapshotAccum:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`。核心轉換：後序遞迴將子樹轉為快照並依總耗時降冪排序，加總計算當前節點 `total_ms` 與 `alloc_kb` 後封裝為不可變 `ProfilerNodeSnapshot`。回傳保證與拋錯條件：回傳 `_SnapshotAccum`，不拋出例外。"""
    child_accums = [_build_snapshot_accum(ch) for ch in node.children.values()]
    child_accums.sort(key=lambda acc: (-acc.total_ns, acc.snap.name))
    total_ns = node.self_ns + sum(acc.total_ns for acc in child_accums)
    total_alloc = node.self_alloc_bytes + sum(acc.total_alloc_bytes for acc in child_accums)
    snap = ProfilerNodeSnapshot(
        name=node.name,
        self_ms=round(node.self_ns / 1_000_000.0, 4),
        total_ms=round(total_ns / 1_000_000.0, 4),
        calls=node.calls,
        alloc_kb=round(total_alloc / 1024.0, 4),
        callers=tuple(node.callers),
        children=tuple(acc.snap for acc in child_accums),
    )
    return _SnapshotAccum(snap=snap, total_ns=total_ns, total_alloc_bytes=total_alloc)


class _ScopeGuard(AbstractContextManager[None]):
    """綁定單次 `scope`／`scope_relative` 呼叫之具狀態計時上下文管理器，確保單次進入與冪等退出計帳。Post-init Invariants：`__exit__` 保證即使區塊內拋出業務例外仍完成計時結算且不吞沒例外。"""
    __slots__ = ("_state", "_segs", "_anchor_to_current", "_caller", "_frame", "_exited")

    def __init__(
        self,
        state: _ProfilerState,
        segs: list[str],
        *,
        anchor_to_current: bool,
        caller: Optional[str],
    ) -> None:
        """輸入前提：由 `_ProfilerState.enter_scope` 內部建構傳入已驗證之區段與錨定策略。核心轉換：保存目標狀態與區段參數，初始化 `_frame = None` 與 `_exited = False`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self._state = state
        self._segs = segs
        self._anchor_to_current = anchor_to_current
        self._caller = caller
        self._frame: Optional[_ActiveScopeFrame] = None
        self._exited = False

    def __enter__(self) -> None:
        """輸入前提：由 `with` 進入區塊時呼叫。核心轉換：若尚未進入且未退出，委派 `_state.begin_scope` 壓入活躍計時訊框。回傳保證與拋錯條件：固定回傳 `None`，不拋出例外。"""
        if self._frame is None and not self._exited:
            self._frame = self._state.begin_scope(
                self._segs,
                anchor_to_current=self._anchor_to_current,
                caller=self._caller,
            )
        return None

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：由 `with` 離開區塊時自動傳入例外三元組。核心轉換：標記 `_exited = True` 並呼叫 `_state.exit_scope` 彈出訊框結算耗時與記憶體增量。回傳保證與拋錯條件：回傳 `None`（原樣傳播區塊內例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)
        if not self._exited:
            self._exited = True
            if self._frame is not None:
                self._state.exit_scope(self._frame)


class _ProfilerState:
    """`ProfilerSession` 內部狀態核心，負責協調執行緒局部活躍訊框堆疊與受 `RLock` 保護之共享剖析樹。Post-init Invariants：鎖內絕不執行 `inspect.currentframe()` 反射採樣，且剖析器自身探測開銷會自外層父訊框之 `self_ns` 中扣除。"""
    def __init__(self, root_name: str, *, track_memory: bool, capture_callers: bool) -> None:
        """輸入前提：`root_name` 為已去空白非空純 `str`，`track_memory` 與 `capture_callers` 為純 `bool`。核心轉換：建立根 `_ProfilerNode`、`RLock` 與執行緒局部堆疊 `_ThreadScopeLocal`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self._root = _ProfilerNode(name=root_name, full_path="")
        self._lock = threading.RLock()
        self._local = _ThreadScopeLocal()
        self.track_memory = track_memory
        self._capture_callers = capture_callers

    def enter_scope(
        self,
        path: Optional[str],
        name: Optional[str],
        *,
        relative: bool,
        caller: Optional[str],
    ) -> _ScopeGuard:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`，`relative` 指定是否為強制相對路徑模式。核心轉換／檢查：驗證參數純型別並切分區段（`relative=True` 時強制區段非空，一般模式空區段回退 `'<scope>'`），建構回傳 `_ScopeGuard`。回傳保證與拋錯條件：回傳 `_ScopeGuard`；參數非法或相對路徑為空時拋出 `ValueError`。"""
        if caller is not None:
            require_pure_str(caller, "profiler scope caller")
        segs = _parse_scope_segments(path, name, require_path=relative)
        if not segs:
            if relative:
                raise ValueError("ProfilerSession.scope_relative requires a non-empty path or name.")
            segs = ["<scope>"]
        return _ScopeGuard(
            self,
            segs,
            anchor_to_current=bool(relative or path is None),
            caller=caller,
        )

    def begin_scope(
        self,
        segs: Sequence[str],
        *,
        anchor_to_current: bool,
        caller: Optional[str],
    ) -> _ActiveScopeFrame:
        """輸入前提：由 `_ScopeGuard.__enter__` 傳入非空 `segs`。核心轉換／鎖狀態：於 `_lock` 內取得或建立節點，鎖外執行首次自動呼叫端堆疊採樣與 `tracemalloc` 起始讀數，將剖析探針自身耗時記入父訊框 `nested_child_ns` 免污染父層 `self_ns`，最後推入新 `_ActiveScopeFrame`。回傳保證與拋錯條件：回傳活躍訊框，不拋出例外。"""
        probe_enter_ns = time.perf_counter_ns()
        stack = self._local.stack
        anchor = (stack[-1].node if stack else self._root) if anchor_to_current else self._root
        need_auto_caller = False
        with self._lock:
            node = _get_or_create_node(anchor, segs)
            if caller is not None:
                _record_node_caller(node, caller)
            elif self._capture_callers and len(node.callers) == 0:
                need_auto_caller = True
        # Why: inspect.currentframe 堆疊採樣開銷較高且涉及訊框物件，移至 RLock 鎖外執行以降低多執行緒鎖競爭
        if need_auto_caller:
            captured = _capture_caller_site(skip_frames=3)
            if captured is not None:
                with self._lock:
                    _record_node_caller(node, captured)
        start_alloc: Optional[int] = None
        if self.track_memory and tracemalloc.is_tracing():
            start_alloc = tracemalloc.get_traced_memory()[0]
        body_start_ns = time.perf_counter_ns()
        if stack:
            stack[-1].nested_child_ns += max(0, body_start_ns - probe_enter_ns)
        frame = _ActiveScopeFrame(node=node, start_ns=body_start_ns, start_alloc_bytes=start_alloc)
        stack.append(frame)
        return frame

    def exit_scope(self, frame: _ActiveScopeFrame) -> None:
        """輸入前提：`frame` 為先前由 `begin_scope` 推入之活躍訊框。核心轉換／鎖狀態：先擷取結束時刻與記憶體讀數並更新執行緒局部堆疊及父訊框子耗時累計，再短暫取得 `_lock` 將淨自身耗時 `self_delta_ns` 與淨記憶體增量累加回共享節點。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        end_ns = time.perf_counter_ns()
        end_alloc: Optional[int] = None
        if self.track_memory and frame.start_alloc_bytes is not None and tracemalloc.is_tracing():
            end_alloc = tracemalloc.get_traced_memory()[0]
        stack = self._local.stack
        if stack and stack[-1] is frame:
            stack.pop()
        elif frame in stack:
            stack.remove(frame)
        elapsed_ns = max(0, end_ns - frame.start_ns)
        self_delta_ns = max(0, elapsed_ns - frame.nested_child_ns)
        alloc_delta = (end_alloc - frame.start_alloc_bytes) if (end_alloc is not None and frame.start_alloc_bytes is not None) else 0
        self_alloc_delta = alloc_delta - frame.nested_child_alloc_bytes
        if stack:
            parent_frame = stack[-1]
            parent_frame.nested_child_ns += elapsed_ns
            parent_frame.nested_child_alloc_bytes += alloc_delta
        with self._lock:
            frame.node.calls += 1
            frame.node.self_ns += self_delta_ns
            frame.node.self_alloc_bytes += self_alloc_delta

    def merge_subtree(self, subtree: ProfilerNodeSnapshot, *, mount_path: Optional[str]) -> None:
        """輸入前提：`subtree` 必須為 `ProfilerNodeSnapshot`，`mount_path` 為選填純 `str`。核心轉換／鎖狀態：定位掛載節點（指定路徑、當前活躍節點或根節點）；若掛載點正處於活躍計時堆疊中則累加其 `nested_child_ns`，否則直接自掛載點已結算之 `self_ns` 扣除子樹總耗時以消除跨進程雙重計帳，最後遞迴合併子樹。回傳保證與拋錯條件：回傳 `None`；參數型別不符拋出 `ValueError`。"""
        if not isinstance(subtree, ProfilerNodeSnapshot):
            raise ValueError(f"merge_subtree requires ProfilerNodeSnapshot, got {subtree!r}")
        if mount_path is not None:
            require_pure_str(mount_path, "merge_subtree.mount_path")
        stack = self._local.stack
        child_total_ns = int(round(subtree.total_ms * 1_000_000.0))
        with self._lock:
            if mount_path is not None and mount_path.strip():
                segs = _parse_scope_segments(mount_path, None, require_path=False)
                mount_node = _get_or_create_node(self._root, segs)
            elif stack:
                mount_node = stack[-1].node
            else:
                mount_node = self._root
            merge_into_root_directly = (
                mount_node is self._root
                and mount_path is None
                and not stack
                and subtree.name == self._root.name
            )
            if merge_into_root_directly:
                _merge_node_recursive(self._root, subtree)
                return
            active_match: Optional[_ActiveScopeFrame] = None
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx].node is mount_node:
                    active_match = stack[idx]
                    break
            if active_match is not None:
                active_match.nested_child_ns += child_total_ns
            else:
                mount_node.self_ns = max(0, mount_node.self_ns - child_total_ns)
            target_child = _get_or_create_node(mount_node, (subtree.name,))
            _merge_node_recursive(target_child, subtree)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換／鎖狀態：於 `self._lock` 下呼叫 `_build_snapshot_accum` 產出整棵剖析樹之不可變快照複本。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        with self._lock:
            return _build_snapshot_accum(self._root).snap

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：無鎖讀取當前執行緒局部堆疊頂端節點之 `full_path`。回傳保證與拋錯條件：回傳路徑 `str`（無活躍區段時為 `''`），不拋出例外。"""
        stack = self._local.stack
        return stack[-1].node.full_path if stack else ""


class ProfilerSession:
    """執行緒安全、無全域單例污染之階層式效能剖析會話實作體。Post-init Invariants：完整實作 `Profiler` 協定，支援多執行緒獨立計時堆疊、跨進程子樹扣除合併與可選 `tracemalloc` 記憶體歸因。"""

    def __init__(
        self,
        root_name: str = "Root",
        *,
        track_memory: bool = False,
        capture_callers: bool = True,
    ) -> None:
        """輸入前提：`root_name` 為非空純 `str`（預設 `'Root'`），`track_memory` 與 `capture_callers` 為純 `bool`。核心轉換／檢查：校驗參數型別後初始化內部 `_ProfilerState`。回傳保證與拋錯條件：回傳 `None`；參數型別或空根名違規時拋出 `ValueError`。"""
        clean_root = require_pure_str(root_name, "ProfilerSession.root_name", non_empty=True).strip()
        require_pure_bool(track_memory, "ProfilerSession.track_memory")
        require_pure_bool(capture_callers, "ProfilerSession.capture_callers")
        self._state = _ProfilerState(
            clean_root,
            track_memory=track_memory,
            capture_callers=capture_callers,
        )

    @property
    def track_memory(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：回傳本剖析會話是否啟用記憶體配置增量追蹤。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self._state.track_memory

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`（`path=None` 時掛載於當前活躍節點下，給定 `path` 時自根節點展開）。核心轉換：委派 `_state.enter_scope(..., relative=False)`。回傳保證與拋錯條件：回傳計時上下文管理器；非純 `str` 拋出 `ValueError`。"""
        return self._state.enter_scope(path, name, relative=False, caller=caller)

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path` 為必填非空純 `str` 相對子路徑，`name`、`caller` 為選填純 `str`。核心轉換：委派 `_state.enter_scope(..., relative=True)` 強制掛載於當前執行緒活躍區段之下。回傳保證與拋錯條件：回傳計時上下文管理器；路徑為空或非純 `str` 拋出 `ValueError`。"""
        return self._state.enter_scope(path, name, relative=True, caller=caller)

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：`subtree` 為 `ProfilerNodeSnapshot`，`mount_path` 為選填掛載路徑純 `str`。核心轉換：委派 `_state.merge_subtree` 合併子樹並扣除父節點重複計時。回傳保證與拋錯條件：回傳 `None`；型別錯誤拋出 `ValueError`。"""
        self._state.merge_subtree(subtree, mount_path=mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：委派 `_state.snapshot()` 擷取不可變剖析樹快照。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        return self._state.snapshot()

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：查詢當前執行緒正在執行之最內層剖析路徑。回傳保證與拋錯條件：回傳 `'/'` 分隔路徑或 `''`，不拋出例外。"""
        return self._state.current_span_path()


# tracemalloc 所有權守衛、飛行日誌資料載體與延遲百分位環形緩衝區
@dataclass(slots=True)
class _TracemallocGuardState:
    """全進程唯一之 `tracemalloc` 活躍參照計數與所有權同步容器。Post-init Invariants：`guard_lock` 串行保護 `active_guards` 與 `owned_by_guards`，確保多執行緒並發任務不會提前關閉在途記憶體追蹤。"""

    _INSTANCE: ClassVar[Optional[_TracemallocGuardState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    guard_lock: threading.Lock
    active_guards: int = 0
    owned_by_guards: bool = False

    @classmethod
    def instance(cls) -> _TracemallocGuardState:
        """輸入前提：無參數類別方法。核心轉換：以雙重檢查鎖初始化全進程唯一 `_TracemallocGuardState`。回傳保證與拋錯條件：回傳單例狀態實例，不拋出例外。"""
        inst = cls._INSTANCE
        if inst is not None:
            return inst
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = _TracemallocGuardState(guard_lock=threading.Lock())
            return cls._INSTANCE

    def acquire_guard(self) -> None:
        """輸入前提：由啟用追蹤之守衛進入時呼叫。核心轉換：於 `guard_lock` 下在計數 `0 -> 1` 且外部未啟動 `tracemalloc` 時啟動追蹤並記錄所有權，隨後遞增活躍計數。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self.guard_lock:
            if self.active_guards == 0 and not tracemalloc.is_tracing():
                tracemalloc.start()
                self.owned_by_guards = True
            self.active_guards += 1

    def release_guard(self) -> None:
        """輸入前提：由已獲取計數之守衛離開時呼叫。核心轉換：於 `guard_lock` 下遞減活躍計數，僅當計數歸零且由守衛群持有啟動所有權時呼叫 `tracemalloc.stop()`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self.guard_lock:
            if self.active_guards > 0:
                self.active_guards -= 1
            if self.active_guards == 0 and self.owned_by_guards:
                self.owned_by_guards = False
                if tracemalloc.is_tracing():
                    tracemalloc.stop()


class MemoryTrackingGuard:
    """具跨執行緒參照計數與所有權冪等保證之 `tracemalloc` 上下文管理器。Post-init Invariants：僅當 `enabled=True` 且全進程首個進入守衛前尚未啟動 `tracemalloc` 時啟動，並待最後一個活躍守衛退出時停止，絕不干擾外部既有追蹤或在途並發任務。"""

    def __init__(self, enabled: bool) -> None:
        """輸入前提：`enabled` 必須為純 `bool`。核心轉換：校驗布林型別並初始化當前實例進入旗標 `_entered = False`。回傳保證與拋錯條件：回傳 `None`；非純 `bool` 拋出 `ValueError`。"""
        require_pure_bool(enabled, "MemoryTrackingGuard.enabled")
        self._enabled = enabled
        self._entered = False

    def __enter__(self) -> MemoryTrackingGuard:
        """輸入前提：由 `with` 進入區塊時呼叫。核心轉換：若啟用且尚未進入則透過 `_TracemallocGuardState` 原子遞增活躍計數並按需啟動 `tracemalloc`。回傳保證與拋錯條件：回傳 `self`，不拋出例外。"""
        if self._enabled and not self._entered:
            _TracemallocGuardState.instance().acquire_guard()
            self._entered = True
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：由 `with` 離開區塊時呼叫。核心轉換：若本實例已登記進入則原子遞減活躍計數，並於歸零且持有所有權時關閉 `tracemalloc`。回傳保證與拋錯條件：回傳 `None`（不吞沒業務例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)
        if self._entered:
            self._entered = False
            _TracemallocGuardState.instance().release_guard()


@dataclass(frozen=True, slots=True)
class FlightLogConfig:
    """3+1 JSONL 飛行日誌之單檔大小、歷史輪替份數、保留天數、常駐進程日誌上限、慢任務門檻與測試沙盒靜默策略不可變組態。Post-init Invariants：所有整數與有限非負浮點門檻皆通過上下界校驗且實例凍結。"""

    enabled: bool = True
    max_bytes_per_file: int = 5242880
    max_history_files: int = 3
    retention_days: int = 7
    max_daemon_files: int = 10
    slow_threshold_ms: float = 1000.0
    respect_sandbox: bool = True

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證布林旗標、位元組／份數／天數整數範圍，並將 `slow_threshold_ms` 正規化為有限非負 `float`。回傳保證與拋錯條件：通過回傳 `None`；任一參數越界或型別錯誤拋出 `ValueError`。"""
        require_pure_bool(self.enabled, "FlightLogConfig.enabled")
        require_pure_int(self.max_bytes_per_file, "FlightLogConfig.max_bytes_per_file", min_val=1, max_val=INT64_MAX)
        require_pure_int(self.max_history_files, "FlightLogConfig.max_history_files", min_val=0, max_val=1000)
        require_pure_int(self.retention_days, "FlightLogConfig.retention_days", min_val=1, max_val=3650)
        require_pure_int(self.max_daemon_files, "FlightLogConfig.max_daemon_files", min_val=1, max_val=1000)
        slow_val = safe_real_to_float(self.slow_threshold_ms, label="FlightLogConfig.slow_threshold_ms")
        if not math.isfinite(slow_val) or slow_val < 0.0:
            raise ValueError(
                f"FlightLogConfig.slow_threshold_ms must be finite and >= 0, got {self.slow_threshold_ms!r}"
            )
        object.__setattr__(self, "slow_threshold_ms", slow_val)
        require_pure_bool(self.respect_sandbox, "FlightLogConfig.respect_sandbox")


@dataclass(frozen=True, slots=True)
class DaemonLogRecord:
    """常駐進程生命週期與熱 RPC 請求摘要之不可變 JSONL 紀錄載體。Post-init Invariants：必填欄位非空、`epoch_ms`/`pid` 為非負 int64 純整數，且 `detail` 經嚴格深拷貝後以 `MappingProxyType` 凍結。"""

    ts_utc: str
    epoch_ms: int
    daemon_boot_id: str
    pid: int
    event: str
    level: LogLevel = LogLevel.INFO
    trace_id: str = ""
    task_id: str = ""
    detail: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證時間戳、啟動 ID、事件名、等級與整數欄位，並深拷貝凍結 `detail`。回傳保證與拋錯條件：通過回傳 `None`；違規時拋出 `ValueError`。"""
        require_pure_str(self.ts_utc, "DaemonLogRecord.ts_utc", non_empty=True)
        require_pure_int(self.epoch_ms, "DaemonLogRecord.epoch_ms", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.daemon_boot_id, "DaemonLogRecord.daemon_boot_id", non_empty=True)
        require_pure_int(self.pid, "DaemonLogRecord.pid", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.event, "DaemonLogRecord.event", non_empty=True)
        if not isinstance(self.level, LogLevel):
            raise ValueError(f"DaemonLogRecord.level must be LogLevel, got {self.level!r}")
        require_pure_str(self.trace_id, "DaemonLogRecord.trace_id")
        require_pure_str(self.task_id, "DaemonLogRecord.task_id")
        cloned = clone_strict_json_object(self.detail, label="DaemonLogRecord.detail")
        object.__setattr__(self, "detail", MappingProxyType(cloned))


@dataclass(frozen=True, slots=True)
class DailyEventRecord:
    """跨進程每日主幹事件（進出命令、內核事件、模組警告與錯誤）不可變 JSONL 紀錄載體。Post-init Invariants：`message` 完成孤立 surrogate 消毒，`fields` 經嚴格 JSON 深拷貝後以 `MappingProxyType` 凍結。"""

    ts_utc: str
    epoch_ms: int
    kind: str
    trace_id: str
    daemon_boot_id: str
    pid: int
    exec_mode: str
    module: str
    task_id: str = ""
    level: LogLevel = LogLevel.INFO
    ok: Optional[bool] = None
    duration_ms: Optional[float] = None
    exit_code: Optional[int] = None
    message: str = ""
    fields: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證各必填與選填數值／布林欄位、以 `sanitize_utf8_text` 消毒 `message` 並深拷貝凍結 `fields`。回傳保證與拋錯條件：通過回傳 `None`；違規時拋出 `ValueError`。"""
        require_pure_str(self.ts_utc, "DailyEventRecord.ts_utc", non_empty=True)
        require_pure_int(self.epoch_ms, "DailyEventRecord.epoch_ms", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.kind, "DailyEventRecord.kind", non_empty=True)
        require_pure_str(self.trace_id, "DailyEventRecord.trace_id")
        require_pure_str(self.daemon_boot_id, "DailyEventRecord.daemon_boot_id")
        require_pure_int(self.pid, "DailyEventRecord.pid", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.exec_mode, "DailyEventRecord.exec_mode")
        require_pure_str(self.module, "DailyEventRecord.module")
        require_pure_str(self.task_id, "DailyEventRecord.task_id")
        if not isinstance(self.level, LogLevel):
            raise ValueError(f"DailyEventRecord.level must be LogLevel, got {self.level!r}")
        if self.ok is not None:
            require_pure_bool(self.ok, "DailyEventRecord.ok")
        if self.duration_ms is not None:
            dur = safe_real_to_float(self.duration_ms, label="DailyEventRecord.duration_ms")
            if not math.isfinite(dur) or dur < 0.0:
                raise ValueError(f"DailyEventRecord.duration_ms must be finite and >= 0, got {self.duration_ms!r}")
            object.__setattr__(self, "duration_ms", dur)
        if self.exit_code is not None:
            require_pure_int(self.exit_code, "DailyEventRecord.exit_code", min_val=INT64_MIN, max_val=INT64_MAX)
        object.__setattr__(
            self,
            "message",
            sanitize_utf8_text(require_pure_str(self.message, "DailyEventRecord.message")),
        )
        cloned = clone_strict_json_object(self.fields, label="DailyEventRecord.fields")
        object.__setattr__(self, "fields", MappingProxyType(cloned))


@dataclass(frozen=True, slots=True)
class ExecutionTraceRecord:
    """單次任務執行效能追蹤不可變 JSONL 紀錄載體（整合耗時、常駐記憶體水位變化、派發鏈、剖析樹快照與錯誤快照）。Post-init Invariants：`args` 與 `dispatched_tasks` 為不可變純字串元組，選填之 `error_detail` 與 `runtime_snapshot` 皆為唯讀 `MappingProxyType`。"""

    ts_utc: str
    epoch_ms: int
    trace_id: str
    daemon_boot_id: str
    pid: int
    task_id: str
    args: tuple[str, ...]
    caller_mode: str
    caller_cwd: str
    executed_hot: bool
    exit_code: int
    ok: bool
    duration_ms: float
    rss_kb: int = 0
    rss_delta_kb: int = 0
    mem_tracked: bool = False
    dispatched_tasks: tuple[str, ...] = ()
    profiler_tree: Optional[ProfilerNodeSnapshot] = None
    error_code: str = ""
    error_detail: Optional[JsonObject] = None
    runtime_snapshot: Optional[JsonObject] = None

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：全面校驗所有計時、RSS、退出碼、字串元組與選填 `ProfilerNodeSnapshot`，並深拷貝凍結附加字典欄位。回傳保證與拋錯條件：通過回傳 `None`；任一欄位型別或範圍非法時拋出 `ValueError`。"""
        require_pure_str(self.ts_utc, "ExecutionTraceRecord.ts_utc", non_empty=True)
        require_pure_int(self.epoch_ms, "ExecutionTraceRecord.epoch_ms", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.trace_id, "ExecutionTraceRecord.trace_id")
        require_pure_str(self.daemon_boot_id, "ExecutionTraceRecord.daemon_boot_id")
        require_pure_int(self.pid, "ExecutionTraceRecord.pid", min_val=0, max_val=INT64_MAX)
        require_pure_str(self.task_id, "ExecutionTraceRecord.task_id", non_empty=True)
        object.__setattr__(self, "args", require_typed_tuple(self.args, str, "ExecutionTraceRecord.args"))
        require_pure_str(self.caller_mode, "ExecutionTraceRecord.caller_mode")
        require_pure_str(self.caller_cwd, "ExecutionTraceRecord.caller_cwd")
        require_pure_bool(self.executed_hot, "ExecutionTraceRecord.executed_hot")
        require_pure_int(self.exit_code, "ExecutionTraceRecord.exit_code", min_val=INT64_MIN, max_val=INT64_MAX)
        require_pure_bool(self.ok, "ExecutionTraceRecord.ok")
        dur = safe_real_to_float(self.duration_ms, label="ExecutionTraceRecord.duration_ms")
        if not math.isfinite(dur) or dur < 0.0:
            raise ValueError(f"ExecutionTraceRecord.duration_ms must be finite and >= 0, got {self.duration_ms!r}")
        object.__setattr__(self, "duration_ms", dur)
        require_pure_int(self.rss_kb, "ExecutionTraceRecord.rss_kb", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.rss_delta_kb, "ExecutionTraceRecord.rss_delta_kb", min_val=INT64_MIN, max_val=INT64_MAX)
        require_pure_bool(self.mem_tracked, "ExecutionTraceRecord.mem_tracked")
        object.__setattr__(
            self,
            "dispatched_tasks",
            require_typed_tuple(self.dispatched_tasks, str, "ExecutionTraceRecord.dispatched_tasks"),
        )
        if self.profiler_tree is not None and not isinstance(self.profiler_tree, ProfilerNodeSnapshot):
            raise ValueError(
                f"ExecutionTraceRecord.profiler_tree must be ProfilerNodeSnapshot or None, got {self.profiler_tree!r}"
            )
        require_pure_str(self.error_code, "ExecutionTraceRecord.error_code")
        if self.error_detail is not None:
            object.__setattr__(
                self,
                "error_detail",
                MappingProxyType(clone_strict_json_object(self.error_detail, label="ExecutionTraceRecord.error_detail")),
            )
        if self.runtime_snapshot is not None:
            object.__setattr__(
                self,
                "runtime_snapshot",
                MappingProxyType(
                    clone_strict_json_object(self.runtime_snapshot, label="ExecutionTraceRecord.runtime_snapshot")
                ),
            )


def _parse_execution_trace_dict(doc: Mapping[str, object]) -> Optional[ExecutionTraceRecord]:
    """輸入前提：`doc` 為自 `perf/*.jsonl` 讀出之不可信字典。核心轉換：檢查容器欄位為 `list`/`Mapping`、受限解碼巢狀 `profiler_tree`，並將純量與字典深拷貝驗證統一交由 `ExecutionTraceRecord.__post_init__` 單次完成。回傳保證與拋錯條件：合法時回傳 `ExecutionTraceRecord`；遇欄位缺失、型別不符或損毀時一律 fail-open 回傳 `None`。"""
    raw_args = doc.get("args")
    raw_dispatched = doc.get("dispatched_tasks", [])
    if not isinstance(raw_args, list) or not isinstance(raw_dispatched, list):
        return None
    raw_err_detail = doc.get("error_detail")
    if raw_err_detail is not None and not isinstance(raw_err_detail, Mapping):
        return None
    raw_rt_snap = doc.get("runtime_snapshot")
    if raw_rt_snap is not None and not isinstance(raw_rt_snap, Mapping):
        return None
    raw_tree = doc.get("profiler_tree")
    tree_snap: Optional[ProfilerNodeSnapshot] = None
    if raw_tree is not None:
        tree_snap = decode_profiler_snapshot(raw_tree)
        if tree_snap is None:
            return None
    try:
        return ExecutionTraceRecord(
            ts_utc=cast(str, doc.get("ts_utc")),
            epoch_ms=cast(int, doc.get("epoch_ms")),
            trace_id=cast(str, doc.get("trace_id", "")),
            daemon_boot_id=cast(str, doc.get("daemon_boot_id", "")),
            pid=cast(int, doc.get("pid", 0)),
            task_id=cast(str, doc.get("task_id")),
            args=cast(tuple[str, ...], raw_args),
            caller_mode=cast(str, doc.get("caller_mode", "")),
            caller_cwd=cast(str, doc.get("caller_cwd", "")),
            executed_hot=cast(bool, doc.get("executed_hot")),
            exit_code=cast(int, doc.get("exit_code")),
            ok=cast(bool, doc.get("ok")),
            duration_ms=cast(float, doc.get("duration_ms")),
            rss_kb=cast(int, doc.get("rss_kb", 0)),
            rss_delta_kb=cast(int, doc.get("rss_delta_kb", 0)),
            mem_tracked=cast(bool, doc.get("mem_tracked", False)),
            dispatched_tasks=cast(tuple[str, ...], raw_dispatched),
            profiler_tree=tree_snap,
            error_code=cast(str, doc.get("error_code", "")),
            error_detail=cast(Optional[JsonObject], raw_err_detail),
            runtime_snapshot=cast(Optional[JsonObject], raw_rt_snap),
        )
    except (ValueError, TypeError):
        return None


def _summarize_samples(samples: Sequence[float]) -> MutableJsonObject:
    """輸入前提：`samples` 為非空耗時毫秒數序列。核心轉換：排序計算樣本數、最新值、平均值、`P95` 百分位值與最大值（四捨五入至小數第 4 位）。回傳保證與拋錯條件：回傳統計摘要 `MutableJsonObject`。"""
    count = len(samples)
    ordered = sorted(samples)
    p95_idx = min(count - 1, max(0, math.ceil(0.95 * count) - 1))
    return {
        "count": count,
        "latest_ms": round(samples[-1], 4),
        "avg_ms": round(sum(samples) / count, 4),
        "p95_ms": round(ordered[p95_idx], 4),
        "max_ms": round(ordered[-1], 4),
    }


def _collect_phase_timings(node: ProfilerNodeSnapshot, prefix: str, out: dict[str, list[float]]) -> None:
    """輸入前提：`node` 為剖析樹快照，`prefix` 為父路徑前綴，`out` 為收集字典。核心轉換：遞迴走訪所有非根子節點，按完整階層路徑彙集各次執行之 `total_ms` 樣本。回傳保證與拋錯條件：原地更新 `out` 並回傳 `None`，不拋出例外。"""
    for child in node.children:
        child_path = f"{prefix}/{child.name}" if prefix else child.name
        out.setdefault(child_path, []).append(child.total_ms)
        _collect_phase_timings(child, child_path, out)


class ProfilerRingBuffer:
    """執行緒安全之有界近期執行追蹤環形緩衝區，即時聚合各任務與前 20 大耗時階段之延遲百分位統計。Post-init Invariants：容量受 `maxlen`（`1..100000`）嚴格限制，內部 `deque` 讀寫受私有 `threading.Lock` 保護。"""

    def __init__(self, maxlen: int = 512) -> None:
        """輸入前提：`maxlen` 為 `[1, 100000]` 範圍內純 `int`（預設 `512`）。核心轉換：驗證容量上限並初始化 `Lock` 與有界 `deque`。回傳保證與拋錯條件：回傳 `None`；`maxlen` 非法拋出 `ValueError`。"""
        require_pure_int(maxlen, "ProfilerRingBuffer.maxlen", min_val=1, max_val=100000)
        self._maxlen = maxlen
        self._lock = threading.Lock()
        self._entries: deque[ExecutionTraceRecord] = deque(maxlen=maxlen)

    def record(self, trace: ExecutionTraceRecord) -> None:
        """輸入前提：`trace` 必須為 `ExecutionTraceRecord` 實例。核心轉換／鎖狀態：於 `self._lock` 下追加紀錄（滿載時自動擠出最舊紀錄）。回傳保證與拋錯條件：回傳 `None`；型別不符拋出 `ValueError`。"""
        if not isinstance(trace, ExecutionTraceRecord):
            raise ValueError(f"ProfilerRingBuffer.record requires ExecutionTraceRecord, got {trace!r}")
        with self._lock:
            self._entries.append(trace)

    def recent(self, limit: int = 50) -> tuple[ExecutionTraceRecord, ...]:
        """輸入前提：`limit` 為非負 int64 純 `int`（預設 `50`）。核心轉換／鎖狀態：於 `self._lock` 下擷取最新最多 `limit` 筆紀錄元組。回傳保證與拋錯條件：回傳 `tuple[ExecutionTraceRecord, ...]`；`limit` 非法拋出 `ValueError`。"""
        require_pure_int(limit, "ProfilerRingBuffer.recent limit", min_val=0, max_val=INT64_MAX)
        if limit == 0:
            return ()
        with self._lock:
            return tuple(self._entries)[-limit:]

    def summarize(self) -> JsonObject:
        """輸入前提：無參數。核心轉換／鎖狀態：於鎖內快速複製項目快照後於鎖外依 `task_id` 與剖析子階段計算耗時統計，取 `max_ms` 最高之前 20 個熱點階段。回傳保證與拋錯條件：回傳結構化統計 `JsonObject`，不拋出例外。"""
        with self._lock:
            entries = tuple(self._entries)
        task_samples: dict[str, list[float]] = {}
        phase_samples: dict[str, list[float]] = {}
        for entry in entries:
            task_samples.setdefault(entry.task_id, []).append(entry.duration_ms)
            if entry.profiler_tree is not None:
                _collect_phase_timings(entry.profiler_tree, "", phase_samples)
        by_task: MutableJsonObject = {
            tid: _summarize_samples(vals) for tid, vals in sorted(task_samples.items())
        }
        phase_stats = [(path, _summarize_samples(vals)) for path, vals in phase_samples.items()]
        phase_stats.sort(key=lambda item: (-float(item[1]["max_ms"]), item[0]))
        top_phases: MutableJsonObject = {path: stat for path, stat in phase_stats[:20]}
        return {
            "total_traces": len(entries),
            "maxlen": self._maxlen,
            "by_task": by_task,
            "top_phases": top_phases,
        }


# 防 Symlink 逃逸之日誌目錄包含性驗證、保留期清理與 3+1 FlightLogRouter
def _is_env_truthy(env: Optional[Mapping[str, str]], key: str) -> bool:
    """輸入前提：`env` 為選填環境變數映射，`key` 為變數名。核心轉換：讀取純 `str` 值去除空白轉小寫後檢查是否命中 `'1'`/`'true'`/`'yes'`/`'on'`。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    if env is None:
        return False
    raw = env.get(key)
    return type(raw) is str and raw.strip().lower() in _TRUTHY_ENV_STRINGS


def _utc_today_str() -> str:
    """輸入前提：無參數。核心轉換：取得當前 UTC 日期並格式化為 `'YYYY-MM-DD'`。回傳保證與拋錯條件：回傳 10 字元日期 `str`，不拋出例外。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _validate_date_str(date_str: str) -> str:
    """輸入前提：`date_str` 為待驗日期字串。核心轉換／檢查：驗證非空純 `str`、匹配 `YYYY-MM-DD` 正則並經 `date.fromisoformat` 確認為真實曆法日期。回傳保證與拋錯條件：回傳乾淨日期 `str`；格式或曆法非法拋出 `ValueError`。"""
    cleaned = require_pure_str(date_str, "date_str", non_empty=True).strip()
    if _DATE_STR_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Expected YYYY-MM-DD date string, got {date_str!r}")
    date.fromisoformat(cleaned)
    return cleaned


def _extract_date_from_ts(ts_utc: str) -> str:
    """輸入前提：`ts_utc` 為紀錄時間戳字串。核心轉換：嘗試擷取前 10 碼驗證為合法 `YYYY-MM-DD`，若格式不符則安全回退至當前 `_utc_today_str()`。回傳保證與拋錯條件：保證回傳合法 `'YYYY-MM-DD'` 字串，不拋出例外。"""
    if len(ts_utc) >= 10:
        cand = ts_utc[:10]
        if _DATE_STR_RE.fullmatch(cand) is not None:
            try:
                date.fromisoformat(cand)
                return cand
            except ValueError:
                pass
    return _utc_today_str()


def _is_path_link_or_reparse(target: Path) -> bool:
    """輸入前提：`target` 為待檢 `Path`。核心轉換與 I/O：執行 `os.lstat` 檢查是否為符號連結、危險 Windows 重解析點或因權限無法探測（`FileNotFoundError` 視為安全未建立回傳 `False`）。回傳保證與拋錯條件：可疑或為連結回傳 `True`，安全回傳 `False`；不拋出例外。"""
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return _obs_is_reparse_stat(st)


def _resolve_contained_log_subpath(logs_root: HostPath, subdir: str, filename: str) -> HostPath:
    """輸入前提：`logs_root` 為日誌根 `HostPath`，`subdir` 與 `filename` 為受控子目錄與檔名。核心轉換與 I/O：逐層檢查根目錄、子目錄與目標檔均非符號連結／重解析點，建構 `HostPath` 並確認其上兩層父目錄仍嚴格等於 `logs_root`。回傳保證與拋錯條件：回傳安全 `HostPath`；偵測到連結或逃逸時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    root_p = logs_root.path
    if _is_path_link_or_reparse(root_p):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter refuses symlinked logs_root: {root_p}")
    sub_p = root_p / subdir
    if _is_path_link_or_reparse(sub_p):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter refuses symlinked log subdirectory: {sub_p}")
    leaf_p = sub_p / filename
    if _is_path_link_or_reparse(leaf_p):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter refuses symlinked log file: {leaf_p}")
    resolved = HostPath(leaf_p)
    if resolved.path.parent.parent != root_p:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter path escaped logs_root: {leaf_p}")
    return resolved


def _is_verified_child_log_dir(logs_root: HostPath, child_dir: Path) -> bool:
    """輸入前提：`logs_root` 為日誌根 `HostPath`，`child_dir` 為待清理子目錄。核心轉換與 I/O：確認雙方皆非連結、子目錄真實存在且解析後父目錄嚴格為 `logs_root`。回傳保證與拋錯條件：驗證通過回傳 `True`，否則回傳 `False`；不拋出例外。"""
    if _is_path_link_or_reparse(logs_root.path) or _is_path_link_or_reparse(child_dir):
        return False
    if not child_dir.is_dir():
        return False
    try:
        resolved_child = HostPath(child_dir)
    except (OSError, ValueError):
        return False
    return resolved_child.path.parent == logs_root.path


def _unlink_log_and_sidecars(log_file: Path) -> None:
    """輸入前提：`log_file` 為待淘汰之日誌主檔 `Path`。核心轉換與 I/O：在確認非符號連結前提下，一併刪除主檔、旁路 `.lock` 檔與所有數字後綴歷史輪替檔 `.1`..`.N`。回傳保證與拋錯條件：回傳 `None`，忽略刪除期間之 `OSError`。"""
    parent_dir = log_file.parent
    if _is_path_link_or_reparse(parent_dir):
        return
    base_name = log_file.name
    for cand in (log_file, parent_dir / f".{base_name}.lock"):
        try:
            if os.path.lexists(cand) and not _is_path_link_or_reparse(cand):
                os.unlink(cand)
        except OSError:
            pass
    hist_prefix = f"{base_name}."
    try:
        with os.scandir(parent_dir) as it:
            for entry in it:
                if entry.is_symlink() or not entry.name.startswith(hist_prefix):
                    continue
                suffix = entry.name[len(hist_prefix) :]
                if suffix.isdigit() and not _is_path_link_or_reparse(Path(entry.path)):
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        pass
    except OSError:
        pass


def _prune_daemon_dir(logs_root: HostPath, daemon_dir: Path, *, max_files: int, active_name: str) -> None:
    """輸入前提：`logs_root` 與 `daemon_dir` 為常駐日誌目錄，`max_files` 為保留上限，`active_name` 為當前活躍檔名。核心轉換與 I/O：掃描合法 `daemon_*.jsonl` 檔案，超額時依檔名時間序由舊至新淘汰（豁免當前活躍檔）並連同旁路檔清理。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not _is_verified_child_log_dir(logs_root, daemon_dir):
        return
    matched: list[str] = []
    try:
        with os.scandir(daemon_dir) as it:
            for entry in it:
                if (
                    not entry.is_symlink()
                    and _DAEMON_LOG_NAME_RE.fullmatch(entry.name) is not None
                    and not _is_path_link_or_reparse(Path(entry.path))
                ):
                    matched.append(entry.name)
    except OSError:
        return
    if len(matched) <= max_files:
        return
    matched.sort()
    excess = len(matched) - max_files
    removed = 0
    for name in matched:
        if removed >= excess:
            break
        if name == active_name:
            continue
        _unlink_log_and_sidecars(daemon_dir / name)
        removed += 1


def _prune_dated_dir(logs_root: HostPath, target_dir: Path, *, ref_date_str: str, retention_days: int) -> None:
    """輸入前提：`logs_root` 與 `target_dir` 為按日分檔目錄，`ref_date_str` 為基準日，`retention_days` 為保留天數。核心轉換與 I/O：計算截止日期 `ref_day - retention_days`，刪除日期小於等於截止日之過期 `.jsonl` 及其旁路輪替檔。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not _is_verified_child_log_dir(logs_root, target_dir):
        return
    try:
        ref_day = date.fromisoformat(ref_date_str)
    except ValueError:
        return
    cutoff = ref_day - timedelta(days=retention_days)
    try:
        with os.scandir(target_dir) as it:
            for entry in it:
                if (
                    entry.is_symlink()
                    or not entry.name.endswith(".jsonl")
                    or _is_path_link_or_reparse(Path(entry.path))
                ):
                    continue
                stem = entry.name[:-6]
                if _DATE_STR_RE.fullmatch(stem) is None:
                    continue
                try:
                    file_day = date.fromisoformat(stem)
                except ValueError:
                    continue
                if file_day <= cutoff:
                    _unlink_log_and_sidecars(target_dir / entry.name)
    except OSError:
        return


class FlightLogRouter:
    """統一管理 `daemon`、`daily`、`perf`（加按需 `module` 路徑）之 3+1 JSONL 飛行日誌路由器。Post-init Invariants：所有寫盤入口強制先做敏感欄位與 CLI 參數脫敏，且磁碟滿載、權限異常或路徑攔截一律 fail-open 靜默返回以確保觀測故障絕不擊穿業務命令；測試沙盒環境下預設自動停用寫盤。"""

    def __init__(
        self,
        logs_root: HostPath,
        *,
        config: Optional[FlightLogConfig] = None,
        env: Optional[Mapping[str, str]] = None,
        daemon_boot_id: str = "",
    ) -> None:
        """輸入前提：`logs_root` 必須為 `HostPath`，`config` 為選填 `FlightLogConfig`，`env` 為選填環境變數映射，`daemon_boot_id` 為純 `str`。核心轉換：判定測試沙盒抑制狀態、於具備 `daemon_boot_id` 時預組裝常駐日誌檔名，並初始化鎖與輪替器快取表。回傳保證與拋錯條件：回傳 `None`；參數型別錯誤時拋出 `ValueError`。"""
        if not isinstance(logs_root, HostPath):
            raise ValueError(f"FlightLogRouter.logs_root must be HostPath, got {logs_root!r}")
        cfg = config if config is not None else FlightLogConfig()
        if not isinstance(cfg, FlightLogConfig):
            raise ValueError(f"FlightLogRouter.config must be FlightLogConfig or None, got {config!r}")
        if env is not None and not isinstance(env, Mapping):
            raise ValueError("FlightLogRouter.env must be Mapping[str, str] or None.")
        clean_boot = require_pure_str(daemon_boot_id, "FlightLogRouter.daemon_boot_id").strip()
        sandbox_active = _is_env_truthy(env, TEST_SANDBOX_ENV_KEY) or _is_env_truthy(env, _LEGACY_TEST_SANDBOX_ENV_KEY)
        force_enabled = _is_env_truthy(env, FORCE_FLIGHT_LOGS_ENV_KEY)
        suppressed = cfg.respect_sandbox and sandbox_active and (not force_enabled)
        self._logs_root = logs_root
        self._config = cfg
        self._daemon_boot_id = clean_boot
        self._enabled = cfg.enabled and (not suppressed)
        self._daemon_filename: Optional[str] = None
        if clean_boot:
            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            boot8 = _BOOT_SAFE_CHAR_RE.sub("", clean_boot)[:8] or "00000000"
            self._daemon_filename = f"daemon_{ts_tag}_{os.getpid()}_{boot8}.jsonl"
        self._lock = threading.Lock()
        self._rotators: dict[str, tuple[HostPath, LogRotator]] = {}
        self._closed = False
        self._daemon_pruned = False
        self._last_daily_prune_date = ""
        self._last_perf_prune_date = ""

    @property
    def enabled(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：回傳飛行日誌當前是否實際啟用落盤（已綜合組態與沙盒抑制判定）。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self._enabled

    @property
    def config(self) -> FlightLogConfig:
        """輸入前提：唯讀屬性。核心轉換：回傳建構時綁定之不可變 `FlightLogConfig` 組態物件。回傳保證與拋錯條件：回傳 `FlightLogConfig`，永不拋錯。"""
        return self._config

    @property
    def daemon_boot_id(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：回傳初始化時綁定之常駐進程啟動識別字串。回傳保證與拋錯條件：回傳純 `str`，永不拋錯。"""
        return self._daemon_boot_id

    def daemon_log_path(self) -> Optional[HostPath]:
        """輸入前提：無參數。核心轉換與 I/O：未綁定 `daemon_boot_id` 時回傳 `None`，否則解析並驗證 `daemon/` 下之安全受控日誌路徑。回傳保證與拋錯條件：回傳 `Optional[HostPath]`；目錄遭符號連結替換時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
        if self._daemon_filename is None:
            return None
        return _resolve_contained_log_subpath(self._logs_root, "daemon", self._daemon_filename)

    def daily_log_path(self, *, date_str: Optional[str] = None) -> HostPath:
        """輸入前提：`date_str` 為選填 `'YYYY-MM-DD'` 純 `str`（預設今日 UTC）。核心轉換與 I/O：驗證日期並解析 `daily/<date>.jsonl` 安全路徑。回傳保證與拋錯條件：回傳 `HostPath`；日期非法拋出 `ValueError`，連結逃逸拋出 `YscbError`。"""
        eff_date = _validate_date_str(date_str) if date_str is not None else _utc_today_str()
        return _resolve_contained_log_subpath(self._logs_root, "daily", f"{eff_date}.jsonl")

    def perf_log_path(self, *, date_str: Optional[str] = None) -> HostPath:
        """輸入前提：`date_str` 為選填 `'YYYY-MM-DD'` 純 `str`（預設今日 UTC）。核心轉換與 I/O：驗證日期並解析 `perf/<date>.jsonl` 安全路徑。回傳保證與拋錯條件：回傳 `HostPath`；日期非法拋出 `ValueError`，連結逃逸拋出 `YscbError`。"""
        eff_date = _validate_date_str(date_str) if date_str is not None else _utc_today_str()
        return _resolve_contained_log_subpath(self._logs_root, "perf", f"{eff_date}.jsonl")

    def module_log_path(self, module_id: str) -> HostPath:
        """輸入前提：`module_id` 為合法模組名稱字串。核心轉換與 I/O：經 `ModuleId` 驗證無路徑穿越後解析 `modules/<mod>.jsonl` 安全路徑。回傳保證與拋錯條件：回傳 `HostPath`；模組名非法拋出 `ValueError`，連結逃逸拋出 `YscbError`。"""
        clean_mod = ModuleId(module_id).value
        return _resolve_contained_log_subpath(self._logs_root, "modules", f"{clean_mod}.jsonl")

    def _get_rotator_locked(self, stream_key: str, target_path: HostPath) -> LogRotator:
        """輸入前提：呼叫端已持有 `self._lock`。核心轉換：查詢指定串流之快取 `LogRotator`；若跨日導致目標路徑變更則先關閉舊輪替器再建立新實例快取。回傳保證與拋錯條件：回傳對應目標路徑之 `LogRotator`。"""
        existing = self._rotators.get(stream_key)
        if existing is not None:
            old_path, old_rot = existing
            if old_path == target_path:
                return old_rot
            old_rot.close()
        new_rot = LogRotator(
            target_path,
            max_bytes=self._config.max_bytes_per_file,
            max_history_files=self._config.max_history_files,
        )
        self._rotators[stream_key] = (target_path, new_rot)
        return new_rot

    def record_daemon(self, entry: DaemonLogRecord) -> None:
        """輸入前提：`entry` 必須為 `DaemonLogRecord` 實例。核心轉換與 I/O：若啟用且具常駐檔名，先對 `entry.detail` 執行機密脫敏，於鎖內寫入 `daemon` JSONL 並在首次寫入時順帶淘汰超額舊常駐日誌；任何磁碟或路徑異常皆 fail-open 吞沒。回傳保證與拋錯條件：回傳 `None`；僅當 `entry` 型別錯誤時拋出 `ValueError`。"""
        if not isinstance(entry, DaemonLogRecord):
            raise ValueError(f"FlightLogRouter.record_daemon requires DaemonLogRecord, got {entry!r}")
        if not self._enabled or self._daemon_filename is None:
            return
        redacted_detail = redact_sensitive_value(entry.detail)
        payload: MutableJsonObject = {
            "ts_utc": entry.ts_utc,
            "epoch_ms": entry.epoch_ms,
            "daemon_boot_id": entry.daemon_boot_id,
            "pid": entry.pid,
            "event": entry.event,
            "level": entry.level.value,
            "trace_id": entry.trace_id,
            "task_id": entry.task_id,
            "detail": redacted_detail if isinstance(redacted_detail, Mapping) else {},
        }
        try:
            daemon_target = _resolve_contained_log_subpath(self._logs_root, "daemon", self._daemon_filename)
            with self._lock:
                if self._closed:
                    return
                rot = self._get_rotator_locked("daemon", daemon_target)
                rot.append_jsonl(payload)
                if not self._daemon_pruned:
                    self._daemon_pruned = True
                    _prune_daemon_dir(
                        self._logs_root,
                        daemon_target.path.parent,
                        max_files=self._config.max_daemon_files,
                        active_name=daemon_target.path.name,
                    )
        except (OSError, YscbError, ValueError):
            return

    def record_daily(self, entry: DailyEventRecord) -> None:
        """輸入前提：`entry` 必須為 `DailyEventRecord` 實例。核心轉換與 I/O：對 `fields` 與 `message` 執行機密脫敏後寫入當日 `daily` JSONL，每跨新日期自動執行一次過期日誌清理；I/O 異常 fail-open 吞沒。回傳保證與拋錯條件：回傳 `None`；僅當 `entry` 型別錯誤時拋出 `ValueError`。"""
        if not isinstance(entry, DailyEventRecord):
            raise ValueError(f"FlightLogRouter.record_daily requires DailyEventRecord, got {entry!r}")
        if not self._enabled:
            return
        eff_date = _extract_date_from_ts(entry.ts_utc)
        redacted_fields = redact_sensitive_value(entry.fields)
        redacted_msg = redact_sensitive_value(entry.message)
        payload: MutableJsonObject = {
            "ts_utc": entry.ts_utc,
            "epoch_ms": entry.epoch_ms,
            "kind": entry.kind,
            "trace_id": entry.trace_id,
            "daemon_boot_id": entry.daemon_boot_id,
            "pid": entry.pid,
            "exec_mode": entry.exec_mode,
            "module": entry.module,
            "task_id": entry.task_id,
            "level": entry.level.value,
            "ok": entry.ok,
            "duration_ms": entry.duration_ms,
            "exit_code": entry.exit_code,
            "message": redacted_msg if isinstance(redacted_msg, str) else entry.message,
            "fields": redacted_fields if isinstance(redacted_fields, Mapping) else {},
        }
        try:
            target = self.daily_log_path(date_str=eff_date)
            with self._lock:
                if self._closed:
                    return
                rot = self._get_rotator_locked("daily", target)
                rot.append_jsonl(payload)
                if self._last_daily_prune_date != eff_date:
                    self._last_daily_prune_date = eff_date
                    _prune_dated_dir(
                        self._logs_root,
                        target.path.parent,
                        ref_date_str=eff_date,
                        retention_days=self._config.retention_days,
                    )
        except (OSError, YscbError, ValueError):
            return

    def record_perf(self, entry: ExecutionTraceRecord) -> None:
        """輸入前提：`entry` 必須為 `ExecutionTraceRecord` 實例。核心轉換與 I/O：對 CLI `args`、`error_detail` 與 `runtime_snapshot` 全面脫敏並編碼 `profiler_tree`，寫入當日 `perf` JSONL 並按日觸發過期清理；I/O 異常 fail-open 吞沒。回傳保證與拋錯條件：回傳 `None`；僅當 `entry` 型別錯誤時拋出 `ValueError`。"""
        if not isinstance(entry, ExecutionTraceRecord):
            raise ValueError(f"FlightLogRouter.record_perf requires ExecutionTraceRecord, got {entry!r}")
        if not self._enabled:
            return
        eff_date = _extract_date_from_ts(entry.ts_utc)
        redacted_args = list(redact_cli_args(entry.args))
        redacted_err = redact_sensitive_value(entry.error_detail) if entry.error_detail is not None else None
        redacted_snap = (
            redact_sensitive_value(entry.runtime_snapshot) if entry.runtime_snapshot is not None else None
        )
        payload: MutableJsonObject = {
            "ts_utc": entry.ts_utc,
            "epoch_ms": entry.epoch_ms,
            "trace_id": entry.trace_id,
            "daemon_boot_id": entry.daemon_boot_id,
            "pid": entry.pid,
            "task_id": entry.task_id,
            "args": redacted_args,
            "caller_mode": entry.caller_mode,
            "caller_cwd": entry.caller_cwd,
            "executed_hot": entry.executed_hot,
            "exit_code": entry.exit_code,
            "ok": entry.ok,
            "duration_ms": entry.duration_ms,
            "rss_kb": entry.rss_kb,
            "rss_delta_kb": entry.rss_delta_kb,
            "mem_tracked": entry.mem_tracked,
            "dispatched_tasks": list(entry.dispatched_tasks),
            "profiler_tree": (
                _encode_profiler_snapshot(entry.profiler_tree) if entry.profiler_tree is not None else None
            ),
            "error_code": entry.error_code,
            "error_detail": redacted_err if isinstance(redacted_err, Mapping) else None,
            "runtime_snapshot": redacted_snap if isinstance(redacted_snap, Mapping) else None,
        }
        try:
            target = self.perf_log_path(date_str=eff_date)
            with self._lock:
                if self._closed:
                    return
                rot = self._get_rotator_locked("perf", target)
                rot.append_jsonl(payload)
                if self._last_perf_prune_date != eff_date:
                    self._last_perf_prune_date = eff_date
                    _prune_dated_dir(
                        self._logs_root,
                        target.path.parent,
                        ref_date_str=eff_date,
                        retention_days=self._config.retention_days,
                    )
        except (OSError, YscbError, ValueError):
            return

    def read_recent_perf(
        self,
        *,
        limit: int = 100,
        date_str: Optional[str] = None,
    ) -> tuple[ExecutionTraceRecord, ...]:
        """輸入前提：`limit` 為非負 int64 純 `int`（預設 `100`），`date_str` 為選填查詢日期。核心轉換與 I/O：透過臨時 `LogRotator` 讀取指定日期之 `perf` JSONL（含歷史輪替檔），由新至舊反解碼湊滿 `limit` 筆合法 `ExecutionTraceRecord` 後還原時間正序；遇損毀行或讀取失敗自動略過或回傳空元組。回傳保證與拋錯條件：回傳 `tuple[ExecutionTraceRecord, ...]`；`limit` 或 `date_str` 參數非法時拋出 `ValueError`。"""
        require_pure_int(limit, "FlightLogRouter.read_recent_perf limit", min_val=0, max_val=INT64_MAX)
        if limit == 0:
            return ()
        target = self.perf_log_path(date_str=date_str)
        try:
            with self._lock:
                cached = self._rotators.get("perf")
                if cached is not None and cached[0] == target and not self._closed:
                    raw_docs = cached[1].read_jsonl()
                elif not os.path.lexists(target.path) and not os.path.lexists(target.path.parent / f"{target.path.name}.1"):
                    return ()
                else:
                    reader = LogRotator(
                        target,
                        max_bytes=self._config.max_bytes_per_file,
                        max_history_files=self._config.max_history_files,
                    )
                    try:
                        raw_docs = reader.read_jsonl()
                    finally:
                        reader.close()
        except (OSError, YscbError):
            return ()
        parsed_rev: list[ExecutionTraceRecord] = []
        for doc in reversed(raw_docs):
            rec = _parse_execution_trace_dict(doc)
            if rec is not None:
                parsed_rev.append(rec)
                if len(parsed_rev) >= limit:
                    break
        parsed_rev.reverse()
        return tuple(parsed_rev)

    def close(self) -> None:
        """輸入前提：無參數，冪等可重複呼叫。核心轉換／鎖狀態：於 `self._lock` 下標記 `_closed = True`，逐一關閉並清空所有快取之 `LogRotator`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._lock:
            self._closed = True
            for _path, rot in self._rotators.values():
                rot.close()
            self._rotators.clear()
