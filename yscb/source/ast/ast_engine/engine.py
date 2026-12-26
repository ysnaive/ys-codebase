"""L1 query, multi-hop graph traversal, polymorphic override expansion, space grep, and lifecycle service."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import json
from typing import Optional

from core.surface.sdk import (
    ErrorCode,
    TaskContext,
    YscbError,
)
from core.surface.sdk.advanced import Profiler, SnapshotReader

from ._prof import get_ctx_profiler, prof_scope, prof_scope_opt

from .grammar_registry import GrammarRegistry, normalize_space_ids
from .grep_service import execute_space_grep
from .l0_service import L0Service
from .linker import run_full_4pass_link
from .query_helpers import (
    RefIndexCache,
    build_ref_index_cache,
    query_import_and_type_refs,
    rank_and_collapse_find_nodes,
)
from .models import (
    AST_CATCH_UP_SYNC_REF,
    AST_INDEX_UPDATED_EVENT,
    AstConfig,
    AstIndexUpdatedPayload,
    CallableDetail,
    CleanInput,
    CleanOutput,
    EdgeKind,
    FileOutline,
    GrepInput,
    GrepOutput,
    OutlineInput,
    OutlineNode,
    OutlineOutput,
    PartialSiblingHint,
    QueryNodesInput,
    QueryNodesOutput,
    ReachedNodeLayer,
    RelationEdge,
    ResolutionStatus,
    ResolvedSelectorItem,
    ResolveInput,
    ResolveOutput,
    SlicePartsInput,
    SlicePartsOutput,
    SlicedPartItem,
    Span,
    SymbolNode,
    SyncInput,
    TraverseDirection,
    TraverseEdgesInput,
    TraverseEdgesOutput,
    TypeDetail,
    ValueDetail,
    VisibilityFilter,
    parse_selector,
)
from .selector import SYMBOL_SELECT_COLS, resolve_selectors, row_to_symbol_node, strip_dot_slash
from .slicer import matches_outline_filter_values
from .store import (
    DB_URI,
    SQLITE_IN_CHUNK_SIZE,
    AstStore,
    build_space_filter_clause,
    decode_detail_json,
    expand_union_target_spaces,
    iter_chunks,
    space_key_matches_targets,
)
from .sync_engine import (
    _META_CONFIG_HASH_KEY,
    _read_space_dirty_counts,
    _space_watermark_key,
    compute_ast_config_hash,
)

_CONSUMER_ID: str = "ast"


def _escape_sql_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_requested_spaces(
    registry: GrammarRegistry,
    cfg: AstConfig,
    req_spaces: Sequence[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Validate explicit -s/--spaces against configured L1 spaces, returning (matched, warnings)."""
    avail = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
    if not req_spaces:
        return (avail, ())
    norm_req = normalize_space_ids(req_spaces, fallback=())
    matched: list[str] = []
    unknown: list[str] = []
    for sp in norm_req:
        union_sp = f"/{sp.split('/', 1)[1]}" if ("/" in sp and not sp.startswith("/")) else ""
        is_hit = (
            sp in avail
            or (sp.startswith("/") and any(a.endswith(sp) for a in avail))
            or (bool(union_sp) and union_sp in avail)
        )
        if is_hit:
            matched.append(sp)
        else:
            unknown.append(sp.lstrip("/") if sp.startswith("/") and sp not in req_spaces else sp)
    if not unknown:
        return (tuple(matched), ())
    avail_str = ", ".join(avail) if avail else "(none configured)"
    warn = (
        f"[WARNING] Unknown space(s): {', '.join(unknown)}. "
        f"Available spaces: {avail_str} (omit -s to search all spaces)."
    )
    return (tuple(matched), (warn,))


def _ensure_snapshot_ready(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    cfg: AstConfig,
    req_spaces: Sequence[str],
    *,
    force_sync: bool,
) -> tuple[tuple[str, ...], bool, int]:
    """Tri-state lock-free catch-up before opening a WAL read snapshot."""
    with prof_scope(ctx, "Ast/EnsureSnapshotReady"):
        return _ensure_snapshot_ready_impl(ctx, store, registry, cfg, req_spaces, force_sync=force_sync)


