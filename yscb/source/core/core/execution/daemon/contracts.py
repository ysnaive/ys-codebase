"""職責:守護進程控制負載、狀態快照、在途條目與剖析/脫敏純函式;不管事件迴圈與監視器。
信任:所有控制面與快照欄位皆經強型別驗證與唯讀凍結。
並發:純凍結資料物件與無狀態輔助函式,零共享可變狀態。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence

from core.execution.lifecycle import ContainerState
from core.execution.runtime import (
    CORE_MODULE_ID,
    ConfigViewPort,
    VfsEchoGuardPort,
    WorkerProcessSnapshot,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorDetail, YscbError
from core.foundation.observability import clamp_positive_sec
from core.foundation.primitives import clamp_wait_sec
from core.foundation.json_strict import JsonObject, clone_strict_json_object
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    TaskId,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_frozenset,
    require_typed_tuple,
)
from core.foundation.profiler import FlightLogConfig, redact_sensitive_value

READONLY_CORE_RPC_TASKS: Final[frozenset[str]] = frozenset(
    {
        "core.status",
        "core.doctor",
        "core.tasks.list",
        "core.config.list",
        "core.config.get",
        "core.config.inspect",
        "core.schema.inspect",
        "core.contributes.list",
        "core.contributes.check",
        "core.contributes.inspect",
        "core.uri.list",
        "core.uri.resolve",
        "core.uri.to_uri",
        "core.uri.check",
        "core.space.list",
        "core.space.status",
        "core.space.status_batch",
        "core.space.files",
        "core.space.files_batch",
        "core.space.diff",
        "core.space.diff_batch",
        "core.space.resolve_uri",
        "core.space.resolve_uris",
        "core.space.match_spaces",
        "core.space.scan",
        "core.space.scan_batch",
        "core.fs.spaces",
        "core.fs.match",
        "core.fs.ls",
        "core.fs.hash",
        "core.fs.status",
        "core.fs.diff",
        "core.fs.scan",
        "core.daemon.status",
        "core.env.list",
        "core.env.check",
        "core.gitignore.status",
        "core.file_lock.status",
    }
)


def _freeze_json_object_tuple(raw: object, *, label: str) -> tuple[JsonObject, ...]:
    """入序列->校驗並深度複製為唯讀JsonObject元組->回元組或拋錯"""
    if isinstance(raw, (str, bytes, bytearray, memoryview)) or not isinstance(raw, Sequence):
        raise ValueError(f"{label} must be a Sequence of JsonObject, got {raw!r}")
    return tuple(
        MappingProxyType(clone_strict_json_object(item, label=f"{label}[{idx}]"))
        for idx, item in enumerate(raw)
    )


def in_flight_sort_key(row: JsonObject) -> tuple[int, str]:
    """入在途任務字典->按耗時降序與call_id升序鍵值->回二元組"""
    raw_ms = row.get("elapsed_ms", 0)
    ms_val = raw_ms if type(raw_ms) is int else 0
    return (-ms_val, str(row.get("call_id", "")))


@dataclass(slots=True)
class ActiveRpcEntry:
    """受_cond護之在途RPC呼叫即時執行態"""

    call_id: str
    trace_id: str
    task_id: str
    priority: str
    started_at: float
    stage: str = "admitting"


@dataclass(frozen=True, slots=True)
class DaemonStatusSnapshot:
    """守護狀態/計數/工作者/剖析與即時執行現場凍結快照,映射唯讀"""

    state: ContainerState
    pid: int
    boot_id: str
    port: int
    uptime_sec: float
    idle_ttl_remaining_sec: Optional[float]
    active_foreground_calls: int
    tasks_handled: int
    active_tier1_workers: tuple[WorkerProcessSnapshot, ...]
    degraded_modules: tuple[str, ...] = ()
    background_error_count: int = 0
    profiler_summary: JsonObject = field(default_factory=dict)
    recent_background_errors: tuple[JsonObject, ...] = ()
    in_flight_tasks: tuple[JsonObject, ...] = ()
    active_locks: tuple[JsonObject, ...] = ()
    quiesce_state: JsonObject = field(default_factory=dict)
    daemon_rss_mb: float = 0.0
    total_in_flight_tasks: int = 0
    active_background_turns: int = 0
    queued_background_events: int = 0
    periodic_schedules: tuple[JsonObject, ...] = ()

    def __post_init__(self) -> None:
        """入self->驗非負int/夾限/tuple凍結摘要、背景錯誤與執行現場->回None/拋錯"""
        if not isinstance(self.state, ContainerState):
            raise ValueError(f"DaemonStatusSnapshot.state must be ContainerState, got {self.state!r}")
        for iv, nm, mx in (
            (self.pid, "pid", None),
            (self.port, "port", 65535),
            (self.active_foreground_calls, "active_foreground_calls", None),
            (self.tasks_handled, "tasks_handled", None),
            (self.background_error_count, "background_error_count", None),
            (self.total_in_flight_tasks, "total_in_flight_tasks", None),
            (self.active_background_turns, "active_background_turns", None),
            (self.queued_background_events, "queued_background_events", None),
        ):
            require_pure_int(iv, f"DaemonStatusSnapshot.{nm}", min_val=0, max_val=mx)
        object.__setattr__(self, "uptime_sec", clamp_wait_sec(self.uptime_sec, allow_inf=False, allow_none=False, label="uptime_sec"))
        object.__setattr__(self, "daemon_rss_mb", clamp_wait_sec(self.daemon_rss_mb, allow_inf=False, allow_none=False, label="daemon_rss_mb"))
        if self.idle_ttl_remaining_sec is not None:
            object.__setattr__(self, "idle_ttl_remaining_sec", clamp_wait_sec(self.idle_ttl_remaining_sec, allow_inf=False, label="idle_ttl_remaining_sec"))
        require_pure_str(self.boot_id, "DaemonStatusSnapshot.boot_id")
        object.__setattr__(self, "active_tier1_workers", require_typed_tuple(self.active_tier1_workers, WorkerProcessSnapshot, "active_tier1_workers"))
        object.__setattr__(self, "degraded_modules", require_typed_tuple(self.degraded_modules, str, "degraded_modules"))
        cloned_summary = clone_strict_json_object(self.profiler_summary, label="DaemonStatusSnapshot.profiler_summary")
        object.__setattr__(self, "profiler_summary", MappingProxyType(cloned_summary))
        object.__setattr__(
            self,
            "recent_background_errors",
            _freeze_json_object_tuple(self.recent_background_errors, label="DaemonStatusSnapshot.recent_background_errors"),
        )
        object.__setattr__(
            self,
            "in_flight_tasks",
            _freeze_json_object_tuple(self.in_flight_tasks, label="DaemonStatusSnapshot.in_flight_tasks"),
        )
        object.__setattr__(
            self,
            "active_locks",
            _freeze_json_object_tuple(self.active_locks, label="DaemonStatusSnapshot.active_locks"),
        )
        cloned_quiesce = clone_strict_json_object(self.quiesce_state, label="DaemonStatusSnapshot.quiesce_state")
        object.__setattr__(self, "quiesce_state", MappingProxyType(cloned_quiesce))
        object.__setattr__(
            self,
            "periodic_schedules",
            _freeze_json_object_tuple(self.periodic_schedules, label="DaemonStatusSnapshot.periodic_schedules"),
        )


@dataclass(frozen=True, slots=True)
class DaemonQuiesceControl:
    """全域靜默租約與排水秒數之凍結控制負載"""

    lease_sec: float = 10.0
    drain_timeout_sec: float = 3.0

    def __post_init__(self) -> None:
        """入self->夾限租約與排水正float->回None/拋錯"""
        object.__setattr__(self, "lease_sec", clamp_positive_sec(self.lease_sec, allow_inf=False, label="lease_sec"))
        object.__setattr__(self, "drain_timeout_sec", clamp_positive_sec(self.drain_timeout_sec, allow_inf=False, label="drain_timeout_sec"))


@dataclass(frozen=True, slots=True)
class DaemonResumeControl:
    """解除全域靜默與選填epoch之凍結負載"""

    expected_epoch: Optional[int] = None

    def __post_init__(self) -> None:
        """入self->非空驗expected_epoch非負int->回None/拋錯"""
        if self.expected_epoch is not None:
            require_pure_int(self.expected_epoch, "DaemonResumeControl.expected_epoch", min_val=0)


@dataclass(frozen=True, slots=True)
class DaemonReloadControl:
    """請求重載指定或全量模組之凍結負載"""

    modules: tuple[ModuleId, ...] = ()

    def __post_init__(self) -> None:
        """入self->驗轉ModuleId之tuple->回None/拋錯"""
        object.__setattr__(self, "modules", require_typed_tuple(self.modules, ModuleId, "DaemonReloadControl.modules"))


@dataclass(frozen=True, slots=True)
class DaemonStopControl:
    """請求守護安全停機之凍結負載"""

    force: bool = False

    def __post_init__(self) -> None:
        """入self->驗force純bool->回None/拋錯"""
        require_pure_bool(self.force, "DaemonStopControl.force")


@dataclass(frozen=True, slots=True)
class DaemonWatcherConfig:
    """監視根/防抖輪詢秒/echo_guard/任務/忽略目錄之凍結組態"""

    echo_guard: Optional[VfsEchoGuardPort] = None
    space_watch_roots: tuple[HostPath, ...] = ()
    config_watch_roots: tuple[HostPath, ...] = ()
    on_space_changed_task: Optional[TaskId] = None
    on_config_changed_task: Optional[TaskId] = None
    watcher_debounce_sec: float = 0.5
    poll_interval_sec: Optional[float] = None
    space_ignored_dir_names: frozenset[str] = frozenset()
    space_dir_pruner: Optional[Callable[[str], bool]] = None
    enable_offline_boot_catchup: bool = False

    def __post_init__(self) -> None:
        """入self->驗HostPath元組/TaskId/正float/忽略目錄集->回None/拋錯"""
        object.__setattr__(self, "space_watch_roots", require_typed_tuple(self.space_watch_roots, HostPath, "space_watch_roots"))
        object.__setattr__(self, "config_watch_roots", require_typed_tuple(self.config_watch_roots, HostPath, "config_watch_roots"))
        for tv, lb in ((self.on_space_changed_task, "on_space_changed_task"), (self.on_config_changed_task, "on_config_changed_task")):
            if tv is not None and not isinstance(tv, TaskId):
                raise ValueError(f"{lb} must be TaskId or None.")
        object.__setattr__(self, "watcher_debounce_sec", clamp_positive_sec(self.watcher_debounce_sec, allow_inf=False, label="watcher_debounce_sec"))
        if self.poll_interval_sec is not None:
            object.__setattr__(self, "poll_interval_sec", clamp_positive_sec(self.poll_interval_sec, allow_inf=False, label="poll_interval_sec"))
        object.__setattr__(
            self,
            "space_ignored_dir_names",
            require_typed_frozenset(self.space_ignored_dir_names, str, "space_ignored_dir_names"),
        )
        if self.space_dir_pruner is not None and not callable(self.space_dir_pruner):
            raise ValueError("space_dir_pruner must be callable or None.")
        require_pure_bool(self.enable_offline_boot_catchup, "enable_offline_boot_catchup")

    def effective_poll_interval_sec(self) -> float:
        """入self->取覆寫或預設防抖夾限[1.0,2.0]->回float"""
        if self.poll_interval_sec is not None:
            return max(0.02, self.poll_interval_sec)
        return max(1.0, min(2.0, self.watcher_debounce_sec))


def now_utc_and_epoch_ms() -> tuple[str, int]:
    """入()->取UTC字串與毫秒時戳->回(str,int)"""
    now_dt = datetime.now(timezone.utc)
    return (now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), int(now_dt.timestamp() * 1000))


def redact_error_detail(err: ErrorDetail) -> JsonObject:
    """入ErrorDetail->編碼脫敏並凍結為唯讀JsonObject->回JsonObject"""
    try:
        encoded = DataclassCodec.encode_object(err)
        redacted = redact_sensitive_value(encoded)
        if isinstance(redacted, Mapping):
            return MappingProxyType(clone_strict_json_object(redacted, label="recent_background_error"))
    except (YscbError, ValueError, TypeError):
        pass
    return MappingProxyType({"code": err.code.value, "message": str(redact_sensitive_value(err.message))})


def build_daemon_flight_config(
    config_view: Optional[ConfigViewPort],
    *,
    force_ignore_sandbox: bool = False,
) -> FlightLogConfig:
    """入cfg/旗標->安全解碼組態->回FlightLogConfig"""
    cfg = FlightLogConfig()
    if config_view is not None:
        try:
            raw_obs = config_view.get_module_value(CORE_MODULE_ID, "observability", None)
        except (Exception, SystemExit, GeneratorExit):
            raw_obs = None
        if isinstance(raw_obs, Mapping):
            try:
                cfg = DataclassCodec.decode(FlightLogConfig, raw_obs)
            except (ValueError, TypeError, KeyError, YscbError):
                cfg = FlightLogConfig()
    if force_ignore_sandbox:
        return replace(cfg, enabled=True, respect_sandbox=False)
    return cfg
