"""職責邊界：提供無符號連結（Nonsymlink）路徑收納解析、同目錄暫存檔原子寫入（bytes/JSON）、擁有者專屬私有目錄建立、無連結常規檔安全讀取／雜湊與宣告式目錄樹 Manifest 同步；不負責跨行程鎖協調或變更事件派發。
信任等級：raw_path 探針承接不可信字串並攔截空字串、NUL、越界區段與任意祖先 Symlink/Reparse Point；變更型 API 要求 HostPath 並在每次開啟／取代／刪除前執行無連結驗證。
並發與跨平台 I/O 不變量：原子寫入統一以同目錄 .tmp_<pid>_<hex12> 建立、完整寫入並 fsync 後執行 os.replace（finally 保證清理殘留暫存檔）；POSIX 強制 O_NOFOLLOW|O_NONBLOCK 與父目錄 fsync，Win32 顯式檢驗 Reparse Tag、綁定擁有者專屬 SDDL DACL 並對防毒／索引器暫時鎖檔施行有限退避重試。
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
from collections.abc import Mapping, Sequence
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
    is_disallowed_reparse_tag,
    is_valid_relative_segment,
    normalize_posix_root_alias,
    require_pure_bool,
    require_pure_int,
    safe_realpath,
    strict_parse_json_object,
    validate_relative_segment,
)

import ctypes

if IS_WINDOWS:
    from ctypes import wintypes
    import msvcrt

    class _WinSecurityAttributes(ctypes.Structure):
        """封裝 Win32 SECURITY_ATTRIBUTES C 結構以於建立檔案控制代碼時掛載自訂安全描述符。Post-init Invariants：nLength 吻合結構體大小、lpSecurityDescriptor 指向有效 SD 緩衝區且 bInheritHandle 固定為 False 防止子行程繼承。"""
        _fields_ = (
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        )

    _ADV32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WIN_GET_CURRENT_PROCESS = _K32.GetCurrentProcess
    _WIN_GET_CURRENT_PROCESS.argtypes = ()
    _WIN_GET_CURRENT_PROCESS.restype = wintypes.HANDLE
    _WIN_OPEN_PROCESS_TOKEN = _ADV32.OpenProcessToken
    _WIN_OPEN_PROCESS_TOKEN.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    _WIN_OPEN_PROCESS_TOKEN.restype = wintypes.BOOL
    _WIN_GET_TOKEN_INFO = _ADV32.GetTokenInformation
    _WIN_GET_TOKEN_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _WIN_GET_TOKEN_INFO.restype = wintypes.BOOL
    _WIN_CONVERT_SID_TO_STR = _ADV32.ConvertSidToStringSidW
    _WIN_CONVERT_SID_TO_STR.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    _WIN_CONVERT_SID_TO_STR.restype = wintypes.BOOL
    _WIN_CONVERT_STR_TO_SD = _ADV32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    _WIN_CONVERT_STR_TO_SD.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    )
    _WIN_CONVERT_STR_TO_SD.restype = wintypes.BOOL
    _WIN_LOCAL_FREE = _K32.LocalFree
    _WIN_LOCAL_FREE.argtypes = (wintypes.HLOCAL,)
    _WIN_LOCAL_FREE.restype = wintypes.HLOCAL
    _WIN_CLOSE_HANDLE = _K32.CloseHandle
    _WIN_CLOSE_HANDLE.argtypes = (wintypes.HANDLE,)
    _WIN_CLOSE_HANDLE.restype = wintypes.BOOL
    _WIN_CREATE_FILE_W = _K32.CreateFileW
    _WIN_CREATE_FILE_W.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_WinSecurityAttributes),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _WIN_CREATE_FILE_W.restype = wintypes.HANDLE
    _WIN_GET_SECURITY_DESCRIPTOR_DACL = _ADV32.GetSecurityDescriptorDacl
    _WIN_GET_SECURITY_DESCRIPTOR_DACL.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    )
    _WIN_GET_SECURITY_DESCRIPTOR_DACL.restype = wintypes.BOOL
    _WIN_SET_NAMED_SECURITY_INFO_W = _ADV32.SetNamedSecurityInfoW
    _WIN_SET_NAMED_SECURITY_INFO_W.argtypes = (
        wintypes.LPWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    _WIN_SET_NAMED_SECURITY_INFO_W.restype = wintypes.DWORD
    _WIN_INVALID_HANDLE_VAL: int = int(ctypes.c_void_p(-1).value or -1)


class _WinSidAndAttributes(ctypes.Structure):
    """封裝 Win32 SID_AND_ATTRIBUTES C 結構供 GetTokenInformation 解析目前行程擁有者 SID。Post-init Invariants：Sid 指標生命週期嚴格依附呼叫端配置之 TOKEN_USER 原始位元組緩衝區。"""
    _fields_ = (
        ("Sid", ctypes.c_void_p),
        ("Attributes", ctypes.c_uint32),
    )

BeforeReplaceHook = Callable[[int, int, int], None]
MAX_JSON_FILE_BYTES: Final[int] = 4 * 1024 * 1024
IGNORED_FS_PREFIXES: Final[tuple[str, ...]] = (".tmp_", ".staging_", "__pycache__")
_ATOMIC_STAGING_RE = re.compile(r"\.tmp_\d+_[0-9a-f]{12}$")
_NOFOLLOW_READ_FLAGS: Final[int] = (
    os.O_RDONLY
    | (os.O_BINARY if IS_WINDOWS else 0)
    | (0 if IS_WINDOWS else os.O_NOFOLLOW | os.O_NONBLOCK)
)


def _has_lone_surrogate(text: str) -> bool:
    """接收字串 text，嘗試以嚴格 UTF-8 編碼檢查是否含 POSIX surrogateescape 孤立代理碼位（零磁碟 I/O）；含孤立代理回傳 True，合法 UTF-8 回傳 False。"""
    try:
        text.encode("utf-8")
        return False
    except UnicodeEncodeError:
        return True


def is_atomic_staging_filename(name: str) -> bool:
    """接收單一檔名字串 name，以預編譯正則比對是否符合原子寫入暫存檔命名格式 .tmp_<pid>_<hex12>（純記憶體比對零磁碟 I/O）；回傳 bool 不拋錯。"""
    return _ATOMIC_STAGING_RE.search(name) is not None


# Why: Win32 NTFS Junction 未必被 os.path.islink 識別，必須同時查驗 lstat Reparse Tag 攔截目錄掛載點逃逸。
def is_symlink_or_reparse(raw_path: str) -> bool:
    """接收原始路徑字串 raw_path，依序檢查 os.path.islink 及 Win32 os.lstat 之 FILE_ATTRIBUTE_REPARSE_POINT 與禁止 Reparse Tag；命中符號連結或掛載點回傳 True，路徑不存在或 OSError 回傳 False。"""
    if os.path.islink(raw_path):
        return True
    if IS_WINDOWS:
        try:
            st = os.lstat(raw_path)
            return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and is_disallowed_reparse_tag(
                st.st_reparse_tag
            )
        except OSError:
            return False
    return False


def resolve_contained_subpath(root: HostPath, *parts: str) -> HostPath:
    """接收基準目錄 HostPath root 與相對路徑片段 parts，驗證 root 與目標全程無 Symlink/Reparse、逐段合法且 commonpath 嚴格收納於 root 內；回傳目標 HostPath，空區段／越界拋 ValueError，偵測連結拋 YscbError(SECURITY_GATED)。"""
    if not isinstance(root, HostPath):
        raise ValueError(f"resolve_contained_subpath requires HostPath root, got {root!r}")
    raw_root = str(root)
    real_root_raw = safe_realpath(raw_root)
    if is_symlink_or_reparse(raw_root) or os.path.normcase(real_root_raw) != os.path.normcase(os.path.normpath(raw_root)):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse root directory: {raw_root}")
    if not parts:
        return root
    cleaned = [validate_relative_segment(p, label="contained subpath segment") for p in parts]
    cur = real_root_raw
    last_idx = len(cleaned) - 1
    for idx, seg in enumerate(cleaned):
        nxt = os.path.join(cur, seg)
        if is_symlink_or_reparse(nxt):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse point inside '{root}': {nxt}")
        if os.path.lexists(nxt):
            if idx < last_idx and not os.path.isdir(nxt):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Non-directory intermediate path inside '{root}': {nxt}")
            if os.path.normcase(safe_realpath(nxt)) != os.path.normcase(os.path.normpath(nxt)):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing redirected path inside '{root}': {nxt}")
        cur = nxt
    real_root = os.path.normcase(real_root_raw)
    real_cur = os.path.normcase(safe_realpath(cur))
    try:
        contained = real_cur != real_root and os.path.commonpath([real_root, real_cur]) == real_root
    except ValueError:
        contained = False
    if not contained:
        raise YscbError(ErrorCode.SECURITY_GATED, f"Path escaped contained root '{root}': {cur}")
    return HostPath(cur)


def try_resolve_contained_subpath(root: HostPath, *parts: str) -> Optional[HostPath]:
    """接收基準目錄 HostPath root 與相對路徑片段 parts，委派 resolve_contained_subpath 解析安全子路徑並攔截 ValueError、OSError 與 YscbError；合法時回傳目標 HostPath，任何違規或系統錯誤回傳 None。"""
    try:
        return resolve_contained_subpath(root, *parts)
    except (OSError, ValueError, YscbError):
        return None


def _step_nonsymlink_segment(cur: str, seg: str) -> Optional[str]:
    """接收已驗證無連結之當前絕對路徑 cur 與單一區段 seg，摺疊 . / .. 或驗證區段合法性後拼接，若目標存在則以 lstat/realpath 確認非 Symlink/Reparse；回傳推進後路徑字串，非法或命中連結回傳 None。"""
    if seg in (".", ".."):
        if not os.path.isdir(cur) or is_symlink_or_reparse(cur):
            return None
        if seg == ".":
            return cur
        parent = os.path.dirname(cur)
        return None if is_symlink_or_reparse(parent) else parent
    if not is_valid_relative_segment(seg):
        return None
    if os.path.lexists(cur) and not os.path.isdir(cur):
        return None
    nxt = os.path.join(cur, seg)
    if is_symlink_or_reparse(nxt):
        return None
    if os.path.lexists(nxt) and os.path.normcase(safe_realpath(nxt)) != os.path.normcase(os.path.normpath(nxt)):
        return None
    return nxt


def _walk_nonsymlink_path(raw_path: str) -> Optional[str]:
    """接收原始路徑字串 raw_path，拒絕空字串、NUL 與孤立代理字元後正規化絕對路徑與平台根別名，自磁碟根錨點逐段步進驗證全程無 Symlink/Reparse 且最終 realpath 一致；回傳無連結標準路徑字串，違規回傳 None。"""
    if not raw_path or "\x00" in raw_path or _has_lone_surrogate(raw_path):
        return None
    walk_path = normalize_posix_root_alias(raw_path)
    if is_symlink_or_reparse(walk_path):
        return None
    cand = Path(walk_path)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        return None
    sep_pat = r"[\\/]+" if IS_WINDOWS else r"/+"
    if cand.is_absolute():
        anchor = cand.anchor
        if is_symlink_or_reparse(anchor):
            return None
        cur: Optional[str] = safe_realpath(anchor)
        tail = walk_path[len(anchor):]
    else:
        cur = safe_realpath(".")
        tail = walk_path
    for seg in (s for s in re.split(sep_pat, tail) if s):
        if cur is None:
            return None
        cur = _step_nonsymlink_segment(cur, seg)
    if cur is None:
        return None
    seps = ("/", "\\") if IS_WINDOWS else ("/",)
    if walk_path.endswith(seps) and os.path.lexists(cur) and not os.path.isdir(cur):
        return None
    if os.path.lexists(walk_path) and os.path.normcase(safe_realpath(walk_path)) != os.path.normcase(cur):
        return None
    return cur


def _resolve_nonsymlink_root_spec(
    root: HostPath | Path | str,
) -> Optional[tuple[str, Optional[tuple[str, tuple[str, ...]]]]]:
    """接收 HostPath 或字串基準根 root，優先以 _walk_nonsymlink_path 驗證整條祖先鏈無連結；若傳入非 HostPath 且因系統暫存根別名未通過，退回建構無末端連結之 (real_root, lex_spec) 配對，失敗回傳 None。"""
    raw_root = str(root)
    if not raw_root or "\x00" in raw_root:
        return None
    walked_root = _walk_nonsymlink_path(raw_root)
    if walked_root is not None:
        return (walked_root, None)
    if isinstance(root, HostPath):
        return None
    seps = "/\\" if IS_WINDOWS else "/"
    p_root = Path(raw_root)
    stripped = raw_root.rstrip(seps) if len(raw_root) > len(p_root.anchor) else raw_root
    if not stripped or is_symlink_or_reparse(stripped):
        return None
    abs_root = stripped if Path(stripped).is_absolute() else os.path.join(safe_realpath("."), stripped)
    sep_pat = r"[\\/]+" if IS_WINDOWS else r"/+"
    p_abs = Path(abs_root)
    anchor = p_abs.anchor
    if not anchor or is_symlink_or_reparse(anchor):
        return None
    segs = tuple(s for s in re.split(sep_pat, abs_root[len(anchor) :]) if s)
    if any(s in (".", "..") or not is_valid_relative_segment(s) for s in segs):
        return None
    real_root = safe_realpath(abs_root)
    if os.path.lexists(real_root) and raw_root.endswith(tuple(seps)) and not os.path.isdir(real_root):
        return None
    lex_spec = (os.path.normcase(anchor), tuple(os.path.normcase(s) for s in segs))
    return (real_root, lex_spec)


def _extract_candidate_tail_segs(
    raw_cand: str,
    real_root: str,
    allowed_lex_root: Optional[tuple[str, tuple[str, ...]]],
) -> Optional[tuple[str, ...]]:
    """接收候選路徑字串 raw_cand 與基準根之 (real_root, lex_root)，比對詞法前綴或自根錨點無連結步進對齊 real_root 後切出相對尾段；回傳區段 tuple[str, ...]，不屬於該根或中途含連結回傳 None。"""
    abs_cand = raw_cand if Path(raw_cand).is_absolute() else os.path.join(safe_realpath("."), raw_cand)
    sep_pat = r"[\\/]+" if IS_WINDOWS else r"/+"
    norm_real_root = os.path.normcase(real_root)
    if allowed_lex_root is not None:
        req_anchor, req_segs = allowed_lex_root
        p_c = Path(abs_cand)
        c_anchor = p_c.anchor
        c_segs = tuple(s for s in re.split(sep_pat, abs_cand[len(c_anchor) :]) if s)
        n_req = len(req_segs)
        if (
            c_anchor
            and os.path.normcase(c_anchor) == req_anchor
            and len(c_segs) >= n_req
            and tuple(os.path.normcase(s) for s in c_segs[:n_req]) == req_segs
        ):
            matched_base = os.path.join(c_anchor, *c_segs[:n_req]) if n_req else c_anchor
            if not is_symlink_or_reparse(matched_base) and os.path.normcase(safe_realpath(matched_base)) == norm_real_root:
                return c_segs[n_req:]
    walk_cand = normalize_posix_root_alias(abs_cand)
    p_w = Path(walk_cand)
    w_anchor = p_w.anchor
    if not w_anchor or is_symlink_or_reparse(w_anchor):
        return None
    w_segs = tuple(s for s in re.split(sep_pat, walk_cand[len(w_anchor) :]) if s)
    cur: Optional[str] = safe_realpath(w_anchor)
    if os.path.normcase(cur) == norm_real_root:
        return w_segs
    for idx, seg in enumerate(w_segs):
        if cur is None:
            return None
        cur = _step_nonsymlink_segment(cur, seg)
        if cur is not None and os.path.normcase(cur) == norm_real_root:
            return w_segs[idx + 1 :]
    return None


def is_contained_nonsymlink_path(
    root: HostPath | Path | str,
    candidate: HostPath | Path | str,
    *,
    allow_equal: bool = False,
    is_dir: bool = False,
    ignored_dir_prefixes: tuple[str, ...] = (),
    ignored_dir_names: frozenset[str] = frozenset(),
) -> bool:
    """接收基準根 root、候選路徑 candidate 與相等／型態／忽略目錄過濾旗標，擷取相對尾段並逐段檢驗無連結、忽略規則、commonpath 收納與目錄／常規檔型態；全程不拋錯並回傳 bool。"""
    root_spec = _resolve_nonsymlink_root_spec(root)
    raw_cand = str(candidate)
    if (
        root_spec is None
        or not raw_cand
        or "\x00" in raw_cand
        or _has_lone_surrogate(raw_cand)
        or is_symlink_or_reparse(raw_cand)
    ):
        return False
    real_root, allowed_lex_root = root_spec
    tail_segs = _extract_candidate_tail_segs(raw_cand, real_root, allowed_lex_root)
    if tail_segs is None:
        return False
    norm_root = os.path.normcase(real_root)
    cur: Optional[str] = real_root
    for seg in tail_segs:
        if cur is None or (seg == ".." and os.path.normcase(cur) == norm_root):
            return False
        cur = _step_nonsymlink_segment(cur, seg)
    if cur is None:
        return False
    seps = ("/", "\\") if IS_WINDOWS else ("/",)
    if raw_cand.endswith(seps) and os.path.lexists(cur) and not os.path.isdir(cur):
        return False
    if os.path.lexists(cur) and os.path.normcase(safe_realpath(cur)) != os.path.normcase(cur):
        return False
    norm_cand = os.path.normcase(cur)
    if norm_cand == norm_root:
        return allow_equal
    try:
        if os.path.commonpath([norm_root, norm_cand]) != norm_root:
            return False
        rel = os.path.relpath(cur, real_root)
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


def _extract_sid_pointer_from_token_user(buf: ctypes.Array[ctypes.c_char]) -> ctypes.c_void_p:
    """接收 Win32 GetTokenInformation 填寫之 TOKEN_USER ctypes 緩衝區 buf，驗證緩衝區未截斷且 Sid 指標非 NULL；回傳有效 c_void_p SID 指標，截斷或空指標拋 YscbError(ACCESS_DENIED)。"""
    if len(buf) < ctypes.sizeof(_WinSidAndAttributes):
        raise YscbError(ErrorCode.ACCESS_DENIED, "Win32 GetTokenInformation returned truncated TOKEN_USER buffer.")
    sid_addr = ctypes.cast(buf, ctypes.POINTER(_WinSidAndAttributes)).contents.Sid
    if not sid_addr:
        raise YscbError(ErrorCode.ACCESS_DENIED, "Win32 TOKEN_USER contained NULL owner SID pointer.")
    return ctypes.c_void_p(sid_addr)


@contextmanager
def _windows_owner_only_sd(target_label: str) -> Iterator[ctypes.c_void_p]:
    """於 Win32 環境查詢當前行程 Token User SID 並合成僅授予擁有者、SYSTEM 與內建管理員（BA）完全控制之 D:P SDDL 安全描述符指標（退出時於 finally 呼叫 LocalFree 釋放）；失敗拋 OSError 或 YscbError(ACCESS_DENIED)。"""
    tok = wintypes.HANDLE()
    if not _WIN_OPEN_PROCESS_TOKEN(_WIN_GET_CURRENT_PROCESS(), 0x0008, ctypes.byref(tok)):
        err = ctypes.get_last_error()
        raise ctypes.WinError(err, f"OpenProcessToken failed while securing {target_label} (winerr={err})")
    try:
        needed = wintypes.DWORD(0)
        _WIN_GET_TOKEN_INFO(tok, 1, None, 0, ctypes.byref(needed))
        if needed.value < ctypes.sizeof(_WinSidAndAttributes):
            err = ctypes.get_last_error()
            raise ctypes.WinError(err, f"GetTokenInformation size probe failed for {target_label} (winerr={err})")
        buf = ctypes.create_string_buffer(needed.value)
        if not _WIN_GET_TOKEN_INFO(tok, 1, ctypes.cast(buf, ctypes.c_void_p), needed, ctypes.byref(needed)):
            err = ctypes.get_last_error()
            raise ctypes.WinError(err, f"GetTokenInformation failed while securing {target_label} (winerr={err})")
        sid_ptr = _extract_sid_pointer_from_token_user(buf)
        str_sid_ptr = ctypes.c_void_p()
        if not _WIN_CONVERT_SID_TO_STR(sid_ptr, ctypes.byref(str_sid_ptr)) or not str_sid_ptr.value:
            err = ctypes.get_last_error()
            raise ctypes.WinError(err, f"ConvertSidToStringSidW failed while securing {target_label} (winerr={err})")
        try:
            sid_text = ctypes.wstring_at(str_sid_ptr.value)
            sddl = f"D:P(A;;FA;;;{sid_text})(A;;FA;;;SY)(A;;FA;;;BA)"
        finally:
            _WIN_LOCAL_FREE(str_sid_ptr)
        sd_ptr = ctypes.c_void_p()
        if not _WIN_CONVERT_STR_TO_SD(sddl, 1, ctypes.byref(sd_ptr), None) or not sd_ptr.value:
            err = ctypes.get_last_error()
            raise ctypes.WinError(err, f"ConvertStringSecurityDescriptorToSecurityDescriptorW failed (winerr={err})")
        try:
            yield sd_ptr
        finally:
            _WIN_LOCAL_FREE(sd_ptr)
    finally:
        _WIN_CLOSE_HANDLE(tok)


# Why: Win32 os.chmod 無法收緊 NTFS ACL，須於 CreateFileW(CREATE_NEW, ShareMode=0) 建立當下直接綁定擁有者專屬 SDDL。
def _open_windows_owner_only_temp_fd(tmp_path: str) -> int:
    """於 Win32 環境掛載擁有者專屬安全描述符呼叫 CreateFileW(CREATE_NEW, dwShareMode=0) 建立獨占暫存檔並轉換為 C 執行期 fd；成功回傳 int fd，失敗確保關閉原生 HANDLE 後拋出 OSError。"""
    with _windows_owner_only_sd(tmp_path) as sd_ptr:
        sec_attr = _WinSecurityAttributes(
            nLength=ctypes.sizeof(_WinSecurityAttributes),
            lpSecurityDescriptor=sd_ptr.value,
            bInheritHandle=False,
        )
        handle = _WIN_CREATE_FILE_W(
            tmp_path,
            0x40000000,
            0,
            ctypes.byref(sec_attr),
            1,
            0x00000080,
            None,
        )
        h_int = int(handle) if handle is not None else _WIN_INVALID_HANDLE_VAL
        if handle is None or h_int in (0, _WIN_INVALID_HANDLE_VAL):
            err = ctypes.get_last_error()
            raise ctypes.WinError(err, f"CreateFileW owner-only exclusive creation failed for {tmp_path} (winerr={err})")
        try:
            return msvcrt.open_osfhandle(h_int, os.O_WRONLY | os.O_BINARY)
        except BaseException:
            _WIN_CLOSE_HANDLE(handle)
            raise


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


def _write_and_fsync_temp(tmp_path: str, data: bytes, file_mode: Optional[int]) -> None:
    """接收同目錄暫存檔路徑 tmp_path、位元組資料與目標權限模式，以 O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW（Win32 為擁有者專屬 SDDL 控制代碼）寫入全部位元組、套用權限並執行 os.fsync 後關閉；失敗拋 OSError。"""
    is_owner_only = file_mode is not None and (file_mode & 0o077) == 0
    if IS_WINDOWS and is_owner_only:
        fd = _open_windows_owner_only_temp_fd(tmp_path)
    else:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (0 if IS_WINDOWS else os.O_NOFOLLOW)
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


def atomic_write_bytes(
    dest: HostPath,
    data: bytes,
    *,
    before_replace: Optional[BeforeReplaceHook] = None,
    file_mode: Optional[int] = None,
) -> None:
    """接收目標 HostPath dest、bytes 資料與選填替換前鉤子／權限模式，驗證目標與父目錄無連結後建立同目錄 .tmp_<pid>_<hex12> 完整寫入並 fsync、執行鉤子與原子 replace 並同步父目錄（finally 清理殘留暫存檔）；違規或 I/O 失敗拋錯。"""
    _validate_file_mode(file_mode)
    dst_str = str(dest)
    assert_no_symlink_raw_path(dst_str)
    os.makedirs(dest.path.parent, exist_ok=True)
    assert_no_symlink_raw_path(dst_str)
    eff_mode = file_mode if file_mode is not None else _existing_posix_file_mode(dst_str)
    tmp_path = f"{dst_str}.tmp_{os.getpid()}_{uuid.uuid4().hex[:12]}"
    try:
        _write_and_fsync_temp(tmp_path, data, eff_mode)
        if before_replace is not None:
            st = os.stat(tmp_path, follow_symlinks=False)
            before_replace(st.st_mtime_ns, st.st_size, st.st_ino)
        assert_no_symlink_raw_path(dst_str)
        _replace_with_nt_retry(tmp_path, dst_str)
        _fsync_parent_dir_posix(dest.path.parent)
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


def _tighten_windows_private_path_dacl(raw_target: str, *, inherit_children: bool) -> None:
    """於 Win32 環境為既有私有目錄或常規檔案合成僅授予擁有者、SYSTEM 與內建管理員（BA）之受保護 SDDL 並呼叫 SetNamedSecurityInfoW 覆寫 DACL（finally 釋放原生緩衝區）；失敗拋 YscbError(ACCESS_DENIED)。"""
    if not IS_WINDOWS:
        return
    tok = wintypes.HANDLE()
    if not _WIN_OPEN_PROCESS_TOKEN(_WIN_GET_CURRENT_PROCESS(), 0x0008, ctypes.byref(tok)):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed opening process token to secure path '{raw_target}'.")
    try:
        needed = wintypes.DWORD(0)
        _WIN_GET_TOKEN_INFO(tok, 1, None, 0, ctypes.byref(needed))
        if needed.value < ctypes.sizeof(_WinSidAndAttributes):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"GetTokenInformation size query failed while securing path '{raw_target}'.",
            )
        buf = ctypes.create_string_buffer(needed.value)
        if not _WIN_GET_TOKEN_INFO(tok, 1, ctypes.cast(buf, ctypes.c_void_p), needed, ctypes.byref(needed)):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"GetTokenInformation payload query failed while securing path '{raw_target}'.",
            )
        sid_ptr = _extract_sid_pointer_from_token_user(buf)
        str_sid_ptr = ctypes.c_void_p()
        if not _WIN_CONVERT_SID_TO_STR(sid_ptr, ctypes.byref(str_sid_ptr)) or not str_sid_ptr.value:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"ConvertSidToStringSidW failed while securing path '{raw_target}'.",
            )
        try:
            sid_text = ctypes.wstring_at(str_sid_ptr.value)
            if inherit_children:
                sddl = f"D:PAI(A;OICI;FA;;;{sid_text})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
            else:
                sddl = f"D:P(A;;FA;;;{sid_text})(A;;FA;;;SY)(A;;FA;;;BA)"
        finally:
            _WIN_LOCAL_FREE(str_sid_ptr)
        sd_ptr = ctypes.c_void_p()
        if not _WIN_CONVERT_STR_TO_SD(sddl, 1, ctypes.byref(sd_ptr), None) or not sd_ptr.value:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"ConvertStringSecurityDescriptorToSecurityDescriptorW failed for '{raw_target}'.",
            )
        try:
            dacl_present = wintypes.BOOL(False)
            dacl_defaulted = wintypes.BOOL(False)
            dacl_ptr = ctypes.c_void_p()
            if not (
                _WIN_GET_SECURITY_DESCRIPTOR_DACL(
                    sd_ptr,
                    ctypes.byref(dacl_present),
                    ctypes.byref(dacl_ptr),
                    ctypes.byref(dacl_defaulted),
                )
                and dacl_present.value
            ):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed building private DACL for '{raw_target}'.")
            win_rc = _WIN_SET_NAMED_SECURITY_INFO_W(
                ctypes.create_unicode_buffer(raw_target),
                1,
                0x80000004,
                None,
                None,
                dacl_ptr,
                None,
            )
            if win_rc != 0:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"SetNamedSecurityInfoW failed ({win_rc}) for '{raw_target}'.")
        finally:
            _WIN_LOCAL_FREE(sd_ptr)
    finally:
        _WIN_CLOSE_HANDLE(tok)


def _tighten_windows_private_dir_dacl(raw_dir: str) -> None:
    """接收原始目錄路徑 raw_dir，委派 _tighten_windows_private_path_dacl 套用繼承型受保護 DACL；失敗拋 YscbError(ACCESS_DENIED)。"""
    _tighten_windows_private_path_dacl(raw_dir, inherit_children=True)


def ensure_private_dir(target_dir: HostPath) -> None:
    """接收目標目錄 HostPath target，驗證無連結後以 0o700 建立目錄並確認為真實非連結目錄，隨後套用 Win32 受保護擁有者 DACL 或 POSIX chmod(0o700)；非目錄或含連結拋 ValueError/YscbError。"""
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
    if IS_WINDOWS:
        _tighten_windows_private_dir_dacl(raw_dir)
    else:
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


def _rmtree_blocking_subdir_strict(raw_dir: str) -> None:
    """接收阻擋檔案寫入之非連結子目錄 raw_dir，透過 walk_nonsymlink_dir_tree 逆序由下而上逐一嚴格刪除內部常規檔與空子目錄，最後移除根子目錄；含連結拋 SECURITY_GATED，殘留拋 ACCESS_DENIED。"""
    _make_entry_writable_nofollow(os.path.dirname(raw_dir))
    _make_entry_writable_nofollow(raw_dir)
    for cur_dir, entries in list(_walk_nonsymlink_dir_tree_impl(raw_dir, ignored_dir_prefixes=(), skip_non_utf8=False))[::-1]:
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
    for cur_dir, entries in _walk_nonsymlink_dir_tree_impl(raw_live, ignored_dir_prefixes=(), skip_non_utf8=False):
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


# Why: 以 O_NOFOLLOW|O_NONBLOCK 開啟並核對開檔前後 (st_ino, st_dev)，同時阻斷末端 Symlink TOCTOU 掉包與命名管道 FIFO 永久阻塞。
@contextmanager
def _open_verified_nofollow_regular(
    raw_path: str,
    *,
    max_bytes: Optional[int] = None,
    expected_stat: Optional[os.stat_result] = None,
) -> Iterator[Optional[io.BufferedReader]]:
    """接收原始路徑 raw_path、可選位元組上限與預期 stat，驗證無連結與常規檔後以 O_RDONLY|O_NOFOLLOW|O_NONBLOCK 開啟，核對 fstat (st_ino, st_dev) 一致並切回阻塞模式產出二進位 reader（finally 必關檔）；超限回傳 None，違規拋錯。"""
    max_attempts = 1 if expected_stat is not None else 6
    for attempt in range(max_attempts):
        if has_symlink_raw_path(raw_path):
            yield None
            return
        l_st: Optional[os.stat_result] = expected_stat
        if l_st is None:
            try:
                l_st = os.stat(raw_path, follow_symlinks=False)
            except PermissionError:
                if IS_WINDOWS and attempt + 1 < max_attempts and not has_symlink_raw_path(raw_path):
                    time.sleep(0.005 * (attempt + 1))
                    continue
                raise
            except FileNotFoundError:
                if IS_WINDOWS and attempt + 1 < max_attempts and os.path.lexists(raw_path):
                    continue
                raise
        if l_st is not None and (not stat.S_ISREG(l_st.st_mode) or (max_bytes is not None and l_st.st_size > max_bytes)):
            yield None
            return
        try:
            fd = os.open(raw_path, _NOFOLLOW_READ_FLAGS)
        except PermissionError:
            if IS_WINDOWS and expected_stat is None and attempt + 1 < max_attempts and not has_symlink_raw_path(raw_path):
                time.sleep(0.005 * (attempt + 1))
                continue
            raise
        except FileNotFoundError:
            if IS_WINDOWS and expected_stat is None and attempt + 1 < max_attempts and os.path.lexists(raw_path):
                continue
            raise
        except OSError as exc:
            if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                yield None
                return
            raise
        raw_io: Optional[io.BufferedReader] = None
        fd_closed = False
        try:
            f_st = os.fstat(fd)
            if not stat.S_ISREG(f_st.st_mode) or (max_bytes is not None and f_st.st_size > max_bytes):
                os.close(fd)
                fd_closed = True
            else:
                if not IS_WINDOWS:
                    os.set_blocking(fd, True)
                raw_io = os.fdopen(fd, "rb")
                fd_closed = True
        except BaseException:
            if not fd_closed:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise
        if raw_io is None:
            yield None
            return
        if has_symlink_raw_path(raw_path):
            raw_io.close()
            yield None
            return
        same_id = (
            True
            if l_st is None
            else not (l_st.st_ino and f_st.st_ino and (f_st.st_ino, f_st.st_dev) != (l_st.st_ino, l_st.st_dev))
        )
        if not same_id:
            raw_io.close()
            if expected_stat is None and attempt + 1 < max_attempts:
                continue
            yield None
            return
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
    """接收原始路徑 raw_path、可選上限 max_bytes 與預期 stat，經 _open_verified_nofollow_regular 開啟後多讀 1 byte 偵測超限，並於 Win32 讀取後二次複驗無連結防 TOCTOU；正常回傳 bytes，超限回傳 None，缺檔或連結拋錯。"""
    with _open_verified_nofollow_regular(raw_path, max_bytes=max_bytes, expected_stat=expected_stat) as handle:
        if handle is None:
            return None
        data = handle.read(max_bytes + 1) if max_bytes is not None else handle.read()
    if (max_bytes is not None and len(data) > max_bytes) or (IS_WINDOWS and has_symlink_raw_path(raw_path)):
        return None
    return data


def hash_nofollow_regular_sha256(
    raw_path: str,
    *,
    expected_stat: Optional[os.stat_result] = None,
) -> str:
    """接收原始路徑 raw_path 與可選預期 stat，經 _open_verified_nofollow_regular 安全開啟常規檔後以 64KiB 區塊串流計算 SHA-256 十六進位摘要（Win32 事後複驗無連結）；成功回傳 64 字元小寫 hex 字串，不符條件回傳空字串。"""
    with _open_verified_nofollow_regular(raw_path, expected_stat=expected_stat) as handle:
        if handle is None:
            return ""
        hasher = hashlib.sha256()
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return "" if (IS_WINDOWS and has_symlink_raw_path(raw_path)) else hasher.hexdigest()


def _try_admit_walk_dir(
    raw_dir: str,
    real_root_norm: Optional[str],
    visited_inodes: set[tuple[int, int]],
    visited_paths: set[str],
    *,
    skip_non_utf8: bool = True,
) -> Optional[str]:
    """接收待走訪目錄 raw_dir、正規化根路徑與已造訪路徑／inode 集合，驗證非連結真實目錄、realpath 收納於根內且無 (st_dev, st_ino) 循環後登記造訪紀錄；准入回傳 real_dir 字串，否則回傳 None。"""
    if (skip_non_utf8 and _has_lone_surrogate(raw_dir)) or is_symlink_or_reparse(raw_dir):
        return None
    try:
        st = os.lstat(raw_dir)
        if not stat.S_ISDIR(st.st_mode):
            return None
        real_dir = (
            os.path.realpath(raw_dir)
            if (not skip_non_utf8 and _has_lone_surrogate(raw_dir))
            else safe_realpath(raw_dir)
        )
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


def _walk_nonsymlink_dir_tree_impl(
    root_dir: str,
    *,
    ignored_dir_prefixes: tuple[str, ...] = (".tmp_", ".staging_", "__pycache__"),
    ignored_dir_names: frozenset[str] = frozenset(),
    skip_non_utf8: bool = True,
) -> Iterator[tuple[str, tuple[os.DirEntry[str], ...]]]:
    """接收根目錄路徑字串、忽略規則與 skip_non_utf8 旗標，准入根目錄後以穩定 DFS 執行 os.scandir，跳過符號連結、inode 循環與選配隔離非 UTF-8 孤立代理項目；逐層產出 (cur_dir, entries)。"""
    if not _has_lone_surrogate(root_dir):
        root_dir = normalize_posix_root_alias(root_dir)
    visited_inodes: set[tuple[int, int]] = set()
    visited_paths: set[str] = set()
    real_root = _try_admit_walk_dir(root_dir, None, visited_inodes, visited_paths, skip_non_utf8=skip_non_utf8)
    if real_root is None:
        return
    norm_ignored_names = frozenset(os.path.normcase(n) for n in ignored_dir_names) if ignored_dir_names else frozenset()
    real_root_norm = os.path.normcase(real_root)
    stack: list[str] = [real_root]
    while stack:
        cur_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                raw_entries = tuple(it)
        except OSError:
            continue
        entries = (
            tuple(ent for ent in raw_entries if not _has_lone_surrogate(ent.name))
            if skip_non_utf8
            else raw_entries
        )
        yield (cur_dir, entries)
        subdirs: list[str] = []
        for ent in entries:
            if (
                ent.name.startswith(ignored_dir_prefixes)
                or (norm_ignored_names and os.path.normcase(ent.name) in norm_ignored_names)
                or ent.is_symlink()
                or is_symlink_or_reparse(ent.path)
            ):
                continue
            try:
                is_sub = ent.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if not is_sub:
                continue
            admitted = _try_admit_walk_dir(
                os.path.join(cur_dir, ent.name),
                real_root_norm,
                visited_inodes,
                visited_paths,
                skip_non_utf8=skip_non_utf8,
            )
            if admitted is not None:
                subdirs.append(admitted)
        stack.extend(sorted(subdirs, reverse=True))


def walk_nonsymlink_dir_tree(
    root_dir: str,
    *,
    ignored_dir_prefixes: tuple[str, ...] = (".tmp_", ".staging_", "__pycache__"),
    ignored_dir_names: frozenset[str] = frozenset(),
    skip_non_utf8: bool = True,
) -> Iterator[tuple[str, tuple[os.DirEntry[str], ...]]]:
    """接收根目錄路徑字串 root_dir、忽略前綴／目錄名集合與 skip_non_utf8 旗標，准入根目錄後以字典序穩定 DFS 執行 os.scandir，自動跳過符號連結、越界目錄、inode 循環、忽略項與（skip_non_utf8=True 時）非 UTF-8 孤立代理項目；逐層 yield (cur_dir, entries)。"""
    require_pure_bool(skip_non_utf8, "skip_non_utf8")
    return _walk_nonsymlink_dir_tree_impl(
        root_dir,
        ignored_dir_prefixes=ignored_dir_prefixes,
        ignored_dir_names=ignored_dir_names,
        skip_non_utf8=skip_non_utf8,
    )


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
