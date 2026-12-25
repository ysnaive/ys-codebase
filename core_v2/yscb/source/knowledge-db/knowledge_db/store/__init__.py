"""L2 SQLite WAL 3-table doc-stewardship storage package for storage.local://knowledge-db/index.db."""

from __future__ import annotations

from typing import Final

from .models import (
    CorpusSummarySnapshot,
    FileDocDelta,
    ManagedDocRow,
    UnmanagedDocRow,
)
from .repository import KdbRepository
from .schema import (
    DB_NAME,
    KDB_SCHEMA_MIGRATIONS,
    WM_ACKED_AST_GEN,
    WM_CONFIG_HASH,
    WM_LAST_DOCS_CHECK_GEN,
    WM_LAST_DOCS_CHECK_SIG,
    WM_MANAGED_DOCS,
    WM_UNMANAGED_DOCS,
    is_plans_space_id,
    space_gen_watermark_key,
)

__all__: Final[tuple[str, ...]] = (
    "CorpusSummarySnapshot",
    "DB_NAME",
    "FileDocDelta",
    "KDB_SCHEMA_MIGRATIONS",
    "KdbRepository",
    "ManagedDocRow",
    "UnmanagedDocRow",
    "WM_ACKED_AST_GEN",
    "WM_CONFIG_HASH",
    "WM_LAST_DOCS_CHECK_GEN",
    "WM_LAST_DOCS_CHECK_SIG",
    "WM_MANAGED_DOCS",
    "WM_UNMANAGED_DOCS",
    "is_plans_space_id",
    "space_gen_watermark_key",
)
