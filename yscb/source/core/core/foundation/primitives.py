"""提供全內核零外部依賴之不可變領域值物件（Domain Value Objects）、純型別收窄守衛、跨平台路徑與重解析點安全原語，以及工作區宿主控制檔常數。

職責邊界：
- 負責：在資料進入內核時一次性完成值物件型別收窄、字串正規化、路徑穿越與保留裝置名封鎖、重解析點過濾，以及基礎安全等待夾限與觀察者隔離。
- 不負責：環境白名單與方言偵測（歸屬 `env_policy.py`）、嚴格 JSON 解析與深拷貝（歸屬 `json_strict.py`）、POSIX Glob 編譯器（歸屬 `glob_matcher.py`）、磁碟寫入或 `ErrorCode` 包裝。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import sys
import threading
from typing import (
    Callable,
    Final,
    Iterable,
    Literal,
    Optional,
    Sequence,
    TypeVar,
    cast,
    get_origin,
    overload,
)

if sys.version_info >= (3, 12):
    from typing import TypeAliasType

    TYPE_ALIAS_TYPES: Final[tuple[type[object], ...]] = (TypeAliasType,)
else:
    TYPE_ALIAS_TYPES: Final[tuple[type[object], ...]] = ()

IS_WINDOWS: Final[bool] = sys.platform == "win32"

HOST_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
    }
)

WIN_IO_REPARSE_TAG_MOUNT_POINT: Final[int] = 0xA0000003
WIN_IO_REPARSE_TAG_SYMLINK: Final[int] = 0xA000000C
_WIN_FILE_ATTRIBUTE_REPARSE_POINT: Final[int] = stat.FILE_ATTRIBUTE_REPARSE_POINT if IS_WINDOWS else 0x0400
_WIN_BLOCKED_REPARSE_TAGS: Final[frozenset[int]] = frozenset(
    {WIN_IO_REPARSE_TAG_MOUNT_POINT, WIN_IO_REPARSE_TAG_SYMLINK}
)
_POSIX_SYS_ROOT_LINKS: Final[frozenset[str]] = frozenset({"tmp", "var", "etc", "run"})
_T = TypeVar("_T")

_WIN_RESERVED_DEVICE_STEMS: Final[frozenset[str]] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        "clock$",
        "conin$",
        "conout$",
        *(f"com{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
        *(f"lpt{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
    }
)


_INVALID_SEGMENT_CHAR_RE: Final[re.Pattern[str]] = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_CTRL_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_WIN_DEVICE_NS_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2,}[.?](?:[\\/]|$)")


def is_valid_relative_segment(segment: str) -> bool:
    """輸入前提：`segment` 為待檢驗之任意執行期物件（函式內部以 `type(segment) is str` 嚴格把關）。核心轉換／檢查：驗證 `segment` 為非空純 `str`、不為 `.` 或 `..`、不含控制字元與 Windows 非法字元（涵蓋 `< > : " / | ? *` 與反斜線）、不以 `.` 或空白結尾、可通過嚴格 UTF-8 編碼，且主檔名不命中 Windows 保留裝置名稱。回傳保證與拋錯條件：永不拋出例外；僅當區段在 POSIX 與 Windows 雙平台皆為安全單層相對名稱時回傳 `True`，否則回傳 `False`。"""
    if type(segment) is not str or not segment or segment in (".", ".."):
        return False
    if segment[-1] in (".", " "):
        return False
    if _INVALID_SEGMENT_CHAR_RE.search(segment) is not None:
        return False
    if not segment.isascii():
        try:
            segment.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            return False
    dot_pos = segment.find(".")
    raw_stem = segment[:dot_pos] if dot_pos >= 0 else segment
    if len(raw_stem) > 6 and raw_stem[-1] not in (".", " "):
        return True
    stem = raw_stem.rstrip(". ").lower()
    return stem not in _WIN_RESERVED_DEVICE_STEMS


def validate_relative_segment(segment: str, *, label: str = "path segment") -> str:
    """輸入前提：`segment` 預期為單層相對路徑區段純 `str`；`label` 為錯誤訊息標籤字串。核心轉換／檢查：先呼叫 `require_pure_str` 驗證精確 `str` 與合法 UTF-8，再透過 `is_valid_relative_segment` 執行跨平台單層路徑區段安全檢核。回傳保證與拋錯條件：若非精確 `str`、含孤立 surrogate、含路徑穿越／分隔符／NTFS `:`／尾隨點空白或命中 Windows 保留裝置名，拋出 `ValueError`；成功時原樣回傳 `segment`。"""
    require_pure_str(segment, label)
    if not is_valid_relative_segment(segment):
        raise ValueError(f"Invalid {label}: {segment!r}")
    return segment


_MODULE_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_QUALIFIED_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$")
_URI_SCHEME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$")
_SEMVER4_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:v|V)?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:\.(?P<rev>0|[1-9]\d*|build))?"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_PRERELEASE_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*$")
_NON_NEG_INT_SEG_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|[1-9]\d*)$")
_ENV_HASH_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{16,64}$")
_CONSTRAINT_OPS: Final[tuple[str, ...]] = (">=", "<=", "!=", "==", "~=", "^=", "^", ">", "<", "=")


# 核心識別符與宿主實體路徑不可變值物件（建構時完成正規化，下游免重複驗證）
@dataclass(frozen=True, slots=True)
class ModuleId:
    """經驗證並去除首尾空白之模組唯一識別符不可變值物件（如 `'core'`、`'knowledge-db'`）。生命週期角色：作為全內核模組註冊、組態隔離、VFS `@` 展開與依賴歸屬主鍵。Post-init Invariants：凍結可雜湊，`value` 保證為已 `strip()` 之純 ASCII `str` 且匹配 `^[a-z0-9][a-z0-9_-]*$`（絕不含 `.`、`/`、反斜線或空白）。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，執行 `.strip()` 並驗證匹配 `_MODULE_ID_RE`，以 `object.__setattr__` 寫回正規化字串。回傳保證與拋錯條件：型別不符或格式不符時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"ModuleId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _MODULE_ID_RE.match(cleaned):
            raise ValueError(f"Invalid ModuleId: {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `ModuleId` 實例。核心轉換／檢查：直接回傳已正規化之 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳匹配 `^[a-z0-9][a-z0-9_-]*$` 之純 `str`。"""
        return self.value


@dataclass(frozen=True, slots=True)
class TaskId:
    """經驗證之限定任務識別符不可變值物件（格式 `'<module>.<task_name>'`）。生命週期角色：作為 `execution.runtime` 任務派發、同步防環與飛行日誌追蹤之路由鍵。Post-init Invariants：凍結可雜湊，`value` 為已 `strip()` 之純 ASCII `str`，至少含一個 `.` 且首段必為合法 `ModuleId`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，去除首尾空白後驗證匹配 `_QUALIFIED_ID_RE` 並寫回。回傳保證與拋錯條件：非精確 `str`、缺少 `.` 或區段含非法字元時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"TaskId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _QUALIFIED_ID_RE.match(cleaned):
            raise ValueError(f"Invalid TaskId (expected '<module>.<name>'): {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    @property
    def module_id(self) -> ModuleId:
        """輸入前提：`self` 為已驗證之 `TaskId` 實例。核心轉換／檢查：以首個 `.` 切分 `self.value` 取出最左段並封裝為 `ModuleId`。回傳保證與拋錯條件：永不拋錯，回傳所屬模組之 `ModuleId`。"""
        return ModuleId(self.value.split(".", 1)[0])

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `TaskId` 實例。核心轉換／檢查：直接回傳 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳正規化之 `'<module>.<name>'` 純 `str`。"""
        return self.value


@dataclass(frozen=True, slots=True)
class EventId:
    """經驗證之限定領域事件識別符不可變值物件（格式 `'<module>.<event_name>'`）。生命週期角色：作為雙緩衝事件匯流排路由、訂閱匹配與因果血緣防環主鍵。Post-init Invariants：凍結可雜湊，`value` 為已 `strip()` 之純 ASCII `str`，至少含一個 `.` 且首段必為合法 `ModuleId`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，執行 `.strip()` 並驗證匹配 `_QUALIFIED_ID_RE` 後寫回。回傳保證與拋錯條件：非精確 `str` 或格式不符時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"EventId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _QUALIFIED_ID_RE.match(cleaned):
            raise ValueError(f"Invalid EventId (expected '<module>.<name>'): {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    @property
    def module_id(self) -> ModuleId:
        """輸入前提：`self` 為已驗證之 `EventId` 實例。核心轉換／檢查：擷取 `self.value` 首個 `.` 前區段並建構 `ModuleId`。回傳保證與拋錯條件：永不拋錯；回傳發出該事件之模組 `ModuleId`。"""
        return ModuleId(self.value.split(".", 1)[0])

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `EventId` 實例。核心轉換／檢查：直接回傳 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳正規化之 `'<module>.<event_name>'` 純 `str`。"""
        return self.value


class _TrustedCanonicalHostPath(os.PathLike[str]):
    """內部已驗證規範化 POSIX 絕對路徑載體，專供 HostPath.join 免重複 realpath 與祖先段校驗。"""

    __slots__ = ("_raw",)

    def __init__(self, raw: str) -> None:
        """封裝已驗 POSIX 規範絕對路徑字串。"""
        self._raw = raw

    def __fspath__(self) -> str:
        """回傳封裝之絕對路徑字串。"""
        return self._raw


def _validate_and_canonicalize_host_path_str(
    raw_str: str,
    *,
    parent_realpath_memo: Optional[dict[str, str]] = None,
) -> tuple[Path, str]:
    """驗證絕對路徑字串與區段合法性並完成規範化（POSIX 可選單次呼叫父目錄 realpath 備忘錄）；回傳 (Path, comparison_key)。"""
    if type(raw_str) is not str or not raw_str or "\x00" in raw_str:
        raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    if IS_WINDOWS:
        if not Path(raw_str).is_absolute():
            raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    elif not raw_str.startswith("/"):
        raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    if not IS_WINDOWS and parent_realpath_memo is not None and not (len(raw_str) > 1 and raw_str.endswith("/")):
        parent_str, tail = os.path.split(raw_str)
        if parent_str and tail and tail not in (".", "..") and ":" not in tail and is_valid_relative_segment(tail):
            if not tail.isascii():
                try:
                    tail.encode("utf-8", errors="strict")
                except UnicodeEncodeError as exc:
                    raise ValueError(f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}") from exc
            real_parent_str = parent_realpath_memo.get(parent_str)
            if real_parent_str is None:
                if not parent_str.isascii():
                    try:
                        parent_str.encode("utf-8", errors="strict")
                    except UnicodeEncodeError as exc:
                        raise ValueError(
                            f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}"
                        ) from exc
                _validate_host_path_segments(parent_str)
                real_parent_str = safe_realpath(parent_str)
                if real_parent_str != parent_str:
                    _validate_host_path_segments(real_parent_str)
                    if not real_parent_str.isascii():
                        try:
                            real_parent_str.encode("utf-8", errors="strict")
                        except UnicodeEncodeError as exc:
                            raise ValueError(
                                f"Resolved HostPath contains non-UTF-8 surrogates: {real_parent_str!r}"
                            ) from exc
                parent_realpath_memo[parent_str] = real_parent_str
            cand_str = f"/{tail}" if real_parent_str == "/" else f"{real_parent_str}/{tail}"
            if not os.path.islink(cand_str):
                return (Path(cand_str), cand_str)
    if not raw_str.isascii():
        try:
            raw_str.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ValueError(f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}") from exc
    _validate_host_path_segments(raw_str)
    resolved = _resolve_canonical_host_path(raw_str)
    resolved_str = str(resolved)
    if resolved_str != raw_str:
        _validate_host_path_segments(resolved_str)
        if not resolved_str.isascii():
            try:
                resolved_str.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise ValueError(f"Resolved HostPath contains non-UTF-8 surrogates: {resolved_str!r}") from exc
    norm_key = os.path.normcase(resolved_str) if IS_WINDOWS else resolved_str
    return (resolved, norm_key)


