"""職責：匯出RPC門面；零路由。
信任：IPC由channel驗。
並發：純轉發無狀態。
"""

from core.execution.rpc.channel import MultiplexedChannel
from core.execution.rpc.session import (
    PersistentRpcSession,
    RpcServerListener,
    accept_worker_handshake,
    call_ephemeral_daemon_rpc,
    connect_and_handshake,
    probe_daemon_endpoint,
    query_daemon_control,
)
from core.execution.rpc.wire import (
    DAEMON_ENDPOINT_FILENAME,
    DAEMON_SUBDIR,
    MAX_FRAME_BYTES,
    DaemonConnectionConfig,
    FrameKind,
    InboundCallHandler,
    RemoteCallOutcome,
    RpcEndpointInfo,
    RpcFrame,
    bind_loopback_ephemeral,
    build_daemon_endpoint_dict,
    read_daemon_endpoint_file,
)

__all__ = (
    "DAEMON_ENDPOINT_FILENAME",
    "DAEMON_SUBDIR",
    "MAX_FRAME_BYTES",
    "DaemonConnectionConfig",
    "FrameKind",
    "InboundCallHandler",
    "MultiplexedChannel",
    "PersistentRpcSession",
    "RemoteCallOutcome",
    "RpcEndpointInfo",
    "RpcFrame",
    "RpcServerListener",
    "accept_worker_handshake",
    "bind_loopback_ephemeral",
    "build_daemon_endpoint_dict",
    "call_ephemeral_daemon_rpc",
    "connect_and_handshake",
    "probe_daemon_endpoint",
    "query_daemon_control",
    "read_daemon_endpoint_file",
)
