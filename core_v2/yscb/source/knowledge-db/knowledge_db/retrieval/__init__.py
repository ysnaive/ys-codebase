"""L3 hybrid retrieval primitives: guarded selector inference, 0.5/0.5 RRF, and file-group aggregation."""

from __future__ import annotations

from typing import Final

from .rrf import (
    RRF_K,
    RRF_WEIGHT_BM25,
    RRF_WEIGHT_VECTOR,
    VECTOR_ONLY_COSINE_MIN,
    FusedSymbolHit,
    RankedFileGroup,
    aggregate_file_groups,
    fuse_rrf_rankings,
)
from .selector import InferredQuerySelector, infer_query_selector

__all__: Final[tuple[str, ...]] = (
    "FusedSymbolHit",
    "InferredQuerySelector",
    "RRF_K",
    "RRF_WEIGHT_BM25",
    "RRF_WEIGHT_VECTOR",
    "RankedFileGroup",
    "VECTOR_ONLY_COSINE_MIN",
    "aggregate_file_groups",
    "fuse_rrf_rankings",
    "infer_query_selector",
)
