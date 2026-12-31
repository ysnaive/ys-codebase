"""Declarative Tier 0 module entry for knowledge-db 2.0 (pure doc governance & domain lexicon)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import ClassVar, Optional

from core.surface.sdk import (
    ConcurrencyMode,
    DispatchMode,
    ErrorCode,
    ExtensionPointSpec,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    Module,
    ModuleDatabase,
    ModuleEnv,
    ProgressEvent,
    SecurityTier,
    SpaceId,
    TaskContext,
    YscbError,
    on_event,
    task,
)
from yscb.ast.sdk import AST_INDEX_UPDATED_EVENT, AST_STATUS_REF, StatusInput
from yscb.knowledge_db.sdk import (
    DocsCheckInput,
    DocsCheckOutput,
    DocsListInput,
    DocsListOutput,
    KdbStatusInput,
    KdbStatusOutput,
    MeansInput,
    MeansOutput,
    SpaceCorpusStats,
)

from knowledge_db._prof import prof_scope
from knowledge_db.config import KDB_EXTENSION_POINTS, KnowledgeDBConfig
from knowledge_db.entry_dtos import (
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
)
from knowledge_db.governance.checker import run_docs_check_with_probes
from knowledge_db.governance.frontmatter import make_doc_classifier
from knowledge_db.governance.gate import execute_gate_sync_docs
from knowledge_db.governance.hooks import (
    build_stored_non_plan_docs_sig,
    extract_contributed_checkers,
    extract_contributed_doc_types,
    extract_contributed_spaces,
    run_enabled_checkers_and_merge,
)
from knowledge_db.governance.probe_cache import DocsCheckCacheEntry, revalidate_docs_check_cache_entry
from knowledge_db.lexicon.engine import LexiconIndex
from knowledge_db.lexicon.mutations import (
    LexiconCacheEntry,
    execute_lexicon_add,
    execute_lexicon_remove,
    execute_lexicon_set,
    execute_means,
    load_merged_lexicon_cached,
)
from knowledge_db.store.repository import KdbRepository
from knowledge_db.store.schema import (
    DB_NAME,
    KDB_SCHEMA_MIGRATIONS,
    WM_ACKED_AST_GEN,
    WM_LAST_DOCS_CHECK_GEN,
    space_gen_watermark_key,
)
from knowledge_db.sync.bg_sync import dispatch_bg_sync, execute_bg_sync, fold_ast_events
from knowledge_db.sync.coordinator import sync_docs_workspace
from knowledge_db.sync.spaces import normalize_space_key, resolve_effective_spaces


class KnowledgeDbModule(Module):
    """Declarative Tier 0 module entry for knowledge-db 2.0 (doc governance & domain lexicon)."""

    id: ClassVar[str] = "knowledge-db"
    aliases: ClassVar[tuple[str, ...]] = ("kdb",)
    description: ClassVar[str] = "Header-driven Markdown documentation governance and domain lexicon."
    config_type: ClassVar[Optional[type[object]]] = KnowledgeDBConfig
    extension_points: ClassVar[tuple[ExtensionPointSpec[object], ...]] = KDB_EXTENSION_POINTS
    group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
        {
            "lexicon": "Manage Git-tracked project domain lexicon entries",
            "docs": "List managed/unmanaged Markdown tables and run D1-D4 link/anchor checks",
        }
    )

    def __init__(self) -> None:
        self._db: Optional[ModuleDatabase] = None
        self._repo: Optional[KdbRepository] = None
        self._lexicon_cache: Optional[LexiconCacheEntry] = None
        self._docs_check_cache: dict[tuple[object, ...], DocsCheckCacheEntry] = {}

    def on_init(self, env: ModuleEnv) -> None:
        """Open SQLite WAL index.db with KDB_SCHEMA_MIGRATIONS."""
        self._db = env.open_database(DB_NAME, migrations=KDB_SCHEMA_MIGRATIONS)
        self._repo = KdbRepository(self._db)

    def on_close(self) -> None:
        """Release cached ModuleDatabase handle cleanly on teardown."""
        self._docs_check_cache.clear()
        self._lexicon_cache = None
        if self._db is not None:
            self._db.close()
            self._db = None
            self._repo = None

    def _require_repo(self) -> KdbRepository:
        if self._repo is None:
            raise YscbError(ErrorCode.MODULE_DEGRADED, "KnowledgeDbModule database not initialized.")
        return self._repo

    def _load_merged_lexicon(self, ctx: TaskContext, agg: Optional[object] = None) -> LexiconIndex:
        built, entry = load_merged_lexicon_cached(ctx, self._lexicon_cache, agg)
        self._lexicon_cache = entry
        return built

    @task(
        cli="status",
        name="status",
        summary="Lock-free O(1) observability snapshot of doc governance watermarks and lexicon stats.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def status(self, req: KdbStatusInput, ctx: TaskContext) -> KdbStatusOutput:
        """Return lock-free O(1) doc governance watermarks, per-space counts, and lexicon totals."""
        repo = self._require_repo()
        summary = repo.read_summary()
        wms = summary.watermarks
        ast_res = ctx.call(AST_STATUS_REF, StatusInput())
        ast_gen_live = ast_res.value.ast_generation if (ast_res.ok and ast_res.value is not None) else 0
        ast_space_gens: dict[str, int] = {}
        if ast_res.ok and ast_res.value is not None:
            for ast_sp in ast_res.value.spaces:
                try:
                    norm_ast_sp = normalize_space_key(ast_sp.space_id)
                except ValueError:
                    continue
                if norm_ast_sp:
                    ast_space_gens[norm_ast_sp] = int(ast_sp.space_generation)
        agg = ctx.load_contributes()
        raw_spaces = extract_contributed_spaces(ctx, agg)
        target_space = None if req.all_spaces else req.space
        eff_spaces = resolve_effective_spaces(ctx, raw_spaces, single_space=target_space)
        live_owners_by_union: dict[str, list[str]] = {}
        for spec in ctx.spaces.list_spaces():
            union_k = f"/{spec.space_id.name}"
            live_owners_by_union.setdefault(union_k, []).append(str(spec.space_id))
        lex = self._load_merged_lexicon(ctx, agg)

        space_counts = repo.read_all_space_counts([sp.space_id for sp in eff_spaces])
        ast_has_spaces = bool(ast_space_gens)
        space_stats: list[SpaceCorpusStats] = []
        unwatched_spaces: list[str] = []
        need_status_sids: list[str] = []
        for sp in eff_spaces:
            try:
                SpaceId.parse(sp.space_id)
            except ValueError:
                continue
            if sp.space_id not in ast_space_gens:
                need_status_sids.append(sp.space_id)
        prefetched_gens: dict[str, int] = {}
        if len(need_status_sids) >= 2:
            try:
                for sid, sp_st in zip(need_status_sids, ctx.spaces.status_many(need_status_sids)):
                    prefetched_gens[sid] = int(sp_st.generation.value)
            except YscbError as exc:
                if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                    raise

        for sp in eff_spaces:
            try:
                parsed_sp = SpaceId.parse(sp.space_id)
            except ValueError:
                continue
            if not parsed_sp.is_synthetic:
                union_key = f"/{parsed_sp.name}"
                ast_covered = (sp.space_id in ast_space_gens) or (union_key in ast_space_gens)
            else:
                owners = live_owners_by_union.get(sp.space_id, ())
                ast_covered = (sp.space_id in ast_space_gens) or (
                    bool(owners) and all(ow in ast_space_gens for ow in owners)
                )
            if ast_has_spaces and not ast_covered:
                unwatched_spaces.append(sp.space_id)
            live_gen = ast_space_gens.get(sp.space_id)
            if live_gen is None:
                live_gen = prefetched_gens.get(sp.space_id)
            if live_gen is None:
                try:
                    sp_st = ctx.spaces.status(sp.space_id)
                    live_gen = int(sp_st.generation.value)
                except YscbError as exc:
                    if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        continue
                    raise
            acked_sp = int(wms.get(space_gen_watermark_key(sp.space_id), "0") or 0)
            f_cnt, m_cnt, u_cnt = space_counts.get(sp.space_id, (0, 0, 0))
            space_stats.append(
                SpaceCorpusStats(
                    space_id=sp.space_id,
                    space_generation=live_gen,
                    acked_space_generation=acked_sp,
                    in_sync=(acked_sp == live_gen),
                    indexed_files=f_cnt,
                    managed_doc_count=m_cnt,
                    unmanaged_doc_count=u_cnt,
                )
            )

        return KdbStatusOutput(
            db_exists=ctx.vfs.exists(f"storage.local://@/{DB_NAME}.db"),
            ast_generation=ast_gen_live,
            acked_ast_generation=int(wms.get(WM_ACKED_AST_GEN, "0") or 0),
            last_docs_check_gen=int(wms.get(WM_LAST_DOCS_CHECK_GEN, "0") or 0),
            lexicon_term_count=len(lex.list_entries()),
            managed_doc_count=summary.managed_doc_count,
            unmanaged_doc_count=summary.unmanaged_doc_count,
            spaces=tuple(space_stats),
            unwatched_spaces=tuple(unwatched_spaces),
        )

    @task(
        cli=None,
        name="health_check",
        summary="Read-only check of knowledge-db index state, doc space watermarks, and AST coverage.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        """Pure read-only health probe for core doctor (never creates index.db when absent)."""
        _ = req
        if not ctx.vfs.exists(f"storage.local://@/{DB_NAME}.db"):
            msg = "knowledge-db index DB has not been initialized yet."
            return HealthCheckResult(
                status="warn",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="kdb.db_missing",
                        severity="warn",
                        message=msg,
                        remediation_cmd="python yscb.py kdb docs check",
                    ),
                ),
            )
        st = self.status(KdbStatusInput(all_spaces=True), ctx)
        items: list[HealthCheckItem] = []
        stale_spaces = [sp.space_id for sp in st.spaces if not sp.in_sync]
        if stale_spaces:
            items.append(
                HealthCheckItem(
                    code="kdb.spaces_stale",
                    severity="warn",
                    message=f"Doc space(s) out of sync: {', '.join(stale_spaces)}.",
                    remediation_cmd="python yscb.py kdb docs check",
                )
            )
        if st.unwatched_spaces:
            items.append(
                HealthCheckItem(
                    code="kdb.unwatched_doc_spaces",
                    severity="warn",
                    message=(
                        f"Doc space(s) not indexed by ast (bg_sync inactive): {', '.join(st.unwatched_spaces)}."
                    ),
                    remediation_cmd="python yscb.py kdb status",
                )
            )
        if st.managed_doc_count > 0 and st.last_docs_check_gen == 0:
            items.append(
                HealthCheckItem(
                    code="kdb.docs_never_checked",
                    severity="warn",
                    message=f"{st.managed_doc_count} managed doc(s) have no clean docs check watermark yet.",
                    remediation_cmd="python yscb.py kdb docs check",
                )
            )
        if items:
            return HealthCheckResult(
                status="warn",
                summary=f"{len(items)} knowledge-db health warning(s)",
                items=tuple(items),
            )
        msg = (
            f"Docs synced (managed={st.managed_doc_count}, unmanaged={st.unmanaged_doc_count}, "
            f"checked_gen={st.last_docs_check_gen})."
        )
        return HealthCheckResult(
            status="ok",
            summary=msg,
            items=(HealthCheckItem(code="kdb.ok", severity="ok", message=msg),),
        )

    @task(
        cli="clean",
        name="clean",
        summary="Clean index.db entirely or unlink a single doc space.",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.COLD_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.PREEMPT,
    )
    def clean(self, req: KdbCleanInput, ctx: TaskContext) -> KdbCleanOutput:
        """Clean a single doc space (with ref-counted row pruning) or truncate the entire index.db."""
        _ = ctx
        self._docs_check_cache.clear()
        repo = self._require_repo()
        if req.space and not req.all_spaces:
            norm_sp = normalize_space_key(req.space)
            removed = repo.clean_space(norm_sp, space_gen_watermark_key(norm_sp))
            return KdbCleanOutput(scope=f"space:{norm_sp}", removed_count=removed)
        removed = repo.clean_all()
        return KdbCleanOutput(scope="all", removed_count=removed)

    @task(
        cli="means",
        name="means",
        summary="Look up one or more domain term definitions, bidirectional synonyms, aliases, and related terms.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def means(self, req: MeansInput, ctx: TaskContext) -> MeansOutput:
        """Look up one or more domain terms; returns exit 0 even on unmatched terms for safe CLI chaining."""
        lex = self._load_merged_lexicon(ctx)
        return execute_means(req, lex)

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
        """List merged Contributes and project lexicon entries with optional source or substring filters."""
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
        """Add a new project lexicon term to storage://knowledge-db/lexicon.json; fails if duplicate or disallowed ID."""
        out, cache_entry = execute_lexicon_add(req, ctx)
        self._lexicon_cache = cache_entry
        return out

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
        """Create or merge-update a project lexicon term in storage://knowledge-db/lexicon.json."""
        out, cache_entry = execute_lexicon_set(req, ctx)
        self._lexicon_cache = cache_entry
        return out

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
        """Remove a project-authored term from storage://knowledge-db/lexicon.json (read-only Contributes terms rejected)."""
        out = execute_lexicon_remove(req, ctx)
        self._lexicon_cache = None
        return out

    @task(
        cli=("docs", "list"),
        name="docs_list",
        summary="List managed_docs and unmanaged_docs dual-table inventory joined via M:N file_spaces.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def docs_list(self, req: DocsListInput, ctx: TaskContext) -> DocsListOutput:
        """Sync doc tables and return managed/unmanaged dual-table inventory with optional filters."""
        repo = self._require_repo()
        agg = ctx.load_contributes()
        raw_spaces = extract_contributed_spaces(ctx, agg)
        sync_res = sync_docs_workspace(
            ctx,
            repo,
            raw_spaces=raw_spaces,
            doc_classifier=make_doc_classifier(),
            scan_spaces=True,
            sync_ast=False,
        )
        sp_filter = normalize_space_key(req.space) if req.space else None
        clean_prefixes = tuple(p.strip() for p in req.path_prefixes if p and p.strip())
        managed, unmanaged = repo.list_docs(
            scope=req.scope,
            space_id=sp_filter,
            status=req.status,
            path_prefixes=clean_prefixes,
        )
        return DocsListOutput(
            ast_generation=sync_res.acked_ast_generation,
            managed=managed,
            unmanaged=unmanaged,
            filtered_prefixes=clean_prefixes,
            full=req.full,
        )

    @task(
        cli=("docs", "check"),
        name="docs_check",
        summary="Run deterministic D1-D4 validation on managed docs and stamp last_docs_check_gen when clean.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def docs_check(self, req: DocsCheckInput, ctx: TaskContext) -> DocsCheckOutput:
        """Sync AST and doc tables, run D1-D4 static validation, and stamp watermarks on clean full runs."""
        repo = self._require_repo()
        cfg = ctx.load_config(KnowledgeDBConfig)
        agg = ctx.load_contributes()
        raw_spaces = extract_contributed_spaces(ctx, agg)
        doc_types = extract_contributed_doc_types(ctx, agg)
        checkers = extract_contributed_checkers(ctx, agg)
        eff_spaces = resolve_effective_spaces(ctx, raw_spaces)
        sync_res = sync_docs_workspace(
            ctx,
            repo,
            raw_spaces=raw_spaces,
            doc_classifier=make_doc_classifier(),
            scan_spaces=True,
            sync_ast=True,
            pre_resolved_spaces=eff_spaces,
        )
        clean_prefixes = tuple(p.strip() for p in req.path_prefixes if p and p.strip())
        is_full_check = not clean_prefixes
        kdb_db_gen = repo.read_committed_gen()
        space_ids = tuple(sp.space_id for sp in eff_spaces)
        space_merkles = tuple(sorted(sync_res.space_merkles.items()))
        cache_key: tuple[object, ...] = (clean_prefixes, req.strict, cfg.max_rendered_issues)
        cached_entry = self._docs_check_cache.get(cache_key)
        cache_hit = False
        if cached_entry is not None:
            with prof_scope(ctx, "Kdb/DocsCheckCacheProbe"):
                cache_hit = revalidate_docs_check_cache_entry(
                    ctx.vfs,
                    cached_entry,
                    ast_gen=sync_res.acked_ast_generation,
                    kdb_db_gen=kdb_db_gen,
                    ast_sync_ok=sync_res.ast_sync_ok,
                    ast_relink_mode=sync_res.ast_relink_mode,
                    ast_total_symbols=sync_res.ast_total_symbols,
                    ast_total_edges=sync_res.ast_total_edges,
                    space_ids=space_ids,
                    space_merkles=space_merkles,
                )
        if cached_entry is not None and cache_hit:
            total_docs = cached_entry.report.checked_managed_count
            ctx.report_progress(
                ProgressEvent(phase="docs_check", completed=0, total=total_docs, message=f"Checked 0/{total_docs} managed docs")
            )
            ctx.report_progress(
                ProgressEvent(phase="docs_check", completed=total_docs, total=total_docs, message=f"Checked {total_docs}/{total_docs} managed docs")
            )
            report = cached_entry.report
        else:
            covered_space_files = _collect_covered_space_files(ctx, sync_res.ast_sync_ok, sync_res.space_merkles)
            report, new_entry = run_docs_check_with_probes(
                ctx,
                repo,
                path_prefixes=clean_prefixes,
                strict=req.strict,
                stamp_watermark=False,
                trust_indexed_paths=True,
                max_rendered_issues=cfg.max_rendered_issues,
                kdb_db_gen=kdb_db_gen,
                ast_sync_ok=sync_res.ast_sync_ok,
                ast_total_symbols=sync_res.ast_total_symbols,
                ast_total_edges=sync_res.ast_total_edges,
                space_ids=space_ids,
                space_merkles=space_merkles,
                covered_space_files=covered_space_files,
            )
            if new_entry is not None:
                if len(self._docs_check_cache) >= 4 and cache_key not in self._docs_check_cache:
                    self._docs_check_cache.pop(next(iter(self._docs_check_cache)))
                self._docs_check_cache[cache_key] = new_entry
            else:
                self._docs_check_cache.pop(cache_key, None)
        with prof_scope(ctx, "Kdb/RunCheckers"):
            report = run_enabled_checkers_and_merge(
                ctx,
                repo,
                cfg,
                report,
                checkers=checkers,
                doc_types=doc_types,
                path_prefixes=clean_prefixes,
                strict=req.strict,
            )
        if is_full_check:
            with prof_scope(ctx, "Kdb/StampWatermark"):
                if report.error_count == 0 and sync_res.ast_sync_ok:
                    docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""
                    repo.stamp_docs_check_gen(
                        report.ast_generation,
                        spaces_sig=build_stored_non_plan_docs_sig(
                            ctx,
                            repo,
                            eff_spaces,
                            doc_types,
                            checkers,
                            docs_root=docs_root,
                            pre_merkles=sync_res.space_merkles,
                        ),
                    )
                    report = replace(report, watermark_stamped=True)
                elif report.error_count > 0:
                    repo.stamp_docs_check_gen(0)
        if sync_res.ast_sync_warning:
            report = replace(report, warnings=(*report.warnings, sync_res.ast_sync_warning))
        return report

    @task(
        name="bg_sync",
        summary="Lock-free filter for AST_INDEX_UPDATED_EVENT dispatching serialized doc sync.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    @on_event(AST_INDEX_UPDATED_EVENT, background_only=True, mapper=fold_ast_events)
    def bg_sync(self, req: BgSyncEventBatch, ctx: TaskContext) -> None:
        """Lock-free AST_INDEX_UPDATED_EVENT filter that dispatches serialized doc sync only on tracked doc changes."""
        dispatch_bg_sync(req, ctx)

    @task(
        name="bg_sync_exec",
        summary="Serialized Markdown doc-table delta sync worker.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def bg_sync_exec(self, req: BgSyncEventBatch, ctx: TaskContext) -> KdbCleanOutput:
        """Execute serialized incremental Markdown doc-table sync under kdb:db lock in daemon mode."""
        return execute_bg_sync(req, ctx, self._require_repo())

    @task(
        name="gate_sync_docs",
        summary="2-phase doc sync gate: pending entry briefs affected docs (NOT_STARTED), active verifies D1-D4 links.",
        security=SecurityTier.SAFE,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def gate_sync_docs(self, req: AwPlanGateRequest, ctx: TaskContext) -> AwPlanGateResult:
        """Run 2-phase kdb.sync-docs gate with non-plans signature fast-pass on already-passed steps."""
        return execute_gate_sync_docs(req, ctx, self._require_repo(), self._docs_check_cache)


def _collect_covered_space_files(
    ctx: TaskContext,
    ast_sync_ok: bool,
    space_merkles: Mapping[str, str],
) -> dict[str, tuple[int, int]]:
    covered: dict[str, tuple[int, int]] = {}
    if not ast_sync_ok or not space_merkles:
        return covered
    proj_root_hp = ctx.vfs.try_get_physical_path("project://")
    if proj_root_hp is None:
        return covered
    proj_prefix = str(proj_root_hp).replace("\\", "/").rstrip("/") + "/"
    proj_prefix_len = len(proj_prefix)
    active_sids = [sp_id for sp_id, merkle in space_merkles.items() if merkle]
    if not active_sids:
        return covered
    entry_groups: list[Sequence[object]] = []
    if len(active_sids) >= 2:
        try:
            entry_groups = list(ctx.spaces.list_files_many(active_sids, include_hashes=False))
        except YscbError:
            entry_groups = []
    if not entry_groups:
        for sp_id in active_sids:
            try:
                entry_groups.append(ctx.spaces.list_files(sp_id, include_hashes=False))
            except YscbError:
                continue
    for sp_entries in entry_groups:
        for sp_ent in sp_entries:
            abs_posix = str(sp_ent.abs_path).replace("\\", "/")
            if abs_posix.startswith(proj_prefix):
                rel_from_proj = abs_posix[proj_prefix_len:]
                if rel_from_proj:
                    covered[f"project://{rel_from_proj}"] = (
                        int(sp_ent.mtime_ns),
                        int(sp_ent.size_bytes),
                    )
    return covered