@dataclass(frozen=True, slots=True)
class HostPath:
    """經符號連結解析、跨平台區段消毒與大小寫正規化比較鍵封裝之宿主實體絕對路徑值物件。生命週期角色：內核操作宿主磁碟之唯一受信任實體路徑載體，徹底解耦隱式 `os.getcwd()`。Post-init Invariants：凍結且以 `os.path.normcase` 之 `comparison_key` 定義相等與雜湊；`path` 為已絕對化且經 `safe_realpath` 解析之 `Path`（保留 `.venv` Python 啟動器頂層符號連結），所有區段保證無 NUL、無孤立 surrogate、無 NTFS ADS `:` 與無 Windows 保留裝置名。"""

    path: Path
    comparison_key: str

    def __init__(self, raw: str | os.PathLike[str] | Path) -> None:
        """輸入前提：`raw` 必須為代表絕對路徑之精確 `str`、`Path` 或 `os.PathLike[str]`（拒絕 `bytes`、`Enum`、`str` 子類別及相對路徑）。核心轉換／檢查：經 `os.fspath` 取純 `str`，驗證非空、無 NUL、具絕對錨點且合法 UTF-8；對原始與 `_resolve_canonical_host_path` 解析後路徑雙重驗證區段合法性（並檢核尾隨斜線目標必為目錄），最後寫入 `comparison_key`。回傳保證與拋錯條件：違反任一條件時拋出 `ValueError`；成功時完成凍結欄位綁定。"""
        if type(raw) is _TrustedCanonicalHostPath:
            cand_str = os.fspath(raw)
            object.__setattr__(self, "path", Path(cand_str))
            object.__setattr__(self, "comparison_key", cand_str)
            return
        if isinstance(raw, (bytes, bytearray, Enum)) or (isinstance(raw, str) and type(raw) is not str):
            raise ValueError(f"HostPath requires a plain str or PathLike[str], got {raw!r}")
        try:
            raw_str = os.fspath(raw)
        except TypeError as exc:
            raise ValueError(f"HostPath requires a plain str or PathLike[str], got {raw!r}") from exc
        resolved, norm_key = _validate_and_canonicalize_host_path_str(raw_str)
        object.__setattr__(self, "path", resolved)
        object.__setattr__(self, "comparison_key", norm_key)

    def join(self, *parts: str) -> HostPath:
        """輸入前提：`self` 為合法 `HostPath`；`parts` 為零或多個相對路徑字串區段（禁止空字串、絕對路徑、磁碟機錨點、`:`、`..` 或 `.`）。核心轉換／檢查：若 `parts` 為空回傳 `self`；否則逐段以 `require_pure_str` 與 `is_valid_relative_segment` 驗證，保留最末參數尾隨分隔符語意後拼接並建構新 `HostPath`。回傳保證與拋錯條件：任一區段非法或尾隨斜線指向現存檔案時拋出 `ValueError`；成功時回傳新 `HostPath`。"""
        if not parts:
            return self
        if not IS_WINDOWS:
            base_str = self.comparison_key
            if not os.path.islink(base_str):
                cur_str = base_str
                fast_ok = True
                for part in parts:
                    if (
                        type(part) is str
                        and part
                        and "/" not in part
                        and "\\" not in part
                        and ":" not in part
                        and "\x00" not in part
                        and is_valid_relative_segment(part)
                    ):
                        cur_str = f"/{part}" if cur_str == "/" else f"{cur_str}/{part}"
                        if os.path.islink(cur_str):
                            fast_ok = False
                            break
                    else:
                        fast_ok = False
                        break
                if fast_ok:
                    return HostPath(_TrustedCanonicalHostPath(cur_str))
        seps = "/\\" if IS_WINDOWS else "/"
        cleaned: list[str] = []
        for idx, part in enumerate(parts):
            require_pure_str(part, "HostPath.join part")
            cand_p = Path(part)
            if not part or "\x00" in part or ":" in part or cand_p.is_absolute() or bool(cand_p.anchor):
                raise ValueError(f"HostPath.join requires relative non-traversing segments, got {part!r}")
            sub_segs = [s for s in re.split(r"[\\/]+", part) if s]
            if not sub_segs or any(not is_valid_relative_segment(s) for s in sub_segs):
                raise ValueError(f"HostPath.join requires relative non-traversing segments, got {part!r}")
            trailing = os.sep if (idx == len(parts) - 1 and part.endswith(tuple(seps))) else ""
            cleaned.append(os.sep.join(sub_segs) + trailing)
        base = str(self.path).rstrip(seps) or str(self.path)
        prefix = base if base.endswith(tuple(seps)) else f"{base}{os.sep}"
        return HostPath(prefix + os.sep.join(cleaned))

    def resolve_caller_relative(self, target: str | os.PathLike[str]) -> HostPath:
        """輸入前提：`self` 為基準目錄 `HostPath`；`target` 為相對或絕對 `str | os.PathLike[str]`。核心轉換／檢查：絕對路徑於 Windows 額外攔截從本機磁碟跳轉至未授權 UNC 路徑後建構 `HostPath`；相對路徑拒絕磁碟機前綴與 `:`，允許 `.` 與 `..` 同時驗證一般區段合法性，拼接於 `self` 後正規化解析。回傳保證與拋錯條件：型別非法、空路徑、本機跳 UNC 或區段非法時拋出 `ValueError`；成功時回傳 `HostPath`。"""
        if isinstance(target, (bytes, bytearray, Enum)) or (isinstance(target, str) and type(target) is not str):
            raise ValueError(f"resolve_caller_relative requires plain str or PathLike[str], got {target!r}")
        try:
            raw_t = os.fspath(target)
        except TypeError as exc:
            raise ValueError(f"resolve_caller_relative requires plain str or PathLike[str], got {target!r}") from exc
        require_pure_str(raw_t, "resolve_caller_relative target")
        if not raw_t or "\x00" in raw_t:
            raise ValueError(f"resolve_caller_relative requires non-empty path: {target!r}")
        cand = Path(raw_t)
        if cand.is_absolute():
            if IS_WINDOWS and _has_unc_slash_prefix(raw_t):
                if _extract_unc_share_pair(raw_t) != _extract_unc_share_pair(str(self.path)):
                    raise ValueError(f"Uncovered UNC network target forbidden from HostPath: {target!r}")
            return HostPath(raw_t)
        if bool(cand.anchor) or raw_t.startswith(("/", "\\")) or ":" in raw_t:
            raise ValueError(f"Anchor-relative or stream path forbidden in resolve_caller_relative: {target!r}")
        raw_segs = [s for s in re.split(r"[\\/]+", raw_t) if s]
        if not raw_segs:
            raise ValueError(f"resolve_caller_relative requires non-empty relative segments: {target!r}")
        for seg in raw_segs:
            if seg not in (".", ".."):
                validate_relative_segment(seg, label="resolve_caller_relative segment")
        trailing = os.sep if raw_t.endswith(("/", "\\")) else ""
        norm_rel = os.sep.join(raw_segs) + trailing
        seps = "/\\" if IS_WINDOWS else "/"
        base = str(self.path).rstrip(seps) or str(self.path)
        prefix = base if base.endswith(tuple(seps)) else f"{base}{os.sep}"
        return HostPath(f"{prefix}{norm_rel}")

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `HostPath` 實例。核心轉換／檢查：將 `self.path` 轉為作業系統原生路徑字串。回傳保證與拋錯條件：永不拋錯；回傳合法 UTF-8 之絕對路徑 `str`。"""
        return str(self.path)

    def __eq__(self, other: object) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換／檢查：非 `HostPath` 回傳 `NotImplemented`，否則比對雙方經 `os.path.normcase` 正規化之 `comparison_key`。回傳保證與拋錯條件：永不拋錯，於 Windows 大小寫不敏感、於 POSIX 大小寫敏感判定相等。"""
        if not isinstance(other, HostPath):
            return NotImplemented
        return self.comparison_key == other.comparison_key

    def __hash__(self) -> int:
        """輸入前提：`self` 為合法 `HostPath`。核心轉換：直接計算 `hash(self.comparison_key)` 以維持與 `__eq__` 嚴格一致之雜湊契約。回傳保證與拋錯條件：永不拋錯，回傳 `int`。"""
        return hash(self.comparison_key)


