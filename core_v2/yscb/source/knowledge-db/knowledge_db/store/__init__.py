"""L2 SQLite WAL 6-table storage package for storage.local://knowledge-db/index.db."""

from __future__ import annotations

from typing import Final

from .models import (
    CorpusSummarySnapshot,
    FileStage1Delta,
    ManagedDocRow,
    PostingEntry,
    Stage2Phase,
    StoredSymbolRow,
    StoredVectorRow,
    UnmanagedDocRow,
    decode_float16_blob,
    decode_float32_blob,
    decode_vector_blob,
    encode_float16_blob,
    encode_float32_blob,
)
from .repository import (
    KdbRepository,
    compute_symbol_text_hash,
)
from .schema import (
    DB_NAME,
    KDB_SCHEMA_MIGRATIONS,
    STAGE2_HEARTBEAT_TTL_MS,
    WM_ACKED_AST_GEN,
    WM_AVGDL_DOC,
    WM_AVGDL_MEMBERS,
    WM_AVGDL_NAME,
    WM_AVGDL_SIG,
    WM_CONFIG_HASH,
    WM_EMBEDDING_DIM,
    WM_EMBEDDING_MODEL,
    WM_LAST_DOCS_CHECK_GEN,
    WM_STAGE2_HEARTBEAT_MS,
    WM_STAGE2_PHASE,
    WM_STAGE2_STARTED_AT_MS,
    space_gen_watermark_key,
)

__all__: Final[tuple[str, ...]] = (
    "CorpusSummarySnapshot",
    "DB_NAME",
    "FileStage1Delta",
    "KDB_SCHEMA_MIGRATIONS",
    "KdbRepository",
    "ManagedDocRow",
    "PostingEntry",
    "STAGE2_HEARTBEAT_TTL_MS",
    "Stage2Phase",
    "StoredSymbolRow",
    "StoredVectorRow",
    "UnmanagedDocRow",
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
    "compute_symbol_text_hash",
    "decode_float16_blob",
    "decode_float32_blob",
    "decode_vector_blob",
    "encode_float16_blob",
    "encode_float32_blob",
    "space_gen_watermark_key",
)
