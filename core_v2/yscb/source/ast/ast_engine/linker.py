"""Zero-heuristic 4-Pass deterministic symbol linker integrated with `core.surface.sdk.compile_dag`."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional

from core.surface.sdk import CompiledDag, DagNodeSpec, compile_dag

from .grammar_registry import GrammarRegistry
from .link_types import (
    FoldedGroupRow,
    ImportBindingRow,
    LinkFileRecord,
    LinkRawEdge,
    LinkSymbolHeader,
    ResolvedEdgeRow,
    LinkOutcome,
)
from .models import EdgeKind, ResolutionStatus, Span

_MAX_BARREL_ROUNDS: int = 8
_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})
_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})


@dataclass(frozen=True, slots=True)
class _WorkspaceIndex:
    """In-memory deterministic lookup tables shared across Passes 1-4."""

    files: Mapping[str, LinkFileRecord]
    sym_by_id: dict[str, LinkSymbolHeader]
    syms_by_file: dict[str, tuple[LinkSymbolHeader, ...]]
    syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]]
    syms_by_file_fqn: dict[tuple[str, str], list[LinkSymbolHeader]]
    children_by_parent: dict[str, list[LinkSymbolHeader]]
    syms_by_name: dict[str, list[LinkSymbolHeader]]
    syms_by_fqn: dict[str, list[LinkSymbolHeader]]
    file_set: frozenset[str]


def _build_workspace_index(files: Mapping[str, LinkFileRecord]) -> _WorkspaceIndex:
    sym_by_id: dict[str, LinkSymbolHeader] = {}
    syms_by_file: dict[str, tuple[LinkSymbolHeader, ...]] = {}
    syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    syms_by_file_fqn: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    children_by_parent: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_name: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_fqn: dict[str, list[LinkSymbolHeader]] = {}

    for fp in sorted(files.keys()):
        rec = files[fp]
        syms_by_file[fp] = rec.symbols
        for s in rec.symbols:
            sym_by_id[s.symbol_id] = s
            syms_by_file_name.setdefault((fp, s.name), []).append(s)
            syms_by_file_fqn.setdefault((fp, s.fqn), []).append(s)
            if s.parent_id is not None:
                children_by_parent.setdefault(s.parent_id, []).append(s)
            syms_by_name.setdefault(s.name, []).append(s)
            syms_by_fqn.setdefault(s.fqn, []).append(s)

    return _WorkspaceIndex(
        files=files,
        sym_by_id=sym_by_id,
        syms_by_file=syms_by_file,
        syms_by_file_name=syms_by_file_name,
        syms_by_file_fqn=syms_by_file_fqn,
        children_by_parent=children_by_parent,
        syms_by_name=syms_by_name,
        syms_by_fqn=syms_by_fqn,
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
        for s in idx.sym_by_id.values():
            p = PurePosixPath(s.file_path)
            ext = p.suffix.lower()
            stem = p.stem.lower()
            if ext in hdr_exts:
                by_stem_fqn_hdr.setdefault((stem, s.fqn), []).append(s)
            elif ext in impl_exts:
                by_stem_fqn_impl.setdefault((stem, s.fqn), []).append(s)
        for key, h_list in sorted(by_stem_fqn_hdr.items()):
            i_list = by_stem_fqn_impl.get(key)
            if not i_list:
                continue
            stem, fqn = key
            g_key = f"pair:{stem}::{fqn}"
            for h in h_list:
                folded_rows.append(FoldedGroupRow(g_key, h.symbol_id, h.file_path, False))
            for im in i_list:
                folded_rows.append(FoldedGroupRow(g_key, im.symbol_id, im.file_path, True))
            for h in h_list:
                f_edges = syn_edges.setdefault(h.file_path, [])
                for im in i_list:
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
                            arg_count=None,
                            resolution_status=ResolutionStatus.RESOLVED,
                            span=h.span,
                        )
                    )
    return (folded_rows, syn_edges, partial_peers)


def _resolve_module_file(
    source_file: str,
    mod_expr: str,
    relative_level: int,
    idx: _WorkspaceIndex,
    exts: tuple[str, ...],
    barrels: tuple[str, ...],
) -> Optional[str]:
    """Resolve a module/header import expression against workspace files."""
    src_dir = PurePosixPath(source_file).parent
    raw = mod_expr.strip()
    if not raw:
        return None
    if raw in idx.file_set:
        return raw

    # Relative path (JS/TS ./ ../ or C/C++ header relative)
    if raw.startswith("./") or raw.startswith("../") or "/" in raw:
        cand_base = str((src_dir / raw).as_posix()) if (raw.startswith(".") or not raw.startswith("/")) else raw.lstrip("/")
        norm_parts: list[str] = []
        for seg in cand_base.split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                if norm_parts:
                    norm_parts.pop()
                continue
            norm_parts.append(seg)
        norm = "/".join(norm_parts)
        if norm in idx.file_set:
            return norm
        for ext in exts:
            if f"{norm}{ext}" in idx.file_set:
                return f"{norm}{ext}"
        for bf in barrels:
            if f"{norm}/{bf}" in idx.file_set:
                return f"{norm}/{bf}"
        for fp in idx.file_set:
            if fp.endswith(f"/{raw}") or fp == raw:
                return fp
        return None

    # Dotted module path (Python / C# namespace)
    clean_mod = raw.lstrip(".")
    parts = [p for p in clean_mod.split(".") if p]
    if relative_level > 0:
        base_dir = src_dir
        for _ in range(relative_level - 1):
            base_dir = base_dir.parent
        rel_path = "/".join((*base_dir.parts, *parts)) if base_dir.parts != (".",) else "/".join(parts)
        for ext in exts:
            if f"{rel_path}{ext}" in idx.file_set:
                return f"{rel_path}{ext}"
        for bf in barrels:
            if f"{rel_path}/{bf}" in idx.file_set:
                return f"{rel_path}/{bf}"
        return None

    mod_slash = "/".join(parts)
    if mod_slash:
        for ext in exts:
            if f"{mod_slash}{ext}" in idx.file_set:
                return f"{mod_slash}{ext}"
        for bf in barrels:
            if f"{mod_slash}/{bf}" in idx.file_set:
                return f"{mod_slash}/{bf}"
        for fp in sorted(idx.file_set):
            for ext in exts:
                if fp.endswith(f"/{mod_slash}{ext}"):
                    return fp
            for bf in barrels:
                if fp.endswith(f"/{mod_slash}/{bf}"):
                    return fp
    return None


def _pass2_imports(
    idx: _WorkspaceIndex,
    registry: GrammarRegistry,
    syn_edges: dict[str, list[ResolvedEdgeRow]],
) -> tuple[list[ImportBindingRow], dict[str, dict[str, ImportBindingRow]]]:
    """Pass 2: Resolve import_bindings, emit IMPORTS edges, and expand multi-hop barrels (max 8 rounds)."""
    exts = tuple(sorted(registry.indexed_extensions()))
    barrels = tuple(sorted(registry.all_barrel_filenames()))
    bindings_by_file: dict[str, dict[str, ImportBindingRow]] = {}

    for fp in sorted(idx.files.keys()):
        rec = idx.files[fp]
        f_map = bindings_by_file.setdefault(fp, {})
        f_edges = syn_edges.setdefault(fp, [])
        file_scope_id = f"{fp}::__file__"
        for imp in rec.imports:
            is_wild = "wildcard" in imp.flags
            is_reexp = "reexport" in imp.flags
            t_expr = imp.target_expr.strip()
            sym_part: Optional[str] = None
            mod_part = t_expr
            if ":" in t_expr and not t_expr.startswith(":"):
                mod_part, sym_part = t_expr.split(":", 1)
            target_file = _resolve_module_file(fp, mod_part, imp.relative_level, idx, exts, barrels)
            if target_file is None and "." in mod_part and not mod_part.endswith(exts):
                parent_mod, maybe_sym = mod_part.rsplit(".", 1)
                if parent_mod.strip("."):
                    cand_file = _resolve_module_file(fp, parent_mod, imp.relative_level, idx, exts, barrels)
                    if cand_file is not None:
                        target_file = cand_file
                        sym_part = maybe_sym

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
                f_edges.append(
                    ResolvedEdgeRow(
                        source_file=fp, is_synthetic=True, edge_ord=len(f_edges), target_ord=0,
                        source_id=file_scope_id, target_id=f"{target_file}::__file__", target_file=target_file,
                        edge_kind=EdgeKind.IMPORTS, is_code_edge=rec.is_code_domain,
                        target_expr=t_expr, arg_count=None, resolution_status=status, span=imp.span,
                    )
                )
            else:
                status = ResolutionStatus.UNRESOLVED if imp.relative_level > 0 else ResolutionStatus.EXTERNAL

            alias_key = imp.local_alias or t_expr
            f_map[alias_key] = ImportBindingRow(
                source_file=fp, local_alias=alias_key, target_expr=t_expr,
                is_wildcard=is_wild, is_reexport=is_reexp,
                target_file=target_file, target_ids=tuple(target_ids), resolution_status=status,
            )

    # Multi-hop barrel fixed-point expansion (max 8 rounds, cycle-safe)
    for _round in range(_MAX_BARREL_ROUNDS):
        changed = False
        for fp, f_map in bindings_by_file.items():
            for alias_key, b in list(f_map.items()):
                if b.target_file is None or b.resolution_status == ResolutionStatus.RESOLVED and b.target_ids:
                    continue
                tgt_rec = idx.files.get(b.target_file)
                if tgt_rec is None or not tgt_rec.is_barrel:
                    continue
                sym_want = b.target_expr.rsplit(":", 1)[-1] if ":" in b.target_expr else b.target_expr.rsplit(".", 1)[-1]
                tgt_binds = bindings_by_file.get(b.target_file, {})
                found_ids: list[str] = []
                if sym_want in tgt_binds and tgt_binds[sym_want].target_ids:
                    found_ids.extend(tgt_binds[sym_want].target_ids)
                else:
                    for tb in tgt_binds.values():
                        if tb.is_wildcard and tb.target_file is not None:
                            for s in idx.syms_by_file_name.get((tb.target_file, sym_want), ()):
                                found_ids.append(s.symbol_id)
                if found_ids:
                    f_map[alias_key] = ImportBindingRow(
                        b.source_file, b.local_alias, b.target_expr, b.is_wildcard, b.is_reexport,
                        b.target_file, tuple(dict.fromkeys(found_ids)), ResolutionStatus.RESOLVED,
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
    cleaned = raw_name.strip().split("[", 1)[0].split("<", 1)[0].strip()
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
        if b.is_wildcard and b.target_file is not None:
            for s in idx.syms_by_file_name.get((b.target_file, short), ()):
                if s.kind in _TYPE_KINDS:
                    return s.symbol_id
    global_types = [s for s in idx.syms_by_name.get(short, ()) if s.kind in _TYPE_KINDS]
    if len(global_types) == 1:
        return global_types[0].symbol_id
    return None


@dataclass(frozen=True, slots=True)
class _TypeHierarchyContext:
    """Pass 3 compiled Type DAG, declaration-order MRO, and field-type lookup table."""

    dag: CompiledDag[str]
    direct_bases: Mapping[str, tuple[str, ...]]
    field_types: Mapping[tuple[str, str], str]

    def mro_ancestors(self, type_id: str, *, include_self: bool = True) -> tuple[str, ...]:
        """Left-first BFS/DFS MRO over declaration-order direct_bases, cycle-safe."""
        out: list[str] = []
        visited: set[str] = set()
        queue: list[str] = [type_id] if include_self else list(self.direct_bases.get(type_id, ()))
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            out.append(cur)
            for base_id in self.direct_bases.get(cur, ()):
                if base_id not in visited:
                    queue.append(base_id)
        return tuple(out)


def _pass3_type_dag_and_fields(
    idx: _WorkspaceIndex,
    bindings_by_file: Mapping[str, Mapping[str, ImportBindingRow]],
    partial_peers: Mapping[str, list[str]],
) -> _TypeHierarchyContext:
    """Pass 3: Compile acyclic Type DAG via core.surface.sdk.compile_dag and resolve field types."""
    dag_specs: list[DagNodeSpec[str]] = []
    direct_bases: dict[str, tuple[str, ...]] = {}
    field_types: dict[tuple[str, str], str] = {}

    for sym in idx.sym_by_id.values():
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
        dag_specs.append(DagNodeSpec(id=sym.symbol_id, after=tuple(resolved_bases)))

        for ch in idx.children_by_parent.get(sym.symbol_id, ()):
            if ch.type_expr:
                f_tid = _resolve_type_name(ch.type_expr, sym.file_path, idx, f_binds)
                if f_tid is not None:
                    field_types[(sym.symbol_id, ch.name)] = f_tid

    compiled = compile_dag(dag_specs, missing_target="ignore", on_cycle="append_remaining")
    return _TypeHierarchyContext(dag=compiled, direct_bases=direct_bases, field_types=field_types)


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
        found = [c for c in idx.children_by_parent.get(anc_id, ()) if c.name == member_name]
        for peer_id in partial_peers.get(anc_id, ()):
            found.extend(c for c in idx.children_by_parent.get(peer_id, ()) if c.name == member_name)
        if found:
            return found
    return []


def _resolve_single_edge(
    file_rec: LinkFileRecord,
    edge: LinkRawEdge,
    idx: _WorkspaceIndex,
    bindings: Mapping[str, ImportBindingRow],
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
    self_aliases: frozenset[str],
    super_aliases: frozenset[str],
) -> tuple[ResolutionStatus, tuple[str, ...]]:
    """Pass 4: 4-tier lexical / type+MRO+field / import / global-or-anchor waterfall."""
    expr = edge.target_expr.strip().replace("?.", ".").replace("->", ".")
    if not expr:
        return (ResolutionStatus.UNRESOLVED, ())

    # Base class edge (INHERITS / IMPLEMENTS)
    if edge.kind in (EdgeKind.INHERITS, EdgeKind.IMPLEMENTS):
        t_id = _resolve_type_name(expr, file_rec.file_path, idx, bindings)
        if t_id is not None:
            return (ResolutionStatus.RESOLVED, (t_id,))
        return (ResolutionStatus.EXTERNAL, ())

    # File-anchor or Markdown relative link reference (e.g. ./vfs.md#L10 or path#Symbol)
    if edge.kind == EdgeKind.REFERENCES and ("/" in expr or "#" in expr):
        path_part, anchor = (expr.split("#", 1) if "#" in expr else (expr, ""))
        if path_part:
            cand_f = _resolve_module_file(file_rec.file_path, path_part, 1, idx, (), ())
            if cand_f is not None:
                if anchor and not anchor.lstrip("L").split("-", 1)[0].isdigit():
                    by_f = idx.syms_by_file_fqn.get((cand_f, anchor)) or idx.syms_by_file_name.get((cand_f, anchor))
                    if by_f:
                        return _disambiguate_candidates(by_f, edge.arg_count)
                return (ResolutionStatus.RESOLVED, (f"{cand_f}::__file__",))

    norm_expr = expr.replace("::", ".")
    parts = [p.strip() for p in norm_expr.split(".") if p.strip()]
    if not parts:
        return (ResolutionStatus.UNRESOLVED, ())
    enc_type = _enclosing_type_id(edge.source_id, idx)

    # Tier 2 (explicit receiver: self.m / self.field.m / super.m)
    if len(parts) >= 2 and enc_type is not None:
        head = parts[0].split("(", 1)[0]
        if head in self_aliases:
            if len(parts) == 2:
                found = _lookup_member_on_type(enc_type, parts[1], idx, hierarchy, partial_peers, include_self=True)
                if found:
                    return _disambiguate_candidates(found, edge.arg_count)
            elif len(parts) == 3:
                f_type = hierarchy.field_types.get((enc_type, parts[1]))
                if f_type is not None:
                    found = _lookup_member_on_type(f_type, parts[2], idx, hierarchy, partial_peers, include_self=True)
                    if found:
                        return _disambiguate_candidates(found, edge.arg_count)
        elif head in super_aliases and len(parts) == 2:
            found = _lookup_member_on_type(enc_type, parts[1], idx, hierarchy, partial_peers, include_self=False)
            if found:
                return _disambiguate_candidates(found, edge.arg_count)

    # Tier 1 (same-file lexical scope / enclosing type implicit member)
    if len(parts) == 1:
        name = parts[0]
        if enc_type is not None:
            found = _lookup_member_on_type(enc_type, name, idx, hierarchy, partial_peers, include_self=True)
            if found:
                return _disambiguate_candidates(found, edge.arg_count)
        local_hits = idx.syms_by_file_name.get((file_rec.file_path, name), [])
        if local_hits:
            return _disambiguate_candidates(local_hits, edge.arg_count)
    else:
        local_fqn = idx.syms_by_file_fqn.get((file_rec.file_path, expr), []) or idx.syms_by_file_fqn.get((file_rec.file_path, norm_expr), [])
        if local_fqn:
            return _disambiguate_candidates(local_fqn, edge.arg_count)

    # Tier 3 (Pass 2 import_bindings)
    head = parts[0]
    if head in bindings:
        b = bindings[head]
        if b.resolution_status == ResolutionStatus.EXTERNAL:
            return (ResolutionStatus.EXTERNAL, ())
        if len(parts) == 1 and b.target_ids:
            cands = [idx.sym_by_id[tid] for tid in b.target_ids if tid in idx.sym_by_id]
            return _disambiguate_candidates(cands, edge.arg_count)
        if len(parts) >= 2:
            if b.target_file is not None:
                sub_name = ".".join(parts[1:])
                hits = idx.syms_by_file_fqn.get((b.target_file, sub_name)) or idx.syms_by_file_name.get((b.target_file, parts[-1]))
                if hits:
                    return _disambiguate_candidates(hits, edge.arg_count)
            for tid in b.target_ids:
                t_sym = idx.sym_by_id.get(tid)
                if t_sym is not None and t_sym.kind in _TYPE_KINDS:
                    found = _lookup_member_on_type(tid, parts[1], idx, hierarchy, partial_peers, include_self=True)
                    if found:
                        return _disambiguate_candidates(found, edge.arg_count)

    # Wildcard imports
    for b in bindings.values():
        if b.is_wildcard and b.target_file is not None:
            hits = idx.syms_by_file_fqn.get((b.target_file, norm_expr)) or idx.syms_by_file_name.get((b.target_file, parts[-1]))
            if hits:
                return _disambiguate_candidates(hits, edge.arg_count)

    # Tier 4 (global FQN or unique symbol match; 2+ unrelated -> AMBIGUOUS)
    fqn_hits = idx.syms_by_fqn.get(expr) or idx.syms_by_fqn.get(norm_expr)
    if fqn_hits:
        return _disambiguate_candidates(fqn_hits, edge.arg_count)
    if len(parts) == 1:
        name_hits = idx.syms_by_name.get(parts[0], [])
        if name_hits:
            return _disambiguate_candidates(name_hits, edge.arg_count)
    else:
        tail_dot = f".{norm_expr}"
        tail_cpp = f"::{expr}"
        suff_hits = [s for s in idx.sym_by_id.values() if s.fqn.endswith(tail_dot) or s.fqn.endswith(tail_cpp)]
        if suff_hits:
            return _disambiguate_candidates(suff_hits, edge.arg_count)
    return (ResolutionStatus.UNRESOLVED, ())


def _expand_resolved_edges(
    file_rec: LinkFileRecord,
    idx: _WorkspaceIndex,
    bindings: Mapping[str, ImportBindingRow],
    hierarchy: _TypeHierarchyContext,
    partial_peers: Mapping[str, list[str]],
    registry: GrammarRegistry,
    syn_edges: list[ResolvedEdgeRow],
) -> tuple[ResolvedEdgeRow, ...]:
    reg_lang = registry.get_language_by_id(file_rec.language)
    self_al = frozenset(reg_lang.spec.receiver_aliases.self_aliases) if reg_lang is not None else frozenset()
    super_al = frozenset(reg_lang.spec.receiver_aliases.super_aliases) if reg_lang is not None else frozenset()
    out: list[ResolvedEdgeRow] = []
    for raw_e in file_rec.raw_edges:
        status, target_ids = _resolve_single_edge(
            file_rec, raw_e, idx, bindings, hierarchy, partial_peers, self_al, super_al
        )
        if not target_ids:
            out.append(
                ResolvedEdgeRow(
                    file_rec.file_path, False, raw_e.edge_ord, 0, raw_e.source_id,
                    None, None, raw_e.kind, raw_e.is_code_edge, raw_e.target_expr,
                    raw_e.arg_count, status, raw_e.span, raw_e.snippet,
                )
            )
            continue
        for t_ord, tid in enumerate(target_ids):
            t_file = tid.split("::", 1)[0] if "::" in tid else None
            out.append(
                ResolvedEdgeRow(
                    file_rec.file_path, False, raw_e.edge_ord, t_ord, raw_e.source_id,
                    tid, t_file, raw_e.kind, raw_e.is_code_edge, raw_e.target_expr,
                    raw_e.arg_count, status, raw_e.span, raw_e.snippet,
                )
            )
    out.extend(syn_edges)
    return tuple(out)


def run_full_4pass_link(
    files: Mapping[str, LinkFileRecord],
    registry: GrammarRegistry,
) -> LinkOutcome:
    """Execute complete deterministic 4-Pass linking over all indexed files."""
    idx = _build_workspace_index(files)
    folded_rows, syn_edges, partial_peers = _pass1_folding(idx, registry)
    binding_rows, bindings_by_file = _pass2_imports(idx, registry, syn_edges)
    hierarchy = _pass3_type_dag_and_fields(idx, bindings_by_file, partial_peers)
    edges_by_file: dict[str, tuple[ResolvedEdgeRow, ...]] = {}
    for fp in sorted(files.keys()):
        edges_by_file[fp] = _expand_resolved_edges(
            files[fp], idx, bindings_by_file.get(fp, {}), hierarchy, partial_peers, registry, syn_edges.get(fp, [])
        )
    return LinkOutcome(tuple(folded_rows), tuple(binding_rows), edges_by_file)


def run_body_only_link(
    dirty_paths: frozenset[str],
    files: Mapping[str, LinkFileRecord],
    existing_bindings: Mapping[str, Mapping[str, ImportBindingRow]],
    registry: GrammarRegistry,
) -> dict[str, tuple[ResolvedEdgeRow, ...]]:
    """Fast-path Pass 4 relinking restricted strictly to body-only modified files."""
    idx = _build_workspace_index(files)
    _folded, syn_edges, partial_peers = _pass1_folding(idx, registry)
    hierarchy = _pass3_type_dag_and_fields(idx, existing_bindings, partial_peers)
    out: dict[str, tuple[ResolvedEdgeRow, ...]] = {}
    for fp in sorted(dirty_paths):
        rec = files.get(fp)
        if rec is None:
            continue
        syn_for_file = [e for e in syn_edges.get(fp, ())]
        for b in existing_bindings.get(fp, {}).values():
            if b.target_file is not None:
                syn_for_file.append(
                    ResolvedEdgeRow(
                        fp, True, len(syn_for_file), 0, f"{fp}::__file__",
                        f"{b.target_file}::__file__", b.target_file, EdgeKind.IMPORTS,
                        rec.is_code_domain, b.target_expr, None, b.resolution_status,
                        Span(0, 0, 1, 0, 1, 0),
                    )
                )
        out[fp] = _expand_resolved_edges(
            rec, idx, existing_bindings.get(fp, {}), hierarchy, partial_peers, registry, syn_for_file
        )
    return out
