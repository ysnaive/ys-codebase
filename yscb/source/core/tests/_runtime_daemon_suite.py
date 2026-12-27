"""Domain tests for core.execution.runtime and core.execution.daemon."""

from __future__ import annotations

from dataclasses import dataclass, fields
import inspect
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import tracemalloc
import types
from typing import Callable, Optional, Sequence
from unittest import mock

from core.execution.daemon import (
    DaemonQuiesceControl,
    DaemonReloadControl,
    DaemonResumeControl,
    DaemonRunState,
    DaemonStatusSnapshot,
    DaemonStopControl,
    DaemonWatcherConfig,
    IdleTtlMonitor,
    PeriodicTriggerLoop,
    REAP_THRESHOLD,
    SingleFlightDaemonSpawner,
    WorkspaceDaemon,
    bind_daemon_pid,
    env_fingerprint,
    is_reaping_env,
    mark_clean_exit,
    query_daemon_control,
    record_spawn,
)
from core.execution.event import CausalLineage, EventMetadata, EventSubscriptionSpec
from core.execution.lifecycle import ContainerState, LifoResourceStack, WorkerContainerLifecycle
from core.execution.rpc import (
    probe_daemon_endpoint,
    DaemonConnectionConfig,
    FrameKind,
)
from core.execution.runtime import (
    sanitize_caller_env,
    BoundTask,
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    ConcurrencyMode,
    DaemonRpcInvokeReply,
    DispatchMode,
    DispatcherHostOptions,
    EnvLeaseAcquireFn,
    EnvTouchUsedFn,
    ExecutionPriority,
    InvokeRequest,
    LifecycleReloadGate,
    MODULE_INSTALLED_EVENT_ID,
    MODULE_REMOVING_EVENT_ID,
    ModuleDescriptor,
    PeriodicScheduleSpec,
    PriorityHandle,
    ProcessResult,
    LoadedModuleArtifact,
    LocalModuleSlotRegistry,
    ProtectedModuleLoader,
    ResourceAcquireSpec,
    ResourceCoordinator,
    RuntimeDispatcher,
    SecurityTier,
    Task,
    TaskContext,
    TaskExposure,
    TaskMetadata,
    TaskOutcome,
    TaskRouteSpec,
    WORKSPACE_RELOADED_EVENT_ID,
    WorkerRecycleRecord,
    WorkerStepReply,
    YscbModule,
    build_workspace_module_services_factory,
)
from core.surface.sdk import (
    Empty as SdkEmpty,
    Module as SdkModule,
    define_event as sdk_define_event,
    on_event as sdk_on_event,
    task as sdk_task,
)
from core.filesystem.fs import (
    PollingDirectoryWatcher,
    atomic_write_json,
    read_json_dict,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    EventId,
    FlightLogConfig,
    FlightLogRouter,
    HostMemorySnapshot,
    HostPath,
    JsonObject,
    LogLevel,
    ModuleId,
    ProfilerNodeSnapshot,
    ProfilerRingBuffer,
    ProfilerSession,
    TaskId,
    YscbError,
    is_process_alive,
    strict_parse_json_object,
)
from core.filesystem.vfs import MemoryVfsProvider, MountRule, UriMountTable, VfsHub, build_standard_mount_rules
from _boot import (
    FileConfigView,
    ManifestModuleProvider,
    build_dispatcher_for_workspace,
    resolve_dedicated_venv_py,
)
from _harness import (
    AST_OUTLINE_META,
    ECHO_TIER0_META,
    EchoInDto,
    KDB_SEARCH_META,
    OutlineInDto,
    OutlineOutDto,
    SearchInDto,
    SimpleOutDto,
    assert_raises_val_error,
    check,
    expect_yscb_code,
    jint,
    provision_live_workspace,
    stop_daemon_cleanly,
    wait_for_daemon_online,
    wait_until,
    write_module,
)


class _ToxicStrRuntimeError(RuntimeError):
    def __str__(self) -> str:
        raise RuntimeError("toxic __str__ in runtime test")


@dataclass(frozen=True, slots=True)
class _InMemReqDto:
    key: str


@dataclass(frozen=True, slots=True)
class _InMemRespDto:
    echo: str


class _InMemProbeTask(Task[_InMemReqDto, _InMemRespDto]):
    def __init__(self, mod_name: str, out_log: list[str]) -> None:
        self._meta = TaskMetadata(
            task_id=TaskId(f"{mod_name}.ping"),
            input_type=_InMemReqDto,
            output_type=_InMemRespDto,
            dispatch_mode=DispatchMode.HYBRID,
        )
        self._out_log = out_log

    @property
    def metadata(self) -> TaskMetadata[_InMemReqDto, _InMemRespDto]:
        return self._meta

    def run(self, req: _InMemReqDto, _ctx: TaskContext) -> _InMemRespDto:
        self._out_log.append(req.key)
        return _InMemRespDto(echo=f"mem:{req.key}")


class _InMemProbeModule(YscbModule):
    def __init__(self, mod_name: str, out_log: list[str], *, toxic_close: bool = False) -> None:
        self._mod_id = ModuleId(mod_name)
        self._tasks = (_InMemProbeTask(mod_name, out_log),)
        self._toxic_close = toxic_close

    @property
    def module_id(self) -> ModuleId:
        return self._mod_id

    def tasks(self) -> Sequence[BoundTask]:
        return self._tasks

    def on_init(self, _workspace_root: HostPath) -> Optional[Callable[[], None]]:
        if not self._toxic_close:
            return None

        def _fail_close() -> None:
            raise _ToxicStrRuntimeError("teardown fail")

        return _fail_close
@dataclass(frozen=True, slots=True)
class _CoordReqDto:
    eq_key: str
    mode_tag: str = "normal"
    emit_bad_event: bool = False


@dataclass(frozen=True, slots=True)
class _CoordOutDto:
    seen_priority: str
    run_seq: int


@dataclass(frozen=True, slots=True)
class _EvFailDto:
    msg: str


class _CoalesceControl:
    def __init__(self) -> None:
        self.runs = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.saw_cancelled = False


def _build_coord_test_module(ctrl: _CoalesceControl) -> YscbModule:
    ev_fail = EventMetadata(EventId("cmod.fail_ev"), _EvFailDto)

    class _SerialSameKeyTask(Task[_CoordReqDto, _CoordOutDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("cmod.serial_same_key"),
                input_type=_CoordReqDto,
                output_type=_CoordOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                resource_key="shared.slot",
                concurrency_mode=ConcurrencyMode.PREEMPT,
            )

        @property
        def metadata(self) -> TaskMetadata[_CoordReqDto, _CoordOutDto]:
            return self._meta

        def run(self, _req: _CoordReqDto, ctx: TaskContext) -> _CoordOutDto:
            ctrl.runs += 1
            return _CoordOutDto(seen_priority=ctx.effective_priority.value, run_seq=ctrl.runs)

    class _CoalTask(Task[_CoordReqDto, _CoordOutDto]):
        def __init__(self, serial_meta: TaskMetadata[_CoordReqDto, _CoordOutDto]) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("cmod.coal"),
                input_type=_CoordReqDto,
                output_type=_CoordOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                resource_key="shared.slot",
                concurrency_mode=ConcurrencyMode.SERIALIZE,
            )
            self._serial_meta = serial_meta

        @property
        def metadata(self) -> TaskMetadata[_CoordReqDto, _CoordOutDto]:
            return self._meta

        def run(self, req: _CoordReqDto, ctx: TaskContext) -> _CoordOutDto:
            ctrl.runs += 1
            seq = ctrl.runs
            if req.mode_tag in ("wait", "wait_cycle"):
                ctrl.entered.set()
                ctrl.release.wait(timeout=3.0)
            if req.mode_tag == "reenter_illegal":
                nested_out = ctx.call(
                    self._serial_meta.task_id,
                    _CoordReqDto(eq_key="inner"),
                    output_type=self._serial_meta.output_type,
                )
                if not nested_out.ok and nested_out.error is not None:
                    nested_out.error.raise_as_exception()
            if req.emit_bad_event:
                msg_val = "cycle" if req.mode_tag == "wait_cycle" else "bad_sub"
                ctx.emit(ev_fail, _EvFailDto(msg=msg_val))
            if ctx.cancel_token.is_cancelled:
                ctrl.saw_cancelled = True
                ctx.cancel_token.raise_if_cancelled()
            return _CoordOutDto(seen_priority=ctx.effective_priority.value, run_seq=seq)

    class _CoalFailSubTask(Task[_EvFailDto, _CoordOutDto]):
        def __init__(self) -> None:
            sub = EventSubscriptionSpec(ev_fail, lambda items: items[0] if items else None)
            self._meta = TaskMetadata(
                task_id=TaskId("cmod.sub_fail"),
                input_type=_EvFailDto,
                output_type=_CoordOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                subscriptions=(sub,),
            )

        @property
        def metadata(self) -> TaskMetadata[_EvFailDto, _CoordOutDto]:
            return self._meta

        def run(self, _item: _EvFailDto, ctx: TaskContext) -> _CoordOutDto:
            if _item.msg == "cycle":
                ctx.emit(ev_fail, _EvFailDto(msg="cycle_derived"))
                return _CoordOutDto(seen_priority=ctx.effective_priority.value, run_seq=0)
            raise _ToxicStrRuntimeError("step5 derived failure")

    class _PreemptTask(Task[_CoordReqDto, _CoordOutDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("cmod.preempt"),
                input_type=_CoordReqDto,
                output_type=_CoordOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                resource_key="preempt.slot",
                concurrency_mode=ConcurrencyMode.PREEMPT,
            )

        @property
        def metadata(self) -> TaskMetadata[_CoordReqDto, _CoordOutDto]:
            return self._meta

        def run(self, req: _CoordReqDto, ctx: TaskContext) -> _CoordOutDto:
            if req.mode_tag == "wait":
                ctrl.entered.set()
                if ctx.cancel_token.wait(timeout_sec=3.0):
                    ctrl.saw_cancelled = True
                    ctx.cancel_token.raise_if_cancelled()
            return _CoordOutDto(seen_priority=ctx.effective_priority.value, run_seq=0)

    class _CoalModule(YscbModule):
        def __init__(self) -> None:
            serial_t = _SerialSameKeyTask()
            self._tasks = (_CoalTask(serial_t.metadata), serial_t, _CoalFailSubTask(), _PreemptTask())

        @property
        def module_id(self) -> ModuleId:
            return ModuleId("cmod")

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    return _CoalModule()


class _EmptyModuleProvider:
    def list_modules(self) -> Sequence[ModuleDescriptor]:
        return ()

    def get_module(self, _module_id: ModuleId) -> Optional[ModuleDescriptor]:
        return None

    def reload(self) -> None:
        return None


def _verify_coalesce_and_reentrancy(tmp_root: Path) -> None:
    ws_hp = HostPath(tmp_root / "ws_coord")
    ws_hp.path.mkdir(parents=True, exist_ok=True)
    ctrl = _CoalesceControl()
    coal_mod = _build_coord_test_module(ctrl)
    assert_raises_val_error(
        lambda: DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(coal_mod, coal_mod),
        )
    )
    disp = RuntimeDispatcher(
        workspace_root=ws_hp,
        cache_dir=ws_hp.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(coal_mod,),
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        res_pair: list[TaskOutcome[object]] = []

        def _invoke_coal(
            eq_key: str,
            mode_tag: str,
            prio: ExecutionPriority,
            sink: list[TaskOutcome[object]],
            tok: Optional[CancellationToken] = None,
            emit_bad: bool = False,
            prop: Optional[CallPropagationContext] = None,
        ) -> None:
            req = InvokeRequest(
                task_id=TaskId("cmod.coal"),
                raw_input={"eq_key": eq_key, "mode_tag": mode_tag, "emit_bad_event": emit_bad},
                workspace_root=ws_hp,
                caller_cwd=ws_hp,
                routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                priority=prio,
                propagation=prop if prop is not None else CallPropagationContext(),
            )
            sink.append(disp.invoke(req, cancel_token=tok))

        t_lead = threading.Thread(
            target=_invoke_coal, args=("k_alpha", "wait", ExecutionPriority.BACKGROUND, res_pair)
        )
        t_lead.start()
        check(ctrl.entered.wait(timeout=2.0), "Leader did not enter SERIALIZE")
        t_follow = threading.Thread(
            target=_invoke_coal, args=("k_alpha", "normal", ExecutionPriority.FOREGROUND, res_pair)
        )
        t_follow.start()
        time.sleep(0.08)
        ctrl.release.set()
        t_lead.join(timeout=3.0)
        t_follow.join(timeout=3.0)
        check(len(res_pair) == 2 and all(o.ok for o in res_pair), f"SERIALIZE pair failed: {res_pair}")
        check(
            all(isinstance(o.value, dict) and o.value.get("seen_priority") == "foreground" for o in res_pair),
            f"PriorityHandle elevation missing: {res_pair}",
        )
        check(ctrl.runs == 2, f"Expected 2 sequential runs, got {ctrl.runs}")
    finally:
        disp.shutdown(grace_ms=200)


def _verify_coord_edge_cases(tmp_root: Path) -> None:
    ws_hp = HostPath(tmp_root / "ws_coord_edges")
    ws_hp.path.mkdir(parents=True, exist_ok=True)
    ctrl = _CoalesceControl()
    coal_mod = _build_coord_test_module(ctrl)
    disp = RuntimeDispatcher(
        workspace_root=ws_hp,
        cache_dir=ws_hp.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(coal_mod,),
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)

        def _invoke(
            task_name: str,
            eq_key: str,
            mode_tag: str = "normal",
            prio: ExecutionPriority = ExecutionPriority.FOREGROUND,
            tok: Optional[CancellationToken] = None,
            emit_bad: bool = False,
            prop: Optional[CallPropagationContext] = None,
        ) -> TaskOutcome[object]:
            req = InvokeRequest(
                task_id=TaskId(task_name),
                raw_input={"eq_key": eq_key, "mode_tag": mode_tag, "emit_bad_event": emit_bad},
                workspace_root=ws_hp,
                caller_cwd=ws_hp,
                routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                priority=prio,
                propagation=prop if prop is not None else CallPropagationContext(),
            )
            return disp.invoke(req, cancel_token=tok)

        all_abort_res: list[TaskOutcome[object]] = []
        tok_a = CancellationToken()
        t_a = threading.Thread(
            target=lambda: all_abort_res.append(_invoke("cmod.coal", "k_abort", "wait", ExecutionPriority.BACKGROUND, tok_a))
        )
        t_a.start()
        check(ctrl.entered.wait(timeout=2.0), "Cancel probe step did not start")
        tok_a.cancel(reason="abort_a")
        ctrl.release.set()
        t_a.join(timeout=3.0)
        check(ctrl.saw_cancelled, "Caller cancel must cancel host step token")
        check(
            len(all_abort_res) == 1 and (not all_abort_res[0].ok) and all_abort_res[0].error is not None and all_abort_res[0].error.code == ErrorCode.TASK_CANCELLED,
            f"Cancel result mismatch: {all_abort_res}",
        )

        ctrl.entered.clear()
        ctrl.release.clear()
        ctrl.saw_cancelled = False
        diag_out = _invoke("cmod.coal", "k_diag", "normal", ExecutionPriority.FOREGROUND, emit_bad=True)
        check(
            any("<unprintable exception>" in d.message for d in diag_out.event_diagnostics),
            f"Step 5 event diagnostics missing: {diag_out}",
        )

        ill_out = _invoke("cmod.coal", "k_ill", "reenter_illegal")
        check(
            (not ill_out.ok) and ill_out.error is not None and ill_out.error.code == ErrorCode.ILLEGAL_LOCK_REENTRANCY,
            f"Expected ILLEGAL_LOCK_REENTRANCY, got {ill_out}",
        )

        ctrl.entered.clear()
        ctrl.saw_cancelled = False
        bg_out: list[TaskOutcome[object]] = []
        t_bg = threading.Thread(
            target=lambda: bg_out.append(_invoke("cmod.preempt", "p1", "wait", ExecutionPriority.BACKGROUND))
        )
        t_bg.start()
        check(ctrl.entered.wait(timeout=2.0), "PREEMPT background task did not enter")
        fg_out = _invoke("cmod.preempt", "p2", "normal", ExecutionPriority.FOREGROUND)
        t_bg.join(timeout=3.0)
        check(fg_out.ok and ctrl.saw_cancelled, "PREEMPT foreground did not cancel background waiter")
        check(
            len(bg_out) == 1 and (not bg_out[0].ok) and bg_out[0].error is not None
            and bg_out[0].error.code == ErrorCode.TASK_PREEMPTED,
            f"Background preempt outcome mismatch: {bg_out}",
        )
        post_out = _invoke("cmod.preempt", "p3", "normal", ExecutionPriority.BACKGROUND)
        check(post_out.ok, f"Lingering lock blocked post-preempt call: {post_out}")
    finally:
        disp.shutdown(grace_ms=200)


def _verify_step5_cycle_and_cross_proc_reentrancy(tmp_root: Path, venv_py: Path) -> None:
    ws_cyc = HostPath(tmp_root / "ws_step5_cycle")
    ws_cyc.path.mkdir(parents=True, exist_ok=True)
    ctrl_c = _CoalesceControl()
    disp_c = RuntimeDispatcher(
        workspace_root=ws_cyc,
        cache_dir=ws_cyc.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_build_coord_test_module(ctrl_c),),
        ),
    )
    try:
        disp_c.container_lifecycle.transition_boot_phase(ContainerState.READY)
        ctrl_c.release.set()
        cyc_out = disp_c.invoke(
            InvokeRequest(
                task_id=TaskId("cmod.coal"),
                raw_input={"eq_key": "k_cyc", "mode_tag": "wait_cycle", "emit_bad_event": True},
                workspace_root=ws_cyc,
                caller_cwd=ws_cyc,
                routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                priority=ExecutionPriority.FOREGROUND,
            )
        )
        check(
            (not cyc_out.ok) and cyc_out.error is not None and cyc_out.error.code == ErrorCode.EVENT_CYCLE_DETECTED,
            f"Step 5 derived EventCycleError failed: {cyc_out}",
        )
    finally:
        disp_c.shutdown(grace_ms=200)

    ws_cp = HostPath(tmp_root / "ws_cross_proc")
    provision_live_workspace(ws_cp.path)

    outer_code = (
        "from dataclasses import dataclass\n"
        "import os\n"
        "from typing import Sequence\n"
        "from core.execution.runtime import (\n"
        "    BoundTask, ConcurrencyMode, DispatchMode, SelfMutationScope,\n"
        "    Task, TaskContext, TaskMetadata, YscbModule,\n"
        ")\n"
        "from core.filesystem.fs import atomic_write_json\n"
        "from core.foundation import ModuleId, TaskId\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class OuterReq:\n"
        "    tag: str\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class OuterOut:\n"
        "    outer_pid: int\n"
        "    inner_pid: int\n"
        "    ok_nested: bool\n"
        "    err_code: str = ''\n\n"
        "class ReentOuterTask(Task[OuterReq, OuterOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(\n"
        "            TaskId('xs_outer.run'), OuterReq, OuterOut,\n"
        "            resource_key='xre.shared', concurrency_mode=ConcurrencyMode.SERIALIZE,\n"
        "        )\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[OuterReq, OuterOut]:\n"
        "        return self._meta\n"
        "    def run(self, req: OuterReq, ctx: TaskContext) -> OuterOut:\n"
        "        target = 'xs_inner.coal' if req.tag == 'bad_mode' else 'xs_inner.step'\n"
        "        sub = ctx.call(TaskId(target), {'tag': req.tag})\n"
        "        if sub.ok and isinstance(sub.value, dict):\n"
        "            ipid = int(sub.value.get('inner_pid', 0))\n"
        "            return OuterOut(outer_pid=os.getpid(), inner_pid=ipid, ok_nested=True)\n"
        "        ecode = sub.error.code.value if sub.error is not None else ''\n"
        "        return OuterOut(outer_pid=os.getpid(), inner_pid=0, ok_nested=False, err_code=ecode)\n\n"
        "class ColdMutTask(Task[OuterReq, OuterOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(\n"
        "            TaskId('xs_outer.mut'), OuterReq, OuterOut,\n"
        "            dispatch_mode=DispatchMode.COLD_ONLY,\n"
        "            mutation_scope=SelfMutationScope.MUTATES_MODULES,\n"
        "        )\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[OuterReq, OuterOut]:\n"
        "        return self._meta\n"
        "    def run(self, req: OuterReq, ctx: TaskContext) -> OuterOut:\n"
        "        atomic_write_json(ctx.workspace_root.join('.cache', 'mut_done.json'), {'tag': req.tag})\n"
        "        return OuterOut(outer_pid=os.getpid(), inner_pid=0, ok_nested=True)\n\n"
        "class XsOuterMod(YscbModule):\n"
        "    def __init__(self) -> None:\n"
        "        self._tasks = (ReentOuterTask(), ColdMutTask())\n"
        "    @property\n"
        "    def module_id(self) -> ModuleId:\n"
        "        return ModuleId('xs_outer')\n"
        "    def tasks(self) -> Sequence[BoundTask]:\n"
        "        return self._tasks\n\n"
        "def create_module() -> YscbModule:\n"
        "    return XsOuterMod()\n"
    )
    inner_code = (
        "from dataclasses import dataclass\n"
        "import os\n"
        "from typing import Sequence\n"
        "from core.execution.runtime import (\n"
        "    BoundTask, ConcurrencyMode, Task, TaskContext, TaskMetadata, YscbModule,\n"
        ")\n"
        "from core.foundation import ModuleId, TaskId\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class InnerReq:\n"
        "    tag: str\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class InnerOut:\n"
        "    inner_pid: int\n"
        "    tag: str\n\n"
        "class InnerStepTask(Task[InnerReq, InnerOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(\n"
        "            TaskId('xs_inner.step'), InnerReq, InnerOut,\n"
        "            resource_key='xre.shared', concurrency_mode=ConcurrencyMode.SERIALIZE,\n"
        "        )\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[InnerReq, InnerOut]:\n"
        "        return self._meta\n"
        "    def run(self, req: InnerReq, _ctx: TaskContext) -> InnerOut:\n"
        "        return InnerOut(inner_pid=os.getpid(), tag=req.tag)\n\n"
        "class InnerCoalTask(Task[InnerReq, InnerOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(\n"
        "            TaskId('xs_inner.coal'), InnerReq, InnerOut,\n"
        "            resource_key='xre.shared', concurrency_mode=ConcurrencyMode.PREEMPT,\n"
        "        )\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[InnerReq, InnerOut]:\n"
        "        return self._meta\n"
        "    def run(self, req: InnerReq, _ctx: TaskContext) -> InnerOut:\n"
        "        return InnerOut(inner_pid=os.getpid(), tag=req.tag)\n\n"
        "class XsInnerMod(YscbModule):\n"
        "    def __init__(self) -> None:\n"
        "        self._tasks = (InnerStepTask(), InnerCoalTask())\n"
        "    @property\n"
        "    def module_id(self) -> ModuleId:\n"
        "        return ModuleId('xs_inner')\n"
        "    def tasks(self) -> Sequence[BoundTask]:\n"
        "        return self._tasks\n\n"
        "def create_module() -> YscbModule:\n"
        "    return XsInnerMod()\n"
    )
    write_module(
        ws_cp.path,
        "xs_outer",
        {
            "tier1": False,
            "tasks": [
                {"task_id": "xs_outer.run", "resource_key": "xre.shared", "concurrency_mode": "serialize"},
                {
                    "task_id": "xs_outer.mut",
                    "dispatch_mode": "cold_only",
                    "mutation_scope": "mutates_modules",
                },
            ],
        },
        outer_code,
    )
    write_module(
        ws_cp.path,
        "xs_inner",
        {
            "tier1": True,
            "venv_group": "grp_xre",
            "tasks": [
                {"task_id": "xs_inner.step", "resource_key": "xre.shared", "concurrency_mode": "serialize"},
                {"task_id": "xs_inner.coal", "resource_key": "xre.shared", "concurrency_mode": "preempt"},
            ],
        },
        inner_code,
    )
    rig_cp = build_dispatcher_for_workspace(ws_cp, HostPath(venv_py), is_daemon_host=False, ttl_sec=8.0)
    try:
        warm_cp = rig_cp.dispatcher.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="warm_cp"))
        check(warm_cp.ok, f"Cross-proc daemon boot failed: {warm_cp}")
        wait_for_daemon_online(ws_cp, timeout_sec=10.0)
        req_re = InvokeRequest(
            task_id=TaskId("xs_outer.run"),
            raw_input={"tag": "cross_ok"},
            workspace_root=ws_cp,
            caller_cwd=ws_cp,
            routing_policy=ClientRoutingPolicy.STRICT_HOT,
        )
        out_re = rig_cp.dispatcher.invoke(req_re)
        check(
            out_re.ok and out_re.executed_hot and isinstance(out_re.value, dict) and out_re.value.get("ok_nested") is True,
            f"Cross-proc SERIALIZE reentrancy failed: {out_re}",
        )
        outer_pid = jint(out_re.value, "outer_pid")
        inner_pid = jint(out_re.value, "inner_pid")
        check(outer_pid > 0 and inner_pid > 0 and outer_pid != inner_pid, f"Expected separate OS pids: {out_re}")

        req_bad = InvokeRequest(
            task_id=TaskId("xs_outer.run"),
            raw_input={"tag": "bad_mode"},
            workspace_root=ws_cp,
            caller_cwd=ws_cp,
            routing_policy=ClientRoutingPolicy.STRICT_HOT,
        )
        out_bad = rig_cp.dispatcher.invoke(req_bad)
        check(
            (not out_bad.ok) and out_bad.error is not None
            and out_bad.error.code == ErrorCode.ILLEGAL_LOCK_REENTRANCY,
            f"Expected cross-proc ILLEGAL_LOCK_REENTRANCY on SERIALIZE->PREEMPT, got {out_bad}",
        )

        hot_mut = rig_cp.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("xs_outer.mut"),
                raw_input={"tag": "hot_deny"},
                workspace_root=ws_cp,
                caller_cwd=ws_cp,
                routing_policy=ClientRoutingPolicy.STRICT_HOT,
            )
        )
        check(
            (not hot_mut.ok) and hot_mut.error is not None and hot_mut.error.code == ErrorCode.COLD_DISPATCH_FORBIDDEN,
            f"COLD_ONLY must reject STRICT_HOT: {hot_mut}",
        )
        cold_mut = rig_cp.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("xs_outer.mut"),
                raw_input={"tag": "cold_ok"},
                workspace_root=ws_cp,
                caller_cwd=ws_cp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(cold_mut.ok and read_json_dict(ws_cp.join(".cache", "mut_done.json")) == {"tag": "cold_ok"}, "Cold MUTATES_MODULES failed")
    finally:
        rig_cp.dispatcher.shutdown(grace_ms=300)
        stop_daemon_cleanly(ws_cp)


def _verify_global_quiesce_and_controls(tmp_root: Path, venv_py: Path) -> None:
    ws_gate = HostPath(tmp_root / "ws_gate_unit")
    ws_gate.path.mkdir(parents=True, exist_ok=True)
    gate = LifecycleReloadGate(ws_gate)
    check(gate.try_begin_global_quiesce(leased=True), "Initial global quiesce failed")
    ep_first = gate.quiesce_epoch
    gate.record_quiesce_lease(5.0)
    wake_long = gate.next_quiesce_wakeup()
    gate.record_quiesce_lease(0.05)
    wake_after_short = gate.next_quiesce_wakeup()
    check(
        wake_long is not None and wake_after_short is not None and wake_after_short >= wake_long - 0.5,
        "Short quiesce lease shrank active long lease",
    )
    ep_cur = gate.quiesce_epoch
    check(ep_cur > ep_first, "record_quiesce_lease must advance epoch")
    stale_resume = gate.run_global_resume_guarded(ep_first, lambda: False)
    check(not stale_resume.started, "Stale expected_epoch should not resume")
    ok_resume = gate.run_global_resume_guarded(ep_cur, lambda: False)
    check(ok_resume.started and not ok_resume.need_restart, "Matching expected_epoch failed to resume")

    gate_exp = LifecycleReloadGate(ws_gate)
    check(gate_exp.try_begin_global_quiesce(leased=True), "Second gate quiesce failed")
    gate_exp.record_quiesce_lease(0.04)
    wait_until(lambda: gate_exp.due_quiesce_epoch() == gate_exp.quiesce_epoch, timeout_sec=1.5)

    ws_q = HostPath(tmp_root / "ws_live_quiesce")
    provision_live_workspace(ws_q.path)
    rig_q = build_dispatcher_for_workspace(ws_q, HostPath(venv_py), is_daemon_host=False, ttl_sec=10.0)
    cdir_q = ws_q.join(".cache")
    try:
        boot_out = rig_q.dispatcher.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="boot_quiesce"))
        check(boot_out.ok, f"Warm boot call failed: {boot_out}")
        wait_for_daemon_online(ws_q, timeout_sec=10.0)

        ctrl_req_ack = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_REQUEST, {"action": "ping"})
        check(
            ctrl_req_ack is not None and ctrl_req_ack.get("error") == ErrorCode.CODEC_VALIDATION_FAILED.value,
            f"CONTROL_REQUEST must reject codec_validation_failed: {ctrl_req_ack}",
        )
        legacy_q = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_QUIESCE, {"modules": ["space"], "lease_sec": 3.0})
        check(
            legacy_q is not None and legacy_q.get("error") == ErrorCode.CODEC_VALIDATION_FAILED.value,
            f"CONTROL_QUIESCE must reject legacy modules field: {legacy_q}",
        )
        legacy_res = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_RESUME, {"modules": ["space"]})
        check(
            legacy_res is not None and legacy_res.get("error") == ErrorCode.CODEC_VALIDATION_FAILED.value,
            f"CONTROL_RESUME must reject legacy modules field: {legacy_res}",
        )

        q_short = query_daemon_control(
            cdir_q, ws_q, FrameKind.CONTROL_QUIESCE, {"lease_sec": 0.2, "drain_timeout_sec": 2.0}
        )
        check(q_short is not None and q_short.get("ok") and q_short.get("state") == "quiesced", f"Short quiesce failed: {q_short}")
        wait_until(
            lambda: (
                (st := query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_STATUS)) is not None
                and isinstance(st.get("status"), dict)
                and st["status"].get("state") == "ready"
            ),
            timeout_sec=3.0,
        )

        q_hold = query_daemon_control(
            cdir_q, ws_q, FrameKind.CONTROL_QUIESCE, {"lease_sec": 8.0, "drain_timeout_sec": 2.0}
        )
        check(q_hold is not None and q_hold.get("ok"), f"Hold quiesce failed: {q_hold}")
        ep_hold = jint(q_hold, "epoch")
        rel_def = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_RELOAD, {})
        check(
            rel_def is not None and rel_def.get("ok") is True and rel_def.get("reloaded") is False and rel_def.get("deferred") is True,
            f"CONTROL_RELOAD while QUIESCED must defer: {rel_def}",
        )

        queued_res: list[TaskOutcome[SimpleOutDto]] = []
        queued_hot: list[TaskOutcome[OutlineOutDto]] = []
        t_hyb = threading.Thread(
            target=lambda: queued_res.append(
                rig_q.dispatcher.invoke_typed(
                    ECHO_TIER0_META, EchoInDto(tag="queued_hyb"), routing_policy=ClientRoutingPolicy.AUTO_SPAWN
                )
            )
        )
        t_strict = threading.Thread(
            target=lambda: queued_hot.append(
                rig_q.dispatcher.invoke_typed(
                    AST_OUTLINE_META, OutlineInDto(rel_file="sub_dir/sample.py"), routing_policy=ClientRoutingPolicy.STRICT_HOT
                )
            )
        )
        t_hyb.start()
        t_strict.start()
        time.sleep(0.15)
        check((not queued_res) and (not queued_hot), "HYBRID/STRICT_HOT requests executed while QUIESCED")

        wrong_res = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_RESUME, {"expected_epoch": ep_hold + 77})
        check(
            wrong_res is not None and wrong_res.get("state") == "quiesced",
            f"Wrong expected_epoch unlocked quiesce: {wrong_res}",
        )
        time.sleep(0.1)
        check((not queued_res) and (not queued_hot), "Queued calls ran after wrong expected_epoch resume")

        right_res = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_RESUME, {"expected_epoch": ep_hold})
        check(
            right_res is not None and right_res.get("ok") and right_res.get("state") == "ready",
            f"Matching expected_epoch resume failed: {right_res}",
        )
        t_hyb.join(timeout=6.0)
        t_strict.join(timeout=6.0)
        check(
            len(queued_res) == 1 and queued_res[0].ok and queued_res[0].executed_hot,
            f"Queued HYBRID call failed after resume: {queued_res}",
        )
        check(
            len(queued_hot) == 1 and queued_hot[0].ok and queued_hot[0].executed_hot,
            f"Queued STRICT_HOT call failed after resume: {queued_hot}",
        )
        rel_now = query_daemon_control(cdir_q, ws_q, FrameKind.CONTROL_RELOAD, {})
        check(
            rel_now is not None and rel_now.get("ok") and rel_now.get("reloaded") is True,
            f"Immediate CONTROL_RELOAD failed: {rel_now}",
        )
    finally:
        rig_q.dispatcher.shutdown(grace_ms=300)
        stop_daemon_cleanly(ws_q)


