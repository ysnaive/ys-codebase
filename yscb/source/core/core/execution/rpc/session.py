"""職責:RPC雙向握手驗證、持久自癒會話、短命控制面查詢與動態埠監聽器。
信任:HELLO憑證採常數時間hmac比對;唯讀探測絕不修改或刪除daemon.json。
並發:會話以RLock護通道世代,監聽器以雙鎖分離停收與排空,鎖外關Socket。
"""

from __future__ import annotations

import hmac
import math
import os
import socket
import threading
import time
from typing import Callable, Mapping, Optional

from core.execution.rpc.channel import MultiplexedChannel
from core.execution.rpc.wire import (
    INBOUND_CONTROL_KINDS,
    MAX_FRAME_BYTES,
    MAX_HANDSHAKE_FRAME_BYTES,
    PROTOCOL_VERSION,
    FrameKind,
    InboundCallHandler,
    RemoteCallOutcome,
    RpcEndpointInfo,
    RpcFrame,
    bind_loopback_ephemeral,
    enable_tcp_nodelay,
    encode_outbound_frame,
    encode_raw_frame,
    read_daemon_endpoint_file,
    read_raw_frame,
    shutdown_and_close_sock,
)
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.observability import CancellationToken, DeadlineGuard, ms_to_safe_sec
from core.foundation.primitives import clamp_wait_sec
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import HostPath, require_pure_int

_MAX_CONCURRENT_HANDSHAKES: int = 32


def _is_valid_protocol_version(payload: Mapping[str, object]) -> bool:
    """入映射->驗協定版本->回bool"""
    proto = payload.get("protocol")
    return isinstance(proto, int) and not isinstance(proto, bool) and proto == PROTOCOL_VERSION


def _const_time_utf8_eq(left: str, right: str) -> bool:
    """入雙字串->hmac比對->回bool"""
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def _is_valid_hello_payload(
    payload: Mapping[str, object],
    expected_auth_token: str,
    expected_boot_id: str,
    expected_workspace_root: Optional[HostPath],
) -> bool:
    """入HELLO->hmac驗憑證->回bool"""
    if not _is_valid_protocol_version(payload):
        return False
    tok_raw = payload.get("auth_token")
    boot_raw = payload.get("boot_id")
    ws_raw = payload.get("workspace_root")
    if type(tok_raw) is not str or type(boot_raw) is not str or type(ws_raw) is not str or not ws_raw:
        return False
    tok_ok = _const_time_utf8_eq(tok_raw, expected_auth_token)
    boot_ok = _const_time_utf8_eq(boot_raw, expected_boot_id)
    try:
        parsed_ws = HostPath(ws_raw)
        ws_ok = expected_workspace_root is None or parsed_ws == expected_workspace_root
    except (ValueError, OSError):
        ws_ok = False
    return tok_ok and boot_ok and ws_ok


def _send_reject_ack_quietly(conn: socket.socket, max_frame_bytes: int) -> None:
    """入sock->發失敗ACK吞錯->回None"""
    try:
        conn.settimeout(2.0)
        conn.sendall(
            encode_raw_frame(
                RpcFrame(FrameKind.HELLO_ACK, 0, {"ok": False, "protocol": PROTOCOL_VERSION}),
                max_frame_bytes=max_frame_bytes,
            )
        )
    except OSError:
        pass


def _extract_optional_peer_pid(payload: Mapping[str, object]) -> Optional[int]:
    """入HELLO->擷取選配正整數對端PID->回int或None"""
    raw = payload.get("peer_pid")
    return raw if (isinstance(raw, int) and not isinstance(raw, bool) and raw > 0) else None


