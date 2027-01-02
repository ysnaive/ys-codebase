"""職責:單步TaskContext實作、隔離取消代理與執行規格契約;不管模組槽生命週期。
信任:入站事件與子呼叫參數皆經DataclassCodec型別校驗;TTY操作強制interactive_tty旗標。
並發:每步獨享StepTaskContext與TaskLocalOutbox;取消回呼重建隔離服務範疇。
"""

from __future__ import annotations

from dataclasses import dataclass
import types
from typing import Callable, Mapping, Optional, Sequence, TypeVar, cast, overload

from core.execution.event import CausalLineage, EventMetadata, TaskLocalOutbox
from core.execution.runtime.cli_contracts import (
    ClientRoutingPolicy,
    Empty,
    ExecutionPriority,
    TaskOutcome,
)
from core.execution.runtime.context_vars import (
    active_lazy_module_services_scope,
    active_step_invocation_scope,
    resolve_active_call_tree_id,
    resolve_active_profiler,
)
from core.execution.runtime.contracts import (
    ModuleRuntimeServices,
    TaskContext,
    TaskRef,
    decode_outcome_as,
)
from core.execution.runtime.module_loader import ensure_scoped_finder
from core.execution.runtime.services import unwrap_active_profiler
from core.filesystem.space import SpaceFileEntry
from core.filesystem.vfs import ScopedVfs
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError, is_fatal_error_code, safe_exception_summary
from core.foundation.observability import (
    CancellationToken,
    LocaleCatalog,
    ProgressEvent,
    StructuredLogger,
    guard_standard_streams,
    tty_read_stdin_line,
    tty_read_stdin_secret,
    tty_write_stdout,
)
from core.foundation.profiler import Profiler
from core.foundation.json_strict import JsonObject, JsonValue
from core.foundation.primitives import (
    EventId,
    HostPath,
    ModuleId,
    TaskId,
    invoke_observer_safely,
    require_pure_str,
)
from core.metadata.contributes import AggregatedContributes

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")
TPayload = TypeVar("TPayload")
TConfig = TypeVar("TConfig")


@dataclass(frozen=True, slots=True)
class StepContextCallbacks:
    """回呼集;Post-init:frozen"""

    on_emit_imm: Callable[[EventId, JsonObject, CausalLineage, bool], None]
    on_invoke_task: Callable[[TaskId, JsonObject, Optional[HostPath], Optional[ClientRoutingPolicy]], TaskOutcome[JsonValue]]
    on_progress: Callable[[JsonObject], None]
    on_invoke_task_typed: Optional[
        Callable[
            [
                TaskId,
                JsonObject,
                Optional[HostPath],
                Optional[ClientRoutingPolicy],
                Optional[type[object]],
                Optional[list[object]],
            ],
            TaskOutcome[JsonValue],
        ]
    ] = None


@dataclass(frozen=True, slots=True)
class LocalStepExecutionSpec:
    """單步Spec;Post-init:frozen"""

    task_id: TaskId
    raw_input: JsonObject
    caller_cwd: HostPath
    caller_env: Mapping[str, str]
    base_lineage: CausalLineage
    cancel_token: CancellationToken
    priority_getter: Callable[[], ExecutionPriority]
    callbacks: StepContextCallbacks
    interactive_tty: bool = False
    include_presentation: bool = False
    skip_module_init: bool = False
    foreground_waiters_probe: Optional[Callable[[], bool]] = None
    task_path: tuple[str, ...] = ()
    expected_typed_output: Optional[type[object]] = None
    typed_output_sink: Optional[list[object]] = None


def build_progress_task_path(
    call_stack: Sequence[tuple[HostPath, TaskId]],
    task_id: TaskId,
) -> tuple[str, ...]:
    """入呼叫棧與當前TaskId -> 擷取任務鏈並去除相鄰重複 -> 回tuple[str, ...]。"""
    chain: list[str] = []
    for _ws, tid in call_stack:
        tid_s = str(tid)
        if not chain or chain[-1] != tid_s:
            chain.append(tid_s)
    cur_s = str(task_id)
    if not chain or chain[-1] != cur_s:
        chain.append(cur_s)
    return tuple(chain)


