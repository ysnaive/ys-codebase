"""職責:Tier 1子進程入口、交握、env淨化與RPC分派;不管鎖與池。
信任:CLI、env與訊框不可信,強制Codec驗證與禁symlink讀檔。
並發:_close_lock保冪等拆卸、_prio_lock護提權,相容SIGBREAK/SIGTERM。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
import os
import signal
import sys
import threading
from typing import Callable, Mapping, MutableMapping, Optional, Sequence
import uuid

from core.execution.event import CausalLineage
from core.execution.lifecycle import WorkerContainerLifecycle
from core.execution.rpc import (
    FrameKind,
    InboundCallHandler,
    MultiplexedChannel,
    RemoteCallOutcome,
    RpcEndpointInfo,
    connect_and_handshake,
)
from core.execution.runtime.contracts import (
    WORKER_AUTH_ENV_KEY,
    ClientRoutingPolicy,
    ExecutionPriority,
    ModuleDescriptor,
    ModuleRuntimeServices,
    TaskOutcome,
)
from core.execution.runtime.module_slot import (
    LocalModuleSlotRegistry,
    LocalStepExecutionSpec,
    ProtectedModuleLoader,
    StepContextCallbacks,
    activate_worker_process_host_guard,
    build_sdk_catalog_entries,
    worker_rpc_thread_guard_scope,
)
from core.execution.runtime.services import (
    HOST_DIALECT_ENV_KEY,
    InvocationCorrelationContext,
    active_invocation_correlation_scope,
    active_step_invocation_scope,
    build_default_module_services,
    build_worker_module_services_factory,
)
from core.filesystem.fs import read_nofollow_regular_bytes, try_resolve_contained_subpath
from core.execution.runtime.wire import (
    WorkerBootstrapConfig,
    WorkerCallbackContext,
    WorkerCallbackEnvelope,
    WorkerCallbackKind,
    WorkerCallbackReply,
    WorkerCommandEnvelope,
    WorkerCommandKind,
    WorkerControlAction,
    WorkerElevateControl,
    WorkerEquivReply,
    WorkerMapBatchReply,
    WorkerModInitControl,
    WorkerStopAck,
    WorkerStopControl,
    WorkerUnloadReply,
    WorkerWarmupReply,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, ms_to_safe_sec
from core.foundation.primitives import (
    FORCE_FLIGHT_LOGS_ENV_KEY,
    PRIVATE_ENV_PREFIX,
    TEST_SANDBOX_ENV_KEY,
    IS_WINDOWS,
    EventId,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    TaskId,
    strict_parse_json_object,
)
from core.foundation.proc import SignalWakeupGuard
from core.foundation.profiler import (
    FlightLogConfig,
    FlightLogRouter,
    MemoryTrackingGuard,
    ProfilerSession,
)
from core.metadata.contributes import active_cross_workspace_call_scope, probe_workspace_host_dir


def _build_worker_flight_log_router(
    workspace_root: HostPath,
    daemon_boot_id: str,
    raw_cfg: Optional[JsonObject],
    env: Mapping[str, str],
    *,
    cache_dir: Optional[HostPath] = None,
) -> Optional[FlightLogRouter]:
    """入root,cfg->建Router->回Router|None"""
    logs_hp = (
        try_resolve_contained_subpath(cache_dir, "logs")
        if cache_dir is not None
        else try_resolve_contained_subpath(workspace_root, ".cache", "logs")
    )
    if logs_hp is None:
        return None
    fl_cfg = FlightLogConfig()
    if raw_cfg is not None:
        try:
            fl_cfg = DataclassCodec.decode(FlightLogConfig, raw_cfg)
        except (ValueError, TypeError, KeyError, YscbError):
            fl_cfg = FlightLogConfig()
    try:
        return FlightLogRouter(logs_hp, config=fl_cfg, env=env, daemon_boot_id=daemon_boot_id)
    except (ValueError, OSError, YscbError):
        return None


def _resolve_worker_services_factory(
    workspace_root: HostPath,
    host_dir: Optional[HostPath],
    dialect: Optional[str] = None,
    *,
    is_hot_container: bool = False,
) -> Callable[[ModuleId], ModuleRuntimeServices]:
    """入root,d->建服務工廠->回fn"""
    eff_dial = None if is_hot_container else dialect
    if host_dir is not None:
        return build_worker_module_services_factory(
            host_dir,
            workspace_root,
            dialect=eff_dial,
            is_hot_container=is_hot_container,
        )
    init_lock = threading.Lock()
    bound_factory: list[Callable[[ModuleId], ModuleRuntimeServices]] = []

    def _lazy_worker_services(mod_id: ModuleId) -> ModuleRuntimeServices:
        if not bound_factory:
            with init_lock:
                if not bound_factory:
                    probed = probe_workspace_host_dir(workspace_root)
                    if probed is not None:
                        bound_factory.append(
                            build_worker_module_services_factory(
                                probed,
                                workspace_root,
                                dialect=eff_dial,
                                is_hot_container=is_hot_container,
                            )
                        )
        if bound_factory:
            return bound_factory[0](mod_id)
        return build_default_module_services(workspace_root, mod_id)

    return _lazy_worker_services


def _unwrap_emit_imm_callback(cb_out: RemoteCallOutcome, parent_tid: TaskId) -> None:
    """入o,tid->解emit_imm->回None/拋Err"""
    if cb_out.error_code in (ErrorCode.TASK_CANCELLED, ErrorCode.TASK_PREEMPTED):
        raise TaskCancelledException(
            cb_out.error_message or "emit_imm cancelled.",
            preempted=(cb_out.error_code == ErrorCode.TASK_PREEMPTED),
            source_task=str(parent_tid),
        )
    if cb_out.error_code is not None:
        ErrorDetail(code=cb_out.error_code, message=cb_out.error_message or cb_out.error_code.value, remediation=cb_out.error_remediation, source_task=cb_out.error_source_task or str(parent_tid)).raise_as_exception()
    if cb_out.transport_lost or cb_out.result_payload is None:
        raise YscbError(ErrorCode.TRANSPORT_LOST, "Master callback channel lost during emit_imm.", source_task=str(parent_tid))
    try:
        rep = DataclassCodec.decode_envelope(WorkerCallbackReply, cb_out.result_payload)
    except YscbError as exc:
        raise YscbError(exc.detail.code, exc.detail.message, source_task=str(parent_tid)) from exc
    if not rep.ok and rep.error is not None:
        rep.error.with_fallback_task(str(parent_tid)).raise_as_exception()


def _unwrap_invoke_task_callback(cb_out: RemoteCallOutcome, child_tid: TaskId) -> TaskOutcome[JsonValue]:
    """入o,tid->解子Task結果->回Out"""
    if cb_out.error_code is not None:
        err_det = ErrorDetail(
            code=cb_out.error_code,
            message=cb_out.error_message or cb_out.error_code.value,
            remediation=cb_out.error_remediation,
            source_task=cb_out.error_source_task or str(child_tid),
        )
        if cb_out.error_code == ErrorCode.CALL_CYCLE_DETECTED:
            err_det.raise_as_exception()
        return TaskOutcome(ok=False, error=err_det)
    if cb_out.transport_lost or cb_out.result_payload is None:
        return TaskOutcome(
            ok=False,
            error=ErrorDetail(ErrorCode.TRANSPORT_LOST, "Master callback channel lost.", source_task=str(child_tid)),
        )
    try:
        rep = DataclassCodec.decode_envelope(WorkerCallbackReply, cb_out.result_payload)
    except YscbError as exc:
        return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(child_tid)))
    if rep.fatal_abort_turn and rep.error is not None:
        rep.error.raise_as_exception()
    return TaskOutcome(
        ok=rep.ok,
        value=rep.raw_value,
        error=rep.error,
        event_diagnostics=rep.event_diagnostics,
        teardown_diagnostics=rep.teardown_diagnostics,
        coalesced=rep.coalesced,
        executed_hot=rep.executed_hot,
    )


class WorkerSubprocessHandler(InboundCallHandler):
    """子proc RPC器;Post-init:雙鎖護拆卸提權"""

    def __init__(
        self,
        workspace_root: HostPath,
        descriptors: Sequence[ModuleDescriptor],
        *,
        is_hot_container: bool = True,
        expect_channel: bool = False,
        host_dir: Optional[HostPath] = None,
        dialect: Optional[str] = None,
        daemon_boot_id: str = "",
        flight_log_router: Optional[FlightLogRouter] = None,
    ) -> None:
        """入root,ds->init容器與表->回None"""
        self._expect_channel = expect_channel
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_router = flight_log_router
        self._container = WorkerContainerLifecycle()
        svc_factory = _resolve_worker_services_factory(
            workspace_root,
            host_dir,
            dialect=dialect,
            is_hot_container=is_hot_container,
        )
        self._slots = LocalModuleSlotRegistry(
            workspace_root,
            self._container.resource_stack,
            container=self._container,
            require_eager_start=is_hot_container,
            on_module_initialized=self._notify_runtime_module_initialized,
            module_services_factory=svc_factory,
        )
        self._slots.register_descriptors(descriptors)
        self.channel: Optional[MultiplexedChannel] = None
        self._channel_ready = threading.Event()
        self._close_lock = threading.Lock()
        self._closed_diags: Optional[tuple[ErrorDetail, ...]] = None
        self._prio_lock = threading.Lock()
        self._active_step_priorities: dict[str, ExecutionPriority] = {}
        self._genuine_fg_steps: set[str] = set()
        self._pre_elevated_steps: OrderedDict[str, None] = OrderedDict()
        self._simple_commands: dict[
            WorkerCommandKind,
            Callable[[WorkerCommandEnvelope, Callable[[], bool]], tuple[bool, JsonObject]],
        ] = {
            WorkerCommandKind.WARMUP: self._handle_warmup,
            WorkerCommandKind.UNLOAD_MODULES: self._handle_unload_modules,
            WorkerCommandKind.COMPUTE_EQUIV: self._handle_compute_equiv,
            WorkerCommandKind.MAP_BATCH: self._handle_map_batch,
        }

    def bind_channel(self, ch: MultiplexedChannel) -> None:
        """入ch->綁ch置就緒->回None"""
        self.channel = ch
        self._channel_ready.set()

    def _require_channel(self) -> MultiplexedChannel:
        """入()->等ch 5s->回Ch/拋Err"""
        if not self._channel_ready.wait(timeout=5.0) or self.channel is None:
            raise YscbError(ErrorCode.TRANSPORT_LOST, "Master callback channel not bound.")
        return self.channel

    def _notify_runtime_module_initialized(self, mod_id: ModuleId) -> None:
        """入id->發init訊框->回None"""
        if self._expect_channel and not self._channel_ready.is_set():
            self._channel_ready.wait(timeout=5.0)
        ch = self.channel
        if not self._channel_ready.is_set() or ch is None or ch.is_closed:
            return
        ch.send_control(
            FrameKind.CONTROL_REQUEST,
            DataclassCodec.encode_object(
                WorkerModInitControl(action=WorkerControlAction.MODULE_INITIALIZED, module_id=mod_id)
            ),
            timeout_ms=2000,
        )

    def close(self, *, grace_ms: int = 1000) -> tuple[ErrorDetail, ...]:
        """入ms->lock排空卸載->回tuple"""
        with self._close_lock:
            if self._closed_diags is not None:
                return self._closed_diags
            slot_diags: list[ErrorDetail] = []
            cont_diags = self._container.drain_and_stop(
                grace_period_ms=grace_ms,
                on_drain=lambda rem_ms: slot_diags.extend(
                    self._slots.unload_all_modules(grace_sec=ms_to_safe_sec(rem_ms, min_sec=0.05))
                ),
            )
            if self._flight_log_router is not None:
                self._flight_log_router.close()
            self._closed_diags = (*slot_diags, *cont_diags)
            return self._closed_diags

    def on_call(
        self,
        stream_id: int,
        payload: JsonObject,
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入p->守門分派指令->回tuple"""
        _ = stream_id
        with worker_rpc_thread_guard_scope():
            cmd = DataclassCodec.decode_envelope(WorkerCommandEnvelope, payload)
            if cmd.action == WorkerCommandKind.RUN_STEP:
                return self._handle_run_step(cmd, ack_accepted, emit_progress, peer_cancel_token)
            simple_fn = self._simple_commands.get(cmd.action)
            if simple_fn is None:
                return (False, {"ok": False})
            return simple_fn(cmd, ack_accepted)

    def _handle_warmup(
        self,
        cmd: WorkerCommandEnvelope,
        ack_accepted: Callable[[], bool],
    ) -> tuple[bool, JsonObject]:
        """入c,ack->預熱彙降級->回tuple"""
        if not ack_accepted():
            return (False, {"ok": False})
        only_mods = frozenset(cmd.modules) if cmd.modules else None
        warm_tree = cmd.trace_id or f"t1warm-{uuid.uuid4().hex}"
        with active_step_invocation_scope(None, warm_tree):
            hooks = self._slots.warmup_modules(only_mods)
            self._container.warmup(hooks)
        deg_map = self._container.degraded_modules
        reported = {
            str(m): det
            for m, det in deg_map.items()
            if only_mods is None or m in only_mods
        }
        return (True, DataclassCodec.encode_envelope(WorkerWarmupReply(ok=True, degraded=reported)))

    def _handle_unload_modules(
        self,
        cmd: WorkerCommandEnvelope,
        ack_accepted: Callable[[], bool],
    ) -> tuple[bool, JsonObject]:
        """入c,ack->卸mod捕diags->回tuple"""
        if not ack_accepted():
            return (False, {"ok": False})
        fb_mod = str(cmd.modules[0]) if cmd.modules else None
        try:
            unloaded_set = frozenset(cmd.modules)
            for unloaded_mid in unloaded_set:
                ProtectedModuleLoader.invalidate_module_sdk(
                    self._slots.workspace_root.comparison_key,
                    unloaded_mid,
                )
            diags = self._slots.unload_modules(unloaded_set, drain_in_flight=False)
        except (Exception, SystemExit, GeneratorExit) as exc:
            diags = (ErrorDetail(code=ErrorCode.TEARDOWN_ERROR, message=safe_exception_summary(exc), source_task=fb_mod),)
        return (True, DataclassCodec.encode_envelope(WorkerUnloadReply(ok=True, teardown_diagnostics=diags)))

    def _handle_compute_equiv(
        self,
        cmd: WorkerCommandEnvelope,
        ack_accepted: Callable[[], bool],
    ) -> tuple[bool, JsonObject]:
        """入c,ack->算等價鍵->回tuple"""
        if cmd.task_id is None:
            err = ErrorDetail(ErrorCode.CODEC_VALIDATION_FAILED, "COMPUTE_EQUIV requires task_id.")
            return (True, DataclassCodec.encode_envelope(WorkerEquivReply(ok=False, error=err)))
        if not ack_accepted():
            return (False, {"ok": False})
        return (True, DataclassCodec.encode_envelope(self._slots.compute_equiv_locally(cmd.task_id, cmd.raw_input)))

    def _handle_map_batch(
        self,
        cmd: WorkerCommandEnvelope,
        ack_accepted: Callable[[], bool],
    ) -> tuple[bool, JsonObject]:
        """入c,ack->映事件批次->回tuple"""
        if cmd.task_id is None or cmd.event_id is None:
            err = ErrorDetail(ErrorCode.CODEC_VALIDATION_FAILED, "MAP_BATCH requires task_id and event_id.")
            return (True, DataclassCodec.encode_envelope(WorkerMapBatchReply(ok=False, error=err)))
        if not ack_accepted():
            return (False, {"ok": False})
        rep = self._slots.map_batch_locally(cmd.task_id, cmd.event_id, cmd.event_payloads)
        return (True, DataclassCodec.encode_envelope(rep))

    def _handle_run_step(
        self,
        cmd: WorkerCommandEnvelope,
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入c->提權跑單步附剖析->回tuple"""
        if cmd.task_id is None or cmd.caller_cwd is None or cmd.callback_context is None:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                "RUN_STEP requires task_id, caller_cwd, and callback_context.",
            )
        if not ack_accepted():
            return (False, {"ok": False})
        step_run_id = cmd.step_run_id
        is_bg_turn = cmd.is_background_turn or cmd.priority == ExecutionPriority.BACKGROUND
        if step_run_id:
            with self._prio_lock:
                was_pre_elevated = self._pre_elevated_steps.pop(step_run_id, None) is not None
                self._active_step_priorities[step_run_id] = (
                    ExecutionPriority.FOREGROUND if was_pre_elevated else cmd.priority
                )
                if not is_bg_turn:
                    self._genuine_fg_steps.add(step_run_id)

        def _live_prio() -> ExecutionPriority:
            if cmd.priority == ExecutionPriority.FOREGROUND or not step_run_id:
                return cmd.priority
            with self._prio_lock:
                return self._active_step_priorities.get(step_run_id, cmd.priority)

        def _fg_waiters() -> bool:
            if not is_bg_turn:
                return False
            if cmd.priority == ExecutionPriority.FOREGROUND:
                return True
            with self._prio_lock:
                if step_run_id and self._active_step_priorities.get(step_run_id) == ExecutionPriority.FOREGROUND:
                    return True
                return bool(self._genuine_fg_steps)

        callbacks = self._build_reverse_callbacks(
            cmd.task_id, cmd.callback_context, cmd.lineage, emit_progress, peer_cancel_token
        )
        step_spec = LocalStepExecutionSpec(
            task_id=cmd.task_id,
            raw_input=cmd.raw_input,
            caller_cwd=cmd.caller_cwd,
            caller_env=cmd.caller_env,
            base_lineage=cmd.lineage,
            cancel_token=peer_cancel_token,
            priority_getter=_live_prio,
            callbacks=callbacks,
            interactive_tty=cmd.interactive_tty,
            include_presentation=cmd.include_presentation,
            skip_module_init=cmd.skip_module_init,
            foreground_waiters_probe=_fg_waiters,
        )
        worker_prof = ProfilerSession(root_name=f"Worker/{cmd.task_id.value}", track_memory=cmd.profile_mem)
        c_stack = cmd.callback_context.propagation.call_stack
        is_cross_ws_caller = len(c_stack) >= 2 and any(ws != self._slots.workspace_root for ws, _ in c_stack[:-1])
        direct_cross_ws = len(c_stack) >= 2 and c_stack[-2][0] != self._slots.workspace_root
        parent_mod = c_stack[-2][1].module_id if (len(c_stack) >= 2 and not direct_cross_ws) else None
        eff_trace_id = cmd.trace_id or (cmd.callback_context.propagation.call_tree_id or "")
        eff_exec_mode = cmd.exec_mode or "worker"
        corr = InvocationCorrelationContext(
            trace_id=eff_trace_id,
            task_id=cmd.task_id.value,
            exec_mode=eff_exec_mode,
            daemon_boot_id=self._daemon_boot_id,
            profiler=worker_prof,
            flight_log_router=self._flight_log_router,
        )
        try:
            with (
                MemoryTrackingGuard(cmd.profile_mem),
                active_invocation_correlation_scope(corr),
                active_step_invocation_scope(parent_mod, eff_trace_id or None),
                active_cross_workspace_call_scope(is_cross_ws_caller),
            ):
                reply = self._slots.execute_step_locally(step_spec)
            snap_payload = DataclassCodec.encode_object(worker_prof.snapshot())
            reply_with_tree = replace(reply, profiler_tree=snap_payload)
            return (True, DataclassCodec.encode_envelope(reply_with_tree))
        finally:
            if step_run_id:
                with self._prio_lock:
                    self._active_step_priorities.pop(step_run_id, None)
                    self._genuine_fg_steps.discard(step_run_id)

    def _build_reverse_callbacks(
        self,
        parent_tid: TaskId,
        cb_ctx: WorkerCallbackContext,
        base_lineage: CausalLineage,
        emit_progress: Callable[[JsonObject], None],
        peer_cancel: CancellationToken,
    ) -> StepContextCallbacks:
        """入tid,ctx->建逆向RPC回呼->回集"""
        def _on_emit_imm(eid: EventId, ev_raw: JsonObject, imm_lin: CausalLineage, strict: bool) -> None:
            ch = self._require_channel()
            env = WorkerCallbackEnvelope(
                callback=WorkerCallbackKind.EMIT_IMM,
                context_meta=cb_ctx,
                event_id=eid,
                raw_payload=ev_raw,
                strict=strict,
                lineage=imm_lin,
            )
            cb_out = ch.call(DataclassCodec.encode_envelope(env), cancel_token=peer_cancel, cancel_grace_ms=500)
            _unwrap_emit_imm_callback(cb_out, parent_tid)

        def _on_invoke_task(
            child_tid: TaskId,
            encoded_in: JsonObject,
            target_ws: Optional[HostPath],
            r_pol: Optional[ClientRoutingPolicy],
        ) -> TaskOutcome[JsonValue]:
            ch = self._require_channel()
            env = WorkerCallbackEnvelope(
                callback=WorkerCallbackKind.INVOKE_TASK,
                context_meta=cb_ctx,
                task_id=child_tid,
                raw_input=encoded_in,
                target_workspace=target_ws,
                routing_policy=r_pol,
                lineage=base_lineage,
            )
            try:
                enc_env = DataclassCodec.encode_envelope(env)
            except YscbError as exc:
                return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(child_tid)))
            cb_out = ch.call(enc_env, cancel_token=peer_cancel, cancel_grace_ms=500)
            return _unwrap_invoke_task_callback(cb_out, child_tid)

        return StepContextCallbacks(
            on_emit_imm=_on_emit_imm,
            on_invoke_task=_on_invoke_task,
            on_progress=emit_progress,
        )

    def _elevate_step_if_active(self, step_run_id: str) -> None:
        """入id->lock提權單步->回None"""
        if not step_run_id:
            return
        with self._prio_lock:
            if step_run_id in self._active_step_priorities:
                self._active_step_priorities[step_run_id] = ExecutionPriority.FOREGROUND
                return
            self._pre_elevated_steps[step_run_id] = None
            while len(self._pre_elevated_steps) > 256:
                self._pre_elevated_steps.popitem(last=False)

    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入k,p->守門處控制訊框->回dict"""
        with worker_rpc_thread_guard_scope():
            return self._on_control_guarded(kind, payload)

    def _on_control_guarded(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入k,p->處STOP或提權->回dict"""
        try:
            if kind == FrameKind.CONTROL_STOP:
                stop_ctrl = DataclassCodec.decode(WorkerStopControl, payload)
                if stop_ctrl.grace_ms < 0:
                    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "grace_ms must be >= 0.")
                td_diags = self.close(grace_ms=stop_ctrl.grace_ms)
                self._channel_ready.wait(timeout=2.0)
                if self.channel is not None:
                    self.channel.close_when_idle()
                return DataclassCodec.encode_object(WorkerStopAck(ok=True, teardown_diagnostics=td_diags))
            if kind == FrameKind.CONTROL_REQUEST:
                ctrl = DataclassCodec.decode(WorkerElevateControl, payload)
                if ctrl.action != WorkerControlAction.ELEVATE_STEP or not ctrl.step_run_id.strip():
                    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "step_run_id must be a non-empty string.")
                self._elevate_step_if_active(ctrl.step_run_id)
                return {"ok": True}
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported worker control frame: {kind.value}")
        except YscbError as exc:
            return {"ok": False, "error": exc.detail.code.value, "message": exc.detail.message}


def worker_main(
    argv: Optional[Sequence[str]] = None,
    env: Optional[MutableMapping[str, str]] = None,
) -> int:
    """入argv,env->淨化讀檔交握->回int"""
    eff_env = os.environ if env is None else env
    auth_token = eff_env.pop(WORKER_AUTH_ENV_KEY, "")
    host_dialect = eff_env.pop(HOST_DIALECT_ENV_KEY, "").strip() or None
    keep_priv_upper = {TEST_SANDBOX_ENV_KEY.upper(), FORCE_FLIGHT_LOGS_ENV_KEY.upper()}
    for env_k in [k for k in list(eff_env.keys()) if isinstance(k, str)]:
        ku = env_k.upper()
        if ku in (WORKER_AUTH_ENV_KEY.upper(), HOST_DIALECT_ENV_KEY.upper()) or (
            ku.startswith(PRIVATE_ENV_PREFIX) and ku not in keep_priv_upper
        ):
            if not auth_token and ku == WORKER_AUTH_ENV_KEY.upper():
                auth_token = eff_env.get(env_k, "")
            eff_env.pop(env_k, None)
    if not auth_token:
        return 1
    eff_argv = sys.argv if argv is None else argv
    if len(eff_argv) < 2 or not eff_argv[1]:
        return 2
    try:
        if eff_argv[1].startswith("--boot-file="):
            boot_file_path = eff_argv[1][len("--boot-file=") :]
            try:
                raw_bytes = read_nofollow_regular_bytes(boot_file_path)
            finally:
                try:
                    # Why: finally 即刪啟動檔防權杖殘留。
                    os.unlink(boot_file_path)
                except OSError:
                    pass
            if raw_bytes is None:
                return 2
            raw_text = raw_bytes.decode("utf-8")
        elif eff_argv[1] == "--stdin":
            try:
                raw_text = sys.stdin.buffer.read(16 * 1024 * 1024).decode("utf-8")
            except AttributeError:
                raw_text = sys.stdin.read(16 * 1024 * 1024)
        else:
            raw_text = eff_argv[1]
        raw_cfg = strict_parse_json_object(raw_text)
        cfg = DataclassCodec.decode(WorkerBootstrapConfig, raw_cfg)
    except (OSError, UnicodeDecodeError, ValueError, YscbError, KeyError, TypeError, RecursionError):
        return 2
    # Why: 載入業務碼前鎖定非特權態並啟匯入守門。
    activate_worker_process_host_guard()
    descriptors = cfg.modules
    eff_sdk_catalog = cfg.sdk_catalog if cfg.sdk_catalog else build_sdk_catalog_entries(descriptors)
    ProtectedModuleLoader.register_sdk_catalog(cfg.workspace_root.comparison_key, eff_sdk_catalog)
    fl_router = _build_worker_flight_log_router(
        cfg.workspace_root,
        cfg.daemon_boot_id,
        cfg.flight_log_config,
        eff_env,
        cache_dir=cfg.cache_dir,
    )
    handler = WorkerSubprocessHandler(
        cfg.workspace_root,
        descriptors,
        is_hot_container=cfg.is_hot_container,
        expect_channel=True,
        host_dir=cfg.host_dir,
        dialect=host_dialect,
        daemon_boot_id=cfg.daemon_boot_id,
        flight_log_router=fl_router,
    )
    ep = RpcEndpointInfo(
        pid=os.getpid(),
        host=cfg.host,
        port=cfg.port,
        boot_id=cfg.boot_id,
        auth_token=auth_token,
        workspace_root=cfg.workspace_root,
    )
    ch = connect_and_handshake(ep, handler=handler, connect_timeout_sec=5.0)
    if ch is None:
        handler.close()
        return 1
    handler.bind_channel(ch)
    stop_sigs = (int(signal.SIGTERM), int(signal.SIGBREAK)) if IS_WINDOWS else (int(signal.SIGTERM),)
    with SignalWakeupGuard(stop_sigs, ch.close):
        try:
            ch.wait_until_closed()
        finally:
            handler.close()
            ch.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(worker_main())
