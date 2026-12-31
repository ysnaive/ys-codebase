"""職責邊界：提供無符號連結（Nonsymlink）路徑收納解析、同目錄暫存檔原子寫入（bytes/JSON）、擁有者專屬私有目錄建立、無連結常規檔安全讀取／雜湊與宣告式目錄樹 Manifest 同步；不負責跨行程鎖協調或變更事件派發。
信任等級：raw_path 探針承接不可信字串並攔截空字串、NUL、越界區段與符號連結；變更型 API 要求 HostPath 並在開啟／取代／刪除前執行無連結驗證。
並發與跨平台 I/O 不變量：原子寫入統一以同目錄 .tmp_<pid>_<hex12> 建立、完整寫入並 fsync 後執行 os.replace（finally 保證清理殘留暫存檔）；POSIX 套用 0o700/0o600 權限與父目錄 fsync，Win32 對短暫鎖檔施行有限退避重試。
"""

from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Callable, Final, Iterator, Optional
import uuid

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    IS_WINDOWS,
    MAX_ENVELOPE_JSON_DEPTH,
    HostPath,
    JsonObject,
    MutableJsonObject,
    clone_strict_json_object,
    is_stat_symlink_or_reparse,
    is_valid_relative_segment,
    normalize_posix_root_alias,
    require_pure_bool,
    require_pure_int,
    safe_realpath,
    strict_parse_json_object,
    validate_relative_segment,
)

BeforeReplaceHook = Callable[[int, int, int], None]
MAX_JSON_FILE_BYTES: Final[int] = 4 * 1024 * 1024
IGNORED_FS_PREFIXES: Final[tuple[str, ...]] = (".tmp_", ".staging_", "__pycache__")
_ATOMIC_STAGING_RE = re.compile(r"\.tmp_\d+_[0-9a-f]{12}$")


def is_atomic_staging_filename(name: str) -> bool:
    """接收單一檔名字串 name，以預編譯正則比對是否符合原子寫入暫存檔命名格式 .tmp_<pid>_<hex12>（純記憶體比對零磁碟 I/O）；回傳 bool 不拋錯。"""
    return ".tmp_" in name and _ATOMIC_STAGING_RE.search(name) is not None


def _lstat_nofollow_or_none(raw_path: str) -> Optional[os.stat_result]:
    """單次 os.lstat 查詢路徑屬性（不跟隨符號連結）；缺失或異常回傳 None。"""
    try:
        return os.lstat(raw_path)
    except (OSError, ValueError):
        return None


def _is_stat_symlink_or_reparse(st: os.stat_result) -> bool:
    """依既有 lstat 結果委派 `is_stat_symlink_or_reparse` 判定符號連結與危險 Windows 重解析點（零額外系統呼叫）。"""
    return is_stat_symlink_or_reparse(st)


def is_symlink_or_reparse(raw_path: str) -> bool:
    """接收原始路徑字串 raw_path，檢查是否為符號連結或危險 Windows 重解析點（SYMLINK / MOUNT_POINT）；命中回傳 True，否則回傳 False。"""
    st = _lstat_nofollow_or_none(raw_path)
    return st is not None and is_stat_symlink_or_reparse(st)


def resolve_contained_subpath(root: HostPath, *parts: str) -> HostPath:
    """接收基準目錄 HostPath root 與相對路徑片段 parts，驗證 root 與目標全程無 Symlink/Reparse、逐段合法且 commonpath 嚴格收納於 root 內；回傳目標 HostPath，空區段／越界拋 ValueError，偵測連結拋 YscbError(SECURITY_GATED)。"""
    if not isinstance(root, HostPath):
        raise ValueError(f"resolve_contained_subpath requires HostPath root, got {root!r}")
    if not IS_WINDOWS:
        raw_root = root.comparison_key
        real_root_raw = os.path.realpath(raw_root)
        if real_root_raw != raw_root or is_symlink_or_reparse(raw_root):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse root directory: {raw_root}")
        if not parts:
            return root
        cleaned = [validate_relative_segment(p, label="contained subpath segment") for p in parts]
        cur = real_root_raw
        ancestor_exists = True
        last_idx = len(cleaned) - 1
        for idx, seg in enumerate(cleaned):
            nxt = f"/{seg}" if cur == "/" else f"{cur}/{seg}"
            if ancestor_exists:
                st = _lstat_nofollow_or_none(nxt)
                if st is None:
                    ancestor_exists = False
                else:
                    if stat.S_ISLNK(st.st_mode):
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse point inside '{root}': {nxt}")
                    if idx < last_idx and not stat.S_ISDIR(st.st_mode):
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Non-directory intermediate path inside '{root}': {nxt}")
            cur = nxt
        return root.join(*cleaned)
    raw_root = str(root)
    real_root_raw = safe_realpath(raw_root)
    if is_symlink_or_reparse(raw_root) or os.path.normcase(real_root_raw) != os.path.normcase(os.path.normpath(raw_root)):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse root directory: {raw_root}")
    if not parts:
        return root
    cleaned = [validate_relative_segment(p, label="contained subpath segment") for p in parts]
    cur = real_root_raw
    deepest_existing = real_root_raw
    ancestor_exists = True
    last_idx = len(cleaned) - 1
    for idx, seg in enumerate(cleaned):
        nxt = os.path.join(cur, seg)
        if ancestor_exists:
            st = _lstat_nofollow_or_none(nxt)
            if st is None:
                ancestor_exists = False
            else:
                if _is_stat_symlink_or_reparse(st):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse point inside '{root}': {nxt}")
                if idx < last_idx and not stat.S_ISDIR(st.st_mode):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Non-directory intermediate path inside '{root}': {nxt}")
                deepest_existing = nxt
        cur = nxt
    if deepest_existing != real_root_raw:
        real_root = os.path.normcase(real_root_raw)
        real_deepest = os.path.normcase(safe_realpath(deepest_existing))
        if real_deepest != os.path.normcase(os.path.normpath(deepest_existing)):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing redirected path inside '{root}': {deepest_existing}")
        try:
            contained_deep = real_deepest != real_root and os.path.commonpath([real_root, real_deepest]) == real_root
        except ValueError:
            contained_deep = False
        if not contained_deep:
            raise YscbError(ErrorCode.SECURITY_GATED, f"Path escaped contained root '{root}': {cur}")
    return HostPath(cur)


