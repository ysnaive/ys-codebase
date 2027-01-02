"""定義runtime強型別契約、Task/YscbModule基類、SpaceClient、子行程與Ports。
職責邊界：負責路由不變量驗證、環境白名單淨化與編解碼呈現；不管排程、資源鎖或Daemon通訊。
信任等級：raw_input、caller_env與子行程參數屬外部不可信（強制凍結與憑證遮罩）；HostPath與ScopedVfs屬已驗邊界。
並發與I/O：DTO皆slots凍結；run_process以背景執行緒限量排空雙管並連動取消終止行程樹。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import dataclasses
from dataclasses import dataclass, field
import math
import re
import threading
import time
from typing import (
    BinaryIO,
    Callable,
    ForwardRef,
    Generic,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    TypeVar,
    cast,
    get_args,
    get_origin,
    overload,
)

from core.execution.event import (
    BoundEventSubscription,
    CausalLineage,
    EventMetadata,
    EventOrdering,
)
from core.execution.runtime.cli_contracts import (
    CORE_MODULE_ID,
    CliBindingSpec,
    ClientRoutingPolicy,
    ConcurrencyMode,
    DispatchMode,
    Empty,
    ExecutionPriority,
    ExitCodeProvider,
    HumanRenderable,
    PeriodicScheduleSpec,
    SecurityTier,
    SelfMutationScope,
    SubscriptionRouteSpec,
    TaskExposure,
    TaskOutcome,
    TaskRouteSpec,
    _FORBIDDEN_ENV_UPPER,
    _is_valid_env_str,
    _normalize_resource_key,
    format_output,
    sanitize_caller_env,
    validate_profiler_contract as _validate_profiler_contract,
)
import core.filesystem.space as _space
import core.filesystem.vfs as _vfs
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken, LocaleCatalog, ProgressEvent, StructuredLogger
from core.foundation.proc import HostMemorySnapshot, ManagedProcessTree, build_isolated_python_env
from core.foundation.profiler import NullProfiler, Profiler
from core.foundation.env_policy import PRIVATE_ENV_PREFIX, TOOLCHAIN_ENV_ALLOWLIST
from core.foundation.json_strict import JsonObject, JsonValue, clone_strict_json_object
from core.foundation.primitives import (
    INT64_MAX,
    IS_WINDOWS,
    TYPE_ALIAS_TYPES,
    EventId,
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    SpacePath,
    TaskId,
    is_valid_type_annotation,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)
import core.metadata.contributes as _ctb

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")
TOut_co = TypeVar("TOut_co", covariant=True)
TPayload = TypeVar("TPayload")
TConfig = TypeVar("TConfig")

EnvLeaseAcquireFn = Callable[[HostPath], Optional[Callable[[], None]]]
EnvTouchUsedFn = Callable[[HostPath], None]

INSTALLER_LOCK_FILENAME: str = "installer.lock"
WATCHER_TASK_ID: TaskId = TaskId("core.watcher")
CONFIG_CHANGED_EVENT_ID: EventId = EventId("core.config_changed")
WORKSPACE_RELOADED_EVENT_ID: EventId = EventId("core.workspace_reloaded")
MODULE_INSTALLED_EVENT_ID: EventId = EventId("core.module_installed")
MODULE_REMOVING_EVENT_ID: EventId = EventId("core.module_removing")
SPACE_UPDATED_EVENT_ID: EventId = EventId("core.space_updated")
SPACE_REGISTRY_CHANGED_EVENT_ID: EventId = EventId("core.space_registry_changed")


@dataclass(frozen=True, slots=True)
class ModuleLifecycleEventPayload:
    """模組安裝移除frozen載荷DTO"""

    modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConfigChangedEventPayload:
    """組態變更frozen路徑DTO"""

    changed_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SpaceUpdatedEventPayload:
    """空間異動變更frozen DTO"""

    spaces: tuple[str, ...] = ()


SPACE_UPDATED_EVENT: EventMetadata[SpaceUpdatedEventPayload] = EventMetadata(
    event_id=SPACE_UPDATED_EVENT_ID,
    payload_type=SpaceUpdatedEventPayload,
    ordering=EventOrdering.UNORDERED,
    description="Emitted when one or more logical spaces detect file deltas.",
)
SPACE_REGISTRY_CHANGED_EVENT: EventMetadata[SpaceUpdatedEventPayload] = EventMetadata(
    event_id=SPACE_REGISTRY_CHANGED_EVENT_ID,
    payload_type=SpaceUpdatedEventPayload,
    ordering=EventOrdering.UNORDERED,
    description="Emitted when dynamic logical space registrations change.",
)
CONFIG_CHANGED_EVENT: EventMetadata[ConfigChangedEventPayload] = EventMetadata(
    event_id=CONFIG_CHANGED_EVENT_ID,
    payload_type=ConfigChangedEventPayload,
    ordering=EventOrdering.UNORDERED,
    description="Emitted when workspace configuration files change.",
)
MODULE_INSTALLED_EVENT: EventMetadata[ModuleLifecycleEventPayload] = EventMetadata(
    event_id=MODULE_INSTALLED_EVENT_ID,
    payload_type=ModuleLifecycleEventPayload,
    ordering=EventOrdering.UNORDERED,
    description="Emitted after one or more modules are installed or updated.",
)
MODULE_REMOVING_EVENT: EventMetadata[ModuleLifecycleEventPayload] = EventMetadata(
    event_id=MODULE_REMOVING_EVENT_ID,
    payload_type=ModuleLifecycleEventPayload,
    ordering=EventOrdering.ORDERED,
    description="Ordered pre-removal hook emitted before uninstalling modules.",
)
WORKSPACE_RELOADED_EVENT: EventMetadata[Empty] = EventMetadata(
    event_id=WORKSPACE_RELOADED_EVENT_ID,
    payload_type=Empty,
    ordering=EventOrdering.UNORDERED,
    description="Emitted after workspace metadata and modules reload.",
)


def _contains_any_type_contract(tp: object, _seen: Optional[set[int]] = None) -> bool:
    """入tp->遞迴查含Any（含Callable參數列與PEP 695型別別名）->回bool"""
    if repr(tp) == "typing.Any" or (isinstance(tp, ForwardRef) and tp.__forward_arg__ == "Any"):
        return True
    if isinstance(tp, (list, tuple)):
        return any(_contains_any_type_contract(a, _seen) for a in tp)
    if isinstance(tp, TYPE_ALIAS_TYPES):
        seen = set() if _seen is None else _seen
        tid = id(tp)
        if tid in seen:
            return False
        seen.add(tid)
        return _contains_any_type_contract(tp.__value__, seen)
    origin = get_origin(tp)
    if origin is None:
        return False
    if repr(origin) == "typing.Any":
        return True
    return any(_contains_any_type_contract(a, _seen) for a in get_args(tp))


@dataclass(frozen=True, slots=True, init=False)
class TaskRef(Generic[TIn, TOut]):
    """綁TaskId與非Any型別frozen參照"""

    task_id: TaskId
    input_type: type[TIn]
    output_type: type[TOut]

    def __init__(self, task_id: TaskId | str, input_type: type[TIn], output_type: type[TOut]) -> None:
        """入tid與型別->驗非Any->凍結或拋錯"""
        tid = task_id if isinstance(task_id, TaskId) else TaskId(require_pure_str(task_id, "TaskRef.task_id", non_empty=True))
        for tp_val, label in ((input_type, "input_type"), (output_type, "output_type")):
            if tp_val is type(None) or _contains_any_type_contract(tp_val) or not is_valid_type_annotation(tp_val):
                raise ValueError(f"TaskRef.{label} must be a valid strict non-Any type annotation, got {tp_val!r}")
        object.__setattr__(self, "task_id", tid)
        object.__setattr__(self, "input_type", input_type)
        object.__setattr__(self, "output_type", output_type)


@dataclass(frozen=True, slots=True)
class ProcessResult:
    """封裝子行程返回碼與輸出frozen結果"""

    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool = False
    truncated: bool = False
    stdout_bytes: bytes = b""
    stderr_bytes: bytes = b""

    def __post_init__(self) -> None:
        """入欄位->驗純型別與耗時->過或拋錯"""
        require_pure_int(self.returncode, "ProcessResult.returncode", min_val=None, max_val=None)
        require_pure_str(self.stdout, "ProcessResult.stdout")
        require_pure_str(self.stderr, "ProcessResult.stderr")
        dur_f = safe_real_to_float(self.duration_ms, label="ProcessResult.duration_ms")
        if not math.isfinite(dur_f) or dur_f < 0.0:
            raise ValueError(f"ProcessResult.duration_ms must be finite and >= 0, got {self.duration_ms!r}")
        object.__setattr__(self, "duration_ms", dur_f)
        require_pure_bool(self.timed_out, "ProcessResult.timed_out")
        require_pure_bool(self.truncated, "ProcessResult.truncated")
        if type(self.stdout_bytes) is not bytes:
            raise ValueError(f"ProcessResult.stdout_bytes must be bytes, got {type(self.stdout_bytes).__name__}")
        if type(self.stderr_bytes) is not bytes:
            raise ValueError(f"ProcessResult.stderr_bytes must be bytes, got {type(self.stderr_bytes).__name__}")

    @property
    def ok(self) -> bool:
        """入self->驗未逾時且rc==0->回bool"""
        return (not self.timed_out) and self.returncode == 0


@dataclass(frozen=True, slots=True)
class EncodedStepOutput:
    """單步JSON與CLI呈現frozen物件"""

    raw_output: JsonValue
    rendered_text: Optional[str] = None
    exit_code: Optional[int] = None

    def __post_init__(self) -> None:
        """入欄位->驗str與int碼->過或拋錯"""
        if self.rendered_text is not None and type(self.rendered_text) is not str:
            raise ValueError("EncodedStepOutput.rendered_text must be str or None.")
        if self.exit_code is not None and type(self.exit_code) is not int:
            raise ValueError("EncodedStepOutput.exit_code must be int or None.")


class YscbModuleConvertible(Protocol):
    """宣告模組轉YscbModule之Protocol"""

    def to_yscb_module(self) -> YscbModule:
        """入self->建容器->回YscbModule"""
        ...


@dataclass(frozen=True, slots=True)
class DeferredBackgroundSubscriberBatch:
    """定向移交背景Turn之不可變訂閱批次（含因果鏈與UNORDERED折疊能力）。"""

    target_task_id: TaskId
    event_id: EventId
    ordering: EventOrdering
    payloads: tuple[JsonObject, ...]
    lineage: CausalLineage = field(default_factory=CausalLineage)

    def __post_init__(self) -> None:
        """入欄位->驗型別並深拷貝負載序列->回None/拋錯"""
        if not isinstance(self.target_task_id, TaskId):
            raise ValueError(f"DeferredBackgroundSubscriberBatch.target_task_id must be TaskId, got {self.target_task_id!r}")
        if not isinstance(self.event_id, EventId):
            raise ValueError(f"DeferredBackgroundSubscriberBatch.event_id must be EventId, got {self.event_id!r}")
        if not isinstance(self.ordering, EventOrdering):
            raise ValueError(f"DeferredBackgroundSubscriberBatch.ordering must be EventOrdering, got {self.ordering!r}")
        if not isinstance(self.lineage, CausalLineage):
            raise ValueError(f"DeferredBackgroundSubscriberBatch.lineage must be CausalLineage, got {self.lineage!r}")
        if isinstance(self.payloads, (str, bytes, bytearray)) or not isinstance(self.payloads, Sequence) or not self.payloads:
            raise ValueError("DeferredBackgroundSubscriberBatch.payloads must be a non-empty Sequence of JSON objects.")
        frozen_payloads = tuple(clone_strict_json_object(p) for p in self.payloads)
        object.__setattr__(self, "payloads", frozen_payloads)

    @property
    def is_unordered(self) -> bool:
        """無參->判是否允許同鍵背景折疊->回bool"""
        return self.ordering == EventOrdering.UNORDERED

    def merge_with(self, other: DeferredBackgroundSubscriberBatch) -> DeferredBackgroundSubscriberBatch:
        """入同目標與同事件之UNORDERED批次->合併負載與因果血緣->回新批次/拋錯"""
        if not isinstance(other, DeferredBackgroundSubscriberBatch):
            raise ValueError(f"other must be DeferredBackgroundSubscriberBatch, got {other!r}")
        if not self.is_unordered or not other.is_unordered:
            raise ValueError("Only UNORDERED deferred batches can be merged.")
        if self.target_task_id != other.target_task_id or self.event_id != other.event_id:
            raise ValueError("Cannot merge deferred batches with different target_task_id or event_id.")
        return DeferredBackgroundSubscriberBatch(
            target_task_id=self.target_task_id,
            event_id=self.event_id,
            ordering=EventOrdering.UNORDERED,
            payloads=(*self.payloads, *other.payloads),
            lineage=CausalLineage.merge((self.lineage, other.lineage)),
        )


DeferredBackgroundEventScheduler = Callable[[DeferredBackgroundSubscriberBatch], bool]


def _validate_bound_subscription_item(sub: BoundEventSubscription[object]) -> None:
    """入sub->驗EventId/背景旗標與回呼->過或拋錯"""
    try:
        eid = sub.event_id
        dm = sub.decode_and_map
        bg_only = sub.background_only
    except AttributeError as exc:
        raise ValueError(f"Invalid BoundEventSubscription: {sub!r}") from exc
    if not isinstance(eid, EventId) or not callable(dm):
        raise ValueError(f"Invalid BoundEventSubscription contract on {sub!r}")
    require_pure_bool(bg_only, "BoundEventSubscription.background_only")


@dataclass(frozen=True, slots=True)
class TaskMetadata(Generic[TIn, TOut]):
    """宣告Task型別路由安全觸發frozen元資料"""

    task_id: TaskId
    input_type: type[TIn]
    output_type: type[TOut]
    exposure: TaskExposure = TaskExposure.CLI_AND_SDK
    cli: Optional[CliBindingSpec] = None
    dispatch_mode: DispatchMode = DispatchMode.HYBRID
    mutation_scope: SelfMutationScope = SelfMutationScope.NONE
    interactive_tty: bool = False
    security_tier: SecurityTier = SecurityTier.SAFE
    resource_key: Optional[str] = None
    concurrency_mode: ConcurrencyMode = ConcurrencyMode.PARALLEL
    timeout_ms: Optional[int] = None
    subscriptions: tuple[BoundEventSubscription[TIn], ...] = ()
    periodic: Optional[PeriodicScheduleSpec] = None

    def to_route_spec(self) -> TaskRouteSpec:
        """入self->轉純資料->回TaskRouteSpec"""
        return TaskRouteSpec(
            task_id=self.task_id,
            exposure=self.exposure,
            cli=self.cli,
            dispatch_mode=self.dispatch_mode,
            mutation_scope=self.mutation_scope,
            interactive_tty=self.interactive_tty,
            security_tier=self.security_tier,
            resource_key=self.resource_key,
            concurrency_mode=self.concurrency_mode,
            timeout_ms=self.timeout_ms,
            subscriptions=tuple(
                SubscriptionRouteSpec(
                    event_id=s.event_id,
                    payload_filter=s.payload_filter,
                    background_only=s.background_only,
                )
                for s in self.subscriptions
            ),
            periodic=self.periodic,
        )

    def __post_init__(self) -> None:
        """入欄位->驗型別訂閱RouteSpec->過或拋錯"""
        for tp_val, label in ((self.input_type, "input_type"), (self.output_type, "output_type")):
            if not is_valid_type_annotation(tp_val):
                raise ValueError(f"TaskMetadata.{label} must be a valid type or generic alias, got {tp_val!r}")
        if isinstance(self.subscriptions, (str, bytes)) or not isinstance(self.subscriptions, Sequence):
            raise ValueError("TaskMetadata.subscriptions must be a non-string Sequence.")
        sub_tup = tuple(self.subscriptions)
        for sub in sub_tup:
            _validate_bound_subscription_item(sub)
        object.__setattr__(self, "subscriptions", sub_tup)
        object.__setattr__(self, "resource_key", _normalize_resource_key(self.resource_key))
        _ = self.to_route_spec()


@dataclass(frozen=True, slots=True)
class ModuleRuntimeServices:
    """對稱注入Tier0/1之frozen服務束"""

    module_id: ModuleId
    workspace_root: HostPath
    vfs: _vfs.ScopedVfs
    logger: StructuredLogger
    locale: LocaleCatalog
    config_loader: Callable[[type[object]], object]
    contributes_loader: Callable[[], _ctb.AggregatedContributes]
    profiler: Profiler = field(default_factory=NullProfiler)

    def __post_init__(self) -> None:
        """入欄位->驗VFS日誌loader->過或拋錯"""
        if not isinstance(self.module_id, ModuleId):
            raise ValueError(f"ModuleRuntimeServices.module_id must be ModuleId, got {self.module_id!r}")
        if not isinstance(self.workspace_root, HostPath):
            raise ValueError(f"ModuleRuntimeServices.workspace_root must be HostPath, got {self.workspace_root!r}")
        if not isinstance(self.vfs, _vfs.ScopedVfs):
            raise ValueError(f"ModuleRuntimeServices.vfs must be ScopedVfs, got {self.vfs!r}")
        if not isinstance(self.locale, LocaleCatalog):
            raise ValueError(f"ModuleRuntimeServices.locale must be LocaleCatalog, got {self.locale!r}")
        try:
            log_m = self.logger.log
        except AttributeError as exc:
            raise ValueError(f"Invalid StructuredLogger on ModuleRuntimeServices: {self.logger!r}") from exc
        if not callable(log_m):
            raise ValueError(f"Invalid StructuredLogger.log on ModuleRuntimeServices: {self.logger!r}")
        if not callable(self.config_loader) or not callable(self.contributes_loader):
            raise ValueError("ModuleRuntimeServices config_loader and contributes_loader must be callable.")
        _validate_profiler_contract(self.profiler, "ModuleRuntimeServices")


def _unwrap_space_outcome(outcome: TaskOutcome[TOut]) -> TOut:
    """入結果->取值或拋例外->回TOut或拋錯"""
    if not outcome.ok:
        if outcome.error is not None:
            outcome.error.raise_as_exception()
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Space operation failed without error detail.")
    return cast(TOut, outcome.value)


def _normalize_space_id_str(space_id: SpaceId | str, label: str = "space_id") -> str:
    """入sid->解析驗SpaceId->回str或拋錯"""
    if isinstance(space_id, SpaceId):
        return str(space_id)
    return str(SpaceId.parse(require_pure_str(space_id, label, non_empty=True)))


def _normalize_space_id_sequence(space_ids: Sequence[SpaceId | str], *, method_name: str) -> tuple[str, ...]:
    """入space_ids序列->逐項校驗解析為SpaceId字串元組->回元組或拋錯"""
    if isinstance(space_ids, (str, bytes, bytearray)) or not isinstance(space_ids, Sequence):
        raise ValueError(
            f"SpaceClient.{method_name} space_ids must be a Sequence of SpaceId or str, got {type(space_ids).__name__}"
        )
    return tuple(
        _normalize_space_id_str(item, label=f"space_ids[{idx}]")
        for idx, item in enumerate(space_ids)
    )


class SpaceClient:
    """唯讀綁_ctx委派空間系統任務門面"""

    __slots__ = ("_ctx",)

    def __init__(self, ctx: TaskContext) -> None:
        """入ctx->驗TaskContext綁_ctx->過或拋錯"""
        if not isinstance(ctx, TaskContext):
            raise ValueError(f"SpaceClient requires TaskContext, got {ctx!r}")
        self._ctx = ctx

    def list_spaces(self, *, owner: Optional[str] = None) -> tuple[_space.SpaceSpec, ...]:
        """入owner->查空間清單->回SpaceSpec元組"""
        if owner is not None:
            require_pure_str(owner, "owner", non_empty=True)
        out = self._ctx.call("core.space.list", {"owner": owner}, output_type=tuple[_space.SpaceSpec, ...])
        return _unwrap_space_outcome(out)

    def status(self, space_id: SpaceId | str) -> _space.SpaceStatusSnapshot:
        """入sid->查空間狀態->回SpaceStatusSnapshot"""
        sid = _normalize_space_id_str(space_id)
        out = self._ctx.call("core.space.status", {"space_id": sid}, output_type=_space.SpaceStatusSnapshot)
        return _unwrap_space_outcome(out)

    def status_many(self, space_ids: Sequence[SpaceId | str]) -> tuple[_space.SpaceStatusSnapshot, ...]:
        """入space_ids->批次查空間狀態->回保序SpaceStatusSnapshot元組"""
        sids = _normalize_space_id_sequence(space_ids, method_name="status_many")
        if not sids:
            return ()
        out = self._ctx.call(
            "core.space.status_batch",
            {"space_ids": sids},
            output_type=tuple[_space.SpaceStatusSnapshot, ...],
        )
        return _unwrap_space_outcome(out)

    def list_files(
        self,
        space_id: SpaceId | str,
        *,
        pattern: Optional[str] = None,
        include_hashes: bool = True,
    ) -> tuple[_space.SpaceFileEntry, ...]:
        """入sid、pattern與include_hashes->列空間檔案->回元組"""
        sid = _normalize_space_id_str(space_id)
        if pattern is not None:
            require_pure_str(pattern, "pattern", non_empty=True)
        if type(include_hashes) is not bool:
            raise ValueError(f"SpaceClient.list_files include_hashes must be bool, got {include_hashes!r}")
        out = self._ctx.call(
            "core.space.files",
            {"space_id": sid, "pattern": pattern, "include_hashes": include_hashes},
            output_type=tuple[_space.SpaceFileEntry, ...],
        )
        return _unwrap_space_outcome(out)

    def list_files_many(
        self,
        space_ids: Sequence[SpaceId | str],
        *,
        pattern: Optional[str] = None,
        include_hashes: bool = True,
    ) -> tuple[tuple[_space.SpaceFileEntry, ...], ...]:
        """入space_ids、pattern與include_hashes->批次列多空間檔案->回保序巢狀元組"""
        sids = _normalize_space_id_sequence(space_ids, method_name="list_files_many")
        if pattern is not None:
            require_pure_str(pattern, "pattern", non_empty=True)
        if type(include_hashes) is not bool:
            raise ValueError(f"SpaceClient.list_files_many include_hashes must be bool, got {include_hashes!r}")
        if not sids:
            return ()
        out = self._ctx.call(
            "core.space.files_batch",
            {"space_ids": sids, "pattern": pattern, "include_hashes": include_hashes},
            output_type=tuple[tuple[_space.SpaceFileEntry, ...], ...],
        )
        return _unwrap_space_outcome(out)

    def diff(self, space_id: SpaceId | str, *, consumer: Optional[str] = None) -> _space.SpaceDiffBatch:
        """入sid與consumer->讀增量差異->回批次"""
        sid = _normalize_space_id_str(space_id)
        eff_consumer = self._ctx.module_id.value if consumer is None else require_pure_str(consumer, "consumer", non_empty=True)
        out = self._ctx.call(
            "core.space.diff",
            {"space_id": sid, "consumer": eff_consumer},
            output_type=_space.SpaceDiffBatch,
        )
        return _unwrap_space_outcome(out)

    def diff_many(
        self, space_ids: Sequence[SpaceId | str], *, consumer: Optional[str] = None
    ) -> tuple[_space.SpaceDiffBatch, ...]:
        """入space_ids與consumer->批次讀增量差異->回保序SpaceDiffBatch元組"""
        sids = _normalize_space_id_sequence(space_ids, method_name="diff_many")
        eff_consumer = self._ctx.module_id.value if consumer is None else require_pure_str(consumer, "consumer", non_empty=True)
        if not sids:
            return ()
        out = self._ctx.call(
            "core.space.diff_batch",
            {"space_ids": sids, "consumer": eff_consumer},
            output_type=tuple[_space.SpaceDiffBatch, ...],
        )
        return _unwrap_space_outcome(out)

    def scan(self, space_id: Optional[SpaceId | str] = None, *, force: bool = False) -> tuple[_space.SpaceDiffBatch, ...]:
        """入sid與force->觸發增量掃描->回批次元組"""
        sid = None if space_id is None else _normalize_space_id_str(space_id)
        require_pure_bool(force, "force")
        out = self._ctx.call(
            "core.space.scan",
            {"space_id": sid, "force": force},
            output_type=tuple[_space.SpaceDiffBatch, ...],
        )
        return _unwrap_space_outcome(out)

    def scan_many(
        self, space_ids: Sequence[SpaceId | str], *, force: bool = False
    ) -> tuple[_space.SpaceDiffBatch, ...]:
        """入space_ids與force->單鎖批次觸發增量掃描->回保序批次元組"""
        sids = _normalize_space_id_sequence(space_ids, method_name="scan_many")
        require_pure_bool(force, "force")
        if not sids:
            return ()
        out = self._ctx.call(
            "core.space.scan_batch",
            {"space_ids": sids, "force": force},
            output_type=tuple[_space.SpaceDiffBatch, ...],
        )
        return _unwrap_space_outcome(out)

    def reset_cursor(self, space_id: SpaceId | str, *, consumer: Optional[str] = None) -> int:
        """入sid與consumer->重置游標->回int或拋錯"""
        sid = _normalize_space_id_str(space_id)
        eff_consumer = self._ctx.module_id.value if consumer is None else require_pure_str(consumer, "consumer", non_empty=True)
        out = self._ctx.call(
            "core.space.reset_cursor",
            {"space_id": sid, "consumer": eff_consumer},
            output_type=int,
        )
        return _unwrap_space_outcome(out)

    def ack_cursor(self, batch: _space.SpaceDiffBatch, *, consumer: Optional[str] = None) -> bool:
        """入batch與consumer->CAS確認->回bool或拋錯"""
        if not isinstance(batch, _space.SpaceDiffBatch):
            raise ValueError(f"SpaceClient.ack_cursor requires SpaceDiffBatch, got {batch!r}")
        eff_consumer = self._ctx.module_id.value if consumer is None else require_pure_str(consumer, "consumer", non_empty=True)
        raw_out = self._ctx.call(
            "core.space.ack_cursor",
            {
                "space": str(batch.space_id),
                "consumer": eff_consumer,
                "from_gen": batch.from_gen.value,
                "to_gen": batch.to_gen.value,
                "config_hash": batch.config_hash,
                "merkle_root": batch.merkle_root,
            },
        )
        val = _unwrap_space_outcome(raw_out)
        if type(val) is bool:
            return val
        if isinstance(val, Mapping):
            payload = val.get("data") if "data" in val else val
            if isinstance(payload, Mapping) and type(payload.get("acked")) is bool:
                return cast(bool, payload["acked"])
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unexpected core.space.ack_cursor response: {val!r}")

    def set_dynamic(self, name: str, spec: _space.SpaceSpec) -> bool:
        """入name與spec->設動態空間->回bool或拋錯"""
        require_pure_str(name, "name", non_empty=True)
        if not isinstance(spec, _space.SpaceSpec):
            raise ValueError(f"SpaceClient.set_dynamic requires SpaceSpec, got {spec!r}")
        out = self._ctx.call(
            "core.space.set_dynamic",
            {
                "owner": self._ctx.module_id.value,
                "name": name,
                "spec": DataclassCodec.encode_object(spec),
            },
            output_type=bool,
        )
        return _unwrap_space_outcome(out)

    def clear_dynamic(self, name: Optional[str] = None) -> int:
        """入name->清動態空間->回int或拋錯"""
        if name is not None:
            require_pure_str(name, "name", non_empty=True)
        out = self._ctx.call(
            "core.space.clear_dynamic",
            {"owner": self._ctx.module_id.value, "name": name},
            output_type=int,
        )
        return _unwrap_space_outcome(out)

    def resolve_uri(self, space_id: SpaceId | str, rel_path: SpacePath | str) -> SemanticUri:
        """入sid與rel_path->解析URI->回SemanticUri"""
        sid = _normalize_space_id_str(space_id)
        sp = rel_path if isinstance(rel_path, SpacePath) else SpacePath.parse(require_pure_str(rel_path, "rel_path", non_empty=True))
        out = self._ctx.call(
            "core.space.resolve_uri",
            {"space_id": sid, "rel_path": str(sp)},
            output_type=SemanticUri,
        )
        return _unwrap_space_outcome(out)

    def resolve_uris(self, space_id: SpaceId | str, rel_paths: Sequence[SpacePath | str]) -> tuple[SemanticUri, ...]:
        """入sid與rel_paths->批次保序解析URI->回SemanticUri元組"""
        sid = _normalize_space_id_str(space_id)
        if isinstance(rel_paths, (str, bytes, bytearray)) or not isinstance(rel_paths, Sequence):
            raise ValueError(f"SpaceClient.resolve_uris rel_paths must be a Sequence of SpacePath or str, got {type(rel_paths).__name__}")
        norm_paths: list[str] = []
        for idx, item in enumerate(rel_paths):
            sp = item if isinstance(item, SpacePath) else SpacePath.parse(require_pure_str(item, f"rel_paths[{idx}]", non_empty=True))
            norm_paths.append(str(sp))
        if not norm_paths:
            return ()
        out = self._ctx.call(
            "core.space.resolve_uris",
            {"space_id": sid, "rel_paths": tuple(norm_paths)},
            output_type=tuple[SemanticUri, ...],
        )
        return _unwrap_space_outcome(out)

    def match_spaces(self, target: SemanticUri | HostPath | str) -> tuple[SpaceId, ...]:
        """入target->比對歸屬空間->回SpaceId元組"""
        if isinstance(target, (SemanticUri, HostPath)):
            raw_target = str(target)
        elif type(target) is str:
            raw_target = require_pure_str(target, "target", non_empty=True)
        else:
            raise ValueError(f"SpaceClient.match_spaces requires SemanticUri, HostPath, or str, got {target!r}")
        out = self._ctx.call(
            "core.space.match_spaces",
            {"target": raw_target},
            output_type=tuple[SpaceId, ...],
        )
        return _unwrap_space_outcome(out)


def _resolve_run_process_cwd(ctx: TaskContext, cwd: Optional[SemanticUri | HostPath | str]) -> HostPath:
    """入ctx與cwd->VFS解實體目錄->回HostPath"""
    if cwd is None:
        phys_default: Optional[HostPath] = None
        try:
            cand_uri = ctx.resolve_uri(str(ctx.caller_cwd))
            phys_default = ctx.vfs.try_get_physical_path(cand_uri)
        except YscbError:
            phys_default = None
        if phys_default is None:
            fallback_uri = ctx.resolve_uri("project://")
            phys_default = ctx.vfs.try_get_physical_path(fallback_uri)
            if phys_default is None:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Cannot run subprocess: default 'project://' mount has no physical host directory.",
                )
        cwd_hp = phys_default
    elif isinstance(cwd, (SemanticUri, HostPath)) or type(cwd) is str:
        raw_target = str(cwd) if isinstance(cwd, (SemanticUri, HostPath)) else cwd
        resolved_uri = ctx.resolve_uri(raw_target)
        phys = ctx.vfs.try_get_physical_path(resolved_uri)
        if phys is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cannot run subprocess in virtual URI without physical path: '{cwd}'.",
            )
        cwd_hp = phys
    else:
        raise ValueError(f"run_process cwd must be SemanticUri, HostPath, str, or None, got {cwd!r}")
    if not cwd_hp.path.is_dir():
        raise FileNotFoundError(f"Subprocess working directory does not exist: '{cwd_hp}'")
    return cwd_hp


_PROXY_CASE_PAIR_UPPER: frozenset[str] = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})


def _set_case_normalized_env(env_map: dict[str, str], key: str, value: str) -> None:
    """入env_map與鍵值->消大小寫撞名->就地更新"""
    k_up = key.upper()
    if IS_WINDOWS or k_up in _PROXY_CASE_PAIR_UPPER:
        for existing_k in [ek for ek in env_map if ek != key and ek.upper() == k_up]:
            env_map.pop(existing_k, None)
    env_map[key] = value


def _build_run_process_env(
    ctx: TaskContext,
    env: Optional[Mapping[str, str]],
    *,
    inherit_toolchain_env: bool = True,
) -> dict[str, str]:
    """入ctx與env->建隔離環境擋禁鍵->回dict"""
    merged = build_isolated_python_env(include_toolchain_env=inherit_toolchain_env)
    stripped_tc_upper = (TOOLCHAIN_ENV_ALLOWLIST | frozenset({"ALL_PROXY"})) if not inherit_toolchain_env else frozenset()
    if stripped_tc_upper:
        for existing_k in [ek for ek in merged if ek.upper() in stripped_tc_upper]:
            merged.pop(existing_k, None)
    for ck, cv in sanitize_caller_env(ctx.caller_env).items():
        if stripped_tc_upper and ck.upper() in stripped_tc_upper:
            continue
        _set_case_normalized_env(merged, ck, cv)
    if env is None:
        return merged
    if not isinstance(env, Mapping):
        raise ValueError(f"run_process env must be Mapping[str, str] or None, got {type(env).__name__}")
    for k, v in env.items():
        require_pure_str(k, "run_process env key", non_empty=True)
        require_pure_str(v, "run_process env value")
        if not _is_valid_env_str(k, forbid_eq=True) or not _is_valid_env_str(v):
            raise ValueError("run_process env keys forbid '=' and keys/values forbid NUL and lone surrogates.")
        k_up = k.upper()
        if k_up.startswith(PRIVATE_ENV_PREFIX) or k_up in _FORBIDDEN_ENV_UPPER:
            raise ValueError(f"run_process env key {k!r} is reserved or forbidden.")
        _set_case_normalized_env(merged, k, v)
    return merged


def _write_stdin_bytes(pipe: Optional[BinaryIO], data: bytes, stop_event: threading.Event) -> None:
    """入pipe與data->分塊寫保底關管->無回傳"""
    if pipe is None:
        return
    try:
        view = memoryview(data)
        total = len(view)
        offset = 0
        while offset < total and not stop_event.is_set():
            written = pipe.write(view[offset : offset + 16384])
            if written is None or written <= 0:
                break
            offset += written
    except (BrokenPipeError, OSError, ValueError, RuntimeError):
        pass
    finally:
        try:
            pipe.close()
        except (OSError, RuntimeError):
            pass


def _drain_pipe_bounded(pipe: Optional[BinaryIO], max_bytes: int, sink: list[bytes], trunc_flag: list[bool]) -> None:
    """入pipe與上限->限量收排空防死鎖->無回傳"""
    if pipe is None:
        return
    collected = 0
    while True:
        try:
            chunk = pipe.read(8192)
        except (OSError, ValueError, RuntimeError):
            break
        if not chunk:
            break
        if collected < max_bytes:
            rem = max_bytes - collected
            if len(chunk) <= rem:
                sink.append(chunk)
                collected += len(chunk)
            else:
                sink.append(chunk[:rem])
                collected = max_bytes
                trunc_flag[0] = True
        else:
            trunc_flag[0] = True


class TaskContext(ABC):
    """無全域單例注入Task之執行上下文基類"""

    @property
    @abstractmethod
    def module_id(self) -> ModuleId:
        """入self->取模組ID->回ModuleId"""
        ...

    @property
    @abstractmethod
    def workspace_root(self) -> HostPath:
        """入self->取工作區根路徑->回HostPath"""
        ...

    @property
    @abstractmethod
    def caller_cwd(self) -> HostPath:
        """入self->取呼叫端目錄->回HostPath"""
        ...

    @property
    @abstractmethod
    def caller_env(self) -> Mapping[str, str]:
        """入self->取呼叫端環境->回Mapping[str,str]"""
        ...

    @property
    @abstractmethod
    def cancel_token(self) -> CancellationToken:
        """入self->取取消權杖->回CancellationToken"""
        ...

    @property
    @abstractmethod
    def effective_priority(self) -> ExecutionPriority:
        """入self->取有效優先級->回ExecutionPriority"""
        ...

    @property
    @abstractmethod
    def vfs(self) -> _vfs.ScopedVfs:
        """入self->取受限VFS->回ScopedVfs"""
        ...

    @property
    @abstractmethod
    def logger(self) -> StructuredLogger:
        """入self->取結構化日誌->回StructuredLogger"""
        ...

    @property
    @abstractmethod
    def locale(self) -> LocaleCatalog:
        """入self->取多語系目錄->回LocaleCatalog"""
        ...

    @property
    def profiler(self) -> Profiler:
        """入self->回預設NullProfiler->回Profiler"""
        return NullProfiler()

    @abstractmethod
    def load_config(self, config_cls: type[TConfig]) -> TConfig:
        """入config_cls->載強型別組態->回TConfig"""
        ...

    @abstractmethod
    def load_contributes(self) -> _ctb.AggregatedContributes:
        """入self->載聚合擴充->回AggregatedContributes"""
        ...

    @abstractmethod
    def emit(self, event_meta: EventMetadata[TPayload], payload: TPayload) -> None:
        """入meta與payload->排延遲佇列->無回傳"""
        ...

    @abstractmethod
    def emit_imm(self, event_meta: EventMetadata[TPayload], payload: TPayload, *, strict: bool = False) -> None:
        """入meta與payload->同步立即派發->無回傳"""
        ...

    @property
    def spaces(self) -> SpaceClient:
        """入self->建空間門面->回SpaceClient"""
        return SpaceClient(self)

    def has_foreground_waiters(self) -> bool:
        """入self->探測前景爭用->預設回False"""
        return False

    def resolve_uri(self, raw_path: str) -> SemanticUri:
        """入raw_path->經VFS解析->回SemanticUri"""
        return self.vfs.resolve_caller_uri(raw_path, self.caller_cwd)

    def run_process(
        self,
        argv: Sequence[str],
        *,
        cwd: Optional[SemanticUri | HostPath | str] = None,
        env: Optional[Mapping[str, str]] = None,
        input: Optional[str | bytes] = None,
        inherit_toolchain_env: bool = True,
        timeout_sec: float = 60.0,
        max_output_bytes: int = 1048576,
    ) -> ProcessResult:
        """入argv與逾時->受管行程樹執行->回結果"""
        clean_argv = require_typed_tuple(argv, str, "run_process argv")
        if not clean_argv or any((not seg and idx == 0) or not _is_valid_env_str(seg) for idx, seg in enumerate(clean_argv)):
            raise ValueError("run_process argv must be a non-empty UTF-8 NUL-free Sequence[str] with non-empty program.")
        require_pure_bool(inherit_toolchain_env, "run_process inherit_toolchain_env")
        stdin_bytes: Optional[bytes]
        if input is None:
            stdin_bytes = None
        elif type(input) is bytes:
            stdin_bytes = input
        elif type(input) is str:
            try:
                stdin_bytes = input.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("run_process input str must be valid UTF-8 without lone surrogates.") from exc
        else:
            raise ValueError(f"run_process input must be str, bytes, or None, got {type(input).__name__}")
        timeout_f = safe_real_to_float(timeout_sec, label="run_process timeout_sec")
        if not math.isfinite(timeout_f) or timeout_f <= 0.0:
            raise ValueError(f"run_process timeout_sec must be finite and > 0, got {timeout_sec!r}")
        max_bytes = require_pure_int(max_output_bytes, "run_process max_output_bytes", min_val=0, max_val=INT64_MAX)
        cwd_hp = _resolve_run_process_cwd(self, cwd)
        merged_env = _build_run_process_env(self, env, inherit_toolchain_env=inherit_toolchain_env)
        self.cancel_token.raise_if_cancelled()
        t0 = time.monotonic()
        deadline = t0 + timeout_f
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_trunc: list[bool] = [False]
        err_trunc: list[bool] = [False]
        timed_out = False
        cancelled = False
        rc: Optional[int] = None
        with self.profiler.scope_relative("Proc/Run"):
            with ManagedProcessTree(
                clean_argv,
                cwd=cwd_hp,
                env=merged_env,
                capture_output=True,
                pipe_stdin=(stdin_bytes is not None),
            ) as tree:
                started_threads: list[threading.Thread] = []
                stdin_stop = threading.Event()
                step = 0.002
                try:
                    for pipe_obj, sink_buf, trunc_ref in (
                        (tree.stdout_pipe, out_chunks, out_trunc),
                        (tree.stderr_pipe, err_chunks, err_trunc),
                    ):
                        reader = threading.Thread(
                            target=_drain_pipe_bounded,
                            args=(pipe_obj, max_bytes, sink_buf, trunc_ref),
                            daemon=True,
                        )
                        reader.start()
                        started_threads.append(reader)
                    if stdin_bytes is not None:
                        writer = threading.Thread(
                            target=_write_stdin_bytes,
                            args=(tree.stdin_pipe, stdin_bytes, stdin_stop),
                            daemon=True,
                        )
                        writer.start()
                        started_threads.append(writer)
                    while True:
                        rc = tree.poll()
                        if rc is not None:
                            break
                        if self.cancel_token.is_cancelled:
                            cancelled = True
                            stdin_stop.set()
                            tree.terminate_tree()
                            break
                        now = time.monotonic()
                        if now >= deadline:
                            timed_out = True
                            stdin_stop.set()
                            tree.terminate_tree()
                            break
                        time.sleep(min(step, max(0.001, deadline - now)))
                        step = min(0.015, step * 1.5)
                finally:
                    stdin_stop.set()
                    # Why: 正常退出時會合排空執行緒至完整時限防截斷與BufferedReader重入；逾時或取消先終止行程樹。
                    if rc is None:
                        tree.terminate_tree()
                    if not timed_out and not cancelled and rc is not None:
                        join_deadline = max(deadline, time.monotonic() + 0.25)
                        for io_thread in started_threads:
                            while io_thread.is_alive():
                                if self.cancel_token.is_cancelled:
                                    cancelled = True
                                    break
                                rem = join_deadline - time.monotonic()
                                if rem <= 0.0:
                                    break
                                io_thread.join(timeout=min(0.05, rem))
                            if cancelled:
                                break
                        if any(t.is_alive() for t in started_threads):
                            tree.terminate_tree()
                            for io_thread in started_threads:
                                if io_thread.is_alive():
                                    io_thread.join(timeout=0.2)
                    else:
                        for io_thread in started_threads:
                            io_thread.join(timeout=0.2)
                    tree.close_pipes()
        if cancelled:
            self.cancel_token.raise_if_cancelled()
            raise TaskCancelledException(f"Subprocess '{clean_argv[0]}' cancelled.")
        duration_ms = max(0.0, round((time.monotonic() - t0) * 1000.0, 3))
        raw_out_bytes = b"".join(out_chunks)
        raw_err_bytes = b"".join(err_chunks)
        return ProcessResult(
            returncode=-1 if timed_out else (rc if rc is not None else -1),
            stdout=raw_out_bytes.decode("utf-8", errors="replace"),
            stderr=raw_err_bytes.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=timed_out,
            truncated=out_trunc[0] or err_trunc[0],
            stdout_bytes=raw_out_bytes,
            stderr_bytes=raw_err_bytes,
        )

    @overload
    def call(
        self,
        target: TaskRef[Empty, TOut],
        input_obj: Optional[Empty] = None,
        *,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskRef[TIn, TOut],
        input_obj: TIn,
        *,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskId | str,
        input_obj: object = None,
        *,
        output_type: type[TOut],
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskId | str,
        input_obj: object = None,
        *,
        output_type: None = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[JsonValue]: ...

    @abstractmethod
    def call(
        self,
        target: TaskRef[TIn, TOut] | TaskId | str,
        input_obj: object = None,
        *,
        output_type: Optional[type[TOut]] = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入target與input->主控呼叫->回TaskOutcome"""
        ...

    @abstractmethod
    def report_progress(self, progress: ProgressEvent) -> None:
        """入progress->推播進度事件->無回傳"""
        ...

    def tty_write(self, text: str) -> None:
        """向受控互動終端輸出提示字串並立即 flush；非 interactive_tty 任務呼叫必拋 ErrorCode.TTY_REQUIRED。"""
        _ = require_pure_str(text, "text")
        raise YscbError(
            ErrorCode.TTY_REQUIRED,
            "Interactive TTY I/O is only available for tasks declared with interactive_tty=True.",
        )

    def tty_read_line(self, prompt: str = "") -> str:
        """於受控互動終端印出可選 prompt 並讀取單行字串（去除尾端換行，EOF 回空字串）；非 interactive_tty 任務必拋 ErrorCode.TTY_REQUIRED。"""
        _ = require_pure_str(prompt, "prompt")
        raise YscbError(
            ErrorCode.TTY_REQUIRED,
            "Interactive TTY I/O is only available for tasks declared with interactive_tty=True.",
        )

    def tty_read_secret(self, prompt: str = "") -> str:
        """於受控互動終端不回顯讀取單行機密字串；非 interactive_tty 任務必拋 ErrorCode.TTY_REQUIRED。"""
        _ = require_pure_str(prompt, "prompt")
        raise YscbError(
            ErrorCode.TTY_REQUIRED,
            "Interactive TTY I/O is only available for tasks declared with interactive_tty=True.",
        )