def _verify_inbound_hello(
    conn: socket.socket,
    expected_auth_token: str,
    expected_boot_id: str,
    expected_workspace_root: Optional[HostPath],
    max_frame_bytes: int,
    timeout_sec: float = 2.0,
) -> tuple[bool, Optional[int]]:
    """入sock->讀HELLO驗身分與對端PID->回(ok, peer_pid)"""
    try:
        enable_tcp_nodelay(conn)
        hs_cap = min(max_frame_bytes, MAX_HANDSHAKE_FRAME_BYTES)
        hello = read_raw_frame(conn, max_frame_bytes=hs_cap, deadline=time.monotonic() + timeout_sec)
        if hello is None or hello.kind != FrameKind.HELLO or hello.stream_id != 0:
            shutdown_and_close_sock(conn)
            return (False, None)
        if not _is_valid_hello_payload(
            hello.payload, expected_auth_token, expected_boot_id, expected_workspace_root
        ):
            _send_reject_ack_quietly(conn, max_frame_bytes)
            shutdown_and_close_sock(conn)
            return (False, None)
        return (True, _extract_optional_peer_pid(hello.payload))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, YscbError):
        shutdown_and_close_sock(conn)
        return (False, None)
    except BaseException:
        shutdown_and_close_sock(conn)
        raise


def _open_accepted_peer_channel(
    conn: socket.socket,
    boot_id: str,
    handler: InboundCallHandler,
    max_frame_bytes: int,
    on_closed: Optional[Callable[[MultiplexedChannel], None]] = None,
    *,
    peer_pid: Optional[int] = None,
) -> Optional[MultiplexedChannel]:
    """入sock->發ACK建通道->回通道"""
    try:
        conn.sendall(
            encode_raw_frame(
                RpcFrame(
                    kind=FrameKind.HELLO_ACK,
                    stream_id=0,
                    payload={"ok": True, "boot_id": boot_id, "protocol": PROTOCOL_VERSION},
                ),
                max_frame_bytes=max_frame_bytes,
            )
        )
        return MultiplexedChannel(
            conn,
            is_initiator=False,
            handler=handler,
            max_frame_bytes=max_frame_bytes,
            on_closed=on_closed,
            peer_pid=peer_pid,
        )
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, YscbError):
        shutdown_and_close_sock(conn)
        return None
    except BaseException:
        shutdown_and_close_sock(conn)
        raise


def accept_worker_handshake(
    conn: socket.socket,
    *,
    expected_auth_token: str,
    boot_id: str,
    handler: InboundCallHandler,
    expected_workspace_root: Optional[HostPath] = None,
    max_frame_bytes: int = MAX_FRAME_BYTES,
) -> Optional[MultiplexedChannel]:
    """入sock憑證->驗權與握手->回通道"""
    try:
        safe_max = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
        sock_tmo = conn.gettimeout()
        safe_hs = (
            min(10.0, max(0.05, sock_tmo))
            if (sock_tmo is not None and math.isfinite(sock_tmo) and sock_tmo > 0.0)
            else 2.0
        )
    except BaseException:
        shutdown_and_close_sock(conn)
        raise
    hello_ok, peer_pid = _verify_inbound_hello(
        conn, expected_auth_token, boot_id, expected_workspace_root, safe_max, safe_hs
    )
    if not hello_ok:
        return None
    return _open_accepted_peer_channel(conn, boot_id, handler, safe_max, peer_pid=peer_pid)


def _connect_and_handshake_socket(
    endpoint: RpcEndpointInfo,
    *,
    connect_timeout_sec: float = 1.0,
    max_frame_bytes: int = MAX_FRAME_BYTES,
) -> Optional[socket.socket]:
    """入座標->連迴路雙向握手並回傳已認證原始Socket（零執行緒）->回socket或None"""
    safe_timeout = clamp_wait_sec(connect_timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="connect_timeout_sec")
    safe_max = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
    deadline = time.monotonic() + safe_timeout
    hs_cap = min(safe_max, MAX_HANDSHAKE_FRAME_BYTES)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(safe_timeout)
        sock.connect((endpoint.host, endpoint.port))
        enable_tcp_nodelay(sock)
        rem_send = deadline - time.monotonic()
        if rem_send <= 0.0:
            shutdown_and_close_sock(sock)
            return None
        sock.settimeout(rem_send)
        hello = encode_raw_frame(
            RpcFrame(
                kind=FrameKind.HELLO,
                stream_id=0,
                payload={
                    "protocol": PROTOCOL_VERSION,
                    "auth_token": endpoint.auth_token,
                    "boot_id": endpoint.boot_id,
                    "workspace_root": str(endpoint.workspace_root),
                    "peer_pid": endpoint.pid,
                },
            ),
            max_frame_bytes=hs_cap,
        )
        sock.sendall(hello)
        ack = read_raw_frame(sock, max_frame_bytes=hs_cap, deadline=deadline)
        if (
            ack is None
            or ack.kind != FrameKind.HELLO_ACK
            or ack.stream_id != 0
            or ack.payload.get("ok") is not True
            or not _is_valid_protocol_version(ack.payload)
        ):
            shutdown_and_close_sock(sock)
            return None
        ack_boot = ack.payload.get("boot_id")
        if type(ack_boot) is not str or not _const_time_utf8_eq(ack_boot, endpoint.boot_id):
            shutdown_and_close_sock(sock)
            return None
        return sock
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, YscbError):
        shutdown_and_close_sock(sock)
        return None
    except BaseException:
        shutdown_and_close_sock(sock)
        raise


