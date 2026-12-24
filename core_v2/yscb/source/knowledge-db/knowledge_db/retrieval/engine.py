"""Hybrid retrieval orchestrator combining selector inference, lexicon expansion, BM25, ONNX RRF, and formatting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import json
from typing import Literal, Optional

from core.surface.sdk import ErrorCode, ProgressEvent, TaskContext, YscbError

from ...sdk import BatchQueryResult, FileSearchGroup, GrepQueryResult, RetrievalMode, SearchInput, SearchOutput
from ..config import KnowledgeDBConfig
from ..embedding.service import (
    EmbeddingService,
    build_normalized_matrix,
    patch_normalized_matrix,
    rank_normalized_matrix,
)
from ..formatter.renderer import AUTO_HARD_CHAR_BUDGET, SearchResultFormatter, select_ranked_groups
from ..lexical.bm25 import score_bm25_candidates
from ..lexicon.engine import LexiconIndex
from ..store.repository import KdbRepository
from ..store.schema import WM_ACKED_AST_GEN
from ..sync.coordinator import (
    DEGRADED_BUSY_NOTICE,
    DocClassifierFn,
    evaluate_stage2_tolerance,
    sync_workspace,
)
from ..sync.spaces import resolve_effective_spaces
from .grep_scan import (
    collect_candidate_file_uris,
    is_single_identifier_query,
    matches_file_filters,
    parse_file_filters,
    scan_exact_literals,
)
from .rrf import RankedFileGroup, VECTOR_ONLY_COSINE_MIN, aggregate_file_groups, fuse_rrf_rankings
from .selector import infer_query_selector


@dataclass(frozen=True, slots=True)
class _CachedVectorMatrix:
    """In-memory L2-normalized float32 vector matrix keyed by (committed_gen, model_name)."""

    committed_gen: int
    model_name: str
    dim: int
    symbol_ids: tuple[str, ...]
    file_paths: tuple[str, ...]
    languages: tuple[str, ...]
    kinds: tuple[str, ...]
    file_exts: tuple[str, ...]
    file_spaces_map: Mapping[str, frozenset[str]]
    matrix_f32: object


def _build_vector_filter_mask(
    cache: _CachedVectorMatrix,
    *,
    spaces: Sequence[str],
    langs: Sequence[str],
    kinds: Sequence[str],
    ftypes: Sequence[str],
) -> tuple[bool, Optional[list[bool]]]:
    """Build boolean row mask for cached matrix; returns (any_match, mask_or_None_if_all_match)."""
    n = len(cache.symbol_ids)
    if n == 0:
        return (False, None)
    space_set = frozenset(spaces) if spaces else frozenset()
    lang_set = frozenset(x.lower() for x in langs) if langs else frozenset()
    kind_set = frozenset(x.lower() for x in kinds) if kinds else frozenset()
    simple_exts: set[str] = set()
    dotted_exts: list[str] = []
    for raw_ext in ftypes:
        norm = raw_ext.lower().lstrip(".")
        if not norm:
            continue
        if "." in norm:
            dotted_exts.append(f".{norm}")
        else:
            simple_exts.add(norm)
    has_ext_filter = bool(simple_exts or dotted_exts)

    file_allowed: dict[str, bool] = {}
    if space_set or has_ext_filter:
        fs_map = cache.file_spaces_map
        for fp, fext in zip(cache.file_paths, cache.file_exts):
            if fp in file_allowed:
                continue
            ok = True
            if space_set:
                f_sps = fs_map.get(fp)
                if not f_sps or f_sps.isdisjoint(space_set):
                    ok = False
            if ok and has_ext_filter:
                ext_ok = fext in simple_exts
                if not ext_ok and dotted_exts:
                    fp_low = fp.lower()
                    ext_ok = any(fp_low.endswith(d) for d in dotted_exts)
                if not ext_ok:
                    ok = False
            file_allowed[fp] = ok

    if not file_allowed and not lang_set and not kind_set:
        return (True, None)
    if file_allowed and not lang_set and not kind_set and all(file_allowed.values()):
        return (True, None)

    mask: list[bool] = [True] * n
    any_true = False
    all_true = True
    for idx in range(n):
        ok = True
        if file_allowed and not file_allowed[cache.file_paths[idx]]:
            ok = False
        elif lang_set and cache.languages[idx] not in lang_set:
            ok = False
        elif kind_set and cache.kinds[idx] not in kind_set:
            ok = False
        mask[idx] = ok
        if ok:
            any_true = True
        else:
            all_true = False
    if not any_true:
        return (False, None)
    return (True, None if all_true else mask)


def _parse_ftypes(raw_ftype: Optional[str]) -> tuple[str, ...]:
    if not raw_ftype:
        return ()
    parts = [p.strip().lstrip(".").lower() for p in raw_ftype.replace("|", ",").split(",")]
    return tuple(dict.fromkeys(p for p in parts if p))


def _resolve_explicit_tier(req: SearchInput) -> Optional[Literal["files", "simple", "preview", "detail"]]:
    if req.detail:
        return "detail"
    if req.preview:
        return "preview"
    if req.files_only:
        return "files"
    if req.simple:
        return "simple"
    return None


def _resolve_adaptive_tier(
    req: SearchInput,
    total_file_groups: int,
    *,
    is_batch: bool,
) -> Literal["files", "simple", "preview", "detail"]:
    explicit = _resolve_explicit_tier(req)
    if explicit is not None:
        return explicit
    if is_batch and total_file_groups >= 11:
        return "files"
    if total_file_groups >= 11:
        return "files"
    if 1 <= total_file_groups <= 3 and not is_batch:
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

    __slots__ = ("_formatter", "_vector_cache", "_mask_cache", "_mask_cache_tag")

    def __init__(self) -> None:
        self._formatter = SearchResultFormatter()
        self._vector_cache: Optional[_CachedVectorMatrix] = None
        self._mask_cache: dict[tuple[object, ...], tuple[bool, object]] = {}
        self._mask_cache_tag: tuple[int, str] = (-1, "")

    def _get_vector_filter_mask(
        self,
        cache: _CachedVectorMatrix,
        *,
        spaces: Sequence[str],
        langs: Sequence[str],
        kinds: Sequence[str],
        ftypes: Sequence[str],
    ) -> tuple[bool, object]:
        tag = (cache.committed_gen, cache.model_name)
        if self._mask_cache_tag != tag:
            self._mask_cache.clear()
            self._mask_cache_tag = tag
        key = (tuple(spaces), tuple(langs), tuple(kinds), tuple(ftypes))
        hit = self._mask_cache.get(key)
        if hit is not None:
            return hit
        any_m, raw_mask = _build_vector_filter_mask(
            cache, spaces=spaces, langs=langs, kinds=kinds, ftypes=ftypes
        )
        stored_mask: object = raw_mask
        if raw_mask is not None:
            try:
                import numpy as np

                stored_mask = np.asarray(raw_mask, dtype=np.bool_)
            except ImportError:
                pass
        res = (any_m, stored_mask)
        if len(self._mask_cache) >= 32:
            self._mask_cache.clear()
        self._mask_cache[key] = res
        return res

    def _try_patch_vector_matrix(
        self,
        repo: KdbRepository,
        cached: _CachedVectorMatrix,
        gen_val: int,
        delta_log_raw: str,
    ) -> Optional[_CachedVectorMatrix]:
        if cached.dim <= 0 or gen_val <= cached.committed_gen or not delta_log_raw:
            return None
        try:
            parsed = json.loads(delta_log_raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, list):
            return None
        by_gen: dict[int, list[str]] = {}
        for item in parsed:
            if isinstance(item, list) and len(item) == 2 and type(item[0]) is int and isinstance(item[1], list):
                by_gen[item[0]] = [str(fp) for fp in item[1] if isinstance(fp, str)]
        touched_files: set[str] = set()
        for g in range(cached.committed_gen + 1, gen_val + 1):
            fps = by_gen.get(g)
            if fps is None:
                return None
            touched_files.update(fps)
        if not touched_files:
            patched_noop = replace(cached, committed_gen=gen_val)
            self._vector_cache = patched_noop
            if self._mask_cache_tag == (cached.committed_gen, cached.model_name):
                self._mask_cache_tag = (gen_val, cached.model_name)
            return patched_noop
        if len(touched_files) > 128:
            return None
        delta_rows, delta_fs = repo.load_vector_matrix_for_files(cached.model_name, sorted(touched_files))
        valid_byte_lens = (cached.dim * 2, cached.dim * 4)
        new_sids: list[str] = []
        new_fps: list[str] = []
        new_langs: list[str] = []
        new_kinds: list[str] = []
        new_fexts: list[str] = []
        new_blobs: list[bytes] = []
        for row in delta_rows:
            if row.dim != cached.dim or len(row.vector_blob) not in valid_byte_lens:
                return None
            new_sids.append(row.symbol_id)
            new_fps.append(row.file_path)
            new_langs.append(row.language)
            new_kinds.append(row.kind)
            new_fexts.append(row.file_ext)
            new_blobs.append(row.vector_blob)
        keep_mask = [fp not in touched_files for fp in cached.file_paths]
        kept_sids = [s for s, k in zip(cached.symbol_ids, keep_mask) if k]
        kept_fps = [f for f, k in zip(cached.file_paths, keep_mask) if k]
        kept_langs = [lg for lg, k in zip(cached.languages, keep_mask) if k]
        kept_kinds = [kd for kd, k in zip(cached.kinds, keep_mask) if k]
        kept_fexts = [fe for fe, k in zip(cached.file_exts, keep_mask) if k]
        kept_sids.extend(new_sids)
        kept_fps.extend(new_fps)
        kept_langs.extend(new_langs)
        kept_kinds.extend(new_kinds)
        kept_fexts.extend(new_fexts)
        patched_mat = patch_normalized_matrix(cached.matrix_f32, keep_mask, new_blobs, cached.dim)
        merged_fs = dict(cached.file_spaces_map)
        for fp in touched_files:
            sps = delta_fs.get(fp)
            if sps:
                merged_fs[fp] = sps
            else:
                merged_fs.pop(fp, None)
        patched = _CachedVectorMatrix(
            committed_gen=gen_val,
            model_name=cached.model_name,
            dim=cached.dim if kept_sids else 0,
            symbol_ids=tuple(kept_sids),
            file_paths=tuple(kept_fps),
            languages=tuple(kept_langs),
            kinds=tuple(kept_kinds),
            file_exts=tuple(kept_fexts),
            file_spaces_map=merged_fs,
            matrix_f32=patched_mat if kept_sids else (),
        )
        self._vector_cache = patched
        return patched

    def _get_or_load_vector_matrix(
        self,
        repo: KdbRepository,
        model_name: str,
    ) -> Optional[_CachedVectorMatrix]:
        gen_val, delta_log_raw = repo.read_vector_cache_state()
        cached = self._vector_cache
        if cached is not None and cached.committed_gen == gen_val and cached.model_name == model_name:
            return cached
        if cached is not None and cached.model_name == model_name:
            patched = self._try_patch_vector_matrix(repo, cached, gen_val, delta_log_raw)
            if patched is not None:
                return patched
        corpus_rows, fs_map = repo.load_vector_matrix_corpus(model_name)
        if not corpus_rows:
            empty_cache = _CachedVectorMatrix(
                committed_gen=gen_val,
                model_name=model_name,
                dim=0,
                symbol_ids=(),
                file_paths=(),
                languages=(),
                kinds=(),
                file_exts=(),
                file_spaces_map=fs_map,
                matrix_f32=(),
            )
            self._vector_cache = empty_cache
            return empty_cache

        target_dim = 0
        for row in corpus_rows:
            if row.dim > 0 and len(row.vector_blob) in (row.dim * 2, row.dim * 4):
                target_dim = row.dim
                break
        if target_dim <= 0:
            return None

        sym_ids: list[str] = []
        fpaths: list[str] = []
        langs: list[str] = []
        kinds: list[str] = []
        fexts: list[str] = []
        blobs: list[bytes] = []
        valid_byte_lens = (target_dim * 2, target_dim * 4)
        for row in corpus_rows:
            if row.dim != target_dim or len(row.vector_blob) not in valid_byte_lens:
                continue
            sym_ids.append(row.symbol_id)
            fpaths.append(row.file_path)
            langs.append(row.language)
            kinds.append(row.kind)
            fexts.append(row.file_ext)
            blobs.append(row.vector_blob)

        mat = build_normalized_matrix(blobs, target_dim)
        built = _CachedVectorMatrix(
            committed_gen=gen_val,
            model_name=model_name,
            dim=target_dim,
            symbol_ids=tuple(sym_ids),
            file_paths=tuple(fpaths),
            languages=tuple(langs),
            kinds=tuple(kinds),
            file_exts=tuple(fexts),
            file_spaces_map=fs_map,
            matrix_f32=mat,
        )
        self._vector_cache = built
        return built

    def _rank_one_query(
        self,
        req: SearchInput,
        *,
        raw_query: str,
        q_vec: tuple[float, ...],
        use_vectors: bool,
        vec_cache: Optional[_CachedVectorMatrix],
        repo: KdbRepository,
        lexicon: LexiconIndex,
        space_ids: tuple[str, ...],
        effective_weights: Mapping[str, float],
        ftypes: tuple[str, ...],
        file_filters: tuple[str, ...],
        need_docstring: bool,
        limit_num: int,
    ) -> tuple[str, tuple[RankedFileGroup, ...], tuple[str, ...]]:
        sel = infer_query_selector(raw_query, explicit_kinds=req.kind)
        expanded = lexicon.expand_query(sel.effective_query)

        cands, term_dfs, stats = repo.query_bm25_inputs(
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

        sym_pool_cap = max(limit_num * 32, min(max(stats.total_docs, 1), 1000), 60)
        bm25_top = bm25_hits[:sym_pool_cap]

        vec_hits: tuple[tuple[str, float], ...] = ()
        if use_vectors and q_vec and vec_cache is not None and vec_cache.symbol_ids:
            any_match, row_mask = self._get_vector_filter_mask(
                vec_cache,
                spaces=space_ids,
                langs=req.lang,
                kinds=sel.inferred_kinds,
                ftypes=ftypes,
            )
            if any_match:
                vec_hits = rank_normalized_matrix(
                    q_vec,
                    vec_cache.symbol_ids,
                    vec_cache.matrix_f32,
                    top_k=sym_pool_cap,
                    mask=row_mask,
                )

        bm25_id_set = {h.symbol_id for h in bm25_top}
        winner_ids = tuple(
            dict.fromkeys([
                *(h.symbol_id for h in bm25_top),
                *(sid for sid, cos in vec_hits if cos >= VECTOR_ONLY_COSINE_MIN or sid in bm25_id_set),
            ])
        )
        all_sym_map, all_file_spaces = repo.load_symbols_by_ids(
            winner_ids,
            include_members=False,
            include_docstring=need_docstring,
            preloaded_file_spaces=(vec_cache.file_spaces_map if vec_cache is not None else None),
        )

        fused = fuse_rrf_rankings(
            bm25_top,
            vec_hits,
            symbols_by_id=all_sym_map,
            file_spaces_map=all_file_spaces,
            effective_weights=effective_weights,
            use_hybrid=bool(use_vectors and q_vec),
            sym_pool_cap=sym_pool_cap,
        )
        ranked_groups = aggregate_file_groups(fused)
        if file_filters:
            ranked_groups = tuple(g for g in ranked_groups if matches_file_filters(g.file_path, file_filters))
        selected_groups = select_ranked_groups(ranked_groups, limit_spec=req.limit)
        return (raw_query, selected_groups, expanded.expanded_terms)

    def _format_ranked_query(
        self,
        ctx: TaskContext,
        req: SearchInput,
        *,
        raw_query: str,
        selected_groups: tuple[RankedFileGroup, ...],
        expanded_terms: tuple[str, ...],
        tier: Literal["files", "simple", "preview", "detail"],
        max_snippet_lines: int,
        char_budget: Optional[int],
        exact_res: Optional[GrepQueryResult],
    ) -> BatchQueryResult:
        file_uri_map: dict[str, str] = {}
        if tier in ("preview", "detail") or req.file_uri:
            for grp in selected_groups:
                if grp.spaces:
                    try:
                        file_uri_map[grp.file_path] = str(ctx.spaces.resolve_uri(grp.spaces[0], grp.file_path))
                    except Exception:
                        file_uri_map[grp.file_path] = f"project://{grp.file_path}"
                else:
                    file_uri_map[grp.file_path] = f"project://{grp.file_path}"

        exact_map: dict[str, tuple[int, tuple[int, ...]]] = {}
        if exact_res is not None:
            for h in exact_res.hits:
                exact_map[h.file_path] = (h.match_count, h.lines)

        fmt_res = self._formatter.format_groups(
            ctx.vfs,
            selected_groups,
            tier=tier,
            limit_spec=req.limit,
            max_snippet_lines=max_snippet_lines,
            include_file_uri=req.file_uri,
            file_uri_map=file_uri_map,
            char_budget=char_budget,
            exact_hits_by_file=exact_map if exact_map else None,
        )
        final_groups = list(fmt_res.groups)
        if exact_res is not None and exact_res.hits:
            present = {g.file_path for g in final_groups}
            extra_cap = 15 if tier == "files" else 8
            added = 0
            for h in exact_res.hits:
                if h.file_path in present:
                    continue
                if added >= extra_cap:
                    break
                final_groups.append(
                    FileSearchGroup(
                        file_path=h.file_path,
                        total_score=0.0,
                        language="",
                        items=(),
                        exact_matches=h.match_count,
                        exact_lines=h.lines,
                    )
                )
                added += 1
        return BatchQueryResult(
            query=raw_query,
            total=len(final_groups) + fmt_res.omitted_groups,
            results=tuple(final_groups),
            expanded_terms=expanded_terms,
            omitted_groups=fmt_res.omitted_groups,
        )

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
        pos_query = " ".join(req.query).strip()
        opt_queries = tuple(q.strip() for q in req.queries if q and q.strip())
        grep_patterns = tuple(g.strip() for g in req.greps if g and g.strip())
        if pos_query and opt_queries:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                "Positional <query...> and repeatable -q/--query are mutually exclusive.",
            )
        all_queries = opt_queries if opt_queries else ((pos_query,) if pos_query else ())
        raw_query = (
            all_queries[0]
            if len(all_queries) == 1
            else (" | ".join(all_queries) if all_queries else " | ".join(grep_patterns))
        )
        explicit_tier = _resolve_explicit_tier(req)
        fallback_tier: Literal["files", "simple", "preview", "detail"] = explicit_tier or "simple"
        effective_spaces = resolve_effective_spaces(ctx, raw_space_weights, single_space=req.space)
        effective_weights = {sp.space_id: sp.weight for sp in effective_spaces}
        space_ids = tuple(sp.space_id for sp in effective_spaces)
        file_filters = parse_file_filters(req.files)

        if (not all_queries and not grep_patterns) or not effective_spaces:
            wms = repo.read_watermarks()
            acked = int(wms.get(WM_ACKED_AST_GEN, "0") or 0)
            mode: RetrievalMode = "lexical_bm25_only" if (req.lexical_only or not cfg.enable_vector_search) else "lexical_bm25_degraded"
            empty_space_guard = ""
            if (all_queries or grep_patterns) and not effective_spaces:
                if req.space and req.space.strip():
                    all_spaces = resolve_effective_spaces(ctx, raw_space_weights, single_space=None)
                    if all_spaces:
                        avail = ", ".join(sp.space_id for sp in all_spaces)
                        empty_space_guard = (
                            f"[GUARD] Unknown space {req.space!r}. Available spaces: {avail} "
                            "(omit --space to search all spaces)."
                        )
                if not empty_space_guard:
                    empty_space_guard = (
                        "[GUARD] 當前工作區尚未宣告任何有效之 knowledge-db 檢索空間（space_weights 為空）；"
                        "請於 config://knowledge-db/contribute.json 配置欲納管空間"
                        "（例如 {\"space_weights\": {\"project/module_source\": 1.0}}）。"
                    )
            return SearchOutput(
                query=raw_query,
                tier=fallback_tier,
                retrieval_mode=mode,
                ast_generation=acked,
                total=0,
                results=(),
                guard_notice=empty_space_guard,
            )

        want_vectors = bool(all_queries) and cfg.enable_vector_search and not req.lexical_only
        synced_ast_gen: Optional[int] = None
        if not skip_jit_sync:
            sync_res = sync_workspace(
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
                scan_spaces=True,
                pre_resolved_spaces=effective_spaces,
                skip_summary=True,
            )
            synced_ast_gen = sync_res.acked_ast_generation

        tol = evaluate_stage2_tolerance(repo, cfg, embedding_svc, lexical_only=(req.lexical_only or not all_queries))
        use_vectors = want_vectors and tol.use_vectors
        guard_notice = tol.guard_notice if all_queries else ""
        degraded_notice = tol.degraded_notice if all_queries else ""
        ftypes = _parse_ftypes(req.ftype)
        limit_num = _resolve_fetch_limit(req.limit)

        q_vecs: tuple[tuple[float, ...], ...] = tuple(() for _ in all_queries)
        vec_cache: Optional[_CachedVectorMatrix] = None
        if use_vectors:
            if not embedding_svc.is_model_loaded:
                ctx.report_progress(
                    ProgressEvent(
                        phase="embed_model",
                        completed=0,
                        total=0,
                        message="Loading ONNX embedding model...",
                    )
                )
            eff_queries = tuple(infer_query_selector(q, explicit_kinds=req.kind).effective_query for q in all_queries)
            encoded = embedding_svc.embed_queries(eff_queries)
            if encoded and any(encoded):
                q_vecs = encoded
                vec_cache = self._get_or_load_vector_matrix(repo, embedding_svc.model_name)
            else:
                use_vectors = False
                if not guard_notice and not degraded_notice:
                    degraded_notice = DEGRADED_BUSY_NOTICE

        need_doc = explicit_tier in (None, "preview", "detail")
        ranked_entries = [
            self._rank_one_query(
                req,
                raw_query=q_txt,
                q_vec=q_vec,
                use_vectors=use_vectors,
                vec_cache=vec_cache,
                repo=repo,
                lexicon=lexicon,
                space_ids=space_ids,
                effective_weights=effective_weights,
                ftypes=ftypes,
                file_filters=file_filters,
                need_docstring=need_doc,
                limit_num=limit_num,
            )
            for q_txt, q_vec in zip(all_queries, q_vecs)
        ]

        # Single-pass exact literal scan for explicit -g patterns AND single-identifier semantic queries
        auto_ident_queries = tuple(q for q in all_queries if is_single_identifier_query(q))
        all_scan_patterns = tuple(dict.fromkeys((*grep_patterns, *auto_ident_queries)))
        scan_map: dict[str, GrepQueryResult] = {}
        if all_scan_patterns:
            cand_files = collect_candidate_file_uris(
                ctx, repo, space_ids=space_ids, ftypes=ftypes, file_filters=file_filters
            )
            for gres in scan_exact_literals(ctx, cand_files, all_scan_patterns):
                scan_map[gres.pattern] = gres

        explicit_grep_results = tuple(scan_map[p] for p in grep_patterns if p in scan_map)
        total_candidate_files = sum(
            len({g.file_path for g in sel_grps} | ({h.file_path for h in scan_map[q_txt].hits} if q_txt in scan_map else set()))
            for q_txt, sel_grps, _exp in ranked_entries
        )
        eff_tier = _resolve_adaptive_tier(req, total_candidate_files, is_batch=len(all_queries) > 1)
        is_auto_preview = (explicit_tier is None) and (eff_tier == "preview")
        eff_max_snippet = min(req.max_snippet_lines, 18) if is_auto_preview else req.max_snippet_lines
        if len(all_queries) > 1:
            per_query_budget: Optional[int] = max(1200, AUTO_HARD_CHAR_BUDGET // len(all_queries))
        elif is_auto_preview:
            per_query_budget = 6000
        else:
            per_query_budget = None

        batch_out = tuple(
            self._format_ranked_query(
                ctx,
                req,
                raw_query=q_txt,
                selected_groups=sel_grps,
                expanded_terms=exp_terms,
                tier=eff_tier,
                max_snippet_lines=eff_max_snippet,
                char_budget=per_query_budget,
                exact_res=scan_map.get(q_txt),
            )
            for q_txt, sel_grps, exp_terms in ranked_entries
        )

        if synced_ast_gen is not None:
            acked = synced_ast_gen
        else:
            post_wms = repo.read_watermarks()
            acked = int(post_wms.get(WM_ACKED_AST_GEN, "0") or 0)
        if not want_vectors:
            r_mode: RetrievalMode = "lexical_bm25_only"
        elif use_vectors:
            r_mode = "hybrid_rrf"
        else:
            r_mode = "lexical_bm25_degraded"

        if not batch_out:
            return SearchOutput(
                query=raw_query,
                tier="files",
                retrieval_mode=r_mode,
                ast_generation=acked,
                total=sum(g.total_files for g in explicit_grep_results),
                results=(),
                guard_notice=guard_notice,
                degraded_notice=degraded_notice,
                grep_results=explicit_grep_results,
            )
        if len(batch_out) == 1:
            one = batch_out[0]
            return SearchOutput(
                query=one.query,
                tier=eff_tier,
                retrieval_mode=r_mode,
                ast_generation=acked,
                total=one.total,
                results=one.results,
                guard_notice=guard_notice,
                degraded_notice=degraded_notice,
                expanded_terms=one.expanded_terms,
                omitted_groups=one.omitted_groups,
                grep_results=explicit_grep_results,
            )
        return SearchOutput(
            query=raw_query,
            tier=eff_tier,
            retrieval_mode=r_mode,
            ast_generation=acked,
            total=sum(b.total for b in batch_out),
            results=(),
            guard_notice=guard_notice,
            degraded_notice=degraded_notice,
            batch_results=batch_out,
            grep_results=explicit_grep_results,
        )