class BoundTask(ABC):
    """消泛型變異供容器調度之抽象基類"""

    @property
    @abstractmethod
    def task_id(self) -> TaskId:
        """入self->取任務ID->回TaskId"""
        ...

    @property
    @abstractmethod
    def route_spec(self) -> TaskRouteSpec:
        """入self->匯出路由規格->回TaskRouteSpec"""
        ...

    @property
    @abstractmethod
    def interactive_tty(self) -> bool:
        """入self->查需否互動TTY->回bool"""
        ...

    @abstractmethod
    def map_subscription_batch(
        self,
        event_id: EventId,
        raw_payloads: Sequence[JsonObject],
    ) -> tuple[bool, JsonObject]:
        """入eid與載荷->批次映射->回(skip,JsonObject)"""
        ...

    @abstractmethod
    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入raw_input與ctx->解碼跑編碼->回JsonValue"""
        ...

    def execute_encoded_with_presentation(
        self,
        raw_input: JsonObject,
        ctx: TaskContext,
        *,
        include_presentation: bool = False,
        expected_typed_output: Optional[type[object]] = None,
        typed_output_sink: Optional[list[object]] = None,
    ) -> EncodedStepOutput:
        """入輸入與ctx->執行取呈現->回EncodedStepOutput"""
        _ = (expected_typed_output, typed_output_sink)
        raw_out = self.execute_encoded(raw_input, ctx)
        if not include_presentation:
            return EncodedStepOutput(raw_output=raw_out)
        rendered, code = format_output(raw_out)
        return EncodedStepOutput(raw_output=raw_out, rendered_text=rendered, exit_code=code)


class Task(BoundTask, Generic[TIn, TOut]):
    """全系統能力泛型基類，實作BoundTask"""

    @property
    @abstractmethod
    def metadata(self) -> TaskMetadata[TIn, TOut]:
        """入self->取靜態元資料->回TaskMetadata"""
        ...

    @abstractmethod
    def run(self, req: TIn, ctx: TaskContext) -> TOut:
        """入req與ctx->執行業務邏輯->回TOut或拋錯"""
        ...

    @property
    def task_id(self) -> TaskId:
        """入self->自metadata取ID->回TaskId"""
        return self.metadata.task_id

    @property
    def route_spec(self) -> TaskRouteSpec:
        """入self->轉路由規格->回TaskRouteSpec"""
        return self.metadata.to_route_spec()

    @property
    def interactive_tty(self) -> bool:
        """入self->讀互動TTY旗標->回bool"""
        return self.metadata.interactive_tty

    def map_subscription_batch(
        self,
        event_id: EventId,
        raw_payloads: Sequence[JsonObject],
    ) -> tuple[bool, JsonObject]:
        """入eid與載荷->映射校驗->回(skip,JsonObject)"""
        sub = next((s for s in self.metadata.subscriptions if s.event_id == event_id), None)
        if sub is None:
            return (True, {})
        mapped = sub.decode_and_map(raw_payloads)
        if mapped is None:
            return (True, {})
        in_tp = self.metadata.input_type
        in_orig = get_origin(in_tp)
        is_dc_in = (
            (isinstance(in_tp, type) and in_tp not in (ModuleId, TaskId, EventId, HostPath) and dataclasses.is_dataclass(in_tp))
            or (isinstance(in_orig, type) and dataclasses.is_dataclass(in_orig))
        )
        if isinstance(mapped, Mapping) and is_dc_in:
            try:
                raw_obj = clone_strict_json_object(mapped, label="batch_mapper output")
            except (TypeError, ValueError) as exc:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, safe_exception_summary(exc), source_task=str(self.task_id)) from exc
            _ = DataclassCodec.decode(in_tp, raw_obj)
            return (False, raw_obj)
        return (False, DataclassCodec.encode_object(mapped, expected_type=in_tp))

    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入raw_input與ctx->解碼跑run->回JsonValue"""
        typed_in = DataclassCodec.decode(self.metadata.input_type, raw_input)
        typed_out = self.run(typed_in, ctx)
        return DataclassCodec.encode_typed(self.metadata.output_type, typed_out)

    def execute_encoded_with_presentation(
        self,
        raw_input: JsonObject,
        ctx: TaskContext,
        *,
        include_presentation: bool = False,
        expected_typed_output: Optional[type[object]] = None,
        typed_output_sink: Optional[list[object]] = None,
    ) -> EncodedStepOutput:
        """入輸入與ctx->跑run取呈現->回EncodedStepOutput"""
        typed_in = DataclassCodec.decode(self.metadata.input_type, raw_input)
        typed_out = self.run(typed_in, ctx)
        if (
            not include_presentation
            and typed_output_sink is not None
            and expected_typed_output is not None
            and expected_typed_output == self.metadata.output_type
            and isinstance(typed_out, tuple)
            and (
                (
                    expected_typed_output == tuple[_space.SpaceFileEntry, ...]
                    and all(type(item) is _space.SpaceFileEntry for item in typed_out)
                )
                or (
                    expected_typed_output == tuple[tuple[_space.SpaceFileEntry, ...], ...]
                    and all(
                        isinstance(grp, tuple)
                        and all(type(item) is _space.SpaceFileEntry for item in grp)
                        for grp in typed_out
                    )
                )
            )
        ):
            typed_output_sink.clear()
            typed_output_sink.append(typed_out)
            return EncodedStepOutput(raw_output=None)
        raw_out = DataclassCodec.encode_typed(self.metadata.output_type, typed_out)
        if not include_presentation:
            return EncodedStepOutput(raw_output=raw_out)
        is_human = isinstance(typed_out, HumanRenderable)
        is_exit = isinstance(typed_out, ExitCodeProvider)
        if not is_human and not is_exit:
            return EncodedStepOutput(
                raw_output=raw_out,
                rendered_text="" if isinstance(typed_out, Empty) else None,
                exit_code=0,
            )
        rendered: Optional[str] = None
        code: Optional[int] = None
        if is_human:
            rendered, code = format_output(typed_out)
        elif is_exit:
            code = require_pure_int(typed_out.exit_code(), "ExitCodeProvider.exit_code()", min_val=None, max_val=None)
        return EncodedStepOutput(raw_output=raw_out, rendered_text=rendered, exit_code=code)


