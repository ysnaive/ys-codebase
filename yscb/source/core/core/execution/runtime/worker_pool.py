"""職責:熱池(HotWorkerPool)與冷宿主(OneShotVenvHost)群組狀態機、指紋輪替與崩潰隔離;句柄/衍生/記憶體評估委派同層子模組。
信任:群組描述子與宿主環境經同層子模組淨化與指紋驗證。
並發:_state_cond管代次與退役排空,冷宿主以群組鎖護單飛。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import threading
import time
from typing import Callable, Optional, Sequence
import uuid

from core.execution.lifecycle import LifoResourceStack
from core.execution.rpc import InboundCallHandler, RemoteCallOutcome
from core.execution.runtime.context_vars import (
    active_step_invocation_scope,
    resolve_active_call_tree_id,
    resolve_active_profiler,
)
from core.execution.runtime.contracts import (
    EnvLeaseAcquireFn,
    EnvTouchUsedFn,
    ModuleDescriptor,
    WorkerProcessSnapshot,
    WorkerRecycleRecord,
)
from core.execution.runtime.coordinator import wait_on_event_with_cancel
from core.execution.runtime.services import BoundLocaleDialect
from core.execution.runtime.wire import (
    ModuleSdkCatalogEntry,
    WorkerCommandEnvelope,
    WorkerCommandKind,
    WorkerWarmupReply,
)
from core.execution.runtime.worker_handle import (
    ActiveWorkerHandle as _ActiveWorkerHandle,
    PoolHostCallbacks,
    RetiringGroupBusyError,
    WorkerCallSpec,
    abort_warmup_if_caller_stopped,
    filter_non_degraded_eager,
    invoke_worker_handle_with_taint,
    notify_handle_env_touched,
    prepare_worker_call,
    tier1_group_key_for,
    unload_module_on_handle,
)
from core.execution.runtime.worker_health import GroupMemoryHealthMonitor as _GroupMemoryHealthMonitor
from core.execution.runtime.worker_spawn import (
    WorkerSpawnOpts,
    compute_group_desc_fingerprint as _compute_group_desc_fingerprint,
    compute_group_meta_fingerprint as _compute_group_meta_fingerprint,
    spawn_connected_worker,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, DeadlineGuard, ms_to_safe_sec
from core.foundation.primitives import MAX_SAFE_WAIT_SEC
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import HostPath, ModuleId, require_non_none
from core.foundation.proc import HostMemorySnapshot, read_host_memory_info, read_pid_rss_kb

_GROUP_WARMUP_TIMEOUT_MS: int = 15000
_WARMUP_CANCEL_GRACE_MS: int = 200


@dataclass(slots=True)
class _GroupBootFlight:
    """單一Tier1群組並發啟動與預熱單飛協調槽；持done_event與取消權杖供同群組等待者合流。"""

    target_fp: str
    target_meta: Optional[str] = None
    sdk_catalog: Optional[tuple[ModuleSdkCatalogEntry, ...]] = None
    boot_tree_id: str = ""
    warming_handle: Optional[_ActiveWorkerHandle] = None
    cancel_token: CancellationToken = field(default_factory=CancellationToken)
    done_event: threading.Event = field(default_factory=threading.Event)
    error: Optional[BaseException] = None
    thread: Optional[threading.Thread] = None


class HotWorkerPool:
    """常駐Tier1子進程群組池；以_state_cond與每群組鎖統籌單飛啟動、指紋輪替、崩潰隔離重試與優雅退役。"""

    def __init__(
        self, workspace_root: HostPath, master_callback_handler: InboundCallHandler, *,
        host_callbacks: PoolHostCallbacks = PoolHostCallbacks(), lifo_stack: Optional[LifoResourceStack] = None,
        host_dir: Optional[HostPath] = None, daemon_boot_id: str = "", flight_log_config: Optional[JsonObject] = None,
        cache_dir: Optional[HostPath] = None,
    ) -> None:
        """入倉根、反向RPC處理器、宿主回呼與LIFO堆疊 -> 初始化條件變數、群組表與退役表 -> 回None。"""
        self._workspace_root, self._callback_handler, self._lifo_stack = workspace_root, master_callback_handler, lifo_stack
        self._host_dir = host_dir
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_config = flight_log_config
        self._cache_dir = cache_dir
        self._on_warmup_reply, self._on_module_crashed = host_callbacks.on_warmup_reply, host_callbacks.on_module_crashed
        self._is_module_degraded, self._is_module_quiesced = host_callbacks.is_module_degraded, host_callbacks.is_module_quiesced
        self._is_group_reloading, self._resolve_group_descs = host_callbacks.is_group_reloading, host_callbacks.resolve_group_descriptors
        self._on_teardown_diags = host_callbacks.on_teardown_diagnostics
        self._env_lease_acquire, self._env_touch_used = host_callbacks.env_lease_acquire, host_callbacks.env_touch_used
        self._resolve_sdk_catalog = host_callbacks.resolve_sdk_catalog
        self._state_cond = threading.Condition()
        self._gate_seq, self._closed, self._shutdown_grace_sec = 0, False, 1.0
        self._group_epochs: dict[str, int] = {}
        self._boot_flights: dict[str, _GroupBootFlight] = {}
        self._workers: dict[str, _ActiveWorkerHandle] = {}
        self._retiring_workers: dict[str, list[_ActiveWorkerHandle]] = {}
        self._deferred_retire_warmups: dict[str, tuple[tuple[ModuleDescriptor, ...], Optional[frozenset[ModuleId]]]] = {}
        self._mem_monitors: dict[str, _GroupMemoryHealthMonitor] = {}

    def _current_sdk_catalog(self) -> tuple[ModuleSdkCatalogEntry, ...]:
        """入self -> 透過宿主回呼取得全工作區公開SDK目錄快照 -> 回ModuleSdkCatalogEntry元組。"""
        return self._resolve_sdk_catalog() if self._resolve_sdk_catalog is not None else ()

    def update_observability(
        self,
        *,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
    ) -> None:
        """入daemon_boot_id與飛行日誌組態 -> 持_state_cond更新後續新衍生Worker之觀測注入設定 -> 回None。"""
        with self._state_cond:
            if daemon_boot_id:
                self._daemon_boot_id = daemon_boot_id
            if flight_log_config is not None:
                self._flight_log_config = flight_log_config

    def _register_spawned_worker_lifo(self, group_key: str, spawned: _ActiveWorkerHandle) -> None:
        """入群組鍵與新Worker句柄 -> 向容器LIFO堆疊註冊群組停機與已預熱模組反向卸載關閉器 -> 回None。"""
        if self._lifo_stack is None:
            return
        tag = f"tier1_pool.{group_key}"
        self._lifo_stack.pop_tagged_by_prefixes(frozenset({tag}))
        self._lifo_stack.push_diagnostic_closeable(tag, lambda: self._lifo_shutdown_handle(group_key, spawned))
        for mid in spawned.drain_warmed_lifo_order():
            self._push_module_lifo_closer(group_key, spawned, mid)

    def _push_module_lifo_closer(self, group_key: str, handle: _ActiveWorkerHandle, mod_id: ModuleId) -> None:
        """入群組鍵、句柄與ModuleId -> 將單一Tier1模組UNLOAD關閉器壓入容器LIFO堆疊 -> 回None。"""
        if self._lifo_stack is not None:
            self._lifo_stack.push_diagnostic_closeable(
                f"tier1_pool.{group_key}.{mod_id}",
                lambda m=mod_id, h=handle: unload_module_on_handle(h, m, timeout_sec=self._shutdown_grace_sec),
            )

    def _claim_and_push_hot_lifo(self, group_key: str, handle: _ActiveWorkerHandle, mod_id: ModuleId) -> None:
        """入群組鍵、句柄與ModuleId -> 持_state_cond去重認領已提交句柄模組並壓入LIFO卸載棧 -> 回None。"""
        with self._state_cond:
            if handle.record_or_claim_lifo_module(mod_id, is_committed=(self._workers.get(group_key) is handle)):
                self._push_module_lifo_closer(group_key, handle, mod_id)

    def warmup_group(self, group_descriptors: Sequence[ModuleDescriptor], only_modules: Optional[frozenset[ModuleId]] = None) -> None:
        """入群組描述子與選配模組白名單 -> 單飛啟動群組Worker並對指定模組發送WARMUP同步降級狀態 -> 回None或拋錯。"""
        if not group_descriptors or self._closed or (self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in group_descriptors)):
            return
        targets = tuple(
            d.module_id for d in group_descriptors
            if d.eager_warmup and (only_modules is None or d.module_id in only_modules)
            and (self._is_module_quiesced is None or not self._is_module_quiesced(d.module_id))
        )
        if not targets:
            return
        gkey = tier1_group_key_for(group_descriptors[0])
        with self._state_cond:
            if any(not h.is_stopped for h in self._live_retiring_locked(gkey)):
                self._deferred_retire_warmups[gkey] = (tuple(group_descriptors), only_modules)
                return
            self._deferred_retire_warmups.pop(gkey, None)
        guard = DeadlineGuard.from_timeout_ms(_GROUP_WARMUP_TIMEOUT_MS, None)
        warm_tree = resolve_active_call_tree_id() or f"t1boot-{uuid.uuid4().hex}"
        spec = WorkerCallSpec(
            group_descriptors=group_descriptors,
            command=WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=targets, trace_id=warm_tree),
            timeout_ms=_GROUP_WARMUP_TIMEOUT_MS,
            call_tree_id=warm_tree,
        )
        try:
            with active_step_invocation_scope(None, warm_tree):
                handle = self._ensure_worker(gkey, spec, guard=guard)
                pending = tuple(m for m in targets if m not in handle.warmed_modules and (self._is_module_degraded is None or not self._is_module_degraded(m)))
                if pending and not self._try_warmup_explicit_modules(handle, pending, guard, trace_id=warm_tree):
                    self._detach_worker_only(gkey, handle)
                    handle.terminate_when_healthy_drained(max_wait_sec=5.0)
                    self._ensure_worker(gkey, spec, guard=guard)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.DAEMON_UNAVAILABLE or (self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in group_descriptors)):
                return
            if self._on_module_crashed is not None:
                for mid in targets:
                    if self._is_module_degraded is None or not self._is_module_degraded(mid):
                        self._on_module_crashed(mid, ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Tier 1 warmup failed for '{mid}': {exc.detail.message}"))

    def active_bound_modules(self) -> frozenset[ModuleId]:
        """入self -> 持_state_cond彙整所有活躍與退役排空中Worker綁定之ModuleId集合 -> 回frozenset[ModuleId]。"""
        with self._state_cond:
            mods: set[ModuleId] = set()
            for wh in self._workers.values():
                mods.update(wh.bound_modules)
            for rlist in self._retiring_workers.values():
                for rh in rlist:
                    mods.update(rh.bound_modules)
            return frozenset(mods)

    def stop_groups_for_modules(
        self, modules: frozenset[ModuleId], all_descriptors: Sequence[ModuleDescriptor],
        *, grace_ms: int = 1000, drain_in_flight: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入目標模組集、全描述子與寬限毫秒 -> 遞增群組世代、摘除受影響Worker並執行排空停機或強殺 -> 回診斷元組。"""
        if isinstance(grace_ms, bool) or not isinstance(grace_ms, int) or grace_ms < 0:
            raise ValueError(f"grace_ms must be a non-negative int (not bool), got {grace_ms!r}")
        grace_s = ms_to_safe_sec(grace_ms, min_sec=0.1)
        target_groups = {tier1_group_key_for(d) for d in all_descriptors if d.module_id in modules and d.venv_python is not None}
        to_stop: list[tuple[str, _ActiveWorkerHandle]] = []
        existing_retiring: list[tuple[str, _ActiveWorkerHandle]] = []
        with self._state_cond:
            for g, wh in list(self._workers.items()):
                if bool(wh.bound_modules & modules):
                    target_groups.add(g)
            for g, rlist in list(self._retiring_workers.items()):
                if any(bool(rh.bound_modules & modules) for rh in rlist):
                    target_groups.add(g)
            boot_cancels: list[_GroupBootFlight] = []
            for g in target_groups:
                self._group_epochs[g] = self._group_epochs.get(g, 0) + 1
                fl = self._boot_flights.get(g)
                if fl is not None:
                    boot_cancels.append(fl)
                existing_retiring.extend((g, rh) for rh in self._live_retiring_locked(g))
                h = self._workers.pop(g, None)
                if h is not None:
                    self._retiring_workers.setdefault(g, []).append(h)
                    to_stop.append((g, h))
            if self._lifo_stack is not None and target_groups:
                self._lifo_stack.pop_tagged_by_prefixes(frozenset(f"tier1_pool.{g}" for g in target_groups))
            self._state_cond.notify_all()
        for fl in boot_cancels:
            fl.cancel_token.cancel(reason="Tier 1 group stopped.")
        join_sec = min(MAX_SAFE_WAIT_SEC, max(0.5, grace_s + 0.3))
        for fl in boot_cancels:
            if fl.thread is not None and fl.thread is not threading.current_thread() and fl.thread.is_alive():
                fl.thread.join(timeout=join_sec)
        if drain_in_flight:
            return self._retire_detached_handles(to_stop, grace_s)
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        with self._state_cond:
            for g in target_groups:
                self._deferred_retire_warmups.pop(g, None)
        for g, h in (*to_stop, *existing_retiring):
            try:
                diags.extend(h.shutdown(grace_sec=grace_s))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Worker '{g}' shutdown failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            finally:
                with self._state_cond:
                    self._live_retiring_locked(g)
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def _retire_detached_handles(self, pairs: Sequence[tuple[str, _ActiveWorkerHandle]], grace_sec: float) -> tuple[ErrorDetail, ...]:
        """入摘除之(群組鍵, 句柄)序列與寬限秒數 -> 逐一隔離觸發健康排空後停機，未即停者納入_retiring_workers追蹤 -> 回診斷元組。"""
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for g, h in pairs:
            try:
                stopped_now, sub_diags = h.shutdown_when_healthy_drained(
                    grace_sec=grace_sec, max_wait_sec=min(MAX_SAFE_WAIT_SEC, max(30.0, grace_sec)),
                    on_drained=lambda d, gk=g: self._on_retiring_handle_drained(gk, d),
                )
                if stopped_now:
                    diags.extend(sub_diags)
                    with self._state_cond:
                        self._live_retiring_locked(g)
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Worker '{g}' retire failed: {safe_exception_summary(exc)}")
                )
                with self._state_cond:
                    self._live_retiring_locked(g)
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def _any_quiesced(self, descriptors: Sequence[ModuleDescriptor]) -> bool:
        """入描述子序列 -> 透過宿主回呼檢查任一模組是否處於靜默阻斷態 -> 回bool。"""
        return self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in descriptors)

    def _on_retiring_handle_drained(self, group_key: str, diags: tuple[ErrorDetail, ...]) -> None:
        """入群組鍵與拆卸診斷 -> 回報非同步拆卸診斷並在有延遲重載預熱需求時觸發新群組預熱 -> 回None。"""
        if diags and self._on_teardown_diags is not None:
            self._on_teardown_diags(diags)
        deferred: Optional[tuple[tuple[ModuleDescriptor, ...], Optional[frozenset[ModuleId]]]] = None
        with self._state_cond:
            if not self._closed and not any(not h.is_stopped for h in self._live_retiring_locked(group_key)):
                deferred = self._deferred_retire_warmups.pop(group_key, None)
        if deferred is not None:
            fresh = self._resolve_group_descs(group_key, deferred[0]) if self._resolve_group_descs is not None else deferred[0]
            self.warmup_group(fresh, only_modules=deferred[1])

    def _lifo_shutdown_handle(self, group_key: str, handle: _ActiveWorkerHandle) -> tuple[ErrorDetail, ...]:
        """入群組鍵與句柄 -> 容器LIFO停機階段摘除句柄並執行寬限期優雅STOP -> 回診斷元組。"""
        with self._state_cond:
            if self._workers.get(group_key) is handle:
                self._workers.pop(group_key, None)
            grace_s = self._shutdown_grace_sec
        return handle.shutdown(grace_sec=grace_s)

    def active_worker_snapshots(self) -> tuple[WorkerProcessSnapshot, ...]:
        """入self -> 持_state_cond擷取各活躍群組PID、存活與記憶體健康遙測快照 -> 回WorkerProcessSnapshot元組。"""
        with self._state_cond:
            entries = tuple((k, h, self._mem_monitors.get(k)) for k, h in self._workers.items())
        snaps: list[WorkerProcessSnapshot] = []
        for k, h, mon in entries:
            alive = h.proc_tree.poll() is None and h.is_alive
            eff_pid = h.effective_pid
            live_rss_mb = (read_pid_rss_kb(eff_pid) / 1024.0) if alive else 0.0
            if mon is not None:
                telem = mon.snapshot_telemetry(live_rss_mb=live_rss_mb)
                rss_mb = telem.rss_mb
                base_mb = telem.baseline_rss_mb
                peak_mb = telem.peak_rss_mb
                rec_cnt = telem.recycle_count
                last_reason = telem.last_recycle_reason
            else:
                rss_mb = round(live_rss_mb, 1)
                base_mb = 0.0
                peak_mb = rss_mb
                rec_cnt = 0
                last_reason = None
            snaps.append(
                WorkerProcessSnapshot(
                    group=k,
                    pid=eff_pid,
                    alive=alive,
                    rss_mb=rss_mb,
                    baseline_rss_mb=base_mb,
                    peak_rss_mb=peak_mb,
                    recycle_count=rec_cnt,
                    last_recycle_reason=last_reason,
                )
            )
        return tuple(snaps)

    def sweep_idle_worker_memory(
        self,
        host_mem: Optional[HostMemorySnapshot] = None,
    ) -> tuple[WorkerRecycleRecord, ...]:
        """入選配宿主記憶體快照 -> 鎖外採樣各活躍群組RSS並原子摘除膨脹之空閒Worker -> 回WorkerRecycleRecord元組。"""
        with self._state_cond:
            if self._closed or not self._workers:
                return ()
            entries = tuple(
                (k, h, self._mem_monitors.setdefault(k, _GroupMemoryHealthMonitor()))
                for k, h in self._workers.items()
            )
        eff_host_mem = host_mem
        host_mem_loaded = host_mem is not None
        detached: list[tuple[str, _ActiveWorkerHandle, _GroupMemoryHealthMonitor, int, float, str]] = []
        for gkey, handle, mon in entries:
            pid = handle.effective_pid
            rss_kb = read_pid_rss_kb(pid)
            if rss_kb <= 0:
                continue
            rss_mb = rss_kb / 1024.0
            if not handle.is_idle_healthy():
                mon.record_sample(rss_mb, is_idle=False)
                continue
            if not host_mem_loaded:
                eff_host_mem = read_host_memory_info()
                host_mem_loaded = True
            should_recycle, reason = mon.evaluate(rss_mb, eff_host_mem, is_idle=True, commit_recycle=False)
            if not should_recycle:
                continue
            with self._state_cond:
                if self._closed or self._workers.get(gkey) is not handle:
                    continue
                if not handle.try_detach_if_idle():
                    continue
                self._workers.pop(gkey, None)
                self._group_epochs[gkey] = self._group_epochs.get(gkey, 0) + 1
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{gkey}"}))
                self._state_cond.notify_all()
            detached.append((gkey, handle, mon, pid, rss_mb, reason))
        recycled: list[WorkerRecycleRecord] = []
        deferred_base: Optional[BaseException] = None
        for gkey, handle, mon, pid, rss_mb, reason in detached:
            eff_base = mon.effective_baseline_mb
            mon.record_recycle(reason)
            diags: tuple[ErrorDetail, ...] = ()
            try:
                diags = handle.shutdown(grace_sec=1.0)
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags = (
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Idle worker '{gkey}' recycle shutdown failed: {safe_exception_summary(exc)}"),
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            if diags and self._on_teardown_diags is not None:
                self._on_teardown_diags(diags)
            recycled.append(
                WorkerRecycleRecord(
                    group=gkey,
                    pid=pid,
                    rss_mb=round(rss_mb, 1),
                    baseline_rss_mb=round(eff_base, 1),
                    reason=reason,
                )
            )
        if deferred_base is not None:
            raise deferred_base
        return tuple(recycled)

    def _find_reentrant_booting_worker(self, group_key: str, call_tree_id: str) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵與call_tree_id -> 查找同呼叫樹正在預熱鉤子中發起反向重入之啟動中Worker句柄 -> 回句柄或None。"""
        if not call_tree_id:
            return None
        with self._state_cond:
            fl = self._boot_flights.get(group_key)
            wh = (
                fl.warming_handle
                if (fl is not None and not fl.done_event.is_set() and fl.boot_tree_id == call_tree_id)
                else None
            )
        return wh if (wh is not None and wh.is_alive) else None

    def _find_reentrant_retiring_worker(
        self, group_key: str, turn_id: str, call_tree_id: str, *, allow_drain_bypass: bool = False,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、turn_id與call_tree_id -> 查找允許同回合/同樹重入完成收尾之預熱中或退役中Worker句柄 -> 回句柄或None。"""
        booting = self._find_reentrant_booting_worker(group_key, call_tree_id)
        if booting is not None:
            return booting
        if not turn_id and not call_tree_id and not allow_drain_bypass:
            return None
        with self._state_cond:
            candidates = list(self._live_retiring_locked(group_key))
            cur_w = self._workers.get(group_key)
            if cur_w is not None and not cur_w.is_alive:
                candidates.append(cur_w)
        return next((c for c in candidates if c.can_accept_reentrant_turn(turn_id, call_tree_id, allow_drain_bypass=allow_drain_bypass)), None)

    def _commit_spawned_worker_or_abort(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        spawned: _ActiveWorkerHandle,
        start_epoch: int,
        flight: _GroupBootFlight,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、描述子、新句柄與起始世代 -> 核對未關閉、未靜默且世代未變後提交入池並註冊LIFO，否則強殺廢棄 -> 回句柄或None。"""
        quiesced_now = self._any_quiesced(descriptors)
        init_rss_mb = read_pid_rss_kb(spawned.effective_pid) / 1024.0
        with self._state_cond:
            closed_or_q = self._closed or quiesced_now
            if (
                not closed_or_q
                and not flight.cancel_token.is_cancelled
                and self._boot_flights.get(group_key) is flight
                and self._group_epochs.get(group_key, 0) == start_epoch
                and group_key not in self._workers
            ):
                spawned.boot_epoch = start_epoch
                self._workers[group_key] = spawned
                self._register_spawned_worker_lifo(group_key, spawned)
                self._mem_monitors.setdefault(group_key, _GroupMemoryHealthMonitor()).reset_for_new_worker(init_rss_mb)
                return spawned
        spawned.kill_immediately()
        if closed_or_q:
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group shut down or quiesced during startup.")
        return None

    def _try_spawn_under_group_lock(
        self, group_key: str, descriptors: Sequence[ModuleDescriptor], allow_during_reload: bool, guard: DeadlineGuard,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、描述子與DeadlineGuard -> 協調單飛_GroupBootFlight啟動預熱或輪替指紋變更之舊Worker -> 回就緒句柄或None。"""
        cur_sdk_cat = self._current_sdk_catalog()
        has_eager, target_fp = (
            (any(d.eager_warmup for d in descriptors) and not allow_during_reload),
            _compute_group_desc_fingerprint(descriptors, cur_sdk_cat),
        )
        target_meta = _compute_group_meta_fingerprint(descriptors, cur_sdk_cat)
        mismatched_live: Optional[_ActiveWorkerHandle] = None
        with self._state_cond:
            cur_h = self._workers.get(group_key)
            if cur_h is not None and cur_h.is_alive and cur_h.boot_fingerprint != target_fp:
                self._group_epochs[group_key] = self._group_epochs.get(group_key, 0) + 1
                self._workers.pop(group_key, None)
                cur_h.mark_closing_for_reload()
                self._retiring_workers.setdefault(group_key, []).append(cur_h)
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{group_key}"}))
                self._state_cond.notify_all()
                mismatched_live = cur_h
        if mismatched_live is not None:
            mis_diags = self._retire_detached_handles(((group_key, mismatched_live),), 1.0)
            if mis_diags and self._on_teardown_diags is not None:
                self._on_teardown_diags(mis_diags)
        quiesced_now = self._any_quiesced(descriptors)
        reloading_now = self._is_group_reloading is not None and self._is_group_reloading(descriptors)
        ready_handle: Optional[_ActiveWorkerHandle] = None
        stale_handle: Optional[_ActiveWorkerHandle] = None
        superseded_flight: Optional[_GroupBootFlight] = None
        flight: Optional[_GroupBootFlight] = None
        retry_later, start_epoch, start_flight = False, 0, False
        with self._state_cond:
            if self._closed or quiesced_now:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group is shut down or quiesced.")
            if reloading_now and not allow_during_reload:
                retry_later = True
            else:
                existing = self._workers.get(group_key)
                if existing is not None and existing.is_alive and existing.boot_fingerprint == target_fp:
                    existing.boot_epoch = self._group_epochs.get(group_key, 0)
                    existing.boot_meta_key = target_meta
                    ready_handle = existing
                elif any(not h.is_stopped and (has_eager or h.is_closing_for_reload) for h in self._live_retiring_locked(group_key)):
                    retry_later = True
                else:
                    stale_handle = self._workers.pop(group_key, None) if existing is not None else None
                    flight = self._boot_flights.get(group_key)
                    if flight is not None and not flight.done_event.is_set() and flight.target_fp != target_fp:
                        superseded_flight, flight = flight, None
                    if stale_handle is not None or superseded_flight is not None:
                        self._group_epochs[group_key] = self._group_epochs.get(group_key, 0) + 1
                    start_epoch = self._group_epochs.get(group_key, 0)
                    if flight is None or flight.done_event.is_set():
                        b_tree = resolve_active_call_tree_id() or f"t1boot-{uuid.uuid4().hex}"
                        flight = _GroupBootFlight(
                            target_fp=target_fp,
                            target_meta=target_meta,
                            sdk_catalog=cur_sdk_cat,
                            boot_tree_id=b_tree,
                        )
                        self._boot_flights[group_key] = flight
                        start_flight = True
        if superseded_flight is not None:
            superseded_flight.cancel_token.cancel(reason="Tier 1 group fingerprint superseded.")
        if stale_handle is not None:
            stale_handle.kill_immediately()
        if ready_handle is not None or retry_later:
            return ready_handle
        flight = require_non_none(flight)
        if start_flight:
            th = threading.Thread(
                target=self._run_group_boot_flight, args=(group_key, tuple(descriptors), start_epoch, flight),
                name=f"yscb-t1-boot-{group_key}", daemon=True,
            )
            flight.thread = th
            try:
                th.start()
            except BaseException as exc:
                flight.thread = None
                flight.error = exc if isinstance(exc, Exception) else RuntimeError(safe_exception_summary(exc))
                flight.done_event.set()
                with self._state_cond:
                    if self._boot_flights.get(group_key) is flight:
                        self._boot_flights.pop(group_key, None)
                    self._state_cond.notify_all()
                raise
        rem_sec = (guard.deadline - time.monotonic()) if guard.deadline is not None else None
        if rem_sec is not None and rem_sec <= 0:
            raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out waiting for Tier 1 worker startup.")
        with resolve_active_profiler().scope_relative("WorkerSpawn", group_key):
            wait_on_event_with_cancel(flight.done_event, guard.cancel_token or CancellationToken(), rem_sec)
        if flight.error is not None:
            if isinstance(flight.error, (YscbError, TaskCancelledException)):
                raise flight.error
            raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker boot failed: {safe_exception_summary(flight.error)}")
        with self._state_cond:
            ready = self._workers.get(group_key)
            return ready if (ready is not None and ready.is_alive and ready.boot_fingerprint == target_fp) else None

    def _run_group_boot_flight(self, group_key: str, descriptors: tuple[ModuleDescriptor, ...], start_epoch: int, flight: _GroupBootFlight) -> None:
        """入群組鍵、描述子、起始世代與單飛槽 -> 執行子進程衍生預熱並設置done_event喚醒所有合流等待者 -> 回None。"""
        pool_guard = DeadlineGuard.from_timeout_ms(_GROUP_WARMUP_TIMEOUT_MS, flight.cancel_token)
        try:
            with active_step_invocation_scope(None, flight.boot_tree_id or None):
                spawned = self._spawn_and_warmup_worker(group_key, descriptors, pool_guard, flight=flight)
                _ = self._commit_spawned_worker_or_abort(group_key, descriptors, spawned, start_epoch, flight)
        except BaseException as exc:
            if not flight.cancel_token.is_cancelled:
                flight.error = exc
        finally:
            with self._state_cond:
                flight.warming_handle = None
                if self._boot_flights.get(group_key) is flight:
                    self._boot_flights.pop(group_key, None)
                self._state_cond.notify_all()
            flight.done_event.set()

    def _notify_env_touch_used(self, handle: _ActiveWorkerHandle) -> None:
        """入_ActiveWorkerHandle -> 委派notify_handle_env_touched刷新對應Tier1虛擬環境時戳 -> 回None。"""
        notify_handle_env_touched(self._env_touch_used, handle)

    def _bind_flight_warming_handle(
        self, flight: Optional[_GroupBootFlight], handle: Optional[_ActiveWorkerHandle],
    ) -> None:
        """入選配單飛槽與句柄 -> 持_state_cond綁定預熱中句柄供on_init/on_start反向RPC重入路由 -> 回None。"""
        if flight is not None:
            with self._state_cond:
                flight.warming_handle = handle

    def _spawn_hot_worker(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        guard: DeadlineGuard,
        *,
        flight: Optional[_GroupBootFlight] = None,
    ) -> _ActiveWorkerHandle:
        """入群組鍵、描述子與DeadlineGuard -> 以本池組態衍生已交握熱Worker，優先沿用單飛預算指紋 -> 回活躍句柄。"""
        sdk_cat = (
            flight.sdk_catalog
            if (flight is not None and flight.sdk_catalog is not None)
            else self._current_sdk_catalog()
        )
        pre_fp = (
            flight.target_fp
            if (flight is not None and flight.target_fp)
            else _compute_group_desc_fingerprint(descriptors, sdk_cat)
        )
        pre_meta = (
            flight.target_meta
            if (flight is not None and flight.target_meta is not None)
            else _compute_group_meta_fingerprint(descriptors, sdk_cat)
        )
        return spawn_connected_worker(
            workspace_root=self._workspace_root,
            descriptors=descriptors,
            master_callback_handler=self._callback_handler,
            opts=WorkerSpawnOpts(
                group_key,
                on_module_init=lambda h, mid: self._claim_and_push_hot_lifo(group_key, h, mid),
                host_dir=self._host_dir,
                env_lease_acquire=self._env_lease_acquire,
                daemon_boot_id=self._daemon_boot_id,
                flight_log_config=self._flight_log_config,
                cache_dir=self._cache_dir,
                sdk_catalog=sdk_cat,
                host_env=os.environ,
                precomputed_fingerprint=pre_fp,
                precomputed_meta_key=pre_meta,
            ),
            guard=guard,
        )

    def _spawn_and_warmup_worker(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        guard: DeadlineGuard,
        *,
        flight: Optional[_GroupBootFlight] = None,
    ) -> _ActiveWorkerHandle:
        """入群組鍵、描述子與DeadlineGuard -> 衍生交握Worker並批次預熱模組，若子進程崩潰則轉入逐模組隔離重試 -> 回就緒句柄。"""
        boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
        spawned = self._spawn_hot_worker(group_key, descriptors, guard, flight=flight)
        self._bind_flight_warming_handle(flight, spawned)
        try:
            eager_mods = filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced)
            if self._try_warmup_explicit_modules(spawned, eager_mods, guard, trace_id=boot_tid):
                return spawned
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            spawned.kill_immediately()
            raise
        self._bind_flight_warming_handle(flight, None)
        spawned.kill_immediately()
        return self._isolate_crashed_eager_and_respawn(group_key, descriptors, guard, flight=flight)

    def _try_warmup_explicit_modules(
        self,
        handle: _ActiveWorkerHandle,
        eager_mods: tuple[ModuleId, ...],
        guard: DeadlineGuard,
        *,
        trace_id: str = "",
    ) -> bool:
        """入句柄、模組元組與DeadlineGuard -> 發送WARMUP命令並將回報結果同步宿主降級表 -> 子進程存活回True，崩潰回False。"""
        if not eager_mods:
            return True
        rem_ms = guard.remaining_ms(10000, expired_message="Timed out before Tier 1 auto-warmup.")
        warm_cmd = WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=eager_mods, trace_id=trace_id)
        out = handle.channel.call(
            DataclassCodec.encode_envelope(warm_cmd),
            cancel_token=guard.cancel_token,
            timeout_ms=rem_ms,
            cancel_grace_ms=_WARMUP_CANCEL_GRACE_MS,
            trusted_payload=True,
        )
        abort_warmup_if_caller_stopped(handle, out, guard)
        if out.transport_lost or out.error_code is not None or out.result_payload is None:
            return False
        try:
            rep = DataclassCodec.decode_envelope(WorkerWarmupReply, out.result_payload)
        except YscbError:
            return False
        for mid in eager_mods:
            if str(mid) not in rep.degraded:
                handle.warmed_modules.add(mid)
        if self._on_warmup_reply is not None:
            self._on_warmup_reply(eager_mods, rep)
        return True

    def _probe_single_eager_module(
        self, probe_h: _ActiveWorkerHandle, mod_id: ModuleId, guard: DeadlineGuard, *, trace_id: str = "",
    ) -> tuple[bool, bool]:
        """入探針句柄、單一ModuleId與DeadlineGuard -> 單獨預熱探測該模組是否導致Worker進程崩潰 -> 回(進程存活, 預熱成功)元組。"""
        w_cmd = WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=(mod_id,), trace_id=trace_id)
        out = probe_h.channel.call(
            DataclassCodec.encode_envelope(w_cmd), cancel_token=guard.cancel_token,
            timeout_ms=guard.remaining_ms(5000, expired_message="Timed out during Tier 1 probe warmup."), cancel_grace_ms=_WARMUP_CANCEL_GRACE_MS,
            trusted_payload=True,
        )
        abort_warmup_if_caller_stopped(probe_h, out, guard)
        if out.transport_lost or out.error_code is not None or out.result_payload is None:
            if self._on_module_crashed is not None:
                self._on_module_crashed(mod_id, ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{mod_id}' crashed during Tier 1 warmup."))
            return (False, False)
        try:
            rep = DataclassCodec.decode_envelope(WorkerWarmupReply, out.result_payload)
        except YscbError as exc:
            if self._on_module_crashed is not None:
                self._on_module_crashed(mod_id, exc.detail)
            return (False, False)
        mod_healthy = str(mod_id) not in rep.degraded
        if mod_healthy:
            probe_h.warmed_modules.add(mod_id)
        if self._on_warmup_reply is not None:
            self._on_warmup_reply((mod_id,), rep)
        return (True, mod_healthy)

    # Why: 共置群組預熱若因單一模組崩潰拖垮子進程，須逐一探測隔離毒丸模組為 WORKER_CRASHED 後重啟健康同儕。
    def _isolate_crashed_eager_and_respawn(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        guard: DeadlineGuard,
        *,
        flight: Optional[_GroupBootFlight] = None,
    ) -> _ActiveWorkerHandle:
        """入群組鍵、描述子與DeadlineGuard -> 逐一隔離引發崩潰之毒丸模組標記WORKER_CRASHED後重啟乾淨群組Worker -> 回就緒句柄或拋錯。"""
        probe_h: Optional[_ActiveWorkerHandle] = None
        healthy_mods: list[ModuleId] = []
        warmed_on_probe: set[ModuleId] = set()
        try:
            for mod_id in filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced):
                if probe_h is None:
                    probe_h = self._spawn_hot_worker(group_key, descriptors, guard, flight=flight)
                    self._bind_flight_warming_handle(flight, probe_h)
                boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
                alive, mod_ok = self._probe_single_eager_module(probe_h, mod_id, guard, trace_id=boot_tid)
                if not alive:
                    self._bind_flight_warming_handle(flight, None)
                    probe_h.kill_immediately()
                    probe_h = None
                    warmed_on_probe.clear()
                elif mod_ok:
                    healthy_mods.append(mod_id)
                    warmed_on_probe.add(mod_id)
            if probe_h is not None:
                boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
                missing = tuple(m for m in healthy_mods if m not in warmed_on_probe)
                if not missing or self._try_warmup_explicit_modules(probe_h, missing, guard, trace_id=boot_tid):
                    return probe_h
                self._bind_flight_warming_handle(flight, None)
                probe_h.kill_immediately()
                probe_h = None
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            if probe_h is not None:
                probe_h.kill_immediately()
            raise
        boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
        fresh = self._spawn_hot_worker(group_key, descriptors, guard, flight=flight)
        self._bind_flight_warming_handle(flight, fresh)
        try:
            eager_mods = filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced)
            if not self._try_warmup_explicit_modules(fresh, eager_mods, guard, trace_id=boot_tid):
                self._bind_flight_warming_handle(flight, None)
                fresh.kill_immediately()
                raise YscbError(ErrorCode.WORKER_CRASHED, f"Respawned worker '{group_key}' failed auto-warmup.")
            return fresh
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            fresh.kill_immediately()
            raise

    def _wait_if_group_reloading(self, group_key: str, descriptors: Sequence[ModuleDescriptor], guard: DeadlineGuard) -> None:
        """入群組鍵、描述子與DeadlineGuard -> 當目標群組正處重載閘控時於_state_cond限時等待放行 -> 回None，逾時拋錯。"""
        while not self._closed:
            with self._state_cond:
                seen_seq = self._gate_seq
            if not (self._is_group_reloading is not None and self._is_group_reloading(descriptors)) or self._closed:
                return
            if guard.cancel_token is not None:
                guard.cancel_token.raise_if_cancelled()
            if guard.deadline is not None and time.monotonic() >= guard.deadline:
                raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for group '{group_key}' reload.")
            with self._state_cond:
                if not self._closed and self._gate_seq == seen_seq:
                    self._state_cond.wait(timeout=0.02)

    def _ensure_worker(self, group_key: str, spec: WorkerCallSpec, *, guard: DeadlineGuard) -> _ActiveWorkerHandle:
        """入群組鍵、WorkerCallSpec與DeadlineGuard -> 優先匹配重入句柄，遇退役忙碌拋RetiringGroupBusyError否則確保就緒句柄 -> 回句柄。"""
        allow_during_reload = (spec.command.action == WorkerCommandKind.WARMUP) or spec.bypass_reload_gate
        while True:
            cur_descs = (
                self._resolve_group_descs(group_key, spec.group_descriptors)
                if (self._resolve_group_descs is not None and spec.command.action != WorkerCommandKind.WARMUP)
                else spec.group_descriptors
            )
            if cur_descs:
                group_key = tier1_group_key_for(cur_descs[0])
            if not allow_during_reload:
                self._wait_if_group_reloading(group_key, cur_descs, guard)
                cur_descs = (
                    self._resolve_group_descs(group_key, spec.group_descriptors)
                    if (self._resolve_group_descs is not None and spec.command.action != WorkerCommandKind.WARMUP)
                    else spec.group_descriptors
                )
                if cur_descs:
                    group_key = tier1_group_key_for(cur_descs[0])
            has_eager = any(d.eager_warmup for d in cur_descs) and not spec.bypass_reload_gate
            cur_meta_key = _compute_group_meta_fingerprint(cur_descs, self._current_sdk_catalog())
            quiesced_now = self._any_quiesced(cur_descs)
            with self._state_cond:
                if self._closed or quiesced_now:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group is shut down or quiesced.")
                fast = self._workers.get(group_key)
                cur_epoch = self._group_epochs.get(group_key, 0)
                if (
                    fast is not None
                    and fast.is_alive
                    and fast.boot_epoch == cur_epoch
                    and fast.boot_meta_key == cur_meta_key
                ):
                    return fast
                need_wait = any(not h.is_stopped and (h.is_closing_for_reload or (has_eager and not spec.bypass_reload_gate)) for h in self._live_retiring_locked(group_key))
                if spec.forbid_retiring_wait and need_wait:
                    raise RetiringGroupBusyError(group_key)
            if need_wait:
                self._await_retiring_group_stopped(group_key, cancel_token=guard.cancel_token, timeout_ms=guard.remaining_ms(spec.timeout_ms))
            spawned = self._try_spawn_under_group_lock(group_key, cur_descs, allow_during_reload, guard)
            if spawned is not None:
                return spawned
            if spec.forbid_retiring_wait:
                raise RetiringGroupBusyError(group_key)
            if guard.cancel_token is not None:
                guard.cancel_token.raise_if_cancelled()
            _ = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out waiting for Tier 1 worker group.")
            with self._state_cond:
                if not self._closed:
                    self._state_cond.wait(timeout=0.01)

    def _live_retiring_locked(self, group_key: str) -> list[_ActiveWorkerHandle]:
        """入群組鍵（持_state_cond） -> 清理已停止項並回傳該群組仍在排空之退役句柄串列 -> 回list[_ActiveWorkerHandle]。"""
        cur = self._retiring_workers.get(group_key)
        if not cur:
            return []
        alive_ret = [h for h in cur if not h.is_stopped]
        if alive_ret:
            self._retiring_workers[group_key] = alive_ret
        else:
            self._retiring_workers.pop(group_key, None)
        return alive_ret

    def _await_retiring_group_stopped(self, group_key: str, *, cancel_token: Optional[CancellationToken], timeout_ms: Optional[int]) -> None:
        """入群組鍵、取消權杖與逾時毫秒 -> 鎖外等待該群組所有退役排空中Worker完全終止 -> 回None或拋逾時取消錯。"""
        with self._state_cond:
            retiring = list(self._live_retiring_locked(group_key))
        if not retiring:
            return
        tok = cancel_token or CancellationToken()
        deadline = time.monotonic() + (ms_to_safe_sec(timeout_ms) if timeout_ms is not None else 62.0)
        for rh in retiring:
            wait_on_event_with_cancel(rh.stopped_event, tok, max(0.01, deadline - time.monotonic()))
        with self._state_cond:
            self._live_retiring_locked(group_key)

    def _detach_worker_only(self, group_key: str, handle: _ActiveWorkerHandle) -> None:
        """入群組鍵與故障句柄 -> 持_state_cond將失聯或中毒句柄自活躍表移至退役表並喚醒等待者 -> 回None。"""
        with self._state_cond:
            if self._workers.get(group_key) is handle:
                self._workers.pop(group_key, None)
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{group_key}"}))
            ret_list = self._live_retiring_locked(group_key)
            if not handle.is_stopped and handle not in ret_list:
                ret_list.append(handle)
                self._retiring_workers[group_key] = ret_list
            self._state_cond.notify_all()

    def notify_gate_changed(self) -> None:
        """入self -> 持_state_cond遞增閘門序號並喚醒所有等待重載或靜默解除之執行緒 -> 回None。"""
        with self._state_cond:
            self._gate_seq += 1
            self._state_cond.notify_all()

    def bump_groups_epoch(self, modules: frozenset[ModuleId], all_descriptors: Sequence[ModuleDescriptor]) -> None:
        """入模組集與全描述子 -> 持_state_cond遞增目標群組世代並取消在途啟動單飛以防舊版Worker復活入池 -> 回None。"""
        groups = {tier1_group_key_for(d) for d in all_descriptors if d.module_id in modules and d.venv_python is not None}
        if not groups:
            return
        flights_to_cancel: list[_GroupBootFlight] = []
        with self._state_cond:
            for g in groups:
                self._group_epochs[g] = self._group_epochs.get(g, 0) + 1
                fl = self._boot_flights.get(g)
                if fl is not None:
                    flights_to_cancel.append(fl)
            self._state_cond.notify_all()
        for fl in flights_to_cancel:
            fl.cancel_token.cancel(reason="Tier 1 group epoch bumped.")

    def call_worker_with_guard(self, spec: WorkerCallSpec) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec -> 確保群組Worker就緒並執行看門狗RPC，遇收單前閃斷自動重試一次 -> 回(結果, 停止事件)。"""
        try:
            prep = prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        gkey, guard, wire_payload = prep.group_key, prep.guard, prep.wire_payload
        transport_retries = 0
        for _guard_step in range(8):
            reentrant = self._find_reentrant_retiring_worker(gkey, spec.turn_id, spec.call_tree_id, allow_drain_bypass=spec.bypass_reload_gate)
            try:
                eff_guard = DeadlineGuard(cancel_token=spec.cancel_token, deadline=spec.deadline_fn()) if spec.deadline_fn is not None else guard
                handle = reentrant if reentrant is not None else self._ensure_worker(gkey, spec, guard=eff_guard)
                eff_call_guard = DeadlineGuard(cancel_token=spec.cancel_token, deadline=spec.deadline_fn()) if spec.deadline_fn is not None else guard
                rem_ms = eff_call_guard.remaining_ms(None if spec.deadline_fn is not None else spec.timeout_ms, expired_message="Timed out before Tier 1 worker call.")
            except TaskCancelledException as exc:
                return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
            except YscbError as exc:
                is_lost = self._closed or exc.detail.code in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.WORKER_CRASHED)
                return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
            if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=(reentrant is not None), allow_drain_bypass=spec.bypass_reload_gate):
                continue
            self._notify_env_touch_used(handle)
            outcome, release_guard = invoke_worker_handle_with_taint(handle, wire_payload, spec, rem_ms, lambda h=handle: self._detach_worker_only(gkey, h), drain_wait_sec=3.0)
            if outcome.error_code == ErrorCode.TASK_TIMEOUT:
                return (outcome, release_guard)
            if outcome.transport_lost:
                if reentrant is not None or (spec.cancel_token is not None and spec.cancel_token.is_cancelled) or outcome.was_accepted or transport_retries >= 1:
                    return (outcome, release_guard)
                transport_retries += 1
                continue
            return (outcome, release_guard)
        return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)

    def prepare_lifo_shutdown(self, *, grace_ms: int = 1000) -> tuple[ErrorDetail, ...]:
        """入寬限毫秒 -> 標記池關閉、取消在途啟動並排空所有退役Worker -> 回退役拆卸診斷元組。"""
        grace_s = ms_to_safe_sec(grace_ms, min_sec=0.1)
        retiring_handles: list[_ActiveWorkerHandle] = []
        active_boots: list[_GroupBootFlight] = []
        with self._state_cond:
            self._closed, self._shutdown_grace_sec = True, grace_s
            active_boots.extend(self._boot_flights.values())
            for retiring_list in self._retiring_workers.values():
                retiring_handles.extend(retiring_list)
            self._retiring_workers.clear()
            self._deferred_retire_warmups.clear()
            self._state_cond.notify_all()
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        try:
            for fl in active_boots:
                fl.cancel_token.cancel(reason="HotWorkerPool shutting down.")
            join_sec = min(MAX_SAFE_WAIT_SEC, max(0.5, grace_s + 0.3))
            for fl in active_boots:
                if fl.thread is not None and fl.thread is not threading.current_thread() and fl.thread.is_alive():
                    fl.thread.join(timeout=join_sec)
        finally:
            for rh in retiring_handles:
                try:
                    diags.extend(rh.shutdown(grace_sec=grace_s))
                except (Exception, SystemExit, GeneratorExit) as exc:
                    diags.append(
                        ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Retiring worker '{rh.group_key}' shutdown failed: {safe_exception_summary(exc)}")
                    )
                except BaseException as base_exc:
                    if deferred_base is None:
                        deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def collect_lifo_shutdown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入self -> 清空殘留未經LIFO關閉之Worker句柄並隔離彙整全部停機診斷 -> 回診斷元組。"""
        with self._state_cond:
            stragglers = list(self._workers.values())
            self._workers.clear()
            grace_s = self._shutdown_grace_sec
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for sh in stragglers:
            try:
                diags.extend(sh.shutdown(grace_sec=grace_s))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Straggler worker '{sh.group_key}' shutdown failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def has_reentrant_retiring_turn(self, group_key: str, turn_id: str, call_tree_id: str) -> bool:
        """入群組鍵、turn_id與call_tree_id -> 檢查該群組是否存在可受理此回合/呼叫樹重入之預熱或退役句柄 -> 回bool。"""
        if not group_key or (not turn_id and not call_tree_id):
            return False
        if self._find_reentrant_booting_worker(group_key, call_tree_id) is not None:
            return True
        with self._state_cond:
            ret_list = list(self._live_retiring_locked(group_key))
        return any(h.can_accept_reentrant_turn(turn_id, call_tree_id) for h in ret_list)

    def needs_retiring_drain_for_turn(
        self, group_descs: Sequence[ModuleDescriptor], turn_id: str, call_tree_id: str = "", bypass_reload: bool = False,
    ) -> bool:
        """入群組描述子、turn_id與call_tree_id -> 判定新呼叫取鎖前是否須先等待舊退役Worker排空釋鎖 -> 回bool。"""
        primary = group_descs[0]
        if primary.venv_python is None or bypass_reload:
            return False
        gkey = tier1_group_key_for(primary)
        if self._find_reentrant_retiring_worker(gkey, turn_id, call_tree_id) is not None:
            return False
        has_eager = any(d.eager_warmup for d in group_descs)
        with self._state_cond:
            fast = self._workers.get(gkey)
            if fast is not None and fast.is_alive:
                return False
            return any(not h.is_stopped and (has_eager or h.is_closing_for_reload) for h in self._live_retiring_locked(gkey))

    def await_group_ready_before_lock(
        self, group_descs: Sequence[ModuleDescriptor], *, turn_id: str, call_tree_id: str = "",
        bypass_reload: bool = False, cancel_token: CancellationToken, timeout_ms: Optional[int],
    ) -> None:
        """入群組描述子、turn_id與DeadlineGuard -> 於取協調鎖前等待非重入之退役Worker排空完畢 -> 回None或拋錯。"""
        primary = group_descs[0]
        if primary.venv_python is None or bypass_reload:
            return
        gkey = tier1_group_key_for(primary)
        if self._find_reentrant_retiring_worker(gkey, turn_id, call_tree_id) is not None:
            return
        if not any(d.eager_warmup for d in group_descs):
            with self._state_cond:
                need_wait = any(not h.is_stopped and h.is_closing_for_reload for h in self._live_retiring_locked(gkey))
            if not need_wait:
                return
        self._await_retiring_group_stopped(gkey, cancel_token=cancel_token, timeout_ms=timeout_ms)


