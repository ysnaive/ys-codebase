"""4-field independent-avgdl weighted Okapi BM25 scorer with exact-match & subword coverage guards."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import re
from types import MappingProxyType
from typing import Final

from .tokenizer import extract_last_segment

BM25_K1: Final[float] = 1.5
BM25_B: Final[float] = 0.75
EXACT_MATCH_BOOST: Final[float] = 2.0
SUBWORD_COVERAGE_MIN_TOKENS: Final[int] = 3
SUBWORD_COVERAGE_THRESHOLD: Final[float] = 0.50
_PUNCT_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9\u4e00-\u9fff]+")

FIELD_WEIGHTS: Final[Mapping[str, float]] = MappingProxyType(
    {
        "name": 3.5,
        "sig": 2.0,
        "members": 2.0,
        "doc": 1.5,
    }
)


@dataclass(frozen=True, slots=True)
class FieldStats:
    """Corpus-level document count and per-field independent average lengths."""

    total_docs: int
    avgdl_name: float = 1.0
    avgdl_sig: float = 1.0
    avgdl_members: float = 1.0
    avgdl_doc: float = 1.0


@dataclass(frozen=True, slots=True)
class Bm25CandidateDoc:
    """Per-symbol postings row aggregated across query terms for BM25 scoring."""

    symbol_id: str
    name: str
    fqn: str
    len_name: int
    len_sig: int
    len_members: int
    len_doc: int
    term_field_freqs: Mapping[str, tuple[int, int, int, int]]


@dataclass(frozen=True, slots=True)
class Bm25ScoredHit:
    """Ranked lexical hit produced by 4-field independent-avgdl Okapi BM25."""

    symbol_id: str
    score: float
    matched_terms: tuple[str, ...]
    exact_match: bool
    expanded_only_match: bool


def _smooth_idf(total_docs: int, doc_freq: int) -> float:
    n = max(1, total_docs)
    df = max(0, doc_freq)
    ratio = max(0.0, (n - df + 0.5) / (df + 0.5))
    return math.log(1.0 + ratio)


def _bm25_field_component(tf: int, dl: int, avgdl: float, weight: float) -> float:
    if tf <= 0:
        return 0.0
    safe_avg = max(1.0, avgdl)
    denom = tf + BM25_K1 * (1.0 - BM25_B + BM25_B * (dl / safe_avg)) + 1e-9
    return weight * ((tf * (BM25_K1 + 1.0)) / denom)


def score_bm25_candidates(
    candidates: Sequence[Bm25CandidateDoc],
    *,
    query_term_weights: Mapping[str, float],
    base_tokens: frozenset[str],
    term_doc_freqs: Mapping[str, int],
    stats: FieldStats,
    raw_identifier: str = "",
) -> tuple[Bm25ScoredHit, ...]:
    """Score filtered candidate symbols with 4-field BM25, exact-match 2.0x boost, and coverage filter."""
    if not candidates or not query_term_weights:
        return ()

    clean_raw = raw_identifier.strip().lower()
    clean_no_punct = _PUNCT_STRIP_RE.sub("", clean_raw) if clean_raw else ""
    idf_cache: dict[str, float] = {
        term: _smooth_idf(stats.total_docs, term_doc_freqs.get(term, 0))
        for term in query_term_weights
    }

    w_name = FIELD_WEIGHTS["name"]
    w_sig = FIELD_WEIGHTS["sig"]
    w_members = FIELD_WEIGHTS["members"]
    w_doc = FIELD_WEIGHTS["doc"]

    scored: list[Bm25ScoredHit] = []
    for cand in candidates:
        total_score = 0.0
        matched: list[str] = []
        matched_base = 0
        matched_expanded = False

        for term, freqs in cand.term_field_freqs.items():
            q_weight = query_term_weights.get(term, 0.0)
            if q_weight <= 0.0:
                continue
            f_name, f_sig, f_members, f_doc = freqs
            field_sum = (
                _bm25_field_component(f_name, cand.len_name, stats.avgdl_name, w_name)
                + _bm25_field_component(f_sig, cand.len_sig, stats.avgdl_sig, w_sig)
                + _bm25_field_component(f_members, cand.len_members, stats.avgdl_members, w_members)
                + _bm25_field_component(f_doc, cand.len_doc, stats.avgdl_doc, w_doc)
            )
            if field_sum <= 0.0:
                continue
            total_score += q_weight * idf_cache.get(term, 0.0) * field_sum
            matched.append(term)
            if term in base_tokens:
                matched_base += 1
            else:
                matched_expanded = True

        if total_score <= 0.0:
            continue

        matched_set = frozenset(matched)
        sym_lower = cand.name.lower()
        last_seg = extract_last_segment(cand.name)
        fqn_last = extract_last_segment(cand.fqn)
        sym_no_punct = _PUNCT_STRIP_RE.sub("", sym_lower)
        last_no_punct = _PUNCT_STRIP_RE.sub("", last_seg)
        is_exact = bool(
            clean_raw
            and (
                sym_lower == clean_raw
                or last_seg == clean_raw
                or fqn_last == clean_raw
                or (clean_no_punct and (sym_no_punct == clean_no_punct or last_no_punct == clean_no_punct))
            )
        )
        if is_exact:
            total_score *= EXACT_MATCH_BOOST

        expanded_only = matched_base == 0 and matched_expanded
        if len(base_tokens) >= SUBWORD_COVERAGE_MIN_TOKENS and not is_exact and not matched_expanded:
            coverage = matched_base / len(base_tokens)
            if coverage < SUBWORD_COVERAGE_THRESHOLD:
                continue

        scored.append(
            Bm25ScoredHit(
                symbol_id=cand.symbol_id,
                score=total_score,
                matched_terms=tuple(sorted(matched_set)),
                exact_match=is_exact,
                expanded_only_match=expanded_only,
            )
        )

    scored.sort(key=lambda h: (-h.score, h.symbol_id))
    return tuple(scored)