def connect_and_handshake(
    endpoint: RpcEndpointInfo,
    *,
    handler: Optional[InboundCallHandler] = None,
    connect_timeout_sec: float = 1.0,
    max_frame_bytes: int = MAX_FRAME_BYTES,
) -> Optional[MultiplexedChannel]:
    """入座標->連迴路雙向握手->回通道"""
    safe_max = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
    sock = _connect_and_handshake_socket(
        endpoint,
        connect_timeout_sec=connect_timeout_sec,
        max_frame_bytes=safe_max,
    )
    if sock is None:
        return None
    try:
        return MultiplexedChannel(
            sock,
            is_initiator=True,
            handler=handler,
            max_frame_bytes=safe_max,
        )
    except BaseException:
        shutdown_and_close_sock(sock)
        raise


def probe_daemon_endpoint(
    cache_dir: HostPath,
    workspace_root: HostPath,
    *,
    timeout_sec: float = 0.6,
) -> Optional[RpcEndpointInfo]:
    """入路徑->唯讀握手不刪檔->回端點"""
    safe_timeout = clamp_wait_sec(timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="timeout_sec")
    info = read_daemon_endpoint_file(cache_dir, workspace_root)
    if info is None:
        return None
    sock = _connect_and_handshake_socket(info, connect_timeout_sec=safe_timeout)
    if sock is None:
        return None
    shutdown_and_close_sock(sock)
    return info


def _abort_if_cancelled_or_expired(
    cancel_token: Optional[CancellationToken],
    guard: DeadlineGuard,
    timeout_ms: Optional[int],
    cancel_msg: str,
    *,
    check_deadline: bool = True,
) -> Optional[RemoteCallOutcome]:
    """入取消權杖與期限守衛->依序檢查取消或逾時->中止回RemoteCallOutcome否則None"""
    if cancel_token is not None and cancel_token.is_cancelled:
        c_code = ErrorCode.TASK_PREEMPTED if cancel_token.is_preempted else ErrorCode.TASK_CANCELLED
        return RemoteCallOutcome(
            was_accepted=False,
            error_code=c_code,
            error_message=cancel_token.reason or cancel_msg,
        )
    if check_deadline and guard.deadline is not None and time.monotonic() >= guard.deadline:
        return RemoteCallOutcome(
            was_accepted=False,
            error_code=ErrorCode.TASK_TIMEOUT,
            error_message=f"RPC call timed out after {timeout_ms}ms.",
        )
    return None