class _ScopedCancelTokenProxy(CancellationToken):
    """取消代理;Post-init:重建隔離範疇"""

    def __init__(
        self,
        inner: CancellationToken,
        workspace_root: HostPath,
        module_id: ModuleId,
        fallback_tree_id: str,
        services_getter: Callable[[], ModuleRuntimeServices],
    ) -> None:
        """入tok,id->建代理->回None"""
        super().__init__()
        self._inner = inner
        self._workspace_root = workspace_root
        self._module_id = module_id
        self._fallback_tree_id = fallback_tree_id
        self._services_getter = services_getter

    @property
    def is_cancelled(self) -> bool:
        """入()->查取消態->回bool"""
        return self._inner.is_cancelled

    @property
    def is_preempted(self) -> bool:
        """入()->查搶佔態->回bool"""
        return self._inner.is_preempted

    @property
    def reason(self) -> str:
        """入()->讀取消因->回str"""
        return self._inner.reason

    def cancel_deferred(self, *, preempted: bool = False, reason: str = "cancelled") -> tuple[Callable[[], None], ...]:
        """入r->取延遲回呼->回tuple"""
        return self._inner.cancel_deferred(preempted=preempted, reason=reason)

    def cancel(self, *, preempted: bool = False, reason: str = "cancelled") -> None:
        """入r->觸發取消->回None"""
        self._inner.cancel(preempted=preempted, reason=reason)

    def wait(self, timeout_sec: Optional[float] = None) -> bool:
        """入s->等取消->回bool"""
        return self._inner.wait(timeout_sec)

    def raise_if_cancelled(self) -> None:
        """入()->取消拋Err->回None"""
        self._inner.raise_if_cancelled()

    def register_callback(self, fn: Callable[[bool, str], None]) -> Callable[[], None]:
        """入fn->包服務範疇登回呼->回fn"""
        captured_tree = resolve_active_call_tree_id() or self._fallback_tree_id
        ws_root = self._workspace_root
        mod_id = self._module_id
        svc_getter = self._services_getter

        def _scoped_cb(preempted: bool, reason: str) -> None:
            _ = ensure_scoped_finder()
            with (
                guard_standard_streams(),
                active_step_invocation_scope(mod_id, captured_tree),
                active_lazy_module_services_scope(ws_root, mod_id, svc_getter),
            ):
                fn(preempted, reason)

        return self._inner.register_callback(_scoped_cb)


