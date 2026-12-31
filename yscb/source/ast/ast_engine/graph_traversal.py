"""Directed symbol graph traversal, unresolved edge audit, and polymorphic override expansion."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import json
from typing import Optional

from core.surface.sdk.advanced import Profiler, SnapshotReader

from ._prof import prof_scope_opt
from .find_query import escape_sql_like
from .models import (
    AstConfig,
    CallableDetail,
    EdgeKind,
    ReachedNodeLayer,
    RelationEdge,
    ResolutionStatus,
    Span,
    SymbolNode,
    TraverseDirection,
    TraverseEdgesInput,
    TraverseEdgesOutput,
    TypeDetail,
    ValueDetail,
)
from .query_helpers import RefIndexCache, query_import_and_type_refs
from .selector import SYMBOL_SELECT_COLS, resolve_selectors, row_to_symbol_node
from .store import SQLITE_IN_CHUNK_SIZE, build_space_filter_clause, decode_detail_json, iter_chunks


def _edge_rows_to_relations(rows: Sequence[Sequence[object]]) -> tuple[RelationEdge, ...]:
    """Group raw SQLite edge rows (potentially multi-target overload rows) into RelationEdge tuples."""
    grouped: dict[tuple[str, int, int, str, str, int, int], list[Sequence[object]]] = {}
    order: list[tuple[str, int, int, str, str, int, int]] = []
    for r in rows:
        key = (
            str(r[0]),
            int(str(r[6])),
            int(str(r[7])),
            str(r[2]),
            str(r[3]),
            int(str(r[8])),
            int(str(r[10])),
        )
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(r)
    out: list[RelationEdge] = []
    for key in order:
        items = grouped[key]
        first = items[0]
        targets = tuple(dict.fromkeys(str(it[1]) for it in items if it[1] is not None))
        arg_raw = first[4]
        arg_cnt = int(str(arg_raw)) if arg_raw is not None else None
        out.append(
            RelationEdge(
                source_id=str(first[0]),
                target_expr=str(first[3]),
                kind=EdgeKind(str(first[2])),
                span=Span(
                    start_byte=int(str(first[6])),
                    end_byte=int(str(first[7])),
                    start_line=int(str(first[8])),
                    start_col=int(str(first[9])),
                    end_line=int(str(first[10])),
                    end_col=int(str(first[11])),
                ),
                arg_count=arg_cnt,
                snippet=str(first[12]) if first[12] is not None else "",
                status=ResolutionStatus(str(first[5])),
                resolved_target_ids=targets,
            )
        )
    return tuple(out)


def query_unresolved_edges_for_seeds(
    reader: SnapshotReader,
    seed_nodes: Sequence[SymbolNode],
    direction: TraverseDirection,
    edge_kinds: tuple[EdgeKind, ...],
    spaces: tuple[str, ...],
) -> tuple[RelationEdge, ...]:
    """Audit unresolved edges associated with seed symbols with SQL predicate pushdown."""
    kind_vals = tuple(k.value for k in edge_kinds)
    kind_ph = ",".join("?" for _ in kind_vals)
    space_where = ""
    space_params: tuple[object, ...] = ()
    if spaces:
        sp_sql, sp_params = build_space_filter_clause(spaces, "e.source_file")
        if sp_sql:
            space_where = f" AND {sp_sql}"
            space_params = sp_params

    seed_id_list = tuple(dict.fromkeys(s.id for s in seed_nodes))
    if direction == TraverseDirection.OUT:
        out_rows: list[Sequence[object]] = []
        ids_by_file: dict[str, list[str]] = {}
        for s in seed_nodes:
            ids_by_file.setdefault(s.file_path, []).append(s.id)
        for seed_file, raw_ids in ids_by_file.items():
            uniq_ids = tuple(dict.fromkeys(raw_ids))
            file_where = "e.source_file = ? AND " if seed_file else ""
            file_param: tuple[object, ...] = (seed_file,) if seed_file else ()
            chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(file_param) - len(kind_vals) - len(space_params))
            for chunk in iter_chunks(uniq_ids, chunk_sz):
                s_ph = ",".join("?" for _ in chunk)
                out_rows.extend(
                    reader.query_all(
                        "SELECT e.source_id, e.target_id, e.edge_kind, e.target_expr, e.arg_count, "
                        "e.resolution_status, e.start_byte, e.end_byte, e.start_line, e.start_col, "
                        "e.end_line, e.end_col, e.snippet, e.source_file, e.edge_ord "
                        "FROM edges e "
                        f"WHERE {file_where}e.source_id IN ({s_ph}) AND e.resolution_status = 'unresolved' "
                        f"AND e.edge_kind IN ({kind_ph}){space_where}",
                        (*file_param, *chunk, *kind_vals, *space_params),
                    )
                )
        out_rows.sort(key=lambda r: (str(r[13]), int(str(r[8])), int(str(r[14]))))
        return _edge_rows_to_relations(out_rows)

    rows = reader.query_all(
        "SELECT e.source_id, e.target_id, e.edge_kind, e.target_expr, e.arg_count, "
        "e.resolution_status, e.start_byte, e.end_byte, e.start_line, e.start_col, "
        "e.end_line, e.end_col, e.snippet, e.source_file "
        "FROM edges e "
        f"WHERE e.resolution_status = 'unresolved' AND e.edge_kind IN ({kind_ph}){space_where} "
        "ORDER BY e.source_file, e.start_line, e.edge_ord",
        (*kind_vals, *space_params),
    )
    if not rows:
        return ()
    seed_ids = set(seed_id_list)
    seed_names = sorted({s.name for s in seed_nodes if s.name})
    seed_name_set = set(seed_names)
    seed_fqns = {s.fqn for s in seed_nodes}
    ref_files: set[str] = set()
    ref_field_names: set[str] = set()

    if seed_names:
        for name_chunk in iter_chunks(seed_names, 50):
            instr_clauses = " OR ".join("instr(detail_json, ?) > 0" for _ in name_chunk)
            instr_params = tuple(json.dumps(sn, ensure_ascii=False)[1:-1] for sn in name_chunk)
            sym_rows = reader.query_all(
                "SELECT file_path, name, detail_json FROM symbols "
                f"WHERE instr(detail_json, '\"detail_kind\":\"value\"') > 0 AND ({instr_clauses})",
                instr_params,
            )
            for sr in sym_rows:
                det = decode_detail_json(str(sr[2]) if sr[2] is not None else None)
                if isinstance(det, ValueDetail) and det.type_expr:
                    if any(sn in det.type_expr for sn in seed_name_set):
                        ref_files.add(str(sr[0]))
                        ref_field_names.add(str(sr[1]))

    seed_files = sorted({s.file_path for s in seed_nodes if s.file_path})
    for f_chunk in iter_chunks(seed_files):
        f_ph = ",".join("?" for _ in f_chunk)
        for ir in reader.query_all(
            f"SELECT DISTINCT source_file FROM import_bindings WHERE target_file IS NOT NULL AND target_file IN ({f_ph})",
            f_chunk,
        ):
            ref_files.add(str(ir[0]))
    if seed_names:
        for name_chunk in iter_chunks(seed_names, 50):
            imp_likes = " OR ".join("target_expr LIKE ? ESCAPE '\\'" for _ in name_chunk)
            imp_params = tuple(f"%{escape_sql_like(sn)}%" for sn in name_chunk)
            for ir in reader.query_all(
                f"SELECT DISTINCT source_file FROM import_bindings WHERE {imp_likes}",
                imp_params,
            ):
                ref_files.add(str(ir[0]))

    matched: list[Sequence[object]] = []
    for r in rows:
        src_id = str(r[0])
        tgt_expr = str(r[3])
        src_file = str(r[13])
        hit_out = direction == TraverseDirection.BOTH and src_id in seed_ids
        hit_in = False
        leaf = tgt_expr.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        if (
            tgt_expr in seed_name_set
            or tgt_expr in seed_fqns
            or leaf in seed_name_set
            or any(sn in tgt_expr for sn in seed_name_set)
        ):
            hit_in = True
        elif src_file in ref_files and ref_field_names and any(fn in tgt_expr for fn in ref_field_names):
            hit_in = True
        if hit_out or hit_in:
            matched.append(r)
    return _edge_rows_to_relations(matched)


def _expand_folded_type_ids(reader: SnapshotReader, type_ids: Sequence[str]) -> tuple[str, ...]:
    if not type_ids:
        return ()
    uniq = tuple(dict.fromkeys(type_ids))
    expanded = list(uniq)
    seen = set(uniq)
    for chunk in iter_chunks(uniq):
        ph = ",".join("?" for _ in chunk)
        rows = reader.query_all(
            "SELECT DISTINCT fg2.symbol_id FROM folded_groups fg1 "
            "JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key "
            f"WHERE fg1.symbol_id IN ({ph})",
            chunk,
        )
        for r in rows:
            sid = str(r[0])
            if sid not in seen:
                seen.add(sid)
                expanded.append(sid)
    return tuple(sorted(expanded))


def expand_polymorphic_overrides(
    reader: SnapshotReader,
    candidate_nodes: Sequence[SymbolNode],
) -> dict[str, tuple[SymbolNode, ...]]:
    """Expand abstract or interface methods to concrete subtype overrides via targeted hop-by-hop BFS."""
    method_nodes = [n for n in candidate_nodes if n.kind == "method"]
    if not method_nodes:
        return {}
    m_ids = tuple(n.id for n in method_nodes)
    parent_by_method: dict[str, str] = {}
    for chunk in iter_chunks(m_ids):
        ph = ",".join("?" for _ in chunk)
        for r in reader.query_all(
            f"SELECT symbol_id, parent_id FROM symbols WHERE symbol_id IN ({ph}) AND parent_id IS NOT NULL",
            chunk,
        ):
            parent_by_method[str(r[0])] = str(r[1])
    if not parent_by_method:
        return {}
    p_ids = tuple(sorted(set(parent_by_method.values())))
    abstract_types: set[str] = set()
    for chunk in iter_chunks(p_ids):
        p_ph = ",".join("?" for _ in chunk)
        for r in reader.query_all(
            f"SELECT symbol_id, kind, detail_json FROM symbols WHERE symbol_id IN ({p_ph})",
            chunk,
        ):
            pid = str(r[0])
            pkind = str(r[1])
            pdet = decode_detail_json(str(r[2]) if r[2] is not None else None)
            if pkind == "interface" or (isinstance(pdet, TypeDetail) and "abstract" in pdet.modifiers):
                abstract_types.add(pid)
    target_methods: list[tuple[SymbolNode, str]] = []
    for n in method_nodes:
        pid = parent_by_method.get(n.id)
        if pid is None:
            continue
        is_abs_m = isinstance(n.detail, CallableDetail) and (
            "abstract" in n.detail.modifiers
            or any("abstract" in d.lower() for d in n.detail.decorators)
        )
        if is_abs_m or pid in abstract_types:
            target_methods.append((n, pid))
    if not target_methods:
        return {}

    desc_cache: dict[str, tuple[str, ...]] = {}
    out: dict[str, tuple[SymbolNode, ...]] = {}
    for method, parent_tid in target_methods:
        expanded_desc = desc_cache.get(parent_tid)
        if expanded_desc is None:
            parent_group = _expand_folded_type_ids(reader, (parent_tid,))
            visited: set[str] = set(parent_group)
            desc_set: set[str] = set()
            frontier: list[str] = list(parent_group)
            while frontier:
                next_frontier: list[str] = []
                for chunk in iter_chunks(frontier):
                    c_ph = ",".join("?" for _ in chunk)
                    rows = reader.query_all(
                        "SELECT DISTINCT source_id FROM edges "
                        f"WHERE target_id IS NOT NULL AND target_id IN ({c_ph}) "
                        "AND edge_kind IN ('inherits', 'implements')",
                        chunk,
                    )
                    for r in rows:
                        sub_id = str(r[0])
                        if sub_id not in visited:
                            visited.add(sub_id)
                            desc_set.add(sub_id)
                            next_frontier.append(sub_id)
                frontier = next_frontier
            expanded_desc = _expand_folded_type_ids(reader, sorted(desc_set)) if desc_set else ()
            desc_cache[parent_tid] = expanded_desc
        if not expanded_desc:
            continue
        impl_rows: list[Sequence[object]] = []
        for chunk in iter_chunks(expanded_desc, max(1, SQLITE_IN_CHUNK_SIZE - 1)):
            d_ph = ",".join("?" for _ in chunk)
            impl_rows.extend(
                reader.query_all(
                    f"SELECT {SYMBOL_SELECT_COLS} FROM symbols s "
                    f"WHERE s.parent_id IN ({d_ph}) AND s.name = ? AND s.kind = 'method'",
                    (*chunk, method.name),
                )
            )
        req_arg_count = method.detail.arg_count if isinstance(method.detail, CallableDetail) else None
        impls: list[SymbolNode] = []
        for ir in impl_rows:
            cand = row_to_symbol_node(ir)
            if isinstance(cand.detail, CallableDetail):
                if (
                    "abstract" in cand.detail.modifiers
                    or any("abstract" in d.lower() for d in cand.detail.decorators)
                ):
                    continue
                if req_arg_count is not None and cand.detail.arg_count != req_arg_count:
                    continue
            impls.append(cand)
        if impls:
            impls.sort(key=lambda n: (n.file_path, n.span.start_line, n.id))
            out[method.id] = tuple(impls)
    return out


def traverse_edges_from_snapshot(
    reader: SnapshotReader,
    req: TraverseEdgesInput,
    cfg: AstConfig,
    spaces: tuple[str, ...],
    *,
    is_stale: bool,
    pending_dirty: int,
    warnings: tuple[str, ...] = (),
    profiler: Optional[Profiler] = None,
    ref_index_getter: Optional[Callable[[], RefIndexCache]] = None,
) -> TraverseEdgesOutput:
    """Execute bounded hop-by-hop BFS traversal over a lock-free WAL snapshot."""
    ast_gen = int(reader.committed_gen().value)
    with prof_scope_opt(profiler, "Ast/ResolveSeeds"):
        resolved_items = resolve_selectors(reader, req.seeds, spaces=spaces if req.spaces else ())
    ambiguous: list[SymbolNode] = []
    seed_nodes: list[SymbolNode] = []
    seen_seed_ids: set[str] = set()
    any_overload = False
    for item in resolved_items:
        if item.status == ResolutionStatus.AMBIGUOUS:
            for cand in item.ambiguous_candidates:
                if cand.id not in seen_seed_ids:
                    ambiguous.append(cand)
                    seen_seed_ids.add(cand.id)
        elif item.status in (ResolutionStatus.RESOLVED, ResolutionStatus.OVERLOAD_GROUP):
            if item.status == ResolutionStatus.OVERLOAD_GROUP:
                any_overload = True
            for tgt in item.targets:
                if tgt.id not in seen_seed_ids:
                    seed_nodes.append(tgt)
                    seen_seed_ids.add(tgt.id)
    if ambiguous:
        return TraverseEdgesOutput(
            ast_generation=ast_gen,
            is_stale=is_stale,
            pending_dirty_files=pending_dirty,
            resolution_status=ResolutionStatus.AMBIGUOUS,
            seed_nodes=(),
            ambiguous_candidates=tuple(ambiguous),
            warnings=warnings,
        )
    if not seed_nodes:
        return TraverseEdgesOutput(
            ast_generation=ast_gen,
            is_stale=is_stale,
            pending_dirty_files=pending_dirty,
            resolution_status=ResolutionStatus.NOT_FOUND,
            seed_nodes=(),
            warnings=warnings,
        )

    eff_kinds = req.edge_kinds or (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS)
    eff_limit = cfg.max_traverse_nodes if req.limit <= 0 else min(req.limit, cfg.max_traverse_nodes)
    res_status = ResolutionStatus.OVERLOAD_GROUP if any_overload else ResolutionStatus.RESOLVED
    if req.status_filter == ResolutionStatus.UNRESOLVED:
        with prof_scope_opt(profiler, "Ast/TraverseUnresolved"):
            unres_edges = query_unresolved_edges_for_seeds(
                reader, seed_nodes, req.direction, eff_kinds, spaces if req.spaces else ()
            )
        unres_truncated = len(unres_edges) > eff_limit
        return TraverseEdgesOutput(
            ast_generation=ast_gen,
            is_stale=is_stale,
            pending_dirty_files=pending_dirty,
            resolution_status=res_status,
            seed_nodes=tuple(seed_nodes),
            edges=unres_edges[:eff_limit],
            truncated=unres_truncated,
            total_edges=len(unres_edges),
            warnings=warnings,
        )

    eff_depth = max(1, min(req.depth, cfg.max_traverse_depth))
    kind_vals = tuple(k.value for k in eff_kinds)
    kind_ph = ",".join("?" for _ in kind_vals)
    non_code_kinds = [k.value for k in eff_kinds if k in (EdgeKind.REFERENCES, EdgeKind.IMPORTS)]
    if non_code_kinds:
        nc_list = ", ".join(f"'{k}'" for k in non_code_kinds)
        code_filter = f"(e.is_code_edge = 1 OR e.edge_kind IN ({nc_list}))"
    else:
        code_filter = "e.is_code_edge = 1"
    status_clause = " AND e.resolution_status = ?" if req.status_filter is not None else ""
    status_arg: tuple[object, ...] = (req.status_filter.value,) if req.status_filter is not None else ()

    seed_id_list = tuple(s.id for s in seed_nodes)
    hop_chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(kind_vals) - len(status_arg))
    sp_clause = ""
    sp_extra: tuple[object, ...] = ()
    if req.spaces:
        sp_sql, extra_sp = build_space_filter_clause(spaces, "s.file_path")
        if sp_sql:
            sp_clause = f" AND {sp_sql}"
            sp_extra = extra_sp
    sym_chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(sp_extra))

    sym_by_id: dict[str, SymbolNode] = {s.id: s for s in seed_nodes}
    filtered_reached: list[tuple[int, SymbolNode]] = []
    depth_by_id: dict[str, int] = {}

    def _fetch_reached_symbols(ids: Sequence[str], depth_val: int) -> None:
        for chunk in iter_chunks(ids, sym_chunk_sz):
            r_ph = ",".join("?" for _ in chunk)
            sym_rows = reader.query_all(
                f"SELECT {SYMBOL_SELECT_COLS} FROM symbols s "
                f"WHERE s.symbol_id IN ({r_ph}){sp_clause}",
                (*chunk, *sp_extra),
            )
            for sr in sym_rows:
                node = row_to_symbol_node(sr)
                sym_by_id[node.id] = node
                filtered_reached.append((depth_val, node))

    visited: set[str] = set(seen_seed_ids)
    frontier: list[str] = sorted(seen_seed_ids)
    with prof_scope_opt(profiler, "Ast/TraverseBfs"):
        for hop in range(1, eff_depth + 1):
            discovered: set[str] = set()
            if req.direction in (TraverseDirection.IN, TraverseDirection.BOTH):
                for chunk in iter_chunks(frontier, hop_chunk_sz):
                    f_ph = ",".join("?" for _ in chunk)
                    in_rows = reader.query_all(
                        "SELECT DISTINCT e.source_id FROM edges e "
                        f"WHERE e.target_id IS NOT NULL AND e.target_id IN ({f_ph}) "
                        f"AND e.edge_kind IN ({kind_ph}) AND {code_filter}{status_clause}",
                        (*chunk, *kind_vals, *status_arg),
                    )
                    for r in in_rows:
                        discovered.add(str(r[0]))
            if req.direction in (TraverseDirection.OUT, TraverseDirection.BOTH):
                for chunk in iter_chunks(frontier, hop_chunk_sz):
                    f_ph = ",".join("?" for _ in chunk)
                    out_rows = reader.query_all(
                        "SELECT DISTINCT e.target_id FROM edges e "
                        f"WHERE e.source_id IN ({f_ph}) AND e.target_id IS NOT NULL "
                        f"AND e.edge_kind IN ({kind_ph}) AND {code_filter}{status_clause}",
                        (*chunk, *kind_vals, *status_arg),
                    )
                    for r in out_rows:
                        discovered.add(str(r[0]))
            new_ids = sorted(discovered - visited)
            if not new_ids:
                break
            visited.update(new_ids)
            for sid in new_ids:
                depth_by_id[sid] = hop
            _fetch_reached_symbols(new_ids, hop)
            if len(filtered_reached) > eff_limit:
                break
            frontier = new_ids

    # Check direct recursive self-call edges (source_id == target_id == seed_id)
    self_rows: list[Sequence[object]] = []
    for chunk in iter_chunks(seed_id_list, hop_chunk_sz):
        seed_ph = ",".join("?" for _ in chunk)
        self_rows.extend(
            reader.query_all(
                "SELECT e.source_id, e.target_id, e.edge_kind, e.target_expr, e.arg_count, "
                "e.resolution_status, e.start_byte, e.end_byte, e.start_line, e.start_col, "
                "e.end_line, e.end_col, e.snippet "
                f"FROM edges e WHERE e.source_id IN ({seed_ph}) AND e.target_id IS NOT NULL AND e.target_id = e.source_id "
                f"AND e.edge_kind IN ({kind_ph}) AND {code_filter}{status_clause}",
                (*chunk, *kind_vals, *status_arg),
            )
        )
    new_self_ids = sorted({str(r[0]) for r in self_rows} - set(depth_by_id.keys()))
    if new_self_ids:
        for self_sid in new_self_ids:
            depth_by_id[self_sid] = 1
        _fetch_reached_symbols(new_self_ids, 1)

    extra_ref_edges: list[RelationEdge] = []
    if req.direction in (TraverseDirection.IN, TraverseDirection.BOTH) and req.status_filter is None:
        want_imp = EdgeKind.IMPORTS in eff_kinds
        want_tref = EdgeKind.REFERENCES in eff_kinds
        if want_imp or want_tref:
            with prof_scope_opt(profiler, "Ast/TraverseImportAndTypeRefs"):
                ref_index = ref_index_getter() if ref_index_getter is not None else None
                allowed_files: Optional[frozenset[str]] = None
                if ref_index is not None and sp_clause:
                    allowed_files = frozenset(
                        str(r[0])
                        for r in reader.query_all(
                            f"SELECT DISTINCT s.file_path FROM symbols s WHERE s.kind = 'file'{sp_clause}",
                            sp_extra,
                        )
                    )
                ext_pairs, ext_src_ids = query_import_and_type_refs(
                    reader,
                    seed_nodes,
                    include_imports=want_imp,
                    include_type_refs=want_tref,
                    sp_clause=sp_clause,
                    sp_extra=sp_extra,
                    ref_index=ref_index,
                    allowed_files=allowed_files,
                )
                new_ext_ids = sorted(ext_src_ids - visited)
                if new_ext_ids:
                    visited.update(new_ext_ids)
                    for sid in new_ext_ids:
                        depth_by_id[sid] = 1
                    _fetch_reached_symbols(new_ext_ids, 1)
                extra_ref_edges = [rel for _sid, rel in ext_pairs]

    filtered_reached.sort(key=lambda pair: (pair[0], pair[1].file_path, pair[1].span.start_line, pair[1].id))
    truncated = len(filtered_reached) > eff_limit
    kept_reached = filtered_reached[:eff_limit]
    layers_map: dict[int, list[SymbolNode]] = {}
    for d, node in kept_reached:
        layers_map.setdefault(d, []).append(node)
    layers = tuple(ReachedNodeLayer(depth=d, nodes=tuple(layers_map[d])) for d in sorted(layers_map.keys()))

    active_ids = tuple(dict.fromkeys((*seed_id_list, *(n.id for _, n in kept_reached))))
    active_id_set = set(active_ids)
    raw_edge_rows: list[Sequence[object]] = list(self_rows)
    if len(active_ids) > 1 or kept_reached:
        fetched_edges: list[Sequence[object]] = []
        if req.direction == TraverseDirection.IN:
            for chunk in iter_chunks(active_ids, hop_chunk_sz):
                c_ph = ",".join("?" for _ in chunk)
                rows_c = reader.query_all(
                    "SELECT e.source_id, e.target_id, e.edge_kind, e.target_expr, e.arg_count, "
                    "e.resolution_status, e.start_byte, e.end_byte, e.start_line, e.start_col, "
                    "e.end_line, e.end_col, e.snippet, e.source_file, e.edge_ord, e.target_ord "
                    f"FROM edges e WHERE e.target_id IS NOT NULL AND e.target_id IN ({c_ph}) "
                    f"AND e.edge_kind IN ({kind_ph}) AND {code_filter}{status_clause}",
                    (*chunk, *kind_vals, *status_arg),
                )
                for r in rows_c:
                    if str(r[0]) in active_id_set:
                        fetched_edges.append(r)
        else:
            for chunk in iter_chunks(active_ids, hop_chunk_sz):
                c_ph = ",".join("?" for _ in chunk)
                rows_c = reader.query_all(
                    "SELECT e.source_id, e.target_id, e.edge_kind, e.target_expr, e.arg_count, "
                    "e.resolution_status, e.start_byte, e.end_byte, e.start_line, e.start_col, "
                    "e.end_line, e.end_col, e.snippet, e.source_file, e.edge_ord, e.target_ord "
                    f"FROM edges e WHERE e.source_id IN ({c_ph}) AND e.target_id IS NOT NULL "
                    f"AND e.edge_kind IN ({kind_ph}) AND {code_filter}{status_clause}",
                    (*chunk, *kind_vals, *status_arg),
                )
                for r in rows_c:
                    if str(r[1]) in active_id_set:
                        fetched_edges.append(r)
        fetched_edges.sort(key=lambda r: (str(r[13]), int(str(r[8])), int(str(r[14])), int(str(r[15]))))
        raw_edge_rows.extend(fetched_edges)

    seed_id_set = set(seed_id_list)
    non_seed_kept_ids = {n.id for _, n in kept_reached if n.id not in seed_id_set}
    frontier_ids = seed_id_set | {n.id for d, n in kept_reached if d < eff_depth}
    edge_rows: list[Sequence[object]] = []
    for er in raw_edge_rows:
        src_id = str(er[0])
        tgt_id = str(er[1]) if er[1] is not None else ""
        if src_id == tgt_id and src_id in seed_id_set:
            edge_rows.append(er)
            continue
        ok_in = tgt_id in frontier_ids and (
            src_id in non_seed_kept_ids or (src_id in seed_id_set and tgt_id in seed_id_set)
        )
        ok_out = src_id in frontier_ids and (
            tgt_id in non_seed_kept_ids or (src_id in seed_id_set and tgt_id in seed_id_set)
        )
        if req.direction == TraverseDirection.IN and ok_in:
            edge_rows.append(er)
        elif req.direction == TraverseDirection.OUT and ok_out:
            edge_rows.append(er)
        elif req.direction == TraverseDirection.BOTH and (ok_in or ok_out):
            edge_rows.append(er)
    relations = _edge_rows_to_relations(edge_rows)
    if extra_ref_edges:
        kept_id_set = {n.id for _, n in kept_reached} | seed_id_set
        existing_keys = {(e.source_id, e.resolved_target_ids, e.kind, e.span.start_line) for e in relations}
        merged_rels = list(relations)
        for ex_e in extra_ref_edges:
            if ex_e.source_id not in kept_id_set:
                continue
            ek = (ex_e.source_id, ex_e.resolved_target_ids, ex_e.kind, ex_e.span.start_line)
            if ek not in existing_keys:
                existing_keys.add(ek)
                merged_rels.append(ex_e)
        relations = tuple(merged_rels)

    poly_impls: dict[str, tuple[SymbolNode, ...]] = {}
    if req.expand_overrides and EdgeKind.CALLS in eff_kinds and req.direction in (TraverseDirection.OUT, TraverseDirection.BOTH):
        with prof_scope_opt(profiler, "Ast/ExpandPolymorphicOverrides"):
            cand_by_id: dict[str, SymbolNode] = {}
            for nd in (*seed_nodes, *(n for _, n in kept_reached)):
                cand_by_id.setdefault(nd.id, nd)
            poly_impls = expand_polymorphic_overrides(reader, tuple(cand_by_id.values()))

    return TraverseEdgesOutput(
        ast_generation=ast_gen,
        is_stale=is_stale,
        pending_dirty_files=pending_dirty,
        resolution_status=res_status,
        seed_nodes=tuple(seed_nodes),
        layers=layers,
        edges=relations,
        polymorphic_implementations=poly_impls,
        truncated=truncated,
        total_edges=len(relations),
        warnings=warnings,
    )
