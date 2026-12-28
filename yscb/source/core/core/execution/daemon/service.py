"""職責:實作WorkspaceDaemon監督迴圈/背景觸發/單飛拉起,委派RuntimeDispatcher
信任:RPC/JSON/路徑經Codec與禁symlink校驗
並發:_cond統一協調狀態與停機,檔案鎖置外
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import threading
import time
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence
import uuid

from core.execution.daemon.spawn_probe import (
    bind_daemon_pid,
    mark_clean_exit,
)
from core.execution.lifecycle import ContainerState
from core.execution.rpc import (
    DAEMON_ENDPOINT_FILENAME, DAEMON_SUBDIR, FrameKind, InboundCallHandler,
    RpcServerListener, build_daemon_endpoint_dict,
)
from core.execution.runtime import (
    CONFIG_CHANGED_EVENT_ID, CORE_MODULE_ID, INSTALLER_LOCK_FILENAME, LOCKS_SUBDIR, MODULES_DIRNAME,
    CallPropagationContext, ConfigViewPort, DaemonRpcInvokeReply, DeferredBackgroundSubscriberBatch, ExecutionPriority,
    InvocationCorrelationContext, InvokeRequest, RuntimeDispatcher, TaskRouteSpec, VfsEchoGuardPort, WorkerProcessSnapshot,
    active_invocation_correlation_scope,
)
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES, FileLock, PollingDirectoryWatcher, atomic_write_json, has_symlink_raw_path,
    is_atomic_staging_filename, is_symlink_or_reparse, read_json_dict, read_nofollow_regular_bytes,
    resolve_contained_subpath, silent_unlink_contained, try_acquire_contained_lock,
    try_resolve_contained_subpath, walk_nonsymlink_dir_tree,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, LogLevel, clamp_positive_sec, clamp_wait_sec, ms_to_safe_sec
from core.foundation.primitives import (
    IS_WINDOWS, MAX_SAFE_WAIT_SEC, HostPath, JsonObject, ModuleId, MutableJsonObject, TaskId,
    clone_strict_json_object, require_non_none, require_pure_bool, require_pure_int, require_pure_str,
    require_typed_frozenset, require_typed_tuple, safe_real_to_float, strict_parse_json_object,
)
from core.foundation.proc import SignalWakeupGuard, read_flight_log_env
from core.foundation.profiler import (
    DaemonLogRecord,
    ExecutionTraceRecord,
    FlightLogConfig,
    FlightLogRouter,
    redact_sensitive_value,
    ProfilerRingBuffer,
    ProfilerSession,
    read_process_rss_kb,
)

DaemonRunState = ContainerState
_DAEMON_LOCK_FILENAME: str = "daemon.lock"
_PERIODIC_STATE_FILENAME: Final[str] = "periodic_state.json"
_OFFLINE_SYNC_FP_FILENAME: Final[str] = "offline_sync_fp.json"
_MAX_OFFLINE_FP_FILE_BYTES: Final[int] = 262144
_RECENT_BG_ERRORS_MAXLEN: Final[int] = 16
_MAX_IN_FLIGHT_TASKS_SNAPSHOT: Final[int] = 64
_WATCHER_FG_YIELD_MAX_SEC: Final[float] = 5.0
_WORKER_MEM_SWEEP_INTERVAL_SEC: Final[float] = 30.0


def _freeze_json_object_tuple(raw: object, *, label: str) -> tuple[JsonObject, ...]:
    """入序列->校驗並深度複製為唯讀JsonObject元組->回元組或拋錯"""
    if isinstance(raw, (str, bytes, bytearray, memoryview)) or not isinstance(raw, Sequence):
        raise ValueError(f"{label} must be a Sequence of JsonObject, got {raw!r}")
    return tuple(
        MappingProxyType(clone_strict_json_object(item, label=f"{label}[{idx}]"))
        for idx, item in enumerate(raw)
    )


def _in_flight_sort_key(row: JsonObject) -> tuple[int, str]:
    """入在途任務字典->按耗時降序與call_id升序鍵值->回二元組"""
    raw_ms = row.get("elapsed_ms", 0)
    ms_val = raw_ms if type(raw_ms) is int else 0
    return (-ms_val, str(row.get("call_id", "")))


_READONLY_CORE_RPC_TASKS: Final[frozenset[str]] = frozenset(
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
        "core.space.files",
        "core.space.diff",
        "core.space.resolve_uri",
        "core.space.resolve_uris",
        "core.space.match_spaces",
        "core.space.scan",
        "core.fs.spaces",
        "core.fs.match",
        "core.fs.ls",
        "core.fs.hash",
        "core.fs.status",
        "core.fs.diff",
        "core.fs.scan",
        "core.compile_contracts",
        "core.daemon.status",
        "core.env.list",
        "core.env.check",
        "core.gitignore.status",
        "core.file_lock.status",
    }
)


@dataclass(slots=True)
class _ActiveRpcEntry:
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


@dataclass(frozen=True, slots=True)
class _DirtyBatch:
    """單趟排空之全量旗標與四類髒路徑frozenset"""
    reload_all: bool = False
    reload_modules: frozenset[ModuleId] = frozenset()
    module_paths: frozenset[HostPath] = frozenset()
    config_paths: frozenset[HostPath] = frozenset()
    notify_config_paths: frozenset[HostPath] = frozenset()
    space_paths: frozenset[HostPath] = frozenset()

    @property
    def has_any(self) -> bool:
        """入self->判任一旗標或frozenset非空->回bool"""
        return bool(self.reload_all or self.reload_modules or self.module_paths or self.config_paths or self.notify_config_paths or self.space_paths)


class _DirtyPathsAccumulator:
    """獨立Lock護髒路徑累積器,解耦監視與主鎖"""

    __slots__ = ("_lock", "_reload_all", "_reload_modules", "_module_paths", "_config_paths", "_notify_config_paths", "_space_paths")

    def __init__(self) -> None:
        """入self->建Lock/全量旗標/四類set->回None"""
        self._lock, self._reload_all = threading.Lock(), False
        self._reload_modules: set[ModuleId] = set()
        self._module_paths: set[HostPath] = set()
        self._config_paths: set[HostPath] = set()
        self._notify_config_paths: set[HostPath] = set()
        self._space_paths: set[HostPath] = set()

    @property
    def has_pending(self) -> bool:
        """入self->加鎖判待處理重載或路徑->回bool"""
        with self._lock:
            return bool(self._reload_all or self._reload_modules or self._module_paths or self._config_paths or self._notify_config_paths or self._space_paths)

    def add_reload(self, modules: frozenset[ModuleId]) -> None:
        """入modules->加鎖併入或空集標全量->回None"""
        with self._lock:
            if modules:
                self._reload_modules.update(modules)
            else:
                self._reload_all = True

    def add_paths(self, kind: str, paths: frozenset[HostPath]) -> None:
        """入kind/paths->非空加鎖併入set->回None"""
        if not paths:
            return
        with self._lock:
            {"module": self._module_paths, "config": self._config_paths, "notify_config": self._notify_config_paths, "space": self._space_paths}[kind].update(paths)

    def drain(self, *, modules_only: bool = False) -> _DirtyBatch:
        """入modules_only->加鎖取快照清set->回_DirtyBatch"""
        with self._lock:
            batch = _DirtyBatch(
                reload_all=self._reload_all, reload_modules=frozenset(self._reload_modules), module_paths=frozenset(self._module_paths),
                config_paths=frozenset() if modules_only else frozenset(self._config_paths),
                notify_config_paths=frozenset() if modules_only else frozenset(self._notify_config_paths),
                space_paths=frozenset() if modules_only else frozenset(self._space_paths),
            )
            self._reload_all = False
            self._reload_modules.clear()
            self._module_paths.clear()
            if not modules_only:
                self._config_paths.clear()
                self._notify_config_paths.clear()
                self._space_paths.clear()
            return batch

    def drain_config_paths(self) -> frozenset[HostPath]:
        """入self->加鎖排空_config_paths->回frozenset"""
        with self._lock:
            cfg = frozenset(self._config_paths)
            self._config_paths.clear()
            return cfg

    def drain_notify_config_paths(self) -> frozenset[HostPath]:
        """入self->加鎖排空_notify_config_paths->回frozenset"""
        with self._lock:
            ncfg = frozenset(self._notify_config_paths)
            self._notify_config_paths.clear()
            return ncfg

    def clear_all_modules(self) -> None:
        """入self->加鎖清全量旗標與模組set->回None"""
        with self._lock:
            self._reload_all = False
            self._reload_modules.clear()
            self._module_paths.clear()

    def prune_modules(self, mods: frozenset[ModuleId], mods_root: Optional[Path]) -> None:
        """入mods/root->加鎖剔匹配模組與路徑->回None"""
        if not mods:
            return
        with self._lock:
            self._reload_modules.difference_update(mods)
            if mods_root is not None:
                self._module_paths = {p for p in self._module_paths if _extract_module_id_under(p, mods_root) not in mods}

    def has_explicit_core_reload(self) -> bool:
        """入self->加鎖判_reload_modules含core->回bool"""
        with self._lock:
            return CORE_MODULE_ID in self._reload_modules


def _normalize_idle_ttl_sec(ttl_sec: Optional[float]) -> Optional[float]:
    """入ttl->拒NaN將非正或inf轉None夾限->回float|None"""
    if ttl_sec is None:
        return None
    f_val = safe_real_to_float(ttl_sec, label="ttl_sec")
    if math.isnan(f_val):
        raise ValueError(f"IdleTtlMonitor ttl_sec must be a real number or None, got {ttl_sec!r}")
    return None if (f_val <= 0.0 or math.isinf(f_val)) else min(MAX_SAFE_WAIT_SEC, f_val)


class IdleTtlMonitor:
    """前景活動單調時鐘計時器,Lock護_last_activity"""

    def __init__(self, ttl_sec: Optional[float]) -> None:
        """入ttl->正規化記初始monotonic->回None/拋錯"""
        self._ttl_sec = _normalize_idle_ttl_sec(ttl_sec)
        self._lock = threading.Lock()
        self._last_activity = time.monotonic()

    @property
    def ttl_sec(self) -> Optional[float]:
        """入self->讀_ttl_sec->回float|None"""
        return self._ttl_sec

    def record_external_activity(self) -> None:
        """入self->加鎖刷_last_activity->回None"""
        with self._lock:
            self._last_activity = time.monotonic()

    def remaining_sec(self) -> Optional[float]:
        """入self->算單調時鐘非負剩餘秒->回float|None"""
        if self._ttl_sec is None:
            return None
        with self._lock:
            elapsed = time.monotonic() - self._last_activity
        return max(0.0, self._ttl_sec - elapsed)

    def is_expired(self) -> bool:
        """入self->判啟用計時且剩餘歸零->回bool"""
        rem = self.remaining_sec()
        return rem is not None and rem <= 0.0


class PeriodicTriggerLoop:
    """組態閘控fixed-delay排程器,Condition護休眠排水與獨立鎖落盤UTC基準"""

    def __init__(
        self, *, dispatcher: RuntimeDispatcher, config_view: Optional[ConfigViewPort],
        can_run_background: Callable[[], bool], execute_periodic_task: Callable[[TaskId], None],
        can_run_task: Optional[Callable[[TaskId], bool]] = None, on_error: Optional[Callable[[ErrorDetail], None]] = None,
        state_path: Optional[HostPath] = None,
    ) -> None:
        """入dispatcher/cfg/回呼/state_path->建_cond/_persist_lock/到期dict/在途set->回None"""
        if state_path is not None and not isinstance(state_path, HostPath):
            raise ValueError(f"PeriodicTriggerLoop.state_path must be HostPath or None, got {state_path!r}")
        self._dispatcher, self._config_view = dispatcher, config_view
        self._can_run_bg, self._can_run_task, self._exec_periodic, self._on_error = can_run_background, can_run_task, execute_periodic_task, on_error
        self._state_path = state_path
        self._persist_lock = threading.Lock()
        self._cond = threading.Condition()
        self._wake_seq, self._stopped, self._starting = 0, True, False
        self._next_due: dict[TaskId, float] = {}
        self._last_base: dict[TaskId, float] = {}
        self._last_done_utc: dict[TaskId, float] = {}
        self._in_flight: set[TaskId] = set()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """入self->冪等算排程啟執行緒->回None/拋錯"""
        with self._cond:
            if (self._thread is not None and self._thread.is_alive()) or self._starting:
                return
            self._stopped, self._starting = False, True
        try:
            self.refresh_schedules()
        except BaseException:
            with self._cond:
                self._starting = False
            raise
        with self._cond:
            self._starting = False
            if self._stopped or (self._thread is not None and self._thread.is_alive()):
                return
            t = threading.Thread(target=self._loop, name="yscb-periodic-loop", daemon=True)
            try:
                t.start()
            except BaseException:
                self._stopped, self._thread = True, None
                raise
            self._thread = t

    def refresh_schedules(self) -> None:
        """入self->鎖外載入持久化UTC基準與路由重算_next_due喚醒->回None"""
        now, now_utc = time.monotonic(), time.time()
        specs = self._dispatcher.list_route_specs()
        persisted_utc = self._load_persisted_state()
        with self._cond:
            seen_ids: set[TaskId] = set()
            for spec in specs:
                if spec.periodic is None:
                    continue
                seen_ids.add(spec.task_id)
                persisted_ts = persisted_utc.get(spec.task_id)
                if persisted_ts is not None:
                    prev_ts = self._last_done_utc.get(spec.task_id)
                    if prev_ts is None or persisted_ts > prev_ts:
                        self._last_done_utc[spec.task_id] = persisted_ts
                enabled, interval = self._resolve_periodic_config(spec)
                if not enabled:
                    self._next_due.pop(spec.task_id, None)
                    self._last_base.pop(spec.task_id, None)
                elif spec.task_id not in self._in_flight:
                    base = self._last_base.get(spec.task_id)
                    if base is not None:
                        self._next_due[spec.task_id] = max(now, base + interval)
                    else:
                        last_done_utc = persisted_utc.get(spec.task_id)
                        if last_done_utc is None or last_done_utc > now_utc + 1.0:
                            self._next_due[spec.task_id] = now
                        else:
                            remaining = (last_done_utc + interval) - now_utc
                            if remaining > 0.0:
                                clamped_rem = min(interval, remaining)
                                self._next_due[spec.task_id] = now + clamped_rem
                                self._last_base[spec.task_id] = now - (interval - clamped_rem)
                            else:
                                self._next_due[spec.task_id] = now
            for stale_tid in tuple(self._next_due.keys() | self._last_base.keys() | self._last_done_utc.keys()):
                if stale_tid not in seen_ids:
                    self._next_due.pop(stale_tid, None)
                    self._last_base.pop(stale_tid, None)
                    self._last_done_utc.pop(stale_tid, None)
            self._wake_seq += 1
            self._cond.notify_all()

    def snapshot_schedules(self) -> tuple[JsonObject, ...]:
        """入self->無磁碟I/O彙整全部@periodic排程狀態並依task_id升冪排序->回tuple[JsonObject,...]"""
        specs = [s for s in self._dispatcher.list_route_specs() if s.periodic is not None]
        if not specs:
            return ()
        resolved: list[tuple[TaskId, bool, float]] = []
        for spec in specs:
            enabled, interval = self._resolve_periodic_config(spec)
            resolved.append((spec.task_id, enabled, interval))
        resolved.sort(key=lambda item: str(item[0]))
        with self._cond:
            now = time.monotonic()
            in_flight_copy = frozenset(self._in_flight)
            next_due_copy = dict(self._next_due)
            last_done_copy = dict(self._last_done_utc)
        rows: list[JsonObject] = []
        for tid, enabled, interval in resolved:
            is_in_flight = tid in in_flight_copy
            done_utc = last_done_copy.get(tid)
            due_at = next_due_copy.get(tid)
            next_due_in: Optional[float] = (
                round(max(0.0, due_at - now), 3)
                if (enabled and not is_in_flight and due_at is not None)
                else None
            )
            rows.append(
                {
                    "task_id": str(tid),
                    "enabled": enabled,
                    "interval_sec": round(interval, 3),
                    "in_flight": is_in_flight,
                    "last_completed_utc_ms": int(done_utc * 1000.0) if done_utc is not None else None,
                    "next_due_in_sec": next_due_in,
                }
            )
        return tuple(rows)

    def has_long_period_task(self, idle_ttl_sec: float) -> bool:
        """入idle_ttl_sec->查是否存在已啟用且週期嚴格大於idle_ttl_sec之任務->回bool"""
        ttl_val = safe_real_to_float(idle_ttl_sec, label="idle_ttl_sec")
        if math.isnan(ttl_val) or ttl_val <= 0.0 or math.isinf(ttl_val):
            return False
        for spec in self._dispatcher.list_route_specs():
            if spec.periodic is None:
                continue
            enabled, interval = self._resolve_periodic_config(spec)
            if enabled and interval > ttl_val:
                return True
        return False

    def _load_persisted_state(self) -> dict[TaskId, float]:
        """入self->於_cond外持_persist_lock無連結讀取periodic_state.json(fail-open)->回dict"""
        if self._state_path is None:
            return {}
        with self._persist_lock:
            raw_path = str(self._state_path)
            if has_symlink_raw_path(raw_path) or is_symlink_or_reparse(raw_path):
                return {}
            raw_doc = read_json_dict(self._state_path)
            if raw_doc is None:
                return {}
            loaded: dict[TaskId, float] = {}
            for raw_tid, raw_ts in raw_doc.items():
                if type(raw_tid) is not str or isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
                    continue
                try:
                    tid = TaskId(raw_tid)
                    ts_val = safe_real_to_float(raw_ts)
                except ValueError:
                    continue
                if math.isfinite(ts_val) and ts_val > 0.0:
                    loaded[tid] = ts_val
            return loaded

    def _persist_task_done_utc(self, task_id: TaskId, done_utc: float) -> None:
        """入id/utc->於_cond外持_persist_lock原子寫入periodic_state.json(fail-open)->回None"""
        if self._state_path is None or not math.isfinite(done_utc) or done_utc <= 0.0:
            return
        with self._persist_lock:
            try:
                raw_path = str(self._state_path)
                if has_symlink_raw_path(raw_path) or is_symlink_or_reparse(raw_path):
                    return
                existing = read_json_dict(self._state_path)
                payload: MutableJsonObject = {}
                if existing is not None:
                    for raw_tid, raw_ts in existing.items():
                        if type(raw_tid) is not str or isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
                            continue
                        try:
                            norm_tid = str(TaskId(raw_tid))
                            ts_val = safe_real_to_float(raw_ts)
                        except ValueError:
                            continue
                        if math.isfinite(ts_val) and ts_val > 0.0:
                            payload[norm_tid] = ts_val
                payload[str(task_id)] = done_utc
                atomic_write_json(self._state_path, payload)
            except (OSError, ValueError, YscbError):
                return

    def wake(self) -> None:
        """入self->加鎖增_wake_seq並notify_all->回None"""
        with self._cond:
            self._wake_seq += 1
            self._cond.notify_all()

    def stop(self, *, drain_timeout_sec: float = 3.0) -> None:
        """入逾時秒->標停止join並限時等_in_flight->回None"""
        safe_drain = clamp_wait_sec(drain_timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="drain_timeout_sec")
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
            t, self._thread = self._thread, None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        deadline = time.monotonic() + safe_drain
        with self._cond:
            while self._in_flight and time.monotonic() < deadline:
                self._cond.wait(timeout=0.02)

    def _emit_error(self, message: str, *, source_task: Optional[str] = None) -> None:
        """入msg/任務->封裝BUSINESS_FAILURE交回呼->回None"""
        if self._on_error is not None:
            self._on_error(ErrorDetail(ErrorCode.BUSINESS_FAILURE, message, source_task=source_task))

    def _resolve_periodic_config(self, spec: TaskRouteSpec) -> tuple[bool, float]:
        """入spec->查組態開關與間隔夾限->回(bool,float)"""
        p = require_non_none(spec.periodic)
        mod_id = spec.task_id.module_id
        enabled = True if p.enabled_config_key is None else (self._config_view is not None and self._config_view.get_module_value(mod_id, p.enabled_config_key, False) is True)
        interval = clamp_positive_sec(p.default_interval_sec, min_sec=0.05, max_sec=604800.0, default_sec=60.0)
        if p.interval_config_key is not None and self._config_view is not None:
            raw_iv = self._config_view.get_module_value(mod_id, p.interval_config_key, interval)
            if not isinstance(raw_iv, bool) and isinstance(raw_iv, (int, float)) and math.isfinite(safe_real_to_float(raw_iv)) and safe_real_to_float(raw_iv) > 0.0:
                interval = clamp_positive_sec(raw_iv, min_sec=0.05, max_sec=604800.0, default_sec=interval)
        return (enabled, interval)

    def _loop(self) -> None:
        """入self->等到期開執行緒跑並隔離異常->回None"""
        while True:
            with self._cond:
                if self._stopped:
                    return
            try:
                due_list = self._wait_and_pop_due_specs()
            except (Exception, SystemExit, GeneratorExit) as exc:
                self._emit_error(f"Periodic scheduler poll failed: {safe_exception_summary(exc)}")
                time.sleep(0.05)
                continue
            for spec in due_list:
                try:
                    threading.Thread(target=self._run_periodic_once, args=(spec,), name=f"yscb-periodic-{spec.task_id}", daemon=True).start()
                except BaseException as exc:
                    with self._cond:
                        self._in_flight.discard(spec.task_id)
                        self._cond.notify_all()
                    if not isinstance(exc, Exception):
                        raise
                    self._emit_error(f"Periodic thread spawn failed for '{spec.task_id}': {safe_exception_summary(exc)}", source_task=str(spec.task_id))

    def _wait_and_pop_due_specs(self) -> list[TaskRouteSpec]:
        """入self->核序號休眠或彈到期入_in_flight->回list"""
        with self._cond:
            snap_seq = self._wake_seq
        runnable = (
            {s.task_id: s for s in self._dispatcher.list_route_specs() if s.periodic is not None and (self._can_run_task is None or self._can_run_task(s.task_id)) and self._resolve_periodic_config(s)[0]}
            if self._can_run_bg() else {}
        )
        with self._cond:
            if self._stopped or self._wake_seq != snap_seq:
                return []
            eligible_dues = [due_at for tid, due_at in self._next_due.items() if tid in runnable and tid not in self._in_flight]
            if not eligible_dues:
                self._cond.wait(timeout=3600.0 if self._next_due else None)
                return []
            now = time.monotonic()
            wait_sec = min(eligible_dues) - now
            if wait_sec > 0:
                self._cond.wait(timeout=min(wait_sec, 3600.0))
                return []
            due_specs: list[TaskRouteSpec] = []
            for tid, due_at in list(self._next_due.items()):
                if now >= due_at and tid not in self._in_flight and tid in runnable:
                    self._next_due.pop(tid, None)
                    self._in_flight.add(tid)
                    due_specs.append(runnable[tid])
            return due_specs

    def _run_periodic_once(self, spec: TaskRouteSpec) -> None:
        """入spec->跑回呼、鎖外原子落盤UTC並fixed-delay重算_next_due->回None"""
        try:
            self._exec_periodic(spec.task_id)
        except (Exception, SystemExit, GeneratorExit) as exc:
            self._emit_error(f"Periodic task '{spec.task_id}' raised: {safe_exception_summary(exc)}", source_task=str(spec.task_id))
        finally:
            done_utc = time.time()
            self._persist_task_done_utc(spec.task_id, done_utc)
            while True:
                with self._cond:
                    snap_seq = self._wake_seq
                try:
                    latest = next((s for s in self._dispatcher.list_route_specs() if s.task_id == spec.task_id and s.periodic is not None), None)
                    enabled, interval = (False, 0.0) if latest is None else self._resolve_periodic_config(latest)
                except (Exception, SystemExit, GeneratorExit) as exc:
                    self._emit_error(f"Post-periodic schedule refresh failed for '{spec.task_id}': {safe_exception_summary(exc)}", source_task=str(spec.task_id))
                    p = spec.periodic
                    enabled, interval = (False, 0.0) if p is None else (p.enabled_config_key is None, clamp_positive_sec(p.default_interval_sec, min_sec=0.05, max_sec=604800.0, default_sec=60.0))
                with self._cond:
                    if self._wake_seq != snap_seq:
                        continue
                    self._in_flight.discard(spec.task_id)
                    if math.isfinite(done_utc) and done_utc > 0.0:
                        self._last_done_utc[spec.task_id] = done_utc
                    done_now = time.monotonic()
                    if enabled and not self._stopped:
                        self._last_base[spec.task_id], self._next_due[spec.task_id] = done_now, done_now + interval
                    else:
                        self._next_due.pop(spec.task_id, None)
                        self._last_base.pop(spec.task_id, None)
                    self._wake_seq += 1
                    self._cond.notify_all()
                    break


def _extract_module_id_under(p: HostPath, mods_root: Optional[Path]) -> Optional[ModuleId]:
    """入path/root->取首層非隱藏目錄轉ID->回ModuleId|None"""
    if mods_root is None:
        return None
    try:
        rel = p.path.relative_to(mods_root)
    except ValueError:
        return None
    if not rel.parts or rel.parts[0].startswith("."):
        return None
    try:
        return ModuleId(rel.parts[0])
    except ValueError:
        return None


def _now_utc_and_epoch_ms() -> tuple[str, int]:
    """入()->取UTC字串與毫秒時戳->回(str,int)"""
    now_dt = datetime.now(timezone.utc)
    return (now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), int(now_dt.timestamp() * 1000))


def _redact_error_detail(err: ErrorDetail) -> JsonObject:
    """入ErrorDetail->編碼脫敏並凍結為唯讀JsonObject->回JsonObject"""
    try:
        encoded = DataclassCodec.encode_object(err)
        redacted = redact_sensitive_value(encoded)
        if isinstance(redacted, Mapping):
            return MappingProxyType(clone_strict_json_object(redacted, label="recent_background_error"))
    except (YscbError, ValueError, TypeError):
        pass
    return MappingProxyType({"code": err.code.value, "message": str(redact_sensitive_value(err.message))})


def _build_daemon_flight_config(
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


def _canonical_core_manifest_digest(raw: bytes) -> bytes:
    """入manifest原始bytes->正規化預設欄位算SHA-256防回滾誤報->回bytes"""
    try:
        doc = dict(strict_parse_json_object(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError):
        return hashlib.sha256(raw).digest()
    if doc.get("schema_version") == 2:
        doc.pop("schema_version", None)
    if doc.get("dependencies") == {}:
        doc.pop("dependencies", None)
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")).digest()


_CORE_TREE_RACY_WINDOW_NS: Final[int] = 1_000_000_000


def _scan_core_module_tree(
    workspace_root: HostPath,
    *,
    stat_cache: Optional[dict[str, tuple[int, int, int, int, bytes]]] = None,
) -> dict[str, bytes]:
    """入root與可選stat快取->禁symlink走訪並重用未異動檔案之SHA-256純記憶體快照->回dict"""
    core_hp = try_resolve_contained_subpath(workspace_root, MODULES_DIRNAME, str(CORE_MODULE_ID))
    if core_hp is None or not os.path.isdir(str(core_hp)):
        if stat_cache is not None:
            stat_cache.clear()
        return {}
    core_root_str = str(core_hp)
    snap: dict[str, bytes] = {}
    next_cache: dict[str, tuple[int, int, int, int, bytes]] = {}
    now_ns = time.time_ns()
    for cur_dir, entries in walk_nonsymlink_dir_tree(core_root_str):
        for ent in sorted(entries, key=lambda e: e.name):
            if ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ent.name) or ent.name.endswith(".pyc"):
                continue
            try:
                if ent.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ent.path)) or not ent.is_file(follow_symlinks=False):
                    continue
                st = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            rel_key = os.path.relpath(os.path.join(cur_dir, ent.name), core_root_str).replace("\\", "/")
            if (
                stat_cache is not None
                and rel_key != "manifest.json"
                and (now_ns - st.st_mtime_ns) >= _CORE_TREE_RACY_WINDOW_NS
            ):
                cached = stat_cache.get(rel_key)
                if (
                    cached is not None
                    and cached[0] == st.st_size
                    and cached[1] == st.st_mtime_ns
                    and cached[2] == st.st_ctime_ns
                    and cached[3] == st.st_ino
                ):
                    snap[rel_key] = cached[4]
                    next_cache[rel_key] = cached
                    continue
            try:
                raw = read_nofollow_regular_bytes(ent.path)
            except OSError:
                continue
            if raw is None:
                continue
            digest = _canonical_core_manifest_digest(raw) if rel_key == "manifest.json" else hashlib.sha256(raw).digest()
            snap[rel_key] = digest
            next_cache[rel_key] = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, digest)
    if stat_cache is not None:
        stat_cache.clear()
        stat_cache.update(next_cache)
    return snap


class WorkspaceDaemon(InboundCallHandler):
    """每專案守護外殼,單一_cond協調RPC/監視/靜默/安全停機"""

    def __init__(
        self, *, workspace_root: HostPath, cache_dir: HostPath, dispatcher: RuntimeDispatcher,
        config_view: Optional[ConfigViewPort] = None, watch_config: DaemonWatcherConfig = DaemonWatcherConfig(),
        flight_log_router: Optional[FlightLogRouter] = None, daemon_boot_id: str = "",
    ) -> None:
        """入root/cache/dispatcher->建鎖與監視取基線->回None"""
        require_pure_str(daemon_boot_id, "WorkspaceDaemon.daemon_boot_id")
        if flight_log_router is not None and not isinstance(flight_log_router, FlightLogRouter):
            raise ValueError("WorkspaceDaemon.flight_log_router must be FlightLogRouter or None.")
        self._workspace_root, self._cache_dir, self._dispatcher, self._config_view, self._watch_cfg = workspace_root, cache_dir, dispatcher, config_view, watch_config
        clean_boot = daemon_boot_id.strip()
        if not clean_boot and flight_log_router is not None and flight_log_router.daemon_boot_id:
            clean_boot = flight_log_router.daemon_boot_id
        if not clean_boot and dispatcher.flight_log_router is not None and dispatcher.flight_log_router.daemon_boot_id:
            clean_boot = dispatcher.flight_log_router.daemon_boot_id
        self._boot_id = clean_boot or uuid.uuid4().hex
        self._profiler_ring_buffer = dispatcher.profiler_ring_buffer or ProfilerRingBuffer(maxlen=512)
        if flight_log_router is not None:
            self._flight_log_router = flight_log_router
            self._owns_flight_router = False
        elif dispatcher.flight_log_router is not None and dispatcher.flight_log_router.daemon_log_path() is not None:
            self._flight_log_router = dispatcher.flight_log_router
            self._owns_flight_router = False
        else:
            sandbox_env = read_flight_log_env()
            force_no_sbx = dispatcher.flight_log_router is not None and dispatcher.flight_log_router.enabled
            fl_cfg = _build_daemon_flight_config(config_view, force_ignore_sandbox=force_no_sbx)
            self._flight_log_router = FlightLogRouter(
                resolve_contained_subpath(cache_dir, "logs"),
                config=fl_cfg,
                env=sandbox_env,
                daemon_boot_id=self._boot_id,
            )
            self._owns_flight_router = True
        self._cond = threading.Condition()
        self._space_watcher_lock = threading.Lock()
        self._active_fg_calls = self._active_bg_turns = self._lifecycle_ops_in_flight = self._tasks_handled = self._quiesce_waiters = 0
        self._active_rpc_calls: dict[str, _ActiveRpcEntry] = {}
        self._stopping = self._stopped = False
        self._force_shutdown = self._shutdown_started = self._dispatcher_stopped = False
        self._boot_warming_active = self._deferred_boot_warmup = self._pending_startup_catchup = False
        self._shutdown_diagnostics: tuple[ErrorDetail, ...] = ()
        self._bg_teardown_diags: deque[ErrorDetail] = deque(maxlen=256)
        self._bg_error_diags: deque[ErrorDetail] = deque(maxlen=256)
        self._recent_bg_errors: deque[JsonObject] = deque(maxlen=_RECENT_BG_ERRORS_MAXLEN)
        self._long_period_ttl_exempt = False
        self._cfg_notify_queue: deque[frozenset[HostPath]] = deque()
        self._cfg_task_done_paths: set[HostPath] = set()
        self._cfg_notify_worker_running = False
        self._deferred_ev_queue: deque[DeferredBackgroundSubscriberBatch] = deque()
        self._deferred_ev_worker_running = False
        self._started_at, self._dirty = time.monotonic(), _DirtyPathsAccumulator()
        self._fg_yield_since: Optional[float] = None
        self._inst_wait_cancels: set[CancellationToken] = set()
        self._pending_ready_callback: Optional[Callable[[], None]] = None
        self._daemon_lock = FileLock(resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _DAEMON_LOCK_FILENAME), allow_transitions=False)
        _ = resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
        _ = resolve_contained_subpath(cache_dir, LOCKS_SUBDIR, INSTALLER_LOCK_FILENAME)
        self._listener, self._idle_monitor = RpcServerListener(workspace_root, self, boot_id=self._boot_id), IdleTtlMonitor(None)
        self._periodic_loop = PeriodicTriggerLoop(
            dispatcher=dispatcher, config_view=config_view, can_run_background=self._can_run_any_background,
            can_run_task=lambda tid: self._can_run_any_background() and not dispatcher.reload_gate.is_call_gated_for_quiesce(tid.module_id),
            execute_periodic_task=lambda tid: self._dispatch_bg_task(tid, {}, detached=False),
            on_error=lambda d: self._record_bg_diags(error=d),
            state_path=try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _PERIODIC_STATE_FILENAME),
        )
        self._watchers: list[PollingDirectoryWatcher] = []
        self._modules_watcher: Optional[PollingDirectoryWatcher] = None
        self._config_watcher: Optional[PollingDirectoryWatcher] = None
        self._space_watcher: Optional[PollingDirectoryWatcher] = None
        self._active_space_watch_roots: tuple[HostPath, ...] = ()
        try:
            got_init_lk = self._daemon_lock.acquire(blocking=False)
        except (OSError, YscbError):
            got_init_lk = False
        try:
            if got_init_lk:
                dispatcher.bind_daemon_observability(
                    daemon_boot_id=self._boot_id,
                    flight_log_router=self._flight_log_router,
                    profiler_ring_buffer=self._profiler_ring_buffer,
                )
                if dispatcher.container_lifecycle.base_state == ContainerState.UNINITIALIZED:
                    dispatcher.container_lifecycle.transition_boot_phase(ContainerState.BOOTING)
            self._core_tree_stat_cache: dict[str, tuple[int, int, int, int, bytes]] = {}
            self._boot_core_snapshot = _scan_core_module_tree(workspace_root, stat_cache=self._core_tree_stat_cache)
        finally:
            if got_init_lk:
                self._daemon_lock.release()
        self._dispatcher.reload_gate.register_gate_listener(self._wake_cond)

    def _log_daemon_event(
        self,
        event: str,
        *,
        level: LogLevel = LogLevel.INFO,
        trace_id: str = "",
        task_id: str = "",
        detail: Optional[JsonObject] = None,
    ) -> None:
        """入event/level/detail->遮罩敏感值寫日誌->回None"""
        ts_utc, epoch_ms = _now_utc_and_epoch_ms()
        self._flight_log_router.record_daemon(
            DaemonLogRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                daemon_boot_id=self._boot_id,
                pid=os.getpid(),
                event=event,
                level=level,
                trace_id=trace_id,
                task_id=task_id,
                detail=(
                    {k: redact_sensitive_value(v, key_hint=k) for k, v in detail.items()}
                    if detail is not None
                    else {}
                ),
            )
        )

    def _record_daemon_trace(
        self,
        task_id: str,
        prof: ProfilerSession,
        *,
        duration_ms: float,
        rss_before: int,
        ok: bool,
        error_detail: Optional[JsonObject] = None,
    ) -> None:
        """入id/prof/耗時RSS->寫環形緩衝與效能日誌->回None"""
        ts_utc, epoch_ms = _now_utc_and_epoch_ms()
        rss_after = read_process_rss_kb()
        trace = ExecutionTraceRecord(
            ts_utc=ts_utc,
            epoch_ms=epoch_ms,
            trace_id=self._boot_id,
            daemon_boot_id=self._boot_id,
            pid=os.getpid(),
            task_id=task_id,
            args=(),
            caller_mode="daemon",
            caller_cwd=str(self._workspace_root),
            executed_hot=True,
            exit_code=0 if ok else 1,
            ok=ok,
            duration_ms=duration_ms,
            rss_kb=rss_after,
            rss_delta_kb=rss_after - rss_before,
            mem_tracked=prof.track_memory,
            dispatched_tasks=(task_id,),
            profiler_tree=prof.snapshot(),
            error_code="" if ok else ErrorCode.BUSINESS_FAILURE.value,
            error_detail=error_detail,
        )
        self._profiler_ring_buffer.record(trace)
        self._flight_log_router.record_perf(trace)

    def _wake_cond(self) -> None:
        """入self->喚醒_cond與_periodic_loop->回None"""
        with self._cond:
            self._cond.notify_all()
        self._periodic_loop.wake()

    @property
    def quiesce_epoch(self) -> int:
        """入self->讀reload_gate靜默紀元->回int"""
        return self._dispatcher.reload_gate.quiesce_epoch

    def _record_bg_diags(
        self, teardown_diags: Sequence[ErrorDetail] = (), event_diags: Sequence[ErrorDetail] = (), error: Optional[ErrorDetail] = None,
    ) -> None:
        """入診斷/err->鎖外脫敏後加鎖追加有界deque與近期背景錯誤環形緩衝->回None"""
        if not teardown_diags and not event_diags and error is None:
            return
        all_errs: list[ErrorDetail] = list(event_diags)
        if error is not None:
            all_errs.append(error)
        redacted_errs = [_redact_error_detail(err) for err in all_errs]
        with self._cond:
            self._bg_teardown_diags.extend(teardown_diags)
            self._bg_error_diags.extend(all_errs)
            self._recent_bg_errors.extend(redacted_errs)

    def _sync_long_period_ttl_exemption(self) -> None:
        """入self->鎖外檢查長週期定時任務豁免，解除時重置閒置時鐘防瞬間到期->回None"""
        base_ttl = self._idle_monitor.ttl_sec
        exempt = False
        if base_ttl is not None:
            try:
                exempt = self._periodic_loop.has_long_period_task(base_ttl)
            except Exception as exc:
                exempt = False
                self._record_bg_diags(
                    error=ErrorDetail(
                        ErrorCode.BUSINESS_FAILURE,
                        f"Long-period Idle TTL exemption check failed: {safe_exception_summary(exc)}",
                    )
                )
        with self._cond:
            was_exempt = self._long_period_ttl_exempt
            self._long_period_ttl_exempt = exempt
            if was_exempt and not exempt:
                self._idle_monitor.record_external_activity()
            if was_exempt != exempt:
                self._cond.notify_all()

    def drain_background_errors(self) -> tuple[ErrorDetail, ...]:
        """入self->加鎖排空_bg_error_diags->回診斷tuple"""
        with self._cond:
            out = tuple(self._bg_error_diags)
            self._bg_error_diags.clear()
            return out

    def _base_phase_locked(self) -> ContainerState:
        """入self->持_cond結合停機預熱修正階段->回ContainerState"""
        lc_base = self._dispatcher.container_lifecycle.base_state
        if self._stopped or lc_base == ContainerState.STOPPED:
            return ContainerState.STOPPED
        if self._stopping or lc_base == ContainerState.DRAINING:
            return ContainerState.DRAINING
        if (self._boot_warming_active or self._deferred_boot_warmup) and lc_base == ContainerState.READY:
            return ContainerState.WARMING
        return lc_base

    def _effective_state_locked(self) -> ContainerState:
        """入self->持_cond疊加QUIESCED判有效態->回ContainerState"""
        base = self._base_phase_locked()
        if base in (ContainerState.WARMING, ContainerState.READY) and self._dispatcher.container_lifecycle.state == ContainerState.QUIESCED:
            return ContainerState.QUIESCED
        return base

    def _can_run_any_background(self) -> bool:
        """入self->判READY無延遲預熱且未閘控->回bool"""
        with self._cond:
            if self._base_phase_locked() != ContainerState.READY or self._deferred_boot_warmup:
                return False
        return not self._dispatcher.reload_gate.is_globally_gated()

    def _resolve_default_idle_ttl(self) -> Optional[float]:
        """入self->讀idle_timeout_sec夾限或回600->回float|None"""
        default_ttl = 600.0
        if self._config_view is None:
            return default_ttl
        try:
            raw_val = self._config_view.get_module_value(CORE_MODULE_ID, "idle_timeout_sec", default_ttl)
        except (Exception, SystemExit, GeneratorExit):
            return default_ttl
        if raw_val is None:
            return None
        return clamp_positive_sec(raw_val, min_sec=0.05, max_sec=MAX_SAFE_WAIT_SEC, default_sec=default_ttl, label="idle_timeout_sec")

    def run_forever(
        self, *, ttl_override_sec: Optional[float] = None, console_mode: bool = False,
        ready_callback: Optional[Callable[[], None]] = None,
    ) -> int:
        """入ttl/回呼->取daemon鎖啟服務跑監督釋鎖退出->回0"""
        eff_ttl = ttl_override_sec if ttl_override_sec is not None else (None if console_mode else self._resolve_default_idle_ttl())
        norm_ttl = _normalize_idle_ttl_sec(eff_ttl)
        if not self._daemon_lock.acquire(blocking=False):
            return 0
        bind_daemon_pid(self._cache_dir, os.getpid())
        self._dispatcher.bind_daemon_observability(
            daemon_boot_id=self._boot_id,
            flight_log_router=self._flight_log_router,
            profiler_ring_buffer=self._profiler_ring_buffer,
        )
        self._dispatcher.bind_daemon_background_event_scheduler(self._enqueue_deferred_bg_event)
        if self._dispatcher.container_lifecycle.base_state == ContainerState.UNINITIALIZED:
            self._dispatcher.container_lifecycle.transition_boot_phase(ContainerState.BOOTING)
        sig_guard: Optional[SignalWakeupGuard] = None
        clean_exit = False
        try:
            sigs = (int(signal.SIGINT), int(signal.SIGTERM), int(signal.SIGBREAK)) if IS_WINDOWS else (int(signal.SIGINT), int(signal.SIGTERM))
            sig_guard = SignalWakeupGuard(sigs, self.request_shutdown, on_second_signal=lambda: self.request_shutdown(force=True))
            sig_guard.install()
            self._boot_and_publish_endpoint(norm_ttl, ready_callback)
            self._run_supervisor_loop()
            with self._cond:
                force_drain = self._force_shutdown
            self._execute_full_shutdown(force=force_drain)
            self._listener.flush_inbound_controls(timeout_sec=2.0)
            clean_exit = True
        except BaseException as exc:
            self._log_daemon_event("crash", level=LogLevel.ERROR, detail={"error": safe_exception_summary(exc)})
            raise
        finally:
            try:
                if sig_guard is not None:
                    sig_guard.close()
                with self._cond:
                    force_end = self._force_shutdown
                    self._cond.notify_all()
                self._execute_full_shutdown(force=force_end)
                self._listener.close_all()
                with self._cond:
                    self._stopping = self._stopped = True
                    self._cond.notify_all()
            finally:
                if clean_exit:
                    mark_clean_exit(self._cache_dir)
                silent_unlink_contained(self._cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
                self._daemon_lock.release()
        return 0

    def _sweep_idle_worker_memory_once(self) -> None:
        """入self->鎖外巡檢空閒Tier1 Worker記憶體並紀錄回收事件(絕不續命Idle TTL)->回None"""
        if self._dispatcher.reload_gate.is_globally_gated():
            return
        if not self._dispatcher.tier1_pool.active_worker_snapshots():
            return
        try:
            recycled = self._dispatcher.tier1_pool.sweep_idle_worker_memory()
        except (Exception, SystemExit, GeneratorExit) as exc:
            self._record_bg_diags(
                error=ErrorDetail(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Tier 1 worker memory sweep failed: {safe_exception_summary(exc)}",
                )
            )
            return
        for rec in recycled:
            self._log_daemon_event(
                "worker_memory_recycle",
                level=LogLevel.WARNING,
                detail={
                    "group": rec.group,
                    "pid": rec.pid,
                    "rss_mb": rec.rss_mb,
                    "baseline_rss_mb": rec.baseline_rss_mb,
                    "reason": rec.reason,
                },
            )

    def _run_supervisor_loop(self) -> None:
        """入self->_cond統籌TTL停機/租約恢復/預熱/前景讓步髒批次/空閒記憶體巡檢->回None"""
        gate = self._dispatcher.reload_gate
        next_mem_sweep_at = time.monotonic() + _WORKER_MEM_SWEEP_INTERVAL_SEC
        while True:
            due_epoch: Optional[int] = None
            dirty_batch: Optional[_DirtyBatch] = None
            dirty_in_flight_key: str = ""
            probe_deferred_boot = stop_due_to_ttl = do_mem_sweep = False
            self._sync_long_period_ttl_exemption()
            with self._cond:
                base = self._base_phase_locked()
                if base in (ContainerState.DRAINING, ContainerState.STOPPED):
                    return
                due_epoch = gate.due_quiesce_epoch() if gate.has_any_quiesced() else None
                ttl_exempt = self._long_period_ttl_exempt
                ttl_expired = (
                    base == ContainerState.READY and not gate.has_any_quiesced() and self._active_fg_calls == 0
                    and self._active_bg_turns == 0 and not ttl_exempt and self._idle_monitor.is_expired() and not self._dirty.has_pending
                )
                fg_yield_rem: Optional[float] = None
                mem_sweep_rem: Optional[float] = None
                if due_epoch is None and ttl_expired:
                    self._stopping = stop_due_to_ttl = True
                    self._cond.notify_all()
                elif due_epoch is None and base == ContainerState.WARMING and self._deferred_boot_warmup and not gate.is_globally_quiesced():
                    probe_deferred_boot = True
                elif (
                    due_epoch is None and base == ContainerState.READY and not self._deferred_boot_warmup
                    and self._quiesce_waiters == 0 and self._lifecycle_ops_in_flight == 0
                    and not gate.is_globally_gated() and self._dirty.has_pending
                ):
                    fg_yielding = False
                    if self._active_fg_calls > 0:
                        now_fg = time.monotonic()
                        if self._fg_yield_since is None:
                            self._fg_yield_since = now_fg
                        elapsed_fg = now_fg - self._fg_yield_since
                        if elapsed_fg < _WATCHER_FG_YIELD_MAX_SEC:
                            fg_yielding = True
                            fg_yield_rem = max(0.01, _WATCHER_FG_YIELD_MAX_SEC - elapsed_fg)
                    if not fg_yielding:
                        self._fg_yield_since = None
                        cand = self._dirty.drain()
                        if cand.has_any:
                            dirty_batch = cand
                            self._active_bg_turns += 1
                            self._lifecycle_ops_in_flight += 1
                            dirty_in_flight_key = self._register_bg_in_flight_locked("core.fs_watch_sync")
                elif not self._dirty.has_pending:
                    self._fg_yield_since = None
                if (
                    due_epoch is None and not stop_due_to_ttl and not probe_deferred_boot
                    and dirty_batch is None and base == ContainerState.READY
                    and not self._deferred_boot_warmup and not gate.is_globally_gated()
                ):
                    now_mem = time.monotonic()
                    if now_mem >= next_mem_sweep_at:
                        do_mem_sweep = True
                        next_mem_sweep_at = now_mem + _WORKER_MEM_SWEEP_INTERVAL_SEC
                    else:
                        mem_sweep_rem = max(0.01, next_mem_sweep_at - now_mem)
                if due_epoch is None and not stop_due_to_ttl and not probe_deferred_boot and dirty_batch is None and not do_mem_sweep:
                    wake_q = gate.next_quiesce_wakeup()
                    rem_ttl = None if ttl_exempt else (self._idle_monitor.remaining_sec() if base == ContainerState.READY else None)
                    ttl_s = min(MAX_SAFE_WAIT_SEC, max(0.01, rem_ttl)) if rem_ttl is not None else None
                    sleep_cands = [s for s in (wake_q, ttl_s, fg_yield_rem, mem_sweep_rem) if s is not None]
                    raw_sleep = min(sleep_cands) if sleep_cands else None
                    self._cond.wait(timeout=min(MAX_SAFE_WAIT_SEC, max(0.001, raw_sleep)) if raw_sleep is not None else None)
            if stop_due_to_ttl:
                self._log_daemon_event("idle_ttl_stop", detail={"ttl_sec": self._idle_monitor.ttl_sec})
                self._listener.stop_accepting()
                return
            if dirty_batch is not None:
                pending_cfg: frozenset[HostPath] = frozenset()
                try:
                    pending_cfg = self._process_dirty_batch(dirty_batch)
                finally:
                    with self._cond:
                        self._active_rpc_calls.pop(dirty_in_flight_key, None)
                        self._lifecycle_ops_in_flight = max(0, self._lifecycle_ops_in_flight - 1)
                        self._active_bg_turns = max(0, self._active_bg_turns - 1)
                        self._cond.notify_all()
                if pending_cfg:
                    self._run_async_config_notifications(pending_cfg)
                continue
            if do_mem_sweep:
                self._sweep_idle_worker_memory_once()
                continue
            if not probe_deferred_boot and due_epoch is None:
                if not gate.is_globally_gated():
                    self._sync_space_watcher(resync_existing=False)
                continue
            probe_lk = try_acquire_contained_lock(self._cache_dir, LOCKS_SUBDIR, INSTALLER_LOCK_FILENAME, shared=True)
            locked_excl = probe_lk is None
            if probe_lk is not None:
                probe_lk.release()
            if not locked_excl:
                self._run_pending_warmup_or_resume(due_epoch)
                continue
            if due_epoch is not None:
                gate.postpone_due_lease(due_epoch, 0.05)
            with self._cond:
                self._cond.wait(timeout=0.05)

    def _requeue_config_notifications_from_worker(self, current_paths: frozenset[HostPath]) -> None:
        """入未完成組態路徑集 -> 持_cond塞回dirty累積器並喚醒監督與排程迴圈 -> 回None。"""
        with self._cond:
            if not (self._stopping or self._stopped):
                self._dirty.add_paths("notify_config", current_paths)
                while self._cfg_notify_queue:
                    self._dirty.add_paths("notify_config", self._cfg_notify_queue.popleft())
            else:
                self._cfg_notify_queue.clear()
            self._cfg_notify_worker_running = False
            self._active_bg_turns = max(0, self._active_bg_turns - 1)
            self._cond.notify_all()
        self._periodic_loop.wake()

    def _drain_async_config_notifications_worker(self) -> None:
        """入背景通知執行緒 -> 於閘門放行時排空組態變更、同步空間監視並派發core.config_changed -> 回None。"""
        gate = self._dispatcher.reload_gate
        in_flight_cfg: Optional[frozenset[HostPath]] = None
        try:
            while True:
                with self._cond:
                    if not self._cfg_notify_queue:
                        self._cfg_notify_worker_running = False
                        self._active_bg_turns = max(0, self._active_bg_turns - 1)
                        self._cond.notify_all()
                        return
                    if self._stopping or self._stopped:
                        self._cfg_notify_queue.clear()
                        self._cfg_notify_worker_running = False
                        self._active_bg_turns = max(0, self._active_bg_turns - 1)
                        self._cond.notify_all()
                        return
                    if self._base_phase_locked() != ContainerState.READY or self._deferred_boot_warmup or gate.is_globally_gated():
                        while self._cfg_notify_queue:
                            self._dirty.add_paths("notify_config", self._cfg_notify_queue.popleft())
                        self._cfg_notify_worker_running = False
                        self._active_bg_turns = max(0, self._active_bg_turns - 1)
                        self._cond.notify_all()
                        return
                    cfg_paths = self._cfg_notify_queue.popleft()
                    in_flight_cfg = cfg_paths
                    cfg_in_flight_key = self._register_bg_in_flight_locked("core.config_changed")
                try:
                    path_strs = [str(p) for p in sorted(cfg_paths, key=str)]
                    cfg_task = self._watch_cfg.on_config_changed_task
                    cfg_subs = self._dispatcher.subscribed_modules(CONFIG_CHANGED_EVENT_ID)
                    if (
                        gate.is_globally_gated()
                        or (cfg_task is not None and gate.is_call_gated_for_quiesce(cfg_task.module_id))
                        or any(gate.is_call_gated_for_quiesce(mid) for mid in cfg_subs)
                    ):
                        self._requeue_config_notifications_from_worker(cfg_paths)
                        return
                    if cfg_task is not None:
                        with self._cond:
                            task_pending = frozenset(cfg_paths - self._cfg_task_done_paths)
                        if task_pending:
                            self._run_acquired_bg_task(
                                cfg_task,
                                {"changed_paths": [str(p) for p in sorted(task_pending, key=str)]},
                            )
                            with self._cond:
                                self._cfg_task_done_paths.update(task_pending)
                    self._sync_space_watcher(resync_existing=False)
                    with self._cond:
                        if self._stopping or self._stopped:
                            self._cfg_notify_queue.clear()
                            self._cfg_task_done_paths.clear()
                            self._cfg_notify_worker_running = False
                            self._active_bg_turns = max(0, self._active_bg_turns - 1)
                            self._cond.notify_all()
                            return
                    cfg_subs = self._dispatcher.subscribed_modules(CONFIG_CHANGED_EVENT_ID)
                    if gate.is_globally_gated() or any(gate.is_call_gated_for_quiesce(mid) for mid in cfg_subs):
                        self._requeue_config_notifications_from_worker(cfg_paths)
                        return
                    rep = self._dispatcher.emit_background_event(CONFIG_CHANGED_EVENT_ID, {"changed_paths": path_strs})
                    bg_err = rep.fatal_event_error or rep.primary_result.error
                    if bg_err is not None and bg_err.code == ErrorCode.DAEMON_UNAVAILABLE:
                        with self._cond:
                            shutting_down = self._stopping or self._stopped
                        if not shutting_down:
                            self._requeue_config_notifications_from_worker(cfg_paths)
                            return
                    with self._cond:
                        self._cfg_task_done_paths.difference_update(cfg_paths)
                        in_flight_cfg = None
                    self._record_bg_diags(rep.teardown_diagnostics, rep.event_diagnostics, bg_err)
                finally:
                    with self._cond:
                        self._active_rpc_calls.pop(cfg_in_flight_key, None)
        except BaseException:
            with self._cond:
                if self._cfg_notify_worker_running:
                    if not (self._stopping or self._stopped):
                        if in_flight_cfg is not None:
                            self._dirty.add_paths("notify_config", in_flight_cfg)
                        while self._cfg_notify_queue:
                            self._dirty.add_paths("notify_config", self._cfg_notify_queue.popleft())
                    else:
                        self._cfg_notify_queue.clear()
                    self._cfg_notify_worker_running = False
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()
            raise

    def _run_async_config_notifications(self, cfg_paths: frozenset[HostPath]) -> None:
        """入組態路徑集 -> 若全域閘控則退回dirty，否則入佇列單飛拉起通知執行緒 -> 回None。"""
        if not cfg_paths:
            return
        gate = self._dispatcher.reload_gate
        spawn_worker = False
        with self._cond:
            if self._stopping or self._stopped:
                return
            if self._base_phase_locked() != ContainerState.READY or self._deferred_boot_warmup or gate.is_globally_gated():
                self._dirty.add_paths("notify_config", cfg_paths)
                self._cond.notify_all()
                return
            self._cfg_notify_queue.append(cfg_paths)
            if not self._cfg_notify_worker_running:
                self._cfg_notify_worker_running = True
                self._active_bg_turns += 1
                spawn_worker = True
        if spawn_worker:
            try:
                threading.Thread(
                    target=self._drain_async_config_notifications_worker,
                    name="yscb-daemon-cfg-notify",
                    daemon=True,
                ).start()
            except BaseException:
                with self._cond:
                    if not (self._stopping or self._stopped):
                        while self._cfg_notify_queue:
                            self._dirty.add_paths("notify_config", self._cfg_notify_queue.popleft())
                    else:
                        self._cfg_notify_queue.clear()
                    self._cfg_notify_worker_running = False
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()
                raise

    def _enqueue_deferred_bg_event(self, batch: DeferredBackgroundSubscriberBatch) -> bool:
        """入定向脫鉤批次 -> 拒收停機中批次、UNORDERED原地折疊並單飛拉起排空執行緒 -> 回bool。"""
        spawn_worker = False
        with self._cond:
            if self._stopping or self._stopped:
                return False
            merged = False
            if batch.is_unordered:
                for idx, existing in enumerate(self._deferred_ev_queue):
                    if existing.is_unordered and existing.target_task_id == batch.target_task_id and existing.event_id == batch.event_id:
                        self._deferred_ev_queue[idx] = existing.merge_with(batch)
                        merged = True
                        break
            if not merged:
                self._deferred_ev_queue.append(batch)
            if not self._deferred_ev_worker_running:
                self._deferred_ev_worker_running = True
                self._active_bg_turns += 1
                spawn_worker = True
            self._cond.notify_all()
        if spawn_worker:
            try:
                threading.Thread(
                    target=self._drain_deferred_bg_events_worker,
                    name="yscb-daemon-bg-events",
                    daemon=True,
                ).start()
            except BaseException:
                with self._cond:
                    self._deferred_ev_queue.clear()
                    self._deferred_ev_worker_running = False
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()
                raise
        return True

    def _drain_deferred_bg_events_worker(self) -> None:
        """無參 -> 排空脫鉤背景訂閱佇列，遇QUIESCE等待恢復、遇停機安全收斂並記錄診斷 -> 回None。"""
        gate = self._dispatcher.reload_gate
        try:
            while True:
                with self._cond:
                    while True:
                        if not self._deferred_ev_queue:
                            self._deferred_ev_worker_running = False
                            self._active_bg_turns = max(0, self._active_bg_turns - 1)
                            self._cond.notify_all()
                            return
                        if self._stopped or self._force_shutdown:
                            self._deferred_ev_queue.clear()
                            self._deferred_ev_worker_running = False
                            self._active_bg_turns = max(0, self._active_bg_turns - 1)
                            self._cond.notify_all()
                            return
                        head = self._deferred_ev_queue[0]
                        gated = (
                            self._deferred_boot_warmup
                            or gate.is_globally_gated()
                            or gate.is_call_gated_for_quiesce(head.target_task_id.module_id)
                        )
                        if not gated:
                            next_batch = self._deferred_ev_queue.popleft()
                            ev_in_flight_key = self._register_bg_in_flight_locked(str(next_batch.target_task_id))
                            break
                        if self._stopping:
                            self._deferred_ev_queue.clear()
                            self._deferred_ev_worker_running = False
                            self._active_bg_turns = max(0, self._active_bg_turns - 1)
                            self._cond.notify_all()
                            return
                        self._cond.wait(timeout=0.05)
                try:
                    rep = self._dispatcher.run_deferred_background_subscriber(next_batch)
                finally:
                    with self._cond:
                        self._active_rpc_calls.pop(ev_in_flight_key, None)
                bg_err = rep.fatal_event_error or rep.primary_result.error
                if bg_err is not None and bg_err.code == ErrorCode.DAEMON_UNAVAILABLE:
                    with self._cond:
                        if not (self._stopping or self._stopped or self._force_shutdown):
                            self._deferred_ev_queue.appendleft(next_batch)
                            self._cond.wait(timeout=0.05)
                            continue
                self._record_bg_diags(rep.teardown_diagnostics, rep.event_diagnostics, bg_err)
        except BaseException:
            with self._cond:
                self._deferred_ev_queue.clear()
                if self._deferred_ev_worker_running:
                    self._deferred_ev_worker_running = False
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()
            raise

    def _boot_and_publish_endpoint(self, norm_ttl: Optional[float], ready_callback: Optional[Callable[[], None]]) -> None:
        """入正規化TTL與就緒回呼 -> 綁RPC監聽器、寫端點JSON、啟監視器並做初次預熱 -> 回None或拋錯。"""
        self._idle_monitor = IdleTtlMonitor(norm_ttl)
        with self._cond:
            self._long_period_ttl_exempt = False
            if self._stopping or self._stopped:
                return
            self._pending_ready_callback = ready_callback
            self._pending_startup_catchup = self._watch_cfg.on_space_changed_task is not None
        self._log_daemon_event("boot_start", detail={"ttl_sec": norm_ttl})
        boot_prof = ProfilerSession(root_name="daemon.boot")
        boot_corr = InvocationCorrelationContext(
            trace_id=self._boot_id,
            daemon_boot_id=self._boot_id,
            exec_mode="daemon",
            profiler=boot_prof,
            flight_log_router=self._flight_log_router,
        )
        rss_before = read_process_rss_kb()
        t0_ns = time.perf_counter_ns()
        boot_ok = False
        boot_err: Optional[JsonObject] = None
        try:
            with active_invocation_correlation_scope(boot_corr):
                with boot_prof.scope_relative("Daemon/ListenerStart"):
                    ep_info = self._listener.start(pid=os.getpid())
                with self._cond:
                    stop_early = self._stopping or self._stopped
                if stop_early:
                    self._listener.stop_accepting()
                    return
                self._dispatcher.container_lifecycle.transition_boot_phase(ContainerState.WARMING)
                with boot_prof.scope_relative("Daemon/StartWatchers"):
                    self._start_watchers_only()
                with boot_prof.scope_relative("Daemon/PublishEndpoint"):
                    ep_path = resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
                    atomic_write_json(ep_path, build_daemon_endpoint_dict(ep_info), file_mode=0o600)
                with boot_prof.scope_relative("Daemon/StartSpaceWatcher"):
                    self._sync_space_watcher(resync_existing=False)
                with boot_prof.scope_relative("Daemon/Warmup"):
                    self._run_initial_boot_warmup()
                boot_ok = True
        except BaseException as exc:
            boot_err = {"error": safe_exception_summary(exc)}
            raise
        finally:
            dur_ms = round(max(0.0, (time.perf_counter_ns() - t0_ns) / 1_000_000.0), 4)
            self._record_daemon_trace(
                "daemon.boot",
                boot_prof,
                duration_ms=dur_ms,
                rss_before=rss_before,
                ok=boot_ok,
                error_detail=boot_err,
            )

    def _compute_offline_sync_fingerprint(self) -> tuple[str, bool]:
        """無參->雜湊config_watch_roots與.modules/*/manifest.json供開機離線漂移比對->回(sha256 hex, has_any_files)"""
        h = hashlib.sha256()
        file_count = 0

        def _feed_file(label: str, path_str: str) -> None:
            nonlocal file_count
            if is_symlink_or_reparse(path_str):
                return
            try:
                st = os.lstat(path_str)
            except OSError:
                return
            file_count += 1
            h.update(f"F:{label}:{st.st_size}:".encode("utf-8"))
            if st.st_size <= _MAX_OFFLINE_FP_FILE_BYTES:
                try:
                    raw = read_nofollow_regular_bytes(path_str, max_bytes=_MAX_OFFLINE_FP_FILE_BYTES)
                except OSError:
                    raw = None
                if raw is not None:
                    h.update(hashlib.sha256(raw).digest())
                    return
            h.update(f"MT:{st.st_mtime_ns}".encode("utf-8"))

        for root in sorted(self._watch_cfg.config_watch_roots, key=str):
            raw_root = str(root)
            if not os.path.lexists(raw_root) or is_symlink_or_reparse(raw_root):
                h.update(f"M:{raw_root}\n".encode("utf-8"))
                continue
            if os.path.isfile(raw_root):
                _feed_file(raw_root, raw_root)
            elif os.path.isdir(raw_root):
                collected: list[tuple[str, str]] = []
                for _dir_p, dir_ents in walk_nonsymlink_dir_tree(raw_root):
                    for d_ent in dir_ents:
                        if d_ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(d_ent.name):
                            continue
                        if d_ent.is_symlink() or not d_ent.is_file(follow_symlinks=False):
                            continue
                        rel_p = os.path.relpath(d_ent.path, raw_root).replace("\\", "/")
                        collected.append((rel_p, d_ent.path))
                for rel_p, full_p in sorted(collected, key=lambda pair: pair[0]):
                    _feed_file(f"{raw_root}/{rel_p}", full_p)

        mod_root = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        if mod_root is not None and os.path.isdir(str(mod_root)) and not is_symlink_or_reparse(str(mod_root)):
            try:
                with os.scandir(str(mod_root)) as it:
                    ents = sorted(it, key=lambda e: e.name)
            except OSError:
                ents = []
            for ent in ents:
                if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path) or not ent.is_dir(follow_symlinks=False):
                    continue
                mf_hp = try_resolve_contained_subpath(mod_root, ent.name, "manifest.json")
                if mf_hp is not None and os.path.isfile(str(mf_hp)):
                    _feed_file(f"mod:{ent.name}/manifest.json", str(mf_hp))
        return (h.hexdigest(), file_count > 0)

    def _check_and_update_offline_sync_fp(self) -> bool:
        """無參->比對並更新開機離線同步雜湊快取（啟用補追且首次含檔案或離線漂移回True）->回bool"""
        if not self._watch_cfg.enable_offline_boot_catchup or not self._watch_cfg.config_watch_roots:
            return False
        fp_hp = try_resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _OFFLINE_SYNC_FP_FILENAME)
        if fp_hp is None:
            return False
        cur_fp, has_any = self._compute_offline_sync_fingerprint()
        prev_doc = read_json_dict(fp_hp)
        prev_fp = prev_doc.get("fingerprint") if isinstance(prev_doc, Mapping) else None
        try:
            atomic_write_json(fp_hp, {"schema_version": 1, "fingerprint": cur_fp})
        except (OSError, YscbError):
            pass
        if prev_fp is None:
            return has_any
        return prev_fp != cur_fp

    def _refresh_offline_sync_fp(self) -> None:
        """無參->於在線重載完成後更新離線同步雜湊快取防重啟誤觸->回None"""
        if not self._watch_cfg.enable_offline_boot_catchup or not self._watch_cfg.config_watch_roots:
            return
        fp_hp = try_resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _OFFLINE_SYNC_FP_FILENAME)
        if fp_hp is None:
            return
        try:
            cur_fp, _ = self._compute_offline_sync_fingerprint()
            atomic_write_json(fp_hp, {"schema_version": 1, "fingerprint": cur_fp})
        except (OSError, YscbError):
            pass

    def _consume_and_fire_post_boot_hooks(self) -> None:
        """入self -> 容器達READY時啟動週期觸發器、觸發ready_callback並沖刷延遲組態通知 -> 回None。"""
        with self._cond:
            if self._base_phase_locked() != ContainerState.READY:
                return
            cb = self._pending_ready_callback
            self._pending_ready_callback = None
            catchup_task = self._watch_cfg.on_space_changed_task
            do_catchup = self._pending_startup_catchup and catchup_task is not None
            self._pending_startup_catchup = False
        self._periodic_loop.start()
        self._periodic_loop.refresh_schedules()
        self._sync_long_period_ttl_exemption()
        ep_ready = self._listener.endpoint
        self._log_daemon_event(
            "ready",
            detail={
                "port": ep_ready.port if ep_ready is not None else 0,
                "uptime_sec": round(max(0.0, time.monotonic() - self._started_at), 4),
            },
        )
        if cb is not None:
            try:
                cb()
            except (Exception, SystemExit, GeneratorExit) as exc:
                self._record_bg_diags(error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"ready_callback failed: {safe_exception_summary(exc)}"))
        if do_catchup and catchup_task is not None:
            if self._dispatcher.reload_gate.is_call_gated_for_quiesce(catchup_task.module_id):
                with self._cond:
                    self._pending_startup_catchup = True
            else:
                self._dispatch_bg_task(catchup_task, {"changed_paths": [], "startup_catchup": True}, detached=True)
        if self._check_and_update_offline_sync_fp():
            self._run_async_config_notifications(frozenset(self._watch_cfg.config_watch_roots))

    def _acquire_cancellable_shared_installer_lock(self, *, timeout_sec: float) -> tuple[Optional[FileLock], bool]:
        """入逾時秒數 -> 註冊可取消權杖嘗試取得installer.lock共享鎖 -> 回(FileLock或None, 是否取消)。"""
        tok = CancellationToken()
        with self._cond:
            if self._stopping or self._stopped:
                return (None, True)
            self._inst_wait_cancels.add(tok)
        try:
            lk = try_acquire_contained_lock(self._cache_dir, LOCKS_SUBDIR, INSTALLER_LOCK_FILENAME, shared=True, timeout_sec=timeout_sec, cancel_token=tok)
            return (lk, tok.is_cancelled)
        finally:
            with self._cond:
                self._inst_wait_cancels.discard(tok)

    def _run_locked_boot_warmup(self, *, deferred_boot: bool) -> None:
        """入deferred_boot旗標 -> 於安裝共享鎖下檢查core異動安全停機或預熱容器並觸發啟動後鉤子 -> 回None。"""
        with self._cond:
            if self._stopping or self._stopped or (deferred_boot and not self._deferred_boot_warmup):
                return
            self._boot_warming_active = True
        try:
            if self._has_deferred_core_mutation():
                self._log_daemon_event("core_restart", detail={"reason": "boot_core_mutated"})
                self.request_shutdown(force=False)
                return
            if deferred_boot:
                if self._dispatcher.reload_gate.is_globally_quiesced():
                    return
                self._prepare_deferred_warmup_state()
                self._dispatcher.reload_config_and_contributes(emit_event=False)
            self._dispatcher.warmup_daemon_container()
            queued = self._dirty.drain(modules_only=True)
            while queued.has_any:
                with self._cond:
                    if self._stopping or self._stopped:
                        return
                mods = self._extract_touched_modules(queued)
                if CORE_MODULE_ID in queued.reload_modules or (
                    (queued.reload_all or CORE_MODULE_ID in mods) and self._has_deferred_core_mutation()
                ):
                    self._log_daemon_event("core_restart", detail={"reason": "warmup_core_mutated"})
                    self.request_shutdown(force=False)
                    return
                if CORE_MODULE_ID in mods:
                    self._resync_modules_watcher(frozenset({CORE_MODULE_ID}))
                non_core_mods = mods - frozenset({CORE_MODULE_ID})
                if queued.reload_all or non_core_mods:
                    confirmed_boot_cfg = self._apply_locked_module_reload(
                        non_core_mods,
                        reload_all=queued.reload_all,
                    )
                    if confirmed_boot_cfg:
                        self._dirty.add_paths("notify_config", confirmed_boot_cfg)
                queued = self._dirty.drain(modules_only=True)
        finally:
            with self._cond:
                self._boot_warming_active = False
                self._cond.notify_all()
        self._consume_and_fire_post_boot_hooks()

    def _run_initial_boot_warmup(self) -> None:
        # Why: 啟動與恢復皆非阻塞試取安裝共享鎖，若外部正執行套件交易則退回延遲重試不卡死監督迴圈。
        """入self -> 試取共享安裝鎖執行預熱，鎖忙則標記_deferred_boot_warmup延後補跑 -> 回None。"""
        inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.05)
        if cancelled:
            return
        if inst_lk is None:
            with self._cond:
                if not (self._stopping or self._stopped):
                    self._deferred_boot_warmup = True
                    self._cond.notify_all()
            return
        try:
            self._run_locked_boot_warmup(deferred_boot=False)
        finally:
            inst_lk.release()

    def _execute_full_shutdown(self, *, force: bool = False) -> None:
        """入force旗標 -> 冪等停收RPC、中止閘門、停排程與監視器、排空派發器並刪端點檔 -> 回None。"""
        already_started = False
        with self._cond:
            if force:
                self._force_shutdown = True
            eff_force = force or self._force_shutdown
            if self._shutdown_started:
                already_started = True
            else:
                self._shutdown_started = self._stopping = True
                for tok in tuple(self._inst_wait_cancels):
                    tok.cancel(reason="Daemon shutdown requested.")
            self._cond.notify_all()
        if already_started:
            if eff_force:
                self._dispatcher.cancel_all_active_turns("Daemon forced shutdown")
            with self._cond:
                while not self._dispatcher_stopped:
                    self._cond.wait(timeout=0.05)
            return
        self._listener.stop_accepting()
        if self._dispatcher.reload_gate.is_globally_quiesced():
            self._dispatcher.quiesce_global(grace_ms=50)
        if eff_force:
            self._dispatcher.cancel_all_active_turns("Daemon forced shutdown")
        for w in tuple(self._watchers):
            w.stop()
        with self._cond:
            eff_force = eff_force or self._force_shutdown
        self._periodic_loop.stop(drain_timeout_sec=0.2 if eff_force else 1.0)
        deadline = time.monotonic() + (0.2 if eff_force else 3.0)
        escalated_force = False
        with self._cond:
            while (self._active_fg_calls > 0 or self._active_bg_turns > 0) and time.monotonic() < deadline:
                if not eff_force and self._force_shutdown:
                    eff_force = escalated_force = True
                    deadline = min(deadline, time.monotonic() + 0.2)
                    break
                self._cond.wait(timeout=min(0.02, max(0.001, deadline - time.monotonic())))
        if escalated_force:
            self._dispatcher.cancel_all_active_turns("Daemon forced shutdown")
            with self._cond:
                while (self._active_fg_calls > 0 or self._active_bg_turns > 0) and time.monotonic() < deadline:
                    self._cond.wait(timeout=min(0.02, max(0.001, deadline - time.monotonic())))
        with self._cond:
            eff_force = eff_force or self._force_shutdown
        if eff_force:
            self._dispatcher.cancel_all_active_turns("Daemon shutdown deadline")
        disp_diags: tuple[ErrorDetail, ...] = ()
        try:
            disp_diags = self._dispatcher.shutdown(grace_ms=200 if eff_force else 3000)
        finally:
            self._dispatcher.bind_daemon_background_event_scheduler(None)
            with self._cond:
                bg_diags = tuple(self._bg_teardown_diags)
                self._bg_teardown_diags.clear()
                self._shutdown_diagnostics = (*bg_diags, *disp_diags)
                self._dispatcher_stopped = True
                self._cond.notify_all()
        self._log_daemon_event(
            "shutdown",
            detail={
                "force": eff_force,
                "teardown_error_count": len(self._shutdown_diagnostics),
            },
        )
        if self._owns_flight_router:
            self._flight_log_router.close()
        silent_unlink_contained(self._cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)

    def request_shutdown(self, *, force: bool = False) -> None:
        """入force純bool -> 設安全停機旗標並喚醒監督迴圈 -> 回None或拋錯。"""
        require_pure_bool(force, "WorkspaceDaemon.request_shutdown.force")
        with self._cond:
            if self._stopped:
                return
            self._stopping = True
            if force:
                self._force_shutdown = True
            for tok in tuple(self._inst_wait_cancels):
                tok.cancel(reason="Daemon shutdown requested.")
            self._cond.notify_all()
        self._listener.stop_accepting()
        if force:
            self._dispatcher.cancel_all_active_turns("Forced shutdown requested")
        self._periodic_loop.wake()

    def quiesce(self, lease_sec: float = 10.0, *, drain_timeout_sec: float = 3.0) -> bool:
        """入lease_sec與drain_timeout_sec -> 令閘門排空非core任務進入QUIESCED租約 -> 回bool。"""
        s_lease = clamp_positive_sec(lease_sec, allow_inf=False, label="lease_sec")
        s_drain = clamp_positive_sec(drain_timeout_sec, allow_inf=False, label="drain_timeout_sec")
        dl = time.monotonic() + s_drain
        with self._cond:
            if self._base_phase_locked() in (ContainerState.DRAINING, ContainerState.STOPPED):
                return False
            self._quiesce_waiters += 1
            self._cond.notify_all()
            try:
                while self._lifecycle_ops_in_flight > 0:
                    if self._stopping or self._stopped or (rem := dl - time.monotonic()) <= 0.0:
                        return False
                    self._cond.wait(timeout=min(0.02, rem))
                if self._stopping or self._stopped:
                    return False
            finally:
                self._quiesce_waiters = max(0, self._quiesce_waiters - 1)
                self._cond.notify_all()
        with self._dispatcher.reload_gate.lifecycle_scope():
            with self._cond:
                if self._base_phase_locked() in (ContainerState.DRAINING, ContainerState.STOPPED):
                    return False
            if not self._dispatcher.try_quiesce_global(drain_deadline=dl, leased=True):
                return False
            self._dispatcher.reload_gate.record_quiesce_lease(s_lease)
        self._log_daemon_event("quiesce", detail={"epoch": self.quiesce_epoch, "lease_sec": s_lease})
        self._wake_cond()
        return True

    def _has_deferred_core_mutation(self) -> bool:
        """入self -> 檢查dirty顯式core重載旗標或比對core樹純記憶體快照 -> 有異動回True，否則回False。"""
        return (
            self._dirty.has_explicit_core_reload()
            or _scan_core_module_tree(self._workspace_root, stat_cache=self._core_tree_stat_cache) != self._boot_core_snapshot
        )

    def _prepare_deferred_warmup_state(self) -> None:
        """入self -> 清除延遲預熱旗標、重同步監視器並重載組態與空間監視根 -> 回None。"""
        with self._cond:
            was_deferred_boot = self._deferred_boot_warmup
            self._deferred_boot_warmup = False
            self._cond.notify_all()
        self._resync_modules_watcher(None)
        if was_deferred_boot:
            if self._config_watcher is not None:
                self._config_watcher.resync_paths(self._watch_cfg.config_watch_roots)
            self._sync_space_watcher(resync_existing=True)
            self._dirty.drain_config_paths()
            self._dirty.drain_notify_config_paths()
        else:
            resynced_cfg = (
                self._config_watcher.resync_paths(self._watch_cfg.config_watch_roots)
                if self._config_watcher is not None
                else frozenset()
            )
            drained_cfg = self._dirty.drain_config_paths()
            combined_cfg = set(resynced_cfg) | set(drained_cfg)
            if combined_cfg:
                self._dirty.add_paths("notify_config", frozenset(combined_cfg))
            # Why: 以專用鎖串行化空間監視器啟停替換，避免持主 _cond 執行執行緒 join 造成死鎖。
            with self._space_watcher_lock:
                cur_sp_w = self._space_watcher
                cur_sp_roots = self._active_space_watch_roots
            if cur_sp_w is not None and cur_sp_roots:
                sp_diff = cur_sp_w.resync_paths(cur_sp_roots)
                if sp_diff:
                    self._record_watched_dirty("space", sp_diff)
            self._sync_space_watcher(resync_existing=False)

    def _execute_resume_under_lock(self, expected_epoch: Optional[int]) -> tuple[bool, bool]:
        """入選配expected_epoch -> 於共享安裝鎖下恢復靜默或觸發core安全停機並補發通知 -> 回(需重啟, 已重載)元組。"""
        res = self._dispatcher.execute_daemon_quiesce_resume(
            expected_epoch=expected_epoch, check_core_mutated=self._has_deferred_core_mutation, on_before_warmup=self._prepare_deferred_warmup_state,
        )
        if res.need_restart:
            self._log_daemon_event("core_restart", detail={"reason": "quiesce_resume_core_mutated"})
            self.request_shutdown(force=False)
            return (True, False)
        if res.started:
            self._consume_and_fire_post_boot_hooks()
            pending_cfg = self._dirty.drain_notify_config_paths()
            if pending_cfg:
                self._run_async_config_notifications(pending_cfg)
            return (False, True)
        return (False, False)

    def _run_pending_warmup_or_resume(self, due_epoch: Optional[int]) -> None:
        """入選配到期epoch -> 取得共享安裝鎖後執行到期靜默自動恢復或延遲啟動預熱 -> 回None。"""
        inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.05)
        if cancelled:
            return
        if inst_lk is None:
            if due_epoch is not None:
                self._dispatcher.reload_gate.postpone_due_lease(due_epoch, 0.05)
            return
        try:
            if due_epoch is not None:
                _ = self._execute_resume_under_lock(due_epoch)
            else:
                self._run_locked_boot_warmup(deferred_boot=True)
        finally:
            inst_lk.release()

    def _resume_from_quiesce_detailed(self, *, expected_epoch: Optional[int] = None) -> tuple[bool, bool]:
        """入選配expected_epoch -> 核對世代後取共享安裝鎖執行恢復，鎖忙則排入延遲恢復 -> 回(需重啟, 已重載)元組。"""
        if expected_epoch is not None:
            require_pure_int(expected_epoch, "expected_epoch", min_val=0)
        with self._cond:
            if self._stopping or self._stopped:
                return (False, False)
        inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.05)
        if cancelled:
            return (False, False)
        if inst_lk is None:
            scheduled = self._dispatcher.reload_gate.schedule_deferred_resume(expected_epoch)
            if scheduled:
                self._wake_cond()
            return (False, False)
        try:
            return self._execute_resume_under_lock(expected_epoch)
        finally:
            inst_lk.release()

    def resume_from_quiesce(self, *, expected_epoch: Optional[int] = None) -> bool:
        """入選配expected_epoch -> 解除全域QUIESCED並回報是否觸發core異動安全停機 -> 回bool。"""
        return self._resume_from_quiesce_detailed(expected_epoch=expected_epoch)[0]

    def snapshot_status(self) -> DaemonStatusSnapshot:
        """入self -> 彙整端點、容器有效態、活躍回合、在途任務、資源鎖、靜默態與效能剖析摘要 -> 回凍結DaemonStatusSnapshot。"""
        ep = self._listener.endpoint
        t1_workers = self._dispatcher.tier1_pool.active_worker_snapshots()
        deg_mods = tuple(sorted(str(m) for m in self._dispatcher.container_lifecycle.degraded_modules.keys()))
        prof_summary = self._profiler_ring_buffer.summarize()
        active_locks, quiesce_state = self._dispatcher.snapshot_execution_state()
        self._sync_long_period_ttl_exemption()
        periodic_scheds = self._periodic_loop.snapshot_schedules()
        raw_rss_kb = read_process_rss_kb()
        daemon_rss_mb = (
            round(max(0.0, float(raw_rss_kb) / 1024.0), 2)
            if (isinstance(raw_rss_kb, (int, float)) and not isinstance(raw_rss_kb, bool) and math.isfinite(float(raw_rss_kb)) and raw_rss_kb > 0)
            else 0.0
        )
        now = time.monotonic()
        with self._cond:
            eff_ttl_rem = None if self._long_period_ttl_exempt else self._idle_monitor.remaining_sec()
            cur_state = self._effective_state_locked()
            active_fg = self._active_fg_calls
            active_bg = self._active_bg_turns
            queued_bg = len(self._deferred_ev_queue)
            tasks_handled = self._tasks_handled
            bg_err_cnt = len(self._bg_error_diags)
            recent_bg_errs = tuple(self._recent_bg_errors)
            in_flight_rows: list[JsonObject] = [
                {
                    "call_id": entry.call_id,
                    "trace_id": entry.trace_id,
                    "task_id": entry.task_id,
                    "priority": entry.priority,
                    "stage": entry.stage,
                    "elapsed_ms": max(0, int((now - entry.started_at) * 1000.0)),
                }
                for entry in self._active_rpc_calls.values()
            ]
        in_flight_rows.sort(key=_in_flight_sort_key)
        return DaemonStatusSnapshot(
            state=cur_state, pid=ep.pid if ep is not None else os.getpid(),
            boot_id=ep.boot_id if ep is not None else self._boot_id, port=ep.port if ep is not None else 0,
            uptime_sec=max(0.0, now - self._started_at), idle_ttl_remaining_sec=eff_ttl_rem,
            active_foreground_calls=active_fg, tasks_handled=tasks_handled,
            active_tier1_workers=t1_workers, degraded_modules=deg_mods, background_error_count=bg_err_cnt,
            profiler_summary=prof_summary, recent_background_errors=recent_bg_errs,
            in_flight_tasks=tuple(in_flight_rows[:_MAX_IN_FLIGHT_TASKS_SNAPSHOT]),
            active_locks=active_locks, quiesce_state=quiesce_state,
            daemon_rss_mb=daemon_rss_mb, total_in_flight_tasks=len(in_flight_rows),
            active_background_turns=active_bg, queued_background_events=queued_bg,
            periodic_schedules=periodic_scheds,
        )

    def on_call(
        self, stream_id: int, payload: JsonObject, ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None], peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入串流號、負載與收單/進度回呼 -> 過RPC閘門、刷收單幀並委派invoke_daemon_rpc執行 -> 回(是否保持連線, 回覆dict)。"""
        _ = stream_id
        task_id_raw, prop_raw = payload.get("task_id"), payload.get("propagation")
        task_id_str = task_id_raw if isinstance(task_id_raw, str) else ""
        try:
            target_mod = TaskId(task_id_raw).module_id if isinstance(task_id_raw, str) else CORE_MODULE_ID
        except ValueError:
            target_mod = CORE_MODULE_ID
        prop: Optional[CallPropagationContext] = None
        if isinstance(prop_raw, Mapping):
            try:
                prop = DataclassCodec.decode_envelope(CallPropagationContext, prop_raw)
            except (YscbError, KeyError, TypeError, ValueError):
                prop = None
        is_bg = payload.get("priority") == ExecutionPriority.BACKGROUND.value
        prio_str = ExecutionPriority.BACKGROUND.value if is_bg else ExecutionPriority.FOREGROUND.value
        call_id = (prop.turn_id if prop is not None and prop.turn_id else "") or uuid.uuid4().hex
        trace_id = (prop.call_tree_id if prop is not None and prop.call_tree_id else "") or call_id
        admit_t0 = time.monotonic()
        raw_caller_tmo = payload.get("timeout_ms")
        caller_tmo_ms: Optional[int] = raw_caller_tmo if type(raw_caller_tmo) is int else None
        if caller_tmo_ms is not None and caller_tmo_ms <= 0:
            raise YscbError(ErrorCode.TASK_TIMEOUT, f"RPC call '{task_id_str}' timed out immediately.")
        pre_tmo_ms = self._resolve_rpc_admission_timeout_ms(task_id_str, payload)
        if pre_tmo_ms is not None and pre_tmo_ms <= 0:
            raise YscbError(ErrorCode.TASK_TIMEOUT, f"RPC call '{task_id_str}' timed out immediately.")
        admit_dl = (admit_t0 + ms_to_safe_sec(pre_tmo_ms)) if pre_tmo_ms is not None else None
        rpc_entry_key = uuid.uuid4().hex
        rpc_entry = _ActiveRpcEntry(
            call_id=call_id,
            trace_id=trace_id,
            task_id=task_id_str,
            priority=prio_str,
            started_at=admit_t0,
            stage="admitting",
        )
        with self._cond:
            self._active_rpc_calls[rpc_entry_key] = rpc_entry
        admitted = False
        try:
            admitted = self._wait_and_admit_rpc_call(
                target_mod,
                call_id,
                prop,
                is_bg,
                peer_cancel_token,
                deadline=admit_dl,
                task_label=task_id_str,
            )
            if not admitted:
                return (False, {"ok": False})
        finally:
            if not admitted:
                with self._cond:
                    self._active_rpc_calls.pop(rpc_entry_key, None)
        t0_ns = time.perf_counter_ns()
        rpc_ok = False
        rpc_err_code = ""
        rpc_disconnected = False
        try:
            with self._cond:
                rpc_entry.stage = "running"
            elapsed_ms = int((time.monotonic() - admit_t0) * 1000.0)
            post_tmo_ms = (
                self._resolve_rpc_admission_timeout_ms(task_id_str, payload)
                if elapsed_ms > 0
                else pre_tmo_ms
            )
            if post_tmo_ms is not None and (post_tmo_ms - elapsed_ms) <= 0:
                raise YscbError(
                    ErrorCode.TASK_TIMEOUT,
                    f"RPC call '{task_id_str}' timed out after {post_tmo_ms}ms waiting for daemon admission.",
                )
            eff_payload: JsonObject = payload
            if caller_tmo_ms is not None:
                rem_caller_ms = caller_tmo_ms - elapsed_ms
                if rem_caller_ms <= 0:
                    raise YscbError(
                        ErrorCode.TASK_TIMEOUT,
                        f"RPC call '{task_id_str}' timed out after {caller_tmo_ms}ms waiting for daemon admission.",
                    )
                eff_payload = {**payload, "timeout_ms": rem_caller_ms}
            if not ack_accepted():
                rpc_disconnected = True
                return (False, {"ok": False})
            with self._cond:
                self._tasks_handled += 1
                if not is_bg:
                    self._idle_monitor.record_external_activity()
            admit_wait_ms = round(max(0.0, (time.monotonic() - admit_t0) * 1000.0), 4)
            reply: DaemonRpcInvokeReply = self._dispatcher.invoke_daemon_rpc(
                eff_payload,
                peer_cancel_token,
                emit_progress,
                pre_turn_id=call_id,
                admission_wait_ms=admit_wait_ms,
            )
            rpc_ok = reply.ok
            rpc_err_code = reply.error.code.value if reply.error is not None else ""
            if reply.ok and (
                (target_mod == CORE_MODULE_ID and task_id_str not in _READONLY_CORE_RPC_TASKS)
                or any(
                    tid.module_id == CORE_MODULE_ID and tid.value not in _READONLY_CORE_RPC_TASKS
                    for _ws, tid in reply.invoked_tasks
                )
            ):
                self._sync_space_watcher(resync_existing=False)
            return (True, DataclassCodec.encode_envelope(reply))
        except BaseException as exc:
            rpc_err_code = safe_exception_summary(exc)
            raise
        finally:
            dur_ms = round(max(0.0, (time.perf_counter_ns() - t0_ns) / 1_000_000.0), 4)
            disconnected = rpc_disconnected or peer_cancel_token.is_cancelled
            lvl = LogLevel.INFO if (rpc_ok and not disconnected) else (LogLevel.WARNING if disconnected else LogLevel.ERROR)
            self._log_daemon_event(
                "rpc_done",
                level=lvl,
                trace_id=trace_id,
                task_id=task_id_str,
                detail={
                    "ok": rpc_ok,
                    "duration_ms": dur_ms,
                    "disconnected": disconnected,
                    "error_code": rpc_err_code,
                },
            )
            self._dispatcher.reload_gate.exit_rpc_call(target_mod, call_id)
            with self._cond:
                self._active_rpc_calls.pop(rpc_entry_key, None)
                if is_bg:
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                else:
                    self._active_fg_calls = max(0, self._active_fg_calls - 1)
                self._cond.notify_all()

    def _resolve_rpc_admission_timeout_ms(self, task_id_str: str, payload: JsonObject) -> Optional[int]:
        """入任務ID字串與請求負載 -> 合併呼叫端timeout_ms與路由預設逾時取較小正整數 -> 回毫秒int或None。"""
        raw_req_tmo = payload.get("timeout_ms")
        req_tmo = raw_req_tmo if type(raw_req_tmo) is int else None
        route_tmo: Optional[int] = None
        if task_id_str:
            for r_spec in self._dispatcher.list_route_specs():
                if r_spec.task_id.value == task_id_str:
                    route_tmo = r_spec.timeout_ms
                    break
        if req_tmo is not None and route_tmo is not None:
            return min(req_tmo, route_tmo)
        return req_tmo if req_tmo is not None else route_tmo

    def _wait_and_admit_rpc_call(
        self,
        target_mod: ModuleId,
        call_id: str,
        prop: Optional[CallPropagationContext],
        is_bg: bool,
        peer_cancel_token: CancellationToken,
        *,
        deadline: Optional[float] = None,
        task_label: str = "",
    ) -> bool:
        """入目標模組、call_id與傳播上下文 -> 於_cond等待閘門放行並登記活躍RPC呼叫 -> 回准入bool，逾時拋TASK_TIMEOUT。"""
        if peer_cancel_token.is_cancelled:
            return False
        reentrant, gate = prop is not None and (prop.is_nested_call or bool(prop.call_stack)), self._dispatcher.reload_gate
        unreg = peer_cancel_token.register_callback(lambda _p, _r: self._wake_cond())
        tracked_gate_wait = False
        try:
            with self._cond:
                while True:
                    if self._stopping or self._stopped or self._base_phase_locked() in (ContainerState.DRAINING, ContainerState.STOPPED) or peer_cancel_token.is_cancelled:
                        return False
                    wait_boot = self._deferred_boot_warmup and target_mod != CORE_MODULE_ID and not reentrant
                    if not wait_boot and not gate.is_rpc_call_gated(target_mod, prop) and gate.enter_rpc_call(target_mod, call_id, prop):
                        if is_bg:
                            self._active_bg_turns += 1
                        else:
                            self._active_fg_calls += 1
                        return True
                    if not tracked_gate_wait and gate.is_rpc_call_gated(target_mod, prop):
                        gate.enter_quiesce_waiter()
                        tracked_gate_wait = True
                    wait_slice = 0.05
                    if deadline is not None:
                        rem_sec = deadline - time.monotonic()
                        if rem_sec <= 0.0:
                            raise YscbError(
                                ErrorCode.TASK_TIMEOUT,
                                f"RPC call '{task_label}' timed out waiting for daemon admission.",
                            )
                        wait_slice = min(wait_slice, rem_sec)
                    wake = gate.next_quiesce_wakeup()
                    self._cond.wait(timeout=min(wait_slice, wake) if wake is not None else wait_slice)
        finally:
            if tracked_gate_wait:
                gate.exit_quiesce_waiter()
            unreg()

    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入控制訊框類型與負載 -> 經DataclassCodec嚴格解碼分派STOP/STATUS/QUIESCE/RESUME/RELOAD -> 回回應JsonObject。"""
        if kind == FrameKind.CONTROL_STATUS:
            return {"ok": False, "error": ErrorCode.CODEC_VALIDATION_FAILED.value, "message": "CONTROL_STATUS accepts no payload fields."} if payload else {"ok": True, "status": DataclassCodec.encode_envelope(self.snapshot_status())}
        ctrl_cls = {FrameKind.CONTROL_QUIESCE: DaemonQuiesceControl, FrameKind.CONTROL_RESUME: DaemonResumeControl, FrameKind.CONTROL_RELOAD: DaemonReloadControl, FrameKind.CONTROL_STOP: DaemonStopControl}.get(kind)
        if ctrl_cls is None:
            return {"ok": False, "error": ErrorCode.CODEC_VALIDATION_FAILED.value, "message": f"Unsupported control frame: {kind.value}"}
        try:
            ctrl = DataclassCodec.decode_envelope(ctrl_cls, payload)
        except (YscbError, KeyError, TypeError, ValueError) as exc:
            return {"ok": False, "error": ErrorCode.CODEC_VALIDATION_FAILED.value, "message": safe_exception_summary(exc)}
        if isinstance(ctrl, DaemonQuiesceControl):
            entered = self.quiesce(ctrl.lease_sec, drain_timeout_sec=ctrl.drain_timeout_sec)
            diags, cur_st = [DataclassCodec.encode_envelope(d) for d in self._dispatcher.drain_teardown_diagnostics()], self.snapshot_status().state.value
            return {"ok": True, "state": cur_st, "epoch": self.quiesce_epoch, "teardown_diagnostics": diags} if entered else {"ok": False, "state": cur_st, "error": "daemon_busy", "teardown_diagnostics": diags}
        if isinstance(ctrl, DaemonResumeControl):
            restart_required, reloaded = self._resume_from_quiesce_detailed(expected_epoch=ctrl.expected_epoch)
            diags = [DataclassCodec.encode_envelope(d) for d in self._dispatcher.drain_teardown_diagnostics()]
            return {"ok": True, "state": self.snapshot_status().state.value, "restart_required": restart_required, "reloaded": reloaded, "teardown_diagnostics": diags}
        if isinstance(ctrl, DaemonReloadControl):
            return self._handle_control_reload(ctrl)
        self.request_shutdown(force=ctrl.force)
        self._execute_full_shutdown(force=ctrl.force)
        with self._cond:
            return {"ok": True, "teardown_diagnostics": [DataclassCodec.encode_envelope(d) for d in self._shutdown_diagnostics]}

    def _handle_control_reload(self, ctrl: DaemonReloadControl) -> JsonObject:
        """入DaemonReloadControl -> 若涉core異動則安全停機退出，否則取共享安裝鎖重載模組與組態 -> 回狀態JsonObject。"""
        mods = frozenset(ctrl.modules)
        reload_all = not mods
        immediate_restart = False
        with self._cond:
            warm_dl = time.monotonic() + 1.0
            while (
                self._boot_warming_active
                and not self._deferred_boot_warmup
                and not self._dispatcher.reload_gate.is_globally_quiesced()
                and self._base_phase_locked() not in (ContainerState.DRAINING, ContainerState.STOPPED)
            ):
                rem_w = warm_dl - time.monotonic()
                if rem_w <= 0.0:
                    break
                self._cond.wait(timeout=min(0.02, rem_w))
            if self._base_phase_locked() in (ContainerState.DRAINING, ContainerState.STOPPED):
                return {"ok": False, "state": self._effective_state_locked().value, "error": "daemon_stopping"}
            if self._boot_warming_active or self._deferred_boot_warmup or self._dispatcher.reload_gate.is_globally_quiesced():
                self._dirty.add_reload(mods)
                self._cond.notify_all()
                return {"ok": True, "reloaded": False, "deferred": True, "restart_required": False}
            if CORE_MODULE_ID in mods:
                immediate_restart = True
            else:
                self._lifecycle_ops_in_flight += 1
        if immediate_restart:
            self._log_daemon_event("core_restart", detail={"reason": "explicit_core_reload"})
            self.request_shutdown(force=False)
            return {"ok": True, "reloaded": False, "restart_required": True}
        try:
            inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.25)
            if cancelled:
                return {"ok": False, "state": self.snapshot_status().state.value, "error": "daemon_stopping"}
            if inst_lk is None:
                self._dirty.add_reload(mods)
                self._wake_cond()
                return {"ok": True, "reloaded": False, "deferred": True, "restart_required": False}
            notify_after_reload: frozenset[HostPath] = frozenset()
            reload_resp: JsonObject
            try:
                if reload_all and self._has_deferred_core_mutation():
                    self._log_daemon_event("core_restart", detail={"reason": "reload_all_core_mutated"})
                    self.request_shutdown(force=False)
                    return {"ok": True, "reloaded": False, "restart_required": True}
                confirmed_cfg = self._apply_locked_module_reload(mods, reload_all=reload_all)
                notify_after_reload = confirmed_cfg
                reload_resp = {"ok": True, "reloaded": True, "restart_required": False, "teardown_diagnostics": [DataclassCodec.encode_envelope(d) for d in self._dispatcher.drain_teardown_diagnostics()]}
            finally:
                inst_lk.release()
            if notify_after_reload:
                self._run_async_config_notifications(notify_after_reload)
            return reload_resp
        finally:
            with self._cond:
                self._lifecycle_ops_in_flight = max(0, self._lifecycle_ops_in_flight - 1)
                self._cond.notify_all()

    def _resolve_effective_space_watch_roots(self) -> tuple[HostPath, ...]:
        """入self -> 自ConfigViewPort讀取動態空間監視根並過濾無連結存在的目錄 -> 回HostPath元組。"""
        if self._config_view is not None:
            try:
                raw_roots = self._config_view.get_module_value(CORE_MODULE_ID, "_yscb_space_watch_roots", None)
            except (Exception, SystemExit, GeneratorExit):
                raw_roots = None
            if isinstance(raw_roots, (list, tuple)):
                resolved: list[HostPath] = []
                for item in raw_roots:
                    if isinstance(item, HostPath):
                        resolved.append(item)
                    elif type(item) is str:
                        clean = item.strip()
                        if not clean:
                            continue
                        cand = Path(clean)
                        if not cand.is_absolute() or ((cand.drive or cand.anchor) and not cand.is_absolute()):
                            continue
                        try:
                            if has_symlink_raw_path(clean) or is_symlink_or_reparse(clean):
                                continue
                            resolved.append(HostPath(clean))
                        except (OSError, RuntimeError, ValueError):
                            continue
                return tuple(resolved)
        return self._watch_cfg.space_watch_roots

    def _space_watcher_ignored_dirs(self, space_roots: Sequence[HostPath]) -> frozenset[str]:
        """入空間監視根序列->僅回傳顯式組態忽略目錄（未注入 dir_pruner 時補嵌套 yscb_root 目錄名防掃描控制面）->回frozenset"""
        extra: set[str] = set(self._watch_cfg.space_ignored_dir_names)
        if self._watch_cfg.space_dir_pruner is None:
            ws_name = self._workspace_root.path.name
            if ws_name and any(
                self._workspace_root != r and r.path in self._workspace_root.path.parents
                for r in space_roots
            ):
                extra.add(ws_name)
        return frozenset(extra)

    def _sync_space_watcher(self, *, resync_existing: bool) -> None:
        """入resync_existing旗標 -> 持_space_watcher_lock比對目標監視根，變更時替換重啟監視器 -> 回None。"""
        with self._space_watcher_lock:
            desired = self._resolve_effective_space_watch_roots()
            with self._cond:
                if self._stopping or self._stopped:
                    return
                cur_watcher = self._space_watcher
                cur_roots = self._active_space_watch_roots
            if desired == cur_roots:
                if resync_existing and cur_watcher is not None and desired:
                    cur_watcher.resync_paths(desired)
                return
            echo_guard, deb = self._watch_cfg.echo_guard, self._watch_cfg.watcher_debounce_sec
            supp, poll = (echo_guard.is_suppressed if echo_guard is not None else None), self._watch_cfg.effective_poll_interval_sec()
            new_watcher: Optional[PollingDirectoryWatcher] = None
            if desired:
                new_watcher = PollingDirectoryWatcher(
                    desired,
                    lambda ps: self._record_watched_dirty("space", ps),
                    debounce_sec=deb,
                    poll_interval_sec=poll,
                    is_suppressed=supp,
                    ignored_dir_names=self._space_watcher_ignored_dirs(desired),
                    dir_pruner=self._watch_cfg.space_dir_pruner,
                )
                new_watcher.start()
            stop_new = False
            old_w: Optional[PollingDirectoryWatcher] = None
            with self._cond:
                if self._stopping or self._stopped:
                    stop_new = True
                else:
                    old_w = self._space_watcher
                    if old_w is not None and old_w in self._watchers:
                        self._watchers.remove(old_w)
                    if new_watcher is not None:
                        self._watchers.append(new_watcher)
                    self._space_watcher = new_watcher
                    self._active_space_watch_roots = desired
            if stop_new:
                if new_watcher is not None:
                    new_watcher.stop()
                return
            if old_w is not None:
                old_w.stop()

    def _start_watchers_only(self) -> None:
        """入self -> 建立並啟動輕量.modules與config兩組PollingDirectoryWatcher（大倉空間監視延至端點發布後同步啟動）-> 回None。"""
        echo_guard, deb = self._watch_cfg.echo_guard, self._watch_cfg.watcher_debounce_sec
        supp, poll = (echo_guard.is_suppressed if echo_guard is not None else None), self._watch_cfg.effective_poll_interval_sec()
        mods_hp = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        if mods_hp is not None and not is_symlink_or_reparse(str(mods_hp)):
            self._modules_watcher = PollingDirectoryWatcher((mods_hp,), lambda ps: self._record_watched_dirty("module", ps), debounce_sec=deb, poll_interval_sec=poll, is_suppressed=supp, ignored_dir_names=frozenset({"__pycache__"}))
            self._watchers.append(self._modules_watcher)
        if self._watch_cfg.config_watch_roots:
            self._config_watcher = PollingDirectoryWatcher(self._watch_cfg.config_watch_roots, lambda ps: self._record_watched_dirty("config", ps), debounce_sec=deb, poll_interval_sec=poll, is_suppressed=supp)
            self._watchers.append(self._config_watcher)
        started: list[PollingDirectoryWatcher] = []
        try:
            for w in self._watchers:
                w.start()
                started.append(w)
        except BaseException:
            for w in reversed(started):
                w.stop()
            raise

    def _record_watched_dirty(self, kind: str, paths: frozenset[HostPath]) -> None:
        """入髒路徑類別與HostPath集 -> 非停機時刷外部活動時鐘、寫入dirty累積器並喚醒監督迴圈 -> 回None。"""
        if not paths:
            return
        with self._cond:
            if self._stopping or self._stopped:
                return
            self._idle_monitor.record_external_activity()
            self._dirty.add_paths(kind, paths)
            self._cond.notify_all()
        self._log_daemon_event("watcher_dirty", detail={"kind": kind, "path_count": len(paths)})

    def _extract_touched_modules(self, batch: _DirtyBatch) -> frozenset[ModuleId]:
        """入_DirtyBatch -> 將異動檔案路徑映射回.modules下對應之受影響ModuleId集合 -> 回frozenset[ModuleId]。"""
        hp_root = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        mods_root = hp_root.path if hp_root is not None else None
        return frozenset(batch.reload_modules) | {mid for hp in batch.module_paths if (mid := _extract_module_id_under(hp, mods_root)) is not None}

    def _resync_modules_watcher(self, modules: Optional[frozenset[ModuleId]]) -> None:
        """入重載完成之ModuleId集 -> 清理dirty對應項目並通知_modules_watcher刷新基線快照 -> 回None。"""
        hp_root = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        mods_root = hp_root.path if hp_root is not None else None
        if not modules:
            self._dirty.clear_all_modules()
            if self._modules_watcher is not None and mods_root is not None:
                self._modules_watcher.resync_paths((HostPath(mods_root),))
            return
        self._dirty.prune_modules(modules, mods_root)
        if self._modules_watcher is not None and mods_root is not None:
            if sub_roots := tuple(r for m in modules if (r := try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME, str(m))) is not None):
                self._modules_watcher.resync_paths(sub_roots)

    def _apply_locked_module_reload(
        self,
        modules: frozenset[ModuleId],
        *,
        reload_all: bool,
        extra_config_paths: frozenset[HostPath] = frozenset(),
    ) -> frozenset[HostPath]:
        """入受影響模組集與全量旗標 -> 於共享安裝鎖下重載組態、路由與受影響模組並記錄剖析軌跡 -> 回待通知組態路徑集。"""
        target_mods = frozenset() if reload_all else modules
        mod_names = sorted(str(m) for m in target_mods)
        self._log_daemon_event("reload_start", detail={"reload_all": reload_all, "modules": mod_names})
        rel_prof = ProfilerSession(root_name="daemon.reload")
        rel_corr = InvocationCorrelationContext(
            trace_id=self._boot_id,
            daemon_boot_id=self._boot_id,
            exec_mode="daemon",
            profiler=rel_prof,
            flight_log_router=self._flight_log_router,
        )
        rss_before = read_process_rss_kb()
        t0_ns = time.perf_counter_ns()
        rel_ok = False
        rel_err: Optional[JsonObject] = None
        cfg_changed = False
        try:
            with active_invocation_correlation_scope(rel_corr):
                with rel_prof.scope_relative("Daemon/ResyncWatchers"):
                    self._resync_modules_watcher(None if reload_all else target_mods)
                    drained_cfg = self._dirty.drain_config_paths()
                    resynced_cfg = (
                        self._config_watcher.resync_paths(self._watch_cfg.config_watch_roots)
                        if (self._config_watcher is not None and self._watch_cfg.config_watch_roots)
                        else frozenset()
                    )
                touched_cfg = extra_config_paths | drained_cfg | resynced_cfg
                with rel_prof.scope_relative("Daemon/ReloadConfig"):
                    cfg_changed = (
                        self._dispatcher.reload_config_and_contributes(
                            changed_paths=[str(p) for p in sorted(touched_cfg, key=str)],
                            emit_event=False,
                        )
                        if touched_cfg
                        else False
                    )
                with rel_prof.scope_relative("Daemon/ReloadModules"):
                    self._dispatcher.reload_affected_modules(target_mods)
                with rel_prof.scope_relative("Daemon/RefreshTriggers"):
                    self._sync_space_watcher(resync_existing=False)
                    self._periodic_loop.refresh_schedules()
                    self._sync_long_period_ttl_exemption()
                rel_ok = True
                return touched_cfg if cfg_changed else frozenset()
        except BaseException as exc:
            rel_err = {"error": safe_exception_summary(exc)}
            raise
        finally:
            dur_ms = round(max(0.0, (time.perf_counter_ns() - t0_ns) / 1_000_000.0), 4)
            self._log_daemon_event(
                "reload_done",
                level=LogLevel.INFO if rel_ok else LogLevel.ERROR,
                detail={"reload_all": reload_all, "duration_ms": dur_ms, "config_changed": cfg_changed, "ok": rel_ok},
            )
            self._record_daemon_trace(
                "daemon.reload",
                rel_prof,
                duration_ms=dur_ms,
                rss_before=rss_before,
                ok=rel_ok,
                error_detail=rel_err,
            )

    def _process_dirty_batch(self, batch: _DirtyBatch) -> frozenset[HostPath]:
        """入_DirtyBatch -> 取共享安裝鎖偵測core異動安全停機、重載異動模組組態並派發watcher背景掃描 -> 回待通知組態路徑集。"""
        inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.1)
        if cancelled:
            return frozenset()
        requeue = inst_lk is None
        try:
            with self._cond:
                if self._stopping or self._stopped:
                    return frozenset()
                requeue = requeue or self._deferred_boot_warmup or self._dispatcher.reload_gate.is_globally_gated()
            if requeue:
                if batch.reload_all or batch.reload_modules:
                    self._dirty.add_reload(frozenset() if batch.reload_all else batch.reload_modules)
                for kind, paths in (("module", batch.module_paths), ("config", batch.config_paths), ("notify_config", batch.notify_config_paths), ("space", batch.space_paths)):
                    self._dirty.add_paths(kind, paths)
                return frozenset()
            touched_mods = self._extract_touched_modules(batch)
            if CORE_MODULE_ID in batch.reload_modules or ((batch.reload_all or CORE_MODULE_ID in touched_mods) and self._has_deferred_core_mutation()):
                self._log_daemon_event("core_restart", detail={"reason": "watcher_core_mutated"})
                self.request_shutdown(force=False)
                return frozenset()
            if CORE_MODULE_ID in touched_mods:
                self._resync_modules_watcher(frozenset({CORE_MODULE_ID}))
            non_core_mods = touched_mods - frozenset({CORE_MODULE_ID})
            pending_notify = set(batch.notify_config_paths) | set(self._dirty.drain_notify_config_paths())
            if batch.reload_all or non_core_mods:
                confirmed_cfg = self._apply_locked_module_reload(
                    non_core_mods,
                    reload_all=batch.reload_all,
                    extra_config_paths=batch.config_paths,
                )
                pending_notify.update(confirmed_cfg)
            elif batch.config_paths or pending_notify:
                resynced_cfg = (
                    self._config_watcher.resync_paths(self._watch_cfg.config_watch_roots)
                    if (self._config_watcher is not None and self._watch_cfg.config_watch_roots)
                    else frozenset()
                )
                drained_cfg = self._dirty.drain_config_paths()
                touched_cfg = batch.config_paths | resynced_cfg | drained_cfg
                if touched_cfg:
                    if self._dispatcher.reload_config_and_contributes(
                        changed_paths=[str(p) for p in sorted(touched_cfg, key=str)],
                        emit_event=False,
                    ):
                        pending_notify.update(touched_cfg)
                self._sync_space_watcher(resync_existing=False)
                self._periodic_loop.refresh_schedules()
                self._sync_long_period_ttl_exemption()
            if pending_notify or batch.reload_all or non_core_mods:
                self._refresh_offline_sync_fp()
            sp_tid = self._watch_cfg.on_space_changed_task
            if batch.space_paths and sp_tid is not None:
                if self._dispatcher.reload_gate.is_call_gated_for_quiesce(sp_tid.module_id):
                    self._record_watched_dirty("space", batch.space_paths)
                else:
                    self._dispatch_bg_task(sp_tid, {"changed_paths": [str(p) for p in sorted(batch.space_paths, key=str)], "startup_catchup": False}, detached=True)
            return frozenset(pending_notify)
        finally:
            if inst_lk is not None:
                inst_lk.release()

    def _register_bg_in_flight_locked(self, task_id: str) -> str:
        """入內部背景任務識別碼 -> 持_cond登記至_active_rpc_calls納入in_flight_tasks快照 -> 回entry_key。"""
        call_id = f"bg-{uuid.uuid4().hex[:12]}"
        entry_key = f"{call_id}:{uuid.uuid4().hex}"
        self._active_rpc_calls[entry_key] = _ActiveRpcEntry(
            call_id=call_id,
            trace_id=call_id,
            task_id=task_id,
            priority=ExecutionPriority.BACKGROUND.value,
            started_at=time.monotonic(),
            stage="running",
        )
        return entry_key

    def _dispatch_bg_task(self, task_id: TaskId, raw_input: JsonObject, *, detached: bool = False) -> None:
        """入TaskId、輸入字典與detached旗標 -> 容器就緒且未閘控時同步或開背景執行緒執行內部任務 -> 回None。"""
        with self._cond:
            if self._base_phase_locked() != ContainerState.READY or self._deferred_boot_warmup or self._dispatcher.reload_gate.is_call_gated_for_quiesce(task_id.module_id):
                return
            self._active_bg_turns += 1
            bg_in_flight_key = self._register_bg_in_flight_locked(str(task_id))

        def _run_bg_slot() -> None:
            try:
                self._run_acquired_bg_task(task_id, raw_input)
            finally:
                with self._cond:
                    self._active_rpc_calls.pop(bg_in_flight_key, None)
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()

        if not detached:
            _run_bg_slot()
            return
        try:
            threading.Thread(target=_run_bg_slot, name=f"yscb-daemon-bg-{task_id}", daemon=True).start()
        except BaseException:
            with self._cond:
                self._active_rpc_calls.pop(bg_in_flight_key, None)
                self._active_bg_turns = max(0, self._active_bg_turns - 1)
                self._cond.notify_all()
            raise

    def _run_acquired_bg_task(self, task_id: TaskId, raw_input: JsonObject) -> None:
        """入TaskId與輸入字典 -> 呼叫dispatcher.invoke記錄背景錯誤診斷並同步空間監視根 -> 回None。"""
        out = self._dispatcher.invoke(InvokeRequest(
            task_id=task_id, raw_input=raw_input, workspace_root=self._workspace_root, caller_cwd=self._workspace_root,
            priority=ExecutionPriority.BACKGROUND, propagation=CallPropagationContext(is_internal_trigger=True),
        ))
        if out.ok:
            self._sync_space_watcher(resync_existing=False)
        self._record_bg_diags(out.teardown_diagnostics, out.event_diagnostics, out.error if not out.ok else None)
