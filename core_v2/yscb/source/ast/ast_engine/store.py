"""SQLite WAL 5-table persistence layer for `storage.local://ast/index.db`."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
import time
from typing import Final, Optional

from core.surface.sdk import ModuleDatabase, SchemaMigration, ScopedVfs
from core.surface.sdk.advanced import SnapshotReader, WriteTransaction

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

AST_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initial AST 2.0 5-table normalized symbol and relation graph schema",
        sql_statements=_MIGRATION_V1_STATEMENTS,
    ),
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
            is_exp = ("exported" in mods) or (nd.name in exported_set)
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

    def delete_files(self, tx: WriteTransaction, file_paths: Sequence[str]) -> int:
        """Delete files by exact file_path (cascades to symbols, folded_groups, import_bindings, edges)."""
        if not file_paths:
            return 0
        tx.executemany("DELETE FROM files WHERE file_path = ?", [(p,) for p in file_paths])
        return len(file_paths)

    def purge_spaces(self, tx: WriteTransaction, space_keys: Sequence[str]) -> int:
        """Delete all indexed files belonging to the specified space keys."""
        if not space_keys:
            return 0
        tx.executemany("DELETE FROM files WHERE space_key = ?", [(s,) for s in space_keys])
        return len(space_keys)

    def upsert_file_and_symbols(
        self,
        tx: WriteTransaction,
        space_key: str,
        graph: FileSymbolGraph,
        is_code_domain: bool,
        partial_modifier: str,
        file_gen: int,
    ) -> None:
        """Upsert one file's metadata and replace its symbols rows inside an active WriteTransaction."""
        now_ns = time.time_ns()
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
                space_key,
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
        tx.execute("DELETE FROM symbols WHERE file_path = ?", (graph.file_path,))
        exported_set = set(graph.exported_names)
        sym_rows: list[tuple[object, ...]] = []

        def _collect(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
            for nd in nodes:
                vis = "public"
                mods: tuple[str, ...] = ()
                if isinstance(nd.detail, (CallableDetail, TypeDetail, ValueDetail)):
                    vis, mods = nd.detail.visibility, nd.detail.modifiers
                is_exp = 1 if (("exported" in mods) or (nd.name in exported_set)) else 0
                is_part = 1 if (bool(partial_modifier) and partial_modifier in mods) else 0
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
               FROM symbols ORDER BY file_path, start_byte"""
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
        """Diff-only SQLite writeback for edges table, rewriting only files whose edge set changed."""
        rewritten = 0
        all_files = sorted(set(edges_by_file.keys()) | set(force_files))
        for fp in all_files:
            rows = edges_by_file.get(fp, ())
            new_fp = edge_fingerprint(rows)
            if fp not in force_files and prev_fps.get(fp) == new_fp:
                continue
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
