"""L3 incremental sync coordinator, SpaceId normalization, and Stage 2 tolerance state machine."""

from __future__ import annotations

from typing import Final

from .coordinator import (
    AST_PARSE_BATCH_LIMIT,
    COLD_PROBE_SYMBOL_COUNT,
    DEGRADED_BUSY_NOTICE,
    DocClassifierFn,
    SyncResult,
    ToleranceDecision,
    build_missing_model_guard_notice,
    compute_config_hash,
    evaluate_stage2_tolerance,
    sync_workspace,
)
from .spaces import (
    ResolvedSpaceWeight,
    normalize_space_key,
    resolve_effective_spaces,
    space_weight_for_file,
)

__all__: Final[tuple[str, ...]] = (
    "AST_PARSE_BATCH_LIMIT",
    "COLD_PROBE_SYMBOL_COUNT",
    "DEGRADED_BUSY_NOTICE",
    "DocClassifierFn",
    "ResolvedSpaceWeight",
    "SyncResult",
    "ToleranceDecision",
    "build_missing_model_guard_notice",
    "compute_config_hash",
    "evaluate_stage2_tolerance",
    "normalize_space_key",
    "resolve_effective_spaces",
    "space_weight_for_file",
    "sync_workspace",
)
