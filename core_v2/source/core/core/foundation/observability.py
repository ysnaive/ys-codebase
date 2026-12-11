"""協作式取消、單調期限守衛、執行緒局部標準輸出攔截、跨進程原子日誌輪替與多語系查表基礎設施。

職責邊界：
- 負責：提供協作式取消權杖 `CancellationToken`、進度事件 `ProgressEvent`、單調截止守衛 `DeadlineGuard`、秒數／毫秒夾限工具、執行緒局部標準輸出攔截 `guard_standard_streams`、結構化日誌載體與跨進程原子輪替器 `LogRotator`，以及純記憶體多語系查表引擎 `LocaleCatalog`。
- 不負責：階層式效能剖析與飛行日誌脫敏路由（歸屬 `profiler.py`）、子進程樹監管與訊號攔截（歸屬 `proc.py`），亦不執行磁碟語系檔 I/O。

信任等級：
- 外部與跨模組入口強制執行純型別校驗、`MAX_SAFE_WAIT_SEC` 截斷、回呼例外隔離、符號連結／重解析點攔截（`O_NOFOLLOW` + `fstat`）與 UTF-8 清洗；內部 `_*_locked` 與私有輔助函式假設呼叫端已持有對應鎖並完成正規化。

並發與鎖順序不變量：
- `CancellationToken` 於 `_lock` 內完成狀態設位與回呼抽離，強制於鎖外執行回呼防 ABBA 死鎖；`LogRotator` 嚴守「先取進程內 `self._lock` (`RLock`)、再取旁路 `.lock` 跨進程 OS 鎖」單向鎖序，且開啟之 fd 一律設為不可繼承；`LocaleCatalog` 建構後全面凍結無鎖唯讀。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
import errno
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
from types import MappingProxyType
from typing import (
    BinaryIO,
    Callable,
    ClassVar,
    Final,
    Iterable,
    Iterator,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    TextIO,
)

from core.foundation.errors import ErrorCode, TaskCancelledException, YscbError, sanitize_utf8_text
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    MAX_SAFE_WAIT_SEC,
    HostPath,
    JsonObject,
    ModuleId,
    MutableJsonObject,
    clamp_wait_sec,
    clone_strict_json_object,
    is_allowed_posix_root_symlink,
    is_disallowed_reparse_tag,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
    strict_parse_json_object,
    _validate_min_sec,
)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _OBS_K32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _ObsOverlapped(ctypes.Structure):
        _fields_ = (
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        )

    _OBS_LOCKFILE_EXCLUSIVE_LOCK: Final[int] = 0x00000002
    _OBS_WIN_LOCK_EX = _OBS_K32.LockFileEx
    _OBS_WIN_LOCK_EX.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_ObsOverlapped),
    )
    _OBS_WIN_LOCK_EX.restype = wintypes.BOOL
    _OBS_WIN_UNLOCK_EX = _OBS_K32.UnlockFileEx
    _OBS_WIN_UNLOCK_EX.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_ObsOverlapped),
    )
    _OBS_WIN_UNLOCK_EX.restype = wintypes.BOOL
else:
    import fcntl

MAX_LOCALE_INTERPOLATION_DEPTH: Final[int] = 5
_LOCALE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\{\{|\}\}|\{([a-zA-Z0-9_.:-]+)\}")
_ROT_TMP_INFIX: Final[str] = ".rot_tmp_"


# 進度事件載體與鎖外派發回呼之協作式取消權杖 CancellationToken
@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """不可變結構化進度事件載體（`@dataclass(frozen=True, slots=True)`）。Post-init Invariants：`phase` 與 `message` 為純 `str`，`completed` 與 `total` 為有號 64 位元區間內之純 `int`（排除 `bool`）。"""

    phase: str
    completed: int
    total: int
    message: str = ""

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動呼叫。核心轉換／檢查：以 `require_pure_str` 與 `require_pure_int` 驗證欄位純型別與 int64 範圍。回傳保證與拋錯條件：通過回傳 `None`；型別或範圍不符時拋出 `ValueError`。"""
        require_pure_str(self.phase, "ProgressEvent.phase")
        require_pure_str(self.message, "ProgressEvent.message")
        require_pure_int(self.completed, "ProgressEvent.completed", min_val=INT64_MIN, max_val=INT64_MAX)
        require_pure_int(self.total, "ProgressEvent.total", min_val=INT64_MIN, max_val=INT64_MAX)


