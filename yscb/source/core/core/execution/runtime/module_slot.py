"""職責:本地模組槽生命週期狀態機與任務契約綁定;隔離載入委派module_loader,單步Context委派step_context。
信任:Honest-but-Buggy;描述符與任務路由經契約比對驗證。
並發:先放_lock再取load_lock跑鉤,以epoch與in_flight防復活。
"""

from __future__ import annotations

from collections import deque
import dataclasses
from dataclasses import dataclass, field, replace
from enum import Enum
import threading
import time
import types
from typing import Callable, Mapping, Optional, Sequence
import uuid

from core.execution.event import TaskLocalOutbox
from core.execution.lifecycle import ContainerState, LifoResourceStack, WorkerContainerLifecycle
from core.execution.runtime.cli_contracts import CORE_MODULE_ID, TaskRouteSpec
from core.execution.runtime.context_vars import (
    active_lazy_module_services_scope,
    active_module_services_scope,
    active_step_caller_env_scope,
    active_step_invocation_scope,
    resolve_active_call_tree_id,
    resolve_active_profiler,
)
from core.execution.runtime.contracts import (
    BoundTask,
    ModuleDescriptor,
    ModuleRuntimeServices,
    YscbModule,
)
from core.execution.runtime.module_loader import (
    LoadedModuleArtifact,
    ProtectedModuleLoader,
    build_sdk_catalog_entries,
    ensure_scoped_finder,
    ensure_sdk_catalog_entries,
)
from core.execution.runtime.services import build_default_module_services
from core.execution.runtime.step_context import LocalStepExecutionSpec, StepTaskContext
from core.execution.runtime.wire import WorkerMapBatchReply, WorkerStepReply
from core.foundation.errors import (
    ErrorCode,
    ErrorDetail,
    TaskCancelledException,
    YscbError,
    is_fatal_error_code,
    safe_exception_summary,
)
from core.foundation.observability import guard_standard_streams
from core.foundation.primitives import clamp_wait_sec
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import (
    EventId,
    HostPath,
    ModuleId,
    TaskId,
    invoke_observer_safely,
    require_non_none,
)

TaggedCloser = tuple[str, Callable[[], Sequence[ErrorDetail]]]


class _SlotPhase(Enum):
    """相位列舉;Post-init:四態"""

    UNLOADED = "unloaded"
    ARTIFACT_LOADED = "artifact_loaded"
    INITIALIZED = "initialized"
    STARTED = "started"


@dataclass(slots=True)
class _ModuleSlot:
    """模組槽;Post-init:雙鎖護產物"""

    module_id: ModuleId
    descriptor: Optional[ModuleDescriptor] = None
    phase: _SlotPhase = _SlotPhase.UNLOADED
    epoch: int = 0
    initializing: bool = False
    starting: bool = False
    lifecycle_owner_tid: Optional[int] = None
    lifecycle_owner_trees: set[str] = field(default_factory=set)

    def is_owned_by_lifecycle(self, tid: int, tree_id: Optional[str]) -> bool:
        """入tid,t->判鉤重入->回bool"""
        return self.lifecycle_owner_tid == tid or (bool(tree_id) and tree_id in self.lifecycle_owner_trees)

    load_lock: threading.RLock = field(default_factory=threading.RLock)
    artifact: Optional[LoadedModuleArtifact] = None
    tasks: dict[TaskId, BoundTask] = field(default_factory=dict)
    retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = field(default_factory=list)

    def has_active_or_retiring_work(self) -> bool:
        """入()->查in_flight->回bool"""
        if self.artifact is not None and self.artifact.in_flight > 0:
            return True
        return any(r_art.in_flight > 0 for r_art, _rc in self.retiring)


def _routes_match_manifest(declared: TaskRouteSpec, actual: TaskRouteSpec) -> bool:
    """入d,a->比對Spec->回bool"""
    if actual.cli is not None and declared.cli != actual.cli:
        return False
    return dataclasses.replace(declared, cli=None) == dataclasses.replace(actual, cli=None)


