"""VFS 掛載能力旗標與正規化狀態值物件。
職責邊界: 定義 VfsCapabilities 與不可變 VfsStat; 不執行 OS stat 或權限裁決。
信任等級: 公開值物件邊界，建構期驗純 bool 與 >=0 純 int，擋 bool 冒充 int。
並發與跨平台: Flag 與 frozen slots 不可變且無鎖，統一 Windows/POSIX 狀態。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Flag, auto

from core.foundation.primitives import require_pure_bool, require_pure_int


class VfsCapabilities(Flag):
    """描述掛載讀寫、持久化、Git 追蹤、列舉與實體路徑特性的不可變 Flag; 支援 & 單調收緊權限。"""

    NONE = 0
    READABLE = auto()
    WRITABLE = auto()
    PERSISTENT = auto()
    GIT_TRACKED = auto()
    ENUMERABLE = auto()
    PHYSICAL_PATH = auto()


@dataclass(frozen=True, slots=True)
class VfsStat:
    """跨平台 VFS 狀態快照; Post-init: 布林欄為純 bool 且 size_bytes/mtime_ns/ino 為 >=0 純 int。"""

    exists: bool
    is_dir: bool
    is_readonly: bool
    size_bytes: int
    mtime_ns: int
    ino: int

    # Why: bool 繼承 int，須顯式驗純型別防布林混入數值欄。
    def __post_init__(self) -> None:
        """六欄位值 -> require_pure_bool/int 拒 bool 混充 int 及負值 -> 違規拋錯。"""
        require_pure_bool(self.exists, "VfsStat.exists")
        require_pure_bool(self.is_dir, "VfsStat.is_dir")
        require_pure_bool(self.is_readonly, "VfsStat.is_readonly")
        require_pure_int(self.size_bytes, "VfsStat.size_bytes", min_val=0, max_val=None)
        require_pure_int(self.mtime_ns, "VfsStat.mtime_ns", min_val=0, max_val=None)
        require_pure_int(self.ino, "VfsStat.ino", min_val=0, max_val=None)