def try_resolve_contained_subpath(root: HostPath, *parts: str) -> Optional[HostPath]:
    """接收基準目錄 HostPath root 與相對路徑片段 parts，委派 resolve_contained_subpath 解析安全子路徑並攔截 ValueError、OSError 與 YscbError；合法時回傳目標 HostPath，任何違規或系統錯誤回傳 None。"""
    try:
        return resolve_contained_subpath(root, *parts)
    except (OSError, ValueError, YscbError):
        return None


def _walk_nonsymlink_path(raw_path: str) -> Optional[str]:
    """接收原始路徑字串 raw_path，攔截空值、NUL、半限定路徑與任何符號連結；乾淨回傳標準路徑，違規回傳 None。"""
    if not raw_path or "\x00" in raw_path:
        return None
    walk_path = normalize_posix_root_alias(raw_path)
    walk_st = _lstat_nofollow_or_none(walk_path)
    if walk_st is not None and _is_stat_symlink_or_reparse(walk_st):
        return None
    if not IS_WINDOWS and walk_path.startswith("/"):
        if walk_path == "/":
            return "/" if os.path.realpath("/") == "/" else None
        if (
            "//" not in walk_path
            and not walk_path.endswith("/")
            and "/./" not in walk_path
            and "/../" not in walk_path
            and not walk_path.endswith(("/.", "/.."))
        ):
            if walk_st is not None:
                if os.path.realpath(walk_path) != walk_path:
                    return None
                for seg in walk_path[1:].split("/"):
                    if not is_valid_relative_segment(seg):
                        return None
                return walk_path
            slash_idx = walk_path.rfind("/")
            parent_p = walk_path[:slash_idx] if slash_idx > 0 else "/"
            parent_st = _lstat_nofollow_or_none(parent_p)
            if (
                parent_st is not None
                and stat.S_ISDIR(parent_st.st_mode)
                and os.path.realpath(parent_p) == parent_p
            ):
                for seg in walk_path[1:].split("/"):
                    if not is_valid_relative_segment(seg):
                        return None
                return walk_path
    cand = Path(walk_path)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        return None
    abs_p = cand if cand.is_absolute() else (Path(safe_realpath(".")) / walk_path)
    anchor = abs_p.anchor
    if not anchor:
        return None
    anchor_st = _lstat_nofollow_or_none(anchor)
    if anchor_st is not None and _is_stat_symlink_or_reparse(anchor_st):
        return None
    cur = safe_realpath(anchor)
    cur_st = anchor_st
    tail = str(abs_p)[len(anchor) :]
    segs = tail.replace("\\", "/").split("/") if IS_WINDOWS else tail.split("/")
    for seg in segs:
        if not seg:
            continue
        if seg == ".":
            if cur_st is not None and not stat.S_ISDIR(cur_st.st_mode):
                return None
            continue
        if seg == "..":
            if cur_st is None or _is_stat_symlink_or_reparse(cur_st) or not stat.S_ISDIR(cur_st.st_mode):
                return None
            cur = os.path.dirname(cur)
            cur_st = _lstat_nofollow_or_none(cur)
            if cur_st is not None and _is_stat_symlink_or_reparse(cur_st):
                return None
            continue
        if not is_valid_relative_segment(seg):
            return None
        if cur_st is not None and not stat.S_ISDIR(cur_st.st_mode):
            return None
        parent_exists = cur_st is not None
        cur = os.path.join(cur, seg)
        if parent_exists:
            cur_st = _lstat_nofollow_or_none(cur)
            if cur_st is not None and _is_stat_symlink_or_reparse(cur_st):
                return None
        else:
            cur_st = None
    seps = ("/", "\\") if IS_WINDOWS else ("/",)
    if walk_path.endswith(seps) and cur_st is not None and not stat.S_ISDIR(cur_st.st_mode):
        return None
    if walk_st is not None and os.path.normcase(safe_realpath(walk_path)) != os.path.normcase(cur):
        return None
    return cur


def is_contained_nonsymlink_path(
    root: HostPath | Path | str,
    candidate: HostPath | Path | str,
    *,
    allow_equal: bool = False,
    is_dir: bool = False,
    ignored_dir_prefixes: tuple[str, ...] = (),
    ignored_dir_names: frozenset[str] = frozenset(),
) -> bool:
    """接收基準根與候選路徑，驗證無符號連結、commonpath 收納與忽略目錄規則；全程不拋錯回傳 bool。"""
    raw_root, raw_cand = str(root), str(candidate)
    if not raw_root or "\x00" in raw_root or not raw_cand or "\x00" in raw_cand or is_symlink_or_reparse(raw_cand):
        return False
    real_root = _walk_nonsymlink_path(raw_root)
    if real_root is None:
        if isinstance(root, HostPath) or is_symlink_or_reparse(raw_root):
            return False
        real_root = safe_realpath(raw_root)
    real_cand = _walk_nonsymlink_path(raw_cand)
    if real_cand is None:
        return False
    norm_root, norm_cand = os.path.normcase(real_root), os.path.normcase(real_cand)
    if norm_cand == norm_root:
        return allow_equal
    try:
        if os.path.commonpath([norm_root, norm_cand]) != norm_root:
            return False
        rel = os.path.relpath(real_cand, real_root)
    except ValueError:
        return False
    rel_parts = tuple(p for p in Path(rel).parts if p not in ("", "."))
    if not rel_parts or any(p == ".." for p in rel_parts):
        return False
    dir_parts = rel_parts if is_dir else rel_parts[:-1]
    if ignored_dir_prefixes and any(p.startswith(ignored_dir_prefixes) for p in dir_parts):
        return False
    if ignored_dir_names:
        norm_ignored_names = frozenset(os.path.normcase(n) for n in ignored_dir_names)
        if any(os.path.normcase(p) in norm_ignored_names for p in dir_parts):
            return False
    return True