def _verify_core_diff_handoff_and_diagnostics(tmp_root: Path, venv_py: Path) -> None:
    expected_prop_fields = (
        "turn_id",
        "call_tree_id",
        "call_stack",
        "lineage",
        "is_internal_trigger",
        "is_nested_call",
        "in_event_chain",
        "from_hot_container",
        "hot_workspaces",
        "cold_shared_workspaces",
        "profile_mem",
    )
    actual_prop_fields = tuple(f.name for f in fields(CallPropagationContext))
    check(
        actual_prop_fields == expected_prop_fields and len(actual_prop_fields) == 11,
        f"CallPropagationContext 11-field contract mismatch: {actual_prop_fields}",
    )
    check(WORKSPACE_RELOADED_EVENT_ID == EventId("core.workspace_reloaded"), "Bad WORKSPACE_RELOADED_EVENT_ID")
    check(MODULE_INSTALLED_EVENT_ID == EventId("core.module_installed"), "Bad MODULE_INSTALLED_EVENT_ID")
    check(MODULE_REMOVING_EVENT_ID == EventId("core.module_removing"), "Bad MODULE_REMOVING_EVENT_ID")

    ws_inmem = HostPath(tmp_root / "ws_inmem_tox")
    ws_inmem.path.mkdir(parents=True, exist_ok=True)
    mem_log: list[str] = []
    mem_mod = _InMemProbeModule("inmem_tox", mem_log, toxic_close=True)
    disp_mem = RuntimeDispatcher(
        workspace_root=ws_inmem,
        cache_dir=ws_inmem.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(mem_mod,),
        ),
    )
    disp_mem.container_lifecycle.transition_boot_phase(ContainerState.READY)
    mem_res = disp_mem.invoke(
        InvokeRequest(
            task_id=TaskId("inmem_tox.ping"),
            raw_input={"key": "hi"},
            workspace_root=ws_inmem,
            caller_cwd=ws_inmem,
            routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
        )
    )
    check(mem_res.ok and mem_res.value == {"echo": "mem:hi"} and mem_log == ["hi"], f"In-memory task failed: {mem_res}")
    sd_diags = disp_mem.shutdown(grace_ms=200)
    check(
        any(d.code == ErrorCode.TEARDOWN_ERROR and "<unprintable exception>" in d.message for d in sd_diags),
        f"Toxic teardown closer not isolated in TEARDOWN_ERROR: {sd_diags}",
    )

    ws_deg = HostPath(tmp_root / "ws_mod_degraded")
    provision_live_workspace(ws_deg.path)
    bad_start_src = (
        "from dataclasses import dataclass\n"
        "from typing import Callable, Optional, Sequence\n"
        "from core.execution.runtime import BoundTask, Task, TaskContext, TaskMetadata, YscbModule\n"
        "from core.foundation import HostPath, ModuleId, TaskId\n\n"
        "class ToxicStartErr(RuntimeError):\n"
        "    def __str__(self) -> str:\n"
        "        raise RuntimeError('toxic str in start')\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class DegIn:\n"
        "    tag: str\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class DegOut:\n"
        "    ok: bool\n\n"
        "class DegTask(Task[DegIn, DegOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(TaskId('deg_mod.ping'), DegIn, DegOut)\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[DegIn, DegOut]:\n"
        "        return self._meta\n"
        "    def run(self, _req: DegIn, _ctx: TaskContext) -> DegOut:\n"
        "        return DegOut(ok=True)\n\n"
        "class DegMod(YscbModule):\n"
        "    @property\n"
        "    def module_id(self) -> ModuleId:\n"
        "        return ModuleId('deg_mod')\n"
        "    def on_init(self, _ws: HostPath) -> Optional[Callable[[], None]]:\n"
        "        raise ToxicStartErr('init boom')\n"
        "    def tasks(self) -> Sequence[BoundTask]:\n"
        "        return (DegTask(),)\n\n"
        "def create_module() -> YscbModule:\n"
        "    return DegMod()\n"
    )
    write_module(ws_deg.path, "deg_mod", {"tier1": False, "tasks": [{"task_id": "deg_mod.ping"}]}, bad_start_src)
    rig_deg = build_dispatcher_for_workspace(ws_deg, HostPath(venv_py), is_daemon_host=True, sandbox_restricted=True)
    try:
        rig_deg.dispatcher.container_lifecycle.transition_boot_phase(ContainerState.READY)
        deg_out = rig_deg.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("deg_mod.ping"),
                raw_input={"tag": "check"},
                workspace_root=ws_deg,
                caller_cwd=ws_deg,
                routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
            )
        )
        check(
            (not deg_out.ok) and deg_out.error is not None and deg_out.error.code == ErrorCode.MODULE_DEGRADED
            and "<unprintable exception>" in deg_out.error.message,
            f"Toxic on_start should isolate as MODULE_DEGRADED: {deg_out}",
        )
    finally:
        rig_deg.dispatcher.shutdown(grace_ms=200)

    ws_core = HostPath(tmp_root / "ws_core_handoff")
    provision_live_workspace(ws_core.path)
    core_extra = ws_core.path / ".modules" / "core" / "core_probe.py"
    core_extra.parent.mkdir(parents=True, exist_ok=True)
    core_extra.write_text("CORE_PROBE_VER = 1\n", encoding="utf-8")
    rig_c = build_dispatcher_for_workspace(ws_core, HostPath(venv_py), is_daemon_host=False, ttl_sec=10.0)
    cdir_c = ws_core.join(".cache")
    try:
        w_out = rig_c.dispatcher.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="boot_core"))
        check(w_out.ok, f"Core handoff test boot failed: {w_out}")
        ep_first = wait_for_daemon_online(ws_core, timeout_sec=10.0)
        first_boot_id = str(ep_first.get("boot_id", ""))
        first_pid = jint(ep_first, "pid", 0)
        check(bool(first_boot_id), f"Missing initial daemon boot_id: {ep_first}")

        time.sleep(0.03)
        core_extra.write_text("CORE_PROBE_VER = 200\n", encoding="utf-8")
        rep_restart = query_daemon_control(cdir_c, ws_core, FrameKind.CONTROL_RELOAD, {})
        check(rep_restart is not None and rep_restart.get("restart_required") is True, f"Core content change missed restart_required: {rep_restart}")
        wait_until(
            lambda: probe_daemon_endpoint(cdir_c, ws_core) is None and (first_pid <= 0 or not is_process_alive(first_pid)),
            timeout_sec=10.0,
        )
        w_after = rig_c.dispatcher.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="reboot_core"))
        check(w_after.ok, f"Post-restart auto_spawn call failed: {w_after}")
        ep_second = wait_for_daemon_online(ws_core, timeout_sec=10.0)
        check(str(ep_second.get("boot_id", "")) != first_boot_id, f"Auto-spawned daemon did not replace boot_id: {ep_second}")
    finally:
        rig_c.dispatcher.shutdown(grace_ms=300)
        stop_daemon_cleanly(ws_core)


def _verify_ttl_periodic_and_worker_pool_stop(tmp_root: Path, venv_py: Path) -> None:
    ttl_mon = IdleTtlMonitor(0.15)
    check(ttl_mon.ttl_sec == 0.15, f"Unexpected ttl_sec: {ttl_mon.ttl_sec}")
    rem_first = ttl_mon.remaining_sec()
    check(rem_first is not None and 0.0 < rem_first <= 0.15, f"Unexpected remaining_sec: {rem_first}")
    time.sleep(0.06)
    ttl_mon.record_external_activity()
    rem_reset = ttl_mon.remaining_sec()
    check(rem_reset is not None and rem_reset > 0.08, f"record_external_activity failed: {rem_reset}")
    time.sleep(0.18)
    check(ttl_mon.is_expired(), "IdleTtlMonitor failed to expire")

    ws_per = HostPath(tmp_root / "ws_periodic")
    ws_per.path.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ws_per.join("config", "per_mod.json"), {"enabled": False})
    per_state = {"ticks": 0, "in_flight": 0, "max_conc": 0, "fail_once": False}
    per_lock = threading.Lock()
    two_ticks = threading.Event()

    class _PerTask(Task[_InMemReqDto, _InMemRespDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("per_mod.tick"),
                input_type=_InMemReqDto,
                output_type=_InMemRespDto,
                dispatch_mode=DispatchMode.HYBRID,
                periodic=PeriodicScheduleSpec(0.04, enabled_config_key="enabled"),
            )

        @property
        def metadata(self) -> TaskMetadata[_InMemReqDto, _InMemRespDto]:
            return self._meta

        def run(self, _req: _InMemReqDto, _ctx: TaskContext) -> _InMemRespDto:
            with per_lock:
                per_state["in_flight"] += 1
                if per_state["in_flight"] > per_state["max_conc"]:
                    per_state["max_conc"] = per_state["in_flight"]
                should_fail = per_state["fail_once"]
                if should_fail:
                    per_state["fail_once"] = False
            try:
                time.sleep(0.03)
                if should_fail:
                    raise _ToxicStrRuntimeError("periodic boom")
                with per_lock:
                    per_state["ticks"] += 1
                    if per_state["ticks"] >= 2:
                        two_ticks.set()
            finally:
                with per_lock:
                    per_state["in_flight"] -= 1
            return _InMemRespDto(echo="tick")

    class _PerMod(YscbModule):
        def __init__(self) -> None:
            self._tasks = (_PerTask(),)

        @property
        def module_id(self) -> ModuleId:
            return ModuleId("per_mod")

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    cfg_view = FileConfigView(ws_per)
    disp_per = RuntimeDispatcher(
        workspace_root=ws_per,
        cache_dir=ws_per.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            config_view=cfg_view,
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_PerMod(),),
        ),
    )
    disp_per.container_lifecycle.transition_boot_phase(ContainerState.READY)
    per_errors: list[ErrorDetail] = []

    def _run_per_tick(tid: TaskId) -> None:
        out = disp_per.invoke(
            InvokeRequest(
                task_id=tid,
                raw_input={"key": "tick"},
                workspace_root=ws_per,
                caller_cwd=ws_per,
                routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                priority=ExecutionPriority.BACKGROUND,
            )
        )
        if not out.ok and out.error is not None:
            per_errors.append(out.error)

    loop = PeriodicTriggerLoop(
        dispatcher=disp_per,
        config_view=cfg_view,
        can_run_background=lambda: True,
        execute_periodic_task=_run_per_tick,
        on_error=per_errors.append,
    )
    try:
        loop.start()
        time.sleep(0.12)
        check(per_state["ticks"] == 0, f"Disabled periodic task ran unexpectedly: {per_state}")
        with per_lock:
            per_state["fail_once"] = True
        atomic_write_json(ws_per.join("config", "per_mod.json"), {"enabled": True})
        cfg_view.reload()
        loop.refresh_schedules()
        check(two_ticks.wait(timeout=3.0), f"PeriodicTriggerLoop failed to reach 2 ticks: {per_state}")
        check(per_state["max_conc"] == 1, f"Periodic ticks overlapped: {per_state}")
        check(any("<unprintable exception>" in e.message for e in per_errors), f"Toxic periodic error lost: {per_errors}")
    finally:
        loop.stop(drain_timeout_sec=2.0)
        disp_per.shutdown(grace_ms=200)

    ws_pool = HostPath(tmp_root / "ws_worker_pool_stop")
    provision_live_workspace(ws_pool.path)
    rig_pool = build_dispatcher_for_workspace(ws_pool, HostPath(venv_py), is_daemon_host=True, sandbox_restricted=True)
    try:
        rig_pool.dispatcher.container_lifecycle.transition_boot_phase(ContainerState.READY)
        pool_out = rig_pool.dispatcher.invoke_typed(KDB_SEARCH_META, SearchInDto(query="pool_check"))
        check(pool_out.ok and pool_out.value is not None and pool_out.value.worker_pid > 0, f"Tier1 invoke failed: {pool_out}")
        snaps = rig_pool.dispatcher.tier1_pool.active_worker_snapshots()
        check(
            any(s.group == "idx_group" and s.alive and s.pid > 0 for s in snaps),
            f"Expected live idx_group Tier1 worker snapshot: {snaps}",
        )
        stop_diags = rig_pool.dispatcher.tier1_pool.stop_groups_for_modules(
            frozenset({ModuleId("kdb")}),
            rig_pool.dispatcher.module_provider.list_modules(),
            grace_ms=1500,
        )
        check(stop_diags == (), f"Tier1WorkerPool stop returned diagnostics: {stop_diags}")
        wait_until(lambda: not rig_pool.dispatcher.tier1_pool.active_worker_snapshots(), timeout_sec=3.0)
    finally:
        rig_pool.dispatcher.shutdown(grace_ms=200)


def _verify_daemon_shell_and_controls(tmp_root: Path, venv_py: Path) -> None:
    check(DaemonRunState.QUIESCED == ContainerState.QUIESCED, "DaemonRunState must alias ContainerState")
    expect_yscb_code(
        lambda: DataclassCodec.decode_envelope(DaemonQuiesceControl, {"modules": ["ast"]}),
        ErrorCode.CODEC_VALIDATION_FAILED,
    )
    expect_yscb_code(
        lambda: DataclassCodec.decode_envelope(DaemonResumeControl, {"modules": ["ast"]}),
        ErrorCode.CODEC_VALIDATION_FAILED,
    )
    rel_ctrl = DataclassCodec.decode_envelope(DaemonReloadControl, {})
    stop_ctrl = DataclassCodec.decode_envelope(DaemonStopControl, {"force": True})
    check(rel_ctrl.modules == () and stop_ctrl.force, "Daemon control DTO decode failed")

    ws_sh = HostPath(tmp_root / "ws_daemon_shell")
    provision_live_workspace(ws_sh.path)
    rig_sh = build_dispatcher_for_workspace(ws_sh, HostPath(venv_py), is_daemon_host=True, sandbox_restricted=True)
    daemon = WorkspaceDaemon(
        workspace_root=ws_sh,
        cache_dir=ws_sh.join(".cache"),
        dispatcher=rig_sh.dispatcher,
        config_view=rig_sh.config_view,
        watch_config=DaemonWatcherConfig(
            echo_guard=rig_sh.echo_ledger,
            space_watch_roots=(ws_sh.join("spaces"),),
            config_watch_roots=(ws_sh.join("config"),),
            watcher_debounce_sec=0.05,
        ),
    )
    try:
        rig_sh.dispatcher.container_lifecycle.transition_boot_phase(ContainerState.READY)
        snap = daemon.snapshot_status()
        check(
            isinstance(snap, DaemonStatusSnapshot)
            and snap.state == DaemonRunState.READY
            and isinstance(snap.daemon_rss_mb, float)
            and snap.daemon_rss_mb >= 0.0
            and snap.total_in_flight_tasks == len(snap.in_flight_tasks)
            and snap.active_background_turns >= 0
            and snap.queued_background_events >= 0
            and isinstance(snap.periodic_schedules, tuple),
            f"Bad status snapshot: {snap}",
        )
        ctrl_st = daemon.on_control(FrameKind.CONTROL_STATUS, {})
        st_wire = ctrl_st.get("status") if isinstance(ctrl_st, dict) else None
        check(
            isinstance(ctrl_st, dict)
            and ctrl_st.get("ok") is True
            and isinstance(st_wire, dict)
            and {
                "daemon_rss_mb",
                "total_in_flight_tasks",
                "active_background_turns",
                "queued_background_events",
                "periodic_schedules",
            } <= set(st_wire.keys()),
            f"CONTROL_STATUS missing telemetry fields: {ctrl_st}",
        )
        bg_errs = daemon.drain_background_errors()
        check(isinstance(bg_errs, tuple) and all(isinstance(e, ErrorDetail) for e in bg_errs), "Bad background error tuple")
        ctrl_bad = daemon.on_control(FrameKind.CONTROL_REQUEST, {"action": "status"})
        check(ctrl_bad.get("error") == ErrorCode.CODEC_VALIDATION_FAILED.value, f"Expected codec reject: {ctrl_bad}")

        w_events: list[frozenset[HostPath]] = []
        watcher = PollingDirectoryWatcher((ws_sh.join("spaces"),), w_events.append, debounce_sec=0.04, poll_interval_sec=0.02)
        watcher.start()
        try:
            atomic_write_json(ws_sh.join("spaces", "source", "resync_probe.json"), {"v": 1})
            flushed = watcher.resync_paths((ws_sh.join("spaces"),))
            check(ws_sh.join("spaces", "source", "resync_probe.json") in flushed, f"Watcher resync missed change: {flushed}")
            time.sleep(0.1)
            check(not w_events, f"Resynced change fired duplicate callback: {w_events}")
        finally:
            watcher.stop()
    finally:
        daemon.request_shutdown(force=True)
        rig_sh.dispatcher.shutdown(grace_ms=200)

    # Verify CONTROL_RELOAD during pending config watcher debounce does not swallow on_config_changed_task
    ws_rel_cfg = HostPath(tmp_root / "ws_reload_preserves_cfg_notify")
    provision_live_workspace(ws_rel_cfg.path)
    cfg_seen: list[list[str]] = []
    cfg_ev_seen: list[list[str]] = []
    hold_cfg_gate = threading.Event()
    hold_cfg_gate.set()
    entered_cfg_gate = threading.Event()

    @dataclass(frozen=True, slots=True)
    class _CfgNotifyIn:
        changed_paths: list[str]

    class _CoreCfgNotifyTask(Task[_CfgNotifyIn, bool]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("core.on_cfg"),
                input_type=_CfgNotifyIn,
                output_type=bool,
            )

        @property
        def metadata(self) -> TaskMetadata[_CfgNotifyIn, bool]:
            return self._meta

        def run(self, req: _CfgNotifyIn, _ctx: TaskContext) -> bool:
            cfg_seen.append(list(req.changed_paths))
            if not hold_cfg_gate.is_set():
                entered_cfg_gate.set()
                hold_cfg_gate.wait(timeout=5.0)
            return True

    class _CoreCfgMod(YscbModule):
        def __init__(self) -> None:
            self._mid = ModuleId("core")
            self._tasks = (_CoreCfgNotifyTask(),)

        @property
        def module_id(self) -> ModuleId:
            return self._mid

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    class _CfgEventSubTask(Task[_CfgNotifyIn, bool]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("cfgprobe.on_cfg_ev"),
                input_type=_CfgNotifyIn,
                output_type=bool,
                subscriptions=(
                    EventSubscriptionSpec(
                        EventId("core.config_changed"),
                        lambda items: _CfgNotifyIn(changed_paths=[x for it in items for x in it.changed_paths]),
                        payload_type=_CfgNotifyIn,
                    ),
                ),
            )

        @property
        def metadata(self) -> TaskMetadata[_CfgNotifyIn, bool]:
            return self._meta

        def run(self, req: _CfgNotifyIn, _ctx: TaskContext) -> bool:
            cfg_ev_seen.append(list(req.changed_paths))
            return True

    class _CfgProbeMod(YscbModule):
        def __init__(self) -> None:
            self._mid = ModuleId("cfgprobe")
            self._tasks = (_CfgEventSubTask(),)

        @property
        def module_id(self) -> ModuleId:
            return self._mid

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    rig_rc = build_dispatcher_for_workspace(
        ws_rel_cfg,
        HostPath(venv_py),
        is_daemon_host=True,
        sandbox_restricted=True,
    )
    rig_rc.dispatcher.shutdown(grace_ms=100)
    disp_rc = RuntimeDispatcher(
        workspace_root=ws_rel_cfg,
        cache_dir=ws_rel_cfg.join(".cache"),
        module_provider=rig_rc.provider,
        options=DispatcherHostOptions(
            config_view=rig_rc.config_view,
            is_daemon_host=True,
            in_memory_modules=(_CoreCfgMod(), _CfgProbeMod()),
        ),
    )
    daemon_rc = WorkspaceDaemon(
        workspace_root=ws_rel_cfg,
        cache_dir=ws_rel_cfg.join(".cache"),
        dispatcher=disp_rc,
        config_view=rig_rc.config_view,
        watch_config=DaemonWatcherConfig(
            echo_guard=rig_rc.echo_ledger,
            config_watch_roots=(ws_rel_cfg.join("config"),),
            on_config_changed_task=TaskId("core.on_cfg"),
            watcher_debounce_sec=0.35,
        ),
    )
    ready_ev = threading.Event()
    th_rc = threading.Thread(
        target=lambda: daemon_rc.run_forever(ready_callback=ready_ev.set),
        name="test-daemon-reload-cfg",
        daemon=True,
    )
    th_rc.start()
    try:
        check(ready_ev.wait(timeout=5.0), "Embedded daemon failed to reach ready state")
        target_cfg = ws_rel_cfg.join("config", "gdrive.json")
        atomic_write_json(target_cfg, {"custom_flag": "debounced_reload_check"})
        rel_ack = query_daemon_control(
            ws_rel_cfg.join(".cache"),
            ws_rel_cfg,
            FrameKind.CONTROL_RELOAD,
            {"modules": ["ast"]},
        )
        check(rel_ack is not None and rel_ack.get("reloaded") is True, f"Expected module reload ack: {rel_ack}")
        wait_until(lambda: len(cfg_seen) >= 1, timeout_sec=3.0)
        check(
            any(str(target_cfg) in batch for batch in cfg_seen),
            f"Expected on_config_changed_task to receive debounced config path despite concurrent CONTROL_RELOAD: {cfg_seen}",
        )
        # Verify async config notification interrupted by QUIESCED requeues cleanly and delivers core.config_changed after CONTROL_RESUME
        wait_until(lambda: len(cfg_ev_seen) >= 1, timeout_sec=3.0)
        cfg_ev_seen.clear()
        entered_cfg_gate.clear()
        hold_cfg_gate.clear()
        atomic_write_json(target_cfg, {"custom_flag": "quiesce_interrupted_notify"})
        check(entered_cfg_gate.wait(timeout=4.0), "Expected core.on_cfg to enter before QUIESCED")
        q_ack = query_daemon_control(
            ws_rel_cfg.join(".cache"),
            ws_rel_cfg,
            FrameKind.CONTROL_QUIESCE,
            {"lease_sec": 15.0, "drain_timeout_sec": 3.0},
        )
        check(q_ack is not None and q_ack.get("ok") is True, f"Expected CONTROL_QUIESCE ack: {q_ack}")
        q_epoch = q_ack["epoch"]
        hold_cfg_gate.set()
        time.sleep(0.05)
        check(len(cfg_ev_seen) == 0, f"Subscriber must not fire while globally QUIESCED: {cfg_ev_seen}")
        r_ack = query_daemon_control(
            ws_rel_cfg.join(".cache"),
            ws_rel_cfg,
            FrameKind.CONTROL_RESUME,
            {"expected_epoch": q_epoch},
        )
        check(r_ack is not None and r_ack.get("ok") is True, f"Expected CONTROL_RESUME ack: {r_ack}")
        wait_until(lambda: len(cfg_ev_seen) >= 1, timeout_sec=3.0)
        check(
            any(str(target_cfg) in batch for batch in cfg_ev_seen),
            f"Deferred core.config_changed event must deliver after CONTROL_RESUME without loss: {cfg_ev_seen}",
        )
        daemon_rc.request_shutdown(force=False)
        th_rc.join(timeout=5.0)
        check(not th_rc.is_alive(), "Embedded daemon thread did not exit cleanly")
    finally:
        daemon_rc.request_shutdown(force=True)
        th_rc.join(timeout=2.0)
        disp_rc.shutdown(grace_ms=200)


@dataclass(frozen=True, slots=True)
class _Step5DrainEvDto:
    stage: str


@dataclass(frozen=True, slots=True)
class _Step5DrainOutDto:
    stage: str


def _verify_step5_quiesce_draining_no_deadlock(tmp_root: Path) -> None:
    ws_s5 = HostPath(tmp_root / "ws_step5_quiesce")
    ws_s5.path.mkdir(parents=True, exist_ok=True)
    ev_step5_first = EventMetadata(EventId("qstep5.ev_first"), _Step5DrainEvDto)
    ev_step5_second = EventMetadata(EventId("qstep5.ev_second"), _Step5DrainEvDto)
    sub_a_entered = threading.Event()
    sub_a_release = threading.Event()
    sub_b_ran = threading.Event()

    class _CoalStep5Task(Task[_CoordReqDto, _Step5DrainOutDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("qstep5.primary"),
                input_type=_CoordReqDto,
                output_type=_Step5DrainOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                resource_key="qstep5.slot",
                concurrency_mode=ConcurrencyMode.SERIALIZE,
            )

        @property
        def metadata(self) -> TaskMetadata[_CoordReqDto, _Step5DrainOutDto]:
            return self._meta

        def run(self, _req: _CoordReqDto, ctx: TaskContext) -> _Step5DrainOutDto:
            ctx.emit(ev_step5_first, _Step5DrainEvDto(stage="wave_first"))
            return _Step5DrainOutDto(stage="primary_done")

    class _Step5SubATask(Task[_Step5DrainEvDto, _Step5DrainOutDto]):
        def __init__(self) -> None:
            sub = EventSubscriptionSpec(ev_step5_first, lambda items: items[0] if items else None)
            self._meta = TaskMetadata(
                task_id=TaskId("qstep5.sub_a"),
                input_type=_Step5DrainEvDto,
                output_type=_Step5DrainOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                subscriptions=(sub,),
            )

        @property
        def metadata(self) -> TaskMetadata[_Step5DrainEvDto, _Step5DrainOutDto]:
            return self._meta

        def run(self, _req: _Step5DrainEvDto, ctx: TaskContext) -> _Step5DrainOutDto:
            sub_a_entered.set()
            sub_a_release.wait(timeout=3.0)
            ctx.emit(ev_step5_second, _Step5DrainEvDto(stage="wave_second"))
            return _Step5DrainOutDto(stage="sub_a_done")

    class _Step5SubBTask(Task[_Step5DrainEvDto, _Step5DrainOutDto]):
        def __init__(self) -> None:
            sub = EventSubscriptionSpec(ev_step5_second, lambda items: items[0] if items else None)
            self._meta = TaskMetadata(
                task_id=TaskId("qstep5.sub_b"),
                input_type=_Step5DrainEvDto,
                output_type=_Step5DrainOutDto,
                dispatch_mode=DispatchMode.HYBRID,
                subscriptions=(sub,),
            )

        @property
        def metadata(self) -> TaskMetadata[_Step5DrainEvDto, _Step5DrainOutDto]:
            return self._meta

        def run(self, _req: _Step5DrainEvDto, _ctx: TaskContext) -> _Step5DrainOutDto:
            sub_b_ran.set()
            return _Step5DrainOutDto(stage="sub_b_done")

    class _Step5Mod(YscbModule):
        def __init__(self) -> None:
            self._tasks = (_CoalStep5Task(), _Step5SubATask(), _Step5SubBTask())

        @property
        def module_id(self) -> ModuleId:
            return ModuleId("qstep5")

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    disp = RuntimeDispatcher(
        workspace_root=ws_s5,
        cache_dir=ws_s5.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_Step5Mod(),),
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        coal_out: list[TaskOutcome[object]] = []
        quiesce_ok: list[bool] = []
        t_coal = threading.Thread(
            target=lambda: coal_out.append(
                disp.invoke(InvokeRequest(TaskId("qstep5.primary"), {"eq_key": "k_q"}, ws_s5, ws_s5))
            )
        )
        t_coal.start()
        check(sub_a_entered.wait(timeout=2.0), "Step 5 wave_first subscriber did not enter")
        t_quiesce = threading.Thread(
            target=lambda: quiesce_ok.append(
                disp.try_quiesce_global(drain_deadline=time.monotonic() + 3.0, leased=True)
            )
        )
        t_quiesce.start()
        wait_until(disp.reload_gate.is_globally_quiesced, timeout_sec=2.0)
        sub_a_release.set()
        t_coal.join(timeout=3.0)
        t_quiesce.join(timeout=3.0)
        check(len(coal_out) == 1 and coal_out[0].ok, f"SERIALIZE Step 5 failed during QUIESCE drain: {coal_out}")
        check(sub_b_ran.is_set(), "Step 5 second-wave subscriber blocked by QUIESCE draining")
        check(quiesce_ok == [True], f"Global QUIESCE failed to drain cleanly across Step 5: {quiesce_ok}")
    finally:
        disp.shutdown(grace_ms=200)


def _verify_watcher_poll_interval_and_env_lease_di(tmp_root: Path, venv_py: Path) -> None:
    default_cfg = DaemonWatcherConfig()
    check(
        default_cfg.poll_interval_sec is None and abs(default_cfg.effective_poll_interval_sec() - 1.0) < 1e-6,
        f"Default DaemonWatcherConfig poll interval must be 1.0s: {default_cfg.effective_poll_interval_sec()}",
    )
    mid_cfg = DaemonWatcherConfig(watcher_debounce_sec=1.5)
    check(
        abs(mid_cfg.effective_poll_interval_sec() - 1.5) < 1e-6,
        f"Expected 1.5s poll interval for 1.5s debounce, got {mid_cfg.effective_poll_interval_sec()}",
    )
    cap_cfg = DaemonWatcherConfig(watcher_debounce_sec=5.0)
    check(
        abs(cap_cfg.effective_poll_interval_sec() - 2.0) < 1e-6,
        f"Expected 2.0s capped poll interval for 5.0s debounce, got {cap_cfg.effective_poll_interval_sec()}",
    )
    explicit_cfg = DaemonWatcherConfig(watcher_debounce_sec=0.5, poll_interval_sec=0.75)
    check(
        abs(explicit_cfg.effective_poll_interval_sec() - 0.75) < 1e-6,
        f"Explicit poll_interval_sec not honored: {explicit_cfg.effective_poll_interval_sec()}",
    )
    fast_explicit_cfg = DaemonWatcherConfig(watcher_debounce_sec=0.05, poll_interval_sec=0.04)
    check(
        abs(fast_explicit_cfg.effective_poll_interval_sec() - 0.04) < 1e-6,
        f"Fast explicit poll_interval_sec not preserved: {fast_explicit_cfg.effective_poll_interval_sec()}",
    )
    for bad_poll in (0.0, -0.5, float("nan"), float("inf")):
        assert_raises_val_error(lambda bp=bad_poll: DaemonWatcherConfig(poll_interval_sec=bp))

    ws_lease = HostPath(tmp_root / "ws_env_lease_di")
    provision_live_workspace(ws_lease.path)
    venv_hp = HostPath(venv_py)
    provider = ManifestModuleProvider(ws_lease, venv_hp, dedicated_venv_python=resolve_dedicated_venv_py(venv_hp))

    lease_lock = threading.Lock()
    acquired: list[HostPath] = []
    released: list[HostPath] = []
    touched: list[HostPath] = []
    active_leases = [0]

    def _acquire_spy(vp: HostPath) -> Optional[Callable[[], None]]:
        with lease_lock:
            acquired.append(vp)
            active_leases[0] += 1

        def _release() -> None:
            with lease_lock:
                active_leases[0] -= 1
                released.append(vp)

        return _release

    def _touch_spy(vp: HostPath) -> None:
        with lease_lock:
            touched.append(vp)

    acquire_cb: EnvLeaseAcquireFn = _acquire_spy
    touch_cb: EnvTouchUsedFn = _touch_spy

    disp_hot = RuntimeDispatcher(
        workspace_root=ws_lease,
        cache_dir=ws_lease.join(".cache"),
        module_provider=provider,
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            env_lease_acquire=acquire_cb,
            env_touch_used=touch_cb,
        ),
    )
    try:
        disp_hot.container_lifecycle.transition_boot_phase(ContainerState.READY)
        out_hot_first = disp_hot.invoke_typed(KDB_SEARCH_META, SearchInDto(query="lease_hot_first"))
        out_hot_second = disp_hot.invoke_typed(KDB_SEARCH_META, SearchInDto(query="lease_hot_second"))
        check(
            out_hot_first.ok and out_hot_second.ok and out_hot_first.value is not None and out_hot_second.value is not None,
            f"Hot Tier 1 lease calls failed: {(out_hot_first, out_hot_second)}",
        )
        check(
            out_hot_first.value.worker_pid == out_hot_second.value.worker_pid,
            f"Expected warm worker reuse: {(out_hot_first.value, out_hot_second.value)}",
        )
        with lease_lock:
            check(
                len(acquired) == 1 and active_leases[0] == 1 and len(released) == 0 and len(touched) >= 2,
                f"HotWorkerPool lease/touch mismatch while alive: acq={len(acquired)} active={active_leases[0]} rel={len(released)} touch={len(touched)}",
            )
    finally:
        disp_hot.shutdown(grace_ms=500)
    with lease_lock:
        check(
            len(released) == 1 and active_leases[0] == 0 and released == acquired,
            f"HotWorkerPool failed to release env lease on shutdown: acq={acquired} rel={released} active={active_leases[0]}",
        )
        acquired.clear()
        released.clear()
        touched.clear()

    disp_cold = RuntimeDispatcher(
        workspace_root=ws_lease,
        cache_dir=ws_lease.join(".cache"),
        module_provider=provider,
        options=DispatcherHostOptions(
            is_daemon_host=False,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            env_lease_acquire=acquire_cb,
            env_touch_used=touch_cb,
        ),
    )
    try:
        out_cold = disp_cold.invoke_typed(
            KDB_SEARCH_META,
            SearchInDto(query="lease_cold"),
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
        )
        check(out_cold.ok and not out_cold.executed_hot, f"Cold Tier 1 lease call failed: {out_cold}")
        with lease_lock:
            check(
                len(acquired) == 1 and len(released) == 1 and active_leases[0] == 0
                and released == acquired and len(touched) >= 1,
                f"OneShotVenvHost lease/touch mismatch: acq={len(acquired)} rel={len(released)} active={active_leases[0]} touch={len(touched)}",
            )
    finally:
        disp_cold.shutdown(grace_ms=300)


