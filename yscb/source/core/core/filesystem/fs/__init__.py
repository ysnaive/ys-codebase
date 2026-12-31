"""職責邊界：統一重匯出 core.filesystem.fs 底層實體檔案系統安全原語（原子寫入與無連結樹同步 atomic、跨行程建議鎖 lock、去抖動輪詢監看器 watcher）；不處理語意 URI 路由、VFS 唯讀遮罩或空間配額治理。
信任等級：以 *_raw_path 命名之探針接受未驗證外部路徑字串並攔截 NUL/非法區段/Symlink；凡執行寫入、鎖定或目錄監看之 API 皆要求傳入已正規化之 HostPath 並於 I/O 前後複驗無連結不變量。
並發與跨平台 I/O 不變量：模組採受控 PEP 562 按需匯入；單檔鎖升降級以 `.upg` 預約鎖防雙共享死鎖，輪詢監看嚴守 `_callback_lock -> _scan_lock -> _state_lock` 鎖序，並統一封裝 POSIX `O_NOFOLLOW`/`flock`/目錄 `fsync` 與 Win32 基本重解析點/`LockFileEx` 退避重試。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.filesystem.fs.atomic import (
        IGNORED_FS_PREFIXES,
        MAX_JSON_FILE_BYTES,
        BeforeReplaceHook,
        assert_no_symlink_raw_path,
        atomic_write_bytes,
        atomic_write_json,
        atomic_write_stream,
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
        robust_rmtree_nofollow,
        silent_unlink,
        silent_unlink_contained,
        sync_tree_from_manifest,
        try_resolve_contained_subpath,
        walk_nonsymlink_dir_tree,
    )
    from core.filesystem.fs.lock import FileLock, try_acquire_contained_lock
    from core.filesystem.fs.watcher import EchoSuppressionHook, PollingDirectoryWatcher

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "BeforeReplaceHook": "core.filesystem.fs.atomic",
        "EchoSuppressionHook": "core.filesystem.fs.watcher",
        "FileLock": "core.filesystem.fs.lock",
        "IGNORED_FS_PREFIXES": "core.filesystem.fs.atomic",
        "MAX_JSON_FILE_BYTES": "core.filesystem.fs.atomic",
        "PollingDirectoryWatcher": "core.filesystem.fs.watcher",
        "assert_no_symlink_raw_path": "core.filesystem.fs.atomic",
        "atomic_write_bytes": "core.filesystem.fs.atomic",
        "atomic_write_json": "core.filesystem.fs.atomic",
        "atomic_write_stream": "core.filesystem.fs.atomic",
        "ensure_private_dir": "core.filesystem.fs.atomic",
        "has_symlink_raw_path": "core.filesystem.fs.atomic",
        "hash_nofollow_regular_sha256": "core.filesystem.fs.atomic",
        "is_atomic_staging_filename": "core.filesystem.fs.atomic",
        "is_contained_nonsymlink_path": "core.filesystem.fs.atomic",
        "is_symlink_or_reparse": "core.filesystem.fs.atomic",
        "read_json_dict": "core.filesystem.fs.atomic",
        "read_nofollow_regular_bytes": "core.filesystem.fs.atomic",
        "resolve_contained_child_dir": "core.filesystem.fs.atomic",
        "resolve_contained_subpath": "core.filesystem.fs.atomic",
        "robust_rmtree_nofollow": "core.filesystem.fs.atomic",
        "silent_unlink": "core.filesystem.fs.atomic",
        "silent_unlink_contained": "core.filesystem.fs.atomic",
        "sync_tree_from_manifest": "core.filesystem.fs.atomic",
        "try_acquire_contained_lock": "core.filesystem.fs.lock",
        "try_resolve_contained_subpath": "core.filesystem.fs.atomic",
        "walk_nonsymlink_dir_tree": "core.filesystem.fs.atomic",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入fs子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__ = (
    "BeforeReplaceHook",
    "EchoSuppressionHook",
    "FileLock",
    "IGNORED_FS_PREFIXES",
    "MAX_JSON_FILE_BYTES",
    "PollingDirectoryWatcher",
    "assert_no_symlink_raw_path",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_stream",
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
    "robust_rmtree_nofollow",
    "silent_unlink",
    "silent_unlink_contained",
    "sync_tree_from_manifest",
    "try_acquire_contained_lock",
    "try_resolve_contained_subpath",
    "walk_nonsymlink_dir_tree",
)
