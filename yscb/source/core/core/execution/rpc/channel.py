"""職責:全雙工多工RPC通道狀態機;訊框編解碼委派wire,握手會話與監聽委派session。
信任:入站流號依奇偶與控制通道驗證;收單確認(CALL_ACCEPTED)嚴格先於副作用。
並發:單一_cond護流表與雙優先級出站佇列,鎖外關埠與派發取消回呼。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import os
import socket
import threading
import time
from typing import Callable, Optional

from core.execution.rpc.wire import (
    INBOUND_CONTROL_KINDS,
    MAX_FRAME_BYTES,
    FrameKind,
    InboundCallHandler,
    RemoteCallOutcome,
    RpcFrame,
    _frame_from_trusted_wire,
    dispatch_cancel_thunks,
    enable_tcp_nodelay,
    encode_control_ack_bytes,
    encode_outbound_frame,
    encode_raw_frame,
    read_raw_frame,
    send_frame_bounded,
    shutdown_and_close_sock,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, clamp_positive_sec, ms_to_safe_sec
from core.foundation.primitives import MAX_SAFE_WAIT_SEC, clamp_wait_sec
from core.foundation.json_strict import JsonObject, JsonValue
from core.foundation.primitives import invoke_observer_safely, require_non_none, require_pure_int

_MAX_INBOUND_CALLS_PER_CHANNEL: int = 512
_MAX_INBOUND_CONTROLS_PER_CHANNEL: int = 128
_MAX_PENDING_PROGRESS_ITEMS: int = 4096


@dataclass(frozen=True, slots=True)
class _OutboundFrameItem:
    """凍結出站項，含bytes與事件"""

    data: bytes
    flushed_ev: Optional[threading.Event] = None
    flush_ok: Optional[list[bool]] = None


def _finish_outbound_item(item: _OutboundFrameItem, ok: bool) -> None:
    """入項成敗->填盒設事件->回None"""
    if item.flush_ok is not None:
        item.flush_ok.append(ok)
    if item.flushed_ev is not None:
        item.flushed_ev.set()


class _PendingCallState:
    """在途流態，prog_lock護進度列"""

    def __init__(self, on_progress: Optional[Callable[[JsonObject], None]]) -> None:
        """入回呼->建事件佇列->回None"""
        self.on_progress = on_progress
        self.done = threading.Event()
        self.wake = threading.Event()
        self.prog_lock = threading.Lock()
        self.prog_items: deque[JsonObject] = deque()
        self.was_accepted = False
        self.transport_lost = False
        self.rejected_before_accept = False
        self.result_payload: Optional[JsonObject] = None
        self.error_code: Optional[ErrorCode] = None
        self.error_message: Optional[str] = None
        self.error_remediation: Optional[str] = None
        self.error_source_task: Optional[str] = None
        self.cancel_grace_deadline: Optional[float] = None
        self.cancel_preempted = False
        self.cancel_reason = ""

    def enqueue_progress(self, payload: JsonObject) -> None:
        """入進度->持鎖汰舊入列->回None"""
        if self.on_progress is None:
            return
        with self.prog_lock:
            if len(self.prog_items) >= _MAX_PENDING_PROGRESS_ITEMS:
                self.prog_items.popleft()
            self.prog_items.append(payload)
            self.wake.set()

    def drain_progress_inline(self) -> None:
        """入在途態->鎖外排進度->回None"""
        cb = self.on_progress
        if cb is None:
            return
        while True:
            with self.prog_lock:
                if not self.prog_items:
                    return
                item = self.prog_items.popleft()
            invoke_observer_safely(lambda cur=item: cb(cur))

    def to_outcome(self) -> RemoteCallOutcome:
        """入在途態->免驗組裝->回結果"""
        inst = object.__new__(RemoteCallOutcome)
        object.__setattr__(inst, "was_accepted", self.was_accepted)
        object.__setattr__(inst, "transport_lost", self.transport_lost)
        object.__setattr__(inst, "rejected_before_accept", self.rejected_before_accept)
        object.__setattr__(inst, "error_code", self.error_code)
        object.__setattr__(inst, "result_payload", self.result_payload)
        object.__setattr__(inst, "error_message", self.error_message)
        object.__setattr__(inst, "error_remediation", self.error_remediation)
        object.__setattr__(inst, "error_source_task", self.error_source_task)
        return inst


def _settle_stream_outcome(pending: _PendingCallState, outcome: RemoteCallOutcome) -> RemoteCallOutcome:
    """入態結果->排進度->回原結果"""
    if not outcome.transport_lost:
        pending.drain_progress_inline()
    return outcome


@dataclass(frozen=True, slots=True)
class _PendingControlWait:
    """凍結控制等待項，含事件容器"""

    expected_kind: FrameKind
    done: threading.Event
    holder: dict[str, JsonObject]


class MultiplexedChannel:
    """雙向多工通道，_cond護流與列"""

    def __init__(
        self,
        sock: socket.socket,
        *,
        is_initiator: bool,
        handler: Optional[InboundCallHandler] = None,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        on_closed: Optional[Callable[[MultiplexedChannel], None]] = None,
        write_stall_timeout_sec: float = 15.0,
        peer_pid: Optional[int] = None,
    ) -> None:
        """入sock->驗權啟讀寫->回通道"""
        stall_v = clamp_positive_sec(write_stall_timeout_sec, min_sec=0.2, allow_inf=False, label="write_stall_timeout_sec")
        self._sock = sock
        enable_tcp_nodelay(self._sock)
        self._sock.setblocking(False)
        self._handler = handler
        self._peer_pid: Optional[int] = (
            peer_pid if (isinstance(peer_pid, int) and not isinstance(peer_pid, bool) and peer_pid > 0) else None
        )
        self._max_frame_bytes = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
        self._write_stall_sec = stall_v
        self._on_closed = on_closed
        self._cond = threading.Condition(threading.RLock())
        self._ctrl_out_queue: deque[_OutboundFrameItem] = deque()
        self._data_out_queue: deque[_OutboundFrameItem] = deque()
        self._writer_sending = False
        self._is_initiator = is_initiator
        self._next_stream_id = 1 if is_initiator else 2
        self._closed = False
        self._retiring = False
        self._inbound_controls_in_flight = 0
        self._inbound_calls_in_flight = 0
        self._pending_calls: dict[int, _PendingCallState] = {}
        self._pending_controls: dict[str, _PendingControlWait] = {}
        self._inbound_cancels: dict[int, CancellationToken] = {}
        self._frame_handlers: dict[FrameKind, Callable[[RpcFrame], None]] = {
            FrameKind.CALL_ACCEPTED: self._on_frame_accepted,
            FrameKind.PROGRESS: self._on_frame_progress,
            FrameKind.CALL_RESULT: self._on_frame_result,
            FrameKind.CANCEL: self._on_frame_cancel,
            FrameKind.CONTROL_ACK: self._on_frame_control_ack,
            FrameKind.PONG: self._on_frame_control_ack,
            FrameKind.PING: self._on_frame_ping,
            FrameKind.CALL_START: self._on_frame_call_start,
        }
        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            name="yscb-rpc-writer",
            daemon=True,
        )
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="yscb-rpc-reader",
            daemon=True,
        )
        try:
            self._writer_thread.start()
            self._reader_thread.start()
        except BaseException:
            self.close()
            raise

    @property
    def peer_pid(self) -> Optional[int]:
        """入通道->讀握手回報對端PID->回int或None"""
        return self._peer_pid

    @property
    def is_closed(self) -> bool:
        """入通道->持鎖讀關閉->回bool"""
        with self._cond:
            return self._closed

    @property
    def is_usable(self) -> bool:
        """入通道->驗未關未退->回bool"""
        with self._cond:
            return not self._closed and not self._retiring

    def _closed_or_retiring_outcome_locked(self) -> Optional[RemoteCallOutcome]:
        """入持鎖通道->判關退->回結果"""
        if self._closed:
            return RemoteCallOutcome(
                was_accepted=False,
                transport_lost=True,
                error_code=ErrorCode.TRANSPORT_LOST,
                error_message="RPC channel is already closed.",
            )
        if self._retiring:
            return RemoteCallOutcome(
                was_accepted=False,
                transport_lost=False,
                rejected_before_accept=True,
                error_code=ErrorCode.DAEMON_UNAVAILABLE,
                error_message="RPC channel is retiring.",
            )
        return None

    def wait_until_closed(self, timeout_sec: Optional[float] = None) -> bool:
        """入秒->join讀寫->回is_closed"""
        safe_sec = clamp_wait_sec(timeout_sec)
        end_at = (time.monotonic() + safe_sec) if safe_sec is not None else None
        if self._reader_thread is not threading.current_thread() and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=safe_sec)
        if self._writer_thread is not threading.current_thread() and self._writer_thread.is_alive():
            rem = max(0.0, end_at - time.monotonic()) if end_at is not None else None
            self._writer_thread.join(timeout=rem)
        return self.is_closed

    def wait_inbound_controls_flushed(self, timeout_sec: float = 1.0) -> None:
        """入秒->持鎖等佇列空->回None"""
        safe_sec = clamp_wait_sec(timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="timeout_sec")
        deadline = time.monotonic() + safe_sec
        with self._cond:
            while (
                not self._closed
                and (
                    self._inbound_controls_in_flight > 0
                    or self._inbound_calls_in_flight > 0
                    or bool(self._ctrl_out_queue)
                    or bool(self._data_out_queue)
                    or self._writer_sending
                )
                and time.monotonic() < deadline
            ):
                self._cond.wait(timeout=0.02)

    def call(
        self,
        payload: JsonObject,
        *,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
        cancel_token: Optional[CancellationToken] = None,
        timeout_ms: Optional[int] = None,
        cancel_grace_ms: Optional[int] = None,
        trusted_payload: bool = False,
    ) -> RemoteCallOutcome:
        """入負載時限->開流等->回結果"""
        if timeout_ms is not None:
            require_pure_int(timeout_ms, "timeout_ms", min_val=None, max_val=None)
        if cancel_grace_ms is not None:
            require_pure_int(cancel_grace_ms, "cancel_grace_ms", min_val=None, max_val=None)
        if cancel_token is not None and cancel_token.is_cancelled:
            c_code = ErrorCode.TASK_PREEMPTED if cancel_token.is_preempted else ErrorCode.TASK_CANCELLED
            return RemoteCallOutcome(
                was_accepted=False,
                error_code=c_code,
                error_message=cancel_token.reason or "RPC call cancelled before start.",
            )
        if timeout_ms is not None and timeout_ms <= 0:
            return RemoteCallOutcome(
                was_accepted=False,
                error_code=ErrorCode.TASK_TIMEOUT,
                error_message=f"RPC call timed out immediately (timeout_ms={timeout_ms}).",
            )
        clamped_sec = ms_to_safe_sec(timeout_ms) if timeout_ms is not None else None
        early_err, stream_id, pending = self._open_outbound_call_stream(
            payload, on_progress, trusted_payload=trusted_payload
        )
        if early_err is not None or pending is None:
            return require_non_none(early_err)
        return self._await_outbound_call_stream(
            stream_id, pending, cancel_token, timeout_ms, clamped_sec, cancel_grace_ms
        )

    def _open_outbound_call_stream(
        self,
        payload: JsonObject,
        on_progress: Optional[Callable[[JsonObject], None]],
        *,
        trusted_payload: bool = False,
    ) -> tuple[Optional[RemoteCallOutcome], int, Optional[_PendingCallState]]:
        """入負載->配流編碼入列->回元組"""
        with self._cond:
            early = self._closed_or_retiring_outcome_locked()
            if early is not None:
                return (early, -1, None)
            while self._next_stream_id > 0x7FFFFFFF or self._next_stream_id in self._pending_calls:
                self._next_stream_id = (
                    (1 if self._is_initiator else 2)
                    if self._next_stream_id > 0x7FFFFFFF
                    else (self._next_stream_id + 2)
                )
            stream_id = self._next_stream_id
            self._next_stream_id += 2

        try:
            frame_bytes = encode_outbound_frame(
                FrameKind.CALL_START,
                stream_id,
                payload,
                max_frame_bytes=self._max_frame_bytes,
                trusted=trusted_payload,
            )
        except OverflowError as exc:
            return (
                RemoteCallOutcome(
                    was_accepted=False,
                    error_code=ErrorCode.PAYLOAD_TOO_LARGE,
                    error_message=safe_exception_summary(exc),
                ),
                -1,
                None,
            )
        except (TypeError, ValueError) as exc:
            return (
                RemoteCallOutcome(
                    was_accepted=False,
                    error_code=ErrorCode.CODEC_VALIDATION_FAILED,
                    error_message=safe_exception_summary(exc),
                ),
                -1,
                None,
            )

        pending = _PendingCallState(on_progress)
        with self._cond:
            early = self._closed_or_retiring_outcome_locked()
            if early is not None:
                return (early, -1, None)
            if stream_id in self._pending_calls:
                return (
                    RemoteCallOutcome(
                        was_accepted=False,
                        transport_lost=True,
                        error_code=ErrorCode.TRANSPORT_LOST,
                        error_message="RPC stream_id collision on saturated channel.",
                    ),
                    -1,
                    None,
                )
            self._pending_calls[stream_id] = pending
            self._data_out_queue.append(_OutboundFrameItem(frame_bytes))
            self._cond.notify_all()
        return (None, stream_id, pending)

    def _on_caller_cancel_outbound(
        self,
        stream_id: int,
        pending: _PendingCallState,
        preempted: bool,
        reason: str,
        cancel_grace_ms: Optional[int],
    ) -> None:
        """入流號->發CANCEL與寬限->喚醒"""
        self._try_send_frame(
            _frame_from_trusted_wire(
                FrameKind.CANCEL,
                stream_id,
                {"preempted": preempted, "reason": reason},
                {},
            )
        )
        if cancel_grace_ms is not None:
            g_dl = time.monotonic() + ms_to_safe_sec(cancel_grace_ms, min_sec=0.05)
            with self._cond:
                if pending.cancel_grace_deadline is None or g_dl < pending.cancel_grace_deadline:
                    pending.cancel_grace_deadline = g_dl
                pending.cancel_preempted = preempted
                pending.cancel_reason = reason
            pending.wake.set()

    def _abandon_cancelled_outbound_stream(self, stream_id: int, pending: _PendingCallState) -> RemoteCallOutcome:
        """入逾寬限流->彈出檢退->回結果"""
        already: Optional[RemoteCallOutcome] = None
        with self._cond:
            popped = self._pending_calls.pop(stream_id, None)
            if popped is None and pending.done.is_set():
                already = pending.to_outcome()
            accepted = pending.was_accepted
            code = ErrorCode.TASK_PREEMPTED if pending.cancel_preempted else ErrorCode.TASK_CANCELLED
            msg = pending.cancel_reason or "Cancelled stream exceeded grace window"
        self._check_retire_idle()
        if already is not None:
            return _settle_stream_outcome(pending, already)
        return RemoteCallOutcome(was_accepted=accepted, error_code=code, error_message=msg)

    def _timeout_outbound_call_stream(
        self,
        stream_id: int,
        pending: _PendingCallState,
        timeout_ms: Optional[int],
    ) -> RemoteCallOutcome:
        """入逾時流->彈出並補取消->回逾時"""
        already: Optional[RemoteCallOutcome] = None
        send_cancel = False
        with self._cond:
            popped = self._pending_calls.pop(stream_id, None)
            if popped is None and pending.done.is_set():
                already = pending.to_outcome()
            accepted = pending.was_accepted
            send_cancel = already is None
        if send_cancel:
            self._try_send_frame(_frame_from_trusted_wire(FrameKind.CANCEL, stream_id, {}, {}))
        self._check_retire_idle()
        if already is not None:
            return _settle_stream_outcome(pending, already)
        return RemoteCallOutcome(
            was_accepted=accepted,
            error_code=ErrorCode.TASK_TIMEOUT,
            error_message=f"RPC call timed out after {timeout_ms}ms.",
        )

    def _compute_stream_wait_slice(
        self,
        pending: _PendingCallState,
        deadline: Optional[float],
    ) -> tuple[bool, bool, Optional[float]]:
        """入流時限->算寬限差->回等待秒"""
        now = time.monotonic()
        with self._cond:
            grace_dl = pending.cancel_grace_deadline
        if grace_dl is not None and now >= grace_dl:
            return (True, False, None)
        if deadline is not None and now >= deadline:
            return (False, True, None)
        candidates = [d - now for d in (deadline, grace_dl) if d is not None]
        if not candidates:
            return (False, False, None)
        rem = min(candidates)
        return (False, False, min(rem, MAX_SAFE_WAIT_SEC) if math.isfinite(rem) else MAX_SAFE_WAIT_SEC)

    def _wait_call_stream_loop(
        self,
        stream_id: int,
        pending: _PendingCallState,
        deadline: Optional[float],
        timeout_ms: Optional[int],
    ) -> RemoteCallOutcome:
        """入流時限->排進度等待->回結果"""
        while True:
            pending.wake.clear()
            with self._cond:
                lost_now = pending.transport_lost
            if not lost_now:
                pending.drain_progress_inline()
            if pending.done.is_set():
                with self._cond:
                    settled = pending.to_outcome()
                return _settle_stream_outcome(pending, settled)
            grace_exp, timed_out, wait_slice = self._compute_stream_wait_slice(pending, deadline)
            if grace_exp:
                return self._abandon_cancelled_outbound_stream(stream_id, pending)
            if timed_out:
                return self._timeout_outbound_call_stream(stream_id, pending, timeout_ms)
            pending.wake.wait(timeout=wait_slice)

    def _await_outbound_call_stream(
        self,
        stream_id: int,
        pending: _PendingCallState,
        cancel_token: Optional[CancellationToken],
        timeout_ms: Optional[int],
        clamped_sec: Optional[float],
        cancel_grace_ms: Optional[int],
    ) -> RemoteCallOutcome:
        """入流->掛取消等待->回結果"""
        unregister_cancel: Optional[Callable[[], None]] = None
        try:
            if cancel_token is not None:
                unregister_cancel = cancel_token.register_callback(
                    lambda p, r: self._on_caller_cancel_outbound(stream_id, pending, p, r, cancel_grace_ms)
                )
            deadline = (time.monotonic() + clamped_sec) if clamped_sec is not None else None
            return self._wait_call_stream_loop(stream_id, pending, deadline, timeout_ms)
        except BaseException:
            send_cancel = False
            with self._cond:
                self._pending_calls.pop(stream_id, None)
                send_cancel = not pending.done.is_set()
            if send_cancel:
                self._try_send_frame(
                    _frame_from_trusted_wire(FrameKind.CANCEL, stream_id, {"reason": "Caller interrupted"}, {})
                )
            self._check_retire_idle()
            raise
        finally:
            if unregister_cancel is not None:
                unregister_cancel()

    def send_control(
        self,
        kind: FrameKind,
        payload: JsonObject,
        *,
        timeout_ms: int = 5000,
    ) -> Optional[JsonObject]:
        """入控制幀->掛號等ACK->回字典"""
        require_pure_int(timeout_ms, "timeout_ms", min_val=None, max_val=None)
        if (kind not in INBOUND_CONTROL_KINDS and kind != FrameKind.PING) or timeout_ms <= 0:
            return None
        wait_sec = ms_to_safe_sec(timeout_ms)
        expected_ack = FrameKind.PONG if kind == FrameKind.PING else FrameKind.CONTROL_ACK
        req_id = os.urandom(16).hex()
        done = threading.Event()
        holder: dict[str, JsonObject] = {}
        with self._cond:
            if self._closed:
                return None
            self._pending_controls[req_id] = _PendingControlWait(expected_ack, done, holder)
        try:
            try:
                out_bytes = encode_outbound_frame(
                    kind,
                    0,
                    payload,
                    {"req_id": req_id},
                    max_frame_bytes=self._max_frame_bytes,
                )
            except (TypeError, ValueError, OverflowError):
                return None
            if not self._enqueue_outbound_bytes(out_bytes, priority=True):
                return None
            if not done.wait(timeout=wait_sec):
                return None
            return holder.get("response")
        finally:
            with self._cond:
                self._pending_controls.pop(req_id, None)
            self._check_retire_idle()

    def post_control(self, kind: FrameKind, payload: JsonObject) -> bool:
        """入控制幀->單向入列->回bool"""
        if kind not in INBOUND_CONTROL_KINDS and kind != FrameKind.PING:
            return False
        try:
            out_bytes = encode_outbound_frame(
                kind,
                0,
                payload,
                max_frame_bytes=self._max_frame_bytes,
            )
        except (TypeError, ValueError, OverflowError):
            return False
        return self._enqueue_outbound_bytes(out_bytes, priority=True)

    def ping(self, *, timeout_ms: int = 2000) -> bool:
        """入毫秒->發PING等PONG->回bool"""
        resp = self.send_control(FrameKind.PING, {}, timeout_ms=timeout_ms)
        return bool(resp and resp.get("ok") is True)

    def close_when_idle(self) -> None:
        """入通道->標退役檢空關->回None"""
        with self._cond:
            self._retiring = True
        self._check_retire_idle()

    def _check_retire_idle(self) -> None:
        """入通道->驗退役全空則關->回None"""
        should_close = False
        with self._cond:
            if (
                self._retiring
                and not self._closed
                and not self._pending_calls
                and not self._pending_controls
                and not self._inbound_cancels
                and self._inbound_controls_in_flight == 0
                and self._inbound_calls_in_flight == 0
                and not self._ctrl_out_queue
                and not self._data_out_queue
                and not self._writer_sending
            ):
                should_close = True
        if should_close:
            self.close()

    def close(self) -> None:
        """入通道->結算斷線鎖外關埠->回None"""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            aborted_out = (*self._ctrl_out_queue, *self._data_out_queue)
            self._ctrl_out_queue.clear()
            self._data_out_queue.clear()
            self._cond.notify_all()
            pending_calls = list(self._pending_calls.values())
            self._pending_calls.clear()
            pending_ctrls = list(self._pending_controls.values())
            self._pending_controls.clear()
            inbound_tokens = list(self._inbound_cancels.values())
            self._inbound_cancels.clear()
            for p in pending_calls:
                p.transport_lost = True
                p.error_code = ErrorCode.TRANSPORT_LOST
                p.error_message = "Peer socket closed before CALL_RESULT."
                p.done.set()

        shutdown_and_close_sock(self._sock)
        for p in pending_calls:
            p.wake.set()
        for item_ab in aborted_out:
            _finish_outbound_item(item_ab, False)
        for cw in pending_ctrls:
            cw.done.set()
        cur_th = threading.current_thread()
        if cur_th is not self._reader_thread and cur_th is not self._writer_thread and self._writer_thread.is_alive():
            self._writer_thread.join(timeout=0.5)
        try:
            dispatch_cancel_thunks(
                tuple(fn for token in inbound_tokens for fn in token.cancel_deferred(reason="peer disconnected")),
                from_io_thread=(cur_th in (self._reader_thread, self._writer_thread)),
            )
        finally:
            if self._on_closed is not None:
                on_closed_cb = self._on_closed
                invoke_observer_safely(lambda: on_closed_cb(self))

    def _enqueue_outbound_bytes(
        self,
        data: bytes,
        *,
        priority: bool = False,
        wait_flushed: bool = False,
    ) -> bool:
        """入bytes->分流入列等待->回bool"""
        ev = threading.Event() if wait_flushed else None
        ok_box: Optional[list[bool]] = [] if wait_flushed else None
        item = _OutboundFrameItem(data, ev, ok_box)
        with self._cond:
            if self._closed:
                return False
            if priority:
                self._ctrl_out_queue.append(item)
            else:
                self._data_out_queue.append(item)
            self._cond.notify_all()
        if ev is None or ok_box is None:
            return True
        if not ev.wait(timeout=self._write_stall_sec + 1.0):
            need_close = False
            with self._cond:
                if ev.is_set():
                    return bool(ok_box and ok_box[0])
                target_q = self._ctrl_out_queue if priority else self._data_out_queue
                if item in target_q:
                    target_q.remove(item)
                    return False
                need_close = not self._closed
            if need_close:
                self.close()
            return False
        return bool(ok_box and ok_box[0])

    def _try_send_frame(self, frame: RpcFrame, *, wait_flushed: bool = False) -> bool:
        """入幀->編碼分流入列->回bool"""
        try:
            encoded = encode_raw_frame(frame, max_frame_bytes=self._max_frame_bytes)
        except (OverflowError, TypeError, ValueError):
            return False
        prio = frame.kind not in (FrameKind.CALL_START, FrameKind.CALL_RESULT, FrameKind.PROGRESS)
        return self._enqueue_outbound_bytes(encoded, priority=prio, wait_flushed=wait_flushed)

    def _pop_outbound_frame(self) -> Optional[_OutboundFrameItem]:
        """入迴圈->先控次資取項->回項"""
        became_drain_idle = False
        with self._cond:
            was_sending = self._writer_sending
            self._writer_sending = False
            if was_sending and not self._ctrl_out_queue and not self._data_out_queue:
                self._cond.notify_all()
                became_drain_idle = self._retiring and not self._closed
        if became_drain_idle:
            self._check_retire_idle()
        with self._cond:
            while not self._closed and not self._ctrl_out_queue and not self._data_out_queue:
                self._cond.wait()
            if self._closed:
                return None
            self._writer_sending = True
            return self._ctrl_out_queue.popleft() if self._ctrl_out_queue else self._data_out_queue.popleft()

    def _writer_loop(self) -> None:
        """入寫緒->限時寫埠失敗關->回None"""
        try:
            while True:
                nxt = self._pop_outbound_frame()
                if nxt is None:
                    return
                ok = send_frame_bounded(self._sock, nxt.data, self._write_stall_sec, lambda: self._closed)
                _finish_outbound_item(nxt, ok)
                if not ok:
                    self.close()
                    return
        finally:
            with self._cond:
                self._writer_sending = False

    def _reader_loop(self) -> None:
        """入讀緒->讀幀分派違規關->回None"""
        try:
            while True:
                try:
                    frame = read_raw_frame(self._sock, max_frame_bytes=self._max_frame_bytes)
                except (ValueError, KeyError, TypeError, RecursionError):
                    break
                if frame is None:
                    break
                self._dispatch_frame(frame)
        finally:
            self.close()

    def _is_valid_inbound_stream_id(self, frame: RpcFrame) -> bool:
        """入幀->驗控制0與奇偶->回bool"""
        if frame.kind in (FrameKind.HELLO, FrameKind.HELLO_ACK):
            return False
        sid = frame.stream_id
        if frame.kind in INBOUND_CONTROL_KINDS or frame.kind in (
            FrameKind.CONTROL_ACK,
            FrameKind.PING,
            FrameKind.PONG,
        ):
            return sid == 0
        if sid <= 0:
            return False
        peer_init_parity = 0 if self._is_initiator else 1
        own_init_parity = 1 if self._is_initiator else 0
        if frame.kind in (FrameKind.CALL_START, FrameKind.CANCEL):
            return (sid % 2) == peer_init_parity
        return (sid % 2) == own_init_parity

    def _dispatch_frame(self, frame: RpcFrame) -> None:
        """入幀->驗流號查表分派->違規關"""
        if not self._is_valid_inbound_stream_id(frame):
            self.close()
            return
        direct_fn = self._frame_handlers.get(frame.kind)
        if direct_fn is not None:
            direct_fn(frame)
            return
        if frame.kind in INBOUND_CONTROL_KINDS:
            self._dispatch_inbound_control(frame)

    def _dispatch_inbound_control(self, frame: RpcFrame) -> None:
        """入控制幀->驗上限啟緒->回None"""
        raw_rid = frame.meta.get("req_id")
        req_id = raw_rid if type(raw_rid) is str else ""
        overloaded = False
        with self._cond:
            if self._closed:
                return
            if self._inbound_controls_in_flight >= _MAX_INBOUND_CONTROLS_PER_CHANNEL:
                overloaded = True
            else:
                self._inbound_controls_in_flight += 1
        if overloaded:
            ack_b = encode_control_ack_bytes(
                req_id,
                {"ok": False, "error": "Inbound RPC control concurrency limit exceeded."},
                self._max_frame_bytes,
            )
            if ack_b is not None:
                self._enqueue_outbound_bytes(ack_b, priority=True)
            return
        try:
            threading.Thread(
                target=self._handle_inbound_control,
                args=(frame.kind, frame.payload, req_id),
                name="yscb-rpc-ctrl",
                daemon=True,
            ).start()
        except BaseException as exc:
            with self._cond:
                self._inbound_controls_in_flight = max(0, self._inbound_controls_in_flight - 1)
                self._cond.notify_all()
            self.close()
            if not isinstance(exc, Exception):
                raise

    def _on_frame_accepted(self, frame: RpcFrame) -> None:
        """入收單幀->持鎖標收單->回None"""
        with self._cond:
            p = self._pending_calls.get(frame.stream_id)
            if p is not None:
                p.was_accepted = True

    def _on_frame_progress(self, frame: RpcFrame) -> None:
        """入進度幀->入列喚醒->回None"""
        with self._cond:
            p = self._pending_calls.get(frame.stream_id)
        if p is not None:
            p.enqueue_progress(frame.payload)

    def _on_frame_result(self, frame: RpcFrame) -> None:
        """入結果幀->彈出填結果->回None"""
        err_code: Optional[ErrorCode] = None
        err_code_raw = frame.meta.get("error_code")
        if type(err_code_raw) is str:
            try:
                err_code = ErrorCode(err_code_raw)
            except ValueError:
                err_code = None
        err_msg_raw = frame.meta.get("error_message")
        err_msg = err_msg_raw if type(err_msg_raw) is str else None
        rem_raw = frame.meta.get("error_remediation")
        src_raw = frame.meta.get("error_source_task")
        with self._cond:
            p = self._pending_calls.pop(frame.stream_id, None)
            if p is None:
                return
            rejected = (frame.meta.get("rejected_before_accept") is True) and not p.was_accepted
            p.was_accepted = p.was_accepted or not rejected
            p.rejected_before_accept = rejected
            p.error_code = err_code
            p.error_message = err_msg
            p.error_remediation = rem_raw if type(rem_raw) is str else None
            p.error_source_task = src_raw if type(src_raw) is str else None
            p.result_payload = frame.payload
            p.done.set()
        p.wake.set()
        self._check_retire_idle()

    def _on_frame_cancel(self, frame: RpcFrame) -> None:
        """入取消幀->異步派取消->回None"""
        with self._cond:
            tok = self._inbound_cancels.get(frame.stream_id)
        if tok is not None:
            is_pre = frame.payload.get("preempted") is True
            rsn_raw = frame.payload.get("reason")
            rsn = rsn_raw if isinstance(rsn_raw, str) and rsn_raw else "cancelled by peer CANCEL frame"
            thunks = tok.cancel_deferred(preempted=is_pre, reason=rsn)
            dispatch_cancel_thunks(thunks, from_io_thread=True)

    def _on_frame_control_ack(self, frame: RpcFrame) -> None:
        """入ACK幀->配號喚醒->回None"""
        req_id_raw = frame.meta.get("req_id")
        if type(req_id_raw) is not str or not req_id_raw:
            return
        matched: Optional[_PendingControlWait] = None
        with self._cond:
            cand = self._pending_controls.get(req_id_raw)
            if cand is not None and cand.expected_kind == frame.kind:
                matched = self._pending_controls.pop(req_id_raw)
        if matched is not None:
            matched.holder["response"] = dict(frame.payload)
            matched.done.set()
        self._check_retire_idle()

    def _on_frame_ping(self, frame: RpcFrame) -> None:
        """入PING幀->帶號回PONG->回None"""
        raw_rid = frame.meta.get("req_id")
        meta_out: JsonObject = {"req_id": raw_rid if type(raw_rid) is str else ""}
        self._try_send_frame(_frame_from_trusted_wire(FrameKind.PONG, 0, {"ok": True}, meta_out))

    def _on_frame_call_start(self, frame: RpcFrame) -> None:
        """入起始幀->驗無重號啟緒->回None"""
        peer_token = CancellationToken()
        duplicate_sid = False
        overloaded = False
        with self._cond:
            if self._closed:
                return
            if frame.stream_id in self._inbound_cancels:
                duplicate_sid = True
            elif self._inbound_calls_in_flight >= _MAX_INBOUND_CALLS_PER_CHANNEL:
                overloaded = True
            else:
                self._inbound_cancels[frame.stream_id] = peer_token
                self._inbound_calls_in_flight += 1
        if duplicate_sid:
            self.close()
            return
        if overloaded:
            self._try_send_frame(
                _frame_from_trusted_wire(
                    FrameKind.CALL_RESULT,
                    frame.stream_id,
                    {"ok": False},
                    {
                        "rejected_before_accept": True,
                        "error_code": ErrorCode.DAEMON_UNAVAILABLE.value,
                        "error_message": "Inbound RPC stream concurrency limit exceeded.",
                    },
                )
            )
            return
        self._spawn_inbound_call_worker(frame, peer_token)

    def _spawn_inbound_call_worker(self, frame: RpcFrame, peer_token: CancellationToken) -> None:
        """入幀->啟緒失敗回滾關埠->回None"""
        try:
            threading.Thread(
                target=self._handle_inbound_call,
                args=(frame.stream_id, frame.payload, peer_token),
                name=f"yscb-rpc-call-{frame.stream_id}",
                daemon=True,
            ).start()
        except BaseException as exc:
            with self._cond:
                if self._inbound_cancels.get(frame.stream_id) is peer_token:
                    self._inbound_cancels.pop(frame.stream_id, None)
                self._inbound_calls_in_flight = max(0, self._inbound_calls_in_flight - 1)
                self._cond.notify_all()
            self.close()
            if not isinstance(exc, Exception):
                raise

    def _handle_inbound_control(self, kind: FrameKind, payload: JsonObject, req_id: str) -> None:
        """入控制->調處理器回ACK->減數"""
        try:
            resp: JsonObject = {"ok": False}
            if self._handler is not None:
                try:
                    resp = dict(self._handler.on_control(kind, payload))
                except (Exception, SystemExit, GeneratorExit) as exc:
                    resp = {"ok": False, "error": safe_exception_summary(exc)}
            if req_id:
                ack_bytes = encode_control_ack_bytes(req_id, resp, self._max_frame_bytes)
                if ack_bytes is not None:
                    self._enqueue_outbound_bytes(ack_bytes, priority=True)
        except BaseException:
            self.close()
            raise
        finally:
            with self._cond:
                self._inbound_controls_in_flight = max(0, self._inbound_controls_in_flight - 1)
                self._cond.notify_all()
            self._check_retire_idle()

    def _handle_inbound_call(
        self,
        stream_id: int,
        payload: JsonObject,
        peer_token: CancellationToken,
    ) -> None:
        """入流負載->先刷收單再跑->回幀"""
        accepted_sent = False
        accept_lock = threading.Lock()

        def _ack_accepted() -> bool:
            nonlocal accepted_sent
            with accept_lock:
                if accepted_sent:
                    return True
                ok = self._try_send_frame(
                    _frame_from_trusted_wire(FrameKind.CALL_ACCEPTED, stream_id, {}, {}),
                    wait_flushed=True,
                )
                if ok:
                    # Why: 先刷收單幀再跑防斷線重跑。
                    accepted_sent = True
                return ok

        try:
            if self._handler is None:
                self._try_send_frame(
                    _frame_from_trusted_wire(
                        FrameKind.CALL_RESULT,
                        stream_id,
                        {"ok": False},
                        {"rejected_before_accept": True, "error_message": "No handler bound"},
                    )
                )
                return
            try:
                def _emit_progress(prog: JsonObject) -> None:
                    if _ack_accepted():
                        try:
                            encoded_prog = encode_outbound_frame(
                                FrameKind.PROGRESS,
                                stream_id,
                                prog,
                                max_frame_bytes=self._max_frame_bytes,
                            )
                        except (OverflowError, TypeError, ValueError):
                            return
                        self._enqueue_outbound_bytes(encoded_prog, priority=False)

                accepted, res_payload = self._handler.on_call(
                    stream_id,
                    payload,
                    _ack_accepted,
                    _emit_progress,
                    peer_token,
                )
            except (Exception, SystemExit, GeneratorExit) as exc:
                err_code = exc.detail.code if isinstance(exc, YscbError) else ErrorCode.BUSINESS_FAILURE
                err_msg = exc.detail.message if isinstance(exc, YscbError) else safe_exception_summary(exc)
                err_meta: dict[str, JsonValue] = {
                    "rejected_before_accept": not accepted_sent,
                    "error_code": err_code.value,
                    "error_message": err_msg,
                }
                if isinstance(exc, YscbError) and exc.detail.remediation is not None:
                    err_meta["error_remediation"] = exc.detail.remediation
                if isinstance(exc, YscbError) and exc.detail.source_task is not None:
                    err_meta["error_source_task"] = exc.detail.source_task
                if not self._try_send_frame(
                    _frame_from_trusted_wire(FrameKind.CALL_RESULT, stream_id, {"ok": False}, err_meta)
                ):
                    self.close()
                return
            self._send_inbound_call_result(stream_id, accepted or accepted_sent, res_payload, _ack_accepted)
        except BaseException:
            self.close()
            raise
        finally:
            with self._cond:
                if self._inbound_cancels.get(stream_id) is peer_token:
                    self._inbound_cancels.pop(stream_id, None)
                self._inbound_calls_in_flight = max(0, self._inbound_calls_in_flight - 1)
                self._cond.notify_all()
            self._check_retire_idle()

    def _send_inbound_call_result(
        self,
        stream_id: int,
        accepted: bool,
        res_payload: JsonObject,
        ack_accepted: Callable[[], bool],
    ) -> None:
        """入流結果->刷收單發幀->回None"""
        eff_accepted = accepted and ack_accepted()
        res_meta: JsonObject = {"rejected_before_accept": True} if not eff_accepted else {}
        accepted = eff_accepted
        try:
            encoded = encode_outbound_frame(
                FrameKind.CALL_RESULT,
                stream_id,
                res_payload,
                res_meta,
                max_frame_bytes=self._max_frame_bytes,
            )
            self._enqueue_outbound_bytes(encoded, priority=False)
        except OverflowError as exc:
            err_meta: JsonObject = {
                "rejected_before_accept": not accepted,
                "error_code": ErrorCode.PAYLOAD_TOO_LARGE.value,
                "error_message": safe_exception_summary(exc),
            }
            if not self._try_send_frame(
                _frame_from_trusted_wire(FrameKind.CALL_RESULT, stream_id, {"ok": False}, err_meta)
            ):
                self.close()
        except (TypeError, ValueError) as exc:
            err_meta = {
                "rejected_before_accept": not accepted,
                "error_code": ErrorCode.CODEC_VALIDATION_FAILED.value,
                "error_message": safe_exception_summary(exc),
            }
            if not self._try_send_frame(
                _frame_from_trusted_wire(FrameKind.CALL_RESULT, stream_id, {"ok": False}, err_meta)
            ):
                self.close()
