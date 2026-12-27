"""Declarative Tier 0 module entry for knowledge-db 2.0 (pure doc governance & domain lexicon)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
import hashlib
import json
import re
from types import MappingProxyType
from typing import ClassVar, Final, Optional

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
    TaskContext,
    TaskRef,
    YscbError,
    on_event,
    task,
)
from yscb.ast.sdk import AST_INDEX_UPDATED_EVENT, AST_STATUS_REF, AstIndexUpdatedPayload, StatusInput

from .knowledge_db._prof import prof_scope
from .knowledge_db.config import DocCheckerSpec, KDB_EXTENSION_POINTS, KnowledgeDBConfig, LexiconContribSpec
from .knowledge_db.entry_dtos import (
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
)
from .knowledge_db.governance.checker import (
    DocsCheckCacheEntry,
    revalidate_docs_check_cache_entry,
    run_docs_check,
    run_docs_check_with_probes,
)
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
from .knowledge_db.store.repository import KdbRepository
from .knowledge_db.store.schema import (
    DB_NAME,
    KDB_SCHEMA_MIGRATIONS,
    WM_ACKED_AST_GEN,
    WM_LAST_DOCS_CHECK_GEN,
    WM_LAST_DOCS_CHECK_SIG,
    is_plans_space_id,
    space_gen_watermark_key,
)
from .knowledge_db.sync.coordinator import sync_docs_workspace
from .knowledge_db.sync.spaces import ResolvedDocSpace, normalize_space_key, resolve_effective_spaces
from .sdk import (
    DocCheckCategory,
    DocCheckHookRequest,
    DocCheckHookResult,
    DocIssueSeverity,
    DocsCheckInput,
    DocsCheckOutput,
    DocsListInput,
    DocsListOutput,
    DocValidationIssue,
    KdbStatusInput,
    KdbStatusOutput,
    MeansInput,
    MeansOutput,
    SpaceCorpusStats,
)

_BG_SYNC_EXEC_REF: TaskRef[BgSyncEventBatch, KdbCleanOutput] = TaskRef(
    "knowledge-db.bg_sync_exec", BgSyncEventBatch, KdbCleanOutput
)


def _fold_ast_events(batch: Sequence[AstIndexUpdatedPayload]) -> BgSyncEventBatch:
    actions: list[str] = []
    updated: set[str] = set()
    deleted: set[str] = set()
    cleaned_spaces: set[str] = set()
    touched_spaces: set[str] = set()
    for ev in batch:
        actions.append(ev.action)
        updated.update(f for f in ev.updated_files if f.lower().endswith((".md", ".markdown")))
        deleted.update(f for f in ev.deleted_files if f.lower().endswith((".md", ".markdown")))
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


def _extract_contributed_spaces(ctx: TaskContext, agg: Optional[object] = None) -> tuple[str, ...]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("spaces"):
        return ()
    raw = view.decode_point("spaces", tuple[str, ...])
    return tuple(x.strip() for x in raw if isinstance(x, str) and x.strip())


def _extract_contributed_doc_types(ctx: TaskContext, agg: Optional[object] = None) -> tuple[str, ...]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("doc_types"):
        return ()
    raw = view.decode_point("doc_types", tuple[str, ...])
    return tuple(dict.fromkeys(x.strip() for x in raw if isinstance(x, str) and x.strip()))


def _extract_contributed_checkers(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, DocCheckerSpec]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("checkers"):
        return {}
    return dict(view.decode_point("checkers", dict[str, DocCheckerSpec]))


def _compute_docs_check_policy_hash(
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    docs_root: str = "",
) -> str:
    """Compute deterministic fingerprint covering spaces, docs_root, registered doc_types, and enabled checkers."""
    payload = {
        "spaces": [sp.space_id for sp in effective_spaces],
        "docs_root": docs_root,
        "doc_types": sorted({d.strip() for d in doc_types if d.strip()}),
        "checkers": [
            (cid, spec.task.value if spec.task is not None else "", True)
            for cid, spec in sorted(checkers.items())
            if spec.enabled
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=8).hexdigest()


def _run_enabled_checkers_and_merge(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    base_report: DocsCheckOutput,
    *,
    checkers: Mapping[str, DocCheckerSpec],
    doc_types: Sequence[str],
    path_prefixes: tuple[str, ...],
    strict: bool,
) -> DocsCheckOutput:
    """Dispatch enabled contributes.knowledge-db.checkers hooks over full corpus and merge issues."""
    enabled_items = [(cid, spec) for cid, spec in sorted(checkers.items()) if spec.enabled]
    if not enabled_items:
        return base_report

    all_managed, all_unmanaged = repo.list_docs(scope="all", path_prefixes=())
    docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""
    hook_req = DocCheckHookRequest(
        managed_docs=all_managed,
        unmanaged_docs=all_unmanaged,
        path_prefixes=path_prefixes,
        strict=strict,
        registered_doc_types=tuple(doc_types),
        docs_root=docs_root,
    )
    extra_issues: list[DocValidationIssue] = []
    for checker_id, spec in enabled_items:
        if spec.task is None:
            extra_issues.append(
                DocValidationIssue(
                    file_path=docs_root or ".",
                    line=1,
                    category=DocCheckCategory.CUSTOM_RULE,
                    severity=DocIssueSeverity.ERROR,
                    message=f"啟用中的文檔檢測器 '{checker_id}' 缺少必要欄位 'task'。",
                    fix_hint=(
                        f"請於 contributes/knowledge-db.json 或 config://knowledge-db/contribute.json "
                        f"為 checkers.{checker_id} 補齊有效 task，或設 enabled=false 停用。"
                    ),
                    rule_id=f"checker_error:{checker_id}",
                )
            )
            continue
        task_ref: TaskRef[DocCheckHookRequest, DocCheckHookResult] = TaskRef(
            spec.task.value, DocCheckHookRequest, DocCheckHookResult
        )
        try:
            outcome = ctx.call(task_ref, hook_req)
        except YscbError as exc:
            err_msg = exc.detail.message or str(exc)
            extra_issues.append(
                DocValidationIssue(
                    file_path=docs_root or ".",
                    line=1,
                    category=DocCheckCategory.CUSTOM_RULE,
                    severity=DocIssueSeverity.ERROR,
                    message=f"文檔檢測器 '{checker_id}' ({spec.task.value}) 執行失敗：{err_msg}",
                    fix_hint=(
                        f"請確認檢測器 '{spec.task.value}' 已安裝且符合 DocCheckHookRequest -> DocCheckHookResult 契約，"
                        f"或於 config://knowledge-db/contribute.json 將 checkers.{checker_id}.enabled 設為 false。"
                    ),
                    rule_id=f"checker_error:{checker_id}",
                )
            )
            continue
        if not outcome.ok or outcome.value is None:
            err_msg = outcome.error.message if outcome.error is not None else "unknown error"
            extra_issues.append(
                DocValidationIssue(
                    file_path=docs_root or ".",
                    line=1,
                    category=DocCheckCategory.CUSTOM_RULE,
                    severity=DocIssueSeverity.ERROR,
                    message=f"文檔檢測器 '{checker_id}' ({spec.task.value}) 執行失敗：{err_msg}",
                    fix_hint=(
                        f"請確認檢測器 '{spec.task.value}' 已安裝且符合 DocCheckHookRequest -> DocCheckHookResult 契約，"
                        f"或於 config://knowledge-db/contribute.json 將 checkers.{checker_id}.enabled 設為 false。"
                    ),
                    rule_id=f"checker_error:{checker_id}",
                )
            )
            continue
        for iss in outcome.value.issues:
            if strict and iss.severity == DocIssueSeverity.WARN:
                iss = replace(iss, severity=DocIssueSeverity.ERROR)
            extra_issues.append(iss)

    if not extra_issues:
        return base_report
    merged_issues = (*base_report.issues, *extra_issues)
    err_cnt = sum(1 for i in merged_issues if i.severity == DocIssueSeverity.ERROR)
    warn_cnt = sum(1 for i in merged_issues if i.severity == DocIssueSeverity.WARN)
    return replace(
        base_report,
        issues=merged_issues,
        error_count=err_cnt,
        warn_count=warn_cnt,
    )


def _extract_contributed_lexicon(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, LexiconContribSpec]:
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("lexicon"):
        return {}
    return dict(view.decode_point("lexicon", dict[str, LexiconContribSpec]))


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
        self._lexicon_cache: Optional[tuple[tuple[object, ...], LexiconIndex]] = None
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
            raise YscbError(ErrorCode.INTERNAL_ERROR, "KnowledgeDbModule database not initialized.")
        return self._repo

    def _load_merged_lexicon(self, ctx: TaskContext, agg: Optional[object] = None) -> LexiconIndex:
        contributed = _extract_contributed_lexicon(ctx, agg)
        contrib_sig = tuple(
            (k, spec.definition, spec.synonyms, spec.aliases, spec.related)
            for k, spec in sorted(contributed.items())
        )
        try:
            st = ctx.vfs.stat(LEXICON_STORAGE_URI)
            file_sig: tuple[bool, int, int] = (True, st.mtime_ns, st.size_bytes)
        except (AttributeError, FileNotFoundError, OSError, ValueError, YscbError):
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
                ast_space_gens[normalize_space_key(ast_sp.space_id)] = int(ast_sp.space_generation)
        agg = ctx.load_contributes()
        raw_spaces = _extract_contributed_spaces(ctx, agg)
        target_space = None if req.all_spaces else req.space
        eff_spaces = resolve_effective_spaces(ctx, raw_spaces, single_space=target_space)
        lex = self._load_merged_lexicon(ctx, agg)

        space_counts = repo.read_all_space_counts([sp.space_id for sp in eff_spaces])
        ast_has_spaces = bool(ast_space_gens)
        space_stats: list[SpaceCorpusStats] = []
        unwatched_spaces: list[str] = []
        for sp in eff_spaces:
            union_key = f"/{sp.space_id.split('/', 1)[1]}" if ("/" in sp.space_id and not sp.space_id.startswith("/")) else ""
            ast_covered = (sp.space_id in ast_space_gens) or (bool(union_key) and union_key in ast_space_gens)
            if ast_has_spaces and not ast_covered:
                unwatched_spaces.append(sp.space_id)
            live_gen = ast_space_gens.get(sp.space_id)
            if live_gen is None and union_key:
                live_gen = ast_space_gens.get(union_key)
            if live_gen is None:
                sp_st = ctx.spaces.status(sp.space_id)
                live_gen = int(sp_st.generation.value)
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
        clean_terms = tuple(t.strip() for t in req.terms if t and t.strip())
        if not clean_terms:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                "請至少提供一個查詢術語（例：yscb kdb means \"TermA\" \"TermB\"）。",
            )
        lex = self._load_merged_lexicon(ctx)
        exact_list: list[LexiconEntry] = []
        exact_seen: set[str] = set()
        rel_candidates: list[LexiconEntry] = []
        unmatched: list[str] = []
        for q_term in clean_terms:
            ex_m, rl_m = lex.lookup_means(q_term, exact=req.exact)
            if not ex_m and not rl_m:
                if q_term not in unmatched:
                    unmatched.append(q_term)
                continue
            for ent in ex_m:
                nk = normalize_term_key(ent.term)
                if nk not in exact_seen:
                    exact_seen.add(nk)
                    exact_list.append(ent)
            rel_candidates.extend(rl_m)
        rel_list: list[LexiconEntry] = []
        rel_seen: set[str] = set(exact_seen)
        for ent in rel_candidates:
            nk = normalize_term_key(ent.term)
            if nk not in rel_seen:
                rel_seen.add(nk)
                rel_list.append(ent)
        return MeansOutput(
            queries=clean_terms,
            exact_matches=tuple(exact_list),
            related_matches=tuple(rel_list),
            unmatched_terms=tuple(unmatched),
        )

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
        """Create or merge-update a project lexicon term in storage://knowledge-db/lexicon.json."""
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
        """Remove a project-authored term from storage://knowledge-db/lexicon.json (read-only Contributes terms rejected)."""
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
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def docs_list(self, req: DocsListInput, ctx: TaskContext) -> DocsListOutput:
        """Sync doc tables and return managed/unmanaged dual-table inventory with optional filters."""
        repo = self._require_repo()
        agg = ctx.load_contributes()
        raw_spaces = _extract_contributed_spaces(ctx, agg)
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
        raw_spaces = _extract_contributed_spaces(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        checkers = _extract_contributed_checkers(ctx, agg)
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
                ProgressEvent(
                    phase="docs_check",
                    completed=0,
                    total=total_docs,
                    message=f"Checked 0/{total_docs} managed docs",
                )
            )
            ctx.report_progress(
                ProgressEvent(
                    phase="docs_check",
                    completed=total_docs,
                    total=total_docs,
                    message=f"Checked {total_docs}/{total_docs} managed docs",
                )
            )
            report = cached_entry.report
        else:
            covered_space_files: dict[str, tuple[int, int]] = {}
            if sync_res.ast_sync_ok and sync_res.space_merkles:
                proj_root_hp = ctx.vfs.try_get_physical_path("project://")
                if proj_root_hp is not None:
                    proj_prefix = str(proj_root_hp).replace("\\", "/").rstrip("/") + "/"
                    proj_prefix_len = len(proj_prefix)
                    for sp_id, merkle in sync_res.space_merkles.items():
                        if not merkle:
                            continue
                        try:
                            sp_entries = ctx.spaces.list_files(sp_id)
                        except YscbError:
                            continue
                        for sp_ent in sp_entries:
                            abs_posix = str(sp_ent.abs_path).replace("\\", "/")
                            if abs_posix.startswith(proj_prefix):
                                rel_from_proj = abs_posix[proj_prefix_len:]
                                if rel_from_proj:
                                    covered_space_files[f"project://{rel_from_proj}"] = (
                                        int(sp_ent.mtime_ns),
                                        int(sp_ent.size_bytes),
                                    )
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
            report = _run_enabled_checkers_and_merge(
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
                if report.error_count == 0:
                    docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""
                    repo.stamp_docs_check_gen(
                        report.ast_generation,
                        spaces_sig=_build_stored_non_plan_docs_sig(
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
                else:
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
    @on_event(AST_INDEX_UPDATED_EVENT, background_only=True, mapper=_fold_ast_events)
    def bg_sync(self, req: BgSyncEventBatch, ctx: TaskContext) -> None:
        """Lock-free AST_INDEX_UPDATED_EVENT filter that dispatches serialized doc sync only on tracked doc changes."""
        raw_spaces = _extract_contributed_spaces(ctx)
        eff = resolve_effective_spaces(ctx, raw_spaces)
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
        summary="Serialized Markdown doc-table delta sync worker.",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def bg_sync_exec(self, req: BgSyncEventBatch, ctx: TaskContext) -> KdbCleanOutput:
        """Execute serialized incremental Markdown doc-table sync under kdb:db lock in daemon mode."""
        repo = self._require_repo()
        raw_spaces = _extract_contributed_spaces(ctx)
        res = sync_docs_workspace(
            ctx,
            repo,
            raw_spaces=raw_spaces,
            doc_classifier=make_doc_classifier(),
            force=any(act in ("cleaned", "rebuilt") for act in req.actions),
            scan_spaces=False,
            sync_ast=False,
        )
        return KdbCleanOutput(scope="bg_sync", removed_count=res.deleted_files)

    @task(
        name="gate_sync_docs",
        summary="2-phase doc sync gate: pending entry briefs affected docs (NOT_STARTED), active verifies D1-D4 links.",
        security=SecurityTier.SAFE,
        lock="kdb:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def gate_sync_docs(self, req: AwPlanGateRequest, ctx: TaskContext) -> AwPlanGateResult:
        """Run 2-phase kdb.sync-docs gate with non-plans signature fast-pass on already-passed steps."""
        self_step = next((s for s in req.ledger_steps if s.instance_id == req.instance_id), None)
        is_passed_reverify = req.prior_state == "passed" or (self_step is not None and self_step.state == "passed")
        repo = self._require_repo()
        cfg = ctx.load_config(KnowledgeDBConfig)
        agg = ctx.load_contributes()
        raw_spaces = _extract_contributed_spaces(ctx, agg)
        doc_types = _extract_contributed_doc_types(ctx, agg)
        checkers = _extract_contributed_checkers(ctx, agg)
        effective_spaces = resolve_effective_spaces(ctx, raw_spaces)
        docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""
        if is_passed_reverify:
            wms = repo.read_watermarks()
            prev_gen = int(wms.get(WM_LAST_DOCS_CHECK_GEN, "0") or 0)
            prev_sig = wms.get(WM_LAST_DOCS_CHECK_SIG, "")
            if prev_gen > 0 and prev_sig:
                with prof_scope(ctx, "Kdb/GateReverifyScan"):
                    live_sig = _scan_non_plan_space_sig(ctx, repo, effective_spaces, doc_types, checkers, docs_root=docs_root)
                if live_sig == prev_sig:
                    fast_summary = (
                        (self_step.summary if self_step is not None else "")
                        or f"已通過託管文檔連結與錨點有效性檢核 (gen={prev_gen})"
                    )
                    return AwPlanGateResult(status="PASS", summary=fast_summary)

        sync_res = sync_docs_workspace(
            ctx,
            repo,
            raw_spaces=raw_spaces,
            doc_classifier=make_doc_classifier(),
            scan_spaces=True,
            sync_ast=not (not is_passed_reverify and req.prior_state == "pending"),
            pre_resolved_spaces=effective_spaces,
        )
        with prof_scope(ctx, "Kdb/GateMatchPlanDocs"):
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

        cached_entry = self._docs_check_cache.get(((), False, cfg.max_rendered_issues))
        cache_hit = False
        if cached_entry is not None and ctx.vfs is not None:
            kdb_db_gen = repo.read_committed_gen()
            space_ids = tuple(sp.space_id for sp in effective_spaces)
            space_merkles = tuple(sorted(sync_res.space_merkles.items()))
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
            report = cached_entry.report
        else:
            report = run_docs_check(
                ctx,
                repo,
                path_prefix=None,
                strict=False,
                stamp_watermark=False,
                max_rendered_issues=cfg.max_rendered_issues,
            )
        report = _run_enabled_checkers_and_merge(
            ctx,
            repo,
            cfg,
            report,
            checkers=checkers,
            doc_types=doc_types,
            path_prefixes=(),
            strict=False,
        )
        cap = cfg.max_rendered_issues if cfg.max_rendered_issues > 0 else 25
        if report.error_count > 0:
            repo.stamp_docs_check_gen(0)
            err_items = sorted(
                (iss for iss in report.issues if iss.severity.value == "error"),
                key=lambda i: (i.file_path, i.line),
            )
            rendered_issues = [
                AwPlanGateIssue(
                    file=iss.file_path,
                    line=iss.line,
                    category=f"{iss.category.value}:{iss.rule_id}" if iss.rule_id else iss.category.value,
                    message=iss.message,
                    fix_hint=iss.fix_hint or "請修正文檔標頭、source_paths 或相對連結後執行 'yscb aw plan check'。",
                )
                for iss in err_items[:cap]
            ]
            omitted_cnt = len(err_items) - len(rendered_issues)
            if omitted_cnt > 0:
                rendered_issues.append(
                    AwPlanGateIssue(
                        file="docs/",
                        category="DOCS_CHECK_FOLDED",
                        message=f"... 另有 {omitted_cnt} 項錯誤已摺疊（全倉共 {report.error_count} 項錯誤）",
                        fix_hint="請執行 'yscb kdb docs check [path_prefix...]' 分目錄檢視完整明細。",
                    )
                )
            return AwPlanGateResult(
                status="FAIL",
                summary=f"檢出 {report.error_count} 項託管文檔連結或錨點錯誤",
                issues=tuple(rendered_issues),
            )

        repo.stamp_docs_check_gen(
            report.ast_generation,
            spaces_sig=_build_stored_non_plan_docs_sig(
                ctx,
                repo,
                effective_spaces,
                doc_types,
                checkers,
                docs_root=docs_root,
                pre_merkles=sync_res.space_merkles,
            ),
        )
        base_summary = (
            f"已通過 {report.checked_managed_count} 篇託管文檔連結與錨點有效性檢核 (gen={report.ast_generation})"
        )
        if report.warn_count > 0:
            warn_items = sorted(
                (iss for iss in report.issues if iss.severity.value == "warn"),
                key=lambda i: (i.file_path, i.line),
            )
            preview_items = [f"{iss.rule_id or iss.category.value} @ {iss.file_path}" for iss in warn_items[:5]]
            extra_note = f" (+{len(warn_items) - 5} more)" if len(warn_items) > 5 else ""
            base_summary = f"{base_summary}；另有 {report.warn_count} 項 WARN ({', '.join(preview_items)}{extra_note})"
            warn_issues = tuple(
                AwPlanGateIssue(
                    file=iss.file_path,
                    line=iss.line,
                    category=f"{iss.category.value}:{iss.rule_id}" if iss.rule_id else iss.category.value,
                    message=iss.message,
                    fix_hint=iss.fix_hint or "請執行 'yscb kdb docs check' 檢視 WARN 明細。",
                    severity="WARN",
                )
                for iss in warn_items[:cap]
            )
            return AwPlanGateResult(status="PASS", summary=base_summary, issues=warn_issues)
        return AwPlanGateResult(status="PASS", summary=base_summary)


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
            try:
                st = ctx.vfs.stat(ent)
            except (YscbError, OSError):
                continue
            if not st.exists or st.is_dir:
                continue
            fname = ent.name
            if fname and fname not in seen and _PLAN_AUTO_MD_RE.match(fname):
                seen.add(fname)
                names.append(fname)
    except (YscbError, OSError):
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
        except (YscbError, OSError):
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
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    *,
    docs_root: str = "",
    pre_merkles: Optional[Mapping[str, str]] = None,
) -> str:
    """Build deterministic policy + non-pure-plans (space_gen, merkle_root) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = _compute_docs_check_policy_hash(effective_spaces, doc_types, checkers, docs_root=docs_root)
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
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    *,
    docs_root: str = "",
) -> str:
    """Scan non-pure-plans effective spaces and return deterministic policy + live (gen, merkle) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = _compute_docs_check_policy_hash(effective_spaces, doc_types, checkers, docs_root=docs_root)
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
