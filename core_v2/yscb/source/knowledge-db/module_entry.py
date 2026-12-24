"""Declarative Tier 1 module entry for knowledge-db 2.0 (13 CLI tasks, bg_sync, AW macro & gate)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import re
import time
from types import MappingProxyType
from typing import ClassVar, Final, Optional

from core.surface.sdk import (
    ConcurrencyMode,
    DispatchMode,
    ErrorCode,
    ExtensionPointSpec,
    Module,
    ModuleDatabase,
    ModuleEnv,
    ProgressEvent,
    SecurityTier,
    TaskContext,
    TaskRef,
    YscbError,
    on_event,
    task,
)
from yscb.ast.sdk import AST_INDEX_UPDATED_EVENT, AST_STATUS_REF, AstIndexUpdatedPayload, StatusInput

from .knowledge_db.config import KDB_EXTENSION_POINTS, KnowledgeDBConfig, LexiconContribSpec
from .knowledge_db.embedding.service import EmbeddingService
from .knowledge_db.entry_dtos import (
    AwMacroEvalRequest,
    AwMacroEvalResult,
    AwPlanGateIssue,
    AwPlanGateRequest,
    AwPlanGateResult,
    BgSyncEventBatch,
    KdbCleanInput,
    KdbCleanOutput,
    LexiconListInput,
    LexiconListOutput,
    LexiconMutateInput,
    LexiconMutationOutput,
    LexiconRemoveInput,
    ModelDownloadInput,
    ModelDownloadOutput,
    ModelStatusInput,
    ModelStatusOutput,
)
from .knowledge_db.governance.checker import run_docs_check
from .knowledge_db.governance.frontmatter import make_doc_classifier
from .knowledge_db.lexicon.engine import LexiconIndex, build_lexicon_index
from .knowledge_db.lexicon.store import (
    LEXICON_STORAGE_URI,
    ProjectLexiconRecord,
    load_project_lexicon,
    normalize_term_key,
    save_project_lexicon,
    validate_lexicon_term_allowed,
)
from .knowledge_db.retrieval.engine import HybridRetrievalEngine
from .knowledge_db.store.repository import KdbRepository
from .knowledge_db.store.schema import (
    DB_NAME,
    KDB_SCHEMA_MIGRATIONS,
    STAGE2_HEARTBEAT_TTL_MS,
    WM_ACKED_AST_GEN,
    WM_LAST_DOCS_CHECK_GEN,
    WM_LAST_DOCS_CHECK_SIG,
    WM_STAGE2_HEARTBEAT_MS,
    WM_STAGE2_PHASE,
    WM_STAGE2_STARTED_AT_MS,
    is_plans_space_id,
    space_gen_watermark_key,
)
from .knowledge_db.sync.coordinator import compute_config_hash, sync_workspace
from .knowledge_db.sync.spaces import ResolvedSpaceWeight, normalize_space_key, resolve_effective_spaces
from .sdk import (
    DocsCheckInput,
    DocsCheckOutput,
    DocsListInput,
    DocsListOutput,
    KdbIndexInput,
    KdbIndexOutput,
    KdbStatusInput,
    KdbStatusOutput,
    MeansInput,
    MeansOutput,
    RetrievalMode,
    SearchInput,
    SearchOutput,
    SpaceCorpusStats,
    VectorIndexStats,
)

_BG_SYNC_EXEC_REF: TaskRef[BgSyncEventBatch, KdbIndexOutput] = TaskRef(
    "knowledge-db.bg_sync_exec", BgSyncEventBatch, KdbIndexOutput
)


def _fold_ast_events(batch: Sequence[AstIndexUpdatedPayload]) -> BgSyncEventBatch:
    actions: list[str] = []
    updated: set[str] = set()
    deleted: set[str] = set()
    cleaned_spaces: set[str] = set()
    touched_spaces: set[str] = set()
    for ev in batch:
        actions.append(ev.action)
        updated.update(ev.updated_files)
        deleted.update(ev.deleted_files)
        cleaned_spaces.update(ev.spaces_cleaned)
        touched_spaces.update(ev.space_generations.keys())
    return BgSyncEventBatch(
        actions=tuple(actions),
        updated_files=tuple(sorted(updated)),
        deleted_files=tuple(sorted(deleted)),
        spaces_cleaned=tuple(sorted(cleaned_spaces)),
        touched_spaces=tuple(sorted(touched_spaces)),
    )


def _split_csv_terms(raw: Optional[str]) -> tuple[str, ...]:
    if not raw:
        return ()
    seen: set[str] = set()
    out: list[str] = []
    for part in raw.split(","):
        cleaned = " ".join(part.strip().split())
        nk = normalize_term_key(cleaned)
        if cleaned and nk not in seen:
            seen.add(nk)
            out.append(cleaned)
    return tuple(out)


def _extract_contributed_weights(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, float]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("space_weights"):
        return {}
    raw = view.decode_point("space_weights", dict[str, float])
    return {k: float(v) for k, v in raw.items() if isinstance(k, str)}


def _extract_contributed_doc_types(ctx: TaskContext, agg: Optional[object] = None) -> tuple[str, ...]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("doc_types"):
        return ("readme", "topic", "design_notes", "changelog", "overview")
    raw = view.decode_point("doc_types", tuple[str, ...])
    return tuple(x.strip() for x in raw if x.strip())


def _extract_contributed_lexicon(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, LexiconContribSpec]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("lexicon"):
        return {}
    return dict(view.decode_point("lexicon", dict[str, LexiconContribSpec]))


class KnowledgeDbModule(Module):
    """Declarative Tier 1 module entry for knowledge-db 2.0."""

    id: ClassVar[str] = "knowledge-db"
    aliases: ClassVar[tuple[str, ...]] = ("kdb",)
    description: ClassVar[str] = "Semantic hybrid search, domain lexicon, and header-driven doc stewardship."
    config_type: ClassVar[Optional[type[object]]] = KnowledgeDBConfig
    extension_points: ClassVar[tuple[ExtensionPointSpec[object], ...]] = KDB_EXTENSION_POINTS
    group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
        {
            "model": "Inspect or pre-download local FastEmbed ONNX embedding weights",
            "lexicon": "Manage Git-tracked project domain lexicon entries",
            "docs": "List managed/unmanaged Markdown tables and run D1-D4 link/anchor checks",
        }
    )

    def __init__(self) -> None:
        self._db: Optional[ModuleDatabase] = None
        self._repo: Optional[KdbRepository] = None
        self._retrieval = HybridRetrievalEngine()
        self._emb_cache: dict[tuple[str, int], EmbeddingService] = {}
        self._lexicon_cache: Optional[tuple[tuple[object, ...], LexiconIndex]] = None

    def on_init(self, env: ModuleEnv) -> None:
        """Open SQLite WAL index.db with KDB_SCHEMA_MIGRATIONS."""
        self._db = env.open_database(DB_NAME, migrations=KDB_SCHEMA_MIGRATIONS)
        self._repo = KdbRepository(self._db)

    def on_close(self) -> None:
        """Release cached ModuleDatabase handle cleanly on teardown."""
        if self._db is not None:
            self._db.close()
            self._db = None
            self._repo = None

    def _require_repo(self) -> KdbRepository:
        if self._repo is None:
            raise YscbError(ErrorCode.INTERNAL_ERROR, "KnowledgeDbModule database not initialized.")
        return self._repo

    def _get_embedding_service(self, ctx: TaskContext, cfg: KnowledgeDBConfig) -> EmbeddingService:
        key = (cfg.embedding_model, cfg.resolve_thread_budget())
        svc = self._emb_cache.get(key)
        if svc is None:
            svc = EmbeddingService(ctx.vfs, model_name=key[0], threads=key[1])
            self._emb_cache[key] = svc
        return svc

    def _load_merged_lexicon(self, ctx: TaskContext, agg: Optional[object] = None) -> LexiconIndex:
        contributed = _extract_contributed_lexicon(ctx, agg)
        contrib_sig = tuple(
            (k, spec.definition, spec.synonyms, spec.aliases, spec.related)
            for k, spec in sorted(contributed.items())
        )
        try:
            st = ctx.vfs.stat(LEXICON_STORAGE_URI)
            file_sig: tuple[bool, int, int] = (True, st.mtime_ns, st.size_bytes)
        except Exception:
            file_sig = (False, 0, 0)
        cache_key: tuple[object, ...] = (file_sig, contrib_sig)
        cached = self._lexicon_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1]
        project_records = load_project_lexicon(ctx.vfs)
        built = build_lexicon_index(contributed, project_records)
        self._lexicon_cache = (cache_key, built)
        return built

    @task(
        cli="search",
        name="search",
        summary="Hybrid 4-field BM25 + ONNX RRF search across opt-in spaces with 3-tier rendering.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def search(self, req: SearchInput, ctx: TaskContext) -> SearchOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        repo = self._require_repo()
        emb = self._get_embedding_service(ctx, cfg)
        agg = ctx.load_contributes()
        lex = self._load_merged_lexicon(ctx, agg)
        weights = _extract_contributed_weights(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        return self._retrieval.search(
            ctx,
            req,
            repo=repo,
            cfg=cfg,
            embedding_svc=emb,
            lexicon=lex,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
        )

    @task(
        cli="index",
        name="index",
        summary="Synchronize lexical postings, doc tables, and ONNX vectors across opt-in spaces.",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:db",
        concurrency=ConcurrencyMode.PREEMPT,
    )
    def index(self, req: KdbIndexInput, ctx: TaskContext) -> KdbIndexOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        repo = self._require_repo()
        emb = self._get_embedding_service(ctx, cfg)
        agg = ctx.load_contributes()
        weights = _extract_contributed_weights(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        target_space = None if req.all_spaces else req.space
        res = sync_workspace(
            ctx,
            repo,
            cfg,
            emb,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
            single_space=target_space,
            force=req.force,
            run_vectors=cfg.enable_vector_search and emb.has_local_model(),
            is_cold_probe=False,
            allow_foreground_yield=False,
            scan_spaces=True,
        )
        return KdbIndexOutput(
            acked_ast_generation=res.acked_ast_generation,
            updated_files=res.updated_files,
            deleted_files=res.deleted_files,
            total_symbols=res.total_symbols,
            reused_vectors=res.reused_vectors,
            computed_vectors=res.computed_vectors,
            managed_docs=res.managed_docs,
            unmanaged_docs=res.unmanaged_docs,
            elapsed_ms=res.elapsed_ms,
        )

    @task(
        cli="status",
        name="status",
        summary="Lock-free O(1) observability snapshot of watermarks, corpus stats, and vector coverage.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def status(self, req: KdbStatusInput, ctx: TaskContext) -> KdbStatusOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        repo = self._require_repo()
        emb = self._get_embedding_service(ctx, cfg)
        summary = repo.read_summary(emb.model_name)
        wms = summary.watermarks
        ast_res = ctx.call(AST_STATUS_REF, StatusInput())
        ast_gen_live = ast_res.value.ast_generation if (ast_res.ok and ast_res.value is not None) else 0
        ast_space_gens: dict[str, int] = {}
        if ast_res.ok and ast_res.value is not None:
            for ast_sp in ast_res.value.spaces:
                ast_space_gens[normalize_space_key(ast_sp.space_id)] = int(ast_sp.space_generation)
        agg = ctx.load_contributes()
        weights = _extract_contributed_weights(ctx, agg)
        target_space = None if req.all_spaces else req.space
        eff_spaces = resolve_effective_spaces(ctx, weights, single_space=target_space)
        lex = self._load_merged_lexicon(ctx, agg)

        space_counts = repo.read_all_space_counts([sp.space_id for sp in eff_spaces])
        space_stats: list[SpaceCorpusStats] = []
        for sp in eff_spaces:
            live_gen = ast_space_gens.get(sp.space_id)
            if live_gen is None:
                sp_st = ctx.spaces.status(sp.space_id)
                live_gen = int(sp_st.generation.value)
            acked_sp = int(wms.get(space_gen_watermark_key(sp.space_id), "0") or 0)
            f_cnt, s_cnt, m_cnt, u_cnt = space_counts.get(sp.space_id, (0, 0, 0, 0))
            space_stats.append(
                SpaceCorpusStats(
                    space_id=sp.space_id,
                    weight=sp.weight,
                    space_generation=live_gen,
                    acked_space_generation=acked_sp,
                    in_sync=(acked_sp == live_gen),
                    indexed_files=f_cnt,
                    symbol_count=s_cnt,
                    managed_doc_count=m_cnt,
                    unmanaged_doc_count=u_cnt,
                )
            )

        downloaded = emb.has_local_model()
        total_syms = summary.total_symbols
        emb_syms = summary.embedded_symbols
        cov_pct = (100.0 * emb_syms / total_syms) if total_syms > 0 else (100.0 if downloaded else 0.0)
        phase = wms.get(WM_STAGE2_PHASE, "idle")
        started_ms = int(wms.get(WM_STAGE2_STARTED_AT_MS, "0") or 0)
        hb_ms = int(wms.get(WM_STAGE2_HEARTBEAT_MS, "0") or 0)
        now_ms = int(time.time() * 1000)
        busy_ms = (
            max(0, now_ms - started_ms)
            if (phase == "embedding" and started_ms > 0 and hb_ms > 0 and (now_ms - hb_ms) <= STAGE2_HEARTBEAT_TTL_MS)
            else 0
        )

        if not cfg.enable_vector_search:
            r_mode: RetrievalMode = "lexical_bm25_only"
        elif downloaded and (total_syms == 0 or emb_syms >= total_syms) and busy_ms == 0:
            r_mode = "hybrid_rrf"
        else:
            r_mode = "lexical_bm25_degraded"

        return KdbStatusOutput(
            db_exists=ctx.vfs.exists(f"storage.local://@/{DB_NAME}.db"),
            retrieval_mode=r_mode,
            ast_generation=ast_gen_live,
            acked_ast_generation=int(wms.get(WM_ACKED_AST_GEN, "0") or 0),
            last_docs_check_gen=int(wms.get(WM_LAST_DOCS_CHECK_GEN, "0") or 0),
            total_symbols=total_syms,
            total_postings_terms=summary.total_postings_terms,
            lexicon_term_count=len(lex.list_entries()),
            managed_doc_count=summary.managed_doc_count,
            unmanaged_doc_count=summary.unmanaged_doc_count,
            vector=VectorIndexStats(
                enabled=cfg.enable_vector_search,
                model_name=emb.model_name,
                model_downloaded=downloaded,
                dimension=summary.embedding_dim,
                embedded_symbols=emb_syms,
                total_symbols=total_syms,
                coverage_pct=cov_pct,
                stage2_busy_elapsed_ms=busy_ms,
            ),
            spaces=tuple(space_stats),
        )

    @task(
        cli="clean",
        name="clean",
        summary="Clean index.db entirely or unlink a single space with ref-counted orphan reclamation.",
        security=SecurityTier.GATED,
        dispatch_mode=DispatchMode.COLD_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.PREEMPT,
    )
    def clean(self, req: KdbCleanInput, ctx: TaskContext) -> KdbCleanOutput:
        repo = self._require_repo()
        if req.space and not req.all_spaces:
            norm_sp = normalize_space_key(req.space)
            removed = repo.clean_space(norm_sp, space_gen_watermark_key(norm_sp))
            return KdbCleanOutput(scope=f"space:{norm_sp}", removed_count=removed)
        removed = repo.clean_all()
        return KdbCleanOutput(scope="all", removed_count=removed)

    @task(
        cli=("model", "status"),
        name="model_status",
        summary="Inspect local FastEmbed ONNX model cache readiness and embedding dimensionality.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def model_status(self, req: ModelStatusInput, ctx: TaskContext) -> ModelStatusOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        emb = self._get_embedding_service(ctx, cfg)
        probe = emb.probe_status()
        dim = probe.dimension
        if dim == 0:
            dim = self._require_repo().read_summary(emb.model_name).embedding_dim
        return ModelStatusOutput(
            model_name=probe.model_name,
            cache_uri=probe.cache_uri,
            downloaded=probe.downloaded,
            dimension=dim,
            error_message=probe.error_message,
        )

    @task(
        cli=("model", "download"),
        name="model_download",
        summary="Download configured FastEmbed ONNX embedding weights into storage.local://@/models.",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.COLD_ONLY,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def model_download(self, req: ModelDownloadInput, ctx: TaskContext) -> ModelDownloadOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        emb = self._get_embedding_service(ctx, cfg)
        ctx.report_progress(
            ProgressEvent(
                phase="model_download",
                completed=0,
                total=0,
                message=f"Downloading ONNX embedding model '{emb.model_name}'...",
            )
        )
        res = emb.download_model(force=req.force)
        ctx.report_progress(
            ProgressEvent(
                phase="model_download",
                completed=1,
                total=1,
                message="Embedding model ready",
            )
        )
        return ModelDownloadOutput(
            model_name=res.model_name,
            cache_uri=res.cache_uri,
            dimension=res.dimension,
        )

    @task(
        cli="means",
        name="means",
        summary="Look up domain term definition, bidirectional synonyms (0.6x), aliases, and related terms.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def means(self, req: MeansInput, ctx: TaskContext) -> MeansOutput:
        lex = self._load_merged_lexicon(ctx)
        exact_m, rel_m = lex.lookup_means(req.term, exact=req.exact)
        return MeansOutput(query=req.term, exact_matches=exact_m, related_matches=rel_m)

    @task(
        cli=("lexicon", "list"),
        name="lexicon_list",
        summary="List merged Contributes base and Git-tracked project domain lexicon entries.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def lexicon_list(self, req: LexiconListInput, ctx: TaskContext) -> LexiconListOutput:
        lex = self._load_merged_lexicon(ctx)
        return LexiconListOutput(entries=lex.list_entries(source=req.source, query=req.query))

    @task(
        cli=("lexicon", "add"),
        name="lexicon_add",
        summary="Add a new domain term to Git-tracked storage://knowledge-db/lexicon.json (forbids DN/DR-XX).",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:lexicon",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def lexicon_add(self, req: LexiconMutateInput, ctx: TaskContext) -> LexiconMutationOutput:
        cleaned = validate_lexicon_term_allowed(req.term)
        nk = normalize_term_key(cleaned)
        records = load_project_lexicon(ctx.vfs)
        if nk in records:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"詞條 '{cleaned}' 已存在於專案詞典，請改用 'yscb kdb lexicon set' 更新。",
            )
        records[nk] = ProjectLexiconRecord(
            term=cleaned,
            definition=req.definition.strip(),
            synonyms=_split_csv_terms(req.synonyms),
            aliases=_split_csv_terms(req.aliases),
            related=_split_csv_terms(req.related),
        )
        save_project_lexicon(ctx.vfs, records)
        self._lexicon_cache = None
        merged = self._load_merged_lexicon(ctx)
        exact_m, _ = merged.lookup_means(cleaned, exact=True)
        return LexiconMutationOutput(action="added", term=cleaned, entry=exact_m[0] if exact_m else None)


    @task(
        cli=("lexicon", "set"),
        name="lexicon_set",
        summary="Create or update a project domain term in storage://knowledge-db/lexicon.json.",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:lexicon",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def lexicon_set(self, req: LexiconMutateInput, ctx: TaskContext) -> LexiconMutationOutput:
        cleaned = validate_lexicon_term_allowed(req.term)
        nk = normalize_term_key(cleaned)
        records = load_project_lexicon(ctx.vfs)
        existed = nk in records
        prev = records.get(nk)
        records[nk] = ProjectLexiconRecord(
            term=cleaned,
            definition=req.definition.strip() if req.definition.strip() else (prev.definition if prev else ""),
            synonyms=_split_csv_terms(req.synonyms) if req.synonyms is not None else (prev.synonyms if prev else ()),
            aliases=_split_csv_terms(req.aliases) if req.aliases is not None else (prev.aliases if prev else ()),
            related=_split_csv_terms(req.related) if req.related is not None else (prev.related if prev else ()),
        )
        save_project_lexicon(ctx.vfs, records)
        self._lexicon_cache = None
        merged = self._load_merged_lexicon(ctx)
        exact_m, _ = merged.lookup_means(cleaned, exact=True)
        return LexiconMutationOutput(
            action="updated" if existed else "added",
            term=cleaned,
            entry=exact_m[0] if exact_m else None,
        )

    @task(
        cli=("lexicon", "remove"),
        name="lexicon_remove",
        summary="Remove a project-defined term from storage://knowledge-db/lexicon.json.",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:lexicon",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def lexicon_remove(self, req: LexiconRemoveInput, ctx: TaskContext) -> LexiconMutationOutput:
        nk = normalize_term_key(req.term)
        records = load_project_lexicon(ctx.vfs)
        if nk not in records:
            contributed = _extract_contributed_lexicon(ctx)
            if any(normalize_term_key(k) == nk for k in contributed):
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"詞條 '{req.term}' 僅存在於唯讀模組 Contributes 基底，無法自專案詞典移除。",
                )
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"專案詞典中找不到詞條 '{req.term}'。")
        removed_rec = records.pop(nk)
        save_project_lexicon(ctx.vfs, records)
        self._lexicon_cache = None
        return LexiconMutationOutput(action="removed", term=removed_rec.term)

    @task(
        cli=("docs", "list"),
        name="docs_list",
        summary="List managed_docs and unmanaged_docs dual-table inventory joined via M:N file_spaces.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def docs_list(self, req: DocsListInput, ctx: TaskContext) -> DocsListOutput:
        repo = self._require_repo()
        cfg = ctx.load_config(KnowledgeDBConfig)
        agg = ctx.load_contributes()
        weights = _extract_contributed_weights(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        emb = self._get_embedding_service(ctx, cfg)
        sync_res = sync_workspace(
            ctx,
            repo,
            cfg,
            emb,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
            run_vectors=False,
            scan_spaces=True,
            skip_summary=True,
        )
        sp_filter = normalize_space_key(req.space) if req.space else None
        managed, unmanaged = repo.list_docs(scope=req.scope, space_id=sp_filter, status=req.status)
        return DocsListOutput(
            ast_generation=sync_res.acked_ast_generation,
            managed=managed,
            unmanaged=unmanaged,
        )

    @task(
        cli=("docs", "check"),
        name="docs_check",
        summary="Run deterministic D1-D4 validation on managed docs and stamp last_docs_check_gen when clean.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def docs_check(self, req: DocsCheckInput, ctx: TaskContext) -> DocsCheckOutput:
        repo = self._require_repo()
        cfg = ctx.load_config(KnowledgeDBConfig)
        agg = ctx.load_contributes()
        weights = _extract_contributed_weights(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        eff_spaces = resolve_effective_spaces(ctx, weights)
        emb = self._get_embedding_service(ctx, cfg)
        sync_res = sync_workspace(
            ctx,
            repo,
            cfg,
            emb,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
            run_vectors=False,
            scan_spaces=True,
            pre_resolved_spaces=eff_spaces,
            skip_summary=True,
        )
        is_full_check = not (req.path_prefix and req.path_prefix.strip())
        report = run_docs_check(
            ctx,
            repo,
            path_prefix=req.path_prefix,
            strict=req.strict,
            stamp_watermark=False,
            trust_indexed_paths=True,
        )
        if is_full_check:
            if report.error_count == 0:
                repo.stamp_docs_check_gen(
                    report.ast_generation,
                    spaces_sig=_build_stored_non_plan_docs_sig(
                        ctx,
                        repo,
                        cfg,
                        eff_spaces,
                        doc_types,
                        pre_merkles=sync_res.space_merkles,
                    ),
                )
            else:
                repo.stamp_docs_check_gen(0)
        return report

    @task(
        name="bg_sync",
        summary="Lock-free filter for AST_INDEX_UPDATED_EVENT dispatching serialized background sync.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    @on_event(AST_INDEX_UPDATED_EVENT, background_only=True, mapper=_fold_ast_events)
    def bg_sync(self, req: BgSyncEventBatch, ctx: TaskContext) -> None:
        weights = _extract_contributed_weights(ctx)
        eff = resolve_effective_spaces(ctx, weights)
        if not eff:
            return
        tracked_keys: set[str] = set()
        for sp in eff:
            tracked_keys.add(sp.space_id)
            if "/" in sp.space_id:
                tracked_keys.add(f"/{sp.space_id.rsplit('/', 1)[-1]}")
        event_spaces: set[str] = set()
        for raw_sp in (*req.touched_spaces, *req.spaces_cleaned):
            cleaned_sp = raw_sp.strip()
            if not cleaned_sp:
                continue
            event_spaces.add(cleaned_sp)
            if "/" in cleaned_sp and not cleaned_sp.startswith("/"):
                event_spaces.add(f"/{cleaned_sp.split('/', 1)[1]}")
        full_clean = "cleaned" in req.actions and not req.spaces_cleaned
        if event_spaces and not full_clean and not (event_spaces & tracked_keys):
            return
        force_rebuild = any(act in ("cleaned", "rebuilt") for act in req.actions)
        if not force_rebuild and not req.updated_files and not req.deleted_files:
            return
        ctx.call(_BG_SYNC_EXEC_REF, req)

    @task(
        name="bg_sync_exec",
        summary="Serialized Stage 1 lexical/doc delta sync + Stage 2 micro-batched ONNX catch-up.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def bg_sync_exec(self, req: BgSyncEventBatch, ctx: TaskContext) -> KdbIndexOutput:
        cfg = ctx.load_config(KnowledgeDBConfig)
        repo = self._require_repo()
        emb = self._get_embedding_service(ctx, cfg)
        weights = _extract_contributed_weights(ctx)
        doc_types = _extract_contributed_doc_types(ctx)
        res = sync_workspace(
            ctx,
            repo,
            cfg,
            emb,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
            run_vectors=cfg.enable_vector_search and emb.has_local_model(),
            is_cold_probe=False,
            allow_foreground_yield=True,
            event_updated_files=req.updated_files,
            event_deleted_files=req.deleted_files,
            event_force_rebuild=any(act in ("cleaned", "rebuilt") for act in req.actions),
        )
        return KdbIndexOutput(
            acked_ast_generation=res.acked_ast_generation,
            updated_files=res.updated_files,
            deleted_files=res.deleted_files,
            total_symbols=res.total_symbols,
            reused_vectors=res.reused_vectors,
            computed_vectors=res.computed_vectors,
            managed_docs=res.managed_docs,
            unmanaged_docs=res.unmanaged_docs,
            elapsed_ms=res.elapsed_ms,
        )

    @task(
        name="macro_spaces_table",
        summary="Render registered knowledge-db spaces and weights table for Stage 2 skill packaging.",
        security=SecurityTier.SAFE,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def macro_spaces_table(self, req: AwMacroEvalRequest, ctx: TaskContext) -> AwMacroEvalResult:
        table_md = self._render_registered_spaces_markdown(ctx)
        return AwMacroEvalResult(values={item.call_id: table_md for item in req.items})

    @task(
        name="gate_sync_docs",
        summary="2-phase doc sync gate: pending entry briefs affected docs (NOT_STARTED), active verifies D1-D4 links.",
        security=SecurityTier.SAFE,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def gate_sync_docs(self, req: AwPlanGateRequest, ctx: TaskContext) -> AwPlanGateResult:
        self_step = next((s for s in req.ledger_steps if s.instance_id == req.instance_id), None)
        is_passed_reverify = req.prior_state == "passed" or (self_step is not None and self_step.state == "passed")
        repo = self._require_repo()
        cfg = ctx.load_config(KnowledgeDBConfig)
        weights = _extract_contributed_weights(ctx)
        doc_types = _extract_contributed_doc_types(ctx)
        effective_spaces = resolve_effective_spaces(ctx, weights)
        if is_passed_reverify:
            wms = repo.read_watermarks()
            prev_gen = int(wms.get(WM_LAST_DOCS_CHECK_GEN, "0") or 0)
            prev_sig = wms.get(WM_LAST_DOCS_CHECK_SIG, "")
            if prev_gen > 0 and prev_sig:
                live_sig = _scan_non_plan_space_sig(ctx, repo, cfg, effective_spaces, doc_types)
                if live_sig == prev_sig:
                    fast_summary = (
                        (self_step.summary if self_step is not None else "")
                        or f"已通過託管文檔連結與錨點有效性檢核 (gen={prev_gen})"
                    )
                    return AwPlanGateResult(status="PASS", summary=fast_summary)

        emb = self._get_embedding_service(ctx, cfg)
        sync_workspace(
            ctx,
            repo,
            cfg,
            emb,
            raw_space_weights=weights,
            doc_types=doc_types,
            doc_classifier=make_doc_classifier(doc_types),
            run_vectors=False,
            scan_spaces=True,
        )
        affected_docs = _find_plan_affected_managed_docs(ctx, req, repo)
        affected_hint = _format_affected_docs_hint(affected_docs)

        if not is_passed_reverify and req.prior_state == "pending":
            if affected_docs:
                shown = ", ".join(affected_docs[:12])
                extra = f" (+{len(affected_docs) - 12} more)" if len(affected_docs) > 12 else ""
                brief_msg = f"受波及託管文檔候選({len(affected_docs)}): {shown}{extra}"
                brief_fix = (
                    "請依 standards-docs 逐篇實讀並同步更新上述受波及託管文檔（含正文、欄位表、source_paths、last_updated）"
                    "與領域詞典；完成後執行 'yscb aw plan check' 檢核連結與錨點有效性並推進至下一步。"
                )
            else:
                mentioned_paths = _collect_plan_mentioned_paths(ctx, req)
                unmanaged_total, unmanaged_top = _find_relevant_unmanaged_docs(repo, mentioned_paths)
                if unmanaged_total > 0 and unmanaged_top:
                    brief_msg = (
                        f"未偵測到直接受波及之既有託管文檔；倉庫另有 {unmanaged_total} 篇未託管文檔"
                        f"（高相關候選：{', '.join(unmanaged_top)}）。"
                    )
                    brief_fix = (
                        "請核對上述既有專案文檔是否須隨本次異動同步更新，並確認是否需補錄領域詞典（lexicon）；"
                        "確認無須更新或更新完成後，執行 'yscb aw plan check' 檢核連結有效性並推進至下一步。"
                    )
                elif unmanaged_total > 0:
                    brief_msg = f"未偵測到直接受波及之既有託管文檔；倉庫另有 {unmanaged_total} 篇未託管文檔。"
                    brief_fix = (
                        "可用 'yscb kdb docs list --scope=unmanaged' 盤點既有專案文檔是否須同步更新，並確認領域詞典（lexicon）；"
                        "確認完成後執行 'yscb aw plan check' 推進至下一步。"
                    )
                else:
                    brief_msg = "未偵測到直接受波及之既有託管文檔。"
                    brief_fix = (
                        "請確認本次異動是否需新增託管文檔或補錄領域詞典（lexicon）；"
                        "確認無須更新或更新完成後，執行 'yscb aw plan check' 檢核全倉連結有效性並推進至下一步。"
                    )
            return AwPlanGateResult(
                status="NOT_STARTED",
                summary=f"等待對齊受波及託管文檔與領域詞典{affected_hint}",
                issues=(
                    AwPlanGateIssue(
                        file="docs/",
                        category="DOCS_SYNC_CHECKPOINT",
                        message=brief_msg,
                        fix_hint=brief_fix,
                        severity="INFO",
                    ),
                ),
            )

        report = run_docs_check(ctx, repo, path_prefix=None, strict=False, stamp_watermark=False)
        if report.error_count > 0:
            repo.stamp_docs_check_gen(0)
            gate_issues = tuple(
                AwPlanGateIssue(
                    file=iss.file_path,
                    line=iss.line,
                    category=iss.category.value,
                    message=iss.message,
                    fix_hint=iss.fix_hint or "請修正文檔標頭、source_paths 或相對連結後執行 'yscb aw plan check'。",
                )
                for iss in report.issues
                if iss.severity.value == "error"
            )
            return AwPlanGateResult(
                status="FAIL",
                summary=f"檢出 {report.error_count} 項託管文檔連結或錨點錯誤",
                issues=gate_issues,
            )

        repo.stamp_docs_check_gen(
            report.ast_generation,
            spaces_sig=_build_stored_non_plan_docs_sig(ctx, repo, cfg, effective_spaces, doc_types),
        )
        base_summary = (
            self_step.summary
            if is_passed_reverify and self_step is not None and self_step.summary
            else f"已通過 {report.checked_managed_count} 篇託管文檔連結與錨點有效性檢核 (gen={report.ast_generation})"
        )
        return AwPlanGateResult(status="PASS", summary=base_summary)

    def _render_registered_spaces_markdown(self, ctx: TaskContext) -> str:
        weights = _extract_contributed_weights(ctx)
        eff = resolve_effective_spaces(ctx, weights)
        if not eff:
            return (
                "| 空間代號 (`space_id`) | 檢索權重 (`weight`) | 空間定位說明 |\n"
                "| :--- | :---: | :--- |\n"
                "| *(尚未配置檢索空間)* | `-` | 請於 `config://knowledge-db/contribute.json` 宣告 `space_weights` |"
            )
        rows = [
            "| 空間代號 (`space_id`) | 檢索權重 (`weight`) | 空間定位說明 |",
            "| :--- | :---: | :--- |",
        ]
        for sp in eff:
            desc = sp.description or "已納管檢索空間"
            rows.append(f"| `{sp.space_id}` | `{sp.weight:.2f}` | {desc} |")
        return "\n".join(rows)


_PLAN_DOC_CANDIDATES: Final[tuple[str, ...]] = (
    "P01-05_auto.md",
    "P04_implementation_plan.md",
    "P02_architecture_plan.md",
    "P05_task_plan.md",
    "P06_test_plan.md",
    "revision_log.md",
)
_PLAN_AUTO_MD_RE: Final[re.Pattern[str]] = re.compile(r"^P\d{2}-\d{2}_auto\.md$")
_PLAN_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:\./|project://)?([A-Za-z0-9_][A-Za-z0-9_.-]*(?:[/\\][A-Za-z0-9_.-]+)+)(?:[/\\]|#[^\s`\"')>,]*)?"
)


def _normalize_rel_candidate(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    if cleaned.startswith("project://"):
        cleaned = cleaned[len("project://") :]
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/").rstrip(".")


def _list_plan_spec_filenames(ctx: TaskContext, base_uri: str) -> tuple[str, ...]:
    names: list[str] = list(_PLAN_DOC_CANDIDATES)
    seen = set(names)
    try:
        for ent in ctx.vfs.iter_entries(base_uri, recursive=False):
            if ent.is_dir:
                continue
            fname = str(ent.uri).replace("\\", "/").rsplit("/", 1)[-1]
            if fname and fname not in seen and _PLAN_AUTO_MD_RE.match(fname):
                seen.add(fname)
                names.append(fname)
    except Exception:
        pass
    return tuple(names)


def _collect_plan_mentioned_paths(ctx: TaskContext, req: AwPlanGateRequest) -> frozenset[str]:
    """Collect normalized project paths referenced in plan spec files under req.plan_dir."""
    plan_dir_raw = str(req.plan_dir).strip().replace("\\", "/").rstrip("/")
    if not plan_dir_raw:
        return frozenset()
    base_uri = plan_dir_raw if "://" in plan_dir_raw else f"project://{plan_dir_raw.lstrip('/')}"
    mentioned: set[str] = set()
    for fname in _list_plan_spec_filenames(ctx, base_uri):
        file_uri = f"{base_uri}/{fname}"
        try:
            if not ctx.vfs.exists(file_uri):
                continue
            text = ctx.vfs.read_bytes(file_uri).decode("utf-8", errors="replace")
        except Exception:
            continue
        for m in _PLAN_PATH_RE.finditer(text):
            norm = _normalize_rel_candidate(m.group(1))
            if norm:
                mentioned.add(norm)
    return frozenset(mentioned)


def _find_plan_affected_managed_docs(
    ctx: TaskContext,
    req: AwPlanGateRequest,
    repo: KdbRepository,
) -> tuple[str, ...]:
    """Read plan specs under req.plan_dir and match mentioned project paths to managed_docs.source_paths."""
    mentioned = _collect_plan_mentioned_paths(ctx, req)
    if not mentioned:
        return ()

    managed_rows, _ = repo.load_managed_doc_rows()
    affected: list[str] = []
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        try:
            raw_sps = json.loads(doc.source_paths_json or "[]")
        except json.JSONDecodeError:
            continue
        if not isinstance(raw_sps, list):
            continue
        matched = False
        for raw_sp in raw_sps:
            if not isinstance(raw_sp, str):
                continue
            path_part, _, _ = raw_sp.partition("#")
            sp_norm = _normalize_rel_candidate(path_part)
            if not sp_norm:
                continue
            sp_pref = f"{sp_norm}/"
            for mp in mentioned:
                if mp == sp_norm or mp.startswith(sp_pref) or sp_norm.startswith(f"{mp}/"):
                    matched = True
                    break
            if matched:
                break
        if matched:
            affected.append(doc.file_path)
    return tuple(affected)


_UNMANAGED_STOP_TOKENS: Final[frozenset[str]] = frozenset(
    {"py", "md", "ts", "js", "cs", "json", "toml", "yaml", "yml", "src", "lib", "test", "tests", "init", "main", "utils", "common", "core", "base", "index", "plans", "docs"}
)
_UNMANAGED_TOK_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+")


def _find_relevant_unmanaged_docs(
    repo: KdbRepository,
    mentioned_paths: frozenset[str],
    *,
    max_candidates: int = 6,
) -> tuple[int, tuple[str, ...]]:
    """Return (total_non_plan_unmanaged_docs, top_keyword_matched_doc_paths)."""
    _managed, unmanaged = repo.list_docs(scope="unmanaged")
    pool = [
        u
        for u in unmanaged
        if not u.file_path.startswith("plans/") and u.file_path not in ("AGENTS.md", "CLAUDE.md")
    ]
    if not pool:
        return (0, ())
    query_tokens: set[str] = set()
    for mp in mentioned_paths:
        if mp.startswith("plans/"):
            continue
        for tok in _UNMANAGED_TOK_RE.findall(mp.lower()):
            if len(tok) >= 3 and tok not in _UNMANAGED_STOP_TOKENS:
                query_tokens.add(tok)
    if not query_tokens:
        return (len(pool), ())
    scored: list[tuple[int, str]] = []
    for u in pool:
        hay = f"{u.file_path} {u.title}".lower()
        hay_toks = set(_UNMANAGED_TOK_RE.findall(hay))
        overlap = len(query_tokens & hay_toks)
        if overlap > 0:
            scored.append((overlap, u.file_path))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return (len(pool), tuple(fp for _sc, fp in scored[:max_candidates]))


def _format_affected_docs_hint(affected: Sequence[str], *, cap: int = 6) -> str:
    if not affected:
        return ""
    shown = ", ".join(affected[:cap])
    ellipsis = ", ..." if len(affected) > cap else ""
    return f"; 受波及託管文檔候選({len(affected)}): {shown}{ellipsis}"


def _build_stored_non_plan_docs_sig(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    effective_spaces: Sequence[ResolvedSpaceWeight],
    doc_types: Sequence[str],
    *,
    pre_merkles: Optional[Mapping[str, str]] = None,
) -> str:
    """Build deterministic config + non-pure-plans (space_gen, merkle_root) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = compute_config_hash(cfg, effective_spaces, doc_types)
    wms = repo.read_watermarks()
    parts: list[str] = []
    for sp in effective_spaces:
        if is_plans_space_id(sp.space_id) and sp.space_id not in managed_doc_spaces:
            continue
        s_gen = int(wms.get(space_gen_watermark_key(sp.space_id), "0") or 0)
        if pre_merkles is not None and sp.space_id in pre_merkles:
            merkle = pre_merkles[sp.space_id]
        else:
            merkle = ""
            try:
                merkle = str(ctx.spaces.status(sp.space_id).merkle_root or "")
            except YscbError as exc:
                if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                    raise
        parts.append(f"{sp.space_id}={s_gen}:{merkle}")
    return f"{cfg_hash}|{';'.join(sorted(parts))}"


