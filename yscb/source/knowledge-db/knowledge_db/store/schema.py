"""SQLite WAL 3-table doc-stewardship schema migrations and watermark key constants for index.db."""

from __future__ import annotations

from typing import Final

from core.surface.sdk import SchemaMigration

DB_NAME: Final[str] = "index"

WM_ACKED_AST_GEN: Final[str] = "acked_ast_gen"
WM_CONFIG_HASH: Final[str] = "kdb_config_hash"
WM_MANAGED_DOCS: Final[str] = "managed_docs"
WM_UNMANAGED_DOCS: Final[str] = "unmanaged_docs"
WM_LAST_DOCS_CHECK_GEN: Final[str] = "last_docs_check_gen"
WM_LAST_DOCS_CHECK_SIG: Final[str] = "last_docs_check_sig"


def space_gen_watermark_key(space_id: str) -> str:
    """Return canonical per-space watermark key 'space_gen:<space_id>'."""
    return f"space_gen:{space_id}"


def is_plans_space_id(space_id: str) -> bool:
    """Return True when space_id designates a workflow plans space ('/plans' or '<ns>/plans')."""
    norm = space_id.strip().rstrip("/")
    return norm == "/plans" or norm.endswith("/plans")


_MIGRATION_V1_STATEMENTS: Final[tuple[str, ...]] = (
    """CREATE TABLE IF NOT EXISTS file_spaces (
        file_path       TEXT NOT NULL,
        space_id        TEXT NOT NULL,
        PRIMARY KEY (file_path, space_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS idx_file_spaces_space ON file_spaces(space_id, file_path)",
    """CREATE TABLE IF NOT EXISTS managed_docs (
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
    "CREATE INDEX IF NOT EXISTS idx_managed_docs_status ON managed_docs(status)",
    """CREATE TABLE IF NOT EXISTS unmanaged_docs (
        file_path           TEXT PRIMARY KEY,
        title               TEXT NOT NULL,
        frontmatter_kind    TEXT NOT NULL DEFAULT 'none',
        content_hash        TEXT NOT NULL
    )""",
)

_MIGRATION_V4_STATEMENTS: Final[tuple[str, ...]] = (
    "DROP TABLE IF EXISTS postings",
    "DROP TABLE IF EXISTS symbol_vectors",
    "DROP TABLE IF EXISTS symbols",
)

KDB_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initial knowledge-db doc-stewardship schema (file_spaces, managed_docs, unmanaged_docs)",
        sql_statements=_MIGRATION_V1_STATEMENTS,
    ),
    SchemaMigration(
        version=2,
        description="Reserved historical v2 migration slot",
        sql_statements=(),
    ),
    SchemaMigration(
        version=3,
        description="Reserved historical v3 migration slot",
        sql_statements=(),
    ),
    SchemaMigration(
        version=4,
        description="Drop retired BM25 postings, ONNX vectors, and cloned symbols tables",
        sql_statements=_MIGRATION_V4_STATEMENTS,
    ),
)

__all__: Final[tuple[str, ...]] = (
    "DB_NAME",
    "KDB_SCHEMA_MIGRATIONS",
    "WM_ACKED_AST_GEN",
    "WM_CONFIG_HASH",
    "WM_LAST_DOCS_CHECK_GEN",
    "WM_LAST_DOCS_CHECK_SIG",
    "WM_MANAGED_DOCS",
    "WM_UNMANAGED_DOCS",
    "is_plans_space_id",
    "space_gen_watermark_key",
)
