"""職責邊界：統一重匯出 core.filesystem.fs 底層實體檔案系統安全原語（原子寫入與無連結樹同步 atomic、跨行程建議鎖 lock、去抖動輪詢監看器 watcher）；不處理語意 URI 路由、VFS 唯讀遮罩或空間配額治理。
信任等級：以 *_raw_path 命名之探針接受未驗證外部路徑字串並攔截 NUL/非法區段/Symlink；凡執行寫入、鎖定或目錄監看之 API 皆要求傳入已正規化之 HostPath 並於 I/O 前後複驗無連結不變量。
並發與跨平台 I/O 不變量：模組匯入無狀態；鎖升降級嚴守 .upg -> .xchg -> 主鎖順序防死鎖，輪詢監看嚴守 _callback_lock -> _scan_lock -> _state_lock 鎖序，並統一封裝 POSIX O_NOFOLLOW/flock/目錄 fsync 與 Win32 Reparse Tag/SDDL DACL/LockFileEx 退避重試。
"""

from core.filesystem.fs.atomic import (
    IGNORED_FS_PREFIXES,
    MAX_JSON_FILE_BYTES,
    BeforeReplaceHook,
    assert_no_symlink_raw_path,
    atomic_write_bytes,
    atomic_write_json,
    ensure_private_dir,
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_atomic_staging_filename,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_child_dir,
    resolve_contained_subpath,
    silent_unlink,
    silent_unlink_contained,
    sync_tree_from_manifest,
    try_resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.filesystem.fs.lock import (
    FileLock,
    try_acquire_contained_lock,
)
from core.filesystem.fs.watcher import (
    DEFAULT_WATCHER_IGNORED_DIRS,
    EchoSuppressionHook,
    PollingDirectoryWatcher,
)

__all__ = (
    "BeforeReplaceHook",
    "DEFAULT_WATCHER_IGNORED_DIRS",
    "EchoSuppressionHook",
    "FileLock",
    "IGNORED_FS_PREFIXES",
    "MAX_JSON_FILE_BYTES",
    "PollingDirectoryWatcher",
    "assert_no_symlink_raw_path",
    "atomic_write_bytes",
    "atomic_write_json",
    "ensure_private_dir",
    "has_symlink_raw_path",
    "hash_nofollow_regular_sha256",
    "is_atomic_staging_filename",
    "is_contained_nonsymlink_path",
    "is_symlink_or_reparse",
    "read_json_dict",
    "read_nofollow_regular_bytes",
    "resolve_contained_child_dir",
    "resolve_contained_subpath",
    "silent_unlink",
    "silent_unlink_contained",
    "sync_tree_from_manifest",
    "try_acquire_contained_lock",
    "try_resolve_contained_subpath",
    "walk_nonsymlink_dir_tree",
)