class YscbModule(ABC):
    """顯式DI零單例之受管模組抽象基類"""

    @property
    @abstractmethod
    def module_id(self) -> ModuleId:
        """入self->取模組ID->回ModuleId"""
        ...

    @abstractmethod
    def tasks(self) -> Sequence[BoundTask]:
        """入self->列綁定任務->回Sequence[BoundTask]"""
        ...

    def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入workspace_root->載入鉤子->預設回None"""
        _ = workspace_root
        return None

    def on_start(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入workspace_root->預熱鉤子->預設回None"""
        _ = workspace_root
        return None


@dataclass(frozen=True, slots=True)
class ModuleDescriptor:
    """描述模組目錄venv群組與路由frozen物件"""

    module_id: ModuleId
    module_dir: HostPath
    entry_file: str = "module_entry.py"
    venv_group: Optional[str] = None
    venv_python: Optional[HostPath] = None
    eager_warmup: bool = False
    declared_tasks: tuple[TaskRouteSpec, ...] = ()
    direct_dependencies: tuple[ModuleId, ...] = ()

    def __post_init__(self) -> None:
        """入欄位->驗路徑群組路由與直接依賴->過或拋錯"""
        if not isinstance(self.module_id, ModuleId) or not isinstance(self.module_dir, HostPath):
            raise ValueError("ModuleDescriptor requires ModuleId and HostPath.")
        require_pure_str(self.entry_file, "ModuleDescriptor.entry_file", non_empty=True)
        if not _is_valid_env_str(self.entry_file):
            raise ValueError("ModuleDescriptor.entry_file contains NUL or lone surrogates.")
        if self.venv_group is not None:
            require_pure_str(self.venv_group, "ModuleDescriptor.venv_group", non_empty=True)
            if not re.fullmatch(r"[A-Za-z0-9_-]+", self.venv_group) or self.venv_group.lower().startswith("mod_"):
                raise ValueError(
                    f"ModuleDescriptor.venv_group must match [A-Za-z0-9_-]+ and not start with 'mod_', got {self.venv_group!r}"
                )
        if self.venv_python is not None and not isinstance(self.venv_python, HostPath):
            raise ValueError("ModuleDescriptor.venv_python must be HostPath or None.")
        require_pure_bool(self.eager_warmup, "ModuleDescriptor.eager_warmup")
        if isinstance(self.declared_tasks, (str, bytes)) or not isinstance(self.declared_tasks, Sequence):
            raise ValueError("ModuleDescriptor.declared_tasks must be a Sequence of TaskRouteSpec.")
        dt_tup = tuple(self.declared_tasks)
        seen_tids: set[TaskId] = set()
        for t in dt_tup:
            if not isinstance(t, TaskRouteSpec):
                raise ValueError("ModuleDescriptor.declared_tasks elements must be TaskRouteSpec.")
            if t.task_id.module_id != self.module_id:
                raise ValueError(
                    f"ModuleDescriptor '{self.module_id}' cannot declare foreign task '{t.task_id}'."
                )
            if t.task_id in seen_tids:
                raise ValueError(f"Duplicate task_id '{t.task_id}' in ModuleDescriptor.declared_tasks.")
            seen_tids.add(t.task_id)
        object.__setattr__(self, "declared_tasks", dt_tup)
        object.__setattr__(
            self,
            "direct_dependencies",
            normalize_direct_dependencies(
                self.direct_dependencies,
                self.module_id,
                owner_label="ModuleDescriptor",
            ),
        )


