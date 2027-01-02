"""3+1 JSONL 飛行日誌路由器、紀錄載體與延遲百分位環形緩衝區。

職責邊界：
- 負責：`FlightLogConfig`、`DaemonLogRecord`、`DailyEventRecord`、`ExecutionTraceRecord`、`ProfilerRingBuffer`、`FlightLogRouter` 與保留期／數量上限淘汰原語。
- 不負責：底層單檔滾動輪替（委派 `observability.LogRotator`）、機密脫敏實作（委派 `redaction.py`）與剖析樹會話（委派 `session.py`）。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import math
import os
from pathlib import Path
import re
import threading
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence, cast

from core.foundation.env_policy import (
    FORCE_FLIGHT_LOGS_ENV_KEY,
    PUBLIC_TEST_SANDBOX_ENV_KEY,
    TEST_SANDBOX_ENV_KEY,
    is_strict_truthy_env_token,
)
from core.foundation.errors import ErrorCode, YscbError, sanitize_utf8_text
from core.foundation.json_strict import (
    JsonObject,
    MutableJsonObject,
    clone_strict_json_object,
)
from core.foundation.observability import LogLevel, LogRotator
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    HostPath,
    is_path_symlink_or_reparse,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)
from core.foundation.profiler.redaction import (
    CliRedactionFlagSpec,
    redact_cli_args,
    redact_sensitive_value,
)
from core.foundation.profiler.session import (
    ProfilerNodeSnapshot,
    _encode_profiler_snapshot,
    decode_profiler_snapshot,
)

_DATE_STR_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DAEMON_LOG_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^daemon_\d{8}_\d{6}_\d+_[A-Za-z0-9_-]+\.jsonl$")
_BOOT_SAFE_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True, slots=True)
class FlightLogConfig:
    """3 軌 JSONL 飛行日誌之單檔大小、歷史輪替份數、保留天數、常駐進程日誌上限、慢任務門檻與測試沙盒靜默策略不可變組態。Post-init Invariants：所有整數與有限非負浮點門檻皆通過上下界校驗且實例凍結。"""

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


def _is_env_key_strict_truthy(env: Optional[Mapping[str, str]], key: str) -> bool:
    """判定環境映射中指定鍵是否命中嚴格真值白名單。"""
    if env is None:
        return False
    return is_strict_truthy_env_token(env.get(key))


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


def _resolve_contained_log_subpath(logs_root: HostPath, subdir: str, filename: str) -> HostPath:
    """輸入前提：`logs_root` 為日誌根 `HostPath`，`subdir` 與 `filename` 為受控子目錄與檔名。核心轉換與 I/O：檢查根目錄、子目錄與目標檔皆非符號連結，建構 `HostPath` 並確認其上兩層父目錄嚴格等於 `logs_root`。回傳保證與拋錯條件：回傳安全 `HostPath`；偵測到連結或逃逸時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    root_p = logs_root.path
    sub_p = root_p / subdir
    leaf_p = sub_p / filename
    for cand in (root_p, sub_p, leaf_p):
        if is_path_symlink_or_reparse(cand):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter refuses symlinked log path: {cand}")
    resolved = HostPath(leaf_p)
    if resolved.path.parent.parent != root_p:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"FlightLogRouter path escaped logs_root: {leaf_p}")
    return resolved


def _is_verified_child_log_dir(logs_root: HostPath, child_dir: Path) -> bool:
    """輸入前提：`logs_root` 為日誌根 `HostPath`，`child_dir` 為待清理子目錄。核心轉換與 I/O：確認雙方皆非連結、子目錄存在且解析後父目錄嚴格為 `logs_root`。回傳保證與拋錯條件：驗證通過回傳 `True`，否則回傳 `False`；不拋出例外。"""
    if is_path_symlink_or_reparse(logs_root.path) or is_path_symlink_or_reparse(child_dir) or not child_dir.is_dir():
        return False
    try:
        return HostPath(child_dir).path.parent == logs_root.path
    except (OSError, ValueError):
        return False


