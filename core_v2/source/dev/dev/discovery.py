"""Dev 2.0 共用模組探索與 POSIX 路徑樣式匹配工具（純 ScopedVfs 與純標準庫）。

職責邊界：提供 module.source:// 模組清單探索、.yscbignore 解析與跨平台 POSIX glob 匹配，
供 dev build 與 dev check 共用，杜絕重複實作。
"""

from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath
from typing import Sequence

from core.surface.sdk import TaskContext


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
    parts = PurePosixPath(norm_rel).parts
    pat_parts = PurePosixPath(norm_pat).parts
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


def is_excluded_rel_path(rel_posix: str, patterns: Sequence[str]) -> bool:
    """檢查相對 POSIX 路徑是否命中任一排除樣式（支援目錄段與副檔名通配）。"""
    pure = PurePosixPath(rel_posix)
    parts = pure.parts
    for pat in patterns:
        dir_only = pat.endswith("/")
        clean = pat.rstrip("/").lstrip("/")
        if not clean:
            continue
        if "/" in clean:
            if dir_only:
                if rel_posix == clean or rel_posix.startswith(clean + "/"):
                    return True
            elif fnmatch.fnmatch(rel_posix, clean):
                return True
        else:
            check_parts = parts[:-1] if dir_only else parts
            if any(fnmatch.fnmatch(seg, clean) for seg in check_parts):
                return True
    return False