def normalize_direct_dependencies(
    raw_deps: object,
    owner_module_id: ModuleId,
    *,
    owner_label: str,
) -> tuple[ModuleId, ...]:
    """入原始依賴與模組ID->驗型別去重濾除自身與core->回tuple[ModuleId,...]"""
    if isinstance(raw_deps, (str, bytes)) or not isinstance(raw_deps, Sequence):
        raise ValueError(f"{owner_label}.direct_dependencies must be a Sequence of ModuleId.")
    dd_list: list[ModuleId] = []
    seen_deps: set[ModuleId] = set()
    for dep in raw_deps:
        if not isinstance(dep, ModuleId):
            raise ValueError(f"{owner_label}.direct_dependencies elements must be ModuleId.")
        if dep == CORE_MODULE_ID or dep == owner_module_id or dep in seen_deps:
            continue
        seen_deps.add(dep)
        dd_list.append(dep)
    return tuple(dd_list)


class ModuleProviderPort(Protocol):
    """隔離打包供探索模組之Protocol"""

    def list_modules(self) -> Sequence[ModuleDescriptor]:
        """入self->列模組描述子->回描述子序列"""
        ...
    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        """入module_id->查描述子->回描述子或None"""
        ...
    def reload(self) -> None:
        """入self->重掃刷新描述子->無回傳"""
        ...


