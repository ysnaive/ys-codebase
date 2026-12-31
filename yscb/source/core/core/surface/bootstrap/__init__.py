"""職責邊界：組裝根門面，以受控PEP 562按需匯出內核、系統模組與DTO並延遲綁定CLI/SDK工廠；無實作。
信任等級：純匯出與回呼綁定，輸入由下游模組驗證。
並發與I/O：註冊冪等安全，零I/O，支援拔除測試。
"""

from __future__ import annotations

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING, Optional, Sequence, cast

import core.foundation as _fnd
import core.surface.cli as _cli
from core.surface.cli import register_cli_kernel_factory
import core.surface.sdk.advanced as _sdk_adv
from core.surface.sdk.advanced import (
    register_sdk_child_dispatcher_factory,
    register_sdk_core_session_factory,
)

if TYPE_CHECKING:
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
    from core.surface.sdk.declarative import ConfigSetInput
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
        SpaceDiffBatchInput,
        SpaceDiffInput,
        SpaceFilesBatchInput,
        SpaceFilesInput,
        SpaceListInput,
        SpaceMatchSpacesInput,
        SpaceResetCursorInput,
        SpaceResolveUriInput,
        SpaceResolveUrisInput,
        SpaceScanBatchInput,
        SpaceScanInput,
        SpaceStatusBatchInput,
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

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "ClearDynamicSpaceInput": "core.surface.bootstrap.system_contracts",
        "CompileContractsInput": "core.surface.bootstrap.system_contracts",
        "CompileContractsOutput": "core.surface.bootstrap.system_contracts",
        "ConfigChangedEventPayload": "core.execution.runtime",
        "ConfigChangedTriggerInput": "core.surface.bootstrap.system_contracts",
        "ConfigContributesTaskGroup": "core.surface.bootstrap.system_groups",
        "ConfigGetInput": "core.surface.bootstrap.system_contracts",
        "ConfigInspectInput": "core.surface.bootstrap.system_contracts",
        "ConfigModuleOptInput": "core.surface.bootstrap.system_contracts",
        "ConfigSetInput": "core.surface.sdk.declarative",
        "ConfigUnsetInput": "core.surface.bootstrap.system_contracts",
        "ContributesCheckInput": "core.surface.bootstrap.system_contracts",
        "ContributesInspectInput": "core.surface.bootstrap.system_contracts",
        "CoreSpaceContribution": "core.metadata.contributes",
        "CoreSystemModule": "core.surface.bootstrap.system_module",
        "CoreUriSchemeContribution": "core.metadata.contributes",
        "DEFAULT_PROVIDER_URL": "core.surface.bootstrap.provider_adapter",
        "DEFAULT_SELF_UPDATE_URL": "core.surface.bootstrap.provider_adapter",
        "DaemonReloadInput": "core.surface.bootstrap.system_contracts",
        "DaemonStartInput": "core.surface.bootstrap.system_contracts",
        "DaemonStopInput": "core.surface.bootstrap.system_contracts",
        "DaemonTaskGroup": "core.surface.bootstrap.system_pkg_ops",
        "EnvCheckInput": "core.surface.bootstrap.system_contracts",
        "EnvGcInput": "core.surface.bootstrap.system_contracts",
        "EnvRepairInput": "core.surface.bootstrap.system_contracts",
        "EnvTaskGroup": "core.surface.bootstrap.system_groups",
        "FileLockPathOptInput": "core.surface.bootstrap.system_contracts",
        "FileLockPathReqInput": "core.surface.bootstrap.system_contracts",
        "FsCleanInput": "core.surface.bootstrap.system_contracts",
        "FsDiffInput": "core.surface.bootstrap.system_contracts",
        "FsHashInput": "core.surface.bootstrap.system_contracts",
        "FsLsInput": "core.surface.bootstrap.system_contracts",
        "FsMatchInput": "core.surface.bootstrap.system_contracts",
        "FsScanInput": "core.surface.bootstrap.system_contracts",
        "FsSpaceOptInput": "core.surface.bootstrap.system_contracts",
        "FsSpacesInput": "core.surface.bootstrap.system_contracts",
        "ModuleLifecycleEventPayload": "core.execution.runtime",
        "ModuleProviderAdapter": "core.surface.bootstrap.provider_adapter",
        "PackageInstallInput": "core.surface.bootstrap.system_contracts",
        "PackageListInput": "core.surface.bootstrap.system_contracts",
        "PackagePurgeInput": "core.surface.bootstrap.system_contracts",
        "PackageRemoveInput": "core.surface.bootstrap.system_contracts",
        "PackageRestoreInput": "core.surface.bootstrap.system_contracts",
        "PackageRollbackInput": "core.surface.bootstrap.system_contracts",
        "PackageTaskGroup": "core.surface.bootstrap.system_pkg_ops",
        "PackageUpdateInput": "core.surface.bootstrap.system_contracts",
        "SetDynamicSpaceInput": "core.surface.bootstrap.system_contracts",
        "SpaceAckCursorInput": "core.surface.bootstrap.system_contracts",
        "SpaceDiffBatchInput": "core.surface.bootstrap.system_contracts",
        "SpaceDiffInput": "core.surface.bootstrap.system_contracts",
        "SpaceFilesBatchInput": "core.surface.bootstrap.system_contracts",
        "SpaceFilesInput": "core.surface.bootstrap.system_contracts",
        "SpaceGitignoreTaskGroup": "core.surface.bootstrap.system_groups",
        "SpaceListInput": "core.surface.bootstrap.system_contracts",
        "SpaceMatchSpacesInput": "core.surface.bootstrap.system_contracts",
        "SpaceResetCursorInput": "core.surface.bootstrap.system_contracts",
        "SpaceResolveUriInput": "core.surface.bootstrap.system_contracts",
        "SpaceResolveUrisInput": "core.surface.bootstrap.system_contracts",
        "SpaceScanBatchInput": "core.surface.bootstrap.system_contracts",
        "SpaceScanInput": "core.surface.bootstrap.system_contracts",
        "SpaceStatusBatchInput": "core.surface.bootstrap.system_contracts",
        "SpaceStatusInput": "core.surface.bootstrap.system_contracts",
        "SpaceUpdatedEventPayload": "core.execution.runtime",
        "SystemKernelPort": "core.surface.bootstrap.system_contracts",
        "SystemResultView": "core.surface.bootstrap.system_contracts",
        "TasksListInput": "core.surface.bootstrap.system_contracts",
        "UriFromPathInput": "core.surface.bootstrap.system_contracts",
        "UriResolveInput": "core.surface.bootstrap.system_contracts",
        "VfsReadonlyTaskGroup": "core.surface.bootstrap.system_groups",
        "WatcherTriggerInput": "core.surface.bootstrap.system_contracts",
        "WorkspaceKernel": "core.surface.bootstrap.factory",
        "WorkspaceKernelFactory": "core.surface.bootstrap.factory",
        "bind_system_kernel": "core.surface.bootstrap.system_contracts",
        "lookup_active_system_kernel": "core.surface.bootstrap.system_contracts",
        "unbind_system_kernel": "core.surface.bootstrap.system_contracts",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入bootstrap匯出符號並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    """無參數->回傳含全部延遲匯出符號之模組屬性名清單->供dir()與反射檢視"""
    return sorted({*globals(), *__all__})


