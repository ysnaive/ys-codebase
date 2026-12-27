"""定義單一 scheme 協定 VfsProvider、防 symlink 逃逸之 PhysicalDirectoryProvider 與純記憶體 MemoryVfsProvider。
負責單一後端 URI 邊界、VfsCapabilities 檢查、原子寫入與列舉；不負責跨 scheme 路由、@/ 綁定或 Space 配額。
信任邊界：Provider 攔截跨 scheme 與 @/（HostPath/SemanticUri 已由 foundation 保證語法）；vfs_kernel_* 僅供 KernelVfs 特權旁路。
並發與 I/O：MemoryVfsProvider 以單一 RLock 護狀態且回呼不爭外鎖；PhysicalDirectoryProvider 靠原子替換、O_NOFOLLOW 雙 stat 與 Windows 退避重試。
"""

from __future__ import annotations

import errno
import io
import os
from pathlib import Path
import re
import stat
import threading
import time
from collections.abc import Iterable
from typing import BinaryIO, Final, Iterator, Optional, Protocol

from core.filesystem.fs import (
    BeforeReplaceHook,
    atomic_write_bytes,
    atomic_write_stream,
    ensure_private_dir,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.filesystem.vfs.capabilities import VfsCapabilities, VfsStat
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    SemanticUri,
    is_valid_relative_segment,
    require_pure_bool,
    require_pure_str,
    safe_realpath,
)

_SCHEME_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$")
# Why: POSIX O_NOFOLLOW 拒末端 symlink，配 O_NONBLOCK 防 FIFO 阻塞；驗明一般檔後切回阻塞。
_NOFOLLOW_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | (os.O_BINARY if IS_WINDOWS else 0)
    | (0 if IS_WINDOWS else os.O_NOFOLLOW | os.O_NONBLOCK)
)


def _validate_vfs_scheme(scheme: str, *, label: str = "scheme") -> str:
    """輸入 scheme: str 與 label -> 以 require_pure_str 與 _SCHEME_TOKEN_RE 驗語法（無 OS I/O）-> 回傳 str，不符拋 ValueError。"""
    require_pure_str(scheme, label, non_empty=True)
    if _SCHEME_TOKEN_RE.fullmatch(scheme) is None:
        raise ValueError(f"Invalid VFS {label}: {scheme!r}")
    return scheme


def _check_provider_uri_head(uri: SemanticUri, expected_scheme: str) -> None:
    """輸入 SemanticUri 與 expected_scheme -> 依賴 SemanticUri 建構不變量僅驗型別、scheme 與無未綁定 @/（零 I/O）-> 違規拋 ValueError 或 ACCESS_DENIED。"""
    if not isinstance(uri, SemanticUri):
        raise ValueError(f"Expected SemanticUri, got {uri!r}")
    if uri.scheme != expected_scheme:
        raise ValueError(f"URI scheme mismatch: provider handles '{expected_scheme}://', got '{uri}'")
    if uri.uses_module_placeholder:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Unbound module placeholder '@/' cannot be passed directly to VfsProvider: {uri}",
        )


def _validate_provider_uri(uri: SemanticUri, expected_scheme: str) -> tuple[str, ...]:
    """輸入 SemanticUri 與 expected_scheme -> 經 _check_provider_uri_head 驗證後直接依 '/' 切分已正規化之 rel_path -> 回傳區段 tuple[str, ...]。"""
    _check_provider_uri_head(uri, expected_scheme)
    return tuple(uri.rel_path.split("/")) if uri.rel_path else ()


def _is_lstat_readonly(st: os.stat_result) -> bool:
    """輸入 st: os.stat_result -> Windows 驗 FILE_ATTRIBUTE_READONLY/S_IWRITE、POSIX 驗 0o222（無 I/O）-> 回傳 bool 表 OS 唯讀。"""
    if IS_WINDOWS:
        return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY) or ((st.st_mode & stat.S_IWRITE) == 0)
    return (stat.S_IMODE(st.st_mode) & 0o222) == 0


def _strip_os_readonly_best_effort(raw_path: str, *, is_dir: bool) -> None:
    """輸入 raw_path: str 與 is_dir: bool -> 驗非 symlink/reparse 後 os.chmod 開讀寫並吞 OSError -> 回傳 None 且不拋錯。"""
    try:
        if is_symlink_or_reparse(raw_path):
            return
        mode = (stat.S_IREAD | stat.S_IWRITE) if IS_WINDOWS else (0o700 if is_dir else 0o600)
        os.chmod(raw_path, mode)
    except OSError:
        return