# 四段式語義化版本 SemVer4 與逗號交集版本約束 VersionConstraint 解析引擎
def _compare_prerelease_tags(left_pre: str, right_pre: str) -> int:
    """輸入前提：`left_pre` 與 `right_pre` 為非空預發布標籤純 `str`。核心轉換：依點號切分並逐段按 SemVer 規則比較（純數字區段按整數值比較且優先序低於英數區段，前綴相同時段數較多者較大）。回傳保證與拋錯條件：回傳 `-1`、`0` 或 `1`，不拋出例外。"""
    if left_pre == right_pre:
        return 0
    left_parts = left_pre.split(".")
    right_parts = right_pre.split(".")
    for left_tok, right_tok in zip(left_parts, right_parts):
        if left_tok == right_tok:
            continue
        left_num = left_tok.isdigit()
        right_num = right_tok.isdigit()
        if left_num and right_num:
            left_i = int(left_tok)
            right_i = int(right_tok)
            if left_i != right_i:
                return 1 if left_i > right_i else -1
            continue
        if left_num and not right_num:
            return -1
        if not left_num and right_num:
            return 1
        return 1 if left_tok > right_tok else -1
    if len(left_parts) == len(right_parts):
        return 0
    return 1 if len(left_parts) > len(right_parts) else -1


