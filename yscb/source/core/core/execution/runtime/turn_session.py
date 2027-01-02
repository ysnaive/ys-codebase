"""職責：管回合計數、單步綁定、軌跡與冷槽。
信任：已關LRU防重放幽靈重綁。
並發：_lock護表，冷槽卸載於鎖外跑。
"""

from __future__ import annotations

from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import threading
from types import MappingProxyType
from typing import Callable, Iterator, Mapping, Optional, Sequence
import uuid

from core.execution.event import RawEventRecord
from core.execution.lifecycle import TurnKind, TurnScope
from core.execution.rpc import InboundCallHandler
from core.execution.runtime.cli_contracts import (
    MODULES_DIRNAME,
    ClientRoutingPolicy,
    ExecutionPriority,
)
from core.execution.runtime.contracts import (
    EnvLeaseAcquireFn,
    EnvTouchUsedFn,
    ModuleDescriptor,
    ModuleProviderPort,
    ModuleRuntimeServices,
    YscbModule,
)
from core.execution.runtime.daemon_wire import CallPropagationContext
from core.execution.runtime.coordinator import PriorityHandle
from core.execution.runtime.module_loader import ProtectedModuleLoader
from core.execution.runtime.module_slot import LocalModuleSlotRegistry
from core.execution.runtime.context_vars import InvocationCorrelationContext
from core.execution.runtime.services import BoundLocaleDialect
from core.execution.runtime.wire import ModuleSdkCatalogEntry
from core.execution.runtime.worker_pool import OneShotVenvHost
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import HostPath, ModuleId, TaskId


def merge_deadlines(d1: Optional[float], d2: Optional[float]) -> Optional[float]:
    """入雙時限->取非空較早->回秒或None"""
    if d1 is None:
        return d2
    if d2 is None:
        return d1
    return min(d1, d2)


@dataclass(slots=True)
class ActiveTurnSession:
    """單Turn計數、優先柄、冷槽與致命錯會話"""

    scope: TurnScope
    caller_cancel: CancellationToken
    prio_handle: PriorityHandle
    refs: int = 1
    on_progress: Optional[Callable[[JsonObject], None]] = None
    root_call_tree_id: str = ""
    inherit_call_tree: bool = False
    turn_deadline: Optional[float] = None
    turn_deadline_fn: Optional[Callable[[], Optional[float]]] = None
    hot_workspaces: frozenset[HostPath] = frozenset()
    cold_shared_workspaces: frozenset[HostPath] = frozenset()
    cold_slots: Optional[LocalModuleSlotRegistry] = None
    cold_venv_host: Optional[OneShotVenvHost] = None
    closing: bool = False
    invoked_tasks: dict[tuple[HostPath, TaskId], None] = field(default_factory=dict)
    extra_teardown_diags: list[ErrorDetail] = field(default_factory=list)
    latched_fatal_error: Optional[ErrorDetail] = None
    step5_drain_release: Optional[Callable[[], None]] = None

    def current_turn_deadline(self) -> Optional[float]:
        """入會話->併靜動態時限->回秒或None"""
        if self.turn_deadline_fn is not None:
            return merge_deadlines(self.turn_deadline, self.turn_deadline_fn())
        return self.turn_deadline


@dataclass(frozen=True, slots=True)
class ActiveStepBinding:
    """凍結在途Tier1權杖、核准與關聯綁定"""
    cancel_token: CancellationToken
    prio_handle: PriorityHandle
    turn_id: str = ""
    propagation: CallPropagationContext = field(default_factory=CallPropagationContext)
    parent_routing_policy: ClientRoutingPolicy = ClientRoutingPolicy.AUTO_SPAWN
    approval_scope: frozenset[TaskId] = frozenset()
    allow_conditional: bool = True
    deadline_fn: Optional[Callable[[], Optional[float]]] = None
    correlation: Optional[InvocationCorrelationContext] = None

    def current_deadline(self) -> Optional[float]:
        """入綁定->求動態時限->回秒或None"""
        return self.deadline_fn() if self.deadline_fn is not None else None