# Why: Windows 防毒或索引器常致暫時 PermissionError/EBUSY 且唯讀阻刪，故剝唯讀重試並每輪重驗非 symlink。
def _remove_path_with_retry(raw_path: str, *, is_dir: bool) -> None:
    """輸入 raw_path 與 is_dir -> 最多 6 次重驗非 symlink 並執行 os.rmdir/os.unlink，遇鎖則剝唯讀退避重試 -> 回傳 None，symlink 拋 ACCESS_DENIED。"""
    symlink_msg = "Refusing to remove symlinked directory" if is_dir else "Refusing to delete symlink or reparse point"
    for attempt in range(6):
        if is_symlink_or_reparse(raw_path):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"{symlink_msg}: {raw_path}")
        try:
            if is_dir:
                os.rmdir(raw_path)
            else:
                os.unlink(raw_path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            _strip_os_readonly_best_effort(raw_path, is_dir=is_dir)
            if attempt == 5:
                raise
            time.sleep(0.01 * (attempt + 1))
        except OSError as exc:
            if is_dir and exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            if exc.errno in (errno.EBUSY, errno.EACCES) and attempt < 5:
                _strip_os_readonly_best_effort(raw_path, is_dir=is_dir)
                time.sleep(0.01 * (attempt + 1))
                continue
            raise


def _robust_rmtree_nonsymlink(target: HostPath) -> None:
    """輸入 target: HostPath -> 驗無 symlink 後以 os.scandir 掃全樹並先刪檔後逆序 rmdir -> 回傳 None，遇 symlink/reparse 拋 ACCESS_DENIED。"""
    raw_root = str(target)
    if has_symlink_raw_path(raw_root):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing recursive delete across symlink path: {raw_root}")
    dirs_to_scan: list[str] = [raw_root]
    post_order_dirs: list[str] = []
    files_to_remove: list[str] = []
    while dirs_to_scan:
        cur_dir = dirs_to_scan.pop()
        if is_symlink_or_reparse(cur_dir):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink directory inside rmtree: {cur_dir}")
        post_order_dirs.append(cur_dir)
        with os.scandir(cur_dir) as it:
            entries = tuple(it)
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink entry inside rmtree: {ent.path}")
            if ent.is_dir(follow_symlinks=False):
                dirs_to_scan.append(ent.path)
            else:
                files_to_remove.append(ent.path)
    for file_p in files_to_remove:
        _remove_path_with_retry(file_p, is_dir=False)
    for dir_p in reversed(post_order_dirs):
        _remove_path_with_retry(dir_p, is_dir=True)


def vfs_replace_entry_with_retry(raw_src: str, raw_dst: str) -> None:
    """輸入 raw_src, raw_dst: str（VFS 內部共用）-> 最多 6 次重驗雙端無 symlink 並執行 os.replace，遇 PermissionError/EBUSY 退避重試 -> 違規拋 ACCESS_DENIED 或 OSError。"""
    for attempt in range(6):
        if has_symlink_raw_path(raw_src) or has_symlink_raw_path(raw_dst):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move across symlink path: {raw_src} -> {raw_dst}")
        try:
            os.replace(raw_src, raw_dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * (attempt + 1))
        except OSError as exc:
            if exc.errno == errno.EBUSY and attempt < 5:
                time.sleep(0.01 * (attempt + 1))
                continue
            raise


class VfsProvider(Protocol):
    """單一 VFS scheme 後端 Protocol。scheme 與 base_capabilities 唯讀不變；open_read 回傳之 BinaryIO 由呼叫端 close 釋放。"""

    @property
    def scheme(self) -> str:
        """唯讀屬性 (no args, no lock, no OS I/O) -> 讀取綁定之小寫 scheme 名稱 (不含 '://') -> 恆回傳非空 str。"""
        ...

    @property
    def base_capabilities(self) -> VfsCapabilities:
        """唯讀屬性 (no args, no lock, no OS I/O) -> 讀取後端靜態基礎能力集 -> 恆回傳 VfsCapabilities 旗標且不拋錯。"""
        ...

    @property
    def description(self) -> str:
        """唯讀屬性 (no args, no lock, no OS I/O) -> 讀取供診斷檢視之說明字串 -> 恆回傳 str (預設空字串) 且不影響權限或路由語意。"""
        ...

    def get_capabilities(self, uri: SemanticUri) -> VfsCapabilities:
        """輸入本 scheme 之 SemanticUri -> 驗證 URI 與包含邊界後查詢有效能力 -> 回傳 VfsCapabilities，scheme 錯拋 ValueError，越界拋 ACCESS_DENIED。"""
        ...

    def exists(self, uri: SemanticUri) -> bool:
        """輸入本 scheme 之 SemanticUri -> 驗證邊界並以不跟隨 symlink 方式探測存在性 -> 回傳 bool，遇 symlink/reparse 或越界拋 ACCESS_DENIED。"""
        ...

    def stat(self, uri: SemanticUri) -> VfsStat:
        """輸入本 scheme 之 SemanticUri -> 驗邊界並讀取 nofollow 狀態 (dir size_bytes=0) -> 回傳 VfsStat (缺失 exists=False)，越界拋 ACCESS_DENIED。"""
        ...

    def read_bytes(self, uri: SemanticUri) -> bytes:
        """輸入非根 SemanticUri -> 驗 READABLE 與無 symlink 後讀取全文 -> 回傳 bytes，缺失拋 FileNotFoundError，目錄拋 IsADirectoryError，違規拋 ACCESS_DENIED。"""
        ...

    def open_read(self, uri: SemanticUri) -> BinaryIO:
        """輸入非根 SemanticUri -> 驗 READABLE 並防 symlink 競態開串流 -> 回傳呼叫端須 close 之 BinaryIO，缺失拋 FileNotFoundError，目錄拋 IsADirectoryError。"""
        ...

    def write_bytes_atomic(
        self,
        uri: SemanticUri,
        data: bytes,
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> None:
        """輸入非根 SemanticUri、bytes 與 before_replace -> 驗 WRITABLE、補父目錄並原子寫入 -> 回傳 None，唯讀拋 READONLY_VIOLATION，目錄拋 IsADirectoryError。"""
        ...

    def write_stream_atomic(
        self,
        uri: SemanticUri,
        chunks: Iterable[bytes],
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> int:
        """輸入非根 SemanticUri、bytes 區塊迭代器與 before_replace -> 驗 WRITABLE、串流寫入暫存檔並原子替換 -> 回傳總寫入位元組數。"""
        ...

    def delete(self, uri: SemanticUri, *, recursive: bool = False) -> bool:
        """輸入非根 SemanticUri 與 bool recursive -> 驗 WRITABLE 並刪檔或目錄樹（拒 symlink）-> 回傳 bool，唯讀拋 READONLY_VIOLATION，非空拋 ENOTEMPTY。"""
        ...

    def move(self, src: SemanticUri, dst: SemanticUri) -> None:
        """輸入同 scheme 非根 src, dst: SemanticUri -> 驗 WRITABLE、防自包含與 symlink 後搬移 -> 回傳 None，缺失拋 FileNotFoundError，移入子孫拋 ValueError。"""
        ...

    def mkdir(self, uri: SemanticUri, *, parents: bool = True) -> None:
        """輸入 SemanticUri 與 bool parents -> 驗 WRITABLE 並單層或遞迴建目錄 -> 回傳 None，同名檔案存在拋 FileExistsError，唯讀拋 READONLY_VIOLATION。"""
        ...

    def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """輸入目錄 SemanticUri, recursive: bool -> 驗 ENUMERABLE 並列舉子項 (濾暫存檔與 symlink) -> 回傳排序 SemanticUri 迭代器，檔案拋 NotADirectoryError。"""
        ...

    def try_get_physical_path(self, uri: SemanticUri) -> Optional[HostPath]:
        """輸入本 scheme 之 SemanticUri -> 先驗完整路徑邊界再依 PHYSICAL_PATH 決定揭露與否 -> 具備回傳 HostPath、否則 None，越界拋 ACCESS_DENIED。"""
        ...


def _resolve_physical_dir_target(
    scheme: str,
    root_dir: HostPath,
    uri: SemanticUri,
    *,
    allow_root: bool,
) -> HostPath:
    """輸入 scheme、root_dir: HostPath、uri 與 allow_root -> 驗 URI、root 無 symlink 與 realpath 邊界 -> 回傳 HostPath，越界拋 ACCESS_DENIED。"""
    parts = _validate_provider_uri(uri, scheme)
    raw_root = str(root_dir)
    if not parts:
        if has_symlink_raw_path(raw_root):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"VFS root directory became a symlink or reparse point: {raw_root}")
        if not allow_root:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root file path for '{uri}'.")
        return root_dir
    try:
        # Why: resolve_contained_subpath 已核驗 root_dir 無連結/未重定向、逐段無連結且最終 strict commonpath 收納。
        return resolve_contained_subpath(root_dir, *parts)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.SECURITY_GATED:
            raise YscbError(ErrorCode.ACCESS_DENIED, exc.detail.message, remediation=exc.detail.remediation) from exc
        raise
    except ValueError as exc:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Invalid contained subpath for '{uri}': {exc}") from exc


def _tighten_private_moved_file(file_hp: HostPath) -> None:
    """輸入搬移後常規檔案 HostPath file_hp -> 驗證非符號連結一般檔案並於 POSIX 套用 0o600 -> 回傳 None。"""
    raw_f = str(file_hp)
    if is_symlink_or_reparse(raw_f) or has_symlink_raw_path(raw_f):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink file target after private move: {raw_f}")
    st_f = os.lstat(raw_f)
    if not stat.S_ISREG(st_f.st_mode):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Private move file target is not a regular file: {raw_f}")
    if not IS_WINDOWS:
        os.chmod(raw_f, 0o600)


def _tighten_private_moved_target(dst_hp: HostPath) -> None:
    """輸入搬移後目標 HostPath dst_hp -> 針對常規檔套用 0o600，針對目錄子樹逐層收緊目錄 0o700 與子檔案 0o600 -> 回傳 None。"""
    raw_dst = str(dst_hp)
    if is_symlink_or_reparse(raw_dst):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink target after private move: {raw_dst}")
    if os.path.isdir(raw_dst):
        ensure_private_dir(dst_hp)
        for _cur_dir, entries in walk_nonsymlink_dir_tree(raw_dst, ignored_dir_prefixes=()):
            for ent in entries:
                if is_atomic_staging_filename(ent.name) or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                    continue
                is_dir = ent.is_dir(follow_symlinks=False)
                is_file = False if is_dir else ent.is_file(follow_symlinks=False)
                if not is_dir and not is_file:
                    continue
                try:
                    child_hp = HostPath(ent.path)
                except ValueError:
                    if not IS_WINDOWS:
                        os.chmod(ent.path, 0o700 if is_dir else 0o600)
                    continue
                if is_dir:
                    ensure_private_dir(child_hp)
                else:
                    _tighten_private_moved_file(child_hp)
    elif os.path.isfile(raw_dst):
        _tighten_private_moved_file(dst_hp)


def _ensure_private_mount_ancestors(root_dir: HostPath, target_dir: HostPath) -> None:
    """輸入掛載根 root_dir 與目標目錄 target_dir -> 由根至目標逐層執行 ensure_private_dir 套用 0o700 與 Win32 擁有者專屬 DACL -> 回傳 None，含連結拋 ACCESS_DENIED。"""
    ensure_private_dir(root_dir)
    if target_dir.comparison_key == root_dir.comparison_key:
        return
    rel = os.path.relpath(str(target_dir), str(root_dir))
    cur = root_dir
    for seg in Path(rel).parts:
        if seg in ("", "."):
            continue
        cur = cur.join(seg)
        ensure_private_dir(cur)


def vfs_prepare_move_collision(raw_src: str, raw_dst: str, *, err_dst: str) -> None:
    """輸入來源與目標實體路徑及錯誤顯示標籤 -> 以 lstat 對齊跨平台檔目碰撞例外（EISDIR、ENOTDIR、ENOTEMPTY）並於 Windows 預先移除空目標目錄以支援原子覆蓋；同實體大小寫僅異更名直接放行 -> 回傳 None。"""
    if not os.path.lexists(raw_dst):
        return
    try:
        if os.path.lexists(raw_src) and os.path.samefile(raw_src, raw_dst):
            return
    except OSError:
        pass
    if is_symlink_or_reparse(raw_dst):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move onto symlink or reparse target: {err_dst}")
    src_is_dir = os.path.isdir(raw_src) and not is_symlink_or_reparse(raw_src)
    dst_is_dir = os.path.isdir(raw_dst)
    if not src_is_dir and dst_is_dir:
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_dst)
    if src_is_dir and not dst_is_dir:
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), err_dst)
    if src_is_dir and dst_is_dir:
        with os.scandir(raw_dst) as it:
            if next(it, None) is not None:
                raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), err_dst)
        if IS_WINDOWS:
            os.rmdir(raw_dst)