def _acquire_lock_interruptible(lock: threading.Lock, guard: DeadlineGuard) -> None:
    """入Lock與DeadlineGuard -> 以20ms分片輪詢取鎖並即時響應取消與逾時 -> 成功回None，中斷拋錯。"""
    while not lock.acquire(timeout=0.02):
        if guard.cancel_token is not None:
            guard.cancel_token.raise_if_cancelled()
        if guard.deadline is not None and time.monotonic() >= guard.deadline:
            raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out waiting for Tier 1 worker group lock.")


def _push_cold_module_lifo(prefix: str, handle: _ActiveWorkerHandle, mod_id: ModuleId, lifo_stack: LifoResourceStack) -> None:
    """入標籤前綴、句柄、ModuleId與LIFO堆疊 -> 去重認領冷回合已初始化模組並壓入UNLOAD關閉器 -> 回None。"""
    if handle.record_or_claim_lifo_module(mod_id, is_committed=True):
        lifo_stack.push_diagnostic_closeable(f"{prefix}.{mod_id}", lambda m=mod_id, h=handle: unload_module_on_handle(h, m, timeout_sec=0.4))


@dataclass(frozen=True, slots=True)
class _ColdGroupHandleEntry:
    """冷回合OneShotVenvHost內單一群組Worker句柄與LIFO標籤前綴之不可變紀錄（frozen/slots）。"""

    group_key: str
    handle: _ActiveWorkerHandle
    tag_prefix: str