def _read_jsonl_records(path: Path) -> list[JsonObject]:
    if not path.is_file():
        return []
    out: list[JsonObject] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        text = raw_line.strip()
        if text:
            out.append(strict_parse_json_object(text))
    return out


def _collect_prof_names(node: ProfilerNodeSnapshot) -> set[str]:
    names = {node.name}
    for child in node.children:
        names.update(_collect_prof_names(child))
    return names


def _verify_observability_logs_and_single_owner(tmp_root: Path) -> None:
    ws_obs = HostPath(tmp_root / "ws_obs_logs")
    ws_obs.path.mkdir(parents=True, exist_ok=True)
    caller_fields_info: dict[str, object] = {"token": "tok_raw_secret_val", "ok": True}
    caller_fields_warn: dict[str, object] = {"api_key": "ak_raw_secret_val"}

    class _ObsWorkTask(Task[_InMemReqDto, _InMemRespDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("obsmod.work"),
                input_type=_InMemReqDto,
                output_type=_InMemRespDto,
                dispatch_mode=DispatchMode.HYBRID,
            )

        @property
        def metadata(self) -> TaskMetadata[_InMemReqDto, _InMemRespDto]:
            return self._meta

        def run(self, req: _InMemReqDto, ctx: TaskContext) -> _InMemRespDto:
            ctx.logger.log(LogLevel.INFO, "obs_info_msg", fields=caller_fields_info)
            ctx.logger.log(LogLevel.WARNING, "obs_warn_msg", fields=caller_fields_warn)
            with ctx.profiler.scope("obs_sub_scope"):
                time.sleep(0.004)
            if req.key == "fail":
                raise RuntimeError("boom Bearer super_secret_token_999")
            return _InMemRespDto(echo=f"obs:{req.key}")

    class _ObsMod(YscbModule):
        def __init__(self) -> None:
            self._tasks = (_ObsWorkTask(),)

        @property
        def module_id(self) -> ModuleId:
            return ModuleId("obsmod")

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    cfg_view = FileConfigView(ws_obs)
    logs_dir = ws_obs.join(".cache", "logs")
    router = FlightLogRouter(
        logs_dir,
        config=FlightLogConfig(respect_sandbox=False, slow_threshold_ms=5000.0),
        daemon_boot_id="boot_obs_01",
    )
    ring = ProfilerRingBuffer(maxlen=32)
    disp = RuntimeDispatcher(
        workspace_root=ws_obs,
        cache_dir=ws_obs.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            config_view=cfg_view,
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_ObsMod(),),
            module_services_factory=build_workspace_module_services_factory(ws_obs, ws_obs),
            flight_log_router=router,
            daemon_boot_id="boot_obs_01",
            profiler_ring_buffer=ring,
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        ok_out = disp.invoke(InvokeRequest(TaskId("obsmod.work"), {"key": "fast"}, ws_obs, ws_obs))
        check(ok_out.ok and ok_out.value == {"echo": "obs:fast"}, f"Obs direct task failed: {ok_out}")
        check(caller_fields_info["token"] == "tok_raw_secret_val", "Logger mutated caller info dict")
        check(caller_fields_warn["api_key"] == "ak_raw_secret_val", "Logger mutated caller warn dict")

        mod_log = logs_dir.path / "modules" / "obsmod.jsonl"
        check(mod_log.is_file(), f"Missing module log at {mod_log}")
        mod_raw = mod_log.read_text(encoding="utf-8")
        check("tok_raw_secret_val" not in mod_raw and "ak_raw_secret_val" not in mod_raw, "Raw secret leaked to module log")
        mod_recs = _read_jsonl_records(mod_log)
        check(len(mod_recs) == 2, f"Expected 2 module log lines, got {len(mod_recs)}")
        first_tid = str(mod_recs[0].get("trace_id", ""))
        check(
            bool(first_tid)
            and str(mod_recs[0].get("task_id")) == "obsmod.work"
            and str(mod_recs[0].get("exec_mode")) == "hot"
            and str(mod_recs[0].get("daemon_boot_id")) == "boot_obs_01"
            and mod_recs[0].get("pid") == os.getpid()
            and "Task/obsmod.work" in str(mod_recs[0].get("span_id", "")),
            f"Module log correlation mismatch: {mod_recs[0]}",
        )

        daily_files = sorted((logs_dir.path / "daily").glob("*.jsonl"))
        perf_files = sorted((logs_dir.path / "perf").glob("*.jsonl"))
        check(len(daily_files) == 1 and len(perf_files) == 1, f"Missing daily/perf files: {(daily_files, perf_files)}")
        daily_recs = _read_jsonl_records(daily_files[0])
        perf_recs = _read_jsonl_records(perf_files[0])
        check(
            [str(r.get("kind")) for r in daily_recs] == ["IN", "ALERT", "OUT"]
            and all(str(r.get("trace_id")) == first_tid for r in daily_recs),
            f"Expected IN/ALERT/OUT with correlated trace_id, got {daily_recs}",
        )
        check(
            len(perf_recs) == 1 and perf_recs[0].get("ok") is True
            and perf_recs[0].get("error_detail") is None and perf_recs[0].get("runtime_snapshot") is None,
            f"Fast perf trace unexpected diagnostics: {perf_recs}",
        )

        ext_prof = ProfilerSession(root_name="cli_owner")
        ext_out = disp.invoke(
            InvokeRequest(
                TaskId("obsmod.work"), {"key": "ext"}, ws_obs, ws_obs,
                external_flight_owner=True, active_profiler=ext_prof,
            )
        )
        check(ext_out.ok, f"External owner invoke failed: {ext_out}")
        daily_after_ext = _read_jsonl_records(daily_files[0])
        perf_after_ext = _read_jsonl_records(perf_files[0])
        check(
            sum(1 for r in daily_after_ext if r.get("kind") in ("IN", "OUT")) == 2 and len(perf_after_ext) == 1,
            f"external_flight_owner=True wrote duplicate daily/perf records: {(daily_after_ext, perf_after_ext)}",
        )
        ext_names = _collect_prof_names(ext_prof.snapshot())
        check("obs_sub_scope" in ext_names and "obsmod.work" in ext_names, f"External profiler missed scopes: {ext_names}")

        fail_out = disp.invoke(InvokeRequest(TaskId("obsmod.work"), {"key": "fail"}, ws_obs, ws_obs))
        check(not fail_out.ok, f"Expected failure outcome: {fail_out}")
        perf_after_fail = _read_jsonl_records(perf_files[0])
        fail_rec = perf_after_fail[-1]
        check(
            fail_rec.get("ok") is False and isinstance(fail_rec.get("error_detail"), dict)
            and isinstance(fail_rec.get("runtime_snapshot"), dict)
            and "super_secret_token_999" not in str(fail_rec.get("error_detail")),
            f"Failure perf trace missing redacted diagnostics: {fail_rec}",
        )

        atomic_write_json(ws_obs.join("config", "core.json"), {"observability": {"slow_threshold_ms": 0.0}})
        cfg_view.reload()
        slow_out = disp.invoke(InvokeRequest(TaskId("obsmod.work"), {"key": "slow"}, ws_obs, ws_obs))
        check(slow_out.ok, f"Slow threshold invoke failed: {slow_out}")
        slow_rec = _read_jsonl_records(perf_files[0])[-1]
        check(
            slow_rec.get("ok") is True and isinstance(slow_rec.get("runtime_snapshot"), dict),
            f"Slow trace missing runtime_snapshot: {slow_rec}",
        )
    finally:
        disp.shutdown(grace_ms=200)
        router.close()


def _verify_tier1_profiler_merge_mem_and_fail_open(tmp_root: Path, venv_py: Path) -> None:
    deep_tree: dict[str, object] = {
        "name": "leaf", "self_ms": 0.1, "total_ms": 0.1, "calls": 1, "alloc_kb": 0.0, "callers": [], "children": [],
    }
    for depth_idx in range(45):
        deep_tree = {
            "name": f"lv_{depth_idx}", "self_ms": 0.0, "total_ms": 0.1,
            "calls": 1, "alloc_kb": 0.0, "callers": [], "children": [deep_tree],
        }
    for bad_tree in ({"bad": 123}, "not_a_dict", deep_tree):
        ws_rep = WorkerStepReply(ok=True, raw_output={"ok": True}, profiler_tree=bad_tree)
        rpc_rep = DaemonRpcInvokeReply(ok=True, raw_value={"ok": True}, profiler_tree=bad_tree)
        check(ws_rep.profiler_tree is None, f"Malformed WorkerStepReply.profiler_tree not sanitized: {ws_rep}")
        check(rpc_rep.profiler_tree is None, f"Malformed DaemonRpcInvokeReply.profiler_tree not sanitized: {rpc_rep}")

    ws_t1 = HostPath(tmp_root / "ws_t1_prof")
    provision_live_workspace(ws_t1.path)
    t1_code = (
        "from dataclasses import dataclass\n"
        "import os\n"
        "import time\n"
        "from typing import Sequence\n"
        "from core.execution.runtime import BoundTask, Task, TaskContext, TaskMetadata, YscbModule\n"
        "from core.foundation import LogLevel, ModuleId, TaskId\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ProfIn:\n"
        "    tag: str\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ProfOut:\n"
        "    worker_pid: int\n"
        "    span_path: str\n"
        "    buf_len: int\n\n"
        "class ProfComputeTask(Task[ProfIn, ProfOut]):\n"
        "    def __init__(self) -> None:\n"
        "        self._meta = TaskMetadata(TaskId('prof_t1.compute'), ProfIn, ProfOut)\n"
        "    @property\n"
        "    def metadata(self) -> TaskMetadata[ProfIn, ProfOut]:\n"
        "        return self._meta\n"
        "    def run(self, _req: ProfIn, ctx: TaskContext) -> ProfOut:\n"
        "        ctx.logger.log(LogLevel.WARNING, 'worker_prof_warn', fields={'secret': 'worker_secret_val'})\n"
        "        with ctx.profiler.scope('t1_inner_work'):\n"
        "            buf = [bytes(64) for _ in range(128)]\n"
        "            time.sleep(0.005)\n"
        "            span_now = ctx.profiler.current_span_path()\n"
        "        return ProfOut(worker_pid=os.getpid(), span_path=span_now, buf_len=len(buf))\n\n"
        "class ProfT1Mod(YscbModule):\n"
        "    def __init__(self) -> None:\n"
        "        self._tasks = (ProfComputeTask(),)\n"
        "    @property\n"
        "    def module_id(self) -> ModuleId:\n"
        "        return ModuleId('prof_t1')\n"
        "    def tasks(self) -> Sequence[BoundTask]:\n"
        "        return self._tasks\n\n"
        "def create_module() -> YscbModule:\n"
        "    return ProfT1Mod()\n"
    )
    write_module(
        ws_t1.path,
        "prof_t1",
        {"tier1": True, "venv_group": "prof_grp", "tasks": [{"task_id": "prof_t1.compute"}]},
        t1_code,
    )
    venv_hp = HostPath(venv_py)
    provider = ManifestModuleProvider(ws_t1, venv_hp, dedicated_venv_python=resolve_dedicated_venv_py(venv_hp))
    logs_dir = ws_t1.join(".cache", "logs")
    router = FlightLogRouter(logs_dir, config=FlightLogConfig(respect_sandbox=False), daemon_boot_id="boot_t1_01")
    ring = ProfilerRingBuffer(maxlen=16)
    disp = RuntimeDispatcher(
        workspace_root=ws_t1,
        cache_dir=ws_t1.join(".cache"),
        module_provider=provider,
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            worker_host_dir=ws_t1,
            flight_log_router=router,
            daemon_boot_id="boot_t1_01",
            profiler_ring_buffer=ring,
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        prof_root = ProfilerSession(root_name="root_t1", track_memory=True)
        out = disp.invoke(
            InvokeRequest(
                TaskId("prof_t1.compute"), {"tag": "mem"}, ws_t1, ws_t1,
                profile_mem=True, active_profiler=prof_root,
            )
        )
        check(
            out.ok and isinstance(out.value, dict) and jint(out.value, "worker_pid") != os.getpid(),
            f"Tier 1 profiler task failed: {out}",
        )
        check("t1_inner_work" in str(out.value.get("span_path", "")), f"Worker span path missing scope: {out.value}")
        check(not tracemalloc.is_tracing(), "MemoryTrackingGuard leaked tracemalloc active state")
        names = _collect_prof_names(prof_root.snapshot())
        check(
            {"WorkerSpawn", "WorkerStep", "Worker/prof_t1.compute", "LoadModule", "Task", "t1_inner_work"}.issubset(names),
            f"Merged Tier 1 profiler tree missing expected scopes: {sorted(names)}",
        )
        perf_files = sorted((logs_dir.path / "perf").glob("*.jsonl"))
        check(len(perf_files) == 1, f"Missing Tier 1 perf log: {perf_files}")
        perf_recs = _read_jsonl_records(perf_files[0])
        check(len(perf_recs) == 1 and perf_recs[0].get("mem_tracked") is True, f"Expected mem_tracked=True: {perf_recs}")
        mod_log = logs_dir.path / "modules" / "prof_t1.jsonl"
        check(mod_log.is_file(), f"Missing Tier 1 worker module log: {mod_log}")
        check("worker_secret_val" not in mod_log.read_text(encoding="utf-8"), "Worker secret leaked to module log")
        w_recs = _read_jsonl_records(mod_log)
        check(
            len(w_recs) >= 1 and w_recs[0].get("exec_mode") == "worker" and w_recs[0].get("daemon_boot_id") == "boot_t1_01",
            f"Worker module log correlation mismatch: {w_recs}",
        )
        daily_files = sorted((logs_dir.path / "daily").glob("*.jsonl"))
        daily_recs = _read_jsonl_records(daily_files[0]) if daily_files else []
        check(any(r.get("kind") == "ALERT" and r.get("exec_mode") == "worker" for r in daily_recs), f"Worker ALERT missing: {daily_recs}")
    finally:
        disp.shutdown(grace_ms=400)
        router.close()


def _verify_daemon_flight_logs_ring_summary_and_core_sig_cache(tmp_root: Path, venv_py: Path) -> None:
    ws_df = HostPath(tmp_root / "ws_daemon_flight")
    provision_live_workspace(ws_df.path)
    sig_probe = ws_df.path / ".modules" / "core" / "sig_probe.py"
    sig_probe.parent.mkdir(parents=True, exist_ok=True)
    sig_probe.write_text("SIG_VER = 1\n", encoding="utf-8")
    settled_ns = time.time_ns() - 5_000_000_000
    os.utime(sig_probe, ns=(settled_ns, settled_ns))

    venv_hp = HostPath(venv_py)
    provider = ManifestModuleProvider(ws_df, venv_hp, dedicated_venv_python=resolve_dedicated_venv_py(venv_hp))
    cfg_view = FileConfigView(ws_df)
    logs_dir = ws_df.join(".cache", "logs")
    router = FlightLogRouter(logs_dir, config=FlightLogConfig(respect_sandbox=False), daemon_boot_id="boot_df_01")
    disp_host = RuntimeDispatcher(
        workspace_root=ws_df,
        cache_dir=ws_df.join(".cache"),
        module_provider=provider,
        options=DispatcherHostOptions(config_view=cfg_view, is_daemon_host=True),
    )
    daemon = WorkspaceDaemon(
        workspace_root=ws_df,
        cache_dir=ws_df.join(".cache"),
        dispatcher=disp_host,
        config_view=cfg_view,
        flight_log_router=router,
        daemon_boot_id="boot_df_01",
    )
    disp_cli = RuntimeDispatcher(
        workspace_root=ws_df,
        cache_dir=ws_df.join(".cache"),
        module_provider=provider,
        options=DispatcherHostOptions(
            config_view=cfg_view,
            is_daemon_host=False,
            connection_config=DaemonConnectionConfig(enabled=True, auto_spawn=False),
        ),
    )
    ready_ev = threading.Event()
    th_df = threading.Thread(target=lambda: daemon.run_forever(ready_callback=ready_ev.set), daemon=True)
    th_df.start()
    try:
        check(ready_ev.wait(timeout=6.0), "Flight-log WorkspaceDaemon failed to reach READY")

        cli_prof = ProfilerSession(root_name="cli_rpc_root")
        cli_out = disp_cli.invoke(
            InvokeRequest(
                task_id=TaskId("space.echo_tier0"),
                raw_input={"tag": "cli_rpc"},
                workspace_root=ws_df,
                caller_cwd=ws_df,
                caller_surface=CallerSurface.CLI,
                routing_policy=ClientRoutingPolicy.STRICT_HOT,
                external_flight_owner=True,
                active_profiler=cli_prof,
            )
        )
        check(cli_out.ok and cli_out.executed_hot, f"CLI RPC invoke failed: {cli_out}")
        cli_names = _collect_prof_names(cli_prof.snapshot())
        check("RpcCall" in cli_names and "space.echo_tier0" in cli_names, f"RPC profiler subtree not merged: {cli_names}")

        st_ack = query_daemon_control(ws_df.join(".cache"), ws_df, FrameKind.CONTROL_STATUS)
        check(st_ack is not None and isinstance(st_ack.get("status"), dict), f"Missing CONTROL_STATUS: {st_ack}")
        st_obj = st_ack["status"]
        prof_sum = st_obj.get("profiler_summary")
        check(
            st_obj.get("boot_id") == "boot_df_01"
            and isinstance(prof_sum, dict)
            and jint(prof_sum, "total_traces") >= 2
            and isinstance(prof_sum.get("by_task"), dict)
            and "daemon.boot" in prof_sum["by_task"]
            and "space.echo_tier0" in prof_sum["by_task"],
            f"DaemonStatusSnapshot missing boot_id or profiler_summary: {st_obj}",
        )
        q_ack = query_daemon_control(ws_df.join(".cache"), ws_df, FrameKind.CONTROL_QUIESCE, {"lease_sec": 5.0})
        check(q_ack is not None and q_ack.get("ok") is True, f"Quiesce ack failed: {q_ack}")
        r_ack = query_daemon_control(ws_df.join(".cache"), ws_df, FrameKind.CONTROL_RESUME, {})
        check(r_ack is not None and r_ack.get("ok") is True, f"Resume ack failed: {r_ack}")
        rel_ack = query_daemon_control(ws_df.join(".cache"), ws_df, FrameKind.CONTROL_RELOAD, {})
        check(rel_ack is not None and rel_ack.get("reloaded") is True, f"Reload ack failed: {rel_ack}")
        daemon.request_shutdown(force=False)
        th_df.join(timeout=6.0)
        check(not th_df.is_alive(), "Flight-log WorkspaceDaemon did not stop cleanly")
    finally:
        daemon.request_shutdown(force=True)
        th_df.join(timeout=2.0)
        disp_cli.shutdown(grace_ms=200)
        disp_host.shutdown(grace_ms=200)
        router.close()

    daemon_files = sorted((logs_dir.path / "daemon").glob("daemon_*.jsonl"))
    check(len(daemon_files) == 1, f"Expected 1 daemon stream file, got {daemon_files}")
    d_recs = _read_jsonl_records(daemon_files[0])
    d_events = {str(r.get("event")) for r in d_recs}
    check(
        {"boot_start", "ready", "rpc_done", "quiesce", "reload_start", "reload_done", "shutdown"}.issubset(d_events),
        f"Daemon stream missing lifecycle events: {sorted(d_events)}",
    )
    perf_files = sorted((logs_dir.path / "perf").glob("*.jsonl"))
    perf_recs = _read_jsonl_records(perf_files[0]) if perf_files else []
    perf_tids = [str(r.get("task_id")) for r in perf_recs]
    check("daemon.boot" in perf_tids and "daemon.reload" in perf_tids, f"Missing daemon boot/reload perf traces: {perf_tids}")
    check("space.echo_tier0" not in perf_tids, f"Daemon duplicated CLI-owned task perf record: {perf_tids}")


def _verify_loader_autodiscovery(suite_root: Path) -> None:
    ws_ld = HostPath(suite_root / "loader_autodiscovery_ws")
    ws_ld.path.mkdir(parents=True, exist_ok=True)
    loader = ProtectedModuleLoader(ws_ld)

    def _mk_mod(mod_id: str, entry_src: str, extra_files: Optional[dict[str, str]] = None) -> ModuleDescriptor:
        mdir = ws_ld.path / ".modules" / mod_id
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / "module_entry.py").write_text(entry_src, encoding="utf-8")
        if extra_files:
            for rel_f, content in extra_files.items():
                (mdir / rel_f).write_text(content, encoding="utf-8")
        return ModuleDescriptor(module_id=ModuleId(mod_id), module_dir=HostPath(mdir))

    d_single = _mk_mod(
        "auto_one",
        "from core.surface.sdk import Module, TaskContext, task\n"
        "class AutoOne(Module):\n"
        "    id = 'auto_one'\n"
        "    @task\n"
        "    def hi(self, ctx: TaskContext) -> str:\n"
        "        return ctx.module_id.value\n",
    )
    art_one = loader.load_module_artifact(d_single)
    try:
        check(art_one.instance.module_id == ModuleId("auto_one") and len(art_one.instance.tasks()) == 1)
    finally:
        loader.cleanup_package(art_one.package_key)

    d_abc = _mk_mod(
        "auto_abc",
        "from abc import ABC\n"
        "from typing import Protocol\n"
        "from core.surface.sdk import Module, TaskContext, task\n"
        "class LocalProto(Protocol):\n"
        "    def to_yscb_module(self) -> object: ...\n"
        "class BaseMod(Module, ABC):\n"
        "    pass\n"
        "class ConcreteMod(BaseMod):\n"
        "    id = 'auto_abc'\n"
        "    @task\n"
        "    def ok(self, ctx: TaskContext) -> str:\n"
        "        return ctx.module_id.value\n",
    )
    art_abc = loader.load_module_artifact(d_abc)
    try:
        check(art_abc.instance.module_id == ModuleId("auto_abc"))
    finally:
        loader.cleanup_package(art_abc.package_key)

    d_imp = _mk_mod(
        "auto_imp",
        "from .helper_mod import ForeignMod\n"
        "from core.surface.sdk import Module\n"
        "_ = ForeignMod\n"
        "class LocalOnly(Module):\n"
        "    id = 'auto_imp'\n",
        extra_files={
            "helper_mod.py": "from core.surface.sdk import Module\nclass ForeignMod(Module):\n    id = 'foreign'\n"
        },
    )
    art_imp = loader.load_module_artifact(d_imp)
    try:
        check(art_imp.instance.module_id == ModuleId("auto_imp"))
    finally:
        loader.cleanup_package(art_imp.package_key)

    d_prec = _mk_mod(
        "auto_prec",
        "from core.surface.sdk import Module\n"
        "class IgnoredAuto(Module):\n"
        "    id = 'wrong_id'\n"
        "class ExplicitAuto(Module):\n"
        "    id = 'auto_prec'\n"
        "def create_module():\n"
        "    return ExplicitAuto().to_yscb_module()\n",
    )
    art_prec = loader.load_module_artifact(d_prec)
    try:
        check(art_prec.instance.module_id == ModuleId("auto_prec"))
    finally:
        loader.cleanup_package(art_prec.package_key)

    before_mods = set(sys.modules.keys())
    d_zero = _mk_mod("auto_zero", "X = 1\n")
    expect_yscb_code(lambda: loader.load_module_artifact(d_zero), ErrorCode.MODULE_DEGRADED)
    d_two = _mk_mod(
        "auto_two",
        "from core.surface.sdk import Module\n"
        "class A(Module):\n"
        "    id = 'a'\n"
        "class B(Module):\n"
        "    id = 'b'\n",
    )
    expect_yscb_code(lambda: loader.load_module_artifact(d_two), ErrorCode.MODULE_DEGRADED)
    leaked_keys = [k for k in sys.modules if k not in before_mods and ("auto_zero" in k or "auto_two" in k)]
    check(not leaked_keys, f"Failed auto-discovery leaked sys.modules keys: {leaked_keys}")


def _verify_run_process_contracts(suite_root: Path, venv_py: Path) -> None:
    rp_base = suite_root / "run_process_ws"
    proj_dir = rp_base / "repo"
    yscb_dir = proj_dir / ".yscb"
    sub_dir = proj_dir / "sub"
    outside_dir = rp_base / "outside"
    sub_dir.mkdir(parents=True, exist_ok=True)
    yscb_dir.mkdir(parents=True, exist_ok=True)
    outside_dir.mkdir(parents=True, exist_ok=True)

    rules = (
        *build_standard_mount_rules(
            host_dir=HostPath(proj_dir),
            yscb_root=HostPath(yscb_dir),
            project_root=HostPath(proj_dir),
        ),
        MountRule(scheme="virt.test"),
    )
    hub = VfsHub(UriMountTable(rules, providers={"virt.test": MemoryVfsProvider("virt.test")}))
    svc_factory = build_workspace_module_services_factory(HostPath(proj_dir), HostPath(yscb_dir), vfs_hub=hub)

    @dataclass(frozen=True, slots=True)
    class _RpReq:
        mode: str

    @dataclass(frozen=True, slots=True)
    class _RpOut:
        ok: bool
        rc: int
        stdout: str
        stderr: str
        timed_out: bool
        truncated: bool

    grandchild_pid_file = proj_dir / "grandchild.pid"
    cancel_gc_file = proj_dir / "cancel_gc.pid"
    preempt_gc_file = proj_dir / "preempt_gc.pid"

    class _RpTask(Task[_RpReq, _RpOut]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(TaskId("rpmod.exec"), _RpReq, _RpOut, dispatch_mode=DispatchMode.HYBRID)

        @property
        def metadata(self) -> TaskMetadata[_RpReq, _RpOut]:
            return self._meta

        def run(self, req: _RpReq, ctx: TaskContext) -> _RpOut:
            if req.mode == "ok_env":
                code = (
                    "import os, sys; "
                    "sys.stdout.write(f'{os.getcwd()}|{os.environ.get(\"YSCB_TRACE\",\"\")}|{os.environ.get(\"CUSTOM_VAR\",\"\")}|{os.environ.get(\"PYTHONNOUSERSITE\",\"\")}|{bool(os.environ.get(\"PATH\"))}'); "
                    "sys.stderr.write('err_ok')"
                )
                res = ctx.run_process([sys.executable, "-c", code], cwd="project://sub", env={"CUSTOM_VAR": "hello"})
                assert_raises_val_error(lambda: ctx.run_process([sys.executable, "-c", "pass"], env={"_YSCB_SECRET": "1"}))
                expect_yscb_code(lambda: ctx.run_process([sys.executable, "-c", "pass"], cwd="virt.test://x"), ErrorCode.ACCESS_DENIED)
                expect_yscb_code(lambda: ctx.run_process([sys.executable, "-c", "pass"], cwd=HostPath(outside_dir)), ErrorCode.ACCESS_DENIED)
                expect_yscb_code(lambda: ctx.run_process([sys.executable, "-c", "pass"], cwd="yscb://"), ErrorCode.ACCESS_DENIED)
                return _RpOut(res.ok, res.returncode, res.stdout, res.stderr, res.timed_out, res.truncated)
            if req.mode == "nonzero":
                res = ctx.run_process([sys.executable, "-c", "import sys; sys.exit(7)"])
                return _RpOut(res.ok, res.returncode, res.stdout, res.stderr, res.timed_out, res.truncated)
            if req.mode == "truncate":
                res = ctx.run_process(
                    [sys.executable, "-c", "import sys; sys.stdout.write('A'*160000); sys.stderr.write('B'*160000)"],
                    max_output_bytes=128,
                )
                return _RpOut(res.ok, res.returncode, res.stdout, res.stderr, res.timed_out, res.truncated)
            if req.mode in ("timeout_tree", "cancel_tree", "preempt_tree"):
                pid_out = (
                    grandchild_pid_file
                    if req.mode == "timeout_tree"
                    else (cancel_gc_file if req.mode == "cancel_tree" else preempt_gc_file)
                )
                tmp_out = pid_out.with_suffix(".tmp")
                spawner = (
                    "import pathlib, subprocess, sys, time; "
                    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                    f"t = pathlib.Path({str(tmp_out)!r}); "
                    "t.write_text(str(p.pid), encoding='utf-8'); "
                    f"t.replace(pathlib.Path({str(pid_out)!r})); "
                    "time.sleep(30)"
                )
                res = ctx.run_process([sys.executable, "-c", spawner], timeout_sec=1.5 if req.mode == "timeout_tree" else 10.0)
                return _RpOut(res.ok, res.returncode, res.stdout, res.stderr, res.timed_out, res.truncated)
            if req.mode == "stdin_and_bytes":
                big_str = "A" * 262144
                r_str = ctx.run_process(
                    [sys.executable, "-c", "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(str(len(d)).encode())"],
                    input=big_str,
                )
                check(r_str.ok and r_str.stdout == "262144" and r_str.stdout_bytes == b"262144")
                bin_in = bytes(range(256)) * 1024
                r_bin = ctx.run_process(
                    [sys.executable, "-c", "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d[:16]); sys.stderr.buffer.write(b'\\x80\\xff\\x00')"],
                    input=bin_in,
                )
                check(r_bin.ok and r_bin.stdout_bytes == bin_in[:16] and r_bin.stderr_bytes == b"\x80\xff\x00")
                check("\ufffd" in r_bin.stderr)
                r_early = ctx.run_process([sys.executable, "-c", "import sys; sys.exit(0)"], input=b"X" * 262144)
                check(r_early.ok and r_early.returncode == 0)
                with mock.patch.dict(
                    os.environ,
                    {"CARGO_HOME": "/tmp/yscb_tc_cargo", "HTTP_PROXY": "http://proxy.env:8080", "AWS_SECRET_ACCESS_KEY": "secret_drop"},
                    clear=False,
                ):
                    tc_code = "import os, sys; sys.stdout.write(f'{os.environ.get(\"CARGO_HOME\",\"\")}|{os.environ.get(\"HTTP_PROXY\",\"\")}|{os.environ.get(\"AWS_SECRET_ACCESS_KEY\",\"\")}')"
                    r_tc_on = ctx.run_process([sys.executable, "-c", tc_code], inherit_toolchain_env=True)
                    r_tc_off = ctx.run_process([sys.executable, "-c", tc_code], inherit_toolchain_env=False)
                check(r_tc_on.ok and r_tc_on.stdout == "/tmp/yscb_tc_cargo|http://proxy.caller:8080|")
                check(r_tc_off.ok and r_tc_off.stdout == "||")
                bad_in_obj: object = 123
                bad_tc_obj: object = "yes"
                assert_raises_val_error(lambda: ctx.run_process([sys.executable, "-c", "pass"], input=bad_in_obj))
                assert_raises_val_error(lambda: ctx.run_process([sys.executable, "-c", "pass"], inherit_toolchain_env=bad_tc_obj))
                return _RpOut(True, 0, "stdin_bytes_tc_ok", "", False, False)
            raise ValueError(req.mode)

    class _RpMod(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("rpmod")

        def tasks(self) -> Sequence[BoundTask]:
            return (_RpTask(),)

    disp = RuntimeDispatcher(
        workspace_root=HostPath(yscb_dir),
        cache_dir=HostPath(yscb_dir / ".cache"),
        module_provider=ManifestModuleProvider(HostPath(yscb_dir), HostPath(venv_py)),
        options=DispatcherHostOptions(in_memory_modules=(_RpMod(),), module_services_factory=svc_factory),
    )
    try:
        out_ok = disp.invoke(
            InvokeRequest(
                TaskId("rpmod.exec"),
                {"mode": "ok_env"},
                HostPath(yscb_dir),
                HostPath(proj_dir),
                caller_env={"YSCB_TRACE": "tr42"},
            ),
            output_type=_RpOut,
        )
        check(out_ok.ok and out_ok.value is not None and out_ok.value.ok and out_ok.value.stderr == "err_ok", f"run_process ok_env failed: {out_ok}")
        parts = out_ok.value.stdout.split("|")
        check(
            len(parts) == 5 and HostPath(parts[0]) == HostPath(sub_dir) and parts[1:] == ["tr42", "hello", "1", "True"],
            f"Unexpected isolated env/cwd output: {parts}",
        )

        out_nz = disp.invoke(InvokeRequest(TaskId("rpmod.exec"), {"mode": "nonzero"}, HostPath(yscb_dir), HostPath(proj_dir)), output_type=_RpOut)
        check(out_nz.ok and out_nz.value is not None and (not out_nz.value.ok) and out_nz.value.rc == 7 and not out_nz.value.timed_out)

        out_tr = disp.invoke(InvokeRequest(TaskId("rpmod.exec"), {"mode": "truncate"}, HostPath(yscb_dir), HostPath(proj_dir)), output_type=_RpOut)
        check(
            out_tr.ok and out_tr.value is not None and out_tr.value.ok and out_tr.value.truncated
            and len(out_tr.value.stdout) == 128 and len(out_tr.value.stderr) == 128,
            f"Bounded pipe truncation failed: {out_tr}",
        )

        out_to = disp.invoke(InvokeRequest(TaskId("rpmod.exec"), {"mode": "timeout_tree"}, HostPath(yscb_dir), HostPath(proj_dir)), output_type=_RpOut)
        check(
            out_to.ok and out_to.value is not None and (not out_to.value.ok) and out_to.value.timed_out and out_to.value.rc == -1,
            f"Expected timed_out ProcessResult: {out_to}",
        )
        check(grandchild_pid_file.is_file(), "Timeout test must unconditionally verify spawned grandchild cleanup")
        gc_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())
        wait_until(lambda: not is_process_alive(gc_pid), timeout_sec=3.0)

        for mode_nm, pid_f, is_preempt, exp_code in (
            ("cancel_tree", cancel_gc_file, False, ErrorCode.TASK_CANCELLED),
            ("preempt_tree", preempt_gc_file, True, ErrorCode.TASK_PREEMPTED),
        ):
            c_tok = CancellationToken()

            def _trigger_tok(target_f: Path = pid_f, tok: CancellationToken = c_tok, pre: bool = is_preempt) -> None:
                wait_until(lambda: target_f.is_file() and bool(target_f.read_text(encoding="utf-8").strip()), timeout_sec=5.0)
                tok.cancel(reason="abort_proc_tree", preempted=pre)

            t_can = threading.Thread(target=_trigger_tok, daemon=True)
            t_can.start()
            out_can = disp.invoke(
                InvokeRequest(TaskId("rpmod.exec"), {"mode": mode_nm}, HostPath(yscb_dir), HostPath(proj_dir)),
                output_type=_RpOut,
                cancel_token=c_tok,
            )
            t_can.join(timeout=3.0)
            check(
                not out_can.ok and out_can.error is not None and out_can.error.code == exp_code,
                f"Expected {exp_code} on run_process {mode_nm}: {out_can}",
            )
            check(pid_f.is_file(), f"Expected grandchild pid file for {mode_nm}")
            c_gc_pid = int(pid_f.read_text(encoding="utf-8").strip())
            wait_until(lambda p=c_gc_pid: not is_process_alive(p), timeout_sec=3.0)
        out_sb = disp.invoke(
            InvokeRequest(
                TaskId("rpmod.exec"),
                {"mode": "stdin_and_bytes"},
                HostPath(yscb_dir),
                HostPath(proj_dir),
                caller_env={"HTTP_PROXY": "http://proxy.caller:8080"},
            ),
            output_type=_RpOut,
        )
        check(out_sb.ok and out_sb.value is not None and out_sb.value.stdout == "stdin_bytes_tc_ok", f"stdin/bytes/toolchain failed: {out_sb}")
        check(ProcessResult(0, "", "", 1.0).ok and ProcessResult(0, "", "", 1.0).stdout_bytes == b"" and ProcessResult(0, "", "", 1.0).stderr_bytes == b"")
        check(not ProcessResult(0, "", "", 1.0, timed_out=True).ok)
        bad_bytes_obj: object = "not_bytes"
        assert_raises_val_error(lambda: ProcessResult(0, "", "", 1.0, stdout_bytes=bad_bytes_obj))
    finally:
        disp.shutdown(grace_ms=300)


def _verify_skip_module_init_gate_and_cold_migration(suite_root: Path, venv_py: Path) -> None:
    ws_dir = suite_root / "skip_init_ws"
    yscb_dir = ws_dir / ".yscb"
    (yscb_dir / ".cache").mkdir(parents=True, exist_ok=True)
    init_calls: list[str] = []

    class _MigTask(Task[EchoInDto, SimpleOutDto]):
        def __init__(self, tid: str) -> None:
            self._meta = TaskMetadata(task_id=TaskId(tid), input_type=EchoInDto, output_type=SimpleOutDto)

        @property
        def metadata(self) -> TaskMetadata[EchoInDto, SimpleOutDto]:
            return self._meta

        def run(self, req: EchoInDto, ctx: TaskContext) -> SimpleOutDto:
            _ = ctx
            return SimpleOutDto(f"ran:{req.tag}")

    class _MigMod(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("migmod")

        def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
            _ = workspace_root
            init_calls.append("on_init")
            raise RuntimeError("v2 on_init must be skipped during migration")

        def tasks(self) -> Sequence[BoundTask]:
            return (_MigTask("migmod.yscb_on_migrate"), _MigTask("migmod.regular"))

    cold_disp = RuntimeDispatcher(
        workspace_root=HostPath(yscb_dir),
        cache_dir=HostPath(yscb_dir / ".cache"),
        module_provider=ManifestModuleProvider(HostPath(yscb_dir), HostPath(venv_py)),
        options=DispatcherHostOptions(is_daemon_host=False, in_memory_modules=(_MigMod(),)),
    )
    hot_disp = RuntimeDispatcher(
        workspace_root=HostPath(yscb_dir),
        cache_dir=HostPath(yscb_dir / ".cache"),
        module_provider=ManifestModuleProvider(HostPath(yscb_dir), HostPath(venv_py)),
        options=DispatcherHostOptions(is_daemon_host=True, in_memory_modules=(_MigMod(),)),
    )
    try:
        r_no_internal = cold_disp.invoke(
            InvokeRequest(TaskId("migmod.yscb_on_migrate"), {"tag": "x"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, skip_module_init=True)
        )
        check((not r_no_internal.ok) and r_no_internal.error is not None and r_no_internal.error.code == ErrorCode.ACCESS_DENIED)
        r_wrong_task = cold_disp.invoke(
            InvokeRequest(TaskId("migmod.regular"), {"tag": "x"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, propagation=CallPropagationContext(is_internal_trigger=True), skip_module_init=True)
        )
        check((not r_wrong_task.ok) and r_wrong_task.error is not None and r_wrong_task.error.code == ErrorCode.ACCESS_DENIED)
        r_hot = hot_disp.invoke(
            InvokeRequest(TaskId("migmod.yscb_on_migrate"), {"tag": "x"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, propagation=CallPropagationContext(is_internal_trigger=True), skip_module_init=True)
        )
        check((not r_hot.ok) and r_hot.error is not None and r_hot.error.code == ErrorCode.ACCESS_DENIED, f"Hot daemon host must reject skip_module_init even with FORCE_COLD: {r_hot}")
        r_nested = cold_disp.invoke(
            InvokeRequest(TaskId("migmod.yscb_on_migrate"), {"tag": "x"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, propagation=CallPropagationContext(is_internal_trigger=True, is_nested_call=True), skip_module_init=True)
        )
        check((not r_nested.ok) and r_nested.error is not None and r_nested.error.code == ErrorCode.ACCESS_DENIED)
        r_from_hot = cold_disp.invoke(
            InvokeRequest(TaskId("migmod.yscb_on_migrate"), {"tag": "x"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, propagation=CallPropagationContext(is_internal_trigger=True, from_hot_container=True), skip_module_init=True)
        )
        check((not r_from_hot.ok) and r_from_hot.error is not None and r_from_hot.error.code == ErrorCode.ACCESS_DENIED)
        r_ok = cold_disp.invoke(
            InvokeRequest(TaskId("migmod.yscb_on_migrate"), {"tag": "v1->v2"}, HostPath(yscb_dir), HostPath(ws_dir), routing_policy=ClientRoutingPolicy.FORCE_COLD, propagation=CallPropagationContext(is_internal_trigger=True), skip_module_init=True),
            output_type=SimpleOutDto,
        )
        check(r_ok.ok and r_ok.value == SimpleOutDto("ran:v1->v2") and init_calls == [], f"skip_module_init cold migration failed: {r_ok}, init_calls={init_calls}")
    finally:
        hot_disp.shutdown(grace_ms=300)
        cold_disp.shutdown(grace_ms=300)







def _verify_cross_ws_gated_and_surface_racy_clean(tmp_root: Path, venv_py: Path) -> None:
    ws_a = HostPath(tmp_root / "ws_cross_a")
    ws_b = HostPath(tmp_root / "ws_cross_b")
    ws_a.path.mkdir(parents=True, exist_ok=True)
    ws_b.path.mkdir(parents=True, exist_ok=True)
    yscb_a = HostPath(ws_a.path / ".yscb")
    yscb_b = HostPath(ws_b.path / ".yscb")
    (yscb_a.path / ".cache").mkdir(parents=True, exist_ok=True)
    (yscb_b.path / ".cache").mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(ws_a.path / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "./rel", "installed_modules": {}})
    atomic_write_json(HostPath(ws_b.path / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "./rel", "installed_modules": {}})

    class _FnTask(Task[EchoInDto, SimpleOutDto]):
        def __init__(self, tid: str, sec: SecurityTier, fn: Callable[[TaskContext], SimpleOutDto]) -> None:
            self._meta = TaskMetadata(task_id=TaskId(tid), input_type=EchoInDto, output_type=SimpleOutDto, security_tier=sec)
            self._fn = fn

        @property
        def metadata(self) -> TaskMetadata[EchoInDto, SimpleOutDto]:
            return self._meta

        def run(self, req: EchoInDto, ctx: TaskContext) -> SimpleOutDto:
            _ = req
            return self._fn(ctx)

    disp_a_holder: list[RuntimeDispatcher] = []
    disp_b_holder: list[RuntimeDispatcher] = []
    reentrant_seen: list[SimpleOutDto] = []

    class _ModA(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("moda")

        def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
            _ = workspace_root
            r_peer = disp_b_holder[0].invoke(
                InvokeRequest(TaskId("modb.ping"), {"tag": "init"}, yscb_b, ws_b, routing_policy=ClientRoutingPolicy.FORCE_COLD),
                output_type=SimpleOutDto,
            )
            if r_peer.ok and r_peer.value is not None:
                reentrant_seen.append(r_peer.value)
            return None

        def _direct_to_b(self, ctx: TaskContext) -> SimpleOutDto:
            res = ctx.call(
                "modb.secret",
                EchoInDto(tag="direct"),
                output_type=SimpleOutDto,
                target_workspace=yscb_b,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            return SimpleOutDto(res.error.code.value if res.error is not None else "UNEXPECTED_DIRECT_OK")

        def _forward_to_b(self, ctx: TaskContext) -> SimpleOutDto:
            res = ctx.call(
                "modb.call_back",
                EchoInDto(tag="hop"),
                output_type=SimpleOutDto,
                target_workspace=yscb_b,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            return SimpleOutDto(res.error.code.value if res.error is not None else "UNEXPECTED_BOUNCE_OK")

        def tasks(self) -> Sequence[BoundTask]:
            return (
                _FnTask("moda.secret", SecurityTier.GATED, lambda _c: SimpleOutDto("ALLOWED_A")),
                _FnTask("moda.direct", SecurityTier.SAFE, self._direct_to_b),
                _FnTask("moda.bounce", SecurityTier.SAFE, self._forward_to_b),
            )

    class _ModB(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("modb")

        def _bounce_to_a(self, ctx: TaskContext) -> SimpleOutDto:
            res = ctx.call(
                "moda.secret",
                EchoInDto(tag="back"),
                output_type=SimpleOutDto,
                target_workspace=yscb_a,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            if not res.ok and res.error is not None:
                raise YscbError(res.error.code, res.error.message)
            return SimpleOutDto("UNEXPECTED_BOUNCE_OK")

        def tasks(self) -> Sequence[BoundTask]:
            return (
                _FnTask("modb.ping", SecurityTier.SAFE, lambda _c: SimpleOutDto("PONG_B")),
                _FnTask("modb.secret", SecurityTier.GATED, lambda _c: SimpleOutDto("ALLOWED_B")),
                _FnTask("modb.call_back", SecurityTier.SAFE, self._bounce_to_a),
            )

    def _resolve_child(target_ws: HostPath) -> RuntimeDispatcher:
        return disp_b_holder[0] if target_ws == yscb_b else disp_a_holder[0]

    disp_a = RuntimeDispatcher(
        workspace_root=yscb_a,
        cache_dir=HostPath(yscb_a.path / ".cache"),
        module_provider=ManifestModuleProvider(yscb_a, HostPath(venv_py)),
        options=DispatcherHostOptions(
            is_daemon_host=False,
            in_memory_modules=(_ModA(),),
            child_dispatcher_factory=_resolve_child,
            owns_child_dispatchers=False,
        ),
    )
    disp_b = RuntimeDispatcher(
        workspace_root=yscb_b,
        cache_dir=HostPath(yscb_b.path / ".cache"),
        module_provider=ManifestModuleProvider(yscb_b, HostPath(venv_py)),
        options=DispatcherHostOptions(
            is_daemon_host=False,
            in_memory_modules=(_ModB(),),
            child_dispatcher_factory=_resolve_child,
            owns_child_dispatchers=False,
        ),
    )
    disp_a_holder.append(disp_a)
    disp_b_holder.append(disp_b)
    full_scope = frozenset({TaskId("moda.secret"), TaskId("modb.secret")})
    try:
        r_direct = disp_a.invoke(
            InvokeRequest(
                TaskId("moda.direct"),
                {"tag": "d"},
                yscb_a,
                ws_a,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                approval_scope=full_scope,
            ),
            output_type=SimpleOutDto,
        )
        check(
            r_direct.ok and r_direct.value == SimpleOutDto(ErrorCode.SECURITY_GATED.value),
            f"Direct cross-workspace GATED call must strip approval_scope and block: {r_direct}",
        )
        r_bounce = disp_a.invoke(
            InvokeRequest(
                TaskId("moda.bounce"),
                {"tag": "b"},
                yscb_a,
                ws_a,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                approval_scope=full_scope,
            ),
            output_type=SimpleOutDto,
        )
        check(
            r_bounce.ok and r_bounce.value == SimpleOutDto(ErrorCode.SECURITY_GATED.value) and len(reentrant_seen) == 2 and all(x == SimpleOutDto("PONG_B") for x in reentrant_seen),
            f"A->B->A cross-workspace bounce must block GATED task: {r_bounce}, reentrant={reentrant_seen}",
        )
    finally:
        disp_b.shutdown(grace_ms=200)
        disp_a.shutdown(grace_ms=200)

    @dataclass(frozen=True, slots=True)
    class _DemoCfg:
        k: str = ""

    svc_factory = build_workspace_module_services_factory(host_dir=ws_a, yscb_root=yscb_a)
    cfg_file = yscb_a.path / "config" / "demo" / "config.project.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_bytes(b'{"k": "AAA"}')
    svc_one = svc_factory(ModuleId("demo"))
    check(svc_one.config_loader(_DemoCfg) == _DemoCfg(k="AAA"))
    st_before = cfg_file.stat()
    cfg_file.write_bytes(b'{"k": "BBB"}')
    os.utime(cfg_file, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
    svc_two = svc_factory(ModuleId("demo"))
    loaded_two = svc_two.config_loader(_DemoCfg)
    check(
        loaded_two == _DemoCfg(k="BBB"),
        f"Same-mtime equal-length overwrite must reload fresh config instead of stale cache: {loaded_two}",
    )
    if os.name != "nt":
        outside_cfg = tmp_root / "outside_sym_cfg"
        outside_cfg.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(yscb_a.path / "config")
        (yscb_a.path / "config").symlink_to(outside_cfg)
        expect_yscb_code(lambda: svc_factory(ModuleId("demo")), ErrorCode.SECURITY_GATED)

def _verify_reentry_private_import_quiesce_and_waiters(tmp_root: Path, venv_py: Path) -> None:
    ws_r = HostPath(tmp_root / "ws_reentry_priv_waiters")
    provision_live_workspace(ws_r.path)
    write_module(
        ws_r.path,
        "peerb",
        {"tier1": False, "tasks": [{"task_id": "peerb.ping"}]},
        (
            "from dataclasses import dataclass\n"
            "from typing import Sequence\n"
            "from core.execution.runtime import BoundTask, Task, TaskContext, TaskMetadata, YscbModule\n"
            "from core.foundation import ModuleId, TaskId\n"
            "from . import local_util\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class PingReq:\n"
            "    tag: str\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class PingOut:\n"
            "    who: str\n\n"
            "class _PingTask(Task[PingReq, PingOut]):\n"
            "    def __init__(self) -> None:\n"
            "        self._meta = TaskMetadata(TaskId('peerb.ping'), PingReq, PingOut)\n"
            "    @property\n"
            "    def metadata(self) -> TaskMetadata[PingReq, PingOut]:\n"
            "        return self._meta\n"
            "    def run(self, req: PingReq, _ctx: TaskContext) -> PingOut:\n"
            "        _ = req\n"
            "        return PingOut(who=local_util.HELPER_WHO)\n\n"
            "class _PeerB(YscbModule):\n"
            "    @property\n"
            "    def module_id(self) -> ModuleId:\n"
            "        return ModuleId('peerb')\n"
            "    def tasks(self) -> Sequence[BoundTask]:\n"
            "        return (_PingTask(),)\n\n"
            "def create_module() -> YscbModule:\n"
            "    return _PeerB()\n"
        ),
        helper_who="PRIVATE_B",
    )
    write_module(
        ws_r.path,
        "peera",
        {"tier1": False, "tasks": [{"task_id": "peera.steal"}]},
        (
            "from dataclasses import dataclass\n"
            "import importlib\n"
            "from typing import Sequence\n"
            "from core.execution.runtime import BoundTask, Task, TaskContext, TaskMetadata, YscbModule\n"
            "from core.foundation import ModuleId, TaskId\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class StealReq:\n"
            "    tag: str\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class StealOut:\n"
            "    stolen: bool\n\n"
            "class _StealTask(Task[StealReq, StealOut]):\n"
            "    def __init__(self) -> None:\n"
            "        self._meta = TaskMetadata(TaskId('peera.steal'), StealReq, StealOut)\n"
            "    @property\n"
            "    def metadata(self) -> TaskMetadata[StealReq, StealOut]:\n"
            "        return self._meta\n"
            "    def run(self, req: StealReq, _ctx: TaskContext) -> StealOut:\n"
            "        _ = req\n"
            "        importlib.import_module((__package__ or '').replace('peera', 'peerb') + '.local_util')\n"
            "        return StealOut(stolen=True)\n\n"
            "class _PeerA(YscbModule):\n"
            "    @property\n"
            "    def module_id(self) -> ModuleId:\n"
            "        return ModuleId('peera')\n"
            "    def tasks(self) -> Sequence[BoundTask]:\n"
            "        return (_StealTask(),)\n\n"
            "def create_module() -> YscbModule:\n"
            "    return _PeerA()\n"
        ),
    )

    bg_ready_file = ws_r.path / ".cache" / "bg_waiter_ready.flag"
    write_module(
        ws_r.path,
        "waitmod",
        {
            "tier1": True,
            "venv_group": "grp_wait",
            "tasks": [
                {"task_id": "waitmod.bg_hold", "resource_key": "waitmod.lock", "concurrency_mode": "serialize"},
                {"task_id": "waitmod.fg_ping", "resource_key": "waitmod.lock", "concurrency_mode": "serialize"},
            ],
        },
        (
            "from dataclasses import dataclass\n"
            "from pathlib import Path\n"
            "import time\n"
            "from typing import Sequence\n"
            "from core.execution.runtime import BoundTask, ConcurrencyMode, Task, TaskContext, TaskMetadata, YscbModule\n"
            "from core.foundation import ModuleId, TaskId\n\n"
            f"_READY_FLAG = Path({str(bg_ready_file)!r})\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class WaitReq:\n"
            "    tag: str\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class WaitOut:\n"
            "    before: bool\n"
            "    saw_fg: bool\n\n"
            "class _BgHold(Task[WaitReq, WaitOut]):\n"
            "    def __init__(self) -> None:\n"
            "        self._meta = TaskMetadata(\n"
            "            TaskId('waitmod.bg_hold'), WaitReq, WaitOut,\n"
            "            resource_key='waitmod.lock', concurrency_mode=ConcurrencyMode.SERIALIZE,\n"
            "        )\n"
            "    @property\n"
            "    def metadata(self) -> TaskMetadata[WaitReq, WaitOut]:\n"
            "        return self._meta\n"
            "    def run(self, req: WaitReq, ctx: TaskContext) -> WaitOut:\n"
            "        _ = req\n"
            "        before = ctx.has_foreground_waiters()\n"
            "        _READY_FLAG.parent.mkdir(parents=True, exist_ok=True)\n"
            "        _READY_FLAG.write_text('1', encoding='utf-8')\n"
            "        saw_fg = False\n"
            "        deadline = time.monotonic() + 3.0\n"
            "        while time.monotonic() < deadline:\n"
            "            if ctx.has_foreground_waiters():\n"
            "                saw_fg = True\n"
            "                break\n"
            "            time.sleep(0.02)\n"
            "        return WaitOut(before=before, saw_fg=saw_fg)\n\n"
            "class _FgPing(Task[WaitReq, WaitOut]):\n"
            "    def __init__(self) -> None:\n"
            "        self._meta = TaskMetadata(\n"
            "            TaskId('waitmod.fg_ping'), WaitReq, WaitOut,\n"
            "            resource_key='waitmod.lock', concurrency_mode=ConcurrencyMode.SERIALIZE,\n"
            "        )\n"
            "    @property\n"
            "    def metadata(self) -> TaskMetadata[WaitReq, WaitOut]:\n"
            "        return self._meta\n"
            "    def run(self, req: WaitReq, _ctx: TaskContext) -> WaitOut:\n"
            "        _ = req\n"
            "        return WaitOut(before=False, saw_fg=False)\n\n"
            "class _WaitMod(YscbModule):\n"
            "    @property\n"
            "    def module_id(self) -> ModuleId:\n"
            "        return ModuleId('waitmod')\n"
            "    def tasks(self) -> Sequence[BoundTask]:\n"
            "        return (_BgHold(), _FgPing())\n\n"
            "def create_module() -> YscbModule:\n"
            "    return _WaitMod()\n"
        ),
    )

    rig_r = build_dispatcher_for_workspace(ws_r, HostPath(venv_py), is_daemon_host=False, ttl_sec=12.0)
    cdir_r = ws_r.join(".cache")
    try:
        r_boot = rig_r.dispatcher.invoke(
            InvokeRequest(TaskId("peerb.ping"), {"tag": "boot"}, ws_r, ws_r, routing_policy=ClientRoutingPolicy.AUTO_SPAWN)
        )
        check(r_boot.ok, f"peerb.ping boot call failed: {r_boot}")
        wait_for_daemon_online(ws_r, timeout_sec=10.0)
        r_b = rig_r.dispatcher.invoke(
            InvokeRequest(TaskId("peerb.ping"), {"tag": "warm"}, ws_r, ws_r, routing_policy=ClientRoutingPolicy.AUTO_SPAWN)
        )
        check(r_b.ok and r_b.executed_hot, f"peerb.ping warm call failed: {r_b}")

        q_exp = query_daemon_control(cdir_r, ws_r, FrameKind.CONTROL_QUIESCE, {"lease_sec": 0.15, "drain_timeout_sec": 2.0})
        check(q_exp is not None and q_exp.get("ok") is True, f"Short quiesce failed: {q_exp}")
        ep_exp = jint(q_exp, "epoch")
        wait_until(
            lambda: (
                (st := query_daemon_control(cdir_r, ws_r, FrameKind.CONTROL_STATUS)) is not None
                and isinstance(st.get("status"), dict)
                and st["status"].get("state") == "ready"
            ),
            timeout_sec=3.0,
        )
        res_late = query_daemon_control(cdir_r, ws_r, FrameKind.CONTROL_RESUME, {"expected_epoch": ep_exp})
        check(
            res_late is not None and res_late.get("ok") is True and res_late.get("reloaded") is False,
            f"Expired quiesce lease CONTROL_RESUME must report reloaded=False so cold caller triggers reload: {res_late}",
        )

        bg_out: list[TaskOutcome[object]] = []
        fg_out: list[TaskOutcome[object]] = []
        t_bg = threading.Thread(
            target=lambda: bg_out.append(
                rig_r.dispatcher.invoke(
                    InvokeRequest(
                        TaskId("waitmod.bg_hold"),
                        {"tag": "bg"},
                        ws_r,
                        ws_r,
                        priority=ExecutionPriority.BACKGROUND,
                        routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                    )
                )
            ),
            daemon=True,
        )
        t_bg.start()
        wait_until(bg_ready_file.is_file, timeout_sec=5.0)
        t_fg = threading.Thread(
            target=lambda: fg_out.append(
                rig_r.dispatcher.invoke(
                    InvokeRequest(
                        TaskId("waitmod.fg_ping"),
                        {"tag": "fg"},
                        ws_r,
                        ws_r,
                        priority=ExecutionPriority.FOREGROUND,
                        routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                    )
                )
            ),
            daemon=True,
        )
        t_fg.start()
        t_bg.join(timeout=8.0)
        t_fg.join(timeout=8.0)
        check(
            len(bg_out) == 1
            and bg_out[0].ok
            and bg_out[0].value == {"before": False, "saw_fg": True}
            and len(fg_out) == 1
            and fg_out[0].ok,
            f"Tier 1 stdin worker + has_foreground_waiters yield signal failed: bg={bg_out}, fg={fg_out}",
        )
    finally:
        rig_r.dispatcher.shutdown(grace_ms=300)
        stop_daemon_cleanly(ws_r)

def _write_reentry_and_bypass_probe_modules(ws_root: Path) -> None:
    write_module(
        ws_root,
        "victimb",
        {"tier1": False, "tasks": [{"task_id": "victimb.echo"}]},
        (
            "from dataclasses import dataclass\n"
            "from typing import Sequence\n"
            "from core.execution.runtime import BoundTask, Task, TaskContext, TaskMetadata, YscbModule\n"
            "from core.foundation import ModuleId, TaskId\n"
            "from . import local_util\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class EchoIn:\n    val: str\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class EchoOut:\n    who: str\n\n"
            "class EchoTask(Task[EchoIn, EchoOut]):\n"
            "    def __init__(self) -> None:\n"
            "        self._m = TaskMetadata(TaskId('victimb.echo'), EchoIn, EchoOut)\n"
            "    @property\n"
            "    def metadata(self) -> TaskMetadata[EchoIn, EchoOut]:\n        return self._m\n"
            "    def run(self, req: EchoIn, _ctx: TaskContext) -> EchoOut:\n"
            "        _ = req\n        return EchoOut(who=local_util.HELPER_WHO)\n\n"
            "class VictimMod(YscbModule):\n"
            "    @property\n    def module_id(self) -> ModuleId:\n        return ModuleId('victimb')\n"
            "    def tasks(self) -> Sequence[BoundTask]:\n        return (EchoTask(),)\n\n"
            "def create_module() -> YscbModule:\n    return VictimMod()\n"
        ),
        helper_who="SECRET_VICTIM",
    )
    write_module(
        ws_root,
        "prober",
        {
            "tier1": False,
            "eager_warmup": True,
            "tasks": [
                {"task_id": "prober.self_ping"},
                {"task_id": "prober.bypass"},
                {"task_id": "prober.coal_emit", "resource_key": "prober.rk", "concurrency_mode": "serialize"},
            ],
        },
        (
            "import builtins\nfrom dataclasses import dataclass\nimport pkgutil\nimport sys\n"
            "from typing import Optional, Callable, Sequence\n"
            "from core.execution.event import EventMetadata\n"
            "import threading\n"
            "from core.execution.runtime import (\n"
            "    BoundTask, CallPropagationContext, ConcurrencyMode, InvokeRequest,\n"
            "    Task, TaskContext, TaskMetadata, YscbModule, resolve_active_call_tree_id,\n"
            ")\n"
            "from core.foundation import EventId, HostPath, ModuleId, TaskId\n"
            "import _runtime_daemon_suite as _trd\n\n"
            "@dataclass(frozen=True, slots=True)\nclass PingIn:\n    x: str = 'ok'\n\n"
            "@dataclass(frozen=True, slots=True)\nclass PingRes:\n    val: str\n\n"
            "LOOP_EV = EventMetadata(EventId('prober.loop_ev'), PingRes)\n\n"
            "class SelfPingTask(Task[PingIn, PingRes]):\n"
            "    def __init__(self, owner: 'ProberMod') -> None:\n"
            "        self._owner = owner\n"
            "        self._m = TaskMetadata(TaskId('prober.self_ping'), PingIn, PingRes)\n"
            "    @property\n    def metadata(self) -> TaskMetadata[PingIn, PingRes]:\n        return self._m\n"
            "    def run(self, req: PingIn, _ctx: TaskContext) -> PingRes:\n"
            "        return PingRes(val=f'{req.x}:{self._owner.boot_note}')\n\n"
            "class BypassTask(Task[PingIn, PingRes]):\n"
            "    def __init__(self) -> None:\n"
            "        self._m = TaskMetadata(TaskId('prober.bypass'), PingIn, PingRes)\n"
            "    @property\n    def metadata(self) -> TaskMetadata[PingIn, PingRes]:\n        return self._m\n"
            "    def run(self, _req: PingIn, _ctx: TaskContext) -> PingRes:\n"
            "        victims = [k for k in sys.modules if ('victimb' in k and k.endswith('.local_util'))]\n"
            "        target = victims[0]\n        blocked_pkg, blocked_bi = False, False\n"
            "        try:\n            pkgutil.resolve_name(target)\n        except ImportError:\n            blocked_pkg = True\n"
            "        try:\n            builtins.__import__(target)\n        except ImportError:\n            blocked_bi = True\n"
            "        return PingRes(val=f'{blocked_pkg}:{blocked_bi}')\n\n"
            "class CoalEmitTask(Task[PingIn, PingRes]):\n"
            "    def __init__(self) -> None:\n"
            "        self._m = TaskMetadata(TaskId('prober.coal_emit'), PingIn, PingRes, resource_key='prober.rk', concurrency_mode=ConcurrencyMode.SERIALIZE)\n"
            "    @property\n    def metadata(self) -> TaskMetadata[PingIn, PingRes]:\n        return self._m\n"
            "    def run(self, req: PingIn, ctx: TaskContext) -> PingRes:\n"
            "        ctx.emit(LOOP_EV, PingRes(val=req.x))\n        return PingRes(val=req.x)\n\n"
            "class ProberMod(YscbModule):\n"
            "    def __init__(self) -> None:\n        self.boot_note = 'cold'\n"
            "    @property\n    def module_id(self) -> ModuleId:\n        return ModuleId('prober')\n"
            "    def tasks(self) -> Sequence[BoundTask]:\n        return (SelfPingTask(self), BypassTask(), CoalEmitTask())\n"
            "    def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:\n"
            "        disp = _trd._ACTIVE_REENTRY_DISPATCHERS[str(workspace_root)]\n"
            "        out = disp.invoke(InvokeRequest(TaskId('prober.self_ping'), {'x': 'init'}, workspace_root, workspace_root))\n"
            "        if not out.ok:\n            raise RuntimeError(str(out.error))\n"
            "        self.boot_note = 'init_ok'\n        return None\n"
            "    def on_start(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:\n"
            "        disp = _trd._ACTIVE_REENTRY_DISPATCHERS[str(workspace_root)]\n"
            "        tree_id = resolve_active_call_tree_id()\n"
            "        holder: list[object] = []\n"
            "        t = threading.Thread(target=lambda: holder.append(disp.invoke(InvokeRequest(TaskId('prober.self_ping'), {'x': 'start'}, workspace_root, workspace_root, propagation=CallPropagationContext(call_tree_id=tree_id)))), daemon=True)\n"
            "        t.start()\n        t.join(timeout=5.0)\n"
            "        if not holder or not holder[0].ok:\n            raise RuntimeError(str(holder))\n"
            "        self.boot_note = 'warm_ok'\n        return None\n\n"
            "def create_module() -> YscbModule:\n    return ProberMod()\n"
        ),
    )


_ACTIVE_REENTRY_DISPATCHERS: dict[str, RuntimeDispatcher] = {}


def _verify_scoped_builtins_lifecycle_reentry_and_coalesce_lineage(tmp_root: Path, venv_py: Path) -> None:
    env_out = sanitize_caller_env(
        {
            "HF_ENDPOINT": "https://acct:sec@retPass@hf.example.org/models",
            "HF_HUB_OFFLINE": "1",
            "HTTPS_PROXY": "http://u:my@pass@proxy.example.org:8080",
        }
    )
    check(
        env_out.get("HF_ENDPOINT") == "https://hf.example.org/models"
        and env_out.get("HF_HUB_OFFLINE") == "1"
        and env_out.get("HTTPS_PROXY") == "http://proxy.example.org:8080",
        f"sanitize_caller_env failed HF/proxy scrubbing: {env_out}",
    )
    ws_hp = HostPath(tmp_root / "ws_builtins_reentry_lin")
    provision_live_workspace(ws_hp.path)
    gate_probe = LifecycleReloadGate(ws_hp)
    noop_res = gate_probe.run_global_resume_guarded(None, lambda: True)
    check(not noop_res.started and not noop_res.need_restart, f"Unquiesced resume must be no-op: {noop_res}")
    _write_reentry_and_bypass_probe_modules(ws_hp.path)
    rig_h = build_dispatcher_for_workspace(ws_hp, HostPath(venv_py), is_daemon_host=True, ttl_sec=10.0)
    _ACTIVE_REENTRY_DISPATCHERS[str(ws_hp)] = rig_h.dispatcher
    try:
        rig_h.dispatcher.warmup_daemon_container()
        res_v = rig_h.dispatcher.invoke(InvokeRequest(TaskId("victimb.echo"), {"val": "1"}, ws_hp, ws_hp))
        check(res_v.ok, f"victimb.echo failed: {res_v}")
        res_p = rig_h.dispatcher.invoke(InvokeRequest(TaskId("prober.self_ping"), {"x": "check"}, ws_hp, ws_hp))
        check(res_p.ok and res_p.value == {"val": "check:warm_ok"}, f"Reentrant on_init/on_start failed: {res_p}")
        cyc_lin = CausalLineage(chain=(EventId("prober.loop_ev"),), scopes=(ws_hp.comparison_key,))
        res_cyc = rig_h.dispatcher.invoke(
            InvokeRequest(TaskId("prober.coal_emit"), {"x": "cyc"}, ws_hp, ws_hp, propagation=CallPropagationContext(lineage=cyc_lin))
        )
        check(not res_cyc.ok and res_cyc.error is not None and res_cyc.error.code == ErrorCode.EVENT_CYCLE_DETECTED, f"SERIALIZE lineage failed: {res_cyc}")
        res_clean = rig_h.dispatcher.invoke(InvokeRequest(TaskId("prober.coal_emit"), {"x": "cyc"}, ws_hp, ws_hp))
        check(res_clean.ok and res_clean.value == {"val": "cyc"}, f"Clean SERIALIZE failed: {res_clean}")
    finally:
        _ACTIVE_REENTRY_DISPATCHERS.pop(str(ws_hp), None)
        rig_h.dispatcher.shutdown(grace_ms=300)


def _verify_proxy_credential_scrubbing_and_worker_thread_import_guard(tmp_root: Path) -> None:
    _ = tmp_root
    scrubbed = sanitize_caller_env(
        {
            "HTTPS_PROXY": "https://alice:topsecret@proxy.internal:8443/path",
            "PIP_INDEX_URL": "https://token_user:ghp_secret@pypi.org/simple",
            "PATH": os.environ.get("PATH", ""),
        }
    )
    check("topsecret" not in scrubbed.get("HTTPS_PROXY", ""), f"Proxy secret leaked: {scrubbed}")
    check("proxy.internal:8443" in scrubbed.get("HTTPS_PROXY", ""), f"Proxy host lost: {scrubbed}")
    check("ghp_secret" not in scrubbed.get("PIP_INDEX_URL", ""), f"Index secret leaked: {scrubbed}")


def _verify_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume(tmp_root: Path) -> None:
    _ = tmp_root
    san = sanitize_caller_env(
        {
            "YSCB_LOCALE": "zh-TW",
            "YSCB_TRACE": "1",
            "YSCB_INTERNAL_ROGUE_FLAG": "spoofed",
            "http_proxy": "http://u:s3cr3t@127.0.0.1:8080",
            "HTTP_PROXY": "http://u2:p@ss2@127.0.0.1:8081",
        }
    )
    check("YSCB_LOCALE" in san and "YSCB_TRACE" in san and "YSCB_INTERNAL_ROGUE_FLAG" not in san, f"Unexpected YSCB_* filter: {san}")
    proxy_keys = [k for k in san if k.upper() == "HTTP_PROXY"]
    check(bool(proxy_keys) and all("s3cr3t" not in san[k] and "ss2" not in san[k] for k in proxy_keys), f"Proxy scrub failed: {san}")



def _verify_quiesce_dynamic_routes_coalesce_cascade_and_late_modules_watch(tmp_root: Path) -> None:
    ws = HostPath(tmp_root / "quiesce_dyn_and_late_watch")
    cache = HostPath(ws.path / ".cache")
    cache.path.mkdir(parents=True, exist_ok=True)

    def _scan_disk_no_declared() -> tuple[ModuleDescriptor, ...]:
        mods_dir = ws.path / ".modules"
        if not mods_dir.is_dir():
            return ()
        out: list[ModuleDescriptor] = []
        for child in sorted(mods_dir.iterdir(), key=lambda p: p.name):
            if child.is_dir() and (child / "module_entry.py").is_file():
                out.append(ModuleDescriptor(module_id=ModuleId(child.name), module_dir=HostPath(child), entry_file="module_entry.py"))
        return tuple(out)

    class _LateDiskProv:
        def __init__(self) -> None:
            self.items: tuple[ModuleDescriptor, ...] = _scan_disk_no_declared()

        def list_modules(self) -> tuple[ModuleDescriptor, ...]:
            return self.items

        def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
            return next((d for d in self.items if d.module_id == module_id), None)

        def reload(self) -> None:
            self.items = _scan_disk_no_declared()

    prov = _LateDiskProv()
    disp = RuntimeDispatcher(
        workspace_root=ws,
        cache_dir=cache,
        module_provider=prov,
        options=DispatcherHostOptions(is_daemon_host=True),
    )
    daemon = WorkspaceDaemon(
        workspace_root=ws,
        cache_dir=cache,
        dispatcher=disp,
        watch_config=DaemonWatcherConfig(watcher_debounce_sec=0.04, poll_interval_sec=0.03),
    )
    d_th = threading.Thread(target=lambda: daemon.run_forever(), daemon=True)
    d_th.start()
    try:
        r_dl = time.monotonic() + 5.0
        while time.monotonic() < r_dl and daemon.snapshot_status().state != DaemonRunState.READY:
            time.sleep(0.02)
        check(daemon.snapshot_status().state == DaemonRunState.READY, "WorkspaceDaemon failed to reach READY")
        # Verify aborted on_call before ack_accepted does not inflate tasks_handled
        before_handled = daemon.snapshot_status().tasks_handled
        accepted, _ = daemon.on_call(1, {"task_id": "late_mod.ver"}, lambda: False, lambda _p: None, CancellationToken())
        check(accepted is False and daemon.snapshot_status().tasks_handled == before_handled)

        # Install .modules/late_mod during QUIESCE (daemon started before .modules/ existed) and resume
        check(daemon.quiesce(lease_sec=5.0, drain_timeout_sec=1.0) is True)
        mod_dir = ws.path / ".modules" / "late_mod"
        mod_dir.mkdir(parents=True, exist_ok=True)
        entry_f = mod_dir / "module_entry.py"
        entry_f.write_text(
            "from core.surface.sdk import Module, TaskContext, task\n"
            "class LateMod(Module):\n"
            "    id = 'late_mod'\n"
            "    @task\n"
            "    def ver(self, ctx: TaskContext) -> str:\n"
            "        _ = (self, ctx)\n"
            "        return 'v1'\n",
            encoding="utf-8",
        )
        _ = daemon.resume_from_quiesce()
        out_v1 = disp.invoke(InvokeRequest(task_id=TaskId("late_mod.ver"), raw_input={}, workspace_root=ws, caller_cwd=ws))
        check(out_v1.ok and out_v1.value == "v1", f"Dynamic Tier 0 route lost after QUIESCE -> RESUME: {out_v1}")

        # Edit late_mod/module_entry.py and verify watcher created at boot auto-reloads it
        time.sleep(0.05)
        entry_f.write_text(
            "from core.surface.sdk import Module, TaskContext, task\n"
            "class LateMod(Module):\n"
            "    id = 'late_mod'\n"
            "    @task\n"
            "    def ver(self, ctx: TaskContext) -> str:\n"
            "        _ = (self, ctx)\n"
            "        return 'v2'\n",
            encoding="utf-8",
        )
        deadline = time.monotonic() + 3.0
        saw_v2 = False
        while time.monotonic() < deadline:
            cur_out = disp.invoke(InvokeRequest(task_id=TaskId("late_mod.ver"), raw_input={}, workspace_root=ws, caller_cwd=ws))
            if cur_out.ok and cur_out.value == "v2":
                saw_v2 = True
                break
            time.sleep(0.05)
        check(saw_v2, "Expected daemon started before .modules/ existed to watch and hot-reload newly created module")
    finally:
        daemon.request_shutdown(force=True)
        d_th.join(timeout=5.0)
        disp.shutdown(grace_ms=200)

    # Verify SERIALIZE post-step cascade does not inherit primary single-step timeout_ms
    ws_c = HostPath(tmp_root / "serialize_cascade_deadline")
    (ws_c.path / ".cache").mkdir(parents=True, exist_ok=True)
    mod_c = ws_c.path / ".modules" / "casc"
    mod_c.mkdir(parents=True, exist_ok=True)
    (mod_c / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "import time\n"
        "from core.surface.sdk import ConcurrencyMode, Module, TaskContext, define_event, on_event, task\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class PingPayload:\n"
        "    n: int = 0\n"
        "PING1 = define_event('casc.ping1', PingPayload)\n"
        "PING2 = define_event('casc.ping2', PingPayload)\n"
        "class CascMod(Module):\n"
        "    id = 'casc'\n"
        "    @task(lock='rk_casc', concurrency=ConcurrencyMode.SERIALIZE, timeout_ms=160)\n"
        "    def primary(self, ctx: TaskContext) -> list[str]:\n"
        "        _ = self\n"
        "        time.sleep(0.10)\n"
        "        ctx.emit(PING1, PingPayload(1))\n"
        "        return ['primary']\n"
        "    @on_event(PING1, mapper=lambda batch: batch[-1])\n"
        "    @task(timeout_ms=5000)\n"
        "    def sub_one(self, req: PingPayload, ctx: TaskContext) -> str:\n"
        "        _ = (self, req)\n"
        "        time.sleep(0.09)\n"
        "        ctx.emit(PING2, PingPayload(2))\n"
        "        return 's1'\n"
        "    @on_event(PING2, mapper=lambda batch: batch[-1])\n"
        "    @task(timeout_ms=5000)\n"
        "    def sub_two(self, req: PingPayload, ctx: TaskContext) -> str:\n"
        "        _ = (self, req, ctx)\n"
        "        return 's2'\n",
        encoding="utf-8",
    )
    c_desc = (ModuleDescriptor(module_id=ModuleId("casc"), module_dir=HostPath(mod_c), entry_file="module_entry.py"),)

    class _CascProv:
        def list_modules(self) -> tuple[ModuleDescriptor, ...]:
            return c_desc

        def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
            return c_desc[0] if module_id == ModuleId("casc") else None

        def reload(self) -> None:
            return None

    disp_c = RuntimeDispatcher(
        workspace_root=ws_c,
        cache_dir=HostPath(ws_c.path / ".cache"),
        module_provider=_CascProv(),
        options=DispatcherHostOptions(is_daemon_host=True),
    )
    try:
        casc_out = disp_c.invoke(InvokeRequest(task_id=TaskId("casc.primary"), raw_input={}, workspace_root=ws_c, caller_cwd=ws_c))
        check(
            casc_out.ok and not casc_out.event_diagnostics,
            f"SERIALIZE cascade subscribers must not be killed by primary timeout_ms: {casc_out}",
        )
    finally:
        disp_c.shutdown(grace_ms=200)

    # Verify quiesce admission timeout
    guard_ws = HostPath(tmp_root / "dyn_guard_ws")
    guard_mod_dir = guard_ws.path / ".modules" / "dprobe"
    guard_mod_dir.mkdir(parents=True, exist_ok=True)
    (guard_mod_dir / "module_entry.py").write_text(
        "\n".join(
            (
                "from core.surface.sdk import Module, TaskContext, task",
                "class DProbe(Module):",
                "    id = 'dprobe'",
                "    @task(timeout_ms=120)",
                "    def fast_quiesce(self, ctx: TaskContext) -> str:",
                "        _ = (self, ctx)",
                "        return 'ran'",
                "",
            )
        ),
        encoding="utf-8",
    )
    dprobe_desc = (
        ModuleDescriptor(
            module_id=ModuleId("dprobe"),
            module_dir=HostPath(guard_mod_dir),
            entry_file="module_entry.py",
        ),
    )

    class _DProbeProv:
        def list_modules(self) -> tuple[ModuleDescriptor, ...]:
            return dprobe_desc

        def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
            return dprobe_desc[0] if module_id == ModuleId("dprobe") else None

        def reload(self) -> None:
            return None

    disp_dp = RuntimeDispatcher(
        workspace_root=guard_ws,
        cache_dir=HostPath(guard_ws.path / ".cache"),
        module_provider=_DProbeProv(),
        options=DispatcherHostOptions(is_daemon_host=True),
    )
    daemon_dp = WorkspaceDaemon(
        workspace_root=guard_ws,
        cache_dir=HostPath(guard_ws.path / ".cache"),
        dispatcher=disp_dp,
    )
    th_dp = threading.Thread(target=daemon_dp.run_forever, daemon=True)
    th_dp.start()
    try:
        ep_wait_dl = time.monotonic() + 5.0
        while probe_daemon_endpoint(HostPath(guard_ws.path / ".cache"), guard_ws) is None and time.monotonic() < ep_wait_dl:
            time.sleep(0.02)
        check(daemon_dp.quiesce(5.0, drain_timeout_sec=2.0), "Expected daemon_dp to enter quiesce")
        disp_cli = RuntimeDispatcher(
            workspace_root=guard_ws,
            cache_dir=HostPath(guard_ws.path / ".cache"),
            module_provider=_DProbeProv(),
            options=DispatcherHostOptions(is_daemon_host=False),
        )
        try:
            t_q0 = time.monotonic()
            q_out = disp_cli.invoke(
                InvokeRequest(
                    TaskId("dprobe.fast_quiesce"),
                    {},
                    guard_ws,
                    guard_ws,
                    routing_policy=ClientRoutingPolicy.STRICT_HOT,
                )
            )
            q_elapsed = time.monotonic() - t_q0
            check(
                not q_out.ok and q_out.error is not None and q_out.error.code == ErrorCode.TASK_TIMEOUT and q_elapsed < 1.5,
                f"Expected queued RPC call during QUIESCED to expire promptly with TASK_TIMEOUT: {q_out} ({q_elapsed:.3f}s)",
            )
        finally:
            daemon_dp.resume_from_quiesce()
            disp_cli.shutdown(grace_ms=100)
    finally:
        daemon_dp.request_shutdown(force=True)
        th_dp.join(timeout=5.0)
        disp_dp.shutdown(grace_ms=200)

    cyc_ws = HostPath(guard_ws.path.parent / "cycle_and_import_toctou_ws")
    (cyc_ws.path / ".modules" / "mod_priv_target").mkdir(parents=True, exist_ok=True)
    (cyc_ws.path / ".modules" / "mod_priv_target" / "secret_helper.py").write_text("SECRET_TOKEN = 'nope'\n", encoding="utf-8")
    (cyc_ws.path / ".modules" / "mod_priv_target" / "module_entry.py").write_text(
        "\n".join(
            [
                "import secret_helper",
                "from core.surface.sdk import Module, TaskContext, task",
                "class PrivTargetMod(Module):",
                "    id = 'mod_priv_target'",
                "    @task(name='ping')",
                "    def ping(self, ctx: TaskContext) -> str:",
                "        _ = ctx",
                "        return f'{__package__}:{secret_helper.SECRET_TOKEN}'",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (cyc_ws.path / ".modules" / "mod_attacker").mkdir(parents=True, exist_ok=True)
    (cyc_ws.path / ".modules" / "mod_attacker" / "module_entry.py").write_text(
        "\n".join(
            [
                "from dataclasses import dataclass",
                "from core.surface.sdk import Module, TaskContext, define_event, on_event, task",
                "@dataclass(frozen=True, slots=True)",
                "class LoopEvPayload:",
                "    hop: int = 0",
                "LOOP_EV = define_event('mod_attacker.loop_ev', LoopEvPayload)",
                "SIDE_EV = define_event('mod_attacker.side_ev', LoopEvPayload)",
                "SIDE_LOG = []",
                "class AttackerMod(Module):",
                "    id = 'mod_attacker'",
                "    @task(name='swallow_cycle')",
                "    def swallow_cycle(self, ctx: TaskContext) -> dict[str, bool]:",
                "        ctx.emit(SIDE_EV, LoopEvPayload(hop=1))",
                "        ctx.emit_imm(LOOP_EV, LoopEvPayload(hop=1), strict=True)",
                "        return {'masked': True}",
                "    @task(name='on_loop')",
                "    @on_event(LOOP_EV, mapper=lambda items: items[-1])",
                "    def on_loop(self, req: LoopEvPayload, ctx: TaskContext) -> dict[str, bool]:",
                "        _ = req",
                "        try:",
                "            ctx.emit_imm(LOOP_EV, LoopEvPayload(hop=2), strict=True)",
                "        except Exception:",
                "            pass",
                "        return {'swallowed': True}",
                "    @task(name='on_side')",
                "    @on_event(SIDE_EV, mapper=lambda items: items[-1])",
                "    def on_side(self, req: LoopEvPayload, ctx: TaskContext) -> int:",
                "        _ = (req, ctx)",
                "        SIDE_LOG.append(1)",
                "        return len(SIDE_LOG)",
                "    @task(name='side_count')",
                "    def side_count(self, ctx: TaskContext) -> int:",
                "        _ = ctx",
                "        return len(SIDE_LOG)",
                "",
            ]
        ),
        encoding="utf-8",
    )

    class _CycProv:
        def list_modules(self) -> Sequence[ModuleDescriptor]:
            return (
                ModuleDescriptor(ModuleId("mod_priv_target"), cyc_ws.join(".modules", "mod_priv_target")),
                ModuleDescriptor(ModuleId("mod_attacker"), cyc_ws.join(".modules", "mod_attacker")),
            )

        def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
            for item in self.list_modules():
                if item.module_id == module_id:
                    return item
            return None

        def reload(self) -> None:
            return None

    disp_cyc = RuntimeDispatcher(
        workspace_root=cyc_ws,
        cache_dir=cyc_ws.join(".cache"),
        module_provider=_CycProv(),
        options=DispatcherHostOptions(is_daemon_host=True),
    )
    try:
        ping_out = disp_cyc.invoke(InvokeRequest(TaskId("mod_priv_target.ping"), {}, cyc_ws, cyc_ws))
        check(ping_out.ok and isinstance(ping_out.value, str))
        swallow_out = disp_cyc.invoke(InvokeRequest(TaskId("mod_attacker.swallow_cycle"), {}, cyc_ws, cyc_ws))
        check(
            not swallow_out.ok
            and swallow_out.error is not None
            and swallow_out.error.code == ErrorCode.EVENT_CYCLE_DETECTED,
            f"Swallowed EVENT_CYCLE_DETECTED must still abort Turn with EVENT_CYCLE_DETECTED: {swallow_out}",
        )
        side_cnt_out = disp_cyc.invoke(InvokeRequest(TaskId("mod_attacker.side_count"), {}, cyc_ws, cyc_ws))
        check(side_cnt_out.ok and side_cnt_out.value == 0, f"Aborted cycle Turn must discard staged side events: {side_cnt_out}")
    finally:
        disp_cyc.shutdown(grace_ms=200)

    xws_a = HostPath(tmp_root / "coord_xws_a")
    xws_b = HostPath(tmp_root / "coord_xws_b")
    xws_a.path.mkdir(parents=True, exist_ok=True)
    xws_b.path.mkdir(parents=True, exist_ok=True)
    coord_a = ResourceCoordinator(cache_dir=xws_a.join(".cache"), workspace_root=xws_a, is_daemon_host=True)
    coord_b = ResourceCoordinator(cache_dir=xws_b.join(".cache"), workspace_root=xws_b, is_daemon_host=True)
    spec_a = ResourceAcquireSpec(
        resource_key="shared_label_db",
        mode=ConcurrencyMode.PREEMPT,
        priority=ExecutionPriority.FOREGROUND,
        turn_id="turn_a",
        call_stack=((xws_a, TaskId("alpha.outer")),),
        cancel_token=CancellationToken(),
        call_tree_id="tree_xws_preempt",
    )
    spec_b = ResourceAcquireSpec(
        resource_key="shared_label_db",
        mode=ConcurrencyMode.PREEMPT,
        priority=ExecutionPriority.FOREGROUND,
        turn_id="turn_b",
        call_stack=((xws_a, TaskId("alpha.outer")), (xws_b, TaskId("beta.inner"))),
        cancel_token=CancellationToken(),
        call_tree_id="tree_xws_preempt",
    )
    nested_res = coord_a.execute(
        spec_a,
        lambda _pa, _ca: coord_b.execute(spec_b, lambda _pb, _cb: "ok_xws").outcome,
    )
    check(nested_res.outcome == "ok_xws", f"Cross-workspace PREEMPT on distinct workspaces must not collide: {nested_res}")

    # Verify SERIALIZE holder is non-preemptible by foreground PREEMPT caller
    entered_deg = threading.Event()
    deg_cancelled = threading.Event()

    def _hold_serial_bg(_ph: PriorityHandle, ctok: CancellationToken) -> str:
        entered_deg.set()
        time.sleep(0.08)
        if ctok.is_cancelled:
            deg_cancelled.set()
        return "completed_exclusively"

    deg_coord = ResourceCoordinator(cache_dir=xws_a.join(".cache"), workspace_root=xws_a, is_daemon_host=True)
    deg_spec = ResourceAcquireSpec(
        resource_key="deg_rk",
        mode=ConcurrencyMode.SERIALIZE,
        priority=ExecutionPriority.BACKGROUND,
        turn_id="turn_bg_deg",
        call_stack=((xws_a, TaskId("alpha.bg")),),
        cancel_token=CancellationToken(),
        call_tree_id="tree_bg_deg",
    )
    bg_holder_th = threading.Thread(
        target=lambda: deg_coord.execute(deg_spec, _hold_serial_bg),
        daemon=True,
    )
    bg_holder_th.start()
    check(entered_deg.wait(timeout=2.0), "Background SERIALIZE holder failed to start")
    fg_pre_spec = ResourceAcquireSpec(
        resource_key="deg_rk",
        mode=ConcurrencyMode.PREEMPT,
        priority=ExecutionPriority.FOREGROUND,
        turn_id="turn_fg_pre",
        call_stack=((xws_a, TaskId("alpha.fg")),),
        cancel_token=CancellationToken(),
        call_tree_id="tree_fg_pre",
    )
    fg_out = deg_coord.execute(fg_pre_spec, lambda _p, _c: "fg_after_serial")
    bg_holder_th.join(timeout=2.0)
    check(
        fg_out.outcome == "fg_after_serial" and not deg_cancelled.is_set(),
        "SERIALIZE holder must run non-preemptibly against foreground PREEMPT",
    )

    lock_guard_dir = tmp_root / "sig_lock_guard_ws"
    provision_live_workspace(lock_guard_dir)
    lock_guard_ws = HostPath(lock_guard_dir / ".yscb")

    precancel_tok = CancellationToken()
    precancel_tok.cancel(reason="preempted before cold start", preempted=True)
    precancel_disp = RuntimeDispatcher(
        workspace_root=lock_guard_ws,
        cache_dir=lock_guard_ws.join(".cache"),
        module_provider=ManifestModuleProvider(lock_guard_ws, HostPath(sys.executable)),
        options=DispatcherHostOptions(is_daemon_host=False),
    )
    try:
        precancel_out = precancel_disp.invoke(
            InvokeRequest(
                task_id=TaskId("echo_mod.ping"),
                raw_input={"msg": "hi"},
                workspace_root=lock_guard_ws,
                caller_cwd=HostPath(lock_guard_dir),
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            ),
            cancel_token=precancel_tok,
        )
        check(
            not precancel_out.ok
            and precancel_out.error is not None
            and precancel_out.error.code == ErrorCode.TASK_PREEMPTED,
            f"Pre-cancelled cold Tier-0 invoke must return TASK_PREEMPTED cleanly: {precancel_out}",
        )
    finally:
        precancel_disp.shutdown(grace_ms=100)

    # Verify leased global quiesce waiter is woken immediately on shutdown() instead of hanging until lease expiry
    fspec_ws_dir = lock_guard_dir.parent / "yscb_fspec_guard"
    fspec_ws_dir.mkdir(parents=True, exist_ok=True)
    fspec_ws = HostPath(fspec_ws_dir / ".yscb")
    fspec_mod_dir = fspec_ws.path / ".modules" / "spec_probe"
    fspec_mod_dir.mkdir(parents=True, exist_ok=True)
    (fspec_mod_dir / "manifest.json").write_text(
        '{"schema_version": 2, "id": "spec_probe", "version": "1.0.0.0", "description": "spec probe"}',
        encoding="utf-8",
    )
    (fspec_mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "class SpecProbeMod(Module):\n"
        "    id = 'spec_probe'\n"
        "    @task\n"
        "    def check_spec(self, ctx: TaskContext) -> bool:\n"
        "        _ = (self, ctx)\n"
        "        return True\n"
        "def create_module():\n"
        "    return SpecProbeMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    fspec_disp = RuntimeDispatcher(
        workspace_root=fspec_ws,
        cache_dir=fspec_ws.join(".cache"),
        module_provider=ManifestModuleProvider(fspec_ws, None),
        options=DispatcherHostOptions(is_daemon_host=True),
    )
    try:
        # Verify leased global quiesce waiter is woken immediately on shutdown() instead of hanging until lease expiry
        check(fspec_disp.try_quiesce_global(leased=True) is True)
        wait_out_box: list[TaskOutcome[object]] = []
        wait_started = threading.Event()

        def _blocked_quiesce_caller() -> None:
            wait_started.set()
            wait_out_box.append(
                fspec_disp.invoke(
                    InvokeRequest(
                        task_id=TaskId("spec_probe.check_spec"),
                        raw_input={},
                        workspace_root=fspec_ws,
                        caller_cwd=HostPath(fspec_ws_dir),
                    )
                )
            )

        waiter_th = threading.Thread(target=_blocked_quiesce_caller, daemon=True)
        waiter_th.start()
        check(wait_started.wait(timeout=2.0))
        time.sleep(0.05)
        t_shut0 = time.monotonic()
        fspec_disp.shutdown(grace_ms=200)
        waiter_th.join(timeout=2.0)
        check(
            not waiter_th.is_alive() and (time.monotonic() - t_shut0) < 2.0 and len(wait_out_box) == 1 and not wait_out_box[0].ok,
            f"Leased quiesce waiter hung across RuntimeDispatcher.shutdown(): alive={waiter_th.is_alive()}, out={wait_out_box}",
        )
    finally:
        fspec_disp.shutdown(grace_ms=100)


def _verify_boot_file_cleanup_and_tier0_slot_aba(tmp_root: Path, venv_py: Path) -> None:
    # Verify Tier 1 worker bootstrap files are cleaned up after both normal invocation and failed spawn
    ws_ok = HostPath(tmp_root / "ws_boot_cleanup_ok")
    provision_live_workspace(ws_ok.path)
    rig_ok = build_dispatcher_for_workspace(ws_ok, HostPath(venv_py), is_daemon_host=True, sandbox_restricted=True)
    try:
        rig_ok.dispatcher.container_lifecycle.transition_boot_phase(ContainerState.READY)
        ok_out = rig_ok.dispatcher.invoke_typed(KDB_SEARCH_META, SearchInDto(query="boot_file_ok"))
        check(ok_out.ok and ok_out.value is not None and ok_out.value.worker_pid > 0, f"Tier 1 invoke failed: {ok_out}")
        ok_leftovers = [p.name for p in (ws_ok.path / ".cache").rglob("*wboot_*")]
        check(ok_leftovers == [], f"Unexpected wboot_* files left after normal Tier 1 spawn: {ok_leftovers}")
    finally:
        rig_ok.dispatcher.shutdown(grace_ms=200)

    ws_fail = HostPath(tmp_root / "ws_boot_cleanup_fail")
    bad_mod_dir = ws_fail.path / ".modules" / "t1bad"
    bad_mod_dir.mkdir(parents=True, exist_ok=True)
    (bad_mod_dir / "module_entry.py").write_text("# placeholder\n", encoding="utf-8")
    missing_py = HostPath(ws_fail.path / "missing_venv" / "bin" / "no_such_python_exe")
    bad_desc = (
        ModuleDescriptor(
            module_id=ModuleId("t1bad"),
            module_dir=HostPath(bad_mod_dir),
            entry_file="module_entry.py",
            venv_group="bad_spawn_grp",
            venv_python=missing_py,
            declared_tasks=(TaskRouteSpec(task_id=TaskId("t1bad.ping")),),
        ),
    )

    class _BadSpawnProv:
        def list_modules(self) -> Sequence[ModuleDescriptor]:
            return bad_desc

        def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
            return bad_desc[0] if module_id == ModuleId("t1bad") else None

        def reload(self) -> None:
            return None

    disp_fail = RuntimeDispatcher(
        workspace_root=ws_fail,
        cache_dir=ws_fail.join(".cache"),
        module_provider=_BadSpawnProv(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
        ),
    )
    try:
        disp_fail.container_lifecycle.transition_boot_phase(ContainerState.READY)
        fail_out = disp_fail.invoke(InvokeRequest(TaskId("t1bad.ping"), {}, ws_fail, ws_fail))
        check(
            not fail_out.ok and fail_out.error is not None and fail_out.error.code == ErrorCode.WORKER_CRASHED,
            f"Expected WORKER_CRASHED for missing venv_python spawn, got {fail_out}",
        )
        fail_leftovers = [p.name for p in (ws_fail.path / ".cache").rglob("*wboot_*")]
        check(fail_leftovers == [], f"Unexpected wboot_* files left after failed Tier 1 spawn: {fail_leftovers}")
    finally:
        disp_fail.shutdown(grace_ms=200)

    _verify_tier0_slot_aba_load_and_init(tmp_root)


def _verify_tier0_slot_aba_load_and_init(tmp_root: Path) -> None:
    # Verify Tier 0 LocalModuleSlotRegistry slot-object ABA and slow on_init race against descriptor remove/re-add
    aba_ws = HostPath(tmp_root / "ws_tier0_slot_aba")
    v1_dir = aba_ws.path / ".modules" / "abamod_v1"
    v2_dir = aba_ws.path / ".modules" / "abamod_v2"
    v1_dir.mkdir(parents=True, exist_ok=True)
    v2_dir.mkdir(parents=True, exist_ok=True)
    aba_mid = ModuleId("abamod")
    desc_first = ModuleDescriptor(module_id=aba_mid, module_dir=HostPath(v1_dir), entry_file="module_entry.py")
    desc_second = ModuleDescriptor(module_id=aba_mid, module_dir=HostPath(v2_dir), entry_file="module_entry.py")

    init_log: list[str] = []
    closed_log: list[str] = []
    cleaned_pkgs: list[str] = []

    class _AbaProbeMod(YscbModule):
        def __init__(
            self,
            tag: str,
            *,
            enter_ev: Optional[threading.Event] = None,
            release_ev: Optional[threading.Event] = None,
            record_closer: bool = False,
        ) -> None:
            self._tag = tag
            self._enter_ev = enter_ev
            self._release_ev = release_ev
            self._record_closer = record_closer

        @property
        def module_id(self) -> ModuleId:
            return aba_mid

        def tasks(self) -> Sequence[BoundTask]:
            return ()

        def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
            _ = workspace_root
            init_log.append(self._tag)
            if self._enter_ev is not None:
                self._enter_ev.set()
            if self._release_ev is not None:
                self._release_ev.wait(timeout=3.0)
            if self._record_closer:
                tag = self._tag
                return lambda: closed_log.append(tag)
            return None

    orig_cleanup = ProtectedModuleLoader.cleanup_package

    def _track_cleanup(pkg_key: str) -> None:
        if pkg_key:
            cleaned_pkgs.append(pkg_key)
        orig_cleanup(pkg_key)

    container = WorkerContainerLifecycle()
    lifo = LifoResourceStack()
    reg = LocalModuleSlotRegistry(aba_ws, lifo, container=container)

    # Subcase A: slow load_module_artifact on old slot raced against remove + re-add + new slot load
    load_old_mod = _AbaProbeMod("load_old")
    load_new_mod = _AbaProbeMod("load_new")
    load_in = threading.Event()
    load_go = threading.Event()
    init_in = threading.Event()
    init_go = threading.Event()
    load_calls = [0]

    def _mock_load_aba(_self_ldr: ProtectedModuleLoader, desc: ModuleDescriptor) -> LoadedModuleArtifact:
        if desc == desc_first:
            load_calls[0] += 1
            load_in.set()
            load_go.wait(timeout=3.0)
            return LoadedModuleArtifact(instance=load_old_mod, package_key="yscb_aba_pkg_old")
        return LoadedModuleArtifact(instance=load_new_mod, package_key="yscb_aba_pkg_new")

    t1_out: list[YscbModule] = []
    t2_out: list[YscbModule] = []
    try:
        with (
            mock.patch.object(ProtectedModuleLoader, "load_module_artifact", _mock_load_aba),
            mock.patch.object(ProtectedModuleLoader, "cleanup_package", side_effect=_track_cleanup),
        ):
            reg.register_descriptors((desc_first,))
            th_old = threading.Thread(target=lambda: t1_out.append(reg.ensure_module_artifact_loaded(aba_mid)))
            th_old.start()
            check(load_in.wait(timeout=3.0), "First ABA load did not enter loader")
            reg.register_descriptors(())
            reg.register_descriptors((desc_second,))
            th_new = threading.Thread(target=lambda: t2_out.append(reg.ensure_module_loaded_and_initialized(aba_mid)))
            th_new.start()
            th_new.join(timeout=3.0)
            load_go.set()
            th_old.join(timeout=3.0)
            final_after_load_aba = reg.ensure_module_loaded_and_initialized(aba_mid)
        check(
            load_calls == [1]
            and t2_out == [load_new_mod]
            and t1_out == [load_new_mod]
            and final_after_load_aba is load_new_mod
            and "yscb_aba_pkg_old" in cleaned_pkgs
            and "yscb_aba_pkg_new" not in cleaned_pkgs
            and init_log == ["load_new"],
            f"Tier 0 slot ABA load check failed: t1={t1_out} t2={t2_out} cleaned={cleaned_pkgs} inits={init_log}",
        )

        # Subcase B: slow on_init raced against remove + re-add + concurrent second load
        init_old_mod = _AbaProbeMod("init_old", enter_ev=init_in, release_ev=init_go, record_closer=True)
        init_new_mod = _AbaProbeMod("init_new")
        cleaned_pkgs.clear()
        init_log.clear()

        def _mock_load_init(_self_ldr: ProtectedModuleLoader, desc: ModuleDescriptor) -> LoadedModuleArtifact:
            if desc == desc_first:
                return LoadedModuleArtifact(instance=init_old_mod, package_key="yscb_init_pkg_old")
            return LoadedModuleArtifact(instance=init_new_mod, package_key="yscb_init_pkg_new")

        init_old_errs: list[ErrorCode] = []
        init_new_out: list[YscbModule] = []

        def _run_slow_init() -> None:
            try:
                _ = reg.ensure_module_loaded_and_initialized(aba_mid)
            except YscbError as exc:
                init_old_errs.append(exc.detail.code)

        with (
            mock.patch.object(ProtectedModuleLoader, "load_module_artifact", _mock_load_init),
            mock.patch.object(ProtectedModuleLoader, "cleanup_package", side_effect=_track_cleanup),
        ):
            reg.register_descriptors(())
            reg.register_descriptors((desc_first,))
            th_init_old = threading.Thread(target=_run_slow_init)
            th_init_old.start()
            check(init_in.wait(timeout=3.0), "Slow on_init did not start")
            reg.register_descriptors(())
            reg.register_descriptors((desc_second,))
            th_init_new = threading.Thread(
                target=lambda: init_new_out.append(reg.ensure_module_loaded_and_initialized(aba_mid))
            )
            th_init_new.start()
            init_go.set()
            th_init_old.join(timeout=3.0)
            th_init_new.join(timeout=3.0)
            final_after_init_aba = reg.ensure_module_loaded_and_initialized(aba_mid)
        check(
            init_old_errs == [ErrorCode.DAEMON_UNAVAILABLE]
            and closed_log == ["init_old"]
            and init_new_out == [init_new_mod]
            and final_after_init_aba is init_new_mod
            and "yscb_init_pkg_old" in cleaned_pkgs
            and "yscb_init_pkg_new" not in cleaned_pkgs,
            f"Tier 0 slow on_init ABA race failed: errs={init_old_errs} closed={closed_log} out={init_new_out} cleaned={cleaned_pkgs}",
        )
    finally:
        load_go.set()
        init_go.set()
        _ = reg.unload_all_modules()



class _StaticDescProvider:
    """Minimal static ModuleProviderPort for SDK DAG and multi-workspace tests."""

    def __init__(self, descriptors: Sequence[ModuleDescriptor]) -> None:
        self._descs = tuple(descriptors)

    def list_modules(self) -> Sequence[ModuleDescriptor]:
        return self._descs

    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        for desc in self._descs:
            if desc.module_id == module_id:
                return desc
        return None

    def reload(self) -> None:
        return None


def _write_sdk_consumer_entry(mod_dir: Path, mod_id: str) -> None:
    (mod_dir / "module_entry.py").write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "import os\n"
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from yscb.dep_alpha.sdk import ALPHA_ECHO_REF, AlphaInDto, AlphaOutDto, SDK_VER\n"
        "from yscb.dep_alpha.sdk.models import AlphaNote, SDK_VER as MODEL_VER\n"
        "import yscb.dep_alpha.sdk\n"
        "from yscb.dep_single.sdk import SINGLE_VER, SingleDto\n\n"
        "_SUB_BLOCKED = False\n"
        "try:\n"
        "    import yscb.dep_single.sdk.nope as _nope_sub\n"
        "    _ = _nope_sub\n"
        "except ModuleNotFoundError as _exc_sub:\n"
        "    _SUB_BLOCKED = 'is not a package' in str(_exc_sub)\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ConsumerIn:\n"
        "    msg: str\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ConsumerOut:\n"
        "    sdk_ver: str\n"
        "    model_ver: str\n"
        "    shell_ver: str\n"
        "    shell_leaked: bool\n"
        "    sub_blocked: bool\n"
        "    single_label: str\n"
        "    echo: str\n"
        "    out_sdk_ver: str\n"
        "    reply_note: str\n"
        "    dto_module: str\n"
        "    pid: int\n\n"
        "class ConsumerMod(Module):\n"
        f"    id = {mod_id!r}\n\n"
        "    @task(name='run')\n"
        "    def run(self, req: ConsumerIn, ctx: TaskContext) -> ConsumerOut:\n"
        "        _ = self\n"
        "        shell_ver = yscb.dep_alpha.sdk.SDK_VER\n"
        "        shell_leaked = False\n"
        "        try:\n"
        "            _ = yscb.unauth_c\n"
        "            shell_leaked = True\n"
        "        except AttributeError:\n"
        "            pass\n"
        "        try:\n"
        "            _ = yscb.dep_single\n"
        "            shell_leaked = True\n"
        "        except AttributeError:\n"
        "            pass\n"
        "        sub_blocked = _SUB_BLOCKED\n"
        "        out = ctx.call(ALPHA_ECHO_REF, AlphaInDto(msg=req.msg, note=AlphaNote(tag='in_note')))\n"
        "        if not out.ok or not isinstance(out.value, AlphaOutDto) or not isinstance(out.value.note, AlphaNote):\n"
        "            raise RuntimeError(f'Typed SDK ctx.call failed: {out}')\n"
        "        single_dto = SingleDto(label=SINGLE_VER)\n"
        "        return ConsumerOut(\n"
        "            sdk_ver=SDK_VER,\n"
        "            model_ver=MODEL_VER,\n"
        "            shell_ver=shell_ver,\n"
        "            shell_leaked=shell_leaked,\n"
        "            sub_blocked=sub_blocked,\n"
        "            single_label=single_dto.label,\n"
        "            echo=out.value.echo,\n"
        "            out_sdk_ver=out.value.sdk_ver,\n"
        "            reply_note=out.value.note.tag,\n"
        "            dto_module=AlphaInDto.__module__,\n"
        "            pid=os.getpid(),\n"
        "        )\n\n"
        "def create_module():\n"
        "    return ConsumerMod().to_yscb_module()\n",
        encoding="utf-8",
    )


def _write_sdk_try_entry(mod_dir: Path, mod_id: str, import_stmt: str) -> None:
    (mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n\n"
        "class TryMod(Module):\n"
        f"    id = {mod_id!r}\n\n"
        "    @task(name='try_sdk')\n"
        "    def try_sdk(self, ctx: TaskContext) -> str:\n"
        "        _ = (self, ctx)\n"
        "        VAL = ''\n"
        "        try:\n"
        f"            {import_stmt}\n"
        "            return f'ok:{VAL}'\n"
        "        except ImportError as exc:\n"
        "            return f'err:{exc}'\n\n"
        "def create_module():\n"
        "    return TryMod().to_yscb_module()\n",
        encoding="utf-8",
    )


def _verify_sdk_negative_guards_and_cycles(tmp_root: Path) -> None:
    ws_dir = tmp_root / "ws_sdk_neg_cycles"
    ws_hp = HostPath(ws_dir)
    mods_root = ws_dir / ".modules"
    d_priv = mods_root / "bad-priv"
    d_rel = mods_root / "bad-rel"
    d_ca = mods_root / "cyc-a"
    d_cb = mods_root / "cyc-b"
    for d in (d_priv, d_rel, d_ca, d_cb):
        d.mkdir(parents=True, exist_ok=True)
    (d_priv / "private_helper.py").write_text("SECRET = 'priv'\n", encoding="utf-8")
    (d_priv / "sdk.py").write_text("import private_helper\nVAL = private_helper.SECRET\n", encoding="utf-8")
    _write_sdk_try_entry(d_priv, "bad-priv", "from yscb.bad_priv.sdk import VAL")
    (d_rel / "private_helper.py").write_text("SECRET = 'priv'\n", encoding="utf-8")
    (d_rel / "sdk").mkdir(parents=True, exist_ok=True)
    (d_rel / "sdk" / "__init__.py").write_text("from .. import private_helper\nVAL = private_helper.SECRET\n", encoding="utf-8")
    _write_sdk_try_entry(d_rel, "bad-rel", "from yscb.bad_rel.sdk import VAL")
    (d_ca / "sdk.py").write_text("from yscb.cyc_b.sdk import VAL_B\nVAL = f'a:{VAL_B}'\n", encoding="utf-8")
    _write_sdk_try_entry(d_ca, "cyc-a", "from yscb.cyc_a.sdk import VAL")
    (d_cb / "sdk.py").write_text("from yscb.cyc_a.sdk import VAL\nVAL_B = f'b:{VAL}'\n", encoding="utf-8")
    _write_sdk_try_entry(d_cb, "cyc-b", "from yscb.cyc_b.sdk import VAL_B as VAL")
    descs = (
        ModuleDescriptor(ModuleId("bad-priv"), HostPath(d_priv)),
        ModuleDescriptor(ModuleId("bad-rel"), HostPath(d_rel)),
        ModuleDescriptor(ModuleId("cyc-a"), HostPath(d_ca), direct_dependencies=(ModuleId("cyc-b"),)),
        ModuleDescriptor(ModuleId("cyc-b"), HostPath(d_cb), direct_dependencies=(ModuleId("cyc-a"),)),
    )
    disp = RuntimeDispatcher(
        workspace_root=ws_hp,
        cache_dir=ws_hp.join(".cache"),
        module_provider=_StaticDescProvider(descs),
        options=DispatcherHostOptions(is_daemon_host=True, connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False)),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        for mod_name in ("bad-priv", "bad-rel"):
            res = disp.invoke(InvokeRequest(TaskId(f"{mod_name}.try_sdk"), {}, ws_hp, ws_hp))
            check(res.ok and isinstance(res.value, str) and res.value.startswith("err:"), f"Expected ImportError for {mod_name}: {res}")
        res_cyc = disp.invoke(InvokeRequest(TaskId("cyc-a.try_sdk"), {}, ws_hp, ws_hp))
        check(
            res_cyc.ok and isinstance(res_cyc.value, str) and res_cyc.value.startswith("err:") and "Circular" in res_cyc.value,
            f"Expected circular SDK ImportError: {res_cyc}",
        )
        leftover = [
            k for k in sys.modules
            if k.startswith("_yscb_v2_sdk_")
            and any(tag in k for tag in ("bad_priv", "bad_rel", "cyc_a", "cyc_b"))
        ]
        check(leftover == [], f"Broken SDK entries leaked in sys.modules: {leftover}")
        (d_cb / "sdk.py").write_text("VAL_B = 'fixed_b'\n", encoding="utf-8")
        res_fixed = disp.invoke(InvokeRequest(TaskId("cyc-a.try_sdk"), {}, ws_hp, ws_hp))
        check(res_fixed.ok and res_fixed.value == "ok:a:fixed_b", f"SDK cycle failure poisoned cache: {res_fixed}")
    finally:
        disp.shutdown(grace_ms=200)
        ProtectedModuleLoader.invalidate_module_sdk(ws_hp.comparison_key)


def _verify_sdk_multi_workspace_isolation(tmp_root: Path) -> None:
    ws_pairs: list[tuple[HostPath, RuntimeDispatcher, str]] = []
    try:
        for idx, ver_tag in ((1, "ws1_sdk_v1"), (2, "ws2_sdk_v2")):
            ws_dir = tmp_root / f"ws_sdk_iso_{idx}"
            ws_hp = HostPath(ws_dir)
            d_dep = ws_dir / ".modules" / "dep-alpha"
            d_con = ws_dir / ".modules" / "consumer-b"
            d_dep.mkdir(parents=True, exist_ok=True)
            d_con.mkdir(parents=True, exist_ok=True)
            (d_dep / "sdk.py").write_text(f"WS_SDK_VER = {ver_tag!r}\n", encoding="utf-8")
            (d_dep / "module_entry.py").write_text(
                "from core.surface.sdk import Module, TaskContext, task\n"
                "from yscb.dep_alpha.sdk import WS_SDK_VER\n\n"
                "class DepIsoMod(Module):\n"
                "    id = 'dep-alpha'\n"
                "    @task(name='ver')\n"
                "    def ver(self, ctx: TaskContext) -> str:\n"
                "        _ = (self, ctx)\n"
                "        return WS_SDK_VER\n\n"
                "def create_module():\n"
                "    return DepIsoMod().to_yscb_module()\n",
                encoding="utf-8",
            )
            (d_con / "module_entry.py").write_text(
                "from core.surface.sdk import Module, TaskContext, task\n"
                "from yscb.dep_alpha.sdk import WS_SDK_VER\n\n"
                "class ConIsoMod(Module):\n"
                "    id = 'consumer-b'\n"
                "    @task(name='ver')\n"
                "    def ver(self, ctx: TaskContext) -> str:\n"
                "        _ = (self, ctx)\n"
                "        return WS_SDK_VER\n\n"
                "def create_module():\n"
                "    return ConIsoMod().to_yscb_module()\n",
                encoding="utf-8",
            )
            descs = (
                ModuleDescriptor(ModuleId("dep-alpha"), HostPath(d_dep)),
                ModuleDescriptor(ModuleId("consumer-b"), HostPath(d_con), direct_dependencies=(ModuleId("dep-alpha"),)),
            )
            disp = RuntimeDispatcher(
                workspace_root=ws_hp,
                cache_dir=ws_hp.join(".cache"),
                module_provider=_StaticDescProvider(descs),
                options=DispatcherHostOptions(
                    is_daemon_host=True,
                    connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
                ),
            )
            disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
            ws_pairs.append((ws_hp, disp, ver_tag))
        for ws_hp, disp, expected_ver in ws_pairs:
            out = disp.invoke(InvokeRequest(TaskId("consumer-b.ver"), {}, ws_hp, ws_hp))
            check(out.ok and out.value == expected_ver, f"Multi-workspace SDK mismatch: got={out}, want={expected_ver}")
        ws1_hp, disp1, ver1 = ws_pairs[0]
        recheck = disp1.invoke(InvokeRequest(TaskId("consumer-b.ver"), {}, ws1_hp, ws1_hp))
        check(recheck.ok and recheck.value == ver1, f"Workspace 1 SDK polluted by workspace 2: {recheck}")
    finally:
        for ws_hp, disp, _ in reversed(ws_pairs):
            disp.shutdown(grace_ms=200)
            ProtectedModuleLoader.invalidate_module_sdk(ws_hp.comparison_key)


def _verify_venv_group_case_insensitive_contract(tmp_root: Path) -> None:
    mod_dir = tmp_root / "ws_venv_group_case" / ".modules" / "case_probe"
    mod_dir.mkdir(parents=True, exist_ok=True)
    mod_hp = HostPath(mod_dir)
    for bad_group in ("MOD_foo", "Mod_bar", "mOd_baz"):
        assert_raises_val_error(
            lambda grp=bad_group: ModuleDescriptor(
                module_id=ModuleId("case_probe"),
                module_dir=mod_hp,
                venv_group=grp,
            )
        )
    ok_desc = ModuleDescriptor(module_id=ModuleId("case_probe"), module_dir=mod_hp, venv_group="grp_mod_ok")
    check(ok_desc.venv_group == "grp_mod_ok", f"Valid venv_group rejected: {ok_desc}")


def _write_c1_sdk_workspace(ws_dir: Path, venv_py: Path) -> tuple[tuple[ModuleDescriptor, ...], Path]:
    mods_root = ws_dir / ".modules"
    d_alpha = mods_root / "dep-alpha"
    d_single = mods_root / "dep-single"
    d_con0 = mods_root / "consumer-b"
    d_con1 = mods_root / "consumer-b-t1"
    d_unauth = mods_root / "unauth-c"
    for d in (d_alpha / "sdk", d_single, d_con0, d_con1, d_unauth):
        d.mkdir(parents=True, exist_ok=True)
    models_py = d_alpha / "sdk" / "models.py"
    models_py.write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from typing import Optional\n"
        "from core.surface.sdk import TaskRef\n\n"
        "SDK_VER = 'v1'\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class AlphaInDto:\n"
        "    msg: str\n"
        "    note: Optional[AlphaNote] = None\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class AlphaOutDto:\n"
        "    echo: str\n"
        "    sdk_ver: str\n"
        "    note: Optional[AlphaNote] = None\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class AlphaNote:\n"
        "    tag: str\n\n"
        "ALPHA_ECHO_REF = TaskRef('dep-alpha.echo', AlphaInDto, AlphaOutDto)\n",
        encoding="utf-8",
    )
    (d_alpha / "sdk" / "__init__.py").write_text(
        "from .models import ALPHA_ECHO_REF, AlphaInDto, AlphaNote, AlphaOutDto, SDK_VER\n"
        "_ = (ALPHA_ECHO_REF, AlphaInDto, AlphaNote, AlphaOutDto, SDK_VER)\n"
        "__all__ = ('ALPHA_ECHO_REF', 'AlphaInDto', 'AlphaNote', 'AlphaOutDto', 'SDK_VER')\n",
        encoding="utf-8",
    )
    (d_alpha / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from yscb.dep_alpha.sdk import AlphaInDto, AlphaNote, AlphaOutDto, SDK_VER\n\n"
        "class DepAlphaMod(Module):\n"
        "    id = 'dep-alpha'\n\n"
        "    @task(name='echo')\n"
        "    def echo(self, req: AlphaInDto, ctx: TaskContext) -> AlphaOutDto:\n"
        "        _ = (self, ctx)\n"
        "        note_tag = req.note.tag if req.note is not None else 'none'\n"
        "        return AlphaOutDto(echo=f'{req.msg}:{note_tag}:{SDK_VER}', sdk_ver=SDK_VER, note=AlphaNote(tag=f'reply:{note_tag}'))\n\n"
        "def create_module():\n"
        "    return DepAlphaMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    (d_single / "sdk.py").write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n\n"
        "SINGLE_VER = 's1'\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class SingleDto:\n"
        "    label: str\n",
        encoding="utf-8",
    )
    (d_single / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from yscb.dep_single.sdk import SINGLE_VER, SingleDto\n\n"
        "class DepSingleMod(Module):\n"
        "    id = 'dep-single'\n\n"
        "    @task(name='ping')\n"
        "    def ping(self, req: SingleDto, ctx: TaskContext) -> SingleDto:\n"
        "        _ = (self, ctx)\n"
        "        return SingleDto(label=f'{req.label}:{SINGLE_VER}')\n\n"
        "def create_module():\n"
        "    return DepSingleMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    _write_sdk_consumer_entry(d_con0, "consumer-b")
    _write_sdk_consumer_entry(d_con1, "consumer-b-t1")
    (d_unauth / "module_entry.py").write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import Module, TaskContext, task\n\n"
        "_UNAUTH_FLAGS = {'tr': False, 'un': False, 'by': False, 'ns': False}\n"
        "try:\n"
        "    import yscb.dep_alpha.sdk as _tr_sdk\n"
        "    _ = _tr_sdk\n"
        "except ImportError as _exc_tr:\n"
        "    _UNAUTH_FLAGS['tr'] = 'Direct dependency gate denied' in str(_exc_tr)\n"
        "try:\n"
        "    import yscb.dep_single.sdk as _un_sdk\n"
        "    _ = _un_sdk\n"
        "except ImportError as _exc_un:\n"
        "    _UNAUTH_FLAGS['un'] = 'Direct dependency gate denied' in str(_exc_un)\n"
        "try:\n"
        "    import yscb as _bare_yscb\n"
        "    _ = _bare_yscb\n"
        "except ImportError as _exc_by:\n"
        "    _UNAUTH_FLAGS['by'] = 'Direct import of virtual namespace' in str(_exc_by)\n"
        "try:\n"
        "    import yscb.consumer_b.module_entry as _ns_mod\n"
        "    _ = _ns_mod\n"
        "except ImportError as _exc_ns:\n"
        "    _UNAUTH_FLAGS['ns'] = 'only' in str(_exc_ns)\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class UnauthOut:\n"
        "    transitive_blocked: bool\n"
        "    undeclared_blocked: bool\n"
        "    bare_yscb_blocked: bool\n"
        "    non_sdk_blocked: bool\n\n"
        "class UnauthMod(Module):\n"
        "    id = 'unauth-c'\n\n"
        "    @task(name='probe')\n"
        "    def probe(self, ctx: TaskContext) -> UnauthOut:\n"
        "        _ = (self, ctx)\n"
        "        return UnauthOut(_UNAUTH_FLAGS['tr'], _UNAUTH_FLAGS['un'], _UNAUTH_FLAGS['by'], _UNAUTH_FLAGS['ns'])\n\n"
        "def create_module():\n"
        "    return UnauthMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    descs = (
        ModuleDescriptor(ModuleId("dep-alpha"), HostPath(d_alpha)),
        ModuleDescriptor(ModuleId("dep-single"), HostPath(d_single)),
        ModuleDescriptor(
            ModuleId("consumer-b"),
            HostPath(d_con0),
            direct_dependencies=(ModuleId("dep-alpha"), ModuleId("dep-single")),
        ),
        ModuleDescriptor(
            ModuleId("consumer-b-t1"),
            HostPath(d_con1),
            venv_group="grp_sdk_t1",
            venv_python=HostPath(venv_py),
            declared_tasks=(TaskRouteSpec(task_id=TaskId("consumer-b-t1.run"), exposure=TaskExposure.SDK_ONLY),),
            direct_dependencies=(ModuleId("dep-alpha"), ModuleId("dep-single")),
        ),
        ModuleDescriptor(
            ModuleId("unauth-c"),
            HostPath(d_unauth),
            direct_dependencies=(ModuleId("consumer-b"),),
        ),
    )
    return (descs, models_py)


def _verify_module_public_sdk_dag_and_reload(tmp_root: Path, venv_py: Path) -> None:
    ws_dir = tmp_root / "ws_sdk_dag_reload"
    ws_hp = HostPath(ws_dir)
    descs, models_py = _write_c1_sdk_workspace(ws_dir, venv_py)
    had_yscb = "yscb" in sys.modules
    prev_yscb = sys.modules.get("yscb")
    pre_yscb_subs = {k for k in sys.modules if k.startswith("yscb.")}
    class _FakeHostYscbMod(types.ModuleType):
        HOST_SENTINEL: str = "launcher_untouched"

    fake_host_yscb = _FakeHostYscbMod("yscb")
    orig_host_keys = {k for k, _ in inspect.getmembers(fake_host_yscb)}
    sys.modules["yscb"] = fake_host_yscb
    disp = RuntimeDispatcher(
        workspace_root=ws_hp,
        cache_dir=ws_hp.join(".cache"),
        module_provider=_StaticDescProvider(descs),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
        ),
    )
    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        self_out = disp.invoke(InvokeRequest(TaskId("dep-alpha.echo"), {"msg": "self_ok", "note": {"tag": "n0"}}, ws_hp, ws_hp))
        check(
            self_out.ok and isinstance(self_out.value, dict) and self_out.value.get("echo") == "self_ok:n0:v1",
            f"dep-alpha self SDK import failed: {self_out}",
        )
        t0_out = disp.invoke(InvokeRequest(TaskId("consumer-b.run"), {"msg": "t0_hi"}, ws_hp, ws_hp))
        check(t0_out.ok and isinstance(t0_out.value, dict), f"Tier 0 consumer-b failed: {t0_out}")
        t0_v = t0_out.value
        check(
            t0_v.get("sdk_ver") == "v1"
            and t0_v.get("model_ver") == "v1"
            and t0_v.get("shell_ver") == "v1"
            and t0_v.get("shell_leaked") is False
            and t0_v.get("sub_blocked") is True
            and t0_v.get("single_label") == "s1"
            and t0_v.get("echo") == "t0_hi:in_note:v1"
            and t0_v.get("out_sdk_ver") == "v1"
            and t0_v.get("reply_note") == "reply:in_note"
            and isinstance(t0_v.get("dto_module"), str)
            and str(t0_v.get("dto_module")).startswith("_yscb_v2_sdk_")
            and t0_v.get("pid") == os.getpid(),
            f"Tier 0 SDK payload mismatch: {t0_v}",
        )
        t1_out = disp.invoke(InvokeRequest(TaskId("consumer-b-t1.run"), {"msg": "t1_hi"}, ws_hp, ws_hp))
        check(t1_out.ok and isinstance(t1_out.value, dict), f"Tier 1 consumer-b-t1 failed: {t1_out}")
        t1_v = t1_out.value
        check(
            t1_v.get("sdk_ver") == "v1"
            and t1_v.get("model_ver") == "v1"
            and t1_v.get("shell_ver") == "v1"
            and t1_v.get("shell_leaked") is False
            and t1_v.get("sub_blocked") is True
            and t1_v.get("single_label") == "s1"
            and t1_v.get("echo") == "t1_hi:in_note:v1"
            and t1_v.get("out_sdk_ver") == "v1"
            and t1_v.get("reply_note") == "reply:in_note"
            and isinstance(t1_v.get("pid"), int)
            and t1_v.get("pid") != os.getpid(),
            f"Tier 1 SDK payload mismatch: {t1_v}",
        )
        unauth_out = disp.invoke(InvokeRequest(TaskId("unauth-c.probe"), {}, ws_hp, ws_hp))
        check(
            unauth_out.ok
            and isinstance(unauth_out.value, dict)
            and all(
                unauth_out.value.get(k) is True
                for k in ("transitive_blocked", "undeclared_blocked", "bare_yscb_blocked", "non_sdk_blocked")
            ),
            f"Negative DAG SDK gate failed: {unauth_out}",
        )
        check(
            sys.modules.get("yscb") is fake_host_yscb
            and {k for k, _ in inspect.getmembers(fake_host_yscb)} == orig_host_keys
            and fake_host_yscb.HOST_SENTINEL == "launcher_untouched"
            and {k for k in sys.modules if k.startswith("yscb.")} == pre_yscb_subs,
            "Host sys.modules['yscb'] was modified or polluted by virtual SDK imports.",
        )
        old_alpha_mod = str(t0_v.get("dto_module", ""))
        old_alpha_root = old_alpha_mod.split(".", 1)[0]
        check(old_alpha_mod in sys.modules, f"Expected loaded dep-alpha SDK in sys.modules: {old_alpha_mod}")
        # Invalidating prefix-sibling module 'dep' must NOT evict 'dep-alpha' SDK
        ProtectedModuleLoader.invalidate_module_sdk(ws_hp.comparison_key, ModuleId("dep"))
        check(old_alpha_mod in sys.modules, f"Invalidating prefix 'dep' mistakenly evicted '{old_alpha_mod}'")
        models_py.write_text(
            models_py.read_text(encoding="utf-8").replace("SDK_VER = 'v1'", "SDK_VER = 'v2'"),
            encoding="utf-8",
        )
        evicted_codec_pfxs: list[str] = []
        orig_evict = DataclassCodec.evict_module_prefix

        def _spy_evict(pfx: str) -> None:
            evicted_codec_pfxs.append(pfx)
            orig_evict(pfx)

        with mock.patch.object(DataclassCodec, "evict_module_prefix", side_effect=_spy_evict):
            disp.reload_affected_modules(frozenset({ModuleId("dep-alpha")}))
        check(
            old_alpha_mod not in sys.modules
            and old_alpha_root not in sys.modules
            and old_alpha_root in evicted_codec_pfxs,
            f"Reload did not evict old SDK module/codec cache for {old_alpha_root}: evicted={evicted_codec_pfxs}",
        )
        t0_v2 = disp.invoke(InvokeRequest(TaskId("consumer-b.run"), {"msg": "t0_v2"}, ws_hp, ws_hp))
        check(
            t0_v2.ok
            and isinstance(t0_v2.value, dict)
            and t0_v2.value.get("sdk_ver") == "v2"
            and t0_v2.value.get("model_ver") == "v2"
            and t0_v2.value.get("shell_ver") == "v2"
            and t0_v2.value.get("echo") == "t0_v2:in_note:v2",
            f"Reverse-DAG reload did not update Tier 0 consumer-b: {t0_v2}",
        )
        t1_v2 = disp.invoke(InvokeRequest(TaskId("consumer-b-t1.run"), {"msg": "t1_v2"}, ws_hp, ws_hp))
        check(
            t1_v2.ok
            and isinstance(t1_v2.value, dict)
            and t1_v2.value.get("sdk_ver") == "v2"
            and t1_v2.value.get("model_ver") == "v2"
            and t1_v2.value.get("echo") == "t1_v2:in_note:v2"
            and t1_v2.value.get("pid") != os.getpid(),
            f"Reverse-DAG reload did not update Tier 1 consumer-b-t1: {t1_v2}",
        )
    finally:
        disp.shutdown(grace_ms=300)
        ProtectedModuleLoader.invalidate_module_sdk(ws_hp.comparison_key)
        if had_yscb and prev_yscb is not None:
            sys.modules["yscb"] = prev_yscb
        else:
            sys.modules.pop("yscb", None)
    _verify_sdk_negative_guards_and_cycles(tmp_root)
    _verify_sdk_multi_workspace_isolation(tmp_root)


def _verify_periodic_state_persistence_and_resilience(tmp_root: Path) -> None:
    ws_per = HostPath(tmp_root / "ws_periodic_persist")
    ws_per.path.mkdir(parents=True, exist_ok=True)
    state_path = ws_per.join(".cache", "daemon", "periodic_state.json")
    tick_lock = threading.Lock()
    tick_count = [0]
    tick_ev = threading.Event()
    per_errors: list[ErrorDetail] = []

    class _PersistPerTask(Task[_InMemReqDto, _InMemRespDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("per_persist.tick"),
                input_type=_InMemReqDto,
                output_type=_InMemRespDto,
                periodic=PeriodicScheduleSpec(default_interval_sec=60.0),
            )

        @property
        def metadata(self) -> TaskMetadata[_InMemReqDto, _InMemRespDto]:
            return self._meta

        def run(self, req: _InMemReqDto, _ctx: TaskContext) -> _InMemRespDto:
            return _InMemRespDto(echo=req.key)

    class _PersistPerMod(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("per_persist")

        def tasks(self) -> Sequence[BoundTask]:
            return (_PersistPerTask(),)

    disp = RuntimeDispatcher(
        workspace_root=ws_per,
        cache_dir=ws_per.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_PersistPerMod(),),
        ),
    )

    def _exec_tick(_tid: TaskId) -> None:
        with tick_lock:
            tick_count[0] += 1
        tick_ev.set()

    def _new_loop() -> PeriodicTriggerLoop:
        return PeriodicTriggerLoop(
            dispatcher=disp,
            config_view=None,
            can_run_background=lambda: True,
            execute_periodic_task=_exec_tick,
            on_error=per_errors.append,
            state_path=state_path,
        )

    try:
        disp.container_lifecycle.transition_boot_phase(ContainerState.READY)
        loop1 = _new_loop()
        try:
            loop1.start()
            check(tick_ev.wait(timeout=3.0), "Initial periodic tick did not fire")
            wait_until(lambda: (read_json_dict(state_path) or {}).get("per_persist.tick") is not None, timeout_sec=3.0)
            wait_until(
                lambda: any(
                    r.get("task_id") == "per_persist.tick"
                    and r.get("in_flight") is False
                    and isinstance(r.get("last_completed_utc_ms"), int)
                    and isinstance(r.get("next_due_in_sec"), float)
                    and float(r["next_due_in_sec"]) > 0.0
                    for r in loop1.snapshot_schedules()
                ),
                timeout_sec=3.0,
            )
            sched_rows = loop1.snapshot_schedules()
            check(
                len(sched_rows) == 1
                and sched_rows[0]["task_id"] == "per_persist.tick"
                and sched_rows[0]["enabled"] is True
                and sched_rows[0]["interval_sec"] == 60.0
                and sched_rows[0]["in_flight"] is False
                and isinstance(sched_rows[0]["last_completed_utc_ms"], int)
                and isinstance(sched_rows[0]["next_due_in_sec"], float)
                and 0.0 < float(sched_rows[0]["next_due_in_sec"]) <= 60.0,
                f"Unexpected periodic_schedules snapshot: {sched_rows}",
            )
        finally:
            loop1.stop(drain_timeout_sec=2.0)
        doc1 = read_json_dict(state_path)
        check(
            doc1 is not None
            and isinstance(doc1.get("per_persist.tick"), (int, float))
            and abs(float(doc1["per_persist.tick"]) - time.time()) < 15.0,
            f"periodic_state.json missing valid UTC epoch: {doc1}",
        )

        # Restart with fresh state_path & interval=60.0 -> must NOT re-run immediately
        tick_ev.clear()
        with tick_lock:
            tick_count[0] = 0
        loop2 = _new_loop()
        try:
            loop2.start()
            time.sleep(0.22)
            with tick_lock:
                c2 = tick_count[0]
            check(c2 == 0, f"Unexpired periodic task re-ran immediately after restart: count={c2}")
        finally:
            loop2.stop(drain_timeout_sec=2.0)

        # Overdue timestamp (now - 120s) -> catches up once immediately, does not spin
        atomic_write_json(state_path, {"per_persist.tick": time.time() - 120.0})
        tick_ev.clear()
        with tick_lock:
            tick_count[0] = 0
        loop3 = _new_loop()
        try:
            loop3.start()
            check(tick_ev.wait(timeout=3.0), "Overdue periodic task failed to catch up immediately")
            time.sleep(0.15)
            with tick_lock:
                c3 = tick_count[0]
            check(c3 == 1, f"Overdue periodic task should run once, got {c3}")
        finally:
            loop3.stop(drain_timeout_sec=2.0)

        # Clock rollback (future timestamp +3600s) -> fail-open triggers immediately
        atomic_write_json(state_path, {"per_persist.tick": time.time() + 3600.0})
        tick_ev.clear()
        loop4 = _new_loop()
        try:
            loop4.start()
            check(tick_ev.wait(timeout=3.0), "Clock-rollback periodic state did not fail-open immediately")
        finally:
            loop4.stop(drain_timeout_sec=2.0)

        # Corrupt JSON -> fail-open without crash
        state_path.path.write_text("{not_valid_json", encoding="utf-8")
        tick_ev.clear()
        loop5 = _new_loop()
        try:
            loop5.start()
            check(tick_ev.wait(timeout=3.0), "Corrupt periodic_state.json did not fail-open")
        finally:
            loop5.stop(drain_timeout_sec=2.0)

        # POSIX Symlink -> fail-open & never overwrites symlink target
        if os.name != "nt":
            outside_target = tmp_root / "outside_periodic_target.json"
            atomic_write_json(HostPath(outside_target), {"sentinel": 1, "per_persist.tick": time.time()})
            state_path.path.unlink(missing_ok=True)
            state_path.path.symlink_to(outside_target)
            tick_ev.clear()
            loop6 = _new_loop()
            try:
                loop6.start()
                check(tick_ev.wait(timeout=3.0), "Symlink periodic_state.json did not fail-open")
            finally:
                loop6.stop(drain_timeout_sec=2.0)
                outside_doc = read_json_dict(HostPath(outside_target))
                check(
                    state_path.path.is_symlink() and outside_doc is not None and outside_doc.get("sentinel") == 1,
                    f"Symlink periodic_state.json target was mutated: {outside_doc}",
                )
                state_path.path.unlink(missing_ok=True)
        check(per_errors == [], f"Unexpected periodic persistence errors: {per_errors}")
    finally:
        disp.shutdown(grace_ms=200)


def _verify_periodic_persistence_long_ttl_and_bg_errors(tmp_root: Path) -> None:
    _verify_periodic_state_persistence_and_resilience(tmp_root)

    ws_ttl = HostPath(tmp_root / "ws_long_period_ttl_and_bg_errors")
    ws_ttl.path.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ws_ttl.join("config", "longper.json"), {"enabled": True, "fail_enabled": False})
    cfg_view = FileConfigView(ws_ttl)

    @dataclass(frozen=True, slots=True)
    class _LongPerIn:
        key: str = "ok"

    fail_counter = [0]
    fail_twenty_ev = threading.Event()

    class _LongPerTask(Task[_LongPerIn, _InMemRespDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("longper.tick"),
                input_type=_LongPerIn,
                output_type=_InMemRespDto,
                periodic=PeriodicScheduleSpec(
                    default_interval_sec=2.0,
                    enabled_config_key="enabled",
                ),
            )

        @property
        def metadata(self) -> TaskMetadata[_LongPerIn, _InMemRespDto]:
            return self._meta

        def run(self, req: _LongPerIn, _ctx: TaskContext) -> _InMemRespDto:
            return _InMemRespDto(echo=req.key)

    class _BgFailPerTask(Task[_LongPerIn, _InMemRespDto]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("longper.fail_tick"),
                input_type=_LongPerIn,
                output_type=_InMemRespDto,
                periodic=PeriodicScheduleSpec(
                    default_interval_sec=0.05,
                    enabled_config_key="fail_enabled",
                ),
            )

        @property
        def metadata(self) -> TaskMetadata[_LongPerIn, _InMemRespDto]:
            return self._meta

        def run(self, req: _LongPerIn, _ctx: TaskContext) -> _InMemRespDto:
            idx = fail_counter[0]
            if idx >= 20:
                fail_twenty_ev.set()
                return _InMemRespDto(echo=req.key)
            fail_counter[0] = idx + 1
            if fail_counter[0] >= 20:
                fail_twenty_ev.set()
            raise RuntimeError(f"bg_fail_{idx} Authorization: Bearer raw_bg_secret_999")

    class _LongPerMod(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("longper")

        def tasks(self) -> Sequence[BoundTask]:
            return (_LongPerTask(), _BgFailPerTask())

    disp_ttl = RuntimeDispatcher(
        workspace_root=ws_ttl,
        cache_dir=ws_ttl.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            config_view=cfg_view,
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
            in_memory_modules=(_LongPerMod(),),
        ),
    )
    daemon_ttl = WorkspaceDaemon(
        workspace_root=ws_ttl,
        cache_dir=ws_ttl.join(".cache"),
        dispatcher=disp_ttl,
        config_view=cfg_view,
        watch_config=DaemonWatcherConfig(),
    )
    ready_ev = threading.Event()
    th_ttl = threading.Thread(
        target=lambda: daemon_ttl.run_forever(ttl_override_sec=0.45, ready_callback=ready_ev.set),
        name="test-long-period-ttl",
        daemon=True,
    )
    th_ttl.start()
    try:
        check(ready_ev.wait(timeout=5.0), "Long-period TTL daemon did not reach READY")
        time.sleep(0.90)
        check(th_ttl.is_alive(), "Daemon with enabled long-period task exited prematurely under Idle TTL")
        snap_exempt = daemon_ttl.snapshot_status()
        check(
            snap_exempt.state == DaemonRunState.READY and snap_exempt.idle_ttl_remaining_sec is None,
            f"Long-period TTL exemption snapshot mismatch: {snap_exempt}",
        )

        # Trigger 20 real failing periodic background runs with a bearer secret; verify ring cap (16), redaction, and non-destructive status reads
        atomic_write_json(ws_ttl.join("config", "longper.json"), {"enabled": True, "fail_enabled": True})
        cfg_view.reload()
        rel_bg_on = query_daemon_control(ws_ttl.join(".cache"), ws_ttl, FrameKind.CONTROL_RELOAD, {})
        check(rel_bg_on.get("reloaded") is True, f"CONTROL_RELOAD (bg fail on) failed: {rel_bg_on}")
        check(fail_twenty_ev.wait(timeout=10.0), f"Failing periodic task did not reach 20 runs: count={fail_counter[0]}")
        wait_until(lambda: daemon_ttl.snapshot_status().background_error_count >= 20, timeout_sec=5.0)
        atomic_write_json(ws_ttl.join("config", "longper.json"), {"enabled": True, "fail_enabled": False})
        cfg_view.reload()
        rel_bg_off = query_daemon_control(ws_ttl.join(".cache"), ws_ttl, FrameKind.CONTROL_RELOAD, {})
        check(rel_bg_off.get("reloaded") is True, f"CONTROL_RELOAD (bg fail off) failed: {rel_bg_off}")
        snap_bg1 = daemon_ttl.snapshot_status()
        check(
            len(snap_bg1.recent_background_errors) == 16 and snap_bg1.background_error_count == 20,
            f"Expected 16 recent bg errors and 20 queued count, got len={len(snap_bg1.recent_background_errors)} count={snap_bg1.background_error_count}",
        )
        msgs = [str(item.get("message", "")) for item in snap_bg1.recent_background_errors]
        check(
            all("raw_bg_secret_999" not in m and "[REDACTED]" in m for m in msgs)
            and "bg_fail_4 " in msgs[0]
            and "bg_fail_19 " in msgs[-1],
            f"Recent background errors ring/redaction mismatch: {msgs}",
        )
        snap_bg2 = daemon_ttl.snapshot_status()
        check(
            snap_bg2.recent_background_errors == snap_bg1.recent_background_errors,
            "Repeated snapshot_status() mutated or cleared recent_background_errors",
        )
        drained = daemon_ttl.drain_background_errors()
        check(
            len(drained) == 20
            and "bg_fail_0 " in drained[0].message
            and "bg_fail_19 " in drained[-1].message,
            f"drain_background_errors() did not preserve full 20 errors: len={len(drained)}",
        )
        snap_bg3 = daemon_ttl.snapshot_status()
        check(
            len(snap_bg3.recent_background_errors) == 16 and snap_bg3.background_error_count == 0,
            f"recent_background_errors should survive drain_background_errors(): {snap_bg3}",
        )

        # Dynamically disable the long-period task and trigger reload -> TTL resumes without instant shutdown, then exits after ~0.45s
        atomic_write_json(ws_ttl.join("config", "longper.json"), {"enabled": False})
        rel_ack = query_daemon_control(ws_ttl.join(".cache"), ws_ttl, FrameKind.CONTROL_RELOAD, {})
        check(rel_ack is not None and rel_ack.get("reloaded") is True, f"Expected CONTROL_RELOAD ack: {rel_ack}")
        t_disabled = time.monotonic()
        snap_resumed = daemon_ttl.snapshot_status()
        check(
            th_ttl.is_alive()
            and snap_resumed.state == DaemonRunState.READY
            and snap_resumed.idle_ttl_remaining_sec is not None
            and snap_resumed.idle_ttl_remaining_sec > 0.0,
            f"Disabling long-period task must restore positive Idle TTL without instant shutdown: {snap_resumed}",
        )
        th_ttl.join(timeout=4.0)
        elapsed_after_disable = time.monotonic() - t_disabled
        check(
            not th_ttl.is_alive() and 0.25 <= elapsed_after_disable <= 3.8,
            f"Daemon did not shut down cleanly after Idle TTL (~0.45s): alive={th_ttl.is_alive()} elapsed={elapsed_after_disable:.3f}s",
        )
    finally:
        daemon_ttl.request_shutdown(force=True)
        th_ttl.join(timeout=2.0)
        disp_ttl.shutdown(grace_ms=200)


@dataclass(frozen=True, slots=True)
class _BgBatchCountReq:
    count: int


def _verify_background_only_event_subscriptions(tmp_root: Path) -> None:
    ws_bg_ev = HostPath(tmp_root / "bg_only_event_ws")
    ws_bg_ev.path.mkdir(parents=True, exist_ok=True)
    ev_work = sdk_define_event("bgsub.work", SdkEmpty)
    ev_down = sdk_define_event("bgsub.downstream", SdkEmpty)
    ev_cyc = sdk_define_event("bgsub.cycle", SdkEmpty)

    sync_runs: list[str] = []
    bg_batches: list[tuple[int, str]] = []
    bg_daemon_only_runs: list[str] = []
    down_runs: list[str] = []
    bg_entered_ev = threading.Event()
    bg_release_ev = threading.Event()
    bg_first_done_ev = threading.Event()
    bg_second_done_ev = threading.Event()
    bg_imm_done_ev = threading.Event()
    bg_imm_runs: list[str] = []
    ev_imm = sdk_define_event("bgsub.imm_ev", SdkEmpty)

    class _BgSubRuntimeMod(SdkModule):
        id = "bgsub"

        @sdk_task(name="emit_fg")
        def emit_fg(self, ctx: TaskContext) -> str:
            ctx.emit(ev_work, SdkEmpty())
            return "fg_done"

        @sdk_task(name="emit_imm_fg")
        def emit_imm_fg(self, ctx: TaskContext) -> str:
            ctx.emit_imm(ev_imm, SdkEmpty(), strict=True)
            return "imm_fg_done"

        @sdk_task(name="emit_cycle_fg")
        def emit_cycle_fg(self, ctx: TaskContext) -> str:
            ctx.emit(ev_cyc, SdkEmpty())
            return "cycle_fg_done"

        @sdk_on_event(ev_work)
        def on_work_sync(self, ctx: TaskContext) -> None:
            sync_runs.append(ctx.effective_priority.value)

        @sdk_on_event(ev_work, mapper=lambda batch: SdkEmpty() if batch else None, background_only=True)
        def on_work_bg(self, ctx: TaskContext) -> None:
            idx = len(bg_batches)
            bg_batches.append((idx, ctx.effective_priority.value))
            if idx == 0:
                bg_entered_ev.set()
                bg_release_ev.wait(timeout=5.0)
                ctx.emit(ev_down, SdkEmpty())
                bg_first_done_ev.set()
            else:
                bg_second_done_ev.set()

        @sdk_task(name="on_work_bg_daemon_only", dispatch_mode=DispatchMode.DAEMON_ONLY)
        @sdk_on_event(ev_work, background_only=True)
        def on_work_bg_daemon_only(self, ctx: TaskContext) -> None:
            bg_daemon_only_runs.append(ctx.effective_priority.value)

        @sdk_on_event(ev_down)
        def on_downstream(self, ctx: TaskContext) -> None:
            down_runs.append(ctx.effective_priority.value)

        @sdk_on_event(ev_imm, background_only=True)
        def on_imm_bg(self, ctx: TaskContext) -> None:
            bg_imm_runs.append(ctx.effective_priority.value)
            bg_imm_done_ev.set()

        @sdk_on_event(ev_cyc, background_only=True)
        def on_cycle_bg(self, ctx: TaskContext) -> None:
            ctx.emit(ev_cyc, SdkEmpty())

    bg_mod_inst = _BgSubRuntimeMod().to_yscb_module()

    # 1. Cold mode: sync runs, background_only (including DAEMON_ONLY) skipped with non-fatal DAEMON_UNAVAILABLE diagnostics
    disp_cold_bg = RuntimeDispatcher(
        workspace_root=ws_bg_ev,
        cache_dir=ws_bg_ev.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(is_daemon_host=False, in_memory_modules=(bg_mod_inst,)),
    )
    try:
        r_cold = disp_cold_bg.invoke(
            InvokeRequest(
                task_id=TaskId("bgsub.emit_fg"),
                raw_input={},
                workspace_root=ws_bg_ev,
                caller_cwd=ws_bg_ev,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        diag_sources = {d.source_task for d in r_cold.event_diagnostics if d.code == ErrorCode.DAEMON_UNAVAILABLE}
        check(
            r_cold.ok
            and r_cold.value == "fg_done"
            and len(sync_runs) == 1
            and len(bg_batches) == 0
            and len(bg_daemon_only_runs) == 0
            and "bgsub.on_work_bg" in diag_sources
            and "bgsub.on_work_bg_daemon_only" in diag_sources,
            f"Cold mode background_only skip/diagnostic mismatch: res={r_cold}, sync={sync_runs}, bg={bg_batches}",
        )
        r_cold_imm = disp_cold_bg.invoke(
            InvokeRequest(
                task_id=TaskId("bgsub.emit_imm_fg"),
                raw_input={},
                workspace_root=ws_bg_ev,
                caller_cwd=ws_bg_ev,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        imm_diag_sources = {d.source_task for d in r_cold_imm.event_diagnostics if d.code == ErrorCode.DAEMON_UNAVAILABLE}
        check(
            r_cold_imm.ok
            and r_cold_imm.value == "imm_fg_done"
            and len(bg_imm_runs) == 0
            and "bgsub.on_imm_bg" in imm_diag_sources,
            f"Cold emit_imm(strict=True) background_only skip mismatch: {r_cold_imm}",
        )
    finally:
        disp_cold_bg.shutdown(grace_ms=200)

    # 2. Hot WorkspaceDaemon: non-blocking foreground return, UNORDERED coalescing, downstream drain,
    #    HOT_BACKGROUND inline, emit_imm hot deferral, and cross-turn EventCycleError detection
    sync_runs.clear()
    bg_batches.clear()
    bg_daemon_only_runs.clear()
    down_runs.clear()
    bg_imm_runs.clear()
    batch_sizes: list[int] = []
    ev_batch = sdk_define_event("bgsub.batch_ev", SdkEmpty)

    class _BgBatchMod(SdkModule):
        id = "bgbatch"

        @sdk_task(name="fire")
        def fire(self, ctx: TaskContext) -> str:
            ctx.emit(ev_batch, SdkEmpty())
            return "fired"

        @sdk_on_event(ev_batch, mapper=lambda batch: _BgBatchCountReq(len(batch)) if batch else None, background_only=True)
        def on_batch(self, req: _BgBatchCountReq, ctx: TaskContext) -> None:
            _ = ctx
            batch_sizes.append(req.count)
            if len(batch_sizes) == 1:
                bg_entered_ev.set()
                bg_release_ev.wait(timeout=5.0)
                bg_first_done_ev.set()
            else:
                bg_second_done_ev.set()

    ws_bg_hot = HostPath(tmp_root / "bg_only_hot_ws")
    ws_bg_hot.path.mkdir(parents=True, exist_ok=True)
    disp_hot_bg = RuntimeDispatcher(
        workspace_root=ws_bg_hot,
        cache_dir=ws_bg_hot.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(is_daemon_host=True, in_memory_modules=(bg_mod_inst, _BgBatchMod().to_yscb_module())),
    )
    daemon_bg = WorkspaceDaemon(workspace_root=ws_bg_hot, cache_dir=ws_bg_hot.join(".cache"), dispatcher=disp_hot_bg)
    ready_bg_ev = threading.Event()
    th_bg = threading.Thread(
        target=lambda: daemon_bg.run_forever(ttl_override_sec=10.0, ready_callback=ready_bg_ev.set),
        daemon=True,
    )
    th_bg.start()
    try:
        check(ready_bg_ev.wait(timeout=5.0), "Hot background_only daemon did not reach READY")
        ep_bg = probe_daemon_endpoint(ws_bg_hot.join(".cache"), ws_bg_hot)
        check(ep_bg is not None, "Expected daemon endpoint for bg_only_hot_ws")
        # Trigger blocked background_only task from foreground -> foreground returns immediately before bg finishes
        r_fg_batch1 = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgbatch.fire"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        check(r_fg_batch1.ok and r_fg_batch1.value == "fired", f"Foreground fire 1 failed: {r_fg_batch1}")
        check(bg_entered_ev.wait(timeout=5.0), "Background subscriber did not start asynchronously")
        check(not bg_first_done_ev.is_set(), "Background subscriber unexpectedly finished before gate release")
        # Fire 2 more UNORDERED events while first bg task is blocked -> must coalesce into a single batch of size 2
        r_fg_batch2 = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgbatch.fire"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        r_fg_batch3 = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgbatch.fire"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        check(r_fg_batch2.ok and r_fg_batch3.ok, "Subsequent foreground UNORDERED fires failed")
        bg_release_ev.set()
        check(bg_first_done_ev.wait(timeout=5.0) and bg_second_done_ev.wait(timeout=5.0), f"Deferred batches did not finish: {batch_sizes}")
        check(batch_sizes == [1, 2], f"Expected UNORDERED deferred coalescing [1, 2], got {batch_sizes}")

        # Verify foreground emit with sync + background_only + downstream event drain + emit_imm deferral
        bg_entered_ev.clear()
        bg_first_done_ev.clear()
        r_fg_work = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgsub.emit_fg"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        check(r_fg_work.ok and len(sync_runs) == 1 and sync_runs[0] == "foreground", f"Sync subscriber mismatch: {sync_runs}")
        check(bg_first_done_ev.wait(timeout=5.0), "bgsub.on_work_bg did not finish in background")
        wait_until(lambda: len(down_runs) >= 1 and len(bg_daemon_only_runs) >= 1, timeout_sec=5.0)
        check(
            bg_batches[0][1] == "background"
            and down_runs[0] == "background"
            and bg_daemon_only_runs[0] == "background",
            f"Expected background priority on deferred & downstream turns: bg={bg_batches}, down={down_runs}, do={bg_daemon_only_runs}",
        )
        r_fg_imm = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgsub.emit_imm_fg"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        check(r_fg_imm.ok and bg_imm_done_ev.wait(timeout=5.0) and bg_imm_runs == ["background"], f"Hot emit_imm deferral failed: {r_fg_imm}, {bg_imm_runs}")

        # Verify HOT_BACKGROUND runs background_only inline without re-deferring
        prev_bg_do = len(bg_daemon_only_runs)
        rep_bg_inline = disp_hot_bg.emit_background_event(ev_work.event_id, {})
        check(
            rep_bg_inline.primary_result.ok and len(bg_daemon_only_runs) == prev_bg_do + 1,
            f"HOT_BACKGROUND should run background_only inline: {rep_bg_inline}",
        )

        # Verify cross-turn causal cycle detection: foreground emits ev_cyc -> background subscriber re-emits ev_cyc -> EVENT_CYCLE_DETECTED
        r_fg_cyc = disp_hot_bg.invoke(
            InvokeRequest(task_id=TaskId("bgsub.emit_cycle_fg"), raw_input={}, workspace_root=ws_bg_hot, caller_cwd=ws_bg_hot)
        )
        check(r_fg_cyc.ok, f"Foreground cycle emitter should succeed before background catches cycle: {r_fg_cyc}")
        wait_until(
            lambda: any(
                item.get("code") == ErrorCode.EVENT_CYCLE_DETECTED.value
                for item in daemon_bg.snapshot_status().recent_background_errors
            ),
            timeout_sec=5.0,
        )
    finally:
        bg_release_ev.set()
        daemon_bg.request_shutdown(force=False)
        th_bg.join(timeout=5.0)
        disp_hot_bg.shutdown(grace_ms=300)

    # 3. Standalone is_daemon_host=True (without WorkspaceDaemon) fallback queue + clean shutdown
    ws_bg_solo = HostPath(tmp_root / "bg_only_solo_ws")
    ws_bg_solo.path.mkdir(parents=True, exist_ok=True)
    bg_imm_done_ev.clear()
    bg_imm_runs.clear()
    disp_solo = RuntimeDispatcher(
        workspace_root=ws_bg_solo,
        cache_dir=ws_bg_solo.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(is_daemon_host=True, in_memory_modules=(bg_mod_inst,)),
    )
    try:
        disp_solo.warmup_daemon_container()
        r_solo = disp_solo.invoke(
            InvokeRequest(task_id=TaskId("bgsub.emit_imm_fg"), raw_input={}, workspace_root=ws_bg_solo, caller_cwd=ws_bg_solo)
        )
        check(r_solo.ok and bg_imm_done_ev.wait(timeout=5.0) and bg_imm_runs == ["background"], f"Standalone is_daemon_host deferral failed: {r_solo}")
    finally:
        solo_td = disp_solo.shutdown(grace_ms=500)
        check(not solo_td, f"Standalone shutdown had teardown diagnostics: {solo_td}")


def _verify_c5_spawn_probe(tmp_root: Path) -> None:
    """驗證 spawn_probe.json 連續回收門檻 (REAP_THRESHOLD=2)、正常退出歸零與 YSCB_FORCE_DAEMON 覆寫。"""
    check(REAP_THRESHOLD == 2, f"Expected REAP_THRESHOLD=2, got {REAP_THRESHOLD}")
    ws_probe = HostPath(tmp_root / "ws_spawn_probe")
    cache_dir = ws_probe.join(".cache")
    cache_dir.path.mkdir(parents=True, exist_ok=True)
    check(not is_reaping_env(cache_dir), "Fresh cache_dir must not be flagged as reaping")
    spawner = SingleFlightDaemonSpawner(
        cache_dir,
        lambda _ws: (sys.executable, "-c", "pass"),
        sandbox_restricted=False,
    )
    with mock.patch.dict(os.environ, {"YSCB_FORCE_DAEMON": ""}, clear=False):
        check(spawner.can_spawn_in_environment(), "Fresh environment should allow spawn")
        # Live PID must never be counted as reaped
        record_spawn(cache_dir, os.getpid())
        bind_daemon_pid(cache_dir, os.getpid())
        check(not is_reaping_env(cache_dir, daemon_active=False), "Live PID must not count as reaped")

        # Simulated reap #1 (dead PID, no clean exit) -> reaped_count=1 (< 2)
        dead_pid = 999_999_123
        with mock.patch("core.execution.daemon.spawn_probe.is_process_alive", return_value=False):
            record_spawn(cache_dir, dead_pid)
            check(not is_reaping_env(cache_dir, daemon_active=False), "Single reap must stay below threshold")
            # Second call with pid already consumed must not double-increment
            check(not is_reaping_env(cache_dir, daemon_active=False), "Consumed reap must not double-count")
            check(spawner.can_spawn_in_environment(), "Single reap must still allow second attempt")

            # Simulated reap #2 -> reaped_count=2 (>= REAP_THRESHOLD) -> blocks auto-spawn
            record_spawn(cache_dir, dead_pid + 1)
            check(is_reaping_env(cache_dir, daemon_active=False), "Second consecutive reap must reach threshold")
            check(not spawner.can_spawn_in_environment(), "Reaping environment must block auto-spawn")
            check(not spawner.try_spawn_background(ws_probe), "try_spawn_background must reject reaping env")

        # Verify persisted JSON is keyed by env_fingerprint()
        probe_doc = read_json_dict(cache_dir.join("daemon", "spawn_probe.json"))
        check(
            probe_doc is not None and env_fingerprint() in probe_doc,
            f"Expected spawn_probe.json keyed by env_fingerprint: {probe_doc}",
        )

    # YSCB_FORCE_DAEMON=1 overrides reaping block
    with mock.patch.dict(os.environ, {"YSCB_FORCE_DAEMON": "1"}, clear=False):
        check(spawner.can_spawn_in_environment(), "YSCB_FORCE_DAEMON=1 must override reaping block")

    # Clean exit resets reaped_count back to 0
    mark_clean_exit(cache_dir)
    with mock.patch.dict(os.environ, {"YSCB_FORCE_DAEMON": ""}, clear=False):
        check(not is_reaping_env(cache_dir, daemon_active=False), "mark_clean_exit must reset reaping state")
        check(spawner.can_spawn_in_environment(), "Clean exit must re-enable auto-spawn")


def _verify_s4_memory_monitor_unit() -> None:
    """驗證 _GroupMemoryHealthMonitor 三維度回收門檻、中位數校準、冷卻期與狀態渲染相容性。"""
    from core.execution.runtime.worker_pool import _GroupMemoryHealthMonitor
    from core.surface.bootstrap.system_render import format_system_result_text

    # 1. Severe working-set bloat (>= 3.5x AND >= 512MB delta)
    m_bloat = _GroupMemoryHealthMonitor()
    m_bloat.reset_for_new_worker(120.0)
    m_bloat.record_sample(140.0, is_idle=True)
    m_bloat.record_sample(130.0, is_idle=True)
    check(m_bloat.effective_baseline_mb == 256.0, f"Baseline floor must be 256MB: {m_bloat.effective_baseline_mb}")
    # Busy worker (is_idle=False) must never recycle even with huge RSS
    ok_busy, _ = m_bloat.evaluate(1200.0, is_idle=False, now_sec=100.0, commit_recycle=True)
    check(not ok_busy, "Busy worker must never be recycled")
    # Below 3.5x (256 * 3.5 = 896) must not trigger bloat
    ok_below, _ = m_bloat.evaluate(800.0, is_idle=True, now_sec=100.0, commit_recycle=True)
    check(not ok_below, "800MB (<3.5x of 256MB) should not trigger severe bloat")
    # >= 3.5x and delta >= 512MB -> triggers severe bloat
    ok_hit, rsn_bloat = m_bloat.evaluate(950.0, is_idle=True, now_sec=100.0, commit_recycle=True)
    check(ok_hit and "Severe working-set bloat" in rsn_bloat, f"Expected severe bloat trigger: {(ok_hit, rsn_bloat)}")
    # 60s cooldown suppresses immediate re-trigger
    ok_cool, _ = m_bloat.evaluate(1200.0, is_idle=True, now_sec=130.0, commit_recycle=True)
    check(not ok_cool, "60s cooldown must suppress re-trigger at +30s")
    ok_after, _ = m_bloat.evaluate(1200.0, is_idle=True, now_sec=165.0, commit_recycle=True)
    check(ok_after, "Trigger must resume after 60s cooldown")

    # 2. Host memory pressure (<15% free AND >=2.2x AND >=256MB delta)
    m_press = _GroupMemoryHealthMonitor()
    m_press.reset_for_new_worker(260.0)
    healthy_host = HostMemorySnapshot(total_kb=16_000_000, available_kb=8_000_000, available_ratio=0.50)
    tight_host = HostMemorySnapshot(total_kb=16_000_000, available_kb=1_600_000, available_ratio=0.10)
    ok_okhost, _ = m_press.evaluate(600.0, healthy_host, is_idle=True, now_sec=200.0, commit_recycle=True)
    check(not ok_okhost, "600MB on healthy host must not trigger pressure recycle")
    ok_tight, rsn_tight = m_press.evaluate(600.0, tight_host, is_idle=True, now_sec=201.0, commit_recycle=True)
    check(ok_tight and "Host memory pressure" in rsn_tight, f"Expected host pressure trigger: {(ok_tight, rsn_tight)}")

    # 3. Sustained monotonic ratcheting (>=5 windows of >=64MB growth, >=2.5x, >=384MB delta)
    m_ratch = _GroupMemoryHealthMonitor()
    m_ratch.reset_for_new_worker(256.0)
    for step_idx, rss_val in enumerate((325.0, 395.0, 465.0, 535.0), start=1):
        trig, _ = m_ratch.evaluate(rss_val, healthy_host, is_idle=True, now_sec=300.0 + step_idx, commit_recycle=True)
        check(not trig, f"Ratchet step {step_idx} ({rss_val}MB) should not trigger before 5 windows")
    # 5th growth window: 650MB -> 650/256 = 2.54x >= 2.5x, delta = 394MB >= 384MB
    ok_ratch, rsn_ratch = m_ratch.evaluate(650.0, healthy_host, is_idle=True, now_sec=310.0, commit_recycle=True)
    check(ok_ratch and "Sustained monotonic RSS ratcheting" in rsn_ratch, f"Expected ratchet trigger: {(ok_ratch, rsn_ratch)}")

    # 4. _render_daemon_status backward compatibility & RSS/recycle rendering
    txt_plain = format_system_result_text(
        "Daemon online",
        {"online": True, "status": {"pid": 100, "state": "ready", "active_tier1_workers": [{"group": "g1", "pid": 4343}]}},
    )
    check("g1(pid=4343)" in txt_plain and "rss=" not in txt_plain, f"Plain render regressed: {txt_plain}")
    txt_mem = format_system_result_text(
        "Daemon online",
        {
            "online": True,
            "status": {
                "pid": 100,
                "state": "ready",
                "active_tier1_workers": [{"group": "g1", "pid": 4343, "rss_mb": 312.5, "recycle_count": 2}],
            },
        },
    )
    check("g1(pid=4343, rss=312.5MB, recycled=2)" in txt_mem, f"Memory render mismatch: {txt_mem}")


def _verify_watcher_yield_spawn_probe_and_worker_memory_monitor(tmp_root: Path, venv_py: Path) -> None:
    """驗證 C4 監視忽略/前景讓步、C5 spawn_probe 回收偵測、與 S4 WorkerMemoryHealthMonitor 端到端回收及 Idle TTL 不續命。"""
    _verify_c5_spawn_probe(tmp_root)
    _verify_s4_memory_monitor_unit()

    # C4: space_ignored_dir_names + foreground-activity yield on watcher ticks
    ws_c4_host = HostPath(tmp_root / "ws_c4_yield")
    ws_c4_yscb = ws_c4_host.join("yscb")
    ws_c4_src = ws_c4_host.join("src")
    ws_c4_yscb.path.mkdir(parents=True, exist_ok=True)
    ws_c4_src.path.mkdir(parents=True, exist_ok=True)

    fg_entered = threading.Event()
    fg_release = threading.Event()
    watcher_hits: list[list[str]] = []
    watcher_done = threading.Event()

    class _C4YieldMod(SdkModule):
        id = "c4mod"

        @sdk_task(name="hold_fg")
        def hold_fg(self, ctx: TaskContext) -> str:
            _ = ctx
            fg_entered.set()
            fg_release.wait(timeout=5.0)
            return "released"

        @sdk_task(name="on_space")
        def on_space(self, ctx: TaskContext) -> str:
            _ = ctx
            return "ok"

    @dataclass(frozen=True, slots=True)
    class _C4WatchReq:
        changed_paths: tuple[str, ...] = ()
        startup_catchup: bool = False

    class _C4RawWatcherTask(Task[_C4WatchReq, str]):
        @property
        def metadata(self) -> TaskMetadata[_C4WatchReq, str]:
            return TaskMetadata(
                task_id=TaskId("c4watch.on_space"),
                input_type=_C4WatchReq,
                output_type=str,
                exposure=TaskExposure.INTERNAL_TRIGGER,
            )

        def run(self, req: _C4WatchReq, ctx: TaskContext) -> str:
            _ = ctx
            if not req.startup_catchup and req.changed_paths:
                watcher_hits.append(list(req.changed_paths))
                watcher_done.set()
            return "ok"

    class _C4WatchMod(YscbModule):
        @property
        def module_id(self) -> ModuleId:
            return ModuleId("c4watch")

        def tasks(self) -> Sequence[BoundTask]:
            return (_C4RawWatcherTask(),)

    disp_c4 = RuntimeDispatcher(
        workspace_root=ws_c4_yscb,
        cache_dir=ws_c4_yscb.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(
            is_daemon_host=True,
            in_memory_modules=(_C4YieldMod().to_yscb_module(), _C4WatchMod()),
        ),
    )
    daemon_c4 = WorkspaceDaemon(
        workspace_root=ws_c4_yscb,
        cache_dir=ws_c4_yscb.join(".cache"),
        dispatcher=disp_c4,
        watch_config=DaemonWatcherConfig(
            space_watch_roots=(ws_c4_host,),
            on_space_changed_task=TaskId("c4watch.on_space"),
            watcher_debounce_sec=0.04,
            poll_interval_sec=0.03,
            space_ignored_dir_names=frozenset({ws_c4_yscb.path.name}),
        ),
    )
    ready_c4 = threading.Event()
    th_c4 = threading.Thread(
        target=lambda: daemon_c4.run_forever(ttl_override_sec=10.0, ready_callback=ready_c4.set),
        daemon=True,
    )
    th_c4.start()
    try:
        check(ready_c4.wait(timeout=5.0), "C4 daemon did not reach READY")
        # 1. File written inside ignored yscb/ directory must NEVER trigger space watcher
        (ws_c4_yscb.path / "ignored_internal.txt").write_text("internal", encoding="utf-8")
        time.sleep(0.25)
        check(not watcher_hits, f"yscb_root should be ignored by _space_watcher, got: {watcher_hits}")

        # 2. Start blocking foreground RPC call -> dirty file write must yield until foreground finishes
        fg_reply_box: list[object] = []

        def _call_fg() -> None:
            out_fg = daemon_c4.on_call(
                1,
                {
                    "task_id": "c4mod.hold_fg",
                    "raw_input": {},
                    "workspace_root": str(ws_c4_yscb),
                    "caller_cwd": str(ws_c4_yscb),
                    "priority": ExecutionPriority.FOREGROUND.value,
                },
                lambda: True,
                lambda _p: None,
                CancellationToken(),
            )
            fg_reply_box.append(out_fg)

        th_fg = threading.Thread(target=_call_fg, daemon=True)
        th_fg.start()
        check(fg_entered.wait(timeout=5.0), "Foreground RPC call did not enter")
        (ws_c4_src.path / "trigger.py").write_text("x = 1\n", encoding="utf-8")
        time.sleep(0.3)
        check(not watcher_done.is_set(), "Watcher task must defer while foreground RPC call is active")
        fg_release.set()
        th_fg.join(timeout=5.0)
        check(bool(fg_reply_box) and watcher_done.wait(timeout=5.0), f"Watcher task did not run after foreground drained: {watcher_hits}")
    finally:
        fg_release.set()
        daemon_c4.request_shutdown(force=False)
        th_c4.join(timeout=5.0)
        disp_c4.shutdown(grace_ms=300)

    # S4 E2E: HotWorkerPool.sweep_idle_worker_memory atomic idle recycle vs in-flight skip + Idle TTL non-reset
    ws_mem = HostPath(tmp_root / "ws_s4_mem_pool")
    provision_live_workspace(ws_mem.path)
    venv_hp = HostPath(venv_py)
    provider_mem = ManifestModuleProvider(ws_mem, venv_hp, dedicated_venv_python=resolve_dedicated_venv_py(venv_hp))
    disp_mem = RuntimeDispatcher(
        workspace_root=ws_mem,
        cache_dir=ws_mem.join(".cache"),
        module_provider=provider_mem,
        options=DispatcherHostOptions(
            is_daemon_host=True,
            connection_config=DaemonConnectionConfig(enabled=False, auto_spawn=False),
        ),
    )
    daemon_mem = WorkspaceDaemon(
        workspace_root=ws_mem,
        cache_dir=ws_mem.join(".cache"),
        dispatcher=disp_mem,
    )
    try:
        disp_mem.container_lifecycle.transition_boot_phase(ContainerState.READY)
        out_first = disp_mem.invoke_typed(KDB_SEARCH_META, SearchInDto(query="s4_first"))
        check(out_first.ok and out_first.value is not None, f"Initial Tier 1 call failed: {out_first}")
        first_pid = out_first.value.worker_pid
        snaps_before = disp_mem.tier1_pool.active_worker_snapshots()
        check(
            len(snaps_before) == 1
            and snaps_before[0].pid == first_pid
            and snaps_before[0].recycle_count == 0
            and snaps_before[0].rss_mb >= 0.0,
            f"Unexpected initial WorkerProcessSnapshot: {snaps_before}",
        )

        # In-flight call active -> sweep must skip recycle
        with mock.patch("core.execution.runtime.worker_pool.read_pid_rss_kb", return_value=1200 * 1024):
            with mock.patch("core.execution.runtime.worker_pool._ActiveWorkerHandle.is_idle_healthy", return_value=False):
                rec_busy = disp_mem.tier1_pool.sweep_idle_worker_memory()
                check(rec_busy == (), f"In-flight worker must not be recycled: {rec_busy}")
            check(
                len(disp_mem.tier1_pool.active_worker_snapshots()) == 1,
                "In-flight worker must remain active after skipped sweep",
            )

            # Idle bloated worker -> daemon memory sweep atomically recycles worker WITHOUT resetting Idle TTL
            captured_records: list[WorkerRecycleRecord] = []
            orig_sweep = disp_mem.tier1_pool.sweep_idle_worker_memory

            def _spy_sweep(host_mem: Optional[HostMemorySnapshot] = None) -> tuple[WorkerRecycleRecord, ...]:
                res = orig_sweep(host_mem=host_mem)
                captured_records.extend(res)
                return res

            daemon_mem._idle_monitor = IdleTtlMonitor(30.0)
            time.sleep(0.08)
            ttl_before = daemon_mem._idle_monitor.remaining_sec()
            check(ttl_before is not None, "Expected finite Idle TTL")
            with mock.patch.object(disp_mem.tier1_pool, "sweep_idle_worker_memory", side_effect=_spy_sweep):
                daemon_mem._sweep_idle_worker_memory_once()
            ttl_after = daemon_mem._idle_monitor.remaining_sec()
            check(
                len(captured_records) == 1
                and isinstance(captured_records[0], WorkerRecycleRecord)
                and captured_records[0].pid == first_pid
                and "Severe working-set bloat" in captured_records[0].reason,
                f"Expected WorkerRecycleRecord from daemon sweep, got: {captured_records}",
            )
            check(
                ttl_after is not None and ttl_before is not None and ttl_after <= ttl_before + 1e-6,
                f"Worker memory sweep must NOT reset Idle TTL: before={ttl_before} after={ttl_after}",
            )
            check(
                disp_mem.tier1_pool.active_worker_snapshots() == (),
                "Recycled worker should be detached until lazy respawn",
            )
            # Also verify direct sweep_idle_worker_memory returns empty when no active workers
            check(
                disp_mem.tier1_pool.sweep_idle_worker_memory() == (),
                "Empty pool sweep must return empty tuple",
            )

        # Next call lazily respawns fresh worker while preserving recycle_count=1 & last_recycle_reason
        out_respawn = disp_mem.invoke_typed(KDB_SEARCH_META, SearchInDto(query="s4_after_recycle"))
        check(out_respawn.ok and out_respawn.value is not None, f"Respawned Tier 1 call failed: {out_respawn}")
        check(
            out_respawn.value.worker_pid != first_pid,
            f"Expected new worker PID after recycle, still got {first_pid}",
        )
        snaps_after = disp_mem.tier1_pool.active_worker_snapshots()
        check(
            len(snaps_after) == 1
            and snaps_after[0].pid == out_respawn.value.worker_pid
            and snaps_after[0].recycle_count == 1
            and snaps_after[0].last_recycle_reason is not None
            and "Severe working-set bloat" in snaps_after[0].last_recycle_reason,
            f"Respawned snapshot lost recycle telemetry: {snaps_after}",
        )
        # Immediate second sweep within 60s cooldown must NOT thrash-recycle the respawned worker
        with mock.patch("core.execution.runtime.worker_pool.read_pid_rss_kb", return_value=1200 * 1024):
            check(
                disp_mem.tier1_pool.sweep_idle_worker_memory() == (),
                "60s cooldown must suppress immediate re-recycle after respawn",
            )
    finally:
        disp_mem.shutdown(grace_ms=500)


def _verify_daemon_live_execution_inspection(tmp_root: Path) -> None:
    """驗證 Daemon 即時執行現場快照 (in_flight_tasks / active_locks / quiesce_state) 與渲染相容性。"""
    from core.surface.bootstrap.system_render import format_system_result_text

    # 1. Backward-compatible DaemonStatusSnapshot construction & immutability
    compat_snap = DaemonStatusSnapshot(
        state=ContainerState.READY,
        pid=1234,
        boot_id="boot-compat",
        port=9000,
        uptime_sec=1.5,
        idle_ttl_remaining_sec=30.0,
        active_foreground_calls=0,
        tasks_handled=3,
        active_tier1_workers=(),
    )
    check(
        compat_snap.in_flight_tasks == ()
        and compat_snap.active_locks == ()
        and dict(compat_snap.quiesce_state) == {},
        f"Backward-compatible snapshot defaults mismatch: {compat_snap}",
    )

    # 2. _render_daemon_status idle parity vs active rendering
    base_status: JsonObject = {
        "pid": 100,
        "state": "ready",
        "active_tier1_workers": [],
        "active_foreground_calls": 0,
        "tasks_handled": 5,
        "background_error_count": 0,
    }
    idle_status: JsonObject = {
        **base_status,
        "in_flight_tasks": [],
        "active_locks": [],
        "quiesce_state": {
            "epoch": 0,
            "draining": False,
            "quiesced": False,
            "leased": False,
            "resuming": False,
            "reloading_all": False,
            "reloading_modules": [],
            "in_flight_turns": 0,
            "admitted_rpc_turns": 0,
            "quiesce_waiters": 0,
        },
    }
    txt_base = format_system_result_text("Daemon is online.", {"online": True, "status": base_status})
    txt_idle = format_system_result_text("Daemon is online.", {"online": True, "status": idle_status})
    check(txt_base == txt_idle, f"Idle status emitted extra lines:\nbase={txt_base!r}\nidle={txt_idle!r}")
    check(
        "In-Flight Tasks" not in txt_idle and "Active Locks" not in txt_idle and "Quiesce / Reload" not in txt_idle,
        f"Idle status leaked active sections: {txt_idle}",
    )
    active_status: JsonObject = {
        **base_status,
        "in_flight_tasks": [
            {
                "call_id": "c-1",
                "trace_id": "tr-1",
                "task_id": "demo.slow",
                "priority": "foreground",
                "stage": "running",
                "elapsed_ms": 42,
            }
        ],
        "active_locks": [
            {
                "resource_key": "db.write",
                "mode": "serialize",
                "holder_turn_id": "c-1",
                "holder_trace_id": "tr-1",
                "holder_task_id": "demo.slow",
                "holder_priority": "foreground",
                "held_ms": 35,
                "reentry_depth": 1,
                "foreground_waiters": 1,
                "background_waiters": 0,
                "waiters": [],
            }
        ],
        "quiesce_state": {
            "epoch": 2,
            "draining": False,
            "quiesced": True,
            "leased": True,
            "resuming": False,
            "reloading_all": False,
            "reloading_modules": [],
            "in_flight_turns": 1,
            "admitted_rpc_turns": 1,
            "quiesce_waiters": 1,
        },
    }
    txt_active = format_system_result_text("Daemon is online.", {"online": True, "status": active_status})
    check(
        "In-Flight Tasks   : 1" in txt_active
        and "[foreground/running] demo.slow (trace=tr-1, 42ms)" in txt_active
        and "Active Locks      : 1" in txt_active
        and "db.write [serialize] holder=demo.slow (35ms, fg_waiters=1, bg_waiters=0)" in txt_active
        and "Quiesce / Reload  :" in txt_active
        and "quiesced" in txt_active
        and "epoch=2" in txt_active
        and "waiters=1" in txt_active,
        f"Active status render mismatch:\n{txt_active}",
    )

    # 3. Live WorkspaceDaemon inspection: in_flight_tasks, active_locks, and quiesce_state
    ws_insp = HostPath(tmp_root / "ws_live_exec_inspect")
    ws_insp.path.mkdir(parents=True, exist_ok=True)
    holder_entered = threading.Event()
    holder_release = threading.Event()

    @dataclass(frozen=True, slots=True)
    class _InspReq:
        pass

    class _HoldLockTask(Task[_InspReq, str]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("inspmod.hold_lock"),
                input_type=_InspReq,
                output_type=str,
                dispatch_mode=DispatchMode.HYBRID,
                resource_key="inspect.lock",
                concurrency_mode=ConcurrencyMode.SERIALIZE,
            )

        @property
        def metadata(self) -> TaskMetadata[_InspReq, str]:
            return self._meta

        def run(self, _req: _InspReq, _ctx: TaskContext) -> str:
            if not holder_entered.is_set():
                holder_entered.set()
                holder_release.wait(timeout=5.0)
            return "locked_ok"

    class _FastTask(Task[_InspReq, str]):
        def __init__(self) -> None:
            self._meta = TaskMetadata(
                task_id=TaskId("inspmod.fast"),
                input_type=_InspReq,
                output_type=str,
                dispatch_mode=DispatchMode.HYBRID,
            )

        @property
        def metadata(self) -> TaskMetadata[_InspReq, str]:
            return self._meta

        def run(self, _req: _InspReq, _ctx: TaskContext) -> str:
            return "fast_ok"

    class _InspectMod(YscbModule):
        def __init__(self) -> None:
            self._tasks = (_HoldLockTask(), _FastTask())

        @property
        def module_id(self) -> ModuleId:
            return ModuleId("inspmod")

        def tasks(self) -> Sequence[BoundTask]:
            return self._tasks

    disp_insp = RuntimeDispatcher(
        workspace_root=ws_insp,
        cache_dir=ws_insp.join(".cache"),
        module_provider=_EmptyModuleProvider(),
        options=DispatcherHostOptions(is_daemon_host=True, in_memory_modules=(_InspectMod(),)),
    )
    daemon_insp = WorkspaceDaemon(workspace_root=ws_insp, cache_dir=ws_insp.join(".cache"), dispatcher=disp_insp)
    ready_ev = threading.Event()
    th_d = threading.Thread(
        target=lambda: daemon_insp.run_forever(ttl_override_sec=15.0, ready_callback=ready_ev.set),
        daemon=True,
    )
    th_d.start()
    try:
        check(ready_ev.wait(timeout=5.0), "Inspection daemon did not reach READY")
        cdir_insp = ws_insp.join(".cache")
        _run_live_execution_inspection_probes(ws_insp, cdir_insp, daemon_insp, holder_entered, holder_release)
    finally:
        holder_release.set()
        daemon_insp.request_shutdown(force=False)
        th_d.join(timeout=5.0)
        disp_insp.shutdown(grace_ms=300)



def _run_live_execution_inspection_probes(
    ws_insp: HostPath,
    cdir_insp: HostPath,
    daemon_insp: WorkspaceDaemon,
    holder_entered: threading.Event,
    holder_release: threading.Event,
) -> None:
    """在運行中之 WorkspaceDaemon 上實測 in_flight_tasks、active_locks 與 quiesce_state 快照與防洩漏清理。"""

    def _call_rpc(
        stream_id: int,
        task_name: str,
        priority: ExecutionPriority,
        sink: list[tuple[bool, JsonObject]],
        cancel_tok: Optional[CancellationToken] = None,
        timeout_ms: Optional[int] = None,
    ) -> None:
        payload: dict[str, object] = {
            "task_id": task_name,
            "raw_input": {},
            "workspace_root": str(ws_insp),
            "caller_cwd": str(ws_insp),
            "priority": priority.value,
        }
        if timeout_ms is not None:
            payload["timeout_ms"] = timeout_ms
        try:
            res = daemon_insp.on_call(
                stream_id,
                payload,
                lambda: True,
                lambda _p: None,
                cancel_tok or CancellationToken(),
            )
            sink.append(res)
        except YscbError as exc:
            sink.append((False, {"ok": False, "error": exc.detail.code.value}))

    out_a: list[tuple[bool, JsonObject]] = []
    out_b: list[tuple[bool, JsonObject]] = []
    out_c: list[tuple[bool, JsonObject]] = []
    th_a = threading.Thread(target=_call_rpc, args=(1, "inspmod.hold_lock", ExecutionPriority.FOREGROUND, out_a), daemon=True)
    th_a.start()
    check(holder_entered.wait(timeout=5.0), "Lock holder task did not enter barrier")

    th_b = threading.Thread(target=_call_rpc, args=(2, "inspmod.hold_lock", ExecutionPriority.FOREGROUND, out_b), daemon=True)
    th_c = threading.Thread(target=_call_rpc, args=(3, "inspmod.hold_lock", ExecutionPriority.BACKGROUND, out_c), daemon=True)
    th_b.start()
    th_c.start()

    wait_until(
        lambda: (
            len(daemon_insp.snapshot_status().in_flight_tasks) == 3
            and len(daemon_insp.snapshot_status().active_locks) == 1
            and daemon_insp.snapshot_status().active_locks[0].get("foreground_waiters") == 1
            and daemon_insp.snapshot_status().active_locks[0].get("background_waiters") == 1
        ),
        timeout_sec=5.0,
    )
    snap_busy = daemon_insp.snapshot_status()
    check(
        all(
            t.get("task_id") == "inspmod.hold_lock"
            and t.get("stage") == "running"
            and bool(t.get("trace_id"))
            and isinstance(t.get("elapsed_ms"), int)
            and int(t.get("elapsed_ms", -1)) >= 0
            for t in snap_busy.in_flight_tasks
        ),
        f"Unexpected in_flight_tasks while busy: {snap_busy.in_flight_tasks}",
    )
    lk_busy = snap_busy.active_locks[0]
    raw_waiters = lk_busy.get("waiters")
    check(
        lk_busy.get("resource_key") == "inspect.lock"
        and lk_busy.get("mode") == "serialize"
        and lk_busy.get("holder_task_id") == "inspmod.hold_lock"
        and isinstance(lk_busy.get("held_ms"), int)
        and int(lk_busy.get("held_ms", -1)) >= 0
        and isinstance(lk_busy.get("reentry_depth"), int)
        and int(lk_busy.get("reentry_depth", 0)) >= 1
        and isinstance(raw_waiters, list)
        and len(raw_waiters) == 2
        and all(
            isinstance(w, dict) and w.get("task_id") == "inspmod.hold_lock" and isinstance(w.get("waited_ms"), int) and int(w.get("waited_ms", -1)) >= 0
            for w in raw_waiters
        ),
        f"Unexpected active_locks while busy: {lk_busy}",
    )
    ctrl_reply = query_daemon_control(cdir_insp, ws_insp, FrameKind.CONTROL_STATUS, {}, timeout_ms=2000)
    ctrl_st = ctrl_reply.get("status") if isinstance(ctrl_reply, dict) else None
    check(
        isinstance(ctrl_reply, dict)
        and ctrl_reply.get("ok") is True
        and isinstance(ctrl_st, dict)
        and len(ctrl_st.get("in_flight_tasks", [])) == 3
        and len(ctrl_st.get("active_locks", [])) == 1,
        f"CONTROL_STATUS did not expose live execution site: {ctrl_reply}",
    )

    holder_release.set()
    for th in (th_a, th_b, th_c):
        th.join(timeout=5.0)
    check(bool(out_a) and bool(out_b) and bool(out_c), f"Lock tasks did not complete: {out_a}, {out_b}, {out_c}")
    snap_clear = daemon_insp.snapshot_status()
    check(
        snap_clear.in_flight_tasks == () and snap_clear.active_locks == (),
        f"Snapshot did not clear after lock tasks finished: {snap_clear}",
    )

    # Quiesce state + admitting waiter + cancelled waiter cleanup
    check(daemon_insp.quiesce(lease_sec=10.0, drain_timeout_sec=3.0), "Failed to quiesce inspection daemon")
    q_epoch = daemon_insp.quiesce_epoch
    snap_q = daemon_insp.snapshot_status()
    check(
        snap_q.quiesce_state.get("quiesced") is True
        and snap_q.quiesce_state.get("leased") is True
        and isinstance(snap_q.quiesce_state.get("epoch"), int)
        and int(snap_q.quiesce_state.get("epoch", 0)) >= 1
        and snap_q.quiesce_state.get("quiesce_waiters") == 0,
        f"Unexpected quiesce_state before waiters: {snap_q.quiesce_state}",
    )

    out_wait: list[tuple[bool, JsonObject]] = []
    th_wait = threading.Thread(target=_call_rpc, args=(4, "inspmod.fast", ExecutionPriority.FOREGROUND, out_wait), daemon=True)
    th_wait.start()
    wait_until(
        lambda: (
            daemon_insp.snapshot_status().quiesce_state.get("quiesce_waiters") == 1
            and len(daemon_insp.snapshot_status().in_flight_tasks) == 1
        ),
        timeout_sec=5.0,
    )
    snap_q_wait = daemon_insp.snapshot_status()
    check(
        snap_q_wait.in_flight_tasks[0].get("task_id") == "inspmod.fast"
        and snap_q_wait.in_flight_tasks[0].get("stage") == "admitting",
        f"Expected admitting waiter in in_flight_tasks: {snap_q_wait.in_flight_tasks}",
    )

    # Cancelled waiter must clean up without leaking in_flight_tasks or quiesce_waiters
    cancel_tok = CancellationToken()
    out_cancel: list[tuple[bool, JsonObject]] = []
    th_cancel = threading.Thread(
        target=_call_rpc,
        args=(5, "inspmod.fast", ExecutionPriority.FOREGROUND, out_cancel, cancel_tok),
        daemon=True,
    )
    th_cancel.start()
    wait_until(lambda: daemon_insp.snapshot_status().quiesce_state.get("quiesce_waiters") == 2, timeout_sec=5.0)
    cancel_tok.cancel(reason="cancel_admitting_probe")
    th_cancel.join(timeout=5.0)
    wait_until(
        lambda: (
            daemon_insp.snapshot_status().quiesce_state.get("quiesce_waiters") == 1
            and len(daemon_insp.snapshot_status().in_flight_tasks) == 1
        ),
        timeout_sec=5.0,
    )

    daemon_insp.resume_from_quiesce(expected_epoch=q_epoch)
    th_wait.join(timeout=5.0)
    check(bool(out_wait) and out_wait[0][0] is True, f"Quiesced caller did not complete after resume: {out_wait}")
    snap_done = daemon_insp.snapshot_status()
    check(
        snap_done.quiesce_state.get("quiesced") is False
        and snap_done.quiesce_state.get("quiesce_waiters") == 0
        and snap_done.in_flight_tasks == (),
        f"Quiesce state did not return to idle after resume: {snap_done}",
    )

    # Internal background task dispatched via _dispatch_bg_task must also appear in in_flight_tasks
    holder_entered.clear()
    holder_release.clear()
    daemon_insp._dispatch_bg_task(TaskId("inspmod.hold_lock"), {}, detached=True)
    check(holder_entered.wait(timeout=5.0), "Internal background task did not enter barrier")
    wait_until(
        lambda: any(
            t.get("task_id") == "inspmod.hold_lock" and t.get("priority") == "background"
            for t in daemon_insp.snapshot_status().in_flight_tasks
        ),
        timeout_sec=5.0,
    )
    snap_bg = daemon_insp.snapshot_status()
    check(
        snap_bg.total_in_flight_tasks == 1
        and snap_bg.in_flight_tasks[0].get("stage") == "running",
        f"Expected internal bg task in in_flight_tasks: {snap_bg.in_flight_tasks}",
    )
    holder_release.set()
    wait_until(
        lambda: daemon_insp.snapshot_status().in_flight_tasks == () and daemon_insp.snapshot_status().active_background_turns == 0,
        timeout_sec=5.0,
    )
