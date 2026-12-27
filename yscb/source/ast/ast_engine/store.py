"""SQLite WAL 7-table persistence layer (v1-v4 migrations) for `storage.local://ast/index.db`."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
import hashlib
import json
from pathlib import PurePosixPath
import time
from typing import Final, Optional
from urllib.parse import unquote

from core.surface.sdk import ErrorCode, ModuleDatabase, SchemaMigration, ScopedVfs, YscbError
from core.surface.sdk.advanced import SnapshotReader, WriteTransaction

from .grammar_registry import normalize_space_id

from .link_types import (
    FoldedGroupRow,
    ImportBindingRow,
    LinkFileRecord,
    LinkRawEdge,
    LinkSymbolHeader,
    ResolvedEdgeRow,
    normalize_rel_ref_path,
)
from .models import (
    CallableDetail,
    EdgeKind,
    FileSymbolGraph,
    ImportSpec,
    PartialSiblingHint,
    ResolutionStatus,
    SectionDetail,
    Span,
    SymbolDetail,
    SymbolNode,
    TypeDetail,
    ValueDetail,
    detail_to_dict,
    strip_angle_generics,
)

DB_FILENAME: Final[str] = "index.db"
DB_URI: Final[str] = "storage.local://ast/index.db"
SQLITE_IN_CHUNK_SIZE: Final[int] = 500


def iter_chunks(items: Sequence[str], chunk_size: int = SQLITE_IN_CHUNK_SIZE) -> Iterator[tuple[str, ...]]:
    """Yield bounded slices of items so SQLite IN (...) queries stay well below the 999 bind-variable limit."""
    eff_size = max(1, chunk_size)
    for start in range(0, len(items), eff_size):
        yield tuple(items[start : start + eff_size])

_MIGRATION_V1_STATEMENTS: Final[tuple[str, ...]] = (
    """CREATE TABLE files (
        file_path          TEXT PRIMARY KEY,
        space_key          TEXT NOT NULL,
        language           TEXT NOT NULL,
        is_code_domain     INTEGER NOT NULL DEFAULT 1,
        content_hash       TEXT NOT NULL,
        decl_sig_hash      TEXT NOT NULL,
        semantic_hash      TEXT NOT NULL,
        is_barrel          INTEGER NOT NULL DEFAULT 0,
        module_doc_summary TEXT NOT NULL DEFAULT '',
        exported_json      TEXT NOT NULL DEFAULT '[]',
        raw_imports_json   TEXT NOT NULL DEFAULT '[]',
        file_gen           INTEGER NOT NULL,
        updated_at_ns      INTEGER NOT NULL
    )""",
    "CREATE INDEX idx_files_lang ON files(language)",
    "CREATE INDEX idx_files_barrel ON files(is_barrel) WHERE is_barrel = 1",
    """CREATE TABLE symbols (
        symbol_id      TEXT PRIMARY KEY,
        file_path      TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        parent_id      TEXT,
        name           TEXT NOT NULL,
        fqn            TEXT NOT NULL,
        scope_json     TEXT NOT NULL DEFAULT '[]',
        kind           TEXT NOT NULL,
        language       TEXT NOT NULL,
        is_code_domain INTEGER NOT NULL DEFAULT 1,
        visibility     TEXT NOT NULL DEFAULT 'public',
        is_exported    INTEGER NOT NULL DEFAULT 0,
        is_partial     INTEGER NOT NULL DEFAULT 0,
        start_byte     INTEGER NOT NULL,
        end_byte       INTEGER NOT NULL,
        start_line     INTEGER NOT NULL,
        start_col      INTEGER NOT NULL,
        end_line       INTEGER NOT NULL,
        end_col        INTEGER NOT NULL,
        line_count     INTEGER NOT NULL,
        doc_summary    TEXT NOT NULL DEFAULT '',
        semantic_hash  TEXT NOT NULL DEFAULT '',
        detail_json    TEXT
    )""",
    "CREATE INDEX idx_sym_file ON symbols(file_path, start_line)",
    "CREATE INDEX idx_sym_parent ON symbols(parent_id)",
    "CREATE INDEX idx_sym_fqn ON symbols(fqn)",
    "CREATE INDEX idx_sym_name_kind ON symbols(name, kind, visibility)",
    "CREATE INDEX idx_sym_name_nc ON symbols(name COLLATE NOCASE)",
    "CREATE INDEX idx_sym_lines ON symbols(is_code_domain, line_count DESC)",
    """CREATE TABLE folded_groups (
        group_key  TEXT NOT NULL,
        symbol_id  TEXT NOT NULL REFERENCES symbols(symbol_id) ON DELETE CASCADE,
        file_path  TEXT NOT NULL,
        is_primary INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (group_key, symbol_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX idx_folded_sym ON folded_groups(symbol_id)",
    """CREATE TABLE import_bindings (
        source_file       TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        local_alias       TEXT NOT NULL,
        target_expr       TEXT NOT NULL,
        is_wildcard       INTEGER NOT NULL DEFAULT 0,
        is_reexport       INTEGER NOT NULL DEFAULT 0,
        target_file       TEXT,
        target_ids_json   TEXT NOT NULL DEFAULT '[]',
        resolution_status TEXT NOT NULL,
        PRIMARY KEY (source_file, local_alias)
    )""",
    "CREATE INDEX idx_imp_target_file ON import_bindings(target_file) WHERE target_file IS NOT NULL",
    """CREATE TABLE edges (
        edge_id           INTEGER PRIMARY KEY,
        source_file       TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        is_synthetic      INTEGER NOT NULL DEFAULT 0,
        edge_ord          INTEGER NOT NULL,
        target_ord        INTEGER NOT NULL DEFAULT 0,
        source_id         TEXT NOT NULL,
        target_id         TEXT,
        target_file       TEXT,
        edge_kind         TEXT NOT NULL,
        is_code_edge      INTEGER NOT NULL DEFAULT 1,
        target_expr       TEXT NOT NULL,
        arg_count         INTEGER,
        resolution_status TEXT NOT NULL,
        start_byte        INTEGER NOT NULL,
        end_byte          INTEGER NOT NULL,
        start_line        INTEGER NOT NULL,
        start_col         INTEGER NOT NULL,
        end_line          INTEGER NOT NULL,
        end_col           INTEGER NOT NULL,
        snippet           TEXT NOT NULL DEFAULT '',
        UNIQUE (source_file, is_synthetic, edge_ord, target_ord)
    )""",
    "CREATE INDEX idx_edges_out ON edges(source_id, edge_kind, is_code_edge, target_id, resolution_status)",
    "CREATE INDEX idx_edges_in ON edges(target_id, edge_kind, is_code_edge, source_id, resolution_status) WHERE target_id IS NOT NULL",
    "CREATE INDEX idx_edges_src_file ON edges(source_file, edge_kind)",
    "CREATE INDEX idx_edges_tgt_file ON edges(target_file) WHERE target_file IS NOT NULL",
    "CREATE INDEX idx_edges_status ON edges(resolution_status, edge_kind)",
)

_MIGRATION_V2_STATEMENTS: Final[tuple[str, ...]] = (
    """CREATE TABLE IF NOT EXISTS file_spaces (
        file_path TEXT NOT NULL REFERENCES files(file_path) ON DELETE CASCADE,
        space_key TEXT NOT NULL,
        PRIMARY KEY (file_path, space_key)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS idx_file_spaces_space ON file_spaces(space_key)",
    "INSERT OR IGNORE INTO file_spaces (file_path, space_key) SELECT file_path, space_key FROM files",
    """CREATE TABLE IF NOT EXISTS ast_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    ) WITHOUT ROWID""",
)

_MIGRATION_V3_STATEMENTS: Final[tuple[str, ...]] = (
    "CREATE INDEX IF NOT EXISTS idx_folded_file ON folded_groups(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_sym_file_byte ON symbols(file_path, start_byte)",
)

_MIGRATION_V4_STATEMENTS: Final[tuple[str, ...]] = (
    "DROP INDEX IF EXISTS idx_edges_src_file",
    "DROP INDEX IF EXISTS idx_edges_tgt_file",
    "DROP INDEX IF EXISTS idx_edges_status",
    "DROP INDEX IF EXISTS idx_edges_out",
    "CREATE INDEX IF NOT EXISTS idx_edges_out ON edges(source_id, edge_kind, is_code_edge, target_id, resolution_status) WHERE target_id IS NOT NULL",
)

# Exact 15 secondary indexes of schema v4 (excludes the 3 v1 indexes dropped in v4).
_V4_SECONDARY_INDEX_NAMES: Final[tuple[str, ...]] = (
    "idx_files_lang",
    "idx_files_barrel",
    "idx_sym_file",
    "idx_sym_parent",
    "idx_sym_fqn",
    "idx_sym_name_kind",
    "idx_sym_name_nc",
    "idx_sym_lines",
    "idx_sym_file_byte",
    "idx_folded_sym",
    "idx_folded_file",
    "idx_imp_target_file",
    "idx_edges_out",
    "idx_edges_in",
    "idx_file_spaces_space",
)

_V4_SECONDARY_INDEX_CREATE_SQL: Final[tuple[str, ...]] = (
    "CREATE INDEX IF NOT EXISTS idx_files_lang ON files(language)",
    "CREATE INDEX IF NOT EXISTS idx_files_barrel ON files(is_barrel) WHERE is_barrel = 1",
    "CREATE INDEX IF NOT EXISTS idx_sym_file ON symbols(file_path, start_line)",
    "CREATE INDEX IF NOT EXISTS idx_sym_parent ON symbols(parent_id)",
    "CREATE INDEX IF NOT EXISTS idx_sym_fqn ON symbols(fqn)",
    "CREATE INDEX IF NOT EXISTS idx_sym_name_kind ON symbols(name, kind, visibility)",
    "CREATE INDEX IF NOT EXISTS idx_sym_name_nc ON symbols(name COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_sym_lines ON symbols(is_code_domain, line_count DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sym_file_byte ON symbols(file_path, start_byte)",
    "CREATE INDEX IF NOT EXISTS idx_folded_sym ON folded_groups(symbol_id)",
    "CREATE INDEX IF NOT EXISTS idx_folded_file ON folded_groups(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_imp_target_file ON import_bindings(target_file) WHERE target_file IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_edges_out ON edges(source_id, edge_kind, is_code_edge, target_id, resolution_status) WHERE target_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_edges_in ON edges(target_id, edge_kind, is_code_edge, source_id, resolution_status) WHERE target_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_file_spaces_space ON file_spaces(space_key)",
)

AST_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initial AST 2.0 5-table normalized symbol and relation graph schema",
        sql_statements=_MIGRATION_V1_STATEMENTS,
    ),
    SchemaMigration(
        version=2,
        description="Add M:N file_spaces membership table and ast_meta configuration table",
        sql_statements=_MIGRATION_V2_STATEMENTS,
    ),
    SchemaMigration(
        version=3,
        description="Add folded_groups(file_path) and symbols(file_path, start_byte) covering indexes",
        sql_statements=_MIGRATION_V3_STATEMENTS,
    ),
    SchemaMigration(
        version=4,
        description="Drop redundant/unused edges indexes and make idx_edges_out partial (WHERE target_id IS NOT NULL)",
        sql_statements=_MIGRATION_V4_STATEMENTS,
    ),
)


def build_space_key_match(spaces: Sequence[str], col_expr: str = "space_key") -> tuple[str, tuple[object, ...]]:
    """Build SQL predicate matching normalized exact space IDs and '/name' union spaces."""
    parts: list[str] = []
    params: list[object] = []
    for sp in spaces:
        norm = normalize_space_id(sp)
        if norm.startswith("/"):
            parts.append(f"({col_expr} = ? OR {col_expr} GLOB ?)")
            params.extend((norm, f"*{norm}"))
        else:
            parts.append(f"{col_expr} = ?")
            params.append(norm)
    return (" OR ".join(parts), tuple(params))


def space_key_matches_targets(space_key: str, target_spaces: Sequence[str]) -> bool:
    """Return True if normalized space_key matches any exact or '/name' union space target."""
    norm_key = normalize_space_id(space_key)
    for sp in target_spaces:
        norm_t = normalize_space_id(sp)
        if norm_key == norm_t:
            return True
        if norm_t.startswith("/") and norm_key.endswith(norm_t):
            return True
    return False


def expand_union_target_spaces(
    target_spaces: Sequence[str],
    configured_spaces: Sequence[str],
) -> tuple[str, ...]:
    """Expand '/name' union targets to matching configured owned spaces unless '/name' is directly configured."""
    cfg_norm = tuple(normalize_space_id(s) for s in configured_spaces)
    cfg_set = frozenset(cfg_norm)
    out: list[str] = []
    seen: set[str] = set()
    for sp in target_spaces:
        norm = normalize_space_id(sp)
        if norm.startswith("/") and norm not in cfg_set:
            matched = [c for c in cfg_norm if c != norm and c.endswith(norm)]
            if matched:
                for m in matched:
                    if m not in seen:
                        seen.add(m)
                        out.append(m)
                continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return tuple(out)


def build_space_filter_clause(
    spaces: Sequence[str],
    file_path_col: str,
) -> tuple[str, tuple[object, ...]]:
    """Build an M:N file_spaces EXISTS predicate supporting exact and '/name' union space IDs."""
    if not spaces:
        return ("", ())
    cond, params = build_space_key_match(spaces, "fs.space_key")
    return (
        f"EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = {file_path_col} AND ({cond}))",
        params,
    )


def encode_detail_json(detail: Optional[SymbolDetail]) -> Optional[str]:
    """Serialize role-typed SymbolDetail to compact JSON string."""
    doc = detail_to_dict(detail)
    if doc is None:
        return None
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False)


def decode_detail_json(raw: Optional[str]) -> Optional[SymbolDetail]:
    """Deserialize compact JSON string back into typed SymbolDetail."""
    if not raw:
        return None
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        return None
    dk = doc.get("detail_kind")
    if dk == "callable":
        return CallableDetail(
            signature=str(doc.get("signature", "")),
            return_type=str(doc.get("return_type", "")),
            arg_count=int(doc.get("arg_count", 0)),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
            decorators=tuple(str(x) for x in doc.get("decorators", ())),
        )
    if dk == "type":
        return TypeDetail(
            signature=str(doc.get("signature", "")),
            bases=tuple(str(x) for x in doc.get("bases", ())),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
            decorators=tuple(str(x) for x in doc.get("decorators", ())),
        )
    if dk == "value":
        return ValueDetail(
            type_expr=str(doc.get("type_expr", "")),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
        )
    if dk == "section":
        return SectionDetail(level=int(doc.get("level", 1)))
    return None


def encode_imports_json(imports: Sequence[ImportSpec]) -> str:
    """Serialize L0 ImportSpec sequence into files.raw_imports_json."""
    items = [
        {
            "a": imp.local_alias,
            "t": imp.target_expr,
            "r": imp.relative_level,
            "f": list(imp.flags),
            "s": [
                imp.span.start_byte, imp.span.end_byte,
                imp.span.start_line, imp.span.start_col,
                imp.span.end_line, imp.span.end_col,
            ],
        }
        for imp in imports
    ]
    return json.dumps(items, separators=(",", ":"), ensure_ascii=False)


def decode_imports_json(raw: str) -> tuple[ImportSpec, ...]:
    """Deserialize files.raw_imports_json back into ImportSpec tuple."""
    if not raw:
        return ()
    data = json.loads(raw)
    if not isinstance(data, list):
        return ()
    out: list[ImportSpec] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        sp_raw = item.get("s", [0, 0, 1, 0, 1, 0])
        sp = Span(int(sp_raw[0]), int(sp_raw[1]), int(sp_raw[2]), int(sp_raw[3]), int(sp_raw[4]), int(sp_raw[5]))
        out.append(
            ImportSpec(
                local_alias=str(item.get("a", "")),
                target_expr=str(item.get("t", "")),
                span=sp,
                relative_level=int(item.get("r", 0)),
                flags=tuple(str(x) for x in item.get("f", ())),
            )
        )
    return tuple(out)


def edge_fingerprint(rows: Sequence[ResolvedEdgeRow]) -> str:
    """Compute canonical SHA-256 fingerprint of a file's resolved edge rows for diff-only writeback."""
    payload = [
        (
            1 if r.is_synthetic else 0,
            r.edge_ord,
            r.target_ord,
            r.source_id,
            r.target_id,
            r.target_file,
            r.edge_kind.value,
            1 if r.is_code_edge else 0,
            r.target_expr,
            r.arg_count,
            r.resolution_status.value,
            r.span.start_byte,
            r.span.end_byte,
            r.span.start_line,
            r.span.start_col,
            r.span.end_line,
            r.span.end_col,
            r.snippet,
        )
        for r in rows
    ]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def graph_to_link_record(
    graph: FileSymbolGraph,
    space_key: str,
    is_code_domain: bool,
    partial_modifier: str,
) -> LinkFileRecord:
    """Convert an L0 FileSymbolGraph into an in-memory LinkFileRecord."""
    headers: list[LinkSymbolHeader] = []
    exported_set = set(graph.exported_names)

    def _walk(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
        for nd in nodes:
            vis = "public"
            mods: tuple[str, ...] = ()
            arg_cnt: Optional[int] = None
            t_expr = ""
            bases: tuple[str, ...] = ()
            if isinstance(nd.detail, CallableDetail):
                vis, mods, arg_cnt = nd.detail.visibility, nd.detail.modifiers, nd.detail.arg_count
            elif isinstance(nd.detail, TypeDetail):
                vis, mods, bases = nd.detail.visibility, nd.detail.modifiers, nd.detail.bases
            elif isinstance(nd.detail, ValueDetail):
                vis, mods, t_expr = nd.detail.visibility, nd.detail.modifiers, nd.detail.type_expr
            is_exp = (parent_id is None) and (("exported" in mods) or (nd.name in exported_set))
            is_part = bool(partial_modifier) and (partial_modifier in mods)
            headers.append(
                LinkSymbolHeader(
                    symbol_id=nd.id,
                    file_path=graph.file_path,
                    parent_id=parent_id,
                    name=nd.name,
                    fqn=nd.fqn,
                    scope_path=nd.scope_path,
                    kind=nd.kind,
                    language=graph.language,
                    is_code_domain=is_code_domain,
                    visibility=vis,
                    is_exported=is_exp,
                    is_partial=is_part,
                    span=nd.span,
                    arg_count=arg_cnt,
                    type_expr=t_expr,
                    bases=bases,
                    modifiers=mods,
                )
            )
            if nd.children:
                _walk(nd.children, nd.id)

    _walk(graph.root_nodes, None)
    return LinkFileRecord(
        file_path=graph.file_path,
        space_key=space_key,
        language=graph.language,
        is_code_domain=is_code_domain,
        is_barrel=graph.is_barrel,
        decl_sig_hash=graph.decl_sig_hash,
        exported_names=graph.exported_names,
        imports=graph.imports,
        symbols=tuple(headers),
        raw_edges=(),
        outgoing_edges=graph.outgoing_edges,
    )


def _row_to_link_symbol_header(r: Sequence[object]) -> LinkSymbolHeader:
    det = decode_detail_json(str(r[18]) if r[18] is not None else None)
    arg_cnt = det.arg_count if isinstance(det, CallableDetail) else None
    t_expr = det.type_expr if isinstance(det, ValueDetail) else ""
    bases = det.bases if isinstance(det, TypeDetail) else ()
    mods = det.modifiers if isinstance(det, (CallableDetail, TypeDetail, ValueDetail)) else ()
    sp = Span(
        int(str(r[12])), int(str(r[13])), int(str(r[14])),
        int(str(r[15])), int(str(r[16])), int(str(r[17])),
    )
    return LinkSymbolHeader(
        symbol_id=str(r[0]), file_path=str(r[1]),
        parent_id=str(r[2]) if r[2] is not None else None,
        name=str(r[3]), fqn=str(r[4]),
        scope_path=tuple(str(x) for x in json.loads(str(r[5]))),
        kind=str(r[6]), language=str(r[7]),
        is_code_domain=bool(r[8]), visibility=str(r[9]),
        is_exported=bool(r[10]), is_partial=bool(r[11]),
        span=sp, arg_count=arg_cnt, type_expr=t_expr, bases=bases, modifiers=mods,
    )


_LINK_SYM_COLS: Final[str] = (
    "symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
    "is_code_domain, visibility, is_exported, is_partial, "
    "start_byte, end_byte, start_line, start_col, end_line, end_col, detail_json"
)
_TYPE_KINDS_STORE: Final[frozenset[str]] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})
_TYPE_KINDS_SQL: Final[str] = "('class','struct','interface','enum','type_alias','union')"


