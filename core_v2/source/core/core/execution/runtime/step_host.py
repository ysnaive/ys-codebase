"""職責：跑Tier0與Tier1單步、映射、等價鍵與轉譯。
信任：IPC經編解碼轉契約。
並發：協調器保單次釋閘，先綁單步護重入。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import threading
import time
from typing import Callable, Optional, Sequence, TypeVar
import uuid

from core.execution.lifecycle import (
    StepExecutionResult, TurnExecutionReport, TurnKind, TurnScope, WorkerContainerLifecycle,
)
from core.execution.rpc import InboundCallHandler, RemoteCallOutcome
from core.execution.runtime.contracts import (
    ClientRoutingPolicy, ExecutionPriority, InvokeRequest, ModuleDescriptor, TaskOutcome, TaskRouteSpec,
)
from core.execution.runtime.coordinator import PriorityHandle
from core.execution.runtime.gates import LifecycleReloadGate, compute_coalesce_context_suffix
from core.execution.runtime.module_slot import LocalStepExecutionSpec, StepContextCallbacks
from core.execution.runtime.route_index import RouteIndexRegistry
from core.execution.runtime.services import (
    InvocationCorrelationContext,
    active_invocation_correlation_scope,
    active_step_invocation_scope,
    resolve_active_correlation,
)
from core.metadata.contributes import active_cross_workspace_call_scope
from core.execution.runtime.turn_session import ActiveStepBinding, TurnSessionRegistry, merge_deadlines
from core.execution.runtime.wire import (
    DaemonRpcInvokeReply, WorkerCallbackContext, WorkerCallbackEnvelope, WorkerCallbackReply,
    WorkerCommandEnvelope, WorkerCommandKind, WorkerEquivReply, WorkerMapBatchReply, WorkerStepReply,
)
from core.execution.runtime.worker_pool import HotWorkerPool, WorkerCallSpec
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import MAX_SAFE_WAIT_SEC, CancellationToken, DeadlineGuard, ms_to_safe_sec
from core.foundation.primitives import EventId, HostPath, JsonObject, JsonValue, ModuleId, TaskId, invoke_observer_safely, require_non_none
from core.foundation.profiler import NullProfiler, ProfilerNodeSnapshot, ProfilerSession, decode_profiler_snapshot

_TIER0_CANCEL_GRACE_SEC = 0.20
_TRes = TypeVar("_TRes")


@dataclass(frozen=True, slots=True)
class RawInvokeResult:
    """凍結原始結果，含結果、軌跡與樹"""
    outcome: TaskOutcome[JsonValue]
    invoked_tasks: tuple[tuple[HostPath, TaskId], ...] = ()
    profiler_tree: Optional[ProfilerNodeSnapshot] = None


@dataclass(frozen=True, slots=True)
class StepExecutionEnv:
    """凍結單步環境，含描述子請求與守衛"""
    desc: ModuleDescriptor
    spec: TaskRouteSpec
    step_req: InvokeRequest
    turn: TurnScope
    step_cancel: CancellationToken
    on_progress: Optional[Callable[[JsonObject], None]]
    step_guard: DeadlineGuard = field(default_factory=DeadlineGuard)
    dynamic_deadline_fn: Optional[Callable[[], Optional[float]]] = None
    reload_epoch: int = 0

    def current_guard(self) -> DeadlineGuard:
        """入環境->併靜動態時限->回守衛"""
        dl = merge_deadlines(self.step_guard.deadline, self.dynamic_deadline_fn() if self.dynamic_deadline_fn is not None else None)
        return DeadlineGuard(cancel_token=self.step_cancel, deadline=dl)


@dataclass(frozen=True, slots=True)
class EquivCallContext:
    """凍結等價鍵與映射之回合權杖上下文"""
    turn: Optional[TurnScope] = None
    call_tree_id: str = ""
    is_nested: bool = False
    cancel_token: Optional[CancellationToken] = None
    bypass_reload: bool = False
    guard: DeadlineGuard = field(default_factory=DeadlineGuard)


class WorkerCallbackBridge(InboundCallHandler):
    """隔離Tier1反向回呼之私有處理器"""

    def __init__(self, dispatch_fn: Callable[[WorkerCallbackEnvelope, CancellationToken], WorkerCallbackReply]) -> None:
        """入分派函式->綁私有委派->回橋接"""
        self._dispatch_fn = dispatch_fn

    def on_call(
        self, stream_id: int, payload: JsonObject, ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None], peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入負載->解碼刷收單再派->回元組"""
        _ = (stream_id, emit_progress)
        try:
            env = DataclassCodec.decode_envelope(WorkerCallbackEnvelope, payload)
        except YscbError as exc:
            return (False, DataclassCodec.encode_envelope(WorkerCallbackReply(ok=False, error=exc.detail)))
        if not ack_accepted():
            return (False, {"ok": False})
        return (True, DataclassCodec.encode_envelope(self._dispatch_fn(env, peer_cancel_token)))


class Tier0HostExitCoordinator:
    """協調Tier0逾時脫鉤背景執行緒與主呼叫端誰最後完成閘門與資源清理之單次鎖定器；以_lock保護。"""

    def __init__(self, cleanup_fn: Callable[[], object]) -> None:
        """入cleanup_fn -> 初始化Lock與衍生/完成/脫鉤三布林旗標 -> 回None。"""
        self._cleanup_fn = cleanup_fn
        self._lock = threading.Lock()
        self._spawned = self._worker_done = self._caller_detached = False

    def mark_worker_spawned(self) -> None:
        """入self -> 持_lock標記Tier0工作執行緒已成功啟動 -> 回None。"""
        with self._lock:
            self._spawned = True

    def rollback_unspawned(self) -> None:
        """入self -> 執行緒啟動失敗時持_lock復原_spawned為False -> 回None。"""
        with self._lock:
            self._spawned = False

    def worker_exit(self) -> None:
        """入self -> 持_lock標記工作執行緒結束，若呼叫端已逾時脫鉤則由工作端補跑cleanup_fn -> 回None。"""
        with self._lock:
            self._worker_done = True
            run_now = self._caller_detached
        if run_now:
            self._cleanup_fn()

    def caller_exit(self) -> None:
        """入self -> 持_lock判定若工作執行緒仍在跑則標記脫鉤交棒，否則由呼叫端立即執行cleanup_fn -> 回None。"""
        with self._lock:
            # Why: Tier 0 逾時脫鉤時若工作執行緒尚未結束，須延後由工作執行緒尾端釋放閘門與會話，防止資源提前卸載。
            if self._spawned and not self._worker_done:
                self._caller_detached = True
                return
        self._cleanup_fn()
