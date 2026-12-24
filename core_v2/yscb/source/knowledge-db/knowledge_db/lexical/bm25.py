"""4-field independent-avgdl weighted Okapi BM25 scorer with exact-match & subword coverage guards."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import re
from types import MappingProxyType
from typing import Final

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
    clean_is_plain_alnum = bool(clean_raw) and clean_raw == clean_no_punct
    q_idf: dict[str, float] = {
        term: q_w * _smooth_idf(stats.total_docs, term_doc_freqs.get(term, 0))
        for term, q_w in query_term_weights.items()
        if q_w > 0.0
    }
    if not q_idf:
        return ()

    k1_plus_1 = BM25_K1 + 1.0
    w_name_k1 = FIELD_WEIGHTS["name"] * k1_plus_1
    w_sig_k1 = FIELD_WEIGHTS["sig"] * k1_plus_1
    w_members_k1 = FIELD_WEIGHTS["members"] * k1_plus_1
    w_doc_k1 = FIELD_WEIGHTS["doc"] * k1_plus_1

    k1_om_b = BM25_K1 * (1.0 - BM25_B) + 1e-9
    k1_b = BM25_K1 * BM25_B
    k1_b_name = k1_b / max(1.0, stats.avgdl_name)
    k1_b_sig = k1_b / max(1.0, stats.avgdl_sig)
    k1_b_members = k1_b / max(1.0, stats.avgdl_members)
    k1_b_doc = k1_b / max(1.0, stats.avgdl_doc)
    min_cov_active = len(base_tokens) >= SUBWORD_COVERAGE_MIN_TOKENS
    base_len_f = float(len(base_tokens)) if base_tokens else 1.0

    scored: list[Bm25ScoredHit] = []
    for cand in candidates:
        total_score = 0.0
        matched: list[str] = []
        matched_base = 0
        matched_expanded = False

        base_name = -1.0
        base_sig = -1.0
        base_members = -1.0
        base_doc = -1.0

        for term, freqs in cand.term_field_freqs.items():
            q_idf_val = q_idf.get(term)
            if q_idf_val is None:
                continue
            f_name, f_sig, f_members, f_doc = freqs
            field_sum = 0.0
            if f_name > 0:
                if base_name < 0.0:
                    base_name = k1_om_b + k1_b_name * cand.len_name
                field_sum += (w_name_k1 * f_name) / (f_name + base_name)
            if f_sig > 0:
                if base_sig < 0.0:
                    base_sig = k1_om_b + k1_b_sig * cand.len_sig
                field_sum += (w_sig_k1 * f_sig) / (f_sig + base_sig)
            if f_members > 0:
                if base_members < 0.0:
                    base_members = k1_om_b + k1_b_members * cand.len_members
                field_sum += (w_members_k1 * f_members) / (f_members + base_members)
            if f_doc > 0:
                if base_doc < 0.0:
                    base_doc = k1_om_b + k1_b_doc * cand.len_doc
                field_sum += (w_doc_k1 * f_doc) / (f_doc + base_doc)
            if field_sum <= 0.0:
                continue
            total_score += q_idf_val * field_sum
            matched.append(term)
            if term in base_tokens:
                matched_base += 1
            else:
                matched_expanded = True

        if total_score <= 0.0:
            continue

        is_exact = False
        if clean_raw:
            sym_lower = cand.name.strip().lower()
            if sym_lower == clean_raw:
                is_exact = True
            else:
                last_seg = sym_lower.rsplit("::", 1)[-1]
                if "." in last_seg:
                    last_seg = last_seg.rsplit(".", 1)[-1]
                if last_seg == clean_raw:
                    is_exact = True
                else:
                    fqn_clean = cand.fqn.strip()
                    fqn_last = fqn_clean.rsplit("::", 1)[-1]
                    if "." in fqn_last:
                        fqn_last = fqn_last.rsplit(".", 1)[-1]
                    if fqn_last.lower() == clean_raw:
                        is_exact = True
                    elif clean_no_punct:
                        need_sym_sub = not (clean_is_plain_alnum and sym_lower.isascii() and sym_lower.isalnum())
                        if need_sym_sub and _PUNCT_STRIP_RE.sub("", sym_lower) == clean_no_punct:
                            is_exact = True
                        elif last_seg != sym_lower:
                            need_last_sub = not (clean_is_plain_alnum and last_seg.isascii() and last_seg.isalnum())
                            if need_last_sub and _PUNCT_STRIP_RE.sub("", last_seg) == clean_no_punct:
                                is_exact = True
        if is_exact:
            total_score *= EXACT_MATCH_BOOST

        expanded_only = matched_base == 0 and matched_expanded
        if min_cov_active and not is_exact and not matched_expanded:
            if (matched_base / base_len_f) < SUBWORD_COVERAGE_THRESHOLD:
                continue

        matched_tup = (matched[0],) if len(matched) == 1 else tuple(sorted(matched))
        scored.append(
            Bm25ScoredHit(
                symbol_id=cand.symbol_id,
                score=total_score,
                matched_terms=matched_tup,
                exact_match=is_exact,
                expanded_only_match=expanded_only,
            )
        )

    scored.sort(key=lambda h: (-h.score, h.symbol_id))
    return tuple(scored)
