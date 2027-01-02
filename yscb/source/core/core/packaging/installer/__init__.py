"""職責:匯出installer契約;無實作
信任:純門面,驗證委子模組
不變量:__all__對齊規格,受控PEP 562按需匯入,零可變態
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.packaging.installer.deployer import AtomicPackageDeployer
    from core.packaging.installer.engine import OfflinePackageEngine
    from core.packaging.installer.tx_guard import MigrationRollbackHandle
    from core.packaging.installer.mirror import MirrorStore
    from core.packaging.installer.models import (
        DeploymentReport,
        IndexReleaseRecord,
        PackageRequest,
        PurgeLevel,
        RemoteModuleIndex,
        UpdateCandidate,
        UpdateCheckReport,
        UpgradeTransition,
    )
    from core.packaging.installer.provider import ProviderClient
    from core.packaging.installer.solver import (
        reconcile_installed_dependencies,
        resolve_install_plan,
    )
    from core.packaging.installer.update_checker import UpdateChecker

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "AtomicPackageDeployer": "core.packaging.installer.deployer",
        "DeploymentReport": "core.packaging.installer.models",
        "IndexReleaseRecord": "core.packaging.installer.models",
        "MigrationRollbackHandle": "core.packaging.installer.tx_guard",
        "MirrorStore": "core.packaging.installer.mirror",
        "OfflinePackageEngine": "core.packaging.installer.engine",
        "PackageRequest": "core.packaging.installer.models",
        "ProviderClient": "core.packaging.installer.provider",
        "PurgeLevel": "core.packaging.installer.models",
        "RemoteModuleIndex": "core.packaging.installer.models",
        "UpdateCandidate": "core.packaging.installer.models",
        "UpdateCheckReport": "core.packaging.installer.models",
        "UpdateChecker": "core.packaging.installer.update_checker",
        "UpgradeTransition": "core.packaging.installer.models",
        "reconcile_installed_dependencies": "core.packaging.installer.solver",
        "resolve_install_plan": "core.packaging.installer.solver",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入installer匯出符號並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    """無參數->回傳含全部延遲匯出符號之模組屬性名清單->供dir()與反射檢視"""
    return sorted({*globals(), *__all__})


__all__ = (
    "AtomicPackageDeployer",
    "DeploymentReport",
    "IndexReleaseRecord",
    "MigrationRollbackHandle",
    "MirrorStore",
    "OfflinePackageEngine",
    "PackageRequest",
    "ProviderClient",
    "PurgeLevel",
    "RemoteModuleIndex",
    "UpdateCandidate",
    "UpdateCheckReport",
    "UpdateChecker",
    "UpgradeTransition",
    "reconcile_installed_dependencies",
    "resolve_install_plan",
)