def cancelled_task_outcome(token: CancellationToken, source_task: Optional[str]) -> TaskOutcome[JsonValue]:
    """入CancellationToken與來源任務名 -> 依是否搶佔區分TASK_PREEMPTED或TASK_CANCELLED封裝失敗結果 -> 回TaskOutcome。"""
    c_code = ErrorCode.TASK_PREEMPTED if token.is_preempted else ErrorCode.TASK_CANCELLED
    return TaskOutcome(ok=False, error=ErrorDetail(code=c_code, message=token.reason or "Task cancelled", source_task=source_task))


def safe_invoke_progress(cb: Optional[Callable[[JsonObject], None]], payload: JsonObject) -> None:
    """入選配進度回呼與負載字典 -> 非空時以invoke_observer_safely隔離回呼異常發送進度 -> 回None。"""
    if cb is not None:
        invoke_observer_safely(lambda: cb(payload))


def default_nested_routing_policy(is_cross_ws: bool, parent_policy: ClientRoutingPolicy) -> ClientRoutingPolicy:
    """入跨倉旗標與父路由策略 -> 跨倉固定回AUTO_NO_SPAWN，同倉保留FORCE_COLD否則回AUTO -> 回ClientRoutingPolicy。"""
    if is_cross_ws:
        return ClientRoutingPolicy.AUTO_NO_SPAWN
    return ClientRoutingPolicy.FORCE_COLD if parent_policy == ClientRoutingPolicy.FORCE_COLD else ClientRoutingPolicy.AUTO_SPAWN


