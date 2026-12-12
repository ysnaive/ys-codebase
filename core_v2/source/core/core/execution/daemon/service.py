"""職責:實作WorkspaceDaemon監督迴圈/背景觸發/單飛拉起/交棒,委派RuntimeDispatcher
信任:RPC/JSON/路徑經Codec與禁symlink校驗
並發:_handoff_lease_lock->_cond,檔案鎖置外;先釋鎖後交棒
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import signal
import stat
import threading
import time
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence
import uuid

from core.execution.lifecycle import ContainerState
from core.execution.rpc import (
    DAEMON_ENDPOINT_FILENAME, DAEMON_HANDOFF_FILENAME, DAEMON_SUBDIR, FrameKind, InboundCallHandler,
    RpcServerListener, build_daemon_endpoint_dict, build_handoff_lease_dict, probe_daemon_endpoint,
    read_active_handoff_boot_id,
)
from core.execution.runtime import (
    assert_kernel_or_host_control_caller,
    CONFIG_CHANGED_EVENT_ID, CORE_MODULE_ID, INSTALLER_LOCK_FILENAME, LOCKS_SUBDIR, MODULES_DIRNAME,
    CallPropagationContext, ConfigViewPort, DaemonRpcInvokeReply, DaemonSpawner, DeferredBackgroundSubscriberBatch, ExecutionPriority,
    InvokeRequest, RuntimeDispatcher, TaskRouteSpec, VfsEchoGuardPort, WorkerProcessSnapshot,
)
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES, FileLock, PollingDirectoryWatcher, atomic_write_json, has_symlink_raw_path,
    hash_nofollow_regular_sha256, is_atomic_staging_filename, is_symlink_or_reparse, read_json_dict,
    resolve_contained_subpath, silent_unlink_contained, try_acquire_contained_lock,
    try_resolve_contained_subpath, walk_nonsymlink_dir_tree,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, LogLevel, clamp_positive_sec, clamp_wait_sec, ms_to_safe_sec
from core.foundation.primitives import (
    IS_WINDOWS, MAX_SAFE_WAIT_SEC, HostPath, JsonObject, ModuleId, MutableJsonObject, TaskId,
    clone_strict_json_object, require_non_none, require_pure_bool, require_pure_int, require_pure_str,
    require_typed_tuple, safe_real_to_float,
)
from core.foundation.proc import SignalWakeupGuard, is_process_alive, read_flight_log_env, spawn_detached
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
_HANDOFF_LEASE_SUBPATH: tuple[str, str] = (DAEMON_SUBDIR, DAEMON_HANDOFF_FILENAME)
_DAEMON_LOCK_FILENAME: str = "daemon.lock"
_SPAWN_LOCK_FILENAME: str = "spawn.lock"
_SPAWN_LEASE_FILENAME: str = "spawn_lease.json"
_CORE_SIG_CACHE_FILENAME: Final[str] = "core_sig_cache.json"
_PERIODIC_STATE_FILENAME: Final[str] = "periodic_state.json"
_RECENT_BG_ERRORS_MAXLEN: Final[int] = 16
_RACY_CLEAN_WINDOW_NS: Final[int] = 20_000_000


@dataclass(frozen=True, slots=True)
class DaemonStatusSnapshot:
    """守護狀態/計數/工作者/剖析凍結快照,映射唯讀"""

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

    def __post_init__(self) -> None:
        """入self->驗非負int/夾限/tuple凍結摘要與近期背景錯誤->回None/拋錯"""
        if not isinstance(self.state, ContainerState):
            raise ValueError(f"DaemonStatusSnapshot.state must be ContainerState, got {self.state!r}")
        for iv, nm, mx in ((self.pid, "pid", None), (self.port, "port", 65535), (self.active_foreground_calls, "active_foreground_calls", None), (self.tasks_handled, "tasks_handled", None), (self.background_error_count, "background_error_count", None)):
            require_pure_int(iv, f"DaemonStatusSnapshot.{nm}", min_val=0, max_val=mx)
        object.__setattr__(self, "uptime_sec", clamp_wait_sec(self.uptime_sec, allow_inf=False, allow_none=False, label="uptime_sec"))
        if self.idle_ttl_remaining_sec is not None:
            object.__setattr__(self, "idle_ttl_remaining_sec", clamp_wait_sec(self.idle_ttl_remaining_sec, allow_inf=False, label="idle_ttl_remaining_sec"))
        require_pure_str(self.boot_id, "DaemonStatusSnapshot.boot_id")
        object.__setattr__(self, "active_tier1_workers", require_typed_tuple(self.active_tier1_workers, WorkerProcessSnapshot, "active_tier1_workers"))
        object.__setattr__(self, "degraded_modules", require_typed_tuple(self.degraded_modules, str, "degraded_modules"))
        cloned_summary = clone_strict_json_object(self.profiler_summary, label="DaemonStatusSnapshot.profiler_summary")
        object.__setattr__(self, "profiler_summary", MappingProxyType(cloned_summary))
        if isinstance(self.recent_background_errors, (str, bytes, bytearray, memoryview)) or not isinstance(self.recent_background_errors, Sequence):
            raise ValueError(f"DaemonStatusSnapshot.recent_background_errors must be a Sequence of JsonObject, got {self.recent_background_errors!r}")
        frozen_errors = tuple(
            MappingProxyType(clone_strict_json_object(item, label=f"DaemonStatusSnapshot.recent_background_errors[{idx}]"))
            for idx, item in enumerate(self.recent_background_errors)
        )
        object.__setattr__(self, "recent_background_errors", frozen_errors)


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
    """請求守護停機或核心交棒之凍結負載"""

    force: bool = False
    core_handoff: bool = False

    def __post_init__(self) -> None:
        """入self->驗force與handoff純bool->回None/拋錯"""
        require_pure_bool(self.force, "DaemonStopControl.force")
        require_pure_bool(self.core_handoff, "DaemonStopControl.core_handoff")


@dataclass(frozen=True, slots=True)
class DaemonWatcherConfig:
    """監視根/防抖輪詢秒/echo_guard/任務之凍結組態"""

    echo_guard: Optional[VfsEchoGuardPort] = None
    space_watch_roots: tuple[HostPath, ...] = ()
    config_watch_roots: tuple[HostPath, ...] = ()
    on_space_changed_task: Optional[TaskId] = None
    on_config_changed_task: Optional[TaskId] = None
    watcher_debounce_sec: float = 0.5
    poll_interval_sec: Optional[float] = None

    def __post_init__(self) -> None:
        """入self->驗HostPath元組/TaskId/正float->回None/拋錯"""
        object.__setattr__(self, "space_watch_roots", require_typed_tuple(self.space_watch_roots, HostPath, "space_watch_roots"))
        object.__setattr__(self, "config_watch_roots", require_typed_tuple(self.config_watch_roots, HostPath, "config_watch_roots"))
        for tv, lb in ((self.on_space_changed_task, "on_space_changed_task"), (self.on_config_changed_task, "on_config_changed_task")):
            if tv is not None and not isinstance(tv, TaskId):
                raise ValueError(f"{lb} must be TaskId or None.")
        object.__setattr__(self, "watcher_debounce_sec", clamp_positive_sec(self.watcher_debounce_sec, allow_inf=False, label="watcher_debounce_sec"))
        if self.poll_interval_sec is not None:
            object.__setattr__(self, "poll_interval_sec", clamp_positive_sec(self.poll_interval_sec, allow_inf=False, label="poll_interval_sec"))

    def effective_poll_interval_sec(self) -> float:
        """入self->取覆寫或防抖減半夾限0.02->回float"""
        if self.poll_interval_sec is not None:
            return max(0.02, self.poll_interval_sec)
        return max(0.02, min(2.0, self.watcher_debounce_sec * 0.5))


@dataclass(frozen=True, slots=True)
class _CoreFileSig:
    """核心檔size/sha256與不比較之mtime_ns/ino簽章"""
    mtime_ns: int = field(compare=False)
    size: int
    ino: int = field(compare=False)
    sha256: str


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


class SingleFlightDaemonSpawner(DaemonSpawner):
    """單飛啟動器,非阻塞spawn鎖與租約防啟動風暴"""

    def __init__(
        self, cache_dir: HostPath, daemon_argv_builder: Callable[[HostPath], Sequence[str]],
        *, lease_cooldown_sec: float = 1.5, sandbox_restricted: bool = False,
    ) -> None:
        """入cache/builder->驗身分夾限冷卻秒->回None/拋錯"""
        assert_kernel_or_host_control_caller("SingleFlightDaemonSpawner")
        self._cache_dir, self._argv_builder = cache_dir, daemon_argv_builder
        self._lease_cooldown_sec = clamp_wait_sec(lease_cooldown_sec, allow_inf=False, allow_none=False, label="lease_cooldown_sec")
        self._sandbox_restricted = sandbox_restricted

    def can_spawn_in_environment(self) -> bool:
        """入self->依沙盒旗標判可否拉起->回bool"""
        return not self._sandbox_restricted

    def try_spawn_background(self, workspace_root: HostPath) -> bool:
        """入root->驗身分探端點持spawn鎖拉起->回bool"""
        assert_kernel_or_host_control_caller("SingleFlightDaemonSpawner.try_spawn_background")
        if not self.can_spawn_in_environment() or probe_daemon_endpoint(self._cache_dir, workspace_root) is not None:
            return False
        try:
            lock = FileLock(resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LOCK_FILENAME), allow_transitions=False)
            if not lock.acquire(blocking=False):
                return False
        except (OSError, ValueError, YscbError):
            return False
        try:
            if probe_daemon_endpoint(self._cache_dir, workspace_root) is not None:
                return False
            lease_path = resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LEASE_FILENAME)
            now_epoch = time.time()
            if _is_spawn_lease_active(read_json_dict(lease_path), now_epoch, self._lease_cooldown_sec):
                return False
            spawned_pid = spawn_detached(list(self._argv_builder(workspace_root)), cwd=workspace_root)
            atomic_write_json(lease_path, {"spawned_epoch": now_epoch, "pid": spawned_pid})
            return True
        except (OSError, ValueError, YscbError):
            return False
        finally:
            lock.release()


def _is_spawn_lease_active(
    lease_data: Optional[JsonObject],
    now_epoch: float,
    cooldown_sec: float,
    *,
    ignore_pid: Optional[int] = None,
) -> bool:
    """入dict/時戳/冷卻秒->驗視窗內且PID存活->回bool"""
    if lease_data is None:
        return False
    ts_raw, pid_raw = lease_data.get("spawned_epoch", 0.0), lease_data.get("pid", 0)
    try:
        last_ts = safe_real_to_float(ts_raw)
    except ValueError:
        return False
    lease_pid = pid_raw if isinstance(pid_raw, int) and not isinstance(pid_raw, bool) else 0
    return (
        math.isfinite(last_ts)
        and lease_pid > 0
        and lease_pid != ignore_pid
        and 0.0 <= (now_epoch - last_ts) < cooldown_sec
        and is_process_alive(lease_pid)
    )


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
            for stale_tid in tuple(self._next_due.keys() | self._last_base.keys()):
                if stale_tid not in seen_ids:
                    self._next_due.pop(stale_tid, None)
                    self._last_base.pop(stale_tid, None)
            self._wake_seq += 1
            self._cond.notify_all()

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
                    done_now = time.monotonic()
                    if enabled and not self._stopped:
                        self._last_base[spec.task_id], self._next_due[spec.task_id] = done_now, done_now + interval
                    else:
                        self._next_due.pop(spec.task_id, None)
                        self._last_base.pop(spec.task_id, None)
                    self._wake_seq += 1
                    self._cond.notify_all()
                    return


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


def _write_handoff_lease(cache_dir: HostPath, old_boot_id: str, ttl_sec: float) -> None:
    """入cache/id/ttl->夾限原子寫交棒JSON->回None"""
    try:
        lease_file = resolve_contained_subpath(cache_dir, *_HANDOFF_LEASE_SUBPATH)
        clamped_ttl = clamp_positive_sec(ttl_sec, min_sec=0.5, max_sec=30.0, default_sec=10.0)
        atomic_write_json(lease_file, build_handoff_lease_dict(old_boot_id, time.time() + clamped_ttl))
    except (OSError, ValueError, YscbError):
        return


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


def _is_valid_sha256_hex(val: object) -> bool:
    """入val->驗64字元十六進位str->回bool"""
    return type(val) is str and len(val) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in val)


def _load_persisted_core_sig_cache(
    cache_dir: HostPath,
    core_root: HostPath,
) -> tuple[dict[str, _CoreFileSig], bool, int]:
    """入cache/root->防穿越讀雜湊快取與時戳->回tuple"""
    cache_hp = try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _CORE_SIG_CACHE_FILENAME)
    if cache_hp is None:
        return ({}, False, 0)
    try:
        cache_st = os.stat(str(cache_hp), follow_symlinks=False)
    except OSError:
        return ({}, False, 0)
    if not stat.S_ISREG(cache_st.st_mode):
        return ({}, False, 0)
    raw_doc = read_json_dict(cache_hp)
    if raw_doc is None:
        return ({}, False, 0)
    loaded: dict[str, _CoreFileSig] = {}
    core_root_str = str(core_root)
    for rel_key, item in raw_doc.items():
        if type(rel_key) is not str or not rel_key or rel_key.startswith(("/", "\\")):
            continue
        parts = rel_key.split("/")
        if any(not p or p in (".", "..") or "\\" in p for p in parts):
            continue
        if not isinstance(item, list) or len(item) != 4:
            continue
        m_ns, sz, ino, digest = item[0], item[1], item[2], item[3]
        if (
            type(m_ns) is not int
            or type(sz) is not int
            or type(ino) is not int
            or sz < 0
            or not _is_valid_sha256_hex(digest)
        ):
            continue
        loaded[os.path.join(core_root_str, *parts)] = _CoreFileSig(m_ns, sz, ino, str(digest))
    raw_scan_ns = raw_doc.get("__scan_started_ns__")
    eff_scan_ns = min(raw_scan_ns, cache_st.st_mtime_ns) if (type(raw_scan_ns) is int and raw_scan_ns > 0) else cache_st.st_mtime_ns
    return (loaded, True, eff_scan_ns)


def _save_persisted_core_sig_cache(
    cache_dir: HostPath,
    core_root: HostPath,
    snap: Mapping[str, _CoreFileSig],
    *,
    scan_started_ns: int = 0,
) -> None:
    """入cache/root/snap->濾相對路徑原子寫JSON->回None"""
    try:
        cache_hp = resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _CORE_SIG_CACHE_FILENAME)
        core_root_str = str(core_root)
        payload: MutableJsonObject = {}
        if scan_started_ns > 0:
            payload["__scan_started_ns__"] = scan_started_ns
        for fpath in sorted(snap.keys()):
            sig = snap[fpath]
            if not sig.sha256:
                continue
            rel_key = os.path.relpath(fpath, core_root_str).replace("\\", "/")
            if not rel_key or rel_key.startswith(".."):
                continue
            payload[rel_key] = [sig.mtime_ns, sig.size, sig.ino, sig.sha256]
        atomic_write_json(cache_hp, payload)
    except (OSError, ValueError, YscbError):
        return


def _scan_core_module_tree(
    workspace_root: HostPath,
    cached: Optional[Mapping[str, _CoreFileSig]] = None,
    *,
    cache_dir: Optional[HostPath] = None,
    persist_cache: bool = False,
    cached_at_ns: int = 0,
) -> dict[str, _CoreFileSig]:
    """入root/快取->禁symlink走訪搭20ms視窗雜湊->回dict"""
    core_hp = try_resolve_contained_subpath(workspace_root, MODULES_DIRNAME, str(CORE_MODULE_ID))
    if core_hp is None or not os.path.isdir(str(core_hp)):
        return {}
    eff_cached: Optional[Mapping[str, _CoreFileSig]] = cached
    cache_file_existed = False
    eff_cached_at_ns = cached_at_ns
    if eff_cached is None and cache_dir is not None:
        eff_cached, cache_file_existed, eff_cached_at_ns = _load_persisted_core_sig_cache(cache_dir, core_hp)
    now_ns = time.time_ns()
    cache_dirty = not cache_file_existed
    snap: dict[str, _CoreFileSig] = {}
    for cur_dir, entries in walk_nonsymlink_dir_tree(str(core_hp)):
        for ent in sorted(entries, key=lambda e: e.name):
            if ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ent.name) or ent.name.endswith(".pyc"):
                continue
            try:
                if ent.is_symlink() or is_symlink_or_reparse(ent.path) or ent.is_dir(follow_symlinks=False):
                    continue
                fpath = os.path.join(cur_dir, ent.name)
                st = os.stat(fpath, follow_symlinks=False)
            except OSError:
                continue
            prev = eff_cached.get(fpath) if eff_cached is not None else None
            is_racy = (now_ns - st.st_mtime_ns) < _RACY_CLEAN_WINDOW_NS or (
                eff_cached_at_ns > 0 and st.st_mtime_ns >= (eff_cached_at_ns - _RACY_CLEAN_WINDOW_NS)
            )
            if (
                prev is not None
                and not is_racy
                and bool(prev.sha256)
                and (prev.mtime_ns, prev.size, prev.ino) == (st.st_mtime_ns, st.st_size, st.st_ino)
            ):
                snap[fpath] = prev
            else:
                is_reg = not is_symlink_or_reparse(fpath) and stat.S_ISREG(st.st_mode)
                snap[fpath] = _CoreFileSig(
                    st.st_mtime_ns,
                    st.st_size,
                    st.st_ino,
                    hash_nofollow_regular_sha256(fpath, expected_stat=st) if is_reg else "",
                )
                cache_dirty = True
    if persist_cache and cache_dir is not None:
        if cache_dirty or eff_cached is None or set(snap.keys()) != set(eff_cached.keys()):
            _save_persisted_core_sig_cache(cache_dir, core_hp, snap, scan_started_ns=now_ns)
    return snap


class WorkspaceDaemon(InboundCallHandler):
    """每專案守護外殼,單一_cond協調RPC/監視/靜默/交棒"""

    def __init__(
        self, *, workspace_root: HostPath, cache_dir: HostPath, dispatcher: RuntimeDispatcher,
        config_view: Optional[ConfigViewPort] = None, watch_config: DaemonWatcherConfig = DaemonWatcherConfig(),
        self_restart_argv: Optional[Sequence[str]] = None,
        flight_log_router: Optional[FlightLogRouter] = None, daemon_boot_id: str = "",
    ) -> None:
        """入root/cache/dispatcher->驗身分建鎖與監視取基線->回None"""
        assert_kernel_or_host_control_caller("WorkspaceDaemon")
        require_pure_str(daemon_boot_id, "WorkspaceDaemon.daemon_boot_id")
        if flight_log_router is not None and not isinstance(flight_log_router, FlightLogRouter):
            raise ValueError("WorkspaceDaemon.flight_log_router must be FlightLogRouter or None.")
        self._workspace_root, self._cache_dir, self._dispatcher, self._config_view, self._watch_cfg = workspace_root, cache_dir, dispatcher, config_view, watch_config
        self._self_restart_argv = tuple(self_restart_argv) if self_restart_argv else None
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
        self._cond, self._handoff_lease_lock = threading.Condition(), threading.Lock()
        self._space_watcher_lock = threading.Lock()
        self._active_fg_calls = self._active_bg_turns = self._lifecycle_ops_in_flight = self._tasks_handled = self._quiesce_waiters = 0
        self._stopping = self._stopped = self._explicit_stop_latched = self._pending_core_handoff = False
        self._force_shutdown = self._supervisor_active = self._shutdown_started = self._dispatcher_stopped = False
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
        self._boot_core_snapshot_ns = time.time_ns()
        self._boot_sig_persisted = False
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
            self._boot_core_snapshot = _scan_core_module_tree(
                workspace_root,
                cache_dir=cache_dir,
                persist_cache=got_init_lk,
            )
            self._boot_sig_persisted = got_init_lk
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
        """入self->讀idle_timeout_sec夾限或回1800->回float|None"""
        default_ttl = 1800.0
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
        """入ttl/回呼->取daemon鎖啟服務跑監督釋鎖交棒->回0"""
        assert_kernel_or_host_control_caller("WorkspaceDaemon.run_forever")
        eff_ttl = ttl_override_sec if ttl_override_sec is not None else (None if console_mode else self._resolve_default_idle_ttl())
        norm_ttl = _normalize_idle_ttl_sec(eff_ttl)
        got_lock = self._daemon_lock.acquire(blocking=False)
        if not got_lock and read_active_handoff_boot_id(self._cache_dir) is not None:
            try:
                got_lock = self._daemon_lock.acquire(shared=False, blocking=True, timeout_sec=0.25)
            except YscbError:
                got_lock = False
        if not got_lock:
            return 0
        self._dispatcher.bind_daemon_observability(
            daemon_boot_id=self._boot_id,
            flight_log_router=self._flight_log_router,
            profiler_ring_buffer=self._profiler_ring_buffer,
        )
        self._dispatcher.bind_daemon_background_event_scheduler(self._enqueue_deferred_bg_event)
        if self._dispatcher.container_lifecycle.base_state == ContainerState.UNINITIALIZED:
            self._dispatcher.container_lifecycle.transition_boot_phase(ContainerState.BOOTING)
        if not self._boot_sig_persisted:
            core_hp = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME, str(CORE_MODULE_ID))
            if core_hp is not None and self._boot_core_snapshot:
                _save_persisted_core_sig_cache(
                    self._cache_dir,
                    core_hp,
                    self._boot_core_snapshot,
                    scan_started_ns=self._boot_core_snapshot_ns,
                )
            self._boot_sig_persisted = True
        pending_handoff = False
        handoff_argv: Optional[tuple[str, ...]] = None
        sig_guard: Optional[SignalWakeupGuard] = None
        try:
            sigs = (int(signal.SIGINT), int(signal.SIGTERM), int(signal.SIGBREAK)) if IS_WINDOWS else (int(signal.SIGINT), int(signal.SIGTERM))
            sig_guard = SignalWakeupGuard(sigs, self.request_shutdown, on_second_signal=lambda: self.request_shutdown(force=True))
            sig_guard.install()
            with self._cond:
                self._supervisor_active = True
            self._boot_and_publish_endpoint(norm_ttl, ready_callback)
            self._run_supervisor_loop()
            with self._cond:
                force_drain = self._force_shutdown
            self._execute_full_shutdown(force=force_drain)
            self._listener.flush_inbound_controls(timeout_sec=2.0)
        except BaseException as exc:
            self._log_daemon_event("crash", level=LogLevel.ERROR, detail={"error": safe_exception_summary(exc)})
            raise
        finally:
            try:
                if sig_guard is not None:
                    sig_guard.close()
                with self._cond:
                    self._supervisor_active = False
                    force_end = self._force_shutdown
                    self._cond.notify_all()
                self._execute_full_shutdown(force=force_end)
                self._listener.close_all()
                with self._cond:
                    pending_handoff = self._pending_core_handoff and not self._explicit_stop_latched
                    handoff_argv = self._self_restart_argv if pending_handoff else None
                    self._stopping = self._stopped = True
                    self._cond.notify_all()
            finally:
                silent_unlink_contained(self._cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
                self._daemon_lock.release()
        if pending_handoff:
            self._spawn_handoff_successor(handoff_argv or ())
        return 0

    def _run_supervisor_loop(self) -> None:
        """入self->_cond統籌TTL停機/租約恢復/預熱/髒批次->回None"""
        gate = self._dispatcher.reload_gate
        while True:
            due_epoch: Optional[int] = None
            dirty_batch: Optional[_DirtyBatch] = None
            probe_deferred_boot = stop_due_to_ttl = False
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
                    cand = self._dirty.drain()
                    if cand.has_any:
                        dirty_batch = cand
                        self._active_bg_turns += 1
                        self._lifecycle_ops_in_flight += 1
                if due_epoch is None and not stop_due_to_ttl and not probe_deferred_boot and dirty_batch is None:
                    wake_q = gate.next_quiesce_wakeup()
                    rem_ttl = None if ttl_exempt else (self._idle_monitor.remaining_sec() if base == ContainerState.READY else None)
                    ttl_s = min(MAX_SAFE_WAIT_SEC, max(0.01, rem_ttl)) if rem_ttl is not None else None
                    raw_sleep = min(wake_q, ttl_s) if (wake_q is not None and ttl_s is not None) else (wake_q if wake_q is not None else ttl_s)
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
                        self._lifecycle_ops_in_flight = max(0, self._lifecycle_ops_in_flight - 1)
                        self._active_bg_turns = max(0, self._active_bg_turns - 1)
                        self._cond.notify_all()
                if pending_cfg:
                    self._run_async_config_notifications(pending_cfg)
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
                            break
                        if self._stopping:
                            self._deferred_ev_queue.clear()
                            self._deferred_ev_worker_running = False
                            self._active_bg_turns = max(0, self._active_bg_turns - 1)
                            self._cond.notify_all()
                            return
                        self._cond.wait(timeout=0.05)
                rep = self._dispatcher.run_deferred_background_subscriber(next_batch)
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

    def _spawn_handoff_successor(self, handoff_argv: Sequence[str]) -> None:
        """入交棒啟動參數 -> 持spawn鎖確認無活躍租約後拉起繼任Daemon子進程 -> 回None。"""
        lock: Optional[FileLock] = None
        can_cleanup_handoff = False
        try:
            lock = FileLock(resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LOCK_FILENAME), allow_transitions=False)
            if not lock.acquire(shared=False, blocking=True, timeout_sec=0.5):
                return
            if probe_daemon_endpoint(self._cache_dir, self._workspace_root) is not None:
                return
            lease_path = resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LEASE_FILENAME)
            now_epoch = time.time()
            if _is_spawn_lease_active(read_json_dict(lease_path), now_epoch, 1.5, ignore_pid=os.getpid()):
                return
            if not handoff_argv:
                silent_unlink_contained(self._cache_dir, *_HANDOFF_LEASE_SUBPATH)
                return
            can_cleanup_handoff = True
            spawned_pid = spawn_detached(list(handoff_argv), cwd=self._workspace_root)
            can_cleanup_handoff = False
            atomic_write_json(lease_path, {"spawned_epoch": now_epoch, "pid": spawned_pid})
        except (OSError, ValueError, YscbError) as exc:
            if can_cleanup_handoff:
                silent_unlink_contained(self._cache_dir, *_HANDOFF_LEASE_SUBPATH)
            self._record_bg_diags(error=ErrorDetail(ErrorCode.TRANSPORT_LOST, f"Core handoff successor spawn failed: {safe_exception_summary(exc)}"))
        finally:
            if lock is not None:
                lock.release()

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
        rss_before = read_process_rss_kb()
        t0_ns = time.perf_counter_ns()
        boot_ok = False
        boot_err: Optional[JsonObject] = None
        try:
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
                silent_unlink_contained(self._cache_dir, *_HANDOFF_LEASE_SUBPATH)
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
        """入deferred_boot旗標 -> 於安裝共享鎖下檢查core異動交棒或預熱容器並觸發啟動後鉤子 -> 回None。"""
        with self._cond:
            if self._stopping or self._stopped or (deferred_boot and not self._deferred_boot_warmup):
                return
            self._boot_warming_active = True
        try:
            if self._has_deferred_core_mutation():
                self.request_shutdown(core_handoff=True)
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
                    self.request_shutdown(core_handoff=True)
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

    def request_shutdown(self, *, force: bool = False, core_handoff: bool = False) -> None:
        """入force與core_handoff純bool -> 驗控制面呼叫端後設停機交棒旗標並喚醒監督迴圈 -> 回None或拋錯。"""
        assert_kernel_or_host_control_caller("WorkspaceDaemon.request_shutdown")
        require_pure_bool(force, "WorkspaceDaemon.request_shutdown.force")
        require_pure_bool(core_handoff, "WorkspaceDaemon.request_shutdown.core_handoff")
        ep = self._listener.endpoint
        with self._handoff_lease_lock:
            with self._cond:
                if self._stopped:
                    return
                can_handoff = core_handoff and not self._explicit_stop_latched
                unlink_handoff = not core_handoff
            if can_handoff:
                _write_handoff_lease(self._cache_dir, ep.boot_id if ep is not None else self._boot_id, 10.0)
                self._log_daemon_event("handoff", detail={"core_handoff": True, "force": force})
            elif unlink_handoff:
                silent_unlink_contained(self._cache_dir, *_HANDOFF_LEASE_SUBPATH)
            with self._cond:
                if self._stopped:
                    if can_handoff:
                        silent_unlink_contained(self._cache_dir, *_HANDOFF_LEASE_SUBPATH)
                    return
                self._stopping = True
                if force:
                    self._force_shutdown = True
                if core_handoff and not self._explicit_stop_latched:
                    self._pending_core_handoff = True
                elif not core_handoff:
                    self._explicit_stop_latched, self._pending_core_handoff = True, False
                for tok in tuple(self._inst_wait_cancels):
                    tok.cancel(reason="Daemon shutdown requested.")
                self._cond.notify_all()
        self._listener.stop_accepting()
        if force:
            self._dispatcher.cancel_all_active_turns("Forced shutdown requested")
        self._periodic_loop.wake()

    def quiesce(self, lease_sec: float = 10.0, *, drain_timeout_sec: float = 3.0) -> bool:
        """入lease_sec與drain_timeout_sec -> 驗控制面身分後令閘門排空非core任務進入QUIESCED租約 -> 回bool。"""
        assert_kernel_or_host_control_caller("WorkspaceDaemon.quiesce")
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
        """入self -> 檢查dirty顯式core重載旗標或掃描core檔案樹雜湊異動 -> 有異動回True，否則回False。"""
        return (
            self._dirty.has_explicit_core_reload()
            or _scan_core_module_tree(
                self._workspace_root,
                cached=self._boot_core_snapshot,
                cached_at_ns=self._boot_core_snapshot_ns,
            ) != self._boot_core_snapshot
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
        """入選配expected_epoch -> 於共享安裝鎖下恢復靜默或觸發core交棒停機並補發通知 -> 回(已恢復, 交棒)元組。"""
        res = self._dispatcher.execute_daemon_quiesce_resume(
            expected_epoch=expected_epoch, check_core_mutated=self._has_deferred_core_mutation, on_before_warmup=self._prepare_deferred_warmup_state,
        )
        if res.need_handoff:
            self.request_shutdown(core_handoff=True)
            with self._cond:
                actual_handoff = self._pending_core_handoff
            return (actual_handoff, actual_handoff)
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
        """入選配expected_epoch -> 核對世代後取共享安裝鎖執行恢復，鎖忙則排入延遲恢復 -> 回(已處理, 交棒)元組。"""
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
        """入選配expected_epoch -> 驗控制面身分後解除全域QUIESCED並回報是否觸發core交棒 -> 回bool。"""
        assert_kernel_or_host_control_caller("WorkspaceDaemon.resume_from_quiesce")
        return self._resume_from_quiesce_detailed(expected_epoch=expected_epoch)[0]

    def snapshot_status(self) -> DaemonStatusSnapshot:
        """入self -> 彙整端點、容器有效態、活躍回合、Tier1快照、近期背景錯誤與效能剖析摘要 -> 回凍結DaemonStatusSnapshot。"""
        ep = self._listener.endpoint
        t1_workers = self._dispatcher.tier1_pool.active_worker_snapshots()
        deg_mods = tuple(sorted(str(m) for m in self._dispatcher.container_lifecycle.degraded_modules.keys()))
        prof_summary = self._profiler_ring_buffer.summarize()
        self._sync_long_period_ttl_exemption()
        with self._cond:
            eff_ttl_rem = None if self._long_period_ttl_exempt else self._idle_monitor.remaining_sec()
            return DaemonStatusSnapshot(
                state=self._effective_state_locked(), pid=ep.pid if ep is not None else os.getpid(),
                boot_id=ep.boot_id if ep is not None else self._boot_id, port=ep.port if ep is not None else 0,
                uptime_sec=max(0.0, time.monotonic() - self._started_at), idle_ttl_remaining_sec=eff_ttl_rem,
                active_foreground_calls=self._active_fg_calls, tasks_handled=self._tasks_handled,
                active_tier1_workers=t1_workers, degraded_modules=deg_mods, background_error_count=len(self._bg_error_diags),
                profiler_summary=prof_summary, recent_background_errors=tuple(self._recent_bg_errors),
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
        if not self._wait_and_admit_rpc_call(
            target_mod,
            call_id,
            prop,
            is_bg,
            peer_cancel_token,
            deadline=admit_dl,
            task_label=task_id_str,
        ):
            return (False, {"ok": False})
        t0_ns = time.perf_counter_ns()
        rpc_ok = False
        rpc_err_code = ""
        rpc_disconnected = False
        rpc_coalesced = False
        try:
            elapsed_ms = int((time.monotonic() - admit_t0) * 1000.0)
            post_tmo_ms = self._resolve_rpc_admission_timeout_ms(task_id_str, payload)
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
            reply: DaemonRpcInvokeReply = self._dispatcher.invoke_daemon_rpc(eff_payload, peer_cancel_token, emit_progress, pre_turn_id=call_id)
            rpc_ok = reply.ok
            rpc_coalesced = reply.coalesced
            rpc_err_code = reply.error.code.value if reply.error is not None else ""
            if reply.ok and (
                target_mod == CORE_MODULE_ID
                or any(tid.module_id == CORE_MODULE_ID for _ws, tid in reply.invoked_tasks)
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
                    "coalesced": rpc_coalesced,
                    "disconnected": disconnected,
                    "error_code": rpc_err_code,
                },
            )
            self._dispatcher.reload_gate.exit_rpc_call(target_mod, call_id)
            with self._cond:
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
        try:
            with self._cond:
                while True:
                    if self._explicit_stop_latched or self._base_phase_locked() in (ContainerState.DRAINING, ContainerState.STOPPED) or peer_cancel_token.is_cancelled:
                        return False
                    wait_boot = self._deferred_boot_warmup and target_mod != CORE_MODULE_ID and not reentrant
                    if not wait_boot and not gate.is_rpc_call_gated(target_mod, prop) and gate.enter_rpc_call(target_mod, call_id, prop):
                        if is_bg:
                            self._active_bg_turns += 1
                        else:
                            self._active_fg_calls += 1
                        return True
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
            handoff, reloaded = self._resume_from_quiesce_detailed(expected_epoch=ctrl.expected_epoch)
            diags = [DataclassCodec.encode_envelope(d) for d in self._dispatcher.drain_teardown_diagnostics()]
            return {"ok": True, "state": self.snapshot_status().state.value, "handoff": handoff, "reloaded": reloaded, "teardown_diagnostics": diags}
        if isinstance(ctrl, DaemonReloadControl):
            return self._handle_control_reload(ctrl)
        self.request_shutdown(force=ctrl.force, core_handoff=ctrl.core_handoff)
        self._execute_full_shutdown(force=ctrl.force)
        with self._cond:
            return {"ok": True, "teardown_diagnostics": [DataclassCodec.encode_envelope(d) for d in self._shutdown_diagnostics]}

    def _handle_control_reload(self, ctrl: DaemonReloadControl) -> JsonObject:
        """入DaemonReloadControl -> 若涉core異動則交棒停機，否則取共享安裝鎖重載模組與組態 -> 回狀態JsonObject。"""
        mods = frozenset(ctrl.modules)
        reload_all = not mods
        immediate_handoff = False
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
                return {"ok": True, "reloaded": False, "deferred": True}
            if CORE_MODULE_ID in mods:
                immediate_handoff = True
            else:
                self._lifecycle_ops_in_flight += 1
        if immediate_handoff:
            self.request_shutdown(core_handoff=True)
            with self._cond:
                return {"ok": True, "handoff": self._pending_core_handoff}
        try:
            inst_lk, cancelled = self._acquire_cancellable_shared_installer_lock(timeout_sec=0.25)
            if cancelled:
                return {"ok": False, "state": self.snapshot_status().state.value, "error": "daemon_stopping"}
            if inst_lk is None:
                self._dirty.add_reload(mods)
                self._wake_cond()
                return {"ok": True, "reloaded": False, "deferred": True}
            notify_after_reload: frozenset[HostPath] = frozenset()
            reload_resp: JsonObject
            try:
                if reload_all and self._has_deferred_core_mutation():
                    self.request_shutdown(core_handoff=True)
                    with self._cond:
                        return {"ok": True, "handoff": self._pending_core_handoff}
                confirmed_cfg = self._apply_locked_module_reload(mods, reload_all=reload_all)
                notify_after_reload = confirmed_cfg
                reload_resp = {"ok": True, "reloaded": True, "teardown_diagnostics": [DataclassCodec.encode_envelope(d) for d in self._dispatcher.drain_teardown_diagnostics()]}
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
        """入self -> 建立並啟動.modules、config與語意空間三組PollingDirectoryWatcher -> 回None。"""
        echo_guard, deb = self._watch_cfg.echo_guard, self._watch_cfg.watcher_debounce_sec
        supp, poll = (echo_guard.is_suppressed if echo_guard is not None else None), self._watch_cfg.effective_poll_interval_sec()
        mods_hp = try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        if mods_hp is not None and not is_symlink_or_reparse(str(mods_hp)):
            self._modules_watcher = PollingDirectoryWatcher((mods_hp,), lambda ps: self._record_watched_dirty("module", ps), debounce_sec=deb, poll_interval_sec=poll, is_suppressed=supp)
            self._watchers.append(self._modules_watcher)
        if self._watch_cfg.config_watch_roots:
            self._config_watcher = PollingDirectoryWatcher(self._watch_cfg.config_watch_roots, lambda ps: self._record_watched_dirty("config", ps), debounce_sec=deb, poll_interval_sec=poll, is_suppressed=supp)
            self._watchers.append(self._config_watcher)
        eff_space_roots = self._resolve_effective_space_watch_roots()
        if eff_space_roots:
            self._space_watcher = PollingDirectoryWatcher(eff_space_roots, lambda ps: self._record_watched_dirty("space", ps), debounce_sec=deb, poll_interval_sec=poll, is_suppressed=supp)
            self._active_space_watch_roots = eff_space_roots
            self._watchers.append(self._space_watcher)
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
        rss_before = read_process_rss_kb()
        t0_ns = time.perf_counter_ns()
        rel_ok = False
        rel_err: Optional[JsonObject] = None
        cfg_changed = False
        try:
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
        """入_DirtyBatch -> 取共享安裝鎖偵測core交棒、重載異動模組組態並派發watcher背景掃描 -> 回待通知組態路徑集。"""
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
                self.request_shutdown(core_handoff=True)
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

    def _dispatch_bg_task(self, task_id: TaskId, raw_input: JsonObject, *, detached: bool = False) -> None:
        """入TaskId、輸入字典與detached旗標 -> 容器就緒且未閘控時同步或開背景執行緒執行內部任務 -> 回None。"""
        with self._cond:
            if self._base_phase_locked() != ContainerState.READY or self._deferred_boot_warmup or self._dispatcher.reload_gate.is_call_gated_for_quiesce(task_id.module_id):
                return
            self._active_bg_turns += 1

        def _run_bg_slot() -> None:
            try:
                self._run_acquired_bg_task(task_id, raw_input)
            finally:
                with self._cond:
                    self._active_bg_turns = max(0, self._active_bg_turns - 1)
                    self._cond.notify_all()

        if not detached:
            _run_bg_slot()
            return
        try:
            threading.Thread(target=_run_bg_slot, name=f"yscb-daemon-bg-{task_id}", daemon=True).start()
        except BaseException:
            with self._cond:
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