def _resolve_hop_field_types(
    tx: WriteTransaction,
    type_expr_cands: Sequence[tuple[str, str]],
    bindings_by_file: Mapping[str, Mapping[str, ImportBindingRow]],
    syms_by_id: Mapping[str, LinkSymbolHeader],
    syms_by_file_name: Mapping[tuple[str, str], Sequence[LinkSymbolHeader]],
    loaded_full_files: set[str],
    visited_types: set[str],
    next_types: set[str],
    ingest_fn: Callable[[Sequence[Sequence[object]]], list[LinkSymbolHeader]],
) -> None:
    """Resolve field type_exprs for body-only hops via all 4 _resolve_type_name paths."""
    parsed_cands: list[tuple[str, str]] = []
    seen_cands: set[tuple[str, str]] = set()
    missing_tids: set[str] = set()
    for src_file, raw_expr in type_expr_cands:
        cleaned = strip_angle_generics(raw_expr.strip(), preserve_unmatched_gt=True).split("[", 1)[0].strip()
        if not cleaned:
            continue
        short = cleaned.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        if not short or (src_file, short) in seen_cands:
            continue
        seen_cands.add((src_file, short))
        parsed_cands.append((src_file, short))
        f_binds = bindings_by_file.get(src_file, {})
        exp_b = f_binds.get(short)
        if exp_b is not None:
            for tid in exp_b.target_ids:
                if tid not in syms_by_id:
                    missing_tids.add(tid)
        for wb in f_binds.values():
            if wb.is_wildcard:
                for tid in wb.target_ids:
                    if tid not in syms_by_id:
                        missing_tids.add(tid)
    if missing_tids:
        for chunk in iter_chunks(sorted(missing_tids)):
            ph = ",".join("?" for _ in chunk)
            ingest_fn(tx.query_all(f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND symbol_id IN ({ph})", chunk))
    for src_file, short in parsed_cands:
        if src_file not in loaded_full_files and not syms_by_file_name.get((src_file, short)):
            ingest_fn(
                tx.query_all(
                    f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE file_path = ? AND name = ? AND kind IN {_TYPE_KINDS_SQL}",
                    (src_file, short),
                )
            )
        same_tid = next(
            (s.symbol_id for s in syms_by_file_name.get((src_file, short), ()) if s.kind in _TYPE_KINDS_STORE),
            None,
        )
        if same_tid is not None:
            if same_tid not in visited_types:
                next_types.add(same_tid)
            continue
        f_binds = bindings_by_file.get(src_file, {})
        exp_b = f_binds.get(short)
        if exp_b is not None:
            exp_tid = next(
                (
                    tid
                    for tid in exp_b.target_ids
                    if (ts := syms_by_id.get(tid)) is not None and ts.kind in _TYPE_KINDS_STORE
                ),
                None,
            )
            if exp_tid is not None:
                if exp_tid not in visited_types:
                    next_types.add(exp_tid)
                continue
        wc_tid: Optional[str] = None
        for wb in f_binds.values():
            if not wb.is_wildcard or (wb.target_file is None and not wb.target_ids):
                continue
            if wb.target_file is not None:
                if wb.target_file not in loaded_full_files and not syms_by_file_name.get((wb.target_file, short)):
                    ingest_fn(
                        tx.query_all(
                            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE file_path = ? AND name = ? AND kind IN {_TYPE_KINDS_SQL}",
                            (wb.target_file, short),
                        )
                    )
                wc_tid = next(
                    (s.symbol_id for s in syms_by_file_name.get((wb.target_file, short), ()) if s.kind in _TYPE_KINDS_STORE),
                    None,
                )
                if wc_tid is not None:
                    break
            wc_tid = next(
                (
                    tid
                    for tid in wb.target_ids
                    if (ts := syms_by_id.get(tid)) is not None and ts.kind in _TYPE_KINDS_STORE and ts.name == short
                ),
                None,
            )
            if wc_tid is not None:
                break
        if wc_tid is not None:
            if wc_tid not in visited_types:
                next_types.add(wc_tid)
            continue
        g_rows = tx.query_all(
            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE name = ? AND kind IN {_TYPE_KINDS_SQL} LIMIT 2",
            (short,),
        )
        if len(g_rows) == 1:
            ingest_fn(g_rows)
            g_tid = str(g_rows[0][0])
            if g_tid not in visited_types:
                next_types.add(g_tid)


def _assemble_link_file_records(
    file_rows: Sequence[Sequence[object]],
    sym_rows: Sequence[Sequence[object]],
    edge_rows: Sequence[Sequence[object]],
) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
    """Assemble LinkFileRecords and existing edge fingerprints from queried file/symbol/edge rows."""
    syms_by_file: dict[str, list[LinkSymbolHeader]] = {}
    for r in sym_rows:
        hdr = _row_to_link_symbol_header(r)
        syms_by_file.setdefault(hdr.file_path, []).append(hdr)

    raw_edges_by_file: dict[str, list[LinkRawEdge]] = {}
    existing_resolved_by_file: dict[str, list[ResolvedEdgeRow]] = {}
    for r in edge_rows:
        sf = str(r[0])
        is_syn = bool(r[1])
        e_ord = int(r[2])
        t_ord = int(r[3])
        sp = Span(int(r[12]), int(r[13]), int(r[14]), int(r[15]), int(r[16]), int(r[17]))
        ek = EdgeKind(str(r[7]))
        rs = ResolutionStatus(str(r[11]))
        arg_c = int(r[10]) if r[10] is not None else None
        existing_resolved_by_file.setdefault(sf, []).append(
            ResolvedEdgeRow(
                sf, is_syn, e_ord, t_ord, str(r[4]),
                str(r[5]) if r[5] is not None else None,
                str(r[6]) if r[6] is not None else None,
                ek, bool(r[8]), str(r[9]), arg_c, rs, sp, str(r[18]),
            )
        )
        if not is_syn and t_ord == 0:
            raw_edges_by_file.setdefault(sf, []).append(
                LinkRawEdge(e_ord, str(r[4]), str(r[9]), ek, bool(r[8]), sp, arg_c, str(r[18]))
            )

    records: dict[str, LinkFileRecord] = {}
    for fr in file_rows:
        fp = str(fr[0])
        records[fp] = LinkFileRecord(
            file_path=fp, space_key=str(fr[1]), language=str(fr[2]),
            is_code_domain=bool(fr[3]), is_barrel=bool(fr[4]), decl_sig_hash=str(fr[5]),
            exported_names=tuple(str(x) for x in json.loads(str(fr[6]))),
            imports=decode_imports_json(str(fr[7])),
            symbols=tuple(syms_by_file.get(fp, ())),
            raw_edges=tuple(raw_edges_by_file.get(fp, ())),
        )
    prev_fps = {fp: edge_fingerprint(rows) for fp, rows in existing_resolved_by_file.items()}
    return (records, prev_fps)


def _append_file_symbol_rows(
    sym_rows: list[tuple[object, ...]],
    graph: FileSymbolGraph,
    is_code_int: int,
    partial_modifier: str,
    *,
    inserted_ids: Optional[set[str]] = None,
) -> None:
    """Append synthetic __file__ row and flattened SymbolNode rows for one FileSymbolGraph."""
    fp = graph.file_path
    file_sym_id = f"{fp}::__file__"
    slash_idx = fp.rfind("/")
    base_name = fp[slash_idx + 1 :] if slash_idx >= 0 else fp
    if inserted_ids is not None:
        inserted_ids.add(file_sym_id)
    sym_rows.append(
        (
            file_sym_id,
            fp,
            None,
            base_name,
            "__file__",
            "[]",
            "file",
            graph.language,
            is_code_int,
            "public",
            0,
            0,
            0,
            0,
            1,
            0,
            1,
            0,
            1,
            graph.module_doc_summary,
            graph.semantic_hash,
            None,
        )
    )
    exported_set = set(graph.exported_names) if graph.exported_names else None

    def _collect(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
        for nd in nodes:
            vis = "public"
            mods: tuple[str, ...] = ()
            det = nd.detail
            if isinstance(det, (CallableDetail, TypeDetail, ValueDetail)):
                vis, mods = det.visibility, det.modifiers
            is_exp = (
                1
                if (
                    parent_id is None
                    and (("exported" in mods) or (exported_set is not None and nd.name in exported_set))
                )
                else 0
            )
            is_part = 1 if (partial_modifier and partial_modifier in mods) else 0
            if inserted_ids is not None:
                inserted_ids.add(nd.id)
            sp = nd.span
            scope_json = (
                json.dumps(list(nd.scope_path), separators=(",", ":"), ensure_ascii=False)
                if nd.scope_path
                else "[]"
            )
            sym_rows.append(
                (
                    nd.id,
                    fp,
                    parent_id,
                    nd.name,
                    nd.fqn,
                    scope_json,
                    nd.kind,
                    nd.language,
                    is_code_int,
                    vis,
                    is_exp,
                    is_part,
                    sp.start_byte,
                    sp.end_byte,
                    sp.start_line,
                    sp.start_col,
                    sp.end_line,
                    sp.end_col,
                    sp.line_count,
                    nd.doc_summary,
                    nd.semantic_hash,
                    encode_detail_json(det),
                )
            )
            if nd.children:
                _collect(nd.children, nd.id)

    _collect(graph.root_nodes, None)


class AstStore:
    """Lifecycle and SQLite WAL persistence wrapper around ModuleDatabase (v1-v4 schema)."""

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

    def get_meta(self, reader: SnapshotReader | WriteTransaction, key: str) -> Optional[str]:
        """Read a metadata value from ast_meta inside a SnapshotReader or WriteTransaction."""
        row = reader.query_one("SELECT value FROM ast_meta WHERE key = ?", (key,))
        return str(row[0]) if row is not None else None

    def set_meta(self, tx: WriteTransaction, key: str, value: str) -> None:
        """Upsert a metadata value into ast_meta inside an active WriteTransaction."""
        tx.execute(
            "INSERT INTO ast_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def load_file_decl_hashes(self, tx: WriteTransaction, file_paths: Sequence[str]) -> dict[str, str]:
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

    def delete_files(self, tx: WriteTransaction, file_paths: Sequence[str]) -> int:
        """Delete files by exact file_path (cascades to file_spaces, symbols, folded_groups, import_bindings, edges)."""
        if not file_paths:
            return 0
        tx.executemany("DELETE FROM files WHERE file_path = ?", [(p,) for p in file_paths])
        return len(file_paths)

    def delete_files_for_space(
        self,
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
            self.delete_files(tx, orphans)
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

    def list_matching_space_keys(self, tx: WriteTransaction, space_keys: Sequence[str]) -> tuple[str, ...]:
        """Return all distinct file_spaces.space_key values matched by space_keys prior to clean_space."""
        if not space_keys:
            return ()
        cond, params = build_space_key_match(space_keys, "space_key")
        rows = tx.query_all(f"SELECT DISTINCT space_key FROM file_spaces WHERE {cond} ORDER BY space_key", params)
        return tuple(str(r[0]) for r in rows if r and r[0])

    def clean_space(self, tx: WriteTransaction, space_keys: Sequence[str]) -> tuple[str, ...]:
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
            self.delete_files(tx, orphans)
        tx.execute(
            "UPDATE files SET space_key = COALESCE("
            "(SELECT MIN(fs.space_key) FROM file_spaces fs WHERE fs.file_path = files.file_path), space_key) "
            f"WHERE {cond}",
            params,
        )
        return orphans

    def drop_secondary_indexes(self, tx: WriteTransaction) -> None:
        """Drop all 15 v4 secondary indexes after DELETE FROM files for fast bulk rebuild insertion."""
        for idx_name in _V4_SECONDARY_INDEX_NAMES:
            tx.execute(f"DROP INDEX IF EXISTS {idx_name}")

    def recreate_secondary_indexes(self, tx: WriteTransaction) -> None:
        """Recreate the exact 15 v4 secondary indexes inside the same bulk-rebuild transaction."""
        for stmt in _V4_SECONDARY_INDEX_CREATE_SQL:
            tx.execute(stmt)

    def bulk_insert_fresh_files_and_symbols(
        self,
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
                    fp,
                    norm_space,
                    graph.language,
                    is_code_int,
                    graph.content_hash,
                    graph.decl_sig_hash,
                    graph.semantic_hash,
                    1 if graph.is_barrel else 0,
                    graph.module_doc_summary,
                    exp_json,
                    imp_json,
                    file_gen,
                    now_ns,
                )
            )
            for sk in all_spaces:
                space_rows.append((fp, sk))
            _append_file_symbol_rows(sym_rows, graph, is_code_int, partial_modifier)

        tx.executemany(
            """INSERT INTO files (
                file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash,
                semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json,
                file_gen, updated_at_ns
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            file_rows,
        )
        if space_rows:
            tx.executemany(
                "INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES (?, ?)",
                space_rows,
            )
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
        self,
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
        assume_empty: bool = False,
    ) -> None:
        """Upsert one file's metadata, M:N file_spaces, and diff-minimized symbols."""
        now_ns = time.time_ns()
        norm_space = normalize_space_id(space_key)
        all_spaces = tuple(dict.fromkeys(normalize_space_id(s) for s in (space_keys or (norm_space,))))
        existing_spaces: set[str] = set()
        existing_by_id: dict[str, tuple[object, ...]] = {}
        old_non_file_cnt = 0
        if not assume_empty:
            existing_spaces = {
                str(r[0]) for r in tx.query_all("SELECT space_key FROM file_spaces WHERE file_path = ?", (graph.file_path,))
            }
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
                graph.file_path,
                norm_space,
                graph.language,
                1 if is_code_domain else 0,
                graph.content_hash,
                graph.decl_sig_hash,
                graph.semantic_hash,
                1 if graph.is_barrel else 0,
                graph.module_doc_summary,
                json.dumps(list(graph.exported_names), separators=(",", ":"), ensure_ascii=False),
                encode_imports_json(graph.imports),
                file_gen,
                now_ns,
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
        _append_file_symbol_rows(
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

    def load_link_projections(
        self,
        tx: WriteTransaction,
    ) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
        """Project all stored files, symbol headers, raw imports, and raw edges without re-parsing source."""
        file_rows = tx.query_all(
            """SELECT file_path, space_key, language, is_code_domain, is_barrel,
                      decl_sig_hash, exported_json, raw_imports_json
               FROM files"""
        )
        sym_rows = tx.query_all(
            """SELECT symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language,
                      is_code_domain, visibility, is_exported, is_partial,
                      start_byte, end_byte, start_line, start_col, end_line, end_col, detail_json
               FROM symbols WHERE kind != 'file' ORDER BY file_path, start_byte"""
        )
        edge_rows = tx.query_all(
            """SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                      edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                      start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
               FROM edges ORDER BY source_file, is_synthetic, edge_ord, target_ord"""
        )
        return _assemble_link_file_records(file_rows, sym_rows, edge_rows)

    def write_folded_and_bindings(
        self,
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

    def write_edges_diff(
        self,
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
                for e in rows:
                    bulk_tuples.append(
                        (
                            e.source_file, 1 if e.is_synthetic else 0, e.edge_ord, e.target_ord,
                            e.source_id, e.target_id, e.target_file, e.edge_kind.value,
                            1 if e.is_code_edge else 0, e.target_expr, e.arg_count,
                            e.resolution_status.value, e.span.start_byte, e.span.end_byte,
                            e.span.start_line, e.span.start_col, e.span.end_line, e.span.end_col,
                            e.snippet,
                        )
                    )
                rewritten += 1
            if bulk_tuples:
                tx.executemany(
                    """INSERT INTO edges (
                        source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                        edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                        start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    bulk_tuples,
                )
            return rewritten
        for fp in all_files:
            rows = edges_by_file.get(fp, ())
            new_tuples = [
                (
                    e.source_file, 1 if e.is_synthetic else 0, e.edge_ord, e.target_ord,
                    e.source_id, e.target_id, e.target_file, e.edge_kind.value,
                    1 if e.is_code_edge else 0, e.target_expr, e.arg_count,
                    e.resolution_status.value, e.span.start_byte, e.span.end_byte,
                    e.span.start_line, e.span.start_col, e.span.end_line, e.span.end_col,
                    e.snippet,
                )
                for e in rows
            ]
            if not edges_empty:
                if fp not in force_files:
                    if not rows and fp not in prev_fps:
                        continue
                    new_fp = edge_fingerprint(rows)
                    if prev_fps.get(fp) == new_fp:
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
            elif edge_delta_out is not None:
                edge_delta_out.append(len(new_tuples))
            if new_tuples:
                tx.executemany(
                    """INSERT INTO edges (
                        source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                        edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                        start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    new_tuples,
                )
            rewritten += 1
        return rewritten

    def load_body_only_context(
        self,
        tx: WriteTransaction,
        dirty_records: Mapping[str, LinkFileRecord],
    ) -> tuple[
        dict[str, LinkFileRecord],
        dict[str, dict[str, ImportBindingRow]],
        dict[str, list[str]],
        dict[str, list[tuple[str, str, str]]],
    ]:
        """Load strictly targeted neighbor symbols/bindings/folded peers for dirty files (zero full-DB scans)."""
        dirty_paths = sorted(dirty_records.keys())
        dirty_set = set(dirty_paths)
        bindings_by_file: dict[str, dict[str, ImportBindingRow]] = {}
        partial_peers: dict[str, list[str]] = {}
        pair_decls: dict[str, list[tuple[str, str, str]]] = {}
        if not dirty_paths:
            return ({}, bindings_by_file, partial_peers, pair_decls)

        def _load_bindings_for(fps: Sequence[str]) -> None:
            missing = sorted({f for f in fps if f not in bindings_by_file})
            if not missing:
                return
            for f in missing:
                bindings_by_file.setdefault(f, {})
            for chunk in iter_chunks(missing):
                ph = ",".join("?" for _ in chunk)
                rows = tx.query_all(
                    "SELECT source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                    f"target_file, target_ids_json, resolution_status FROM import_bindings WHERE source_file IN ({ph})",
                    chunk,
                )
                for r in rows:
                    sf = str(r[0])
                    row = ImportBindingRow(
                        source_file=sf, local_alias=str(r[1]), target_expr=str(r[2]),
                        is_wildcard=bool(r[3]), is_reexport=bool(r[4]),
                        target_file=str(r[5]) if r[5] is not None else None,
                        target_ids=tuple(str(x) for x in json.loads(str(r[6]))),
                        resolution_status=ResolutionStatus(str(r[7])),
                    )
                    bindings_by_file[sf][row.local_alias] = row

        has_code_or_import_dirty = any(rec.is_code_domain or bool(rec.imports) for rec in dirty_records.values())
        needed_files: set[str] = set()
        if has_code_or_import_dirty:
            _load_bindings_for(dirty_paths)
            fg_rows: list[Sequence[object]] = []
            for chunk in iter_chunks(dirty_paths):
                d_ph = ",".join("?" for _ in chunk)
                fg_rows.extend(
                    tx.query_all(
                        "SELECT fg1.group_key, fg1.symbol_id, fg1.is_primary, fg2.symbol_id, fg2.file_path, fg2.is_primary, s2.fqn, s2.start_byte "
                        "FROM folded_groups fg1 "
                        "JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key AND fg2.symbol_id != fg1.symbol_id "
                        "JOIN symbols s2 ON s2.symbol_id = fg2.symbol_id "
                        f"WHERE fg1.file_path IN ({d_ph})",
                        chunk,
                    )
                )
            fg_rows.sort(key=lambda r: (str(r[1]), str(r[4]), int(str(r[7]))))
            for r in fg_rows:
                gk, s1, p1, s2, f2, p2, fqn2 = str(r[0]), str(r[1]), bool(r[2]), str(r[3]), str(r[4]), bool(r[5]), str(r[6])
                if gk.startswith("partial:"):
                    partial_peers.setdefault(s1, []).append(s2)
                elif gk.startswith("pair:") and not p1 and p2:
                    pair_decls.setdefault(s1, []).append((s2, f2, fqn2))
                if f2 not in dirty_set:
                    needed_files.add(f2)

            for f_map in bindings_by_file.values():
                for b in f_map.values():
                    if b.target_file and b.target_file not in dirty_set:
                        needed_files.add(b.target_file)
                    for tid in b.target_ids:
                        tf = tid.split("::", 1)[0] if "::" in tid else ""
                        if tf and tf not in dirty_set:
                            needed_files.add(tf)

        cand_names: set[str] = set()
        cand_fqns: set[str] = set()
        ref_files: set[str] = set()
        ref_anchor_targets: set[str] = set()
        dirty_base_names: set[str] = set()
        dirty_field_type_names: set[str] = set()
        dirty_enc_type_ids: set[str] = set()
        chain_member_names: set[str] = set()
        for fp, rec in dirty_records.items():
            for sym in rec.symbols:
                if sym.kind in _TYPE_KINDS_STORE:
                    dirty_enc_type_ids.add(sym.symbol_id)
                for b_expr in sym.bases:
                    cl = strip_angle_generics(b_expr.strip()).split("[", 1)[0].strip()
                    if cl:
                        bn = cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                        cand_names.add(bn)
                        dirty_base_names.add(bn)
                if sym.type_expr:
                    cl = strip_angle_generics(sym.type_expr.strip()).split("[", 1)[0].strip()
                    if cl:
                        fn_short = cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                        cand_names.add(fn_short)
                        dirty_field_type_names.add(fn_short)
            for e in (rec.outgoing_edges or rec.raw_edges):
                raw_e = e.target_expr.strip().replace("?.", ".").replace("->", ".")
                cl = strip_angle_generics(raw_e)
                if e.kind == EdgeKind.REFERENCES and (
                    "/" in raw_e or "#" in raw_e or (not rec.is_code_domain and "." in raw_e)
                ):
                    p_part, anchor = raw_e.split("#", 1) if "#" in raw_e else (raw_e, "")
                    if p_part and "://" not in p_part:
                        norm_ref = normalize_rel_ref_path(fp, p_part)
                        raw_ref = p_part.lstrip("/")
                        ref_files.add(norm_ref)
                        ref_files.add(raw_ref)
                        is_sym_anchor = bool(anchor and not anchor.lstrip("L").split("-", 1)[0].isdigit())
                        if is_sym_anchor:
                            ref_anchor_targets.add(norm_ref)
                            ref_anchor_targets.add(raw_ref)
                        if "%" in p_part:
                            dec_p = unquote(p_part)
                            if dec_p != p_part:
                                dec_norm = normalize_rel_ref_path(fp, dec_p)
                                dec_raw = dec_p.lstrip("/")
                                ref_files.add(dec_norm)
                                ref_files.add(dec_raw)
                                if is_sym_anchor:
                                    ref_anchor_targets.add(dec_norm)
                                    ref_anchor_targets.add(dec_raw)
                norm = cl.replace("::", ".")
                parts = [p.strip() for p in norm.split(".") if p.strip()]
                if parts:
                    cand_names.add(parts[-1])
                    if rec.is_code_domain or rec.imports:
                        cand_names.add(parts[0])
                        if len(parts) >= 2:
                            chain_member_names.update(parts[:-1])
                if cl:
                    cand_fqns.add(cl)
                if norm:
                    cand_fqns.add(norm)

        syms_by_id: dict[str, LinkSymbolHeader] = {}
        children_by_parent: dict[str, list[LinkSymbolHeader]] = {}
        syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
        for rec in dirty_records.values():
            for s in rec.symbols:
                syms_by_id[s.symbol_id] = s
                if s.parent_id is not None:
                    children_by_parent.setdefault(s.parent_id, []).append(s)
                syms_by_file_name.setdefault((s.file_path, s.name), []).append(s)
        extra_syms_by_file: dict[str, dict[str, LinkSymbolHeader]] = {}

        def _ingest_sym_rows(rows: Sequence[Sequence[object]]) -> list[LinkSymbolHeader]:
            added: list[LinkSymbolHeader] = []
            for r in rows:
                hdr = _row_to_link_symbol_header(r)
                if hdr.file_path in dirty_set:
                    continue
                if hdr.symbol_id not in syms_by_id:
                    syms_by_id[hdr.symbol_id] = hdr
                    extra_syms_by_file.setdefault(hdr.file_path, {})[hdr.symbol_id] = hdr
                    if hdr.parent_id is not None:
                        children_by_parent.setdefault(hdr.parent_id, []).append(hdr)
                    syms_by_file_name.setdefault((hdr.file_path, hdr.name), []).append(hdr)
                    added.append(hdr)
            return added

        if needed_files:
            for chunk in iter_chunks(sorted(needed_files)):
                ph = ",".join("?" for _ in chunk)
                _ingest_sym_rows(tx.query_all(f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND file_path IN ({ph})", chunk))
        if cand_names:
            for chunk in iter_chunks(sorted(cand_names)):
                ph = ",".join("?" for _ in chunk)
                _ingest_sym_rows(tx.query_all(f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND name IN ({ph})", chunk))
        if cand_fqns:
            for chunk in iter_chunks(sorted(cand_fqns)):
                ph = ",".join("?" for _ in chunk)
                _ingest_sym_rows(tx.query_all(f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND fqn IN ({ph})", chunk))

        # Walk type ancestors + partial peers + direct children strictly for reachable code types
        if has_code_or_import_dirty:
            loaded_full_files: set[str] = set(needed_files) | dirty_set
            visited_types: set[str] = set()
            dual_in_chunk = max(1, SQLITE_IN_CHUNK_SIZE // 2)
            seed_type_names = dirty_base_names | dirty_field_type_names
            frontier: set[str] = set(dirty_enc_type_ids)
            for f_map in bindings_by_file.values():
                for b in f_map.values():
                    for tid in b.target_ids:
                        ts = syms_by_id.get(tid)
                        if ts is not None and ts.kind in _TYPE_KINDS_STORE:
                            frontier.add(tid)
            if seed_type_names:
                for s in syms_by_id.values():
                    if s.kind in _TYPE_KINDS_STORE and s.name in seed_type_names:
                        frontier.add(s.symbol_id)
            for _hop in range(16):
                batch = sorted(frontier - visited_types)
                if not batch:
                    break
                visited_types.update(batch)
                next_types: set[str] = set()
                for chunk in iter_chunks(batch):
                    b_ph = ",".join("?" for _ in chunk)
                    fg_t = tx.query_all(
                        "SELECT fg1.symbol_id, fg2.symbol_id FROM folded_groups fg1 "
                        "JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key AND fg2.symbol_id != fg1.symbol_id "
                        f"WHERE fg1.group_key LIKE 'partial:%' AND fg1.symbol_id IN ({b_ph})",
                        chunk,
                    )
                    for r in fg_t:
                        s1, s2 = str(r[0]), str(r[1])
                        if s2 not in partial_peers.get(s1, ()):
                            partial_peers.setdefault(s1, []).append(s2)
                        if s2 not in visited_types:
                            next_types.add(s2)
                    inh_t = tx.query_all(
                        "SELECT target_id FROM edges WHERE edge_kind IN ('inherits', 'implements') "
                        f"AND target_id IS NOT NULL AND source_id IN ({b_ph})",
                        chunk,
                    )
                    for r in inh_t:
                        tid = str(r[0])
                        if tid not in visited_types:
                            next_types.add(tid)
                for chunk in iter_chunks(batch, dual_in_chunk):
                    b_ph = ",".join("?" for _ in chunk)
                    _ingest_sym_rows(
                        tx.query_all(
                            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND (symbol_id IN ({b_ph}) OR parent_id IN ({b_ph}))",
                            (*chunk, *chunk),
                        )
                    )
                type_expr_cands: list[tuple[str, str]] = []
                binding_files_needed: set[str] = set()
                for tid in batch:
                    tsym = syms_by_id.get(tid)
                    if tsym is not None and tsym.bases and tsym.file_path not in bindings_by_file:
                        binding_files_needed.add(tsym.file_path)
                    if chain_member_names:
                        for ch in children_by_parent.get(tid, ()):
                            if ch.type_expr and ch.name in chain_member_names:
                                type_expr_cands.append((ch.file_path, ch.type_expr))
                                if ch.file_path not in bindings_by_file:
                                    binding_files_needed.add(ch.file_path)
                if binding_files_needed:
                    _load_bindings_for(sorted(binding_files_needed))
                if type_expr_cands:
                    _resolve_hop_field_types(
                        tx,
                        type_expr_cands,
                        bindings_by_file,
                        syms_by_id,
                        syms_by_file_name,
                        loaded_full_files,
                        visited_types,
                        next_types,
                        _ingest_sym_rows,
                    )
                frontier = next_types

        extra_files = set(extra_syms_by_file.keys()) | needed_files
        if ref_files:
            matched_ref_files: set[str] = set()
            rf = sorted(f for f in ref_files if f and f not in dirty_set)
            for chunk in iter_chunks(rf):
                r_ph = ",".join("?" for _ in chunk)
                for r in tx.query_all(f"SELECT file_path FROM files WHERE file_path IN ({r_ph})", chunk):
                    matched_ref_files.add(str(r[0]))
            unmatched_rf = [f for f in rf if f not in matched_ref_files]
            if unmatched_rf:
                for cand_suf in unmatched_rf[:64]:
                    esc = cand_suf.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    for r in tx.query_all(
                        "SELECT file_path FROM files WHERE file_path LIKE ? ESCAPE '\\' ORDER BY file_path LIMIT 1",
                        (f"%/{esc}",),
                    ):
                        fp_hit = str(r[0])
                        if fp_hit not in dirty_set:
                            matched_ref_files.add(fp_hit)
            if matched_ref_files:
                extra_files.update(matched_ref_files)
                anchor_sym_files = (
                    sorted(
                        fp_m
                        for fp_m in matched_ref_files
                        if fp_m in ref_anchor_targets
                        or any(fp_m.endswith(f"/{at}") for at in ref_anchor_targets)
                    )
                    if ref_anchor_targets
                    else []
                )
                for chunk in iter_chunks(anchor_sym_files):
                    r_ph = ",".join("?" for _ in chunk)
                    _ingest_sym_rows(
                        tx.query_all(
                            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND file_path IN ({r_ph})",
                            chunk,
                        )
                    )

        if has_code_or_import_dirty:
            _load_bindings_for(sorted(extra_files))
        context_files: dict[str, LinkFileRecord] = dict(dirty_records)
        if extra_files:
            ef = sorted(extra_files - dirty_set)
            for chunk in iter_chunks(ef):
                e_ph = ",".join("?" for _ in chunk)
                f_rows = tx.query_all(
                    "SELECT file_path, space_key, language, is_code_domain, is_barrel, decl_sig_hash, exported_json "
                    f"FROM files WHERE file_path IN ({e_ph})",
                    chunk,
                )
                for fr in f_rows:
                    fp = str(fr[0])
                    s_list = sorted(extra_syms_by_file.get(fp, {}).values(), key=lambda x: x.span.start_byte)
                    context_files[fp] = LinkFileRecord(
                        file_path=fp, space_key=str(fr[1]), language=str(fr[2]),
                        is_code_domain=bool(fr[3]), is_barrel=bool(fr[4]), decl_sig_hash=str(fr[5]),
                        exported_names=tuple(str(x) for x in json.loads(str(fr[6]))),
                        imports=(), symbols=tuple(s_list), raw_edges=(),
                    )
        return (context_files, bindings_by_file, partial_peers, pair_decls)

    def read_partial_siblings(
        self,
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

    def is_pure_non_code_delta(
        self,
        tx: WriteTransaction,
        touched_files: Sequence[str],
    ) -> bool:
        """Return True iff every existing DB row for touched_files is non-code, import-free, and absent from folded_groups/import_bindings."""
        uniq = sorted(set(touched_files))
        if not uniq:
            return False
        for chunk in iter_chunks(uniq):
            ph = ",".join("?" for _ in chunk)
            bad_file = tx.query_one(
                f"SELECT 1 FROM files WHERE file_path IN ({ph}) AND (is_code_domain != 0 OR raw_imports_json NOT IN ('', '[]')) LIMIT 1",
                chunk,
            )
            if bad_file is not None:
                return False
            bad_fold = tx.query_one(
                f"SELECT 1 FROM folded_groups WHERE file_path IN ({ph}) LIMIT 1",
                chunk,
            )
            if bad_fold is not None:
                return False
            bad_imp = tx.query_one(
                f"SELECT 1 FROM import_bindings WHERE source_file IN ({ph}) OR target_file IN ({ph}) LIMIT 1",
                (*chunk, *chunk),
            )
            if bad_imp is not None:
                return False
        return True

    def load_symbol_sigs_for_files(
        self,
        tx: WriteTransaction,
        file_paths: Sequence[str],
    ) -> set[tuple[str, str, str, str]]:
        """Load (symbol_id, name, fqn, kind) for all non-file symbols belonging to file_paths."""
        uniq = sorted(set(file_paths))
        if not uniq:
            return set()
        out: set[tuple[str, str, str, str]] = set()
        for chunk in iter_chunks(uniq):
            ph = ",".join("?" for _ in chunk)
            for r in tx.query_all(
                f"SELECT symbol_id, name, fqn, kind FROM symbols WHERE kind != 'file' AND file_path IN ({ph})",
                chunk,
            ):
                out.add((str(r[0]), str(r[1]), str(r[2]), str(r[3])))
        return out

    def find_non_code_affected_referrers(
        self,
        tx: WriteTransaction,
        touched_files: Sequence[str],
        *,
        exclude_files: frozenset[str],
        include_resolved_by_name: bool,
        changed_norm_keys: frozenset[str] | set[str] = frozenset(),
        changed_sql_keys: frozenset[str] | set[str] = frozenset(),
    ) -> tuple[str, ...]:
        """Find non-dirty files holding edges pointing to touched non-code files or matching changed symbol names/FQNs."""
        uniq = sorted(set(touched_files))
        if not uniq:
            return ()
        hits: set[str] = set()
        for chunk in iter_chunks(uniq):
            ph = ",".join("?" for _ in chunk)
            for r in tx.query_all(
                f"SELECT DISTINCT source_file FROM edges WHERE target_file IN ({ph})",
                chunk,
            ):
                sf = str(r[0])
                if sf not in exclude_files:
                    hits.add(sf)
        basenames = sorted({PurePosixPath(fp).name for fp in uniq if PurePosixPath(fp).name})
        if basenames:
            status_pred = "" if include_resolved_by_name else " AND resolution_status != 'resolved'"
            for chunk in iter_chunks(basenames, 100):
                like_clauses = " OR ".join("target_expr LIKE ? ESCAPE '\\'" for _ in chunk)
                params = tuple(
                    f"%{bn.replace(chr(92), chr(92) * 2).replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
                    for bn in chunk
                )
                for r in tx.query_all(
                    f"SELECT DISTINCT source_file FROM edges WHERE edge_kind = 'references'{status_pred} AND ({like_clauses})",
                    params,
                ):
                    sf = str(r[0])
                    if sf not in exclude_files:
                        hits.add(sf)
        if changed_sql_keys:
            sorted_keys = sorted(changed_sql_keys)
            for chunk in iter_chunks(sorted_keys):
                ph = ",".join("?" for _ in chunk)
                for r in tx.query_all(
                    f"SELECT DISTINCT source_file FROM edges WHERE target_expr IN ({ph})",
                    chunk,
                ):
                    sf = str(r[0])
                    if sf not in exclude_files:
                        hits.add(sf)
        if changed_norm_keys:
            for r in tx.query_all(
                "SELECT DISTINCT source_file, target_expr FROM edges "
                "WHERE target_expr LIKE '%<%' OR target_expr LIKE '%->%' "
                "OR target_expr LIKE '%?.%' OR target_expr != trim(target_expr)"
            ):
                sf = str(r[0])
                if sf in exclude_files or sf in hits:
                    continue
                norm_expr = strip_angle_generics(
                    str(r[1]).strip().replace("?.", ".").replace("->", "."),
                    preserve_unmatched_gt=True,
                ).replace("::", ".")
                if norm_expr in changed_norm_keys:
                    hits.add(sf)
        return tuple(sorted(hits))

    def load_file_records_by_paths(
        self,
        tx: WriteTransaction,
        file_paths: Sequence[str],
    ) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
        """Load LinkFileRecords and existing edge fingerprints ONLY for the given file_paths."""
        uniq = sorted(set(file_paths))
        if not uniq:
            return ({}, {})
        file_rows: list[Sequence[object]] = []
        sym_rows: list[Sequence[object]] = []
        edge_rows: list[Sequence[object]] = []
        for chunk in iter_chunks(uniq):
            ph = ",".join("?" for _ in chunk)
            file_rows.extend(
                tx.query_all(
                    "SELECT file_path, space_key, language, is_code_domain, is_barrel, "
                    f"decl_sig_hash, exported_json, raw_imports_json FROM files WHERE file_path IN ({ph})",
                    chunk,
                )
            )
            sym_rows.extend(
                tx.query_all(
                    "SELECT symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                    "is_code_domain, visibility, is_exported, is_partial, "
                    "start_byte, end_byte, start_line, start_col, end_line, end_col, detail_json "
                    f"FROM symbols WHERE kind != 'file' AND file_path IN ({ph}) ORDER BY file_path, start_byte",
                    chunk,
                )
            )
            edge_rows.extend(
                tx.query_all(
                    "SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                    "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, "
                    "start_byte, end_byte, start_line, start_col, end_line, end_col, snippet "
                    f"FROM edges WHERE source_file IN ({ph}) ORDER BY source_file, is_synthetic, edge_ord, target_ord",
                    chunk,
                )
            )
        return _assemble_link_file_records(file_rows, sym_rows, edge_rows)

    def save_status_stats_cache(
        self,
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
        self.set_meta(tx, "ast_stats_cache", payload)
        return (total_files, total_symbols, total_edges)

    def save_status_stats_cache_incremental(
        self,
        tx: WriteTransaction,
        prev_gen: int,
        ast_gen: int,
        *,
        sym_delta: int,
        edge_delta: int,
        space_sym_deltas: Mapping[str, int],
    ) -> tuple[int, int, int]:
        """Update ast_stats_cache in O(1) for body-only updates, falling back to full scan on cache miss."""
        cached = self.load_status_stats_cache(tx, prev_gen) if prev_gen > 0 else None
        if cached is None:
            return self.save_status_stats_cache(tx, ast_gen)
        total_files, total_symbols, total_edges, prev_by_space = cached
        new_total_syms = total_symbols + sym_delta
        new_total_edges = total_edges + edge_delta
        if new_total_syms < 0 or new_total_edges < 0:
            return self.save_status_stats_cache(tx, ast_gen)
        by_space: dict[str, list[int]] = {sk: [fc, sc] for sk, (fc, sc) in prev_by_space.items()}
        for sk, d_sym in space_sym_deltas.items():
            if sk not in by_space:
                return self.save_status_stats_cache(tx, ast_gen)
            updated_sc = by_space[sk][1] + d_sym
            if updated_sc < 0:
                return self.save_status_stats_cache(tx, ast_gen)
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
        self.set_meta(tx, "ast_stats_cache", payload)
        return (total_files, new_total_syms, new_total_edges)

    def load_status_stats_cache(
        self,
        reader: SnapshotReader | WriteTransaction,
        expected_gen: int,
    ) -> Optional[tuple[int, int, int, dict[str, tuple[int, int]]]]:
        """Read generation-matched status stats cache from ast_meta; returns None on miss or mismatch."""
        raw = self.get_meta(reader, "ast_stats_cache")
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