def _unlink_log_and_history(log_file: Path) -> None:
    """輸入前提：`log_file` 為待淘汰之日誌主檔 `Path`。核心轉換與 I/O：在確認非符號連結前提下，刪除主檔與所有數字後綴歷史輪替檔 `.1`..`.N`。回傳保證與拋錯條件：回傳 `None`，忽略刪除期間之 `OSError`。"""
    parent_dir = log_file.parent
    if is_path_symlink_or_reparse(parent_dir):
        return
    try:
        if os.path.lexists(log_file) and not is_path_symlink_or_reparse(log_file):
            os.unlink(log_file)
    except OSError:
        pass
    hist_prefix = f"{log_file.name}."
    try:
        with os.scandir(parent_dir) as it:
            for entry in it:
                if entry.is_symlink() or not entry.name.startswith(hist_prefix):
                    continue
                suffix = entry.name[len(hist_prefix) :]
                if suffix.isdigit() and not is_path_symlink_or_reparse(Path(entry.path)):
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        pass
    except OSError:
        pass


def _prune_daemon_dir(logs_root: HostPath, daemon_dir: Path, *, max_files: int, active_name: str) -> None:
    """輸入前提：`logs_root` 與 `daemon_dir` 為常駐日誌目錄，`max_files` 為保留上限，`active_name` 為當前活躍檔名。核心轉換與 I/O：掃描合法 `daemon_*.jsonl` 檔案，超額時依檔名時間序由舊至新淘汰（豁免當前活躍檔）並連同歷史輪替檔清理。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not _is_verified_child_log_dir(logs_root, daemon_dir):
        return
    matched: list[str] = []
    try:
        with os.scandir(daemon_dir) as it:
            for entry in it:
                if (
                    not entry.is_symlink()
                    and _DAEMON_LOG_NAME_RE.fullmatch(entry.name) is not None
                    and not is_path_symlink_or_reparse(Path(entry.path))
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
        _unlink_log_and_history(daemon_dir / name)
        removed += 1


def _prune_dated_dir(logs_root: HostPath, target_dir: Path, *, ref_date_str: str, retention_days: int) -> None:
    """輸入前提：`logs_root` 與 `target_dir` 為按日分檔目錄，`ref_date_str` 為基準日，`retention_days` 為保留天數。核心轉換與 I/O：計算截止日期 `ref_day - retention_days`，刪除日期小於等於截止日之過期 `.jsonl` 及其歷史輪替檔。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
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
                    or is_path_symlink_or_reparse(Path(entry.path))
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
                    _unlink_log_and_history(target_dir / entry.name)
    except OSError:
        return


