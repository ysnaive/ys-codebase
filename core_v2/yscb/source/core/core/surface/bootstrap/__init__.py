"""職責邊界：組裝根門面，重匯出內核、系統模組與DTO並註冊CLI/SDK工廠；無實作。
信任等級：純匯出與回呼綁定，輸入由下游模組驗證。
並發與I/O：註冊冪等安全，零I/O，支援拔除測試。
"""

from functools import partial

from core.execution.runtime import (
    ConfigChangedEventPayload,
    ModuleLifecycleEventPayload,
    SpaceUpdatedEventPayload,
)
from core.metadata.contributes import (
    CoreSpaceContribution,
    CoreUriSchemeContribution,
)
from core.surface.bootstrap.factory import (
    WorkspaceKernel,
    WorkspaceKernelFactory,
)
from core.surface.bootstrap.lazy_sessions import open_sdk_child_dispatcher_pool
from core.surface.bootstrap.provider_adapter import (
    DEFAULT_PROVIDER_URL,
    DEFAULT_SELF_UPDATE_URL,
    ModuleProviderAdapter,
)
from core.surface.bootstrap.system_contracts import (
    ClearDynamicSpaceInput,
    CompileContractsInput,
    CompileContractsOutput,
    ConfigChangedTriggerInput,
    ConfigGetInput,
    ConfigInspectInput,
    ConfigModuleOptInput,
    ConfigSetInput,
    ConfigUnsetInput,
    ContributesCheckInput,
    ContributesInspectInput,
    DaemonReloadInput,
    DaemonStartInput,
    DaemonStopInput,
    EnvCheckInput,
    EnvGcInput,
    EnvRepairInput,
    FileLockPathOptInput,
    FileLockPathReqInput,
    FsCleanInput,
    FsDiffInput,
    FsHashInput,
    FsLsInput,
    FsMatchInput,
    FsScanInput,
    FsSpaceOptInput,
    FsSpacesInput,
    PackageInstallInput,
    PackageListInput,
    PackagePurgeInput,
    PackageRemoveInput,
    PackageRestoreInput,
    PackageRollbackInput,
    PackageUpdateInput,
    SetDynamicSpaceInput,
    SpaceAckCursorInput,
    SpaceDiffInput,
    SpaceFilesInput,
    SpaceListInput,
    SpaceMatchSpacesInput,
    SpaceResetCursorInput,
    SpaceResolveUriInput,
    SpaceScanInput,
    SpaceStatusInput,
    SystemKernelPort,
    SystemResultView,
    TasksListInput,
    UriFromPathInput,
    UriResolveInput,
    WatcherTriggerInput,
    bind_system_kernel,
    lookup_active_system_kernel,
    unbind_system_kernel,
)
from core.surface.bootstrap.system_groups import (
    ConfigContributesTaskGroup,
    EnvTaskGroup,
    SpaceGitignoreTaskGroup,
    VfsReadonlyTaskGroup,
)
from core.surface.bootstrap.system_module import CoreSystemModule
from core.surface.bootstrap.system_pkg_ops import (
    DaemonTaskGroup,
    PackageTaskGroup,
)
from core.surface.cli import register_cli_kernel_factory
from core.surface.sdk.advanced import (
    register_sdk_child_dispatcher_factory,
    register_sdk_core_session_factory,
)

register_cli_kernel_factory(
    WorkspaceKernelFactory.open_cli_session,
    builtin_indices_fn=WorkspaceKernelFactory.builtin_cli_indices,
)
register_sdk_core_session_factory(WorkspaceKernelFactory.open_sdk_core_session)
register_sdk_child_dispatcher_factory(
    partial(open_sdk_child_dispatcher_pool, kernel_cls=WorkspaceKernel, kernel_type=WorkspaceKernel)
)

__all__: tuple[str, ...] = (
    "ClearDynamicSpaceInput",
    "CompileContractsInput",
    "CompileContractsOutput",
    "ConfigChangedEventPayload",
    "ConfigChangedTriggerInput",
    "ConfigContributesTaskGroup",
    "ConfigGetInput",
    "ConfigInspectInput",
    "ConfigModuleOptInput",
    "ConfigSetInput",
    "ConfigUnsetInput",
    "ContributesCheckInput",
    "ContributesInspectInput",
    "CoreSpaceContribution",
    "CoreSystemModule",
    "CoreUriSchemeContribution",
    "DEFAULT_PROVIDER_URL",
    "DEFAULT_SELF_UPDATE_URL",
    "DaemonReloadInput",
    "DaemonStartInput",
    "DaemonStopInput",
    "DaemonTaskGroup",
    "EnvCheckInput",
    "EnvGcInput",
    "EnvRepairInput",
    "EnvTaskGroup",
    "FileLockPathOptInput",
    "FileLockPathReqInput",
    "FsCleanInput",
    "FsDiffInput",
    "FsHashInput",
    "FsLsInput",
    "FsMatchInput",
    "FsScanInput",
    "FsSpaceOptInput",
    "FsSpacesInput",
    "ModuleLifecycleEventPayload",
    "ModuleProviderAdapter",
    "PackageInstallInput",
    "PackageListInput",
    "PackagePurgeInput",
    "PackageRemoveInput",
    "PackageRestoreInput",
    "PackageRollbackInput",
    "PackageTaskGroup",
    "PackageUpdateInput",
    "SetDynamicSpaceInput",
    "SpaceAckCursorInput",
    "SpaceDiffInput",
    "SpaceFilesInput",
    "SpaceGitignoreTaskGroup",
    "SpaceListInput",
    "SpaceMatchSpacesInput",
    "SpaceResetCursorInput",
    "SpaceResolveUriInput",
    "SpaceScanInput",
    "SpaceStatusInput",
    "SpaceUpdatedEventPayload",
    "SystemKernelPort",
    "SystemResultView",
    "TasksListInput",
    "UriFromPathInput",
    "UriResolveInput",
    "VfsReadonlyTaskGroup",
    "WatcherTriggerInput",
    "WorkspaceKernel",
    "WorkspaceKernelFactory",
    "bind_system_kernel",
    "lookup_active_system_kernel",
    "unbind_system_kernel",
)
