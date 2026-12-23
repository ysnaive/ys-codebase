"""SQLite WAL 5-table persistence layer for `storage.local://ast/index.db`."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
import hashlib
import json
from pathlib import PurePosixPath
import time
from typing import Final, Optional

from core.surface.sdk import ModuleDatabase, SchemaMigration, ScopedVfs
from core.surface.sdk.advanced import SnapshotReader, WriteTransaction

from .grammar_registry import normalize_space_id

from .link_types import (
    FoldedGroupRow,
    ImportBindingRow,
    LinkFileRecord,
    LinkRawEdge,
    LinkSymbolHeader,
    ResolvedEdgeRow,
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
    if detail is None:
        return None
    if isinstance(detail, CallableDetail):
        doc: dict[str, object] = {
            "detail_kind": "callable",
            "signature": detail.signature,
            "return_type": detail.return_type,
            "arg_count": detail.arg_count,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    elif isinstance(detail, TypeDetail):
        doc = {
            "detail_kind": "type",
            "signature": detail.signature,
            "bases": list(detail.bases),
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    elif isinstance(detail, ValueDetail):
        doc = {
            "detail_kind": "value",
            "type_expr": detail.type_expr,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
        }
    elif isinstance(detail, SectionDetail):
        doc = {"detail_kind": "section", "level": detail.level}
    else:
        return None
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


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
    raw_edges = tuple(
        LinkRawEdge(
            edge_ord=idx,
            source_id=e.source_id,
            target_expr=e.target_expr,
            kind=e.kind,
            is_code_edge=(is_code_domain and e.kind != EdgeKind.REFERENCES),
            span=e.span,
            arg_count=e.arg_count,
            snippet=e.snippet,
        )
        for idx, e in enumerate(graph.outgoing_edges)
    )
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
        raw_edges=raw_edges,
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


def _strip_generics_for_lookup(expr: str) -> str:
    if "<" not in expr:
        return expr
    out: list[str] = []
    depth = 0
    for ch in expr:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _normalize_rel_ref_path(source_file: str, raw_path: str) -> str:
    src_dir = PurePosixPath(source_file).parent
    raw = raw_path.strip()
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
    return "/".join(norm_parts)


_LINK_SYM_COLS: Final[str] = (
    "symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
    "is_code_domain, visibility, is_exported, is_partial, "
    "start_byte, end_byte, start_line, start_col, end_line, end_col, detail_json"
)
_TYPE_KINDS_STORE: Final[frozenset[str]] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})


class AstStore:
    """Lifecycle and SQLite WAL 5-table persistence wrapper around ModuleDatabase."""

    def __init__(self, opener: Callable[[], ModuleDatabase]) -> None:
        self._opener = opener
        self._db: Optional[ModuleDatabase] = None

    def db_exists(self, vfs: ScopedVfs) -> bool:
        """Return True if storage.local://ast/index.db exists on disk without creating it."""
        return vfs.exists(DB_URI)

    def get_or_open(self) -> ModuleDatabase:
        """Lazily open and cache ModuleDatabase with v1 5-table SchemaMigration."""
        if self._db is None or self._db.is_closed:
            self._db = self._opener()
        return self._db

    def close(self) -> None:
        """Explicitly close ModuleDatabase handle (required before deleting index.db on Windows)."""
        if self._db is not None and not self._db.is_closed:
            self._db.close()
        self._db = None

    def get_meta(self, reader: SnapshotReader, key: str) -> Optional[str]:
        """Read a metadata value from ast_meta inside a lock-free SnapshotReader."""
        row = reader.query_one("SELECT value FROM ast_meta WHERE key = ?", (key,))
        return str(row[0]) if row is not None else None

    def set_meta(self, tx: WriteTransaction, key: str, value: str) -> None:
        """Upsert a metadata value into ast_meta inside an active WriteTransaction."""
        tx.execute(
            "INSERT INTO ast_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def add_file_spaces(self, tx: WriteTransaction, pairs: Sequence[tuple[str, str]]) -> None:
        """Insert M:N (file_path, space_key) memberships idempotently."""
        if not pairs:
            return
        tx.executemany(
            "INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES (?, ?)",
            [(fp, normalize_space_id(sk)) for fp, sk in pairs],
        )

    def load_space_file_paths(self, tx: WriteTransaction, space_key: str) -> set[str]:
        """Load all indexed file_paths currently belonging to a specific space_key."""
        norm = normalize_space_id(space_key)
        rows = tx.query_all("SELECT file_path FROM file_spaces WHERE space_key = ?", (norm,))
        return {str(r[0]) for r in rows}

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

    def purge_spaces(self, tx: WriteTransaction, space_keys: Sequence[str]) -> tuple[str, ...]:
        """Clean M:N space memberships for the specified space keys, returning deleted file paths."""
        return self.clean_space(tx, space_keys)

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
    ) -> None:
        """Upsert one file's metadata, M:N file_spaces, and symbols (including {file}::__file__)."""
        now_ns = time.time_ns()
        norm_space = normalize_space_id(space_key)
        all_spaces = tuple(dict.fromkeys(normalize_space_id(s) for s in (space_keys or (norm_space,))))
        saved_folded: list[tuple[object, ...]] = []
        if preserve_folded:
            saved_folded = [
                (str(r[0]), str(r[1]), str(r[2]), int(str(r[3])))
                for r in tx.query_all(
                    "SELECT group_key, symbol_id, file_path, is_primary FROM folded_groups WHERE file_path = ?",
                    (graph.file_path,),
                )
            ]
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
        tx.executemany(
            "INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES (?, ?)",
            [(graph.file_path, sk) for sk in all_spaces],
        )
        tx.execute("DELETE FROM symbols WHERE file_path = ?", (graph.file_path,))
        exported_set = set(graph.exported_names)
        file_sym_id = f"{graph.file_path}::__file__"
        sym_rows: list[tuple[object, ...]] = [
            (
                file_sym_id,
                graph.file_path,
                None,
                PurePosixPath(graph.file_path).name,
                "__file__",
                "[]",
                "file",
                graph.language,
                1 if is_code_domain else 0,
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
        ]
        inserted_ids: set[str] = {file_sym_id}

        def _collect(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
            for nd in nodes:
                vis = "public"
                mods: tuple[str, ...] = ()
                if isinstance(nd.detail, (CallableDetail, TypeDetail, ValueDetail)):
                    vis, mods = nd.detail.visibility, nd.detail.modifiers
                is_exp = 1 if (parent_id is None and (("exported" in mods) or (nd.name in exported_set))) else 0
                is_part = 1 if (bool(partial_modifier) and partial_modifier in mods) else 0
                inserted_ids.add(nd.id)
                sym_rows.append(
                    (
                        nd.id,
                        graph.file_path,
                        parent_id,
                        nd.name,
                        nd.fqn,
                        json.dumps(list(nd.scope_path), separators=(",", ":"), ensure_ascii=False),
                        nd.kind,
                        nd.language,
                        1 if is_code_domain else 0,
                        vis,
                        is_exp,
                        is_part,
                        nd.span.start_byte,
                        nd.span.end_byte,
                        nd.span.start_line,
                        nd.span.start_col,
                        nd.span.end_line,
                        nd.span.end_col,
                        nd.span.line_count,
                        nd.doc_summary,
                        nd.semantic_hash,
                        encode_detail_json(nd.detail),
                    )
                )
                if nd.children:
                    _collect(nd.children, nd.id)

        _collect(graph.root_nodes, None)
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
        if saved_folded:
            restored = [row for row in saved_folded if str(row[1]) in inserted_ids]
            if restored:
                tx.executemany(
                    "INSERT OR IGNORE INTO folded_groups (group_key, symbol_id, file_path, is_primary) "
                    "VALUES (?, ?, ?, ?)",
                    restored,
                )

    def load_file_hashes(self, tx: WriteTransaction) -> dict[str, tuple[str, str, str]]:
        """Load file_path -> (space_key, content_hash, decl_sig_hash) for incremental change routing."""
        rows = tx.query_all("SELECT file_path, space_key, content_hash, decl_sig_hash FROM files")
        return {str(r[0]): (str(r[1]), str(r[2]), str(r[3])) for r in rows}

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
        syms_by_file: dict[str, list[LinkSymbolHeader]] = {}
        for r in sym_rows:
            det = decode_detail_json(str(r[18]) if r[18] is not None else None)
            arg_cnt = det.arg_count if isinstance(det, CallableDetail) else None
            t_expr = det.type_expr if isinstance(det, ValueDetail) else ""
            bases = det.bases if isinstance(det, TypeDetail) else ()
            mods = det.modifiers if isinstance(det, (CallableDetail, TypeDetail, ValueDetail)) else ()
            sp = Span(int(r[12]), int(r[13]), int(r[14]), int(r[15]), int(r[16]), int(r[17]))
            hdr = LinkSymbolHeader(
                symbol_id=str(r[0]), file_path=str(r[1]),
                parent_id=str(r[2]) if r[2] is not None else None,
                name=str(r[3]), fqn=str(r[4]),
                scope_path=tuple(str(x) for x in json.loads(str(r[5]))),
                kind=str(r[6]), language=str(r[7]),
                is_code_domain=bool(r[8]), visibility=str(r[9]),
                is_exported=bool(r[10]), is_partial=bool(r[11]),
                span=sp, arg_count=arg_cnt, type_expr=t_expr, bases=bases, modifiers=mods,
            )
            syms_by_file.setdefault(hdr.file_path, []).append(hdr)

        edge_rows = tx.query_all(
            """SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                      edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                      start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
               FROM edges ORDER BY source_file, is_synthetic, edge_ord, target_ord"""
        )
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

    def load_import_bindings_map(self, tx: WriteTransaction) -> dict[str, dict[str, ImportBindingRow]]:
        """Load persisted import_bindings keyed by (source_file -> local_alias -> row)."""
        rows = tx.query_all(
            """SELECT source_file, local_alias, target_expr, is_wildcard, is_reexport,
                      target_file, target_ids_json, resolution_status
               FROM import_bindings"""
        )
        out: dict[str, dict[str, ImportBindingRow]] = {}
        for r in rows:
            sf = str(r[0])
            row = ImportBindingRow(
                source_file=sf, local_alias=str(r[1]), target_expr=str(r[2]),
                is_wildcard=bool(r[3]), is_reexport=bool(r[4]),
                target_file=str(r[5]) if r[5] is not None else None,
                target_ids=tuple(str(x) for x in json.loads(str(r[6]))),
                resolution_status=ResolutionStatus(str(r[7])),
            )
            out.setdefault(sf, {})[row.local_alias] = row
        return out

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
    ) -> int:
        """Diff-only SQLite writeback for edges table, skipping redundant hashes/DELETEs on cold rebuild."""
        rewritten = 0
        edges_empty = (not prev_fps) and (tx.query_one("SELECT 1 FROM edges LIMIT 1") is None)
        all_files = sorted(set(edges_by_file.keys()) | set(force_files))
        for fp in all_files:
            rows = edges_by_file.get(fp, ())
            if not edges_empty and fp not in force_files:
                new_fp = edge_fingerprint(rows)
                if prev_fps.get(fp) == new_fp:
                    continue
            if not edges_empty:
                tx.execute("DELETE FROM edges WHERE source_file = ?", (fp,))
            if rows:
                tx.executemany(
                    """INSERT INTO edges (
                        source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                        edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                        start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        (
                            e.source_file, 1 if e.is_synthetic else 0, e.edge_ord, e.target_ord,
                            e.source_id, e.target_id, e.target_file, e.edge_kind.value,
                            1 if e.is_code_edge else 0, e.target_expr, e.arg_count,
                            e.resolution_status.value, e.span.start_byte, e.span.end_byte,
                            e.span.start_line, e.span.start_col, e.span.end_line, e.span.end_col,
                            e.snippet,
                        )
                        for e in rows
                    ],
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
        needed_files: set[str] = set()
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
        for fp, rec in dirty_records.items():
            for sym in rec.symbols:
                for b_expr in sym.bases:
                    cl = _strip_generics_for_lookup(b_expr.strip()).split("[", 1)[0].strip()
                    if cl:
                        cand_names.add(cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1])
                if sym.type_expr:
                    cl = _strip_generics_for_lookup(sym.type_expr.strip()).split("[", 1)[0].strip()
                    if cl:
                        cand_names.add(cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1])
            for e in rec.raw_edges:
                raw_e = e.target_expr.strip().replace("?.", ".").replace("->", ".")
                cl = _strip_generics_for_lookup(raw_e)
                if e.kind == EdgeKind.REFERENCES and ("/" in raw_e or "#" in raw_e):
                    p_part = raw_e.split("#", 1)[0]
                    if p_part:
                        ref_files.add(_normalize_rel_ref_path(fp, p_part))
                        ref_files.add(p_part.lstrip("/"))
                norm = cl.replace("::", ".")
                parts = [p.strip() for p in norm.split(".") if p.strip()]
                if parts:
                    cand_names.add(parts[-1])
                    cand_names.add(parts[0])
                if cl:
                    cand_fqns.add(cl)
                if norm:
                    cand_fqns.add(norm)

        syms_by_id: dict[str, LinkSymbolHeader] = {
            s.symbol_id: s for rec in dirty_records.values() for s in rec.symbols
        }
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

        # Walk type ancestors + partial peers + children using chunked indexed queries
        visited_types: set[str] = set()
        queried_type_names: set[str] = set()
        type_kinds_tup = tuple(sorted(_TYPE_KINDS_STORE))
        tk_ph = ",".join("?" for _ in type_kinds_tup)
        ft_chunk_limit = max(1, SQLITE_IN_CHUNK_SIZE - len(type_kinds_tup))
        dual_in_chunk = max(1, SQLITE_IN_CHUNK_SIZE // 2)
        frontier = {s.symbol_id for s in syms_by_id.values() if s.kind in _TYPE_KINDS_STORE}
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
            loaded: list[LinkSymbolHeader] = []
            for chunk in iter_chunks(batch, dual_in_chunk):
                b_ph = ",".join("?" for _ in chunk)
                loaded.extend(
                    _ingest_sym_rows(
                        tx.query_all(
                            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND (symbol_id IN ({b_ph}) OR parent_id IN ({b_ph}))",
                            (*chunk, *chunk),
                        )
                    )
                )
            new_ft_names: set[str] = set()
            for hdr in loaded:
                if hdr.type_expr:
                    ft = _strip_generics_for_lookup(hdr.type_expr.strip()).split("[", 1)[0].strip()
                    ft_short = ft.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                    if ft_short and ft_short not in queried_type_names:
                        new_ft_names.add(ft_short)
            if new_ft_names:
                queried_type_names.update(new_ft_names)
                for ft_chunk in iter_chunks(sorted(new_ft_names), ft_chunk_limit):
                    ft_ph = ",".join("?" for _ in ft_chunk)
                    for fh in _ingest_sym_rows(
                        tx.query_all(
                            f"SELECT {_LINK_SYM_COLS} FROM symbols WHERE kind IN ({tk_ph}) AND name IN ({ft_ph})",
                            (*type_kinds_tup, *ft_chunk),
                        )
                    ):
                        if fh.symbol_id not in visited_types:
                            next_types.add(fh.symbol_id)
            frontier = next_types

        extra_files = set(extra_syms_by_file.keys()) | needed_files
        if ref_files:
            rf = sorted(f for f in ref_files if f and f not in dirty_set)
            for chunk in iter_chunks(rf):
                r_ph = ",".join("?" for _ in chunk)
                for r in tx.query_all(f"SELECT file_path FROM files WHERE file_path IN ({r_ph})", chunk):
                    extra_files.add(str(r[0]))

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
