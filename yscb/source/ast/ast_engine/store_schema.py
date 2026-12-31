"""SQLite WAL DDL schema, v1-v4 migrations, chunking helpers, and bulk secondary index control."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Final

from core.surface.sdk import SchemaMigration
from core.surface.sdk.advanced import WriteTransaction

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


def drop_secondary_indexes(tx: WriteTransaction) -> None:
    """Drop all 15 v4 secondary indexes after DELETE FROM files for fast bulk rebuild insertion."""
    for idx_name in _V4_SECONDARY_INDEX_NAMES:
        tx.execute(f"DROP INDEX IF EXISTS {idx_name}")


def recreate_secondary_indexes(tx: WriteTransaction) -> None:
    """Recreate the exact 15 v4 secondary indexes inside the same bulk-rebuild transaction."""
    for stmt in _V4_SECONDARY_INDEX_CREATE_SQL:
        tx.execute(stmt)