class PersistentRpcSession:
    """跨休眠停機自癒會話，_lock護代"""

    def __init__(
        self,
        cache_dir: HostPath,
        workspace_root: HostPath,
        *,
        handler: Optional[InboundCallHandler] = None,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        connect_timeout_sec: float = 0.8,
    ) -> None:
        """入路徑->建鎖與權杖->回會話"""
        self._cache_dir = cache_dir
        self._workspace_root = workspace_root
        self._handler = handler
        self._max_frame_bytes = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
        self._connect_timeout_sec = clamp_wait_sec(
            connect_timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="connect_timeout_sec"
        )
        self._lock = threading.RLock()
        self._closed = False
        self._close_token = CancellationToken()
        self._channel: Optional[MultiplexedChannel] = None
        self._generation = 0

    @property
    def is_connected(self) -> bool:
        """入會話->持鎖驗未關->回bool"""
        with self._lock:
            return self._channel is not None and not self._channel.is_closed

    @property
    def channel_generation(self) -> int:
        """入會話->持鎖讀世代數->回int"""
        with self._lock:
            return self._generation

    def call(
        self,
        payload: JsonObject,
        *,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
        cancel_token: Optional[CancellationToken] = None,
        timeout_ms: Optional[int] = None,
        on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]] = None,
        trusted_payload: bool = False,
    ) -> RemoteCallOutcome:
        """入負載->併關閉權杖呼叫->回結果"""
        if timeout_ms is not None:
            require_pure_int(timeout_ms, "timeout_ms", min_val=None, max_val=None)
        if self._closed:
            return RemoteCallOutcome(
                was_accepted=False,
                error_code=ErrorCode.TASK_CANCELLED,
                error_message="PersistentRpcSession is closed.",
            )
        eff_tok, unreg = CancellationToken.combine(self._close_token, cancel_token)
        try:
            outcome, _reached = self.call_with_reachability(
                payload,
                on_progress=on_progress,
                cancel_token=eff_tok,
                timeout_ms=timeout_ms,
                on_reconnect_wait=on_reconnect_wait,
                trusted_payload=trusted_payload,
            )
        finally:
            unreg()
        if not outcome.was_accepted and self._closed and (cancel_token is None or not cancel_token.is_cancelled):
            return RemoteCallOutcome(
                was_accepted=False,
                error_code=ErrorCode.TASK_CANCELLED,
                error_message="PersistentRpcSession closed before call acceptance.",
            )
        return outcome

    def call_with_reachability(
        self,
        payload: JsonObject,
        *,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
        cancel_token: Optional[CancellationToken] = None,
        timeout_ms: Optional[int] = None,
        on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]] = None,
        trusted_payload: bool = False,
    ) -> tuple[RemoteCallOutcome, bool]:
        """入負載->收單前斷線重連->回元組"""
        if timeout_ms is not None:
            require_pure_int(timeout_ms, "timeout_ms", min_val=None, max_val=None)
        if cancel_token is not None and cancel_token.is_cancelled:
            c_code = ErrorCode.TASK_PREEMPTED if cancel_token.is_preempted else ErrorCode.TASK_CANCELLED
            return (
                RemoteCallOutcome(
                    was_accepted=False,
                    error_code=c_code,
                    error_message=cancel_token.reason or "RPC call cancelled before start.",
                ),
                False,
            )
        if timeout_ms is not None and timeout_ms <= 0:
            return (
                RemoteCallOutcome(
                    was_accepted=False,
                    error_code=ErrorCode.TASK_TIMEOUT,
                    error_message=f"RPC call timed out immediately (timeout_ms={timeout_ms}).",
                ),
                False,
            )
        guard = DeadlineGuard.from_timeout_ms(timeout_ms, cancel_token)
        reached_any = False
        attempt = 0
        while True:
            try:
                rem_ms = guard.remaining_ms(timeout_ms, expired_message=f"RPC call timed out after {timeout_ms}ms.")
            except YscbError as exc:
                return (
                    RemoteCallOutcome(was_accepted=False, error_code=ErrorCode.TASK_TIMEOUT, error_message=exc.detail.message),
                    reached_any,
                )
            aborted = _abort_if_cancelled_or_expired(
                cancel_token,
                guard,
                timeout_ms,
                "RPC call cancelled before connect.",
                check_deadline=False,
            )
            if aborted is not None:
                return (aborted, reached_any)
            ch = self._ensure_channel(guard=guard, cancel_token=cancel_token)
            if ch is None:
                aborted = _abort_if_cancelled_or_expired(
                    cancel_token, guard, timeout_ms, "RPC call cancelled during connect."
                )
                if aborted is not None:
                    return (aborted, reached_any)
                if attempt < 2 and self._can_retry_missing(guard, on_reconnect_wait):
                    attempt += 1
                    continue
                aborted = _abort_if_cancelled_or_expired(
                    cancel_token, guard, timeout_ms, "RPC call cancelled."
                )
                if aborted is not None:
                    return (aborted, reached_any)
                return (
                    RemoteCallOutcome(
                        was_accepted=False,
                        transport_lost=True,
                        error_code=ErrorCode.DAEMON_UNAVAILABLE,
                        error_message="No online daemon endpoint available.",
                    ),
                    reached_any,
                )
            reached_any = True
            outcome = ch.call(
                payload,
                on_progress=on_progress,
                cancel_token=cancel_token,
                timeout_ms=rem_ms,
                cancel_grace_ms=500,
                trusted_payload=trusted_payload,
            )
            if outcome.transport_lost:
                self._discard_channel(ch, force_close=True)
            if (
                not outcome.was_accepted
                and (outcome.transport_lost or outcome.rejected_before_accept)
                and self._should_retry_unaccepted(ch, outcome, attempt, guard, on_reconnect_wait)
            ):
                attempt += 1
                continue
            return (outcome, True)

    def _can_retry_missing(
        self,
        guard: DeadlineGuard,
        on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]],
    ) -> bool:
        """入守衛->等重連回呼或端點->回bool"""
        with self._lock:
            if self._closed:
                return False
        return _wait_before_rpc_retry(
            self._cache_dir,
            self._workspace_root,
            guard,
            on_reconnect_wait,
        )

    def close(self) -> None:
        """入會話->標關閉鎖外關埠->回None"""
        with self._lock:
            self._closed = True
            ch = self._channel
            self._channel = None
        self._close_token.cancel(reason="PersistentRpcSession closed.")
        if ch is not None:
            ch.close()

    def _ensure_channel(
        self,
        *,
        guard: Optional[DeadlineGuard] = None,
        cancel_token: Optional[CancellationToken] = None,
    ) -> Optional[MultiplexedChannel]:
        """入守衛->複用或握手建通道->回通道"""
        with self._lock:
            if self._closed:
                return None
            if self._channel is not None and self._channel.is_usable:
                return self._channel
            self._channel = None
        if cancel_token is not None and cancel_token.is_cancelled:
            return None
        eff_conn_sec = self._connect_timeout_sec
        if guard is not None and guard.deadline is not None:
            rem_s = guard.deadline - time.monotonic()
            if rem_s <= 0.0:
                return None
            eff_conn_sec = max(0.01, min(eff_conn_sec, rem_s))
        info = read_daemon_endpoint_file(self._cache_dir, self._workspace_root)
        if info is None:
            return None
        new_ch = connect_and_handshake(
            info,
            handler=self._handler,
            connect_timeout_sec=eff_conn_sec,
            max_frame_bytes=self._max_frame_bytes,
        )
        if new_ch is None:
            return None
        existing: Optional[MultiplexedChannel] = None
        with self._lock:
            if not self._closed and (self._channel is None or not self._channel.is_usable):
                self._channel = new_ch
                self._generation += 1
                return new_ch
            if not self._closed:
                existing = self._channel
        new_ch.close()
        return existing

    def _should_retry_unaccepted(
        self,
        ch: MultiplexedChannel,
        outcome: RemoteCallOutcome,
        attempt: int,
        guard: DeadlineGuard,
        on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]],
    ) -> bool:
        """入未收單->排終態汰舊重連->回bool"""
        aborted = outcome.error_code in (
            ErrorCode.TASK_CANCELLED,
            ErrorCode.TASK_PREEMPTED,
            ErrorCode.TASK_TIMEOUT,
            ErrorCode.PAYLOAD_TOO_LARGE,
        ) or (guard.cancel_token is not None and guard.cancel_token.is_cancelled)
        if self._closed or aborted:
            return False
        if not outcome.transport_lost:
            self._discard_channel(ch, force_close=False)
        if attempt >= 2:
            return False
        return _wait_before_rpc_retry(
            self._cache_dir,
            self._workspace_root,
            guard,
            on_reconnect_wait,
        )

    def _discard_channel(self, target: MultiplexedChannel, *, force_close: bool) -> None:
        """入通道->解綁強關或退役->回None"""
        with self._lock:
            if self._channel is target:
                self._channel = None
        if force_close:
            target.close()
        else:
            target.close_when_idle()