class ConfigViewPort(Protocol):
    """提供唯讀組態與指紋之Protocol"""

    def get_module_value(self, module_id: ModuleId, key: str, default: JsonValue = None) -> JsonValue:
        """入module_id與key->讀組態->回JsonValue"""
        ...
    def fingerprint(self) -> str:
        """入self->算組態雜湊指紋->回str"""
        ...
    def reload(self) -> None:
        """入self->重載組態快照->無回傳"""
        ...


class VfsEchoGuardPort(Protocol):
    """比對VFS寫入指紋抑回音Protocol"""

    def is_suppressed(self, path: HostPath, mtime_ns: int, size: int, ino: int) -> bool:
        """入path與mtime/size/ino->判回音->回bool"""
        ...


class DaemonSpawner(Protocol):
    """守護啟動鎖背景拉起Daemon之Protocol"""

    def can_spawn_in_environment(self) -> bool:
        """入self->探測可否背景拉起->回bool"""
        ...
    def try_spawn_background(self, workspace_root: HostPath) -> bool:
        """入workspace_root->背景啟Daemon->回bool"""
        ...


@dataclass(frozen=True, slots=True)
class WorkerRecycleRecord:
    """記錄空閒Tier1 Worker記憶體健康回收事件frozen快照"""

    group: str
    pid: int
    rss_mb: float
    baseline_rss_mb: float
    reason: str

    def __post_init__(self) -> None:
        """入欄位->驗非空字串、正int與非負有限float->過或拋錯"""
        require_pure_str(self.group, "WorkerRecycleRecord.group", non_empty=True)
        require_pure_int(self.pid, "WorkerRecycleRecord.pid", min_val=1)
        rss_f = safe_real_to_float(self.rss_mb, label="WorkerRecycleRecord.rss_mb")
        base_f = safe_real_to_float(self.baseline_rss_mb, label="WorkerRecycleRecord.baseline_rss_mb")
        if not math.isfinite(rss_f) or rss_f < 0.0:
            raise ValueError(f"WorkerRecycleRecord.rss_mb must be finite and >= 0, got {self.rss_mb!r}")
        if not math.isfinite(base_f) or base_f < 0.0:
            raise ValueError(f"WorkerRecycleRecord.baseline_rss_mb must be finite and >= 0, got {self.baseline_rss_mb!r}")
        if type(self.rss_mb) is not float:
            object.__setattr__(self, "rss_mb", rss_f)
        if type(self.baseline_rss_mb) is not float:
            object.__setattr__(self, "baseline_rss_mb", base_f)
        require_pure_str(self.reason, "WorkerRecycleRecord.reason", non_empty=True)


