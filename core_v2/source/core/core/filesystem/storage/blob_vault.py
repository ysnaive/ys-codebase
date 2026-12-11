"""二進位庫：於 storage.local:// 提供 SHA-256 CAS 與 Keyed 存取。
職責：負責原子寫入、防 symlink 讀、刪空目錄與 GC；不管跨庫交易。
信任：ScopedVfs/HostPath 已驗；ref/key/bytes 與節點逐次重驗。
並發：RLock 序列化寫刪與 GC；O_NOFOLLOW|O_NONBLOCK 驗 inode，NT 重試。
"""

from __future__ import annotations

import errno
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import BinaryIO, Final, Optional

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    assert_no_symlink_raw_path,
    atomic_write_bytes,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    is_atomic_staging_filename,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.filesystem.storage.database import stg_verify_local_storage_target
from core.filesystem.vfs import ScopedVfs
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    SemanticUri,
    require_pure_str,
    require_typed_frozenset,
    validate_relative_segment,
)

_STG_SHA256_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
_STG_CAS_SHARD_SEG_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{2}$")
_STG_CAS_FULL_SEG_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{64}(?:\.blob)?$")
# Why: O_NOFOLLOW|O_NONBLOCK 防路徑被換成 FIFO 阻塞。
_STG_BLOB_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | (os.O_BINARY if IS_WINDOWS else (os.O_NOFOLLOW | os.O_NONBLOCK))
)


def _stg_is_transient_blob_name(name: str) -> bool:
    """name:str -> 比對 IGNORED_FS_PREFIXES、is_atomic_staging_filename 與 '.tmp_'，無 I/O -> 回傳 bool 不拋錯。"""
    return (
        name.startswith(IGNORED_FS_PREFIXES)
        or is_atomic_staging_filename(name)
        or ".tmp_" in name
    )


def _stg_parse_ref_segments(raw_ref: str, *, label: str) -> tuple[str, ...]:
    """raw_ref:str,label -> 驗純 str、POSIX 區段與非暫態名，無 I/O -> 回傳 tuple[str,...]；違規拋 TypeError/ACCESS_DENIED。"""
    require_pure_str(raw_ref, label)
    if not raw_ref or "\\" in raw_ref or raw_ref.startswith("/") or raw_ref.endswith("/"):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid {label} {raw_ref!r}: expected normalized POSIX relative blob reference.",
            remediation="Pass a relative blob reference returned by put_content_addressed() or put_keyed().",
        )
    parts = tuple(raw_ref.split("/"))
    if any(not p for p in parts):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid {label} {raw_ref!r}: empty path segments are forbidden.",
            remediation="Remove consecutive slashes from blob references.",
        )
    for seg in parts:
        if _stg_is_transient_blob_name(seg):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Invalid {label} {raw_ref!r}: transient staging names are reserved.",
                remediation="Use regular non-staging blob names.",
            )
        try:
            validate_relative_segment(seg, label=label)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Invalid {label} {raw_ref!r}: {exc}",
                remediation="Use safe relative path segments without '..' or reserved characters.",
            ) from exc
    return parts


def _stg_resolve_vault_subpath(root_path: HostPath, parts: tuple[str, ...], raw_ref: str) -> HostPath:
    """root_path:HostPath,parts,raw_ref -> resolve_contained_subpath 驗無 symlink -> 回傳 HostPath；違規拋 ACCESS_DENIED。"""
    try:
        return resolve_contained_subpath(root_path, *parts)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.ACCESS_DENIED:
            raise
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Refusing unsafe or symlinked blob path {raw_ref!r}: {exc.detail.message}",
            remediation="Ensure 'storage.local://' contains no symbolic links or reparse points.",
        ) from exc


# Why: NT 防毒短暫鎖檔時 unlink 拋 PermissionError，需重試。
def _stg_unlink_with_nt_retry(raw_path: str) -> bool:
    """raw_path:str -> os.unlink 刪檔，NT PermissionError 重試 6 次 -> 已刪 True、缺檔 False；耗盡拋 OSError。"""
    for attempt in range(6):
        try:
            os.unlink(raw_path)
            return True
        except FileNotFoundError:
            return False
        except PermissionError:
            if not IS_WINDOWS or attempt == 5:
                raise
            time.sleep(0.01 * (attempt + 1))
    return False


