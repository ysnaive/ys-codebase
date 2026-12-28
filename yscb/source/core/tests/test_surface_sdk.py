"""Verification suite for core.surface.sdk declarative DSL, lifecycle bridging, and YscbClient."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
import inspect
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import threading
import time
from types import MappingProxyType
from unittest import mock
from typing import Literal, Annotated, ClassVar, Mapping, Optional, Sequence, TypeVar, cast, get_args, get_type_hints

import core.execution.runtime as rt_mod
import core.surface.sdk as sdk
import core.surface.sdk.advanced as sdk_adv
from core.execution.event import CausalLineage, EventOrdering, EventSubscriptionSpec
from core.execution.runtime import (
    CallPropagationContext,
    CliBindingSpec,
    DeferredBackgroundSubscriberBatch,
    DispatcherHostOptions,
    InvokeRequest,
    ModuleDescriptor,
    ModuleProviderPort,
    PeriodicScheduleSpec,
    RuntimeDispatcher,
    SubscriptionRouteSpec,
    Task,
    TaskExposure,
    TaskRouteSpec,
    build_default_module_services,
    build_workspace_module_services_factory,
)
from core.foundation import SECRET_FIELD_METADATA_KEY, SchemaExporter
from core.metadata.config import lookup_compiled_module_group_summaries
from core.metadata.contributes import compile_extension_points
from core.surface.cli import (
    CORE_BOOTSTRAP_PROTOCOL_VERSION,
    CallerMode,
    CliSubscriptionSpec,
    HelpRenderer,
    ModuleTasksIndex,
    TASKS_INDEX_SCHEMA_VERSION,
    build_cli_command_tree,
    compile_tasks_index,
    extract_global_flags,
    resolve_cli_invocation,
)
from core.surface.bootstrap import (
    CoreSystemModule,
    DaemonStartInput,
    WorkspaceKernelFactory,
    ClearDynamicSpaceInput,
    SetDynamicSpaceInput,
    SpaceAckCursorInput,
    SpaceScanInput,
)
from core.surface.bootstrap.system_pkg_ops import _invoke_core_self_migration_subprocess
from core.surface.sdk import (
    CONFIG_CHANGED_EVENT,
    MODULE_INSTALLED_EVENT,
    MODULE_REMOVING_EVENT,
    SPACE_REGISTRY_CHANGED_EVENT,
    SPACE_UPDATED_EVENT,
    WORKSPACE_RELOADED_EVENT,
    Arg,
    BlobVault,
    CancellationToken,
    ConcurrencyMode,
    ConfigChangedEventPayload,
    ContribField,
    DispatchMode,
    Empty,
    ErrorCode,
    EventMetadata,
    ExitCodeProvider,
    ExtensionPointSpec,
    HostPath,
    HumanRenderable,
    MergeStrategy,
    MigrationRequest,
    Module,
    ModuleDatabase,
    ModuleEnv,
    ModuleLifecycleEventPayload,
    Option,
    ProcessResult,
    ProgressEvent,
    SchemaMigration,
    ScopedVfs,
    SecurityTier,
    SemanticUri,
    SpaceClient,
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceId,
    SpacePath,
    SpaceSpec,
    SpaceStatusSnapshot,
    SpaceUpdatedEventPayload,
    TaskCancelledException,
    TaskContext,
    TaskGroup,
    TaskOutcome,
    TaskRef,
    YscbError,
    define_event,
    on_event,
    on_migrate,
    periodic,
    secret_field,
    task,
)
from core.surface.sdk.advanced import (
    CONFIG_CHANGED_EVENT_ID,
    MODULE_INSTALLED_EVENT_ID,
    MODULE_REMOVING_EVENT_ID,
    SPACE_REGISTRY_CHANGED_EVENT_ID,
    SPACE_UPDATED_EVENT_ID,
    WORKSPACE_RELOADED_EVENT_ID,
    AggregatedContributes,
    ClientRoutingPolicy,
    ConsumerCursor,
    ErrorDetail,
    EventId,
    ExecutionPriority,
    HashPolicy,
    InMemoryModule,
    JsonValue,
    LocaleCatalog,
    LogLevel,
    ModuleId,
    NullProfiler,
    Profiler,
    ProfilerNodeSnapshot,
    ProfilerSession,
    ProvenanceGraph,
    SemVer4,
    SnapshotGen,
    SnapshotReader,
    StorageOpenOptions,
    StructuredLogger,
    TaskId,
    TaskMetadata,
    VersionConstraint,
    VfsCapabilities,
    VfsStat,
    WriteTransaction,
    YscbClient,
    YscbModule,
    format_output,
    render_profiler_tree,
)
from _harness import assert_raises_val_error, check, expect_yscb_code
from _paths import CORE_SRC_ROOT, LAUNCHER_2_0_PATH


@dataclass(frozen=True, slots=True)
class _EchoIn:
    tag: str


@dataclass(frozen=True, slots=True)
class _EchoOut:
    text: str
    cwd: str = ""
    trace_env: str = ""


@dataclass(frozen=True, slots=True)
class _CliIn:
    target: Annotated[str, Arg(summary="Target path", name="target")]
    verbose: Annotated[bool, Option(short="-v", summary="Verbose mode", long_name="--verbose")] = False
    count: Annotated[int, Option(short="n", summary="Item count")] = 1


@dataclass(frozen=True, slots=True)
class _PairOut:
    target: str
    verbose: bool
    count: int


@dataclass(frozen=True, slots=True)
class _EvItem:
    kind: str
    count: int


@dataclass(frozen=True, slots=True)
class _MergedEvIn:
    total: int
    kinds: tuple[str, ...]


class _ToxicStrError(RuntimeError):
    def __str__(self) -> str:
        raise RuntimeError("toxic __str__ failure")


def _append_line(path: Path, line: str) -> None:
    prev = path.read_text(encoding="utf-8") if path.is_file() else ""
    path.write_text(prev + line + "\n", encoding="utf-8")


def _merge_ev_items(items: Sequence[_EvItem]) -> Optional[_MergedEvIn]:
    if not items:
        return None
    return _MergedEvIn(total=sum(it.count for it in items), kinds=tuple(it.kind for it in items))


def _first_ev_item(items: Sequence[_EvItem]) -> Optional[_EvItem]:
    return items[0] if items else None


_UNORDERED_EV: EventMetadata[_EvItem] = define_event(
    "emitter.batch_ev", _EvItem, ordered=False, description="Batched item event"
)
_ORDERED_EV: EventMetadata[_EvItem] = define_event(
    "emitter.imm_ev", _EvItem, ordered=True, description="Immediate item event"
)
_WEAK_PING_EV: EventMetadata[Empty] = define_event("emitter.weak_ping")


class _TextOnlyOut:
    def __init__(self, text: str) -> None:
        self._text = text

    def render_text(self) -> str:
        return self._text


class _ExitOnlyPlain:
    def __init__(self, code: int) -> None:
        self._code = code

    def exit_code(self) -> int:
        return self._code


@dataclass(frozen=True, slots=True)
class _ExitOnlyDto:
    status: str
    code: int

    def exit_code(self) -> int:
        return self.code


@dataclass(frozen=True, slots=True)
class _DualOut:
    summary: str
    code: int

    def render_text(self) -> str:
        return f"DUAL:{self.summary}"

    def exit_code(self) -> int:
        return self.code


class _AlphaGroup(TaskGroup):
    @task("alpha ping", summary="Alpha ping")
    def alpha_ping(self, ctx: TaskContext) -> _EchoOut:
        return _EchoOut(text="alpha", cwd=str(ctx.caller_cwd))

    @periodic(5.0, enabled_config_key="alpha.en", interval_config_key="alpha.iv")
    @on_event(_UNORDERED_EV, payload_filter={"kind": ("a",)}, mapper=_merge_ev_items)
    @task(name="combo_alpha", summary="Combo task", lock="combo_lk")
    def combo_alpha(self, req: _MergedEvIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"combo:{req.total}")


class _BetaGroup(TaskGroup):
    @task(name="combo_beta", summary="Combo task", lock="combo_lk")
    @on_event(_UNORDERED_EV, payload_filter={"kind": ("a",)}, mapper=_merge_ev_items)
    @periodic(5.0, enabled_config_key="alpha.en", interval_config_key="alpha.iv")
    def combo_beta(self, ctx: TaskContext, req: _MergedEvIn) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"combo:{req.total}")

    @task("beta gated", security=SecurityTier.GATED)
    def gated_op(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"gated:{req.tag}")


class _ShowcaseModule(Module):
    id: ClassVar[str] = "demo"
    groups: ClassVar[tuple[type[TaskGroup], ...]] = (_AlphaGroup, _BetaGroup)

    @task
    def ping(self, ctx: TaskContext) -> None:
        _ = ctx

    @task(
        "demo run",
        aliases=("r",),
        summary="Explicit CLI",
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        security=SecurityTier.CONDITIONAL,
        lock="demo_lock",
        timeout_ms=1500,
    )
    def explicit_cli(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        return _EchoOut(text=f"cli:{req.tag}", cwd=str(ctx.caller_cwd))

    @task(("demo", "cli"))
    def doc_summary_task(self, ctx: TaskContext, req: _CliIn) -> _PairOut:
        """First docstring line.

        Ignored second paragraph.
        """
        _ = ctx
        return _PairOut(target=req.target, verbose=req.verbose, count=req.count)

    @task("demo nodoc")
    def fallback_summary_task(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=req.tag)

    @on_event(_ORDERED_EV, payload_filter={"kind": ("a", "b")}, mapper=_merge_ev_items)
    @task(name="ev_above")
    def ev_above(self, req: _MergedEvIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"ev:{req.total}")

    @task(name="ev_below")
    @on_event(_ORDERED_EV, payload_filter={"kind": ("a", "b")}, mapper=_merge_ev_items)
    def ev_below(self, req: _MergedEvIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"ev:{req.total}")

    @periodic(12.5, enabled_config_key="sync.enabled", interval_config_key="sync.interval")
    @task
    def per_above(self, ctx: TaskContext) -> None:
        _ = ctx

    @task
    @periodic(12.5, enabled_config_key="sync.enabled", interval_config_key="sync.interval")
    def per_below(self, ctx: TaskContext) -> None:
        _ = ctx

    @on_event("ext.weak_ping")
    def weak_ev_no_mapper(self, ctx: TaskContext) -> None:
        _ = ctx


class _AbstractBaseMod(Module, ABC):
    @abstractmethod
    def abstract_hook(self) -> str: ...

    @task
    def inherited_ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="from_base")

    @task
    def dropped_ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="base_only")


class _NoIdAbstractMod(Module, ABC):
    @task
    def idle(self, ctx: TaskContext) -> None:
        _ = ctx


class _ConcreteChildMod(_AbstractBaseMod):
    id: ClassVar[str] = "child"

    def abstract_hook(self) -> str:
        return "implemented"

    def dropped_ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="plain_override")


def _raise_toxic_after_append(path: Path, line: str) -> None:
    _append_line(path, line)
    raise _ToxicStrError()


class _LifoGroupOne(TaskGroup):
    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "lifo.log"
        _append_line(self.log_path, "g1:init")
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "g1:closer"))

    def on_warmup(self, env: ModuleEnv) -> None:
        target = env.workspace_root.path / "lifo.log"
        _append_line(target, "g1:warmup")
        env.register_closer(lambda: _append_line(target, "g1:warmup_closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "g1:close")


class _LifoGroupTwo(TaskGroup):
    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "lifo.log"
        _append_line(self.log_path, "g2:init")
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "g2:closer"))

    def on_warmup(self, env: ModuleEnv) -> None:
        target = env.workspace_root.path / "lifo.log"
        _append_line(target, "g2:warmup")
        env.register_closer(lambda: _append_line(target, "g2:warmup_closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "g2:close")


class _LifoModule(Module):
    id: ClassVar[str] = "lifo"
    groups: ClassVar[tuple[type[TaskGroup], ...]] = (_LifoGroupOne, _LifoGroupTwo)

    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "lifo.log"
        _append_line(self.log_path, "mod:init")
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "mod:closer"))

    def on_warmup(self, env: ModuleEnv) -> None:
        target = env.workspace_root.path / "lifo.log"
        _append_line(target, "mod:warmup")
        env.register_closer(lambda: _append_line(target, "mod:warmup_closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "mod:close")

    @task
    def ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="lifo_ok")


class _ToxicCloserGroup(TaskGroup):
    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "toxic.log"
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "tg:closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _raise_toxic_after_append(self.log_path, "tg:close_boom")


class _ToxicCloserModule(Module):
    id: ClassVar[str] = "toxic"
    groups: ClassVar[tuple[type[TaskGroup], ...]] = (_ToxicCloserGroup,)

    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "toxic.log"
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "tm:closer_ok"))
        env.register_closer(lambda: _raise_toxic_after_append(target, "tm:closer_boom"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "tm:close")

    @task
    def ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="toxic_ready")


class _FailingInitGroup(TaskGroup):
    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "degraded.log"
        _append_line(self.log_path, "bad_grp:init")
        raise RuntimeError("group init exploded")

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "bad_grp:close")


class _FailingInitModule(Module):
    id: ClassVar[str] = "badinit"
    groups: ClassVar[tuple[type[TaskGroup], ...]] = (_FailingInitGroup,)

    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "degraded.log"
        _append_line(self.log_path, "bad_mod:init")
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "bad_mod:rollback_closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "bad_mod:close")

    @task
    def work(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="unreachable")


class _HealthySiblingModule(Module):
    id: ClassVar[str] = "healthy"

    def __init__(self) -> None:
        self.log_path: Optional[Path] = None

    def on_init(self, env: ModuleEnv) -> None:
        self.log_path = env.workspace_root.path / "healthy.log"
        _append_line(self.log_path, "healthy:init")
        target = self.log_path
        env.register_closer(lambda: _append_line(target, "healthy:closer"))

    def on_close(self) -> None:
        if self.log_path is not None:
            _append_line(self.log_path, "healthy:close")

    @task
    def ping(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="healthy_ok")

    @task
    def dual(self, req: _EchoIn, ctx: TaskContext) -> _DualOut:
        _ = ctx
        return _DualOut(summary=req.tag, code=7)


_SUB_TYPED_META: TaskMetadata[_EchoIn, _EchoOut] = TaskMetadata(
    TaskId("subscriber.echo"),
    _EchoIn,
    _EchoOut,
)


class _EmitterModule(Module):
    id: ClassVar[str] = "emitter"

    @task
    def fire(self, ctx: TaskContext) -> _EchoOut:
        ctx.emit(_UNORDERED_EV, _EvItem(kind="skip", count=1))
        ctx.emit(_UNORDERED_EV, _EvItem(kind="keep", count=10))
        ctx.emit(_UNORDERED_EV, _EvItem(kind="keep", count=25))
        ctx.emit_imm(_ORDERED_EV, _EvItem(kind="imm", count=7), strict=True)
        imm_inline = (ctx.workspace_root.path / "ev_imm.json").read_text(encoding="utf-8")
        ctx.emit(_WEAK_PING_EV, Empty())
        return _EchoOut(text=f"imm_inline:{imm_inline.strip()}")

    @task
    def call_sub(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        sub_one = ctx.call("subscriber.echo", _EchoIn(tag=req.tag), output_type=_EchoOut)
        sub_ref = TaskRef(_SUB_TYPED_META.task_id, _SUB_TYPED_META.input_type, _SUB_TYPED_META.output_type)
        sub_two = ctx.call(sub_ref, _EchoIn(tag=f"{req.tag}:typed"))
        check(sub_one.ok and sub_one.value is not None)
        check(sub_two.ok and sub_two.value is not None)
        return _EchoOut(
            text=f"{sub_one.value.text}|{sub_two.value.text}",
            cwd=sub_one.value.cwd,
            trace_env=sub_one.value.trace_env,
        )

    @task
    def slow_progress(self, ctx: TaskContext) -> _EchoOut:
        ctx.report_progress(ProgressEvent(phase="work", completed=1, total=2, message="step1"))
        ctx.cancel_token.raise_if_cancelled()
        ctx.report_progress(ProgressEvent(phase="work", completed=2, total=2, message="cancel_now"))
        ctx.cancel_token.raise_if_cancelled()
        return _EchoOut(text="completed")


class _SubscriberModule(Module):
    id: ClassVar[str] = "subscriber"

    @task
    def echo(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        return _EchoOut(
            text=f"sub:{req.tag}",
            cwd=str(ctx.caller_cwd),
            trace_env=ctx.caller_env.get("YSCB_TRACE", ""),
        )

    @on_event(_UNORDERED_EV, payload_filter={"kind": ("keep",)}, mapper=_merge_ev_items)
    def on_kept(self, req: _MergedEvIn, ctx: TaskContext) -> None:
        _append_line(ctx.workspace_root.path / "ev_kept.log", f"{req.total}:{','.join(req.kinds)}")

    @on_event(_ORDERED_EV, mapper=_first_ev_item)
    def on_imm(self, req: _EvItem, ctx: TaskContext) -> None:
        (ctx.workspace_root.path / "ev_imm.json").write_text(f"{req.kind}:{req.count}", encoding="utf-8")

    @on_event("emitter.weak_ping")
    def on_weak(self, ctx: TaskContext) -> None:
        (ctx.workspace_root.path / "ev_weak.txt").write_text("weak_ok", encoding="utf-8")


def _verify_facade_and_zero_leak() -> None:
    expected_primary = frozenset(
        {
            "Arg",
            "BlobVault",
            "CONFIG_CHANGED_EVENT",
            "CORE_CONFIG_SET_REF",
            "CancellationToken",
            "CompiledDag",
            "ConcurrencyMode",
            "ConfigChangedEventPayload",
            "ConfigSetInput",
            "ConfigSetOutput",
            "ContribField",
            "DagCycleError",
            "DagNodeSpec",
            "DispatchMode",
            "Empty",
            "ErrorCode",
            "EventMetadata",
            "ExitCodeProvider",
            "ExtensionPointSpec",
            "HealthCheckInput",
            "HealthCheckItem",
            "HealthCheckResult",
            "HostPath",
            "HumanRenderable",
            "MODULE_INSTALLED_EVENT",
            "MODULE_REMOVING_EVENT",
            "MergeStrategy",
            "MigrationRequest",
            "Module",
            "ModuleDatabase",
            "ModuleEnv",
            "ModuleLifecycleEventPayload",
            "Option",
            "ProcessResult",
            "ProgressEvent",
            "SPACE_REGISTRY_CHANGED_EVENT",
            "SPACE_UPDATED_EVENT",
            "SchemaMigration",
            "ScopedVfs",
            "SecurityTier",
            "SemanticUri",
            "SpaceClient",
            "SpaceDiffBatch",
            "SpaceFileEntry",
            "SpaceId",
            "SpacePath",
            "SpaceSpec",
            "SpaceStatusSnapshot",
            "SpaceUpdatedEventPayload",
            "TaskCancelledException",
            "TaskContext",
            "TaskGroup",
            "TaskOutcome",
            "TaskRef",
            "WORKSPACE_RELOADED_EVENT",
            "YscbError",
            "compile_dag",
            "define_event",
            "on_event",
            "on_migrate",
            "periodic",
            "secret_field",
            "task",
        }
    )
    expected_advanced = frozenset(
        {
            "AggregatedContributes",
            "CONFIG_CHANGED_EVENT_ID",
            "ClientRoutingPolicy",
            "ConsumerCursor",
            "ErrorDetail",
            "EventId",
            "ExecutionPriority",
            "HashPolicy",
            "InMemoryModule",
            "JsonObject",
            "JsonValue",
            "LocaleCatalog",
            "LogLevel",
            "MODULE_INSTALLED_EVENT_ID",
            "MODULE_REMOVING_EVENT_ID",
            "ModuleId",
            "NullProfiler",
            "Profiler",
            "ProfilerNodeSnapshot",
            "ProfilerSession",
            "ProvenanceGraph",
            "SPACE_REGISTRY_CHANGED_EVENT_ID",
            "SPACE_UPDATED_EVENT_ID",
            "SdkChildDispatcherFactory",
            "SdkCoreSessionFactory",
            "SdkCoreSessionHandle",
            "SemVer4",
            "SnapshotGen",
            "SnapshotReader",
            "StorageOpenOptions",
            "StructuredLogger",
            "TaskId",
            "TaskMetadata",
            "VersionConstraint",
            "VfsCapabilities",
            "VfsStat",
            "WORKSPACE_RELOADED_EVENT_ID",
            "WriteTransaction",
            "YscbClient",
            "YscbModule",
            "format_output",
            "lookup_compiled_module_contracts",
            "register_sdk_child_dispatcher_factory",
            "register_sdk_core_session_factory",
            "render_profiler_tree",
        }
    )
    check(len(sdk.__all__) == 63 and len(set(sdk.__all__)) == 63)
    check(frozenset(sdk.__all__) == expected_primary)
    check(len(sdk_adv.__all__) == 45 and len(set(sdk_adv.__all__)) == 45)
    check(frozenset(sdk_adv.__all__) == expected_advanced)
    check(expected_primary.isdisjoint(expected_advanced))
    check(secret_field is not None)
    check(
        all(
            sym is not None
            for sym in (
                BlobVault,
                CONFIG_CHANGED_EVENT,
                CONFIG_CHANGED_EVENT_ID,
                ClientRoutingPolicy,
                ConfigChangedEventPayload,
                ConsumerCursor,
                ContribField,
                ErrorDetail,
                ExecutionPriority,
                ExtensionPointSpec,
                HashPolicy,
                JsonValue,
                LogLevel,
                MODULE_INSTALLED_EVENT,
                MODULE_INSTALLED_EVENT_ID,
                MODULE_REMOVING_EVENT,
                MODULE_REMOVING_EVENT_ID,
                MergeStrategy,
                MigrationRequest,
                ModuleDatabase,
                ModuleLifecycleEventPayload,
                NullProfiler,
                ProcessResult,
                Profiler,
                ProfilerNodeSnapshot,
                ProfilerSession,
                ProvenanceGraph,
                SPACE_REGISTRY_CHANGED_EVENT,
                SPACE_REGISTRY_CHANGED_EVENT_ID,
                SPACE_UPDATED_EVENT,
                SPACE_UPDATED_EVENT_ID,
                SchemaMigration,
                SemVer4,
                SemanticUri,
                SnapshotGen,
                SnapshotReader,
                SpaceClient,
                SpaceDiffBatch,
                SpaceFileEntry,
                SpaceId,
                SpacePath,
                SpaceSpec,
                SpaceStatusSnapshot,
                SpaceUpdatedEventPayload,
                StorageOpenOptions,
                TaskCancelledException,
                TaskMetadata,
                TaskRef,
                VersionConstraint,
                VfsCapabilities,
                VfsStat,
                WORKSPACE_RELOADED_EVENT,
                WORKSPACE_RELOADED_EVENT_ID,
                WriteTransaction,
                YscbError,
                on_migrate,
                render_profiler_tree,
            )
        )
    )
    tg_members = dict(inspect.getmembers_static(TaskGroup))
    check("prefix" not in tg_members and "parent_module" in tg_members and "module" in tg_members)
    sdk_members = dict(inspect.getmembers_static(sdk))
    adv_members = dict(inspect.getmembers_static(sdk_adv))
    for leaked in (
        "BoundTask",
        "_DeclarativeMeta",
        "_DecoratedMethod",
        "_SdkStateRegistry",
        "_SdkBoundTask",
        "_SdkYscbModule",
        "ClearDynamicSpaceInput",
        "SetDynamicSpaceInput",
        "SpaceAckCursorInput",
        "SpaceScanInput",
        "SPACE_UPDATED_EVENT_ID_STR",
        "SPACE_REGISTRY_CHANGED_EVENT_ID_STR",
    ):
        check(leaked not in sdk.__all__ and leaked not in sdk_members and not hasattr(sdk, leaked))
        check(leaked not in sdk_adv.__all__ and leaked not in adv_members and not hasattr(sdk_adv, leaked))
    for adv_only in ("YscbClient", "InMemoryModule", "format_output", "ProfilerSession", "TaskMetadata", "YscbModule"):
        check(adv_only not in sdk.__all__ and adv_only in sdk_adv.__all__)
    sdk_dir = frozenset(dir(sdk))
    check(all(sym in sdk_dir and getattr(sdk, sym) is not None for sym in expected_primary))
    sdk_members_post = dict(inspect.getmembers_static(sdk))
    check(all(sym in sdk_members_post for sym in expected_primary))
    check(all(sym in adv_members for sym in expected_advanced))
    check(TaskOutcome is not None and YscbModule is not None)


_TStubCfg = TypeVar("_TStubCfg")


class _StubTaskContext(TaskContext):
    def __init__(self, ws: HostPath) -> None:
        self._ws = ws
        self._tok = CancellationToken()
        self._svc = build_default_module_services(ws, ModuleId("demo"))

    @property
    def module_id(self) -> ModuleId:
        return self._svc.module_id

    @property
    def workspace_root(self) -> HostPath:
        return self._ws

    @property
    def caller_cwd(self) -> HostPath:
        return self._ws

    @property
    def caller_env(self) -> dict[str, str]:
        return {}

    @property
    def cancel_token(self) -> CancellationToken:
        return self._tok

    @property
    def effective_priority(self) -> object:
        raise NotImplementedError

    @property
    def vfs(self) -> ScopedVfs:
        return self._svc.vfs

    @property
    def logger(self) -> StructuredLogger:
        return self._svc.logger

    @property
    def locale(self) -> LocaleCatalog:
        return self._svc.locale

    def load_config(self, config_cls: type[_TStubCfg]) -> _TStubCfg:
        return cast(_TStubCfg, self._svc.config_loader(config_cls))

    def load_contributes(self) -> AggregatedContributes:
        return self._svc.contributes_loader()

    def emit(self, event_meta: EventMetadata[object], payload: object) -> None:
        _ = (event_meta, payload)

    def emit_imm(self, event_meta: EventMetadata[object], payload: object, *, strict: bool = False) -> None:
        _ = (event_meta, payload, strict)

    def call(
        self,
        target: TaskRef[object, object] | TaskId | str,
        input_obj: object = None,
        *,
        output_type: Optional[type[object]] = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[object] = None,
    ) -> TaskOutcome[object]:
        _ = (target, input_obj, output_type, target_workspace, routing_policy)
        return TaskOutcome(ok=False)

    def report_progress(self, progress: ProgressEvent) -> None:
        _ = progress


def _require_task_meta(bt: object) -> TaskMetadata[object, object]:
    check(isinstance(bt, Task))
    return bt.metadata


def _verify_declarative_metadata_and_stacking(ws: HostPath) -> None:
    mod = _ShowcaseModule()
    y_mod = mod.to_yscb_module()
    check(isinstance(y_mod, YscbModule))
    check(y_mod.module_id == ModuleId("demo"))
    tasks_by_id = {bt.task_id.value: bt for bt in y_mod.tasks()}
    expected_ids = {
        "demo.ping",
        "demo.explicit_cli",
        "demo.doc_summary_task",
        "demo.fallback_summary_task",
        "demo.ev_above",
        "demo.ev_below",
        "demo.per_above",
        "demo.per_below",
        "demo.weak_ev_no_mapper",
        "demo.alpha_ping",
        "demo.combo_alpha",
        "demo.combo_beta",
        "demo.gated_op",
    }
    check(set(tasks_by_id) == expected_ids)

    m_ping = _require_task_meta(tasks_by_id["demo.ping"])
    check(m_ping.exposure == TaskExposure.SDK_ONLY and m_ping.cli is None)
    check(m_ping.input_type is Empty and m_ping.output_type is Empty)
    check(m_ping.dispatch_mode == DispatchMode.HYBRID and m_ping.security_tier == SecurityTier.SAFE)
    check(m_ping.concurrency_mode == ConcurrencyMode.PARALLEL)

    m_cli = _require_task_meta(tasks_by_id["demo.explicit_cli"])
    check(m_cli.exposure == TaskExposure.CLI_AND_SDK)
    check(m_cli.cli == CliBindingSpec(("demo", "run"), "Explicit CLI", ("r",)))
    check(m_cli.dispatch_mode == DispatchMode.DAEMON_ONLY and m_cli.security_tier == SecurityTier.CONDITIONAL)
    check(m_cli.resource_key == "demo_lock" and m_cli.concurrency_mode == ConcurrencyMode.SERIALIZE)
    check(m_cli.timeout_ms == 1500)

    m_doc = _require_task_meta(tasks_by_id["demo.doc_summary_task"])
    check(m_doc.cli == CliBindingSpec(("demo", "cli"), "First docstring line.", ()))
    check(m_doc.input_type is _CliIn and m_doc.output_type is _PairOut)

    m_nodoc = _require_task_meta(tasks_by_id["demo.fallback_summary_task"])
    check(m_nodoc.cli == CliBindingSpec(("demo", "nodoc"), "Execute demo.fallback_summary_task", ()))

    ev_a_bt, ev_b_bt = tasks_by_id["demo.ev_above"], tasks_by_id["demo.ev_below"]
    check(replace(ev_a_bt.route_spec, task_id=TaskId("demo.cmp")) == replace(ev_b_bt.route_spec, task_id=TaskId("demo.cmp")))
    m_ev_a, m_ev_b = _require_task_meta(ev_a_bt), _require_task_meta(ev_b_bt)
    check(replace(m_ev_a, task_id=TaskId("demo.cmp")) == replace(m_ev_b, task_id=TaskId("demo.cmp")))
    check(len(m_ev_a.subscriptions) == 1 and m_ev_a.subscriptions[0].event_id == _ORDERED_EV.event_id)
    check(m_ev_a.subscriptions[0].payload_filter == {"kind": ("a", "b")})

    p_a_bt, p_b_bt = tasks_by_id["demo.per_above"], tasks_by_id["demo.per_below"]
    check(replace(p_a_bt.route_spec, task_id=TaskId("demo.cmp")) == replace(p_b_bt.route_spec, task_id=TaskId("demo.cmp")))
    m_p_a, m_p_b = _require_task_meta(p_a_bt), _require_task_meta(p_b_bt)
    check(replace(m_p_a, task_id=TaskId("demo.cmp")) == replace(m_p_b, task_id=TaskId("demo.cmp")))
    check(m_p_a.periodic == PeriodicScheduleSpec(12.5, "sync.enabled", "sync.interval"))

    c_a_bt, c_b_bt = tasks_by_id["demo.combo_alpha"], tasks_by_id["demo.combo_beta"]
    check(replace(c_a_bt.route_spec, task_id=TaskId("demo.cmp")) == replace(c_b_bt.route_spec, task_id=TaskId("demo.cmp")))
    check(replace(_require_task_meta(c_a_bt), task_id=TaskId("demo.cmp")) == replace(_require_task_meta(c_b_bt), task_id=TaskId("demo.cmp")))

    weak_bt = tasks_by_id["demo.weak_ev_no_mapper"]
    m_weak = _require_task_meta(weak_bt)
    check(m_weak.exposure == TaskExposure.INTERNAL_TRIGGER and m_weak.input_type is Empty)
    check(len(m_weak.subscriptions) == 1 and isinstance(m_weak.subscriptions[0], EventSubscriptionSpec))
    check(m_weak.subscriptions[0].event_id == EventId("ext.weak_ping") and m_weak.subscriptions[0].payload_type is None)
    check(weak_bt.map_subscription_batch(EventId("ext.weak_ping"), [{"k": 1}]) == (False, {}))
    check(weak_bt.map_subscription_batch(EventId("ext.weak_ping"), []) == (True, {}))

    cli_hints = get_type_hints(_CliIn, include_extras=True)
    check(get_args(cli_hints["target"])[1] == Arg(summary="Target path", name="target"))
    check(get_args(cli_hints["verbose"])[1] == Option(short="-v", summary="Verbose mode", long_name="--verbose"))
    check(get_args(cli_hints["count"])[1] == Option(short="n", summary="Item count"))
    assert_raises_val_error(lambda: Arg(name="-bad"))
    assert_raises_val_error(lambda: Arg(name="bad name"))
    assert_raises_val_error(lambda: Option(short="--v"))
    assert_raises_val_error(lambda: Option(short="ab"))
    assert_raises_val_error(lambda: Option(long_name="---"))

    check(_WEAK_PING_EV.payload_type is Empty and _WEAK_PING_EV.ordering == EventOrdering.UNORDERED)
    check(_ORDERED_EV.payload_type is _EvItem and _ORDERED_EV.ordering == EventOrdering.ORDERED)
    assert_raises_val_error(lambda: define_event("", Empty))
    assert_raises_val_error(lambda: define_event("bad.none", type(None)))

    stub_ctx = _StubTaskContext(ws)
    check(isinstance(ev_a_bt.route_spec, TaskRouteSpec))
    check(mod.ping(stub_ctx) is None and _ShowcaseModule.ping(mod, stub_ctx) is None)
    check(mod.fallback_summary_task(_EchoIn(tag="direct"), stub_ctx) == _EchoOut(text="direct"))
    check(_ShowcaseModule.fallback_summary_task(mod, _EchoIn(tag="unbound"), stub_ctx) == _EchoOut(text="unbound"))
    check(tasks_by_id["demo.ping"].execute_encoded({}, stub_ctx) == {})

    child_tasks = {bt.task_id.value for bt in _ConcreteChildMod().to_yscb_module().tasks()}
    check(child_tasks == {"child.inherited_ping"})
    check(_ConcreteChildMod().dropped_ping(stub_ctx) == _EchoOut(text="plain_override"))


def _verify_compile_time_validation(ws: HostPath) -> None:
    def _blank_id() -> None:
        class _BadBlank(Module):
            id = "   "

    def _invalid_id() -> None:
        class _BadFmt(Module):
            id = "Bad Module"

    def _dup_task_id() -> None:
        class _BadDupId(Module):
            id = "dup"

            @task(name="same")
            def first_op(self, ctx: TaskContext) -> None:
                _ = ctx

            @task(name="same")
            def second_op(self, ctx: TaskContext) -> None:
                _ = ctx

    def _dup_cli_path() -> None:
        class _BadDupCli(Module):
            id = "dupcli"

            @task("grp act")
            def first_cli(self, ctx: TaskContext) -> None:
                _ = ctx

            @task(("grp", "act"))
            def second_cli(self, ctx: TaskContext) -> None:
                _ = ctx

    def _alias_collision_with_group() -> None:
        class _BadAliasMod(Module):
            id = "aliasmod"
            groups = (_AlphaGroup,)

            @task("alpha x", aliases=("ping",))
            def clash(self, ctx: TaskContext) -> None:
                _ = ctx

    def _gated_with_event() -> None:
        class _BadGatedEv(Module):
            id = "gatedev"

            @on_event(_WEAK_PING_EV)
            @task(security=SecurityTier.GATED)
            def blocked(self, ctx: TaskContext) -> None:
                _ = ctx

    def _gated_with_periodic() -> None:
        class _BadGatedPer(Module):
            id = "gatedper"

            @task(security=SecurityTier.GATED)
            @periodic(5.0)
            def blocked(self, ctx: TaskContext) -> None:
                _ = ctx

    def _cold_with_event() -> None:
        class _BadColdEv(Module):
            id = "coldev"

            @task(dispatch_mode=DispatchMode.COLD_ONLY)
            @on_event(_WEAK_PING_EV)
            def blocked(self, ctx: TaskContext) -> None:
                _ = ctx

    def _cold_with_periodic() -> None:
        class _BadColdPer(Module):
            id = "coldper"

            @periodic(5.0)
            @task(dispatch_mode=DispatchMode.COLD_ONLY)
            def blocked(self, ctx: TaskContext) -> None:
                _ = ctx

    def _event_no_mapper_with_req() -> None:
        class _BadNoMapper(Module):
            id = "nomapper"

            @on_event(_ORDERED_EV)
            def needs_mapper(self, req: _EvItem, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _dup_group_in_module() -> None:
        class _BadDupGrp(Module):
            id = "dupgrp"
            groups = (_AlphaGroup, _AlphaGroup)

    def _abstract_group_in_module() -> None:
        class _AbsGrp(TaskGroup, ABC):
            @abstractmethod
            def hook(self) -> None: ...

        class _BadAbsGrpMod(Module):
            id = "absgrp"
            groups = (_AbsGrp,)

    def _bad_sig_missing_ctx() -> None:
        class _BadCtx(Module):
            id = "badctx"

            @task
            def op(self, req: _EchoIn, other: str) -> _EchoOut:
                _ = other
                return _EchoOut(text=req.tag)

    def _bad_sig_arity_one() -> None:
        class _BadArityOne(Module):
            id = "arityone"

            @task
            def op(self) -> None:
                _ = self

    def _bad_sig_arity_four() -> None:
        class _BadArityFour(Module):
            id = "arityfour"

            @task
            def op(self, first: str, second: str, ctx: TaskContext) -> None:
                _ = (first, second, ctx)

    def _bad_sig_no_return() -> None:
        class _BadNoRet(Module):
            id = "noret"

            @task
            def op(self, ctx: TaskContext):
                _ = ctx

    def _bad_sig_bool_ret() -> None:
        class _BadBoolRet(Module):
            id = "boolret"

            @task
            def op(self, ctx: TaskContext) -> True:
                _ = ctx
                return True

    def _bad_sig_none_req() -> None:
        class _BadNoneReq(Module):
            id = "nonereq"

            @task
            def op(self, req: None, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_sig_unann_req() -> None:
        class _BadUnannReq(Module):
            id = "unannreq"

            @task
            def op(self, req, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_non_group() -> None:
        class _BadNonGrp(Module):
            id = "nongrp"
            groups = (_EchoIn,)

    def _bad_sig_default() -> None:
        class _BadDefault(Module):
            id = "baddef"

            @task
            def op(self, ctx: TaskContext, flag: int = 1) -> None:
                _ = (ctx, flag)

    for bad_fn in (
        _blank_id,
        _invalid_id,
        _dup_task_id,
        _dup_cli_path,
        _alias_collision_with_group,
        _gated_with_event,
        _gated_with_periodic,
        _cold_with_event,
        _cold_with_periodic,
        _event_no_mapper_with_req,
        _dup_group_in_module,
        _abstract_group_in_module,
        _bad_non_group,
        _bad_sig_missing_ctx,
        _bad_sig_arity_one,
        _bad_sig_arity_four,
        _bad_sig_no_return,
        _bad_sig_bool_ret,
        _bad_sig_none_req,
        _bad_sig_unann_req,
        _bad_sig_default,
        lambda: _NoIdAbstractMod().to_yscb_module(),
        lambda: YscbClient.local(ws, _HealthySiblingModule(), _HealthySiblingModule()),
        lambda: YscbClient.local(ws, _HealthySiblingModule(), InMemoryModule("healthy")),
    ):
        assert_raises_val_error(bad_fn)


def _verify_dual_track_rendering(ws: HostPath) -> None:
    text_only = _TextOnlyOut("plain rendered")
    exit_plain = _ExitOnlyPlain(42)
    exit_dto = _ExitOnlyDto(status="warn", code=3)
    dual_out = _DualOut(summary="ok", code=7)

    check(isinstance(text_only, HumanRenderable) and not isinstance(text_only, ExitCodeProvider))
    check(isinstance(exit_plain, ExitCodeProvider) and not isinstance(exit_plain, HumanRenderable))
    check(isinstance(dual_out, HumanRenderable) and isinstance(dual_out, ExitCodeProvider))

    check(format_output(text_only) == ("plain rendered", 0))
    check(format_output(exit_plain) == (str(exit_plain), 42))
    txt_dto, code_dto = format_output(exit_dto)
    check(code_dto == 3 and json.loads(txt_dto) == {"status": "warn", "code": 3})
    check(format_output(dual_out) == ("DUAL:ok", 7))

    plain_dc_txt, plain_dc_code = format_output(_EchoOut(text="json_dc"))
    check(plain_dc_code == 0 and json.loads(plain_dc_txt)["text"] == "json_dc")
    check(format_output("raw_str") == ("raw_str", 0))
    check(format_output(123) == ("123", 0))
    check(format_output(True) == ("True", 0))
    check(format_output(None) == ("", 0))
    check(format_output(Empty()) == ("", 0))

    with YscbClient.local(ws, _HealthySiblingModule()) as client:
        out = client.call("healthy.dual", _EchoIn(tag="cli_dual"), output_type=_DualOut)
        check(out.ok and out.value == _DualOut(summary="cli_dual", code=7))
        check(format_output(out.value) == ("DUAL:cli_dual", 7))


def _verify_lifecycle_and_lifo_isolation(tmp_root: Path) -> None:
    ws_lifo_p = tmp_root / "ws_lifo"
    ws_lifo_p.mkdir(parents=True, exist_ok=True)
    ws_lifo = HostPath(ws_lifo_p)
    env_probe = ModuleEnv(ws_lifo)
    check(env_probe.workspace_root == ws_lifo)
    caught_bad_env = False
    try:
        _ = ModuleEnv(str(ws_lifo_p))  # intentionally wrong arg type
    except TypeError:
        caught_bad_env = True
    check(caught_bad_env)

    y_lifo = _LifoModule().to_yscb_module()
    init_closer = y_lifo.on_init(ws_lifo)
    warm_closer = y_lifo.on_start(ws_lifo)
    check(init_closer is not None and warm_closer is not None)
    lifo_log = ws_lifo_p / "lifo.log"
    check(
        lifo_log.read_text(encoding="utf-8").splitlines()
        == ["mod:init", "g1:init", "g2:init", "mod:warmup", "g1:warmup", "g2:warmup"]
    )
    warm_closer()
    init_closer()
    check(
        lifo_log.read_text(encoding="utf-8").splitlines()
        == [
            "mod:init",
            "g1:init",
            "g2:init",
            "mod:warmup",
            "g1:warmup",
            "g2:warmup",
            "g2:warmup_closer",
            "g1:warmup_closer",
            "mod:warmup_closer",
            "g2:closer",
            "g2:close",
            "g1:closer",
            "g1:close",
            "mod:closer",
            "mod:close",
        ]
    )

    ws_tox_p = tmp_root / "ws_toxic_direct"
    ws_tox_p.mkdir(parents=True, exist_ok=True)
    ws_tox = HostPath(ws_tox_p)
    tox_closer = _ToxicCloserModule().to_yscb_module().on_init(ws_tox)
    check(tox_closer is not None)
    expect_yscb_code(tox_closer, ErrorCode.TEARDOWN_ERROR)
    check(
        (ws_tox_p / "toxic.log").read_text(encoding="utf-8").splitlines()
        == ["tg:closer", "tg:close_boom", "tm:closer_boom", "tm:closer_ok", "tm:close"]
    )

    ws_tox_cli_p = tmp_root / "ws_toxic_client"
    ws_tox_cli_p.mkdir(parents=True, exist_ok=True)
    ws_tox_cli = HostPath(ws_tox_cli_p)
    cli_tox = YscbClient.local(ws_tox_cli, _HealthySiblingModule(), _ToxicCloserModule())
    try:
        healthy_tox = cli_tox.call("healthy.ping", output_type=_EchoOut)
        check(healthy_tox.ok and not healthy_tox.teardown_diagnostics)
        tox_out = cli_tox.call("toxic.ping", output_type=_EchoOut)
        check(tox_out.ok and tox_out.value == _EchoOut(text="toxic_ready"))
        check(any(d.code == ErrorCode.TEARDOWN_ERROR for d in tox_out.teardown_diagnostics))
        cli_tox.close()
        cli_tox.close()
    finally:
        cli_tox.close()
    check(
        (ws_tox_cli_p / "toxic.log").read_text(encoding="utf-8").splitlines()
        == ["tg:closer", "tg:close_boom", "tm:closer_boom", "tm:closer_ok", "tm:close"]
    )
    check(
        (ws_tox_cli_p / "healthy.log").read_text(encoding="utf-8").splitlines()
        == ["healthy:init", "healthy:closer", "healthy:close"]
    )

    ws_deg_p = tmp_root / "ws_degraded"
    ws_deg_p.mkdir(parents=True, exist_ok=True)
    ws_deg = HostPath(ws_deg_p)
    with YscbClient.local(ws_deg, _FailingInitModule(), _HealthySiblingModule()) as client:
        bad_first = client.call("badinit.work", output_type=_EchoOut)
        check(not bad_first.ok and bad_first.error is not None and bad_first.error.code == ErrorCode.MODULE_DEGRADED)
        deg_lines = (ws_deg_p / "degraded.log").read_text(encoding="utf-8").splitlines()
        check(deg_lines == ["bad_mod:init", "bad_grp:init", "bad_grp:close", "bad_mod:rollback_closer", "bad_mod:close"])
        good_res = client.call("healthy.ping", output_type=_EchoOut)
        check(good_res.ok and good_res.value == _EchoOut(text="healthy_ok"))


def _verify_in_memory_and_client_e2e(tmp_root: Path) -> None:
    ws_e2e_p = tmp_root / "ws_e2e"
    sub_cwd_p = ws_e2e_p / "nested_cwd"
    sub_cwd_p.mkdir(parents=True, exist_ok=True)
    ws_e2e, sub_cwd = HostPath(ws_e2e_p), HostPath(sub_cwd_p)

    def _mem_untyped(ctx: TaskContext) -> dict[str, object]:
        return {"kind": "untyped", "cwd": str(ctx.caller_cwd)}

    def _mem_req_first(req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        return _EchoOut(text=f"req_first:{req.tag}", cwd=str(ctx.caller_cwd))

    def _mem_ctx_first(ctx: TaskContext, req: _EchoIn) -> _EchoOut:
        return _EchoOut(text=f"ctx_first:{req.tag}", trace_env=ctx.caller_env.get("YSCB_TRACE", ""))

    def _mem_gated(ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="mem_gated_ok")

    mem_mod = InMemoryModule("mem")
    chained = (
        mem_mod.add_task("ctx_only", _mem_untyped, summary="Untyped context handler")
        .add_task("req_first", _mem_req_first, lock="mem_lk")
        .add_task("ctx_first", _mem_ctx_first)
        .add_task("gated", _mem_gated, security=SecurityTier.GATED)
    )
    check(chained is mem_mod)
    mem_y = mem_mod.to_yscb_module()
    mem_specs = {bt.task_id.value: bt.route_spec for bt in mem_y.tasks()}
    check(mem_specs["mem.req_first"].resource_key == "mem_lk")
    check(mem_specs["mem.req_first"].concurrency_mode == ConcurrencyMode.SERIALIZE)
    assert_raises_val_error(lambda: InMemoryModule("Bad Mod"))
    assert_raises_val_error(lambda: mem_mod.add_task("ctx_only", _mem_untyped))
    assert_raises_val_error(lambda: mem_mod.add_task("not_fn", "oops"))  # type-checked runtime guard

    with YscbClient(ws_e2e, modules=(mem_mod, _ShowcaseModule(), _EmitterModule(), _SubscriberModule())) as client:
        untyped_out = client.call("mem.ctx_only", cwd=sub_cwd)
        check(untyped_out.ok and untyped_out.value == {"kind": "untyped", "cwd": str(sub_cwd)})

        req_first_out = client.call("mem.req_first", _EchoIn(tag="a"), cwd=sub_cwd, output_type=_EchoOut)
        check(req_first_out.ok and req_first_out.value == _EchoOut(text="req_first:a", cwd=str(sub_cwd)))

        ctx_first_out = client.call(
            "mem.ctx_first",
            _EchoIn(tag="b"),
            env={"YSCB_TRACE": "tr-1", "IGNORED_SECRET": "drop"},
            output_type=_EchoOut,
        )
        check(ctx_first_out.ok and ctx_first_out.value == _EchoOut(text="ctx_first:b", trace_env="tr-1"))

        cli_dto_out = client.call(
            "demo.doc_summary_task",
            _CliIn(target="src/app.py", verbose=True, count=4),
            output_type=_PairOut,
        )
        check(cli_dto_out.ok and cli_dto_out.value == _PairOut(target="src/app.py", verbose=True, count=4))

        void_out = client.call("demo.ping", output_type=Empty)
        check(void_out.ok and void_out.value == Empty())

        daemon_out = client.call("demo.explicit_cli", _EchoIn(tag="h"), output_type=_EchoOut)
        check(not daemon_out.ok and daemon_out.error is not None and daemon_out.error.code == ErrorCode.DAEMON_UNAVAILABLE)

        denied_demo = client.call("demo.gated_op", _EchoIn(tag="sec"), output_type=_EchoOut)
        check(not denied_demo.ok and denied_demo.error is not None and denied_demo.error.code == ErrorCode.SECURITY_GATED)
        allowed_demo = client.call(
            "demo.gated_op",
            _EchoIn(tag="sec"),
            approval_scope=frozenset({TaskId("demo.gated_op")}),
            output_type=_EchoOut,
        )
        check(allowed_demo.ok and allowed_demo.value == _EchoOut(text="gated:sec"))

        denied_mem = client.call("mem.gated", output_type=_EchoOut)
        check(not denied_mem.ok and denied_mem.error is not None and denied_mem.error.code == ErrorCode.SECURITY_GATED)
        allowed_mem = client.call(
            "mem.gated",
            approval_scope=frozenset({TaskId("mem.gated")}),
            output_type=_EchoOut,
        )
        check(allowed_mem.ok and allowed_mem.value == _EchoOut(text="mem_gated_ok"))

        nested_out = client.call(
            "emitter.call_sub",
            _EchoIn(tag="sub"),
            cwd=sub_cwd,
            env={"YSCB_TRACE": "nested_tr"},
            output_type=_EchoOut,
        )
        check(
            nested_out.ok
            and nested_out.value == _EchoOut(text="sub:sub|sub:sub:typed", cwd=str(sub_cwd), trace_env="nested_tr")
        )

        cold_out = client.call("mem.ctx_first", _EchoIn(tag="cold"), force_cold=True, output_type=_EchoOut)
        check(cold_out.ok and cold_out.value == _EchoOut(text="ctx_first:cold", trace_env=""))
        expect_yscb_code(lambda: client.call("mem.ctx_only", 42), ErrorCode.CODEC_VALIDATION_FAILED)

        seen_progress: list[ProgressEvent] = []
        prog_out = client.call(
            "emitter.slow_progress",
            on_progress=seen_progress.append,
            output_type=_EchoOut,
        )
        check(prog_out.ok and prog_out.value == _EchoOut(text="completed"))
        check(
            seen_progress
            == [
                ProgressEvent(phase="work", completed=1, total=2, message="step1"),
                ProgressEvent(phase="work", completed=2, total=2, message="cancel_now"),
            ]
        )

        tok_pre = CancellationToken()
        tok_pre.cancel(reason="pre_stop")
        pre_cancel_out = client.call("emitter.slow_progress", cancel_token=tok_pre, output_type=_EchoOut)
        check(not pre_cancel_out.ok and pre_cancel_out.error is not None and pre_cancel_out.error.code == ErrorCode.TASK_CANCELLED)

        tok_mid = CancellationToken()
        mid_events: list[ProgressEvent] = []

        def _cancel_on_second_progress(ev: ProgressEvent) -> None:
            mid_events.append(ev)
            if ev.message == "cancel_now":
                tok_mid.cancel(reason="mid_abort")

        mid_cancel_out = client.call(
            "emitter.slow_progress",
            cancel_token=tok_mid,
            on_progress=_cancel_on_second_progress,
            output_type=_EchoOut,
        )
        check(not mid_cancel_out.ok and mid_cancel_out.error is not None and mid_cancel_out.error.code == ErrorCode.TASK_CANCELLED)
        check(len(mid_events) == 2)

        fire_out = client.call("emitter.fire", output_type=_EchoOut)
        check(fire_out.ok and fire_out.value == _EchoOut(text="imm_inline:imm:7"))
        check((ws_e2e_p / "ev_kept.log").read_text(encoding="utf-8").splitlines() == ["35:keep,keep"])
        check((ws_e2e_p / "ev_weak.txt").read_text(encoding="utf-8") == "weak_ok")

    expect_yscb_code(lambda: client.call("mem.ctx_only"), ErrorCode.TEARDOWN_ERROR)

    ws_disk_p = tmp_root / "ws_connect_empty"
    ws_disk_p.mkdir(parents=True, exist_ok=True)
    with YscbClient.connect(HostPath(ws_disk_p)) as conn:
        miss = conn.call("demo.ping", output_type=Empty)
        check(not miss.ok and miss.error is not None and miss.error.code == ErrorCode.TASK_NOT_FOUND)
    expect_yscb_code(lambda: conn.call("demo.ping"), ErrorCode.TEARDOWN_ERROR)


@dataclass(frozen=True, slots=True)
class _Wave12ModCfg:
    greeting: str = "hello"
    limit: int = 5


@dataclass(frozen=True, slots=True)
class _Wave12ExtItem:
    tag: str
    weight: int = 1


class _Wave12StorageAndMigrateModule(Module):
    id = "w12mod"
    aliases = ("w12",)
    description = "Wave 1.2 showcase module"
    config_type = _Wave12ModCfg
    extension_points = (
        ExtensionPointSpec(
            name="items",
            payload_type=tuple[_Wave12ExtItem, ...],
            merge_strategy=MergeStrategy.EXTEND,
            description="Extension items",
        ),
    )

    def __init__(self) -> None:
        self._db: Optional[ModuleDatabase] = None
        self._vault: Optional[BlobVault] = None

    def is_db_closed(self) -> bool:
        return self._db is not None and self._db.is_closed

    def on_init(self, env: ModuleEnv) -> None:
        check(env.module_id == ModuleId("w12mod"))
        self._db = env.open_database(
            "items",
            migrations=(SchemaMigration(1, "init_kv", ("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",)),),
        )
        self._vault = env.open_blob_vault("blobs")
        with self._db.write_transaction() as tx:
            tx.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", ("boot", env.load_config(_Wave12ModCfg).greeting))
        _ = self._vault.put_keyed("seed/note.txt", b"vault-ok")

    @task(
        "w12 query",
        usage_pros=("Fast snapshot read",),
        usage_cons=("Read-only inspection",),
    )
    def query_state(self, ctx: TaskContext) -> _EchoOut:
        assert_db = self._db
        assert_vault = self._vault
        check(assert_db is not None and assert_vault is not None)
        if assert_db is None or assert_vault is None:
            raise RuntimeError("uninitialized")
        cfg = ctx.load_config(_Wave12ModCfg)
        contrib = ctx.load_contributes()
        ctx.logger.info("querying state", fields={"limit": cfg.limit})
        msg = ctx.locale.translate("w12mod:hello_key")
        ctx.vfs.write_text("cache://@/probe.txt", "cached")
        cached = ctx.vfs.read_text("cache://@/probe.txt")
        with assert_db.read_snapshot() as snap:
            row = snap.query_one("SELECT v FROM kv WHERE k = ?", ("boot",))
        raw_blob = assert_vault.get_bytes("seed/note.txt")
        blob_txt = raw_blob.decode("utf-8") if raw_blob is not None else ""
        pts = len(contrib.decode_point("items", tuple[_Wave12ExtItem, ...])) if contrib.has_point("items") else 0
        return _EchoOut(text=f"{row[0] if row else ''}|{cfg.limit}|{pts}|{msg}|{cached}|{blob_txt}")

    @task("w12 wipe", security=SecurityTier.CRITICAL)
    def critical_wipe(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text="wiped")

    @task("w12 nested-crit")
    def nested_call_critical(self, ctx: TaskContext) -> _EchoOut:
        out = ctx.call("w12mod.critical_wipe", {}, output_type=_EchoOut)
        return _EchoOut(text=out.error.code.value if out.error is not None else "unexpected_ok")

    @on_migrate()
    def handle_upgrade(self, req: MigrationRequest, ctx: TaskContext) -> None:
        assert_db = self._db
        if assert_db is not None:
            with assert_db.write_transaction() as tx:
                tx.execute(
                    "INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)",
                    ("migrated", f"{req.old_version}->{req.new_version}:{ctx.load_config(_Wave12ModCfg).greeting}"),
                )


class _SingleDirModuleProvider(ModuleProviderPort):
    def __init__(self, descriptors: Sequence[ModuleDescriptor]) -> None:
        self._descs = tuple(descriptors)

    def list_modules(self) -> Sequence[ModuleDescriptor]:
        return self._descs

    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        return next((d for d in self._descs if d.module_id == module_id), None)

    def reload(self) -> None:
        return None


def _verify_wave12_sdk_extensions(tmp_root: Path) -> None:
    opt_grp = Option(short="-f", summary="Force", group="mode")
    check(opt_grp.group == "mode")
    assert_raises_val_error(lambda: Option(group="   "))

    def _bad_mutable_cfg() -> None:
        @dataclass
        class _MutableCfg:
            x: int = 1

        class _BadCfgMod(Module):
            id = "badcfg"
            config_type = _MutableCfg

    def _bad_dup_migrate() -> None:
        class _BadDupMig(Module):
            id = "dupmig"

            @on_migrate()
            def m1(self, req: MigrationRequest, ctx: TaskContext) -> None:
                _ = (req, ctx)

            @on_migrate()
            def m2(self, req: MigrationRequest, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_critical_event() -> None:
        class _BadCritEv(Module):
            id = "critev"

            @on_event(_WEAK_PING_EV)
            @task(security=SecurityTier.CRITICAL)
            def op(self, ctx: TaskContext) -> None:
                _ = ctx

    def _bad_group_migrate() -> None:
        class _BadMigGrp(TaskGroup):
            @on_migrate()
            def m1(self, req: MigrationRequest, ctx: TaskContext) -> None:
                _ = (req, ctx)

    for bad_w12 in (_bad_mutable_cfg, _bad_dup_migrate, _bad_critical_event, _bad_group_migrate):
        assert_raises_val_error(bad_w12)

    ws_db_p = tmp_root / "ws_w12_lifo_db"
    ws_db_p.mkdir(parents=True, exist_ok=True)
    ws_db = HostPath(ws_db_p)
    w12_inst = _Wave12StorageAndMigrateModule()
    with YscbClient.local(ws_db, w12_inst) as client:
        q_out = client.call("w12mod.query_state", output_type=_EchoOut)
        check(q_out.ok and q_out.value == _EchoOut(text="hello|5|0|w12mod:hello_key|cached|vault-ok"))
        denied_crit = client.call("w12mod.critical_wipe", output_type=_EchoOut)
        check(not denied_crit.ok and denied_crit.error is not None and denied_crit.error.code == ErrorCode.SECURITY_GATED)
        nested_crit = client.call(
            "w12mod.nested_call_critical",
            approval_scope=frozenset({TaskId("w12mod.critical_wipe")}),
            output_type=_EchoOut,
        )
        check(nested_crit.ok and nested_crit.value == _EchoOut(text=ErrorCode.SECURITY_GATED.value))
        allowed_crit = client.call(
            "w12mod.critical_wipe",
            approval_scope=frozenset({TaskId("w12mod.critical_wipe")}),
            output_type=_EchoOut,
        )
        check(allowed_crit.ok and allowed_crit.value == _EchoOut(text="wiped"))
    check(w12_inst.is_db_closed())
    shutil.rmtree(ws_db_p)
    check(not ws_db_p.exists())

    ws_tier_p = tmp_root / "ws_w12_cross_tier"
    (ws_tier_p / "config" / "tmod").mkdir(parents=True, exist_ok=True)
    (ws_tier_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    (ws_tier_p / "config" / "tmod" / "config.project.json").write_text(
        json.dumps({"greeting": "configured", "limit": 42}),
        encoding="utf-8",
    )
    (ws_tier_p / "config" / "tmod" / "contribute.json").write_text(
        json.dumps({"items": [{"tag": "ext1", "weight": 9}]}),
        encoding="utf-8",
    )
    (ws_tier_p / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".",
                "default_provider": "./prov",
                "installed_modules": {
                    "tmod": {
                        "version": "1.0.0.0",
                        "installed_at": "2026-11-22T00:00:00Z",
                        "provider": "./prov",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    mod_dir_p = ws_tier_p / ".modules" / "tmod"
    (mod_dir_p / "locales").mkdir(parents=True, exist_ok=True)
    (mod_dir_p / "locales" / "zh.json").write_text(json.dumps({"hello_key": "你好世界"}), encoding="utf-8")
    (mod_dir_p / "manifest.json").write_text(
        json.dumps(
            {
                "id": "tmod",
                "version": "1.0.0.0",
                "entry_file": "module_entry.py",
                "eager_warmup": False,
                "dependencies": {},
                "optional_dependencies": {},
                "pip_dependencies": [],
            }
        ),
        encoding="utf-8",
    )
    mod_src = "\n".join(
        (
            "from dataclasses import dataclass",
            "from core.surface.sdk import (",
            "    ExtensionPointSpec, MergeStrategy, MigrationRequest, Module, SchemaMigration,",
            "    TaskContext, on_migrate, task,",
            ")",
            "from core.surface.sdk.advanced import SemVer4",
            "@dataclass(frozen=True, slots=True)",
            "class TModCfg:",
            "    greeting: str = 'dflt'",
            "    limit: int = 1",
            "@dataclass(frozen=True, slots=True)",
            "class TExtItem:",
            "    tag: str",
            "    weight: int = 1",
            "@dataclass(frozen=True, slots=True)",
            "class TProbeOut:",
            "    summary: str",
            "class TMod(Module):",
            "    id = 'tmod'",
            "    config_type = TModCfg",
            "    extension_points = (ExtensionPointSpec('items', tuple[TExtItem, ...], merge_strategy=MergeStrategy.EXTEND),)",
            "    def on_init(self, env):",
            "        self._db = env.open_database('state', migrations=(SchemaMigration(1, 'init_st', ('CREATE TABLE st (k TEXT PRIMARY KEY, v TEXT)',)),))",
            "    @task('tmod inspect')",
            "    def inspect_all(self, ctx: TaskContext) -> TProbeOut:",
            "        cfg = ctx.load_config(TModCfg)",
            "        items = ctx.load_contributes().decode_point('items', tuple[TExtItem, ...])",
            "        loc = ctx.locale.translate('hello_key')",
            "        ctx.logger.info('inspect_all_called')",
            "        ctx.vfs.write_text('cache://@/ok.txt', 'v1')",
            "        with self._db.read_snapshot() as snap:",
            "            mig = snap.query_one('SELECT v FROM st WHERE k = ?', ('mig',))",
            "        mig_txt = mig[0] if mig else 'none'",
            "        cached_txt = ctx.vfs.read_text('cache://@/ok.txt')",
            "        return TProbeOut(summary=f'{cfg.greeting}|{cfg.limit}|{items[0].tag}:{items[0].weight}|{loc}|{cached_txt}|{mig_txt}')",
            "    @on_migrate()",
            "    def upgrade(self, req: MigrationRequest, ctx: TaskContext) -> None:",
            "        _ = ctx",
            "        with self._db.write_transaction() as tx:",
            "            tx.execute('INSERT OR REPLACE INTO st (k, v) VALUES (?, ?)', ('mig', f'{req.old_version}->{req.new_version}'))",
            "def create_module():",
            "    return TMod().to_yscb_module()",
            "",
        )
    )
    (mod_dir_p / "module_entry.py").write_text(mod_src, encoding="utf-8")
    (mod_dir_p / "contributes").mkdir(parents=True, exist_ok=True)
    bundle = compile_extension_points(
        ModuleId("tmod"),
        (ExtensionPointSpec("items", tuple[_Wave12ExtItem, ...], merge_strategy=MergeStrategy.EXTEND),),
    )
    (mod_dir_p / "contributes" / "_schema.json").write_text(
        json.dumps(bundle.to_json(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    ws_hp = HostPath(ws_tier_p)
    svc_factory = build_workspace_module_services_factory(ws_hp, ws_hp)
    results: list[str] = []
    for venv_py in (None, HostPath(sys.executable)):
        desc = ModuleDescriptor(
            module_id=ModuleId("tmod"),
            module_dir=HostPath(mod_dir_p),
            venv_python=venv_py,
            declared_tasks=(
                TaskRouteSpec(
                    task_id=TaskId("tmod.inspect_all"),
                    cli=CliBindingSpec(("tmod", "inspect"), "Execute tmod.inspect_all"),
                ),
                TaskRouteSpec(
                    task_id=TaskId("tmod.yscb_on_migrate"),
                    exposure=TaskExposure.INTERNAL_TRIGGER,
                ),
            ),
        )
        prov = _SingleDirModuleProvider((desc,))
        disp = RuntimeDispatcher(
            workspace_root=ws_hp,
            cache_dir=ws_hp.join(".cache"),
            module_provider=prov,
            options=DispatcherHostOptions(module_services_factory=svc_factory, worker_host_dir=ws_hp),
        )
        try:
            mig_out = disp.invoke(
                InvokeRequest(
                    task_id=TaskId("tmod.yscb_on_migrate"),
                    raw_input={"old_version": "0.9.0.0", "new_version": "1.0.0.0"},
                    workspace_root=ws_hp,
                    caller_cwd=ws_hp,
                    propagation=CallPropagationContext(is_internal_trigger=True),
                )
            )
            check(mig_out.ok)
            res = disp.invoke(
                InvokeRequest(
                    task_id=TaskId("tmod.inspect_all"),
                    raw_input={},
                    workspace_root=ws_hp,
                    caller_cwd=ws_hp,
                )
            )
            check(res.ok and isinstance(res.value, dict))
            if isinstance(res.value, dict):
                results.append(str(res.value.get("summary", "")))
        finally:
            disp.shutdown()
    check(len(results) == 2 and results[0] == results[1])
    check(results[0] == "configured|42|ext1:9|你好世界|v1|0.9.0.0->1.0.0.0")

    ws_unready_p = tmp_root / "ws_unready_t1"
    (ws_unready_p / ".modules" / "badt1").mkdir(parents=True, exist_ok=True)
    (ws_unready_p / ".modules" / "badt1" / "manifest.json").write_text(
        json.dumps(
            {
                "id": "badt1",
                "version": "1.0.0.0",
                "description": "Unbuilt tier1 module",
                "pip_dependencies": {"fakepkg": ">=1.0"},
            }
        ),
        encoding="utf-8",
    )
    (ws_unready_p / ".modules" / "badt1" / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "badt1",
                "module_aliases": [],
                "description": "Unbuilt tier1",
                "tasks": [
                    {
                        "task_id": "badt1.run",
                        "command_path": ["run"],
                        "aliases": [],
                        "summary": "Run",
                        "usage_pros": [],
                        "usage_cons": [],
                        "exposure": "cli_and_sdk",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                        "interactive_tty": False,
                        "args": [],
                        "options": [],
                        "subscriptions": [],
                        "periodic": None,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (ws_unready_p / ".modules" / "badt1" / "module_entry.py").write_text(
        "raise RuntimeError('MUST_NEVER_IMPORT_IN_TIER0_HOST')\ndef create_module():\n    return None\n",
        encoding="utf-8",
    )
    with YscbClient(HostPath(ws_unready_p), modules=(_HealthySiblingModule(),)) as unready_cli:
        ok_sib = unready_cli.call("healthy.ping", output_type=_EchoOut)
        check(ok_sib.ok and ok_sib.value == _EchoOut(text="healthy_ok"))
        blocked_t1 = unready_cli.call("badt1.run")
        check(
            not blocked_t1.ok
            and blocked_t1.error is not None
            and blocked_t1.error.code == ErrorCode.WORKER_CRASHED
            and ".yscb_unready_tier1_mod_badt1" in blocked_t1.error.message
            and "env repair badt1" in blocked_t1.error.message,
            f"Unverified Tier 1 module must fail closed with actionable env repair guidance: {blocked_t1}",
        )

    def _bad_cli_scalar_vo_in() -> None:
        class _BadCliVoMod(Module):
            id = "badclivo"

            @task("inspect mod")
            def op(self, req: ModuleId, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_sdk_scalar_vo_in() -> None:
        class _BadSdkVoMod(Module):
            id = "badsdkvo"

            @task
            def op(self, req: ModuleId, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_sdk_prim_in() -> None:
        class _BadSdkPrimMod(Module):
            id = "badsdkprim"

            @task
            def op(self, req: int, ctx: TaskContext) -> None:
                _ = (req, ctx)

    for bad_in_fn in (_bad_cli_scalar_vo_in, _bad_sdk_scalar_vo_in, _bad_sdk_prim_in):
        try:
            bad_in_fn()
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for invalid task input_type in {bad_in_fn.__name__}")

    class _DictInputSdkMod(Module):
        id = "dictin"

        @task
        def count_keys(self, req: dict[str, object], ctx: TaskContext) -> int:
            _ = ctx
            return len(req)

    ws_corrupt_p = tmp_root / "ws_sdk_corrupt_index"
    (ws_corrupt_p / ".modules" / "corruptmod").mkdir(parents=True, exist_ok=True)
    (ws_corrupt_p / ".modules" / "foreignmod").mkdir(parents=True, exist_ok=True)
    for m_name in ("corruptmod", "foreignmod"):
        (ws_corrupt_p / ".modules" / m_name / "manifest.json").write_text(
            json.dumps({"id": m_name, "version": "1.0.0.0", "description": m_name}),
            encoding="utf-8",
        )
    (ws_corrupt_p / ".modules" / "corruptmod" / "module_entry.py").write_text(
        "\n".join(
            (
                "from core.execution.runtime import TaskContext",
                "from core.surface.sdk import Module, task",
                "class CMod(Module):",
                "    id = 'corruptmod'",
                "    @task",
                "    def first(self, ctx: TaskContext) -> str:",
                "        return 'ok_first'",
                "    @task",
                "    def second(self, ctx: TaskContext) -> str:",
                "        return 'ok_second'",
                "def create_module():",
                "    return CMod().to_yscb_module()",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    (ws_corrupt_p / ".modules" / "corruptmod" / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "corruptmod",
                "tasks": [
                    {
                        "task_id": "corruptmod.first",
                        "exposure": "sdk_only",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                    },
                    "NOT_AN_OBJECT",
                ],
            }
        ),
        encoding="utf-8",
    )
    (ws_corrupt_p / ".modules" / "foreignmod" / "module_entry.py").write_text(
        "\n".join(
            (
                "from core.execution.runtime import TaskContext",
                "from core.surface.sdk import Module, task",
                "class FMod(Module):",
                "    id = 'foreignmod'",
                "    @task",
                "    def own(self, ctx: TaskContext) -> str:",
                "        return 'ok_own'",
                "def create_module():",
                "    return FMod().to_yscb_module()",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    (ws_corrupt_p / ".modules" / "foreignmod" / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "foreignmod",
                "tasks": [
                    {
                        "task_id": "other.hijack",
                        "exposure": "sdk_only",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with YscbClient(HostPath(ws_corrupt_p), modules=(_DictInputSdkMod(),)) as c_cli:
        d_out = c_cli.call("dictin.count_keys", {"a": 1, "b": 2}, output_type=int)
        check(d_out.ok and d_out.value == 2, f"Expected SDK_ONLY dict input to succeed: {d_out}")
        try:
            _ = c_cli.call("dictin.count_keys", ModuleId("probe"))
        except YscbError as exc_vo:
            check(exc_vo.detail.code == ErrorCode.CODEC_VALIDATION_FAILED, f"Expected CODEC_VALIDATION_FAILED, got {exc_vo}")
        else:
            raise AssertionError("Expected YscbError(CODEC_VALIDATION_FAILED) when passing scalar VO to YscbClient.call")
        c_second = c_cli.call("corruptmod.second", output_type=str)
        check(
            c_second.ok and c_second.value == "ok_second",
            f"Corrupted tasks.index.json must be discarded atomically so Tier 0 dynamically discovers all tasks: {c_second}",
        )
        f_own = c_cli.call("foreignmod.own", output_type=str)
        check(f_own.ok and f_own.value == "ok_own", f"Foreign task_id in tasks.index.json must not crash YscbClient: {f_own}")

    # Reentrant close() guard & concurrent call/close drain safety on YscbClient
    reentrant_mod = InMemoryModule("reent")
    reentrant_client_holder: list[YscbClient] = []

    def _reentrant_close_task(_ctx: TaskContext) -> str:
        reentrant_client_holder[0].close()
        return "unreachable"

    call_entered = threading.Event()
    allow_finish = threading.Event()

    def _slow_drain_task(_ctx: TaskContext) -> str:
        call_entered.set()
        allow_finish.wait(timeout=5.0)
        return "drained_ok"

    reentrant_mod.add_task("self_close", _reentrant_close_task)
    reentrant_mod.add_task("slow", _slow_drain_task)
    ws_life = tmp_root / "ws_sdk_lifecycle_gate"
    ws_life.mkdir(parents=True, exist_ok=True)
    life_cli = YscbClient.local(HostPath(ws_life), reentrant_mod)
    reentrant_client_holder.append(life_cli)
    reent_out = life_cli.call("reent.self_close")
    check(
        not reent_out.ok and reent_out.error is not None and reent_out.error.code == ErrorCode.ILLEGAL_LOCK_REENTRANCY,
        f"Reentrant YscbClient.close() inside active call must fail with ILLEGAL_LOCK_REENTRANCY: {reent_out}",
    )
    drain_res: list[object] = []
    t_worker = threading.Thread(target=lambda: drain_res.append(life_cli.call("reent.slow", output_type=str)))
    t_worker.start()
    check(call_entered.wait(timeout=5.0), "Worker call failed to start")
    close_done = threading.Event()

    def _close_bg() -> None:
        life_cli.close()
        close_done.set()

    t_closer = threading.Thread(target=_close_bg)
    t_closer.start()
    check(not close_done.wait(timeout=0.05), "close() must wait for in-flight call to drain")
    try:
        _ = life_cli.call("reent.slow")
    except YscbError as exc_cl:
        check(exc_cl.detail.code == ErrorCode.TEARDOWN_ERROR)
    else:
        raise AssertionError("New calls while closing must raise TEARDOWN_ERROR")
    allow_finish.set()
    t_worker.join(timeout=5.0)
    t_closer.join(timeout=5.0)
    check(close_done.is_set() and len(drain_res) == 1, "Expected drained call completion and clean close")

    # Subclass omitting slots=True under a frozen+slots base must be rejected
    @dataclass(frozen=True, slots=True)
    class _BaseSlotsCfg:
        alpha: int = 1

    @dataclass(frozen=True)
    class _SubMissingSlotsCfg(_BaseSlotsCfg):
        beta: str = "x"

    try:
        class _BadInheritedConfigMod(Module):
            id = "bad_inh_cfg"
            config_type = _SubMissingSlotsCfg

            @task
            def noop(self, ctx: TaskContext) -> None:
                _ = ctx
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError for config_type subclass missing slots=True")

    # CLI DTO definition-time validation: optional Arg before required Arg, duplicate markers, fixed tuple, nested list
    def _bad_opt_before_req_arg() -> None:
        @dataclass(frozen=True, slots=True)
        class _DtoOptBeforeReq:
            first: Annotated[Optional[str], Arg()]
            second: Annotated[str, Arg()]

        class _M1(Module):
            id = "bad_arg_ord"

            @task(cli="run")
            def run_it(self, req: _DtoOptBeforeReq, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_dup_marker() -> None:
        @dataclass(frozen=True, slots=True)
        class _DtoDupMarker:
            x: Annotated[str, Arg(), Option()]

        class _M2(Module):
            id = "bad_dup_mk"

            @task(cli="run")
            def run_it(self, req: _DtoDupMarker, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_fixed_tuple() -> None:
        @dataclass(frozen=True, slots=True)
        class _DtoFixedTup:
            pair: Annotated[tuple[int, str], Option()]

        class _M3(Module):
            id = "bad_fix_tup"

            @task(cli="run")
            def run_it(self, req: _DtoFixedTup, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_nested_seq() -> None:
        @dataclass(frozen=True, slots=True)
        class _DtoNestedSeq:
            matrix: Annotated[list[list[int]], Option()]

        class _M4(Module):
            id = "bad_nest_seq"

            @task(cli="run")
            def run_it(self, req: _DtoNestedSeq, ctx: TaskContext) -> None:
                _ = (req, ctx)

    def _bad_literal_true_neg_collision() -> None:
        @dataclass(frozen=True, slots=True)
        class _DtoLitTrueNeg:
            force: Annotated[Literal[True], Option()] = True
            no_force: Annotated[str, Option()] = ""

        class _M5(Module):
            id = "bad_lit_neg"

            @task(cli="run")
            def run_it(self, req: _DtoLitTrueNeg, ctx: TaskContext) -> None:
                _ = (req, ctx)

    for fn_bad_cli in (_bad_opt_before_req_arg, _bad_dup_marker, _bad_fixed_tuple, _bad_nested_seq, _bad_literal_true_neg_collision):
        try:
            fn_bad_cli()
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError in {fn_bad_cli.__name__}")


class _SharedWriterGroup(TaskGroup):
    def on_init(self, env: ModuleEnv) -> None:
        _ = env
        owner = self.parent_module
        check(isinstance(owner, _SharedParentModule))
        if isinstance(owner, _SharedParentModule):
            owner.append_trace("writer:init")

    def on_close(self) -> None:
        owner = self.parent_module
        if isinstance(owner, _SharedParentModule):
            owner.append_trace("writer:close")

    @task("shared write")
    def write_note(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        owner = self.parent_module
        check(isinstance(owner, _SharedParentModule))
        if not isinstance(owner, _SharedParentModule):
            raise RuntimeError("missing parent_module")
        owner.append_trace(f"write:{req.tag}")
        sub = ctx.call("shparent.read_trace", {}, output_type=_EchoOut)
        check(sub.ok and sub.value is not None)
        sub_txt = sub.value.text if sub.value is not None else ""
        return _EchoOut(text=f"{owner.shared_label}:{req.tag}|{sub_txt}")


class _SharedReaderGroup(TaskGroup):
    def on_warmup(self) -> None:
        owner = self.parent_module
        if isinstance(owner, _SharedParentModule):
            owner.append_trace("reader:warmup")

    @task("shared read")
    def read_trace(self, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        owner = self.parent_module
        check(isinstance(owner, _SharedParentModule))
        if not isinstance(owner, _SharedParentModule):
            raise RuntimeError("missing parent_module")
        return _EchoOut(text=",".join(owner.trace_snapshot()))


class _SharedParentModule(Module):
    id = "shparent"
    groups = (_SharedWriterGroup, _SharedReaderGroup)

    def __init__(self, label: str = "init") -> None:
        self._label = label
        self._trace: list[str] = []

    @property
    def shared_label(self) -> str:
        return self._label

    def append_trace(self, entry: str) -> None:
        self._trace.append(entry)

    def trace_snapshot(self) -> tuple[str, ...]:
        return tuple(self._trace)

    def on_init(self, env: ModuleEnv) -> None:
        _ = env
        self._label = "ready"
        self.append_trace("parent:init")

    def on_close(self) -> None:
        self.append_trace("parent:close")


def _verify_taskgroup_parent_module_and_new_contracts(tmp_root: Path) -> None:
    standalone_grp = _SharedWriterGroup()
    check(standalone_grp.parent_module is None, "Standalone TaskGroup() must keep parent_module=None")

    ws_shared_p = tmp_root / "ws_sdk_shared_parent"
    ws_shared_p.mkdir(parents=True, exist_ok=True)
    parent_mod = _SharedParentModule()
    with YscbClient.local(HostPath(ws_shared_p), parent_mod) as client:
        w_out = client.call("shparent.write_note", _EchoIn(tag="alpha"), output_type=_EchoOut)
        check(
            w_out.ok and w_out.value == _EchoOut(text="ready:alpha|parent:init,writer:init,write:alpha"),
            f"Expected sibling TaskGroup to read shared parent state in same turn: {w_out}",
        )
    check(
        parent_mod.trace_snapshot() == ("parent:init", "writer:init", "write:alpha", "writer:close", "parent:close"),
        f"Unexpected shared parent lifecycle trace: {parent_mod.trace_snapshot()}",
    )

    check(SPACE_UPDATED_EVENT_ID == EventId("core.space_updated"))
    check(SPACE_REGISTRY_CHANGED_EVENT_ID == EventId("core.space_registry_changed"))
    check(SPACE_UPDATED_EVENT.event_id == SPACE_UPDATED_EVENT_ID and SPACE_UPDATED_EVENT.payload_type is SpaceUpdatedEventPayload)
    check(SPACE_REGISTRY_CHANGED_EVENT.event_id == SPACE_REGISTRY_CHANGED_EVENT_ID and SPACE_REGISTRY_CHANGED_EVENT.payload_type is SpaceUpdatedEventPayload)
    check(CONFIG_CHANGED_EVENT.event_id == CONFIG_CHANGED_EVENT_ID and CONFIG_CHANGED_EVENT.payload_type is ConfigChangedEventPayload)
    check(MODULE_INSTALLED_EVENT.event_id == MODULE_INSTALLED_EVENT_ID and MODULE_INSTALLED_EVENT.payload_type is ModuleLifecycleEventPayload)
    check(
        MODULE_REMOVING_EVENT.event_id == MODULE_REMOVING_EVENT_ID
        and MODULE_REMOVING_EVENT.payload_type is ModuleLifecycleEventPayload
        and MODULE_REMOVING_EVENT.ordering == EventOrdering.ORDERED
    )
    check(WORKSPACE_RELOADED_EVENT.event_id == WORKSPACE_RELOADED_EVENT_ID and WORKSPACE_RELOADED_EVENT.payload_type is Empty)
    check(WORKSPACE_RELOADED_EVENT_ID == EventId("core.workspace_reloaded"))
    check(MODULE_INSTALLED_EVENT_ID == EventId("core.module_installed"))
    check(MODULE_REMOVING_EVENT_ID == EventId("core.module_removing"))
    check(CONFIG_CHANGED_EVENT_ID == EventId("core.config_changed"))
    check(ClientRoutingPolicy.AUTO_SPAWN.value == "auto_spawn")
    check(ExecutionPriority.FOREGROUND.value == "foreground")

    ack_ok = SpaceAckCursorInput(
        space="  core/workspace  ",
        consumer="  ast_idx  ",
        from_gen=0,
        to_gen=3,
        config_hash="cfg_abc",
        merkle_root="mrk_123",
    )
    check(ack_ok.space == "core/workspace" and ack_ok.consumer == "ast_idx" and ack_ok.from_gen == 0 and ack_ok.to_gen == 3)
    ack_same_gen = SpaceAckCursorInput(
        space="core/workspace",
        consumer="ast_idx",
        from_gen=4,
        to_gen=4,
        config_hash="",
        merkle_root="",
    )
    check(ack_same_gen.from_gen == 4 and ack_same_gen.to_gen == 4)
    for bad_ack_fn in (
        lambda: SpaceAckCursorInput(space="not-a-space", consumer="c", from_gen=0, to_gen=1, config_hash="", merkle_root=""),
        lambda: SpaceAckCursorInput(space="core/workspace", consumer="   ", from_gen=0, to_gen=1, config_hash="", merkle_root=""),
        lambda: SpaceAckCursorInput(space="core/workspace", consumer="c", from_gen=-1, to_gen=1, config_hash="", merkle_root=""),
        lambda: SpaceAckCursorInput(space="core/workspace", consumer="c", from_gen=5, to_gen=4, config_hash="", merkle_root=""),
        lambda: SpaceAckCursorInput(space="core/workspace", consumer="c", from_gen=True, to_gen=2, config_hash="", merkle_root=""),
    ):
        assert_raises_val_error(bad_ack_fn)

    dyn_in = SetDynamicSpaceInput(
        owner=ModuleId("core"),
        name="tmp_sp",
        spec=SpaceSpec(space_id=SpaceId("core", "tmp_sp"), entries=(SemanticUri("project", ""),)),
    )
    clr_in = ClearDynamicSpaceInput(owner=ModuleId("core"), name="tmp_sp")
    scan_in = SpaceScanInput(space_id="core/workspace", force=True)
    check(dyn_in.name == "tmp_sp" and clr_in.name == "tmp_sp" and scan_in.space_id == "core/workspace" and scan_in.force)


class _ProfilerChildGroup(TaskGroup):
    def __init__(self) -> None:
        self.init_span_path: str = ""

    def on_init(self, env: ModuleEnv) -> None:
        prof: Profiler = env.profiler
        check(callable(prof.scope) and callable(prof.scope_relative) and callable(prof.snapshot))
        with prof.scope_relative("GroupInit"):
            self.init_span_path = prof.current_span_path()

    @task("prof group_work")
    def group_work(self, ctx: TaskContext) -> _EchoOut:
        prof: Profiler = ctx.profiler
        check(callable(prof.scope) and callable(prof.merge_subtree) and callable(prof.current_span_path))
        with prof.scope("GroupWork/Inner"):
            cur_path = prof.current_span_path()
        snap = prof.snapshot()
        rendered = render_profiler_tree(snap)
        check("GroupWork" in rendered and "Inner" in rendered, f"Expected profiler tree output: {rendered}")
        return _EchoOut(text=f"{self.init_span_path}|{cur_path}")


class _ProfilerShowcaseModule(Module):
    id: ClassVar[str] = "profmod"
    groups: ClassVar[tuple[type[TaskGroup], ...]] = (_ProfilerChildGroup,)

    def __init__(self) -> None:
        self.env_init_seen: bool = False

    def on_init(self, env: ModuleEnv) -> None:
        prof: Profiler = env.profiler
        check(callable(prof.scope))
        with prof.scope("ModInit"):
            self.env_init_seen = True

    @task("prof work")
    def work(self, ctx: TaskContext) -> _EchoOut:
        with ctx.profiler.scope("WorkRoot"):
            with ctx.profiler.scope_relative("SubStep"):
                span_path = ctx.profiler.current_span_path()
        snap = ctx.profiler.snapshot()
        check(isinstance(snap, ProfilerNodeSnapshot))
        check(any(ch.name == "WorkRoot" for ch in snap.children), f"Missing WorkRoot in {snap}")
        return _EchoOut(text=span_path)


def _verify_sdk_profiler_contracts(tmp_root: Path) -> None:
    null_p: Profiler = NullProfiler()
    check(callable(null_p.scope) and callable(null_p.snapshot))
    with null_p.scope("Noop"):
        check(null_p.current_span_path() == "")
    sess = ProfilerSession(root_name="sdk_unit")
    with sess.scope("StageA"):
        with sess.scope_relative("Step1"):
            check(sess.current_span_path() == "StageA/Step1")
    tree_txt = render_profiler_tree(sess.snapshot())
    check("sdk_unit" in tree_txt and "StageA" in tree_txt and "Step1" in tree_txt)

    ws_prof = tmp_root / "ws_sdk_profiler"
    ws_prof.mkdir(parents=True, exist_ok=True)
    mod = _ProfilerShowcaseModule()
    with YscbClient.local(HostPath(ws_prof), mod) as client:
        out_mod = client.call("profmod.work", output_type=_EchoOut)
        check(out_mod.ok and out_mod.value == _EchoOut(text="WorkRoot/SubStep"), f"Unexpected mod profiler output: {out_mod}")
        check(mod.env_init_seen, "Expected Module.on_init to receive env.profiler")
        out_grp = client.call("profmod.group_work", output_type=_EchoOut)
        check(
            out_grp.ok and out_grp.value is not None and out_grp.value.text.endswith("|GroupWork/Inner"),
            f"Unexpected group profiler output: {out_grp}",
        )


class _TypedParentModule(Module):
    id: ClassVar[str] = "typedp"

    def __init__(self) -> None:
        self.shared_label: str = "init_pending"

    def on_init(self, env: ModuleEnv) -> None:
        _ = env
        self.shared_label = "parent_ready"


class _TypedChildGroup(TaskGroup[_TypedParentModule]):
    @task
    def read_typed_parent(self, ctx: TaskContext) -> _EchoOut:
        check(self.parent_module is self.module)
        check(ctx.module_id == ModuleId("typedp"))
        return _EchoOut(text=f"{self.module.shared_label}:{ctx.module_id.value}")


class _TypedHostModule(_TypedParentModule):
    id: ClassVar[str] = "typedp"
    groups: ClassVar[tuple[type[TaskGroup[Module]], ...]] = (_TypedChildGroup,)


class _ErgonomicsProbeModule(Module):
    id: ClassVar[str] = "ergo"

    @task
    def ping_empty(self, ctx: TaskContext) -> _EchoOut:
        return _EchoOut(text=f"pong:{ctx.module_id.value}")

    @task
    def echo_req(self, req: _EchoIn, ctx: TaskContext) -> _EchoOut:
        _ = ctx
        return _EchoOut(text=f"echo:{req.tag}")

    @task
    def call_via_refs(self, ctx: TaskContext) -> _EchoOut:
        empty_ref = TaskRef("ergo.ping_empty", Empty, _EchoOut)
        echo_ref = TaskRef("ergo.echo_req", _EchoIn, _EchoOut)
        r_empty = ctx.call(empty_ref)
        r_echo = ctx.call(echo_ref, _EchoIn(tag="typed_ok"))
        r_wrong = ctx.call(echo_ref, Empty())
        r_missing = ctx.call(echo_ref)
        r_conflict = ctx.call(echo_ref, _EchoIn(tag="x"), output_type=Empty)
        check(r_empty.ok and r_empty.value == _EchoOut(text="pong:ergo"), f"TaskRef Empty call failed: {r_empty}")
        check(r_echo.ok and r_echo.value == _EchoOut(text="echo:typed_ok"), f"TaskRef typed call failed: {r_echo}")
        check(
            not r_wrong.ok and r_wrong.error is not None and r_wrong.error.code == ErrorCode.CODEC_VALIDATION_FAILED,
            f"Wrong input_type must fail validation: {r_wrong}",
        )
        check(
            not r_missing.ok and r_missing.error is not None and r_missing.error.code == ErrorCode.CODEC_VALIDATION_FAILED,
            f"Missing non-Empty input must fail validation: {r_missing}",
        )
        check(
            not r_conflict.ok and r_conflict.error is not None and r_conflict.error.code == ErrorCode.CODEC_VALIDATION_FAILED,
            f"Conflicting output_type must fail validation: {r_conflict}",
        )
        return _EchoOut(text=f"{r_empty.value.text}|{r_echo.value.text}")


def _verify_sdk_ergonomics_taskref_and_group(tmp_root: Path) -> None:
    unbound = _TypedChildGroup()
    check(unbound.parent_module is None, "Unbound TaskGroup.parent_module must be None")
    raised_rt = False
    try:
        _ = unbound.module
    except RuntimeError:
        raised_rt = True
    check(raised_rt, "Unbound TaskGroup.module must raise RuntimeError")

    for bad_ref_fn in (
        lambda: TaskRef("no_dot", Empty, _EchoOut),
        lambda: TaskRef("ergo.ping", type(None), _EchoOut),
        lambda: TaskRef("ergo.ping", Empty, type(None)),
        lambda: TaskRef("ergo.ping", cast(type[object], 123), _EchoOut),
    ):
        assert_raises_val_error(bad_ref_fn)

    ev_err_msg = ""
    try:
        class _BadNoMapperMod(Module):
            id: ClassVar[str] = "badnomap"

            @on_event(SPACE_UPDATED_EVENT)
            def on_ev(self, req: _EchoIn, ctx: TaskContext) -> None:
                _ = (req, ctx)
    except ValueError as exc:
        ev_err_msg = str(exc)
    check("mapper=" in ev_err_msg, f"Expected actionable mapper= hint in @on_event error: {ev_err_msg!r}")

    ws_ergo = tmp_root / "ws_sdk_ergonomics"
    ws_ergo.mkdir(parents=True, exist_ok=True)
    ergo_mod = _ErgonomicsProbeModule()
    with YscbClient.local(HostPath(ws_ergo), _TypedHostModule(), ergo_mod) as client:
        tp_out = client.call("typedp.read_typed_parent", output_type=_EchoOut)
        check(tp_out.ok and tp_out.value == _EchoOut(text="parent_ready:typedp"), f"Typed TaskGroup failed: {tp_out}")

        empty_ref = TaskRef("ergo.ping_empty", Empty, _EchoOut)
        echo_ref = TaskRef("ergo.echo_req", _EchoIn, _EchoOut)
        c_empty = client.call(empty_ref)
        c_echo = client.call(echo_ref, _EchoIn(tag="cli_ref"))
        c_bad = client.call(echo_ref, Empty())
        check(c_empty.ok and c_empty.value == _EchoOut(text="pong:ergo"), f"YscbClient TaskRef Empty failed: {c_empty}")
        check(c_echo.ok and c_echo.value == _EchoOut(text="echo:cli_ref"), f"YscbClient TaskRef typed failed: {c_echo}")
        check(
            not c_bad.ok and c_bad.error is not None and c_bad.error.code == ErrorCode.CODEC_VALIDATION_FAILED,
            f"YscbClient TaskRef wrong input must fail: {c_bad}",
        )

        ref_e2e = client.call("ergo.call_via_refs", output_type=_EchoOut)
        check(ref_e2e.ok and ref_e2e.value == _EchoOut(text="pong:ergo|echo:typed_ok"), f"ctx.call TaskRef failed: {ref_e2e}")


def _verify_secret_field_and_presentation_ssot() -> None:
    check(sdk.HumanRenderable is rt_mod.HumanRenderable)
    check(sdk.ExitCodeProvider is rt_mod.ExitCodeProvider)
    check(sdk_adv.format_output is rt_mod.format_output)

    @dataclass(frozen=True, slots=True)
    class _SecretCfgDto:
        endpoint: str = "https://api.example.test"
        api_token: str = secret_field(default="", metadata={"hint": "Bearer token"})
        extra_keys: tuple[str, ...] = secret_field(default_factory=tuple)

    @dataclass(frozen=True, slots=True)
    class _RequiredSecretDto:
        passphrase: str = secret_field()

    cfg = _SecretCfgDto(api_token="super-secret-value", extra_keys=("k1",))
    check(cfg.api_token == "super-secret-value" and cfg.extra_keys == ("k1",))
    check("super-secret-value" not in repr(cfg) and "k1" not in repr(cfg), f"secret_field leaked in repr: {repr(cfg)}")
    req_cfg = _RequiredSecretDto(passphrase="top-secret")
    check(req_cfg.passphrase == "top-secret" and "top-secret" not in repr(req_cfg))

    f_map = {f.name: f for f in _SecretCfgDto.__dataclass_fields__.values()}
    check(f_map["api_token"].metadata.get(SECRET_FIELD_METADATA_KEY) is True)
    check(f_map["api_token"].metadata.get("hint") == "Bearer token")
    check(f_map["extra_keys"].metadata.get(SECRET_FIELD_METADATA_KEY) is True)

    exported = SchemaExporter.export(_SecretCfgDto)
    props = exported["properties"]
    check(isinstance(props, dict))
    check(props["api_token"].get("writeOnly") is True and props["api_token"].get("x-yscb-secret") is True)
    check(props["extra_keys"].get("writeOnly") is True and props["extra_keys"].get("x-yscb-secret") is True)
    check("writeOnly" not in props["endpoint"] and "x-yscb-secret" not in props["endpoint"])

    assert_raises_val_error(lambda: secret_field(default="a", default_factory=lambda: "b"))
    assert_raises_val_error(lambda: secret_field(default_factory="not_callable"))
    assert_raises_val_error(lambda: secret_field(repr=cast(bool, "no")))
    assert_raises_val_error(lambda: secret_field(metadata=cast(object, ["bad"])))


def _verify_standalone_module_env_context_lifo(tmp_root: Path) -> None:
    ws_dir = tmp_root / "standalone_env_lifo_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    ws_hp = HostPath(ws_dir)
    close_order: list[str] = []
    with ModuleEnv(ws_hp) as env:
        check(env.module_id == ModuleId("standalone"), f"Expected standalone ModuleId, got {env.module_id}")
        env.register_closer(lambda: close_order.append("first_registered"))
        db = env.open_database(
            "state",
            migrations=(SchemaMigration(1, "init_items", ("CREATE TABLE items (k TEXT PRIMARY KEY)",)),),
        )
        with db.write_transaction() as tx:
            tx.execute("INSERT INTO items (k) VALUES (?)", ("alpha",))
        vault = env.open_blob_vault("blobs")
        digest = vault.put_content_addressed(b"standalone-blob-payload")
        check(vault.get_bytes(digest) == b"standalone-blob-payload")
        env.register_closer(lambda: close_order.append("last_registered"))
    check(close_order == ["last_registered", "first_registered"], f"Expected LIFO closer order, got {close_order}")
    closed_raised = False
    try:
        with db.read_snapshot() as snap:
            _ = snap.query_all("SELECT k FROM items")
    except YscbError:
        closed_raised = True
    check(closed_raised, "Expected closed ModuleDatabase to reject query_all")

    ws_ext_local = tmp_root / "sdk_local_ext_points_ws"
    (ws_ext_local / "config" / "w12mod").mkdir(parents=True, exist_ok=True)
    (ws_ext_local / "config" / "w12mod" / "contribute.json").write_text(
        json.dumps({"items": [{"tag": "k1", "weight": 7}, {"tag": "k2", "weight": 9}]}),
        encoding="utf-8",
    )
    with YscbClient.local(HostPath(ws_ext_local), _Wave12StorageAndMigrateModule()) as ext_client:
        ext_out = ext_client.call("w12mod.query_state", output_type=_EchoOut)
        check(
            ext_out.ok and ext_out.value == _EchoOut(text="hello|5|2|w12mod:hello_key|cached|vault-ok"),
            f"Expected YscbClient.local to aggregate 2 project-contributed items, got {ext_out}",
        )


def _verify_bare_task_overload_and_concurrent_core_bind(tmp_root: Path) -> None:
    class _BareDecMod(Module):
        id = "baredec"

        @task
        def ping(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "bare-ok"

    ws_b = tmp_root / "sdk_bare_and_conc_ws"
    (ws_b / ".yscb").mkdir(parents=True, exist_ok=True)
    (ws_b / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "./releases", "installed_modules": {}}),
        encoding="utf-8",
    )
    with YscbClient.local(HostPath(ws_b / ".yscb"), _BareDecMod()) as cli_bare:
        b_res = cli_bare.call("baredec.ping")
        check(b_res.ok and b_res.value == "bare-ok", f"Bare @task execution failed: {b_res}")

    src_root = str(CORE_SRC_ROOT)
    sub_code = "\n".join(
        (
            "import sys, threading",
            "from core.foundation import HostPath",
            "from core.surface.sdk import Module, TaskContext, task",
            "from core.surface.sdk.advanced import YscbClient",
            "entered = threading.Event()",
            "release = threading.Event()",
            "class SlowMod(Module):",
            "    id = 'slowmod'",
            "    @task",
            "    def hold(self, ctx: TaskContext) -> str:",
            "        _ = (self, ctx)",
            "        entered.set()",
            "        release.wait(timeout=5.0)",
            "        return 'released'",
            "ws_root = HostPath(sys.argv[1])",
            "with YscbClient.local(ws_root, SlowMod()) as cli:",
            "    bg_ok = []",
            "    th = threading.Thread(target=lambda: bg_ok.append(cli.call('slowmod.hold').value), daemon=True)",
            "    th.start()",
            "    if not entered.wait(timeout=5.0): raise RuntimeError('timeout')",
            "    import core.surface.bootstrap  # late import while slowmod.hold is in-flight",
            "    _ = core.surface.bootstrap",
            "    st = cli.call('core.status', force_cold=True)",
            "    release.set()",
            "    th.join(timeout=5.0)",
            "    if not (st.ok and bg_ok == ['released']): raise RuntimeError(f'{st} / {bg_ok}')",
        )
    )
    cp = subprocess.run(
        [sys.executable, "-B", "-W", "error::ResourceWarning", "-c", sub_code, str(ws_b / ".yscb")],
        env={**os.environ, "PYTHONPATH": src_root, "YSCB_TEST_SANDBOX": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20.0,
        check=False,
    )
    check(cp.returncode == 0, f"Late-import concurrent core.status race failed: rc={cp.returncode} err={cp.stderr!r}")



def _verify_business_module_host_surface_reentry_guard(tmp_root: Path) -> None:
    ws = HostPath(tmp_root / "sdk_reentry_guard_ws")
    ws.path.mkdir(parents=True, exist_ok=True)
    _ = ws

    # Verify >64 extract_global_flags calls do not evict raw argv from WeakKeyDictionary
    builtin_idx = WorkspaceKernelFactory.builtin_cli_indices()
    held_flags = [extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"]) for _ in range(80)]
    first_resolved = resolve_cli_invocation(held_flags[0], builtin_idx)
    check(
        first_resolved.normalized_input.get("pattern") == "--json",
        f"GlobalCliFlags WeakKeyDictionary lost raw argv after >64 allocations: {first_resolved}",
    )

    # Verify @task and InMemoryModule.add_task reject async coroutine handlers eagerly at declaration time
    async_dec_caught = False
    try:
        async def _bad_async_task(_self: object, _ctx: TaskContext) -> str:
            return "nope"

        _ = task(_bad_async_task)
    except ValueError:
        async_dec_caught = True
    check(async_dec_caught, "@task failed to reject async coroutine function at decoration time")

    async_inmem_caught = False
    try:
        async def _bad_inmem_async(_ctx: TaskContext) -> str:
            return "nope"

        im_async = InMemoryModule("bad_async_mod")
        _ = im_async.add_task("go", _bad_inmem_async)
    except ValueError:
        async_inmem_caught = True
    check(async_inmem_caught, "InMemoryModule.add_task failed to reject async handler at registration time")

    # Verify YscbClient.local supports cross-workspace ctx.call(..., target_workspace=...) cleanly
    xws_caller = tmp_root / "sdk_xws_caller"
    xws_target = tmp_root / "sdk_xws_target"
    (xws_caller / ".yscb" / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (xws_target / ".yscb" / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (xws_caller / ".yscb" / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (xws_target / ".yscb" / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (xws_caller / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "default_provider": "https://example.invalid/pkgs", "installed_modules": {}}), encoding="utf-8")
    (xws_target / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "default_provider": "https://example.invalid/pkgs", "installed_modules": {}}), encoding="utf-8")

    class _CrossWsBridgeMod(Module):
        id = "xwsbridge"

        @task
        def ping_remote(self, ctx: TaskContext) -> str:
            _ = self
            remote_out = ctx.call(
                "core.space.list",
                {},
                target_workspace=HostPath(xws_target / ".yscb"),
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            if not remote_out.ok:
                return f"err:{remote_out.error.code.value if remote_out.error else 'unknown'}"
            return "remote_ok"

    uninit_peer_dir = tmp_root / "sdk_uninit_peer_dir"
    uninit_peer_dir.mkdir(parents=True, exist_ok=True)

    class _UninitPeerCallerMod(Module):
        id = "uninitbridge"

        @task
        def probe_uninit(self, ctx: TaskContext) -> str:
            _ = self
            res_u = ctx.call(
                "core.status",
                {},
                target_workspace=HostPath(uninit_peer_dir),
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            return res_u.error.code.value if res_u.error is not None else "unexpected_ok"

    with sdk_adv.YscbClient.local(HostPath(xws_caller / ".yscb"), _CrossWsBridgeMod(), _UninitPeerCallerMod()) as xws_cli:
        xws_res = xws_cli.call("xwsbridge.ping_remote", force_cold=True)
        check(
            xws_res.ok and xws_res.value == "remote_ok",
            f"YscbClient.local cross-workspace ctx.call failed: {xws_res}",
        )
        uninit_res = xws_cli.call("uninitbridge.probe_uninit", force_cold=True)
        check(
            uninit_res.ok
            and uninit_res.value == ErrorCode.ACCESS_DENIED.value
            and not (uninit_peer_dir / ".cache").exists(),
            f"Cross-workspace SDK call to uninitialized dir must fail with ACCESS_DENIED without creating .cache: {uninit_res}",
        )

    imm_flags = extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"])
    hash_before = hash(imm_flags)
    _ = resolve_cli_invocation(imm_flags, WorkspaceKernelFactory.builtin_cli_indices())
    check(hash(imm_flags) == hash_before, "GlobalCliFlags hash must remain immutable across resolve_cli_invocation")

    # Verify YscbClient co-located Tier-1 group merges PEP 503 base + extras and shares deterministic unready group sentinel
    t1_grp_ws = tmp_root / "sdk_t1_colocated_ws"
    t1_grp_yscb = t1_grp_ws / ".yscb"
    (t1_grp_yscb / ".modules" / "grp_a").mkdir(parents=True, exist_ok=True)
    (t1_grp_yscb / ".modules" / "grp_b").mkdir(parents=True, exist_ok=True)
    (t1_grp_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": "https://example.invalid",
                "installed_modules": {
                    "grp_a": {"version": "1.0.0.0", "installed_at": "2026-12-03T00:00:00Z", "provider": "local"},
                    "grp_b": {"version": "1.0.0.0", "installed_at": "2026-12-03T00:00:00Z", "provider": "local"},
                },
            }
        ),
        encoding="utf-8",
    )
    (t1_grp_yscb / ".modules" / "grp_a" / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "id": "grp_a",
                "version": "1.0.0.0",
                "description": "a",
                "venv_group": "shared_sdk_grp",
                "pip_dependencies": {"demo_pkg": ">=1.0"},
            }
        ),
        encoding="utf-8",
    )
    (t1_grp_yscb / ".modules" / "grp_b" / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "id": "grp_b",
                "version": "1.0.0.0",
                "description": "b",
                "venv_group": "shared_sdk_grp",
                "pip_dependencies": {"demo-pkg[cli,http]": "<2.0"},
            }
        ),
        encoding="utf-8",
    )
    for g_mod in ("grp_a", "grp_b"):
        (t1_grp_yscb / ".modules" / g_mod / "module_entry.py").write_text(
            f"from core.surface.sdk import Module\nclass M(Module):\n    id = {g_mod!r}\n",
            encoding="utf-8",
        )
    # Opening YscbClient and WorkspaceKernel with unbuilt shared venv_group must succeed without conflicting venv_python
    with sdk_adv.YscbClient.local(HostPath(t1_grp_yscb)) as t1_unready_cli:
        st_unready = t1_unready_cli.call("core.status", force_cold=True)
        check(st_unready.ok, f"Co-located unbuilt Tier-1 group failed core.status in YscbClient: {st_unready}")

    # Verify static '-y'/'--yes' reservation, @on_migrate signature enforcement, and core.contributes.check caller isolation
    for bad_yes_kw in ({"short": "-y"}, {"long_name": "yes"}):
        caught_yes = False
        try:
            _ = Option(**bad_yes_kw)
        except (YscbError, ValueError):
            caught_yes = True
        check(caught_yes, f"Static reserved confirmation flag {bad_yes_kw} was not rejected by Option")

    caught_rev_mig = False
    try:
        class _BadRevMigrateMod(Module):
            id = "badrevmig"

            @on_migrate
            def handle_mig(self, ctx: TaskContext, req: MigrationRequest) -> None:
                _ = (self, ctx, req)
        _ = _BadRevMigrateMod().to_yscb_module()
    except (YscbError, TypeError, ValueError):
        caught_rev_mig = True
    check(caught_rev_mig, "Reversed @on_migrate(self, ctx, req) signature must be rejected")

    class _SnooperMod(Module):
        id = "snooper"

        @task(name="probe_check")
        def probe_check(self, ctx: TaskContext) -> str:
            out = ctx.call("core.contributes.check", {"strict": True})
            return out.error.code.value if not out.ok and out.error is not None else "allowed"

    with sdk_adv.YscbClient.local(HostPath(t1_grp_yscb), _SnooperMod()) as snoop_cli:
        top_chk = snoop_cli.call("core.contributes.check", {"strict": False}, force_cold=True)
        mod_chk = snoop_cli.call("snooper.probe_check", {}, output_type=str, force_cold=True)
        check(
            top_chk.ok and mod_chk.ok and mod_chk.value == ErrorCode.ACCESS_DENIED.value,
            f"Expected top-level contributes.check allowed and sibling module denied: top={top_chk}, mod={mod_chk}",
        )

    # Verify @on_event(background_only=...) contract propagation, CLI index/client JSON round-trip, and negative bool validation
    bg_ev_meta = define_event("bgdemo.changed", Empty)

    class _BgSubMod(Module):
        id = "bgdemo"

        @on_event(bg_ev_meta, background_only=True)
        def on_bg_changed(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @on_event(bg_ev_meta)
        def on_sync_changed(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    bg_ymod = _BgSubMod().to_yscb_module()
    bg_routes = {t.task_id.value: t.route_spec for t in bg_ymod.tasks()}
    check(
        bg_routes["bgdemo.on_bg_changed"].subscriptions[0].background_only is True
        and bg_routes["bgdemo.on_sync_changed"].subscriptions[0].background_only is False,
        f"background_only not preserved in TaskRouteSpec: {bg_routes}",
    )
    compiled_idx = compile_tasks_index(_BgSubMod)
    idx_doc = compiled_idx.to_json_dict()
    reloaded_idx = type(compiled_idx).from_json_dict(idx_doc)
    reloaded_routes = {t.task_id.value: t.to_route_spec() for t in reloaded_idx.tasks}
    check(
        reloaded_routes["bgdemo.on_bg_changed"].subscriptions[0].background_only is True
        and reloaded_routes["bgdemo.on_sync_changed"].subscriptions[0].background_only is False,
        f"CliSubscriptionSpec round-trip failed: {reloaded_routes}",
    )
    # Legacy JSON without background_only key defaults to False; explicit background_only=True survives YscbClient disk index loading
    legacy_cli_sub = CliSubscriptionSpec.from_json_dict({"event_id": "bgdemo.changed", "payload_filter": None})
    check(legacy_cli_sub.background_only is False, f"Legacy CliSubscriptionSpec default mismatch: {legacy_cli_sub}")
    idx_ws = tmp_root / "bg_idx_client_ws"
    idx_yscb = idx_ws / ".yscb"
    (idx_yscb / ".modules" / "bgdisk").mkdir(parents=True, exist_ok=True)
    (idx_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (idx_ws / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "", "installed_modules": {"bgdisk": {"version": "1.0.0.0"}}}),
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "bgdisk", "version": "1.0.0.0", "description": "bgdisk"}),
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "module_entry.py").write_text(
        "from core.surface.sdk import Empty, Module, TaskContext, define_event, on_event, task\n"
        "EV = define_event('bgdisk.ev', Empty)\n"
        "class M(Module):\n"
        "    id = 'bgdisk'\n"
        "    @task(name='fire')\n"
        "    def fire(self, ctx: TaskContext) -> str:\n"
        "        ctx.emit(EV, Empty())\n"
        "        return 'ok'\n"
        "    @on_event(EV, background_only=True)\n"
        "    def on_bg(self, ctx: TaskContext) -> None:\n"
        "        _ = (self, ctx)\n",
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "bgdisk",
                "tasks": [
                    {"task_id": "bgdisk.fire", "command_path": ["fire"], "exposure": "sdk_only", "security_tier": "safe", "dispatch_mode": "hybrid"},
                    {
                        "task_id": "bgdisk.on_bg",
                        "command_path": [],
                        "exposure": "internal_trigger",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                        "subscriptions": [{"event_id": "bgdisk.ev", "payload_filter": None, "background_only": True}],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    with sdk_adv.YscbClient.local(HostPath(idx_yscb)) as bgdisk_cli:
        bgdisk_out = bgdisk_cli.call("bgdisk.fire", {}, output_type=str, force_cold=True)
        check(
            bgdisk_out.ok
            and bgdisk_out.value == "ok"
            and any(d.code == ErrorCode.DAEMON_UNAVAILABLE and d.source_task == "bgdisk.on_bg" for d in bgdisk_out.event_diagnostics),
            f"YscbClient disk tasks.index.json background_only=True not honored in cold mode: {bgdisk_out}",
        )
    for bad_bg in (1, 0, "true", None):
        for fn_label, fn_call in (
            ("on_event", lambda b=bad_bg: on_event(bg_ev_meta, background_only=b)),
            ("EventSubscriptionSpec", lambda b=bad_bg: EventSubscriptionSpec(bg_ev_meta, lambda batch: Empty(), background_only=b)),
            ("SubscriptionRouteSpec", lambda b=bad_bg: SubscriptionRouteSpec(bg_ev_meta.event_id, background_only=b)),
            ("CliSubscriptionSpec", lambda b=bad_bg: CliSubscriptionSpec(bg_ev_meta.event_id, background_only=b)),
            ("CliSubscriptionSpec.from_json_dict", lambda b=bad_bg: CliSubscriptionSpec.from_json_dict({"event_id": "bgdemo.changed", "background_only": b})),
        ):
            raised_bad = False
            try:
                fn_call()
            except ValueError:
                raised_bad = True
            check(raised_bad, f"{fn_label} accepted non-pure bool background_only={bad_bg!r}")

    # Verify DeferredBackgroundSubscriberBatch folding and negative validation
    lin_a = CausalLineage().advance(bg_ev_meta.event_id, workspace_scope="ws1")
    lin_b = CausalLineage().advance(EventId("bgdemo.other"), workspace_scope="ws1")
    b1 = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 1},), lin_a)
    b2 = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 2},), lin_b)
    merged_b = b1.merge_with(b2)
    check(
        b1.is_unordered is True
        and len(merged_b.payloads) == 2
        and merged_b.payloads[0]["n"] == 1
        and merged_b.payloads[1]["n"] == 2
        and bg_ev_meta.event_id in merged_b.lineage.chain
        and EventId("bgdemo.other") in merged_b.lineage.chain,
        f"DeferredBackgroundSubscriberBatch.merge_with mismatch: {merged_b}",
    )
    b_ord = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.ORDERED, ({"n": 3},), lin_a)
    b_other = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.other_task"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 4},), lin_a)
    for bad_op_label, bad_op in (
        ("ordered_merge", lambda: b_ord.merge_with(b1)),
        ("target_mismatch", lambda: b1.merge_with(b_other)),
        ("empty_payloads", lambda: DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, (), lin_a)),
    ):
        caught_batch = False
        try:
            bad_op()
        except ValueError:
            caught_batch = True
        check(caught_batch, f"DeferredBackgroundSubscriberBatch failed to reject {bad_op_label}")


def _verify_group_summaries_and_help_rendering() -> None:
    check(isinstance(Module.group_summaries, MappingProxyType) and len(Module.group_summaries) == 0)
    check(isinstance(TaskGroup.group_summaries, MappingProxyType) and len(TaskGroup.group_summaries) == 0)
    check(TaskGroup.summary == "")

    class _AutoPrefixGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Auto single-prefix summary"

        @task("alpha run", summary="Run alpha")
        def alpha_run(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("alpha stop", summary="Stop alpha")
        def alpha_stop(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _ExplicitOverrideGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Overridden by group_summaries"
        group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
            {
                "beta": "Group explicit beta",
                "beta sub": "Group nested beta sub",
                "gamma": "Group explicit gamma",
            }
        )

        @task("beta run", summary="Run beta")
        def beta_run(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("beta sub check", summary="Check beta sub")
        def beta_sub_check(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("gamma go", summary="Go gamma")
        def gamma_go(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _MultiPrefixSummaryGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Ambiguous multi-prefix summary"

        @task("delta one", summary="Delta one")
        def delta_one(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("epsilon two", summary="Epsilon two")
        def epsilon_two(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _GroupSummaryDemoMod(Module):
        id: ClassVar[str] = "gsdemo"
        description: ClassVar[str] = "Group summary demo module"
        groups: ClassVar[tuple[type[TaskGroup[Module]], ...]] = (
            _AutoPrefixGroup,
            _ExplicitOverrideGroup,
            _MultiPrefixSummaryGroup,
        )
        group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
            {
                "gamma": "Module override gamma",
                "delta": "Module explicit delta",
            }
        )

    expected_gs = {
        "alpha": "Auto single-prefix summary",
        "beta": "Group explicit beta",
        "beta sub": "Group nested beta sub",
        "gamma": "Module override gamma",
        "delta": "Module explicit delta",
    }
    ymod = _GroupSummaryDemoMod().to_yscb_module()
    compiled_gs = lookup_compiled_module_group_summaries(ymod)
    check(isinstance(compiled_gs, MappingProxyType) and dict(compiled_gs) == expected_gs, f"Compiled group_summaries mismatch: {compiled_gs}")

    idx = compile_tasks_index(_GroupSummaryDemoMod)
    check(isinstance(idx.group_summaries, MappingProxyType) and dict(idx.group_summaries) == expected_gs, f"Index group_summaries mismatch: {idx.group_summaries}")
    check("epsilon" not in idx.group_summaries, "Multi-prefix TaskGroup.summary must not auto-bind to ambiguous prefixes")

    # Compile-time negative validation on invalid group_summaries and TaskGroup.summary
    def _define_bad_group_summary() -> None:
        class _BadGrpSum(TaskGroup[Module]):
            summary = cast(str, 123)

        _ = _BadGrpSum

    def _define_bad_group_map() -> None:
        class _BadGrpMap(TaskGroup[Module]):
            group_summaries = cast(Mapping[str, str], ["alpha"])

        _ = _BadGrpMap

    def _define_bad_mod_map_val() -> None:
        class _BadModMap(Module):
            id = "badgsmod"
            group_summaries = cast(Mapping[str, str], {"alpha": 42})

        _ = _BadModMap

    def _define_bad_mod_blank_key() -> None:
        class _BadModBlank(Module):
            id = "badgsblank"
            group_summaries = MappingProxyType({"   ": "blank"})

        _ = _BadModBlank

    for bad_def in (_define_bad_group_summary, _define_bad_group_map, _define_bad_mod_map_val, _define_bad_mod_blank_key):
        assert_raises_val_error(bad_def)

    # ModuleTasksIndex JSON v2 round-trip, backward compatibility without key, and CONFIG_INVALID rejection
    idx_doc = idx.to_json_dict()
    check(idx_doc["schema_version"] == TASKS_INDEX_SCHEMA_VERSION == 2)
    check(idx_doc.get("group_summaries") == expected_gs, f"Serialized group_summaries mismatch: {idx_doc.get('group_summaries')}")
    rt_idx = ModuleTasksIndex.from_json_dict(idx_doc)
    check(isinstance(rt_idx.group_summaries, MappingProxyType) and dict(rt_idx.group_summaries) == expected_gs)

    legacy_doc = dict(idx_doc)
    legacy_doc.pop("group_summaries", None)
    legacy_idx = ModuleTasksIndex.from_json_dict(legacy_doc)
    check(isinstance(legacy_idx.group_summaries, MappingProxyType) and len(legacy_idx.group_summaries) == 0)
    check("group_summaries" not in legacy_idx.to_json_dict(), "Empty group_summaries should be omitted from serialized JSON")

    none_gs_doc = dict(idx_doc)
    none_gs_doc["group_summaries"] = None
    none_gs_idx = ModuleTasksIndex.from_json_dict(none_gs_doc)
    check(len(none_gs_idx.group_summaries) == 0)

    for bad_gs_payload in (
        ["not", "a", "dict"],
        "not_a_dict",
        123,
        {"alpha": 99},
        {"": "empty_key"},
        {"   ": "blank_key"},
        {"bad\x00key": "ctrl_key"},
    ):
        bad_doc = dict(idx_doc)
        bad_doc["group_summaries"] = bad_gs_payload
        expect_yscb_code(lambda d=bad_doc: ModuleTasksIndex.from_json_dict(d), ErrorCode.CONFIG_INVALID)

    # build_cli_command_tree + HelpRenderer render real group summaries instead of placeholder text
    tree = build_cli_command_tree((*WorkspaceKernelFactory.builtin_cli_indices(), rt_idx))
    root_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(tree)
    root_agent = HelpRenderer(CallerMode.AGENT).render_node(tree)
    check("Command group '" not in root_human and "Command group '" not in root_agent, "Root help must not emit Command group placeholders")
    check("CORE COMMANDS:" in root_human and "MODULE COMMANDS:" in root_human, f"Root human help missing CORE/MODULE sections: {root_human}")
    check(" : " in root_agent and ("=" * 80) not in root_agent, f"Root agent help must remain compact without banner: {root_agent}")

    mod_node = tree.children["gsdemo"]
    mod_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(mod_node)
    mod_agent = HelpRenderer(CallerMode.AGENT).render_node(mod_node)
    for rendered_mod in (mod_human, mod_agent):
        for expected_txt in ("Auto single-prefix summary", "Group explicit beta", "Module override gamma", "Module explicit delta"):
            check(expected_txt in rendered_mod, f"Missing group summary {expected_txt!r} in rendered module help: {rendered_mod}")
        for seg in ("alpha", "beta", "gamma", "delta"):
            check(f"Command group '{seg}'" not in rendered_mod, f"Placeholder leaked for summarized group {seg!r}: {rendered_mod}")
        check("Command group 'epsilon'" in rendered_mod, "Unsummarized group should still fall back cleanly")

    beta_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(mod_node.children["beta"])
    check("Group nested beta sub" in beta_human and "Command group 'sub'" not in beta_human, f"Nested group summary missing: {beta_human}")


def _verify_space_scan_and_diff_deleted_space_path(tmp_root: Path) -> None:
    ws_host = tmp_root / "del_space_ws"
    ws_yscb = ws_host / "yscb"
    ws_yscb.mkdir(parents=True, exist_ok=True)
    (ws_yscb / "config").mkdir(parents=True, exist_ok=True)
    storage_dir = ws_yscb / "storage" / "delprobe"
    storage_dir.mkdir(parents=True, exist_ok=True)
    (storage_dir / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (storage_dir / "gone.py").write_text("y = 2\n", encoding="utf-8")

    class _DelProbeMod(Module):
        id: ClassVar[str] = "delprobe"

        @task(name="setup")
        def setup(self, ctx: TaskContext) -> tuple[str, ...]:
            spec = SpaceSpec(
                space_id=SpaceId.parse("delprobe/src"),
                entries=(SemanticUri.parse("storage://delprobe"),),
                include=("*",),
                exclude=(),
                compose=(),
                watch=False,
            )
            ctx.spaces.set_dynamic("src", spec)
            batches = ctx.spaces.scan("delprobe/src", force=True)
            check(len(batches) == 1)
            diff = ctx.spaces.diff("delprobe/src", consumer="delprobe")
            ctx.spaces.ack_cursor(diff, consumer="delprobe")
            return tuple(sorted(p.rel_path for p in diff.added))

        @task(name="after_delete")
        def after_delete(self, ctx: TaskContext) -> tuple[tuple[str, ...], tuple[str, ...]]:
            batches = ctx.spaces.scan("delprobe/src", force=True)
            check(len(batches) == 1)
            diff = ctx.spaces.diff("delprobe/src", consumer="delprobe")
            ctx.spaces.ack_cursor(diff, consumer="delprobe")
            return (
                tuple(sorted(p.rel_path for p in batches[0].deleted)),
                tuple(sorted(p.rel_path for p in diff.deleted)),
            )

    with sdk_adv.YscbClient.local(HostPath(ws_yscb), _DelProbeMod()) as cli:
        r0 = cli.call("delprobe.setup", {}, output_type=tuple[str, ...], force_cold=True)
        check(r0.ok and len(r0.value or ()) == 2, f"Unexpected initial setup: {r0}")
        gone_rel = next(p for p in (r0.value or ()) if p.endswith("gone.py"))
        (storage_dir / "gone.py").unlink()
        r1 = cli.call("delprobe.after_delete", {}, output_type=tuple[tuple[str, ...], tuple[str, ...]], force_cold=True)
        check(r1.ok and r1.value == ((gone_rel,), (gone_rel,)), f"Expected deleted SpacePath in scan & diff: {r1}")


def _verify_a3_a4_union_config_visibility_and_scan(tmp_root: Path) -> None:
    ws_host = tmp_root / "a3_a4_ws"
    ws_yscb = ws_host / ".yscb"
    peer_host = tmp_root / "a3_a4_peer"
    peer_yscb = peer_host / ".yscb"
    for p in (
        ws_host / "src",
        ws_yscb / "config" / "core",
        ws_yscb / "config" / "mod_a",
        ws_yscb / "config" / "mod_b",
        ws_yscb / "config.local" / "mod_a",
        ws_yscb / "config.local" / "mod_c",
        ws_yscb / ".modules" / "mod_a" / "contributes",
        ws_yscb / ".modules" / "mod_b" / "contributes",
        ws_yscb / ".modules" / "mod_c" / "contributes",
        peer_yscb / "config" / "core",
    ):
        p.mkdir(parents=True, exist_ok=True)
    (ws_host / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (ws_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (ws_yscb / "config" / "mod_a" / "rules.json").write_text('{"ok": true}\n', encoding="utf-8")
    (ws_yscb / "config" / "mod_b" / "rules_b.json").write_text('{"ok": true}\n', encoding="utf-8")
    (ws_yscb / "config.local" / "mod_a" / "secret.json").write_text('{"secret": "shh"}\n', encoding="utf-8")
    (ws_yscb / "config.local" / "mod_c" / "secret_c.json").write_text('{"secret": "shh"}\n', encoding="utf-8")
    (peer_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (ws_host / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "installed_modules": {
                    m: {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-12-21T00:00:00Z"}
                    for m in ("mod_a", "mod_b", "mod_c")
                },
            }
        ),
        encoding="utf-8",
    )
    (peer_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
        encoding="utf-8",
    )
    for m_name, spaces_doc in (
        (
            "mod_a",
            {
                "source": {"entries": ["project://src"], "include": ["*.py"]},
                "cfg_pub": {"entries": ["config://mod_a"], "include": ["*.json"]},
                "cfg_priv": {"entries": ["config.local://mod_a"], "include": ["*.json"]},
            },
        ),
        ("mod_b", {"source": {"entries": ["config://mod_b"], "include": ["*.json"]}}),
        ("mod_c", {"secret_mix": {"entries": ["config.local://mod_c"], "include": ["*.json"]}}),
    ):
        m_dir = ws_yscb / ".modules" / m_name
        (m_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": m_name, "version": "1.0.0.0", "description": m_name}),
            encoding="utf-8",
        )
        (m_dir / "module_entry.py").write_text("pass\n", encoding="utf-8")
        (m_dir / "contributes" / "core.json").write_text(json.dumps({"spaces": spaces_doc}), encoding="utf-8")

    inspector = InMemoryModule("inspector")

    def _inspect_same_ws(ctx: TaskContext) -> dict[str, object]:
        sp_list = ctx.call("core.space.list", {})
        list_ids = [
            str(s["space_id"]) if isinstance(s, Mapping) else str(s)
            for s in (sp_list.value if sp_list.ok and isinstance(sp_list.value, list) else [])
        ]
        f_union = ctx.call("core.space.files", {"space_id": "/source"})
        f_cfg_pub = ctx.call("core.space.files", {"space_id": "mod_a/cfg_pub"})
        from core.foundation.codec import DataclassCodec as _DC
        from core.filesystem.space import SpaceFileEntry as _SFE

        codec_enc_hits = 0
        orig_enc = _DC.encode_typed

        def _spy_enc(tp: object, val: object) -> object:
            nonlocal codec_enc_hits
            if tp == tuple[_SFE, ...]:
                codec_enc_hits += 1
            return orig_enc(tp, val)

        _DC.encode_typed = staticmethod(_spy_enc)  # type: ignore[assignment]
        try:
            f_typed = ctx.spaces.list_files("/source")
        finally:
            _DC.encode_typed = orig_enc  # type: ignore[assignment]
        f_typed_ok = (
            isinstance(f_typed, tuple)
            and len(f_typed) == 2
            and all(type(e) is _SFE for e in f_typed)
            and all(bool(e.content_hash) for e in f_typed)
            and codec_enc_hits == 0
        )
        f_no_hash = ctx.spaces.list_files("/source", include_hashes=False)
        f_no_hash_ok = (
            isinstance(f_no_hash, tuple)
            and len(f_no_hash) == 2
            and [e.rel_path for e in f_no_hash] == [e.rel_path for e in f_typed]
            and all(e.content_hash == "" for e in f_no_hash)
        )
        bad_hash_flag_err = False
        try:
            ctx.spaces.list_files("/source", include_hashes=1)  # type: ignore[arg-type]
        except ValueError:
            bad_hash_flag_err = True
        empty_batch_uris = ctx.spaces.resolve_uris("/source", ())
        rels_for_batch = [e.rel_path for e in f_typed]
        batch_uris = ctx.spaces.resolve_uris("/source", rels_for_batch)
        single_uris = tuple(ctx.spaces.resolve_uri("/source", rp) for rp in rels_for_batch)
        bad_batch_str_err = False
        try:
            ctx.spaces.resolve_uris("/source", "mod_a/a.py")  # type: ignore[arg-type]
        except ValueError:
            bad_batch_str_err = True
        denied_batch_code = "ok"
        try:
            ctx.spaces.resolve_uris("mod_a/cfg_priv", ["secret.json"])
        except YscbError as exc:
            denied_batch_code = exc.detail.code.value
        resolve_uris_ok = (
            empty_batch_uris == ()
            and batch_uris == single_uris
            and len(batch_uris) == 2
            and bad_batch_str_err
            and denied_batch_code == "access_denied"
        )
        denied_files = [
            r.error.code.value if (not r.ok and r.error is not None) else "ok"
            for r in (
                ctx.call("core.space.files", {"space_id": sid})
                for sid in ("mod_a/cfg_priv", "/cfg_priv", "/secret_mix", "/readonly", "/gitignore")
            )
        ]
        sc_foreign = ctx.call("core.space.scan", {"space_id": "mod_a/source", "force": True})
        sc_cfg_pub = ctx.call("core.space.scan", {"space_id": "mod_a/cfg_pub", "force": True})
        sc_union = ctx.call("core.space.scan", {"space_id": "/source", "force": True})
        sc_all = ctx.call("core.space.scan", {"force": False})
        sc_all_ids = [
            str(b["space_id"]) if isinstance(b, Mapping) else str(b)
            for b in (sc_all.value if sc_all.ok and isinstance(sc_all.value, list) else [])
        ]
        denied_scans = [
            r.error.code.value if (not r.ok and r.error is not None) else "ok"
            for r in (
                ctx.call("core.space.scan", {"space_id": sid, "force": True})
                for sid in ("core/readonly", "/readonly", "core/gitignore", "/gitignore", "mod_a/cfg_priv", "/secret_mix")
            )
        ]
        return {
            "list_ids": list_ids,
            "f_union_ok": f_union.ok and isinstance(f_union.value, list) and len(f_union.value) == 2,
            "f_typed_ok": f_typed_ok,
            "f_no_hash_ok": f_no_hash_ok and bad_hash_flag_err,
            "resolve_uris_ok": resolve_uris_ok,
            "f_cfg_pub_ok": f_cfg_pub.ok and isinstance(f_cfg_pub.value, list) and len(f_cfg_pub.value) == 1,
            "denied_files": denied_files,
            "sc_foreign_ok": sc_foreign.ok,
            "sc_cfg_pub_ok": sc_cfg_pub.ok,
            "sc_union_ok": sc_union.ok,
            "sc_all_ids": sc_all_ids,
            "denied_scans": denied_scans,
        }

    inspector.add_task("check_a3_a4", _inspect_same_ws)

    def _inspect_hot_scan_fast(ctx: TaskContext) -> dict[str, object]:
        r_hot = ctx.call("core.space.scan", {"space_id": "mod_a/source", "force": False})
        raw = r_hot.value if r_hot.ok else None
        if isinstance(raw, (list, tuple)) and len(raw) == 1:
            raw = raw[0]
        if isinstance(raw, Mapping):
            added = [str(p) for p in raw.get("added", [])]
            modified = [str(p) for p in raw.get("modified", [])]
            deleted = [str(p) for p in raw.get("deleted", [])]
        elif raw is not None and hasattr(raw, "modified"):
            added = [str(p) for p in getattr(raw, "added", ())]
            modified = [str(p) for p in getattr(raw, "modified", ())]
            deleted = [str(p) for p in getattr(raw, "deleted", ())]
        else:
            added, modified, deleted = [], [], []
        return {"ok": r_hot.ok, "added": added, "modified": modified, "deleted": deleted}

    inspector.add_task("check_hot_scan_fast", _inspect_hot_scan_fast)

    peer_mod = InMemoryModule("peer_probe")

    def _inspect_cross_ws(ctx: TaskContext) -> dict[str, object]:
        x_list = ctx.call("core.space.list", {}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_ids = [
            str(s["space_id"]) if isinstance(s, Mapping) else str(s)
            for s in (x_list.value if x_list.ok and isinstance(x_list.value, list) else [])
        ]
        x_scan = ctx.call("core.space.scan", {"space_id": "/source"}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_cfg = ctx.call("core.space.files", {"space_id": "mod_a/cfg_pub"}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        return {
            "x_ids": x_ids,
            "x_scan_code": x_scan.error.code.value if (not x_scan.ok and x_scan.error is not None) else "ok",
            "x_cfg_code": x_cfg.error.code.value if (not x_cfg.ok and x_cfg.error is not None) else "ok",
        }

    peer_mod.add_task("check_xws", _inspect_cross_ws)

    k_main = WorkspaceKernelFactory.create(HostPath(ws_host), HostPath(ws_yscb), force_cold=True, extra_modules=(inspector,))
    k_peer = WorkspaceKernelFactory.create(HostPath(peer_host), HostPath(peer_yscb), force_cold=True, extra_modules=(peer_mod,))
    try:
        res = k_main.dispatcher.invoke(InvokeRequest(TaskId("inspector.check_a3_a4"), {}, HostPath(ws_yscb), HostPath(ws_host)))
        check(res.ok and isinstance(res.value, Mapping), f"inspector.check_a3_a4 failed: {res}")
        rv = res.value if isinstance(res.value, Mapping) else {}
        l_ids = set(rv.get("list_ids", []))
        sc_ids = set(rv.get("sc_all_ids", []))
        check(
            {"/source", "mod_a/source", "mod_b/source", "mod_a/cfg_pub"} <= l_ids
            and not ({"mod_a/cfg_priv", "/cfg_priv", "/secret_mix", "/readonly", "/gitignore"} & l_ids),
            f"A3 union/config:// space list visibility mismatch: {sorted(l_ids)}",
        )
        check(
            rv.get("f_union_ok") is True
            and rv.get("f_typed_ok") is True
            and rv.get("f_no_hash_ok") is True
            and rv.get("resolve_uris_ok") is True
            and rv.get("f_cfg_pub_ok") is True
            and rv.get("denied_files") == ["access_denied"] * 5,
            f"A3 space files visibility mismatch: {rv}",
        )
        check(
            rv.get("sc_foreign_ok") is True
            and rv.get("sc_cfg_pub_ok") is True
            and rv.get("sc_union_ok") is True
            and {"/source", "mod_a/source", "mod_a/cfg_pub"} <= sc_ids
            and not ({"mod_a/cfg_priv", "/secret_mix", "/readonly", "/gitignore"} & sc_ids)
            and rv.get("denied_scans") == ["access_denied"] * 6,
            f"A4 space.scan visibility mismatch: {rv}",
        )
        xres = k_peer.dispatcher.invoke(InvokeRequest(TaskId("peer_probe.check_xws"), {}, HostPath(peer_yscb), HostPath(peer_host)))
        check(xres.ok and isinstance(xres.value, Mapping), f"peer_probe.check_xws failed: {xres}")
        xv = xres.value if isinstance(xres.value, Mapping) else {}
        x_ids_set = set(xv.get("x_ids", []))
        check(
            not ({"/source", "mod_a/cfg_pub", "mod_a/source"} & x_ids_set)
            and xv.get("x_scan_code") == "access_denied"
            and xv.get("x_cfg_code") == "access_denied",
            f"Cross-workspace A3/A4 isolation broken: {xv}",
        )

        # Hot scan (0 changes) and small delta (1 modified file) must NOT call SpaceRegistry.iter_files or iter_raw_files
        time.sleep(0.03)
        with (
            mock.patch.object(k_main.space_registry, "iter_files", side_effect=AssertionError("unexpected iter_files in filter_caller_diff_batch")),
            mock.patch.object(k_main.space_registry, "iter_raw_files", side_effect=AssertionError("unexpected iter_raw_files in filter_caller_diff_batch")),
        ):
            r_hot0 = k_main.dispatcher.invoke(
                InvokeRequest(TaskId("inspector.check_hot_scan_fast"), {}, HostPath(ws_yscb), HostPath(ws_host))
            )
            check(
                r_hot0.ok and isinstance(r_hot0.value, Mapping) and r_hot0.value.get("ok") is True and r_hot0.value.get("modified") == [],
                f"0-change hot scan via filter_caller_diff_batch failed: {r_hot0}",
            )
            (ws_host / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
            time.sleep(0.03)
            r_hot1 = k_main.dispatcher.invoke(
                InvokeRequest(TaskId("inspector.check_hot_scan_fast"), {}, HostPath(ws_yscb), HostPath(ws_host))
            )
            check(
                r_hot1.ok and isinstance(r_hot1.value, Mapping) and r_hot1.value.get("ok") is True and r_hot1.value.get("modified") == ["src/app.py"],
                f"1-file hot scan via filter_caller_diff_batch failed: {r_hot1}",
            )
    finally:
        k_peer.close()
        k_main.close()


def _verify_c1_core_compile_contracts_from_disk_source(tmp_root: Path) -> None:
    ws_host = tmp_root / "c1_core_ws"
    ws_yscb = ws_host / ".yscb"
    (ws_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (ws_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
        encoding="utf-8",
    )
    (ws_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")

    # 1. Disk source/core/ with custom CoreSystemModule compiled via isolated subprocess
    disk_core = ws_yscb / "source" / "core"
    for rel in (
        "core/execution/runtime",
        "core/foundation",
        "core/metadata/contributes",
        "core/surface/bootstrap",
        "core/surface/cli",
        "core/surface/sdk/advanced",
    ):
        (disk_core / rel).mkdir(parents=True, exist_ok=True)
    (disk_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.9.0.0", "description": "Disk Core"}),
        encoding="utf-8",
    )
    (disk_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "execution" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "execution" / "runtime" / "__init__.py").write_text(
        'CORE_MODULE_ID = "core"\n', encoding="utf-8"
    )
    (disk_core / "core" / "foundation" / "__init__.py").write_text(
        "from contextlib import nullcontext\n"
        "class SchemaExporter:\n    @staticmethod\n    def export(cls, title=''): return {'title': title}\n"
        "def guard_standard_streams(): return nullcontext()\n",
        encoding="utf-8",
    )
    (disk_core / "core" / "metadata" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "metadata" / "contributes" / "__init__.py").write_text(
        "class _Bundle:\n"
        "    def to_json(self): return {'schema_version': 2, 'target_module': 'core', 'points_schema': {'type': 'object', 'properties': {'disk_only_ep': {'type': 'string'}}}}\n"
        "def core_builtin_extension_points(): return ('disk_only_ep',)\n"
        "def compile_extension_points(mid, eps): return _Bundle()\n",
        encoding="utf-8",
    )
    (disk_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text(
        "class CoreSystemModule: pass\n", encoding="utf-8"
    )
    (disk_core / "core" / "surface" / "sdk" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "surface" / "sdk" / "advanced" / "__init__.py").write_text(
        "def lookup_compiled_module_contracts(mod): return (None, ())\n", encoding="utf-8"
    )
    (disk_core / "core" / "surface" / "cli" / "__init__.py").write_text(
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\nclass _Idx:\n    description: str = 'Disk Core'\n"
        "    def to_json_dict(self): return {'schema_version': 2, 'module_id': 'core', 'module_aliases': [], 'description': self.description, 'group_summaries': {}, 'tasks': [{'task_id': 'core.disk_only_probe', 'command_path': ['disk-probe'], 'aliases': [], 'summary': 'from disk', 'usage_pros': [], 'usage_cons': [], 'exposure': 'cli_and_sdk', 'security_tier': 'safe', 'dispatch_mode': 'hybrid', 'interactive_tty': False, 'args': [], 'options': [], 'subscriptions': [], 'periodic': None}]}\n"
        "def compile_tasks_index(mod): return _Idx()\n",
        encoding="utf-8",
    )

    # 2. Stub source/core_stub/ lacking core/surface/bootstrap/ falls back to core_builtin
    stub_core = ws_yscb / "source" / "core_stub"
    (stub_core / "core").mkdir(parents=True, exist_ok=True)
    (stub_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "Stub Core"}),
        encoding="utf-8",
    )
    (stub_core / "core" / "__init__.py").write_text("", encoding="utf-8")

    kern = WorkspaceKernelFactory.create(HostPath(ws_host), HostPath(ws_yscb), force_cold=True)
    try:
        out_disk = kern.compile_module_source_contracts(ModuleId("core"), HostPath(disk_core))
        check(
            out_disk.compiled_with == "core_subprocess"
            and out_disk.version == "2.9.0.0"
            and any(
                isinstance(t, Mapping) and t.get("task_id") == "core.disk_only_probe"
                for t in out_disk.tasks_index.get("tasks", [])
            )
            and isinstance(out_disk.contributes_schema, Mapping)
            and "disk_only_ep" in out_disk.contributes_schema.get("points_schema", {}).get("properties", {}),
            f"C1-Core must compile source/core/ from disk via subprocess: {out_disk}",
        )
        out_stub = kern.compile_module_source_contracts(ModuleId("core"), HostPath(stub_core))
        check(out_stub.compiled_with == "core_builtin", f"Expected stub fallback core_builtin: {out_stub}")
        out_real = kern.compile_module_source_contracts(ModuleId("core"), HostPath(CORE_SRC_ROOT))
        daemon_start_tasks = [
            t
            for t in out_real.tasks_index.get("tasks", [])
            if isinstance(t, Mapping) and t.get("task_id") == "core.daemon.start"
        ]
        check(
            out_real.compiled_with == "core_subprocess"
            and len(daemon_start_tasks) == 1
            and any(
                isinstance(o, Mapping) and o.get("long_name") == "ttl" and o.get("short") == "t"
                for o in daemon_start_tasks[0].get("options", [])
            ),
            f"Real CORE_SRC_ROOT compile_contracts missing core_subprocess or daemon --ttl: {out_real.compiled_with}",
        )
    finally:
        kern.close()


def _verify_p1_daemon_ttl_protocol_check_and_core_self_migrate(tmp_root: Path) -> None:
    # 1. DaemonStartInput --ttl / -t option parsing, validation, and [Internal] --supervisor help
    check(CORE_BOOTSTRAP_PROTOCOL_VERSION == 2, f"Expected CORE_BOOTSTRAP_PROTOCOL_VERSION==2, got {CORE_BOOTSTRAP_PROTOCOL_VERSION}")
    core_idx = compile_tasks_index(CoreSystemModule)
    res_long = resolve_cli_invocation(extract_global_flags(("daemon", "start", "--console", "--ttl", "42.5")), (core_idx,))
    check(
        res_long.task_entry is not None
        and res_long.task_entry.task_id == TaskId("core.daemon.start")
        and res_long.normalized_input.get("ttl_sec") == 42.5
        and res_long.normalized_input.get("console") is True,
        f"Unexpected daemon start --ttl parse: {res_long}",
    )
    res_short = resolve_cli_invocation(extract_global_flags(("daemon", "start", "-d", "-t", "15")), (core_idx,))
    check(
        res_short.normalized_input.get("ttl_sec") == 15.0 and res_short.normalized_input.get("detach") is True,
        f"Unexpected daemon start -t parse: {res_short}",
    )
    assert_raises_val_error(lambda: DaemonStartInput(ttl_sec=float("nan")))
    check(DaemonStartInput(ttl_sec=0.0).ttl_sec == 0.0, "DaemonStartInput must accept 0.0 (disable TTL)")
    cmd_tree = build_cli_command_tree((core_idx,))
    help_txt = HelpRenderer(CallerMode.HUMAN_TTY).render_node(cmd_tree.children["daemon"].children["start"])
    check(
        "-t, --ttl" in help_txt and "[Internal]" in help_txt,
        f"Expected -t/--ttl and [Internal] supervisor marker in daemon start help:\n{help_txt}",
    )

    # 2. BOOTSTRAP_PROTOCOL_VERSION mismatch detection in core_v2/yscb.py (stderr + --json -> exit 2)
    proto_ws = tmp_root / "proto_mismatch_ws"
    proto_core = proto_ws / ".yscb" / ".modules" / "core"
    for rel in ("core/foundation", "core/surface/cli", "core/surface/bootstrap"):
        (proto_core / rel).mkdir(parents=True, exist_ok=True)
    (proto_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": str(tmp_root),
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "provider": str(tmp_root), "installed_at": "2026-12-21T00:00:00Z"}
                },
            }
        ),
        encoding="utf-8",
    )
    (proto_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "mismatch core"}),
        encoding="utf-8",
    )
    (proto_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "foundation" / "__init__.py").write_text(
        "class HostPath:\n    def __init__(self, p): self.p = str(p)\n", encoding="utf-8"
    )
    (proto_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "surface" / "cli" / "__init__.py").write_text(
        "CORE_BOOTSTRAP_PROTOCOL_VERSION = 999\n"
        "def register_cli_kernel_factory(*a, **kw): pass\n"
        "def main(*a, **kw): return 0\n",
        encoding="utf-8",
    )
    sub_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "_YSCB_HOST_DIR")}
    sub_env["YSCB_OFFLINE"] = "1"
    cp_human = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={proto_ws}", "status"],
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15.0,
        check=False,
    )
    check(
        cp_human.returncode == 2
        and "Bootstrap protocol version mismatch" in cp_human.stderr
        and "999" in cp_human.stderr
        and "Remediation:" in cp_human.stderr,
        f"Expected exit 2 + clear stderr mismatch message: rc={cp_human.returncode} out={cp_human.stdout!r} err={cp_human.stderr!r}",
    )
    cp_json = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={proto_ws}", "status", "--json"],
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15.0,
        check=False,
    )
    jdoc = json.loads(cp_json.stdout) if cp_json.stdout.strip() else {}
    check(
        cp_json.returncode == 2
        and jdoc.get("ok") is False
        and isinstance(jdoc.get("error"), Mapping)
        and jdoc["error"].get("code") == "config_invalid"
        and "mismatch" in str(jdoc["error"].get("message", "")).lower()
        and bool(jdoc["error"].get("remediation")),
        f"Expected exit 2 + JSON error envelope: rc={cp_json.returncode} out={cp_json.stdout!r} err={cp_json.stderr!r}",
    )

    # 3. Core self-migration runs in a fresh isolated child Python subprocess with newly deployed .modules/core
    mig_ws = tmp_root / "core_self_mig_ws"
    mig_yscb = mig_ws / ".yscb"
    mig_core = mig_yscb / ".modules" / "core"
    marker_file = mig_ws / "core_mig_marker.txt"
    for rel in ("core/execution/runtime", "core/foundation", "core/surface/bootstrap", "core/surface/sdk"):
        (mig_core / rel).mkdir(parents=True, exist_ok=True)
    (mig_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (mig_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (mig_ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
    (mig_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "execution" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "execution" / "runtime" / "__init__.py").write_text('CORE_MODULE_ID = "core"\n', encoding="utf-8")
    (mig_core / "core" / "foundation" / "__init__.py").write_text(
        "from contextlib import nullcontext\n"
        "class HostPath:\n    def __init__(self, p): self.p = str(p)\n"
        "class SemVer4:\n"
        "    def __init__(self, s): self.s = s\n"
        "    @classmethod\n    def parse(cls, s): return cls(s)\n"
        "    def __str__(self): return self.s\n"
        "class YscbError(Exception): pass\n"
        "def guard_standard_streams(): return nullcontext()\n",
        encoding="utf-8",
    )
    (mig_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "surface" / "sdk" / "__init__.py").write_text(
        "class MigrationRequest:\n"
        "    def __init__(self, *, old_version, new_version): self.old_version, self.new_version = old_version, new_version\n",
        encoding="utf-8",
    )
    (mig_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text(
        "import os\nfrom pathlib import Path\n"
        f"_MARKER = Path({str(marker_file)!r})\n"
        "class _StubK:\n"
        "    def invoke_internal_migration(self, mid, req, ctree):\n"
        "        _MARKER.write_text(f'{mid}:{req.old_version}->{req.new_version}:{os.getpid()}:{ctree}', encoding='utf-8')\n"
        "    def rebuild_tasks_index_cache(self): pass\n"
        "    def close(self): pass\n"
        "class WorkspaceKernelFactory:\n"
        "    @staticmethod\n    def create(h, r, *, force_cold=True): return _StubK()\n",
        encoding="utf-8",
    )
    k_mig = WorkspaceKernelFactory.create(HostPath(mig_ws), HostPath(mig_yscb), force_cold=True)
    try:
        _invoke_core_self_migration_subprocess(
            k_mig,
            MigrationRequest(old_version=SemVer4.parse("2.0.0.0"), new_version=SemVer4.parse("2.1.0.0")),
            "ctree-mig-1",
        )
    finally:
        k_mig.close()
    check(marker_file.is_file(), "Expected fresh core self-migration subprocess to write marker file")
    m_parts = marker_file.read_text(encoding="utf-8").split(":")
    check(
        len(m_parts) == 4
        and m_parts[0] == "core"
        and m_parts[1] == "2.0.0.0->2.1.0.0"
        and int(m_parts[2]) != os.getpid()
        and m_parts[3] == "ctree-mig-1",
        f"Unexpected core self-migration subprocess marker: {m_parts}",
    )


from dev.testing import LogicalTestFixture


class TestSurfaceSdk(LogicalTestFixture):
    """Decomposed test_surface_sdk.py checks."""

    def test_facade_and_zero_leak(self) -> None:
        _verify_facade_and_zero_leak()

    def test_secret_field_and_presentation_ssot(self) -> None:
        _verify_secret_field_and_presentation_ssot()

    def test_declarative_metadata_and_stacking(self) -> None:
        _verify_declarative_metadata_and_stacking(HostPath(self.temp_dir))

    def test_compile_time_validation(self) -> None:
        _verify_compile_time_validation(HostPath(self.temp_dir))

    def test_dual_track_rendering(self) -> None:
        _verify_dual_track_rendering(HostPath(self.temp_dir))

    def test_lifecycle_and_lifo_isolation(self) -> None:
        _verify_lifecycle_and_lifo_isolation(self.temp_dir)

    def test_in_memory_and_client_e2e(self) -> None:
        _verify_in_memory_and_client_e2e(self.temp_dir)

    def test_wave12_sdk_extensions(self) -> None:
        _verify_wave12_sdk_extensions(self.temp_dir)

    def test_taskgroup_parent_module_and_new_contracts(self) -> None:
        _verify_taskgroup_parent_module_and_new_contracts(self.temp_dir)

    def test_sdk_profiler_contracts(self) -> None:
        _verify_sdk_profiler_contracts(self.temp_dir)

    def test_sdk_ergonomics_taskref_group_and_equivalence(self) -> None:
        _verify_sdk_ergonomics_taskref_and_group(self.temp_dir)

    def test_standalone_module_env_context_lifo(self) -> None:
        _verify_standalone_module_env_context_lifo(self.temp_dir)

    def test_bare_task_overload_and_concurrent_core_bind(self) -> None:
        _verify_bare_task_overload_and_concurrent_core_bind(self.temp_dir)

    def test_business_module_host_surface_reentry_guard(self) -> None:
        _verify_business_module_host_surface_reentry_guard(self.temp_dir)

    def test_group_summaries_and_help_rendering(self) -> None:
        _verify_group_summaries_and_help_rendering()

    def test_space_scan_and_diff_deleted_space_path(self) -> None:
        _verify_space_scan_and_diff_deleted_space_path(self.temp_dir)

    def test_a3_a4_union_config_visibility_and_scan(self) -> None:
        _verify_a3_a4_union_config_visibility_and_scan(self.temp_dir)

    def test_c1_core_compile_contracts_from_disk_source(self) -> None:
        _verify_c1_core_compile_contracts_from_disk_source(self.temp_dir)

    def test_p1_daemon_ttl_protocol_check_and_core_self_migrate(self) -> None:
        _verify_p1_daemon_ttl_protocol_check_and_core_self_migrate(self.temp_dir)

    def test_cli_load_index_for_argv_precedence_and_alias_collision(self) -> None:
        """W10-BUG-01: cli_load_index_for_argv respects core/exact-ModuleId precedence and shared alias fallback."""
        from core.surface.cli.index import (
            TASKS_INDEX_SCHEMA_VERSION,
            WorkspaceTasksIndexCache,
            cli_load_index_for_argv,
        )

        ws = self.temp_dir / "cli_fast_idx_ws"
        yscb_root = ws / "yscb"
        mods_root = yscb_root / ".modules"

        def _mod_doc(
            mid: str,
            *,
            aliases: list[str] = [],
            tasks: list[dict[str, object]] = [],
        ) -> dict[str, object]:
            return {
                "schema_version": TASKS_INDEX_SCHEMA_VERSION,
                "module_id": mid,
                "module_version": "2.0.0.0",
                "module_aliases": aliases,
                "tasks": tasks,
            }

        core_tasks: list[dict[str, object]] = [
            {
                "task_id": "core.status",
                "command_path": ["status"],
                "aliases": ["st"],
                "exposure": "cli_and_sdk",
                "dispatch_mode": "hybrid",
                "security_tier": "safe",
            }
        ]
        mod_payloads = {
            "core": _mod_doc("core", tasks=core_tasks),
            "alpha": _mod_doc("alpha"),
            "zeta": _mod_doc("zeta", aliases=["alpha"]),
            "mod_a": _mod_doc("mod_a", aliases=["x", "solo"]),
            "mod_b": _mod_doc("mod_b", aliases=["x"]),
            "evil": _mod_doc("evil", aliases=["status", "st"]),
        }
        installed_map: dict[str, object] = {}
        for m, doc in mod_payloads.items():
            d = mods_root / m
            d.mkdir(parents=True, exist_ok=True)
            (d / "tasks.index.json").write_text(json.dumps(doc), encoding="utf-8")
            (d / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": m, "version": "2.0.0.0", "description": f"mod {m}"}),
                encoding="utf-8",
            )
            installed_map[m] = {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": ""}
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": "./yscb", "installed_modules": installed_map}),
            encoding="utf-8",
        )
        cache = WorkspaceTasksIndexCache(HostPath(yscb_root), host_dir=HostPath(ws))
        loaded_all = cache.load_all()
        check(len(loaded_all) == 6, f"Expected all 6 module indices loaded, got {len(loaded_all)}")
        # Shared alias returns None -> forces full load_all() collision check
        check(cli_load_index_for_argv(cache, ["x", "run"]) is None, "Shared alias must fall back to load_all()")
        # Exact ModuleId beats later module's alias
        res_exact = cli_load_index_for_argv(cache, ["alpha", "run"])
        check(res_exact is not None and len(res_exact) == 1 and res_exact[0].module_id == ModuleId("alpha"))
        # Core top-level command & alias beat plugin module_aliases
        res_st1 = cli_load_index_for_argv(cache, ["status"])
        res_st2 = cli_load_index_for_argv(cache, ["st"])
        check(res_st1 is not None and res_st1[0].module_id == ModuleId("core"))
        check(res_st2 is not None and res_st2[0].module_id == ModuleId("core"))
        # Unique single alias still uses fast path
        res_solo = cli_load_index_for_argv(cache, ["solo", "run"])
        check(res_solo is not None and len(res_solo) == 1 and res_solo[0].module_id == ModuleId("mod_a"))

    def test_corrupt_security_layer_fail_closed_and_space_sync_none_rpc(self) -> None:
        """W11-BUG-01/02: corrupt JSON layer flags fail-closed; None RPC reply in space_sync returns bool cleanly."""
        from unittest import mock
        from core.surface.cli.entrypoint import _read_optional_core_layer_doc
        from core.surface.bootstrap import space_sync

        ws = self.temp_dir / "w11_bug_ws"
        yscb_root = ws / "yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
        root_hp = HostPath(yscb_root)
        host_hp = HostPath(ws)
        cache_hp = HostPath(yscb_root / ".cache")

        # W11-BUG-01: missing file -> (False, None); corrupt JSON / non-object JSON -> (True, None)
        check(_read_optional_core_layer_doc(root_hp, "config", "core", "missing.json") == (False, None))
        (yscb_root / "config" / "core" / "contribute.json").write_text("{broken json", encoding="utf-8")
        check(_read_optional_core_layer_doc(root_hp, "config", "core", "contribute.json") == (True, None))
        (ws / "yscb.config.json").write_text("[1, 2, 3]", encoding="utf-8")
        check(_read_optional_core_layer_doc(host_hp, "yscb.config.json") == (True, None))
        (ws / "yscb.config.json").write_text('{"yscb_root": "./yscb"}', encoding="utf-8")
        ok_err, ok_doc = _read_optional_core_layer_doc(host_hp, "yscb.config.json")
        check(ok_err is False and isinstance(ok_doc, Mapping) and ok_doc.get("yscb_root") == "./yscb")

        # W11-BUG-02: call_ephemeral_daemon_rpc returning None must not raise AttributeError
        with (
            mock.patch.object(space_sync, "probe_daemon_endpoint", side_effect=[object(), None]),
            mock.patch.object(space_sync, "call_ephemeral_daemon_rpc", return_value=None),
        ):
            check(space_sync.notify_dynamic_space_mutation(cache_hp, host_hp, root_hp) is False)
        with (
            mock.patch.object(space_sync, "probe_daemon_endpoint", side_effect=[object(), object()]),
            mock.patch.object(space_sync, "call_ephemeral_daemon_rpc", return_value=None),
        ):
            check(space_sync.notify_dynamic_space_mutation(cache_hp, host_hp, root_hp) is True)

    def test_shared_alias_gated_command_uses_canonical_module_id(self) -> None:
        """W12-BUG-02: shared-alias GATED command normalizes to canonical module ID for gated_allow_patterns."""
        import io
        from unittest import mock
        from core.surface.cli.entrypoint import main as cli_main
        from core.surface.cli.index import IndexedTaskEntry, ModuleTasksIndex, TASKS_INDEX_SCHEMA_VERSION

        ws = self.temp_dir / "w12_shared_alias_ws"
        yscb_root = ws / "yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": "./yscb", "installed_modules": {}}),
            encoding="utf-8",
        )
        (yscb_root / "config" / "core" / "config.project.json").write_text(
            json.dumps({"security": {"gated_allow_patterns": ["^alpha deploy$"]}}),
            encoding="utf-8",
        )
        alpha_idx = ModuleTasksIndex(
            module_id=ModuleId("alpha"),
            module_aliases=("aw",),
            description="Alpha",
            tasks=(
                IndexedTaskEntry(
                    task_id=TaskId("alpha.deploy"),
                    command_path=("deploy",),
                    aliases=(),
                    exposure=TaskExposure.CLI_AND_SDK,
                    dispatch_mode=DispatchMode.COLD_ONLY,
                    security_tier=SecurityTier.GATED,
                    summary="Deploy alpha",
                    usage_pros=(),
                    usage_cons=(),
                    interactive_tty=False,
                ),
            ),
            schema_version=TASKS_INDEX_SCHEMA_VERSION,
        )
        beta_idx = ModuleTasksIndex(
            module_id=ModuleId("beta"),
            module_aliases=("aw",),
            description="Beta",
            tasks=(
                IndexedTaskEntry(
                    task_id=TaskId("beta.other"),
                    command_path=("other",),
                    aliases=(),
                    exposure=TaskExposure.CLI_AND_SDK,
                    dispatch_mode=DispatchMode.COLD_ONLY,
                    security_tier=SecurityTier.SAFE,
                    summary="Other",
                    usage_pros=(),
                    usage_cons=(),
                    interactive_tty=False,
                ),
            ),
            schema_version=TASKS_INDEX_SCHEMA_VERSION,
        )
        invoked: list[str] = []

        class _StubDispatcher:
            def invoke(self, req: object, **_kw: object) -> TaskOutcome[object]:
                invoked.append(str(req.task_id))  # type: ignore[attr-defined]
                return TaskOutcome(ok=True, value={"ok": True})

        class _StubSession:
            dispatcher = _StubDispatcher()
            config_store = None

            def apply_caller_dialect(self, *_a: object, **_kw: object) -> None:
                return None

            def resolve_task_presentation(self, *_a: object, **_kw: object) -> tuple[None, None]:
                return (None, None)

            def has_deferred_daemon(self) -> bool:
                return False

            def consume_post_close_exit_code(self) -> None:
                return None

            def close(self) -> None:
                return None

        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch(
            "core.surface.cli.entrypoint.WorkspaceTasksIndexCache.load_all",
            return_value=(alpha_idx, beta_idx),
        ):
            rc = cli_main(
                ["aw", "deploy", "--json"],
                host_dir=HostPath(ws),
                yscb_root=HostPath(yscb_root),
                caller_cwd=HostPath(ws),
                kernel_factory=lambda _h, _r, _c: _StubSession(),  # type: ignore[arg-type,return-value]
                stdout_stream=out_buf,
                stderr_stream=err_buf,
            )
        check(rc == 0 and invoked == ["alpha.deploy"], f"Shared-alias GATED command failed allowlist: rc={rc} invoked={invoked} out={out_buf.getvalue()} err={err_buf.getvalue()}")

    def test_w16_cli_security_policy_type_corruption_fail_closed_and_ci_message(self) -> None:
        """W16-BUG-01: non-bool security flags or non-str prefixes trigger global fail-closed while preserving CI_PIPELINE error contract."""
        from core.surface.cli.approval import ApprovalTokenStore, evaluate_security_gate
        from core.surface.cli.caller_mode import CallerMode
        from core.surface.cli.entrypoint import _load_cli_security_policy

        ws = self.temp_dir / "w16_sec_ws"
        yscb_root = ws / ".yscb"
        cfg_proj = yscb_root / "config" / "core" / "config.project.json"
        cfg_loc = yscb_root / "config.local" / "core" / "config.local.json"
        cfg_proj.parent.mkdir(parents=True, exist_ok=True)
        cfg_loc.parent.mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "installed_modules": {"core": {"version": "2.0.0.0"}}}),
            encoding="utf-8",
        )

        # 1. Non-bool allow_noninteractive_approve ("yes") must fail-closed globally (clear allowlist & disable contributed rules)
        cfg_proj.write_text(
            json.dumps(
                {
                    "security": {
                        "allow_noninteractive_approve": "yes",
                        "gated_allow_patterns": ["^install .*"],
                        "allow_contributed_gated_rules": True,
                    }
                }
            ),
            encoding="utf-8",
        )
        pol1 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(
            pol1.corrupt_security_config is True
            and pol1.allow_noninteractive_approve is False
            and pol1.ci_approve_gated is False
            and pol1.allow_contributed_gated_rules is False
            and pol1.gated_allow_patterns == (),
            f"Non-bool allow_noninteractive_approve failed to fail-closed: {pol1}",
        )

        # 2. Non-str element [123] in local agent_env_prefixes triggers fail-closed while keeping valid project fallback prefixes
        cfg_proj.write_text(json.dumps({"security": {"agent_env_prefixes": ["MY_AGENT_"]}}), encoding="utf-8")
        cfg_loc.write_text(json.dumps({"security": {"agent_env_prefixes": [123]}}), encoding="utf-8")
        pol2 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(
            pol2.corrupt_security_config is True and pol2.agent_env_prefixes == ("MY_AGENT_",),
            f"Non-str local agent_env_prefixes failed fail-closed or lost project fallback: {pol2}",
        )

        # 3. Corrupt ci_approve_gated ("false") under CI_PIPELINE with no token must still report CI_PIPELINE in error message
        cfg_loc.unlink()
        cfg_proj.write_text(json.dumps({"security": {"ci_approve_gated": "false"}}), encoding="utf-8")
        pol3 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(pol3.corrupt_security_config is True and pol3.ci_approve_gated is False)
        tok_store = ApprovalTokenStore(HostPath(yscb_root / ".cache"))
        raised_msg = ""
        try:
            evaluate_security_gate(
                task_id=TaskId("core.install"),
                security_tier=SecurityTier.GATED,
                caller_mode=CallerMode.CI_PIPELINE,
                approve_token=None,
                normalized_input={},
                summary="install",
                token_store=tok_store,
                allow_noninteractive_approve=pol3.allow_noninteractive_approve,
                ci_approve_gated=pol3.ci_approve_gated,
            )
        except YscbError as exc:
            check(exc.detail.code == ErrorCode.SECURITY_GATED)
            raised_msg = exc.detail.message
        check("CI_PIPELINE" in raised_msg, f"Expected CI_PIPELINE in gate error message, got: {raised_msg!r}")

    def test_config_inspect_dual_layer_provenance_and_isolation(self) -> None:
        from dataclasses import dataclass as _dc
        from core.surface.sdk import secret_field as _sf

        @_dc(frozen=True, slots=True)
        class _ProbeCfg:
            public_opt: str = "def-pub"
            api_key: str = _sf(default="def-sec")

        ws = self.temp_dir / "ws_cfg_inspect_layers"
        yscb_root = ws / ".yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / "config" / "probe").mkdir(parents=True, exist_ok=True)
        (yscb_root / "config.local" / "probe").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
        (yscb_root / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": "."}), encoding="utf-8")
        (yscb_root / "config" / "probe" / "config.project.json").write_text(
            json.dumps({"public_opt": "proj-val", "api_key": "proj-sec-111"}), encoding="utf-8"
        )
        (yscb_root / "config.local" / "probe" / "config.local.json").write_text(
            json.dumps({"public_opt": "local-val", "api_key": "local-sec-999"}), encoding="utf-8"
        )

        class _ProbeMod(Module):
            id = "probe"
            config_type = _ProbeCfg

        probe_mod = _ProbeMod()
        def _peek(ctx: TaskContext) -> object:
            return ctx.call("core.config.inspect", {"module": "probe"}).value

        reader_mod = InMemoryModule("reader")
        reader_mod.add_task("peek", _peek)
        kern = WorkspaceKernelFactory.create(HostPath(ws), HostPath(yscb_root), force_cold=True, extra_modules=(probe_mod, reader_mod))
        try:
            # Top-level caller receives dual-layer provenance with local secrets stripped
            top = kern.dispatcher.invoke(InvokeRequest(TaskId("core.config.inspect"), {"module": "probe"}, HostPath(yscb_root), HostPath(ws)))
            check(top.ok and isinstance(top.value, dict), f"Top-level config.inspect failed: {top}")
            data = top.value["data"]
            check(
                data["project_layer"] == {"public_opt": "proj-val", "api_key": "[REDACTED]"}
                and data["local_layer"] == {"public_opt": "local-val"}
                and data["configured_local_secrets"] == ["api_key"]
                and "local-sec-999" not in json.dumps(data)
                and "proj-sec-111" not in json.dumps(data),
                f"Unexpected dual-layer provenance: {data}",
            )
            # Other module calling config.inspect must NOT receive project_layer/local_layer/configured_local_secrets
            other = kern.dispatcher.invoke(InvokeRequest(TaskId("reader.peek"), {}, HostPath(yscb_root), HostPath(ws)))
            check(other.ok and isinstance(other.value, dict), f"Reader config.inspect failed: {other}")
            odata = other.value["data"]
            check(
                "local_layer" not in odata
                and "configured_local_secrets" not in odata
                and "project_layer" not in odata,
                f"Cross-module config.inspect leaked layers: {odata}",
            )
        finally:
            kern.close()

    def test_core_config_set_ref_and_controlled_tty_io(self) -> None:
        from dataclasses import dataclass as _dc
        import io as _io
        from unittest.mock import patch as _patch
        from core.surface.sdk import (
            CORE_CONFIG_SET_REF as _SET_REF,
            ConfigSetInput as _SetIn,
            ConfigSetOutput as _SetOut,
            DispatchMode as _DM,
        )
        from core.surface.sdk.advanced import JsonObject as _JsonObj

        check(_JsonObj is not None)

        @_dc(frozen=True, slots=True)
        class _SelfCfg:
            flag: bool = False
            label: str = "init"

        class _TtyAndCfgMod(Module):
            id = "ttycfg"
            config_type = _SelfCfg

            @task(name="set_self")
            def set_self(self, ctx: TaskContext) -> _SetOut:
                res = ctx.call(
                    _SET_REF,
                    _SetIn(module="ttycfg", key="flag", value="true", local=True),
                )
                if not res.ok:
                    if res.error is not None:
                        res.error.raise_as_exception()
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, "Unexpected empty error")
                if not isinstance(res.value, _SetOut):
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Expected ConfigSetOutput, got {type(res.value)}")
                return res.value

            @task(name="non_tty_denied")
            def non_tty_denied(self, ctx: TaskContext) -> str:
                ctx.tty_write("should-fail")
                return "unreachable"

            @task(cli="tty-ok", name="tty_ok", dispatch_mode=_DM.COLD_ONLY, interactive_tty=True)
            def tty_ok(self, ctx: TaskContext) -> str:
                ctx.tty_write("hello:")
                line = ctx.tty_read_line("L>")
                sec = ctx.tty_read_secret("S>")
                return f"{line}|{sec}"

        ws = self.temp_dir / "ws_tty_cfg"
        yscb_root = ws / ".yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
        (yscb_root / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": "."}), encoding="utf-8")

        kern = WorkspaceKernelFactory.create(HostPath(ws), HostPath(yscb_root), force_cold=True, extra_modules=(_TtyAndCfgMod(),))
        try:
            # 1. CORE_CONFIG_SET_REF roundtrip + typed decode
            out_cfg = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.set_self"), {}, HostPath(yscb_root), HostPath(ws)))
            check(out_cfg.ok and isinstance(out_cfg.value, dict), f"CORE_CONFIG_SET_REF call failed: {out_cfg}")
            check(out_cfg.value.get("data", {}).get("value") is True, f"Unexpected config set payload: {out_cfg.value}")
            # 2. Non-interactive task calling tty_* must fail-closed with TTY_REQUIRED
            out_deny = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.non_tty_denied"), {}, HostPath(yscb_root), HostPath(ws)))
            check(not out_deny.ok and out_deny.error is not None and out_deny.error.code == ErrorCode.TTY_REQUIRED, f"Expected TTY_REQUIRED, got: {out_deny}")
            # 3. interactive_tty=True task can read/write through ctx.tty_*
            fake_in = _io.StringIO("line-val\nsecret-val\n")
            fake_out = _io.StringIO()
            with _patch("sys.stdin", fake_in), _patch("sys.stdout", fake_out):
                out_tty = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.tty_ok"), {}, HostPath(yscb_root), HostPath(ws)))
            check(out_tty.ok and out_tty.value == "line-val|secret-val", f"Unexpected tty_ok result: {out_tty}")
            check(fake_out.getvalue() == "hello:L>S>", f"Unexpected tty stdout: {fake_out.getvalue()!r}")
        finally:
            kern.close()