def _lazy_open_cli_session(
    host_dir: _fnd.HostPath,
    yscb_root: _fnd.HostPath,
    force_cold: bool = False,
    *,
    yscb_script_path: Optional[_fnd.HostPath] = None,
) -> _cli.CliKernelSession:
    """入目錄與冷啟動旗標->按需載入WorkspaceKernelFactory開啟CLI會話->回CliKernelSession"""
    fac = cast("type[WorkspaceKernelFactory]", __getattr__("WorkspaceKernelFactory"))
    return fac.open_cli_session(host_dir, yscb_root, force_cold, yscb_script_path=yscb_script_path)


def _lazy_builtin_cli_indices() -> Sequence[_cli.ModuleTasksIndex]:
    """無參數->按需載入WorkspaceKernelFactory編譯內建Core索引->回Sequence[ModuleTasksIndex]"""
    fac = cast("type[WorkspaceKernelFactory]", __getattr__("WorkspaceKernelFactory"))
    return fac.builtin_cli_indices()


def _lazy_open_sdk_core_session(host_dir: _fnd.HostPath, yscb_root: _fnd.HostPath) -> _sdk_adv.SdkCoreSessionHandle:
    """入目錄->按需載入WorkspaceKernelFactory開啟SDK核心會話->回SdkCoreSessionHandle"""
    fac = cast("type[WorkspaceKernelFactory]", __getattr__("WorkspaceKernelFactory"))
    return fac.open_sdk_core_session(host_dir, yscb_root)


def _lazy_open_sdk_child_dispatcher(
    host_dir: Optional[_fnd.HostPath],
    yscb_root: _fnd.HostPath,
) -> tuple[object, object]:
    """入目錄->按需載入WorkspaceKernelFactory建立子工作區派發池->回(resolver, close)"""
    fac = cast("type[WorkspaceKernelFactory]", __getattr__("WorkspaceKernelFactory"))
    return fac.open_sdk_child_dispatcher_pool(host_dir, yscb_root)


register_cli_kernel_factory(
    _lazy_open_cli_session,
    builtin_indices_fn=_lazy_builtin_cli_indices,
)
register_sdk_core_session_factory(_lazy_open_sdk_core_session)
register_sdk_child_dispatcher_factory(
    cast("_sdk_adv.SdkChildDispatcherFactory", _lazy_open_sdk_child_dispatcher)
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
    "SpaceDiffBatchInput",
    "SpaceDiffInput",
    "SpaceFilesBatchInput",
    "SpaceFilesInput",
    "SpaceGitignoreTaskGroup",
    "SpaceListInput",
    "SpaceMatchSpacesInput",
    "SpaceResetCursorInput",
    "SpaceResolveUriInput",
    "SpaceResolveUrisInput",
    "SpaceScanBatchInput",
    "SpaceScanInput",
    "SpaceStatusBatchInput",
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
