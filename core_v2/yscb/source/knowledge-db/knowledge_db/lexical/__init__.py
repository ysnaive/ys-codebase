"""L1 pure-stdlib lexical primitives: bilingual tokenizer and 4-field independent-avgdl Okapi BM25."""

from __future__ import annotations

from typing import Final

from .bm25 import (
    BM25_B,
    BM25_K1,
    EXACT_MATCH_BOOST,
    FIELD_WEIGHTS,
    Bm25CandidateDoc,
    Bm25ScoredHit,
    FieldStats,
    score_bm25_candidates,
)
from .tokenizer import (
    DEFAULT_STOPWORDS,
    MultilingualTokenizer,
    count_field_terms,
    extract_last_segment,
    tokenize_text,
)

__all__: Final[tuple[str, ...]] = (
    "BM25_B",
    "BM25_K1",
    "Bm25CandidateDoc",
    "Bm25ScoredHit",
    "DEFAULT_STOPWORDS",
    "EXACT_MATCH_BOOST",
    "FIELD_WEIGHTS",
    "FieldStats",
    "MultilingualTokenizer",
    "count_field_terms",
    "extract_last_segment",
    "score_bm25_candidates",
    "tokenize_text",
)
