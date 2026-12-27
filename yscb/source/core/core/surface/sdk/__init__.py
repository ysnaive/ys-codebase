"""職責:主SDK 60符號門面
信任:foundation/declarative守門
並發:受控PEP 562按需匯入，唯讀零I/O
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.execution.event import EventMetadata
    from core.execution.runtime import (
        CONFIG_CHANGED_EVENT,
        MODULE_INSTALLED_EVENT,
        MODULE_REMOVING_EVENT,
        SPACE_REGISTRY_CHANGED_EVENT,
        SPACE_UPDATED_EVENT,
        WORKSPACE_RELOADED_EVENT,
        ConcurrencyMode,
        ConfigChangedEventPayload,
        DispatchMode,
        Empty,
        ExitCodeProvider,
        HumanRenderable,
        ModuleLifecycleEventPayload,
        ProcessResult,
        SecurityTier,
        SpaceClient,
        SpaceUpdatedEventPayload,
        TaskContext,
        TaskOutcome,
        TaskRef,
    )
    from core.filesystem.space import SpaceDiffBatch, SpaceFileEntry, SpaceSpec, SpaceStatusSnapshot
    from core.filesystem.storage import BlobVault, ModuleDatabase, SchemaMigration
    from core.filesystem.vfs import ScopedVfs
    from core.foundation import (
        CancellationToken,
        CompiledDag,
        DagCycleError,
        DagNodeSpec,
        ErrorCode,
        HealthCheckInput,
        HealthCheckItem,
        HealthCheckResult,
        HostPath,
        ProgressEvent,
        SemanticUri,
        SpaceId,
        SpacePath,
        TaskCancelledException,
        YscbError,
        compile_dag,
        secret_field,
    )
    from core.metadata.contributes import ContribField, ExtensionPointSpec, MergeStrategy
    from core.surface.sdk.declarative import (
        CORE_CONFIG_SET_REF,
        Arg,
        ConfigSetInput,
        ConfigSetOutput,
        MigrationRequest,
        Module,
        ModuleEnv,
        Option,
        TaskGroup,
        define_event,
        on_event,
        on_migrate,
        periodic,
        task,
    )

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "Arg": "core.surface.sdk.declarative",
        "BlobVault": "core.filesystem.storage",
        "CONFIG_CHANGED_EVENT": "core.execution.runtime",
        "CORE_CONFIG_SET_REF": "core.surface.sdk.declarative",
        "CancellationToken": "core.foundation",
        "CompiledDag": "core.foundation",
        "ConcurrencyMode": "core.execution.runtime",
        "ConfigChangedEventPayload": "core.execution.runtime",
        "ConfigSetInput": "core.surface.sdk.declarative",
        "ConfigSetOutput": "core.surface.sdk.declarative",
        "ContribField": "core.metadata.contributes",
        "DagCycleError": "core.foundation",
        "DagNodeSpec": "core.foundation",
        "DispatchMode": "core.execution.runtime",
        "Empty": "core.execution.runtime",
        "ErrorCode": "core.foundation",
        "EventMetadata": "core.execution.event",
        "ExitCodeProvider": "core.execution.runtime",
        "ExtensionPointSpec": "core.metadata.contributes",
        "HealthCheckInput": "core.foundation",
        "HealthCheckItem": "core.foundation",
        "HealthCheckResult": "core.foundation",
        "HostPath": "core.foundation",
        "HumanRenderable": "core.execution.runtime",
        "MODULE_INSTALLED_EVENT": "core.execution.runtime",
        "MODULE_REMOVING_EVENT": "core.execution.runtime",
        "MergeStrategy": "core.metadata.contributes",
        "MigrationRequest": "core.surface.sdk.declarative",
        "Module": "core.surface.sdk.declarative",
        "ModuleDatabase": "core.filesystem.storage",
        "ModuleEnv": "core.surface.sdk.declarative",
        "ModuleLifecycleEventPayload": "core.execution.runtime",
        "Option": "core.surface.sdk.declarative",
        "ProcessResult": "core.execution.runtime",
        "ProgressEvent": "core.foundation",
        "SPACE_REGISTRY_CHANGED_EVENT": "core.execution.runtime",
        "SPACE_UPDATED_EVENT": "core.execution.runtime",
        "SchemaMigration": "core.filesystem.storage",
        "ScopedVfs": "core.filesystem.vfs",
        "SecurityTier": "core.execution.runtime",
        "SemanticUri": "core.foundation",
        "SpaceClient": "core.execution.runtime",
        "SpaceDiffBatch": "core.filesystem.space",
        "SpaceFileEntry": "core.filesystem.space",
        "SpaceId": "core.foundation",
        "SpacePath": "core.foundation",
        "SpaceSpec": "core.filesystem.space",
        "SpaceStatusSnapshot": "core.filesystem.space",
        "SpaceUpdatedEventPayload": "core.execution.runtime",
        "TaskCancelledException": "core.foundation",
        "TaskContext": "core.execution.runtime",
        "TaskGroup": "core.surface.sdk.declarative",
        "TaskOutcome": "core.execution.runtime",
        "TaskRef": "core.execution.runtime",
        "WORKSPACE_RELOADED_EVENT": "core.execution.runtime",
        "YscbError": "core.foundation",
        "compile_dag": "core.foundation",
        "define_event": "core.surface.sdk.declarative",
        "on_event": "core.surface.sdk.declarative",
        "on_migrate": "core.surface.sdk.declarative",
        "periodic": "core.surface.sdk.declarative",
        "secret_field": "core.foundation",
        "task": "core.surface.sdk.declarative",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入sdk匯出符號並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    """無參數->回傳含全部延遲匯出符號之模組屬性名清單->供dir()與反射檢視"""
    return sorted({*globals(), *__all__})


__all__: tuple[str, ...] = (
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
)
