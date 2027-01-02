"""職責:單一Tier1 Worker句柄生命週期、看門狗RPC執行與呼叫規格契約;不管群組池調度。
信任:遠端控制回應與子進程狀態經Codec與退出碼驗證。
並發:ActiveWorkerHandle以_cond與_stop_lock分離在途計數與終止排空。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import signal
import threading
import time
from typing import Callable, Optional, Sequence

from core.execution.rpc import FrameKind, InboundCallHandler, MultiplexedChannel, RemoteCallOutcome
from core.execution.runtime.cli_contracts import ExecutionPriority
from core.execution.runtime.context_vars import resolve_active_profiler
from core.execution.runtime.contracts import EnvLeaseAcquireFn, EnvTouchUsedFn, ModuleDescriptor
from core.execution.runtime.coordinator import PriorityHandle
from core.execution.runtime.wire import (
    ModuleSdkCatalogEntry,
    WorkerCommandEnvelope,
    WorkerCommandKind,
    WorkerControlAction,
    WorkerElevateControl,
    WorkerModInitControl,
    WorkerStopAck,
    WorkerStopControl,
    WorkerUnloadReply,
    WorkerWarmupReply,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError
from core.foundation.observability import MAX_TIMEOUT_MS, CancellationToken, DeadlineGuard
from core.foundation.primitives import MAX_SAFE_WAIT_SEC
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    decrement_ref_count,
    invoke_observer_safely,
    require_non_none,
)
from core.foundation.proc import ManagedProcessTree
from core.foundation.profiler import decode_profiler_snapshot


class RetiringGroupBusyError(Exception):
    """退役忙碌例外;Post-init:禁持鎖等"""


@dataclass(frozen=True, slots=True)
class WorkerCallSpec:
    """呼叫Spec;Post-init:frozen"""

    group_descriptors: Sequence[ModuleDescriptor]
    command: WorkerCommandEnvelope
    on_progress: Optional[Callable[[JsonObject], None]] = None
    cancel_token: Optional[CancellationToken] = None
    priority_handle: Optional[PriorityHandle] = None
    timeout_ms: Optional[int] = None
    grace_ms: int = 400
    inherit_tty: bool = False
    turn_id: str = ""
    call_tree_id: str = ""
    forbid_retiring_wait: bool = False
    bypass_reload_gate: bool = False
    deadline_fn: Optional[Callable[[], Optional[float]]] = None


@dataclass(frozen=True, slots=True)
class PreparedWorkerCall:
    """預備後之Tier1群組鍵、期限守衛與編碼負載"""

    group_key: str
    guard: DeadlineGuard
    wire_payload: JsonObject


@dataclass(frozen=True, slots=True)
class PoolHostCallbacks:
    """宿主注入HotWorkerPool之預熱回報、崩潰降級、重載靜默查詢與環境租約回呼凍結束（frozen/slots）。"""

    on_warmup_reply: Optional[Callable[[Sequence[ModuleId], WorkerWarmupReply], None]] = None
    on_module_crashed: Optional[Callable[[ModuleId, ErrorDetail], None]] = None
    is_module_degraded: Optional[Callable[[ModuleId], bool]] = None
    is_module_quiesced: Optional[Callable[[ModuleId], bool]] = None
    is_group_reloading: Optional[Callable[[Sequence[ModuleDescriptor]], bool]] = None
    resolve_group_descriptors: Optional[Callable[[str, Sequence[ModuleDescriptor]], Sequence[ModuleDescriptor]]] = None
    on_teardown_diagnostics: Optional[Callable[[Sequence[ErrorDetail]], None]] = None
    env_lease_acquire: Optional[EnvLeaseAcquireFn] = None
    env_touch_used: Optional[EnvTouchUsedFn] = None
    resolve_sdk_catalog: Optional[Callable[[], tuple[ModuleSdkCatalogEntry, ...]]] = None


def tier1_group_key_for(desc: ModuleDescriptor) -> str:
    """入ModuleDescriptor -> 有共享venv_group回群組名，否則回'mod_<id>'獨立鍵（無I/O） -> 回群組鍵str。"""
    return desc.venv_group if desc.venv_group is not None else f"mod_{desc.module_id}"


def prepare_worker_call(spec: WorkerCallSpec) -> PreparedWorkerCall:
    """入WorkerCallSpec -> 驗主描述子具venv_python、算群組鍵並編碼WorkerCommandEnvelope -> 回PreparedWorkerCall。"""
    primary = spec.group_descriptors[0]
    _ = require_non_none(primary.venv_python)
    return PreparedWorkerCall(
        group_key=tier1_group_key_for(primary),
        guard=DeadlineGuard.from_timeout_ms(spec.timeout_ms, spec.cancel_token),
        wire_payload=DataclassCodec.encode_envelope(spec.command),
    )


def filter_non_degraded_eager(
    descriptors: Sequence[ModuleDescriptor],
    is_degraded: Optional[Callable[[ModuleId], bool]],
    is_quiesced: Optional[Callable[[ModuleId], bool]],
) -> tuple[ModuleId, ...]:
    """入描述子序列與降級/靜默探針 -> 篩出未降級且未靜默之模組ID供啟動期預熱 -> 回ModuleId元組。"""
    return tuple(
        d.module_id
        for d in descriptors
        if d.eager_warmup
        and (is_degraded is None or not is_degraded(d.module_id))
        and (is_quiesced is None or not is_quiesced(d.module_id))
    )


class _HandlePhase(Enum):
    """Handle相位;Post-init:五態單調"""

    HEALTHY = "healthy"
    TAINTED = "tainted"
    RELOAD_DRAINING = "reload_draining"
    RELOAD_CLOSING = "reload_closing"
    CLOSING = "closing"


class ActiveWorkerHandle(InboundCallHandler):
    """子proc Handle;Post-init:雙鎖護終止"""

    def __init__(
        self, proc_tree: ManagedProcessTree, group_key: str, delegate: InboundCallHandler,
        on_module_init: Optional[Callable[[ActiveWorkerHandle, ModuleId], None]] = None,
        *, venv_python: Optional[HostPath] = None, env_lease_release: Optional[Callable[[], None]] = None,
    ) -> None:
        """入p,k->init通道與鎖->回None"""
        self.proc_tree, self.group_key, self._delegate, self._on_module_init = proc_tree, group_key, delegate, on_module_init
        self.venv_python: Optional[HostPath] = venv_python
        self._env_lease_release: Optional[Callable[[], None]] = env_lease_release
        self._channel: Optional[MultiplexedChannel] = None
        self.boot_fingerprint: str = ""
        self.boot_meta_key: str = ""
        self.boot_epoch: int = 0
        self.bound_modules: frozenset[ModuleId] = frozenset()
        self.warmed_modules: set[ModuleId] = set()
        self._lifo_claimed_mods: set[ModuleId] = set()
        self._warmed_lifo_order: list[ModuleId] = []
        self._shutdown_diags: tuple[ErrorDetail, ...] = ()
        self._diags_consumed = False
        self._cond = threading.Condition()
        self._stop_lock = threading.Lock()
        self._stopped_event = threading.Event()
        self._healthy_in_flight = 0
        self._active_turns: dict[str, int] = {}
        self._active_call_trees: dict[str, int] = {}
        self._phase = _HandlePhase.HEALTHY

    @property
    def channel(self) -> MultiplexedChannel:
        """入()->取RPC通道->回Ch/拋Err"""
        return require_non_none(self._channel)

    @property
    def effective_pid(self) -> int:
        """入()->取真實Worker子進程PID（Windows避免回報venvlauncher外殼PID）->回int"""
        ch = self._channel
        if ch is not None and ch.peer_pid is not None and ch.peer_pid > 0:
            return ch.peer_pid
        return self.proc_tree.pid

    def bind_channel(self, channel: MultiplexedChannel) -> None:
        """入ch->綁雙向通道->回None"""
        self._channel = channel

    def on_call(
        self, stream_id: int, payload: JsonObject, ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None], peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入p->轉逆向RPC->回tuple"""
        return self._delegate.on_call(stream_id, payload, ack_accepted, emit_progress, peer_cancel_token)

    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入k,p->攔init或轉發->回dict"""
        if self._on_module_init is not None and kind == FrameKind.CONTROL_REQUEST and payload.get("action") == WorkerControlAction.MODULE_INITIALIZED.value:
            try:
                ctrl = DataclassCodec.decode(WorkerModInitControl, payload)
            except YscbError as exc:
                return {"ok": False, "error": exc.detail.code.value, "message": exc.detail.message}
            self._on_module_init(self, ctrl.module_id)
            return {"ok": True}
        return self._delegate.on_control(kind, payload)

    def record_or_claim_lifo_module(self, mod_id: ModuleId, *, is_committed: bool) -> bool:
        """入id->lock去重登LIFO->回bool"""
        with self._cond:
            if mod_id in self._lifo_claimed_mods:
                return False
            self._lifo_claimed_mods.add(mod_id)
            if not is_committed:
                self._warmed_lifo_order.append(mod_id)
                return False
            return True

    def drain_warmed_lifo_order(self) -> tuple[ModuleId, ...]:
        """入()->lock排mod序->回tuple"""
        with self._cond:
            out = tuple(self._warmed_lifo_order)
            self._warmed_lifo_order.clear()
            return out

    @property
    def stopped_event(self) -> threading.Event:
        """入()->取停止Event->回Event"""
        return self._stopped_event

    @property
    def is_stopped(self) -> bool:
        """入()->查停止或proc退->回bool"""
        return self._stopped_event.is_set() or not self.proc_tree.peek_alive()

    def _enter_closing_phase_locked(self) -> None:
        """入()->lock進關閉態->回None"""
        self._phase = _HandlePhase.RELOAD_CLOSING if self._phase in (_HandlePhase.RELOAD_DRAINING, _HandlePhase.RELOAD_CLOSING) else _HandlePhase.CLOSING

    @property
    def is_closing_for_reload(self) -> bool:
        """入()->lock查重載關->回bool"""
        with self._cond:
            return self._phase in (_HandlePhase.RELOAD_DRAINING, _HandlePhase.RELOAD_CLOSING)

    def mark_closing_for_reload(self) -> None:
        """入()->lock標重載排空->回None"""
        with self._cond:
            if self._phase in (_HandlePhase.HEALTHY, _HandlePhase.TAINTED):
                self._phase = _HandlePhase.RELOAD_DRAINING

    @property
    def is_alive(self) -> bool:
        """入()->驗HEALTHY且活->回bool"""
        with self._cond:
            if self._phase != _HandlePhase.HEALTHY:
                return False
        ch = self._channel
        return ch is not None and not self._stopped_event.is_set() and not ch.is_closed and self.proc_tree.peek_alive()

    def is_idle_healthy(self) -> bool:
        """入()->驗HEALTHY、零在途且通道進程存活->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            return self._phase == _HandlePhase.HEALTHY and self._healthy_in_flight == 0

    def try_detach_if_idle(self) -> bool:
        """入()->lock原子驗HEALTHY且零在途轉CLOSING防競態掉單->回bool"""
        with self._cond:
            if self._stopped_event.is_set() or self._phase != _HandlePhase.HEALTHY or self._healthy_in_flight != 0:
                return False
            self._phase = _HandlePhase.CLOSING
            self._cond.notify_all()
            return True

    def can_accept_reentrant_turn(self, turn_id: str, call_tree_id: str, *, allow_drain_bypass: bool = False) -> bool:
        """入t,tr->驗未關可重入->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            if self._phase in (_HandlePhase.RELOAD_CLOSING, _HandlePhase.CLOSING) or self._stopped_event.is_set():
                return False
            if allow_drain_bypass:
                return True
            return (bool(turn_id) and self._active_turns.get(turn_id, 0) > 0) or (bool(call_tree_id) and self._active_call_trees.get(call_tree_id, 0) > 0)

    def _dec_turn_locked(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock減計數->回None"""
        decrement_ref_count(self._active_turns, turn_id)
        decrement_ref_count(self._active_call_trees, call_tree_id)

    def try_enter_call(
        self, turn_id: str, call_tree_id: str, *, allow_reentrant: bool = False, allow_drain_bypass: bool = False,
    ) -> bool:
        """入t,tr->lock驗重入增數->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            if self._stopped_event.is_set() or self._phase in (_HandlePhase.RELOAD_CLOSING, _HandlePhase.CLOSING):
                return False
            if self._phase in (_HandlePhase.TAINTED, _HandlePhase.RELOAD_DRAINING):
                if not allow_reentrant:
                    return False
                has_turn = (bool(turn_id) and self._active_turns.get(turn_id, 0) > 0) or (bool(call_tree_id) and self._active_call_trees.get(call_tree_id, 0) > 0)
                if not has_turn and not allow_drain_bypass:
                    return False
            self._healthy_in_flight += 1
            if turn_id:
                self._active_turns[turn_id] = self._active_turns.get(turn_id, 0) + 1
            if call_tree_id:
                self._active_call_trees[call_tree_id] = self._active_call_trees.get(call_tree_id, 0) + 1
            return True

    def mark_tainted_call(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock標TAINTED->回None"""
        with self._cond:
            if self._phase == _HandlePhase.HEALTHY:
                self._phase = _HandlePhase.TAINTED
            self._healthy_in_flight = max(0, self._healthy_in_flight - 1)
            self._dec_turn_locked(turn_id, call_tree_id)
            self._cond.notify_all()

    def exit_healthy_call(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock減數喚醒->回None"""
        with self._cond:
            self._healthy_in_flight = max(0, self._healthy_in_flight - 1)
            self._dec_turn_locked(turn_id, call_tree_id)
            self._cond.notify_all()

    def terminate_when_healthy_drained(self, *, max_wait_sec: float) -> None:
        """入s->標TAINTED排空強殺->回None"""
        kill_now = False
        with self._cond:
            if self._phase == _HandlePhase.HEALTHY:
                self._phase = _HandlePhase.TAINTED
            if self._healthy_in_flight <= 0:
                self._enter_closing_phase_locked()
                kill_now = True
        if kill_now:
            self.kill_immediately()
            return
        try:
            threading.Thread(
                target=self._drain_then_finish, args=(max(0.1, max_wait_sec), 0.0, True),
                name=f"yscb-drain-{self.group_key}", daemon=True,
            ).start()
        except BaseException:
            self.kill_immediately()
            raise

    def shutdown_when_healthy_drained(
        self, *, grace_sec: float, max_wait_sec: float, on_drained: Callable[[tuple[ErrorDetail, ...]], None],
    ) -> tuple[bool, tuple[ErrorDetail, ...]]:
        """入g,w->排空即或背景關->回tuple"""
        stop_now = False
        with self._cond:
            if self._phase in (_HandlePhase.HEALTHY, _HandlePhase.TAINTED):
                self._phase = _HandlePhase.RELOAD_DRAINING
            if self._healthy_in_flight <= 0:
                self._enter_closing_phase_locked()
                stop_now = True
        if stop_now:
            return (True, self.shutdown(grace_sec=grace_sec))
        try:
            threading.Thread(
                target=self._drain_then_finish, args=(max(0.1, max_wait_sec), grace_sec, False, on_drained),
                name=f"yscb-reload-drain-{self.group_key}", daemon=True,
            ).start()
        except BaseException as exc:
            diags = self.shutdown(grace_sec=grace_sec)
            if isinstance(exc, Exception):
                return (True, diags)
            raise
        return (False, ())

    def _drain_then_finish(
        self, max_wait_sec: float, grace_sec: float, force_kill: bool,
        on_drained: Optional[Callable[[tuple[ErrorDetail, ...]], None]] = None,
    ) -> None:
        """入w,g->等歸零關或殺->回None"""
        deadline = time.monotonic() + max_wait_sec
        with self._cond:
            while self._healthy_in_flight > 0 and time.monotonic() < deadline:
                self._cond.wait(timeout=min(0.05, max(0.005, deadline - time.monotonic())))
            self._enter_closing_phase_locked()
        diags = () if force_kill else self.shutdown(grace_sec=grace_sec)
        if force_kill:
            self.kill_immediately()
        if on_drained is not None:
            on_drained(diags)

    def consume_shutdown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入()->lock單次取diags->回tuple"""
        with self._cond:
            if self._diags_consumed or not self._shutdown_diags:
                return ()
            self._diags_consumed = True
            return self._shutdown_diags

    def _release_env_lease_locked(self) -> None:
        """入()->lock釋env租約->回None"""
        rel = self._env_lease_release
        if rel is None:
            return
        self._env_lease_release = None
        invoke_observer_safely(rel)

    def shutdown(self, *, grace_sec: float = 1.0) -> tuple[ErrorDetail, ...]:
        """入g->lock發STOP殺樹->回tuple"""
        with self._cond:
            self._enter_closing_phase_locked()
        with self._stop_lock:
            if self._stopped_event.is_set():
                return self.consume_shutdown_diagnostics()
            try:
                self.proc_tree.snapshot_descendants()
                try:
                    if self._channel is not None and not self._channel.is_closed:
                        drain_ms = max(50, int(grace_sec * 1000))
                        rep = self._channel.send_control(
                            FrameKind.CONTROL_STOP, DataclassCodec.encode_object(WorkerStopControl(grace_ms=drain_ms)),
                            timeout_ms=min(MAX_TIMEOUT_MS, drain_ms + 1000),
                        )
                        fb_mod = sorted(str(m) for m in self.bound_modules)[0] if self.bound_modules else None
                        raw_diags = _decode_stop_diagnostics(rep)
                        self._shutdown_diags = tuple(d.with_fallback_task(fb_mod) if fb_mod is not None else d for d in raw_diags)
                finally:
                    try:
                        if self._channel is not None and not self._channel.is_closed:
                            self._channel.close()
                    finally:
                        self.proc_tree.terminate_tree(grace_sec=grace_sec)
            finally:
                self._release_env_lease_locked()
                self._stopped_event.set()
        return self.consume_shutdown_diagnostics()

    def kill_immediately(self) -> None:
        """入()->lock強殺proc樹->回None"""
        with self._cond:
            self._enter_closing_phase_locked()
        with self._stop_lock:
            if self._stopped_event.is_set():
                return
            try:
                self.proc_tree.snapshot_descendants()
                try:
                    if self._channel is not None:
                        self._channel.close()
                finally:
                    self.proc_tree.kill_tree_now()
            finally:
                self._release_env_lease_locked()
                self._stopped_event.set()


def unload_module_on_handle(handle: ActiveWorkerHandle, mod_id: ModuleId, *, timeout_sec: float) -> tuple[ErrorDetail, ...]:
    """入h,id->發UNLOAD取diags->回tuple"""
    if handle.is_stopped or handle.channel.is_closed:
        return ()
    out = handle.channel.call(
        DataclassCodec.encode_envelope(WorkerCommandEnvelope(action=WorkerCommandKind.UNLOAD_MODULES, modules=(mod_id,))),
        timeout_ms=max(200, int(timeout_sec * 1000)),
        trusted_payload=True,
    )
    if out.transport_lost:
        if out.was_accepted:
            return (ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Worker lost transport while unloading '{mod_id}'.", source_task=str(mod_id)),)
        return ()
    if out.error_code is not None:
        return (ErrorDetail(ErrorCode.TEARDOWN_ERROR, out.error_message or out.error_code.value, source_task=str(mod_id)),)
    if out.result_payload is None:
        return ()
    try:
        return DataclassCodec.decode_envelope(WorkerUnloadReply, out.result_payload).teardown_diagnostics
    except (YscbError, KeyError, TypeError, ValueError):
        return ()


def _decode_stop_diagnostics(reply: Optional[JsonObject]) -> tuple[ErrorDetail, ...]:
    """入r->解StopAck diags->回tuple"""
    if not isinstance(reply, dict):
        return ()
    try:
        return DataclassCodec.decode(WorkerStopAck, reply).teardown_diagnostics
    except (YscbError, KeyError, TypeError, ValueError):
        return ()


def annotate_transport_lost_outcome(handle: ActiveWorkerHandle, outcome: RemoteCallOutcome) -> RemoteCallOutcome:
    """入Worker句柄與RemoteCallOutcome -> 若transport_lost且子進程已死則補上exit code與訊號名(如SIGBUS) -> 回強化後Outcome。"""
    if not outcome.transport_lost:
        return outcome
    rc = handle.proc_tree.poll()
    if rc is None:
        # Why: 子進程因 SIGBUS/SIGSEGV 崩潰關閉 socket 時，kernel 回收 exit status 可能晚數毫秒。
        for _ in range(5):
            time.sleep(0.01)
            rc = handle.proc_tree.poll()
            if rc is not None:
                break
    if rc is None:
        return outcome
    sig_label = ""
    if rc < 0:
        try:
            sig_label = f" / {signal.Signals(-rc).name}"
        except ValueError:
            sig_label = ""
    base_msg = (outcome.error_message or "Peer socket closed before CALL_RESULT.").rstrip(".")
    return RemoteCallOutcome(
        was_accepted=outcome.was_accepted,
        transport_lost=outcome.transport_lost,
        rejected_before_accept=outcome.rejected_before_accept,
        error_code=outcome.error_code,
        error_message=f"{base_msg} (worker exited with code {rc}{sig_label}).",
        result_payload=outcome.result_payload,
    )


def execute_rpc_call_with_watchdog(
    handle: ActiveWorkerHandle, wire_payload: JsonObject, spec: WorkerCallSpec,
    effective_timeout_ms: Optional[int], on_uncoop_abort: Callable[[], None],
) -> RemoteCallOutcome:
    """入h,spec->看門狗跑RPC->回Out"""
    unreg_prio: Callable[[], None] = lambda: None
    detach_call_cancel: Optional[Callable[[], None]] = None
    call_done: Optional[threading.Event] = None
    try:
        ph, srid = spec.priority_handle, spec.command.step_run_id
        if ph is not None and srid and spec.command.priority != ExecutionPriority.FOREGROUND:
            def _push_elevate(_p: ExecutionPriority) -> None:
                if not handle.channel.is_closed:
                    handle.channel.post_control(
                        FrameKind.CONTROL_REQUEST,
                        DataclassCodec.encode_object(WorkerElevateControl(action=WorkerControlAction.ELEVATE_STEP, step_run_id=srid)),
                    )
            unreg_prio = ph.register_listener(_push_elevate)
        dyn_fn = spec.deadline_fn
        if dyn_fn is None:
            outcome = handle.channel.call(
                wire_payload, on_progress=spec.on_progress, cancel_token=spec.cancel_token,
                timeout_ms=effective_timeout_ms, cancel_grace_ms=max(100, spec.grace_ms),
                trusted_payload=True,
            )
            if outcome.transport_lost:
                outcome = annotate_transport_lost_outcome(handle, outcome)
            uncoop = spec.cancel_token is not None and spec.cancel_token.is_cancelled and outcome.result_payload is None
            if outcome.error_code == ErrorCode.TASK_TIMEOUT or outcome.transport_lost or uncoop:
                on_uncoop_abort()
            return outcome

        call_cancel, detach_call_cancel = CancellationToken.combine(
            *((spec.cancel_token,) if spec.cancel_token is not None else ())
        )
        call_done = threading.Event()
        dyn_timed_out = False

        def _dyn_watchdog() -> None:
            nonlocal dyn_timed_out
            while not call_done.is_set() and not call_cancel.is_cancelled:
                cur_dl = dyn_fn()
                if cur_dl is None:
                    call_done.wait(timeout=0.05)
                    continue
                rem = cur_dl - time.monotonic()
                if rem <= 0.0:
                    re_dl = dyn_fn()
                    if re_dl is not None and time.monotonic() >= re_dl:
                        dyn_timed_out = True
                        call_cancel.cancel(reason="Tier 1 dynamic deadline expired")
                        return
                    continue
                call_done.wait(timeout=min(MAX_SAFE_WAIT_SEC, max(0.005, rem)))

        threading.Thread(target=_dyn_watchdog, name="yscb-t1-dyn-wd", daemon=True).start()
        outcome = handle.channel.call(
            wire_payload, on_progress=spec.on_progress, cancel_token=call_cancel,
            timeout_ms=None, cancel_grace_ms=max(100, spec.grace_ms),
            trusted_payload=True,
        )
        caller_cancelled = spec.cancel_token is not None and spec.cancel_token.is_cancelled
        if dyn_timed_out and not caller_cancelled and outcome.result_payload is None:
            on_uncoop_abort()
            return RemoteCallOutcome(
                was_accepted=outcome.was_accepted,
                error_code=ErrorCode.TASK_TIMEOUT,
                error_message="Tier 1 step timed out.",
            )
        if outcome.transport_lost:
            outcome = annotate_transport_lost_outcome(handle, outcome)
        uncoop = caller_cancelled and outcome.result_payload is None
        if outcome.error_code == ErrorCode.TASK_TIMEOUT or outcome.transport_lost or uncoop:
            on_uncoop_abort()
        return outcome
    finally:
        if call_done is not None:
            call_done.set()
        try:
            if detach_call_cancel is not None:
                detach_call_cancel()
        finally:
            unreg_prio()


def abort_warmup_if_caller_stopped(handle: ActiveWorkerHandle, out: RemoteCallOutcome, guard: DeadlineGuard) -> None:
    """入h,g->取消逾時強殺->回None/拋Err"""
    if guard.cancel_token is not None and guard.cancel_token.is_cancelled:
        handle.kill_immediately()
        guard.cancel_token.raise_if_cancelled()
    if out.error_code in (ErrorCode.TASK_CANCELLED, ErrorCode.TASK_PREEMPTED):
        handle.kill_immediately()
        raise YscbError(out.error_code, out.error_message or "Tier 1 warmup cancelled.")
    if guard.deadline is not None and (time.monotonic() >= guard.deadline or out.error_code == ErrorCode.TASK_TIMEOUT):
        handle.kill_immediately()
        raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out during Tier 1 worker auto-warmup.")


def invoke_worker_handle_with_taint(
    handle: ActiveWorkerHandle, wire_payload: JsonObject, spec: WorkerCallSpec,
    timeout_ms: Optional[int], on_detach: Callable[[], None], *, drain_wait_sec: float,
) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
    """入Worker句柄、負載與WorkerCallSpec -> 進場計數執行看門狗RPC，遇取消或逾時標記TAINTED排空淘汰 -> 回(結果, 停止事件)。"""
    tainted_lock, tainted_by_call = threading.Lock(), False

    def _on_abort() -> None:
        nonlocal tainted_by_call
        with tainted_lock:
            if tainted_by_call:
                return
            tainted_by_call = True
        on_detach()
        handle.mark_tainted_call(spec.turn_id, spec.call_tree_id)
        handle.terminate_when_healthy_drained(max_wait_sec=drain_wait_sec)

    try:
        prof = resolve_active_profiler()
        step_lbl = str(spec.command.task_id) if spec.command.task_id is not None else spec.command.action.value
        with prof.scope_relative("WorkerStep", step_lbl):
            out = execute_rpc_call_with_watchdog(handle, wire_payload, spec, timeout_ms, _on_abort)
            if (
                spec.command.action == WorkerCommandKind.RUN_STEP
                and out.error_code is None
                and not out.transport_lost
                and out.result_payload is not None
            ):
                child_tree = decode_profiler_snapshot(out.result_payload.get("profiler_tree"))
                if child_tree is not None:
                    prof.merge_subtree(child_tree)
        with tainted_lock:
            was_tainted = tainted_by_call
        return (out, (None if handle.is_stopped else handle.stopped_event) if was_tainted else None)
    finally:
        with tainted_lock:
            already = tainted_by_call
        if not already:
            handle.exit_healthy_call(spec.turn_id, spec.call_tree_id)


def notify_handle_env_touched(touch_fn: Optional[EnvTouchUsedFn], handle: ActiveWorkerHandle) -> None:
    """入選配時戳回呼與Worker句柄 -> 若具venv_python則以invoke_observer_safely安全刷環境時戳 -> 回None。"""
    if touch_fn is not None and handle.venv_python is not None:
        vp = handle.venv_python
        invoke_observer_safely(lambda: touch_fn(vp))