# Why: 冷回合內同群組共用子進程避免連鎖事件重複冷啟動，但互動 TTY 任務獨立派生以隔離終端控制流。
class OneShotVenvHost:
    """冷執行Turn專用Tier1子進程宿主；同一Turn同群組共用單一子進程，互動TTY步驟則啟獨立短命子進程。"""

    def __init__(
        self,
        workspace_root: HostPath,
        master_callback_handler: InboundCallHandler,
        *,
        host_dir: Optional[HostPath] = None,
        dialect_resolver: Optional[Callable[[], Optional[BoundLocaleDialect]]] = None,
        on_teardown_diagnostics: Optional[Callable[[Sequence[ErrorDetail]], None]] = None,
        env_lease_acquire: Optional[EnvLeaseAcquireFn] = None,
        env_touch_used: Optional[EnvTouchUsedFn] = None,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
        cache_dir: Optional[HostPath] = None,
        sdk_catalog_resolver: Optional[Callable[[], tuple[ModuleSdkCatalogEntry, ...]]] = None,
    ) -> None:
        """入倉根、反向RPC處理器、host_dir與方言解析器 -> 初始化群組句柄表與鎖 -> 回None。"""
        self._workspace_root, self._callback_handler, self._host_dir = workspace_root, master_callback_handler, host_dir
        self._cache_dir = cache_dir
        self._sdk_catalog_resolver = sdk_catalog_resolver
        self._dialect_resolver = dialect_resolver
        self._on_teardown_diags = on_teardown_diagnostics
        self._env_lease_acquire = env_lease_acquire
        self._env_touch_used = env_touch_used
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_config = flight_log_config
        self._lock = threading.Lock()
        self._group_locks: dict[str, threading.Lock] = {}
        self._handles: dict[str, _ColdGroupHandleEntry] = {}

    def _notify_env_touch_used(self, handle: _ActiveWorkerHandle) -> None:
        """入_ActiveWorkerHandle -> 委派notify_handle_env_touched刷新冷執行Tier1環境時戳 -> 回None。"""
        notify_handle_env_touched(self._env_touch_used, handle)

    def _current_sdk_catalog(self) -> tuple[ModuleSdkCatalogEntry, ...]:
        """入self -> 透過宿主回呼取得全工作區公開SDK目錄快照 -> 回ModuleSdkCatalogEntry元組。"""
        return self._sdk_catalog_resolver() if self._sdk_catalog_resolver is not None else ()

    def _current_bound_dialect(self) -> Optional[BoundLocaleDialect]:
        """入self -> 呼叫選配方言解析器取得當前工作區綁定之語系方言快照 -> 回BoundLocaleDialect或None。"""
        return self._dialect_resolver() if self._dialect_resolver is not None else None

    def _emit_async_diags(self, diags: Sequence[ErrorDetail]) -> None:
        """入拆卸診斷元組 -> 非空且具回呼時轉交會話診斷收集器記錄 -> 回None。"""
        if diags and self._on_teardown_diags is not None:
            self._on_teardown_diags(diags)

    def _retire_cold_handle(
        self,
        entry: _ColdGroupHandleEntry,
        lifo_stack: Optional[LifoResourceStack],
        *,
        grace_sec: float,
    ) -> tuple[ErrorDetail, ...]:
        """入冷句柄項目、選配LIFO堆疊與寬限秒數 -> 摘除舊LIFO關閉器並執行健康排空停機 -> 回診斷元組。"""
        if lifo_stack is not None:
            lifo_stack.pop_tagged_by_prefixes(frozenset({entry.tag_prefix}))
        _done_sync, diags = entry.handle.shutdown_when_healthy_drained(
            grace_sec=grace_sec,
            max_wait_sec=min(MAX_SAFE_WAIT_SEC, max(5.0, grace_sec)),
            on_drained=self._emit_async_diags,
        )
        return diags

    def sync_on_reload(
        self,
        unload_mods: frozenset[ModuleId],
        fresh_descriptors: Sequence[ModuleDescriptor],
        lifo_stack: LifoResourceStack,
        *,
        grace_sec: float = 0.4,
        evict_all: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入卸載模組集、最新描述子與LIFO堆疊 -> 冷回合內發生模組安裝重載時淘汰受影響或指紋變更之冷Worker -> 回診斷元組。"""
        grouped: dict[str, list[ModuleDescriptor]] = {}
        for desc in fresh_descriptors:
            if desc.venv_python is not None:
                grouped.setdefault(tier1_group_key_for(desc), []).append(desc)
        cur_sdk_cat = self._current_sdk_catalog()
        fresh_fps = {gk: _compute_group_desc_fingerprint(ds, cur_sdk_cat) for gk, ds in grouped.items()}
        evicted: list[_ColdGroupHandleEntry] = []
        with self._lock:
            for hkey, entry in list(self._handles.items()):
                fresh_fp = fresh_fps.get(entry.group_key)
                if (
                    evict_all
                    or bool(entry.handle.bound_modules & unload_mods)
                    or fresh_fp is None
                    or entry.handle.boot_fingerprint != fresh_fp
                ):
                    self._handles.pop(hkey, None)
                    self._group_locks.pop(hkey, None)
                    evicted.append(entry)
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for entry in evicted:
            try:
                diags.extend(self._retire_cold_handle(entry, lifo_stack, grace_sec=grace_sec))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold worker '{entry.group_key}' reload retire failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def close_all(
        self,
        *,
        grace_sec: float = 0.4,
        lifo_stack: Optional[LifoResourceStack] = None,
    ) -> tuple[ErrorDetail, ...]:
        """入寬限秒數與選配LIFO堆疊 -> 隔離排空關閉本Turn全部殘留冷Worker句柄並清理LIFO項目 -> 回診斷元組。"""
        with self._lock:
            entries = list(self._handles.values())
            self._handles.clear()
            self._group_locks.clear()
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for entry in entries:
            try:
                diags.extend(self._retire_cold_handle(entry, lifo_stack, grace_sec=grace_sec))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold worker '{entry.group_key}' close failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def run_once_with_guard(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 互動TTY直走獨立短命子進程，一般步驟走Turn內群組複用 -> 回(結果, 停止事件)。"""
        return self._run_ephemeral_tty(spec, lifo_stack) if spec.inherit_tty else self._call_in_turn(spec, lifo_stack)

    def _call_in_turn(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 取得或衍生Turn內群組Worker執行RPC，未收單斷線重試一次 -> 回(結果, 停止事件)。"""
        try:
            prep = prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        gkey, guard, wire_payload = prep.group_key, prep.guard, prep.wire_payload
        hkey = f"{spec.turn_id}:{gkey}" if spec.turn_id else gkey
        for _attempt in range(4):
            try:
                handle = self._acquire_turn_handle(hkey, gkey, spec, lifo_stack, guard)
                rem_ms = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out before cold Tier 1 call.")
            except TaskCancelledException as exc:
                return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
            except YscbError as exc:
                is_lost = exc.detail.code == ErrorCode.WORKER_CRASHED
                return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
            if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=True):
                continue
            self._notify_env_touch_used(handle)
            return invoke_worker_handle_with_taint(
                handle, wire_payload, spec, rem_ms, lambda h=handle: self._detach_turn_handle(hkey, h), drain_wait_sec=10.0,
            )
        return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)

    def _detach_turn_handle(self, hkey: str, handle: _ActiveWorkerHandle) -> None:
        """入句柄鍵與故障句柄 -> 持_lock自冷回合句柄表移除失聯或中毒Worker -> 回None。"""
        with self._lock:
            cur = self._handles.get(hkey)
            if cur is not None and cur.handle is handle:
                self._handles.pop(hkey, None)

    def _acquire_turn_handle(
        self, hkey: str, gkey: str, spec: WorkerCallSpec, lifo_stack: LifoResourceStack, guard: DeadlineGuard,
    ) -> _ActiveWorkerHandle:
        """入句柄鍵、群組鍵、呼叫規格與LIFO堆疊 -> 持群組鎖複用同指紋冷Worker或衍生新進程並掛載LIFO關閉器 -> 回句柄。"""
        cur_sdk_cat = self._current_sdk_catalog()
        target_fp = _compute_group_desc_fingerprint(spec.group_descriptors, cur_sdk_cat)
        with self._lock:
            fast_entry = self._handles.get(hkey)
            if fast_entry is not None and fast_entry.handle.is_alive and fast_entry.handle.boot_fingerprint == target_fp:
                return fast_entry.handle
            glk = self._group_locks.setdefault(hkey, threading.Lock())
        _acquire_lock_interruptible(glk, guard)
        try:
            with self._lock:
                existing_entry = self._handles.get(hkey)
                if existing_entry is not None and existing_entry.handle.is_alive and existing_entry.handle.boot_fingerprint == target_fp:
                    return existing_entry.handle
                stale_entry = self._handles.pop(hkey, None)
            if stale_entry is not None:
                stale_diags = self._retire_cold_handle(stale_entry, lifo_stack, grace_sec=0.4)
                self._emit_async_diags(stale_diags)
            tag_prefix = f"cold_venv.{hkey}.{uuid.uuid4().hex[:6]}"
            bd = self._current_bound_dialect()
            spawned = spawn_connected_worker(
                workspace_root=self._workspace_root,
                descriptors=spec.group_descriptors,
                master_callback_handler=self._callback_handler,
                opts=WorkerSpawnOpts(
                    f"cold_{gkey}",
                    is_hot=False,
                    on_module_init=lambda h, mid: _push_cold_module_lifo(tag_prefix, h, mid, lifo_stack),
                    host_dir=self._host_dir,
                    bound_dialect=bd,
                    env_lease_acquire=self._env_lease_acquire,
                    daemon_boot_id=self._daemon_boot_id,
                    flight_log_config=self._flight_log_config,
                    cache_dir=self._cache_dir,
                    sdk_catalog=cur_sdk_cat,
                    host_env=os.environ,
                    precomputed_fingerprint=target_fp,
                    precomputed_meta_key=_compute_group_meta_fingerprint(spec.group_descriptors, cur_sdk_cat),
                ),
                guard=guard,
            )
            try:
                with self._lock:
                    self._handles[hkey] = _ColdGroupHandleEntry(group_key=gkey, handle=spawned, tag_prefix=tag_prefix)
                lifo_stack.push_diagnostic_closeable(tag_prefix, lambda: self._close_turn_handle(hkey, spawned))
                return spawned
            except BaseException:
                spawned.kill_immediately()
                raise
        finally:
            glk.release()

    def _close_turn_handle(self, hkey: str, handle: _ActiveWorkerHandle) -> tuple[ErrorDetail, ...]:
        """入句柄鍵與句柄 -> Turn結束LIFO回呼時移除句柄並優雅發送STOP回收子進程 -> 回診斷元組。"""
        with self._lock:
            cur = self._handles.get(hkey)
            if cur is not None and cur.handle is handle:
                self._handles.pop(hkey, None)
            if hkey not in self._handles:
                self._group_locks.pop(hkey, None)
        return handle.shutdown(grace_sec=0.4)

    def _run_ephemeral_tty(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 衍生繼承標準流之一次性Tier1子進程執行互動任務並於結束即關 -> 回(結果, 停止事件)。"""
        try:
            prep = prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        gkey_base, guard, wire_payload = prep.group_key, prep.guard, prep.wire_payload
        eph_key = f"oneshot_{gkey_base}_{uuid.uuid4().hex[:6]}"
        tag_prefix = f"cold_tty.{eph_key}"
        try:
            bd = self._current_bound_dialect()
            cur_sdk_cat = self._current_sdk_catalog()
            handle = spawn_connected_worker(
                workspace_root=self._workspace_root,
                descriptors=spec.group_descriptors,
                master_callback_handler=self._callback_handler,
                opts=WorkerSpawnOpts(
                    eph_key,
                    is_hot=False,
                    inherit_tty=True,
                    on_module_init=lambda h, mid: _push_cold_module_lifo(tag_prefix, h, mid, lifo_stack),
                    host_dir=self._host_dir,
                    bound_dialect=bd,
                    env_lease_acquire=self._env_lease_acquire,
                    daemon_boot_id=self._daemon_boot_id,
                    flight_log_config=self._flight_log_config,
                    cache_dir=self._cache_dir,
                    sdk_catalog=cur_sdk_cat,
                    host_env=os.environ,
                    precomputed_fingerprint=_compute_group_desc_fingerprint(spec.group_descriptors, cur_sdk_cat),
                    precomputed_meta_key=_compute_group_meta_fingerprint(spec.group_descriptors, cur_sdk_cat),
                ),
                guard=guard,
            )
            try:
                with self._lock:
                    self._handles[eph_key] = _ColdGroupHandleEntry(
                        group_key=gkey_base,
                        handle=handle,
                        tag_prefix=tag_prefix,
                    )
                lifo_stack.push_diagnostic_closeable(tag_prefix, lambda: self._close_turn_handle(eph_key, handle))
                rem_ms = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out before TTY Tier 1 call.")
            except BaseException:
                with self._lock:
                    self._handles.pop(eph_key, None)
                handle.kill_immediately()
                raise
        except TaskCancelledException as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        except YscbError as exc:
            is_lost = exc.detail.code == ErrorCode.WORKER_CRASHED
            return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
        if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=True):
            return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)
        self._notify_env_touch_used(handle)
        return invoke_worker_handle_with_taint(
            handle,
            wire_payload,
            spec,
            rem_ms,
            lambda h=handle: self._detach_turn_handle(eph_key, h),
            drain_wait_sec=10.0,
        )