class FlightLogRouter:
    """統一管理 `daemon`、`daily`、`perf` 三軌 JSONL 飛行日誌路由器。Post-init Invariants：所有寫盤入口強制先做敏感欄位與 CLI 參數脫敏，且磁碟滿載、權限異常或路徑攔截一律 fail-open 靜默返回以確保觀測故障絕不擊穿業務命令；測試沙盒環境下預設自動停用寫盤。"""

    def __init__(
        self,
        logs_root: HostPath,
        *,
        config: Optional[FlightLogConfig] = None,
        env: Optional[Mapping[str, str]] = None,
        daemon_boot_id: str = "",
        redaction_spec: Optional[CliRedactionFlagSpec] = None,
    ) -> None:
        """輸入前提：`logs_root` 必須為 `HostPath`，`config` 為選填 `FlightLogConfig`，`env` 為選填環境變數映射，`daemon_boot_id` 為純 `str`，`redaction_spec` 為選填 `CliRedactionFlagSpec`。核心轉換：判定測試沙盒抑制狀態、於具備 `daemon_boot_id` 時預組裝常駐日誌檔名，並初始化鎖與輪替器快取表。回傳保證與拋錯條件：回傳 `None`；參數型別錯誤時拋出 `ValueError`。"""
        if not isinstance(logs_root, HostPath):
            raise ValueError(f"FlightLogRouter.logs_root must be HostPath, got {logs_root!r}")
        cfg = config if config is not None else FlightLogConfig()
        if not isinstance(cfg, FlightLogConfig):
            raise ValueError(f"FlightLogRouter.config must be FlightLogConfig or None, got {config!r}")
        if env is not None and not isinstance(env, Mapping):
            raise ValueError("FlightLogRouter.env must be Mapping[str, str] or None.")
        if redaction_spec is not None and not isinstance(redaction_spec, CliRedactionFlagSpec):
            raise ValueError(
                f"FlightLogRouter.redaction_spec must be CliRedactionFlagSpec or None, got {redaction_spec!r}"
            )
        clean_boot = require_pure_str(daemon_boot_id, "FlightLogRouter.daemon_boot_id").strip()
        sandbox_active = _is_env_key_strict_truthy(env, TEST_SANDBOX_ENV_KEY) or _is_env_key_strict_truthy(
            env, PUBLIC_TEST_SANDBOX_ENV_KEY
        )
        force_enabled = _is_env_key_strict_truthy(env, FORCE_FLIGHT_LOGS_ENV_KEY)
        suppressed = cfg.respect_sandbox and sandbox_active and (not force_enabled)
        self._logs_root = logs_root
        self._config = cfg
        self._daemon_boot_id = clean_boot
        self._redaction_spec = redaction_spec
        self._enabled = cfg.enabled and (not suppressed)
        self._daemon_filename: Optional[str] = None
        if clean_boot:
            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            boot8 = _BOOT_SAFE_CHAR_RE.sub("", clean_boot)[:8] or "00000000"
            self._daemon_filename = f"daemon_{ts_tag}_{os.getpid()}_{boot8}.jsonl"
        self._lock = threading.Lock()
        self._rotators: dict[str, tuple[HostPath, LogRotator]] = {}
        self._rotator_dates: dict[str, str] = {}
        self._closed = False
        self._daemon_pruned = False
        self._last_prune_dates: dict[str, str] = {}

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
            with self._lock:
                if self._closed:
                    return
                existing = self._rotators.get("daemon")
                if existing is not None:
                    daemon_target, rot = existing
                else:
                    daemon_target = _resolve_contained_log_subpath(
                        self._logs_root, "daemon", self._daemon_filename
                    )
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

    def _append_dated_jsonl(
        self,
        channel: str,
        eff_date: str,
        path_fn: Callable[[], HostPath],
        payload: MutableJsonObject,
    ) -> None:
        """入通道鍵、日期、路徑供應器與負載 -> 持鎖寫入當日JSONL並跨日清理過期檔（失敗fail-open） -> 回None。"""
        try:
            with self._lock:
                if self._closed:
                    return
                if self._rotator_dates.get(channel) == eff_date and channel in self._rotators:
                    target, rot = self._rotators[channel]
                else:
                    target = path_fn()
                    rot = self._get_rotator_locked(channel, target)
                    self._rotator_dates[channel] = eff_date
                rot.append_jsonl(payload)
                if self._last_prune_dates.get(channel) != eff_date:
                    self._last_prune_dates[channel] = eff_date
                    _prune_dated_dir(
                        self._logs_root,
                        target.path.parent,
                        ref_date_str=eff_date,
                        retention_days=self._config.retention_days,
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
        self._append_dated_jsonl("daily", eff_date, lambda: self.daily_log_path(date_str=eff_date), payload)

    def record_perf(self, entry: ExecutionTraceRecord) -> None:
        """輸入前提：`entry` 必須為 `ExecutionTraceRecord` 實例。核心轉換與 I/O：對 CLI `args`、`error_detail` 與 `runtime_snapshot` 全面脫敏並編碼 `profiler_tree`，寫入當日 `perf` JSONL 並按日觸發過期清理；I/O 異常 fail-open 吞沒。回傳保證與拋錯條件：回傳 `None`；僅當 `entry` 型別錯誤時拋出 `ValueError`。"""
        if not isinstance(entry, ExecutionTraceRecord):
            raise ValueError(f"FlightLogRouter.record_perf requires ExecutionTraceRecord, got {entry!r}")
        if not self._enabled:
            return
        eff_date = _extract_date_from_ts(entry.ts_utc)
        redacted_args = list(redact_cli_args(entry.args, flag_spec=self._redaction_spec))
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
        self._append_dated_jsonl("perf", eff_date, lambda: self.perf_log_path(date_str=eff_date), payload)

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
