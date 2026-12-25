"""職責：定義Master、Tier1與Daemon凍結信封。
信任：後置驗純型別深度與剖析樹。
並發：frozen slots不可變。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping, Optional, Sequence

from core.execution.event import CausalLineage, RawEventRecord
from core.execution.runtime.contracts import (
    CORE_MODULE_ID,
    validate_host_task_pairs,
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    ExecutionPriority,
    ModuleDescriptor,
)
from core.foundation.errors import ErrorDetail, safe_exception_summary
from core.foundation.primitives import (
    MAX_USER_JSON_DEPTH,
    EventId,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    TaskId,
    require_pure_bool,
    require_typed_tuple,
    validate_wire_json_object,
)
from core.foundation.profiler import ProfilerNodeSnapshot, decode_profiler_snapshot


def _snapshot_to_wire_dict(snap: ProfilerNodeSnapshot) -> MutableJsonObject:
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
    # Why: 跨IPC剖析樹先清洗防污染宿主。
    decoded = decode_profiler_snapshot(raw)
    return _snapshot_to_wire_dict(decoded) if decoded is not None else None


class WorkerCommandKind(Enum):
    """Master派Tier1命令列舉，不可變"""
    WARMUP = "warmup"
    UNLOAD_MODULES = "unload_modules"
    MAP_BATCH = "map_batch"
    RUN_STEP = "run_step"


class WorkerCallbackKind(Enum):
    """Tier1反向回呼列舉，不可變"""
    EMIT_IMM = "emit_imm"
    INVOKE_TASK = "invoke_task"


class WorkerControlAction(Enum):
    """初始化與抬升控制列舉，不可變"""
    MODULE_INITIALIZED = "module_initialized"
    ELEVATE_STEP = "elevate_step"


@dataclass(frozen=True, slots=True)
class WorkerModInitControl:
    """凍結模組初始化完成控制負載"""
    action: WorkerControlAction
    module_id: ModuleId


@dataclass(frozen=True, slots=True)
class WorkerElevateControl:
    """凍結單步前景抬升控制負載"""
    action: WorkerControlAction
    step_run_id: str


@dataclass(frozen=True, slots=True)
class WorkerStopControl:
    """凍結子進程停機寬限負載"""
    grace_ms: int = 1000


@dataclass(frozen=True, slots=True)
class WorkerStopAck:
    """凍結子進程停機與診斷回應"""
    ok: bool = True
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleSdkCatalogEntry:
    """凍結單一模組公開SDK目錄座標與直接依賴項目"""

    module_id: ModuleId
    module_dir: HostPath
    direct_dependencies: tuple[ModuleId, ...] = ()

    def __post_init__(self) -> None:
        """入欄位->驗型別並去重直接依賴->過或拋錯"""
        if not isinstance(self.module_id, ModuleId) or not isinstance(self.module_dir, HostPath):
            raise ValueError("ModuleSdkCatalogEntry requires ModuleId and HostPath.")
        if isinstance(self.direct_dependencies, (str, bytes)) or not isinstance(self.direct_dependencies, Sequence):
            raise ValueError("ModuleSdkCatalogEntry.direct_dependencies must be a Sequence of ModuleId.")
        dd_list: list[ModuleId] = []
        seen_deps: set[ModuleId] = set()
        for dep in self.direct_dependencies:
            if not isinstance(dep, ModuleId):
                raise ValueError("ModuleSdkCatalogEntry.direct_dependencies elements must be ModuleId.")
            if dep == CORE_MODULE_ID or dep == self.module_id or dep in seen_deps:
                continue
            seen_deps.add(dep)
            dd_list.append(dep)
        object.__setattr__(self, "direct_dependencies", tuple(dd_list))


@dataclass(frozen=True, slots=True)
class WorkerBootstrapConfig:
    """凍結Tier1啟動座標與模組組態"""

    host: str
    port: int
    boot_id: str
    workspace_root: HostPath
    modules: tuple[ModuleDescriptor, ...]
    is_hot_container: bool = True
    host_dir: Optional[HostPath] = None
    daemon_boot_id: str = ""
    flight_log_config: Optional[JsonObject] = None
    cache_dir: Optional[HostPath] = None
    sdk_catalog: tuple[ModuleSdkCatalogEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkerCallbackContext:
    """凍結反向回呼傳播與路由上下文"""

    propagation: CallPropagationContext
    caller_cwd: HostPath
    caller_env: Mapping[str, str]
    parent_routing_policy: ClientRoutingPolicy = ClientRoutingPolicy.AUTO_SPAWN
    step_run_id: str = ""


@dataclass(frozen=True, slots=True)
class WorkerCommandEnvelope:
    """凍結Master派Tier1命令信封"""

    action: WorkerCommandKind
    modules: tuple[ModuleId, ...] = ()
    step_run_id: str = ""
    task_id: Optional[TaskId] = None
    event_id: Optional[EventId] = None
    raw_input: JsonObject = field(default_factory=dict)
    event_payloads: tuple[JsonObject, ...] = ()
    caller_cwd: Optional[HostPath] = None
    caller_env: Mapping[str, str] = field(default_factory=dict)
    lineage: CausalLineage = field(default_factory=CausalLineage)
    priority: ExecutionPriority = ExecutionPriority.FOREGROUND
    interactive_tty: bool = False
    callback_context: Optional[WorkerCallbackContext] = None
    profile_mem: bool = False
    trace_id: str = ""
    exec_mode: str = "worker"
    include_presentation: bool = False
    skip_module_init: bool = False
    is_background_turn: bool = False


@dataclass(frozen=True, slots=True)
class WorkerWarmupReply:
    """凍結Tier1預熱與降級回應"""
    ok: bool
    degraded: Mapping[str, ErrorDetail] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WorkerUnloadReply:
    """凍結Tier1卸載與診斷回應"""
    ok: bool
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkerMapBatchReply:
    """凍結事件映射成敗與輸入回應"""
    ok: bool
    skip: bool = False
    mapped_input: JsonObject = field(default_factory=dict)
    error: Optional[ErrorDetail] = None


@dataclass(frozen=True, slots=True)
class WorkerStepReply:
    """凍結單步產出、事件與剖析樹信封"""

    ok: bool
    raw_output: JsonValue = None
    committed_events: tuple[RawEventRecord, ...] = ()
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()
    preempted: bool = False
    fatal_abort_turn: bool = False
    error: Optional[ErrorDetail] = None
    profiler_tree: Optional[JsonValue] = None
    rendered_text: Optional[str] = None
    exit_code: Optional[int] = None

    def __post_init__(self) -> None:
        """入欄位->驗呈現淨化樹->過或拋"""
        if self.rendered_text is not None and type(self.rendered_text) is not str:
            raise ValueError("WorkerStepReply.rendered_text must be str or None.")
        if self.exit_code is not None and type(self.exit_code) is not int:
            raise ValueError("WorkerStepReply.exit_code must be int or None.")
        if self.profiler_tree is not None:
            object.__setattr__(self, "profiler_tree", _sanitize_profiler_tree_wire(self.profiler_tree))


@dataclass(frozen=True, slots=True)
class WorkerCallbackEnvelope:
    """凍結Tier1反向呼叫與事件信封"""

    callback: WorkerCallbackKind
    context_meta: WorkerCallbackContext
    event_id: Optional[EventId] = None
    raw_payload: JsonObject = field(default_factory=dict)
    strict: bool = False
    task_id: Optional[TaskId] = None
    raw_input: JsonObject = field(default_factory=dict)
    target_workspace: Optional[HostPath] = None
    routing_policy: Optional[ClientRoutingPolicy] = None
    lineage: CausalLineage = field(default_factory=CausalLineage)


@dataclass(frozen=True, slots=True)
class WorkerCallbackReply:
    """凍結反向回呼結果與中止回應"""
    ok: bool
    raw_value: JsonValue = None
    error: Optional[ErrorDetail] = None
    event_diagnostics: tuple[ErrorDetail, ...] = ()
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()
    executed_hot: bool = False
    fatal_abort_turn: bool = False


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
