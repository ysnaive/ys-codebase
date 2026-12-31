"""Dev 2.0 共用模組探索與 POSIX 路徑樣式匹配工具（純 ScopedVfs 與純標準庫）。

職責邊界：提供 module.source:// 模組清單探索、.yscbignore 解析與跨平台 POSIX glob 匹配，
供 dev build 與 dev check 共用，杜絕重複實作。
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import os
import re
import stat
from typing import Final, Mapping, Optional, Sequence

from core.surface.sdk import TaskContext, YscbError
from core.surface.sdk.advanced import is_stat_symlink_or_reparse

VENV_GROUP_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
PEP503_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_.]+")
PEP503_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
PEP440_OP_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"^(===|~=|==|!=|<=|>=|<|>)\s+")
PEP440_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(r"^(?:===|~=|==|!=|<=|>=|<|>)[0-9A-Za-z][0-9A-Za-z.*+!_-]*$")
_ATOMIC_STAGING_RE: Final[re.Pattern[str]] = re.compile(r"\.tmp_\d+_[0-9a-f]{12}$")
_INVALID_SEGMENT_CHAR_RE: Final[re.Pattern[str]] = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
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


def is_atomic_staging_name(name: str) -> bool:
    """比對檔名是否為核心原子寫入暫存檔（.tmp_<pid>_<hex12>）。"""
    return ".tmp_" in name and _ATOMIC_STAGING_RE.search(name) is not None


def is_valid_vfs_segment(segment: str) -> bool:
    """驗證單層目錄項名稱是否符合 Core VFS 跨平台安全區段契約（排除 '@'、非法字元與保留裝置名）。"""
    if not segment or segment in (".", "..", "@") or segment[-1] in (".", " "):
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
    return raw_stem.rstrip(". ").lower() not in _WIN_RESERVED_DEVICE_STEMS


def try_resolve_physical_dir(ctx: TaskContext, uri: str) -> Optional[str]:
    """透過 ScopedVfs 驗證讀取權限並解析非符號連結實體目錄路徑；不支援或非實體時回傳 None。"""
    try:
        hp = ctx.vfs.try_get_physical_path(uri)
    except (AttributeError, ValueError, YscbError):
        return None
    if hp is None:
        return None
    raw = str(hp)
    if not raw:
        return None
    try:
        st = os.lstat(raw)
    except OSError:
        return None
    if is_stat_symlink_or_reparse(st) or not stat.S_ISDIR(st.st_mode):
        return None
    return raw


def _split_posix_parts(rel_posix: str) -> tuple[str, ...]:
    """純字串拆分相對 POSIX 路徑區段（與 PurePosixPath.parts 等價，免物件配置）。"""
    segs = tuple(s for s in rel_posix.split("/") if s and s != ".")
    if rel_posix.startswith("/"):
        return ("/", *segs)
    return segs


def _has_glob_meta(pattern: str) -> bool:
    return "*" in pattern or "?" in pattern or "[" in pattern


def discover_source_modules(ctx: TaskContext) -> tuple[str, ...]:
    """掃描 module.source:// 下所有含 manifest.json 之子目錄，依模組 ID 字典序回傳。"""
    phys_root = try_resolve_physical_dir(ctx, "module.source://")
    if phys_root is not None:
        found_fast: list[str] = []
        try:
            with os.scandir(phys_root) as it:
                for ent in it:
                    ename = ent.name
                    if is_atomic_staging_name(ename) or not is_valid_vfs_segment(ename):
                        continue
                    try:
                        st = ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if ent.is_symlink() or is_stat_symlink_or_reparse(st) or not stat.S_ISDIR(st.st_mode):
                        continue
                    try:
                        mf_st = os.lstat(f"{ent.path}{os.sep}manifest.json")
                    except OSError:
                        continue
                    if not is_stat_symlink_or_reparse(mf_st):
                        found_fast.append(ename)
            return tuple(sorted(found_fast))
        except OSError:
            pass
    if not ctx.vfs.exists("module.source://"):
        return ()
    found: list[str] = []
    for entry_uri in ctx.vfs.iter_entries("module.source://", recursive=False):
        st = ctx.vfs.stat(entry_uri)
        if not st.exists or not st.is_dir:
            continue
        mod_name = entry_uri.name
        if not mod_name:
            continue
        if ctx.vfs.exists(f"module.source://{mod_name}/manifest.json"):
            found.append(mod_name)
    return tuple(sorted(found))