class CancellationToken:
    """執行緒安全之單向協作式取消權杖，支援搶佔標記、取消原因、回呼註冊與多父權杖合併。Post-init Invariants：狀態由未取消單向轉移至已取消且不可逆；一旦取消後 `_preempted` 與 `_reason` 固定不變且 `_callbacks` 永久維持清空。"""

    def __init__(self) -> None:
        """輸入前提：無參數。核心轉換：初始化實例私有 `Lock`、`Event` 與空回呼表為未取消態。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._preempted = False
        self._reason = ""
        self._callbacks: dict[int, Callable[[bool, str], None]] = {}
        self._next_id = 0

    @property
    def is_cancelled(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：無鎖查詢 `self._event.is_set()`。回傳保證與拋錯條件：已取消回傳 `True`，否則回傳 `False`；不拋出例外。"""
        return self._event.is_set()

    @property
    def is_preempted(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：於 `self._lock` 下讀取 `self._preempted` 確保記憶體可見性。回傳保證與拋錯條件：回傳純 `bool`（未取消時必為 `False`），不拋出例外。"""
        with self._lock:
            return self._preempted

    @property
    def reason(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：於 `self._lock` 下讀取 `self._reason`。回傳保證與拋錯條件：回傳首次取消寫入之原因純 `str`（未取消時為 `""`），不拋出例外。"""
        with self._lock:
            return self._reason

    def cancel_deferred(
        self,
        *,
        preempted: bool = False,
        reason: str = "cancelled",
    ) -> tuple[Callable[[], None], ...]:
        """輸入前提：`preempted` 為純 `bool`，`reason` 為純 `str`。核心轉換／鎖狀態：鎖外驗型別後取 `self._lock`，首次取消時原子設位 `_event`、記錄狀態並抽離清空 `_callbacks`，不在鎖內執行回呼。回傳保證與拋錯條件：首次取消回傳待執行零參數閉包元組，重複取消回傳 `()`；參數型別非法時拋出 `ValueError`。"""
        require_pure_bool(preempted, "CancellationToken.preempted")
        require_pure_str(reason, "CancellationToken.reason")
        with self._lock:
            if self._event.is_set():
                return ()
            self._preempted = preempted
            self._reason = reason
            self._event.set()
            # Why: 必須在鎖內抽離並清空回呼表、於鎖外執行回呼，避免回呼反查外部業務鎖造成 ABBA 死鎖
            callbacks = tuple(self._callbacks.values())
            self._callbacks.clear()
        return tuple((lambda fn=cb: fn(preempted, reason)) for cb in callbacks)

    @staticmethod
    def run_callbacks(thunks: Sequence[Callable[[], None]]) -> None:
        """輸入前提：`thunks` 為零參數回呼序列，應於鎖外呼叫。核心轉換：逐一執行回呼並隔離吞沒 `(Exception, SystemExit, GeneratorExit)`，其餘致命 `BaseException` 暫存至全數跑完後重拋。回傳保證與拋錯條件：正常或僅受隔離例外時回傳 `None`；遇致命 `BaseException` 時於末尾重拋首個例外。"""
        deferred_base: Optional[BaseException] = None
        for thunk in thunks:
            try:
                thunk()
            except (Exception, SystemExit, GeneratorExit):
                pass
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base

    def cancel(self, *, preempted: bool = False, reason: str = "cancelled") -> None:
        """輸入前提：`preempted` 為純 `bool`，`reason` 為純 `str`，呼叫端未持有與回呼衝突之外部鎖。核心轉換：呼叫 `cancel_deferred` 後立即於鎖外執行 `run_callbacks`。回傳保證與拋錯條件：回傳 `None`；參數型別錯誤時拋出 `ValueError`。"""
        CancellationToken.run_callbacks(self.cancel_deferred(preempted=preempted, reason=reason))

    def register_callback(self, fn: Callable[[bool, str], None]) -> Callable[[], None]:
        """輸入前提：`fn` 為接受 `(preempted, reason)` 之可呼叫物件。核心轉換／鎖狀態：取 `self._lock`，未取消則存入 `_callbacks`；已取消則複製狀態並釋放鎖後立即執行 `fn`（隔離一般例外）。回傳保證與拋錯條件：回傳冪等之零參數解除註冊閉包。"""
        call_now = False
        preempted = False
        reason = ""
        cb_id = -1
        with self._lock:
            if self._event.is_set():
                call_now = True
                preempted = self._preempted
                reason = self._reason
            else:
                cb_id = self._next_id
                self._next_id += 1
                self._callbacks[cb_id] = fn
        if call_now:
            try:
                fn(preempted, reason)
            except (Exception, SystemExit, GeneratorExit):
                pass
            return lambda: None

        def _unregister() -> None:
            with self._lock:
                self._callbacks.pop(cb_id, None)

        return _unregister

    def wait(self, timeout_sec: Optional[float] = None) -> bool:
        """輸入前提：`timeout_sec` 為 `None` 或非負有限實數。核心轉換：經 `clamp_wait_sec` 截斷至 `MAX_SAFE_WAIT_SEC` 後呼叫 `self._event.wait`。回傳保證與拋錯條件：已取消回傳 `True`，逾時回傳 `False`；非法秒數拋出 `ValueError`。"""
        return self._event.wait(clamp_wait_sec(timeout_sec))

    @staticmethod
    def combine(*tokens: Optional[CancellationToken]) -> tuple[CancellationToken, Callable[[], None]]:
        """輸入前提：`*tokens` 為零或多個 `Optional[CancellationToken]`。核心轉換：建立衍生權杖並向所有非空父權杖註冊轉發回呼（首個取消者決定原因與搶佔旗標）。回傳保證與拋錯條件：回傳 `(merged, detach_all)` 二元組，不拋出例外。"""
        merged = CancellationToken()
        active = [t for t in tokens if t is not None]
        if not active:
            return (merged, lambda: None)
        unregs = [
            tok.register_callback(lambda p, r, m=merged: m.cancel(preempted=p, reason=r))
            for tok in active
        ]

        def _detach_all() -> None:
            for u in unregs:
                u()

        return (merged, _detach_all)

    def raise_if_cancelled(self) -> None:
        """輸入前提：無參數協作檢查點。核心轉換：無鎖快篩 `_event.is_set()`，已取消時取鎖讀取狀態並拋錯。回傳保證與拋錯條件：未取消回傳 `None`；已取消拋出對應 `ErrorCode.TASK_PREEMPTED` 或 `TASK_CANCELLED` 之 `TaskCancelledException`。"""
        if self._event.is_set():
            with self._lock:
                preempted = self._preempted
                reason = self._reason
            raise TaskCancelledException(reason or "Task cancelled", preempted=preempted)


# 跨平台安全等待秒數夾限與基於單調時鐘之截止時間守衛 DeadlineGuard
MAX_TIMEOUT_MS: Final[int] = int(MAX_SAFE_WAIT_SEC * 1000.0)


def clamp_positive_sec(
    val: object,
    *,
    min_sec: float = 0.0,
    max_sec: float = MAX_SAFE_WAIT_SEC,
    default_sec: Optional[float] = None,
    allow_inf: bool = True,
    label: str = "seconds",
) -> float:
    """輸入前提：`val` 為待校驗正秒數，`min_sec >= 0.0`、`max_sec > 0.0` 且 `max_sec >= min_sec`，`default_sec` 為選填預設正數，`allow_inf` 控制是否接受 `+inf` 夾限。核心轉換：計算截斷後有效區間；具預設值時對非法或非正輸入回退預設值並夾限，無預設值時強制要求 `val > 0.0`（且 `allow_inf=False` 時須有限）。回傳保證與拋錯條件：回傳有效區間內正 `float`；邊界參數非法或嚴格模式下 `val` 非法時拋出 `ValueError`。"""
    f_min = safe_real_to_float(min_sec, label="min_sec")
    f_max = safe_real_to_float(max_sec, label="max_sec")
    require_pure_bool(allow_inf, "clamp_positive_sec.allow_inf")
    if not math.isfinite(f_min) or f_min < 0.0:
        raise ValueError(f"min_sec must be finite and >= 0, got {min_sec!r}")
    if not math.isfinite(f_max) or f_max <= 0.0 or f_max < f_min:
        raise ValueError(f"max_sec must be finite, > 0, and >= min_sec ({f_min}), got {max_sec!r}")
    eff_min = min(MAX_SAFE_WAIT_SEC, f_min)
    eff_max = min(MAX_SAFE_WAIT_SEC, f_max)
    f_default: Optional[float] = None
    if default_sec is not None:
        raw_def = safe_real_to_float(default_sec, label="default_sec")
        if not math.isfinite(raw_def) or raw_def <= 0.0:
            raise ValueError(f"default_sec must be finite and > 0, got {default_sec!r}")
        f_default = min(eff_max, max(eff_min, raw_def))
    if f_default is not None:
        try:
            f_val = safe_real_to_float(val, label=label)
        except ValueError:
            return f_default
        if math.isnan(f_val) or f_val <= 0.0 or (not allow_inf and not math.isfinite(f_val)):
            return f_default
        return min(eff_max, max(eff_min, f_val))
    f_strict = safe_real_to_float(val, label=label)
    if math.isnan(f_strict) or f_strict <= 0.0 or (not allow_inf and not math.isfinite(f_strict)):
        raise ValueError(f"{label} must be finite and > 0 (not bool or NaN), got {val!r}")
    return min(eff_max, max(eff_min, f_strict))


def ms_to_safe_sec(ms: int, *, min_sec: float = 0.0) -> float:
    """輸入前提：`ms` 為純 `int`（排除 `bool`），`min_sec` 為非負有限下限。核心轉換：將 `ms` 夾限至 `[0, MAX_TIMEOUT_MS]` 轉秒後夾限於 `[safe_min, MAX_SAFE_WAIT_SEC]`。回傳保證與拋錯條件：回傳安全非負 `float`；型別非法時拋出 `ValueError`。"""
    safe_min = _validate_min_sec(min_sec)
    if type(ms) is not int:
        raise ValueError(f"Duration in ms must be an int (not bool), got {ms!r}")
    clamped_ms = min(max(0, ms), MAX_TIMEOUT_MS)
    return min(MAX_SAFE_WAIT_SEC, max(safe_min, clamped_ms / 1000.0))


@dataclass(frozen=True, slots=True)
class DeadlineGuard:
    """不可變單調時鐘截止期限與取消權杖守衛（`@dataclass(frozen=True, slots=True)`）。Post-init Invariants：`deadline` 為 `None` 或基於 `time.monotonic()` 且不超過建構當下 `+ MAX_SAFE_WAIT_SEC` 之有限 `float`。"""

    cancel_token: Optional[CancellationToken] = None
    deadline: Optional[float] = None

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換：驗證非空 `deadline` 非 `bool` 且非 `NaN`，截斷至 `time.monotonic() + MAX_SAFE_WAIT_SEC` 寫回。回傳保證與拋錯條件：回傳 `None`；非法型別或 `NaN` 拋出 `ValueError`。"""
        if self.deadline is not None:
            f_dl = safe_real_to_float(self.deadline, label="deadline")
            if math.isnan(f_dl):
                raise ValueError(f"Deadline must not be bool or NaN: {self.deadline!r}")
            max_dl = time.monotonic() + MAX_SAFE_WAIT_SEC
            object.__setattr__(self, "deadline", min(f_dl, max_dl))

    @staticmethod
    def from_timeout_ms(
        timeout_ms: Optional[int],
        cancel_token: Optional[CancellationToken] = None,
    ) -> DeadlineGuard:
        """輸入前提：`timeout_ms` 為 `None` 或非負純 `int`，`cancel_token` 為選填權杖。核心轉換：以 `time.monotonic() + ms_to_safe_sec(timeout_ms)` 建立絕對截止守衛。回傳保證與拋錯條件：回傳 `DeadlineGuard`；`timeout_ms` 非法或 `< 0` 拋出 `ValueError`。"""
        if timeout_ms is None:
            return DeadlineGuard(cancel_token=cancel_token, deadline=None)
        if type(timeout_ms) is not int or timeout_ms < 0:
            raise ValueError(f"timeout_ms must be a non-negative int, got {timeout_ms!r}")
        return DeadlineGuard(
            cancel_token=cancel_token,
            deadline=time.monotonic() + ms_to_safe_sec(timeout_ms),
        )

    def remaining_ms(
        self,
        default_ms: Optional[int] = None,
        *,
        expired_message: str = "Operation timed out.",
    ) -> Optional[int]:
        """輸入前提：`default_ms` 為 `None` 或非負純 `int`，`expired_message` 為逾時訊息。核心轉換：比較當前 `time.monotonic()` 計算剩餘毫秒（次毫秒正值保底 `1ms`），並與 `default_ms` 及 `MAX_TIMEOUT_MS` 取最小。回傳保證與拋錯條件：無期限時回傳 `None`，未逾時回傳正 `int`；`default_ms` 非法拋出 `ValueError`，已逾時或 `default_ms == 0` 拋出 `YscbError(ErrorCode.TASK_TIMEOUT, ...)`。"""
        if default_ms is not None:
            if type(default_ms) is not int or default_ms < 0:
                raise ValueError(f"default_ms must be a non-negative int, got {default_ms!r}")
            if default_ms == 0:
                raise YscbError(ErrorCode.TASK_TIMEOUT, expired_message)
        safe_default = min(default_ms, MAX_TIMEOUT_MS) if default_ms is not None else None
        if self.deadline is None:
            return safe_default
        rem_sec = self.deadline - time.monotonic()
        if rem_sec <= 0:
            raise YscbError(ErrorCode.TASK_TIMEOUT, expired_message)
        computed = min(MAX_TIMEOUT_MS, max(1, int(rem_sec * 1000)))
        return min(safe_default, computed) if safe_default is not None else computed


# 執行緒局部標準輸出攔截代理（隔離任務雜散 print 輸出，計數歸零自動卸載）
class _CaptureBufferStackLocal(threading.local):
    """繼承自 `threading.local` 之執行緒局部標準輸出捕捉緩衝堆疊容器。Post-init Invariants：每執行緒獨立持有 `stack: list[Optional[io.StringIO]]`，互不干擾。"""

    def __init__(self) -> None:
        """輸入前提：由 `threading.local` 於各執行緒首次存取時觸發。核心轉換：初始化空串列 `self.stack = []`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self.stack: list[Optional[io.StringIO]] = []


def _unwrap_proxy_chain(stream: Optional[TextIO]) -> Optional[TextIO]:
    """輸入前提：`stream` 為任意 `Optional[TextIO]`。核心轉換：迴圈追蹤 `fallback_stream` 剝除所有 `_ThreadLocalStdoutProxy` 外殼。回傳保證與拋錯條件：回傳最底層原始串流，不拋出例外。"""
    cur = stream
    while isinstance(cur, _ThreadLocalStdoutProxy):
        cur = cur.fallback_stream
    return cur


@dataclass(slots=True)
class _StdoutProxyState:
    """全進程唯一之標準輸出代理協調狀態容器。Post-init Invariants：`install_lock` 為 `RLock`，所有對 `total_active_guards` 及全域 `sys.stdout` 掛載／卸載之修改皆受 `install_lock` 序列化保護。"""
    _INSTANCE: ClassVar[Optional[_StdoutProxyState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    install_lock: threading.RLock
    capture_local: _CaptureBufferStackLocal
    total_active_guards: int = 0

    @classmethod
    def instance(cls) -> _StdoutProxyState:
        """輸入前提：無參數類別方法。核心轉換：以無鎖快篩搭配 `_INIT_LOCK` 雙重檢查鎖初始化全進程唯一 `_StdoutProxyState`。回傳保證與拋錯條件：回傳單例實例，不拋出例外。"""
        inst = cls._INSTANCE
        if inst is not None:
            return inst
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = cls(threading.RLock(), _CaptureBufferStackLocal(), 0)
            return cls._INSTANCE


class _ThreadLocalStdoutProxy(io.TextIOBase):
    """相容 `io.TextIOBase` 之執行緒局部標準輸出代理串流，僅攔截已進入 `guard_standard_streams` 之任務執行緒寫入，其餘執行緒直通底層原始串流。Post-init Invariants：`_fallback` 恆指向非代理之最底層原始串流（或 `None`）。"""

    def __init__(self, fallback: Optional[TextIO]) -> None:
        """輸入前提：`fallback` 為剝除代理外殼後之原始 `Optional[TextIO]`。核心轉換：保存底層串流與預設 `'utf-8'` 回退編碼名稱。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self._fallback: Optional[TextIO] = fallback
        self._fallback_encoding = (
            fallback.encoding if (fallback is not None and isinstance(fallback.encoding, str)) else "utf-8"
        )

    @property
    def fallback_stream(self) -> Optional[TextIO]:
        """輸入前提：唯讀屬性。核心轉換：回傳封裝之底層原始 `Optional[TextIO]`。回傳保證與拋錯條件：永不拋錯。"""
        return self._fallback

    def _fallback_detached(self) -> Optional[TextIO]:
        """輸入前提：內部輔助呼叫。核心轉換／鎖狀態：當全域活躍守衛數歸零且 `sys.stdout` 仍掛載代理時，於 `install_lock` 下自動將 `sys.stdout` 還原為原始串流，並回傳 `self._fallback`。回傳保證與拋錯條件：回傳 `Optional[TextIO]`，不拋出例外。"""
        st = _StdoutProxyState.instance()
        if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
            with st.install_lock:
                if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
                    sys.stdout = _unwrap_proxy_chain(sys.stdout)
        return self._fallback

    def _target(self) -> Optional[TextIO | io.StringIO]:
        """輸入前提：內部路由查詢。核心轉換：檢查當前執行緒局部捕捉堆疊頂端是否有 `StringIO` 緩衝；若有則路由至該緩衝，否則回退至底層原始串流。回傳保證與拋錯條件：回傳目標文字串流或 `None`，不拋出例外。"""
        fb = self._fallback_detached()
        st = _StdoutProxyState.instance()
        if st.total_active_guards == 0:
            return fb
        cap = st.capture_local.stack[-1] if st.capture_local.stack else None
        return cap if cap is not None else fb

    def readable(self) -> bool:
        """輸入前提：無參數。核心轉換：標準輸出代理固定不可讀取。回傳保證與拋錯條件：固定回傳 `False`。"""
        return False

    def seekable(self) -> bool:
        """輸入前提：無參數。核心轉換：標準輸出代理固定不可隨機尋址。回傳保證與拋錯條件：固定回傳 `False`。"""
        return False

    def writable(self) -> bool:
        """輸入前提：無參數。核心轉換：宣告串流支援寫入。回傳保證與拋錯條件：固定回傳 `True`。"""
        return True

    @property
    def closed(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：查詢當前路由目標串流之 `closed` 狀態（目標為 `None` 時回傳 `False`）。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
        target = self._target()
        return bool(target.closed) if target is not None else False

    @property
    def errors(self) -> Optional[str]:
        """輸入前提：唯讀屬性。核心轉換：回傳底層串流之編碼錯誤策略，底層為空時回退 `'strict'`。回傳保證與拋錯條件：回傳 `Optional[str]`，不拋出例外。"""
        fb = self._fallback_detached()
        return fb.errors if fb is not None else "strict"

    def write(self, s: str) -> int:
        """輸入前提：`s` 預期為 `str`。核心轉換：路由目標存在時直接委派 `target.write(s)`；若底層串流為 `None`（如無主控台之背景服務），驗證 `isinstance(s, str)` 後靜默吞沒並回傳字元長度。回傳保證與拋錯條件：回傳寫入字元數 `int`；無目標且 `s` 非 `str` 時拋出 `TypeError`。"""
        target = self._target()
        if target is not None:
            return target.write(s)
        if not isinstance(s, str):
            raise TypeError(f"write() argument must be str, not {type(s).__name__}")
        return len(s)

    def writelines(self, lines: Iterable[str]) -> None:
        """輸入前提：`lines` 為字串可迭代物件。核心轉換：目標存在時委派 `target.writelines`，否則逐行呼叫 `self.write`。回傳保證與拋錯條件：回傳 `None`；含非 `str` 元素時拋出 `TypeError`。"""
        target = self._target()
        if target is not None:
            target.writelines(lines)
            return
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        """輸入前提：無參數。核心轉換：若當前路由目標非 `None` 則呼叫其 `flush()`。回傳保證與拋錯條件：回傳 `None`。"""
        target = self._target()
        if target is not None:
            target.flush()

    def _passthrough_or_captured(self) -> tuple[Optional[TextIO], Optional[io.StringIO]]:
        """輸入前提：內部輔助呼叫。核心轉換：取得底層原始串流並單次查詢 `_StdoutProxyState.instance()` 當前執行緒頂層捕捉緩衝。回傳保證與拋錯條件：回傳 `(fallback_stream, active_capture_buf)` 二元組，不拋出例外。"""
        fb = self._fallback_detached()
        st = _StdoutProxyState.instance()
        cap = st.capture_local.stack[-1] if (st.total_active_guards > 0 and st.capture_local.stack) else None
        return (fb, cap)

    def isatty(self) -> bool:
        """輸入前提：無參數。核心轉換：若當前執行緒正處於記憶體緩衝捕捉中則固定回傳 `False`，否則查詢底層原始串流之 `isatty()`。回傳保證與拋錯條件：回傳純 `bool`。"""
        fb, cap = self._passthrough_or_captured()
        return bool(fb.isatty()) if (cap is None and fb is not None) else False

    def fileno(self) -> int:
        """輸入前提：無參數。核心轉換：當處於記憶體捕捉態或底層為 `None` 時拒絕暴露作業系統 fd，防止呼叫端繞過執行緒捕捉直接寫入 fd 1。回傳保證與拋錯條件：直通態回傳底層 `int` fd；捕捉態或無底層時拋出 `io.UnsupportedOperation`。"""
        fb, cap = self._passthrough_or_captured()
        if cap is not None or fb is None:
            raise io.UnsupportedOperation("Captured task stdout does not expose raw OS fileno")
        return fb.fileno()

    @property
    def buffer(self) -> BinaryIO:
        """輸入前提：唯讀屬性。核心轉換：當處於記憶體捕捉態或底層為 `None` 時拒絕暴露二進位 `buffer`，防止繞過文字攔截。回傳保證與拋錯條件：直通態回傳底層 `BinaryIO`；捕捉態或無底層時拋出 `io.UnsupportedOperation`。"""
        fb, cap = self._passthrough_or_captured()
        if cap is not None or fb is None:
            raise io.UnsupportedOperation("Captured task stdout does not expose binary buffer")
        return fb.buffer

    @property
    def encoding(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：觸發閒置自動卸載檢查後回傳快取之底層編碼名稱（預設 `'utf-8'`）。回傳保證與拋錯條件：回傳 `str`，不拋出例外。"""
        _ = self._fallback_detached()
        return self._fallback_encoding

    @classmethod
    def enter_guard(cls, frame_buf: Optional[io.StringIO]) -> Optional[_ThreadLocalStdoutProxy]:
        """輸入前提：`frame_buf` 為 `StringIO`（攔截態）或 `None`（互動式 TTY 直通層）。核心轉換／鎖狀態：於 `install_lock` 下按需掛載代理至 `sys.stdout`、遞增 `total_active_guards` 並將 `frame_buf` 推入當前執行緒堆疊（若非代理且直通則免掛載直接回傳 `None`）。回傳保證與拋錯條件：回傳生效中之代理實例或 `None`。"""
        st = _StdoutProxyState.instance()
        with st.install_lock:
            cur = sys.stdout
            if frame_buf is None and not isinstance(cur, _ThreadLocalStdoutProxy):
                return None
            if isinstance(cur, _ThreadLocalStdoutProxy) and st.total_active_guards > 0:
                proxy = cur
            else:
                proxy = cls(_unwrap_proxy_chain(cur))
                sys.stdout = proxy
            st.total_active_guards += 1
            st.capture_local.stack.append(frame_buf)
            return proxy

    @staticmethod
    def leave_guard() -> None:
        """輸入前提：與成功掛載之 `enter_guard` 成對呼叫。核心轉換／鎖狀態：於 `install_lock` 下彈出當前執行緒堆疊頂端並遞減活躍計數，當計數歸零時自動將 `sys.stdout` 還原為原始串流。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        st = _StdoutProxyState.instance()
        with st.install_lock:
            if st.capture_local.stack:
                st.capture_local.stack.pop()
            st.total_active_guards = max(0, st.total_active_guards - 1)
            if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
                sys.stdout = _unwrap_proxy_chain(sys.stdout)


@contextmanager
def guard_standard_streams(*, allow_interactive_tty: bool = False) -> Iterator[io.StringIO]:
    """輸入前提：`allow_interactive_tty` 為純 `bool`（`True` 時允許當前巢狀層直通終端機）。核心轉換：建立執行緒局部 `StringIO` 緩衝並掛載標準輸出守衛，於 `finally` 確保退棧與還原 `sys.stdout`。回傳保證與拋錯條件：產生當前層之 `io.StringIO` 緩衝；旗標非純 `bool` 時拋出 `ValueError`。"""
    require_pure_bool(allow_interactive_tty, "allow_interactive_tty")
    captured = io.StringIO()
    proxy = _ThreadLocalStdoutProxy.enter_guard(None if allow_interactive_tty else captured)
    try:
        yield captured
    finally:
        if proxy is not None:
            _ThreadLocalStdoutProxy.leave_guard()


# 結構化日誌載體與防 Symlink 逃逸、防句柄繼承之跨進程原子日誌輪替器 LogRotator
class LogLevel(Enum):
    """結構化日誌嚴重度等級列舉（`debug`、`info`、`warning`、`error`）。Post-init Invariants：成員值固定為小寫英文嚴重度字串。"""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class LogRecord:
    """不可變結構化日誌事件紀錄載體（含追蹤與常駐進程關聯欄位）。Post-init Invariants：字串欄位皆為合法 UTF-8 純 `str`、`pid` 為非負 int64 純 `int`，`fields` 為經深拷貝驗證後以 `MappingProxyType` 凍結之唯讀映射。"""

    ts_utc: str
    level: LogLevel
    logger_name: str
    message: str
    fields: JsonObject = field(default_factory=dict)
    trace_id: str = ""
    span_id: str = ""
    task_id: str = ""
    exec_mode: str = ""
    daemon_boot_id: str = ""
    pid: int = 0

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證時間戳、等級、紀錄器名、關聯字串與非負 `pid`，並以 `clone_strict_json_object` 深拷貝凍結 `fields`。回傳保證與拋錯條件：通過回傳 `None`；任一欄位型別或 JSON 結構非法時拋出 `ValueError`。"""
        require_pure_str(self.ts_utc, "LogRecord.ts_utc", non_empty=True)
        if not isinstance(self.level, LogLevel):
            raise ValueError(f"LogRecord.level must be LogLevel, got {self.level!r}")
        require_pure_str(self.logger_name, "LogRecord.logger_name", non_empty=True)
        require_pure_str(self.message, "LogRecord.message")
        cloned_fields = clone_strict_json_object(self.fields, label="LogRecord.fields")
        object.__setattr__(self, "fields", MappingProxyType(cloned_fields))
        require_pure_str(self.trace_id, "LogRecord.trace_id")
        require_pure_str(self.span_id, "LogRecord.span_id")
        require_pure_str(self.task_id, "LogRecord.task_id")
        require_pure_str(self.exec_mode, "LogRecord.exec_mode")
        require_pure_str(self.daemon_boot_id, "LogRecord.daemon_boot_id")
        require_pure_int(self.pid, "LogRecord.pid", min_val=0, max_val=INT64_MAX)


def _write_all_fd(fd: int, payload: bytes) -> None:
    """輸入前提：`fd` 為已開啟可寫檔案描述符，`payload` 為待寫入 `bytes`。核心轉換與 I/O：以 `memoryview` 迴圈呼叫 `os.write` 直至全部位元組寫畢，防範短寫（Short Write）截斷日誌行。回傳保證與拋錯條件：全部寫完回傳 `None`；回傳 `<= 0` 或寫入失敗時拋出 `OSError`。"""
    view = memoryview(payload)
    written = 0
    total = len(view)
    while written < total:
        n_bytes = os.write(fd, view[written:])
        if n_bytes <= 0:
            raise OSError("Short or zero write on log file descriptor.")
        written += n_bytes


def _obs_is_reparse_stat(st: os.stat_result) -> bool:
    """輸入前提：`st` 為 `os.lstat` 回傳之 `stat_result`。核心轉換：檢查是否為 POSIX symlink 或命中 Windows 危險重解析標籤（Symlink / Mount Point）。回傳保證與拋錯條件：屬危險連結或重解析點回傳 `True`，否則回傳 `False`。"""
    if stat.S_ISLNK(st.st_mode):
        return True
    if IS_WINDOWS:
        return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and is_disallowed_reparse_tag(
            st.st_reparse_tag
        )
    return False


def _obs_verify_or_create_ancestors(parent_dir: Path, *, create_missing: bool) -> None:
    """輸入前提：`parent_dir` 為目標父目錄 `Path`，`create_missing` 控制是否以 `0o700` 建立缺失目錄。核心轉換與 I/O：自根至葉逐層 `os.lstat` 檢查祖先節點，除合法 POSIX 根別名外嚴格拒絕任何符號連結、重解析點或非目錄節點。回傳保證與拋錯條件：通過回傳 `None`；偵測到連結或非目錄時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    chain = (*reversed(parent_dir.parents[:-1]), parent_dir) if parent_dir.parents else ()
    for anc in chain:
        try:
            a_st = os.lstat(anc)
        except FileNotFoundError:
            if not create_missing:
                continue
            try:
                os.mkdir(anc, 0o700)
            except FileExistsError:
                pass
            a_st = os.lstat(anc)
        if _obs_is_reparse_stat(a_st):
            if is_allowed_posix_root_symlink(anc):
                continue
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlinked ancestor directory: {anc}")
        if not stat.S_ISDIR(a_st.st_mode):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator ancestor is not a directory: {anc}")


def _obs_verify_regular_or_missing(target: Path, *, verify_ancestors: bool = True) -> Optional[os.stat_result]:
    """輸入前提：`target` 為目標檔案 `Path`，`verify_ancestors` 控制是否掃描祖先目錄鏈。核心轉換與 I/O：按需驗證現存祖先目錄無符號連結後執行 `os.lstat(target)`；若檔案存在則必須為非重解析點之一般常規檔案（`S_ISREG`）。回傳保證與拋錯條件：檔案不存在回傳 `None`，存在且安全回傳 `stat_result`；若為連結、FIFO、裝置檔或目錄則拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    if verify_ancestors:
        _obs_verify_or_create_ancestors(target.parent, create_missing=False)
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return None
    if _obs_is_reparse_stat(st) or not stat.S_ISREG(st.st_mode):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlink or non-regular file: {target}")
    return st


def _open_non_inheritable_fd(target: Path, flags: int, mode: int = 0o600) -> int:
    """輸入前提：`target` 為目標路徑，`flags` 為 `os.open` 旗標，`mode` 預設 `0o600`。核心轉換與 I/O：開啟檔案（POSIX 搭配 `O_NOFOLLOW | O_NONBLOCK` 防 symlink 與 FIFO 阻塞），開啟後立即 `os.fstat` 二次確認為常規檔案、恢復阻塞模式並設為不可由子進程繼承（`set_inheritable(fd, False)`），失敗時確保關閉 fd。回傳保證與拋錯條件：回傳安全 fd `int`；非一般檔案或連結拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    try:
        fd = os.open(str(target), flags, mode)
    except OSError as exc:
        if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlink or special file: {target}") from exc
        raise
    try:
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator requires regular file descriptor: {target}")
        if not IS_WINDOWS and (flags & os.O_NONBLOCK):
            # Why: POSIX 以 O_NONBLOCK 開啟是為避免誤觸命名管道 FIFO 永久掛死，確認為一般檔案後須立即恢復阻塞寫入並關閉子進程句柄繼承
            os.set_blocking(fd, True)
        os.set_inheritable(fd, False)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return fd


def _read_lf_lines_strict(target: Path, *, verify_ancestors: bool = True) -> list[str]:
    """輸入前提：`target` 為待讀日誌檔 `Path`，`verify_ancestors` 控制是否檢查祖先鏈。核心轉換與 I/O：驗證常規檔案並以不可繼承 fd 分塊讀取全檔，以 UTF-8 `replace` 解碼、切分換行並剝除行尾 `\\r` 與最末空元素。回傳保證與拋錯條件：回傳不含換行符之 `list[str]`（檔案不存在回傳 `[]`）；遇符號連結拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    if _obs_verify_regular_or_missing(target, verify_ancestors=verify_ancestors) is None:
        return []
    read_flags = os.O_RDONLY | (os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK))
    try:
        fd = _open_non_inheritable_fd(target, read_flags)
    except FileNotFoundError:
        return []
    chunks: list[bytes] = []
    try:
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            chunks.append(buf)
    finally:
        os.close(fd)
    if not chunks:
        return []
    raw_text = b"".join(chunks).decode("utf-8", errors="replace")
    parts = raw_text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in parts]


def _replace_with_retry(src_path: Path, dst_path: Path) -> None:
    """輸入前提：`src_path` 為已寫妥暫存檔，`dst_path` 為目標路徑。核心轉換與 I/O：確認目標非連結後執行原子 `os.replace`，針對 Windows 短暫句柄共享衝突（`PermissionError`）執行最多 5 次線性退避重試。回傳保證與拋錯條件：替換成功回傳 `None`；重試耗盡仍失敗時拋出最後一次 `PermissionError`。"""
    _obs_verify_regular_or_missing(dst_path)
    last_exc: Optional[OSError] = None
    for attempt in range(5):
        try:
            os.replace(str(src_path), str(dst_path))
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt < 4:
                time.sleep(0.01 * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _atomic_rewrite_lines(target_path: Path, lines: Sequence[str], *, seq_num: int) -> None:
    """輸入前提：`target_path` 為目標日誌檔，`lines` 為待寫入行序列，`seq_num` 為輪替序號。核心轉換與 I/O：於同目錄以 `O_CREAT | O_EXCL` 建立帶隨機碼之私密暫存檔，寫入完整內容並 `os.fsync` 刷盤後透過 `_replace_with_retry` 原子覆寫目標，且於 `finally` 清理殘留暫存檔。回傳保證與拋錯條件：回傳 `None`；路徑違規或 I/O 失敗拋出 `YscbError` 或 `OSError`。"""
    parent_dir = target_path.parent
    _obs_verify_or_create_ancestors(parent_dir, create_missing=True)
    _obs_verify_regular_or_missing(target_path)
    rand_hex = secrets.token_hex(6)
    tmp_name = f".{target_path.name}{_ROT_TMP_INFIX}{os.getpid()}_{seq_num}_{rand_hex}"
    tmp_path = parent_dir / tmp_name
    encoded = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    tmp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (
        os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK)
    )
    fd = _open_non_inheritable_fd(tmp_path, tmp_flags, 0o600)
    try:
        _write_all_fd(fd, encoded)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        _replace_with_retry(tmp_path, target_path)
    finally:
        if os.path.lexists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


_STALE_ROT_TMP_MAX_AGE_SEC: Final[float] = 60.0
_HEX12_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")


def _cleanup_stale_rotation_temps(log_file: Path) -> None:
    """輸入前提：`log_file` 為日誌主檔 `Path`。核心轉換與 I/O：掃描同目錄下匹配 `.rot_tmp_` 前綴之孤兒暫存檔，略過當前 PID 擁有或修改時間未滿 60 秒之活躍暫存檔並靜默刪除陳舊殘檔。回傳保證與拋錯條件：回傳 `None`，任何權限或 I/O 異常均靜默忽略。"""
    parent_dir = log_file.parent
    try:
        _obs_verify_or_create_ancestors(parent_dir, create_missing=False)
    except (YscbError, OSError):
        return
    if not parent_dir.is_dir() or parent_dir.is_symlink():
        return
    prefix = f".{log_file.name}{_ROT_TMP_INFIX}"
    cur_pid = os.getpid()
    now_sec = time.time()
    try:
        with os.scandir(parent_dir) as it:
            for entry in it:
                if not entry.name.startswith(prefix) or entry.is_symlink():
                    continue
                tail = entry.name[len(prefix) :]
                parts = tail.split("_")
                if (
                    len(parts) == 3
                    and parts[0].isdigit()
                    and parts[1].isdigit()
                    and _HEX12_RE.fullmatch(parts[2]) is not None
                ):
                    if int(parts[0]) == cur_pid:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if (now_sec - st.st_mtime) < _STALE_ROT_TMP_MAX_AGE_SEC:
                            continue
                    except OSError:
                        continue
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass
    except OSError:
        pass


def _file_needs_newline_repair(log_file: Path, *, verify_ancestors: bool = True) -> tuple[int, bool]:
    """輸入前提：`log_file` 為日誌主檔 `Path`，`verify_ancestors` 控制是否檢查祖先鏈。核心轉換與 I/O：以唯讀不可繼承 fd 定位檔案末尾，檢查非空檔案最後一個位元組是否缺失 `\\n`（前次進程崩潰半寫入殘行）。回傳保證與拋錯條件：回傳 `(file_size_bytes, needs_leading_lf)` 二元組；檔案不存在回傳 `(0, False)`。"""
    if _obs_verify_regular_or_missing(log_file, verify_ancestors=verify_ancestors) is None:
        return (0, False)
    read_flags = os.O_RDONLY | (os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK))
    try:
        fd = _open_non_inheritable_fd(log_file, read_flags)
    except FileNotFoundError:
        return (0, False)
    try:
        end_pos = os.lseek(fd, 0, os.SEEK_END)
        if end_pos <= 0:
            return (0, False)
        os.lseek(fd, end_pos - 1, os.SEEK_SET)
        tail_byte = os.read(fd, 1)
        return (end_pos, tail_byte != b"\n")
    finally:
        os.close(fd)


