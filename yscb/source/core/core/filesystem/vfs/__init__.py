"""VFS 子套件公開匯出門面。
職責邊界: 匯出 VfsCapabilities、UriMountTable、ReadonlyPolicy、VfsEchoGuard 與 ScopedVfs/VfsHub; 不做解析或 I/O，隱藏內部鉤子。
信任等級: 公開匯入邊界; 參數不變量由各子模組與 foundation 值物件把關。
並發與跨平台: 受控 PEP 562 按需匯出與不可變 __all__，無單例、無鎖且無 I/O。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.filesystem.vfs.capabilities import VfsCapabilities, VfsStat
    from core.filesystem.vfs.echo import VfsEchoGuard
    from core.filesystem.vfs.mount import MountHealthEntry, MountRule, UriMountTable, build_standard_mount_rules
    from core.filesystem.vfs.policy import AccessPolicy
    from core.filesystem.vfs.provider import MemoryVfsProvider, PhysicalDirectoryProvider, VfsProvider
    from core.filesystem.vfs.readonly import ReadonlyPolicy, ReadonlySyncResult
    from core.filesystem.vfs.scoped import KernelVfs, ScopedVfs, VfsHub

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "AccessPolicy": "core.filesystem.vfs.policy",
        "KernelVfs": "core.filesystem.vfs.scoped",
        "MemoryVfsProvider": "core.filesystem.vfs.provider",
        "MountHealthEntry": "core.filesystem.vfs.mount",
        "MountRule": "core.filesystem.vfs.mount",
        "PhysicalDirectoryProvider": "core.filesystem.vfs.provider",
        "ReadonlyPolicy": "core.filesystem.vfs.readonly",
        "ReadonlySyncResult": "core.filesystem.vfs.readonly",
        "ScopedVfs": "core.filesystem.vfs.scoped",
        "UriMountTable": "core.filesystem.vfs.mount",
        "VfsCapabilities": "core.filesystem.vfs.capabilities",
        "VfsEchoGuard": "core.filesystem.vfs.echo",
        "VfsHub": "core.filesystem.vfs.scoped",
        "VfsProvider": "core.filesystem.vfs.provider",
        "VfsStat": "core.filesystem.vfs.capabilities",
        "build_standard_mount_rules": "core.filesystem.vfs.mount",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入vfs子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__: tuple[str, ...] = (
    "AccessPolicy",
    "KernelVfs",
    "MemoryVfsProvider",
    "MountHealthEntry",
    "MountRule",
    "PhysicalDirectoryProvider",
    "ReadonlyPolicy",
    "ReadonlySyncResult",
    "ScopedVfs",
    "UriMountTable",
    "VfsCapabilities",
    "VfsEchoGuard",
    "VfsHub",
    "VfsProvider",
    "VfsStat",
    "build_standard_mount_rules",
)