def _validate_and_bind_module_tasks(
    module_id: ModuleId,
    desc: ModuleDescriptor,
    instance: YscbModule,
) -> dict[TaskId, BoundTask]:
    """入id,d,m->驗Task->回dict/拋Err"""
    if instance.module_id != module_id:
        raise YscbError(
            ErrorCode.MODULE_DEGRADED,
            f"Module '{module_id}' returned mismatched YscbModule.module_id '{instance.module_id}'.",
        )
    raw_seq = instance.tasks()
    if isinstance(raw_seq, (str, bytes, bytearray, memoryview)) or not isinstance(raw_seq, Sequence):
        raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}'.tasks() must return a Sequence of BoundTask.")
    raw_by_id: dict[TaskId, BoundTask] = {}
    for item in raw_seq:
        if not isinstance(item, BoundTask):
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}'.tasks() yielded non-BoundTask {item!r}.")
        if item.task_id.module_id != module_id:
            raise YscbError(
                ErrorCode.MODULE_DEGRADED,
                f"Module '{module_id}' cannot register foreign task '{item.task_id}'.",
            )
        rspec = item.route_spec
        if not isinstance(rspec, TaskRouteSpec) or rspec.task_id != item.task_id:
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Task '{item.task_id}' in '{module_id}' returned invalid route_spec.")
        if item.task_id in raw_by_id:
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' registered duplicate task '{item.task_id}'.")
        raw_by_id[item.task_id] = item
    if not desc.declared_tasks:
        return raw_by_id
    bound: dict[TaskId, BoundTask] = {}
    for decl_spec in desc.declared_tasks:
        actual_task = raw_by_id.get(decl_spec.task_id)
        if actual_task is None or not _routes_match_manifest(decl_spec, actual_task.route_spec):
            raise YscbError(
                ErrorCode.MODULE_DEGRADED,
                f"Task '{decl_spec.task_id}' in module '{module_id}' diverges from declared TaskRouteSpec.",
            )
        bound[decl_spec.task_id] = actual_task
    return bound


def introspect_in_memory_module_tasks(module_id: ModuleId, mod_inst: YscbModule) -> tuple[BoundTask, ...]:
    """入id,m->取Task->回tuple"""
    _ = ensure_scoped_finder()
    with (
        guard_standard_streams(),
        active_step_invocation_scope(module_id, f"introspect-{module_id.value}"),
    ):
        return tuple(mod_inst.tasks())


def _wrap_guarded_closer(
    workspace_root: HostPath,
    module_id: ModuleId,
    pkg_key: str,
    services_getter: Callable[[], ModuleRuntimeServices],
    close_fn: Callable[[], None],
) -> Callable[[], None]:
    """入id,fn->包服務範疇closer->回fn"""
    _ = pkg_key

    def _guarded() -> None:
        _ = ensure_scoped_finder()
        with (
            guard_standard_streams(),
            active_step_invocation_scope(module_id, f"teardown-{module_id.value}"),
            active_lazy_module_services_scope(workspace_root, module_id, services_getter),
        ):
            close_fn()

    return _guarded