def _physical_write_bytes_atomic(
    scheme: str,
    root_dir: HostPath,
    uri: SemanticUri,
    data: bytes,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    expose_path: bool = True,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> None:
    """輸入 scheme、root_dir、uri、data: bytes、before_replace、expose_path、executable 與 owner_only -> 解析非根目標（config.local 或 owner_only 強制 0o600 檔案權限）並呼叫 atomic_write_bytes -> 回傳 None，目錄拋 IsADirectoryError。"""
    if not isinstance(data, bytes):
        raise ValueError(f"write_bytes_atomic requires plain bytes, got {type(data).__name__}")
    require_pure_bool(owner_only, "owner_only")
    target = _resolve_physical_dir_target(scheme, root_dir, uri, allow_root=False)
    raw_t = str(target)
    err_target = raw_t if expose_path else str(uri)
    if os.path.isdir(raw_t) and not is_symlink_or_reparse(raw_t):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_target)
    is_private_scheme = scheme == "config.local"
    try:
        if is_private_scheme:
            _ensure_private_mount_ancestors(root_dir, HostPath(target.path.parent))
        atomic_write_bytes(
            target,
            data,
            before_replace=before_replace,
            file_mode=0o600 if (is_private_scheme or owner_only) else None,
            executable=executable,
        )
    except YscbError as exc:
        if exc.detail.code == ErrorCode.SECURITY_GATED:
            raise YscbError(ErrorCode.ACCESS_DENIED, exc.detail.message, remediation=exc.detail.remediation) from exc
        raise


def _physical_write_stream_atomic(
    scheme: str,
    root_dir: HostPath,
    uri: SemanticUri,
    chunks: Iterable[bytes],
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    expose_path: bool = True,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> int:
    """輸入 scheme、root_dir、uri、chunks 與可選旗標 -> 解析非根目標並串流原子寫入（config.local 或 owner_only 套 0o600） -> 回傳總寫入位元組數。"""
    require_pure_bool(owner_only, "owner_only")
    target = _resolve_physical_dir_target(scheme, root_dir, uri, allow_root=False)
    raw_t = str(target)
    err_target = raw_t if expose_path else str(uri)
    if os.path.isdir(raw_t) and not is_symlink_or_reparse(raw_t):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_target)
    is_private_scheme = scheme == "config.local"
    try:
        if is_private_scheme:
            _ensure_private_mount_ancestors(root_dir, HostPath(target.path.parent))
        return atomic_write_stream(
            target,
            chunks,
            before_replace=before_replace,
            file_mode=0o600 if (is_private_scheme or owner_only) else None,
            executable=executable,
        )
    except YscbError as exc:
        if exc.detail.code == ErrorCode.SECURITY_GATED:
            raise YscbError(ErrorCode.ACCESS_DENIED, exc.detail.message, remediation=exc.detail.remediation) from exc
        raise


def _physical_delete(
    scheme: str,
    root_dir: HostPath,
    uri: SemanticUri,
    *,
    recursive: bool = False,
    expose_path: bool = True,
) -> bool:
    """輸入 scheme、root_dir、uri、recursive 與 expose_path -> 解析非根目標拒 symlink，分派刪樹、rmdir 或 unlink -> 回傳 bool，違規拋 ACCESS_DENIED。"""
    require_pure_bool(recursive, "recursive")
    target = _resolve_physical_dir_target(scheme, root_dir, uri, allow_root=False)
    raw_t = str(target)
    err_target = raw_t if expose_path else str(uri)
    if not os.path.lexists(raw_t):
        return False
    if is_symlink_or_reparse(raw_t):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to delete symlink or reparse target: {err_target}")
    if os.path.isdir(raw_t):
        if recursive:
            _robust_rmtree_nonsymlink(target)
        else:
            _remove_path_with_retry(raw_t, is_dir=True)
        return True
    _remove_path_with_retry(raw_t, is_dir=False)
    return True


def _physical_move(
    scheme: str,
    root_dir: HostPath,
    src: SemanticUri,
    dst: SemanticUri,
    *,
    expose_path: bool = True,
) -> None:
    """輸入 scheme、root_dir、src、dst 與 expose_path -> 防移入子孫、掃子樹無 symlink 並重試 os.replace -> 回傳 None，含 symlink 拋 SECURITY_GATED。"""
    src_hp = _resolve_physical_dir_target(scheme, root_dir, src, allow_root=False)
    dst_hp = _resolve_physical_dir_target(scheme, root_dir, dst, allow_root=False)
    raw_src = str(src_hp)
    raw_dst = str(dst_hp)
    if not os.path.lexists(raw_src):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), raw_src if expose_path else str(src))
    dst_leaf = dst.rel_path.rsplit("/", 1)[-1]
    if os.path.normpath(raw_src) == os.path.normpath(raw_dst):
        src_leaf = os.path.basename(raw_src)
        if src_leaf == dst_leaf:
            return
        if src_leaf.casefold() != dst_leaf.casefold():
            return
        raw_dst = os.path.join(os.path.dirname(raw_src), dst_leaf)
    trimmed_src = src_hp.comparison_key.rstrip("/\\")
    src_prefix = f"{trimmed_src}{os.sep}"
    if dst_hp.comparison_key.startswith(src_prefix):
        raise ValueError(f"Cannot move directory '{src}' into its own descendant '{dst}'.")
    is_private_scheme = scheme == "config.local"
    if is_private_scheme:
        _ensure_private_mount_ancestors(root_dir, HostPath(dst_hp.path.parent))
    else:
        os.makedirs(str(dst_hp.path.parent), exist_ok=True)
    if os.path.islink(raw_src) or is_symlink_or_reparse(raw_src):
        err_src = raw_src if expose_path else str(src)
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing move of symlink or reparse point: {err_src}")
    if os.path.isdir(raw_src):
        for cur_r, d_names, f_names in os.walk(raw_src, followlinks=False):
            for child_n in (*d_names, *f_names):
                child_p = os.path.join(cur_r, child_n)
                if os.path.islink(child_p) or is_symlink_or_reparse(child_p):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing directory move containing symlink under '{src}'.")
    err_dst = raw_dst if expose_path else str(dst)
    if has_symlink_raw_path(raw_dst):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move destination traversing symlink: {err_dst}")
    vfs_prepare_move_collision(raw_src, raw_dst, err_dst=err_dst)
    is_same_case_only = False
    try:
        is_same_case_only = (
            os.path.normpath(raw_src) != os.path.normpath(raw_dst)
            and os.path.lexists(raw_dst)
            and os.path.samefile(raw_src, raw_dst)
        )
    except OSError:
        is_same_case_only = False
    if is_same_case_only:
        parent_dir = os.path.dirname(raw_src)
        tmp_hop = os.path.join(parent_dir, f".tmp_case_{os.getpid()}_{time.monotonic_ns()}")
        vfs_replace_entry_with_retry(raw_src, tmp_hop)
        try:
            vfs_replace_entry_with_retry(tmp_hop, raw_dst)
        except BaseException:
            if os.path.lexists(tmp_hop) and not os.path.lexists(raw_src):
                try:
                    vfs_replace_entry_with_retry(tmp_hop, raw_src)
                except OSError:
                    pass
            raise
    else:
        vfs_replace_entry_with_retry(raw_src, raw_dst)
    if is_private_scheme:
        _tighten_private_moved_target(HostPath(raw_dst))


def _physical_mkdir(
    scheme: str,
    root_dir: HostPath,
    uri: SemanticUri,
    *,
    parents: bool = True,
    expose_path: bool = True,
) -> None:
    """輸入 scheme、root_dir、uri、parents 與 expose_path -> 拒同名檔或 symlink 後建目錄（config.local 套用 0o700 與 Win32 擁有者 DACL）並重驗無 symlink -> 回傳 None，衝突拋 FileExistsError。"""
    require_pure_bool(parents, "parents")
    target = _resolve_physical_dir_target(scheme, root_dir, uri, allow_root=True)
    raw_t = str(target)
    err_target = raw_t if expose_path else str(uri)
    is_private_scheme = scheme == "config.local"
    if os.path.lexists(raw_t):
        if is_symlink_or_reparse(raw_t):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink target in mkdir: {err_target}")
        if not os.path.isdir(raw_t):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), err_target)
        if is_private_scheme:
            _ensure_private_mount_ancestors(root_dir, target)
        return
    if is_private_scheme:
        if not parents and target.comparison_key != root_dir.comparison_key:
            ensure_private_dir(root_dir)
            if not os.path.isdir(str(target.path.parent)):
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_target)
        _ensure_private_mount_ancestors(root_dir, target)
    elif parents:
        os.makedirs(raw_t, exist_ok=True)
    else:
        os.makedirs(str(root_dir), exist_ok=True)
        os.mkdir(raw_t)
    if has_symlink_raw_path(raw_t):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Directory path traverses symlink after mkdir: {err_target}")


def _physical_provider_coords(prov: PhysicalDirectoryProvider) -> tuple[str, HostPath]:
    """輸入 PhysicalDirectoryProvider -> 讀取內部 (scheme, root_dir) 供本模組特權旁路函式使用（無鎖無 I/O）-> 回傳 (str, HostPath)。"""
    return (prov._scheme, prov._root_dir)