def _acquire_os_advisory_lock(fd: int, *, exclusive: bool) -> None:
    """輸入前提：`fd` 為旁路鎖檔描述符，`exclusive` 指定排他鎖或共享鎖。核心轉換與 I/O：於 Windows 呼叫 `LockFileEx` 鎖定首個位元組，於 POSIX 呼叫 `fcntl.flock`（自動重試 `InterruptedError`）阻塞等待跨進程鎖。回傳保證與拋錯條件：取鎖成功回傳 `None`；系統呼叫失敗拋出 `OSError`。"""
    if IS_WINDOWS:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
        flags = _OBS_LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0
        ov = _ObsOverlapped()
        if not _OBS_WIN_LOCK_EX(handle, flags, 0, 1, 0, ctypes.byref(ov)):
            err_code = ctypes.get_last_error()
            raise ctypes.WinError(err_code, f"LockFileEx failed with winerror={err_code}")
        return
    mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    while True:
        try:
            fcntl.flock(fd, mode)
            return
        except InterruptedError:
            continue


def _release_os_advisory_lock(fd: int) -> None:
    """輸入前提：`fd` 為已取鎖之描述符。核心轉換與 I/O：於 Windows 呼叫 `UnlockFileEx`，於 POSIX 呼叫 `fcntl.flock(LOCK_UN)` 釋放跨進程鎖。回傳保證與拋錯條件：回傳 `None`，忽略釋放期間之 `OSError`。"""
    if IS_WINDOWS:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
        ov = _ObsOverlapped()
        _OBS_WIN_UNLOCK_EX(handle, 0, 1, 0, ctypes.byref(ov))
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def _cross_process_log_lock(
    lock_path: Path, *, create: bool, exclusive: bool, verify_ancestors: bool = True
) -> Iterator[None]:
    """輸入前提：`lock_path` 為旁路 `.lock` 路徑，`create` 控制鎖檔不存在時是否建立，`exclusive` 控制排他／共享模式，`verify_ancestors` 控制是否重驗祖先目錄。核心轉換與 I/O：開啟不可繼承鎖檔 fd 並獲取跨進程諮詢鎖，保證於 `finally` 依序解鎖並關閉 fd。回傳保證與拋錯條件：上下文管理器產出 `None`；鎖檔遭替換為連結時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    if not create and not os.path.lexists(lock_path):
        yield
        return
    _obs_verify_regular_or_missing(lock_path, verify_ancestors=verify_ancestors)
    if create:
        open_flags = os.O_RDWR | os.O_CREAT | (
            os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK)
        )
    else:
        open_flags = os.O_RDONLY | (
            os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK)
        )
    try:
        fd = _open_non_inheritable_fd(lock_path, open_flags, 0o600)
    except FileNotFoundError:
        if not create:
            yield
            return
        raise
    locked = False
    try:
        _acquire_os_advisory_lock(fd, exclusive=exclusive)
        locked = True
        yield
    finally:
        if locked:
            _release_os_advisory_lock(fd)
        try:
            os.close(fd)
        except OSError:
            pass


class LogRotator:
    """純標準庫跨進程安全滾動日誌記錄器，支援位元組與行數雙重上限輪替、崩潰殘行換行修復與不可繼承檔案描述符。Post-init Invariants：進程內操作受 `self._lock` (`RLock`) 保護，磁碟寫入與歷史讀取嚴守「先 `self._lock` 後 `_cross_process_log_lock`」鎖序；呼叫 `close()` 後拒絕一切後續寫入。"""

    def __init__(
        self,
        log_path: HostPath,
        *,
        max_bytes: int = 524288,
        max_lines: Optional[int] = None,
        keep_lines: Optional[int] = None,
        max_history_files: int = 5,
    ) -> None:
        """輸入前提：`log_path` 必須為 `HostPath`，`max_bytes >= 1`，選填之 `keep_lines <= max_lines`，`0 <= max_history_files <= 1000`。核心轉換與 I/O：校驗所有組態參數、初始化鎖與狀態，並順帶執行一次 `_cleanup_stale_rotation_temps` 清理同目錄陳舊暫存檔。回傳保證與拋錯條件：回傳 `None`；參數型別或範圍非法時拋出 `ValueError`。"""
        if not isinstance(log_path, HostPath):
            raise ValueError(f"LogRotator.log_path must be HostPath, got {log_path!r}")
        require_pure_int(max_bytes, "LogRotator.max_bytes", min_val=1, max_val=INT64_MAX)
        if max_lines is not None:
            require_pure_int(max_lines, "LogRotator.max_lines", min_val=1, max_val=INT64_MAX)
        if keep_lines is not None:
            require_pure_int(keep_lines, "LogRotator.keep_lines", min_val=1, max_val=INT64_MAX)
            if max_lines is not None and keep_lines > max_lines:
                raise ValueError(f"LogRotator.keep_lines ({keep_lines}) cannot exceed max_lines ({max_lines}).")
        require_pure_int(max_history_files, "LogRotator.max_history_files", min_val=0, max_val=1000)
        self._log_path = log_path
        self._max_bytes = max_bytes
        self._max_lines = max_lines
        self._keep_lines = keep_lines
        self._max_history_files = max_history_files
        self._lock = threading.RLock()
        self._rot_seq = 0
        self._closed = False
        _cleanup_stale_rotation_temps(self._log_path.path)

    def _history_path(self, index: int) -> Path:
        """輸入前提：`index` 為正整數歷史檔編號。核心轉換：組裝同目錄下之 `<name>.<index>` 歷史輪替檔 `Path`。回傳保證與拋錯條件：回傳 `Path`，不拋出例外。"""
        base = self._log_path.path
        return base.parent / f"{base.name}.{index}"

    def _lock_file_path(self) -> Path:
        """輸入前提：無參數。核心轉換：組裝同目錄下之隱藏旁路鎖檔 `.<name>.lock` `Path`。回傳保證與拋錯條件：回傳 `Path`，不拋出例外。"""
        base = self._log_path.path
        return base.parent / f".{base.name}.lock"

    def _rotate_history_files_locked(self) -> None:
        """輸入前提：呼叫端已同時持有 `self._lock` 與排他 `_cross_process_log_lock`，且已完成父目錄鏈驗證。核心轉換與 I/O：刪除編號超出 `_max_history_files` 之舊檔；若不保留歷史檔則原子清空主檔，否則由高至低依序將 `.{i}` 推移為 `.{i+1}` 並將主檔移為 `.1`。回傳保證與拋錯條件：回傳 `None`；遇非法連結或 I/O 失敗拋出 `YscbError` 或 `OSError`。"""
        base = self._log_path.path
        if _obs_verify_regular_or_missing(base, verify_ancestors=False) is None:
            return
        parent_dir = base.parent
        hist_prefix = f"{base.name}."
        try:
            with os.scandir(parent_dir) as it:
                for entry in it:
                    if entry.name.startswith(hist_prefix):
                        suffix = entry.name[len(hist_prefix) :]
                        if suffix.isdigit() and int(suffix) >= self._max_history_files:
                            try:
                                os.unlink(entry.path)
                            except OSError:
                                pass
        except OSError:
            pass
        if self._max_history_files <= 0:
            self._rot_seq += 1
            _atomic_rewrite_lines(base, (), seq_num=self._rot_seq)
            return
        for idx in range(self._max_history_files - 1, 0, -1):
            src_h = self._history_path(idx)
            if _obs_verify_regular_or_missing(src_h, verify_ancestors=False) is not None:
                _replace_with_retry(src_h, self._history_path(idx + 1))
        _replace_with_retry(base, self._history_path(1))

    def _compact_tail_lines_locked(self, target_keep: int, *, jsonl_mode: bool) -> None:
        """輸入前提：呼叫端已持有雙重排他鎖且已驗證父目錄鏈，`target_keep` 為目標保留行數，`jsonl_mode` 指定是否過濾損毀 JSON 行。核心轉換與 I/O：讀取現有行（JSONL 模式自動剔除無法通過 `strict_parse_json_object` 之殘行），截取末尾 `target_keep` 行並按 `_max_bytes` 進一步裁剪（保底至少 1 行）後原子重寫主檔。回傳保證與拋錯條件：回傳 `None`。"""
        raw_lines = _read_lf_lines_strict(self._log_path.path, verify_ancestors=False)
        if jsonl_mode:
            valid_lines: list[str] = []
            for ln in raw_lines:
                if not ln.strip(" \t\r"):
                    continue
                try:
                    strict_parse_json_object(ln)
                    valid_lines.append(ln)
                except ValueError:
                    continue
            kept = list(valid_lines[-target_keep:])
        else:
            kept = list(raw_lines[-target_keep:])

        if len(kept) > 1:
            line_sizes = [len(ln.encode("utf-8")) + 1 for ln in kept]
            total_bytes = sum(line_sizes)
            drop_idx = 0
            while (len(kept) - drop_idx) > 1 and total_bytes > self._max_bytes:
                total_bytes -= line_sizes[drop_idx]
                drop_idx += 1
            if drop_idx > 0:
                kept = kept[drop_idx:]

        if len(kept) == 1 and len(raw_lines) == 1 and kept[0] == raw_lines[0]:
            return

        self._rot_seq += 1
        _atomic_rewrite_lines(self._log_path.path, kept, seq_num=self._rot_seq)

    def _append_internal(self, clean_line: str, *, jsonl_mode: bool) -> None:
        """輸入前提：`clean_line` 為不含內嵌換行符之單行純 `str`，`jsonl_mode` 標示格式模式。核心轉換、鎖與 I/O：依序取得 `self._lock` 與排他跨進程鎖，確保祖先目錄安全、檢查前次崩潰缺換行修復、按位元組／行數上限觸發歷史輪替或事後就地尾端壓縮，並以 `O_APPEND` 不可繼承 fd 寫入完整行。回傳保證與拋錯條件：回傳 `None`；已關閉時拋出 `YscbError(ErrorCode.TEARDOWN_ERROR, ...)`，路徑違規拋出 `ACCESS_DENIED`。"""
        encoded_line = f"{clean_line}\n".encode("utf-8")
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.TEARDOWN_ERROR, "LogRotator is already closed.")
            target = self._log_path.path
            _obs_verify_or_create_ancestors(target.parent, create_missing=True)
            with _cross_process_log_lock(
                self._lock_file_path(), create=True, exclusive=True, verify_ancestors=False
            ):
                in_place_keep: Optional[int] = self._keep_lines
                if in_place_keep is None and self._max_lines is not None and self._max_history_files == 0:
                    in_place_keep = self._max_lines

                cur_size, needs_nl = _file_needs_newline_repair(target, verify_ancestors=False)
                if in_place_keep is None and cur_size > 0:
                    exceeds_bytes = (cur_size + (1 if needs_nl else 0) + len(encoded_line)) > self._max_bytes
                    exceeds_lines = (
                        self._max_lines is not None
                        and len(_read_lf_lines_strict(target, verify_ancestors=False)) >= self._max_lines
                    )
                    if exceeds_bytes or exceeds_lines:
                        self._rotate_history_files_locked()
                        cur_size, needs_nl = (0, False)

                _obs_verify_regular_or_missing(target, verify_ancestors=False)
                write_bytes = (b"\n" + encoded_line) if needs_nl else encoded_line
                append_flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | (
                    os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK)
                )
                fd = _open_non_inheritable_fd(target, append_flags, 0o600)
                try:
                    _write_all_fd(fd, write_bytes)
                    new_size = os.fstat(fd).st_size
                finally:
                    os.close(fd)

                if in_place_keep is not None:
                    need_compact = new_size > self._max_bytes
                    if not need_compact and self._max_lines is not None:
                        need_compact = len(_read_lf_lines_strict(target, verify_ancestors=False)) > self._max_lines
                    if need_compact:
                        self._compact_tail_lines_locked(in_place_keep, jsonl_mode=jsonl_mode)

    def append_line(self, line: str) -> None:
        """輸入前提：`line` 為單行純 `str`（允許尾隨單一 `\\r\\n` 或 `\\n`，但嚴禁字串中間內嵌 `\\r` 或 `\\n` 防日誌偽造注入）。核心轉換：剝除單一尾隨換行並驗證無內嵌換行後委派 `_append_internal`。回傳保證與拋錯條件：回傳 `None`；非純 `str` 或含內嵌換行時拋出 `ValueError`。"""
        require_pure_str(line, "LogRotator.append_line line")
        stripped = line[:-1] if line.endswith("\n") else line
        if stripped.endswith("\r"):
            stripped = stripped[:-1]
        if "\n" in stripped or "\r" in stripped:
            raise ValueError("LogRotator.append_line forbids embedded CR/LF newline characters.")
        self._append_internal(stripped, jsonl_mode=False)

    def append_jsonl(self, payload: JsonObject) -> None:
        """輸入前提：`payload` 為符合嚴格 JSON 物件契約之 `Mapping`。核心轉換：經 `clone_strict_json_object` 驗證後序列化為單行緊湊 JSON（`allow_nan=False`）並委派 `_append_internal(..., jsonl_mode=True)`。回傳保證與拋錯條件：回傳 `None`；`payload` 違反嚴格 JSON 規範時拋出 `ValueError`。"""
        validated = clone_strict_json_object(payload, label="LogRotator.append_jsonl payload")
        serialized = json.dumps(validated, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        self._append_internal(serialized, jsonl_mode=True)

    def _collect_chronological_lines_locked(self) -> list[str]:
        """輸入前提：呼叫端已持有進程內 `self._lock`。核心轉換與 I/O：取得共享跨進程鎖（鎖檔不存在時不建立），按時間由舊至新依序合併歷史檔 `.N`..`.1` 與當前主檔之所有行。回傳保證與拋錯條件：回傳按時間正序排列之 `list[str]`。"""
        with _cross_process_log_lock(self._lock_file_path(), create=False, exclusive=False):
            if self._keep_lines is None and self._max_history_files > 0:
                merged: list[str] = []
                for idx in range(self._max_history_files, 0, -1):
                    hist_p = self._history_path(idx)
                    merged.extend(_read_lf_lines_strict(hist_p))
                merged.extend(_read_lf_lines_strict(self._log_path.path))
                return merged
            return _read_lf_lines_strict(self._log_path.path)

    def read_tail_lines(self, limit: int = 100) -> tuple[str, ...]:
        """輸入前提：`limit` 為非負 int64 純 `int`（預設 `100`）。核心轉換：於鎖保護下合併讀取歷史與主檔行並截取最後 `limit` 筆。回傳保證與拋錯條件：回傳不可變 `tuple[str, ...]`；`limit` 非法時拋出 `ValueError`。"""
        require_pure_int(limit, "LogRotator.read_tail_lines limit", min_val=0, max_val=INT64_MAX)
        if limit == 0:
            return ()
        with self._lock:
            all_lines = self._collect_chronological_lines_locked()
            return tuple(all_lines[-limit:])

    def read_jsonl(self, *, limit: Optional[int] = None) -> tuple[MutableJsonObject, ...]:
        """輸入前提：`limit` 為 `None`（讀取全部）或非負 int64 純 `int`。核心轉換：讀取時間序原始行後以 `strict_parse_json_object` 逐行解析（自動跳過空白行與損毀殘行；指定 `limit` 時由尾端反向掃描湊滿即停以省開銷），再還原時間正序。回傳保證與拋錯條件：回傳 `tuple[MutableJsonObject, ...]`；`limit` 非法拋出 `ValueError`。"""
        if limit is not None:
            require_pure_int(limit, "LogRotator.read_jsonl limit", min_val=0, max_val=INT64_MAX)
            if limit == 0:
                return ()
        with self._lock:
            raw_lines = self._collect_chronological_lines_locked()
        if limit is not None:
            collected_rev: list[MutableJsonObject] = []
            for ln in reversed(raw_lines):
                if not ln.strip(" \t\r"):
                    continue
                try:
                    collected_rev.append(strict_parse_json_object(ln))
                except ValueError:
                    continue
                if len(collected_rev) >= limit:
                    break
            collected_rev.reverse()
            return tuple(collected_rev)
        parsed_all: list[MutableJsonObject] = []
        for ln in raw_lines:
            if not ln.strip(" \t\r"):
                continue
            try:
                parsed_all.append(strict_parse_json_object(ln))
            except ValueError:
                continue
        return tuple(parsed_all)

    def close(self) -> None:
        """輸入前提：無參數，支援重複呼叫（冪等）。核心轉換：於 `self._lock` 下將 `self._closed` 設為 `True`，阻擋後續追加寫入。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._lock:
            self._closed = True


