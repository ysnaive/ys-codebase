"""職責：無連結嚴格探測宿主 yscb.config.json 之 installed_modules 白名單與組態 stat 指紋。
信任：僅依賴 foundation 與 filesystem.fs 輕量原語，零重型 matrix/vfs 匯入。
並發與 I/O：唯讀 stat/open；拒絕符號連結與 .. 穿越。
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import stat
from typing import Optional

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.foundation import (
    HostPath,
    ModuleId,
    YscbError,
    strict_parse_json_object,
)
from core.metadata.config.manifest import CORE_MODULE_ID

_CFG_HOST_PROBE_MAX_DEPTH = 64


def resolve_nonsymlink_path(
    base_dir: Path,
    raw_value: object,
    *,
    forbid_dotdot_relative: bool = False,
) -> Optional[HostPath]:
    """入 base_dir 與原始路徑字串 -> 攔截空值、NUL、UNC、半限定路徑與 symlink（可選禁相對 ..） -> 回 HostPath 或 None。"""
    if type(raw_value) is not str or not raw_value.strip():
        return None
    trimmed = raw_value.strip()
    if "\x00" in trimmed or trimmed.startswith(("\\\\", "//")):
        return None
    cand = Path(trimmed)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        return None
    if cand.is_absolute():
        if ".." in cand.parts or has_symlink_raw_path(str(cand)) or is_symlink_or_reparse(str(cand)):
            return None
        try:
            return HostPath(cand)
        except (OSError, ValueError):
            return None
    if forbid_dotdot_relative:
        norm_rel = trimmed.replace("\\", "/")
        if ".." in norm_rel.split("/"):
            return None
        raw_segs = [seg for seg in norm_rel.split("/") if seg and seg != "."]
        if not raw_segs:
            try:
                return HostPath(base_dir)
            except (OSError, ValueError):
                return None
        cand_raw = base_dir.joinpath(*raw_segs)
    else:
        cand_raw = base_dir / cand
    if has_symlink_raw_path(str(cand_raw)) or is_symlink_or_reparse(str(cand_raw)):
        return None
    try:
        return HostPath(cand_raw)
    except (OSError, ValueError):
        return None


def collect_ancestor_dirs_nonsymlink(
    start_dir: HostPath,
    *,
    preferred_first: Optional[HostPath] = None,
    max_levels: int = _CFG_HOST_PROBE_MAX_DEPTH,
) -> tuple[Path, ...]:
    """入 start_dir 與可選優先目錄 -> 無符號連結向上巡訪最多 max_levels 層祖先目錄（唯讀） -> 回傳去重 Path 元組。"""
    cands: list[Path] = []
    if preferred_first is not None:
        cands.append(preferred_first.path)
    cur_p = start_dir.path
    for _ in range(max_levels):
        raw_cur = str(cur_p)
        if has_symlink_raw_path(raw_cur) or is_symlink_or_reparse(raw_cur):
            break
        if cur_p not in cands:
            cands.append(cur_p)
        if cur_p.parent == cur_p:
            break
        cur_p = cur_p.parent
    return tuple(cands)


def _resolve_declared_yscb_root(host_hp: HostPath, raw_yr: object) -> Optional[HostPath]:
    """入 host_hp 與 yscb_root 原始值 -> 防穿越/防符號連結正規化 -> 回 HostPath 或 None。"""
    return resolve_nonsymlink_path(host_hp.path, raw_yr, forbid_dotdot_relative=True)


def extract_registered_module_ids_strict(
    host_hp: HostPath,
    expected_yscb_root: HostPath,
) -> Optional[frozenset[ModuleId]]:
    """入 host_hp 與預期 yscb_root -> 驗根相符並擷取 installed_modules 集合 -> 回 frozenset[ModuleId] 或 None。"""
    cfg_hp = try_resolve_contained_subpath(host_hp, "yscb.config.json")
    if cfg_hp is None or is_symlink_or_reparse(str(cfg_hp)) or not os.path.isfile(str(cfg_hp)):
        return None
    try:
        raw_b = read_nofollow_regular_bytes(str(cfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
        if raw_b is None:
            return frozenset({CORE_MODULE_ID})
        doc = strict_parse_json_object(raw_b.decode("utf-8"))
        lcfg_hp = try_resolve_contained_subpath(host_hp, "yscb.config.local.json")
        ldoc: Optional[Mapping[str, object]] = None
        if lcfg_hp is not None:
            if is_symlink_or_reparse(str(lcfg_hp)):
                return frozenset({CORE_MODULE_ID})
            if os.path.lexists(str(lcfg_hp)):
                lraw_b = read_nofollow_regular_bytes(str(lcfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
                if lraw_b is None:
                    return frozenset({CORE_MODULE_ID})
                ldoc = strict_parse_json_object(lraw_b.decode("utf-8"))
        raw_yr = (
            ldoc.get("yscb_root")
            if (ldoc is not None and "yscb_root" in ldoc and ldoc.get("yscb_root") is not None)
            else doc.get("yscb_root", ".yscb")
        )
        resolved = _resolve_declared_yscb_root(host_hp, raw_yr)
        if resolved is None:
            return frozenset({CORE_MODULE_ID})
        if resolved != expected_yscb_root:
            return None
        raw_im = doc.get("installed_modules")
        if not isinstance(raw_im, Mapping):
            return frozenset({CORE_MODULE_ID})
        mids: set[ModuleId] = {CORE_MODULE_ID}
        for k, v in raw_im.items():
            if type(k) is str and isinstance(v, Mapping):
                try:
                    mids.add(ModuleId(k))
                except ValueError:
                    pass
        return frozenset(mids)
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return frozenset({CORE_MODULE_ID})


def discover_installed_modules_with_fingerprint(
    yscb_root: HostPath,
    *,
    host_dir: Optional[HostPath] = None,
) -> tuple[Optional[frozenset[ModuleId]], Optional[list[int]]]:
    """入 yscb_root 與選配 host_dir -> 向上掃描宿主 yscb.config.json 取已安裝模組與 stat 指紋 -> 回 (集合?, 指紋?)。"""
    cands = collect_ancestor_dirs_nonsymlink(yscb_root, preferred_first=host_dir)
    for cand_p in cands:
        if has_symlink_raw_path(str(cand_p)) or is_symlink_or_reparse(str(cand_p)):
            continue
        cand_hp = HostPath(cand_p)
        cfg_hp = try_resolve_contained_subpath(cand_hp, "yscb.config.json")
        if cfg_hp is None or is_symlink_or_reparse(str(cfg_hp)):
            continue
        try:
            st = os.lstat(str(cfg_hp))
        except OSError:
            st = None
        if st is None or not stat.S_ISREG(st.st_mode):
            continue
        is_direct_host = (
            (host_dir is not None and cand_p == host_dir.path)
            or cand_p == yscb_root.path
            or (yscb_root.path.name == ".yscb" and cand_p == yscb_root.path.parent)
        )
        lcfg_hp = try_resolve_contained_subpath(cand_hp, "yscb.config.local.json")
        lst: Optional[os.stat_result] = None
        l_is_symlink = False
        if lcfg_hp is not None and os.path.lexists(str(lcfg_hp)):
            if is_symlink_or_reparse(str(lcfg_hp)):
                l_is_symlink = True
            else:
                try:
                    cand_lst = os.lstat(str(lcfg_hp))
                    if stat.S_ISREG(cand_lst.st_mode):
                        lst = cand_lst
                except OSError:
                    lst = None
        extracted = extract_registered_module_ids_strict(cand_hp, yscb_root)
        fp_vals = [
            int(st.st_mtime_ns),
            int(st.st_size),
            -2 if l_is_symlink else (int(lst.st_mtime_ns) if lst is not None else -1),
            -2 if l_is_symlink else (int(lst.st_size) if lst is not None else -1),
        ]
        if extracted is not None:
            return (extracted, fp_vals)
        if is_direct_host:
            return (frozenset({CORE_MODULE_ID}), fp_vals)
    return (None, None)


__all__ = (
    "collect_ancestor_dirs_nonsymlink",
    "discover_installed_modules_with_fingerprint",
    "extract_registered_module_ids_strict",
    "resolve_nonsymlink_path",
)
