"""職責:RPC訊框型別、線路編解碼、端點讀寫與底層Socket/平台傳輸工具;不管多工狀態機。
信任:限64MiB、嚴格JSON無NaN與迴路位址驗證;唯讀端點檔不刪不改。
並發:純函式與凍結值物件無共享可變狀態;Socket操作由呼叫端管生命週期。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import errno
import json
import os
import select
import selectors
import socket
import struct
import threading
import time
from typing import Callable, Mapping, Optional, Protocol, Sequence

from core.filesystem.fs import read_json_dict
from core.foundation.errors import ErrorCode, safe_exception_summary
from core.foundation.observability import CancellationToken
from core.foundation.json_strict import (
    MAX_ENVELOPE_JSON_DEPTH,
    JsonObject,
    clone_strict_json_object,
    strict_parse_json_object,
    validate_wire_json_object,
)
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _RPC_WIN_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _RPC_WIN_OPEN_PROC = _RPC_WIN_K32.OpenProcess
    _RPC_WIN_OPEN_PROC.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _RPC_WIN_OPEN_PROC.restype = wintypes.HANDLE

    _RPC_WIN_CLOSE_HANDLE = _RPC_WIN_K32.CloseHandle
    _RPC_WIN_CLOSE_HANDLE.argtypes = (wintypes.HANDLE,)
    _RPC_WIN_CLOSE_HANDLE.restype = wintypes.BOOL

    _RPC_WIN_WAIT_SINGLE = _RPC_WIN_K32.WaitForSingleObject
    _RPC_WIN_WAIT_SINGLE.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _RPC_WIN_WAIT_SINGLE.restype = wintypes.DWORD

    _RPC_WIN_GET_EXIT = _RPC_WIN_K32.GetExitCodeProcess
    _RPC_WIN_GET_EXIT.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _RPC_WIN_GET_EXIT.restype = wintypes.BOOL


def is_daemon_pid_alive(pid: int) -> bool:
    """入PID -> 免載入subprocess輕量探測守護進程存活與Linux殭屍過濾 -> 回bool。"""
    max_pid = 0xFFFFFFFF if IS_WINDOWS else 0x7FFFFFFF
    if type(pid) is not int or pid <= 0 or pid > max_pid:
        return False
    if IS_WINDOWS:
        handle = _RPC_WIN_OPEN_PROC(0x00100000 | 0x1000, False, pid)
        if handle:
            try:
                return int(_RPC_WIN_WAIT_SINGLE(handle, 0)) == 0x00000102
            finally:
                _RPC_WIN_CLOSE_HANDLE(handle)
        handle = _RPC_WIN_OPEN_PROC(0x1000, False, pid)
        if not handle:
            return int(ctypes.get_last_error()) == 5
        try:
            exit_code = wintypes.DWORD(0)
            if _RPC_WIN_GET_EXIT(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == 259
            return True
        finally:
            _RPC_WIN_CLOSE_HANDLE(handle)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH
    try:
        fd = os.open(f"/proc/{pid}/stat", os.O_RDONLY)
        try:
            raw = os.read(fd, 4096)
        finally:
            os.close(fd)
    except OSError:
        return True
    rparen = raw.rfind(b")")
    if rparen != -1 and len(raw) > rparen + 2 and raw[rparen + 2 : rparen + 3] == b"Z":
        return False
    return True


MAX_FRAME_BYTES: int = 64 * 1024 * 1024
DAEMON_SUBDIR: str = "daemon"
DAEMON_ENDPOINT_FILENAME: str = "daemon.json"
MAX_HANDSHAKE_FRAME_BYTES: int = 64 * 1024
PROTOCOL_VERSION: int = 2
_RECV_CHUNK_BYTES: int = 64 * 1024
_HEADER_STRUCT = struct.Struct(">I")


class FrameKind(Enum):
    """全雙工訊框列舉，不可變"""

    HELLO = "hello"
    HELLO_ACK = "hello_ack"
    CALL_START = "call_start"
    CALL_ACCEPTED = "call_accepted"
    PROGRESS = "progress"
    CANCEL = "cancel"
    CALL_RESULT = "call_result"
    CONTROL_REQUEST = "control_request"
    CONTROL_QUIESCE = "control_quiesce"
    CONTROL_RESUME = "control_resume"
    CONTROL_STATUS = "control_status"
    CONTROL_RELOAD = "control_reload"
    CONTROL_STOP = "control_stop"
    CONTROL_ACK = "control_ack"
    PING = "ping"
    PONG = "pong"


INBOUND_CONTROL_KINDS: frozenset[FrameKind] = frozenset(
    {
        FrameKind.CONTROL_REQUEST,
        FrameKind.CONTROL_QUIESCE,
        FrameKind.CONTROL_RESUME,
        FrameKind.CONTROL_STATUS,
        FrameKind.CONTROL_RELOAD,
        FrameKind.CONTROL_STOP,
    }
)


@dataclass(frozen=True, slots=True)
class DaemonConnectionConfig:
    """凍結連線策略，純bool"""

    enabled: bool = True
    auto_spawn: bool = True
    strict_hot_dispatch: bool = False

    def __post_init__(self) -> None:
        """入欄位->驗純bool->過或拋"""
        require_pure_bool(self.enabled, "DaemonConnectionConfig.enabled")
        require_pure_bool(self.auto_spawn, "DaemonConnectionConfig.auto_spawn")
        require_pure_bool(self.strict_hot_dispatch, "DaemonConnectionConfig.strict_hot_dispatch")


@dataclass(frozen=True, slots=True)
class RpcEndpointInfo:
    """凍結座標，限127.0.0.1正埠"""

    pid: int
    host: str
    port: int
    boot_id: str
    auth_token: str
    workspace_root: HostPath

    def __post_init__(self) -> None:
        """入座標->驗正埠迴路->過或拋"""
        require_pure_int(self.pid, "RpcEndpointInfo.pid", min_val=1)
        require_pure_int(self.port, "RpcEndpointInfo.port", min_val=1, max_val=65535)
        if not isinstance(self.workspace_root, HostPath):
            raise ValueError("RpcEndpointInfo.workspace_root must be a HostPath.")
        require_pure_str(self.host, "RpcEndpointInfo.host", non_empty=True)
        require_pure_str(self.boot_id, "RpcEndpointInfo.boot_id", non_empty=True)
        require_pure_str(self.auth_token, "RpcEndpointInfo.auth_token", non_empty=True)
        if self.host != "127.0.0.1":
            raise ValueError(f"RpcEndpointInfo.host must be loopback '127.0.0.1', got {self.host!r}")


@dataclass(frozen=True, slots=True)
class RpcFrame:
    """凍結訊框，隔離payload與meta"""

    kind: FrameKind
    stream_id: int
    payload: JsonObject = field(default_factory=dict)
    meta: JsonObject = field(default_factory=dict)

    def __post_init__(self) -> None:
        """入欄位->驗流號深拷->過或拋"""
        if not isinstance(self.kind, FrameKind):
            raise ValueError(f"RpcFrame.kind must be FrameKind, got {self.kind!r}")
        require_pure_int(self.stream_id, "RpcFrame.stream_id", min_val=0, max_val=0x7FFFFFFF)
        try:
            norm_pl = clone_strict_json_object(
                self.payload,
                max_depth=MAX_ENVELOPE_JSON_DEPTH,
                label="RpcFrame.payload",
            )
            norm_meta = clone_strict_json_object(
                self.meta,
                max_depth=MAX_ENVELOPE_JSON_DEPTH,
                label="RpcFrame.meta",
            )
        except TypeError as exc:
            raise ValueError(safe_exception_summary(exc)) from exc
        object.__setattr__(self, "payload", norm_pl)
        object.__setattr__(self, "meta", norm_meta)


@dataclass(frozen=True, slots=True)
class RemoteCallOutcome:
    """凍結結果，was_accepted分收單"""

    was_accepted: bool
    transport_lost: bool = False
    rejected_before_accept: bool = False
    error_code: Optional[ErrorCode] = None
    result_payload: Optional[JsonObject] = None
    error_message: Optional[str] = None
    error_remediation: Optional[str] = None
    error_source_task: Optional[str] = None

    def __post_init__(self) -> None:
        """入欄位->驗型別深度->過或拋"""
        for flag, label in (
            (self.was_accepted, "was_accepted"),
            (self.transport_lost, "transport_lost"),
            (self.rejected_before_accept, "rejected_before_accept"),
        ):
            if not isinstance(flag, bool):
                raise ValueError(f"RemoteCallOutcome.{label} must be a bool, got {flag!r}")
        if self.error_code is not None and not isinstance(self.error_code, ErrorCode):
            raise ValueError(f"RemoteCallOutcome.error_code must be ErrorCode, got {self.error_code!r}")
        if self.result_payload is not None:
            try:
                validate_wire_json_object(
                    self.result_payload,
                    max_depth=MAX_ENVELOPE_JSON_DEPTH,
                    label="RemoteCallOutcome.result_payload",
                )
            except TypeError as exc:
                raise ValueError(safe_exception_summary(exc)) from exc
        if self.error_message is not None:
            require_pure_str(self.error_message, "RemoteCallOutcome.error_message")
        if self.error_remediation is not None:
            require_pure_str(self.error_remediation, "RemoteCallOutcome.error_remediation")
        if self.error_source_task is not None:
            require_pure_str(self.error_source_task, "RemoteCallOutcome.error_source_task")


def _frame_from_trusted_wire(kind: FrameKind, stream_id: int, payload: JsonObject, meta: JsonObject) -> RpcFrame:
    """入已驗四元組->直配->回幀"""
    inst = object.__new__(RpcFrame)
    object.__setattr__(inst, "kind", kind)
    object.__setattr__(inst, "stream_id", stream_id)
    object.__setattr__(inst, "payload", payload)
    object.__setattr__(inst, "meta", meta)
    return inst


class InboundCallHandler(Protocol):
    """入站串流與控制幀協定"""

    def on_call(
        self,
        stream_id: int,
        payload: JsonObject,
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入流與回呼->跑入站->回元組"""
        ...

    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入控制幀->拒收->回錯字典"""
        _ = payload
        return {
            "ok": False,
            "error": ErrorCode.CODEC_VALIDATION_FAILED.value,
            "message": f"Unsupported control frame: {kind.value}",
        }


def enable_tcp_nodelay(sock: socket.socket) -> None:
    """入sock->開NODELAY->回None"""
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


def bind_loopback_ephemeral(*, backlog: int = 64) -> socket.socket:
    """入backlog->綁獨佔埠->回sock"""
    safe_backlog = min(require_pure_int(backlog, "backlog", min_val=1, max_val=None), 4096)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if IS_WINDOWS:
            try:
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except (AttributeError, OSError):
                pass
        # Why: 綁迴路搭Windows獨佔埠防劫持。
        srv.bind(("127.0.0.1", 0))
        srv.listen(safe_backlog)
        return srv
    except BaseException:
        try:
            srv.close()
        except OSError:
            pass
        raise


def shutdown_and_close_sock(sock: socket.socket) -> None:
    """入sock->雙向關埠->回None"""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _wait_sock_readable(sock: socket.socket, timeout_sec: float) -> Optional[bool]:
    """入sock秒->等可讀->回bool或None"""
    if sock.fileno() < 0:
        return None
    try:
        rlist, _, _ = select.select([sock], [], [], timeout_sec)
        return bool(rlist)
    except ValueError:
        if sock.fileno() < 0:
            return None
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(sock, selectors.EVENT_READ)
                return bool(sel.select(timeout=timeout_sec))
        except (OSError, ValueError):
            return None
    except OSError:
        return None


def _recv_exact(sock: socket.socket, n: int, *, deadline: Optional[float] = None) -> Optional[bytes]:
    """入sock長->讀滿->回bytes或None"""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        if deadline is not None:
            rem_sec = deadline - time.monotonic()
            if rem_sec <= 0.0:
                return None
            sock.settimeout(rem_sec)
        try:
            chunk = sock.recv(min(remaining, _RECV_CHUNK_BYTES))
        except (BlockingIOError, InterruptedError):
            while True:
                if deadline is not None and time.monotonic() >= deadline:
                    return None
                wait_s = 0.05 if deadline is None else min(0.05, max(0.001, deadline - time.monotonic()))
                ready = _wait_sock_readable(sock, wait_s)
                if ready is None:
                    return None
                if ready:
                    break
            continue
        except OSError:
            return None
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_raw_frame(
    sock: socket.socket,
    *,
    max_frame_bytes: int,
    deadline: Optional[float] = None,
) -> Optional[RpcFrame]:
    """入sock->讀頭解幀->回幀或拋"""
    header = _recv_exact(sock, _HEADER_STRUCT.size, deadline=deadline)
    if header is None:
        return None
    (payload_len,) = _HEADER_STRUCT.unpack(header)
    if payload_len > max_frame_bytes:
        raise ValueError(f"Inbound RPC frame ({payload_len} bytes) exceeds limit ({max_frame_bytes} bytes)")
    body = _recv_exact(sock, payload_len, deadline=deadline)
    if body is None:
        return None
    decoded = strict_parse_json_object(body.decode("utf-8"))
    payload = decoded["payload"] if "payload" in decoded else {}
    meta = decoded["meta"] if "meta" in decoded else {}
    if not isinstance(payload, Mapping) or not isinstance(meta, Mapping):
        raise TypeError("Inbound RPC frame payload and meta must be JSON objects")
    stream_raw = decoded["stream_id"]
    if type(stream_raw) is not int or stream_raw < 0 or stream_raw > 0x7FFFFFFF:
        raise TypeError("Inbound RPC stream_id must be a non-negative 31-bit int")
    if not isinstance(payload, dict) or not isinstance(meta, dict):
        raise TypeError("Inbound RPC frame payload and meta must be JSON dicts")
    return _frame_from_trusted_wire(
        kind=FrameKind(str(decoded["kind"])),
        stream_id=stream_raw,
        payload=payload,
        meta=meta,
    )


def _resolve_msg_dontwait() -> int:
    """入平台->取DONTWAIT->回int"""
    if IS_WINDOWS:
        return 0
    try:
        return int(socket.MSG_DONTWAIT)
    except AttributeError:
        return 0


_MSG_DONTWAIT: int = _resolve_msg_dontwait()


def encode_raw_frame(frame: RpcFrame, *, max_frame_bytes: int) -> bytes:
    """入幀->編JSON加頭->回bytes或拋"""
    wire_doc: dict[str, object] = {
        "kind": frame.kind.value,
        "stream_id": frame.stream_id,
        "payload": frame.payload,
    }
    if frame.meta:
        wire_doc["meta"] = frame.meta
    try:
        body = json.dumps(
            wire_doc,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except RecursionError as exc:
        raise ValueError("Outbound RPC frame exceeded maximum JSON recursion depth.") from exc
    if len(body) > max_frame_bytes:
        raise OverflowError(f"Outbound RPC frame ({len(body)} bytes) exceeds limit ({max_frame_bytes} bytes)")
    return _HEADER_STRUCT.pack(len(body)) + body


def encode_outbound_frame(
    kind: FrameKind,
    stream_id: int,
    payload: JsonObject,
    meta: Optional[JsonObject] = None,
    *,
    max_frame_bytes: int,
    trusted: bool = False,
) -> bytes:
    """入出站欄位與可信旗標->免深拷貝直編或按需檢核線路JSON->回bytes或拋錯"""
    eff_meta: JsonObject = meta if meta is not None else {}
    if trusted:
        return encode_raw_frame(
            _frame_from_trusted_wire(kind, stream_id, payload, eff_meta),
            max_frame_bytes=max_frame_bytes,
        )
    validate_wire_json_object(payload, max_depth=MAX_ENVELOPE_JSON_DEPTH, label="RpcFrame.payload")
    if eff_meta:
        validate_wire_json_object(eff_meta, max_depth=MAX_ENVELOPE_JSON_DEPTH, label="RpcFrame.meta")
    try:
        return encode_raw_frame(
            _frame_from_trusted_wire(kind, stream_id, payload, eff_meta),
            max_frame_bytes=max_frame_bytes,
        )
    except TypeError:
        return encode_raw_frame(
            RpcFrame(kind=kind, stream_id=stream_id, payload=payload, meta=eff_meta),
            max_frame_bytes=max_frame_bytes,
        )


def _is_sock_writable_ready(sock: socket.socket, timeout_sec: float) -> Optional[bool]:
    """入sock秒->探可寫->回bool或None"""
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(sock, selectors.EVENT_WRITE)
            return bool(sel.select(timeout=timeout_sec))
    except (OSError, ValueError):
        return None


def _try_send_slice(sock: socket.socket, view: memoryview) -> Optional[int]:
    """入切片->非阻塞寫->回寫數或None"""
    try:
        return sock.send(view, _MSG_DONTWAIT)
    except (BlockingIOError, InterruptedError):
        return 0
    except OSError:
        return None


def send_frame_bounded(
    sock: socket.socket,
    data: bytes,
    stall_sec: float,
    is_closed_fn: Callable[[], bool],
) -> bool:
    """入sock與bytes->限時寫->回bool"""
    mv = memoryview(data)
    offset = 0
    total = len(data)
    stall_deadline = time.monotonic() + stall_sec
    while offset < total:
        if is_closed_fn():
            return False
        sent = _try_send_slice(sock, mv[offset : offset + 65536])
        if sent is None:
            return False
        if sent > 0:
            offset += sent
            stall_deadline = time.monotonic() + stall_sec
            continue
        if time.monotonic() >= stall_deadline:
            return False
        if _is_sock_writable_ready(sock, 0.05) is None:
            time.sleep(0.005)
    return True


def dispatch_cancel_thunks(thunks: Sequence[Callable[[], None]], *, from_io_thread: bool = True) -> None:
    """入回呼->改派背景跑->回None"""
    if not thunks:
        return
    packed = tuple(thunks)
    if from_io_thread:
        try:
            threading.Thread(
                target=CancellationToken.run_callbacks,
                args=(packed,),
                name="yscb-rpc-cancel",
                daemon=True,
            ).start()
            return
        except RuntimeError:
            pass
    CancellationToken.run_callbacks(packed)


def encode_control_ack_bytes(req_id: str, resp: JsonObject, max_frame_bytes: int) -> Optional[bytes]:
    """入號回應->編ACK或錯幀->回bytes"""
    meta_out: JsonObject = {"req_id": req_id}
    try:
        return encode_outbound_frame(
            FrameKind.CONTROL_ACK,
            0,
            resp,
            meta_out,
            max_frame_bytes=max_frame_bytes,
        )
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        fallback: JsonObject = {"ok": False, "error": safe_exception_summary(exc)}
        try:
            return encode_outbound_frame(
                FrameKind.CONTROL_ACK,
                0,
                fallback,
                meta_out,
                max_frame_bytes=max_frame_bytes,
                trusted=True,
            )
        except (TypeError, ValueError, OverflowError):
            return None


def build_daemon_endpoint_dict(info: RpcEndpointInfo) -> JsonObject:
    """入端點->轉端點字典->回字典"""
    if not isinstance(info, RpcEndpointInfo):
        raise ValueError(f"Expected RpcEndpointInfo, got {info!r}")
    return {
        "pid": info.pid,
        "host": info.host,
        "port": info.port,
        "boot_id": info.boot_id,
        "auth_token": info.auth_token,
        "workspace_root": str(info.workspace_root),
    }


def read_daemon_endpoint_file(cache_dir: HostPath, workspace_root: HostPath) -> Optional[RpcEndpointInfo]:
    """入路徑->唯讀驗存活->回端點"""
    data = read_json_dict(cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
    if not data:
        return None
    try:
        pid_raw = data["pid"]
        port_raw = data["port"]
        if type(pid_raw) is not int or type(port_raw) is not int or pid_raw <= 0 or not (1 <= port_raw <= 65535):
            return None
        host_raw = data.get("host", "127.0.0.1")
        boot_raw = data["boot_id"]
        tok_raw = data["auth_token"]
        ws_raw = data["workspace_root"]
        for s_val in (host_raw, boot_raw, tok_raw, ws_raw):
            require_pure_str(s_val, "daemon.json field", non_empty=True)
        info = RpcEndpointInfo(
            pid=pid_raw,
            host=str(host_raw),
            port=port_raw,
            boot_id=str(boot_raw),
            auth_token=str(tok_raw),
            workspace_root=HostPath(str(ws_raw)),
        )
    except (KeyError, TypeError, ValueError):
        return None
    if info.workspace_root != workspace_root or not is_daemon_pid_alive(info.pid):
        return None
    return info
