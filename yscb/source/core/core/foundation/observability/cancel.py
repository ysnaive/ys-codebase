"""協作式取消、進度事件、安全等待時間夾限與單調時鐘截止期限守衛。

職責邊界：
- 負責：`ProgressEvent`、`CancellationToken`、`MAX_TIMEOUT_MS`、`clamp_positive_sec`、`ms_to_safe_sec`、`DeadlineGuard`。
- 不負責：標準輸出攔截、日誌輪替與多語系查表。

信任等級：
- 公開入口強制執行純型別校驗、`MAX_SAFE_WAIT_SEC` 截斷與鎖外回呼例外隔離。

並發不變量：
- `CancellationToken` 於 `_lock` 內完成狀態設位與回呼抽離，強制於鎖外執行回呼防 ABBA 死鎖。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import threading
import time
from typing import Callable, Final, Optional, Sequence

from core.foundation.errors import ErrorCode, TaskCancelledException, YscbError
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    MAX_SAFE_WAIT_SEC,
    clamp_wait_sec,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    safe_real_to_float,
    validate_min_sec,
)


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


def now_utc_and_epoch_ms() -> tuple[str, int]:
    """擷取當前 UTC ISO-8601 微秒字串與非負毫秒時間戳（零 I/O）。"""
    now_dt = datetime.now(timezone.utc)
    return (now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), max(0, int(now_dt.timestamp() * 1000.0)))


def ms_to_safe_sec(ms: int, *, min_sec: float = 0.0) -> float:
    """輸入前提：`ms` 為純 `int`（排除 `bool`），`min_sec` 為非負有限下限。核心轉換：將 `ms` 夾限至 `[0, MAX_TIMEOUT_MS]` 轉秒後夾限於 `[safe_min, MAX_SAFE_WAIT_SEC]`。回傳保證與拋錯條件：回傳安全非負 `float`；型別非法時拋出 `ValueError`。"""
    safe_min = validate_min_sec(min_sec)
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