@dataclass(frozen=True, slots=True)
class WorkerProcessSnapshot:
    """記錄Tier1群組PID、存活與記憶體健康遙測frozen快照"""

    group: str
    pid: int
    alive: bool
    rss_mb: float = 0.0
    baseline_rss_mb: float = 0.0
    peak_rss_mb: float = 0.0
    recycle_count: int = 0
    last_recycle_reason: Optional[str] = None

    def __post_init__(self) -> None:
        """入group、pid、alive與記憶體遙測->驗型別與非負邊界->過或拋錯"""
        require_pure_str(self.group, "WorkerProcessSnapshot.group", non_empty=True)
        require_pure_int(self.pid, "WorkerProcessSnapshot.pid", min_val=1)
        require_pure_bool(self.alive, "WorkerProcessSnapshot.alive")
        for raw_val, attr_name in (
            (self.rss_mb, "rss_mb"),
            (self.baseline_rss_mb, "baseline_rss_mb"),
            (self.peak_rss_mb, "peak_rss_mb"),
        ):
            f_val = safe_real_to_float(raw_val, label=f"WorkerProcessSnapshot.{attr_name}")
            if not math.isfinite(f_val) or f_val < 0.0:
                raise ValueError(f"WorkerProcessSnapshot.{attr_name} must be finite and >= 0, got {raw_val!r}")
            if type(raw_val) is not float:
                object.__setattr__(self, attr_name, f_val)
        require_pure_int(self.recycle_count, "WorkerProcessSnapshot.recycle_count", min_val=0)
        if self.last_recycle_reason is not None:
            require_pure_str(self.last_recycle_reason, "WorkerProcessSnapshot.last_recycle_reason", non_empty=True)