def vfs_try_resolve_unmasked_host_path(prov: VfsProvider, uri: SemanticUri) -> Optional[HostPath]:
    """輸入 prov: VfsProvider 與 uri: SemanticUri（KernelVfs 專用）-> 實體後端旁路 PHYSICAL_PATH 遮罩解析 -> 回傳 Optional[HostPath]，越界拋 ACCESS_DENIED。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        return _resolve_physical_dir_target(scheme, root_dir, uri, allow_root=True)
    return prov.try_get_physical_path(uri)


def vfs_exists_resolved_physical(
    terminal_provider: VfsProvider,
    terminal_uri: SemanticUri,
    target_hp: HostPath,
) -> Optional[bool]:
    """輸入終端實體提供者、終端 URI 與已核驗 HostPath -> 複用已解析路徑免重複 resolve_contained_subpath -> 回傳 bool 或 None。"""
    if not isinstance(terminal_provider, PhysicalDirectoryProvider):
        return None
    raw_t = str(target_hp)
    try:
        st = os.lstat(raw_t)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode) or (IS_WINDOWS and bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Refusing symlink or reparse target: {raw_t if VfsCapabilities.PHYSICAL_PATH in terminal_provider.base_capabilities else str(terminal_uri)}",
        )
    return True


def vfs_stat_resolved_physical(
    provider: VfsProvider,
    terminal_provider: VfsProvider,
    terminal_uri: SemanticUri,
    target_hp: HostPath,
) -> Optional[VfsStat]:
    """輸入掛載/終端提供者、終端 URI 與已核驗 HostPath -> 複用已解析路徑直跑單次 os.lstat -> 回傳 VfsStat 或 None。"""
    if not isinstance(terminal_provider, PhysicalDirectoryProvider):
        return None
    raw_t = str(target_hp)
    try:
        st = os.lstat(raw_t)
    except FileNotFoundError:
        return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)
    if stat.S_ISLNK(st.st_mode) or (IS_WINDOWS and bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        err_lbl = raw_t if VfsCapabilities.PHYSICAL_PATH in terminal_provider.base_capabilities else str(terminal_uri)
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse target: {err_lbl}")
    is_dir = stat.S_ISDIR(st.st_mode)
    is_ro = _is_lstat_readonly(st) or (VfsCapabilities.WRITABLE not in provider.base_capabilities)
    return VfsStat(
        exists=True,
        is_dir=is_dir,
        is_readonly=is_ro,
        size_bytes=0 if is_dir else int(st.st_size),
        mtime_ns=int(st.st_mtime_ns),
        ino=int(st.st_ino),
    )


def vfs_stat_posix_fast_path(
    provider: VfsProvider,
    terminal_provider: VfsProvider,
    terminal_uri: SemanticUri,
    raw_path: str,
) -> VfsStat:
    """輸入掛載/終端實體提供者與已驗中繼無連結之 POSIX 路徑 -> 單次 os.lstat 檢查非 symlink -> 回傳 VfsStat。"""
    try:
        st = os.lstat(raw_path)
    except FileNotFoundError:
        return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)
    if stat.S_ISLNK(st.st_mode):
        err_lbl = raw_path if VfsCapabilities.PHYSICAL_PATH in terminal_provider.base_capabilities else str(terminal_uri)
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse target: {err_lbl}")
    is_dir = stat.S_ISDIR(st.st_mode)
    is_ro = _is_lstat_readonly(st) or (VfsCapabilities.WRITABLE not in provider.base_capabilities)
    return VfsStat(
        exists=True,
        is_dir=is_dir,
        is_readonly=is_ro,
        size_bytes=0 if is_dir else int(st.st_size),
        mtime_ns=int(st.st_mtime_ns),
        ino=int(st.st_ino),
    )


def vfs_resolve_posix_read_str(prov: VfsProvider, uri: SemanticUri) -> Optional[str]:
    """輸入 VfsProvider 與非根 SemanticUri（POSIX 唯讀快路徑）-> 驗根與中繼目錄無 symlink（免葉檔 lstat 與 HostPath 建構）-> 回傳實體路徑字串或 None。"""
    if IS_WINDOWS or not isinstance(prov, PhysicalDirectoryProvider) or not uri.rel_path:
        return None
    scheme, root_dir = _physical_provider_coords(prov)
    _check_provider_uri_head(uri, scheme)
    raw_root = root_dir.comparison_key
    real_root_raw = os.path.realpath(raw_root)
    if real_root_raw != raw_root or is_symlink_or_reparse(raw_root):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse root directory: {raw_root}")
    parts = uri.rel_path.split("/")
    cur = real_root_raw
    last_idx = len(parts) - 1
    ancestor_exists = True
    for idx, seg in enumerate(parts):
        if not seg or seg in (".", "..", "@") or "\\" in seg or "\x00" in seg:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Invalid contained subpath for '{uri}': {seg!r}")
        nxt = f"/{seg}" if cur == "/" else f"{cur}/{seg}"
        if idx < last_idx and ancestor_exists:
            try:
                st = os.lstat(nxt)
            except OSError:
                ancestor_exists = False
            else:
                if stat.S_ISLNK(st.st_mode):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse point inside '{root_dir}': {nxt}")
                if not stat.S_ISDIR(st.st_mode):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Non-directory intermediate path inside '{root_dir}': {nxt}")
        cur = nxt
    return cur


def vfs_read_bytes_posix_fast_path(
    provider: VfsProvider,
    terminal_provider: VfsProvider,
    terminal_uri: SemanticUri,
    raw_path: str,
) -> bytes:
    """輸入掛載/終端實體提供者與已驗中繼無連結之 POSIX 路徑 -> 單次 O_RDONLY|O_NOFOLLOW|O_NONBLOCK + fstat 讀常規檔 -> 回傳 bytes。"""
    if VfsCapabilities.READABLE not in provider.base_capabilities:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{provider.scheme}://' is not readable.")
    if VfsCapabilities.READABLE not in terminal_provider.base_capabilities:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{terminal_provider.scheme}://' is not readable.")
    expose_path = VfsCapabilities.PHYSICAL_PATH in terminal_provider.base_capabilities
    err_lbl = raw_path if expose_path else str(terminal_uri)
    try:
        fd = os.open(raw_path, _NOFOLLOW_OPEN_FLAGS)
    except FileNotFoundError as exc:
        if not expose_path:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
        raise
    except PermissionError:
        try:
            l_st = os.lstat(raw_path)
        except OSError:
            l_st = None
        if l_st is not None:
            if stat.S_ISDIR(l_st.st_mode):
                raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl) from None
            if stat.S_ISLNK(l_st.st_mode) or not stat.S_ISREG(l_st.st_mode):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Refusing to read non-regular or symlinked path: {err_lbl}",
                ) from None
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Refusing to read non-regular or symlinked path: {err_lbl}",
            ) from exc
        if exc.errno == errno.EISDIR:
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl) from exc
        raise
    try:
        f_st = os.fstat(fd)
        if stat.S_ISDIR(f_st.st_mode):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
        if not stat.S_ISREG(f_st.st_mode):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Refusing to read non-regular or symlinked path: {err_lbl}",
            )
        raw_io = os.fdopen(fd, "rb")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    with raw_io as handle:
        return handle.read()


def vfs_read_bytes_resolved_physical(
    provider: VfsProvider,
    terminal_provider: VfsProvider,
    bound_uri: SemanticUri,
    terminal_uri: SemanticUri,
    target_hp: HostPath,
) -> Optional[bytes]:
    """輸入掛載/終端提供者、URI 與已核驗非根 HostPath -> 複用已解析路徑直讀常規檔 -> 回傳 bytes 或 None。"""
    if not isinstance(terminal_provider, PhysicalDirectoryProvider):
        return None
    if not bound_uri.rel_path or not terminal_uri.rel_path:
        return None
    if VfsCapabilities.READABLE not in provider.base_capabilities:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{provider.scheme}://' is not readable.")
    if VfsCapabilities.READABLE not in terminal_provider.base_capabilities:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{terminal_provider.scheme}://' is not readable.")
    raw_t = str(target_hp)
    err_lbl = raw_t if VfsCapabilities.PHYSICAL_PATH in terminal_provider.base_capabilities else str(terminal_uri)
    if not IS_WINDOWS:
        try:
            l_st = os.lstat(raw_t)
        except FileNotFoundError as exc:
            if VfsCapabilities.PHYSICAL_PATH not in terminal_provider.base_capabilities:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
            raise
        if stat.S_ISLNK(l_st.st_mode):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}")
        if stat.S_ISDIR(l_st.st_mode):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
        if not stat.S_ISREG(l_st.st_mode):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}")
        try:
            fd = os.open(raw_t, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError as exc:
            if VfsCapabilities.PHYSICAL_PATH not in terminal_provider.base_capabilities:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
            raise
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}") from exc
            raise
        try:
            f_st = os.fstat(fd)
            if not stat.S_ISREG(f_st.st_mode) or (
                l_st.st_ino and f_st.st_ino and (f_st.st_ino, f_st.st_dev) != (l_st.st_ino, l_st.st_dev)
            ):
                os.close(fd)
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}")
            raw_io = os.fdopen(fd, "rb")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        with raw_io as handle:
            return handle.read()
    try:
        data = read_nofollow_regular_bytes(raw_t)
    except FileNotFoundError as exc:
        if VfsCapabilities.PHYSICAL_PATH not in terminal_provider.base_capabilities:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
        raise
    if data is None:
        if os.path.isdir(raw_t) and not is_symlink_or_reparse(raw_t):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}")
    return data


def vfs_kernel_write_bytes_atomic(
    prov: VfsProvider,
    uri: SemanticUri,
    data: bytes,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> None:
    """輸入 prov: VfsProvider, uri, data: bytes, before_replace, executable, owner_only -> 實體後端直呼 _physical_write_bytes_atomic 旁路唯讀 -> 回傳 None。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        _physical_write_bytes_atomic(
            scheme,
            root_dir,
            uri,
            data,
            before_replace=before_replace,
            executable=executable,
            owner_only=owner_only,
        )
        return
    prov.write_bytes_atomic(uri, data, before_replace=before_replace)