def parse_ignore_patterns(raw_text: str) -> tuple[str, ...]:
    """解析 .yscbignore 規則（保留 tests/ 目錄以供 @build 與測試語法掃描使用）。"""
    patterns: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line in ("tests", "tests/"):
            continue
        patterns.append(line)
    return tuple(patterns)


def match_posix_glob(rel_posix: str, pattern: str) -> bool:
    """以區段級比對檢查相對 POSIX 路徑是否命中樣式（* 不跨目錄邊界，** 跨任意層目錄）。"""
    norm_rel = rel_posix.strip().lstrip("/")
    norm_pat = pattern.strip().lstrip("/")
    if not norm_rel or not norm_pat:
        return False
    if norm_pat == "**":
        return True
    if not _has_glob_meta(norm_pat) and "//" not in norm_rel and "/." not in norm_rel and not norm_rel.endswith("/"):
        return norm_rel == norm_pat
    parts = _split_posix_parts(norm_rel)
    pat_parts = _split_posix_parts(norm_pat)
    if not parts or not pat_parts:
        return False
    if "**" not in pat_parts:
        if len(parts) != len(pat_parts):
            return False
        for seg, pat_seg in zip(parts, pat_parts):
            if seg != pat_seg and not fnmatch.fnmatchcase(seg, pat_seg):
                return False
        return True
    return _match_parts_glob(parts, pat_parts)


def _match_parts_glob(parts: tuple[str, ...], pat_parts: tuple[str, ...]) -> bool:
    """以迭代式 DP 比對含 ** 區段之 POSIX 路徑切分。"""
    p_len = len(parts)
    q_len = len(pat_parts)
    dp: list[bool] = [False] * (q_len + 1)
    dp[0] = True
    for j in range(1, q_len + 1):
        if pat_parts[j - 1] == "**":
            dp[j] = dp[j - 1]
    for i in range(1, p_len + 1):
        new_dp: list[bool] = [False] * (q_len + 1)
        for j in range(1, q_len + 1):
            if pat_parts[j - 1] == "**":
                new_dp[j] = new_dp[j - 1] or dp[j]
            elif fnmatch.fnmatchcase(parts[i - 1], pat_parts[j - 1]):
                new_dp[j] = dp[j - 1]
        dp = new_dp
    return dp[q_len]


@dataclass(frozen=True, slots=True)
class CompiledExcludePatterns:
    """預編譯排除樣式集，將單段精確名與 *.ext 轉為 O(1)/純字串快路徑並保留跨平台一致之 POSIX fnmatchcase 語意。"""

    exact_any: frozenset[str]
    exact_dir: frozenset[str]
    suffix_any: tuple[str, ...]
    suffix_dir: tuple[str, ...]
    seg_any_globs: tuple[str, ...]
    seg_dir_globs: tuple[str, ...]
    dir_prefixes: tuple[str, ...]
    path_globs: tuple[str, ...]

    def matches(self, rel_posix: str) -> bool:
        """檢查相對 POSIX 路徑是否命中已編譯之任一排除樣式。"""
        is_dir_path = rel_posix.endswith("/")
        for prefix in self.dir_prefixes:
            if rel_posix.startswith(prefix):
                return True
        if self.path_globs:
            for p_glob in self.path_globs:
                if fnmatch.fnmatchcase(rel_posix, p_glob):
                    return True
        parts = _split_posix_parts(rel_posix)
        if not parts:
            return False
        exact_any = self.exact_any
        suffix_any = self.suffix_any
        seg_any_globs = self.seg_any_globs
        for seg in parts:
            if seg in exact_any:
                return True
            if suffix_any and seg.endswith(suffix_any):
                return True
            if seg_any_globs:
                for g in seg_any_globs:
                    if fnmatch.fnmatchcase(seg, g):
                        return True
        dir_segs = parts if is_dir_path else parts[:-1]
        if dir_segs and (self.exact_dir or self.suffix_dir or self.seg_dir_globs):
            exact_dir = self.exact_dir
            suffix_dir = self.suffix_dir
            seg_dir_globs = self.seg_dir_globs
            for seg in dir_segs:
                if seg in exact_dir:
                    return True
                if suffix_dir and seg.endswith(suffix_dir):
                    return True
                if seg_dir_globs:
                    for g in seg_dir_globs:
                        if fnmatch.fnmatchcase(seg, g):
                            return True
        return False