class Tier1WorkerPool(Protocol):
    """管理Tier1子行程預熱停止與記憶體巡檢Protocol"""

    def active_worker_snapshots(self) -> tuple[WorkerProcessSnapshot, ...]:
        """入self->取Worker快照->回快照tuple"""
        ...
    def warmup_group(
        self,
        group_descriptors: Sequence[ModuleDescriptor],
        only_modules: Optional[frozenset[ModuleId]] = None,
    ) -> None:
        """入描述子與模組集->預熱Worker->無回傳"""
        ...
    def stop_groups_for_modules(
        self,
        modules: frozenset[ModuleId],
        all_descriptors: Sequence[ModuleDescriptor],
        *,
        grace_ms: int = 1000,
        drain_in_flight: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入模組集與描述子->停群組->回診斷tuple"""
        ...
    def sweep_idle_worker_memory(
        self,
        host_mem: Optional[HostMemorySnapshot] = None,
    ) -> tuple[WorkerRecycleRecord, ...]:
        """入選配宿主記憶體快照->巡檢並原子回收膨脹之空閒Worker->回回收紀錄tuple"""
        ...


def decode_outcome_as(
    outcome: TaskOutcome[JsonValue],
    output_type: type[TOut],
    *,
    source_task: Optional[str] = None,
) -> TaskOutcome[TOut]:
    """入JsonValue結果與型別->解碼->回TaskOutcome"""
    if not outcome.ok:
        return TaskOutcome(
            ok=False,
            value=None,
            error=outcome.error,
            event_diagnostics=outcome.event_diagnostics,
            teardown_diagnostics=outcome.teardown_diagnostics,
            executed_hot=outcome.executed_hot,
        )
    try:
        typed_val = DataclassCodec.decode(output_type, outcome.value)
        return TaskOutcome(
            ok=True,
            value=typed_val,
            error=None,
            event_diagnostics=outcome.event_diagnostics,
            teardown_diagnostics=outcome.teardown_diagnostics,
            executed_hot=outcome.executed_hot,
            rendered_text=outcome.rendered_text,
            exit_code=outcome.exit_code,
        )
    except YscbError as exc:
        return TaskOutcome(
            ok=False,
            value=None,
            error=exc.detail.with_fallback_task(source_task) if source_task else exc.detail,
            event_diagnostics=outcome.event_diagnostics,
            teardown_diagnostics=outcome.teardown_diagnostics,
            executed_hot=outcome.executed_hot,
        )