def vfs_scoped_write_physical_bytes_atomic(
    prov: PhysicalDirectoryProvider,
    uri: SemanticUri,
    data: bytes,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> None:
    """輸入 PhysicalDirectoryProvider、uri、data 與可選 executable / owner_only -> 驗 WRITABLE 後委派 _physical_write_bytes_atomic 並依能力遮罩路徑 -> 回傳 None。"""
    prov._require_writable()
    scheme, root_dir = _physical_provider_coords(prov)
    _physical_write_bytes_atomic(
        scheme,
        root_dir,
        uri,
        data,
        before_replace=before_replace,
        expose_path=(VfsCapabilities.PHYSICAL_PATH in prov.base_capabilities),
        executable=executable,
        owner_only=owner_only,
    )


def vfs_kernel_write_stream_atomic(
    prov: VfsProvider,
    uri: SemanticUri,
    chunks: Iterable[bytes],
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> int:
    """輸入 prov、uri、chunks 與可選旗標 -> 實體後端直呼 _physical_write_stream_atomic 旁路唯讀 -> 回傳總寫入位元組數。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        return _physical_write_stream_atomic(
            scheme,
            root_dir,
            uri,
            chunks,
            before_replace=before_replace,
            executable=executable,
            owner_only=owner_only,
        )
    return prov.write_stream_atomic(uri, chunks, before_replace=before_replace)


def vfs_scoped_write_physical_stream_atomic(
    prov: PhysicalDirectoryProvider,
    uri: SemanticUri,
    chunks: Iterable[bytes],
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    executable: Optional[bool] = None,
    owner_only: bool = False,
) -> int:
    """輸入 PhysicalDirectoryProvider、uri、chunks 與可選 executable / owner_only -> 驗 WRITABLE 後委派 _physical_write_stream_atomic -> 回傳總寫入位元組數。"""
    prov._require_writable()
    scheme, root_dir = _physical_provider_coords(prov)
    return _physical_write_stream_atomic(
        scheme,
        root_dir,
        uri,
        chunks,
        before_replace=before_replace,
        expose_path=(VfsCapabilities.PHYSICAL_PATH in prov.base_capabilities),
        executable=executable,
        owner_only=owner_only,
    )


def vfs_kernel_delete(prov: VfsProvider, uri: SemanticUri, *, recursive: bool = False) -> bool:
    """輸入 prov: VfsProvider、非根 uri 與 recursive: bool -> 實體後端直呼 _physical_delete 旁路公開唯讀遮罩刪除 -> 回傳 bool，遇 symlink 拋 ACCESS_DENIED。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        return _physical_delete(scheme, root_dir, uri, recursive=recursive)
    return prov.delete(uri, recursive=recursive)


def vfs_kernel_move(prov: VfsProvider, src: SemanticUri, dst: SemanticUri) -> None:
    """輸入 prov: VfsProvider, src, dst: SemanticUri -> 實體後端直呼 _physical_move 旁路唯讀遮罩搬移 -> 回傳 None，缺拋 FileNotFoundError，symlink 拋 SECURITY_GATED。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        _physical_move(scheme, root_dir, src, dst)
        return
    prov.move(src, dst)


def vfs_kernel_mkdir(prov: VfsProvider, uri: SemanticUri, *, parents: bool = True) -> None:
    """輸入 prov: VfsProvider, uri, parents: bool -> 實體後端直呼 _physical_mkdir 旁路唯讀遮罩建目錄 -> 回傳 None，衝突拋 FileExistsError，越界拋 ACCESS_DENIED。"""
    if isinstance(prov, PhysicalDirectoryProvider):
        scheme, root_dir = _physical_provider_coords(prov)
        _physical_mkdir(scheme, root_dir, uri, parents=parents)
        return
    prov.mkdir(uri, parents=parents)


class PhysicalDirectoryProvider:
    """1:1 映射宿主目錄之沙盒 Provider。屬性建構後不可變且根無 symlink；無內部鎖，open_read 串流由呼叫端 close 釋放 fd。"""

    def __init__(
        self,
        scheme: str,
        root_dir: HostPath,
        *,
        base_capabilities: VfsCapabilities,
        description: str = "",
    ) -> None:
        """輸入 scheme、root_dir: HostPath、base_capabilities 與 description -> 驗型別與根無 symlink 後註冊 -> 回傳 None，違規拋 ValueError 或 ACCESS_DENIED。"""
        clean_scheme = _validate_vfs_scheme(scheme)
        if not isinstance(root_dir, HostPath):
            raise ValueError(f"PhysicalDirectoryProvider requires HostPath root_dir, got {root_dir!r}")
        if not isinstance(base_capabilities, VfsCapabilities):
            raise ValueError(f"PhysicalDirectoryProvider requires VfsCapabilities, got {base_capabilities!r}")
        require_pure_str(description, "description")
        if is_symlink_or_reparse(str(root_dir)) or has_symlink_raw_path(str(root_dir)):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse VFS root directory: {root_dir}")
        self._scheme = clean_scheme
        self._root_dir = root_dir
        self._base_capabilities = base_capabilities
        self._description = description

    @property
    def scheme(self) -> str:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期通過 _validate_vfs_scheme 之 _scheme -> 恆回傳小寫 str。"""
        return self._scheme

    @property
    def base_capabilities(self) -> VfsCapabilities:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期綁定之 _base_capabilities -> 恆回傳 VfsCapabilities 旗標。"""
        return self._base_capabilities

    @property
    def description(self) -> str:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期驗證為純 str 之 _description -> 恆回傳 str 供診斷使用且絕不拋錯。"""
        return self._description

    def _resolve_target(self, uri: SemanticUri, *, allow_root: bool) -> HostPath:
        """輸入 uri: SemanticUri 與 allow_root: bool -> 委派 _resolve_physical_dir_target 驗 scheme 與 _root_dir 邊界 -> 回傳 HostPath，越界拋 ACCESS_DENIED。"""
        return _resolve_physical_dir_target(self._scheme, self._root_dir, uri, allow_root=allow_root)

    def _require_writable(self) -> None:
        """內部守衛（無參無鎖無 OS I/O）-> 檢查 _base_capabilities 是否含 VfsCapabilities.WRITABLE -> 可寫回傳 None，唯讀拋 READONLY_VIOLATION。"""
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Physical scheme '{self._scheme}://' is read-only.")

    def get_capabilities(self, uri: SemanticUri) -> VfsCapabilities:
        """輸入 uri: SemanticUri -> 呼叫 _resolve_target(allow_root=True) 驗 URI 與根未遭調包 -> 回傳 _base_capabilities，越界拋 ACCESS_DENIED。"""
        _ = self._resolve_target(uri, allow_root=True)
        return self._base_capabilities

    def exists(self, uri: SemanticUri) -> bool:
        """輸入 uri: SemanticUri -> 解析目標拒末端 symlink/reparse 後以 os.path.lexists 探測 -> 回傳 bool，違規依能力遮罩路徑拋 ACCESS_DENIED。"""
        target = self._resolve_target(uri, allow_root=True)
        raw_t = str(target)
        if is_symlink_or_reparse(raw_t):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse target: {raw_t if VfsCapabilities.PHYSICAL_PATH in self._base_capabilities else str(uri)}")
        return os.path.lexists(raw_t)

    def stat(self, uri: SemanticUri) -> VfsStat:
        """輸入 uri: SemanticUri -> 解析目標拒 symlink 後以單次 os.lstat 組 VfsStat（目錄 size_bytes=0）-> 缺失回傳 exists=False，遇 symlink 拋 ACCESS_DENIED。"""
        target = self._resolve_target(uri, allow_root=True)
        raw_t = str(target)
        try:
            st = os.lstat(raw_t)
        except FileNotFoundError:
            return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)
        if stat.S_ISLNK(st.st_mode) or (IS_WINDOWS and bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink or reparse target: {self._err_label(uri, raw_t)}")
        is_dir = stat.S_ISDIR(st.st_mode)
        return VfsStat(
            exists=True,
            is_dir=is_dir,
            is_readonly=_is_lstat_readonly(st),
            size_bytes=0 if is_dir else int(st.st_size),
            mtime_ns=int(st.st_mtime_ns),
            ino=int(st.st_ino),
        )

    def _err_label(self, uri: SemanticUri, raw_t: str) -> str:
        """輸入 uri: SemanticUri 與 raw_t: str（無鎖無 I/O）-> 依 PHYSICAL_PATH 能力擇一回傳 raw_t 或 str(uri) -> 防例外洩漏宿主路徑。"""
        return raw_t if VfsCapabilities.PHYSICAL_PATH in self._base_capabilities else str(uri)

    def read_bytes(self, uri: SemanticUri) -> bytes:
        """輸入非根 uri: SemanticUri -> 驗 READABLE 後以 read_nofollow_regular_bytes 讀取 -> 回傳 bytes，缺失拋 FileNotFoundError，目錄拋 IsADirectoryError。"""
        if VfsCapabilities.READABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not readable.")
        target = self._resolve_target(uri, allow_root=False)
        raw_t = str(target)
        err_lbl = self._err_label(uri, raw_t)
        try:
            data = read_nofollow_regular_bytes(raw_t)
        except FileNotFoundError as exc:
            if VfsCapabilities.PHYSICAL_PATH not in self._base_capabilities:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
            raise
        if data is None:
            if os.path.isdir(raw_t) and not is_symlink_or_reparse(raw_t):
                raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing to read non-regular or symlinked path: {err_lbl}")
        return data

    def open_read(self, uri: SemanticUri) -> BinaryIO:
        """輸入非根 uri -> 驗 READABLE 後最多 6 次重試 lstat、O_NOFOLLOW|O_NONBLOCK 開檔與 fstat inode 比對 -> 回傳 BufferedReader，違規拋 ACCESS_DENIED。"""
        if VfsCapabilities.READABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not readable.")
        target = self._resolve_target(uri, allow_root=False)
        raw_t = str(target)
        err_lbl = self._err_label(uri, raw_t)
        for attempt in range(6):
            if has_symlink_raw_path(raw_t):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink path in open_read: {err_lbl}")
            try:
                l_st = os.lstat(raw_t)
            except FileNotFoundError as exc:
                if IS_WINDOWS and attempt < 5:
                    time.sleep(0.005 * (attempt + 1))
                    continue
                if VfsCapabilities.PHYSICAL_PATH not in self._base_capabilities:
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
                raise
            if stat.S_ISLNK(l_st.st_mode):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink target in open_read: {err_lbl}")
            if stat.S_ISDIR(l_st.st_mode):
                raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
            if not stat.S_ISREG(l_st.st_mode):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing non-regular file in open_read: {err_lbl}")
            try:
                # Why: 開檔前 lstat 有 TOCTOU 視窗，開檔後須以 fstat 重驗一般檔並核對 (st_ino, st_dev) 未遭置換。
                fd = os.open(raw_t, _NOFOLLOW_OPEN_FLAGS)
            except PermissionError:
                if IS_WINDOWS and attempt < 5 and not has_symlink_raw_path(raw_t):
                    time.sleep(0.005 * (attempt + 1))
                    continue
                raise
            except FileNotFoundError as exc:
                if IS_WINDOWS and attempt < 5:
                    time.sleep(0.005 * (attempt + 1))
                    continue
                if VfsCapabilities.PHYSICAL_PATH not in self._base_capabilities:
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl) from exc
                raise
            except OSError as exc:
                if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Refusing non-regular or symlink target in open_read: {err_lbl}",
                    ) from exc
                raise
            fd_owned = True
            try:
                f_st = os.fstat(fd)
                if stat.S_ISDIR(f_st.st_mode):
                    raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), err_lbl)
                if not stat.S_ISREG(f_st.st_mode) or has_symlink_raw_path(raw_t):
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Refusing non-regular or symlinked file in open_read: {err_lbl}",
                    )
                if (
                    (l_st.st_ino != 0 or f_st.st_ino != 0)
                    and (f_st.st_ino, f_st.st_dev) != (l_st.st_ino, l_st.st_dev)
                ):
                    os.close(fd)
                    fd_owned = False
                    if attempt < 5:
                        time.sleep(0.005 * (attempt + 1))
                        continue
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Concurrent file inode replacement detected in open_read: {err_lbl}",
                    )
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
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), err_lbl)

    def write_bytes_atomic(
        self,
        uri: SemanticUri,
        data: bytes,
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> None:
        """輸入非根 uri、data: bytes 與 before_replace -> 驗 _require_writable 後委派 _physical_write_bytes_atomic -> 回傳 None，唯讀拋 READONLY_VIOLATION。"""
        self._require_writable()
        _physical_write_bytes_atomic(
            self._scheme,
            self._root_dir,
            uri,
            data,
            before_replace=before_replace,
            expose_path=(VfsCapabilities.PHYSICAL_PATH in self._base_capabilities),
        )

    def write_stream_atomic(
        self,
        uri: SemanticUri,
        chunks: Iterable[bytes],
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> int:
        """輸入非根 uri、chunks 與 before_replace -> 驗 _require_writable 後委派 _physical_write_stream_atomic -> 回傳總寫入位元組數。"""
        self._require_writable()
        return _physical_write_stream_atomic(
            self._scheme,
            self._root_dir,
            uri,
            chunks,
            before_replace=before_replace,
            expose_path=(VfsCapabilities.PHYSICAL_PATH in self._base_capabilities),
        )

    def delete(self, uri: SemanticUri, *, recursive: bool = False) -> bool:
        """輸入非根 uri: SemanticUri 與 recursive: bool -> 驗 _require_writable 後委派 _physical_delete 防 symlink 刪除 -> 回傳 bool，唯讀拋 READONLY_VIOLATION。"""
        self._require_writable()
        return _physical_delete(
            self._scheme,
            self._root_dir,
            uri,
            recursive=recursive,
            expose_path=(VfsCapabilities.PHYSICAL_PATH in self._base_capabilities),
        )

    def move(self, src: SemanticUri, dst: SemanticUri) -> None:
        """輸入同 scheme 非根 src, dst: SemanticUri -> 驗 _require_writable 後委派 _physical_move 防 symlink 搬移 -> 回傳 None，唯讀拋 READONLY_VIOLATION。"""
        self._require_writable()
        _physical_move(
            self._scheme,
            self._root_dir,
            src,
            dst,
            expose_path=(VfsCapabilities.PHYSICAL_PATH in self._base_capabilities),
        )

    def mkdir(self, uri: SemanticUri, *, parents: bool = True) -> None:
        """輸入 uri: SemanticUri, parents: bool -> 驗 _require_writable 委派 _physical_mkdir 建目錄 -> 回傳 None，唯讀拋 READONLY_VIOLATION，衝突拋 FileExistsError。"""
        self._require_writable()
        _physical_mkdir(
            self._scheme,
            self._root_dir,
            uri,
            parents=parents,
            expose_path=(VfsCapabilities.PHYSICAL_PATH in self._base_capabilities),
        )

    def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """輸入目錄 uri 與 recursive: bool -> 驗 ENUMERABLE 後掃描並濾暫存檔、symlink 與 '@' -> 回傳排序 SemanticUri 迭代器，檔案拋 NotADirectoryError。"""
        require_pure_bool(recursive, "recursive")
        if VfsCapabilities.ENUMERABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not enumerable.")
        target = self._resolve_target(uri, allow_root=True)
        raw_t = str(target)
        err_lbl = self._err_label(uri, raw_t)
        if not os.path.lexists(raw_t):
            return iter(())
        if is_symlink_or_reparse(raw_t):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing symlink directory in iter_entries: {err_lbl}")
        if not os.path.isdir(raw_t):
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), err_lbl)
        collected: list[SemanticUri] = []
        base_prefix = f"{uri.rel_path}/" if uri.rel_path else ""
        if not recursive:
            with os.scandir(raw_t) as it:
                entries = sorted(it, key=lambda e: e.name)
            for ent in entries:
                ename = ent.name
                if (
                    is_atomic_staging_filename(ename)
                    or ent.is_symlink()
                    or (IS_WINDOWS and is_symlink_or_reparse(ent.path))
                ):
                    continue
                if ename == "@" or not is_valid_relative_segment(ename):
                    continue
                collected.append(SemanticUri(self._scheme, f"{base_prefix}{ename}"))
            return iter(collected)
        # Why: 列舉濾除 atomic_write_bytes 暫存檔、symlink/reparse 與 '@'，防中介檔外洩或 @/ 佔位符衝突。
        walk_base = safe_realpath(raw_t) if uri.rel_path else safe_realpath(str(self._root_dir))
        walk_base_prefix = walk_base.rstrip("/\\") + os.sep
        for cur_dir, entries in walk_nonsymlink_dir_tree(raw_t, ignored_dir_prefixes=()):
            if cur_dir == walk_base or cur_dir == raw_t:
                dir_sub_prefix = base_prefix
            else:
                if cur_dir.startswith(walk_base_prefix):
                    rel_dir_raw = cur_dir[len(walk_base_prefix) :]
                    rel_dir_parts = rel_dir_raw.replace("\\", "/").split("/") if IS_WINDOWS else rel_dir_raw.split("/")
                else:
                    rel_os_dir = os.path.relpath(cur_dir, walk_base)
                    rel_dir_parts = [p for p in Path(rel_os_dir).parts if p not in ("", ".")]
                if not rel_dir_parts:
                    dir_sub_prefix = base_prefix
                elif any(p == "@" or not is_valid_relative_segment(p) for p in rel_dir_parts):
                    continue
                else:
                    dir_sub_prefix = f"{base_prefix}{'/'.join(rel_dir_parts)}/"
            for ent in entries:
                ename = ent.name
                if (
                    is_atomic_staging_filename(ename)
                    or ent.is_symlink()
                    or (IS_WINDOWS and is_symlink_or_reparse(ent.path))
                ):
                    continue
                if ename == "@" or not is_valid_relative_segment(ename):
                    continue
                collected.append(SemanticUri(self._scheme, f"{dir_sub_prefix}{ename}"))
        collected.sort(key=lambda item: item.rel_path)
        return iter(collected)

    def try_get_physical_path(self, uri: SemanticUri) -> Optional[HostPath]:
        """輸入 uri: SemanticUri -> 先呼叫 _resolve_target(allow_root=True) 驗沙盒邊界再判 PHYSICAL_PATH -> 具備回傳 HostPath、否則 None，越界拋 ACCESS_DENIED。"""
        target = self._resolve_target(uri, allow_root=True)
        if VfsCapabilities.PHYSICAL_PATH not in self._base_capabilities:
            return None
        return target


