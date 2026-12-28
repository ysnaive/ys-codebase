"""Zero-heuristic 4-Pass deterministic symbol linker."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Optional
from urllib.parse import unquote

from core.surface.sdk import CancellationToken
from core.surface.sdk.advanced import Profiler

from ._prof import prof_scope_opt

from .grammar_registry import GrammarRegistry
from .link_types import (
    FoldedGroupRow,
    ImportBindingRow,
    LinkFileRecord,
    LinkSymbolHeader,
    ResolvedEdgeRow,
    LinkOutcome,
    normalize_rel_ref_path,
)
from .models import EdgeKind, ResolutionStatus, Span, strip_angle_generics

_MAX_BARREL_ROUNDS: int = 8
_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})
_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})
_HDR_DIR_NAMES: frozenset[str] = frozenset({"include", "inc", "headers", "header", "public"})
_IMPL_DIR_NAMES: frozenset[str] = frozenset({"src", "source", "sources", "lib", "impl", "private"})


def _dir_pair_rank(h_dir: PurePosixPath, im_dir: PurePosixPath) -> Optional[int]:
    """Return directory proximity rank (0=same dir, 1+=valid include/src mirror, None=unrelated dirs)."""
    if h_dir == im_dir:
        return 0
    h_parts = () if h_dir.parts == (".",) else h_dir.parts
    i_parts = () if im_dir.parts == (".",) else im_dir.parts
    cp = 0
    while cp < len(h_parts) and cp < len(i_parts) and h_parts[cp] == i_parts[cp]:
        cp += 1
    h_rem = h_parts[cp:]
    i_rem = i_parts[cp:]
    if not h_rem and i_rem and i_rem[0].lower() in _IMPL_DIR_NAMES:
        return len(i_rem)
    if not i_rem and h_rem and h_rem[0].lower() in _HDR_DIR_NAMES:
        return len(h_rem)
    if (
        h_rem
        and i_rem
        and h_rem[0].lower() in _HDR_DIR_NAMES
        and i_rem[0].lower() in _IMPL_DIR_NAMES
        and h_rem[1:] == i_rem[1:]
    ):
        return 1
    return None


@dataclass(frozen=True, slots=True)
class _WorkspaceIndex:
    """In-memory deterministic lookup tables shared across Passes 1-4."""

    files: Mapping[str, LinkFileRecord]
    sym_by_id: dict[str, LinkSymbolHeader]
    syms_by_file: dict[str, tuple[LinkSymbolHeader, ...]]
    syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]]
    syms_by_file_fqn: dict[tuple[str, str], list[LinkSymbolHeader]]
    children_by_parent: dict[str, list[LinkSymbolHeader]]
    children_by_parent_name: dict[tuple[str, str], list[LinkSymbolHeader]]
    syms_by_name: dict[str, list[LinkSymbolHeader]]
    syms_by_fqn: dict[str, list[LinkSymbolHeader]]
    syms_by_dot_suffix: dict[str, list[LinkSymbolHeader]]
    syms_by_cpp_suffix: dict[str, list[LinkSymbolHeader]]
    files_by_suffix: dict[str, str]
    file_set: frozenset[str]


def _build_workspace_index(files: Mapping[str, LinkFileRecord]) -> _WorkspaceIndex:
    sym_by_id: dict[str, LinkSymbolHeader] = {}
    syms_by_file: dict[str, tuple[LinkSymbolHeader, ...]] = {}
    syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    syms_by_file_fqn: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    children_by_parent: dict[str, list[LinkSymbolHeader]] = {}
    children_by_parent_name: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    syms_by_name: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_fqn: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_dot_suffix: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_cpp_suffix: dict[str, list[LinkSymbolHeader]] = {}
    files_by_suffix: dict[str, str] = {}

    for fp in sorted(files.keys()):
        rec = files[fp]
        syms_by_file[fp] = rec.symbols
        slash_pos = fp.find("/")
        while slash_pos >= 0:
            suf = fp[slash_pos + 1 :]
            if suf:
                files_by_suffix.setdefault(suf, fp)
            slash_pos = fp.find("/", slash_pos + 1)
        for s in rec.symbols:
            sym_by_id[s.symbol_id] = s
            syms_by_file_name.setdefault((fp, s.name), []).append(s)
            syms_by_file_fqn.setdefault((fp, s.fqn), []).append(s)
            if s.parent_id is not None:
                children_by_parent.setdefault(s.parent_id, []).append(s)
                children_by_parent_name.setdefault((s.parent_id, s.name), []).append(s)
            syms_by_name.setdefault(s.name, []).append(s)
            fqn = s.fqn
            syms_by_fqn.setdefault(fqn, []).append(s)
            d_pos = fqn.find(".")
            while d_pos >= 0:
                dsuf = fqn[d_pos + 1 :]
                if dsuf:
                    syms_by_dot_suffix.setdefault(dsuf, []).append(s)
                d_pos = fqn.find(".", d_pos + 1)
            c_pos = fqn.find("::")
            while c_pos >= 0:
                csuf = fqn[c_pos + 2 :]
                if csuf:
                    syms_by_cpp_suffix.setdefault(csuf, []).append(s)
                c_pos = fqn.find("::", c_pos + 2)

    return _WorkspaceIndex(
        files=files,
        sym_by_id=sym_by_id,
        syms_by_file=syms_by_file,
        syms_by_file_name=syms_by_file_name,
        syms_by_file_fqn=syms_by_file_fqn,
        children_by_parent=children_by_parent,
        children_by_parent_name=children_by_parent_name,
        syms_by_name=syms_by_name,
        syms_by_fqn=syms_by_fqn,
        syms_by_dot_suffix=syms_by_dot_suffix,
        syms_by_cpp_suffix=syms_by_cpp_suffix,
        files_by_suffix=files_by_suffix,
        file_set=frozenset(files.keys()),
    )


def _pass1_folding(
    idx: _WorkspaceIndex,
    registry: GrammarRegistry,
) -> tuple[list[FoldedGroupRow], dict[str, list[ResolvedEdgeRow]], dict[str, list[str]]]:
    """Pass 1: Fold cross-file partial types (MERGES_WITH) and header/impl pairs (DECLARES)."""
    folded_rows: list[FoldedGroupRow] = []
    syn_edges: dict[str, list[ResolvedEdgeRow]] = {}
    partial_peers: dict[str, list[str]] = {}

    # 1a. Partial folding
    partial_buckets: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    for s in idx.sym_by_id.values():
        if s.is_partial and s.kind in _TYPE_KINDS:
            partial_buckets.setdefault((s.language, s.fqn), []).append(s)

    for (lang_id, fqn), members in sorted(partial_buckets.items()):
        if len(members) < 2:
            continue
        members_sorted = sorted(
            members,
            key=lambda m: (-len(idx.children_by_parent.get(m.symbol_id, ())), m.file_path, m.span.start_byte),
        )
        g_key = f"partial:{lang_id}::{fqn}"
        primary_id = members_sorted[0].symbol_id
        all_ids = [m.symbol_id for m in members_sorted]
        for m in members_sorted:
            folded_rows.append(FoldedGroupRow(g_key, m.symbol_id, m.file_path, m.symbol_id == primary_id))
            partial_peers[m.symbol_id] = [oid for oid in all_ids if oid != m.symbol_id]
        for m in members_sorted:
            f_edges = syn_edges.setdefault(m.file_path, [])
            for other in members_sorted:
                if other.symbol_id == m.symbol_id:
                    continue
                f_edges.append(
                    ResolvedEdgeRow(
                        source_file=m.file_path,
                        is_synthetic=True,
                        edge_ord=len(f_edges),
                        target_ord=0,
                        source_id=m.symbol_id,
                        target_id=other.symbol_id,
                        target_file=other.file_path,
                        edge_kind=EdgeKind.MERGES_WITH,
                        is_code_edge=True,
                        target_expr=other.fqn,
                        arg_count=None,
                        resolution_status=ResolutionStatus.RESOLVED,
                        span=m.span,
                    )
                )

    # 1b. Header <-> Implementation pairing
    hdr_exts: set[str] = set()
    impl_exts: set[str] = set()
    for reg_lang in registry.all_languages():
        hdr_exts.update(e.lower() for e in reg_lang.spec.symbol_folding.header_extensions)
        impl_exts.update(e.lower() for e in reg_lang.spec.symbol_folding.impl_extensions)

    if hdr_exts and impl_exts:
        by_stem_fqn_hdr: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
        by_stem_fqn_impl: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
        dir_by_file: dict[str, PurePosixPath] = {}
        for fp, syms in idx.syms_by_file.items():
            if not syms:
                continue
            p = PurePosixPath(fp)
            ext = p.suffix.lower()
            if ext in hdr_exts:
                stem = p.stem.lower()
                dir_by_file[fp] = p.parent
                for s in syms:
                    by_stem_fqn_hdr.setdefault((stem, s.fqn), []).append(s)
            elif ext in impl_exts:
                stem = p.stem.lower()
                dir_by_file[fp] = p.parent
                for s in syms:
                    by_stem_fqn_impl.setdefault((stem, s.fqn), []).append(s)
        for key, h_list in sorted(by_stem_fqn_hdr.items()):
            i_list = by_stem_fqn_impl.get(key)
            if not i_list:
                continue
            stem, fqn = key
            seen_group_syms: set[tuple[str, str]] = set()
            for h in h_list:
                h_dir = dir_by_file[h.file_path]
                ranked: list[tuple[int, LinkSymbolHeader]] = []
                for im in i_list:
                    if h.arg_count is not None and im.arg_count is not None and h.arg_count != im.arg_count:
                        continue
                    rk = _dir_pair_rank(h_dir, dir_by_file[im.file_path])
                    if rk is not None:
                        ranked.append((rk, im))
                if not ranked:
                    continue
                best_rk = min(rk for rk, _ in ranked)
                matched_impls = [im for rk, im in ranked if rk == best_rk]
                dir_tag = "" if h_dir.parts == (".",) else h_dir.as_posix()
                arg_tag = f"#{h.arg_count}" if h.arg_count is not None and len(h_list) > 1 else ""
                g_key = f"pair:{dir_tag}/{stem}::{fqn}{arg_tag}" if dir_tag else f"pair:{stem}::{fqn}{arg_tag}"
                if (g_key, h.symbol_id) not in seen_group_syms:
                    seen_group_syms.add((g_key, h.symbol_id))
                    folded_rows.append(FoldedGroupRow(g_key, h.symbol_id, h.file_path, False))
                f_edges = syn_edges.setdefault(h.file_path, [])
                for im in matched_impls:
                    if (g_key, im.symbol_id) not in seen_group_syms:
                        seen_group_syms.add((g_key, im.symbol_id))
                        folded_rows.append(FoldedGroupRow(g_key, im.symbol_id, im.file_path, True))
                    f_edges.append(
                        ResolvedEdgeRow(
                            source_file=h.file_path,
                            is_synthetic=True,
                            edge_ord=len(f_edges),
                            target_ord=0,
                            source_id=h.symbol_id,
                            target_id=im.symbol_id,
                            target_file=im.file_path,
                            edge_kind=EdgeKind.DECLARES,
                            is_code_edge=True,
                            target_expr=im.fqn,
                            arg_count=h.arg_count,
                            resolution_status=ResolutionStatus.RESOLVED,
                            span=h.span,
                        )
                    )
    return (folded_rows, syn_edges, partial_peers)


_ResolveCache = dict[tuple[str, str, int, tuple[str, ...]], Optional[str]]


def _resolve_module_file(
    source_file: str,
    mod_expr: str,
    relative_level: int,
    idx: _WorkspaceIndex,
    exts: tuple[str, ...],
    barrels: tuple[str, ...],
    *,
    lang_exts: tuple[str, ...] = (),
    resolve_cache: Optional[_ResolveCache] = None,
) -> Optional[str]:
    """Resolve a module/header import expression against workspace files."""
    raw = mod_expr.strip()
    if not raw and relative_level <= 0:
        return None

    is_rel_or_slash = raw.startswith("./") or raw.startswith("../") or "/" in raw
    is_bare_rel_file = (
        relative_level == 1
        and bool(raw)
        and not raw.startswith(".")
        and not is_rel_or_slash
    )
    cache_key: Optional[tuple[str, str, int, tuple[str, ...]]] = None
    if resolve_cache is not None:
        if is_rel_or_slash or relative_level > 0:
            slash = source_file.rfind("/")
            src_dir_str = source_file[:slash] if slash >= 0 else ""
            cache_key = (src_dir_str, raw, relative_level, lang_exts)
        else:
            cache_key = ("", raw, 0, lang_exts)
        if cache_key in resolve_cache:
            return resolve_cache[cache_key]

    result: Optional[str] = None
    # Relative path (JS/TS ./ ../, C/C++ #include "foo.h", SPICE .include, or Markdown link)
    if is_rel_or_slash or is_bare_rel_file:
        norm = normalize_rel_ref_path(source_file, raw)
        if norm in idx.file_set:
            result = norm
        elif raw in idx.file_set:
            result = raw
        elif is_rel_or_slash:
            for ext in exts:
                cand = f"{norm}{ext}"
                if cand in idx.file_set:
                    result = cand
                    break
            if result is None:
                for bf in barrels:
                    cand_bf = f"{norm}/{bf}" if norm else bf
                    if cand_bf in idx.file_set:
                        result = cand_bf
                        break
            if result is None:
                result = idx.files_by_suffix.get(raw)
    elif raw and raw in idx.file_set and (not lang_exts or raw.lower().endswith(lang_exts)):
        result = raw

    if result is None and not is_rel_or_slash:
        # Dotted module path (Python / C# namespace) or angle-bracket header/library filename
        clean_mod = raw.lstrip(".")
        parts = [p for p in clean_mod.split(".") if p]
        if relative_level > 0:
            base_dir = PurePosixPath(source_file).parent
            for _ in range(relative_level - 1):
                base_dir = base_dir.parent
            base_parts = () if base_dir.parts == (".",) else base_dir.parts
            rel_path = "/".join((*base_parts, *parts))
            if rel_path:
                for ext in exts:
                    cand = f"{rel_path}{ext}"
                    if cand in idx.file_set:
                        result = cand
                        break
            if result is None:
                for bf in barrels:
                    cand_bf = f"{rel_path}/{bf}" if rel_path else bf
                    if cand_bf in idx.file_set:
                        result = cand_bf
                        break
            if result is None and lang_exts and raw.lower().endswith(lang_exts):
                result = idx.files_by_suffix.get(raw)
        else:
            mod_slash = "/".join(parts)
            if mod_slash:
                for ext in exts:
                    cand = f"{mod_slash}{ext}"
                    if cand in idx.file_set:
                        result = cand
                        break
                if result is None:
                    for bf in barrels:
                        cand_bf = f"{mod_slash}/{bf}"
                        if cand_bf in idx.file_set:
                            result = cand_bf
                            break
                if result is None:
                    best_fp: Optional[str] = None
                    ext_groups: tuple[tuple[str, ...], ...] = (
                        (lang_exts, tuple(e for e in exts if e not in lang_exts))
                        if lang_exts
                        else (exts,)
                    )
                    for grp in ext_groups:
                        for ext in grp:
                            cand = idx.files_by_suffix.get(f"{mod_slash}{ext}")
                            if cand is not None and (best_fp is None or cand < best_fp):
                                best_fp = cand
                        if best_fp is not None:
                            break
                    if best_fp is None:
                        for bf in barrels:
                            cand = idx.files_by_suffix.get(f"{mod_slash}/{bf}")
                            if cand is not None and (best_fp is None or cand < best_fp):
                                best_fp = cand
                    result = best_fp
            if result is None and lang_exts and raw.lower().endswith(lang_exts):
                result = idx.files_by_suffix.get(raw)

    if resolve_cache is not None and cache_key is not None:
        resolve_cache[cache_key] = result
    return result


def _pass2_imports(
    idx: _WorkspaceIndex,
    registry: GrammarRegistry,
    syn_edges: dict[str, list[ResolvedEdgeRow]],
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[list[ImportBindingRow], dict[str, dict[str, ImportBindingRow]]]:
    """Pass 2: Resolve import_bindings, emit IMPORTS edges, and expand multi-hop barrels (max 8 rounds)."""
    all_exts = tuple(sorted(registry.indexed_extensions()))
    code_exts = tuple(
        sorted(
            {
                e.lower()
                for rl in registry.all_languages()
                if rl.spec.is_code_domain
                for e in (
                    *rl.spec.extensions,
                    *rl.spec.symbol_folding.header_extensions,
                    *rl.spec.symbol_folding.impl_extensions,
                )
                if e
            }
        )
    )
    barrels = tuple(sorted(registry.all_barrel_filenames()))
    lang_exts_cache: dict[str, tuple[str, ...]] = {}
    eff_exts_cache: dict[tuple[str, bool], tuple[str, ...]] = {}
    bindings_by_file: dict[str, dict[str, ImportBindingRow]] = {}
    import_edge_idx: dict[tuple[str, str], int] = {}
    resolve_cache: _ResolveCache = {}

    for f_idx, fp in enumerate(sorted(idx.files.keys())):
        if cancel_token is not None and (f_idx & 31) == 0:
            cancel_token.raise_if_cancelled()
        rec = idx.files[fp]
        lang_exts = lang_exts_cache.get(rec.language)
        if lang_exts is None:
            reg_lang = registry.get_language_by_id(rec.language)
            if reg_lang is not None:
                lang_exts = tuple(
                    sorted(
                        {
                            e.lower()
                            for e in (
                                *reg_lang.spec.extensions,
                                *reg_lang.spec.symbol_folding.header_extensions,
                                *reg_lang.spec.symbol_folding.impl_extensions,
                            )
                            if e
                        }
                    )
                )
            else:
                lang_exts = ()
            lang_exts_cache[rec.language] = lang_exts
        eff_key = (rec.language, rec.is_code_domain)
        exts = eff_exts_cache.get(eff_key)
        if exts is None:
            base_exts = code_exts if rec.is_code_domain else all_exts
            exts = (*lang_exts, *(e for e in base_exts if e not in lang_exts)) if lang_exts else base_exts
            eff_exts_cache[eff_key] = exts
        f_map = bindings_by_file.setdefault(fp, {})
        f_edges = syn_edges.setdefault(fp, [])
        file_scope_id = f"{fp}::__file__"
        for imp in rec.imports:
            is_wild = "wildcard" in imp.flags
            is_reexp = "reexport" in imp.flags
            t_expr = imp.target_expr.strip()
            sym_part: Optional[str] = None
            mod_part = t_expr
            if ":" in t_expr and "::" not in t_expr and not t_expr.startswith(":"):
                mod_part, sym_part = t_expr.split(":", 1)
            elif is_wild and mod_part.endswith(".*"):
                mod_part = mod_part[:-1]
                sym_part = "*"
            target_file = _resolve_module_file(
                fp,
                mod_part,
                imp.relative_level,
                idx,
                exts,
                barrels,
                lang_exts=lang_exts,
                resolve_cache=resolve_cache,
            )
            if target_file is None and "." in mod_part and not (lang_exts and mod_part.lower().endswith(lang_exts)):
                parent_mod, maybe_sym = mod_part.rsplit(".", 1)
                if parent_mod.strip(".") or imp.relative_level > 0:
                    cand_file = _resolve_module_file(
                        fp,
                        parent_mod,
                        imp.relative_level,
                        idx,
                        exts,
                        barrels,
                        lang_exts=lang_exts,
                        resolve_cache=resolve_cache,
                    )
                    if cand_file is not None:
                        target_file = cand_file
                        sym_part = maybe_sym

            if is_wild and (not imp.local_alias or imp.local_alias == "*"):
                alias_key = f"*:{mod_part or t_expr}"
            else:
                alias_key = imp.local_alias or t_expr

            target_ids: list[str] = []
            if target_file is not None:
                if is_wild or sym_part in (None, "*", "default"):
                    for s in idx.syms_by_file.get(target_file, ()):
                        if s.parent_id is None:
                            target_ids.append(s.symbol_id)
                    status = ResolutionStatus.RESOLVED
                else:
                    matched = idx.syms_by_file_name.get((target_file, sym_part), [])
                    if matched:
                        target_ids = [s.symbol_id for s in matched]
                        status = ResolutionStatus.RESOLVED
                    else:
                        status = ResolutionStatus.UNRESOLVED
                import_edge_idx[(fp, alias_key)] = len(f_edges)
                f_edges.append(
                    ResolvedEdgeRow(
                        source_file=fp, is_synthetic=True, edge_ord=len(f_edges), target_ord=0,
                        source_id=file_scope_id, target_id=f"{target_file}::__file__", target_file=target_file,
                        edge_kind=EdgeKind.IMPORTS, is_code_edge=rec.is_code_domain,
                        target_expr=t_expr, arg_count=None, resolution_status=status, span=imp.span,
                    )
                )
            else:
                import_edge_idx.pop((fp, alias_key), None)
                status = ResolutionStatus.UNRESOLVED if imp.relative_level > 0 else ResolutionStatus.EXTERNAL

            f_map[alias_key] = ImportBindingRow(
                source_file=fp, local_alias=alias_key, target_expr=t_expr,
                is_wildcard=is_wild, is_reexport=is_reexp,
                target_file=target_file, target_ids=tuple(target_ids), resolution_status=status,
            )

    # Multi-hop barrel & non-barrel facade fixed-point expansion (max 8 rounds, cycle-safe)
    barrel_or_reexport_files: set[str] = set()
    for fp, f_map in bindings_by_file.items():
        rec = idx.files.get(fp)
        if (rec is not None and rec.is_barrel) or any(b.is_reexport for b in f_map.values()):
            barrel_or_reexport_files.add(fp)

    hub_referrers = [
        (ref_fp, f_map)
        for ref_fp, f_map in bindings_by_file.items()
        if any(
            (b.is_wildcard and b.target_file in barrel_or_reexport_files)
            or (
                not b.is_wildcard
                and b.target_file is not None
                and not (b.resolution_status == ResolutionStatus.RESOLVED and b.target_ids)
                and bool(bindings_by_file.get(b.target_file))
            )
            for b in f_map.values()
        )
    ]
    if hub_referrers:
        for _round in range(_MAX_BARREL_ROUNDS):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            changed = False
            for ref_fp, f_map in hub_referrers:
                for alias_key, b in list(f_map.items()):
                    if b.target_file is None:
                        continue
                    tgt_binds = bindings_by_file.get(b.target_file)
                    if not tgt_binds:
                        continue
                    if b.is_wildcard:
                        if b.target_file not in barrel_or_reexport_files:
                            continue
                        tgt_rec = idx.files.get(b.target_file)
                        expanded: list[str] = list(b.target_ids)
                        for tb in tgt_binds.values():
                            if tb.is_reexport or (tgt_rec is not None and tgt_rec.is_barrel):
                                expanded.extend(tb.target_ids)
                        dedup = tuple(dict.fromkeys(expanded))
                        if len(dedup) > len(b.target_ids):
                            f_map[alias_key] = ImportBindingRow(
                                b.source_file, b.local_alias, b.target_expr, b.is_wildcard, b.is_reexport,
                                b.target_file, dedup, ResolutionStatus.RESOLVED,
                            )
                            e_idx = import_edge_idx.get((ref_fp, alias_key))
                            if e_idx is not None:
                                syn_edges[ref_fp][e_idx] = replace(
                                    syn_edges[ref_fp][e_idx], resolution_status=ResolutionStatus.RESOLVED
                                )
                            changed = True
                        continue
                    if b.resolution_status == ResolutionStatus.RESOLVED and b.target_ids:
                        continue
                    sym_want = b.target_expr.rsplit(":", 1)[-1] if ":" in b.target_expr else b.target_expr.rsplit(".", 1)[-1]
                    found_ids: list[str] = []
                    if sym_want in tgt_binds and tgt_binds[sym_want].target_ids:
                        found_ids.extend(tgt_binds[sym_want].target_ids)
                    elif b.target_file in barrel_or_reexport_files:
                        for tb in tgt_binds.values():
                            if not tb.is_wildcard:
                                continue
                            if tb.target_file is not None:
                                for s in idx.syms_by_file_name.get((tb.target_file, sym_want), ()):
                                    found_ids.append(s.symbol_id)
                            for tid in tb.target_ids:
                                tsym = idx.sym_by_id.get(tid)
                                if tsym is not None and tsym.name == sym_want:
                                    found_ids.append(tid)
                    if found_ids:
                        f_map[alias_key] = ImportBindingRow(
                            b.source_file, b.local_alias, b.target_expr, b.is_wildcard, b.is_reexport,
                            b.target_file, tuple(dict.fromkeys(found_ids)), ResolutionStatus.RESOLVED,
                        )
                        e_idx = import_edge_idx.get((ref_fp, alias_key))
                        if e_idx is not None:
                            syn_edges[ref_fp][e_idx] = replace(
                                syn_edges[ref_fp][e_idx], resolution_status=ResolutionStatus.RESOLVED
                            )
                        changed = True
            if not changed:
                break

    all_rows = [row for fp in sorted(bindings_by_file.keys()) for row in bindings_by_file[fp].values()]
    return (all_rows, bindings_by_file)


def _resolve_type_name(
    raw_name: str,
    source_file: str,
    idx: _WorkspaceIndex,
    bindings: Mapping[str, ImportBindingRow],
) -> Optional[str]:
    """Deterministically resolve a type name or base expression to a type symbol_id."""
    cleaned = strip_angle_generics(raw_name.strip(), preserve_unmatched_gt=True).split("[", 1)[0].strip()
    if not cleaned:
        return None
    short = cleaned.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
    for s in idx.syms_by_file_name.get((source_file, short), ()):
        if s.kind in _TYPE_KINDS:
            return s.symbol_id
    if short in bindings:
        for tid in bindings[short].target_ids:
            t_sym = idx.sym_by_id.get(tid)
            if t_sym is not None and t_sym.kind in _TYPE_KINDS:
                return tid
    for b in bindings.values():
        if b.is_wildcard and (b.target_file is not None or b.target_ids):
            if b.target_file is not None:
                for s in idx.syms_by_file_name.get((b.target_file, short), ()):
                    if s.kind in _TYPE_KINDS:
                        return s.symbol_id
            for tid in b.target_ids:
                t_sym = idx.sym_by_id.get(tid)
                if t_sym is not None and t_sym.kind in _TYPE_KINDS and t_sym.name == short:
                    return tid
    global_types = [s for s in idx.syms_by_name.get(short, ()) if s.kind in _TYPE_KINDS]
    if len(global_types) == 1:
        return global_types[0].symbol_id
    return None


@dataclass(frozen=True, slots=True)
class _TypeHierarchyContext:
    """Pass 3 declaration-order MRO and field-type lookup table."""

    direct_bases: Mapping[str, tuple[str, ...]]
    field_types: Mapping[tuple[str, str], str]
    _mro_cache: dict[tuple[str, bool], tuple[str, ...]] = field(default_factory=dict)

    def mro_ancestors(self, type_id: str, *, include_self: bool = True) -> tuple[str, ...]:
        """Left-first BFS MRO over declaration-order direct_bases, cycle-safe and memoized."""
        key = (type_id, include_self)
        cached = self._mro_cache.get(key)
        if cached is not None:
            return cached
        out: list[str] = []
        visited: set[str] = set()
        queue: deque[str] = deque((type_id,)) if include_self else deque(self.direct_bases.get(type_id, ()))
        while queue:
            cur = queue.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            out.append(cur)
            for base_id in self.direct_bases.get(cur, ()):
                if base_id not in visited:
                    queue.append(base_id)
        res = tuple(out)
        self._mro_cache[key] = res
        return res


def _pass3_type_dag_and_fields(
    idx: _WorkspaceIndex,
    bindings_by_file: Mapping[str, Mapping[str, ImportBindingRow]],
    partial_peers: Mapping[str, list[str]],
    cancel_token: Optional[CancellationToken] = None,
) -> _TypeHierarchyContext:
    """Pass 3: Build declaration-order direct_bases graph and resolve field types."""
    direct_bases: dict[str, tuple[str, ...]] = {}
    field_types: dict[tuple[str, str], str] = {}

    for sym_idx, sym in enumerate(idx.sym_by_id.values()):
        if cancel_token is not None and (sym_idx & 1023) == 0:
            cancel_token.raise_if_cancelled()
        if sym.kind not in _TYPE_KINDS:
            continue
        f_binds = bindings_by_file.get(sym.file_path, {})
        resolved_bases: list[str] = []
        for base_expr in sym.bases:
            b_id = _resolve_type_name(base_expr, sym.file_path, idx, f_binds)
            if b_id is not None and b_id != sym.symbol_id and b_id not in resolved_bases:
                resolved_bases.append(b_id)
        for peer_id in partial_peers.get(sym.symbol_id, ()):
            peer_sym = idx.sym_by_id.get(peer_id)
            if peer_sym is None:
                continue
            p_binds = bindings_by_file.get(peer_sym.file_path, {})
            for base_expr in peer_sym.bases:
                b_id = _resolve_type_name(base_expr, peer_sym.file_path, idx, p_binds)
                if b_id is not None and b_id != sym.symbol_id and b_id not in resolved_bases:
                    resolved_bases.append(b_id)
        direct_bases[sym.symbol_id] = tuple(resolved_bases)

        for ch in idx.children_by_parent.get(sym.symbol_id, ()):
            if ch.type_expr:
                f_tid = _resolve_type_name(ch.type_expr, sym.file_path, idx, f_binds)
                if f_tid is not None:
                    field_types[(sym.symbol_id, ch.name)] = f_tid

    return _TypeHierarchyContext(direct_bases=direct_bases, field_types=field_types)


def _enclosing_type_id(source_id: str, idx: _WorkspaceIndex) -> Optional[str]:
    cur = idx.sym_by_id.get(source_id)
    while cur is not None:
        if cur.kind in _TYPE_KINDS:
            return cur.symbol_id
        cur = idx.sym_by_id.get(cur.parent_id) if cur.parent_id is not None else None
    return None


def _disambiguate_candidates(
    candidates: list[LinkSymbolHeader],
    arg_count: Optional[int],
) -> tuple[ResolutionStatus, tuple[str, ...]]:
    """Apply zero-heuristic disambiguation + integer arg_count overload matching."""
    if not candidates:
        return (ResolutionStatus.UNRESOLVED, ())
    if len(candidates) == 1:
        return (ResolutionStatus.RESOLVED, (candidates[0].symbol_id,))
    # Check if all candidates share the same parent type/FQN (overload group)
    distinct_fqns = {(c.file_path, c.fqn) for c in candidates}
    if len(distinct_fqns) == 1 and all(c.kind in _CALLABLE_KINDS for c in candidates):
        if arg_count is not None:
            matched = [c for c in candidates if c.arg_count == arg_count]
            if len(matched) == 1:
                return (ResolutionStatus.RESOLVED, (matched[0].symbol_id,))
            if len(matched) > 1:
                return (ResolutionStatus.OVERLOAD_GROUP, tuple(c.symbol_id for c in matched))
        return (ResolutionStatus.OVERLOAD_GROUP, tuple(c.symbol_id for c in candidates))
    return (ResolutionStatus.AMBIGUOUS, ())


def _lookup_member_on_type(
    type_id: str,
    member_name: str,
    idx: _WorkspaceIndex,
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
    *,
    include_self: bool = True,
) -> list[LinkSymbolHeader]:
    for anc_id in hierarchy.mro_ancestors(type_id, include_self=include_self):
        direct = idx.children_by_parent_name.get((anc_id, member_name))
        peers = partial_peers.get(anc_id)
        if not peers:
            if direct:
                return direct
            continue
        found: list[LinkSymbolHeader] = list(direct) if direct else []
        for peer_id in peers:
            p_hits = idx.children_by_parent_name.get((peer_id, member_name))
            if p_hits:
                found.extend(p_hits)
        if found:
            return found
    return []


def _lookup_field_type_ids(
    type_id: str,
    field_name: str,
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
) -> list[str]:
    """Resolve typed field target type IDs across MRO ancestors and partial class peers."""
    for anc_id in hierarchy.mro_ancestors(type_id, include_self=True):
        found: list[str] = []
        direct_ft = hierarchy.field_types.get((anc_id, field_name))
        if direct_ft is not None:
            found.append(direct_ft)
        peers = partial_peers.get(anc_id)
        if peers:
            for peer_id in peers:
                p_ft = hierarchy.field_types.get((peer_id, field_name))
                if p_ft is not None and p_ft not in found:
                    found.append(p_ft)
        if found:
            return found
    return []


def _resolve_member_chain(
    start_type_ids: Sequence[str],
    chain_parts: Sequence[str],
    idx: _WorkspaceIndex,
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
) -> list[LinkSymbolHeader]:
    """Walk multi-segment member chains (nested types and typed fields) starting from type IDs."""
    if not start_type_ids or not chain_parts:
        return []
    cur_tids: list[str] = list(start_type_ids)
    last_idx = len(chain_parts) - 1
    for seg_i, seg_name in enumerate(chain_parts):
        step_hits: list[LinkSymbolHeader] = []
        seen_hits: set[str] = set()
        for tid in cur_tids:
            for h in _lookup_member_on_type(tid, seg_name, idx, hierarchy, partial_peers, include_self=True):
                if h.symbol_id not in seen_hits:
                    seen_hits.add(h.symbol_id)
                    step_hits.append(h)
        if not step_hits:
            return []
        if seg_i == last_idx:
            return step_hits
        next_tids: list[str] = []
        seen_next: set[str] = set()
        for h in step_hits:
            cand_tid: Optional[str] = None
            if h.kind in _TYPE_KINDS:
                cand_tid = h.symbol_id
            elif h.parent_id is not None:
                cand_tid = hierarchy.field_types.get((h.parent_id, h.name))
            if cand_tid is not None and cand_tid not in seen_next:
                seen_next.add(cand_tid)
                next_tids.append(cand_tid)
        if not next_tids:
            return []
        cur_tids = next_tids
    return []


@dataclass(frozen=True, slots=True)
class _WildcardLookup:
    """Pre-filtered, per-file indexed wildcard import binding for O(1) lookup."""

    target_file: Optional[str]
    by_fqn: Mapping[str, list[LinkSymbolHeader]]
    by_name: Mapping[str, list[LinkSymbolHeader]]


def _is_named_symbol_import(b: ImportBindingRow, idx: _WorkspaceIndex) -> bool:
    """Return True if b imports a specific named symbol (e.g. 'from a import Child'), not a whole module."""
    if b.is_wildcard or not b.target_ids:
        return False
    t_expr = b.target_expr.strip()
    if ":" in t_expr and not t_expr.startswith(":"):
        _, sym_p = t_expr.split(":", 1)
        return bool(sym_p and sym_p not in ("*", "default"))
    if "." in t_expr:
        tail = t_expr.rsplit(".", 1)[1]
        if all(
            (s := idx.sym_by_id.get(tid)) is not None and s.name == tail
            for tid in b.target_ids
        ):
            if b.target_file is None:
                return True
            return PurePosixPath(b.target_file).stem != tail
    return False


def _resolve_single_edge(
    file_rec: LinkFileRecord,
    target_expr: str,
    edge_kind: EdgeKind,
    arg_count: Optional[int],
    idx: _WorkspaceIndex,
    bindings: Mapping[str, ImportBindingRow],
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
    self_aliases: frozenset[str],
    super_aliases: frozenset[str],
    active_wildcards: tuple[_WildcardLookup, ...] = (),
    enc_type: Optional[str] = None,
    ref_resolve_cache: Optional[_ResolveCache] = None,
) -> tuple[ResolutionStatus, tuple[str, ...]]:
    """Pass 4: 4-tier lexical / type+MRO+field / import / global-or-anchor waterfall."""
    is_simple_ident = target_expr.isidentifier()
    if is_simple_ident:
        expr = target_expr
    else:
        raw_expr = target_expr.strip().replace("?.", ".").replace("->", ".")
        expr = strip_angle_generics(raw_expr, preserve_unmatched_gt=True)
        if not expr:
            return (ResolutionStatus.UNRESOLVED, ())

    # Base class edge (INHERITS / IMPLEMENTS)
    if edge_kind in (EdgeKind.INHERITS, EdgeKind.IMPLEMENTS):
        t_id = _resolve_type_name(expr, file_rec.file_path, idx, bindings)
        if t_id is not None:
            return (ResolutionStatus.RESOLVED, (t_id,))
        return (ResolutionStatus.EXTERNAL, ())

    if is_simple_ident:
        norm_expr = expr
        parts = [expr]
    else:
        # File-anchor or Markdown relative link reference (e.g. ./vfs.md#L10, spec.md, or path#Symbol)
        if edge_kind == EdgeKind.REFERENCES and (
            "/" in expr or "#" in expr or (not file_rec.is_code_domain and "." in expr)
        ):
            path_part, anchor = (expr.split("#", 1) if "#" in expr else (expr, ""))
            if path_part:
                cand_f = _resolve_module_file(
                    file_rec.file_path, path_part, 1, idx, (), (), resolve_cache=ref_resolve_cache
                )
                if cand_f is None and "%" in path_part:
                    dec_path = unquote(path_part)
                    if dec_path != path_part:
                        cand_f = _resolve_module_file(
                            file_rec.file_path, dec_path, 1, idx, (), (), resolve_cache=ref_resolve_cache
                        )
                if cand_f is not None:
                    if anchor and not anchor.lstrip("L").split("-", 1)[0].isdigit():
                        by_f = idx.syms_by_file_fqn.get((cand_f, anchor)) or idx.syms_by_file_name.get((cand_f, anchor))
                        if by_f:
                            return _disambiguate_candidates(by_f, arg_count)
                    return (ResolutionStatus.RESOLVED, (f"{cand_f}::__file__",))

        norm_expr = expr.replace("::", ".") if "::" in expr else expr
        parts = [p.strip() for p in norm_expr.split(".") if p.strip()]
        if not parts:
            return (ResolutionStatus.UNRESOLVED, ())

    # Tier 2 (explicit receiver: self.m / self.field.m / super.m)
    if len(parts) >= 2 and enc_type is not None:
        head = parts[0].split("(", 1)[0]
        if head in self_aliases:
            if len(parts) == 2:
                found = _lookup_member_on_type(enc_type, parts[1], idx, hierarchy, partial_peers, include_self=True)
                if found:
                    return _disambiguate_candidates(found, arg_count)
            elif len(parts) >= 3:
                f_types = _lookup_field_type_ids(enc_type, parts[1], hierarchy, partial_peers)
                if f_types:
                    found = _resolve_member_chain(f_types, parts[2:], idx, hierarchy, partial_peers)
                    if found:
                        return _disambiguate_candidates(found, arg_count)
        elif head in super_aliases and len(parts) == 2:
            found = _lookup_member_on_type(enc_type, parts[1], idx, hierarchy, partial_peers, include_self=False)
            if found:
                return _disambiguate_candidates(found, arg_count)

    # Tier 1 (same-file lexical scope / enclosing type implicit member)
    if len(parts) == 1:
        name = parts[0]
        if enc_type is not None:
            found = _lookup_member_on_type(enc_type, name, idx, hierarchy, partial_peers, include_self=True)
            if found:
                return _disambiguate_candidates(found, arg_count)
        local_hits = idx.syms_by_file_name.get((file_rec.file_path, name), [])
        if local_hits:
            return _disambiguate_candidates(local_hits, arg_count)
    else:
        local_fqn = idx.syms_by_file_fqn.get((file_rec.file_path, expr), []) or idx.syms_by_file_fqn.get((file_rec.file_path, norm_expr), [])
        if local_fqn:
            return _disambiguate_candidates(local_fqn, arg_count)

    # Tier 3 (Pass 2 import_bindings)
    head = parts[0]
    if head in bindings:
        b = bindings[head]
        if b.resolution_status == ResolutionStatus.EXTERNAL:
            return (ResolutionStatus.EXTERNAL, ())
        if len(parts) == 1 and b.target_ids:
            cands = [idx.sym_by_id[tid] for tid in b.target_ids if tid in idx.sym_by_id]
            return _disambiguate_candidates(cands, arg_count)
        if len(parts) >= 2:
            is_named_sym = _is_named_symbol_import(b, idx)
            chain_parts = parts[1:]
            type_tids = [
                tid
                for tid in b.target_ids
                if (t_sym := idx.sym_by_id.get(tid)) is not None and t_sym.kind in _TYPE_KINDS
            ]
            if is_named_sym:
                if type_tids:
                    found = _resolve_member_chain(type_tids, chain_parts, idx, hierarchy, partial_peers)
                    if found:
                        return _disambiguate_candidates(found, arg_count)
                    return (ResolutionStatus.UNRESOLVED, ())
            if b.target_file is not None:
                sub_name = ".".join(chain_parts)
                hits = idx.syms_by_file_fqn.get((b.target_file, sub_name)) or idx.syms_by_file_name.get((b.target_file, parts[-1]))
                if hits:
                    return _disambiguate_candidates(hits, arg_count)
            if not is_named_sym and type_tids:
                found = _resolve_member_chain(type_tids, chain_parts, idx, hierarchy, partial_peers)
                if found:
                    return _disambiguate_candidates(found, arg_count)

    # Wildcard imports (pre-filtered & pre-indexed per file)
    for wl in active_wildcards:
        if wl.target_file is not None:
            hits = idx.syms_by_file_fqn.get((wl.target_file, norm_expr)) or idx.syms_by_file_name.get((wl.target_file, parts[-1]))
            if hits:
                return _disambiguate_candidates(hits, arg_count)
        if wl.by_fqn or wl.by_name:
            f_hits = wl.by_fqn.get(norm_expr)
            n_hits = wl.by_name.get(parts[-1])
            if f_hits and n_hits:
                seen_wb: set[str] = set()
                wb_hits: list[LinkSymbolHeader] = []
                for s in (*f_hits, *n_hits):
                    if s.symbol_id not in seen_wb:
                        seen_wb.add(s.symbol_id)
                        wb_hits.append(s)
                return _disambiguate_candidates(wb_hits, arg_count)
            wb_one = f_hits or n_hits
            if wb_one:
                return _disambiguate_candidates(wb_one, arg_count)

    # Tier 4 (global FQN or unique symbol match; 2+ unrelated -> AMBIGUOUS)
    fqn_hits = idx.syms_by_fqn.get(expr) or idx.syms_by_fqn.get(norm_expr)
    if fqn_hits:
        return _disambiguate_candidates(fqn_hits, arg_count)
    if len(parts) == 1:
        name_hits = idx.syms_by_name.get(parts[0], [])
        if name_hits:
            return _disambiguate_candidates(name_hits, arg_count)
    else:
        dot_hits = idx.syms_by_dot_suffix.get(norm_expr)
        cpp_hits = idx.syms_by_cpp_suffix.get(expr)
        if dot_hits and cpp_hits:
            seen_suf: set[str] = set()
            suff_hits: list[LinkSymbolHeader] = []
            for s in (*dot_hits, *cpp_hits):
                if s.symbol_id not in seen_suf:
                    seen_suf.add(s.symbol_id)
                    suff_hits.append(s)
            return _disambiguate_candidates(suff_hits, arg_count)
        suff_one = dot_hits or cpp_hits
        if suff_one:
            return _disambiguate_candidates(suff_one, arg_count)
    return (ResolutionStatus.UNRESOLVED, ())


def _expand_resolved_edges(
    file_rec: LinkFileRecord,
    idx: _WorkspaceIndex,
    bindings: Mapping[str, ImportBindingRow],
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
    registry: GrammarRegistry,
    syn_edges: list[ResolvedEdgeRow],
    ref_resolve_cache: Optional[_ResolveCache] = None,
) -> tuple[ResolvedEdgeRow, ...]:
    reg_lang = registry.get_language_by_id(file_rec.language)
    self_al = frozenset(reg_lang.spec.receiver_aliases.self_aliases) if reg_lang is not None else frozenset()
    super_al = frozenset(reg_lang.spec.receiver_aliases.super_aliases) if reg_lang is not None else frozenset()

    active_wl_list: list[_WildcardLookup] = []
    for b in bindings.values():
        if not b.is_wildcard or (b.target_file is None and not b.target_ids):
            continue
        by_fqn: dict[str, list[LinkSymbolHeader]] = {}
        by_name: dict[str, list[LinkSymbolHeader]] = {}
        for tid in b.target_ids:
            sym = idx.sym_by_id.get(tid)
            if sym is not None:
                by_fqn.setdefault(sym.fqn, []).append(sym)
                by_name.setdefault(sym.name, []).append(sym)
        active_wl_list.append(_WildcardLookup(b.target_file, by_fqn, by_name))
    active_wildcards = tuple(active_wl_list)

    enc_type_cache: dict[str, Optional[str]] = {}
    call_cache: dict[tuple[Optional[str], EdgeKind, str, Optional[int]], tuple[ResolutionStatus, tuple[str, ...]]] = {}
    out: list[ResolvedEdgeRow] = []
    fp = file_rec.file_path
    is_code_dom = file_rec.is_code_domain
    if file_rec.outgoing_edges:
        edge_iter = (
            (e_ord, e.source_id, e.target_expr, e.kind, is_code_dom and e.kind != EdgeKind.REFERENCES, e.span, e.arg_count, e.snippet)
            for e_ord, e in enumerate(file_rec.outgoing_edges)
        )
    else:
        edge_iter = (
            (re_.edge_ord, re_.source_id, re_.target_expr, re_.kind, re_.is_code_edge, re_.span, re_.arg_count, re_.snippet)
            for re_ in file_rec.raw_edges
        )
    for edge_ord, src_id, t_expr, e_kind, is_code_e, e_span, e_arg_cnt, e_snip in edge_iter:
        if src_id in enc_type_cache:
            enc_type = enc_type_cache[src_id]
        else:
            enc_type = _enclosing_type_id(src_id, idx)
            enc_type_cache[src_id] = enc_type
        c_key = (enc_type, e_kind, t_expr, e_arg_cnt)
        cached_res = call_cache.get(c_key)
        if cached_res is None:
            cached_res = _resolve_single_edge(
                file_rec,
                t_expr,
                e_kind,
                e_arg_cnt,
                idx,
                bindings,
                hierarchy,
                partial_peers,
                self_al,
                super_al,
                active_wildcards,
                enc_type,
                ref_resolve_cache,
            )
            call_cache[c_key] = cached_res
        status, target_ids = cached_res
        if not target_ids:
            out.append(
                ResolvedEdgeRow(
                    fp, False, edge_ord, 0, src_id,
                    None, None, e_kind, is_code_e, t_expr,
                    e_arg_cnt, status, e_span, e_snip,
                )
            )
            continue
        for t_ord, tid in enumerate(target_ids):
            t_file = tid.split("::", 1)[0] if "::" in tid else None
            out.append(
                ResolvedEdgeRow(
                    fp, False, edge_ord, t_ord, src_id,
                    tid, t_file, e_kind, is_code_e, t_expr,
                    e_arg_cnt, status, e_span, e_snip,
                )
            )
    out.extend(syn_edges)
    return tuple(out)


def run_full_4pass_link(
    files: Mapping[str, LinkFileRecord],
    registry: GrammarRegistry,
    *,
    cancel_token: Optional[CancellationToken] = None,
    profiler: Optional[Profiler] = None,
) -> LinkOutcome:
    """Execute complete deterministic 4-Pass linking over all indexed files."""
    with prof_scope_opt(profiler, "Ast/Link4Pass"):
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with prof_scope_opt(profiler, "Ast/LinkBuildIndex"):
            idx = _build_workspace_index(files)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with prof_scope_opt(profiler, "Ast/LinkPass1Fold"):
            folded_rows, syn_edges, partial_peers = _pass1_folding(idx, registry)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with prof_scope_opt(profiler, "Ast/LinkPass2Imports"):
            binding_rows, bindings_by_file = _pass2_imports(idx, registry, syn_edges, cancel_token=cancel_token)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with prof_scope_opt(profiler, "Ast/LinkPass3TypeDag"):
            hierarchy = _pass3_type_dag_and_fields(idx, bindings_by_file, partial_peers, cancel_token=cancel_token)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with prof_scope_opt(profiler, "Ast/LinkPass4Resolve"):
            ref_resolve_cache: _ResolveCache = {}
            edges_by_file: dict[str, tuple[ResolvedEdgeRow, ...]] = {}
            for f_idx, fp in enumerate(sorted(files.keys())):
                if cancel_token is not None and (f_idx & 31) == 0:
                    cancel_token.raise_if_cancelled()
                edges_by_file[fp] = _expand_resolved_edges(
                    files[fp],
                    idx,
                    bindings_by_file.get(fp, {}),
                    hierarchy,
                    partial_peers,
                    registry,
                    syn_edges.get(fp, []),
                    ref_resolve_cache,
                )
        return LinkOutcome(tuple(folded_rows), tuple(binding_rows), edges_by_file)


def _binding_alias_for_import(t_expr: str, local_alias: str, is_wild: bool) -> str:
    mod_part = (
        t_expr.split(":", 1)[0]
        if (":" in t_expr and "::" not in t_expr and not t_expr.startswith(":"))
        else t_expr
    )
    if is_wild and mod_part.endswith(".*"):
        mod_part = mod_part[:-1]
    if is_wild and (not local_alias or local_alias == "*"):
        return f"*:{mod_part or t_expr}"
    return local_alias or t_expr


def run_body_only_link(
    dirty_paths: frozenset[str],
    files: Mapping[str, LinkFileRecord],
    existing_bindings: Mapping[str, Mapping[str, ImportBindingRow]],
    registry: GrammarRegistry,
    *,
    preloaded_partial_peers: Optional[Mapping[str, list[str]]] = None,
    preloaded_pair_decls: Optional[Mapping[str, list[tuple[str, str, str]]]] = None,
    cancel_token: Optional[CancellationToken] = None,
) -> dict[str, tuple[ResolvedEdgeRow, ...]]:
    """Fast-path Pass 4 relinking restricted strictly to body-only modified files (preserves real IMPORTS spans)."""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    idx = _build_workspace_index(files)
    if preloaded_partial_peers is not None:
        partial_peers: Mapping[str, list[str]] = preloaded_partial_peers
        syn_edges: dict[str, list[ResolvedEdgeRow]] = {}
        for fp in sorted(dirty_paths):
            rec = files.get(fp)
            if rec is None:
                continue
            f_edges = syn_edges.setdefault(fp, [])
            for sym in rec.symbols:
                for peer_id in partial_peers.get(sym.symbol_id, ()):
                    peer_sym = idx.sym_by_id.get(peer_id)
                    if peer_sym is None:
                        continue
                    f_edges.append(
                        ResolvedEdgeRow(
                            source_file=fp, is_synthetic=True, edge_ord=len(f_edges), target_ord=0,
                            source_id=sym.symbol_id, target_id=peer_sym.symbol_id, target_file=peer_sym.file_path,
                            edge_kind=EdgeKind.MERGES_WITH, is_code_edge=True,
                            target_expr=peer_sym.fqn, arg_count=None,
                            resolution_status=ResolutionStatus.RESOLVED, span=sym.span,
                        )
                    )
                if preloaded_pair_decls is not None:
                    for impl_id, impl_fp, impl_fqn in preloaded_pair_decls.get(sym.symbol_id, ()):
                        f_edges.append(
                            ResolvedEdgeRow(
                                source_file=fp, is_synthetic=True, edge_ord=len(f_edges), target_ord=0,
                                source_id=sym.symbol_id, target_id=impl_id, target_file=impl_fp,
                                edge_kind=EdgeKind.DECLARES, is_code_edge=True,
                                target_expr=impl_fqn, arg_count=sym.arg_count,
                                resolution_status=ResolutionStatus.RESOLVED, span=sym.span,
                            )
                        )
    else:
        _folded, syn_edges, partial_peers = _pass1_folding(idx, registry)

    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    has_code_or_import_dirty = any(
        (rec := files.get(fp)) is not None and (rec.is_code_domain or bool(rec.imports))
        for fp in dirty_paths
    )
    if has_code_or_import_dirty:
        hierarchy = _pass3_type_dag_and_fields(idx, existing_bindings, partial_peers, cancel_token=cancel_token)
    else:
        hierarchy = _TypeHierarchyContext(direct_bases={}, field_types={})
    ref_resolve_cache: _ResolveCache = {}
    out: dict[str, tuple[ResolvedEdgeRow, ...]] = {}
    for f_idx, fp in enumerate(sorted(dirty_paths)):
        if cancel_token is not None and (f_idx & 31) == 0:
            cancel_token.raise_if_cancelled()
        rec = files.get(fp)
        if rec is None:
            continue
        syn_for_file = [e for e in syn_edges.get(fp, ())]
        f_binds = existing_bindings.get(fp, {})
        emitted_aliases: set[str] = set()
        for imp in rec.imports:
            t_expr = imp.target_expr.strip()
            alias_key = _binding_alias_for_import(t_expr, imp.local_alias, "wildcard" in imp.flags)
            b = f_binds.get(alias_key)
            if b is None or b.target_file is None:
                continue
            emitted_aliases.add(alias_key)
            syn_for_file.append(
                ResolvedEdgeRow(
                    fp, True, len(syn_for_file), 0, f"{fp}::__file__",
                    f"{b.target_file}::__file__", b.target_file, EdgeKind.IMPORTS,
                    rec.is_code_domain, b.target_expr, None, b.resolution_status,
                    imp.span,
                )
            )
        for alias_key, b in f_binds.items():
            if alias_key in emitted_aliases or b.target_file is None:
                continue
            syn_for_file.append(
                ResolvedEdgeRow(
                    fp, True, len(syn_for_file), 0, f"{fp}::__file__",
                    f"{b.target_file}::__file__", b.target_file, EdgeKind.IMPORTS,
                    rec.is_code_domain, b.target_expr, None, b.resolution_status,
                    Span(0, 0, 1, 0, 1, 0),
                )
            )
        out[fp] = _expand_resolved_edges(
            rec, idx, f_binds, hierarchy, partial_peers, registry, syn_for_file, ref_resolve_cache
        )
    return out
