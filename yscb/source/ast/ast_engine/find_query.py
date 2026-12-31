"""SQL query planner and pagination for `yscb ast find` (`ast.query_nodes`)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from core.surface.sdk.advanced import SnapshotReader

from .models import QueryNodesInput, SymbolNode, VisibilityFilter
from .query_helpers import rank_and_collapse_find_nodes
from .selector import SYMBOL_SELECT_COLS, row_to_symbol_node, strip_dot_slash
from .store import SQLITE_IN_CHUNK_SIZE, build_space_filter_clause, iter_chunks


def escape_sql_like(text: str) -> str:
    """Escape SQLite LIKE metacharacters using backslash."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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
        pat = f"%{escape_sql_like(tok.lower())}%"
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


def query_nodes_from_snapshot(
    reader: SnapshotReader,
    req: QueryNodesInput,
    spaces: tuple[str, ...],
) -> tuple[int, tuple[SymbolNode, ...], tuple[tuple[str, int], ...], tuple[str, ...], tuple[tuple[str, str], ...]]:
    """Execute orthogonal L1 symbol query over a lock-free WAL snapshot."""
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
        pat = f"%{escape_sql_like(q_txt)}%"
        use_fqn = "." in q_txt or "::" in q_txt
        has_selective_filter = bool(
            norm_files or chunked_files or norm_names or chunked_names or join_files or req.since_gen is not None
        )
        if not has_selective_filter:
            raw_col = "fqn" if use_fqn else "name"
            cond = f"{raw_col} LIKE ? ESCAPE '\\'" if q_txt.isascii() else f"LOWER({raw_col}) LIKE ? ESCAPE '\\'"
            where_parts.append(f"s.rowid IN (SELECT rowid FROM symbols WHERE {cond})")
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
    from_sql = "symbols s JOIN files f ON f.file_path = s.file_path" if join_files else "symbols s"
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
        cnt_row = reader.query_one(f"SELECT COUNT(*) FROM {from_sql} WHERE {where_sql}", tuple(params))
        total = int(str(cnt_row[0])) if cnt_row is not None else 0
        return (total, (), (), file_warnings, ())
    return (0, (), (), file_warnings, ())