# 結構化日誌協定介面與防循環／防模板注入之純記憶體多語系查表引擎 LocaleCatalog
class StructuredLogger(Protocol):
    """由執行環境顯式注入予 `TaskContext` 與 `ModuleEnv` 之結構化日誌記錄器 `Protocol` 協定。Post-init Invariants：取代全域單例 logger，確保日誌自動攜帶所屬任務與模組上下文。"""

    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`level` 為 `LogLevel`，`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，依指定等級記錄結構化事件。回傳保證與拋錯條件：回傳 `None`。"""
        ...
    def debug(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.DEBUG` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...
    def info(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.INFO` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...
    def warning(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.WARNING` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...
    def error(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.ERROR` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...


def _normalize_explicit_locale_chain(chain: Sequence[str], *, label: str) -> tuple[str, ...]:
    """輸入前提：`chain` 為純 `str` 序列。核心轉換：去除首尾空白、過濾空字串並保留首次出現順序去重。回傳保證與拋錯條件：回傳去重後之 `tuple[str, ...]`；含非純 `str` 元素時拋出 `ValueError`。"""
    raw_tup = require_typed_tuple(chain, str, label)
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw_tup:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return tuple(ordered)


class LocaleCatalog:
    """純記憶體多語系與跨模組專有名詞查表引擎，支援有界遞迴詞條插值與雙大括號轉義。Post-init Invariants：三層字典結構（模組 -> 語系 -> 鍵值）全面以 `MappingProxyType` 凍結且 `_sorted_modules` 按字典序固定，執行期查表無鎖且確定性一致。"""

    def __init__(
        self,
        dictionaries_by_module: Mapping[ModuleId, Mapping[str, Mapping[str, str]]],
        *,
        default_chain: Sequence[str] = ("zh",),
    ) -> None:
        """輸入前提：`dictionaries_by_module` 為 `ModuleId -> (lang_id -> (key -> template))` 巢狀 `Mapping`，`default_chain` 為預設語系回退序列。核心轉換／檢查：深層驗證所有 `ModuleId` 與非空純字串鍵值，轉為三層唯讀 `MappingProxyType` 並預排序模組清單。回傳保證與拋錯條件：回傳 `None`；任一層級型別或空鍵違規時拋出 `ValueError`。"""
        if not isinstance(dictionaries_by_module, Mapping):
            raise ValueError("LocaleCatalog.dictionaries_by_module must be a Mapping.")
        frozen_mods: dict[ModuleId, Mapping[str, Mapping[str, str]]] = {}
        for mod_id, lang_table in dictionaries_by_module.items():
            if not isinstance(mod_id, ModuleId):
                raise ValueError(f"LocaleCatalog module key must be ModuleId, got {mod_id!r}")
            if not isinstance(lang_table, Mapping):
                raise ValueError(f"LocaleCatalog language table for '{mod_id}' must be a Mapping.")
            frozen_langs: dict[str, Mapping[str, str]] = {}
            for lang_id, kv_map in lang_table.items():
                clean_lang = require_pure_str(lang_id, "LocaleCatalog lang_id", non_empty=True).strip()
                if not isinstance(kv_map, Mapping):
                    raise ValueError(f"LocaleCatalog entries for '{mod_id}:{clean_lang}' must be a Mapping.")
                frozen_kv: dict[str, str] = {}
                for k, v in kv_map.items():
                    clean_k = require_pure_str(k, "LocaleCatalog entry key", non_empty=True).strip()
                    clean_v = require_pure_str(v, "LocaleCatalog entry value")
                    frozen_kv[clean_k] = clean_v
                frozen_langs[clean_lang] = MappingProxyType(frozen_kv)
            frozen_mods[mod_id] = MappingProxyType(frozen_langs)
        self._dicts: Mapping[ModuleId, Mapping[str, Mapping[str, str]]] = MappingProxyType(frozen_mods)
        self._sorted_modules: tuple[ModuleId, ...] = tuple(sorted(frozen_mods.keys(), key=lambda m: m.value))
        self._default_chain: tuple[str, ...] = _normalize_explicit_locale_chain(
            default_chain, label="LocaleCatalog.default_chain"
        )

    def _candidate_modules(self, primary: Optional[ModuleId]) -> tuple[ModuleId, ...]:
        """輸入前提：`primary` 為選填之優先查詢 `ModuleId`。核心轉換：若 `primary` 存在於目錄中則置於首位、其餘模組按字母序排列，否則直接回傳預排序之 `_sorted_modules`。回傳保證與拋錯條件：回傳候選 `tuple[ModuleId, ...]`，不拋出例外。"""
        if primary is None or primary not in self._dicts:
            return self._sorted_modules
        return (primary, *(m for m in self._sorted_modules if m != primary))

    def _lookup_entry(
        self,
        raw_key: str,
        *,
        caller_module: Optional[ModuleId],
        active_chain: tuple[str, ...],
    ) -> Optional[tuple[ModuleId, str, str]]:
        """輸入前提：`raw_key` 為待查詞條鍵（支援 `'mod:key'` 顯式限定或無前綴鍵），`caller_module` 與 `active_chain` 指定優先模組與語系順序。核心轉換：顯式限定鍵僅查指定模組；無前綴鍵先查 `caller_module` 再按字母序查其餘模組，於每個模組內依 `active_chain` 順序回傳首個命中詞條。回傳保證與拋錯條件：命中回傳 `(resolved_mod, clean_key, template)`，未命中回傳 `None`；不拋出例外。"""
        stripped = raw_key.strip()
        if not stripped:
            return None
        if ":" in stripped:
            mod_str, sub_key = stripped.split(":", 1)
            mod_clean, key_clean = mod_str.strip(), sub_key.strip()
            if not mod_clean or not key_clean:
                return None
            try:
                explicit_mod = ModuleId(mod_clean)
            except ValueError:
                return None
            mod_table = self._dicts.get(explicit_mod)
            if mod_table is None:
                return None
            for lang_id in active_chain:
                lang_kv = mod_table.get(lang_id)
                if lang_kv is not None and key_clean in lang_kv:
                    return (explicit_mod, key_clean, lang_kv[key_clean])
            return None

        for cand_mod in self._candidate_modules(caller_module):
            mod_table = self._dicts[cand_mod]
            for lang_id in active_chain:
                lang_kv = mod_table.get(lang_id)
                if lang_kv is not None and stripped in lang_kv:
                    return (cand_mod, stripped, lang_kv[stripped])
        return None

    def _interpolate(
        self,
        template: str,
        *,
        current_mod: Optional[ModuleId],
        active_chain: tuple[str, ...],
        params: Optional[Mapping[str, object]],
        visited: frozenset[tuple[ModuleId, str]],
        depth: int,
    ) -> str:
        """輸入前提：`template` 為模板字串，搭配當前模組、語系鏈、動態參數 `params`、已拜訪集合 `visited` 與遞迴深度 `depth`。核心轉換：以單趟正則 `_LOCALE_TOKEN_RE.sub` 將 `{{`/`}}` 轉義為單括號，對 `{token}` 優先代入非空 `params[token]`（經 `sanitize_utf8_text` 消毒且不再二次展開以防模板注入），否則在深度 `< MAX_LOCALE_INTERPOLATION_DEPTH` 且未形成循環時遞迴展開跨詞條引用。回傳保證與拋錯條件：回傳展開後之合法 UTF-8 純 `str`，不拋出例外。"""
        if "{" not in template and "}" not in template:
            return template

        def _replace_tok(match: re.Match[str]) -> str:
            whole = match.group(0)
            if whole == "{{":
                return "{"
            if whole == "}}":
                return "}"
            token = match.group(1)
            if params is not None and token in params and params[token] is not None:
                return sanitize_utf8_text(str(params[token]))
            if depth >= MAX_LOCALE_INTERPOLATION_DEPTH:
                return whole
            hit = self._lookup_entry(token, caller_module=current_mod, active_chain=active_chain)
            if hit is None:
                return whole
            resolved_mod, resolved_key, sub_tpl = hit
            visit_tag = (resolved_mod, resolved_key)
            if visit_tag in visited:
                return whole
            return self._interpolate(
                sub_tpl,
                current_mod=resolved_mod,
                active_chain=active_chain,
                params=params,
                visited=visited | {visit_tag},
                depth=depth + 1,
            )

        return _LOCALE_TOKEN_RE.sub(_replace_tok, template)

    def translate(
        self,
        key: str,
        *,
        caller_module: Optional[ModuleId] = None,
        chain: Optional[Sequence[str]] = None,
        params: Optional[Mapping[str, object]] = None,
    ) -> str:
        """輸入前提：`key` 為純 `str`，`caller_module` 為選填 `ModuleId`，`chain` 為選填語系序列，`params` 為鍵皆為純 `str` 之選填參數映射。核心轉換：驗證參數型別、決定生效語系鏈，查詢詞條（未命中時以 `key` 本身作為回退模板）並執行受限安全插值。回傳保證與拋錯條件：回傳最終翻譯字串 `str`；參數型別違規時拋出 `ValueError`。"""
        require_pure_str(key, "LocaleCatalog.translate key")
        if caller_module is not None and not isinstance(caller_module, ModuleId):
            raise ValueError(f"LocaleCatalog.translate caller_module must be ModuleId or None, got {caller_module!r}")
        if params is not None:
            if not isinstance(params, Mapping):
                raise ValueError("LocaleCatalog.translate params must be a Mapping or None.")
            for pk in params:
                require_pure_str(pk, "LocaleCatalog.translate param key")
        active_chain = (
            _normalize_explicit_locale_chain(chain, label="LocaleCatalog.translate chain")
            if chain is not None
            else self._default_chain
        )
        hit = self._lookup_entry(key, caller_module=caller_module, active_chain=active_chain)
        if hit is None:
            return self._interpolate(
                key,
                current_mod=caller_module,
                active_chain=active_chain,
                params=params,
                visited=frozenset(),
                depth=0,
            )
        resolved_mod, resolved_key, raw_tpl = hit
        return self._interpolate(
            raw_tpl,
            current_mod=resolved_mod,
            active_chain=active_chain,
            params=params,
            visited=frozenset({(resolved_mod, resolved_key)}),
            depth=0,
        )
