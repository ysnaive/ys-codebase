"""Hybrid retrieval orchestrator combining selector inference, lexicon expansion, BM25, ONNX RRF, and formatting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, Optional

from core.surface.sdk import TaskContext

from ...sdk import RetrievalMode, SearchInput, SearchOutput
from ..config import KnowledgeDBConfig
from ..embedding.service import EmbeddingService, cosine_similarity_batch
from ..formatter.renderer import SearchResultFormatter
from ..lexical.bm25 import score_bm25_candidates
from ..lexicon.engine import LexiconIndex
from ..store.models import StoredSymbolRow
from ..store.repository import KdbRepository
from ..store.schema import WM_ACKED_AST_GEN
from ..sync.coordinator import (
    DEGRADED_BUSY_NOTICE,
    DocClassifierFn,
    evaluate_stage2_tolerance,
    sync_workspace,
)
from ..sync.spaces import resolve_effective_spaces
from .rrf import aggregate_file_groups, fuse_rrf_rankings
from .selector import infer_query_selector


def _parse_ftypes(raw_ftype: Optional[str]) -> tuple[str, ...]:
    if not raw_ftype:
        return ()
    parts = [p.strip().lstrip(".").lower() for p in raw_ftype.replace("|", ",").split(",")]
    return tuple(dict.fromkeys(p for p in parts if p))


def _resolve_tier(req: SearchInput) -> Literal["simple", "preview", "detail"]:
    if req.detail:
        return "detail"
    if req.preview:
        return "preview"
    return "simple"


def _resolve_fetch_limit(limit_spec: str) -> int:
    if limit_spec.strip().lower() == "auto":
        return 15
    try:
        return max(1, int(limit_spec.strip()))
    except ValueError:
        return 15


class HybridRetrievalEngine:
    """End-to-end retrieval pipeline orchestrator for knowledge-db.search."""

    __slots__ = ("_formatter",)

    def __init__(self) -> None:
        self._formatter = SearchResultFormatter()

    def search(
        self,
        ctx: TaskContext,
        req: SearchInput,
        *,
        repo: KdbRepository,
        cfg: KnowledgeDBConfig,
        embedding_svc: EmbeddingService,
        lexicon: LexiconIndex,
        raw_space_weights: Mapping[str, float],
        doc_types: Sequence[str],
        doc_classifier: Optional[DocClassifierFn] = None,
        skip_jit_sync: bool = False,
    ) -> SearchOutput:
        """Execute JIT sync, tolerance evaluation, 4-field BM25 + ONNX RRF, and 3-tier rendering."""
        raw_query = " ".join(req.query).strip()
        tier = _resolve_tier(req)
        effective_spaces = resolve_effective_spaces(ctx, raw_space_weights, single_space=req.space)
        effective_weights = {sp.space_id: sp.weight for sp in effective_spaces}
        space_ids = tuple(sp.space_id for sp in effective_spaces)

        if not raw_query or not effective_spaces:
            summary = repo.read_summary(embedding_svc.model_name)
            acked = int(summary.watermarks.get(WM_ACKED_AST_GEN, "0") or 0)
            mode: RetrievalMode = "lexical_bm25_only" if (req.lexical_only or not cfg.enable_vector_search) else "lexical_bm25_degraded"
            empty_space_guard = (
                "[GUARD] 當前工作區尚未宣告任何有效之 knowledge-db 檢索空間（space_weights 為空）；"
                "請於 config://knowledge-db/contribute.json 配置欲納管空間"
                "（例如 {\"space_weights\": {\"project/module_source\": 1.0}}）。"
                if (raw_query and not effective_spaces)
                else ""
            )
            return SearchOutput(
                query=raw_query,
                tier=tier,
                retrieval_mode=mode,
                ast_generation=acked,
                total=0,
                results=(),
                guard_notice=empty_space_guard,
            )

        want_vectors = cfg.enable_vector_search and not req.lexical_only
        if not skip_jit_sync:
            sync_workspace(
                ctx,
                repo,
                cfg,
                embedding_svc,
                raw_space_weights=raw_space_weights,
                doc_types=doc_types,
                doc_classifier=doc_classifier,
                run_vectors=want_vectors and embedding_svc.has_local_model(),
                is_cold_probe=True,
                allow_foreground_yield=False,
            )

        tol = evaluate_stage2_tolerance(repo, cfg, embedding_svc, lexical_only=req.lexical_only)
        use_vectors = want_vectors and tol.use_vectors
        guard_notice = tol.guard_notice
        degraded_notice = tol.degraded_notice

        sel = infer_query_selector(raw_query, explicit_kinds=req.kind)
        expanded = lexicon.expand_query(sel.effective_query)
        ftypes = _parse_ftypes(req.ftype)

        cands, term_dfs, stats, sym_map, file_spaces_map = repo.query_bm25_inputs(
            terms=tuple(expanded.term_weights.keys()),
            spaces=space_ids,
            langs=req.lang,
            kinds=sel.inferred_kinds,
            ftypes=ftypes,
        )
        bm25_hits = score_bm25_candidates(
            cands,
            query_term_weights=expanded.term_weights,
            base_tokens=expanded.base_tokens,
            term_doc_freqs=term_dfs,
            stats=stats,
            raw_identifier=sel.raw_identifier,
        )

        limit_num = _resolve_fetch_limit(req.limit)
        sym_pool_cap = max(limit_num * 32, min(max(stats.total_docs, 1), 1000), 60)

        vec_hits: tuple[tuple[str, float], ...] = ()
        all_sym_map: dict[str, StoredSymbolRow] = dict(sym_map)
        all_file_spaces: dict[str, tuple[str, ...]] = dict(file_spaces_map)

        if use_vectors:
            q_vec = embedding_svc.embed_query(sel.effective_query)
            if q_vec:
                vec_blobs, vec_sym_map, vec_fs_map = repo.load_filtered_vectors(
                    active_model=embedding_svc.model_name,
                    spaces=space_ids,
                    langs=req.lang,
                    kinds=sel.inferred_kinds,
                    ftypes=ftypes,
                )
                vec_hits = cosine_similarity_batch(q_vec, vec_blobs)[:sym_pool_cap]
                all_sym_map.update(vec_sym_map)
                all_file_spaces.update(vec_fs_map)
            else:
                use_vectors = False
                if not guard_notice and not degraded_notice:
                    degraded_notice = DEGRADED_BUSY_NOTICE

        fused = fuse_rrf_rankings(
            bm25_hits[:sym_pool_cap],
            vec_hits,
            symbols_by_id=all_sym_map,
            file_spaces_map=all_file_spaces,
            effective_weights=effective_weights,
            use_hybrid=use_vectors,
            sym_pool_cap=sym_pool_cap,
        )
        ranked_groups = aggregate_file_groups(fused)

        file_uri_map: dict[str, str] = {}
        for grp in ranked_groups:
            if grp.spaces:
                try:
                    file_uri_map[grp.file_path] = str(ctx.spaces.resolve_uri(grp.spaces[0], grp.file_path))
                except Exception:
                    file_uri_map[grp.file_path] = f"project://{grp.file_path}"
            else:
                file_uri_map[grp.file_path] = f"project://{grp.file_path}"

        fmt_res = self._formatter.format_groups(
            ctx.vfs,
            ranked_groups,
            tier=tier,
            limit_spec=req.limit,
            max_snippet_lines=req.max_snippet_lines,
            include_file_uri=req.file_uri,
            file_uri_map=file_uri_map,
        )

        post_summary = repo.read_summary(embedding_svc.model_name)
        acked = int(post_summary.watermarks.get(WM_ACKED_AST_GEN, "0") or 0)
        if not want_vectors:
            r_mode: RetrievalMode = "lexical_bm25_only"
        elif use_vectors:
            r_mode = "hybrid_rrf"
        else:
            r_mode = "lexical_bm25_degraded"

        return SearchOutput(
            query=raw_query,
            tier=tier,
            retrieval_mode=r_mode,
            ast_generation=acked,
            total=len(fmt_res.groups) + fmt_res.omitted_groups,
            results=fmt_res.groups,
            guard_notice=guard_notice,
            degraded_notice=degraded_notice,
            expanded_terms=expanded.expanded_terms,
            omitted_groups=fmt_res.omitted_groups,
        )
