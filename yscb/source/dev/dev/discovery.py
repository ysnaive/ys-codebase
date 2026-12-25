"""Dev 2.0 共用模組探索與 POSIX 路徑樣式匹配工具（純 ScopedVfs 與純標準庫）。

職責邊界：提供 module.source:// 模組清單探索、.yscbignore 解析與跨平台 POSIX glob 匹配，
供 dev build 與 dev check 共用，杜絕重複實作。
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import re
import sys
from typing import Final, Optional, Sequence

from core.surface.sdk import TaskContext

_IS_WIN: Final[bool] = sys.platform == "win32"
VENV_GROUP_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
PEP503_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_.]+")
PEP503_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
PEP440_OP_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"^(===|~=|==|!=|<=|>=|<|>)\s+")
PEP440_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(r"^(?:===|~=|==|!=|<=|>=|<|>)[0-9A-Za-z][0-9A-Za-z.*+!_-]*$")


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
    """預編譯排除樣式集，將單段精確名與 *.ext 轉為 O(1)/純字串快路徑並保留 100% fnmatch 語意。"""

    exact_any: frozenset[str]
    exact_dir: frozenset[str]
    suffix_any: tuple[str, ...]
    suffix_dir: tuple[str, ...]
    seg_any_globs: tuple[str, ...]
    seg_dir_globs: tuple[str, ...]
    dir_prefixes: tuple[tuple[str, str], ...]
    path_globs: tuple[str, ...]

    def matches(self, rel_posix: str) -> bool:
        """檢查相對 POSIX 路徑是否命中已編譯之任一排除樣式。"""
        is_dir_path = rel_posix.endswith("/")
        for clean, prefix in self.dir_prefixes:
            if rel_posix.startswith(prefix) or (is_dir_path and rel_posix == clean):
                return True
        if self.path_globs:
            for p_glob in self.path_globs:
                if fnmatch.fnmatch(rel_posix, p_glob):
                    return True
        parts = _split_posix_parts(rel_posix)
        if not parts:
            return False
        exact_any = self.exact_any
        suffix_any = self.suffix_any
        seg_any_globs = self.seg_any_globs
        for seg in parts:
            cmp_seg = seg.lower() if _IS_WIN else seg
            if cmp_seg in exact_any:
                return True
            if suffix_any and cmp_seg.endswith(suffix_any):
                return True
            if seg_any_globs:
                for g in seg_any_globs:
                    if fnmatch.fnmatch(seg, g):
                        return True
        dir_segs = parts if is_dir_path else parts[:-1]
        if dir_segs and (self.exact_dir or self.suffix_dir or self.seg_dir_globs):
            exact_dir = self.exact_dir
            suffix_dir = self.suffix_dir
            seg_dir_globs = self.seg_dir_globs
            for seg in dir_segs:
                cmp_seg = seg.lower() if _IS_WIN else seg
                if cmp_seg in exact_dir:
                    return True
                if suffix_dir and cmp_seg.endswith(suffix_dir):
                    return True
                if seg_dir_globs:
                    for g in seg_dir_globs:
                        if fnmatch.fnmatch(seg, g):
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
    dir_prefixes: list[tuple[str, str]] = []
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
                    dir_prefixes.append((clean, f"{clean}/"))
            else:
                path_globs.append(clean)
            continue
        if not _has_glob_meta(clean):
            tok = clean.lower() if _IS_WIN else clean
            if dir_only:
                exact_dir.add(tok)
            else:
                exact_any.add(tok)
            continue
        if clean.startswith("*") and len(clean) > 1 and not _has_glob_meta(clean[1:]):
            suf = clean[1:].lower() if _IS_WIN else clean[1:]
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
    if "[" not in cleaned and "]" not in cleaned:
        return (PEP503_SEP_RE.sub("-", cleaned).lower(), frozenset())
    base_part, extras_part = cleaned[:-1].split("[", 1)
    extras = frozenset(PEP503_SEP_RE.sub("-", e.strip()).lower() for e in extras_part.split(",") if e.strip())
    return (PEP503_SEP_RE.sub("-", base_part.strip()).lower(), extras)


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