def _ensure_snapshot_ready_impl(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    cfg: AstConfig,
    req_spaces: Sequence[str],
    *,
    force_sync: bool,
) -> tuple[tuple[str, ...], bool, int]:
    """Internal implementation of lock-free tri-state snapshot catch-up."""
    configured_spaces = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
    target_spaces = expand_union_target_spaces(
        normalize_space_ids(req_spaces, fallback=configured_spaces),
        configured_spaces,
    )
    if not target_spaces:
        return ((), False, 0)

    if force_sync:
        out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=target_spaces, rebuild=False))
        if not out.ok:
            err = out.error
            if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                _sg, dirty_counts, _sf = _read_space_dirty_counts(
                    ctx, registry, target_spaces, indexed_watermarks=None
                )
                return (target_spaces, True, sum(dirty_counts.values()))
            msg = err.message if err is not None else "AST catch-up sync failed"
            code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
            raise YscbError(code, msg)
        return (target_spaces, False, 0)

    indexed_gens: Optional[dict[str, int]] = None
    config_drifted = False
    if store.db_exists(ctx.vfs):
        db = store.get_or_open()
        with db.read_snapshot() as r_wm:
            ast_gen = int(r_wm.committed_gen().value)
            stored_cfg_hash = store.get_meta(r_wm, _META_CONFIG_HASH_KEY)
            cur_cfg_hash = compute_ast_config_hash(registry, registry.spaces or cfg.default_spaces)
            config_drifted = stored_cfg_hash is not None and stored_cfg_hash != cur_cfg_hash
            if ast_gen > 0 and not config_drifted:
                wms = r_wm.list_watermarks()
                indexed_gens = {sp_id: int(wms.get(_space_watermark_key(sp_id), "0")) for sp_id in target_spaces}

    space_gens, dirty_counts, space_files = _read_space_dirty_counts(
        ctx, registry, target_spaces, indexed_watermarks=indexed_gens
    )
    if any(space_gens.get(sp_id, 0) == 0 for sp_id in target_spaces):
        for sp_id in target_spaces:
            if space_gens.get(sp_id, 0) == 0:
                try:
                    ctx.spaces.scan(sp_id)
                except YscbError as exc:
                    if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        raise
        space_gens, dirty_counts, space_files = _read_space_dirty_counts(
            ctx, registry, target_spaces, indexed_watermarks=indexed_gens
        )

    pending_dirty = sum(dirty_counts.values())
    if config_drifted:
        total_configured_files = 0
        for sp_id in configured_spaces:
            if sp_id in space_files:
                total_configured_files += space_files[sp_id]
            else:
                try:
                    st_sp = ctx.spaces.status(sp_id)
                    total_configured_files += int(st_sp.file_count)
                except YscbError as exc:
                    if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        raise
        effective_dirty = max(pending_dirty, total_configured_files)
        if cfg.auto_sync_max_dirty_files > 0 and effective_dirty <= cfg.auto_sync_max_dirty_files:
            out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=(), rebuild=False))
            if not out.ok:
                err = out.error
                if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                    return (target_spaces, True, effective_dirty)
                msg = err.message if err is not None else "AST catch-up sync failed"
                code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
                raise YscbError(code, msg)
            return (target_spaces, False, 0)
        return (target_spaces, True, effective_dirty)

    need_sync = 1 <= pending_dirty <= cfg.auto_sync_max_dirty_files
    if need_sync:
        out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=target_spaces, rebuild=False))
        if not out.ok:
            err = out.error
            if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                return (target_spaces, True, pending_dirty)
            msg = err.message if err is not None else "AST catch-up sync failed"
            code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
            raise YscbError(code, msg)
        return (target_spaces, False, 0)
    if pending_dirty > cfg.auto_sync_max_dirty_files:
        return (target_spaces, True, pending_dirty)
    return (target_spaces, False, 0)


def _visibility_sql(vis: Optional[VisibilityFilter]) -> tuple[str, tuple[object, ...]]:
    if vis is None:
        return ("", ())
    if vis == "non-private":
        return (" AND s.visibility != ?", ("private",))
    if vis in ("public", "protected", "internal", "private"):
        return (" AND s.visibility = ?", (vis,))
    return ("", ())


def _split_csv_tokens(values: tuple[str, ...]) -> tuple[str, ...]:
    out: list[str] = []
    for raw in values:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return tuple(out)


