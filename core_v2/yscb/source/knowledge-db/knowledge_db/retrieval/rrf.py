"""0.5/0.5 Reciprocal Rank Fusion (k=60), cosine floor, and max + 0.2*sum file-group aggregation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from ..lexical.bm25 import Bm25ScoredHit
from ..store.models import StoredSymbolRow
from ..sync.spaces import space_weight_for_file

RRF_K: Final[int] = 60
RRF_WEIGHT_BM25: Final[float] = 0.5
RRF_WEIGHT_VECTOR: Final[float] = 0.5
VECTOR_ONLY_COSINE_MIN: Final[float] = 0.70
FILE_GROUP_TOP_K: Final[int] = 3
FILE_GROUP_REST_WEIGHT: Final[float] = 0.2


@dataclass(frozen=True, slots=True)
class FusedSymbolHit:
    """Single symbol score after dual-track RRF fusion and space_weights multiplication."""

    symbol: StoredSymbolRow
    score: float
    matched_terms: tuple[str, ...]
    spaces: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RankedFileGroup:
    """Aggregated file group ranked by S_1 + 0.2 * sum(S_2..S_m) for m <= 3."""

    file_path: str
    language: str
    total_score: float
    spaces: tuple[str, ...]
    hits: tuple[FusedSymbolHit, ...]


def fuse_rrf_rankings(
    bm25_hits: Sequence[Bm25ScoredHit],
    vector_hits: Sequence[tuple[str, float]],
    *,
    symbols_by_id: Mapping[str, StoredSymbolRow],
    file_spaces_map: Mapping[str, tuple[str, ...]],
    effective_weights: Mapping[str, float],
    use_hybrid: bool,
    sym_pool_cap: int = 1000,
) -> tuple[FusedSymbolHit, ...]:
    """Fuse BM25 and ONNX vector rankings via 0.5/0.5 RRF(k=60) or return pure BM25 scores."""
    bm25_by_id: dict[str, tuple[int, Bm25ScoredHit]] = {
        hit.symbol_id: (idx, hit) for idx, hit in enumerate(bm25_hits, start=1)
    }

    if not use_hybrid:
        lexical_out: list[FusedSymbolHit] = []
        for hit in bm25_hits[:sym_pool_cap]:
            sym = symbols_by_id.get(hit.symbol_id)
            if sym is None:
                continue
            sps = file_spaces_map.get(sym.file_path, ())
            w_sp = space_weight_for_file(sps, effective_weights)
            lexical_out.append(
                FusedSymbolHit(
                    symbol=sym,
                    score=hit.score * w_sp,
                    matched_terms=hit.matched_terms,
                    spaces=sps,
                )
            )
        lexical_out.sort(key=lambda h: (-h.score, h.symbol.file_path, h.symbol.start_line))
        return tuple(lexical_out)

    vec_rank_by_id: dict[str, tuple[int, float]] = {
        sid: (idx, cos) for idx, (sid, cos) in enumerate(vector_hits, start=1)
    }
    candidate_ids = set(bm25_by_id.keys()) | set(vec_rank_by_id.keys())
    fused: list[FusedSymbolHit] = []

    for sid in candidate_ids:
        sym = symbols_by_id.get(sid)
        if sym is None:
            continue
        bm_pair = bm25_by_id.get(sid)
        vec_pair = vec_rank_by_id.get(sid)
        if bm_pair is None and vec_pair is not None and vec_pair[1] < VECTOR_ONLY_COSINE_MIN:
            continue
        rrf_val = 0.0
        matched_terms: tuple[str, ...] = ()
        if bm_pair is not None:
            rrf_val += RRF_WEIGHT_BM25 / float(RRF_K + bm_pair[0])
            matched_terms = bm_pair[1].matched_terms
        if vec_pair is not None:
            rrf_val += RRF_WEIGHT_VECTOR / float(RRF_K + vec_pair[0])
        if rrf_val <= 0.0:
            continue
        sps = file_spaces_map.get(sym.file_path, ())
        w_sp = space_weight_for_file(sps, effective_weights)
        fused.append(
            FusedSymbolHit(
                symbol=sym,
                score=rrf_val * w_sp,
                matched_terms=matched_terms,
                spaces=sps,
            )
        )

    fused.sort(key=lambda h: (-h.score, h.symbol.file_path, h.symbol.start_line))
    return tuple(fused[:sym_pool_cap])


def aggregate_file_groups(
    hits: Sequence[FusedSymbolHit],
    *,
    top_k_per_file: int = FILE_GROUP_TOP_K,
) -> tuple[RankedFileGroup, ...]:
    """Group symbol hits by file_path with TotalScore = S_1 + 0.2 * sum(S_2..S_m) for m <= top_k."""
    by_file: dict[str, list[FusedSymbolHit]] = {}
    for hit in hits:
        by_file.setdefault(hit.symbol.file_path, []).append(hit)

    groups: list[RankedFileGroup] = []
    for fp, items in by_file.items():
        items.sort(key=lambda h: (-h.score, h.symbol.start_line))
        top_items = tuple(items[: max(1, top_k_per_file)])
        first_score = top_items[0].score
        rest_sum = sum(h.score for h in top_items[1:])
        total = first_score + FILE_GROUP_REST_WEIGHT * rest_sum
        groups.append(
            RankedFileGroup(
                file_path=fp,
                language=top_items[0].symbol.language,
                total_score=total,
                spaces=top_items[0].spaces,
                hits=top_items,
            )
        )

    groups.sort(key=lambda g: (-g.total_score, g.file_path))
    return tuple(groups)
