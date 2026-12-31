"""SQLite WAL lifecycle wrapper (`AstStore`) and DB CRUD operations for `storage.local://ast/index.db`."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
import time
from typing import Optional

from core.surface.sdk import ErrorCode, ModuleDatabase, ScopedVfs, YscbError
from core.surface.sdk.advanced import SnapshotReader, WriteTransaction

from .grammar_registry import normalize_space_id
from .link_types import FoldedGroupRow, ImportBindingRow, ResolvedEdgeRow
from .models import FileSymbolGraph, PartialSiblingHint
from .store_codec import (
    append_file_symbol_rows,
    build_space_filter_clause,
    build_space_key_match,
    decode_detail_json,
    decode_imports_json,
    edge_fingerprint,
    encode_detail_json,
    encode_imports_json,
    expand_union_target_spaces,
    graph_to_link_record,
    space_key_matches_targets,
)
from .store_schema import (
    AST_SCHEMA_MIGRATIONS,
    DB_FILENAME,
    DB_URI,
    SQLITE_IN_CHUNK_SIZE,
    drop_secondary_indexes,
    iter_chunks,
    recreate_secondary_indexes,
)

__all__ = (
    "AST_SCHEMA_MIGRATIONS",
    "AstStore",
    "DB_FILENAME",
    "DB_URI",
    "SQLITE_IN_CHUNK_SIZE",
    "build_space_filter_clause",
    "build_space_key_match",
    "bulk_insert_fresh_files_and_symbols",
    "clean_space",
    "decode_detail_json",
    "decode_imports_json",
    "delete_files",
    "delete_files_for_space",
    "drop_secondary_indexes",
    "edge_fingerprint",
    "encode_detail_json",
    "encode_imports_json",
    "expand_union_target_spaces",
    "get_meta",
    "graph_to_link_record",
    "iter_chunks",
    "list_matching_space_keys",
    "load_file_decl_hashes",
    "load_status_stats_cache",
    "read_partial_siblings",
    "recreate_secondary_indexes",
    "save_status_stats_cache",
    "save_status_stats_cache_incremental",
    "set_meta",
    "space_key_matches_targets",
    "upsert_file_and_symbols",
    "write_edges_diff",
    "write_folded_and_bindings",
)


class AstStore:
    """Stateful lifecycle wrapper around ModuleDatabase (v1-v4 schema)."""

    def __init__(self, opener: Callable[[], ModuleDatabase]) -> None:
        self._opener = opener
        self._db: Optional[ModuleDatabase] = None

    def db_exists(self, vfs: ScopedVfs) -> bool:
        """Return True if storage.local://ast/index.db exists on disk without creating it."""
        return vfs.exists(DB_URI)

    def get_or_open(self) -> ModuleDatabase:
        """Lazily open and cache ModuleDatabase with AST_SCHEMA_MIGRATIONS (v1-v4)."""
        if self._db is None or self._db.is_closed:
            try:
                self._db = self._opener()
            except YscbError as exc:
                if exc.detail.code == ErrorCode.STORAGE_CORRUPT and not exc.detail.remediation:
                    raise YscbError(
                        ErrorCode.STORAGE_CORRUPT,
                        exc.detail.message,
                        remediation="Run 'python yscb.py ast clean' to purge the corrupted AST index, then 'python yscb.py ast sync'.",
                    ) from exc
                raise
        return self._db

    def close(self) -> None:
        """Explicitly close ModuleDatabase handle (required before deleting index.db on Windows)."""
        if self._db is not None and not self._db.is_closed:
            self._db.close()
        self._db = None


def get_meta(reader: SnapshotReader | WriteTransaction, key: str) -> Optional[str]:
    """Read a metadata value from ast_meta inside a SnapshotReader or WriteTransaction."""
    row = reader.query_one("SELECT value FROM ast_meta WHERE key = ?", (key,))
    return str(row[0]) if row is not None else None