@dataclass(frozen=True, slots=True)
class SemVer4:
    """四段式語義化版本不可變值物件（支援 `major.minor.patch[.revision][-prerelease]` 與開發態 `major.minor.patch.build`）。Post-init Invariants：四段整數皆為 `[0, INT64_MAX]` 純 `int`；`is_build=True` 時強制 `revision == 0` 且無 `prerelease`，非空 `prerelease` 符合無前導零數字區段之 SemVer 規範。"""

    major: int
    minor: int
    patch: int
    revision: int = 0
    is_build: bool = False
    prerelease: str = ""

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證四段非負 int64 純整數、`is_build` 純布林與 `prerelease` 格式（阻擋 `is_build` 混用非零 `revision` 或 `prerelease`，並拒絕數字預發布區段含前導零）。回傳保證與拋錯條件：通過回傳 `None`；違反任一規則拋出 `ValueError`。"""
        require_pure_int(self.major, "SemVer4.major", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.minor, "SemVer4.minor", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.patch, "SemVer4.patch", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.revision, "SemVer4.revision", min_val=0, max_val=INT64_MAX)
        require_pure_bool(self.is_build, "SemVer4.is_build")
        require_pure_str(self.prerelease, "SemVer4.prerelease")
        if self.is_build and self.revision != 0:
            raise ValueError("SemVer4 with is_build=True requires revision=0.")
        if self.is_build and self.prerelease:
            raise ValueError("SemVer4 with is_build=True cannot carry a prerelease tag.")
        if self.prerelease:
            if _PRERELEASE_RE.fullmatch(self.prerelease) is None:
                raise ValueError(f"Invalid SemVer4 prerelease tag: {self.prerelease!r}")
            if any(seg.isdigit() and len(seg) > 1 and seg.startswith("0") for seg in self.prerelease.split(".")):
                raise ValueError(f"Leading zero forbidden in numeric SemVer4 prerelease identifier: {self.prerelease!r}")

    @classmethod
    def parse(cls, raw: str) -> SemVer4:
        """輸入前提：`raw` 為非空純 `str` 版本字串（允許首尾空白與前導 `v`/`V`）。核心轉換：以 `_SEMVER4_RE` 解析三段或四段版號、`.build` 開發標記與 `-prerelease` 標籤並建構 `SemVer4`。回傳保證與拋錯條件：回傳合法 `SemVer4`；語法或區間非法時拋出 `ValueError`。"""
        require_pure_str(raw, "SemVer4", non_empty=True)
        cleaned = raw.strip()
        m = _SEMVER4_RE.fullmatch(cleaned)
        if m is None:
            raise ValueError(f"Invalid SemVer4 string: {raw!r}")
        major = int(m.group("major"))
        minor = int(m.group("minor"))
        patch = int(m.group("patch"))
        raw_rev = m.group("rev")
        prerelease = m.group("pre") or ""
        if raw_rev == "build":
            return cls(major=major, minor=minor, patch=patch, revision=0, is_build=True, prerelease=prerelease)
        revision = int(raw_rev) if raw_rev is not None else 0
        return cls(major=major, minor=minor, patch=patch, revision=revision, is_build=False, prerelease=prerelease)

    def triple(self) -> tuple[int, ...]:
        """輸入前提：`self` 為合法 `SemVer4`。核心轉換：提取前三段主次修訂版號組裝為三元組。回傳保證與拋錯條件：永不拋錯，回傳 `(major, minor, patch)`。"""
        return (self.major, self.minor, self.patch)

    def compare_precedence(self, other: SemVer4) -> int:
        """輸入前提：`other` 必須為 `SemVer4` 實例。核心轉換：依序比較 `(major, minor, patch)`、正式版高於 `.build`、`revision` 大小、正式版高於預發布版，最後委派 `_compare_prerelease_tags`。回傳保證與拋錯條件：回傳 `-1`、`0` 或 `1`；`other` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(other, SemVer4):
            raise ValueError(f"SemVer4.compare_precedence requires SemVer4, got {other!r}")
        self_trip = (self.major, self.minor, self.patch)
        other_trip = (other.major, other.minor, other.patch)
        if self_trip > other_trip:
            return 1
        if self_trip < other_trip:
            return -1
        if not self.is_build and other.is_build:
            return 1
        if self.is_build and not other.is_build:
            return -1
        if self.revision > other.revision:
            return 1
        if self.revision < other.revision:
            return -1
        if not self.prerelease and other.prerelease:
            return 1
        if self.prerelease and not other.prerelease:
            return -1
        if self.prerelease and other.prerelease:
            pre_cmp = _compare_prerelease_tags(self.prerelease, other.prerelease)
            if pre_cmp != 0:
                return pre_cmp
        return 0

    def __lt__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) < 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) < 0

    def __le__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) <= 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) <= 0

    def __gt__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) > 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) > 0

    def __ge__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) >= 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) >= 0

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SemVer4`。核心轉換：格式化為正規字串（`.build` 輸出四段 `.build`；預發布且 `revision == 0` 省略第四段；一般正式版固定輸出四段）。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        if self.is_build:
            return f"{self.major}.{self.minor}.{self.patch}.build"
        if self.prerelease:
            rev_part = f".{self.revision}" if self.revision != 0 else ""
            return f"{self.major}.{self.minor}.{self.patch}{rev_part}-{self.prerelease}"
        return f"{self.major}.{self.minor}.{self.patch}.{self.revision}"


@dataclass(frozen=True, slots=True)
class _FndConstraintClause:
    """單一版本約束子句之內部已解析結構（承載正規化比較運算子、萬用字元前綴或目標 `SemVer4` 及是否顯式指定第四段）。Post-init Invariants：實例凍結不可變，僅由 `_parse_single_constraint_clause` 產生。"""
    op: str
    wildcard_prefix: Optional[tuple[int, ...]] = None
    target: Optional[SemVer4] = None
    explicit_fourth: bool = False


def _parse_single_constraint_clause(raw_clause: str) -> _FndConstraintClause:
    """輸入前提：`raw_clause` 為逗號切分後之單一版本約束純 `str`。核心轉換／檢查：正規化前導運算子（`=` 轉 `==`、`^` 轉 `^=`），分別解析全萬用 `*`、`build` 相等比對、`X.Y.*` 前綴萬用或標準 `SemVer4` 目標與第四段顯式旗標。回傳保證與拋錯條件：回傳 `_FndConstraintClause`；語法或運算子組合非法時拋出 `ValueError`。"""
    clause = raw_clause.strip()
    if not clause:
        raise ValueError("Empty VersionConstraint clause.")
    if clause == "*":
        return _FndConstraintClause(op="*")
    op = "=="
    target_text = clause
    for cand_op in _CONSTRAINT_OPS:
        if clause.startswith(cand_op):
            op = "==" if cand_op == "=" else ("^=" if cand_op == "^" else cand_op)
            target_text = clause[len(cand_op) :].strip()
            break
    if not target_text:
        raise ValueError(f"Missing target version in VersionConstraint clause: {raw_clause!r}")
    if target_text == "*":
        if op == "==":
            return _FndConstraintClause(op="*")
        raise ValueError(f"Wildcard '*' cannot combine with operator {op!r}: {raw_clause!r}")
    if target_text == "build":
        if op in ("==", "!="):
            return _FndConstraintClause(op="build_eq" if op == "==" else "build_ne")
        raise ValueError(f"Tag 'build' only supports equality operators, got {raw_clause!r}")
    if target_text.endswith(".*"):
        if op not in ("==", "!="):
            raise ValueError(f"Wildcard prefix {target_text!r} only supports == or !=, got {raw_clause!r}")
        raw_segs = target_text[:-2].lstrip("vV").split(".")
        if not (1 <= len(raw_segs) <= 3) or any(_NON_NEG_INT_SEG_RE.fullmatch(s) is None for s in raw_segs):
            raise ValueError(f"Invalid wildcard prefix in VersionConstraint: {raw_clause!r}")
        prefix_ints = tuple(int(s) for s in raw_segs)
        return _FndConstraintClause(op="wild_eq" if op == "==" else "wild_ne", wildcard_prefix=prefix_ints)
    parsed_ver = SemVer4.parse(target_text)
    core_part = target_text.lstrip("vV").partition("-")[0]
    has_fourth = core_part.count(".") >= 3
    return _FndConstraintClause(op=op, target=parsed_ver, explicit_fourth=has_fourth)


def _eval_constraint_clause(clause: _FndConstraintClause, ver: SemVer4) -> bool:
    """輸入前提：`clause` 為合法 `_FndConstraintClause`，`ver` 為待測 `SemVer4`。核心轉換：執行萬用字元、`build` 標記、三段式家族匹配（不含預發布與 `.build`）、預發布 `<` 邊界排除或同 `major` 相容（`~=`/`^=`）判定。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    if clause.op == "*":
        return True
    if clause.op == "build_eq":
        return ver.is_build
    if clause.op == "build_ne":
        return not ver.is_build
    if clause.op in ("wild_eq", "wild_ne"):
        prefix = require_non_none(clause.wildcard_prefix)
        matched = (not ver.prerelease) and (not ver.is_build) and ver.triple()[: len(prefix)] == prefix
        return matched if clause.op == "wild_eq" else (not matched)
    target = require_non_none(clause.target)
    is_three_seg = (not clause.explicit_fourth) and (not target.prerelease) and (not target.is_build)
    in_three_family = is_three_seg and (not ver.prerelease) and (not ver.is_build) and ver.triple() == target.triple()
    if clause.op == "==":
        return in_three_family if is_three_seg else (ver.compare_precedence(target) == 0)
    if clause.op == "!=":
        return (not in_three_family) if is_three_seg else (ver.compare_precedence(target) != 0)
    if clause.op == ">":
        return ((not in_three_family) and ver.compare_precedence(target) > 0) if is_three_seg else (ver.compare_precedence(target) > 0)
    if clause.op == ">=":
        return ver.compare_precedence(target) >= 0
    if clause.op == "<":
        if (not target.prerelease) and (not target.is_build) and (ver.prerelease or ver.is_build):
            return (*ver.triple(), ver.revision) < (*target.triple(), target.revision)
        return ver.compare_precedence(target) < 0
    if clause.op == "<=":
        return (in_three_family or ver.compare_precedence(target) <= 0) if is_three_seg else (ver.compare_precedence(target) <= 0)
    if clause.op in ("~=", "^="):
        return ver.compare_precedence(target) >= 0 and ver.major == target.major
    return False


@dataclass(frozen=True, slots=True)
class VersionConstraint:
    """支援多子句逗號交集（AND）之依賴版本約束不可變值物件。Post-init Invariants：`raw` 為已去除首尾空白之非空純 `str`，且預解析子句快取於私有 `_clauses` 元組免除後續重複正則解析。"""

    raw: str
    _clauses: tuple[_FndConstraintClause, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `self.raw` 為非空純 `str`，切分逗號子句拒絕空白空項，將 `_parse_single_constraint_clause` 解析結果快取至 `_clauses` 並寫回 `cleaned`。回傳保證與拋錯條件：通過回傳 `None`；任一子句非法時拋出 `ValueError`。"""
        require_pure_str(self.raw, "VersionConstraint", non_empty=True)
        cleaned = self.raw.strip()
        parts = [p.strip() for p in cleaned.split(",")]
        if not parts or any(not p for p in parts):
            raise ValueError(f"Invalid VersionConstraint: {self.raw!r}")
        clauses = tuple(_parse_single_constraint_clause(part) for part in parts)
        object.__setattr__(self, "raw", cleaned)
        object.__setattr__(self, "_clauses", clauses)

    @classmethod
    def parse(cls, raw: str) -> VersionConstraint:
        """輸入前提：`raw` 為版本約束字串。核心轉換：直接委派建構子 `cls(raw=raw)` 執行正規化與語法校驗。回傳保證與拋錯條件：回傳 `VersionConstraint`；非法輸入拋出 `ValueError`。"""
        return cls(raw=raw)

    @classmethod
    def compatible_same_major(cls, ver: SemVer4) -> VersionConstraint:
        """輸入前提：`ver` 必須為 `SemVer4` 實例。核心轉換：建立同主版號相容約束 `^{ver}`。回傳保證與拋錯條件：回傳 `VersionConstraint`；`ver` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(ver, SemVer4):
            raise ValueError(f"compatible_same_major requires SemVer4, got {ver!r}")
        return cls(raw=f"^{ver}")

    def satisfies(self, ver: SemVer4) -> bool:
        """輸入前提：`ver` 必須為 `SemVer4` 實例。核心轉換：直接走訪建構期預解析快取之 `self._clauses` 評估所有約束子句是否同時對 `ver` 成立。回傳保證與拋錯條件：全部滿足回傳 `True`，否則回傳 `False`；`ver` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(ver, SemVer4):
            raise ValueError(f"VersionConstraint.satisfies requires SemVer4, got {ver!r}")
        return all(_eval_constraint_clause(cl, ver) for cl in self._clauses)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `VersionConstraint`。核心轉換：回傳已去空白之原始約束字串 `self.raw`。回傳保證與拋錯條件：永不拋錯。"""
        return self.raw


# 語義化 URI、邏輯檔案空間識別符、快照世代與環境雜湊值物件
def _normalize_semantic_rel_path(raw_rel: str, *, allow_leading_at: bool) -> str:
    """輸入前提：`raw_rel` 為純 `str`，`allow_leading_at` 控制是否允許首段為模組佔位符 `'@'`。核心轉換／檢查：拒絕控制字元，統一反斜線為 `'/'` 並折疊重複斜線，逐段驗證安全相對名稱（阻擋 `.`、`..`、`:` 與保留裝置名）。回傳保證與拋錯條件：回傳正規化 POSIX 相對路徑字串（根路徑為 `''`）；違規時拋出 `ValueError`。"""
    require_pure_str(raw_rel, "SemanticUri.rel_path")
    if _CTRL_CHAR_RE.search(raw_rel) is not None:
        raise ValueError(f"Control characters forbidden in SemanticUri path: {raw_rel!r}")
    norm_slashes = raw_rel.replace("\\", "/") if "\\" in raw_rel else raw_rel
    parts = [seg for seg in norm_slashes.split("/") if seg]
    for idx, seg in enumerate(parts):
        if seg == "@":
            if idx == 0 and allow_leading_at:
                continue
            raise ValueError(f"Module placeholder '@' is only allowed as the first path segment: {raw_rel!r}")
        if not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid SemanticUri segment: {seg!r}")
    return "/".join(parts)


@dataclass(frozen=True, slots=True)
class SemanticUri:
    """強制顯式 `<scheme>://` 且杜絕路徑穿越之語義化 URI 不可變值物件。Post-init Invariants：`scheme` 為小寫正規格式，`rel_path` 為無前導／尾隨斜線之正規 POSIX 相對路徑（僅首段允許為 `'@'` 模組佔位符）。"""

    scheme: str
    rel_path: str = ""

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `scheme` 轉小寫後匹配 `_URI_SCHEME_RE`，並以 `_normalize_semantic_rel_path` 正規化 `rel_path`（僅於值有變更時寫回）。回傳保證與拋錯條件：通過回傳 `None`；`scheme` 或路徑區段非法時拋出 `ValueError`。"""
        require_pure_str(self.scheme, "SemanticUri.scheme", non_empty=True)
        clean_scheme = self.scheme if self.scheme.islower() and self.scheme == self.scheme.strip() else self.scheme.strip().lower()
        if _URI_SCHEME_RE.fullmatch(clean_scheme) is None:
            raise ValueError(f"Invalid SemanticUri scheme: {self.scheme!r}")
        clean_rel = _normalize_semantic_rel_path(self.rel_path, allow_leading_at=True)
        if clean_scheme != self.scheme:
            object.__setattr__(self, "scheme", clean_scheme)
        if clean_rel != self.rel_path:
            object.__setattr__(self, "rel_path", clean_rel)

    @classmethod
    def parse(cls, raw: str) -> SemanticUri:
        """輸入前提：`raw` 為非空純 `str` 且必須包含顯式 `'://'`。核心轉換：切分 `scheme`（禁止含空白）與 `rel_path` 並建構 `SemanticUri`。回傳保證與拋錯條件：回傳 `SemanticUri`；缺少 `'://'` 或格式非法時拋出 `ValueError`。"""
        require_pure_str(raw, "SemanticUri", non_empty=True)
        if "://" not in raw:
            raise ValueError(f"SemanticUri requires explicit '<scheme>://': {raw!r}")
        scheme_part, rel_part = raw.split("://", 1)
        if not scheme_part or scheme_part != scheme_part.strip():
            raise ValueError(f"Invalid SemanticUri scheme in {raw!r}")
        return cls(scheme=scheme_part, rel_path=rel_part)

    @property
    def uses_module_placeholder(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：檢查 `self.rel_path` 是否為 `'@'` 或以 `'@/'` 開頭。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self.rel_path == "@" or self.rel_path.startswith("@/")

    @property
    def name(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：回傳 `rel_path` 最末端區段名稱（空路徑回傳 `''`）。回傳保證與拋錯條件：回傳純 `str`，永不拋錯。"""
        if not self.rel_path:
            return ""
        return PurePosixPath(self.rel_path).name

    @property
    def suffix(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：回傳末端區段副檔名（空路徑或單獨 `'@'` 回傳 `''`）。回傳保證與拋錯條件：回傳純 `str`，永不拋錯。"""
        if not self.rel_path or self.rel_path == "@":
            return ""
        return PurePosixPath(self.rel_path).suffix

    @property
    def parent(self) -> Optional[SemanticUri]:
        """輸入前提：唯讀屬性。核心轉換：若已位於 `scheme://` 根部則回傳 `None`，否則剝除最末段回傳父層 `SemanticUri`。回傳保證與拋錯條件：回傳 `Optional[SemanticUri]`，永不拋錯。"""
        if not self.rel_path:
            return None
        if "/" not in self.rel_path:
            return SemanticUri(scheme=self.scheme, rel_path="")
        parent_rel = self.rel_path.rsplit("/", 1)[0]
        return SemanticUri(scheme=self.scheme, rel_path=parent_rel)

    def bind_module(self, module_id: ModuleId) -> SemanticUri:
        """輸入前提：`module_id` 必須為 `ModuleId` 實例。核心轉換：若首段含 `'@'` 佔位符則替換為 `module_id.value` 並回傳新 `SemanticUri`，否則原樣回傳 `self`。回傳保證與拋錯條件：回傳已綁定之 `SemanticUri`；`module_id` 非 `ModuleId` 時拋出 `ValueError`。"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"SemanticUri.bind_module requires ModuleId, got {module_id!r}")
        if not self.uses_module_placeholder:
            return self
        if self.rel_path == "@":
            return SemanticUri(scheme=self.scheme, rel_path=module_id.value)
        return SemanticUri(scheme=self.scheme, rel_path=f"{module_id.value}/{self.rel_path[2:]}")

    def join(self, *parts: str) -> SemanticUri:
        """輸入前提：`*parts` 為零或多個非空純 `str` 相對子路徑。核心轉換／檢查：拒絕前導斜線與空區段，複用 `_normalize_semantic_rel_path` 驗證新增子路徑（僅當前綴為空且為首參數首段時允許 `'@'`）後組裝新 `SemanticUri`。回傳保證與拋錯條件：回傳拼接後 `SemanticUri`；任一區段非法時拋出 `ValueError`。"""
        if not parts:
            return self
        joined_segs: list[str] = [self.rel_path] if self.rel_path else []
        for idx, part in enumerate(parts):
            require_pure_str(part, "SemanticUri.join part", non_empty=True)
            if part.startswith(("/", "\\")):
                raise ValueError(f"Invalid SemanticUri.join segment: {part!r}")
            norm_part = _normalize_semantic_rel_path(part, allow_leading_at=(not joined_segs and idx == 0))
            if not norm_part:
                raise ValueError(f"Empty SemanticUri.join segment: {part!r}")
            joined_segs.append(norm_part)
        return SemanticUri(scheme=self.scheme, rel_path="/".join(joined_segs))

    def __truediv__(self, part: str) -> SemanticUri:
        """輸入前提：`part` 為單一相對路徑純 `str`。核心轉換：語法糖直接委派 `self.join(part)`。回傳保證與拋錯條件：回傳新 `SemanticUri`；區段非法拋出 `ValueError`。"""
        return self.join(part)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SemanticUri`。核心轉換：格式化為 `'{scheme}://{rel_path}'`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return f"{self.scheme}://{self.rel_path}"


@dataclass(frozen=True, slots=True)
class SpaceId:
    """邏輯檔案空間識別符不可變值物件（具名空間 `'<owner>/<name>'` 或 `owner=''` 之合成聯集空間 `'/<name>'`）。Post-init Invariants：`name` 必符合 `_MODULE_ID_RE`，`owner` 為 `''` 或符合 `_MODULE_ID_RE`。"""

    owner: str
    name: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `owner`（禁止純空白字串）與 `name` 純型別及 `_MODULE_ID_RE` 語法後去除首尾空白寫回。回傳保證與拋錯條件：通過回傳 `None`；格式不符拋出 `ValueError`。"""
        require_pure_str(self.owner, "SpaceId.owner")
        require_pure_str(self.name, "SpaceId.name", non_empty=True)
        clean_owner = self.owner.strip()
        if self.owner and not clean_owner:
            raise ValueError(f"SpaceId.owner cannot be whitespace-only: {self.owner!r}")
        if clean_owner and _MODULE_ID_RE.fullmatch(clean_owner) is None:
            raise ValueError(f"Invalid SpaceId.owner: {self.owner!r}")
        clean_name = self.name.strip()
        if not clean_name or _MODULE_ID_RE.fullmatch(clean_name) is None:
            raise ValueError(f"Invalid SpaceId.name: {self.name!r}")
        object.__setattr__(self, "owner", clean_owner)
        object.__setattr__(self, "name", clean_name)

    @classmethod
    def parse(cls, raw: str) -> SpaceId:
        """輸入前提：`raw` 為非空純 `str`，格式須為 `'<owner>/<name>'` 或 `'/<name>'`（恰含一個 `'/'`）。核心轉換：切分擁有者與空間名並建構 `SpaceId`。回傳保證與拋錯條件：回傳 `SpaceId`；斜線數量或名稱不合法時拋出 `ValueError`。"""
        require_pure_str(raw, "SpaceId", non_empty=True)
        cleaned = raw.strip()
        if "/" not in cleaned:
            raise ValueError(f"Invalid SpaceId (expected '<owner>/<name>' or '/<name>'): {raw!r}")
        owner_part, name_part = cleaned.split("/", 1)
        if "/" in name_part or not name_part:
            raise ValueError(f"Invalid SpaceId format: {raw!r}")
        return cls(owner=owner_part, name=name_part)

    @property
    def is_synthetic(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：判定 `self.owner == ''` 是否成立（代表跨模組合成空間）。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self.owner == ""

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SpaceId`。核心轉換：合成空間輸出 `'/{name}'`，具名空間輸出 `'{owner}/{name}'`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return f"/{self.name}" if not self.owner else f"{self.owner}/{self.name}"


class _TrustedSpacePath:
    """內部已驗證正規 POSIX 空間相對路徑載體，專供掃描與受信任路徑免重複逐段正則校驗。"""

    __slots__ = ("raw",)

    def __init__(self, raw: str) -> None:
        """封裝已驗 POSIX 空間相對路徑字串。"""
        self.raw = raw


@dataclass(frozen=True, slots=True)
class SpacePath:
    """邏輯空間內部無前導／尾隨斜線且無穿越區段之正規 POSIX 相對路徑值物件。Post-init Invariants：`rel_path` 為非空 `'/'` 分隔字串，且每一段皆通過 `validate_relative_segment` 雙平台檔名安全驗證。"""

    rel_path: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：拒絕前導或尾隨斜線、轉換反斜線為 `'/'`、拒絕空區段並逐段執行 `validate_relative_segment` 後寫回。回傳保證與拋錯條件：通過回傳 `None`；含斜線邊界、空段或非法區段時拋出 `ValueError`。"""
        if type(self.rel_path) is _TrustedSpacePath:
            object.__setattr__(self, "rel_path", self.rel_path.raw)
            return
        require_pure_str(self.rel_path, "SpacePath.rel_path", non_empty=True)
        if self.rel_path.startswith(("/", "\\")) or self.rel_path.endswith(("/", "\\")):
            raise ValueError(f"SpacePath forbids leading or trailing slashes: {self.rel_path!r}")
        norm = self.rel_path.replace("\\", "/") if "\\" in self.rel_path else self.rel_path
        segs = norm.split("/")
        if not segs or any(not s for s in segs):
            raise ValueError(f"SpacePath forbids empty segments: {self.rel_path!r}")
        for seg in segs:
            if not is_valid_relative_segment(seg):
                raise ValueError(f"Invalid SpacePath segment: {seg!r}")
        if norm != self.rel_path:
            object.__setattr__(self, "rel_path", norm)

    @classmethod
    def parse(cls, raw: str) -> SpacePath:
        """輸入前提：`raw` 為相對路徑字串。核心轉換：直接委派 `cls(rel_path=raw)` 建構。回傳保證與拋錯條件：回傳 `SpacePath`；非法路徑拋出 `ValueError`。"""
        return cls(rel_path=raw)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SpacePath`。核心轉換：直接回傳 `self.rel_path`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return self.rel_path


def make_trusted_host_path(raw: str) -> HostPath:
    """內部快速建構已核驗規範化之 POSIX HostPath。"""
    return HostPath(_TrustedCanonicalHostPath(raw))


def canonicalize_trusted_host_path(
    raw_str: str,
    *,
    parent_realpath_memo: Optional[dict[str, str]] = None,
) -> HostPath:
    """於選配父目錄 realpath 備忘錄協助下完成路徑驗證並建構 `HostPath`。"""
    _resolved, norm_key = _validate_and_canonicalize_host_path_str(
        raw_str,
        parent_realpath_memo=parent_realpath_memo,
    )
    return HostPath(_TrustedCanonicalHostPath(norm_key))


def make_trusted_space_path(norm: str) -> SpacePath:
    """內部快速建構已逐段驗證之正規 POSIX SpacePath。"""
    trusted: object = _TrustedSpacePath(norm)
    return SpacePath(rel_path=trusted)


@dataclass(frozen=True, slots=True)
class SnapshotGen:
    """單調非遞減之非負整數快照世代編號不可變值物件。Post-init Invariants：`value` 保證為 `[0, INT64_MAX]` 範圍內之精確純 `int`（排除 `bool`）。"""

    value: int

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：呼叫 `require_pure_int` 驗證 `0 <= self.value <= INT64_MAX`。回傳保證與拋錯條件：通過回傳 `None`；負數、溢位或非純 `int` 拋出 `ValueError`。"""
        require_pure_int(self.value, "SnapshotGen.value", min_val=0, max_val=INT64_MAX)

    def next(self) -> SnapshotGen:
        """輸入前提：`self` 為合法 `SnapshotGen`。核心轉換：建構並回傳世代值加 1 之新 `SnapshotGen`。回傳保證與拋錯條件：回傳下一世代 `SnapshotGen`；超過 `INT64_MAX` 時拋出 `ValueError`。"""
        return SnapshotGen(self.value + 1)

    def __lt__(self, other: SnapshotGen) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SnapshotGen` 回傳 `NotImplemented`，否則比較 `self.value < other.value`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SnapshotGen):
            return NotImplemented
        return self.value < other.value

    def __le__(self, other: SnapshotGen) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SnapshotGen` 回傳 `NotImplemented`，否則比較 `self.value <= other.value`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SnapshotGen):
            return NotImplemented
        return self.value <= other.value


