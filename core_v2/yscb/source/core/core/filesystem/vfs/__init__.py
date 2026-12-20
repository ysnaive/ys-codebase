"""VFS 子套件公開匯出門面。
職責邊界: 匯出 VfsCapabilities、UriMountTable、ReadonlyPolicy、VfsEchoGuard 與 ScopedVfs/VfsHub; 不做解析或 I/O，隱藏內部鉤子。
信任等級: 公開匯入邊界; 參數不變量由各子模組與 foundation 值物件把關。
並發與跨平台: 純靜態匯出與不可變 __all__，無單例、無鎖且無 I/O。
"""

from core.filesystem.vfs.capabilities import VfsCapabilities, VfsStat
from core.filesystem.vfs.echo import VfsEchoGuard
from core.filesystem.vfs.mount import MountHealthEntry, MountRule, UriMountTable, build_standard_mount_rules
from core.filesystem.vfs.provider import MemoryVfsProvider, PhysicalDirectoryProvider, VfsProvider
from core.filesystem.vfs.readonly import ReadonlyPolicy, ReadonlySyncResult
from core.filesystem.vfs.scoped import AccessPolicy, KernelVfs, ScopedVfs, VfsHub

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
