"""職責:進階SDK 46符號門面
信任:特權入口驗沙盒權限
並發:唯讀零I/O
"""

from core.execution.runtime import (
    CONFIG_CHANGED_EVENT_ID,
    MODULE_INSTALLED_EVENT_ID,
    MODULE_REMOVING_EVENT_ID,
    SPACE_REGISTRY_CHANGED_EVENT_ID,
    SPACE_UPDATED_EVENT_ID,
    WORKSPACE_RELOADED_EVENT_ID,
    ClientRoutingPolicy,
    ExecutionPriority,
    TaskMetadata,
    YscbModule,
    format_output,
)
from core.filesystem.space import ConsumerCursor, HashPolicy
from core.filesystem.storage import SnapshotReader, StorageOpenOptions, WriteTransaction
from core.filesystem.vfs import VfsCapabilities, VfsStat
from core.foundation import (
    ErrorDetail,
    EventId,
    JsonObject,
    JsonValue,
    LocaleCatalog,
    LogLevel,
    ModuleId,
    NullProfiler,
    Profiler,
    ProfilerNodeSnapshot,
    ProfilerSession,
    SemVer4,
    SnapshotGen,
    StructuredLogger,
    TaskId,
    VersionConstraint,
    is_stat_symlink_or_reparse,
    render_profiler_tree,
)
from core.metadata.contributes import AggregatedContributes, ProvenanceGraph
from core.surface.sdk.client import YscbClient
from core.surface.sdk.client_support import (
    SdkChildDispatcherFactory,
    SdkCoreSessionFactory,
    SdkCoreSessionHandle,
    register_sdk_child_dispatcher_factory,
    register_sdk_core_session_factory,
)
from core.surface.sdk.declarative import InMemoryModule, lookup_compiled_module_contracts

__all__: tuple[str, ...] = (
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
    "is_stat_symlink_or_reparse",
    "lookup_compiled_module_contracts",
    "register_sdk_child_dispatcher_factory",
    "register_sdk_core_session_factory",
    "render_profiler_tree",
)