def _wait_before_rpc_retry(
    cache_dir: HostPath,
    workspace_root: HostPath,
    guard: DeadlineGuard,
    on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]],
) -> bool:
    """入守衛->跑回呼或探端點->回bool"""
    cancel_token = guard.cancel_token
    if cancel_token is not None and cancel_token.is_cancelled:
        return False
    if guard.deadline is not None and time.monotonic() >= guard.deadline:
        return False
    if on_reconnect_wait is not None and on_reconnect_wait(cancel_token):
        return True
    if read_daemon_endpoint_file(cache_dir, workspace_root) is not None:
        time.sleep(0.03)
        return True
    return False


def call_ephemeral_daemon_rpc(
    endpoint_dirs: tuple[HostPath, HostPath],
    payload: JsonObject,
    *,
    on_progress: Optional[Callable[[JsonObject], None]] = None,
    cancel_token: Optional[CancellationToken] = None,
    timeout_ms: Optional[int] = None,
    on_reconnect_wait: Optional[Callable[[Optional[CancellationToken]], bool]] = None,
    trusted_payload: bool = False,
) -> Optional[RemoteCallOutcome]:
    """入目錄負載->短命單次呼叫->回結果"""
    cache_dir, workspace_root = endpoint_dirs
    conn_cap = (
        min(2.5, ms_to_safe_sec(timeout_ms, min_sec=0.02))
        if (type(timeout_ms) is int and timeout_ms > 0)
        else 2.5
    )
    session = PersistentRpcSession(cache_dir, workspace_root, connect_timeout_sec=conn_cap)
    try:
        outcome, reached = session.call_with_reachability(
            payload,
            on_progress=on_progress,
            cancel_token=cancel_token,
            timeout_ms=timeout_ms,
            on_reconnect_wait=on_reconnect_wait,
            trusted_payload=trusted_payload,
        )
    finally:
        session.close()
    terminal_pre = outcome.error_code in (
        ErrorCode.TASK_TIMEOUT,
        ErrorCode.TASK_CANCELLED,
        ErrorCode.TASK_PREEMPTED,
        ErrorCode.PAYLOAD_TOO_LARGE,
    )
    return outcome if (reached or terminal_pre) else None