@dataclass(frozen=True, slots=True)
class EnvHash:
    """不可變虛擬環境內容雜湊識別符值物件（16 至 64 位小寫十六進位字串）。Post-init Invariants：`value` 為已 `strip()` 且嚴格匹配 `^[0-9a-f]{16,64}$` 之純 ASCII `str`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證非空純 `str`、去除空白並檢核 16..64 位小寫 hex 格式後寫回。回傳保證與拋錯條件：通過回傳 `None`；長度或字元不符時拋出 `ValueError`。"""
        require_pure_str(self.value, "EnvHash.value", non_empty=True)
        cleaned = self.value.strip()
        if _ENV_HASH_RE.fullmatch(cleaned) is None:
            raise ValueError(f"EnvHash requires 16..64 lowercase hex characters, got {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    def short(self, length: int = 16) -> str:
        """輸入前提：`length` 為 `[1, 64]` 範圍內且不超過 `len(self.value)` 之純 `int`（預設 `16`）。核心轉換：截取前 `length` 位十六進位前綴供目錄命名使用。回傳保證與拋錯條件：回傳前綴純 `str`；型別錯誤或長度越界時拋出 `ValueError`。"""
        require_pure_int(length, "EnvHash.short length", min_val=1, max_val=64)
        if length > len(self.value):
            raise ValueError(f"Requested short length {length} exceeds EnvHash length {len(self.value)}.")
        return self.value[:length]

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `EnvHash`。核心轉換：回傳完整雜湊字串 `self.value`。回傳保證與拋錯條件：永不拋錯。"""
        return self.value


SCALAR_VO_TYPES: Final[frozenset[type[object]]] = frozenset(
    {
        ModuleId,
        TaskId,
        EventId,
        HostPath,
        SemVer4,
        VersionConstraint,
        SemanticUri,
        SpaceId,
        SpacePath,
        SnapshotGen,
        EnvHash,
    }
)


# HostPath 底層跨平台路徑錨點檢核與保留 .venv 啟動器符號連結之正規化解析
def _has_unc_slash_prefix(raw: str) -> bool:
    """輸入前提：`raw` 為純 `str` 路徑。核心轉換：檢查是否以雙斜線（正或反斜線）開頭或具 UNC drive 前綴。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    return (len(raw) >= 2 and raw[0] in ("\\", "/") and raw[1] in ("\\", "/")) or PureWindowsPath(raw).drive.startswith("\\\\")


def _extract_unc_share_pair(raw: str) -> Optional[tuple[str, str]]:
    """輸入前提：`raw` 為純 `str` 路徑。核心轉換：詞法提取 UNC 路徑前兩段 `(server, share)` 小寫二元組（零系統呼叫）。回傳保證與拋錯條件：非 UNC 回傳 `None`，不完整 UNC 回傳 `('', '')`，永不拋錯。"""
    if not _has_unc_slash_prefix(raw):
        return None
    body = raw[8:] if raw[:8].replace("/", "\\").lower() == "\\\\?\\unc\\" else raw.lstrip("\\/")
    parts = [p for p in re.split(r"[\\/]+", body) if p]
    if len(parts) < 2:
        return ("", "")
    return (parts[0].lower(), parts[1].lower())


def _validate_windows_path_str(path_str: str) -> None:
    """輸入前提：`path_str` 為待驗 Windows 路徑純 `str`。核心轉換／檢查：封鎖 Win32 裝置命名空間前綴（`\\\\.\\` / `\\\\?\\`），分別驗證 UNC `\\\\server\\share` 或標準磁碟機錨點 `C:\\`，並攔截後續區段中之 NTFS ADS `:` 與非法檔名。回傳保證與拋錯條件：通過回傳 `None`；違規時拋出 `ValueError`。"""
    if _WIN_DEVICE_NS_RE.match(path_str) is not None:
        raise ValueError(f"Win32 device or verbatim namespace forbidden in HostPath: {path_str!r}")
    if _has_unc_slash_prefix(path_str):
        unc_parts = [p for p in re.split(r"[\\/]+", path_str.lstrip("\\/")) if p]
        if len(unc_parts) < 2:
            raise ValueError(f"Incomplete Windows UNC path in HostPath: {path_str!r}")
        server, share = unc_parts[0], unc_parts[1]
        if ":" in server or ":" in share or not is_valid_relative_segment(server) or not is_valid_relative_segment(share):
            raise ValueError(f"Invalid UNC server/share component in HostPath: {path_str!r}")
        for seg in unc_parts[2:]:
            if ":" in seg or (seg not in (".", "..") and not is_valid_relative_segment(seg)):
                raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")
        return
    pw = PureWindowsPath(path_str)
    drv = pw.drive
    if len(drv) != 2 or not drv[0].isascii() or not drv[0].isalpha() or drv[1] != ":" or not pw.root:
        raise ValueError(f"Invalid Windows drive anchor in HostPath: {path_str!r}")
    tail = path_str[len(pw.anchor) :]
    if ":" in tail:
        raise ValueError(f"Colon / NTFS stream syntax forbidden in HostPath: {path_str!r}")
    for seg in re.split(r"[\\/]+", tail):
        if seg and seg not in (".", "..") and not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")


def _validate_host_path_segments(path_str: str) -> None:
    """輸入前提：`path_str` 為絕對路徑純 `str`。核心轉換／檢查：於 Windows 委派 `_validate_windows_path_str`；於 POSIX 剝離根錨點後攔截 `:` 資料流語法並對所有非 `.`/`..` 區段執行 `is_valid_relative_segment`。回傳保證與拋錯條件：通過回傳 `None`；含非法區段時拋出 `ValueError`。"""
    if IS_WINDOWS:
        _validate_windows_path_str(path_str)
        return
    tail = path_str.lstrip("/") if path_str.startswith("/") else path_str
    if ":" in tail:
        raise ValueError(f"Colon / NTFS stream syntax forbidden in HostPath: {path_str!r}")
    for seg in tail.split("/"):
        if seg and seg not in (".", "..") and not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")


def _strip_win_extended_prefix(path_str: str) -> str:
    """輸入前提：`path_str` 為 `os.path.realpath` 產出之純 `str`。核心轉換：將暫態 `\\\\?\\UNC\\server\\share` 還原為 `\\\\server\\share`，並將 `\\\\?\\C:\\...` 還原為 `C:\\...`。回傳保證與拋錯條件：回傳剝除擴充前綴後之純 `str`，不拋出例外。"""
    if path_str.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path_str[8:]
    if path_str.startswith("\\\\?\\") and len(path_str) >= 6 and path_str[4].isalpha() and path_str[5] == ":":
        return path_str[4:]
    return path_str


def safe_realpath(raw_path: str) -> str:
    """輸入前提：`raw_path` 必須為精確純 `str`。核心轉換：呼叫 `os.path.realpath` 解析符號連結，並在 Windows 且原始輸入不含 `\\\\?\\` 時自動剝除 `ntpath.realpath` 殘留之長路徑前綴。回傳保證與拋錯條件：回傳解析後路徑 `str`；非純 `str` 拋出 `ValueError`。"""
    require_pure_str(raw_path, "raw_path")
    rp = os.path.realpath(raw_path)
    if IS_WINDOWS and not raw_path.startswith("\\\\?\\"):
        return _strip_win_extended_prefix(rp)
    return rp


def _resolve_canonical_host_path(raw_str: str) -> Path:
    """輸入前提：`raw_str` 為已通過初步區段檢查之絕對路徑純 `str`。核心轉換／檢查：若具尾隨斜線則解析並確認已存在目標必為目錄；若末端位於含 `pyvenv.cfg` 之 `.venv/{bin,Scripts}` 下且為指向實體檔案之符號連結，刻意保留該啟動器連結本身而不穿透至系統 Python，其餘一律完全 `safe_realpath` 解析。回傳保證與拋錯條件：回傳正規化 `Path`；尾隨斜線指向非目錄時拋出 `ValueError`。"""
    if IS_WINDOWS:
        anchor = Path(raw_str).anchor
        if len(raw_str) > len(anchor) and raw_str.endswith(("/", "\\")):
            real_dir = Path(safe_realpath(raw_str))
            stripped = raw_str.rstrip("/\\")
            if (os.path.lexists(real_dir) or os.path.islink(stripped)) and not real_dir.is_dir():
                raise ValueError(f"Trailing path separator on non-directory HostPath: {raw_str!r}")
            return real_dir
    else:
        if len(raw_str) > 1 and raw_str.endswith("/"):
            real_dir = Path(safe_realpath(raw_str))
            stripped = raw_str.rstrip("/")
            if (os.path.lexists(real_dir) or os.path.islink(stripped)) and not real_dir.is_dir():
                raise ValueError(f"Trailing path separator on non-directory HostPath: {raw_str!r}")
            return real_dir
    parent_str, tail = os.path.split(raw_str)
    if tail in ("", ".", ".."):
        return Path(safe_realpath(raw_str))
    real_parent_str = safe_realpath(parent_str)
    cand_str = f"/{tail}" if (not IS_WINDOWS and real_parent_str == "/") else os.path.join(real_parent_str, tail)
    is_leaf_link = os.path.islink(cand_str)
    if not is_leaf_link and not IS_WINDOWS:
        return Path(cand_str)
    real_parent = Path(real_parent_str)
    cand = Path(cand_str)
    if (
        # Why: 虛擬環境 bin/python 常為指向系統直譯器之符號連結，必須保留該頂層連結本身否則 Python 將找不到同層級 pyvenv.cfg
        is_leaf_link
        and os.path.normcase(real_parent.name) in ("bin", "scripts")
        and (real_parent.parent / "pyvenv.cfg").is_file()
    ):
        real_target = safe_realpath(cand_str)
        if os.path.isfile(real_target) and not os.path.isdir(real_target):
            return cand
    return Path(safe_realpath(cand_str))


# 純型別執行期收窄守衛
INT64_MIN: Final[int] = -(1 << 63)
INT64_MAX: Final[int] = (1 << 63) - 1


def require_pure_str(val: object, label: str = "value", *, non_empty: bool = False) -> str:
    """輸入前提：`val` 為待驗物件，`label` 為欄位標籤，`non_empty` 控制是否要求去空白後非空。核心轉換／檢查：以 `type(val) is str` 拒絕 `str` 子類別與非字串，呼叫 `.encode('utf-8')` 攔截孤立 surrogate，並檢查非空條件。回傳保證與拋錯條件：原樣回傳純 `str`；違規時拋出 `ValueError`。"""
    if type(val) is not str:
        raise ValueError(f"{label} must be an exact str, got {val!r}")
    if not val.isascii():
        val.encode("utf-8")
    if non_empty and not val.strip():
        raise ValueError(f"{label} must be a non-empty plain str.")
    return val


def require_pure_int(
    val: object,
    label: str = "value",
    *,
    min_val: Optional[int] = INT64_MIN,
    max_val: Optional[int] = INT64_MAX,
) -> int:
    """輸入前提：`val` 為待驗物件，`min_val`/`max_val` 預設限制於 `[INT64_MIN, INT64_MAX]`。核心轉換／檢查：以 `type(val) is int` 嚴格排除 `bool` 與 `IntEnum` 子類別，並驗證上下限閉區間。回傳保證與拋錯條件：原樣回傳純 `int`；型別或範圍違規拋出 `ValueError`。"""
    if type(val) is not int:
        raise ValueError(f"{label} must be an exact int, got {val!r}")
    if (min_val is not None and val < min_val) or (max_val is not None and val > max_val):
        raise ValueError(f"{label} must be in [{min_val}, {max_val}], got {val!r}")
    return val


def invoke_observer_safely(fn: Callable[[], object]) -> None:
    """輸入前提：`fn` 為零參數觀察者或進度回呼。核心轉換：執行 `fn()` 並隔離吞沒 `Exception`、`SystemExit` 與 `GeneratorExit`（保留 `KeyboardInterrupt` 等致命訊號傳播），防止外部回呼崩潰中斷內核主流程。回傳保證與拋錯條件：回傳 `None`。"""
    try:
        fn()
    except (Exception, SystemExit, GeneratorExit):
        return


def decrement_ref_count(table: dict[_T, int], key: _T) -> int:
    """輸入前提：`table` 為鍵至正整數引用計數之可變 `dict`，`key` 為目標鍵。核心轉換：對真值 `key` 將計數減 1，當剩餘計數 `<= 0` 時自 `table` 移除該鍵以防空殼累積。回傳保證與拋錯條件：回傳非負剩餘計數 `int`，不拋出例外。"""
    if not key:
        return 0
    rem = table.get(key, 0) - 1
    if rem <= 0:
        table.pop(key, None)
        return 0
    table[key] = rem
    return rem


def require_pure_bool(val: object, label: str = "value") -> bool:
    """輸入前提：`val` 為待驗物件，`label` 為錯誤訊息標籤。核心轉換／檢查：以 `type(val) is bool` 嚴格驗證純布林值（拒絕 `0`/`1` 整數）。回傳保證與拋錯條件：原樣回傳純 `bool`；非布林時拋出 `ValueError`。"""
    if type(val) is not bool:
        raise ValueError(f"{label} must be a bool, got {val!r}")
    return val


def _validate_typed_elem(item: object, elem_type: type[_T], label: str) -> _T:
    """輸入前提：`item` 為待驗容器元素，`elem_type` 為目標型別，`label` 為錯誤前綴。核心轉換／檢查：對基礎純量強制 `type(item) is elem_type`（`str` 額外驗證 UTF-8），對一般類別執行 `isinstance` 檢查。回傳保證與拋錯條件：回傳通過校驗之元素；型別或 UTF-8 違規時拋出 `ValueError`。"""
    if elem_type in (str, int, float, bool):
        if type(item) is not elem_type:
            raise ValueError(f"{label} elements must be exact {elem_type.__name__}, got {item!r}")
        if elem_type is str and type(item) is str and not item.isascii():
            item.encode("utf-8")
    elif not isinstance(item, elem_type):
        raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
    return cast(_T, item)


def require_typed_tuple(items: object, elem_type: type[_T], label: str = "items") -> tuple[_T, ...]:
    """輸入前提：`items` 為非字串／位元組之 `Sequence`，`elem_type` 為預期元素型別。核心轉換／檢查：攔截 `str`/`bytes`/`bytearray`/`memoryview` 誤當序列展開，單次迭代驗證每個元素並收斂為 `tuple`。回傳保證與拋錯條件：回傳不可變 `tuple[_T, ...]`；容器或元素違規拋出 `ValueError`。"""
    t = type(items)
    if t is not tuple and t is not list:
        if isinstance(items, (str, bytes, bytearray, memoryview)) or not isinstance(items, Sequence):
            raise ValueError(f"{label} must be a non-string Sequence of {elem_type.__name__}.")
    if not items:
        return ()
    if elem_type is str:
        for item in items:
            if type(item) is not str:
                raise ValueError(f"{label} elements must be exact str, got {item!r}")
            if not item.isascii():
                item.encode("utf-8")
        return cast(tuple[_T, ...], items if t is tuple else tuple(items))
    if elem_type in (int, float, bool):
        for item in items:
            if type(item) is not elem_type:
                raise ValueError(f"{label} elements must be exact {elem_type.__name__}, got {item!r}")
        return cast(tuple[_T, ...], items if t is tuple else tuple(items))
    for item in items:
        if not isinstance(item, elem_type):
            raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
    return cast(tuple[_T, ...], items if t is tuple else tuple(items))


def require_typed_frozenset(items: object, elem_type: type[_T], label: str = "items") -> frozenset[_T]:
    """輸入前提：`items` 為非字串／位元組之 `Iterable`，`elem_type` 為預期可雜湊元素型別。核心轉換／檢查：攔截字串與位元組串流，單次迭代驗證所有元素後直接收斂為 `frozenset`。回傳保證與拋錯條件：回傳不可變 `frozenset[_T]`；違規時拋出 `ValueError`。"""
    t = type(items)
    if t is not frozenset and t is not set and t is not tuple and t is not list:
        if isinstance(items, (str, bytes, bytearray, memoryview)) or not isinstance(items, Iterable):
            raise ValueError(f"{label} must be an Iterable of {elem_type.__name__} (not str/bytes), got {items!r}")
    if t is frozenset and not items:
        return cast(frozenset[_T], items)
    if elem_type is str:
        if t is frozenset or t is set or t is tuple or t is list:
            for item in items:
                if type(item) is not str:
                    raise ValueError(f"{label} elements must be exact str, got {item!r}")
                if not item.isascii():
                    item.encode("utf-8")
            return cast(frozenset[_T], items if t is frozenset else frozenset(items))
    if elem_type not in (str, int, float, bool) and (t is frozenset or t is set or t is tuple or t is list):
        for item in items:
            if not isinstance(item, elem_type):
                raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
        return cast(frozenset[_T], items if t is frozenset else frozenset(items))
    return frozenset(_validate_typed_elem(item, elem_type, label) for item in items)


def is_valid_type_annotation(tp_val: object) -> bool:
    """輸入前提：`tp_val` 為任意執行期物件。核心轉換／檢查：排除 `bool` 後，判定是否為具名 `type`、具備泛型 `get_origin` 或 PEP 695 `TypeAliasType` 之合法型別標記。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    return not isinstance(tp_val, bool) and (
        isinstance(tp_val, type)
        or get_origin(tp_val) is not None
        or isinstance(tp_val, TYPE_ALIAS_TYPES)
    )


def require_non_none(val: Optional[_T], message: str = "Expected non-None invariant") -> _T:
    """輸入前提：`val` 為 `Optional[_T]`，`message` 為斷言失敗訊息。核心轉換／檢查：以顯式 `if val is None: raise RuntimeError` 取代會在 `python3 -O` 下被剝除之 `assert`，收窄執行期型別。回傳保證與拋錯條件：非 `None` 時原樣回傳 `val`；為 `None` 時拋出 `RuntimeError`。"""
    if val is None:
        raise RuntimeError(message)
    return val


# 跨平台安全等待秒數夾限與 POSIX 系統根目錄符號連結白名單
MAX_SAFE_WAIT_SEC: Final[float] = min(86400.0 * 7.0, float(threading.TIMEOUT_MAX) * 0.5)


def safe_real_to_float(val: object, *, label: str = "value") -> float:
    """輸入前提：`val` 必須為精確 `int` 或 `float`（拒絕 `bool`、`Enum` 與數值子類別）。核心轉換：對超大純 `int` 先夾限於 `[-10**18, 10**18]` 防 `OverflowError` 再轉為純 `float`。回傳保證與拋錯條件：回傳純 `float`；型別不符時拋出 `ValueError`。"""
    if type(val) not in (int, float):
        raise ValueError(f"{label} must be an exact int or float, got {val!r}")
    if type(val) is int:
        return float(min(10**18, max(-(10**18), val)))
    return val


def validate_min_sec(min_sec: float) -> float:
    """輸入前提：`min_sec` 為待驗最小等待秒數下限。核心轉換／檢查：經 `safe_real_to_float` 驗證有限且 `>= 0.0`，並截斷至不超過平台安全上限 `MAX_SAFE_WAIT_SEC`。回傳保證與拋錯條件：回傳 `[0.0, MAX_SAFE_WAIT_SEC]` 內之 `float`；負數、`NaN`、`Inf` 或非純數值拋出 `ValueError`。"""
    f_min = safe_real_to_float(min_sec, label="min_sec")
    if not math.isfinite(f_min) or f_min < 0.0:
        raise ValueError(f"min_sec must be finite and >= 0, got {min_sec!r}")
    return min(MAX_SAFE_WAIT_SEC, f_min)


@overload
def clamp_wait_sec(
    timeout_sec: float,
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: Literal[False],
    label: str = "timeout_sec",
) -> float: ...


@overload
def clamp_wait_sec(
    timeout_sec: Optional[float],
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: bool = True,
    label: str = "timeout_sec",
) -> Optional[float]: ...


def clamp_wait_sec(
    timeout_sec: Optional[float],
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: bool = True,
    label: str = "timeout_sec",
) -> Optional[float]:
    """輸入前提：`timeout_sec` 為等待秒數或 `None`（由 `allow_none` 控制是否允許 `None`，`allow_inf` 控制是否允許無窮大或負值夾限），`min_sec` 為非負有限下限。核心轉換：驗證 `min_sec` 與旗標；`allow_inf=False` 時嚴格要求有限且 `>= 0.0`，`allow_inf=True` 時攔截 `NaN` 並將數值夾限於 `[safe_min, MAX_SAFE_WAIT_SEC]`。回傳保證與拋錯條件：回傳 `None`（僅當 `allow_none=True` 且輸入為 `None`）或安全區間內 `float`；違規時拋出 `ValueError`。"""
    safe_min = validate_min_sec(min_sec)
    require_pure_bool(allow_inf, "clamp_wait_sec.allow_inf")
    require_pure_bool(allow_none, "clamp_wait_sec.allow_none")
    if timeout_sec is None:
        if not allow_none:
            raise ValueError(f"{label} must not be None")
        return None
    f_val = safe_real_to_float(timeout_sec, label=label)
    if allow_inf:
        if math.isnan(f_val):
            raise ValueError(f"{label} must not be bool or NaN, got {timeout_sec!r}")
    elif not math.isfinite(f_val) or f_val < 0.0:
        raise ValueError(f"{label} must be finite and >= 0, got {timeout_sec!r}")
    return min(MAX_SAFE_WAIT_SEC, max(safe_min, f_val))

def is_stat_symlink_or_reparse(st: os.stat_result) -> bool:
    """輸入前提：`st` 為既得 `os.lstat` 結果。核心轉換／檢查：跨平台判定是否為符號連結，並於 Windows 依 `st_reparse_tag` 僅攔截 `IO_REPARSE_TAG_SYMLINK`（`0xA000000C`）與 `IO_REPARSE_TAG_MOUNT_POINT`（`0xA0000003`），放行 OneDrive／WOF 雲端佔位符。回傳保證與拋錯條件：回傳純 `bool`，零系統呼叫不拋錯。"""
    if stat.S_ISLNK(st.st_mode):
        return True
    if not IS_WINDOWS:
        return False
    try:
        attrs = st.st_file_attributes
        tag = st.st_reparse_tag
    except AttributeError:
        return False
    return (
        isinstance(attrs, int)
        and not isinstance(attrs, bool)
        and bool(attrs & _WIN_FILE_ATTRIBUTE_REPARSE_POINT)
        and isinstance(tag, int)
        and not isinstance(tag, bool)
        and tag in _WIN_BLOCKED_REPARSE_TAGS
    )


def is_path_symlink_or_reparse(path: str | os.PathLike[str]) -> bool:
    """輸入前提：`path` 為原始路徑字串或 `os.PathLike`。核心轉換／檢查：單次 `os.lstat` 後委派 `is_stat_symlink_or_reparse` 判定符號連結與危險 Windows 重解析點。回傳保證與拋錯條件：命中回傳 `True`，缺失或異常回傳 `False`，不拋錯。"""
    try:
        st = os.lstat(os.fspath(path))
    except (OSError, ValueError, TypeError):
        return False
    return is_stat_symlink_or_reparse(st)


def is_allowed_posix_root_symlink(raw_path: str | os.PathLike[str]) -> bool:
    """輸入前提：`raw_path` 為絕對或相對路徑。核心轉換／檢查：僅於非 Windows 平台且路徑為根目錄直接子項 `/tmp`、`/var`、`/etc`、`/run` 時，以 `os.lstat` 確認該連結本身為 `uid == 0`（root 擁有）之 symlink 且目標為真實目錄（相容 macOS `/var -> /private/var` 與 Linux `/run`）。回傳保證與拋錯條件：符合系統根別名條件回傳 `True`，其餘或 `OSError` 回傳 `False`；不拋出例外。"""
    if IS_WINDOWS:
        return False
    cand = Path(os.fspath(raw_path))
    if not cand.is_absolute() or cand.parent != Path("/") or cand.name not in _POSIX_SYS_ROOT_LINKS:
        return False
    try:
        l_st = os.lstat(cand)
        if not stat.S_ISLNK(l_st.st_mode) or l_st.st_uid != 0:
            return False
        r_st = os.stat(cand)
    except OSError:
        return False
    return stat.S_ISDIR(r_st.st_mode)


def normalize_posix_root_alias(raw_path: str) -> str:
    """輸入前提：`raw_path` 為精確純 `str` 路徑。核心轉換：若於 POSIX 平台且頂層區段命中經 `is_allowed_posix_root_symlink` 認證之系統根符號連結，僅將該頂層前綴展開為真實目錄並保留後方相對子路徑不解析。回傳保證與拋錯條件：回傳正規化路徑 `str`；`raw_path` 非純 `str` 拋出 `ValueError`。"""
    require_pure_str(raw_path, "raw_path")
    if IS_WINDOWS or not raw_path.startswith("/"):
        return raw_path
    trimmed = raw_path.lstrip("/")
    top, sep, rest = trimmed.partition("/")
    if top not in _POSIX_SYS_ROOT_LINKS:
        return raw_path
    top_abs = f"/{top}"
    if not is_allowed_posix_root_symlink(top_abs):
        return raw_path
    real_top = safe_realpath(top_abs).rstrip("/")
    if not real_top:
        return raw_path
    return f"{real_top}/{rest}" if sep else real_top

