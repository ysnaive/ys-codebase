"""SQLite WAL 6-table schema migrations and watermark key constants for index.db."""

from __future__ import annotations

from typing import Final

from core.surface.sdk import SchemaMigration

DB_NAME: Final[str] = "index"

WM_ACKED_AST_GEN: Final[str] = "acked_ast_gen"
WM_CONFIG_HASH: Final[str] = "kdb_config_hash"
WM_EMBEDDING_MODEL: Final[str] = "embedding_model"
WM_EMBEDDING_DIM: Final[str] = "embedding_dim"
WM_TOTAL_SYMBOLS: Final[str] = "total_symbols"
WM_TOTAL_TERMS: Final[str] = "total_terms"
WM_MANAGED_DOCS: Final[str] = "managed_docs"
WM_UNMANAGED_DOCS: Final[str] = "unmanaged_docs"
WM_EMBEDDED_SYMBOLS: Final[str] = "embedded_symbols"
WM_EMBEDDED_MODEL: Final[str] = "embedded_model"
WM_EMBEDDED_DIM: Final[str] = "embedded_dim"
WM_AVGDL_NAME: Final[str] = "avgdl_name"
WM_AVGDL_SIG: Final[str] = "avgdl_sig"
WM_AVGDL_MEMBERS: Final[str] = "avgdl_members"
WM_AVGDL_DOC: Final[str] = "avgdl_doc"
WM_STAGE2_STARTED_AT_MS: Final[str] = "stage2_started_at_ms"
WM_STAGE2_HEARTBEAT_MS: Final[str] = "stage2_heartbeat_ms"
WM_STAGE2_PHASE: Final[str] = "stage2_phase"
WM_LAST_DOCS_CHECK_GEN: Final[str] = "last_docs_check_gen"
WM_LAST_DOCS_CHECK_SIG: Final[str] = "last_docs_check_sig"
WM_VECTOR_DELTA_LOG: Final[str] = "vector_delta_log"

STAGE2_HEARTBEAT_TTL_MS: Final[int] = 15_000


def space_gen_watermark_key(space_id: str) -> str:
    """Return canonical per-space watermark key 'space_gen:<space_id>'."""
    return f"space_gen:{space_id}"


def is_plans_space_id(space_id: str) -> bool:
    """Return True when space_id designates a workflow plans space ('/plans' or '<ns>/plans')."""
    norm = space_id.strip().rstrip("/")
    return norm == "/plans" or norm.endswith("/plans")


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

_MIGRATION_V2_STATEMENTS: Final[tuple[str, ...]] = (
    "CREATE INDEX IF NOT EXISTS idx_vectors_model ON symbol_vectors(model_name, symbol_id, text_hash, dim)",
    "ALTER TABLE symbols ADD COLUMN file_ext TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX IF NOT EXISTS idx_symbols_ext ON symbols(file_ext)",
    "UPDATE symbols SET language = lower(language), kind = lower(kind)",
    (
        "UPDATE symbols SET file_ext = CASE "
        "WHEN instr(file_path, '.') > 0 "
        "AND instr(substr(file_path, length(rtrim(file_path, replace(file_path, '.', ''))) + 1), '/') = 0 "
        "AND length(substr(file_path, length(rtrim(file_path, replace(file_path, '.', ''))) + 1)) > 0 "
        "AND NOT ("
        "(instr(file_path, '/') = 0 AND substr(file_path, 1, 1) = '.' AND instr(substr(file_path, 2), '.') = 0) "
        "OR (instr(file_path, '/') > 0 "
        "AND substr(file_path, length(rtrim(file_path, replace(file_path, '/', ''))) + 1, 1) = '.' "
        "AND instr(substr(file_path, length(rtrim(file_path, replace(file_path, '/', ''))) + 2), '.') = 0)"
        ") "
        "THEN lower(substr(file_path, length(rtrim(file_path, replace(file_path, '.', ''))) + 1)) "
        "ELSE '' END "
        "WHERE file_ext = ''"
    ),
)