def resolve_contained_child_dir(
    parent_dir: HostPath,
    candidate_dir: Optional[HostPath | str] = None,
    *,
    expected_name: Optional[str] = None,
    guarded_name: Optional[str] = None,
) -> Optional[HostPath]:
    """接收已驗證父目錄 HostPath parent 與候選子目錄路徑，對齊直屬單一子目錄名稱、檢驗守衛名與 _walk_nonsymlink_path 無連結且為真實目錄；合法回傳子目錄 HostPath，否則回傳 None。"""
    walked_parent = _walk_nonsymlink_path(str(parent_dir))
    if walked_parent is None:
        return None
    for child_name in (expected_name, guarded_name):
        if child_name is None:
            continue
        if not is_valid_relative_segment(child_name):
            return None
        if _walk_nonsymlink_path(os.path.join(walked_parent, child_name)) is None:
            return None
    raw_cand = (
        str(candidate_dir)
        if candidate_dir is not None
        else (os.path.join(walked_parent, expected_name) if expected_name is not None else "")
    )
    if not raw_cand:
        return None
    walked_cand = _walk_nonsymlink_path(raw_cand)
    if walked_cand is None:
        return None
    norm_parent = os.path.normcase(walked_parent)
    norm_child = os.path.normcase(walked_cand)
    if norm_child == norm_parent or os.path.normcase(os.path.dirname(walked_cand)) != norm_parent:
        return None
    if expected_name is not None and norm_child != os.path.normcase(os.path.join(walked_parent, expected_name)):
        return None
    try:
        return HostPath(walked_cand)
    except (OSError, ValueError):
        return None


def _validate_file_mode(file_mode: Optional[int]) -> Optional[int]:
    """接收可選 POSIX 權限位元遮罩 file_mode，驗證其為 None 或介於 0..0o7777 之純 int（拒絕 bool）；合法回傳原值，型別或範圍違規拋 ValueError。"""
    if file_mode is None:
        return None
    if isinstance(file_mode, bool) or not isinstance(file_mode, int) or not (0 <= file_mode <= 0o7777):
        raise ValueError(f"file_mode must be an int permission mask in 0..0o7777 (not bool), got {file_mode!r}")
    return file_mode


def has_symlink_raw_path(raw_path: str) -> bool:
    """接收原始路徑字串 raw_path，委派 _walk_nonsymlink_path 檢查目標本身或任一祖先區段是否包含空字串、NUL、非法區段或 Symlink/Reparse Point；含任何違規回傳 True，全程乾淨回傳 False。"""
    return _walk_nonsymlink_path(raw_path) is None


def assert_no_symlink_raw_path(raw_path: str) -> None:
    """接收原始路徑字串 raw_path，呼叫 has_symlink_raw_path 驗證目標與整條祖先鏈無符號連結或非法區段；通過回傳 None，命中時拋出 YscbError(SECURITY_GATED)。"""
    if has_symlink_raw_path(raw_path):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing filesystem operation across symlink path: {raw_path}")


_FSYNC_IGNORABLE_ERRNOS: Final[frozenset[int]] = frozenset(
    {
        errno.EINVAL,
        errno.EROFS,
        errno.EBADF,
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        errno.EOPNOTSUPP,
    }
)