def query_daemon_control(
    cache_dir: HostPath,
    workspace_root: HostPath,
    kind: FrameKind,
    payload: Optional[JsonObject] = None,
    *,
    timeout_ms: int = 15000,
) -> Optional[JsonObject]:
    """入路徑型別->握手同步發控制幀（零執行緒）->回字典"""
    safe_ms = require_pure_int(timeout_ms, "timeout_ms", min_val=1, max_val=None)
    if kind not in INBOUND_CONTROL_KINDS and kind != FrameKind.PING:
        return None
    t0 = time.monotonic()
    deadline = t0 + ms_to_safe_sec(safe_ms, min_sec=0.001)
    ep = read_daemon_endpoint_file(cache_dir, workspace_root)
    if ep is None:
        return None
    conn_sec = min(1.0, ms_to_safe_sec(safe_ms, min_sec=0.01))
    sock = _connect_and_handshake_socket(ep, connect_timeout_sec=conn_sec)
    if sock is None:
        return None
    try:
        req_id = os.urandom(16).hex()
        expected_ack = FrameKind.PONG if kind == FrameKind.PING else FrameKind.CONTROL_ACK
        encoded = encode_outbound_frame(
            kind,
            0,
            payload or {},
            {"req_id": req_id},
            max_frame_bytes=MAX_FRAME_BYTES,
        )
        rem_send = deadline - time.monotonic()
        if rem_send <= 0.0:
            return None
        sock.settimeout(rem_send)
        sock.sendall(encoded)
        while True:
            rem_read = deadline - time.monotonic()
            if rem_read <= 0.0:
                return None
            frame = read_raw_frame(sock, max_frame_bytes=MAX_FRAME_BYTES, deadline=deadline)
            if frame is None:
                return None
            if frame.kind == FrameKind.PING:
                pong_bytes = encode_outbound_frame(
                    FrameKind.PONG,
                    0,
                    {},
                    frame.meta,
                    max_frame_bytes=MAX_FRAME_BYTES,
                    trusted=True,
                )
                rem_pong = deadline - time.monotonic()
                if rem_pong > 0.0:
                    sock.settimeout(rem_pong)
                    sock.sendall(pong_bytes)
                continue
            if frame.kind == expected_ack and frame.meta.get("req_id") == req_id:
                return frame.payload
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, YscbError):
        return None
    finally:
        shutdown_and_close_sock(sock)


