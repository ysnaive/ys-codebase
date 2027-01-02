"""邏輯檔案空間目錄樹剪枝探索、快速匹配、規則解釋與反向路徑解析引擎。

職責邊界：
- 負責：無符號連結目錄走訪（`_walk_own_entries`）、遞迴檔案集求值、單點高速匹配（`_matches_space_fast_recursive`）、診斷解釋（`_explain_space_match_recursive`）、反向候選解析（`_resolve_candidates_in_space`）與受監看閉包收集。
- 不負責：四層編譯（歸屬 `compiler.py`）、SQLite 持久化（歸屬 `persistence.py`）與 `SpaceRegistry` 狀態門面（歸屬 `registry.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat
from typing import Mapping, Optional, Sequence

from core.filesystem.fs import IGNORED_FS_PREFIXES, is_atomic_staging_filename, is_symlink_or_reparse
from core.filesystem.space.compiler import (
    SpcRawFileRecord,
    SpcScanFileEntry,
    SpcWalkEntry,
    _SpcCompiledSpace,
    _SpcRegistrySnapshot,
)
from core.filesystem.space.control_plane import (
    SpcControlPlaneRoots,
    SpcFastControlRoots,
    SpcPathPrefix,
    spc_fast_is_control_plane_reserved,
    spc_is_control_plane_reserved_path,
    spc_rel_posix_from_prefix,
)
from core.filesystem.space.rules import (
    SpaceMatchExplain,
    SpcCandidateCoords,
    SpcLeafRuleView,
    SpcRuleItem,
    spc_build_candidate_coords,
    spc_compute_rel_str,
)
from core.foundation.observability import CancellationToken
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    SemanticUri,
    SpaceId,
    SpacePath,
    is_stat_symlink_or_reparse,
    is_valid_relative_segment,
    make_trusted_host_path,
    make_trusted_space_path,
)


def _has_intervening_symlink(
    cand_path: Path,
    base_path: Path,
    *,
    rel_str: Optional[str] = None,
) -> bool:
    """接收候選與基準 Path -> 沿相對區段逐層執行無鎖 OS lstat 偵測 symlink/reparse -> 含連結或非子路徑回傳 True，純實體目錄回傳 False。"""
    base_str = str(base_path)
    if is_symlink_or_reparse(base_str):
        return True
    if not IS_WINDOWS and rel_str is not None:
        if not rel_str:
            return False
        cur_str = "" if base_str == "/" else base_str
        for seg in rel_str.split("/"):
            if not seg:
                continue
            cur_str = f"{cur_str}/{seg}"
            if is_symlink_or_reparse(cur_str):
                return True
        return False
    if cand_path == base_path:
        return False
    try:
        rel_parts = cand_path.relative_to(base_path).parts
    except ValueError:
        return True
    cur = base_path
    for seg in rel_parts:
        cur = cur / seg
        if is_symlink_or_reparse(str(cur)):
            return True
    return False


def _has_ignored_space_segments(
    cand_path: Path,
    base_path: Path,
    *,
    is_dir: bool,
    rel_str: Optional[str] = None,
) -> bool:
    """接收候選與基準 Path 及 is_dir -> 純記憶體拆解相對區段檢查 IGNORED_FS_PREFIXES 或末端暫存檔，無鎖無 I/O -> 命中回傳 True，否則 False。"""
    if rel_str is not None:
        if not rel_str:
            if not is_dir:
                name = cand_path.name
                return name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(name)
            return False
        rel_parts = tuple(s for s in rel_str.split("/") if s)
    else:
        try:
            rel_parts = cand_path.relative_to(base_path).parts
        except ValueError:
            return False
    if not rel_parts:
        if not is_dir:
            return cand_path.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(cand_path.name)
        return False
    for seg in rel_parts:
        if seg.startswith(IGNORED_FS_PREFIXES):
            return True
    if not is_dir and is_atomic_staging_filename(rel_parts[-1]):
        return True
    return False


def _probe_target_lstat_kind(target_hp: HostPath) -> tuple[bool, bool, bool]:
    """以單次 os.lstat 同時判定 (is_symlink_or_reparse, is_dir, is_non_regular_file)。"""
    try:
        st = os.lstat(str(target_hp))
    except OSError:
        return (False, False, False)
    if is_stat_symlink_or_reparse(st):
        return (True, False, False)
    is_d = stat.S_ISDIR(st.st_mode)
    is_nonreg = (not is_d) and (not stat.S_ISREG(st.st_mode))
    return (False, is_d, is_nonreg)


def spc_compute_space_rel_path(
    file_abs: HostPath,
    entry_abs: HostPath,
    entry_uri: SemanticUri,
    proj_root: Optional[HostPath],
) -> Optional[SpacePath]:
    """接收檔案與入口 HostPath、入口 URI 與 proj_root -> 優先算專案根相對路徑，否則冠入口名或 scheme 前綴轉 SpacePath，無 I/O -> 回傳 SpacePath 或 None。"""
    if proj_root is not None:
        rel_proj = spc_compute_rel_str(file_abs.path, proj_root.path)
        if rel_proj:
            try:
                return SpacePath.parse(rel_proj)
            except ValueError:
                pass
    rel_ent = spc_compute_rel_str(file_abs.path, entry_abs.path)
    if rel_ent == "":
        try:
            return SpacePath.parse(file_abs.path.name)
        except ValueError:
            return None
    if rel_ent:
        prefix = entry_abs.path.name
        if not is_valid_relative_segment(prefix):
            prefix = entry_uri.scheme.replace(".", "_")
        cand_rel = f"{prefix}/{rel_ent}" if is_valid_relative_segment(prefix) else rel_ent
        try:
            return SpacePath.parse(cand_rel)
        except ValueError:
            return None
    return None


def _select_deepest_entry_pair(
    cand_path: Path,
    default_pair: tuple[SemanticUri, HostPath],
    all_pairs: Sequence[tuple[SemanticUri, HostPath]],
) -> tuple[SemanticUri, HostPath]:
    """接收候選 Path、預設配對與有效入口序列 -> 純記憶體依 HostPath 區段深度掃描涵蓋目標之入口，無鎖無 I/O -> 回傳最深 (SemanticUri, HostPath)。"""
    if len(all_pairs) <= 1:
        return default_pair
    best = default_pair
    best_depth = len(default_pair[1].path.parts)
    for cand_uri, cand_hp in all_pairs:
        cand_depth = len(cand_hp.path.parts)
        if cand_depth <= best_depth:
            continue
        if spc_compute_rel_str(cand_path, cand_hp.path) is not None:
            best = (cand_uri, cand_hp)
            best_depth = cand_depth
    return best


def _matches_preset_space_fast(preset_comp: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """接收編譯 preset 空間與座標 SpcCandidateCoords -> 純記憶體依 exclude、遞迴 negated_presets、include 快篩，無鎖無 I/O -> 回傳匹配 bool。"""
    if preset_comp.compiled_exclude.matches_fast(coords):
        return False
    if any(_matches_preset_space_fast(sub_neg, coords) for sub_neg in preset_comp.negated_presets):
        return False
    return preset_comp.compiled_include.matches_fast(coords)


def _find_preset_space_match(preset_comp: _SpcCompiledSpace, coords: SpcCandidateCoords) -> Optional[SpcRuleItem]:
    """接收編譯 preset 空間與座標 SpcCandidateCoords -> 純記憶體排除 exclude 與遞迴反向 preset 後找首條 include，無鎖無 I/O -> 回傳 SpcRuleItem 或 None。"""
    if preset_comp.compiled_exclude.find_match(coords) is not None:
        return None
    if any(_find_preset_space_match(sub_neg, coords) is not None for sub_neg in preset_comp.negated_presets):
        return None
    return preset_comp.compiled_include.find_match(coords)


def _preset_has_potential_descendant_exemption(
    preset_comp: _SpcCompiledSpace,
    dir_coords: SpcCandidateCoords,
) -> bool:
    """接收反向 preset 空間與目錄座標 dir_coords -> 純記憶體檢查其 exclude 或次層反向 preset include 可否豁免子孫，無 I/O -> 回傳 bool 防誤剪枝。"""
    if preset_comp.compiled_exclude.has_potential_descendant_match(dir_coords):
        return True
    for sub_neg in preset_comp.negated_presets:
        if (
            sub_neg.compiled_include.matches_fast(dir_coords)
            or sub_neg.compiled_include.has_potential_descendant_match(dir_coords)
        ):
            return True
    return False


def _fast_build_candidate_coords(
    cand_posix: str,
    cand_norm: str,
    cand_name: str,
    entry_pfx: SpcPathPrefix,
    proj_pfx: Optional[SpcPathPrefix],
    *,
    is_dir: bool,
) -> SpcCandidateCoords:
    """以預計算前綴建構 SpcCandidateCoords（等價 spc_build_candidate_coords，零 Path.relative_to()），無 I/O -> 回傳 SpcCandidateCoords。"""
    norm_abs = cand_norm.rstrip("/")
    proj_rel_raw = spc_rel_posix_from_prefix(cand_posix, cand_norm, proj_pfx) if proj_pfx is not None else None
    if proj_rel_raw is None:
        proj_rel: Optional[str] = None
    elif IS_WINDOWS:
        proj_rel = os.path.normcase(proj_rel_raw).replace("\\", "/")
    else:
        proj_rel = proj_rel_raw.replace("\\", "/")

    ent_rel_raw = spc_rel_posix_from_prefix(cand_posix, cand_norm, entry_pfx)
    norm_fname = os.path.normcase(cand_name) if IS_WINDOWS else cand_name
    if ent_rel_raw is None:
        ent_rel = ""
    elif ent_rel_raw == "" and not is_dir:
        ent_rel = norm_fname
    elif IS_WINDOWS:
        ent_rel = os.path.normcase(ent_rel_raw).replace("\\", "/")
    else:
        ent_rel = ent_rel_raw.replace("\\", "/")

    if ent_rel == proj_rel:
        if ent_rel:
            raw_parts = [s for s in ent_rel.split("/") if s]
            dir_segs = raw_parts if is_dir else raw_parts[:-1]
        else:
            dir_segs = []
    else:
        dir_segs = []
        for rel_src in (ent_rel, proj_rel):
            if not rel_src:
                continue
            raw_parts = [s for s in rel_src.split("/") if s]
            anc_parts = raw_parts if is_dir else raw_parts[:-1]
            for seg in anc_parts:
                if seg not in dir_segs:
                    dir_segs.append(seg)
    parts = tuple(dir_segs) if is_dir else ((*dir_segs, norm_fname) if norm_fname else tuple(dir_segs))

    is_proj_anc = False
    if is_dir and proj_pfx is not None and proj_rel_raw is None:
        dir_cmp_pfx = cand_norm if cand_norm.endswith("/") else f"{cand_norm}/"
        is_proj_anc = proj_pfx.norm_exact != cand_norm and proj_pfx.norm_exact.startswith(dir_cmp_pfx)
    return SpcCandidateCoords(
        norm_abs=norm_abs,
        project_rel=proj_rel,
        entry_rel=ent_rel,
        parts=parts,
        is_dir=is_dir,
        is_project_ancestor=is_proj_anc,
    )


def _compute_space_rel_path_fast(
    file_posix: str,
    file_norm: str,
    file_name: str,
    entry: SpcWalkEntry,
    proj_pfx: Optional[SpcPathPrefix],
) -> Optional[SpacePath]:
    """純字串前綴計算 SpacePath（等價 _compute_space_rel_path，零 Path.relative_to()），無 I/O -> 回傳 SpacePath 或 None。"""
    if proj_pfx is not None:
        rel_proj = spc_rel_posix_from_prefix(file_posix, file_norm, proj_pfx)
        if rel_proj:
            try:
                return SpacePath.parse(rel_proj)
            except ValueError:
                pass
    rel_ent = spc_rel_posix_from_prefix(file_posix, file_norm, entry.prefix)
    if rel_ent == "":
        try:
            return SpacePath.parse(file_name)
        except ValueError:
            return None
    if rel_ent:
        prefix = entry.name
        if not is_valid_relative_segment(prefix):
            prefix = entry.uri.scheme.replace(".", "_")
        cand_rel = f"{prefix}/{rel_ent}" if is_valid_relative_segment(prefix) else rel_ent
        try:
            return SpacePath.parse(cand_rel)
        except ValueError:
            return None
    return None


def _select_deepest_walk_entry(
    cand_posix: str,
    cand_norm: str,
    default_entry: SpcWalkEntry,
    all_entries: Sequence[SpcWalkEntry],
) -> SpcWalkEntry:
    """純字串前綴挑選涵蓋候選路徑之最深 SpcWalkEntry，無 I/O -> 回傳最深 SpcWalkEntry。"""
    best = default_entry
    best_depth = default_entry.prefix.depth
    for cand in all_entries:
        if cand.prefix.depth <= best_depth:
            continue
        if spc_rel_posix_from_prefix(cand_posix, cand_norm, cand.prefix) is not None:
            best = cand
            best_depth = cand.prefix.depth
    return best


def _is_dir_pruned_coords(compiled: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """依已建構目錄座標判定是否命中 exclude 或無豁免 negated_presets，無 I/O -> 回傳剪枝 bool。"""
    if compiled.compiled_exclude.matches_fast(coords):
        return True
    for neg_preset in compiled.negated_presets:
        if _matches_preset_space_fast(neg_preset, coords) and not _preset_has_potential_descendant_exemption(
            neg_preset, coords
        ):
            return True
    return False


def _is_file_matched_coords(compiled: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """依已建構檔案座標判定自身規則 exclude -> negated_presets -> include，無 I/O -> 回傳匹配 bool。"""
    if compiled.compiled_exclude.matches_fast(coords):
        return False
    for neg_preset in compiled.negated_presets:
        if _matches_preset_space_fast(neg_preset, coords):
            return False
    return compiled.compiled_include.matches_fast(coords)


def spc_is_dir_pruned_for_space(
    compiled: _SpcCompiledSpace,
    dir_abs: HostPath,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
) -> bool:
    """接收編譯空間、目錄與入口 HostPath 及 proj_root -> 建構目錄座標判定是否命中 exclude 或無豁免 negated_presets，無 I/O -> 回傳剪枝 bool。"""
    coords = spc_build_candidate_coords(dir_abs, entry_abs, proj_root, is_dir=True)
    return _is_dir_pruned_coords(compiled, coords)


def _is_file_matched_in_own_space(
    compiled: _SpcCompiledSpace,
    file_abs: HostPath,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
) -> bool:
    """接收編譯空間、檔案與入口 HostPath 及 proj_root -> 純記憶體依 exclude -> negated_presets -> include 判定自身規則，無 I/O -> 回傳匹配 bool。"""
    coords = spc_build_candidate_coords(file_abs, entry_abs, proj_root, is_dir=False)
    return _is_file_matched_coords(compiled, coords)


def _explain_file_in_own_entry(
    compiled: _SpcCompiledSpace,
    target_abs: HostPath,
    entry_uri: SemanticUri,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
    *,
    is_dir: bool,
) -> SpaceMatchExplain:
    """接收編譯空間、目標與入口座標及 is_dir -> 純記憶體依 exclude、negated_presets、include 找首條決定規則，無 I/O -> 回傳 SpaceMatchExplain。"""
    coords = spc_build_candidate_coords(target_abs, entry_abs, proj_root, is_dir=is_dir)
    exc_hit = compiled.compiled_exclude.find_match(coords)
    if exc_hit is not None:
        return SpaceMatchExplain(
            space_id=compiled.spec.space_id,
            matched=False,
            matched_entry=entry_uri,
            matched_exclude=exc_hit.raw_pattern,
            source_space=exc_hit.source_space,
            reason="excluded",
        )
    for neg_preset in compiled.negated_presets:
        neg_inc_hit = _find_preset_space_match(neg_preset, coords)
        if neg_inc_hit is not None:
            return SpaceMatchExplain(
                space_id=compiled.spec.space_id,
                matched=False,
                matched_entry=entry_uri,
                matched_exclude=neg_inc_hit.raw_pattern,
                source_space=neg_preset.spec.space_id,
                reason="excluded_by_preset",
            )
    inc_hit = compiled.compiled_include.find_match(coords)
    if inc_hit is not None:
        return SpaceMatchExplain(
            space_id=compiled.spec.space_id,
            matched=True,
            matched_entry=entry_uri,
            matched_include=inc_hit.raw_pattern,
            source_space=inc_hit.source_space,
            reason="included",
        )
    return SpaceMatchExplain(
        space_id=compiled.spec.space_id,
        matched=False,
        matched_entry=entry_uri,
        reason="not_matching_include",
    )


def _verify_walked_ancestor_relation(
    walk_ent_hp: HostPath,
    walk_ent_pfx: SpcPathPrefix,
    neg_ent_hp: HostPath,
    neg_ent_pfx: SpcPathPrefix,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
) -> tuple[bool, bool]:
    """驗證 neg_ent_hp 相對已走訪入口 walk_ent_hp 之無連結與無忽略段關係並快取，回傳 (no_symlink, no_ignored_seg)。"""
    if neg_ent_pfx.norm_exact == walk_ent_pfx.norm_exact:
        return (True, True)
    if spc_rel_posix_from_prefix(neg_ent_pfx.exact, neg_ent_pfx.norm_exact, walk_ent_pfx) is not None:
        return (True, True)
    key = (walk_ent_pfx.norm_exact, neg_ent_pfx.norm_exact)
    cached = anc_cache.get(key)
    if cached is not None:
        return cached
    if _has_intervening_symlink(walk_ent_hp.path, neg_ent_hp.path):
        res = (False, False)
    elif _has_ignored_space_segments(walk_ent_hp.path, neg_ent_hp.path, is_dir=True):
        res = (True, False)
    else:
        res = (True, True)
    anc_cache[key] = res
    return res


def _neg_space_covers_entire_dir(
    neg_comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    parent_owner: str,
    parent_excludes_git: bool,
    dir_posix: str,
    dir_norm: str,
    dir_name: str,
    fast_roots: SpcFastControlRoots,
    walk_ent: SpcWalkEntry,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
    coords_cache: dict[SpcPathPrefix, SpcCandidateCoords],
) -> bool:
    """保守判定 neg_comp 是否保證匹配 dir_posix 下全部後代常規檔（無子孫豁免且無控制面偏差），供目錄級剪枝使用 -> 回傳 bool。"""
    if neg_comp.neg_compose:
        return False
    neg_sid = neg_comp.spec.space_id
    cp_safe = True
    if neg_sid.owner != "core":
        dir_cmp_pfx = dir_norm if dir_norm.endswith("/") else f"{dir_norm}/"
        if fast_roots.proj is not None and (
            dir_norm == fast_roots.proj.norm_exact or fast_roots.proj.norm_exact.startswith(dir_cmp_pfx)
        ):
            cp_safe = False
        elif fast_roots.host is not None and (
            dir_norm == fast_roots.host.norm_exact or fast_roots.host.norm_exact.startswith(dir_cmp_pfx)
        ):
            cp_safe = False
        elif parent_owner == "core" and not parent_excludes_git:
            cp_safe = False
        elif fast_roots.yscb is not None:
            if (
                spc_rel_posix_from_prefix(dir_posix, dir_norm, fast_roots.yscb) is not None
                or fast_roots.yscb.norm_exact.startswith(dir_cmp_pfx)
            ):
                cp_safe = False

    if cp_safe:
        for res_ent in neg_comp.resolved_entries:
            ent_hp = res_ent.host_path
            ent_pfx = res_ent.prefix
            if ent_hp is None or ent_pfx is None:
                continue
            if spc_rel_posix_from_prefix(dir_posix, dir_norm, ent_pfx) is None:
                continue
            no_sym, no_ign = _verify_walked_ancestor_relation(
                walk_ent.host_path, walk_ent.prefix, ent_hp, ent_pfx, anc_cache
            )
            if not no_sym or not no_ign:
                continue
            dir_coords = coords_cache.get(ent_pfx)
            if dir_coords is None:
                dir_coords = _fast_build_candidate_coords(
                    dir_posix, dir_norm, dir_name, ent_pfx, fast_roots.proj, is_dir=True
                )
                coords_cache[ent_pfx] = dir_coords
            if neg_comp.compiled_exclude.matches_fast(dir_coords):
                continue
            if any(_matches_preset_space_fast(sub_neg, dir_coords) for sub_neg in neg_comp.negated_presets):
                continue
            if neg_comp.compiled_include.matches_fast(dir_coords) and not _preset_has_potential_descendant_exemption(
                neg_comp, dir_coords
            ):
                return True

    for pos_id in neg_comp.pos_compose:
        if neg_sid.owner not in ("", "core") and pos_id.owner != neg_sid.owner and not cp_safe:
            continue
        if _neg_space_covers_entire_dir(
            compiled_by_id[pos_id],
            compiled_by_id,
            parent_owner,
            parent_excludes_git,
            dir_posix,
            dir_norm,
            dir_name,
            fast_roots,
            walk_ent,
            anc_cache,
            coords_cache,
        ):
            return True
    return False


def _matches_space_fast_core(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_posix: str,
    target_norm: str,
    target_name: str,
    fast_roots: SpcFastControlRoots,
    *,
    is_dir: bool,
    target_abs: Optional[HostPath],
    walk_ent: Optional[SpcWalkEntry],
    anc_cache: Optional[dict[tuple[str, str], tuple[bool, bool]]],
    coords_cache: Optional[dict[SpcPathPrefix, SpcCandidateCoords]],
) -> bool:
    """統一高速遞迴空間匹配核心（支援已走訪零 lstat 路徑與單點遞迴路徑，無閉包配置）-> 回傳 bool。"""
    sid = comp.spec.space_id
    matched_pos = False
    cand_prefixes: list[SpcPathPrefix] = []
    for res_ent in comp.resolved_entries:
        ent_hp = res_ent.host_path
        ent_pfx = res_ent.prefix
        if ent_hp is None or ent_pfx is None:
            continue
        if spc_rel_posix_from_prefix(target_posix, target_norm, ent_pfx) is None:
            continue
        if walk_ent is not None and anc_cache is not None:
            no_sym, no_ign = _verify_walked_ancestor_relation(
                walk_ent.host_path, walk_ent.prefix, ent_hp, ent_pfx, anc_cache
            )
            if not no_sym:
                return False
            if not no_ign:
                continue
        elif target_abs is not None:
            if _has_intervening_symlink(target_abs.path, ent_hp.path):
                return False
            if _has_ignored_space_segments(target_abs.path, ent_hp.path, is_dir=is_dir):
                continue
        if sid.owner != "core" and spc_fast_is_control_plane_reserved(
            target_posix,
            target_norm,
            target_name,
            fast_roots,
            entry_under_yscb=res_ent.under_yscb,
            owner=sid.owner,
            is_readonly_space=(sid.name == "readonly"),
            allow_source_core_read=(sid.name not in ("readonly", "gitignore") and res_ent.uri.scheme == "module.source"),
        ):
            continue
        cand_prefixes.append(ent_pfx)

    if len(cand_prefixes) > 1:
        cand_prefixes.sort(key=lambda pfx: pfx.depth, reverse=True)
    for ent_pfx in cand_prefixes:
        coords = coords_cache.get(ent_pfx) if coords_cache is not None else None
        if coords is None:
            coords = _fast_build_candidate_coords(
                target_posix, target_norm, target_name, ent_pfx, fast_roots.proj, is_dir=is_dir
            )
            if coords_cache is not None:
                coords_cache[ent_pfx] = coords
        if comp.compiled_exclude.matches_fast(coords):
            continue
        if any(_matches_preset_space_fast(neg_p, coords) for neg_p in comp.negated_presets):
            continue
        if comp.compiled_include.matches_fast(coords):
            matched_pos = True
            break

    if not matched_pos:
        enforce_owner_compose = sid.owner not in ("", "core")
        target_under_yscb = bool(
            enforce_owner_compose
            and not is_dir
            and fast_roots.yscb is not None
            and spc_rel_posix_from_prefix(target_posix, target_norm, fast_roots.yscb) is not None
        )
        for pos_id in comp.pos_compose:
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and not is_dir
                and spc_fast_is_control_plane_reserved(
                    target_posix,
                    target_norm,
                    target_name,
                    fast_roots,
                    entry_under_yscb=target_under_yscb,
                    owner=sid.owner,
                    is_readonly_space=(sid.name == "readonly"),
                )
            ):
                continue
            if _matches_space_fast_core(
                compiled_by_id[pos_id],
                compiled_by_id,
                target_posix,
                target_norm,
                target_name,
                fast_roots,
                is_dir=is_dir,
                target_abs=target_abs,
                walk_ent=walk_ent,
                anc_cache=anc_cache,
                coords_cache=coords_cache,
            ):
                matched_pos = True
                break

    if not matched_pos:
        return False
    for neg_id in comp.neg_compose:
        if _matches_space_fast_core(
            compiled_by_id[neg_id],
            compiled_by_id,
            target_posix,
            target_norm,
            target_name,
            fast_roots,
            is_dir=is_dir,
            target_abs=target_abs,
            walk_ent=walk_ent,
            anc_cache=anc_cache,
            coords_cache=coords_cache,
        ):
            return False
    return True


def _matches_space_fast_walked(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_posix: str,
    target_norm: str,
    target_name: str,
    fast_roots: SpcFastControlRoots,
    walk_ent: SpcWalkEntry,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
    coords_cache: dict[SpcPathPrefix, SpcCandidateCoords],
) -> bool:
    """針對已由 _walk_own_entries 驗證之常規非連結檔執行零 lstat 與零 Path.relative_to() 遞迴空間匹配 -> 回傳 bool。"""
    return _matches_space_fast_core(
        comp,
        compiled_by_id,
        target_posix,
        target_norm,
        target_name,
        fast_roots,
        is_dir=False,
        target_abs=None,
        walk_ent=walk_ent,
        anc_cache=anc_cache,
        coords_cache=coords_cache,
    )


def _compute_dir_cp_fast_safe(
    cur_posix: str,
    cur_norm: str,
    fast_roots: SpcFastControlRoots,
    *,
    single_entry: bool = False,
) -> bool:
    """判定已通過控制面檢查之目錄是否可於子項以 d_name=='.git' 快篩；無 I/O -> 回傳 bool。"""
    cur_norm_slash = cur_norm if cur_norm.endswith("/") else f"{cur_norm}/"
    host_r = fast_roots.host
    if host_r is not None and (cur_norm == host_r.norm_exact or host_r.norm_exact.startswith(cur_norm_slash)):
        return False
    proj_r = fast_roots.proj
    if proj_r is not None and (cur_norm == proj_r.norm_exact or proj_r.norm_exact.startswith(cur_norm_slash)):
        return False
    yscb_r = fast_roots.yscb
    if yscb_r is not None:
        rel_yscb = spc_rel_posix_from_prefix(cur_posix, cur_norm, yscb_r)
        if rel_yscb is not None:
            if not single_entry or "/" not in rel_yscb:
                return False
            in_host_or_proj = (
                (host_r is not None and spc_rel_posix_from_prefix(cur_posix, cur_norm, host_r) is not None)
                or (proj_r is not None and spc_rel_posix_from_prefix(cur_posix, cur_norm, proj_r) is not None)
            )
            if not in_host_or_proj:
                return False
        elif yscb_r.norm_exact.startswith(cur_norm_slash):
            return False
    return True


def _compute_dir_rel_prefix(
    cur_posix: str,
    cur_norm: str,
    fast_roots: SpcFastControlRoots,
) -> Optional[str]:
    """對已位於 proj_root 下且所有父區段合法之目錄預計算相對前綴（'' 或 'a/b/'），免逐檔重驗祖先段 -> 回傳 str 或 None。"""
    proj_r = fast_roots.proj
    if proj_r is None:
        return None
    rel_proj = spc_rel_posix_from_prefix(cur_posix, cur_norm, proj_r)
    if rel_proj is None:
        return None
    if rel_proj == "":
        return ""
    if "\\" in rel_proj:
        return None
    for seg in rel_proj.split("/"):
        if not is_valid_relative_segment(seg):
            return None
    return f"{rel_proj}/"


@dataclass(frozen=True, slots=True)
class _SpcWalkDirFrame:
    """DFS 目錄走訪具名堆疊幀，取代未具名 8 元組。"""

    dir_hp: Optional[HostPath]
    posix: str
    norm: str
    entry: SpcWalkEntry
    dir_coords: SpcCandidateCoords
    cp_safe: bool
    rel_pfx: Optional[str]
    inc_matched: bool


def _walk_match_leaf_file(
    compiled: _SpcCompiledSpace,
    *,
    exc_leaf: SpcLeafRuleView,
    inc_leaf: SpcLeafRuleView,
    use_leaf_fast: bool,
    same_entry: bool,
    cur_inc_matched: bool,
    cur_proj_rel: Optional[str],
    cur_ent_rel: str,
    cur_dir_parts: tuple[str, ...],
    norm_fname: str,
    child_posix: str,
    child_norm: str,
    d_name: str,
    best_ent: SpcWalkEntry,
    fast_roots: SpcFastControlRoots,
    need_coords_for_neg: bool,
) -> tuple[bool, Optional[SpcCandidateCoords]]:
    """單檔葉節點快篩／標準規則比對，回傳 `(matched, optional_coords)`。"""
    if same_entry and use_leaf_fast:
        if exc_leaf.has_all:
            return (False, None)
        if exc_leaf.exact_names and norm_fname in exc_leaf.exact_names:
            return (False, None)
        if exc_leaf.ext_suffixes and norm_fname.endswith(exc_leaf.ext_suffixes):
            return (False, None)
        if exc_leaf.uri_exact and child_norm in exc_leaf.uri_exact:
            return (False, None)
        f_proj_rel: Optional[str] = None
        f_ent_rel: Optional[str] = None
        if exc_leaf.rel_exact:
            f_proj_rel = (
                (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname) if cur_proj_rel is not None else None
            )
            f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
            if (f_proj_rel and f_proj_rel in exc_leaf.rel_exact) or f_ent_rel in exc_leaf.rel_exact:
                return (False, None)
        if not cur_inc_matched:
            inc_hit = (
                (bool(inc_leaf.exact_names) and norm_fname in inc_leaf.exact_names)
                or (bool(inc_leaf.ext_suffixes) and norm_fname.endswith(inc_leaf.ext_suffixes))
                or (bool(inc_leaf.uri_exact) and child_norm in inc_leaf.uri_exact)
            )
            if not inc_hit and inc_leaf.rel_exact:
                if f_ent_rel is None:
                    f_proj_rel = (
                        (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname)
                        if cur_proj_rel is not None
                        else None
                    )
                    f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
                inc_hit = (bool(f_proj_rel) and f_proj_rel in inc_leaf.rel_exact) or f_ent_rel in inc_leaf.rel_exact
            if not inc_hit:
                return (False, None)
        if not need_coords_for_neg:
            return (True, None)
        if f_ent_rel is None:
            f_proj_rel = (
                (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname) if cur_proj_rel is not None else None
            )
            f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
        return (
            True,
            SpcCandidateCoords(
                norm_abs=child_norm,
                project_rel=f_proj_rel,
                entry_rel=f_ent_rel,
                parts=(*cur_dir_parts, norm_fname),
                is_dir=False,
                is_project_ancestor=False,
            ),
        )
    if same_entry:
        f_proj_rel = (
            (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname) if cur_proj_rel is not None else None
        )
        f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
        f_coords = SpcCandidateCoords(
            norm_abs=child_norm,
            project_rel=f_proj_rel,
            entry_rel=f_ent_rel,
            parts=(*cur_dir_parts, norm_fname),
            is_dir=False,
            is_project_ancestor=False,
        )
    else:
        f_coords = _fast_build_candidate_coords(
            child_posix, child_norm, d_name, best_ent.prefix, fast_roots.proj, is_dir=False
        )
    return (_is_file_matched_coords(compiled, f_coords), f_coords)


def _walk_own_entries(
    compiled: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: SpcFastControlRoots,
    cancel_token: Optional[CancellationToken] = None,
) -> list[SpcScanFileEntry]:
    """接收編譯空間、編譯映射、預計算根前綴與可選 CancellationToken -> 鎖外以 lstat/scandir 探索入口、拒連結、隔保留區並執行自身與 neg_compose 剪枝 -> 回傳去重 SpcScanFileEntry 列表。"""
    owner = compiled.spec.space_id.owner
    is_ro = compiled.spec.space_id.name == "readonly"
    is_gi = compiled.spec.space_id.name == "gitignore"
    enforce_cp_carveout = owner != "core"
    valid_entries: list[SpcWalkEntry] = []
    for res_ent in compiled.resolved_entries:
        if res_ent.host_path is not None and res_ent.prefix is not None:
            valid_entries.append(
                SpcWalkEntry(
                    uri=res_ent.uri,
                    host_path=res_ent.host_path,
                    prefix=res_ent.prefix,
                    name=res_ent.host_path.path.name,
                    under_yscb=res_ent.under_yscb,
                )
            )
    if not valid_entries:
        return []

    single_entry = len(valid_entries) == 1
    neg_comps = tuple(compiled_by_id[nid] for nid in compiled.neg_compose)
    parent_excludes_git = bool(
        neg_comps
        and compiled.compiled_exclude.matches_fast(
            SpcCandidateCoords(norm_abs="", project_rel=".git", entry_rel=".git", parts=(".git",), is_dir=True)
        )
        and compiled.compiled_exclude.matches_fast(
            SpcCandidateCoords(
                norm_abs="",
                project_rel="__probe__/.git",
                entry_rel="__probe__/.git",
                parts=("__probe__", ".git"),
                is_dir=True,
            )
        )
    )
    anc_cache: dict[tuple[str, str], tuple[bool, bool]] = {}
    own_records: list[SpcScanFileEntry] = []
    seen_keys: set[str] = set()
    visited_dirs: set[str] = set()
    valid_segs: set[str] = set()
    exc_leaf = compiled.compiled_exclude.leaf_fast_view()
    inc_leaf = compiled.compiled_include.leaf_fast_view()
    use_leaf_fast = not compiled.negated_presets and exc_leaf.eligible and inc_leaf.eligible

    for ent in valid_entries:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        ent_hp = ent.host_path
        raw_ent = str(ent_hp)
        if is_symlink_or_reparse(raw_ent):
            continue
        try:
            ent_st = os.lstat(raw_ent)
        except OSError:
            continue
        ent_posix = ent.prefix.exact
        ent_norm = ent.prefix.norm_exact

        if stat.S_ISREG(ent_st.st_mode):
            if is_atomic_staging_filename(ent.name):
                continue
            if enforce_cp_carveout and spc_fast_is_control_plane_reserved(
                ent_posix, ent_norm, ent.name, fast_roots,
                entry_under_yscb=ent.under_yscb, owner=owner, is_readonly_space=is_ro,
                allow_source_core_read=(not is_ro and not is_gi and ent.uri.scheme == "module.source"),
            ):
                continue
            best_ent = ent if single_entry else _select_deepest_walk_entry(ent_posix, ent_norm, ent, valid_entries)
            f_coords = _fast_build_candidate_coords(
                ent_posix, ent_norm, ent.name, best_ent.prefix, fast_roots.proj, is_dir=False
            )
            if not _is_file_matched_coords(compiled, f_coords):
                continue
            if neg_comps:
                f_cache: dict[SpcPathPrefix, SpcCandidateCoords] = {best_ent.prefix: f_coords}
                if any(
                    _matches_space_fast_walked(
                        nc, compiled_by_id, ent_posix, ent_norm, ent.name, fast_roots, best_ent, anc_cache, f_cache
                    )
                    for nc in neg_comps
                ):
                    continue
            rel_sp = _compute_space_rel_path_fast(ent_posix, ent_norm, ent.name, best_ent, fast_roots.proj)
            ent_key = ent_hp.comparison_key
            if rel_sp is not None and ent_key not in seen_keys:
                seen_keys.add(ent_key)
                own_records.append(
                    SpcScanFileEntry(
                        rel_path=str(rel_sp), abs_path=raw_ent,
                        size_bytes=max(0, int(ent_st.st_size)), mtime_ns=max(0, int(ent_st.st_mtime_ns)),
                    )
                )
            continue

        if not stat.S_ISDIR(ent_st.st_mode):
            continue
        if enforce_cp_carveout and spc_fast_is_control_plane_reserved(
            ent_posix, ent_norm, ent.name, fast_roots,
            entry_under_yscb=ent.under_yscb, owner=owner, is_readonly_space=is_ro,
            allow_source_core_read=(not is_ro and not is_gi and ent.uri.scheme == "module.source"),
        ):
            continue
        root_dir_coords = _fast_build_candidate_coords(
            ent_posix, ent_norm, ent.name, ent.prefix, fast_roots.proj, is_dir=True
        )
        if _is_dir_pruned_coords(compiled, root_dir_coords):
            continue
        if neg_comps:
            r_cache: dict[SpcPathPrefix, SpcCandidateCoords] = {ent.prefix: root_dir_coords}
            if any(
                _neg_space_covers_entire_dir(
                    nc, compiled_by_id, owner, parent_excludes_git,
                    ent_posix, ent_norm, ent.name, fast_roots, ent, anc_cache, r_cache,
                )
                for nc in neg_comps
            ):
                continue

        root_cp_fast_safe = (
            _compute_dir_cp_fast_safe(ent_posix, ent_norm, fast_roots, single_entry=single_entry)
            if enforce_cp_carveout
            else False
        )
        root_rel_pfx = _compute_dir_rel_prefix(ent_posix, ent_norm, fast_roots)
        root_inc_matched = (
            (inc_leaf.has_all or compiled.compiled_include.matches_fast(root_dir_coords))
            if use_leaf_fast
            else False
        )
        dir_stack: list[_SpcWalkDirFrame] = [
            _SpcWalkDirFrame(
                dir_hp=ent_hp if IS_WINDOWS else None,
                posix=ent_posix,
                norm=ent_norm,
                entry=ent,
                dir_coords=root_dir_coords,
                cp_safe=root_cp_fast_safe,
                rel_pfx=root_rel_pfx,
                inc_matched=root_inc_matched,
            )
        ]
        while dir_stack:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            frame = dir_stack.pop()
            cur_dir_hp, cur_posix, cur_norm = frame.dir_hp, frame.posix, frame.norm
            cur_ent, cur_d_coords = frame.entry, frame.dir_coords
            cur_cp_safe, cur_rel_pfx, cur_inc_matched = frame.cp_safe, frame.rel_pfx, frame.inc_matched
            if cur_norm in visited_dirs:
                continue
            visited_dirs.add(cur_norm)
            try:
                with os.scandir(str(cur_dir_hp) if cur_dir_hp is not None else cur_posix) as scan_it:
                    dir_entries = list(scan_it) if single_entry else sorted(scan_it, key=lambda d: d.name)
            except OSError:
                continue

            cur_posix_slash = cur_posix if cur_posix.endswith("/") else f"{cur_posix}/"
            cur_norm_slash = cur_norm if cur_norm.endswith("/") else f"{cur_norm}/"
            cur_proj_rel = cur_d_coords.project_rel
            cur_ent_rel = cur_d_coords.entry_rel
            cur_dir_parts = cur_d_coords.parts
            next_dirs: list[_SpcWalkDirFrame] = []
            for d_ent in dir_entries:
                d_name = d_ent.name
                if (
                    d_name.startswith(IGNORED_FS_PREFIXES)
                    or is_atomic_staging_filename(d_name)
                    or d_ent.is_symlink()
                    or (IS_WINDOWS and is_symlink_or_reparse(d_ent.path))
                ):
                    continue
                try:
                    is_sub_dir = d_ent.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                child_posix = f"{cur_posix_slash}{d_name}"
                norm_fname = os.path.normcase(d_name) if IS_WINDOWS else d_name
                child_norm = f"{cur_norm_slash}{norm_fname}" if IS_WINDOWS else child_posix
                best_ent = (
                    cur_ent
                    if single_entry
                    else _select_deepest_walk_entry(child_posix, child_norm, cur_ent, valid_entries)
                )
                if enforce_cp_carveout:
                    if cur_cp_safe:
                        if norm_fname == ".git":
                            continue
                    elif spc_fast_is_control_plane_reserved(
                        child_posix, child_norm, d_name, fast_roots,
                        entry_under_yscb=best_ent.under_yscb, owner=owner, is_readonly_space=is_ro,
                        allow_source_core_read=(not is_ro and not is_gi and best_ent.uri.scheme == "module.source"),
                    ):
                        continue
                if is_sub_dir:
                    d_coords = _fast_build_candidate_coords(
                        child_posix, child_norm, d_name, best_ent.prefix, fast_roots.proj, is_dir=True
                    )
                    if _is_dir_pruned_coords(compiled, d_coords):
                        continue
                    if neg_comps:
                        d_cache: dict[SpcPathPrefix, SpcCandidateCoords] = {best_ent.prefix: d_coords}
                        if any(
                            _neg_space_covers_entire_dir(
                                nc, compiled_by_id, owner, parent_excludes_git,
                                child_posix, child_norm, d_name, fast_roots, best_ent, anc_cache, d_cache,
                            )
                            for nc in neg_comps
                        ):
                            continue
                    if IS_WINDOWS and cur_dir_hp is not None:
                        try:
                            child_hp = cur_dir_hp.join(d_name)
                        except (OSError, ValueError):
                            continue
                        next_posix = child_hp.path.as_posix()
                        next_norm = os.path.normcase(next_posix).replace("\\", "/")
                        next_dir_hp: Optional[HostPath] = child_hp
                    else:
                        if d_name not in valid_segs:
                            if not is_valid_relative_segment(d_name):
                                continue
                            valid_segs.add(d_name)
                        next_posix = child_posix
                        next_norm = child_norm
                        next_dir_hp = None
                    next_cp_safe = (
                        True
                        if cur_cp_safe
                        else (
                            _compute_dir_cp_fast_safe(next_posix, next_norm, fast_roots, single_entry=single_entry)
                            if enforce_cp_carveout
                            else False
                        )
                    )
                    next_rel_pfx = (
                        f"{cur_rel_pfx}{d_name}/"
                        if (cur_rel_pfx is not None and not IS_WINDOWS)
                        else _compute_dir_rel_prefix(next_posix, next_norm, fast_roots)
                    )
                    next_inc_matched = (
                        (cur_inc_matched or compiled.compiled_include.matches_fast(d_coords))
                        if use_leaf_fast
                        else False
                    )
                    next_dirs.append(
                        _SpcWalkDirFrame(
                            dir_hp=next_dir_hp,
                            posix=next_posix,
                            norm=next_norm,
                            entry=best_ent,
                            dir_coords=d_coords,
                            cp_safe=next_cp_safe,
                            rel_pfx=next_rel_pfx,
                            inc_matched=next_inc_matched,
                        )
                    )
                else:
                    matched_leaf, f_coords = _walk_match_leaf_file(
                        compiled,
                        exc_leaf=exc_leaf,
                        inc_leaf=inc_leaf,
                        use_leaf_fast=use_leaf_fast,
                        same_entry=(best_ent is cur_ent),
                        cur_inc_matched=cur_inc_matched,
                        cur_proj_rel=cur_proj_rel,
                        cur_ent_rel=cur_ent_rel,
                        cur_dir_parts=cur_dir_parts,
                        norm_fname=norm_fname,
                        child_posix=child_posix,
                        child_norm=child_norm,
                        d_name=d_name,
                        best_ent=best_ent,
                        fast_roots=fast_roots,
                        need_coords_for_neg=bool(neg_comps),
                    )
                    if not matched_leaf:
                        continue
                    if neg_comps and f_coords is not None:
                        f_cache = {best_ent.prefix: f_coords}
                        if any(
                            _matches_space_fast_walked(
                                nc, compiled_by_id, child_posix, child_norm, d_name,
                                fast_roots, best_ent, anc_cache, f_cache,
                            )
                            for nc in neg_comps
                        ):
                            continue
                    try:
                        f_st = d_ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(f_st.st_mode):
                        continue
                    if cur_rel_pfx is not None:
                        if d_name not in valid_segs:
                            if not is_valid_relative_segment(d_name):
                                continue
                            valid_segs.add(d_name)
                        rel_s = f"{cur_rel_pfx}{d_name}"
                    else:
                        rel_sp = _compute_space_rel_path_fast(
                            child_posix, child_norm, d_name, best_ent, fast_roots.proj
                        )
                        if rel_sp is None:
                            continue
                        rel_s = str(rel_sp)
                    if IS_WINDOWS and cur_dir_hp is not None:
                        try:
                            child_hp = cur_dir_hp.join(d_name)
                        except (OSError, ValueError):
                            continue
                        abs_key = child_hp.comparison_key
                        abs_str = str(child_hp)
                    else:
                        abs_key = child_norm
                        abs_str = child_posix
                    if abs_key not in seen_keys:
                        seen_keys.add(abs_key)
                        own_records.append(
                            SpcScanFileEntry(
                                rel_path=rel_s, abs_path=abs_str,
                                size_bytes=max(0, int(f_st.st_size)), mtime_ns=max(0, int(f_st.st_mtime_ns)),
                            )
                        )
            dir_stack.extend(reversed(next_dirs))
    return own_records


def _evaluate_space_file_set_scan(
    sid: SpaceId,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: SpcFastControlRoots,
    memo: dict[SpaceId, tuple[SpcScanFileEntry, ...]],
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[SpcScanFileEntry, ...]:
    """接收 SpaceId、編譯映射、預計算根前綴與 memo -> 鎖外掃自身入口、遞迴聯集 pos_compose、扣 neg_compose 並依相對路徑去重快取 -> 回傳輕量 SpcScanFileEntry tuple。"""
    cached = memo.get(sid)
    if cached is not None:
        return cached
    comp = compiled_by_id[sid]
    own_candidates: list[SpcScanFileEntry] = _walk_own_entries(
        comp, compiled_by_id, fast_roots, cancel_token=cancel_token
    )
    pos_candidates: list[SpcScanFileEntry] = []
    enforce_owner_compose = sid.owner not in ("", "core")
    is_ro_parent = sid.name == "readonly"
    for pos_id in comp.pos_compose:
        pos_recs = _evaluate_space_file_set_scan(
            pos_id, compiled_by_id, fast_roots, memo, cancel_token=cancel_token
        )
        if enforce_owner_compose and pos_id.owner != sid.owner:
            kept_pos: list[SpcScanFileEntry] = []
            for r in pos_recs:
                r_posix = r.abs_path.replace("\\", "/") if IS_WINDOWS else r.abs_path
                r_norm = os.path.normcase(r_posix).replace("\\", "/") if IS_WINDOWS else r_posix
                r_under_yscb = bool(
                    fast_roots.yscb is not None
                    and spc_rel_posix_from_prefix(r_posix, r_norm, fast_roots.yscb) is not None
                )
                r_name = r_posix.rsplit("/", 1)[-1]
                if not spc_fast_is_control_plane_reserved(
                    r_posix,
                    r_norm,
                    r_name,
                    fast_roots,
                    entry_under_yscb=r_under_yscb,
                    owner=sid.owner,
                    is_readonly_space=is_ro_parent,
                ):
                    kept_pos.append(r)
            pos_candidates.extend(kept_pos)
        else:
            pos_candidates.extend(pos_recs)

    if comp.neg_compose and pos_candidates:
        filtered_pos: list[SpcScanFileEntry] = []
        for rec in pos_candidates:
            rec_hp = HostPath(rec.abs_path)
            excluded = False
            for neg_id in comp.neg_compose:
                if _matches_space_fast_recursive(
                    compiled_by_id[neg_id], compiled_by_id, rec_hp, fast_roots, is_dir=False
                ):
                    excluded = True
                    break
            if not excluded:
                filtered_pos.append(rec)
        pos_candidates = filtered_pos

    raw_candidates = own_candidates if not pos_candidates else [*own_candidates, *pos_candidates]
    deduped: list[SpcScanFileEntry] = []
    used_rels: set[str] = set()
    for rec in raw_candidates:
        rel_key = os.path.normcase(rec.rel_path) if IS_WINDOWS else rec.rel_path
        if rel_key in used_rels:
            continue
        used_rels.add(rel_key)
        deduped.append(rec)

    result = tuple(deduped)
    memo[sid] = result
    return result


def spc_evaluate_space_file_set(
    sid: SpaceId,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: SpcFastControlRoots,
    memo: dict[SpaceId, tuple[SpcRawFileRecord, ...]],
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[SpcRawFileRecord, ...]:
    """接收 SpaceId、編譯映射、預計算根前綴與 memo -> 委派輕量掃描並封裝為 SpacePath/HostPath 紀錄 -> 回傳 SpcRawFileRecord tuple。"""
    cached = memo.get(sid)
    if cached is not None:
        return cached
    scan_recs = _evaluate_space_file_set_scan(
        sid, compiled_by_id, fast_roots, {}, cancel_token=cancel_token
    )
    parent_hp_cache: dict[str, HostPath] = {}
    valid_segs: set[str] = set()
    out_recs: list[SpcRawFileRecord] = []
    for r in scan_recs:
        raw_abs = r.abs_path
        if not IS_WINDOWS and raw_abs.startswith("/") and not raw_abs.endswith("/"):
            abs_hp = make_trusted_host_path(raw_abs)
        else:
            parent_str, tail = os.path.split(raw_abs)
            if (
                parent_str
                and tail
                and tail not in (".", "..")
                and "\\" not in tail
                and "/" not in tail
                and not raw_abs.endswith(("/", "\\"))
            ):
                parent_hp = parent_hp_cache.get(parent_str)
                if parent_hp is None:
                    parent_hp = HostPath(parent_str)
                    parent_hp_cache[parent_str] = parent_hp
                abs_hp = parent_hp.join(tail)
            else:
                abs_hp = HostPath(raw_abs)
        raw_rel = r.rel_path
        if raw_rel and not raw_rel.startswith(("/", "\\")) and not raw_rel.endswith(("/", "\\")):
            norm_rel = raw_rel.replace("\\", "/") if "\\" in raw_rel else raw_rel
            segs = norm_rel.split("/")
            segs_ok = bool(segs)
            for seg in segs:
                if not seg:
                    segs_ok = False
                    break
                if seg not in valid_segs:
                    if not is_valid_relative_segment(seg):
                        segs_ok = False
                        break
                    valid_segs.add(seg)
            rel_sp = make_trusted_space_path(norm_rel) if segs_ok else SpacePath.parse(raw_rel)
        else:
            rel_sp = SpacePath.parse(raw_rel)
        out_recs.append(
            SpcRawFileRecord(
                rel_path=rel_sp,
                abs_path=abs_hp,
                size_bytes=r.size_bytes,
                mtime_ns=r.mtime_ns,
            )
        )
    result = tuple(out_recs)
    memo[sid] = result
    return result


def _matches_space_fast_recursive(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_abs: HostPath,
    fast_roots: SpcFastControlRoots,
    *,
    is_dir: bool,
    prechecked_lstat: bool = False,
) -> bool:
    """接收編譯空間、映射、目標 HostPath 與預計算根前綴 -> 鎖外以單次 lstat 拒連結與非常規檔，按深度驗自身規則後遞迴評估 pos/neg_compose -> 回傳匹配 bool。"""
    if not prechecked_lstat:
        is_sym, _is_d_probe, is_nonreg = _probe_target_lstat_kind(target_abs)
        if is_sym or (not is_dir and is_nonreg):
            return False

    target_posix = target_abs.path.as_posix() if IS_WINDOWS else target_abs.comparison_key
    target_norm = os.path.normcase(target_posix).replace("\\", "/") if IS_WINDOWS else target_posix
    target_name = target_abs.path.name
    return _matches_space_fast_core(
        comp,
        compiled_by_id,
        target_posix,
        target_norm,
        target_name,
        fast_roots,
        is_dir=is_dir,
        target_abs=target_abs,
        walk_ent=None,
        anc_cache=None,
        coords_cache=None,
    )


def _explain_space_match_recursive(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_abs: HostPath,
    proj_root: Optional[HostPath],
    control_roots: SpcControlPlaneRoots,
    *,
    is_dir: bool,
    prechecked_lstat: bool = False,
) -> SpaceMatchExplain:
    """接收編譯空間、映射與目標 HostPath -> 鎖外做 lstat、連結與保留區檢查，按深度彙整自身與遞迴 compose 診斷 -> 回傳 SpaceMatchExplain。"""
    sid = comp.spec.space_id
    if not prechecked_lstat:
        is_sym, _is_d_probe, is_nonreg = _probe_target_lstat_kind(target_abs)
        if is_sym:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
        if not is_dir and is_nonreg:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="non_regular_file")

    cand_entries: list[tuple[SemanticUri, HostPath]] = []
    saw_ignored_segment = False
    saw_entry_descendant = False
    for res_ent in comp.resolved_entries:
        ent_hp = res_ent.host_path
        if ent_hp is None:
            continue
        rel_s = spc_compute_rel_str(target_abs.path, ent_hp.path)
        if rel_s is not None:
            if _has_intervening_symlink(target_abs.path, ent_hp.path, rel_str=rel_s):
                return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
            if _has_ignored_space_segments(target_abs.path, ent_hp.path, is_dir=is_dir, rel_str=rel_s):
                saw_ignored_segment = True
                continue
            cand_entries.append((res_ent.uri, ent_hp))
        elif is_dir and bool(spc_compute_rel_str(ent_hp.path, target_abs.path)):
            saw_entry_descendant = True

    cand_entries.sort(key=lambda pair: len(pair[1].path.parts), reverse=True)
    best_failure: Optional[SpaceMatchExplain] = None
    pos_hit: Optional[SpaceMatchExplain] = None

    if cand_entries and sid.owner != "core":
        filtered_cands = [
            (u, h)
            for (u, h) in cand_entries
            if not spc_is_control_plane_reserved_path(
                target_abs,
                control_roots,
                entry_hp=h,
                owner=sid.owner,
                is_readonly_space=(sid.name == "readonly"),
                allow_source_core_read=(sid.name not in ("readonly", "gitignore") and u.scheme == "module.source"),
            )
        ]
        if len(filtered_cands) != len(cand_entries):
            saw_ignored_segment = True
        cand_entries = filtered_cands

    for ent_uri, ent_hp in cand_entries:
        own_exp = _explain_file_in_own_entry(comp, target_abs, ent_uri, ent_hp, proj_root, is_dir=is_dir)
        if own_exp.matched:
            pos_hit = own_exp
            break
        if own_exp.matched_exclude is not None or best_failure is None:
            best_failure = own_exp

    if pos_hit is None:
        enforce_owner_compose = sid.owner not in ("", "core")
        for pos_id in comp.pos_compose:
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and not is_dir
                and spc_is_control_plane_reserved_path(
                    target_abs, control_roots, entry_hp=target_abs, owner=sid.owner, is_readonly_space=(sid.name == "readonly")
                )
            ):
                saw_ignored_segment = True
                continue
            pos_exp = _explain_space_match_recursive(
                compiled_by_id[pos_id], compiled_by_id, target_abs, proj_root, control_roots,
                is_dir=is_dir, prechecked_lstat=True,
            )
            if pos_exp.matched:
                pos_hit = SpaceMatchExplain(
                    space_id=sid,
                    matched=True,
                    matched_entry=pos_exp.matched_entry,
                    matched_include=pos_exp.matched_include,
                    source_space=pos_exp.source_space if pos_exp.source_space is not None else pos_id,
                    reason="included",
                )
                break
            if best_failure is None and pos_exp.reason != "outside_entries":
                best_failure = SpaceMatchExplain(
                    space_id=sid,
                    matched=False,
                    matched_entry=pos_exp.matched_entry,
                    matched_exclude=pos_exp.matched_exclude,
                    source_space=pos_exp.source_space if pos_exp.source_space is not None else pos_id,
                    reason=pos_exp.reason,
                )

    if pos_hit is not None:
        for neg_id in comp.neg_compose:
            neg_exp = _explain_space_match_recursive(
                compiled_by_id[neg_id], compiled_by_id, target_abs, proj_root, control_roots,
                is_dir=is_dir, prechecked_lstat=True,
            )
            if neg_exp.matched:
                return SpaceMatchExplain(
                    space_id=sid,
                    matched=False,
                    matched_entry=pos_hit.matched_entry,
                    matched_exclude=f"!{neg_id}",
                    source_space=neg_id,
                    reason="excluded_by_compose",
                )
        return pos_hit

    if best_failure is not None:
        return best_failure
    if saw_ignored_segment:
        return SpaceMatchExplain(space_id=sid, matched=False, reason="excluded")
    if saw_entry_descendant:
        return SpaceMatchExplain(space_id=sid, matched=False, reason="ancestor_of_entry")
    return SpaceMatchExplain(space_id=sid, matched=False, reason="outside_entries")


def _space_path_matches_query(computed: Optional[SpacePath], query: SpacePath) -> bool:
    """接收計算可選 SpacePath 與查詢 SpacePath -> 純記憶體比對相等性（Windows 以 os.path.normcase 不分大小寫），無鎖無 I/O -> 回傳匹配 bool。"""
    if computed is None:
        return False
    if IS_WINDOWS:
        return os.path.normcase(str(computed)) == os.path.normcase(str(query))
    return computed == query


def _resolve_candidates_in_space(
    sid: SpaceId,
    sp: SpacePath,
    snap: _SpcRegistrySnapshot,
) -> list[HostPath]:
    """接收 SpaceId、SpacePath 與快照 -> 依專案根或前綴反推候選路徑，鎖外經 lstat、無連結與規則驗證後併 pos_compose 扣 neg_compose -> 回傳至多單一 HostPath 列表。"""
    comp = snap.compiled_by_id[sid]
    rel_str = str(sp)
    own_pairs = [(re_ent.uri, re_ent.host_path) for re_ent in comp.resolved_entries if re_ent.host_path is not None]

    own_cands: list[tuple[HostPath, SemanticUri, HostPath]] = []
    for ent_uri, base_hp in own_pairs:
        raw_b = str(base_hp)
        if is_symlink_or_reparse(raw_b):
            continue
        if base_hp.path.is_file():
            best_u, best_h = _select_deepest_entry_pair(base_hp.path, (ent_uri, base_hp), own_pairs)
            if _space_path_matches_query(spc_compute_space_rel_path(base_hp, best_h, best_u, snap.proj_root), sp):
                own_cands.append((base_hp, ent_uri, base_hp))
            continue
        if snap.proj_root is not None:
            under_proj = spc_compute_rel_str(base_hp.path, snap.proj_root.path) is not None
            anc_of_proj = (not under_proj) and bool(spc_compute_rel_str(snap.proj_root.path, base_hp.path))
            if under_proj or anc_of_proj:
                try:
                    proj_cand = snap.proj_root.join(rel_str)
                    if spc_compute_rel_str(proj_cand.path, base_hp.path) is not None:
                        own_cands.append((proj_cand, ent_uri, base_hp))
                except ValueError:
                    pass
                if under_proj:
                    continue
        ext_pfx = base_hp.path.name
        if not is_valid_relative_segment(ext_pfx):
            ext_pfx = ent_uri.scheme.replace(".", "_")
        if is_valid_relative_segment(ext_pfx):
            pfx_slash = f"{ext_pfx}/"
            matches_pfx = (
                os.path.normcase(rel_str).startswith(os.path.normcase(pfx_slash))
                if IS_WINDOWS
                else rel_str.startswith(pfx_slash)
            )
            if matches_pfx:
                tail = rel_str[len(pfx_slash) :]
                if tail:
                    try:
                        own_cands.append((base_hp.join(tail), ent_uri, base_hp))
                    except ValueError:
                        pass
        else:
            try:
                own_cands.append((base_hp.join(rel_str), ent_uri, base_hp))
            except ValueError:
                pass

    matched_hps: list[HostPath] = []
    seen_hps: set[HostPath] = set()
    for cand_hp, ent_uri, ent_hp in own_cands:
        if cand_hp in seen_hps or is_atomic_staging_filename(cand_hp.path.name):
            continue
        if sid.owner != "core" and spc_is_control_plane_reserved_path(
            cand_hp,
            snap.control_roots,
            entry_hp=ent_hp,
            owner=sid.owner,
            is_readonly_space=(sid.name == "readonly"),
            allow_source_core_read=(sid.name not in ("readonly", "gitignore") and ent_uri.scheme == "module.source"),
        ):
            continue
        raw_c = str(cand_hp)
        if is_symlink_or_reparse(raw_c):
            continue
        try:
            st = os.lstat(raw_c)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if _has_intervening_symlink(cand_hp.path, ent_hp.path) or _has_ignored_space_segments(
            cand_hp.path, ent_hp.path, is_dir=False
        ):
            continue
        best_uri, best_hp = _select_deepest_entry_pair(cand_hp.path, (ent_uri, ent_hp), own_pairs)
        if not _space_path_matches_query(spc_compute_space_rel_path(cand_hp, best_hp, best_uri, snap.proj_root), sp):
            continue
        if _is_file_matched_in_own_space(comp, cand_hp, best_hp, snap.proj_root):
            seen_hps.add(cand_hp)
            matched_hps.append(cand_hp)

    enforce_owner_compose = sid.owner not in ("", "core")
    for pos_id in comp.pos_compose:
        for child_hp in _resolve_candidates_in_space(pos_id, sp, snap):
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and spc_is_control_plane_reserved_path(
                    child_hp,
                    snap.control_roots,
                    entry_hp=child_hp,
                    owner=sid.owner,
                    is_readonly_space=(sid.name == "readonly"),
                )
            ):
                continue
            if child_hp not in seen_hps:
                seen_hps.add(child_hp)
                matched_hps.append(child_hp)

    if comp.neg_compose and matched_hps:
        survived: list[HostPath] = []
        for cand_hp in matched_hps:
            if any(
                _matches_space_fast_recursive(
                    snap.compiled_by_id[neg_id], snap.compiled_by_id, cand_hp, snap.fast_roots, is_dir=False
                )
                for neg_id in comp.neg_compose
            ):
                continue
            survived.append(cand_hp)
        return survived[:1]
    return matched_hps[:1]


def spc_collect_watched_closure(snap: _SpcRegistrySnapshot) -> set[SpaceId]:
    """入快照->收集具 watch 旗標空間與 pos_compose 遞移閉包->回 SpaceId 集合"""
    seed_stack: list[SpaceId] = [
        sid
        for sid, comp in snap.compiled_by_id.items()
        if sid.owner != "" and comp.spec.watch and sid.name not in ("gitignore", "readonly")
    ]
    watched_closure: set[SpaceId] = set()
    while seed_stack:
        cur_sid = seed_stack.pop()
        if cur_sid in watched_closure:
            continue
        watched_closure.add(cur_sid)
        cur_comp = snap.compiled_by_id.get(cur_sid)
        if cur_comp is not None:
            seed_stack.extend(cur_comp.pos_compose)
    return watched_closure