_POSIX_DIR_FSYNC_FLAGS: Final[int] = (
    0 if IS_WINDOWS else (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
)


def _fsync_parent_dir_posix(parent_dir: Path) -> None:
    """於 POSIX 環境以 O_RDONLY|O_DIRECTORY|O_NOFOLLOW 開啟目標父目錄執行 os.fsync 後關閉 fd，確保目錄項目重新命名持久化；遇到檔案系統不支援之 EINVAL/ENOTSUP 等軟錯誤靜默略過，硬 I/O 錯誤拋 OSError。"""
    if IS_WINDOWS:
        return
    try:
        dir_fd = os.open(str(parent_dir), _POSIX_DIR_FSYNC_FLAGS)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in _FSYNC_IGNORABLE_ERRNOS:
            raise
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass


def _existing_posix_file_mode(dst_str: str) -> Optional[int]:
    """於 POSIX 環境對既有目標路徑執行 os.lstat，若存在且為常規檔（S_ISREG）則擷取其 S_IMODE 權限位元回傳；Win32 平台、檔案不存在或 OSError 時回傳 None。"""
    if IS_WINDOWS:
        return None
    try:
        st = os.lstat(dst_str)
    except OSError:
        return None
    if stat.S_ISREG(st.st_mode):
        return stat.S_IMODE(st.st_mode)
    return None


def _write_stream_and_fsync_temp(
    tmp_path: str,
    chunks: Iterable[bytes],
    file_mode: Optional[int],
) -> int:
    """接收暫存路徑、bytes 區塊迭代器與目標權限，串流寫入、於 POSIX 套用權限並 fsync，回傳總寫入位元組數。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (os.O_BINARY if IS_WINDOWS else os.O_NOFOLLOW)
    mode = file_mode if (file_mode is not None and not IS_WINDOWS) else 0o666
    fd = os.open(tmp_path, flags, mode)
    try:
        f = os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise
    total_bytes = 0
    with f:
        for chunk in chunks:
            if not isinstance(chunk, bytes):
                raise ValueError(f"atomic_write_stream requires bytes chunks, got {type(chunk).__name__}")
            if chunk:
                f.write(chunk)
                total_bytes += len(chunk)
        f.flush()
        if file_mode is not None and not IS_WINDOWS:
            os.fchmod(f.fileno(), file_mode)
        try:
            os.fsync(f.fileno())
        except OSError as exc:
            if exc.errno not in _FSYNC_IGNORABLE_ERRNOS:
                raise
    return total_bytes


def _write_and_fsync_temp(tmp_path: str, data: bytes, file_mode: Optional[int]) -> None:
    """接收同目錄暫存檔路徑 tmp_path、位元組資料與目標權限模式，以 O_WRONLY|O_CREAT|O_EXCL 寫入全部位元組、於 POSIX 套用權限並執行 os.fsync 後關閉；失敗拋 OSError。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (os.O_BINARY if IS_WINDOWS else os.O_NOFOLLOW)
    mode = file_mode if (file_mode is not None and not IS_WINDOWS) else 0o666
    fd = os.open(tmp_path, flags, mode)
    try:
        f = os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise
    with f:
        f.write(data)
        f.flush()
        if file_mode is not None and not IS_WINDOWS:
            os.fchmod(f.fileno(), file_mode)
        try:
            os.fsync(f.fileno())
        except OSError as exc:
            if exc.errno not in _FSYNC_IGNORABLE_ERRNOS:
                raise


def _replace_with_nt_retry(tmp_path: str, dst_path: str) -> None:
    """接收已落盤暫存檔路徑 tmp_path 與目標路徑 dst_path，執行 os.replace 原子覆寫；POSIX 直接取代，Win32 遇防毒或索引器引發之 PermissionError 時以指數退避最多重試 6 次，耗盡仍失敗則拋出原始 OSError。"""
    if not IS_WINDOWS:
        os.replace(tmp_path, dst_path)
        return
    for attempt in range(6):
        try:
            os.replace(tmp_path, dst_path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * (attempt + 1))


def _resolve_effective_posix_mode(
    base_mode: Optional[int],
    executable: Optional[bool],
) -> Optional[int]:
    """依基底 POSIX 權限與可選 executable 旗標計算目標權限位元（Win32 回 None）；無 I/O。"""
    if IS_WINDOWS or executable is None:
        return base_mode
    if executable:
        if base_mode is None:
            return 0o755
        exec_bits = ((base_mode & 0o444) >> 2) | 0o100
        return base_mode | exec_bits
    if base_mode is None:
        return None
    return base_mode & ~0o111


def atomic_write_stream(
    dest: HostPath,
    chunks: Iterable[bytes],
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    file_mode: Optional[int] = None,
    executable: Optional[bool] = None,
) -> int:
    """接收目標 HostPath、bytes 區塊迭代器與可選鉤子／權限／可執行旗標，串流寫入同目錄暫存檔並 fsync 後原子替換，失敗或中途中斷時於 finally 清理殘留暫存檔；回傳實際寫入總位元組數。"""
    _validate_file_mode(file_mode)
    if executable is not None:
        require_pure_bool(executable, "executable")
    dst_str = str(dest)
    assert_no_symlink_raw_path(dst_str)
    parent_dir = dest.path.parent
    if not os.path.isdir(parent_dir):
        os.makedirs(parent_dir, exist_ok=True)
        assert_no_symlink_raw_path(dst_str)
    base_mode = file_mode if file_mode is not None else _existing_posix_file_mode(dst_str)
    eff_mode = _resolve_effective_posix_mode(base_mode, executable)
    tmp_path = f"{dst_str}.tmp_{os.getpid()}_{uuid.uuid4().hex[:12]}"
    try:
        total_bytes = _write_stream_and_fsync_temp(tmp_path, chunks, eff_mode)
        if before_replace is not None:
            st = os.stat(tmp_path, follow_symlinks=False)
            before_replace(st.st_mtime_ns, st.st_size, st.st_ino)
        if is_symlink_or_reparse(dst_str):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing filesystem operation across symlink path: {dst_str}")
        _replace_with_nt_retry(tmp_path, dst_str)
        _fsync_parent_dir_posix(parent_dir)
        return total_bytes
    finally:
        if os.path.lexists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def atomic_write_bytes(
    dest: HostPath,
    data: bytes,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    file_mode: Optional[int] = None,
    executable: Optional[bool] = None,
) -> None:
    """接收目標 HostPath dest、bytes 資料與選填替換前鉤子／權限模式／可執行旗標，驗證目標與父目錄無連結後建立同目錄 .tmp_<pid>_<hex12> 完整寫入並 fsync、執行鉤子與原子 replace 並同步父目錄（finally 清理殘留暫存檔）；違規或 I/O 失敗拋錯。"""
    _validate_file_mode(file_mode)
    if executable is not None:
        require_pure_bool(executable, "executable")
    dst_str = str(dest)
    assert_no_symlink_raw_path(dst_str)
    parent_dir = dest.path.parent
    if not os.path.isdir(parent_dir):
        os.makedirs(parent_dir, exist_ok=True)
        assert_no_symlink_raw_path(dst_str)
    base_mode = file_mode if file_mode is not None else _existing_posix_file_mode(dst_str)
    eff_mode = _resolve_effective_posix_mode(base_mode, executable)
    tmp_path = f"{dst_str}.tmp_{os.getpid()}_{uuid.uuid4().hex[:12]}"
    try:
        _write_and_fsync_temp(tmp_path, data, eff_mode)
        if before_replace is not None:
            st = os.stat(tmp_path, follow_symlinks=False)
            before_replace(st.st_mtime_ns, st.st_size, st.st_ino)
        if is_symlink_or_reparse(dst_str):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing filesystem operation across symlink path: {dst_str}")
        _replace_with_nt_retry(tmp_path, dst_str)
        _fsync_parent_dir_posix(parent_dir)
    finally:
        if os.path.lexists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def atomic_write_json(
    dest: HostPath,
    payload: JsonObject,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    file_mode: Optional[int] = None,
) -> None:
    """接收目標 HostPath dest 與映射 payload，先經 clone_strict_json_object 驗證無 NaN/Inf/非字串鍵之純 JSON 結構並序列化為縮排 UTF-8 位元組（尾隨 LF），再委派 atomic_write_bytes 原子落盤；型別或寫入失敗拋錯。"""
    normalized = clone_strict_json_object(
        payload,
        max_depth=MAX_ENVELOPE_JSON_DEPTH + 1,
        label="atomic_write_json payload",
    )
    try:
        encoded = (json.dumps(normalized, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    except RecursionError as exc:
        raise ValueError("atomic_write_json payload exceeded maximum recursion depth.") from exc
    atomic_write_bytes(dest, encoded, before_replace=before_replace, file_mode=file_mode)


def silent_unlink(target: HostPath) -> None:
    """接收目標 HostPath target，先以 has_symlink_raw_path 確認目標與祖先非符號連結後執行 Path.unlink(missing_ok=True) 並吞除 OSError；全程不跟隨連結且不拋錯回傳 None。"""
    try:
        if has_symlink_raw_path(str(target)):
            return
        target.path.unlink(missing_ok=True)
    except OSError:
        pass


def silent_unlink_contained(root: HostPath, *parts: str) -> None:
    """接收基準目錄 HostPath root 與相對路徑片段 parts，先經 resolve_contained_subpath 驗證無連結收納邊界後呼叫 silent_unlink 移除目標；若路徑越界、含連結或不存在皆靜默回傳 None。"""
    try:
        resolved = resolve_contained_subpath(root, *parts)
    except (OSError, ValueError, YscbError):
        return
    silent_unlink(resolved)


def ensure_private_dir(target_dir: HostPath) -> None:
    """接收目標目錄 HostPath target，驗證無連結後以 0o700 建立目錄並於 POSIX 套用 chmod(0o700)；非目錄或含連結拋 ValueError/YscbError。"""
    if not isinstance(target_dir, HostPath):
        raise ValueError(f"ensure_private_dir requires HostPath, got {target_dir!r}")
    raw_dir = str(target_dir)
    assert_no_symlink_raw_path(raw_dir)
    try:
        os.makedirs(raw_dir, mode=0o700, exist_ok=True)
        st_dir = os.lstat(raw_dir)
    except OSError as exc:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed creating private directory '{raw_dir}': {exc}") from exc
    assert_no_symlink_raw_path(raw_dir)
    if not stat.S_ISDIR(st_dir.st_mode):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Private directory target '{raw_dir}' is not a directory.")
    if not IS_WINDOWS:
        try:
            os.chmod(raw_dir, 0o700)
        except OSError as exc:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed setting 0o700 permissions on '{raw_dir}': {exc}") from exc


def _make_entry_writable_nofollow(raw_path: str) -> None:
    """接收原始路徑 raw_path，於確認非 Symlink/Reparse 後透過 lstat 補齊擁有者讀寫權限（目錄額外補齊 S_IXUSR）以解除唯讀阻刪狀態，任何 OSError 靜默忽略並回傳 None。"""
    if is_symlink_or_reparse(raw_path):
        return
    try:
        st = os.lstat(raw_path)
        if stat.S_ISDIR(st.st_mode):
            extra = (stat.S_IWRITE | stat.S_IREAD) if IS_WINDOWS else (stat.S_IWUSR | stat.S_IRUSR | stat.S_IXUSR)
            os.chmod(raw_path, stat.S_IMODE(st.st_mode) | extra)
        elif stat.S_ISREG(st.st_mode):
            os.chmod(raw_path, stat.S_IMODE(st.st_mode) | stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _rename_case_variant_if_needed(parent_raw: str, desired_name: str) -> None:
    """於不區分大小寫檔案系統掃描父目錄 parent_raw，若發現與目標檔名 name 同實體（samefile）但大小寫相異之既有項目，透過同目錄兩階段暫存更名修正為精確大小寫（第二段失敗嘗試回滾）；I/O 失敗拋 OSError。"""
    if not os.path.isdir(parent_raw) or is_symlink_or_reparse(parent_raw):
        return
    desired_fold = desired_name.casefold()
    desired_path = os.path.join(parent_raw, desired_name)
    matched_actual: Optional[str] = None
    try:
        with os.scandir(parent_raw) as it:
            for ent in it:
                if ent.name != desired_name and ent.name.casefold() == desired_fold:
                    if os.path.lexists(desired_path) and not is_symlink_or_reparse(ent.path):
                        try:
                            if os.path.samefile(ent.path, desired_path):
                                matched_actual = ent.path
                                break
                        except OSError:
                            continue
    except OSError:
        return
    if matched_actual is None:
        return
    _make_entry_writable_nofollow(parent_raw)
    _make_entry_writable_nofollow(matched_actual)
    tmp_case = os.path.join(parent_raw, f".tmp_case_{os.getpid()}_{uuid.uuid4().hex[:12]}")
    _replace_with_nt_retry(matched_actual, tmp_case)
    try:
        _replace_with_nt_retry(tmp_case, desired_path)
    except BaseException:
        if os.path.lexists(tmp_case) and not os.path.lexists(matched_actual):
            try:
                _replace_with_nt_retry(tmp_case, matched_actual)
            except OSError:
                pass
        raise


def _remove_entry_strict_with_retry(
    raw_entry: str,
    remove_op: Callable[[str], object],
    *,
    symlink_ctx: str,
    fail_desc: str,
) -> None:
    """接收原始項目路徑與移除算子 remove_op，每輪重驗非 Symlink/Reparse 並補齊父項與自身寫入權限（Win32 退避重試 6 次）；連結拋 SECURITY_GATED，殘留拋 ACCESS_DENIED。"""
    last_exc: Optional[OSError] = None
    max_tries = 6 if IS_WINDOWS else 2
    for attempt in range(max_tries):
        if not os.path.lexists(raw_entry):
            return
        if is_symlink_or_reparse(raw_entry):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink during {symlink_ctx}: {raw_entry}")
        _make_entry_writable_nofollow(os.path.dirname(raw_entry))
        _make_entry_writable_nofollow(raw_entry)
        try:
            remove_op(raw_entry)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            last_exc = exc
            if IS_WINDOWS and attempt + 1 < max_tries:
                time.sleep(0.01 * (attempt + 1))
                continue
            break
    if last_exc is not None and os.path.lexists(raw_entry):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed removing {fail_desc}: {last_exc}") from last_exc


def _unlink_extra_file_strict(raw_file: str) -> None:
    """接收待清除多餘檔案路徑 raw_file，委派 _remove_entry_strict_with_retry 執行無連結權限修補與退避刪除；違規拋 SECURITY_GATED 或 ACCESS_DENIED。"""
    _remove_entry_strict_with_retry(
        raw_file,
        os.unlink,
        symlink_ctx="directory sync",
        fail_desc=f"stale file '{raw_file}' during directory sync",
    )


def _safe_samefile_nofollow(path_a: str, path_b: str) -> bool:
    """接收兩路徑字串 path_a 與 path_b，確認兩者皆 lexists 且皆非 Symlink/Reparse 後呼叫 os.path.samefile 比對底層實體是否相同；同實體回傳 True，任一缺檔、含連結或 OSError 回傳 False。"""
    if not os.path.lexists(path_a) or not os.path.lexists(path_b):
        return False
    if is_symlink_or_reparse(path_a) or is_symlink_or_reparse(path_b):
        return False
    try:
        return os.path.samefile(path_a, path_b)
    except OSError:
        return False


def _rmdir_strict_with_retry(raw_dir: str, label: str) -> None:
    """接收待移除空目錄路徑 raw_dir 與錯誤標籤，委派 _remove_entry_strict_with_retry 執行無連結權限修補與退避 rmdir；違規拋 SECURITY_GATED 或 ACCESS_DENIED。"""
    _remove_entry_strict_with_retry(
        raw_dir,
        os.rmdir,
        symlink_ctx=label,
        fail_desc=f"{label} '{raw_dir}'",
    )


def _unlink_nofollow_or_reparse(raw_entry: str) -> None:
    """單項移除常規檔或符號連結／Windows Junction（遇唯讀自動補寫入權限，絕不跟隨連結目標）。"""
    st = _lstat_nofollow_or_none(raw_entry)
    if st is None:
        return
    if is_stat_symlink_or_reparse(st):
        try:
            os.unlink(raw_entry)
            return
        except FileNotFoundError:
            return
        except OSError:
            try:
                # Why: Windows 目錄連結與 Junction 須改由 os.rmdir 僅拆連結本體
                os.rmdir(raw_entry)
            except FileNotFoundError:
                return
            return
    try:
        os.unlink(raw_entry)
    except FileNotFoundError:
        return
    except PermissionError:
        _make_entry_writable_nofollow(os.path.dirname(raw_entry))
        _make_entry_writable_nofollow(raw_entry)
        try:
            os.unlink(raw_entry)
        except FileNotFoundError:
            return


def _rmtree_nofollow_once(raw_root: str) -> None:
    """單趟後序迭代安全刪樹：絕不跟隨符號連結或 Windows Junction，遇唯讀目錄／檔案自動補寫入權限。"""
    root_st = _lstat_nofollow_or_none(raw_root)
    if root_st is None:
        return
    if is_stat_symlink_or_reparse(root_st) or not stat.S_ISDIR(root_st.st_mode):
        _make_entry_writable_nofollow(os.path.dirname(raw_root))
        _unlink_nofollow_or_reparse(raw_root)
        return
    stack: list[tuple[str, bool]] = [(raw_root, False)]
    while stack:
        cur_dir, visited = stack.pop()
        if visited:
            _make_entry_writable_nofollow(cur_dir)
            try:
                os.rmdir(cur_dir)
            except FileNotFoundError:
                pass
            except PermissionError:
                _make_entry_writable_nofollow(os.path.dirname(cur_dir))
                _make_entry_writable_nofollow(cur_dir)
                try:
                    os.rmdir(cur_dir)
                except FileNotFoundError:
                    pass
            continue
        _make_entry_writable_nofollow(cur_dir)
        stack.append((cur_dir, True))
        try:
            with os.scandir(cur_dir) as entries_it:
                entries = list(entries_it)
        except FileNotFoundError:
            stack.pop()
            continue
        for entry in entries:
            entry_path = entry.path
            ent_st = _lstat_nofollow_or_none(entry_path)
            if ent_st is None:
                continue
            if is_stat_symlink_or_reparse(ent_st):
                _unlink_nofollow_or_reparse(entry_path)
            elif stat.S_ISDIR(ent_st.st_mode):
                stack.append((entry_path, False))
            else:
                _unlink_nofollow_or_reparse(entry_path)


def robust_rmtree_nofollow(
    target: Path,
    *,
    max_retries: int = 6,
    ignore_missing: bool = True,
) -> None:
    """接收目標路徑 `target`，以無遞迴後序迭代安全刪除整棵目錄樹（遇符號連結／Windows Junction 僅拆連結本體絕不穿透，遇唯讀／短暫鎖檔補權限並線性退避重試）；逾重試上限重拋 `OSError`。"""
    require_pure_int(max_retries, "robust_rmtree_nofollow.max_retries", min_val=1)
    require_pure_bool(ignore_missing, "robust_rmtree_nofollow.ignore_missing")
    raw_root = os.fspath(target)
    if not raw_root or not os.path.lexists(raw_root):
        if ignore_missing:
            return
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), raw_root)
    for attempt in range(max_retries):
        if not os.path.lexists(raw_root):
            return
        try:
            _rmtree_nofollow_once(raw_root)
            return
        except OSError:
            if not os.path.lexists(raw_root):
                return
            if attempt + 1 >= max_retries:
                raise
            time.sleep(0.015 * (attempt + 1))


def _rmtree_blocking_subdir_strict(raw_dir: str) -> None:
    """接收阻擋檔案寫入之非連結子目錄 raw_dir，透過 walk_nonsymlink_dir_tree 逆序由下而上逐一嚴格刪除內部常規檔與空子目錄，最後移除根子目錄；含連結拋 SECURITY_GATED，殘留拋 ACCESS_DENIED。"""
    _make_entry_writable_nofollow(os.path.dirname(raw_dir))
    _make_entry_writable_nofollow(raw_dir)
    for cur_dir, entries in list(walk_nonsymlink_dir_tree(raw_dir, ignored_dir_prefixes=()))[::-1]:
        _make_entry_writable_nofollow(cur_dir)
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink inside '{raw_dir}': {ent.path}")
            if not ent.is_dir(follow_symlinks=False):
                _unlink_extra_file_strict(ent.path)
        if cur_dir != raw_dir:
            _rmdir_strict_with_retry(cur_dir, "blocking subdirectory")
    _rmdir_strict_with_retry(raw_dir, "blocking directory")


def sync_tree_from_manifest(
    target_dir: HostPath,
    files_map: Mapping[str, bytes],
    *,
    dirs: Sequence[str] = (),
    exists: bool = True,
    private_mode: bool = False,
) -> None:
    """接收目標目錄 HostPath target_dir、相對路徑對 bytes 映射 files_map 與存在／保留集合，驗證無大小寫碰撞與無連結後執行大小寫正名、逐檔原子寫入並嚴格清除不在清單內之多餘檔案與空目錄（exists=False 時整樹清除）；違規拋 YscbError。"""
    if not isinstance(target_dir, HostPath):
        raise ValueError(f"sync_tree_from_manifest requires HostPath target_dir, got {target_dir!r}")
    raw_live = str(target_dir)
    assert_no_symlink_raw_path(raw_live)

    target_files: dict[str, bytes] = {}
    target_dirs: set[str] = set()
    for rel_dir in dirs:
        if rel_dir and rel_dir != ".":
            clean_parts = [validate_relative_segment(p, label="sync_tree dir segment") for p in rel_dir.split("/") if p]
            for idx in range(1, len(clean_parts) + 1):
                target_dirs.add("/".join(clean_parts[:idx]))
    for rel_posix, payload in files_map.items():
        if not isinstance(payload, (bytes, bytearray)):
            raise ValueError(f"sync_tree_from_manifest payload for {rel_posix!r} must be bytes")
        clean_parts = [validate_relative_segment(p, label="sync_tree file segment") for p in rel_posix.split("/") if p]
        if not clean_parts:
            raise ValueError(f"Invalid empty relative file path in sync_tree_from_manifest: {rel_posix!r}")
        norm_rel = "/".join(clean_parts)
        if norm_rel in target_files:
            raise ValueError(f"Duplicate file path in sync_tree_from_manifest: {norm_rel!r}")
        target_files[norm_rel] = bytes(payload)
        for idx in range(1, len(clean_parts)):
            target_dirs.add("/".join(clean_parts[:idx]))

    collisions = sorted(set(target_files) & target_dirs)
    if collisions:
        raise ValueError(f"File and directory path collision in sync_tree_from_manifest: {collisions[0]!r}")

    target_phys_files: list[str] = []
    if exists:
        if os.path.lexists(raw_live) and not os.path.isdir(raw_live):
            _unlink_extra_file_strict(raw_live)
        if private_mode:
            ensure_private_dir(target_dir)
        else:
            os.makedirs(raw_live, exist_ok=True)
        for rel_dir in sorted(target_dirs, key=lambda d: (d.count("/"), d)):
            parts = rel_dir.split("/")
            parent_hp = resolve_contained_subpath(target_dir, *parts[:-1]) if len(parts) > 1 else target_dir
            _rename_case_variant_if_needed(str(parent_hp), parts[-1])
            sub_hp = resolve_contained_subpath(target_dir, *parts)
            raw_sub = str(sub_hp)
            if is_symlink_or_reparse(raw_sub):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink inside '{target_dir}': {raw_sub}")
            if os.path.lexists(raw_sub) and not os.path.isdir(raw_sub):
                _unlink_extra_file_strict(raw_sub)
            if private_mode:
                ensure_private_dir(sub_hp)
            else:
                os.makedirs(raw_sub, exist_ok=True)
        for rel_posix, f_bytes in sorted(target_files.items()):
            parts = rel_posix.split("/")
            parent_hp = resolve_contained_subpath(target_dir, *parts[:-1]) if len(parts) > 1 else target_dir
            _rename_case_variant_if_needed(str(parent_hp), parts[-1])
            f_hp = resolve_contained_subpath(target_dir, *parts)
            raw_f = str(f_hp)
            if is_symlink_or_reparse(raw_f):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink inside '{target_dir}': {raw_f}")
            if os.path.isdir(raw_f):
                _rmtree_blocking_subdir_strict(raw_f)
            elif IS_WINDOWS and os.path.lexists(raw_f):
                _make_entry_writable_nofollow(raw_f)
            atomic_write_bytes(f_hp, f_bytes, file_mode=(0o600 if private_mode else None))
            target_phys_files.append(raw_f)
    elif os.path.lexists(raw_live) and not os.path.isdir(raw_live):
        _unlink_extra_file_strict(raw_live)
        return

    if not os.path.isdir(raw_live):
        return

    folded_targets: dict[str, list[str]] = {}
    for phys_p in target_phys_files:
        rel_k = os.path.relpath(phys_p, raw_live).replace("\\", "/").casefold()
        folded_targets.setdefault(rel_k, []).append(phys_p)

    existing_dirs: list[tuple[str, str]] = []
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_live, ignored_dir_prefixes=()):
        rel_cur = os.path.relpath(cur_dir, raw_live)
        dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
        if dir_parts:
            existing_dirs.append(("/".join(dir_parts), cur_dir))
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink inside '{target_dir}': {ent.path}")
            if not ent.is_dir(follow_symlinks=False):
                cur_rel_dir = "/".join(dir_parts)
                if (
                    exists
                    and not private_mode
                    and (not cur_rel_dir or cur_rel_dir in target_dirs)
                    and is_atomic_staging_filename(ent.name)
                ):
                    continue
                rel_file = "/".join((*dir_parts, ent.name))
                if exists and rel_file in target_files:
                    continue
                same_target = any(
                    _safe_samefile_nofollow(ent.path, cand_phys)
                    for cand_phys in folded_targets.get(rel_file.casefold(), ())
                )
                if not same_target:
                    _unlink_extra_file_strict(ent.path)

    target_dir_phys = tuple(
        str(resolve_contained_subpath(target_dir, *d.split("/")))
        for d in target_dirs
        if exists
    )
    for rel_dir, raw_dir in sorted(existing_dirs, key=lambda item: item[0].count("/"), reverse=True):
        if exists and rel_dir in target_dirs:
            continue
        if exists and any(
            _safe_samefile_nofollow(raw_dir, tp)
            for tp in target_dir_phys
            if os.path.basename(tp).casefold() == os.path.basename(raw_dir).casefold()
        ):
            continue
        _rmdir_strict_with_retry(raw_dir, "stale directory")
    if not exists and os.path.lexists(raw_live):
        _rmdir_strict_with_retry(raw_live, "rollback root")


@contextmanager
def _open_verified_nofollow_regular(
    raw_path: str,
    *,
    max_bytes: Optional[int] = None,
    expected_stat: Optional[os.stat_result] = None,
) -> Iterator[Optional[io.BufferedReader]]:
    """接收原始路徑 raw_path、可選上限與預期 stat，驗證無連結與常規檔後開啟二進位 reader（Win32 遇短暫鎖檔退避重試，finally 必關檔）；超限或非目標檔回傳 None。"""
    flags = os.O_RDONLY | (os.O_BINARY if IS_WINDOWS else os.O_NOFOLLOW)
    max_attempts = 1 if expected_stat is not None else 6
    for attempt in range(max_attempts):
        if has_symlink_raw_path(raw_path):
            yield None
            return
        try:
            l_st = expected_stat if expected_stat is not None else os.stat(raw_path, follow_symlinks=False)
            if not stat.S_ISREG(l_st.st_mode) or (max_bytes is not None and l_st.st_size > max_bytes):
                yield None
                return
            fd = os.open(raw_path, flags)
        except PermissionError:
            if IS_WINDOWS and attempt + 1 < max_attempts:
                time.sleep(0.005 * (attempt + 1))
                continue
            raise
        except OSError as exc:
            if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                yield None
                return
            raise
        try:
            f_st = os.fstat(fd)
            if not stat.S_ISREG(f_st.st_mode) or (max_bytes is not None and f_st.st_size > max_bytes):
                os.close(fd)
                yield None
                return
            if l_st.st_ino and f_st.st_ino and (f_st.st_ino, f_st.st_dev) != (l_st.st_ino, l_st.st_dev):
                os.close(fd)
                if expected_stat is None and attempt + 1 < max_attempts:
                    continue
                yield None
                return
            raw_io = os.fdopen(fd, "rb")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        with raw_io as handle:
            yield handle
            return
    yield None


def read_nofollow_regular_bytes(
    raw_path: str,
    *,
    max_bytes: Optional[int] = None,
    expected_stat: Optional[os.stat_result] = None,
) -> Optional[bytes]:
    """接收原始路徑 raw_path、可選上限 max_bytes 與預期 stat，開啟常規檔並驗證不超過上限；正常回傳 bytes，超限或非目標回傳 None。"""
    with _open_verified_nofollow_regular(raw_path, max_bytes=max_bytes, expected_stat=expected_stat) as handle:
        if handle is None:
            return None
        data = handle.read(max_bytes + 1) if max_bytes is not None else handle.read()
    if max_bytes is not None and len(data) > max_bytes:
        return None
    return data


def hash_nofollow_regular_sha256(
    raw_path: str,
    *,
    expected_stat: Optional[os.stat_result] = None,
) -> str:
    """接收原始路徑 raw_path 與可選預期 stat，串流計算常規檔 SHA-256 十六進位摘要；成功回傳 64 字元小寫 hex 字串，不符條件回傳空字串。"""
    with _open_verified_nofollow_regular(raw_path, expected_stat=expected_stat) as handle:
        if handle is None:
            return ""
        hasher = hashlib.sha256()
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _try_admit_walk_dir(
    raw_dir: str,
    real_root_norm: Optional[str],
    visited_inodes: set[tuple[int, int]],
    visited_paths: set[str],
) -> Optional[str]:
    """接收待走訪目錄 raw_dir、正規化根路徑與已造訪集合，驗證非連結真實目錄、收納於根內且無循環後登記；准入回傳 real_dir，否則回傳 None。"""
    if is_symlink_or_reparse(raw_dir):
        return None
    try:
        st = os.lstat(raw_dir)
        if not stat.S_ISDIR(st.st_mode):
            return None
        try:
            real_dir = safe_realpath(raw_dir)
        except UnicodeEncodeError:
            real_dir = os.path.realpath(raw_dir)
    except OSError:
        return None
    norm_real = os.path.normcase(real_dir)
    if norm_real != os.path.normcase(os.path.normpath(raw_dir)) or norm_real in visited_paths:
        return None
    if real_root_norm is not None:
        try:
            if os.path.commonpath([real_root_norm, norm_real]) != real_root_norm:
                return None
        except ValueError:
            return None
    if st.st_ino > 0:
        dev_ino = (st.st_dev, st.st_ino)
        if dev_ino in visited_inodes:
            return None
        visited_inodes.add(dev_ino)
    visited_paths.add(norm_real)
    return real_dir


def walk_nonsymlink_dir_tree(
    root_dir: str,
    *,
    ignored_dir_prefixes: tuple[str, ...] = (".tmp_", ".staging_", "__pycache__"),
    ignored_dir_names: frozenset[str] = frozenset(),
    dir_pruner: Optional[Callable[[str], bool]] = None,
) -> Iterator[tuple[str, tuple[os.DirEntry[str], ...]]]:
    """接收根目錄路徑字串 root_dir、忽略前綴／目錄名集合與可選目錄剪枝鉤子，准入根目錄後以字典序穩定 DFS 執行 os.scandir，跳過符號連結、受剪枝目錄、越界目錄與 inode 循環；逐層 yield (cur_dir, entries)。"""
    root_dir = normalize_posix_root_alias(root_dir)
    visited_inodes: set[tuple[int, int]] = set()
    visited_paths: set[str] = set()
    real_root = _try_admit_walk_dir(root_dir, None, visited_inodes, visited_paths)
    if real_root is None:
        return
    norm_ignored_names = frozenset(os.path.normcase(n) for n in ignored_dir_names) if ignored_dir_names else frozenset()
    real_root_norm = os.path.normcase(real_root)
    stack: list[str] = [real_root]
    while stack:
        cur_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = tuple(it)
        except OSError:
            continue
        yield (cur_dir, entries)
        subdirs: list[str] = []
        for ent in entries:
            if (
                ent.name.startswith(ignored_dir_prefixes)
                or (norm_ignored_names and os.path.normcase(ent.name) in norm_ignored_names)
                or ent.is_symlink()
                or (IS_WINDOWS and is_symlink_or_reparse(ent.path))
            ):
                continue
            try:
                is_sub = ent.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if not is_sub:
                continue
            sub_raw = os.path.join(cur_dir, ent.name)
            if dir_pruner is not None:
                try:
                    if dir_pruner(sub_raw):
                        continue
                except (Exception, SystemExit, GeneratorExit):
                    pass
            admitted = _try_admit_walk_dir(
                sub_raw,
                real_root_norm,
                visited_inodes,
                visited_paths,
            )
            if admitted is not None:
                subdirs.append(admitted)
        stack.extend(sorted(subdirs, reverse=True))


def read_json_dict(
    src: HostPath,
    *subparts: str,
    max_bytes: int = MAX_JSON_FILE_BYTES,
) -> Optional[MutableJsonObject]:
    """接收基準 HostPath src、選填子路徑片段與正整數上限 max_bytes，解析無連結路徑後讀取不超過上限之 UTF-8 位元組並以 strict_parse_json_object 解析頂層 JSON 物件；成功回傳 dict，缺檔／超限／格式不符回傳 None，非法 max_bytes 拋 ValueError。"""
    safe_cap = require_pure_int(max_bytes, "max_bytes", min_val=1)
    try:
        target = resolve_contained_subpath(src, *subparts) if subparts else src
        raw_bytes = read_nofollow_regular_bytes(str(target), max_bytes=safe_cap)
        if raw_bytes is None:
            return None
        return strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return None