def _scan_non_plan_space_sig(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    effective_spaces: Sequence[ResolvedSpaceWeight],
    doc_types: Sequence[str],
) -> str:
    """Scan non-pure-plans effective spaces and return deterministic config + live (gen, merkle) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = compute_config_hash(cfg, effective_spaces, doc_types)
    parts: list[str] = []
    for sp in effective_spaces:
        if is_plans_space_id(sp.space_id) and sp.space_id not in managed_doc_spaces:
            continue
        s_gen = 0
        merkle = ""
        try:
            scan_batches = ctx.spaces.scan(sp.space_id)
            matched = next((b for b in scan_batches if str(b.space_id) == sp.space_id), None)
            if matched is not None:
                s_gen = int(matched.to_gen.value)
                merkle = str(matched.merkle_root or "")
            elif scan_batches:
                s_gen = int(scan_batches[0].to_gen.value)
                merkle = str(scan_batches[0].merkle_root or "")
            else:
                st = ctx.spaces.status(sp.space_id)
                s_gen = int(st.generation.value)
                merkle = str(st.merkle_root or "")
        except YscbError as exc:
            if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                raise
        parts.append(f"{sp.space_id}={s_gen}:{merkle}")
    return f"{cfg_hash}|{';'.join(sorted(parts))}"
