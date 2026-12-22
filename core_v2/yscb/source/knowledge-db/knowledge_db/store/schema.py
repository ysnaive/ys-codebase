"""SQLite WAL 6-table schema migrations and watermark key constants for index.db."""

from __future__ import annotations

from typing import Final

from core.surface.sdk import SchemaMigration

DB_NAME: Final[str] = "index"

WM_ACKED_AST_GEN: Final[str] = "acked_ast_gen"
WM_CONFIG_HASH: Final[str] = "kdb_config_hash"
WM_EMBEDDING_MODEL: Final[str] = "embedding_model"
WM_EMBEDDING_DIM: Final[str] = "embedding_dim"
WM_AVGDL_NAME: Final[str] = "avgdl_name"
WM_AVGDL_SIG: Final[str] = "avgdl_sig"
WM_AVGDL_MEMBERS: Final[str] = "avgdl_members"
WM_AVGDL_DOC: Final[str] = "avgdl_doc"
WM_STAGE2_STARTED_AT_MS: Final[str] = "stage2_started_at_ms"
WM_STAGE2_HEARTBEAT_MS: Final[str] = "stage2_heartbeat_ms"
WM_STAGE2_PHASE: Final[str] = "stage2_phase"
WM_LAST_DOCS_CHECK_GEN: Final[str] = "last_docs_check_gen"

STAGE2_HEARTBEAT_TTL_MS: Final[int] = 15_000


def space_gen_watermark_key(space_id: str) -> str:
    """Return canonical per-space watermark key 'space_gen:<space_id>'."""
    return f"space_gen:{space_id}"


_MIGRATION_V1_STATEMENTS: Final[tuple[str, ...]] = (
    """CREATE TABLE IF NOT EXISTS symbols (
        symbol_id       TEXT PRIMARY KEY,
        file_path       TEXT NOT NULL,
        name            TEXT NOT NULL,
        fqn             TEXT NOT NULL,
        kind            TEXT NOT NULL,
        language        TEXT NOT NULL,
        start_line      INTEGER NOT NULL,
        end_line        INTEGER NOT NULL,
        signature       TEXT NOT NULL DEFAULT '',
        members_text    TEXT NOT NULL DEFAULT '',
        docstring       TEXT NOT NULL DEFAULT '',
        len_name        INTEGER NOT NULL DEFAULT 0,
        len_sig         INTEGER NOT NULL DEFAULT 0,
        len_members     INTEGER NOT NULL DEFAULT 0,
        len_doc         INTEGER NOT NULL DEFAULT 0,
        text_hash       TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_filter ON symbols(language, kind)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_name_lower ON symbols(lower(name))",
    """CREATE TABLE IF NOT EXISTS file_spaces (
        file_path       TEXT NOT NULL,
        space_id        TEXT NOT NULL,
        PRIMARY KEY (file_path, space_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS idx_file_spaces_space ON file_spaces(space_id, file_path)",
    """CREATE TABLE IF NOT EXISTS postings (
        term            TEXT NOT NULL,
        symbol_id       TEXT NOT NULL,
        f_name          INTEGER NOT NULL DEFAULT 0,
        f_sig           INTEGER NOT NULL DEFAULT 0,
        f_members       INTEGER NOT NULL DEFAULT 0,
        f_doc           INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (term, symbol_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS idx_postings_symbol ON postings(symbol_id)",
    """CREATE TABLE IF NOT EXISTS symbol_vectors (
        symbol_id       TEXT PRIMARY KEY,
        file_path       TEXT NOT NULL,
        fqn             TEXT NOT NULL,
        name            TEXT NOT NULL,
        kind            TEXT NOT NULL,
        text_hash       TEXT NOT NULL,
        model_name      TEXT NOT NULL,
        dim             INTEGER NOT NULL,
        vector_blob     BLOB NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vectors_reuse ON symbol_vectors(file_path, fqn, kind, text_hash, model_name)",
    "CREATE INDEX IF NOT EXISTS idx_vectors_file ON symbol_vectors(file_path)",
    """CREATE TABLE IF NOT EXISTS managed_docs (
        file_path           TEXT PRIMARY KEY,
        target              TEXT NOT NULL,
        doc_type            TEXT NOT NULL,
        status              TEXT NOT NULL,
        source_paths_json   TEXT NOT NULL DEFAULT '[]',
        related_docs_json   TEXT NOT NULL DEFAULT '[]',
        last_updated        TEXT NOT NULL DEFAULT '',
        header_issues_json  TEXT NOT NULL DEFAULT '[]',
        doc_refs_json       TEXT NOT NULL DEFAULT '[]',
        content_hash        TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_managed_docs_status ON managed_docs(status)",
    """CREATE TABLE IF NOT EXISTS unmanaged_docs (
        file_path           TEXT PRIMARY KEY,
        title               TEXT NOT NULL,
        frontmatter_kind    TEXT NOT NULL DEFAULT 'none',
        content_hash        TEXT NOT NULL
    )""",
)

KDB_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initial knowledge-db 2.0 6-table normalized lexical, vector, and doc-stewardship schema",
        sql_statements=_MIGRATION_V1_STATEMENTS,
    ),
)

__all__: Final[tuple[str, ...]] = (
    "DB_NAME",
    "KDB_SCHEMA_MIGRATIONS",
    "STAGE2_HEARTBEAT_TTL_MS",
    "WM_ACKED_AST_GEN",
    "WM_AVGDL_DOC",
    "WM_AVGDL_MEMBERS",
    "WM_AVGDL_NAME",
    "WM_AVGDL_SIG",
    "WM_CONFIG_HASH",
    "WM_EMBEDDING_DIM",
    "WM_EMBEDDING_MODEL",
    "WM_LAST_DOCS_CHECK_GEN",
    "WM_STAGE2_HEARTBEAT_MS",
    "WM_STAGE2_PHASE",
    "WM_STAGE2_STARTED_AT_MS",
    "space_gen_watermark_key",
)