class TurnSessionRegistry:
    """回合與冷資源註冊表，_lock護狀態"""

    def __init__(
        self,
        *,
        workspace_root: HostPath,
        module_provider: ModuleProviderPort,
        tier0_slots: LocalModuleSlotRegistry,
        callback_bridge: InboundCallHandler,
        in_memory_modules: Mapping[ModuleId, YscbModule] = MappingProxyType({}),
        module_services_factory: Optional[Callable[[ModuleId], ModuleRuntimeServices]] = None,
        worker_host_dir: Optional[HostPath] = None,
        cold_dialect_resolver: Optional[Callable[[], Optional[BoundLocaleDialect]]] = None,
        env_lease_acquire: Optional[EnvLeaseAcquireFn] = None,
        env_touch_used: Optional[EnvTouchUsedFn] = None,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
        cache_dir: Optional[HostPath] = None,
        sdk_catalog_resolver: Optional[Callable[[], tuple[ModuleSdkCatalogEntry, ...]]] = None,
    ) -> None:
        """入依賴->建鎖會話表佇列->回實例"""
        self._workspace_root = workspace_root
        self._cache_dir = cache_dir
        self._sdk_catalog_resolver = sdk_catalog_resolver
        self._module_provider = module_provider
        self._tier0_slots = tier0_slots
        self._callback_bridge = callback_bridge
        self._in_memory_modules = MappingProxyType(dict(in_memory_modules))
        self._module_services_factory = module_services_factory
        self._worker_host_dir = worker_host_dir
        self._cold_dialect_resolver = cold_dialect_resolver
        self._env_lease_acquire = env_lease_acquire
        self._env_touch_used = env_touch_used
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_config = flight_log_config
        self._lock = threading.Lock()
        self._sessions: dict[str, ActiveTurnSession] = {}
        self._closed_turn_ids: OrderedDict[str, None] = OrderedDict()
        self._active_steps: dict[str, ActiveStepBinding] = {}
        self._pending_host_teardown_diags: deque[ErrorDetail] = deque(maxlen=256)
        self._reload_seq: int = 0

    def update_observability(
        self,
        *,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
    ) -> None:
        """入組態->持鎖更新觀測->回None"""
        with self._lock:
            if daemon_boot_id:
                self._daemon_boot_id = daemon_boot_id
            if flight_log_config is not None:
                self._flight_log_config = flight_log_config

    @property
    def active_turn_count(self) -> int:
        """入表->持鎖計活躍會話->回int"""
        with self._lock:
            return len(self._sessions)

    def active_turn_breakdown(self) -> tuple[int, int]:
        """入表->分計前景背景回合->回雙int"""
        with self._lock:
            fg = sum(1 for s in self._sessions.values() if s.scope.kind != TurnKind.HOT_BACKGROUND)
            bg = len(self._sessions) - fg
            return (fg, bg)

    def record_host_teardown_diags(self, diags: Sequence[ErrorDetail]) -> None:
        """入診斷->持鎖推宿主佇列->回None"""
        if not diags:
            return
        with self._lock:
            self._pending_host_teardown_diags.extend(diags)

    def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入排空->併槽與宿主診斷->回元組"""
        slot_pending = self._tier0_slots.drain_pending_teardown_diagnostics()
        with self._lock:
            if not self._pending_host_teardown_diags and not slot_pending:
                return ()
            out = (*self._pending_host_teardown_diags, *slot_pending)
            self._pending_host_teardown_diags.clear()
            return out

    def record_step_teardown_diags(self, turn: TurnScope, diags: Sequence[ErrorDetail]) -> None:
        """入診斷->寫會話或宿主列->回None"""
        if not diags:
            return
        recorded = False
        with self._lock:
            sess = self._sessions.get(turn.turn_id)
            if sess is not None and not sess.closing:
                sess.extra_teardown_diags.extend(diags)
                recorded = True
        if not recorded:
            self.record_host_teardown_diags(diags)

    def snapshot_active_turn_and_tree_ids(self) -> frozenset[str]:
        """入快照->收活躍回合樹號->回凍集"""
        ids: set[str] = set()
        with self._lock:
            for tid, sess in self._sessions.items():
                if tid:
                    ids.add(tid)
                if sess.root_call_tree_id:
                    ids.add(sess.root_call_tree_id)
        return frozenset(ids)

    def has_admitted_session(self, prop: CallPropagationContext) -> bool:
        """入上下文->驗號在活躍表->回bool"""
        tid = prop.turn_id or ""
        with self._lock:
            return bool(tid) and tid in self._sessions

    def ensure_fresh_turn_id(self, prop: CallPropagationContext) -> tuple[str, CallPropagationContext]:
        """入上下文->撞號重配護樹號->回元組"""
        tid = prop.turn_id or uuid.uuid4().hex
        with self._lock:
            if tid in self._sessions or tid in self._closed_turn_ids:
                old_tid = tid
                tid = uuid.uuid4().hex
                is_nested_turn = prop.is_nested_call or bool(prop.call_stack)
                eff_ctree = (
                    (prop.call_tree_id or old_tid)
                    if is_nested_turn
                    else (prop.call_tree_id if (prop.call_tree_id and prop.call_tree_id != old_tid) else tid)
                )
                prop = replace(prop, turn_id=tid, call_tree_id=eff_ctree)
            elif prop.turn_id != tid:
                prop = replace(prop, turn_id=tid)
        return (tid, prop)

    def cancel_all(self, reason: str) -> None:
        """入原因->快照鎖外觸發取消->回None"""
        with self._lock:
            sessions = list(self._sessions.values())
        for sess in sessions:
            sess.scope.cancel_token.cancel(reason=reason)
            sess.caller_cancel.cancel(reason=reason)

    def bind_active_step(self, step_run_id: str, binding: ActiveStepBinding) -> None:
        """入號與綁定->持鎖登錄單步->回None"""
        with self._lock:
            self._active_steps[step_run_id] = binding

    def unbind_active_step(self, step_run_id: str) -> None:
        """入步驟號->持鎖除綁定->回None"""
        with self._lock:
            self._active_steps.pop(step_run_id, None)

    def lookup_active_step(self, step_run_id: str) -> Optional[ActiveStepBinding]:
        """入步驟號->持鎖查綁定->回項或None"""
        with self._lock:
            return self._active_steps.get(step_run_id)

    def try_retain_session_scope(self, turn_id: str) -> Optional[TurnScope]:
        """入號->驗未關增refs->回回合或None"""
        if not turn_id:
            return None
        with self._lock:
            sess = self._sessions.get(turn_id)
            if sess is not None and not sess.closing:
                sess.refs += 1
                return sess.scope
        return None

    @contextmanager
    def managed_session(self, session: ActiveTurnSession) -> Iterator[None]:
        """入會話->登錄掛棧退出關->產上下文"""
        tid = session.scope.turn_id
        with self._lock:
            self._sessions[tid] = session
        session.scope.scoped_stack.push_diagnostic_closeable(
            f"turn_session.{tid}",
            lambda s=session: self.close_managed_session(s),
        )
        try:
            yield
        finally:
            self.close_managed_session(session)

    def snapshot_session_invoked_tasks(self, session: ActiveTurnSession) -> tuple[tuple[HostPath, TaskId], ...]:
        """入會話->持鎖取調用對->回元組"""
        with self._lock:
            return tuple(session.invoked_tasks.keys())

    def _mark_turn_closed_locked(self, turn_id: str) -> None:
        """入號->記已關LRU限512->回None"""
        if not turn_id:
            return
        self._closed_turn_ids[turn_id] = None
        while len(self._closed_turn_ids) > 512:
            self._closed_turn_ids.popitem(last=False)

    def ensure_step5_drain_exempt(
        self,
        turn_id: str,
        enter_fn: Callable[[], Callable[[], None]],
    ) -> None:
        """入turn_id與進入回呼->單次登記Step5排空豁免並於鎖外處理重入->無回傳"""
        if not turn_id:
            return
        with self._lock:
            sess = self._sessions.get(turn_id)
            if sess is None or sess.closing or sess.step5_drain_release is not None:
                return
        release_fn = enter_fn()
        redundant: Optional[Callable[[], None]] = None
        with self._lock:
            sess = self._sessions.get(turn_id)
            if sess is not None and not sess.closing and sess.step5_drain_release is None:
                sess.step5_drain_release = release_fn
            else:
                redundant = release_fn
        if redundant is not None:
            redundant()

    def release_step5_drain_exempt(self, turn_id: str) -> None:
        """入turn_id->釋放已登記之Step5排空豁免->無回傳"""
        if not turn_id:
            return
        release_fn: Optional[Callable[[], None]] = None
        with self._lock:
            sess = self._sessions.get(turn_id)
            if sess is not None and sess.step5_drain_release is not None:
                release_fn = sess.step5_drain_release
                sess.step5_drain_release = None
        if release_fn is not None:
            release_fn()

    def _drain_session_resources(self, session: ActiveTurnSession) -> tuple[ErrorDetail, ...]:
        """入會話->解綁鎖外分層隔離卸載->回診斷"""
        with self._lock:
            step5_rel = session.step5_drain_release
            session.step5_drain_release = None
            cold_reg = session.cold_slots
            # Why: 先解綁再鎖外卸載防重入死鎖。
            session.cold_slots = None
            cold_venv = session.cold_venv_host
            session.cold_venv_host = None
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        if step5_rel is not None:
            try:
                step5_rel()
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Session step5 drain release failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                deferred_base = base_exc
        if cold_reg is not None:
            try:
                diags.extend(cold_reg.unload_all_modules())
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold slot teardown failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if cold_venv is not None:
            try:
                diags.extend(cold_venv.close_all(grace_sec=0.4, lifo_stack=session.scope.scoped_stack))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold Tier 1 host teardown failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        with self._lock:
            extra = (*session.extra_teardown_diags, *diags)
            session.extra_teardown_diags.clear()
        if deferred_base is not None:
            raise deferred_base
        return extra

    def close_managed_session(self, session: ActiveTurnSession) -> tuple[ErrorDetail, ...]:
        """入會話->減refs歸零排空->回診斷"""
        tid = session.scope.turn_id
        should_drain_now = False
        with self._lock:
            already_closing = session.closing
            session.closing = True
            self._mark_turn_closed_locked(tid)
            if not already_closing:
                if session.refs <= 1:
                    self._sessions.pop(tid, None)
                    should_drain_now = True
                else:
                    session.refs -= 1
            elif tid not in self._sessions:
                should_drain_now = True
        if should_drain_now:
            return self._drain_session_resources(session)
        return ()

    def get_or_bind_turn_session(self, turn: TurnScope, *, retain: bool = False) -> ActiveTurnSession:
        """入回合->複用或建已關拋錯->回會話"""
        created: Optional[ActiveTurnSession] = None
        with self._lock:
            sess = self._sessions.get(turn.turn_id)
            if sess is not None:
                if sess.closing and retain:
                    raise YscbError(ErrorCode.TASK_CANCELLED, f"Turn '{turn.turn_id}' is closing.")
                if retain:
                    sess.refs += 1
                return sess
            if turn.turn_id in self._closed_turn_ids:
                raise YscbError(ErrorCode.TASK_CANCELLED, f"Turn '{turn.turn_id}' has already closed.")
            init_p = ExecutionPriority.BACKGROUND if turn.kind == TurnKind.HOT_BACKGROUND else ExecutionPriority.FOREGROUND
            created = ActiveTurnSession(
                scope=turn,
                caller_cancel=turn.cancel_token,
                prio_handle=PriorityHandle(init_p),
                refs=2 if retain else 1,
            )
            self._sessions[turn.turn_id] = created
        turn.scoped_stack.push_diagnostic_closeable(
            f"turn_session.{turn.turn_id}",
            lambda s=created: self.close_managed_session(s),
        )
        return created

    def latch_fatal_turn_error(self, turn: TurnScope, err: ErrorDetail) -> None:
        """入錯->閂鎖並清事件佇列->回None"""
        with self._lock:
            sess = self._sessions.get(turn.turn_id)
            if sess is not None:
                if sess.latched_fatal_error is None:
                    sess.latched_fatal_error = err
        turn.event_queue.clear()

    def get_latched_fatal_error(self, turn: TurnScope) -> Optional[ErrorDetail]:
        """入回合->持鎖讀致命錯->回錯或None"""
        with self._lock:
            sess = self._sessions.get(turn.turn_id)
            return sess.latched_fatal_error if sess is not None else None

    def release_turn_session(self, turn_id: str) -> None:
        """入號->減refs歸零鎖外回收->回None"""
        final_sess: Optional[ActiveTurnSession] = None
        with self._lock:
            sess = self._sessions.get(turn_id)
            if sess is None:
                return
            if sess.refs <= 1:
                sess.closing = True
                self._mark_turn_closed_locked(turn_id)
                self._sessions.pop(turn_id, None)
                final_sess = sess
            else:
                sess.refs -= 1
        if final_sess is not None:
            late = self._drain_session_resources(final_sess)
            if late:
                self.record_host_teardown_diags(late)

    def _build_cold_tier0_descriptors(
        self,
        provider_descriptors: Optional[Sequence[ModuleDescriptor]] = None,
    ) -> list[ModuleDescriptor]:
        """入序列->篩Tier0補記憶體->回列表"""
        src = provider_descriptors if provider_descriptors is not None else self._module_provider.list_modules()
        tier0 = [d for d in src if d.venv_python is None]
        existing_mids = {d.module_id for d in tier0}
        for mid, mod_inst in self._in_memory_modules.items():
            if mid not in existing_mids:
                tier0.append(
                    ModuleDescriptor(
                        module_id=mid,
                        module_dir=self._workspace_root.join(MODULES_DIRNAME, mid.value),
                        declared_tasks=tuple(bt.route_spec for bt in mod_inst.tasks()),
                    )
                )
        return tier0

    def slots_for_turn(self, turn: Optional[TurnScope]) -> LocalModuleSlotRegistry:
        """入回合->熱回常駐冷樂觀建槽->回槽"""
        if turn is None or turn.kind != TurnKind.COLD:
            return self._tier0_slots
        sess = self.get_or_bind_turn_session(turn)
        for _ in range(3):
            with self._lock:
                if sess.closing:
                    raise YscbError(ErrorCode.TASK_CANCELLED, f"Turn '{turn.turn_id}' is closing.")
                if sess.cold_slots is not None:
                    return sess.cold_slots
                seq_before = self._reload_seq
            tier0 = self._build_cold_tier0_descriptors()
            if self._sdk_catalog_resolver is not None:
                ProtectedModuleLoader.register_sdk_catalog(
                    self._workspace_root.comparison_key,
                    self._sdk_catalog_resolver(),
                )
            with self._lock:
                if sess.closing:
                    raise YscbError(ErrorCode.TASK_CANCELLED, f"Turn '{turn.turn_id}' is closing.")
                if sess.cold_slots is not None:
                    return sess.cold_slots
                # Why: 序號樂觀重試防過期描述子入槽。
                if self._reload_seq != seq_before:
                    continue
                reg = LocalModuleSlotRegistry(
                    self._workspace_root,
                    turn.scoped_stack,
                    in_memory_modules=self._in_memory_modules,
                    module_services_factory=self._module_services_factory,
                )
                reg.register_descriptors(tier0)
                sess.cold_slots = reg
                return sess.cold_slots
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Cold slot initialization raced with reload in turn '{turn.turn_id}'.")

    def sync_cold_slots_on_reload(
        self,
        unload_mods: frozenset[ModuleId],
        fresh_descriptors: Sequence[ModuleDescriptor],
        *,
        grace_sec: float = 0.2,
        evict_all: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入卸載集->增序號鎖外同步->回診斷"""
        with self._lock:
            self._reload_seq += 1
            cold_regs = [
                sess.cold_slots
                for sess in self._sessions.values()
                if not sess.closing and sess.cold_slots is not None
            ]
            cold_venvs = [
                (sess.cold_venv_host, sess.scope.scoped_stack)
                for sess in self._sessions.values()
                if not sess.closing and sess.cold_venv_host is not None
            ]
        if not cold_regs and not cold_venvs:
            return ()
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for venv_host, scoped_stack in cold_venvs:
            try:
                diags.extend(
                    venv_host.sync_on_reload(
                        unload_mods,
                        fresh_descriptors,
                        scoped_stack,
                        grace_sec=max(0.2, grace_sec),
                        evict_all=evict_all,
                    )
                )
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold Tier 1 reload sync failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if cold_regs:
            tier0_descs = self._build_cold_tier0_descriptors(fresh_descriptors)
            for reg in cold_regs:
                try:
                    if evict_all or unload_mods:
                        eff_unload = (
                            frozenset(d.module_id for d in tier0_descs if d.module_id not in self._in_memory_modules)
                            | unload_mods
                        ) if evict_all else unload_mods
                        if eff_unload:
                            diags.extend(reg.unload_modules(eff_unload, drain_in_flight=False, grace_sec=grace_sec))
                    reg.register_descriptors(tier0_descs)
                    diags.extend(reg.drain_pending_teardown_diagnostics())
                except (Exception, SystemExit, GeneratorExit) as exc:
                    diags.append(
                        ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold Tier 0 reload sync failed: {safe_exception_summary(exc)}")
                    )
                except BaseException as base_exc:
                    if deferred_base is None:
                        deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def evict_cold_tier1_for_quiesce(self, *, grace_sec: float = 0.4) -> tuple[ErrorDetail, ...]:
        """入秒->鎖外隔離全關冷宿主->回診斷"""
        with self._lock:
            cold_venvs = [
                (sess.cold_venv_host, sess.scope.scoped_stack)
                for sess in self._sessions.values()
                if not sess.closing and sess.cold_venv_host is not None
            ]
        diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for venv_host, scoped_stack in cold_venvs:
            try:
                diags.extend(venv_host.close_all(grace_sec=grace_sec, lifo_stack=scoped_stack))
            except (Exception, SystemExit, GeneratorExit) as exc:
                diags.append(
                    ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Cold Tier 1 quiesce close failed: {safe_exception_summary(exc)}")
                )
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def cold_venv_for_turn(self, turn: TurnScope) -> OneShotVenvHost:
        """入冷回合->持鎖惰性建宿主->回宿主"""
        sess = self.get_or_bind_turn_session(turn)
        with self._lock:
            if sess.closing:
                raise YscbError(ErrorCode.TASK_CANCELLED, f"Turn '{turn.turn_id}' is closing.")
            if sess.cold_venv_host is None:
                sess.cold_venv_host = OneShotVenvHost(
                    self._workspace_root,
                    self._callback_bridge,
                    host_dir=self._worker_host_dir,
                    dialect_resolver=self._cold_dialect_resolver,
                    on_teardown_diagnostics=lambda diags, t=turn: self.record_step_teardown_diags(t, diags),
                    env_lease_acquire=self._env_lease_acquire,
                    env_touch_used=self._env_touch_used,
                    daemon_boot_id=self._daemon_boot_id,
                    flight_log_config=self._flight_log_config,
                    cache_dir=self._cache_dir,
                    sdk_catalog_resolver=self._sdk_catalog_resolver,
                )
            return sess.cold_venv_host

    def record_session_invoked_frame(self, sess: ActiveTurnSession, frame: tuple[HostPath, TaskId]) -> None:
        """入對->持鎖去重記軌跡->回None"""
        with self._lock:
            sess.invoked_tasks.setdefault(frame, None)

    def record_transitive_invoked_tasks(
        self,
        prop: CallPropagationContext,
        invoked: Sequence[tuple[HostPath, TaskId]],
    ) -> None:
        """入序列->持鎖併入軌跡->回None"""
        if not invoked or not prop.turn_id:
            return
        with self._lock:
            sess = self._sessions.get(prop.turn_id)
            if sess is not None:
                for frame in invoked:
                    sess.invoked_tasks.setdefault(frame, None)

    def record_nested_committed_events(
        self,
        turn: TurnScope,
        events: tuple[RawEventRecord, ...],
    ) -> None:
        """入事件->推入回合事件佇列->回None"""
        if not events:
            return
        turn.event_queue.append_committed(events)

    def record_imm_or_turn_diagnostic(
        self,
        turn: TurnScope,
        detail: ErrorDetail,
    ) -> None:
        """入診斷->寫回合診斷器->回None"""
        turn.record_event_diagnostic(detail)
