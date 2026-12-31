"""職責:匯出WorkspaceDaemon/控制負載/單飛啟動器/觸發器門面
信任:RPC經Codec校驗,建構受守門
並發:受控PEP 562按需匯入,守daemon鎖/spawn鎖/_cond階層
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.execution.daemon.contracts import (
        DaemonQuiesceControl,
        DaemonReloadControl,
        DaemonResumeControl,
        DaemonStatusSnapshot,
        DaemonStopControl,
        DaemonWatcherConfig,
    )
    from core.execution.daemon.scheduler import (
        IdleTtlMonitor,
        PeriodicTriggerLoop,
    )
    from core.execution.daemon.service import WorkspaceDaemon
    from core.execution.daemon.spawn_probe import (
        REAP_THRESHOLD,
        SingleFlightDaemonSpawner,
        bind_daemon_pid,
        env_fingerprint,
        inspect_spawn_probe,
        is_reaping_env,
        mark_clean_exit,
        record_spawn,
    )
    from core.execution.rpc import query_daemon_control

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "DaemonQuiesceControl": "core.execution.daemon.contracts",
        "DaemonReloadControl": "core.execution.daemon.contracts",
        "DaemonResumeControl": "core.execution.daemon.contracts",
        "DaemonStatusSnapshot": "core.execution.daemon.contracts",
        "DaemonStopControl": "core.execution.daemon.contracts",
        "DaemonWatcherConfig": "core.execution.daemon.contracts",
        "IdleTtlMonitor": "core.execution.daemon.scheduler",
        "PeriodicTriggerLoop": "core.execution.daemon.scheduler",
        "REAP_THRESHOLD": "core.execution.daemon.spawn_probe",
        "SingleFlightDaemonSpawner": "core.execution.daemon.spawn_probe",
        "WorkspaceDaemon": "core.execution.daemon.service",
        "bind_daemon_pid": "core.execution.daemon.spawn_probe",
        "env_fingerprint": "core.execution.daemon.spawn_probe",
        "inspect_spawn_probe": "core.execution.daemon.spawn_probe",
        "is_reaping_env": "core.execution.daemon.spawn_probe",
        "mark_clean_exit": "core.execution.daemon.spawn_probe",
        "query_daemon_control": "core.execution.rpc",
        "record_spawn": "core.execution.daemon.spawn_probe",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入daemon匯出符號並快取->回屬性值|拋AttributeError"""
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
    "DaemonQuiesceControl",
    "DaemonReloadControl",
    "DaemonResumeControl",
    "DaemonStatusSnapshot",
    "DaemonStopControl",
    "DaemonWatcherConfig",
    "IdleTtlMonitor",
    "PeriodicTriggerLoop",
    "REAP_THRESHOLD",
    "SingleFlightDaemonSpawner",
    "WorkspaceDaemon",
    "bind_daemon_pid",
    "env_fingerprint",
    "inspect_spawn_probe",
    "is_reaping_env",
    "mark_clean_exit",
    "query_daemon_control",
    "record_spawn",
)