class StepTaskContext(TaskContext):
    """單步Context;Post-init:綁Outbox"""

    def __init__(
        self,
        workspace_root: HostPath,
        spec: LocalStepExecutionSpec,
        outbox: TaskLocalOutbox,
        services_getter: Callable[[], ModuleRuntimeServices],
    ) -> None:
        """入spec,box->建Context->回None"""
        self._workspace_root = workspace_root
        self._spec = spec
        self._caller_env: Mapping[str, str] = types.MappingProxyType(dict(spec.caller_env))
        self._outbox = outbox
        self._services_getter = services_getter
        self._cached_services: Optional[ModuleRuntimeServices] = None
        self._latched_fatal_error: Optional[ErrorDetail] = None
        self._cancel_proxy: CancellationToken = _ScopedCancelTokenProxy(
            spec.cancel_token,
            workspace_root,
            spec.task_id.module_id,
            resolve_active_call_tree_id() or f"step-{spec.task_id.value}",
            services_getter,
        )

    def latched_fatal_error(self) -> Optional[ErrorDetail]:
        """入()->讀致命錯->回Detail|None"""
        return self._latched_fatal_error

    def _latch_if_fatal(self, det: ErrorDetail) -> None:
        """入d->致命閂鎖清箱->回None"""
        if is_fatal_error_code(det.code):
            if self._latched_fatal_error is None:
                self._latched_fatal_error = det
            self._outbox.discard()

    def _svc(self) -> ModuleRuntimeServices:
        """入()->惰性取服務->回Svc"""
        if self._cached_services is None:
            self._cached_services = self._services_getter()
        return self._cached_services

    @property
    def module_id(self) -> ModuleId:
        """入()->讀ModuleId->回ModuleId"""
        return self._svc().module_id

    @property
    def workspace_root(self) -> HostPath:
        """入()->讀root->回HostPath"""
        return self._workspace_root

    @property
    def caller_cwd(self) -> HostPath:
        """入()->讀cwd->回HostPath"""
        return self._spec.caller_cwd

    @property
    def caller_env(self) -> Mapping[str, str]:
        """入()->讀唯讀env->回Mapping"""
        return self._caller_env

    @property
    def cancel_token(self) -> CancellationToken:
        """入()->取取消代理->回Token"""
        return self._cancel_proxy

    @property
    def effective_priority(self) -> ExecutionPriority:
        """入()->查優先級->回Priority"""
        return self._spec.priority_getter()

    @property
    def vfs(self) -> ScopedVfs:
        """入()->取vfs->回ScopedVfs"""
        return self._svc().vfs

    @property
    def logger(self) -> StructuredLogger:
        """入()->取logger->回Logger"""
        return self._svc().logger

    @property
    def locale(self) -> LocaleCatalog:
        """入()->取locale->回Catalog"""
        return self._svc().locale

    @property
    def profiler(self) -> Profiler:
        """入()->取Profiler->回Profiler"""
        if self._cached_services is not None:
            return unwrap_active_profiler(self._cached_services.profiler)
        return resolve_active_profiler()

    def load_config(self, config_cls: type[TConfig]) -> TConfig:
        """入cls->載cfg->回TConfig"""
        return cast(TConfig, self._svc().config_loader(config_cls))

    def load_contributes(self) -> AggregatedContributes:
        """入()->載貢獻點->回Contributes"""
        return self._svc().contributes_loader()

    def _encode_typed_event_payload(self, event_meta: EventMetadata[TPayload], payload: object) -> JsonObject:
        """入m,p->驗型別編碼->回dict/拋Err"""
        if not isinstance(event_meta, EventMetadata):
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"emit requires EventMetadata instance, got {event_meta!r}",
                source_task=str(self._spec.task_id),
            )
        try:
            return DataclassCodec.encode_object(payload, expected_type=event_meta.payload_type)
        except YscbError as exc:
            det = exc.detail.with_fallback_task(str(self._spec.task_id))
            raise YscbError(det.code, det.message, remediation=det.remediation, source_task=det.source_task) from exc

    def emit(self, event_meta: EventMetadata[TPayload], payload: TPayload) -> None:
        """入m,p->存Outbox->回None/拋Err"""
        raw_obj = self._encode_typed_event_payload(event_meta, payload)
        try:
            self._outbox.stage(event_meta.event_id, raw_obj, ordering=event_meta.ordering)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise

    def emit_imm(self, event_meta: EventMetadata[TPayload], payload: TPayload, *, strict: bool = False) -> None:
        """入m,p->同步派發->回None/拋Err"""
        if not isinstance(strict, bool):
            raise ValueError(f"emit_imm strict must be a bool, got {strict!r}")
        raw_obj = self._encode_typed_event_payload(event_meta, payload)
        try:
            imm_lin = self._outbox.compute_immediate_lineage(event_meta.event_id)
            self._spec.callbacks.on_emit_imm(event_meta.event_id, raw_obj, imm_lin, strict)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise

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

    def call(
        self,
        target: TaskRef[TIn, TOut] | TaskId | str,
        input_obj: object = None,
        *,
        output_type: Optional[type[TOut]] = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入t,in->調子Task->回Out/拋Err"""
        eff_out_type: Optional[type[object]] = output_type
        if isinstance(target, TaskRef):
            tid = target.task_id
            if output_type is not None and output_type != target.output_type:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        f"Conflicting output_type {output_type!r} for TaskRef '{tid}' expecting {target.output_type!r}.",
                        source_task=str(tid),
                    ),
                )
            eff_out_type = target.output_type
            if input_obj is None:
                if target.input_type is Empty:
                    encoded_in: JsonObject = {}
                else:
                    return TaskOutcome(
                        ok=False,
                        error=ErrorDetail(
                            ErrorCode.CODEC_VALIDATION_FAILED,
                            f"TaskRef '{tid}' requires input of type {target.input_type!r}.",
                            source_task=str(tid),
                        ),
                    )
            else:
                try:
                    encoded_in = DataclassCodec.encode_object(input_obj, expected_type=target.input_type)
                except YscbError as exc:
                    return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        else:
            try:
                tid = target if isinstance(target, TaskId) else TaskId(target)
            except ValueError as exc:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        safe_exception_summary(exc),
                        source_task=str(self._spec.task_id),
                    ),
                )
            try:
                encoded_in = {} if input_obj is None else DataclassCodec.encode_object(input_obj)
            except YscbError as exc:
                return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        if target_workspace is not None and not isinstance(target_workspace, HostPath):
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"target_workspace must be HostPath or None, got {target_workspace!r}",
                    source_task=str(tid),
                ),
            )
        if routing_policy is not None and not isinstance(routing_policy, ClientRoutingPolicy):
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"routing_policy must be ClientRoutingPolicy or None, got {routing_policy!r}",
                    source_task=str(tid),
                ),
            )
        typed_sink: Optional[list[object]] = None
        use_typed_fast_path = (
            target_workspace is None
            and self._spec.callbacks.on_invoke_task_typed is not None
            and (
                (tid.value == "core.space.files" and eff_out_type == tuple[SpaceFileEntry, ...])
                or (
                    tid.value == "core.space.files_batch"
                    and eff_out_type == tuple[tuple[SpaceFileEntry, ...], ...]
                )
            )
        )
        try:
            if use_typed_fast_path and self._spec.callbacks.on_invoke_task_typed is not None:
                typed_sink = []
                raw_out = self._spec.callbacks.on_invoke_task_typed(
                    tid, encoded_in, target_workspace, routing_policy, eff_out_type, typed_sink
                )
            else:
                raw_out = self._spec.callbacks.on_invoke_task(tid, encoded_in, target_workspace, routing_policy)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise
        if not raw_out.ok and raw_out.error is not None and is_fatal_error_code(raw_out.error.code):
            self._latch_if_fatal(raw_out.error)
            raw_out.error.raise_as_exception()
        if raw_out.ok and typed_sink:
            return TaskOutcome(
                ok=True,
                value=cast(TOut, typed_sink[-1]),
                error=None,
                event_diagnostics=raw_out.event_diagnostics,
                teardown_diagnostics=raw_out.teardown_diagnostics,
                executed_hot=raw_out.executed_hot,
                rendered_text=raw_out.rendered_text,
                exit_code=raw_out.exit_code,
            )
        return (
            cast(TaskOutcome[TOut], decode_outcome_as(raw_out, eff_out_type, source_task=str(tid)))
            if eff_out_type is not None
            else raw_out
        )

    def has_foreground_waiters(self) -> bool:
        """入()->探前景等待->回bool"""
        probe = self._spec.foreground_waiters_probe
        return bool(probe()) if probe is not None else False

    def report_progress(self, progress: ProgressEvent) -> None:
        """入ev->編碼並附掛task_id與task_path後發進度回呼->回None"""
        encoded = DataclassCodec.encode_object(progress, expected_type=ProgressEvent)
        tid_str = str(self._spec.task_id)
        path_list: list[JsonValue] = (
            list(self._spec.task_path) if self._spec.task_path else [tid_str]
        )
        enriched: dict[str, JsonValue] = dict(encoded)
        enriched["task_id"] = tid_str
        enriched["task_path"] = path_list
        invoke_observer_safely(lambda: self._spec.callbacks.on_progress(enriched))

    def _require_interactive_tty_declared(self) -> None:
        """驗當前步驟宣告 interactive_tty=True，否則 Fail-Closed 拋 TTY_REQUIRED。"""
        if not self._spec.interactive_tty:
            raise YscbError(
                ErrorCode.TTY_REQUIRED,
                f"Task '{self._spec.task_id}' is not declared interactive_tty=True; TTY I/O is forbidden.",
            )

    def tty_write(self, text: str) -> None:
        """於 interactive_tty=True 步驟向終端輸出文字並 flush。"""
        clean = require_pure_str(text, "text")
        self._require_interactive_tty_declared()
        tty_write_stdout(clean)

    def tty_read_line(self, prompt: str = "") -> str:
        """於 interactive_tty=True 步驟輸出可選 prompt 並讀取一行終端輸入（去尾端換行，EOF 回空字串）。"""
        clean_prompt = require_pure_str(prompt, "prompt")
        self._require_interactive_tty_declared()
        return tty_read_stdin_line(clean_prompt)

    def tty_read_secret(self, prompt: str = "") -> str:
        """於 interactive_tty=True 步驟不回顯讀取機密字串（真實 TTY 走 getpass，測試管線回退 readline）。"""
        clean_prompt = require_pure_str(prompt, "prompt")
        self._require_interactive_tty_declared()
        return tty_read_stdin_secret(clean_prompt)
