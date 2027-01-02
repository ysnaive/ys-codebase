"""職責：匯出環境池、探針、GC與租約鎖門面，不含安裝調度。
信任：參數由子模組HostPath與EnvSpec驗證。
不變量：受控PEP 562按需匯入，載入零I/O無可變態，同步委派FileLock。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.packaging.env.gc import EnvGarbageCollector
    from core.packaging.env.pool import (
        ImmutableVenvPool,
        acquire_env_lease_for_python,
        acquire_env_shared_lease,
        touch_env_last_used,
    )
    from core.packaging.env.probe import EnvHealthProbe
    from core.packaging.env.spec import (
        EnvBuildResult,
        EnvGcPolicy,
        EnvGcResult,
        EnvHealthReport,
        EnvMetadata,
        EnvSpec,
        env_compute_spec_from_deps,
        env_probe_ready_python,
        env_resolve_manifest_specs,
    )

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "EnvBuildResult": "core.packaging.env.spec",
        "EnvGarbageCollector": "core.packaging.env.gc",
        "EnvGcPolicy": "core.packaging.env.spec",
        "EnvGcResult": "core.packaging.env.spec",
        "EnvHealthProbe": "core.packaging.env.probe",
        "EnvHealthReport": "core.packaging.env.spec",
        "EnvMetadata": "core.packaging.env.spec",
        "EnvSpec": "core.packaging.env.spec",
        "ImmutableVenvPool": "core.packaging.env.pool",
        "acquire_env_lease_for_python": "core.packaging.env.pool",
        "acquire_env_shared_lease": "core.packaging.env.pool",
        "env_compute_spec_from_deps": "core.packaging.env.spec",
        "env_probe_ready_python": "core.packaging.env.spec",
        "env_resolve_manifest_specs": "core.packaging.env.spec",
        "touch_env_last_used": "core.packaging.env.pool",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入env匯出符號並快取->回屬性值|拋AttributeError"""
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
    "EnvBuildResult",
    "EnvGarbageCollector",
    "EnvGcPolicy",
    "EnvGcResult",
    "EnvHealthProbe",
    "EnvHealthReport",
    "EnvMetadata",
    "EnvSpec",
    "ImmutableVenvPool",
    "acquire_env_lease_for_python",
    "acquire_env_shared_lease",
    "env_compute_spec_from_deps",
    "env_probe_ready_python",
    "env_resolve_manifest_specs",
    "touch_env_last_used",
)