def decode_tier1_mapper_outcome(out: RemoteCallOutcome, eff_cancel: CancellationToken, task_id: TaskId) -> WorkerMapBatchReply:
    """入RPC結果、取消權杖與TaskId -> 解碼WorkerMapBatchReply並轉譯取消、當機或協定錯誤 -> 回WorkerMapBatchReply。"""
    sid = str(task_id)
    if eff_cancel.is_cancelled and out.result_payload is None:
        c_code = ErrorCode.TASK_PREEMPTED if eff_cancel.is_preempted else ErrorCode.TASK_CANCELLED
        return WorkerMapBatchReply(ok=False, error=ErrorDetail(c_code, eff_cancel.reason or c_code.value, source_task=sid))
    if out.transport_lost:
        return WorkerMapBatchReply(ok=False, error=ErrorDetail(ErrorCode.WORKER_CRASHED, f"Mapper worker crashed for {task_id}", source_task=sid))
    if out.error_code is not None:
        return WorkerMapBatchReply(ok=False, error=ErrorDetail(out.error_code, out.error_message or out.error_code.value, source_task=sid))
    if out.result_payload is None:
        return WorkerMapBatchReply(ok=False, error=ErrorDetail(ErrorCode.WORKER_CRASHED, f"Mapper worker failed for {task_id}", source_task=sid))
    try:
        reply = DataclassCodec.decode_envelope(WorkerMapBatchReply, out.result_payload)
    except YscbError as exc:
        return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(sid))
    if not reply.ok:
        return WorkerMapBatchReply(ok=False, error=(reply.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Mapper error")).with_fallback_task(sid))
    return reply


def _strip_wire_profiler_tree(payload: JsonObject) -> tuple[JsonObject, Optional[JsonValue]]:
    """入RPC字典負載 -> 剝離頂層profiler_tree欄位並回傳乾淨業務字典與原始剖析樹 -> 回(JsonObject, JsonValue)。"""
    if "profiler_tree" not in payload:
        return (payload, None)
    raw_tree = payload["profiler_tree"]
    cleaned = {k: v for k, v in payload.items() if k != "profiler_tree"}
    return (cleaned, raw_tree)


def translate_remote_daemon_outcome(
    outcome: Optional[RemoteCallOutcome], cancel_token: CancellationToken, fallback_task: str,
) -> Optional[RawInvokeResult]:
    """入選配RemoteCallOutcome、取消權杖與任務名 -> 解碼Daemon回覆信封與剖析樹，未收單斷線回None供冷回退 -> 回RawInvokeResult或None。"""
    if outcome is None:
        return RawInvokeResult(cancelled_task_outcome(cancel_token, fallback_task)) if cancel_token.is_cancelled else None
    if not outcome.was_accepted:
        if cancel_token.is_cancelled:
            return RawInvokeResult(cancelled_task_outcome(cancel_token, fallback_task))
        if outcome.error_code in (ErrorCode.CODEC_VALIDATION_FAILED, ErrorCode.PAYLOAD_TOO_LARGE, ErrorCode.TASK_CANCELLED, ErrorCode.TASK_PREEMPTED, ErrorCode.TASK_TIMEOUT):
            return RawInvokeResult(TaskOutcome(ok=False, error=ErrorDetail(outcome.error_code, outcome.error_message or outcome.error_code.value, source_task=fallback_task)))
        return None
    if outcome.transport_lost:
        return RawInvokeResult(TaskOutcome(ok=False, error=ErrorDetail(ErrorCode.TRANSPORT_LOST, outcome.error_message or "Daemon connection lost after CALL_ACCEPTED; refusing automatic re-run.", source_task=fallback_task), executed_hot=True))
    if outcome.error_code is not None:
        return RawInvokeResult(TaskOutcome(ok=False, error=ErrorDetail(outcome.error_code, outcome.error_message or outcome.error_code.value, source_task=fallback_task), executed_hot=True))
    if outcome.result_payload is None:
        return None
    cleaned_payload, raw_tree = _strip_wire_profiler_tree(outcome.result_payload)
    try:
        reply = DataclassCodec.decode_envelope(DaemonRpcInvokeReply, cleaned_payload)
    except YscbError as exc:
        return RawInvokeResult(TaskOutcome(ok=False, error=exc.detail.with_fallback_task(fallback_task), executed_hot=True))
    err = reply.error.with_fallback_task(fallback_task) if reply.error is not None else None
    decoded_tree = decode_profiler_snapshot(raw_tree)
    return RawInvokeResult(
        TaskOutcome(
            ok=reply.ok, value=reply.raw_value, error=err, event_diagnostics=reply.event_diagnostics,
            teardown_diagnostics=reply.teardown_diagnostics, coalesced=reply.coalesced, executed_hot=True,
            rendered_text=reply.rendered_text, exit_code=reply.exit_code,
        ),
        reply.invoked_tasks,
        decoded_tree,
    )


def _step_reply_to_result(task_id: TaskId, reply: WorkerStepReply) -> StepExecutionResult[JsonValue]:
    """入TaskId與WorkerStepReply -> 將成功輸出或失敗錯誤連同已提交事件與退出碼轉為StepExecutionResult -> 回單步結果。"""
    if reply.ok:
        return StepExecutionResult(
            ok=True,
            outcome=reply.raw_output,
            committed_events=reply.committed_events,
            rendered_text=reply.rendered_text,
            exit_code=reply.exit_code,
        )
    err = (reply.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Step {task_id} failed")).with_fallback_task(str(task_id))
    return StepExecutionResult(ok=False, error=err, preempted=reply.preempted, fatal_abort_turn=reply.fatal_abort_turn, committed_events=reply.committed_events)


def map_tier1_remote_outcome(
    task_id: TaskId, out: RemoteCallOutcome, step_cancel: CancellationToken,
) -> tuple[StepExecutionResult[JsonValue], tuple[ErrorDetail, ...]]:
    """入TaskId、RemoteCallOutcome與單步取消權杖 -> 解碼WorkerStepReply與剖析樹並映射超時/取消/崩潰錯誤 -> 回(單步結果, 剖析樹)。"""
    decoded_reply: Optional[WorkerStepReply] = None
    if out.error_code is None and not out.transport_lost and out.result_payload is not None:
        cleaned_payload, _raw_tree = _strip_wire_profiler_tree(out.result_payload)
        try:
            decoded_reply = DataclassCodec.decode_envelope(WorkerStepReply, cleaned_payload)
        except YscbError as exc:
            return (StepExecutionResult(ok=False, error=exc.detail.with_fallback_task(str(task_id))), ())
        if decoded_reply.fatal_abort_turn:
            return (_step_reply_to_result(task_id, decoded_reply), decoded_reply.teardown_diagnostics)
    if step_cancel.is_cancelled and out.error_code not in (ErrorCode.TASK_TIMEOUT, ErrorCode.PAYLOAD_TOO_LARGE):
        code = ErrorCode.TASK_PREEMPTED if step_cancel.is_preempted else ErrorCode.TASK_CANCELLED
        td = decoded_reply.teardown_diagnostics if decoded_reply is not None else ()
        return (StepExecutionResult(ok=False, preempted=step_cancel.is_preempted, error=ErrorDetail(code, step_cancel.reason or "Step cancelled", source_task=str(task_id))), td)
    if out.error_code is not None:
        return (StepExecutionResult(ok=False, preempted=(out.error_code == ErrorCode.TASK_PREEMPTED), error=ErrorDetail(out.error_code, out.error_message or out.error_code.value, source_task=str(task_id))), ())
    if decoded_reply is None:
        code = ErrorCode.TRANSPORT_LOST if out.was_accepted else ErrorCode.WORKER_CRASHED
        return (StepExecutionResult(ok=False, error=ErrorDetail(code, "Tier 1 worker connection lost", source_task=str(task_id))), ())
    return (_step_reply_to_result(task_id, decoded_reply), decoded_reply.teardown_diagnostics)


def report_to_outcome(report: TurnExecutionReport, *, is_hot: bool, fallback_task: str) -> TaskOutcome[JsonValue]:
    """入TurnExecutionReport、熱執行旗標與任務名 -> 合併主結果、致命事件錯與拆卸診斷為外部TaskOutcome -> 回TaskOutcome。"""
    prim = report.primary_result
    ferr = report.fatal_event_error
    ok = ferr is None and prim.ok
    raw_err = ferr if ferr is not None else (None if prim.ok else prim.error)
    err = raw_err.with_fallback_task(fallback_task) if (raw_err is not None and fallback_task) else raw_err
    return TaskOutcome(
        ok=ok, value=prim.outcome if ok else None, error=err,
        event_diagnostics=report.event_diagnostics, teardown_diagnostics=report.teardown_diagnostics,
        coalesced=prim.coalesced, executed_hot=is_hot,
        rendered_text=prim.rendered_text if ok else None,
        exit_code=prim.exit_code if ok else None,
    )
def _wait_tier0_done_or_cancel(
    done_ev: threading.Event,
    wake_ev: threading.Event,
    step_cancel: CancellationToken,
    timeout_sec: Optional[float],
    *,
    deadline_fn: Optional[Callable[[], Optional[float]]] = None,
) -> bool:
    """入完成事件、喚醒事件、取消權杖與動態期限 -> 掛載取消喚醒迴圈等待完成或逾時取消 -> 完成回True，中斷回False。"""
    safe_tmo = min(MAX_SAFE_WAIT_SEC, max(0.0, timeout_sec)) if timeout_sec is not None else None
    unreg = step_cancel.register_callback(lambda _p, _r: wake_ev.set())
    try:
        if deadline_fn is None:
            if not done_ev.is_set() and not step_cancel.is_cancelled:
                wake_ev.wait(timeout=safe_tmo)
        else:
            while not done_ev.is_set() and not step_cancel.is_cancelled:
                cur_dl = deadline_fn()
                if cur_dl is None:
                    wake_ev.wait(timeout=0.05)
                else:
                    rem = cur_dl - time.monotonic()
                    if rem <= 0.0:
                        re_dl = deadline_fn()
                        if re_dl is not None and time.monotonic() >= re_dl:
                            break
                        continue
                    wake_ev.wait(timeout=min(MAX_SAFE_WAIT_SEC, max(0.005, rem)))
                if not done_ev.is_set() and not step_cancel.is_cancelled:
                    wake_ev.clear()
        if done_ev.is_set():
            return True
        if step_cancel.is_cancelled:
            rem_g = _TIER0_CANCEL_GRACE_SEC if timeout_sec is None else min(_TIER0_CANCEL_GRACE_SEC, max(0.01, timeout_sec))
            done_ev.wait(timeout=rem_g)
        return done_ev.is_set()
    finally:
        unreg()


def _run_tier0_bounded(
    fn: Callable[[], _TRes],
    guard: DeadlineGuard,
    cancel_token: CancellationToken,
    default_timeout_ms: int,
    task_id: TaskId,
    label: str,
    *,
    exit_coord: Optional[Tier0HostExitCoordinator] = None,
    turn: Optional[TurnScope] = None,
    step_corr: Optional[InvocationCorrelationContext] = None,
    parent_mod: Optional[ModuleId] = None,
    call_tree_id: str = "",
    is_cross_ws_caller: bool = False,
) -> _TRes:
    """入閉包fn、時限守衛與退出協調器 -> 注入三層呼叫上下文TLS並以守護執行緒限時執行，逾時脫鉤時延後閘門與冷槽回收 -> 回結果或拋錯。"""
    tmo_ms = guard.remaining_ms(default_timeout_ms, expired_message=f"{label} timed out for '{task_id}'")
    done_ev, wake_ev = threading.Event(), threading.Event()
    outcome_box: list[_TRes] = []
    err_box: list[BaseException] = []

    def _worker() -> None:
        try:
            if step_corr is not None:
                with (
                    active_invocation_correlation_scope(step_corr),
                    active_step_invocation_scope(parent_mod, call_tree_id),
                    active_cross_workspace_call_scope(is_cross_ws_caller),
                ):
                    outcome_box.append(fn())
            else:
                with (
                    active_step_invocation_scope(parent_mod, call_tree_id),
                    active_cross_workspace_call_scope(is_cross_ws_caller),
                ):
                    outcome_box.append(fn())
        except BaseException as exc:
            err_box.append(exc)
        finally:
            done_ev.set()
            wake_ev.set()
            if exit_coord is not None:
                exit_coord.worker_exit()

    if exit_coord is not None:
        exit_coord.mark_worker_spawned()
    try:
        threading.Thread(target=_worker, name=f"yscb-t0-{label}-{task_id}", daemon=True).start()
    except BaseException:
        if exit_coord is not None:
            exit_coord.rollback_unspawned()
        raise
    if not _wait_tier0_done_or_cancel(done_ev, wake_ev, cancel_token, ms_to_safe_sec(tmo_ms)):
        if not done_ev.is_set() and turn is not None and turn.kind == TurnKind.COLD:
            turn.scoped_stack.push_closeable(
                f"t0_bounded_join.{label}.{task_id}",
                lambda: (done_ev.wait(timeout=3.0), None)[1],
            )
        if cancel_token.is_cancelled:
            raise TaskCancelledException(
                cancel_token.reason or f"{label} cancelled",
                preempted=cancel_token.is_preempted,
                source_task=str(task_id),
            )
        raise YscbError(
            ErrorCode.TASK_TIMEOUT,
            f"{label} timed out after {tmo_ms}ms for '{task_id}'",
            source_task=str(task_id),
        )
    if err_box:
        raise err_box[0]
    return outcome_box[0]


def _handle_unfinished_tier0_step(
    spec: TaskRouteSpec, turn: TurnScope, done_ev: threading.Event, step_cancel: CancellationToken,
) -> tuple[StepExecutionResult[JsonValue], Optional[threading.Event]]:
    """入路由規格、TurnScope、完成事件與取消權杖 -> 觸發取消寬限等待，未停則推入回合清理棧並回傳逾時/取消結果 -> 回(結果, True)。"""
    was_cancelled = step_cancel.is_cancelled
    if not was_cancelled:
        step_cancel.cancel(reason=f"Timed out after {spec.timeout_ms}ms")
        done_ev.wait(timeout=0.03)
    if not done_ev.is_set() and turn.kind == TurnKind.COLD:
        turn.scoped_stack.push_closeable(f"t0_join.{spec.task_id}", lambda: (done_ev.wait(timeout=3.0), None)[1])
    code = (ErrorCode.TASK_PREEMPTED if step_cancel.is_preempted else ErrorCode.TASK_CANCELLED) if was_cancelled else ErrorCode.TASK_TIMEOUT
    msg = (step_cancel.reason or "Step cancelled") if was_cancelled else f"Task '{spec.task_id}' timed out after {spec.timeout_ms}ms"
    res = StepExecutionResult(ok=False, preempted=(was_cancelled and step_cancel.is_preempted), error=ErrorDetail(code, msg, source_task=str(spec.task_id)))
    return (res, None if done_ev.is_set() else done_ev)


def _finalize_tier0_reply(task_id: TaskId, reply: WorkerStepReply, step_cancel: CancellationToken) -> StepExecutionResult[JsonValue]:
    """入TaskId、WorkerStepReply與取消權杖 -> 優先保留致命中止錯，否則覆寫取消/搶佔狀態轉為單步結果 -> 回StepExecutionResult。"""
    if reply.fatal_abort_turn:
        return _step_reply_to_result(task_id, reply)
    if step_cancel.is_cancelled:
        code = ErrorCode.TASK_PREEMPTED if step_cancel.is_preempted else ErrorCode.TASK_CANCELLED
        return StepExecutionResult(ok=False, preempted=step_cancel.is_preempted, error=ErrorDetail(code, step_cancel.reason or "Step cancelled", source_task=str(task_id)))
    return _step_reply_to_result(task_id, reply)


class StepHostRunner:
    """統一驅動Tier0執行緒宿主與Tier1子進程池單步執行、事件批次映射與等價鍵計算之執行器；_fg_lock護前景計數。"""

    def __init__(
        self, *, is_daemon_host: bool, tier1_pool: HotWorkerPool, container: WorkerContainerLifecycle,
        gates: LifecycleReloadGate, routes: RouteIndexRegistry, sessions: TurnSessionRegistry,
    ) -> None:
        """入常駐旗標、HotWorkerPool、容器狀態機、閘門、路由與會話表 -> 初始化前景計數鎖與元件引用 -> 回None。"""
        self._is_daemon_host = is_daemon_host
        self._tier1_pool, self._container, self._gates, self._routes, self._sessions = (
            tier1_pool, container, gates, routes, sessions
        )
        self._fg_lock = threading.Lock()
        self._active_fg_steps = 0

    def _inc_foreground_steps(self, delta: int) -> None:
        # Why: 以極輕量鎖維護活躍前景單步數，供背景任務無阻塞探測前景爭用並主動讓路。
        """入增減量delta -> 持_fg_lock更新非負活躍前景單步計數 -> 回None。"""
        with self._fg_lock:
            self._active_fg_steps = max(0, self._active_fg_steps + delta)

    def _has_active_foreground_steps(self) -> bool:
        """入self -> 持_fg_lock查詢目前是否有活躍前景單步在途 -> 回bool。"""
        with self._fg_lock:
            return self._active_fg_steps > 0

    def dispatch_to_host(
        self, env: StepExecutionEnv, priority_getter: PriorityHandle, effective_cancel: CancellationToken,
        callbacks_factory: Callable[[StepExecutionEnv, PriorityHandle], StepContextCallbacks],
        *, forbid_retiring_wait: bool = False,
    ) -> tuple[StepExecutionResult[JsonValue], Optional[threading.Event]]:
        """入單步環境、優先級柄、取消權杖與回呼工廠 -> 綁定活躍步驟與宿主閘門後分流Tier0或Tier1執行 -> 回(結果, 脫鉤事件, 剖析樹)。"""
        attempt_cancel, detach_attempt = CancellationToken.combine(effective_cancel)
        active_env = replace(env, step_cancel=attempt_cancel, step_guard=DeadlineGuard(cancel_token=attempt_cancel, deadline=env.step_guard.deadline))
        tid = active_env.turn.turn_id
        ctree = active_env.step_req.propagation.call_tree_id or tid
        mod_id = active_env.desc.module_id
        self._sessions.get_or_bind_turn_session(active_env.turn, retain=True)
        is_fg_step = active_env.turn.kind != TurnKind.HOT_BACKGROUND
        if is_fg_step:
            self._inc_foreground_steps(1)
        self._gates.enter_host_step(mod_id, tid, ctree)

        def _on_host_step_exit() -> None:
            if is_fg_step:
                self._inc_foreground_steps(-1)
            self._gates.exit_host_step(mod_id, tid, ctree)
            self._sessions.release_turn_session(tid)

        exit_coord = Tier0HostExitCoordinator(_on_host_step_exit)
        host_ok = False
        try:
            if active_env.desc.venv_python is None:
                res, gev = self._run_tier0_step(active_env, priority_getter, exit_coord, callbacks_factory)
            else:
                res, gev = self._run_tier1_step(active_env, priority_getter, forbid_retiring_wait=forbid_retiring_wait)
            host_ok = res.ok
            return (res, gev)
        finally:
            detach_attempt()
            if not host_ok and not attempt_cancel.is_cancelled:
                attempt_cancel.cancel(reason="Host step terminated")
            exit_coord.caller_exit()

    def is_reentrant_retiring(self, req: InvokeRequest) -> bool:
        """入InvokeRequest -> 查詢目標任務是否屬正在退役排空群組之同樹重入呼叫 -> 回bool。"""
        prop = req.propagation
        return self._routes.is_reentrant_retiring_for_module(req.task_id, self._tier1_pool.has_reentrant_retiring_turn, prop.turn_id or "", prop.call_tree_id or "")
    def _run_tier0_step(
        self, env: StepExecutionEnv, priority_getter: PriorityHandle,
        exit_coord: Tier0HostExitCoordinator, callbacks_factory: Callable[[StepExecutionEnv, PriorityHandle], StepContextCallbacks],
    ) -> tuple[StepExecutionResult[JsonValue], Optional[threading.Event]]:
        """入單步環境、優先級柄與退出協調器 -> 啟動受監管Tier0執行緒跑本地槽步驟並處理逾時脫鉤與剖析合併 -> 回三元組結果。"""
        spec, step_req, turn, step_cancel = env.spec, env.step_req, env.turn, env.step_cancel
        if spec.timeout_ms is not None and spec.timeout_ms <= 0:
            return (StepExecutionResult(ok=False, error=ErrorDetail(ErrorCode.TASK_TIMEOUT, "Step timed out immediately")), None)
        is_bg_turn = turn.kind == TurnKind.HOT_BACKGROUND or step_req.priority == ExecutionPriority.BACKGROUND

        def _fg_waiters_probe() -> bool:
            if not is_bg_turn:
                return False
            if priority_getter() == ExecutionPriority.FOREGROUND:
                return True
            if self._has_active_foreground_steps():
                return True
            fg_turns, _bg_turns = self._sessions.active_turn_breakdown()
            return fg_turns > 0

        local_spec = LocalStepExecutionSpec(
            task_id=spec.task_id, raw_input=step_req.raw_input, caller_cwd=step_req.caller_cwd,
            caller_env=step_req.caller_env, base_lineage=step_req.propagation.lineage,
            cancel_token=step_cancel, priority_getter=priority_getter,
            callbacks=callbacks_factory(env, priority_getter), interactive_tty=spec.interactive_tty,
            include_presentation=step_req.include_presentation,
            skip_module_init=step_req.skip_module_init,
            foreground_waiters_probe=_fg_waiters_probe,
        )
        slots = self._sessions.slots_for_turn(turn)
        fallback_spec_tmo = None if env.dynamic_deadline_fn is not None else spec.timeout_ms
        try:
            eff_tmo = env.current_guard().remaining_ms(fallback_spec_tmo)
        except YscbError as exc:
            return (StepExecutionResult(ok=False, error=exc.detail.with_fallback_task(str(spec.task_id))), None)
        if eff_tmo is not None and eff_tmo <= 0:
            return (StepExecutionResult(ok=False, error=ErrorDetail(ErrorCode.TASK_TIMEOUT, "Step timed out immediately", source_task=str(spec.task_id))), None)
        holder: list[WorkerStepReply] = []
        escaped_base: list[BaseException] = []
        done_ev, wake_ev = threading.Event(), threading.Event()

        c_stack = step_req.propagation.call_stack
        is_cross_ws_caller = len(c_stack) >= 2 and any(ws != step_req.workspace_root for ws, _ in c_stack[:-1])
        direct_cross_ws = len(c_stack) >= 2 and c_stack[-2][0] != step_req.workspace_root
        parent_mod = c_stack[-2][1].module_id if (len(c_stack) >= 2 and not direct_cross_ws) else None
        eff_ctree_id = step_req.propagation.call_tree_id or turn.turn_id
        parent_corr = resolve_active_correlation()
        child_prof: Optional[ProfilerSession] = None
        if parent_corr is not None and not isinstance(parent_corr.profiler, NullProfiler):
            eff_track_mem = step_req.profile_mem or step_req.propagation.profile_mem or (
                isinstance(parent_corr.profiler, ProfilerSession) and parent_corr.profiler.track_memory
            )
            child_prof = ProfilerSession(root_name="Tier0", track_memory=eff_track_mem)
            step_corr = replace(parent_corr, task_id=spec.task_id.value, profiler=child_prof)
        elif parent_corr is not None:
            step_corr = replace(parent_corr, task_id=spec.task_id.value)
        else:
            step_corr = InvocationCorrelationContext(
                trace_id=eff_ctree_id,
                task_id=spec.task_id.value,
                exec_mode="hot" if self._is_daemon_host else "cold",
            )

        def _worker_main() -> None:
            try:
                with (
                    active_invocation_correlation_scope(step_corr),
                    active_step_invocation_scope(parent_mod, eff_ctree_id),
                    active_cross_workspace_call_scope(is_cross_ws_caller),
                ):
                    rep_w = slots.execute_step_locally(local_spec)
                holder.append(rep_w)
                self._sessions.record_step_teardown_diags(turn, rep_w.teardown_diagnostics)
            except BaseException as base_exc:
                escaped_base.append(base_exc)
            finally:
                done_ev.set()
                wake_ev.set()
                exit_coord.worker_exit()

        exit_coord.mark_worker_spawned()
        try:
            threading.Thread(target=_worker_main, name=f"yscb-t0-{spec.task_id}", daemon=True).start()
        except BaseException:
            exit_coord.rollback_unspawned()
            raise
        dyn_dl_probe: Optional[Callable[[], Optional[float]]] = (
            (lambda: env.current_guard().deadline) if env.dynamic_deadline_fn is not None else None
        )
        finished = _wait_tier0_done_or_cancel(
            done_ev,
            wake_ev,
            step_cancel,
            ms_to_safe_sec(eff_tmo) if eff_tmo is not None else None,
            deadline_fn=dyn_dl_probe,
        )
        if child_prof is not None and parent_corr is not None:
            for sub_node in child_prof.snapshot().children:
                parent_corr.profiler.merge_subtree(sub_node)
        if not finished:
            return _handle_unfinished_tier0_step(replace(spec, timeout_ms=eff_tmo), turn, done_ev, step_cancel)
        if not holder:
            msg = safe_exception_summary(escaped_base[0]) if escaped_base else "Tier 0 worker exited without reply"
            return (StepExecutionResult(ok=False, error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, msg, source_task=str(spec.task_id))), None)
        return (_finalize_tier0_reply(spec.task_id, holder[0], step_cancel), None)

    def _run_tier1_step(
        self, env: StepExecutionEnv, priority_getter: PriorityHandle, *, forbid_retiring_wait: bool,
    ) -> tuple[StepExecutionResult[JsonValue], Optional[threading.Event]]:
        """入單步環境、優先級柄與禁等退役旗標 -> 組裝RUN_STEP信封派發熱池或冷單次venv宿主並解碼結果 -> 回三元組結果。"""
        desc, spec, step_req, turn, step_cancel = env.desc, env.spec, env.step_req, env.turn, env.step_cancel
        fallback_t1_tmo = None if env.dynamic_deadline_fn is not None else spec.timeout_ms
        try:
            eff_tmo = env.current_guard().remaining_ms(fallback_t1_tmo)
        except YscbError as exc:
            return (StepExecutionResult(ok=False, error=exc.detail.with_fallback_task(str(spec.task_id))), None)
        prop, srid = step_req.propagation, uuid.uuid4().hex
        ctree = prop.call_tree_id or turn.turn_id
        eff_profile_mem = step_req.profile_mem or prop.profile_mem
        auth_prop = replace(prop, turn_id=turn.turn_id, call_tree_id=ctree, profile_mem=eff_profile_mem)
        cb_ctx = WorkerCallbackContext(
            propagation=auth_prop,
            caller_cwd=step_req.caller_cwd, caller_env=step_req.caller_env,
            parent_routing_policy=step_req.routing_policy, step_run_id=srid,
        )
        cmd = WorkerCommandEnvelope(
            action=WorkerCommandKind.RUN_STEP, step_run_id=srid, task_id=spec.task_id,
            raw_input=step_req.raw_input, caller_cwd=step_req.caller_cwd, caller_env=step_req.caller_env,
            lineage=prop.lineage, priority=priority_getter(), interactive_tty=spec.interactive_tty, callback_context=cb_ctx,
            profile_mem=eff_profile_mem, trace_id=ctree, exec_mode="worker",
            include_presentation=step_req.include_presentation,
            skip_module_init=step_req.skip_module_init,
            is_background_turn=(turn.kind == TurnKind.HOT_BACKGROUND),
        )
        parent_req = replace(step_req, propagation=replace(prop, call_stack=prop.call_stack[:-1]))
        call_spec = WorkerCallSpec(
            group_descriptors=self._routes.collect_group_descriptors(desc), command=cmd,
            on_progress=env.on_progress, cancel_token=step_cancel, priority_handle=priority_getter,
            timeout_ms=eff_tmo, inherit_tty=(spec.interactive_tty and turn.kind == TurnKind.COLD),
            turn_id=turn.turn_id, call_tree_id=ctree, forbid_retiring_wait=forbid_retiring_wait,
            bypass_reload_gate=self._gates.is_request_reload_exempt(parent_req, self.is_reentrant_retiring),
            deadline_fn=(lambda: env.current_guard().deadline) if env.dynamic_deadline_fn is not None else None,
        )
        step_bind = ActiveStepBinding(
            cancel_token=step_cancel,
            prio_handle=priority_getter,
            turn_id=turn.turn_id,
            propagation=auth_prop,
            parent_routing_policy=step_req.routing_policy,
            approval_scope=step_req.approval_scope,
            allow_conditional=step_req.allow_conditional,
            deadline_fn=lambda: env.current_guard().deadline,
            correlation=resolve_active_correlation(),
        )
        self._sessions.bind_active_step(srid, step_bind)
        try:
            out, release_guard = (
                self._sessions.cold_venv_for_turn(turn).run_once_with_guard(call_spec, turn.scoped_stack)
                if turn.kind == TurnKind.COLD else self._tier1_pool.call_worker_with_guard(call_spec)
            )
        finally:
            self._sessions.unbind_active_step(srid)
        step_res, td_diags = map_tier1_remote_outcome(spec.task_id, out, step_cancel)
        if step_res.error is not None and step_res.error.code == ErrorCode.MODULE_DEGRADED and turn.kind != TurnKind.COLD:
            self._container.record_degraded(desc.module_id, step_res.error)
        self._sessions.record_step_teardown_diags(turn, td_diags)
        return (step_res, release_guard)
    def _build_auxiliary_tier0_corr(self, task_id: TaskId, call_tree_id: str) -> InvocationCorrelationContext:
        """入TaskId與呼叫樹ID -> 繼承外層關聯上下文並替換為NullProfiler防跨執行緒剖析競爭，無外層時新建 -> 回InvocationCorrelationContext。"""
        parent_corr = resolve_active_correlation()
        if parent_corr is not None:
            return replace(parent_corr, task_id=task_id.value, profiler=NullProfiler())
        return InvocationCorrelationContext(
            trace_id=call_tree_id,
            task_id=task_id.value,
            exec_mode="hot" if self._is_daemon_host else "cold",
        )

    def map_event_batch(
        self, desc: ModuleDescriptor, task_id: TaskId, event_id: EventId,
        filtered_payloads: Sequence[JsonObject], ctx: EquivCallContext,
    ) -> WorkerMapBatchReply:
        """入模組描述子、TaskId、EventId與過濾後負載 -> 分流本地槽或Tier1子進程執行訂閱批次映射 -> 回WorkerMapBatchReply。"""
        turn = require_non_none(ctx.turn)
        eff_ctree = ctx.call_tree_id or turn.turn_id
        eff_cancel = ctx.cancel_token or turn.cancel_token
        if desc.venv_python is None:
            self._sessions.get_or_bind_turn_session(turn, retain=True)
            self._gates.enter_host_step(desc.module_id, turn.turn_id, eff_ctree)
            exit_coord = Tier0HostExitCoordinator(
                lambda: (
                    self._gates.exit_host_step(desc.module_id, turn.turn_id, eff_ctree),
                    self._sessions.release_turn_session(turn.turn_id),
                )
            )
            try:
                slots = self._sessions.slots_for_turn(turn)
                step_corr = self._build_auxiliary_tier0_corr(task_id, eff_ctree)
                return _run_tier0_bounded(
                    lambda: slots.map_batch_locally(task_id, event_id, filtered_payloads),
                    ctx.guard,
                    eff_cancel,
                    10000,
                    task_id,
                    "Event mapper",
                    exit_coord=exit_coord,
                    turn=turn,
                    step_corr=step_corr,
                    parent_mod=None,
                    call_tree_id=eff_ctree,
                    is_cross_ws_caller=False,
                )
            except TaskCancelledException as exc:
                if turn.cancel_token.is_cancelled:
                    raise
                return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
            except YscbError as exc:
                return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
            finally:
                exit_coord.caller_exit()
        with self._gates.host_step_scope(desc.module_id, turn.turn_id, eff_ctree):
            cmd = WorkerCommandEnvelope(action=WorkerCommandKind.MAP_BATCH, task_id=task_id, event_id=event_id, event_payloads=tuple(filtered_payloads))
            try:
                map_tmo = ctx.guard.remaining_ms(10000)
            except YscbError as exc:
                return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
            call_spec = WorkerCallSpec(
                group_descriptors=self._routes.collect_group_descriptors(desc), command=cmd, cancel_token=eff_cancel,
                timeout_ms=map_tmo, turn_id=turn.turn_id, call_tree_id=eff_ctree,
                bypass_reload_gate=self._gates.has_turn_or_tree_exempt(turn.turn_id, eff_ctree),
            )
            return self._invoke_tier1_mapper(desc, task_id, turn, eff_cancel, call_spec)

    def _invoke_tier1_mapper(
        self, desc: ModuleDescriptor, task_id: TaskId, turn: TurnScope,
        eff_cancel: CancellationToken, call_spec: WorkerCallSpec,
    ) -> WorkerMapBatchReply:
        """入描述子、TaskId、TurnScope與WorkerCallSpec -> 呼叫熱池或冷venv執行MAP_BATCH並於崩潰時記模組降級 -> 回WorkerMapBatchReply。"""
        try:
            out = (
                self._sessions.cold_venv_for_turn(turn).run_once_with_guard(call_spec, turn.scoped_stack)[0]
                if turn.kind == TurnKind.COLD else self._tier1_pool.call_worker_with_guard(call_spec)[0]
            )
            res_map = decode_tier1_mapper_outcome(out, eff_cancel, task_id)
            if res_map.error is not None and res_map.error.code == ErrorCode.MODULE_DEGRADED and turn.kind != TurnKind.COLD:
                self._container.record_degraded(desc.module_id, res_map.error)
            return res_map
        except TaskCancelledException as exc:
            if turn.cancel_token.is_cancelled:
                raise
            return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
        except YscbError as exc:
            return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
        except (Exception, SystemExit, GeneratorExit) as exc:
            err = ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Event mapper failed for {task_id}: {safe_exception_summary(exc)}", source_task=str(task_id))
            return WorkerMapBatchReply(ok=False, error=err)

    def compute_isolated_equiv_key(self, req: InvokeRequest, ctx: EquivCallContext) -> str:
        """入InvokeRequest與EquivCallContext -> 結合路由隔離計算單飛正規化輸入雜湊與安全上下文後綴 -> 回等價鍵str或拋錯。"""
        entry = self._routes.lookup(req.task_id)
        if entry is None:
            base_key = f"{req.task_id}:{DataclassCodec.canonical_hash(req.raw_input)}"
        elif entry[0].venv_python is None:
            base_key = self._compute_tier0_equiv_key(entry[0], req, ctx)
        else:
            base_key = self._compute_tier1_equiv_key(entry[0], req, ctx)
        ctx_suf = compute_coalesce_context_suffix(
            req.caller_cwd,
            req.caller_env,
            req.approval_scope,
            req.allow_conditional,
            req.include_presentation,
            req.propagation.lineage,
            bool(req.profile_mem or req.propagation.profile_mem),
        )
        return f"{base_key}|ctx:{ctx_suf}"

    def _compute_tier0_equiv_key(self, desc: ModuleDescriptor, req: InvokeRequest, ctx: EquivCallContext) -> str:
        """入描述子、請求與上下文 -> 等候閘門放行後於受退出協調器與TLS保護之Tier0執行緒計算等價鍵 -> 回鍵字串或拋YscbError。"""
        turn = ctx.turn
        tid = turn.turn_id if turn is not None else ""
        ctree = ctx.call_tree_id or req.propagation.call_tree_id or tid
        eff_tok = ctx.cancel_token or (turn.cancel_token if turn is not None else CancellationToken())
        if self._is_daemon_host and not ctx.bypass_reload and not ctx.is_nested:
            self._gates.wait_for_unquiesced(req, eff_tok, self.is_reentrant_retiring, timeout_ms=ctx.guard.remaining_ms(3000))
        if turn is not None:
            self._sessions.get_or_bind_turn_session(turn, retain=True)
        self._gates.enter_host_step(desc.module_id, tid, ctree)

        def _on_equiv_exit() -> None:
            self._gates.exit_host_step(desc.module_id, tid, ctree)
            if turn is not None:
                self._sessions.release_turn_session(turn.turn_id)

        exit_coord = Tier0HostExitCoordinator(_on_equiv_exit)
        c_stack = req.propagation.call_stack
        is_cross_ws = len(c_stack) >= 1 and any(ws != req.workspace_root for ws, _ in c_stack)
        direct_cross_ws = len(c_stack) >= 1 and c_stack[-1][0] != req.workspace_root
        parent_mod = c_stack[-1][1].module_id if (len(c_stack) >= 1 and not direct_cross_ws) else None
        try:
            slots = self._sessions.slots_for_turn(turn)
            step_corr = self._build_auxiliary_tier0_corr(req.task_id, ctree)
            rep = _run_tier0_bounded(
                lambda: slots.compute_equiv_locally(req.task_id, req.raw_input),
                ctx.guard,
                eff_tok,
                3000,
                req.task_id,
                "Equivalence key",
                exit_coord=exit_coord,
                turn=turn,
                step_corr=step_corr,
                parent_mod=parent_mod,
                call_tree_id=ctree,
                is_cross_ws_caller=is_cross_ws,
            )
            if not rep.ok or not rep.equiv_key:
                err = rep.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Equivalence failed for '{req.task_id}'", source_task=str(req.task_id))
                err.raise_as_exception()
            return rep.equiv_key
        finally:
            exit_coord.caller_exit()

    def _compute_tier1_equiv_key(self, desc: ModuleDescriptor, req: InvokeRequest, ctx: EquivCallContext) -> str:
        """入描述子、請求與上下文 -> 等候閘門放行後發送COMPUTE_EQUIV至Tier1宿主解碼等價鍵 -> 回鍵字串或拋YscbError。"""
        task_id, turn = req.task_id, ctx.turn
        tid = turn.turn_id if turn is not None else ""
        ctree = ctx.call_tree_id or tid
        eff_tok = ctx.cancel_token or (turn.cancel_token if turn is not None else None)
        bypass_rel = ctx.bypass_reload or ctx.is_nested or not self._is_daemon_host
        if not bypass_rel:
            self._gates.wait_for_unquiesced(req, eff_tok or CancellationToken(), self.is_reentrant_retiring, timeout_ms=ctx.guard.remaining_ms(3000))
            found = self._routes.lookup(task_id)
            desc = found[0] if found is not None else desc
        eff_tmo = ctx.guard.remaining_ms(3000)
        with self._gates.host_step_scope(desc.module_id, tid, ctree):
            call_spec = WorkerCallSpec(
                group_descriptors=self._routes.collect_group_descriptors(desc),
                command=WorkerCommandEnvelope(action=WorkerCommandKind.COMPUTE_EQUIV, task_id=task_id, raw_input=req.raw_input),
                cancel_token=eff_tok, timeout_ms=eff_tmo, turn_id=tid, call_tree_id=ctree, bypass_reload_gate=bypass_rel,
            )
            out = self._tier1_pool.call_worker_with_guard(call_spec)[0]
        if (
            eff_tok is not None
            and eff_tok.is_cancelled
            and out.result_payload is None
            and out.error_code not in (ErrorCode.TASK_TIMEOUT, ErrorCode.PAYLOAD_TOO_LARGE)
        ):
            raise TaskCancelledException(
                eff_tok.reason or f"Equivalence key cancelled for '{task_id}'",
                preempted=eff_tok.is_preempted,
                source_task=str(task_id),
            )
        if out.error_code is not None:
            raise YscbError(out.error_code, out.error_message or out.error_code.value, source_task=str(task_id))
        if out.transport_lost or out.result_payload is None:
            raise YscbError(ErrorCode.WORKER_CRASHED, f"Equivalence worker lost for '{task_id}'", source_task=str(task_id))
        rep = DataclassCodec.decode_envelope(WorkerEquivReply, out.result_payload)
        if not rep.ok or not rep.equiv_key:
            err = rep.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Equivalence failed for '{task_id}'")
            if err.code == ErrorCode.MODULE_DEGRADED and (turn is None or turn.kind != TurnKind.COLD):
                self._container.record_degraded(desc.module_id, err)
            raise YscbError(err.code, err.message, remediation=err.remediation, source_task=err.source_task or str(task_id))
        return rep.equiv_key