def set_meta(tx: WriteTransaction, key: str, value: str) -> None:
    """Upsert a metadata value into ast_meta inside an active WriteTransaction."""
    tx.execute(
        "INSERT INTO ast_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def load_file_decl_hashes(tx: WriteTransaction, file_paths: Sequence[str]) -> dict[str, str]:
    """Load file_path -> decl_sig_hash ONLY for the given file_paths (O(|dirty|), chunked <=500)."""
    if not file_paths:
        return {}
    out: dict[str, str] = {}
    for chunk in iter_chunks(file_paths):
        ph = ",".join("?" for _ in chunk)
        rows = tx.query_all(f"SELECT file_path, decl_sig_hash FROM files WHERE file_path IN ({ph})", chunk)
        for r in rows:
            out[str(r[0])] = str(r[1])
    return out


def delete_files(tx: WriteTransaction, file_paths: Sequence[str]) -> int:
    """Delete files by exact file_path (cascades to file_spaces, symbols, folded_groups, import_bindings, edges)."""
    if not file_paths:
        return 0
    tx.executemany("DELETE FROM files WHERE file_path = ?", [(p,) for p in file_paths])
    return len(file_paths)


def delete_files_for_space(
    tx: WriteTransaction,
    space_key: str,
    file_paths: Sequence[str],
) -> tuple[str, ...]:
    """Remove file memberships for one space and delete files with 0 remaining memberships."""
    if not file_paths:
        return ()
    norm = normalize_space_id(space_key)
    uniq = sorted(set(file_paths))
    tx.executemany(
        "DELETE FROM file_spaces WHERE file_path = ? AND space_key = ?",
        [(fp, norm) for fp in uniq],
    )
    orphan_list: list[str] = []
    for chunk in iter_chunks(uniq):
        ph = ",".join("?" for _ in chunk)
        orphan_rows = tx.query_all(
            f"SELECT f.file_path FROM files f WHERE f.file_path IN ({ph}) "
            "AND NOT EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = f.file_path) "
            "ORDER BY f.file_path",
            chunk,
        )
        orphan_list.extend(str(r[0]) for r in orphan_rows)
    orphans = tuple(sorted(orphan_list))
    if orphans:
        delete_files(tx, orphans)
    orphan_set = set(orphans)
    surviving = [fp for fp in uniq if fp not in orphan_set]
    if surviving:
        for chunk in iter_chunks(surviving):
            s_ph = ",".join("?" for _ in chunk)
            tx.execute(
                "UPDATE files SET space_key = COALESCE("
                "(SELECT MIN(fs.space_key) FROM file_spaces fs WHERE fs.file_path = files.file_path), space_key) "
                f"WHERE file_path IN ({s_ph}) AND space_key = ?",
                (*chunk, norm),
            )
    return orphans


def list_matching_space_keys(tx: WriteTransaction, space_keys: Sequence[str]) -> tuple[str, ...]:
    """Return all distinct file_spaces.space_key values matched by space_keys prior to clean_space."""
    if not space_keys:
        return ()
    cond, params = build_space_key_match(space_keys, "space_key")
    rows = tx.query_all(f"SELECT DISTINCT space_key FROM file_spaces WHERE {cond} ORDER BY space_key", params)
    return tuple(str(r[0]) for r in rows if r and r[0])


def clean_space(tx: WriteTransaction, space_keys: Sequence[str]) -> tuple[str, ...]:
    """Remove memberships for space_keys and delete files with 0 remaining file_spaces memberships."""
    if not space_keys:
        return ()
    cond, params = build_space_key_match(space_keys, "space_key")
    tx.execute(f"DELETE FROM file_spaces WHERE {cond}", params)
    orphan_rows = tx.query_all(
        "SELECT f.file_path FROM files f "
        "WHERE NOT EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = f.file_path) "
        "ORDER BY f.file_path"
    )
    orphans = tuple(str(r[0]) for r in orphan_rows)
    if orphans:
        delete_files(tx, orphans)
    tx.execute(
        "UPDATE files SET space_key = COALESCE("
        "(SELECT MIN(fs.space_key) FROM file_spaces fs WHERE fs.file_path = files.file_path), space_key) "
        f"WHERE {cond}",
        params,
    )
    return orphans


def bulk_insert_fresh_files_and_symbols(
    tx: WriteTransaction,
    items: Sequence[tuple[tuple[str, ...], FileSymbolGraph, bool, str]],
    file_gen: int,
) -> None:
    """Bulk-insert files, file_spaces, and symbols into an empty DB using 3 batched executemany calls."""
    if not items:
        return
    now_ns = time.time_ns()
    file_rows: list[tuple[object, ...]] = []
    space_rows: list[tuple[str, str]] = []
    sym_rows: list[tuple[object, ...]] = []

    for sp_keys, graph, is_code_domain, partial_modifier in items:
        norm_space = normalize_space_id(sp_keys[0])
        all_spaces = tuple(dict.fromkeys(normalize_space_id(s) for s in sp_keys))
        fp = graph.file_path
        is_code_int = 1 if is_code_domain else 0
        exp_json = (
            json.dumps(list(graph.exported_names), separators=(",", ":"), ensure_ascii=False)
            if graph.exported_names
            else "[]"
        )
        imp_json = encode_imports_json(graph.imports) if graph.imports else "[]"
        file_rows.append(
            (
                fp, norm_space, graph.language, is_code_int,
                graph.content_hash, graph.decl_sig_hash, graph.semantic_hash,
                1 if graph.is_barrel else 0, graph.module_doc_summary,
                exp_json, imp_json, file_gen, now_ns,
            )
        )
        for sk in all_spaces:
            space_rows.append((fp, sk))
        append_file_symbol_rows(sym_rows, graph, is_code_int, partial_modifier)

    tx.executemany(
        """INSERT INTO files (
            file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash,
            semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json,
            file_gen, updated_at_ns
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        file_rows,
    )
    if space_rows:
        tx.executemany("INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES (?, ?)", space_rows)
    if sym_rows:
        tx.executemany(
            """INSERT INTO symbols (
                symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language,
                is_code_domain, visibility, is_exported, is_partial,
                start_byte, end_byte, start_line, start_col, end_line, end_col, line_count,
                doc_summary, semantic_hash, detail_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            sym_rows,
        )


def upsert_file_and_symbols(
    tx: WriteTransaction,
    space_key: str,
    graph: FileSymbolGraph,
    is_code_domain: bool,
    partial_modifier: str,
    file_gen: int,
    *,
    space_keys: Sequence[str] = (),
    preserve_folded: bool = False,
    stats_out: Optional[list[tuple[tuple[str, ...], int, bool]]] = None,
) -> None:
    """Upsert one file's metadata, M:N file_spaces, and diff-minimized symbols."""
    now_ns = time.time_ns()
    norm_space = normalize_space_id(space_key)
    all_spaces = tuple(dict.fromkeys(normalize_space_id(s) for s in (space_keys or (norm_space,))))
    existing_spaces = {
        str(r[0]) for r in tx.query_all("SELECT space_key FROM file_spaces WHERE file_path = ?", (graph.file_path,))
    }
    existing_by_id: dict[str, tuple[object, ...]] = {}
    old_non_file_cnt = 0
    for r in tx.query_all(
        "SELECT symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
        "is_code_domain, visibility, is_exported, is_partial, "
        "start_byte, end_byte, start_line, start_col, end_line, end_col, line_count, "
        "doc_summary, semantic_hash, detail_json "
        "FROM symbols WHERE file_path = ?",
        (graph.file_path,),
    ):
        sid = str(r[0])
        if str(r[6]) != "file":
            old_non_file_cnt += 1
        existing_by_id[sid] = (
            sid, str(r[1]), str(r[2]) if r[2] is not None else None,
            str(r[3]), str(r[4]), str(r[5]), str(r[6]), str(r[7]),
            int(r[8]), str(r[9]), int(r[10]), int(r[11]),
            int(r[12]), int(r[13]), int(r[14]), int(r[15]), int(r[16]), int(r[17]), int(r[18]),
            str(r[19]), str(r[20]), str(r[21]) if r[21] is not None else None,
        )
    tx.execute(
        """INSERT INTO files (
            file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash,
            semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json,
            file_gen, updated_at_ns
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(file_path) DO UPDATE SET
            space_key=excluded.space_key,
            language=excluded.language,
            is_code_domain=excluded.is_code_domain,
            content_hash=excluded.content_hash,
            decl_sig_hash=excluded.decl_sig_hash,
            semantic_hash=excluded.semantic_hash,
            is_barrel=excluded.is_barrel,
            module_doc_summary=excluded.module_doc_summary,
            exported_json=excluded.exported_json,
            raw_imports_json=excluded.raw_imports_json,
            file_gen=excluded.file_gen,
            updated_at_ns=excluded.updated_at_ns""",
        (
            graph.file_path, norm_space, graph.language, 1 if is_code_domain else 0,
            graph.content_hash, graph.decl_sig_hash, graph.semantic_hash,
            1 if graph.is_barrel else 0, graph.module_doc_summary,
            json.dumps(list(graph.exported_names), separators=(",", ":"), ensure_ascii=False),
            encode_imports_json(graph.imports), file_gen, now_ns,
        ),
    )
    missing_spaces = [sk for sk in all_spaces if sk not in existing_spaces]
    if missing_spaces:
        tx.executemany(
            "INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES (?, ?)",
            [(graph.file_path, sk) for sk in missing_spaces],
        )
    sym_rows: list[tuple[object, ...]] = []
    inserted_ids: set[str] = set()
    append_file_symbol_rows(
        sym_rows,
        graph,
        1 if is_code_domain else 0,
        partial_modifier,
        inserted_ids=inserted_ids,
    )
    if not existing_by_id:
        if sym_rows:
            tx.executemany(
                """INSERT INTO symbols (
                    symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language,
                    is_code_domain, visibility, is_exported, is_partial,
                    start_byte, end_byte, start_line, start_col, end_line, end_col, line_count,
                    doc_summary, semantic_hash, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                sym_rows,
            )
    else:
        if not preserve_folded:
            tx.execute("DELETE FROM folded_groups WHERE file_path = ?", (graph.file_path,))
        to_delete_ids = [sid for sid in existing_by_id if sid not in inserted_ids]
        to_insert_rows = [row for row in sym_rows if row[0] not in existing_by_id]
        to_update_rows = [
            (*row[1:], row[0])
            for row in sym_rows
            if row[0] in existing_by_id and existing_by_id[row[0]] != row
        ]
        if to_delete_ids:
            for chunk in iter_chunks(to_delete_ids):
                ph = ",".join("?" for _ in chunk)
                tx.execute(f"DELETE FROM symbols WHERE symbol_id IN ({ph})", chunk)
        if to_update_rows:
            tx.executemany(
                """UPDATE symbols SET
                    file_path=?, parent_id=?, name=?, fqn=?, scope_json=?, kind=?, language=?,
                    is_code_domain=?, visibility=?, is_exported=?, is_partial=?,
                    start_byte=?, end_byte=?, start_line=?, start_col=?, end_line=?, end_col=?, line_count=?,
                    doc_summary=?, semantic_hash=?, detail_json=?
                WHERE symbol_id=?""",
                to_update_rows,
            )
        if to_insert_rows:
            tx.executemany(
                """INSERT INTO symbols (
                    symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language,
                    is_code_domain, visibility, is_exported, is_partial,
                    start_byte, end_byte, start_line, start_col, end_line, end_col, line_count,
                    doc_summary, semantic_hash, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                to_insert_rows,
            )
    if stats_out is not None:
        new_non_file_cnt = len(sym_rows) - 1
        union_spaces = tuple(sorted(existing_spaces | set(all_spaces)))
        stats_out.append((union_spaces, new_non_file_cnt - old_non_file_cnt, bool(missing_spaces)))


def write_folded_and_bindings(
    tx: WriteTransaction,
    folded_rows: Sequence[FoldedGroupRow],
    binding_rows: Sequence[ImportBindingRow],
) -> None:
    """Replace folded_groups and import_bindings inside an active WriteTransaction."""
    tx.execute("DELETE FROM folded_groups")
    if folded_rows:
        tx.executemany(
            "INSERT INTO folded_groups (group_key, symbol_id, file_path, is_primary) VALUES (?, ?, ?, ?)",
            [(f.group_key, f.symbol_id, f.file_path, 1 if f.is_primary else 0) for f in folded_rows],
        )
    tx.execute("DELETE FROM import_bindings")
    if binding_rows:
        tx.executemany(
            """INSERT INTO import_bindings (
                source_file, local_alias, target_expr, is_wildcard, is_reexport,
                target_file, target_ids_json, resolution_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    b.source_file, b.local_alias, b.target_expr,
                    1 if b.is_wildcard else 0, 1 if b.is_reexport else 0,
                    b.target_file,
                    json.dumps(list(b.target_ids), separators=(",", ":"), ensure_ascii=False),
                    b.resolution_status.value,
                )
                for b in binding_rows
            ],
        )


def _edge_row_to_tuple(e: ResolvedEdgeRow) -> tuple[object, ...]:
    return (
        e.source_file, 1 if e.is_synthetic else 0, e.edge_ord, e.target_ord,
        e.source_id, e.target_id, e.target_file, e.edge_kind.value,
        1 if e.is_code_edge else 0, e.target_expr, e.arg_count,
        e.resolution_status.value, e.span.start_byte, e.span.end_byte,
        e.span.start_line, e.span.start_col, e.span.end_line, e.span.end_col,
        e.snippet,
    )


_INSERT_EDGE_SQL: str = (
    "INSERT INTO edges ("
    "source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
    "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, "
    "start_byte, end_byte, start_line, start_col, end_line, end_col, snippet"
    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def write_edges_diff(
    tx: WriteTransaction,
    edges_by_file: Mapping[str, Sequence[ResolvedEdgeRow]],
    prev_fps: Mapping[str, str],
    *,
    force_files: frozenset[str] = frozenset(),
    edge_delta_out: Optional[list[int]] = None,
) -> int:
    """Diff-only SQLite writeback for edges table, skipping identical edge rows on incremental sync."""
    rewritten = 0
    edges_empty = (not prev_fps) and (tx.query_one("SELECT 1 FROM edges LIMIT 1") is None)
    all_files = sorted(set(edges_by_file.keys()) | set(force_files))
    if edges_empty:
        bulk_tuples: list[tuple[object, ...]] = []
        for fp in all_files:
            rows = edges_by_file.get(fp, ())
            if edge_delta_out is not None:
                edge_delta_out.append(len(rows))
            bulk_tuples.extend(_edge_row_to_tuple(e) for e in rows)
            rewritten += 1
        if bulk_tuples:
            tx.executemany(_INSERT_EDGE_SQL, bulk_tuples)
        return rewritten
    for fp in all_files:
        rows = edges_by_file.get(fp, ())
        new_tuples = [_edge_row_to_tuple(e) for e in rows]
        if fp not in force_files:
            if not rows and fp not in prev_fps:
                continue
            if prev_fps.get(fp) == edge_fingerprint(rows):
                continue
        elif fp not in prev_fps:
            ex_rows = [
                (
                    str(r[0]), int(r[1]), int(r[2]), int(r[3]),
                    str(r[4]), str(r[5]) if r[5] is not None else None,
                    str(r[6]) if r[6] is not None else None,
                    str(r[7]), int(r[8]), str(r[9]), int(r[10]) if r[10] is not None else None,
                    str(r[11]), int(r[12]), int(r[13]), int(r[14]), int(r[15]),
                    int(r[16]), int(r[17]), str(r[18]),
                )
                for r in tx.query_all(
                    "SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                    "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, "
                    "start_byte, end_byte, start_line, start_col, end_line, end_col, snippet "
                    "FROM edges WHERE source_file = ?",
                    (fp,),
                )
            ]
            if len(ex_rows) == len(new_tuples) and sorted(ex_rows) == sorted(new_tuples):
                continue
            if edge_delta_out is not None:
                edge_delta_out.append(len(new_tuples) - len(ex_rows))
        elif edge_delta_out is not None:
            cnt_r = tx.query_one("SELECT COUNT(*) FROM edges WHERE source_file = ?", (fp,))
            edge_delta_out.append(len(new_tuples) - (int(cnt_r[0]) if cnt_r is not None else 0))
        tx.execute("DELETE FROM edges WHERE source_file = ?", (fp,))
        if new_tuples:
            tx.executemany(_INSERT_EDGE_SQL, new_tuples)
        rewritten += 1
    return rewritten


def read_partial_siblings(
    reader: SnapshotReader,
    file_path: str,
) -> dict[str, tuple[PartialSiblingHint, ...]]:
    """Lock-free SnapshotReader query returning fqn -> sibling PartialSiblingHints for a file."""
    rows = reader.query_all(
        """SELECT s1.fqn, s2.file_path, s2.start_line, s2.end_line,
                  (SELECT COUNT(*) FROM symbols sc WHERE sc.parent_id = s2.symbol_id)
           FROM folded_groups fg1
           JOIN symbols s1 ON s1.symbol_id = fg1.symbol_id
           JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key
           JOIN symbols s2 ON s2.symbol_id = fg2.symbol_id
           WHERE fg1.file_path = ? AND fg2.file_path != ? AND fg1.group_key LIKE 'partial:%'
           ORDER BY s1.fqn, s2.file_path, s2.start_line""",
        (file_path, file_path),
    )
    grouped: dict[str, list[PartialSiblingHint]] = {}
    for r in rows:
        grouped.setdefault(str(r[0]), []).append(
            PartialSiblingHint(str(r[1]), int(r[2]), int(r[3]), int(r[4]))
        )
    return {k: tuple(v) for k, v in grouped.items()}


def save_status_stats_cache(
    tx: WriteTransaction,
    ast_gen: int,
) -> tuple[int, int, int]:
    """Persist generation-keyed file/symbol/edge and per-space counts into ast_meta for O(1) ast.status."""
    f_row = tx.query_one("SELECT COUNT(*) FROM files")
    s_row = tx.query_one("SELECT COUNT(*) FROM symbols WHERE kind != 'file'")
    e_row = tx.query_one("SELECT COUNT(*) FROM edges")
    total_files = int(f_row[0]) if f_row is not None else 0
    total_symbols = int(s_row[0]) if s_row is not None else 0
    total_edges = int(e_row[0]) if e_row is not None else 0
    f_by_sp = {
        str(r[0]): int(r[1])
        for r in tx.query_all("SELECT space_key, COUNT(*) FROM file_spaces GROUP BY space_key")
    }
    s_by_sp = {
        str(r[0]): int(r[1])
        for r in tx.query_all(
            "SELECT fs.space_key, COUNT(*) FROM file_spaces fs "
            "JOIN symbols s ON s.file_path = fs.file_path AND s.kind != 'file' "
            "GROUP BY fs.space_key"
        )
    }
    by_space = {
        sk: [f_by_sp.get(sk, 0), s_by_sp.get(sk, 0)]
        for sk in sorted(set(f_by_sp.keys()) | set(s_by_sp.keys()))
    }
    payload = json.dumps(
        {
            "gen": ast_gen,
            "total_files": total_files,
            "total_symbols": total_symbols,
            "total_edges": total_edges,
            "by_space": by_space,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    set_meta(tx, "ast_stats_cache", payload)
    return (total_files, total_symbols, total_edges)


def save_status_stats_cache_incremental(
    tx: WriteTransaction,
    prev_gen: int,
    ast_gen: int,
    *,
    sym_delta: int,
    edge_delta: int,
    space_sym_deltas: Mapping[str, int],
) -> tuple[int, int, int]:
    """Update ast_stats_cache in O(1) for body-only updates, falling back to full scan on cache miss."""
    cached = load_status_stats_cache(tx, prev_gen) if prev_gen > 0 else None
    if cached is None:
        return save_status_stats_cache(tx, ast_gen)
    total_files, total_symbols, total_edges, prev_by_space = cached
    new_total_syms = total_symbols + sym_delta
    new_total_edges = total_edges + edge_delta
    if new_total_syms < 0 or new_total_edges < 0:
        return save_status_stats_cache(tx, ast_gen)
    by_space: dict[str, list[int]] = {sk: [fc, sc] for sk, (fc, sc) in prev_by_space.items()}
    for sk, d_sym in space_sym_deltas.items():
        if sk not in by_space:
            return save_status_stats_cache(tx, ast_gen)
        updated_sc = by_space[sk][1] + d_sym
        if updated_sc < 0:
            return save_status_stats_cache(tx, ast_gen)
        by_space[sk][1] = updated_sc
    payload = json.dumps(
        {
            "gen": ast_gen,
            "total_files": total_files,
            "total_symbols": new_total_syms,
            "total_edges": new_total_edges,
            "by_space": by_space,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    set_meta(tx, "ast_stats_cache", payload)
    return (total_files, new_total_syms, new_total_edges)


def load_status_stats_cache(
    reader: SnapshotReader | WriteTransaction,
    expected_gen: int,
) -> Optional[tuple[int, int, int, dict[str, tuple[int, int]]]]:
    """Read generation-matched status stats cache from ast_meta; returns None on miss or mismatch."""
    raw = get_meta(reader, "ast_stats_cache")
    if not raw:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(doc, dict) or doc.get("gen") != expected_gen:
        return None
    raw_sp = doc.get("by_space")
    if not isinstance(raw_sp, dict):
        return None
    by_space: dict[str, tuple[int, int]] = {}
    for k, v in raw_sp.items():
        if isinstance(k, str) and isinstance(v, list) and len(v) == 2 and type(v[0]) is int and type(v[1]) is int:
            by_space[k] = (v[0], v[1])
        else:
            return None
    tf, ts, te = doc.get("total_files"), doc.get("total_symbols"), doc.get("total_edges")
    if type(tf) is not int or type(ts) is not int or type(te) is not int:
        return None
    return (tf, ts, te, by_space)