def _resolve_file_filters(
    reader: SnapshotReader,
    raw_files: Sequence[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve -f/--files filters: exact file_path first, falling back to substring match with empty warning."""
    norm_files = tuple(strip_dot_slash(f) for f in raw_files if f.strip())
    if not norm_files:
        return ((), ())
    exact_hits: set[str] = set()
    for chunk in iter_chunks(norm_files):
        ph = ",".join("?" for _ in chunk)
        for r in reader.query_all(f"SELECT file_path FROM files WHERE file_path IN ({ph})", chunk):
            exact_hits.add(str(r[0]))
    fallback_tokens = [tok for tok in norm_files if tok not in exact_hits]
    all_fps: Optional[list[tuple[str, str]]] = None
    if len(fallback_tokens) > 1:
        all_rows = reader.query_all("SELECT file_path FROM files ORDER BY file_path")
        all_fps = [(str(r[0]), str(r[0]).lower()) for r in all_rows]
    resolved: list[str] = []
    seen: set[str] = set()
    unmatched: list[str] = []
    for tok in norm_files:
        if tok in exact_hits:
            if tok not in seen:
                seen.add(tok)
                resolved.append(tok)
            continue
        if all_fps is not None:
            tok_low = tok.lower()
            matched_fps = [fp for fp, fp_low in all_fps if tok_low in fp_low]
            if matched_fps:
                for fp in matched_fps:
                    if fp not in seen:
                        seen.add(fp)
                        resolved.append(fp)
            else:
                unmatched.append(tok)
            continue
        pat = f"%{_escape_sql_like(tok.lower())}%"
        sub_rows = reader.query_all(
            "SELECT file_path FROM files WHERE LOWER(file_path) LIKE ? ESCAPE '\\' ORDER BY file_path",
            (pat,),
        )
        if sub_rows:
            for r in sub_rows:
                fp = str(r[0])
                if fp not in seen:
                    seen.add(fp)
                    resolved.append(fp)
        else:
            unmatched.append(tok)
    if not unmatched:
        return (tuple(resolved), ())
    warn = (
        f"[WARNING] File filter(s) matched 0 indexed files: {', '.join(unmatched)} "
        "(omit -f to search all files, or pass a path substring)."
    )
    return (tuple(resolved), (warn,))


def _query_nodes_from_snapshot(
    reader: SnapshotReader,
    req: QueryNodesInput,
    spaces: tuple[str, ...],
) -> tuple[int, tuple[SymbolNode, ...], tuple[tuple[str, int], ...], tuple[str, ...], tuple[tuple[str, str], ...]]:
    where_parts: list[str] = ["1 = 1"]
    params: list[object] = []
    norm_kinds = _split_csv_tokens(req.kinds)
    norm_langs = _split_csv_tokens(req.languages)
    if not norm_kinds or "file" not in norm_kinds:
        where_parts.append("s.kind != 'file'")
    code_dom_expr = "+s.is_code_domain = 1" if req.min_lines == 0 else "s.is_code_domain = 1"
    if not req.include_markup:
        where_parts.append(code_dom_expr)
    if req.spaces:
        sp_sql, sp_params = build_space_filter_clause(spaces, "s.file_path")
        if sp_sql:
            where_parts.append(sp_sql)
            params.extend(sp_params)
    norm_files: tuple[str, ...] = ()
    file_warnings: tuple[str, ...] = ()
    if req.files:
        norm_files, file_warnings = _resolve_file_filters(reader, req.files)
        if not norm_files:
            return (0, (), (), file_warnings, ())
    join_files = False
    if req.since_gen is not None:
        recent_rows = reader.query_all("SELECT file_path FROM files WHERE file_gen > ?", (req.since_gen,))
        if not recent_rows:
            return (0, (), (), file_warnings, ())
        if len(recent_rows) <= 500:
            recent_files = tuple(str(r[0]) for r in recent_rows)
            if norm_files:
                nf_set = frozenset(norm_files)
                recent_files = tuple(fp for fp in recent_files if fp in nf_set)
                if not recent_files:
                    return (0, (), (), file_warnings, ())
            ph = ",".join("?" for _ in recent_files)
            where_parts.append(f"s.file_path IN ({ph})")
            params.extend(recent_files)
            norm_files = ()
        else:
            join_files = True
            where_parts.append("f.file_gen > ?")
            params.append(req.since_gen)
    chunked_files: Optional[tuple[str, ...]] = None
    if norm_files:
        if len(norm_files) <= SQLITE_IN_CHUNK_SIZE:
            ph = ",".join("?" for _ in norm_files)
            where_parts.append(f"s.file_path IN ({ph})")
            params.extend(norm_files)
        else:
            chunked_files = norm_files
    if norm_langs:
        ph = ",".join("?" for _ in norm_langs)
        where_parts.append(f"s.language IN ({ph})")
        params.extend(norm_langs)
    if norm_kinds:
        ph = ",".join("?" for _ in norm_kinds)
        where_parts.append(f"s.kind IN ({ph})")
        params.extend(norm_kinds)
    norm_names = tuple(dict.fromkeys(n.strip() for n in req.names if n and n.strip()))
    chunked_names: Optional[tuple[str, ...]] = None
    if norm_names:
        if chunked_files is None and len(params) + len(norm_names) <= SQLITE_IN_CHUNK_SIZE:
            ph = ",".join("?" for _ in norm_names)
            where_parts.append(f"s.name IN ({ph})")
            params.extend(norm_names)
        else:
            chunked_names = norm_names
    vis_clause, vis_params = _visibility_sql(req.visibility)
    if vis_clause:
        where_parts.append(vis_clause.removeprefix(" AND "))
        params.extend(vis_params)
    if req.min_lines > 0:
        where_parts.append("s.line_count >= ?")
        params.append(req.min_lines)
    q_txt = req.query.strip().lower()
    if q_txt:
        pat = f"%{_escape_sql_like(q_txt)}%"
        use_fqn = "." in q_txt or "::" in q_txt
        has_selective_filter = bool(
            norm_files or chunked_files or norm_names or chunked_names or join_files or req.since_gen is not None
        )
        if not has_selective_filter:
            idx_name = "idx_sym_fqn" if use_fqn else "idx_sym_name_nc"
            raw_col = "fqn" if use_fqn else "name"
            cond = f"{raw_col} LIKE ? ESCAPE '\\'" if q_txt.isascii() else f"LOWER({raw_col}) LIKE ? ESCAPE '\\'"
            where_parts.append(f"s.rowid IN (SELECT rowid FROM symbols INDEXED BY {idx_name} WHERE {cond})")
        else:
            col = "s.fqn" if use_fqn else "s.name"
            if q_txt.isascii():
                where_parts.append(f"{col} LIKE ? ESCAPE '\\'")
            else:
                where_parts.append(f"LOWER({col}) LIKE ? ESCAPE '\\'")
        params.append(pat)
    if req.orphans_only:
        where_parts.append(code_dom_expr)
        if not req.include_exported_orphans:
            where_parts.append("s.is_exported = 0")
        where_parts.append(
            "NOT EXISTS (SELECT 1 FROM edges e WHERE e.target_id = s.symbol_id "
            "AND e.source_id != s.symbol_id AND e.is_code_edge = 1)"
        )
    where_sql = " AND ".join(where_parts)
    from_sql = (
        "symbols s JOIN files f ON f.file_path = s.file_path"
        if join_files
        else "symbols s"
    )
    order_sql = "" if q_txt else " ORDER BY s.file_path, s.start_line, s.start_byte, s.symbol_id"

    def _query_all_rows() -> list[Sequence[object]]:
        if chunked_files is None and chunked_names is None:
            return list(
                reader.query_all(
                    f"SELECT {SYMBOL_SELECT_COLS} FROM {from_sql} WHERE {where_sql}{order_sql}",
                    tuple(params),
                )
            )
        acc: list[Sequence[object]] = []
        if chunked_files is not None and chunked_names is None:
            chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(params))
            for f_chunk in iter_chunks(chunked_files, chunk_sz):
                c_ph = ",".join("?" for _ in f_chunk)
                acc.extend(
                    reader.query_all(
                        f"SELECT {SYMBOL_SELECT_COLS} FROM {from_sql} WHERE {where_sql} AND s.file_path IN ({c_ph})",
                        (*params, *f_chunk),
                    )
                )
        elif chunked_files is None and chunked_names is not None:
            chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(params))
            for n_chunk in iter_chunks(chunked_names, chunk_sz):
                n_ph = ",".join("?" for _ in n_chunk)
                acc.extend(
                    reader.query_all(
                        f"SELECT {SYMBOL_SELECT_COLS} FROM {from_sql} WHERE {where_sql} AND s.name IN ({n_ph})",
                        (*params, *n_chunk),
                    )
                )
        elif chunked_files is not None and chunked_names is not None:
            avail = max(2, SQLITE_IN_CHUNK_SIZE - len(params))
            f_sz = max(1, avail // 2)
            n_sz = max(1, avail - f_sz)
            for f_chunk in iter_chunks(chunked_files, f_sz):
                f_ph = ",".join("?" for _ in f_chunk)
                for n_chunk in iter_chunks(chunked_names, n_sz):
                    n_ph = ",".join("?" for _ in n_chunk)
                    acc.extend(
                        reader.query_all(
                            f"SELECT {SYMBOL_SELECT_COLS} FROM {from_sql} "
                            f"WHERE {where_sql} AND s.file_path IN ({f_ph}) AND s.name IN ({n_ph})",
                            (*params, *f_chunk, *n_chunk),
                        )
                    )
        acc.sort(key=lambda r: (str(r[15]), int(str(r[8])), int(str(r[6])), str(r[0])))
        return acc

    if q_txt:
        # Relevance ranking + bottom-up collapse BEFORE pagination so --limit serves distinct targets
        rows = _query_all_rows()
        if not rows:
            return (0, (), (), file_warnings, ())
        all_nodes = tuple(row_to_symbol_node(r) for r in rows)
        parent_by_id: dict[str, Optional[str]] = {
            nd.id: (str(r[16]) if r[16] is not None else None) for r, nd in zip(rows, all_nodes)
        }
        should_collapse = ("." not in q_txt and "::" not in q_txt) and not (
            norm_kinds and all(k in ("method", "field", "property", "constant", "enum_member") for k in norm_kinds)
        )
        ranked, collapsed_notes = rank_and_collapse_find_nodes(
            all_nodes,
            parent_by_id=parent_by_id,
            query=q_txt,
            collapse=should_collapse,
        )
        total = len(ranked)
        off = max(0, req.offset)
        paged = ranked[off : off + req.limit] if req.limit > 0 else ranked[off:]
        file_counts: tuple[tuple[str, int], ...] = ()
        if total > len(paged):
            fc_map: dict[str, int] = {}
            for nd in ranked:
                fc_map[nd.file_path] = fc_map.get(nd.file_path, 0) + 1
            file_counts = tuple(sorted(fc_map.items(), key=lambda kv: (-kv[1], kv[0]))[:12])
        paged_ids = {nd.id for nd in paged}
        paged_notes = tuple((pid, txt) for pid, txt in collapsed_notes if pid in paged_ids)
        return (total, paged, file_counts, file_warnings, paged_notes)

    if chunked_files is not None or chunked_names is not None:
        all_rows = _query_all_rows()
        total = len(all_rows)
        off = max(0, req.offset)
        paged_rows = all_rows[off : off + req.limit] if req.limit > 0 else all_rows[off:]
        nodes = tuple(row_to_symbol_node(r) for r in paged_rows)
        file_counts_c: tuple[tuple[str, int], ...] = ()
        if total > len(nodes):
            fc_map_c: dict[str, int] = {}
            for r in all_rows:
                fp_c = str(r[15])
                fc_map_c[fp_c] = fc_map_c.get(fp_c, 0) + 1
            file_counts_c = tuple(sorted(fc_map_c.items(), key=lambda kv: (-kv[1], kv[0]))[:12])
        return (total, nodes, file_counts_c, file_warnings, ())

    fetch_params = list(params)
    has_window_slice = req.limit > 0 or req.offset > 0
    if req.limit > 0:
        order_sql += " LIMIT ? OFFSET ?"
        fetch_params.extend((req.limit, max(0, req.offset)))
    elif req.offset > 0:
        order_sql += " LIMIT -1 OFFSET ?"
        fetch_params.append(req.offset)
    if not has_window_slice:
        rows = reader.query_all(
            f"SELECT {SYMBOL_SELECT_COLS} FROM {from_sql} WHERE {where_sql}{order_sql}",
            tuple(fetch_params),
        )
        return (len(rows), tuple(row_to_symbol_node(r) for r in rows), (), file_warnings, ())
    rows = reader.query_all(
        f"SELECT {SYMBOL_SELECT_COLS}, COUNT(*) OVER() FROM {from_sql} WHERE {where_sql}{order_sql}",
        tuple(fetch_params),
    )
    if rows:
        raw_total = rows[0][-1]
        total = raw_total if type(raw_total) is int else int(str(raw_total))
        nodes = tuple(row_to_symbol_node(r) for r in rows)
        file_counts = ()
        if total > len(nodes):
            fc_rows = reader.query_all(
                f"SELECT s.file_path, COUNT(*) AS cnt FROM {from_sql} WHERE {where_sql} "
                "GROUP BY s.file_path ORDER BY cnt DESC, s.file_path LIMIT 12",
                tuple(params),
            )
            file_counts = tuple((str(r[0]), int(str(r[1]))) for r in fc_rows)
        return (total, nodes, file_counts, file_warnings, ())
    if req.offset > 0:
        cnt_row = reader.query_one(
            f"SELECT COUNT(*) FROM {from_sql} WHERE {where_sql}",
            tuple(params),
        )
        total = int(str(cnt_row[0])) if cnt_row is not None else 0
        return (total, (), (), file_warnings, ())
    return (0, (), (), file_warnings, ())


def _edge_rows_to_relations(rows: Sequence[Sequence[object]]) -> tuple[RelationEdge, ...]:
    """Group raw SQLite edge rows (potentially multi-target overload rows) into RelationEdge tuples."""
    grouped: dict[tuple[str, int, int, str, str, int, int], list[Sequence[object]]] = {}
    order: list[tuple[str, int, int, str, str, int, int]] = []
    for r in rows:
        key = (
            str(r[0]),  # source_id
            int(str(r[6])),  # start_byte
            int(str(r[7])),  # end_byte
            str(r[2]),  # edge_kind
            str(r[3]),  # target_expr
            int(str(r[8])),  # start_line
            int(str(r[10])),  # end_line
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


def _query_unresolved_edges_for_seeds(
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
            imp_params = tuple(f"%{_escape_sql_like(sn)}%" for sn in name_chunk)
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


def _expand_polymorphic_overrides(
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


def _traverse_edges_from_snapshot(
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
            unres_edges = _query_unresolved_edges_for_seeds(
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
            poly_impls = _expand_polymorphic_overrides(reader, tuple(cand_by_id.values()))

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


def _tag_outline_source(nodes: tuple[OutlineNode, ...], src_file: str) -> tuple[OutlineNode, ...]:
    return tuple(
        replace(
            n,
            source_file=n.source_file or src_file,
            children=_tag_outline_source(n.children, src_file),
        )
        for n in nodes
    )


def _find_outline_by_fqn(nodes: tuple[OutlineNode, ...], target_fqn: str) -> Optional[OutlineNode]:
    for n in nodes:
        if n.fqn == target_fqn:
            return n
        sub = _find_outline_by_fqn(n.children, target_fqn)
        if sub is not None:
            return sub
    return None


def _filter_outline_nodes(nodes: tuple[OutlineNode, ...], req: OutlineInput) -> tuple[OutlineNode, ...]:
    if req.visibility is None and req.binding is None and req.kind is None:
        return nodes
    out: list[OutlineNode] = []
    for n in nodes:
        kids = _filter_outline_nodes(n.children, req)
        if matches_outline_filter_values(n.kind, n.visibility, n.modifiers, req) or kids:
            out.append(replace(n, children=kids))
    return tuple(out)


def _merge_outline_nodes(
    nodes: tuple[OutlineNode, ...],
    cur_file: str,
    sibling_outlines: dict[str, FileOutline],
) -> tuple[OutlineNode, ...]:
    merged: list[OutlineNode] = []
    for n in nodes:
        kids = _merge_outline_nodes(n.children, cur_file, sibling_outlines)
        if n.partial_siblings:
            combined_kids: list[OutlineNode] = list(_tag_outline_source(kids, cur_file))
            for sib in sorted(n.partial_siblings, key=lambda s: (s.file_path, s.start_line)):
                sib_out = sibling_outlines.get(sib.file_path)
                if sib_out is None or sib_out.error:
                    continue
                match = _find_outline_by_fqn(sib_out.nodes, n.fqn)
                if match is not None:
                    combined_kids.extend(_tag_outline_source(match.children, sib.file_path))
            merged.append(replace(n, children=tuple(combined_kids)))
        else:
            merged.append(replace(n, children=kids))
    return tuple(merged)


@dataclass(frozen=True, slots=True)
class _PreparedL1Query:
    """Normalized L1 snapshot readiness state shared by query_nodes and traverse_edges."""

    ready: bool
    target_spaces: tuple[str, ...]
    ast_gen: int
    is_stale: bool
    pending: int
    warnings: tuple[str, ...]


def _prepare_l1_query_state(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    cfg: AstConfig,
    spaces: tuple[str, ...],
    *,
    force_sync: bool,
) -> _PreparedL1Query:
    """Validate requested spaces and ensure L1 snapshot readiness with zero-DB fast path."""
    valid_spaces, space_warnings = _validate_requested_spaces(registry, cfg, spaces)
    if spaces and not valid_spaces:
        ast_gen = 0
        if store.db_exists(ctx.vfs):
            with store.get_or_open().read_snapshot() as r_gen:
                ast_gen = int(r_gen.committed_gen().value)
        return _PreparedL1Query(False, (), ast_gen, False, 0, space_warnings)
    target_spaces, is_stale, pending = _ensure_snapshot_ready(
        ctx, store, registry, cfg, valid_spaces if spaces else (), force_sync=force_sync
    )
    if not target_spaces or not store.db_exists(ctx.vfs):
        return _PreparedL1Query(False, (), 0, is_stale, pending, space_warnings)
    return _PreparedL1Query(True, target_spaces, 0, is_stale, pending, space_warnings)


class AstService:
    """Coordinated L0/L1 AST service implementing queries, traversal, merged outline, slice, and clean."""

    def __init__(self, store: AstStore, registry: GrammarRegistry, l0: L0Service) -> None:
        self._store = store
        self._registry = registry
        self._l0 = l0
        self._ref_index_cache: Optional[RefIndexCache] = None

    def clear_caches(self) -> None:
        """Clear immutable snapshot-keyed query caches."""
        self._ref_index_cache = None

    def _get_or_build_ref_index(self, db: object, reader: SnapshotReader) -> RefIndexCache:
        ast_gen = int(reader.committed_gen().value)
        stats_row = reader.query_one("SELECT value FROM ast_meta WHERE key = 'ast_stats_cache'")
        stats_sig = str(stats_row[0]) if stats_row is not None and stats_row[0] is not None else ""
        cache_key = (id(db), ast_gen, stats_sig)
        cached = self._ref_index_cache
        if cached is not None and cached.cache_key == cache_key:
            return cached
        built = build_ref_index_cache(reader, cache_key)
        self._ref_index_cache = built
        return built

    def resolve(self, ctx: TaskContext, req: ResolveInput, cfg: AstConfig) -> ResolveOutput:
        """Batch-resolve symbol selectors deterministically over a lock-free WAL snapshot."""
        target_spaces, is_stale, pending = _ensure_snapshot_ready(
            ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync
        )
        if not target_spaces or not self._store.db_exists(ctx.vfs):
            empty_res = tuple(
                ResolvedSelectorItem(selector=sel, status=ResolutionStatus.NOT_FOUND) for sel in req.selectors
            )
            return ResolveOutput(
                ast_generation=0,
                is_stale=is_stale,
                pending_dirty_files=pending,
                results=empty_res,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            ast_gen = int(reader.committed_gen().value)
            with prof_scope(ctx, "Ast/ResolveSelectors"):
                results = resolve_selectors(reader, req.selectors, spaces=target_spaces if req.spaces else ())
        return ResolveOutput(
            ast_generation=ast_gen,
            is_stale=is_stale,
            pending_dirty_files=pending,
            results=results,
        )

    def query_nodes(self, ctx: TaskContext, req: QueryNodesInput, cfg: AstConfig) -> QueryNodesOutput:
        """Query L1 symbols with orthogonal filters, relevance ranking, and upward parent folding."""
        prep = _prepare_l1_query_state(ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync)
        if not prep.ready:
            return QueryNodesOutput(
                ast_generation=prep.ast_gen,
                is_stale=prep.is_stale,
                pending_dirty_files=prep.pending,
                total_matched=0,
                nodes=(),
                offset=req.offset,
                warnings=prep.warnings,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            ast_gen = int(reader.committed_gen().value)
            with prof_scope(ctx, "Ast/QueryNodes"):
                total, nodes, file_counts, file_warnings, collapsed_notes = _query_nodes_from_snapshot(
                    reader, req, prep.target_spaces
                )
        return QueryNodesOutput(
            ast_generation=ast_gen,
            is_stale=prep.is_stale,
            pending_dirty_files=prep.pending,
            total_matched=total,
            nodes=nodes,
            offset=req.offset,
            file_hit_counts=file_counts,
            warnings=(*prep.warnings, *file_warnings),
            collapsed_notes=collapsed_notes,
        )

    def traverse_edges(self, ctx: TaskContext, req: TraverseEdgesInput, cfg: AstConfig) -> TraverseEdgesOutput:
        """Traverse directed symbol relations with optional polymorphic override and import/type_expr expansion."""
        prep = _prepare_l1_query_state(ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync)
        if not prep.ready:
            return TraverseEdgesOutput(
                ast_generation=prep.ast_gen,
                is_stale=prep.is_stale,
                pending_dirty_files=prep.pending,
                resolution_status=ResolutionStatus.NOT_FOUND,
                seed_nodes=(),
                warnings=prep.warnings,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            return _traverse_edges_from_snapshot(
                reader,
                req,
                cfg,
                prep.target_spaces,
                is_stale=prep.is_stale,
                pending_dirty=prep.pending,
                warnings=prep.warnings,
                profiler=get_ctx_profiler(ctx),
                ref_index_getter=lambda: self._get_or_build_ref_index(db, reader),
            )

    def outline(self, ctx: TaskContext, req: OutlineInput, cfg: AstConfig) -> OutlineOutput:
        """Produce pure L0 file outlines with lock-free L1 partial sibling hints or cross-file `-m` merge."""
        if req.merged:
            _ensure_snapshot_ready(ctx, self._store, self._registry, cfg, (), force_sync=False)

        def _sib_provider(fp: str) -> dict[str, tuple[PartialSiblingHint, ...]]:
            if not self._store.db_exists(ctx.vfs):
                return {}
            db = self._store.get_or_open()
            with db.read_snapshot() as reader:
                return self._store.read_partial_siblings(reader, fp)

        if not req.merged:
            return self._l0.outline(ctx, req, cfg, partial_siblings_provider=_sib_provider)

        # Collect partial_siblings BEFORE applying -v/-k/-b filters so cross-file partial containers survive
        unfiltered_req = OutlineInput(files=req.files, merged=False, doc=req.doc)
        base_out = self._l0.outline(ctx, unfiltered_req, cfg, partial_siblings_provider=_sib_provider)
        sib_paths: list[str] = []
        seen_sib: set[str] = set()

        def _collect_sibs(nodes: tuple[OutlineNode, ...]) -> None:
            for n in nodes:
                for sh in n.partial_siblings:
                    if sh.file_path not in seen_sib:
                        seen_sib.add(sh.file_path)
                        sib_paths.append(sh.file_path)
                _collect_sibs(n.children)

        for fo in base_out.files:
            _collect_sibs(fo.nodes)
        if not sib_paths:
            return OutlineOutput(
                files=tuple(replace(f, merged=True, nodes=_filter_outline_nodes(f.nodes, req)) for f in base_out.files)
            )

        sib_req = OutlineInput(files=tuple(sib_paths), merged=False, doc=req.doc)
        sib_res = self._l0.outline(ctx, sib_req, cfg)
        sib_map = {fo.file_path: fo for fo in sib_res.files}
        merged_files = tuple(
            replace(
                fo,
                merged=True,
                nodes=_filter_outline_nodes(_merge_outline_nodes(fo.nodes, fo.file_path, sib_map), req),
            )
            for fo in base_out.files
        )
        return OutlineOutput(files=merged_files)

    def slice_parts(self, ctx: TaskContext, req: SlicePartsInput, cfg: AstConfig) -> SlicePartsOutput:
        """Losslessly slice symbol parts, running pure L0 for `<path>::<fqn>` and L1-assisted resolution for bare selectors."""
        bare_indices: list[int] = []
        for idx, raw_t in enumerate(req.targets):
            try:
                parsed = parse_selector(raw_t)
                if parsed.file_prefix is None:
                    bare_indices.append(idx)
            except ValueError:
                pass
        if not bare_indices:
            return self._l0.slice_parts(ctx, req, cfg)

        # Resolve bare selectors via L1 snapshot, then delegate in one batched L0 call (parses each file once)
        bare_selectors = tuple(req.targets[i] for i in bare_indices)
        res = self.resolve(ctx, ResolveInput(selectors=bare_selectors, sync=False), cfg)
        res_by_idx = {idx: res.results[pos] for pos, idx in enumerate(bare_indices)}
        plan: list[tuple[Optional[SlicedPartItem], Optional[str]]] = []
        batch_targets: list[str] = []
        for idx, raw_t in enumerate(req.targets):
            if idx not in res_by_idx:
                plan.append((None, raw_t))
                batch_targets.append(raw_t)
                continue
            r_item = res_by_idx[idx]
            if r_item.status == ResolutionStatus.NOT_FOUND:
                plan.append(
                    (
                        SlicedPartItem(
                            target=raw_t, symbol_id="", file_path="", part=req.part,
                            span=Span(0, 0, 1, 0, 1, 0), content="", error=f"Symbol not found: {raw_t!r}",
                        ),
                        None,
                    )
                )
                continue
            if r_item.status == ResolutionStatus.AMBIGUOUS:
                shown_cands = r_item.ambiguous_candidates[:15]
                cand_lines = [f"  - {c.id} [L{c.span.start_line}-L{c.span.end_line}]" for c in shown_cands]
                extra = len(r_item.ambiguous_candidates) - len(shown_cands)
                if extra > 0:
                    cand_lines.append(f"  ... (+{extra} more candidates)")
                cand_lines.append("  Hint: re-run with '<file>::<fqn>'.")
                err_msg = f"Ambiguous selector {raw_t!r} ({len(r_item.ambiguous_candidates)} matches):\n" + "\n".join(cand_lines)
                plan.append(
                    (
                        SlicedPartItem(
                            target=raw_t, symbol_id="", file_path="", part=req.part,
                            span=Span(0, 0, 1, 0, 1, 0), content="", error=err_msg,
                        ),
                        None,
                    )
                )
                continue
            for tgt in r_item.targets:
                plan.append((None, tgt.id))
                batch_targets.append(tgt.id)

        sliced_iter = iter(
            self._l0.slice_parts(
                ctx, SlicePartsInput(targets=tuple(batch_targets), part=req.part, raw=req.raw), cfg
            ).items
            if batch_targets
            else ()
        )
        items_out: list[SlicedPartItem] = []
        for err_item, _tgt_str in plan:
            if err_item is not None:
                items_out.append(err_item)
            else:
                items_out.append(next(sliced_iter))
        return SlicePartsOutput(items=tuple(items_out), raw=req.raw)

    def grep(self, ctx: TaskContext, req: GrepInput, cfg: AstConfig) -> GrepOutput:
        """Execute lock-free multi-literal exact text search across registered AST spaces."""
        target_spaces, space_warnings = _validate_requested_spaces(self._registry, cfg, req.spaces)
        return execute_space_grep(ctx, req, target_spaces, space_warnings)

    def clean(self, ctx: TaskContext, req: CleanInput, cfg: AstConfig) -> CleanOutput:
        """Purge the full AST SQLite index or selected spaces and reset consumer space cursors."""
        self._ref_index_cache = None
        all_spaces = normalize_space_ids((), fallback=self._registry.spaces or cfg.default_spaces)
        if not req.spaces:
            deleted_all: tuple[str, ...] = ()
            if self._store.db_exists(ctx.vfs):
                db = self._store.get_or_open()
                with db.read_snapshot() as reader:
                    deleted_all = tuple(str(r[0]) for r in reader.query_all("SELECT file_path FROM files ORDER BY file_path"))
            self._store.close()
            db_removed = False
            for suffix in ("", "-wal", "-shm"):
                uri = DB_URI + suffix
                if ctx.vfs.exists(uri):
                    ctx.vfs.delete(uri)
                    if suffix == "":
                        db_removed = True
            for sp_id in all_spaces:
                try:
                    ctx.spaces.reset_cursor(sp_id, consumer=_CONSUMER_ID)
                except YscbError:
                    pass
            ctx.emit(
                AST_INDEX_UPDATED_EVENT,
                AstIndexUpdatedPayload(
                    action="cleaned",
                    ast_generation=0,
                    space_generations={},
                    deleted_files=deleted_all,
                    spaces_cleaned=all_spaces,
                ),
            )
            return CleanOutput(purged_spaces=all_spaces, db_removed=db_removed)

        target_spaces = normalize_space_ids(req.spaces, fallback=all_spaces)
        ast_gen = 0
        deleted_files: tuple[str, ...] = ()
        reset_candidates: list[str] = [sp for sp in all_spaces if space_key_matches_targets(sp, target_spaces)]
        reset_candidates.extend(target_spaces)
        if self._store.db_exists(ctx.vfs):
            db = self._store.get_or_open()
            with db.read_snapshot() as r_wm:
                for wm_key in r_wm.list_watermarks():
                    if wm_key.startswith("space_gen:"):
                        wm_sp = wm_key[len("space_gen:") :]
                        if wm_sp and space_key_matches_targets(wm_sp, target_spaces):
                            reset_candidates.append(wm_sp)
            with db.write_transaction(cancel_token=ctx.cancel_token) as tx:
                matched_db_spaces = self._store.list_matching_space_keys(tx, target_spaces)
                reset_spaces = tuple(dict.fromkeys((*matched_db_spaces, *reset_candidates)))
                deleted_files = self._store.clean_space(tx, target_spaces)
                if deleted_files:
                    all_records, prev_fps = self._store.load_link_projections(tx)
                    if all_records:
                        outcome = run_full_4pass_link(
                            all_records, self._registry, cancel_token=ctx.cancel_token
                        )
                        self._store.write_folded_and_bindings(
                            tx, outcome.folded_groups, outcome.import_bindings
                        )
                        self._store.write_edges_diff(tx, outcome.edges_by_file, prev_fps)
                    else:
                        self._store.write_folded_and_bindings(tx, (), ())
                        tx.execute("DELETE FROM edges")
                for sp_id in reset_spaces:
                    tx.set_watermark(f"space_gen:{sp_id}", "0")
                ast_gen = int(tx.mark_generation_bumped().value)
                self._store.save_status_stats_cache(tx, ast_gen)
        else:
            reset_spaces = tuple(dict.fromkeys(reset_candidates))
        for sp_id in reset_spaces:
            try:
                ctx.spaces.reset_cursor(sp_id, consumer=_CONSUMER_ID)
            except YscbError:
                pass
        ctx.emit(
            AST_INDEX_UPDATED_EVENT,
            AstIndexUpdatedPayload(
                action="cleaned",
                ast_generation=ast_gen,
                space_generations={},
                deleted_files=deleted_files,
                spaces_cleaned=target_spaces,
            ),
        )
        return CleanOutput(purged_spaces=target_spaces, db_removed=False)