class LocalModuleSlotRegistry:
    """槽註冊表;Post-init:RLock護代次"""

    def __init__(
        self,
        workspace_root: HostPath,
        lifo_stack: LifoResourceStack,
        *,
        container: Optional[WorkerContainerLifecycle] = None,
        is_module_quiesced: Optional[Callable[[ModuleId], bool]] = None,
        require_eager_start: bool = False,
        on_module_initialized: Optional[Callable[[ModuleId], None]] = None,
        in_memory_modules: Mapping[ModuleId, YscbModule] = types.MappingProxyType({}),
        module_services_factory: Optional[Callable[[ModuleId], ModuleRuntimeServices]] = None,
    ) -> None:
        """入root,lifo->建表->回None"""
        self._workspace_root = workspace_root
        self._loader = ProtectedModuleLoader(workspace_root)
        _ = ensure_scoped_finder()
        self._lifo_stack = lifo_stack
        self._container = container or WorkerContainerLifecycle()
        self._is_quiesced_fn = is_module_quiesced
        self._require_eager_start = require_eager_start
        self._on_module_initialized = on_module_initialized
        self._in_memory_modules = types.MappingProxyType(dict(in_memory_modules))
        self._module_services_factory = module_services_factory
        self._default_services_cache: dict[ModuleId, ModuleRuntimeServices] = {}
        self._lock = threading.RLock()
        self._drain_cond = threading.Condition(self._lock)
        self._slots: dict[ModuleId, _ModuleSlot] = {}
        self._pending_teardown_diags: deque[ErrorDetail] = deque(maxlen=256)

    def _resolve_module_services(self, module_id: ModuleId) -> ModuleRuntimeServices:
        """入id->取或cache服務->回Svc"""
        if self._module_services_factory is not None:
            return self._module_services_factory(module_id)
        with self._lock:
            cached = self._default_services_cache.get(module_id)
        if cached is not None:
            return cached
        built = build_default_module_services(self._workspace_root, module_id)
        with self._lock:
            return self._default_services_cache.setdefault(module_id, built)

    @property
    def workspace_root(self) -> HostPath:
        """入()->讀root->回HostPath"""
        return self._workspace_root

    def _record_pending_teardown_diags(self, diags: Sequence[ErrorDetail]) -> None:
        """入d->lock存diags->回None"""
        if not diags:
            return
        with self._lock:
            self._pending_teardown_diags.extend(diags)

    def active_slot_modules(self) -> frozenset[ModuleId]:
        """入()->lock取槽ID->回frozenset"""
        with self._lock:
            return frozenset(m for m in self._slots.keys() if m not in self._in_memory_modules)

    def drain_pending_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入()->lock排diags->回tuple"""
        with self._lock:
            if not self._pending_teardown_diags:
                return ()
            out = tuple(self._pending_teardown_diags)
            self._pending_teardown_diags.clear()
            return out

    def _slot_locked(self, module_id: ModuleId) -> _ModuleSlot:
        """入id->lock取建Slot->回Slot"""
        slot = self._slots.get(module_id)
        if slot is None:
            slot = _ModuleSlot(module_id=module_id)
            self._slots[module_id] = slot
        return slot

    def _is_unavailable_locked(self, slot: _ModuleSlot) -> bool:
        """入s->查停或靜默->回bool"""
        if self._container.state == ContainerState.STOPPED:
            return True
        return (
            slot.module_id != CORE_MODULE_ID
            and self._is_quiesced_fn is not None
            and self._is_quiesced_fn(slot.module_id)
        )

    def register_descriptors(self, descriptors: Sequence[ModuleDescriptor]) -> None:
        """入ds->升epoch卸變更->回None"""
        sdk_entries = build_sdk_catalog_entries(descriptors)
        if sdk_entries:
            ensure_sdk_catalog_entries(
                self._workspace_root.comparison_key,
                sdk_entries,
            )
        changed_slots: list[_ModuleSlot] = []
        with self._lock:
            new_map = {d.module_id: d for d in descriptors}
            for mid, slot in list(self._slots.items()):
                new_d = new_map.get(mid)
                old_d = slot.descriptor
                changed = (
                    new_d is None
                    or old_d is None
                    or new_d.module_dir != old_d.module_dir
                    or new_d.entry_file != old_d.entry_file
                    or new_d.declared_tasks != old_d.declared_tasks
                    or new_d.direct_dependencies != old_d.direct_dependencies
                )
                if changed and (slot.artifact is not None or old_d is not None):
                    slot.epoch += 1
                    changed_slots.append(slot)
                slot.descriptor = new_d
            cleared_mods = frozenset(s.module_id for s in changed_slots)
            to_close, to_purge = self._detach_slots_batch_locked(changed_slots)
            for mid, slot in list(self._slots.items()):
                if slot.descriptor is None and slot.artifact is None and not slot.retiring:
                    self._slots.pop(mid, None)
            for mid, desc in new_map.items():
                self._slot_locked(mid).descriptor = desc
        if cleared_mods:
            self._container.clear_degraded(cleared_mods)
        try:
            if to_close:
                with guard_standard_streams():
                    ev_diags = LifoResourceStack.run_closers(to_close)
                self._record_pending_teardown_diags(ev_diags)
        finally:
            for pkg in to_purge:
                ProtectedModuleLoader.cleanup_package(pkg)

    def _detach_slots_batch_locked(
        self,
        slots: Sequence[_ModuleSlot],
    ) -> tuple[tuple[TaggedCloser, ...], list[str]]:
        """入s->lock摘產物->回tuple"""
        if not slots:
            return ((), [])
        idle_prefixes: set[str] = set()
        immediate_pkgs: list[str] = []
        for slot in slots:
            art = slot.artifact
            slot.artifact = None
            slot.phase = _SlotPhase.UNLOADED
            slot.tasks.clear()
            self._default_services_cache.pop(slot.module_id, None)
            prefix = str(slot.module_id)
            if art is not None and art.in_flight > 0:
                slot.retiring.append((art, self._lifo_stack.pop_tagged_by_prefixes(frozenset({prefix}))))
            else:
                idle_prefixes.add(prefix)
                if art is not None:
                    immediate_pkgs.append(art.package_key)
        immediate_closers = self._lifo_stack.pop_tagged_by_prefixes(frozenset(idle_prefixes))
        return (immediate_closers, immediate_pkgs)

    def _raise_if_degraded(self, module_id: ModuleId, fallback_task: Optional[str] = None) -> None:
        """入id->降級拋Err->回None"""
        deg = self._container.get_degraded(module_id)
        if deg is not None:
            raise YscbError(
                deg.code,
                deg.message,
                remediation=deg.remediation,
                source_task=deg.source_task or fallback_task,
            )

    def ensure_module_artifact_loaded(self, module_id: ModuleId, *, record_runtime_degraded: bool = True) -> YscbModule:
        """入id->載mod驗未降級->回Mod/拋Err"""
        return self._ensure_artifact_loaded_impl(module_id, record_runtime_degraded=record_runtime_degraded, allow_degraded=False)

    def _ensure_artifact_loaded_impl(
        self,
        module_id: ModuleId,
        *,
        record_runtime_degraded: bool = True,
        allow_degraded: bool = False,
    ) -> YscbModule:
        """入id->load_lk載入->回Mod/拋Err"""
        for _attempt in range(3):
            with self._lock:
                slot = self._slot_locked(module_id)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                if slot.artifact is not None:
                    return slot.artifact.instance
                load_lk = slot.load_lock
            # Why: 先放註冊表鎖再取單槽鎖免阻塞他槽；重試時重取當下槽鎖防ABA跨槽並發。
            with load_lk:
                if not allow_degraded:
                    deg = self._container.get_degraded(module_id) if record_runtime_degraded else self._container.get_runtime_degraded(module_id)
                    if deg is not None:
                        raise YscbError(deg.code, deg.message, remediation=deg.remediation, source_task=deg.source_task)
                loaded = self._try_load_artifact_once(
                    module_id,
                    expected_slot=slot,
                    record_runtime_degraded=record_runtime_degraded,
                )
                if loaded is not None:
                    return loaded
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' concurrently reloaded during load.")

    def _try_load_artifact_once(
        self,
        module_id: ModuleId,
        *,
        expected_slot: Optional[_ModuleSlot] = None,
        record_runtime_degraded: bool = True,
    ) -> Optional[YscbModule]:
        """入id->載入核槽位與epoch->回Mod|None"""
        with self._lock:
            slot = self._slots.get(module_id)
            if slot is None:
                if expected_slot is not None and self._is_unavailable_locked(expected_slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Module '{module_id}' is not registered.")
            if self._is_unavailable_locked(slot):
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
            if slot.artifact is not None:
                return slot.artifact.instance
            if expected_slot is not None and slot is not expected_slot:
                return None
            desc, start_ep = slot.descriptor, slot.epoch
        if desc is None:
            raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Module '{module_id}' is not registered.")
        art, bound_tasks = self._load_and_bind_tasks(module_id, desc, record_runtime_degraded=record_runtime_degraded)
        return self._commit_loaded_artifact(module_id, slot, art, bound_tasks, start_ep)

    def introspect_bound_route_specs(self, module_id: ModuleId) -> tuple[TaskRouteSpec, ...]:
        """入id->取RouteSpec->回tuple"""
        self.ensure_module_artifact_loaded(module_id, record_runtime_degraded=False)
        with self._lock:
            slot = self._slots.get(module_id)
            return tuple(t.route_spec for t in slot.tasks.values()) if slot is not None else ()

    def _load_and_bind_tasks(
        self, module_id: ModuleId, desc: ModuleDescriptor, *, record_runtime_degraded: bool,
    ) -> tuple[LoadedModuleArtifact, dict[TaskId, BoundTask]]:
        """入id,d->隔離載驗Task->回tuple"""
        try:
            in_mem = self._in_memory_modules.get(module_id)
            with resolve_active_profiler().scope_relative("LoadModule", module_id.value):
                with guard_standard_streams():
                    if module_id != CORE_MODULE_ID:
                        with (
                            active_step_invocation_scope(module_id, resolve_active_call_tree_id() or f"load-{module_id.value}"),
                            active_lazy_module_services_scope(
                                self._workspace_root,
                                module_id,
                                lambda mid=module_id: self._resolve_module_services(mid),
                            ),
                        ):
                            art = LoadedModuleArtifact(instance=in_mem, package_key="") if in_mem is not None else self._loader.load_module_artifact(desc)
                            try:
                                return (art, _validate_and_bind_module_tasks(module_id, desc, art.instance))
                            except BaseException:
                                ProtectedModuleLoader.cleanup_package(art.package_key)
                                raise
                    art = LoadedModuleArtifact(instance=in_mem, package_key="") if in_mem is not None else self._loader.load_module_artifact(desc)
                    try:
                        return (art, _validate_and_bind_module_tasks(module_id, desc, art.instance))
                    except BaseException:
                        ProtectedModuleLoader.cleanup_package(art.package_key)
                        raise
        except TaskCancelledException:
            raise
        except YscbError as exc:
            if record_runtime_degraded and exc.detail.code not in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.TASK_NOT_FOUND):
                self._container.record_degraded(module_id, exc.detail)
            raise
        except (Exception, SystemExit, GeneratorExit) as exc:
            det = ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' failed to load: {safe_exception_summary(exc)}")
            if record_runtime_degraded:
                self._container.record_degraded(module_id, det)
            raise YscbError(det.code, det.message) from exc

    def _commit_loaded_artifact(
        self,
        module_id: ModuleId,
        slot: _ModuleSlot,
        art: LoadedModuleArtifact,
        bound_tasks: dict[TaskId, BoundTask],
        start_ep: int,
    ) -> Optional[YscbModule]:
        """入s,a->核槽位與epoch提交->回Mod|None"""
        with self._lock:
            quiesced = self._is_unavailable_locked(slot)
            slot_live = self._slots.get(module_id) is slot
            epoch_ok = not quiesced and slot_live and slot.artifact is None and slot.epoch == start_ep
            if epoch_ok:
                slot.artifact, slot.tasks, slot.phase = art, bound_tasks, _SlotPhase.ARTIFACT_LOADED
                return art.instance
        ProtectedModuleLoader.cleanup_package(art.package_key)
        if quiesced:
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' quiesced during load.")
        return None

    def ensure_module_loaded_and_initialized(self, module_id: ModuleId) -> YscbModule:
        """入id->單飛跑init/start->回Mod"""
        cur_tid = threading.get_ident()
        cur_tree = resolve_active_call_tree_id()
        for _attempt in range(6):
            self._raise_if_degraded(module_id)
            with self._lock:
                slot = self._slot_locked(module_id)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree) and slot.artifact is not None:
                    return slot.artifact.instance
                eager_unstarted = (
                    self._require_eager_start
                    and slot.descriptor is not None
                    and slot.descriptor.eager_warmup
                    and slot.phase != _SlotPhase.STARTED
                )
                if (
                    not slot.initializing
                    and not slot.starting
                    and not eager_unstarted
                    and slot.artifact is not None
                    and slot.phase in (_SlotPhase.INITIALIZED, _SlotPhase.STARTED)
                ):
                    return slot.artifact.instance
            inst = self.ensure_module_artifact_loaded(module_id)
            start_ep = 0
            pinned_art: Optional[LoadedModuleArtifact] = None
            need_init = False
            need_start = False
            hook_tree = cur_tree or f"lc-{uuid.uuid4().hex}"
            with self._drain_cond:
                slot = self._slot_locked(module_id)
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree) and slot.artifact is not None:
                    return slot.artifact.instance
                want_eager = self._require_eager_start and slot.descriptor is not None and slot.descriptor.eager_warmup
                while slot.initializing or (want_eager and slot.starting):
                    if self._is_unavailable_locked(slot):
                        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                    self._drain_cond.wait(timeout=0.05)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                self._raise_if_degraded(module_id)
                if slot.artifact is None or slot.artifact.instance is not inst:
                    continue
                need_init = slot.phase == _SlotPhase.ARTIFACT_LOADED
                need_start = (
                    self._require_eager_start
                    and slot.descriptor is not None
                    and slot.descriptor.eager_warmup
                    and slot.phase != _SlotPhase.STARTED
                )
                if not need_init and not need_start:
                    return slot.artifact.instance
                if need_init:
                    slot.initializing = True
                if need_start:
                    slot.starting = True
                slot.lifecycle_owner_tid = cur_tid
                slot.lifecycle_owner_trees.add(hook_tree)
                start_ep, pinned_art = slot.epoch, slot.artifact
                pinned_art.in_flight += 1
            try:
                if need_init:
                    inst = self._run_slot_lifecycle_hook(
                        module_id, inst, start_ep, _SlotPhase.INITIALIZED, "on_init", hook_tree
                    )
                if need_start:
                    self._run_slot_lifecycle_hook(
                        module_id, inst, start_ep, _SlotPhase.STARTED, "on_start", hook_tree
                    )
                return inst
            finally:
                with self._drain_cond:
                    s_fin = self._slot_locked(module_id)
                    if need_init:
                        s_fin.initializing = False
                    if need_start:
                        s_fin.starting = False
                    if s_fin.lifecycle_owner_tid == cur_tid:
                        s_fin.lifecycle_owner_tid = None
                    s_fin.lifecycle_owner_trees.discard(hook_tree)
                    self._drain_cond.notify_all()
                self._release_artifact_in_flight(module_id, require_non_none(pinned_art))
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' concurrently reloaded during init.")

    def _release_artifact_in_flight(self, mod_id: ModuleId, art: LoadedModuleArtifact, *, attach_to_step: bool = False) -> tuple[ErrorDetail, ...]:
        """入id,a->減數清退役->回tuple"""
        to_clean: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = []
        with self._drain_cond:
            slot = self._slot_locked(mod_id)
            art.in_flight = max(0, art.in_flight - 1)
            if slot.retiring:
                ready = [entry for entry in slot.retiring if entry[0].in_flight == 0]
                if ready:
                    to_clean = ready
                    slot.retiring = [entry for entry in slot.retiring if entry[0].in_flight > 0]
            if slot.descriptor is None and slot.artifact is None and not slot.retiring:
                self._slots.pop(mod_id, None)
            self._drain_cond.notify_all()
        retire_diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for r_art, r_closers in to_clean:
            try:
                with guard_standard_streams():
                    retire_diags.extend(LifoResourceStack.run_closers(r_closers))
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            finally:
                ProtectedModuleLoader.cleanup_package(r_art.package_key)
        if retire_diags and not attach_to_step:
            self._record_pending_teardown_diags(retire_diags)
        if deferred_base is not None:
            raise deferred_base
        return tuple(retire_diags)

    def _run_slot_lifecycle_hook(
        self, module_id: ModuleId, inst: YscbModule, start_ep: int, target_phase: _SlotPhase, hook_tag: str,
        hook_tree_id: str,
    ) -> YscbModule:
        """入id,m->跑鉤敗逐出->回Mod"""
        _ = ensure_scoped_finder()
        try:
            with (
                resolve_active_profiler().scope_relative("ModuleLifecycle", f"{module_id.value}.{hook_tag}"),
                guard_standard_streams(),
                active_step_invocation_scope(module_id, hook_tree_id),
            ):
                if self._require_eager_start:
                    with active_step_caller_env_scope({}):
                        with active_module_services_scope(self._resolve_module_services(module_id)):
                            close_fn = (
                                inst.on_init(self._workspace_root)
                                if target_phase == _SlotPhase.INITIALIZED
                                else inst.on_start(self._workspace_root)
                            )
                else:
                    with active_module_services_scope(self._resolve_module_services(module_id)):
                        close_fn = (
                            inst.on_init(self._workspace_root)
                            if target_phase == _SlotPhase.INITIALIZED
                            else inst.on_start(self._workspace_root)
                        )
        except TaskCancelledException:
            self._evict_failed_slot(module_id, start_ep)
            raise
        except YscbError as exc:
            self._evict_failed_slot(module_id, start_ep)
            if exc.detail.code not in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.TASK_NOT_FOUND):
                self._container.record_degraded(module_id, exc.detail)
            raise
        except (Exception, SystemExit, GeneratorExit) as exc:
            self._evict_failed_slot(module_id, start_ep)
            label = "on_init" if target_phase == _SlotPhase.INITIALIZED else "warmup"
            det = ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' {label} failed: {safe_exception_summary(exc)}")
            self._container.record_degraded(module_id, det)
            raise YscbError(det.code, det.message) from exc
        except BaseException:
            self._evict_failed_slot(module_id, start_ep)
            raise
        return self._commit_phase_or_abort(module_id, inst, start_ep, target_phase, close_fn, hook_tag)

    def _commit_phase_or_abort(
        self, module_id: ModuleId, inst: YscbModule, start_ep: int, target_phase: _SlotPhase,
        close_fn: Optional[Callable[[], None]], hook_tag: str,
    ) -> YscbModule:
        """入id,fn->核epoch推LIFO->回Mod/拋Err"""
        with self._lock:
            cur_slot_pkg = (
                self._slots[module_id].artifact.package_key
                if module_id in self._slots and self._slots[module_id].artifact is not None
                else ""
            )
        guarded_closer = (
            _wrap_guarded_closer(
                self._workspace_root,
                module_id,
                cur_slot_pkg,
                lambda mid=module_id: self._resolve_module_services(mid),
                close_fn,
            )
            if close_fn is not None
            else None
        )
        committed = False
        with self._lock:
            slot = self._slot_locked(module_id)
            if not self._is_unavailable_locked(slot) and slot.epoch == start_ep and slot.artifact is not None and slot.artifact.instance is inst:
                slot.phase = target_phase
                if guarded_closer is not None:
                    self._lifo_stack.push_closeable(f"{module_id}.{hook_tag}", guarded_closer)
                committed = True
        if committed:
            init_cb = self._on_module_initialized
            if target_phase == _SlotPhase.INITIALIZED and init_cb is not None:
                invoke_observer_safely(lambda: init_cb(module_id))
            return inst
        if guarded_closer is not None:
            void_diags = LifoResourceStack.run_void_closer(f"{module_id}.{hook_tag}", guarded_closer)
            self._record_pending_teardown_diags(void_diags)
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' invalidated during {hook_tag}.")

    def _evict_failed_slot(self, module_id: ModuleId, expected_epoch: int) -> None:
        """入id,ep->升epoch清敗槽->回None"""
        to_close: tuple[TaggedCloser, ...] = ()
        to_purge: list[str] = []
        with self._lock:
            slot = self._slot_locked(module_id)
            if slot.epoch == expected_epoch:
                slot.epoch += 1
                to_close, to_purge = self._detach_slots_batch_locked((slot,))
        try:
            if to_close:
                with guard_standard_streams():
                    self._record_pending_teardown_diags(LifoResourceStack.run_closers(to_close))
        finally:
            for pkg in to_purge:
                ProtectedModuleLoader.cleanup_package(pkg)

    def warmup_modules(self, only_modules: Optional[frozenset[ModuleId]] = None) -> Mapping[ModuleId, Callable[[], None]]:
        """入only->篩預熱建鉤->回Mapping"""
        with self._lock:
            mod_ids = [
                m for m, s in self._slots.items()
                if s.descriptor is not None and s.descriptor.eager_warmup and not self._container.has_index_degraded(m)
                and (only_modules is None or m in only_modules)
            ]
        return {mid: self._build_idempotent_start_hook(mid) for mid in mod_ids}

    def _build_idempotent_start_hook(self, mod_id: ModuleId) -> Callable[[], None]:
        """入id->建start閉包->回fn"""
        def _run() -> None:
            cur_tid = threading.get_ident()
            cur_tree = resolve_active_call_tree_id()
            hook_tree = cur_tree or f"lc-{uuid.uuid4().hex}"
            inst = self.ensure_module_loaded_and_initialized(mod_id)
            with self._drain_cond:
                slot = self._slot_locked(mod_id)
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree):
                    return
                while slot.starting or slot.initializing:
                    if self._is_unavailable_locked(slot):
                        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{mod_id}' is quiesced.")
                    self._drain_cond.wait(timeout=0.05)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{mod_id}' is quiesced.")
                self._raise_if_degraded(mod_id)
                if slot.phase == _SlotPhase.STARTED or slot.artifact is None or slot.artifact.instance is not inst:
                    return
                slot.starting = True
                slot.lifecycle_owner_tid = cur_tid
                slot.lifecycle_owner_trees.add(hook_tree)
                start_ep = slot.epoch
                pinned_art = slot.artifact
                pinned_art.in_flight += 1
            try:
                self._run_slot_lifecycle_hook(mod_id, inst, start_ep, _SlotPhase.STARTED, "on_start", hook_tree)
            finally:
                with self._drain_cond:
                    s_fin = self._slot_locked(mod_id)
                    s_fin.starting = False
                    if s_fin.lifecycle_owner_tid == cur_tid:
                        s_fin.lifecycle_owner_tid = None
                    s_fin.lifecycle_owner_trees.discard(hook_tree)
                    self._drain_cond.notify_all()
                self._release_artifact_in_flight(mod_id, pinned_art)

        return _run

    def is_lifecycle_owner_tree(self, tree_id: Optional[str]) -> bool:
        """入t->lock查跑鉤->回bool"""
        if not tree_id:
            return False
        with self._lock:
            return any(tree_id in slot.lifecycle_owner_trees for slot in self._slots.values())

    def map_batch_locally(self, task_id: TaskId, event_id: EventId, event_payloads: Sequence[JsonObject]) -> WorkerMapBatchReply:
        """入tid,eid->釘選映事件->回Rep"""
        pinned_art: Optional[LoadedModuleArtifact] = None
        try:
            with (
                active_lazy_module_services_scope(
                    self._workspace_root,
                    task_id.module_id,
                    lambda: self._resolve_module_services(task_id.module_id),
                ),
                active_step_invocation_scope(task_id.module_id, resolve_active_call_tree_id()),
                guard_standard_streams(),
            ):
                task, pinned_art = self._acquire_pinned_task(task_id, skip_module_init=True)
                skip, mapped_obj = task.map_subscription_batch(event_id, event_payloads)
            return WorkerMapBatchReply(ok=True, skip=skip, mapped_input=mapped_obj)
        except (TaskCancelledException, YscbError) as exc:
            return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
        except (Exception, SystemExit, GeneratorExit) as exc:
            return WorkerMapBatchReply(ok=False, error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Event batch_mapper failed in '{task_id}': {safe_exception_summary(exc)}", source_task=str(task_id)))
        finally:
            if pinned_art is not None:
                self._release_artifact_in_flight(task_id.module_id, pinned_art)

    def unload_all_modules(self, *, grace_sec: float = 0.2) -> tuple[ErrorDetail, ...]:
        """入g->排空卸全mod->回tuple"""
        with self._lock:
            all_ids = frozenset(self._slots.keys())
        if all_ids:
            return self.unload_modules(all_ids, drain_in_flight=True, grace_sec=grace_sec, force_retire=True)
        return self.drain_pending_teardown_diagnostics()

    def unload_modules(
        self, modules: frozenset[ModuleId], *, drain_in_flight: bool = False, grace_sec: float = 2.0, force_retire: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入mods->升epoch跑LIFO->回tuple"""
        deadline = time.monotonic() + clamp_wait_sec(grace_sec, min_sec=0.05, allow_none=False)
        forced_retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = []
        with self._drain_cond:
            target_slots = [self._slot_locked(m) for m in modules]
            for s in target_slots:
                s.epoch += 1
            while drain_in_flight and any(s.has_active_or_retiring_work() for s in target_slots) and time.monotonic() < deadline:
                self._drain_cond.wait(timeout=0.02)
            immediate_closers, evicted_pkgs = self._detach_slots_batch_locked(target_slots)
            if force_retire:
                for s in target_slots:
                    forced_retiring.extend(s.retiring)
                    s.retiring.clear()
        self._container.clear_degraded(modules)
        with resolve_active_profiler().scope_relative("ModuleLifecycle/Unload"):
            return self._finalize_unloaded_batches(immediate_closers, evicted_pkgs, forced_retiring)

    def _finalize_unloaded_batches(
        self,
        immediate_closers: tuple[TaggedCloser, ...],
        evicted_pkgs: list[str],
        forced_retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]],
    ) -> tuple[ErrorDetail, ...]:
        """入b->跑LIFO清pkg->回tuple"""
        diags: list[ErrorDetail] = list(self.drain_pending_teardown_diagnostics())
        deferred_base: Optional[BaseException] = None
        try:
            if immediate_closers:
                with guard_standard_streams():
                    diags.extend(LifoResourceStack.run_closers(immediate_closers))
        except BaseException as base_exc:
            deferred_base = base_exc
        finally:
            for pkg in evicted_pkgs:
                ProtectedModuleLoader.cleanup_package(pkg)
        for r_art, r_closers in forced_retiring:
            try:
                if r_closers:
                    with guard_standard_streams():
                        diags.extend(LifoResourceStack.run_closers(r_closers))
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            finally:
                ProtectedModuleLoader.cleanup_package(r_art.package_key)
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def _acquire_pinned_task(
        self,
        task_id: TaskId,
        *,
        skip_module_init: bool = False,
    ) -> tuple[BoundTask, LoadedModuleArtifact]:
        """入tid->lock增in_flight->回tuple"""
        if not skip_module_init:
            self._raise_if_degraded(task_id.module_id, str(task_id))
        valid_phases = (
            (_SlotPhase.ARTIFACT_LOADED, _SlotPhase.INITIALIZED, _SlotPhase.STARTED)
            if skip_module_init
            else (_SlotPhase.INITIALIZED, _SlotPhase.STARTED)
        )
        cur_tid = threading.get_ident()
        cur_tree = resolve_active_call_tree_id()
        for _attempt in range(3):
            if skip_module_init:
                self._ensure_artifact_loaded_impl(task_id.module_id, allow_degraded=True)
            else:
                self.ensure_module_loaded_and_initialized(task_id.module_id)
            with self._drain_cond:
                slot = self._slot_locked(task_id.module_id)
                reentrant_lc = slot.is_owned_by_lifecycle(cur_tid, cur_tree)
                if slot.artifact is None or (slot.phase not in valid_phases and not reentrant_lc):
                    continue
                task = slot.tasks.get(task_id)
                if task is None:
                    raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Task '{task_id}' not found in module '{task_id.module_id}'.", source_task=str(task_id))
                art = require_non_none(slot.artifact)
                art.in_flight += 1
                return (task, art)
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{task_id.module_id}' concurrently reloaded during lookup.", source_task=str(task_id))

    def execute_step_locally(self, spec: LocalStepExecutionSpec) -> WorkerStepReply:
        """入spec->跑單步釋釘選->回Rep"""
        pinned_box: list[LoadedModuleArtifact] = []
        step_reply: Optional[WorkerStepReply] = None
        try:
            step_reply = self._run_counted_local_step(spec, pinned_box)
        finally:
            if pinned_box:
                retire_diags = self._release_artifact_in_flight(spec.task_id.module_id, pinned_box[0], attach_to_step=(step_reply is not None))
                if step_reply is not None and retire_diags:
                    step_reply = replace(step_reply, teardown_diagnostics=(*step_reply.teardown_diagnostics, *retire_diags))
        return require_non_none(step_reply)

    def _run_counted_local_step(self, spec: LocalStepExecutionSpec, pinned_box: list[LoadedModuleArtifact]) -> WorkerStepReply:
        """入spec->建Context跑單步->回Rep"""
        outbox = TaskLocalOutbox(spec.task_id, spec.base_lineage, workspace_scope=self._workspace_root.comparison_key)
        svc_box: list[ModuleRuntimeServices] = []

        def _get_step_services() -> ModuleRuntimeServices:
            if not svc_box:
                svc_box.append(self._resolve_module_services(spec.task_id.module_id))
            return svc_box[0]

        ctx = StepTaskContext(self._workspace_root, spec, outbox, _get_step_services)
        try:
            spec.cancel_token.raise_if_cancelled()
            with (
                active_step_caller_env_scope(spec.caller_env),
                active_lazy_module_services_scope(self._workspace_root, spec.task_id.module_id, _get_step_services),
            ):
                task, pinned_art = self._acquire_pinned_task(spec.task_id, skip_module_init=spec.skip_module_init)
                pinned_box.append(pinned_art)
                with guard_standard_streams(allow_interactive_tty=(task.interactive_tty or spec.interactive_tty)):
                    with resolve_active_profiler().scope_relative("Task", spec.task_id.value):
                        step_out = task.execute_encoded_with_presentation(
                            spec.raw_input,
                            ctx,
                            include_presentation=spec.include_presentation,
                            expected_typed_output=spec.expected_typed_output,
                            typed_output_sink=spec.typed_output_sink,
                        )
            latched = ctx.latched_fatal_error()
            if latched is not None:
                outbox.discard()
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            return WorkerStepReply(
                ok=True,
                raw_output=step_out.raw_output,
                committed_events=outbox.drain_committed(),
                rendered_text=step_out.rendered_text,
                exit_code=step_out.exit_code,
            )
        except (TaskCancelledException, YscbError) as exc:
            outbox.discard()
            latched = ctx.latched_fatal_error()
            if latched is not None:
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            is_fatal = False if isinstance(exc, TaskCancelledException) else is_fatal_error_code(exc.detail.code)
            was_preempted = exc.detail.code == ErrorCode.TASK_PREEMPTED and spec.cancel_token.is_preempted
            return WorkerStepReply(ok=False, preempted=was_preempted, fatal_abort_turn=is_fatal, error=exc.detail.with_fallback_task(str(spec.task_id)))
        except (Exception, SystemExit, GeneratorExit) as exc:
            outbox.discard()
            latched = ctx.latched_fatal_error()
            if latched is not None:
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            return WorkerStepReply(ok=False, error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, safe_exception_summary(exc), source_task=str(spec.task_id)))