class RpcServerListener:
    """動態埠監聽器，雙鎖分停收與排空"""

    def __init__(
        self,
        workspace_root: HostPath,
        handler: InboundCallHandler,
        *,
        boot_id: Optional[str] = None,
        auth_token: Optional[str] = None,
        max_frame_bytes: int = MAX_FRAME_BYTES,
    ) -> None:
        """入工作區->建雙鎖->回實例"""
        self._workspace_root = workspace_root
        self._handler = handler
        self._boot_id = boot_id or os.urandom(16).hex()
        self._auth_token = auth_token or os.urandom(16).hex()
        self._max_frame_bytes = require_pure_int(max_frame_bytes, "max_frame_bytes", min_val=1, max_val=None)
        self._server_sock: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._stop_accept = False
        self._admitted_cond = threading.Condition()
        self._admitted_handshakes = 0
        self._closed_all = False
        self._stop_lock = threading.Lock()
        self._handshaking_socks: set[socket.socket] = set()
        self._handshake_sem = threading.BoundedSemaphore(_MAX_CONCURRENT_HANDSHAKES)
        self._handshake_threads: list[threading.Thread] = []
        self._channels: set[MultiplexedChannel] = set()
        self._endpoint: Optional[RpcEndpointInfo] = None

    @property
    def endpoint(self) -> Optional[RpcEndpointInfo]:
        """入監聽器->持鎖讀端點->回端點"""
        with self._admitted_cond:
            return self._endpoint

    def start(self, *, pid: Optional[int] = None) -> RpcEndpointInfo:
        """入pid->綁埠啟接受緒->回端點"""
        with self._stop_lock:
            with self._admitted_cond:
                if self._server_sock is not None:
                    raise RuntimeError("RpcServerListener is already running.")
                self._closed_all = False
                self._stop_accept = False
            eff_pid = os.getpid() if pid is None else require_pure_int(pid, "pid", min_val=1, max_val=None)
            srv = bind_loopback_ephemeral(backlog=64)
            srv.settimeout(0.05)
            port = int(srv.getsockname()[1])
            info = RpcEndpointInfo(
                pid=eff_pid,
                host="127.0.0.1",
                port=port,
                boot_id=self._boot_id,
                auth_token=self._auth_token,
                workspace_root=self._workspace_root,
            )
            accept_t = threading.Thread(target=self._accept_loop, name="yscb-rpc-accept", daemon=True)
            with self._admitted_cond:
                self._server_sock = srv
                self._endpoint = info
                self._accept_thread = accept_t
            try:
                accept_t.start()
            except BaseException:
                with self._admitted_cond:
                    self._server_sock = None
                    self._endpoint = None
                    self._accept_thread = None
                shutdown_and_close_sock(srv)
                raise
            return info

    def stop_accepting(self) -> None:
        """入監聽器->關埠收握手緒->回None"""
        with self._stop_lock:
            with self._admitted_cond:
                self._stop_accept = True
                srv = self._server_sock
                self._server_sock = None
                t = self._accept_thread
                self._accept_thread = None
            if srv is not None:
                shutdown_and_close_sock(srv)
            if t is not None and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=2.0)
            with self._admitted_cond:
                hs_socks = list(self._handshaking_socks)
                hs_threads = [
                    ht for ht in self._handshake_threads if ht.is_alive() and ht is not threading.current_thread()
                ]
                self._handshake_threads.clear()
            for hs_sock in hs_socks:
                shutdown_and_close_sock(hs_sock)
            for ht in hs_threads:
                ht.join(timeout=1.0)

    def flush_inbound_controls(self, timeout_sec: float = 1.0) -> None:
        """入秒->等握手逐通道排空->回None"""
        safe_sec = clamp_wait_sec(timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="timeout_sec")
        deadline = time.monotonic() + safe_sec
        with self._admitted_cond:
            while self._admitted_handshakes > 0 and time.monotonic() < deadline:
                self._admitted_cond.wait(timeout=0.01)
            channels = list(self._channels)
        for ch in channels:
            ch.wait_inbound_controls_flushed(timeout_sec=max(0.05, deadline - time.monotonic()))

    def close_all(self) -> None:
        """入監聽器->停收排空強關->回None"""
        self.stop_accepting()
        self.flush_inbound_controls(timeout_sec=1.0)
        with self._admitted_cond:
            self._closed_all = True
            channels = list(self._channels)
            self._channels.clear()
        for ch in channels:
            ch.close()

    def _accept_loop(self) -> None:
        """入執行緒->取號誌啟握手->退出"""
        while True:
            with self._admitted_cond:
                srv = None if self._stop_accept else self._server_sock
            if srv is None:
                break
            try:
                conn, _addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self._handshake_sem.acquire(timeout=0.5):
                shutdown_and_close_sock(conn)
                continue
            with self._admitted_cond:
                if self._stop_accept:
                    self._handshake_sem.release()
                    shutdown_and_close_sock(conn)
                    break
                self._handshaking_socks.add(conn)
                self._handshake_threads = [ht for ht in self._handshake_threads if ht.is_alive()]
                hs_t = threading.Thread(
                    target=self._handshake_client,
                    args=(conn,),
                    name="yscb-rpc-handshake",
                    daemon=True,
                )
                self._handshake_threads.append(hs_t)
            try:
                hs_t.start()
            except BaseException as exc:
                self._handshake_sem.release()
                with self._admitted_cond:
                    self._handshaking_socks.discard(conn)
                shutdown_and_close_sock(conn)
                if not isinstance(exc, Exception):
                    raise

    def _remove_closed_channel(self, ch: MultiplexedChannel) -> None:
        """入已關通道->持鎖移除->回None"""
        with self._admitted_cond:
            self._channels.discard(ch)

    def _try_admit_handshake_sock(self, conn: socket.socket) -> bool:
        """入已驗sock->驗未停增數->回bool"""
        with self._admitted_cond:
            self._handshaking_socks.discard(conn)
            if self._stop_accept or self._closed_all:
                return False
            self._admitted_handshakes += 1
            return True

    def _finish_admitted_handshake(self, ch: Optional[MultiplexedChannel]) -> None:
        """入新通道->納管或退件關->回None"""
        reject = False
        with self._admitted_cond:
            if ch is not None:
                if self._closed_all or ch.is_closed:
                    reject = True
                else:
                    self._channels.add(ch)
            self._admitted_handshakes = max(0, self._admitted_handshakes - 1)
            self._admitted_cond.notify_all()
        if reject and ch is not None:
            ch.close()

    def _handshake_client(self, conn: socket.socket) -> None:
        """入sock->驗HELLO建通道->回None"""
        try:
            with self._admitted_cond:
                info = None if self._stop_accept else self._endpoint
            if info is None:
                shutdown_and_close_sock(conn)
                return
            hello_ok, peer_pid = _verify_inbound_hello(
                conn, info.auth_token, info.boot_id, info.workspace_root, self._max_frame_bytes
            )
            if not hello_ok:
                return
            if not self._try_admit_handshake_sock(conn):
                _send_reject_ack_quietly(conn, self._max_frame_bytes)
                shutdown_and_close_sock(conn)
                return
            ch: Optional[MultiplexedChannel] = None
            try:
                ch = _open_accepted_peer_channel(
                    conn,
                    info.boot_id,
                    self._handler,
                    self._max_frame_bytes,
                    on_closed=self._remove_closed_channel,
                    peer_pid=peer_pid,
                )
            finally:
                self._finish_admitted_handshake(ch)
        finally:
            with self._admitted_cond:
                self._handshaking_socks.discard(conn)
            self._handshake_sem.release()