def compile_exclude_patterns(patterns: Sequence[str]) -> CompiledExcludePatterns:
    """將忽略樣式清單預編譯為 CompiledExcludePatterns 供目錄走訪高速複用。"""
    exact_any: set[str] = set()
    exact_dir: set[str] = set()
    suffix_any: list[str] = []
    suffix_dir: list[str] = []
    seg_any_globs: list[str] = []
    seg_dir_globs: list[str] = []
    dir_prefixes: list[str] = []
    path_globs: list[str] = []
    for pat in patterns:
        dir_only = pat.endswith("/")
        clean = pat.rstrip("/").lstrip("/")
        if not clean:
            continue
        if "/" in clean:
            if dir_only:
                if _has_glob_meta(clean):
                    path_globs.append(f"{clean}/*")
                else:
                    dir_prefixes.append(f"{clean}/")
            else:
                path_globs.append(clean)
            continue
        if not _has_glob_meta(clean):
            if dir_only:
                exact_dir.add(clean)
            else:
                exact_any.add(clean)
            continue
        if clean.startswith("*") and len(clean) > 1 and not _has_glob_meta(clean[1:]):
            suf = clean[1:]
            if dir_only:
                suffix_dir.append(suf)
            else:
                suffix_any.append(suf)
            continue
        if dir_only:
            seg_dir_globs.append(clean)
        else:
            seg_any_globs.append(clean)
    return CompiledExcludePatterns(
        exact_any=frozenset(exact_any),
        exact_dir=frozenset(exact_dir),
        suffix_any=tuple(suffix_any),
        suffix_dir=tuple(suffix_dir),
        seg_any_globs=tuple(seg_any_globs),
        seg_dir_globs=tuple(seg_dir_globs),
        dir_prefixes=tuple(dir_prefixes),
        path_globs=tuple(path_globs),
    )


def normalize_pep503_token(raw_token: str) -> Optional[str]:
    """將單一 PEP 503 套件或 extra 名稱正規化為小寫連字號形式；非法時回傳 None。"""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_token):
        return None
    cleaned = raw_token.strip()
    if not cleaned:
        return None
    collapsed = PEP503_SEP_RE.sub("-", cleaned).lower()
    if PEP503_NAME_RE.fullmatch(collapsed) is None:
        return None
    return collapsed


def parse_pip_key_and_extras(raw_key: str) -> tuple[str, frozenset[str]]:
    """將 pip 套件鍵拆分為正規化主名與 extras 集合（供沙盒環境指紋計算使用）。"""
    cleaned = raw_key.strip()
    if not (cleaned.endswith("]") and cleaned.count("[") == 1 and cleaned.count("]") == 1):
        return (PEP503_SEP_RE.sub("-", cleaned).lower(), frozenset())
    base_part, extras_part = cleaned[:-1].split("[", 1)
    extras = frozenset(PEP503_SEP_RE.sub("-", e.strip()).lower() for e in extras_part.split(",") if e.strip())
    return (PEP503_SEP_RE.sub("-", base_part.strip()).lower(), extras)


def thaw_json_value(value: object) -> object:
    """將唯讀 MappingProxyType / tuple 容器遞迴轉回標準 JSON 可序列化 dict / list。"""
    if isinstance(value, Mapping):
        return {str(k): thaw_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw_json_value(item) for item in value]
    return value


def parse_pip_clauses(raw_ver: str) -> tuple[str, ...]:
    """將 PEP 440 約束字串拆解並排序為正規化子句元組。"""
    trimmed = raw_ver.strip()
    if not trimmed or trimmed == "*":
        return ()
    out: set[str] = set()
    for seg in trimmed.split(","):
        compact = PEP440_OP_SPACE_RE.sub(r"\1", seg.strip())
        if compact and compact not in ("*", "==*"):
            out.add(compact)
    return tuple(sorted(out))
