"""職責邊界：定義跨行程 Daemon RPC 呼叫與回應凍結信封、呼叫樹傳播上下文與剖析樹線路清洗。
信任等級：所有欄位均經純型別、巢狀深度與剖析樹結構清洗；不引入 VFS/Space 或重型 TaskContext。
並發與 I/O：全數 DTO 皆為 frozen slots 不可變資料，零 I/O。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Iterator, Mapping, Optional, TypeVar, cast

from core.execution.event import CausalLineage
from core.execution.runtime.cli_contracts import (
    CallerSurface,
    ClientRoutingPolicy,
    ExecutionPriority,
    _is_valid_env_str,
    validate_host_task_pairs,
    validate_profiler_contract,
)
from core.foundation.errors import ErrorDetail, safe_exception_summary
from core.foundation.json_strict import (
    MAX_PARSE_JSON_DEPTH,
    MAX_USER_JSON_DEPTH,
    JsonObject,
    JsonValue,
    MutableJsonObject,
    validate_wire_json_object,
)
from core.foundation.primitives import (
    HostPath,
    TaskId,
    require_pure_bool,
    require_pure_str,
    require_typed_frozenset,
    require_typed_tuple,
)
import core.foundation as _fnd

_TVal = TypeVar("_TVal")


@dataclass(frozen=True, slots=True)
class _FrozenMappingBase(Mapping[str, _TVal]):
    """提供唯讀MappingProxyType轉發方法之凍結槽基底類別。"""

    _data: Mapping[str, _TVal]

    def __getitem__(self, key: str) -> _TVal:
        """入字串鍵 -> 查詢底層唯讀映射（無I/O） -> 回對應值或拋KeyError。"""
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        """入self -> 建立底層唯讀映射鍵迭代器（無I/O） -> 回Iterator[str]。"""
        return iter(self._data)

    def __len__(self) -> int:
        """入self -> 計算底層唯讀映射鍵數（無I/O） -> 回非負int。"""
        return len(self._data)

    def __repr__(self) -> str:
        """入self -> 轉為標準dict字串表示（無I/O） -> 回str。"""
        return repr(dict(self._data))


@dataclass(frozen=True, slots=True)
class _FrozenJsonMapping(_FrozenMappingBase[JsonValue]):
    """包裝MappingProxyType唯讀JSON映射"""


@dataclass(frozen=True, slots=True)
class _FrozenEnvMapping(_FrozenMappingBase[str]):
    """包裝已驗UTF-8唯讀環境映射"""


def _freeze_raw_input_value(val: object, depth: int = 0) -> object:
    """入val與depth->限深凍結->回值或拋錯"""
    if depth > MAX_PARSE_JSON_DEPTH:
        raise ValueError("InvokeRequest.raw_input exceeded maximum nesting depth.")
    if isinstance(val, _FrozenJsonMapping):
        return val
    if isinstance(val, Mapping):
        frozen_map: dict[str, JsonValue] = {}
        for k, v in val.items():
            key_str = require_pure_str(k, "InvokeRequest.raw_input dict key")
            frozen_map[key_str] = cast(JsonValue, _freeze_raw_input_value(v, depth + 1))
        return _FrozenJsonMapping(MappingProxyType(frozen_map))
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_raw_input_value(item, depth + 1) for item in val)
    if isinstance(val, (set, frozenset)):
        return frozenset(_freeze_raw_input_value(item, depth + 1) for item in val)
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val)
    if not isinstance(val, (type(None), bool, int, float, str, Enum)):
        raise ValueError(f"InvokeRequest.raw_input contains unsupported value type {type(val).__name__}.")
    return val


def _validate_caller_env_map(raw: object) -> Mapping[str, str]:
    """入raw->驗UTF-8無等號->回Env映射"""
    if isinstance(raw, _FrozenEnvMapping):
        return raw
    if not isinstance(raw, Mapping):
        raise ValueError("InvokeRequest.caller_env must be a Mapping[str, str].")
    frozen_env: dict[str, str] = {}
    for k, v in raw.items():
        require_pure_str(k, "InvokeRequest.caller_env key", non_empty=True)
        require_pure_str(v, "InvokeRequest.caller_env value")
        if not _is_valid_env_str(k, forbid_eq=True) or not _is_valid_env_str(v):
            raise ValueError("InvokeRequest.caller_env keys forbid '=' and keys/values forbid NUL and lone surrogates.")
        frozen_env[k] = v
    return _FrozenEnvMapping(MappingProxyType(frozen_env))


def _snapshot_to_wire_dict(snap: _fnd.ProfilerNodeSnapshot) -> MutableJsonObject:
    """入快照->遞迴轉字典->回字典"""
    return {
        "name": snap.name,
        "self_ms": snap.self_ms,
        "total_ms": snap.total_ms,
        "calls": snap.calls,
        "alloc_kb": snap.alloc_kb,
        "callers": list(snap.callers),
        "children": [_snapshot_to_wire_dict(ch) for ch in snap.children],
    }


def _sanitize_profiler_tree_wire(raw: Optional[JsonValue]) -> Optional[JsonValue]:
    """入原樹->解碼重轉->回樹或None"""
    if raw is None:
        return None
    if isinstance(raw, _fnd.ProfilerNodeSnapshot):
        return _snapshot_to_wire_dict(raw)
    # Why: 跨IPC剖析樹先清洗防污染宿主。
    decoded = _fnd.decode_profiler_snapshot(raw)
    return _snapshot_to_wire_dict(decoded) if decoded is not None else None


@dataclass(frozen=True, slots=True)
class CallPropagationContext:
    """跨步傳呼叫樹血緣工作區frozen上下文"""

    turn_id: Optional[str] = None
    call_tree_id: Optional[str] = None
    call_stack: tuple[tuple[HostPath, TaskId], ...] = ()
    lineage: CausalLineage = field(default_factory=CausalLineage)
    is_internal_trigger: bool = False
    is_nested_call: bool = False
    in_event_chain: bool = False
    from_hot_container: bool = False
    hot_workspaces: frozenset[HostPath] = frozenset()
    cold_shared_workspaces: frozenset[HostPath] = frozenset()
    profile_mem: bool = False

    def __post_init__(self) -> None:
        """入欄位->驗血緣凍結棧集->過或拋錯"""
        for opt_txt, label in ((self.turn_id, "turn_id"), (self.call_tree_id, "call_tree_id")):
            if opt_txt is not None:
                require_pure_str(opt_txt, f"CallPropagationContext.{label}")
        if not isinstance(self.lineage, CausalLineage):
            raise ValueError("CallPropagationContext.lineage must be CausalLineage.")
        for flag, label in (
            (self.is_internal_trigger, "is_internal_trigger"),
            (self.is_nested_call, "is_nested_call"),
            (self.in_event_chain, "in_event_chain"),
            (self.from_hot_container, "from_hot_container"),
            (self.profile_mem, "profile_mem"),
        ):
            require_pure_bool(flag, f"CallPropagationContext.{label}")
        object.__setattr__(self, "call_stack", validate_host_task_pairs(self.call_stack, "call_stack"))
        object.__setattr__(self, "hot_workspaces", require_typed_frozenset(self.hot_workspaces, HostPath, "hot_workspaces"))
        object.__setattr__(
            self,
            "cold_shared_workspaces",
            require_typed_frozenset(self.cold_shared_workspaces, HostPath, "cold_shared_workspaces"),
        )


@dataclass(frozen=True, slots=True)
class InvokeRequest:
    """封裝目標凍結輸入環境授權frozen信封"""

    task_id: TaskId
    raw_input: JsonObject
    workspace_root: HostPath
    caller_cwd: HostPath
    caller_env: Mapping[str, str] = field(default_factory=dict)
    caller_surface: CallerSurface = CallerSurface.SDK
    routing_policy: ClientRoutingPolicy = ClientRoutingPolicy.AUTO_SPAWN
    priority: ExecutionPriority = ExecutionPriority.FOREGROUND
    approval_scope: frozenset[TaskId] = frozenset()
    allow_conditional: bool = True
    propagation: CallPropagationContext = field(default_factory=CallPropagationContext)
    profile_mem: bool = False
    external_flight_owner: bool = False
    active_profiler: Optional[_fnd.Profiler] = None
    include_presentation: bool = False
    skip_module_init: bool = False

    def __post_init__(self) -> None:
        """入欄位->凍結輸入環境驗列舉->過或拋錯"""
        if not isinstance(self.task_id, TaskId):
            raise ValueError(f"InvokeRequest.task_id must be TaskId, got {self.task_id!r}")
        if not isinstance(self.raw_input, Mapping):
            raise ValueError(f"InvokeRequest.raw_input must be a Mapping, got {self.raw_input!r}")
        if not isinstance(self.workspace_root, HostPath) or not isinstance(self.caller_cwd, HostPath):
            raise ValueError("InvokeRequest workspace_root and caller_cwd must be HostPath.")
        object.__setattr__(self, "raw_input", _freeze_raw_input_value(self.raw_input))
        object.__setattr__(self, "caller_env", _validate_caller_env_map(self.caller_env))
        if not isinstance(self.caller_surface, CallerSurface):
            raise ValueError(f"InvokeRequest.caller_surface must be CallerSurface, got {self.caller_surface!r}")
        if not isinstance(self.routing_policy, ClientRoutingPolicy):
            raise ValueError(f"InvokeRequest.routing_policy must be ClientRoutingPolicy, got {self.routing_policy!r}")
        if not isinstance(self.priority, ExecutionPriority):
            raise ValueError(f"InvokeRequest.priority must be ExecutionPriority, got {self.priority!r}")
        require_pure_bool(self.allow_conditional, "InvokeRequest.allow_conditional")
        require_pure_bool(self.profile_mem, "InvokeRequest.profile_mem")
        require_pure_bool(self.external_flight_owner, "InvokeRequest.external_flight_owner")
        require_pure_bool(self.include_presentation, "InvokeRequest.include_presentation")
        require_pure_bool(self.skip_module_init, "InvokeRequest.skip_module_init")
        if not isinstance(self.propagation, CallPropagationContext):
            raise ValueError("InvokeRequest.propagation must be CallPropagationContext.")
        if self.active_profiler is not None:
            validate_profiler_contract(self.active_profiler, "InvokeRequest.active_profiler")
        object.__setattr__(self, "approval_scope", require_typed_frozenset(self.approval_scope, TaskId, "InvokeRequest.approval_scope"))


@dataclass(frozen=True, slots=True)
class DaemonRpcInvokeEnvelope:
    """凍結Client發Daemon請求信封"""

    task_id: TaskId
    raw_input: JsonObject
    workspace_root: HostPath
    caller_cwd: HostPath
    caller_env: Mapping[str, str] = field(default_factory=dict)
    caller_surface: CallerSurface = CallerSurface.SDK
    priority: ExecutionPriority = ExecutionPriority.FOREGROUND
    approval_scope: frozenset[TaskId] = frozenset()
    allow_conditional: bool = True
    timeout_ms: Optional[int] = None
    propagation: CallPropagationContext = field(default_factory=CallPropagationContext)
    client_owns_flight_logs: bool = False
    include_presentation: bool = False


@dataclass(frozen=True, slots=True)
class DaemonRpcInvokeReply:
    """凍結Daemon結果、軌跡與診斷信封"""

    ok: bool
    raw_value: JsonValue = None
    error: Optional[ErrorDetail] = None
    event_diagnostics: tuple[ErrorDetail, ...] = ()
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()
    invoked_tasks: tuple[tuple[HostPath, TaskId], ...] = ()
    profiler_tree: Optional[JsonValue] = None
    rendered_text: Optional[str] = None
    exit_code: Optional[int] = None

    def __post_init__(self) -> None:
        """入欄位->強驗型別深度淨樹->過或拋"""
        require_pure_bool(self.ok, "DaemonRpcInvokeReply.ok")
        if self.error is not None and not isinstance(self.error, ErrorDetail):
            raise ValueError("DaemonRpcInvokeReply.error must be ErrorDetail or None.")
        if self.rendered_text is not None and type(self.rendered_text) is not str:
            raise ValueError("DaemonRpcInvokeReply.rendered_text must be str or None.")
        if self.exit_code is not None and type(self.exit_code) is not int:
            raise ValueError("DaemonRpcInvokeReply.exit_code must be int or None.")
        rv = self.raw_value
        if rv is not None:
            rv_t = type(rv)
            if rv_t is bool:
                pass
            elif rv_t is str:
                if not rv.isascii():
                    try:
                        rv.encode("utf-8")
                    except UnicodeEncodeError as exc:
                        raise ValueError(safe_exception_summary(exc)) from exc
            elif rv_t is int or rv_t is float:
                try:
                    validate_wire_json_object(
                        {"v": rv},
                        max_depth=2,
                        label="DaemonRpcInvokeReply.raw_value",
                    )
                except (TypeError, ValueError) as exc:
                    raise ValueError(safe_exception_summary(exc)) from exc
            else:
                try:
                    # Why: 攔截超深非法JSON護IPC邊界。
                    validate_wire_json_object(
                        {"v": rv},
                        max_depth=MAX_USER_JSON_DEPTH + 1,
                        label="DaemonRpcInvokeReply.raw_value",
                    )
                except (TypeError, ValueError) as exc:
                    raise ValueError(safe_exception_summary(exc)) from exc
        object.__setattr__(self, "event_diagnostics", require_typed_tuple(self.event_diagnostics, ErrorDetail, "event_diagnostics"))
        object.__setattr__(self, "teardown_diagnostics", require_typed_tuple(self.teardown_diagnostics, ErrorDetail, "teardown_diagnostics"))
        object.__setattr__(self, "invoked_tasks", validate_host_task_pairs(self.invoked_tasks, "DaemonRpcInvokeReply.invoked_tasks"))
        if self.profiler_tree is not None:
            object.__setattr__(self, "profiler_tree", _sanitize_profiler_tree_wire(self.profiler_tree))