class _VfsMemFileNode:
    """MemoryVfsProvider 檔案節點 __slots__ 容器。受外層 _lock 保護，data 存不可變 bytes 且無 OS 資源需釋放。"""
    __slots__ = ("data", "mtime_ns", "ino")

    def __init__(self, data: bytes, mtime_ns: int, ino: int) -> None:
        """輸入 data: bytes、mtime_ns: int 與 ino: int -> 直接寫入 __slots__ 欄位（無鎖無 I/O）-> 回傳 None，供持鎖建立檔案節點。"""
        self.data = data
        self.mtime_ns = mtime_ns
        self.ino = ino


class _VfsMemDirNode:
    """MemoryVfsProvider 目錄節點 __slots__ 容器。受外層 _lock 保護，存 mtime_ns 與 ino，階層由字典鍵前綴維護。"""
    __slots__ = ("mtime_ns", "ino")

    def __init__(self, mtime_ns: int, ino: int) -> None:
        """輸入 mtime_ns: int 與 ino: int -> 直接寫入 __slots__ 欄位（無鎖無 OS I/O）-> 回傳 None，供建構根目錄或持鎖建立子目錄。"""
        self.mtime_ns = mtime_ns
        self.ino = ino


class MemoryVfsProvider:
    """零磁碟、執行緒安全且禁 PHYSICAL_PATH 之記憶體 Provider。根 '' (ino=1) 常駐 _dirs，狀態全受單一 RLock 保護。"""

    def __init__(
        self,
        scheme: str,
        *,
        base_capabilities: VfsCapabilities = (
            VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE
        ),
        description: str = "",
    ) -> None:
        """輸入 scheme、無 PHYSICAL_PATH 之 base_capabilities 與 description -> 驗參後建 RLock 與根 '' (ino=1) -> 回傳 None，違規拋 ValueError。"""
        clean_scheme = _validate_vfs_scheme(scheme)
        if not isinstance(base_capabilities, VfsCapabilities):
            raise ValueError(f"MemoryVfsProvider requires VfsCapabilities, got {base_capabilities!r}")
        if VfsCapabilities.PHYSICAL_PATH in base_capabilities:
            raise ValueError("MemoryVfsProvider cannot declare VfsCapabilities.PHYSICAL_PATH.")
        require_pure_str(description, "description")
        self._scheme = clean_scheme
        self._base_capabilities = base_capabilities
        self._description = description
        self._lock = threading.RLock()
        self._next_inode = 2
        self._files: dict[str, _VfsMemFileNode] = {}
        self._dirs: dict[str, _VfsMemDirNode] = {"": _VfsMemDirNode(mtime_ns=time.time_ns(), ino=1)}

    @property
    def scheme(self) -> str:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期通過 _validate_vfs_scheme 之 _scheme -> 恆回傳小寫 str。"""
        return self._scheme

    @property
    def base_capabilities(self) -> VfsCapabilities:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期驗證無 PHYSICAL_PATH 之 _base_capabilities -> 回傳 VfsCapabilities。"""
        return self._base_capabilities

    @property
    def description(self) -> str:
        """唯讀屬性 (no lock, no OS I/O) -> 回傳建構期驗證為純 str 之 _description -> 恆回傳 str 供診斷檢視且絕不拋錯。"""
        return self._description

    def _alloc_ino_locked(self) -> int:
        """前提為呼叫端已持 self._lock（無參無 OS I/O）-> 讀取 _next_inode 並遞增計數 -> 回傳 >=2 之唯一單調遞增 int 虛擬 inode。"""
        ino = self._next_inode
        self._next_inode += 1
        return ino

    def _validate_uri(self, uri: SemanticUri, *, allow_root: bool) -> str:
        """輸入 uri: SemanticUri 與 allow_root: bool（無鎖無 I/O）-> 經 _check_provider_uri_head 驗證後直接取已正規化之 uri.rel_path -> 回傳 str，違規拋 ACCESS_DENIED。"""
        _check_provider_uri_head(uri, self._scheme)
        if not uri.rel_path and not allow_root:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root path for '{uri}'.")
        return uri.rel_path

    def _ensure_ancestors_not_files_locked(self, rel_path: str) -> list[str]:
        """前提為持 self._lock 並輸入 rel_path: str -> 由淺至深驗父前綴未在 _files -> 回傳祖先 list[str]，祖先為檔拋 FileExistsError。"""
        segments = rel_path.split("/")
        ancestors: list[str] = []
        cur = ""
        for seg in segments[:-1]:
            cur = f"{cur}/{seg}" if cur else seg
            if cur in self._files:
                raise FileExistsError(errno.EEXIST, "Ancestor path exists as a regular file.", cur)
            ancestors.append(cur)
        return ancestors

    def get_capabilities(self, uri: SemanticUri) -> VfsCapabilities:
        """輸入 uri: SemanticUri -> 呼叫 _validate_uri(allow_root=True) 驗 scheme 與無 @/（無鎖無 I/O）-> 回傳 _base_capabilities，違規拋錯。"""
        _ = self._validate_uri(uri, allow_root=True)
        return self._base_capabilities

    def exists(self, uri: SemanticUri) -> bool:
        """輸入 uri: SemanticUri -> 驗 URI 後於 self._lock 內查鍵是否在 _files 或 _dirs -> 回傳 bool，scheme 錯拋 ValueError，含 @/ 拋 ACCESS_DENIED。"""
        rel = self._validate_uri(uri, allow_root=True)
        with self._lock:
            return rel in self._files or rel in self._dirs

    def stat(self, uri: SemanticUri) -> VfsStat:
        """輸入 uri: SemanticUri -> 於 self._lock 內查 _files/_dirs 並依 WRITABLE 反轉算 is_readonly -> 回傳 VfsStat（缺失 exists=False）。"""
        rel = self._validate_uri(uri, allow_root=True)
        is_ro = VfsCapabilities.WRITABLE not in self._base_capabilities
        with self._lock:
            fnode = self._files.get(rel)
            if fnode is not None:
                return VfsStat(
                    exists=True,
                    is_dir=False,
                    is_readonly=is_ro,
                    size_bytes=len(fnode.data),
                    mtime_ns=fnode.mtime_ns,
                    ino=fnode.ino,
                )
            dnode = self._dirs.get(rel)
            if dnode is not None:
                return VfsStat(
                    exists=True,
                    is_dir=True,
                    is_readonly=is_ro,
                    size_bytes=0,
                    mtime_ns=dnode.mtime_ns,
                    ino=dnode.ino,
                )
        return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)

    def read_bytes(self, uri: SemanticUri) -> bytes:
        """輸入非根 uri: SemanticUri -> 驗 READABLE 後於 _lock 內拒目錄並取 data -> 回傳 bytes，缺失拋 FileNotFoundError，目錄拋 IsADirectoryError。"""
        if VfsCapabilities.READABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not readable.")
        rel = self._validate_uri(uri, allow_root=False)
        with self._lock:
            if rel in self._dirs:
                raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(uri))
            fnode = self._files.get(rel)
            if fnode is None:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(uri))
            return fnode.data

    def open_read(self, uri: SemanticUri) -> BinaryIO:
        """輸入非根 uri: SemanticUri -> 呼叫 self.read_bytes 取不可變 bytes 並封裝 io.BytesIO -> 回傳無鎖耦合 BinaryIO，缺失拋 FileNotFoundError。"""
        return io.BytesIO(self.read_bytes(uri))

    def write_bytes_atomic(
        self,
        uri: SemanticUri,
        data: bytes,
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> None:
        """輸入非根 uri、data: bytes 與 before_replace -> 驗 WRITABLE 後於 _lock 內補父目錄、配 ino、呼 hook 並寫入 -> 回傳 None，唯讀拋 READONLY_VIOLATION。"""
        if not isinstance(data, bytes):
            raise ValueError(f"write_bytes_atomic requires plain bytes, got {type(data).__name__}")
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Memory scheme '{self._scheme}://' is read-only.")
        rel = self._validate_uri(uri, allow_root=False)
        payload = bytes(data)
        with self._lock:
            if rel in self._dirs:
                raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(uri))
            ancestors = self._ensure_ancestors_not_files_locked(rel)
            now_ns = time.time_ns()
            for anc in ancestors:
                if anc not in self._dirs:
                    self._dirs[anc] = _VfsMemDirNode(mtime_ns=now_ns, ino=self._alloc_ino_locked())
            new_ino = self._alloc_ino_locked()
            # Why: 持鎖寫入前觸發 before_replace(mtime_ns, size, ino) 對齊實體時序；回呼禁爭外鎖防死鎖。
            if before_replace is not None:
                before_replace(now_ns, len(payload), new_ino)
            self._files[rel] = _VfsMemFileNode(data=payload, mtime_ns=now_ns, ino=new_ino)

    def write_stream_atomic(
        self,
        uri: SemanticUri,
        chunks: Iterable[bytes],
        *,
        before_replace: Optional[BeforeReplaceHook] = None,
    ) -> int:
        """輸入非根 uri、bytes 區塊迭代器與 before_replace -> 收集驗證後委派 write_bytes_atomic 原子寫入記憶體節點 -> 回傳總寫入位元組數。"""
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Memory scheme '{self._scheme}://' is read-only.")
        buf = bytearray()
        for chunk in chunks:
            if not isinstance(chunk, bytes):
                raise ValueError(f"write_stream_atomic requires bytes chunks, got {type(chunk).__name__}")
            if chunk:
                buf.extend(chunk)
        payload = bytes(buf)
        self.write_bytes_atomic(uri, payload, before_replace=before_replace)
        return len(payload)

    def delete(self, uri: SemanticUri, *, recursive: bool = False) -> bool:
        """輸入非根 uri 與 recursive: bool -> 驗 WRITABLE 後於 _lock 內刪檔或刪空／遞迴子樹 -> 回傳 bool，唯讀拋 READONLY_VIOLATION，非空拋 ENOTEMPTY。"""
        require_pure_bool(recursive, "recursive")
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Memory scheme '{self._scheme}://' is read-only.")
        rel = self._validate_uri(uri, allow_root=False)
        with self._lock:
            if rel in self._files:
                self._files.pop(rel, None)
                return True
            if rel not in self._dirs:
                return False
            prefix = f"{rel}/"
            child_files = [k for k in self._files if k.startswith(prefix)]
            child_dirs = [k for k in self._dirs if k.startswith(prefix)]
            if (child_files or child_dirs) and not recursive:
                raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), str(uri))
            for k in child_files:
                self._files.pop(k, None)
            for k in child_dirs:
                self._dirs.pop(k, None)
            self._dirs.pop(rel, None)
            return True

    def move(self, src: SemanticUri, dst: SemanticUri) -> None:
        """輸入同 scheme 非根 src, dst: SemanticUri -> 驗 WRITABLE 後於 _lock 內防自包含並搬檔或改子樹前綴 -> 回傳 None，缺失拋 FileNotFoundError。"""
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Memory scheme '{self._scheme}://' is read-only.")
        src_rel = self._validate_uri(src, allow_root=False)
        dst_rel = self._validate_uri(dst, allow_root=False)
        with self._lock:
            if src_rel not in self._files and src_rel not in self._dirs:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(src))
            if src_rel == dst_rel:
                return
            if dst_rel.startswith(f"{src_rel}/"):
                raise ValueError(f"Cannot move directory '{src}' into its own descendant '{dst}'.")
            ancestors = self._ensure_ancestors_not_files_locked(dst_rel)
            now_ns = time.time_ns()
            for anc in ancestors:
                if anc not in self._dirs:
                    self._dirs[anc] = _VfsMemDirNode(mtime_ns=now_ns, ino=self._alloc_ino_locked())
            if src_rel in self._files:
                if dst_rel in self._dirs:
                    raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(dst))
                self._files[dst_rel] = self._files.pop(src_rel)
                return
            if dst_rel in self._files:
                raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(dst))
            dst_prefix = f"{dst_rel}/"
            if dst_rel in self._dirs and (
                any(k.startswith(dst_prefix) for k in self._files)
                or any(k.startswith(dst_prefix) for k in self._dirs)
            ):
                raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), str(dst))
            src_prefix = f"{src_rel}/"
            moved_dirs = {dst_rel: self._dirs.pop(src_rel)}
            for k in [key for key in self._dirs if key.startswith(src_prefix)]:
                moved_dirs[f"{dst_rel}/{k[len(src_prefix):]}"] = self._dirs.pop(k)
            moved_files: dict[str, _VfsMemFileNode] = {}
            for k in [key for key in self._files if key.startswith(src_prefix)]:
                moved_files[f"{dst_rel}/{k[len(src_prefix):]}"] = self._files.pop(k)
            self._dirs.update(moved_dirs)
            self._files.update(moved_files)

    def mkdir(self, uri: SemanticUri, *, parents: bool = True) -> None:
        """輸入 uri: SemanticUri, parents: bool -> 驗 WRITABLE 於 _lock 內補祖先建節點 -> 回傳 None，衝突拋 FileExistsError，父缺拋 FileNotFoundError。"""
        require_pure_bool(parents, "parents")
        if VfsCapabilities.WRITABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.READONLY_VIOLATION, f"Memory scheme '{self._scheme}://' is read-only.")
        rel = self._validate_uri(uri, allow_root=True)
        with self._lock:
            if rel in self._files:
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(uri))
            if rel in self._dirs:
                return
            ancestors = self._ensure_ancestors_not_files_locked(rel)
            if not parents:
                parent_rel = ancestors[-1] if ancestors else ""
                if parent_rel not in self._dirs:
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(uri))
            now_ns = time.time_ns()
            for anc in ancestors:
                if anc not in self._dirs:
                    self._dirs[anc] = _VfsMemDirNode(mtime_ns=now_ns, ino=self._alloc_ino_locked())
            self._dirs[rel] = _VfsMemDirNode(mtime_ns=now_ns, ino=self._alloc_ino_locked())

    def iter_entries(self, uri: SemanticUri, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """輸入目錄 uri: SemanticUri, recursive: bool -> 驗 ENUMERABLE 於 _lock 取鍵集並鎖外排序 -> 回傳 SemanticUri 迭代器，檔案拋 NotADirectoryError。"""
        require_pure_bool(recursive, "recursive")
        if VfsCapabilities.ENUMERABLE not in self._base_capabilities:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Scheme '{self._scheme}://' is not enumerable.")
        rel = self._validate_uri(uri, allow_root=True)
        with self._lock:
            if rel in self._files:
                raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(uri))
            if rel not in self._dirs:
                return iter(())
            all_paths = [k for k in (*self._files.keys(), *self._dirs.keys()) if k]
        prefix = f"{rel}/" if rel else ""
        matched: set[str] = set()
        for cand in all_paths:
            if prefix and not cand.startswith(prefix):
                continue
            tail = cand[len(prefix) :] if prefix else cand
            if not tail:
                continue
            if recursive:
                matched.add(cand)
            elif "/" not in tail:
                matched.add(cand)
        return iter([SemanticUri(self._scheme, p) for p in sorted(matched)])

    def try_get_physical_path(self, uri: SemanticUri) -> Optional[HostPath]:
        """輸入 uri: SemanticUri -> 呼叫 _validate_uri(allow_root=True) 維持與實體後端一致之驗證拋錯（無鎖無 I/O）-> 通過後恆回傳 None。"""
        _ = self._validate_uri(uri, allow_root=True)
        return None
