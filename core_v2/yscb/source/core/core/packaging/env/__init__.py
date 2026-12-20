"""職責：匯出環境池、探針、GC與租約鎖門面，不含安裝調度。
信任：參數由子模組HostPath與EnvSpec驗證。
不變量：載入零I/O無可變態，同步委派FileLock。
"""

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
)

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
    "touch_env_last_used",
)