_MIGRATION_V3_STATEMENTS: Final[tuple[str, ...]] = (
    """CREATE TABLE symbols_v3 (
        sym_rowid       INTEGER PRIMARY KEY,
        symbol_id       TEXT NOT NULL UNIQUE,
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
        text_hash       TEXT NOT NULL,
        file_ext        TEXT NOT NULL DEFAULT ''
    )""",
    (
        "INSERT INTO symbols_v3 ("
        "sym_rowid, symbol_id, file_path, name, fqn, kind, language, start_line, end_line, "
        "signature, members_text, docstring, len_name, len_sig, len_members, len_doc, text_hash, file_ext"
        ") SELECT "
        "rowid, symbol_id, file_path, name, fqn, kind, language, start_line, end_line, "
        "signature, members_text, docstring, len_name, len_sig, len_members, len_doc, text_hash, file_ext "
        "FROM symbols"
    ),
    "DROP TABLE symbols",
    "ALTER TABLE symbols_v3 RENAME TO symbols",
    "CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_filter ON symbols(language, kind)",
    "CREATE INDEX IF NOT EXISTS idx_symbols_name_lower ON symbols(lower(name))",
    "CREATE INDEX IF NOT EXISTS idx_symbols_ext ON symbols(file_ext)",
    """CREATE TABLE postings_v3 (
        term            TEXT NOT NULL,
        sym_rowid       INTEGER NOT NULL,
        f_name          INTEGER NOT NULL DEFAULT 0,
        f_sig           INTEGER NOT NULL DEFAULT 0,
        f_members       INTEGER NOT NULL DEFAULT 0,
        f_doc           INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (term, sym_rowid)
    ) WITHOUT ROWID""",
    (
        "INSERT INTO postings_v3 (term, sym_rowid, f_name, f_sig, f_members, f_doc) "
        "SELECT p.term, s.sym_rowid, p.f_name, p.f_sig, p.f_members, p.f_doc "
        "FROM postings p JOIN symbols s ON s.symbol_id = p.symbol_id"
    ),
    "DROP TABLE postings",
    "ALTER TABLE postings_v3 RENAME TO postings",
    "CREATE INDEX IF NOT EXISTS idx_postings_symbol ON postings(sym_rowid)",
    """CREATE TABLE managed_docs_v3 (
        file_path           TEXT PRIMARY KEY,
        doc_type            TEXT NOT NULL,
        status              TEXT NOT NULL,
        source_paths_json   TEXT NOT NULL DEFAULT '[]',
        related_docs_json   TEXT NOT NULL DEFAULT '[]',
        last_updated        TEXT NOT NULL DEFAULT '',
        header_issues_json  TEXT NOT NULL DEFAULT '[]',
        doc_refs_json       TEXT NOT NULL DEFAULT '[]',
        content_hash        TEXT NOT NULL
    )""",
    (
        "INSERT INTO managed_docs_v3 ("
        "file_path, doc_type, status, source_paths_json, related_docs_json, "
        "last_updated, header_issues_json, doc_refs_json, content_hash"
        ") SELECT file_path, doc_type, status, source_paths_json, related_docs_json, "
        "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs"
    ),
    "DROP TABLE managed_docs",
    "ALTER TABLE managed_docs_v3 RENAME TO managed_docs",
    "CREATE INDEX IF NOT EXISTS idx_managed_docs_status ON managed_docs(status)",
)

KDB_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initial knowledge-db 2.0 6-table normalized lexical, vector, and doc-stewardship schema",
        sql_statements=_MIGRATION_V1_STATEMENTS,
    ),
    SchemaMigration(
        version=2,
        description="Add covering model vector index, SARGable file_ext column/index, and lowercase language/kind",
        sql_statements=_MIGRATION_V2_STATEMENTS,
    ),
    SchemaMigration(
        version=3,
        description="Compact postings to integer sym_rowid and drop retired managed_docs.target column",
        sql_statements=_MIGRATION_V3_STATEMENTS,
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
    "WM_EMBEDDED_DIM",
    "WM_EMBEDDED_MODEL",
    "WM_EMBEDDED_SYMBOLS",
    "WM_EMBEDDING_DIM",
    "WM_EMBEDDING_MODEL",
    "WM_LAST_DOCS_CHECK_GEN",
    "WM_LAST_DOCS_CHECK_SIG",
    "WM_MANAGED_DOCS",
    "WM_STAGE2_HEARTBEAT_MS",
    "WM_STAGE2_PHASE",
    "WM_STAGE2_STARTED_AT_MS",
    "WM_TOTAL_SYMBOLS",
    "WM_TOTAL_TERMS",
    "WM_UNMANAGED_DOCS",
    "is_plans_space_id",
    "space_gen_watermark_key",
)
