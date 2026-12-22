"""L1 FastEmbed ONNX offline-probe-first embedding service with negative caching & 10-symbol probe."""

from __future__ import annotations

from typing import Final

from .service import (
    DEFAULT_MODEL_CACHE_URI,
    MODEL_SHORT_NAME_ALIASES,
    EmbeddingProbeResult,
    EmbeddingService,
    build_symbol_embedding_text,
    canonicalize_model_name,
    cosine_similarity_batch,
    preprocess_embedding_text,
)

__all__: Final[tuple[str, ...]] = (
    "DEFAULT_MODEL_CACHE_URI",
    "EmbeddingProbeResult",
    "EmbeddingService",
    "MODEL_SHORT_NAME_ALIASES",
    "build_symbol_embedding_text",
    "canonicalize_model_name",
    "cosine_similarity_batch",
    "preprocess_embedding_text",
)