def _stg_prune_empty_parents(leaf_parent: Path, root_dir: Path) -> None:
    """leaf_parent:Path,root_dir:Path -> normcase/commonpath 向上 os.rmdir 至 root_dir -> 回傳 None 忽略 OSError。"""
    norm_root = os.path.normcase(str(root_dir))
    cur = leaf_parent
    while os.path.normcase(str(cur)) != norm_root:
        try:
            if os.path.commonpath([norm_root, os.path.normcase(str(cur))]) != norm_root:
                return
            os.rmdir(cur)
        except (OSError, ValueError):
            return
        cur = cur.parent


class BlobVault:
    """storage.local:// CAS/Keyed 庫。Post-init: _root_path 無 symlink；_lock(RLock) 保寫刪與 GC。"""

    def __init__(self, vfs: ScopedVfs, root_uri: SemanticUri | str) -> None:
        """vfs:ScopedVfs,root_uri -> 驗 storage.local:// 目錄、mkdir 與無 symlink，建 RLock -> 回傳 None；違規拋 TypeError/YscbError。"""
        bound_uri, phys = stg_verify_local_storage_target(
            vfs,
            root_uri,
            label="BlobVault",
            require_non_root=False,
        )
        if phys.path.exists() and not phys.path.is_dir():
            raise YscbError(
                ErrorCode.STORAGE_CORRUPT,
                f"BlobVault target '{bound_uri}' points to a regular file instead of a directory.",
                remediation="Specify a dedicated directory URI such as 'storage.local://@/blobs'.",
            )
        vfs.mkdir(bound_uri, parents=True)
        assert_no_symlink_raw_path(str(phys))
        self._root_uri: SemanticUri = bound_uri
        self._root_path: HostPath = phys
        self._lock = threading.RLock()

    @property
    def root_uri(self) -> SemanticUri:
        """BlobVault -> 無鎖無 OS I/O 直讀不可變 self._root_uri -> 回傳 storage.local:// SemanticUri 且不拋錯。"""
        return self._root_uri

    def _resolve_existing_or_target(self, ref: str) -> HostPath:
        """ref:str -> 解析路徑，裸 64 碼 SHA-256 缺檔時回退 <xx>/<digest>.blob -> 回傳 HostPath；違規拋 TypeError/ACCESS_DENIED。"""
        parts = _stg_parse_ref_segments(ref, label="blob ref")
        primary = _stg_resolve_vault_subpath(self._root_path, parts, ref)
        if len(parts) == 1 and _STG_SHA256_HEX_RE.fullmatch(parts[0]) is not None and not os.path.lexists(str(primary)):
            digest = parts[0]
            return _stg_resolve_vault_subpath(self._root_path, (digest[:2], f"{digest}.blob"), ref)
        return primary

    def put_content_addressed(self, data: bytes) -> str:
        """data:bytes -> 算 SHA-256，_lock 內同長一般檔內容同則去重，否則 atomic_write_bytes -> 回傳 ref:str；違規拋 TypeError/OSError。"""
        if type(data) is not bytes:
            raise TypeError(f"BlobVault.put_content_addressed requires exact bytes, got {type(data).__name__}")
        digest = hashlib.sha256(data).hexdigest()
        shard = digest[:2]
        blob_name = f"{digest}.blob"
        ref = f"{shard}/{blob_name}"
        with self._lock:
            target = _stg_resolve_vault_subpath(self._root_path, (shard, blob_name), ref)
            raw_target = str(target)
            if not has_symlink_raw_path(raw_target):
                try:
                    st = os.stat(raw_target, follow_symlinks=False)
                except OSError:
                    st = None
                if st is not None and stat.S_ISREG(st.st_mode) and st.st_size == len(data):
                    try:
                        existing = read_nofollow_regular_bytes(raw_target)
                    except OSError:
                        existing = None
                    if existing == data:
                        return ref
            atomic_write_bytes(target, data)
            return ref

    def put_keyed(self, key: str, data: bytes) -> str:
        """key:str,data:bytes -> 拒 hex 分片與 CAS 名，_lock 驗非目錄後 atomic_write_bytes -> 回傳 ref:str；違規拋 TypeError/ACCESS_DENIED。"""
        if type(data) is not bytes:
            raise TypeError(f"BlobVault.put_keyed requires exact bytes, got {type(data).__name__}")
        parts = _stg_parse_ref_segments(key, label="blob key")
        ref = "/".join(parts)
        # Why: 禁 Keyed 寫入 hex 分片或 64 碼名，防污染 CAS。
        if _STG_CAS_SHARD_SEG_RE.fullmatch(parts[0]) is not None or (
            len(parts) == 1 and _STG_CAS_FULL_SEG_RE.fullmatch(parts[0]) is not None
        ):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"BlobVault key {ref!r} collides with reserved content-addressed shard namespace.",
                remediation="Use a non-hex namespace prefix such as 'meta/...' or 'snapshots/...' for keyed blobs.",
            )
        with self._lock:
            target = _stg_resolve_vault_subpath(self._root_path, parts, ref)
            if os.path.isdir(str(target)):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"BlobVault key {ref!r} collides with an existing directory inside '{self._root_uri}'.",
                    remediation="Choose a file key that does not overlap a directory prefix.",
                )
            atomic_write_bytes(target, data)
            return ref

    def exists(self, ref: str) -> bool:
        """ref:str -> 經無連結收納解析後以 lstat 驗末端非連結且為 S_ISREG 常規檔 -> True/False；非法 ref 拋錯。"""
        target = self._resolve_existing_or_target(ref)
        raw_target = str(target)
        if is_symlink_or_reparse(raw_target):
            return False
        try:
            st = os.lstat(raw_target)
        except OSError:
            return False
        return stat.S_ISREG(st.st_mode)

    def get_bytes(self, ref: str) -> Optional[bytes]:
        """ref:str -> 解析路徑並以 read_nofollow_regular_bytes 讀取 -> 命中 bytes、缺檔 None；違規拋 TypeError/YscbError/OSError。"""
        target = self._resolve_existing_or_target(ref)
        raw_target = str(target)
        if not os.path.lexists(raw_target):
            return None
        try:
            return read_nofollow_regular_bytes(raw_target)
        except FileNotFoundError:
            return None

    def open_read(self, ref: str) -> Optional[BinaryIO]:
        """ref:str -> _lock 解析重試 6 次，O_NOFOLLOW|O_NONBLOCK 開 fd 驗 S_ISREG 與 (st_ino,st_dev) -> 回傳 BufferedReader 或 None。"""
        with self._lock:
            target = self._resolve_existing_or_target(ref)
        raw_target = str(target)
        for attempt in range(6):
            if not os.path.lexists(raw_target) or has_symlink_raw_path(raw_target):
                return None
            try:
                l_st = os.lstat(raw_target)
            except FileNotFoundError:
                return None
            except PermissionError:
                if not IS_WINDOWS or attempt == 5 or has_symlink_raw_path(raw_target):
                    raise
                time.sleep(0.005 * (attempt + 1))
                continue
            if not stat.S_ISREG(l_st.st_mode):
                return None
            try:
                fd = os.open(raw_target, _STG_BLOB_OPEN_FLAGS)
            except FileNotFoundError:
                return None
            except PermissionError:
                if not IS_WINDOWS or attempt == 5 or has_symlink_raw_path(raw_target):
                    raise
                time.sleep(0.005 * (attempt + 1))
                continue
            except OSError as exc:
                if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                    return None
                raise
            fd_owned = True
            try:
                f_st = os.fstat(fd)
                if not stat.S_ISREG(f_st.st_mode) or has_symlink_raw_path(raw_target):
                    os.close(fd)
                    fd_owned = False
                    return None
                if (
                    (l_st.st_ino != 0 or f_st.st_ino != 0)
                    # Why: 核對 lstat/fstat (st_ino,st_dev) 防 TOCTOU 掉包。
                    and (f_st.st_ino, f_st.st_dev) != (l_st.st_ino, l_st.st_dev)
                ):
                    os.close(fd)
                    fd_owned = False
                    if attempt < 5:
                        time.sleep(0.005 * (attempt + 1))
                        continue
                    return None
                if not IS_WINDOWS:
                    os.set_blocking(fd, True)
                os.set_inheritable(fd, False)
                raw_io = io.FileIO(fd, "rb", closefd=True)
                fd_owned = False
                return io.BufferedReader(raw_io)
            except BaseException:
                if fd_owned:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                raise
        return None

    def delete(self, ref: str) -> bool:
        """ref:str -> _lock 下經無連結收納解析並驗末端非連結 S_ISREG，_stg_unlink_with_nt_retry 刪檔並刪空目錄 -> 已刪 True、缺檔 False。"""
        with self._lock:
            target = self._resolve_existing_or_target(ref)
            raw_target = str(target)
            if not os.path.lexists(raw_target) or is_symlink_or_reparse(raw_target):
                return False
            try:
                st = os.lstat(raw_target)
            except FileNotFoundError:
                return False
            if not stat.S_ISREG(st.st_mode):
                return False
            removed = _stg_unlink_with_nt_retry(raw_target)
            if removed:
                _stg_prune_empty_parents(target.path.parent, self._root_path.path)
            return removed

    def gc_unreferenced(self, live_refs: frozenset[str]) -> int:
        """live_refs:frozenset[str] -> 展開保留集，_lock 走訪非 symlink 樹刪未引用檔並刪空目錄 -> 回傳 int；違規拋 TypeError/ACCESS_DENIED。"""
        validated_live = require_typed_frozenset(live_refs, str, "live_refs")
        keep_rel_paths: set[str] = set()
        for raw_ref in validated_live:
            parts = _stg_parse_ref_segments(raw_ref, label="live_refs entry")
            norm_ref = "/".join(parts)
            keep_rel_paths.add(os.path.normcase(norm_ref).replace("\\", "/") if IS_WINDOWS else norm_ref)
            if len(parts) == 1 and _STG_SHA256_HEX_RE.fullmatch(parts[0]) is not None:
                sharded_ref = f"{parts[0][:2]}/{parts[0]}.blob"
                keep_rel_paths.add(os.path.normcase(sharded_ref).replace("\\", "/") if IS_WINDOWS else sharded_ref)

        with self._lock:
            root_str = str(self._root_path)
            assert_no_symlink_raw_path(root_str)
            removed_count = 0
            candidate_dirs: list[Path] = []
            for cur_dir, entries in walk_nonsymlink_dir_tree(root_str, ignored_dir_prefixes=IGNORED_FS_PREFIXES):
                cur_dir_path = Path(cur_dir)
                if os.path.normcase(cur_dir) != os.path.normcase(root_str):
                    candidate_dirs.append(cur_dir_path)
                for ent in entries:
                    if _stg_is_transient_blob_name(ent.name) or ent.is_symlink():
                        continue
                    try:
                        is_reg = ent.is_file(follow_symlinks=False)
                    except OSError:
                        continue
                    if not is_reg or has_symlink_raw_path(ent.path):
                        continue
                    rel_posix = Path(os.path.relpath(ent.path, root_str)).as_posix()
                    cmp_rel = os.path.normcase(rel_posix).replace("\\", "/") if IS_WINDOWS else rel_posix
                    if cmp_rel in keep_rel_paths:
                        continue
                    if _stg_unlink_with_nt_retry(ent.path):
                        removed_count += 1

            for sub_dir in sorted(candidate_dirs, key=lambda p: len(p.parts), reverse=True):
                _stg_prune_empty_parents(sub_dir, self._root_path.path)
            return removed_count
