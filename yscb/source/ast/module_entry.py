"""YS-Codebase 2.0 AST module declarative entry point (`module_entry.py`)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Optional

from core.surface.sdk import (
    SPACE_UPDATED_EVENT,
    Arg,
    ConcurrencyMode,
    DispatchMode,
    ErrorCode,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    Module,
    ModuleEnv,
    Option,
    SecurityTier,
    SpaceUpdatedEventPayload,
    TaskContext,
    TaskRef,
    YscbError,
    on_event,
    task,
)
from core.surface.sdk.advanced import TaskId

from ast_engine._prof import prof_scope

from yscb.ast.sdk import (
    AST_EXTENSION_POINTS,
    AstConfig,
    CleanInput,
    CleanOutput,
    CustomParseInput,
    EdgeKind,
    GrepInput,
    GrepOutput,
    OutlineInput,
    OutlineOutput,
    ParseFilesInput,
    ParseFilesOutput,
    PostParseRefineInput,
    QueryNodesInput,
    QueryNodesOutput,
    QueryRegionsInput,
    QueryRegionsOutput,
    ResolveInput,
    ResolveOutput,
    SlicePartsInput,
    SlicePartsOutput,
    StatusInput,
    StatusOutput,
    SyncInput,
    SyncOutput,
    TraverseDirection,
    TraverseEdgesInput,
    TraverseEdgesOutput,
)

from .ast_engine.engine import AstService
from .ast_engine.grammar_registry import GrammarRegistry, normalize_space_ids
from .ast_engine.l0_service import L0Service
from .ast_engine.parsers.custom_parsers import (
    parse_css_items,
    parse_html_items,
    parse_spice_items,
    refine_markdown_items,
)
from .ast_engine.store import AST_SCHEMA_MIGRATIONS, DB_FILENAME, AstStore, expand_union_target_spaces
from .ast_engine.sync_engine import collect_status_stats, compute_ast_config_hash, sync_index


@dataclass(frozen=True, slots=True)
class CallersCliInput:
    """Thin CLI input DTO for `yscb ast callers`."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    depth: Annotated[int, Option(summary="Maximum BFS hop depth")] = 1
    include_refs: Annotated[bool, Option(summary="Include non-code REFERENCES edges")] = False
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


@dataclass(frozen=True, slots=True)
class CalleesCliInput:
    """Thin CLI input DTO for `yscb ast callees`."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    depth: Annotated[int, Option(summary="Maximum BFS hop depth")] = 1
    expand_overrides: Annotated[bool, Option(summary="Expand abstract/interface methods to implementations")] = True
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


@dataclass(frozen=True, slots=True)
class ImpactCliInput:
    """Thin CLI input DTO for `yscb ast impact`."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    depth: Annotated[int, Option(summary="Maximum upstream impact hop depth")] = 3
    include_refs: Annotated[bool, Option(summary="Include non-code REFERENCES edges")] = False
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


@dataclass(frozen=True, slots=True)
class HierarchyCliInput:
    """Thin CLI input DTO for `yscb ast hierarchy`."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more type or symbol selectors")]
    direction: Annotated[TraverseDirection, Option(short="d", summary="Direction: both | in | out")] = TraverseDirection.BOTH
    depth: Annotated[int, Option(summary="Maximum hierarchy traversal depth")] = 4
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


@dataclass(frozen=True, slots=True)
class RefsCliInput:
    """Thin CLI input DTO for `yscb ast refs`."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more symbol selectors to audit before deletion")]
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


_AST_BG_SYNC_EXEC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    TaskId("ast.bg_sync_exec"), SyncInput, SyncOutput
)


def _noop_sync_output() -> SyncOutput:
    """Return a zero-work SyncOutput for skipped or coalesced background sync events."""
    return SyncOutput(
        ast_generation=0,
        relink_mode="noop",
        parsed_files=0,
        deleted_files=0,
        rewritten_edge_files=0,
        total_symbols=0,
        total_edges=0,
        elapsed_ms=0.0,
    )


def _fold_space_updates(batch: Sequence[SpaceUpdatedEventPayload]) -> Optional[SyncInput]:
    """Fold bursty core.space_updated events into a single deduplicated background SyncInput."""
    seen: list[str] = []
    for ev in batch:
        for sp in ev.spaces:
            if sp and sp not in seen:
                seen.append(sp)
    if not seen:
        return None
    return SyncInput(spaces=tuple(seen), rebuild=False)


class AstModule(Module):
    """Pure read-only polyglot syntax tree and deterministic symbol graph engine (Tier 1)."""

    id = "ast"
    description = "Polyglot syntax tree, L0 region extractor, and deterministic SQLite WAL symbol graph engine"
    config_type = AstConfig
    extension_points = AST_EXTENSION_POINTS

    def __init__(self) -> None:
        self._registry: Optional[GrammarRegistry] = None
        self._l0: Optional[L0Service] = None
        self._store: Optional[AstStore] = None
        self._service: Optional[AstService] = None

    def on_init(self, env: ModuleEnv) -> None:
        """Initialize Contributes registry and lazy AstStore without creating index.db eagerly."""
        cfg = env.load_config(AstConfig)
        agg = env.load_contributes()
        reg = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)
        self._registry = reg
        l0 = L0Service(reg)
        store = AstStore(lambda: env.open_database(DB_FILENAME, migrations=AST_SCHEMA_MIGRATIONS))
        self._l0 = l0
        self._store = store
        self._service = AstService(store, reg, l0)

    def on_close(self) -> None:
        """Release cached ModuleDatabase handle cleanly on teardown."""
        if self._service is not None:
            self._service.clear_caches()
        if self._store is not None:
            self._store.close()

    def _get_registry(self, ctx: TaskContext) -> GrammarRegistry:
        if self._registry is not None:
            return self._registry
        cfg = ctx.load_config(AstConfig)
        agg = ctx.load_contributes()
        reg = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)
        self._registry = reg
        self._l0 = L0Service(reg)
        return reg

    def _get_l0(self, ctx: TaskContext) -> L0Service:
        if self._l0 is not None:
            return self._l0
        reg = self._get_registry(ctx)
        svc = L0Service(reg)
        self._l0 = svc
        return svc

    def _require_store(self) -> AstStore:
        if self._store is None:
            raise RuntimeError("AstModule.on_init must run before L1 database operations.")
        return self._store

    def _get_service(self, ctx: TaskContext) -> AstService:
        if self._service is not None:
            return self._service
        reg = self._get_registry(ctx)
        l0 = self._get_l0(ctx)
        svc = AstService(self._require_store(), reg, l0)
        self._service = svc
        return svc

    @task(cli=None, name="ast.parse_html", summary="Built-in HTML batch parser_task", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def parse_html(self, req: CustomParseInput, ctx: TaskContext) -> ParseFilesOutput:
        """Self-injected batch HTML parser."""
        return parse_html_items(req)

    @task(cli=None, name="ast.parse_css", summary="Built-in CSS/SCSS/LESS batch parser_task", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def parse_css(self, req: CustomParseInput, ctx: TaskContext) -> ParseFilesOutput:
        """Self-injected batch CSS parser."""
        return parse_css_items(req)

    @task(cli=None, name="ast.parse_spice", summary="Built-in SPICE netlist batch parser_task", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def parse_spice(self, req: CustomParseInput, ctx: TaskContext) -> ParseFilesOutput:
        """Self-injected batch SPICE netlist parser."""
        return parse_spice_items(req)

    @task(cli=None, name="ast.refine_markdown", summary="Built-in Markdown REFERENCES post_parse_task", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def refine_markdown(self, req: PostParseRefineInput, ctx: TaskContext) -> ParseFilesOutput:
        """Self-injected Markdown reference-edge refiner."""
        return refine_markdown_items(req)

    @task(cli=None, name="ast.parse_files", summary="Batch-parse VFS files or inline_content items into immutable FileSymbolGraphs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def parse_files(self, req: ParseFilesInput, ctx: TaskContext) -> ParseFilesOutput:
        """Stateless L0 single-file/batch semantic parser."""
        cfg = ctx.load_config(AstConfig)
        report_progress = ctx.report_progress if len(req.items) > 1 else None
        return self._get_l0(ctx).parse_files(ctx, req, cfg, report_progress=report_progress)

    @task(cli=None, name="ast.query_regions", summary="Fast L0 SyntaxRegion extraction skipping symbol trees and post_parse_tasks", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
    def query_regions(self, req: QueryRegionsInput, ctx: TaskContext) -> QueryRegionsOutput:
        """Stateless L0 unnamed CST structural region extractor."""
        cfg = ctx.load_config(AstConfig)
        return self._get_l0(ctx).query_regions(ctx, req, cfg)

    @task(
        cli=("outline",),
        name="ast.outline",
        summary="Show zero-lock hierarchical symbol outline for one or more files",
        usage_pros=("免等待索引鎖即時輸出符號簽名與首行摘要，index.db 存在時零鎖附註 [Partial Siblings]",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def outline(self, req: OutlineInput, ctx: TaskContext) -> OutlineOutput:
        """Stateless L0 file outline with lock-free L1 partial siblings and optional -m cross-file merge."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).outline(ctx, req, cfg)

    @task(
        cli=("slice",),
        name="ast.slice_parts",
        summary="Losslessly slice symbol parts (outer, signature, doc, body, skeleton, etc.)",
        usage_pros=("傳入 '<path>::<fqn>' 100% 走純 L0 即時切片；-p skeleton 折疊實作體並維持原檔真實行號",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def slice_parts(self, req: SlicePartsInput, ctx: TaskContext) -> SlicePartsOutput:
        """Lossless read-only symbol part slicer (pure L0 with file prefix; L1 fallback for bare selectors)."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).slice_parts(ctx, req, cfg)

    @task(
        cli=("status",),
        name="ast.status",
        summary="Inspect O(1) lock-free AST index status, space watermarks, and available grammars",
        usage_pros=("零鎖檢查世代水位、各空間髒檔數與已安裝 Tree-sitter 語法套件清單",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def status(self, req: StatusInput, ctx: TaskContext) -> StatusOutput:
        """Return O(1) lock-free status snapshot for registered spaces and grammars."""
        cfg = ctx.load_config(AstConfig)
        reg = self._get_registry(ctx)
        store = self._require_store()
        configured_spaces = normalize_space_ids((), fallback=reg.spaces or cfg.default_spaces)
        target_spaces = expand_union_target_spaces(
            normalize_space_ids(req.spaces, fallback=configured_spaces),
            configured_spaces,
        )
        with prof_scope(ctx, "Ast/ProbeGrammars"):
            avail, missing = reg.probe_grammars()
        with prof_scope(ctx, "Ast/StatusDirtyProbe"):
            gen, db_ok, is_stale, n_files, n_syms, n_edges, sp_stats = collect_status_stats(
                ctx, store, reg, target_spaces
            )
        cfg_hash = compute_ast_config_hash(reg, reg.spaces or cfg.default_spaces)
        return StatusOutput(
            ast_generation=gen,
            config_hash=cfg_hash,
            db_exists=db_ok,
            is_stale=is_stale,
            total_files=n_files,
            total_symbols=n_syms,
            total_edges=n_edges,
            spaces=sp_stats,
            available_grammars=avail,
            missing_grammars=missing,
        )

    @task(
        cli=("sync",),
        name="ast.sync",
        summary="Synchronize L1 SQLite WAL symbol graph via two-phase incremental relinking or full rebuild",
        usage_pros=("依變更類型自動分流 body_only 快路徑與數學等價 contract_relink，--rebuild 執行全量重建",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock="ast:db",
        concurrency=ConcurrencyMode.PREEMPT,
    )
    def sync(self, req: SyncInput, ctx: TaskContext) -> SyncOutput:
        """Foreground incremental or rebuild L1 synchronization under ast:db PREEMPT lock."""
        cfg = ctx.load_config(AstConfig)
        return sync_index(
            ctx,
            self._require_store(),
            self._get_registry(ctx),
            self._get_l0(ctx),
            cfg,
            req,
            report_progress=ctx.report_progress,
        )

    @task(
        cli=None,
        name="ast.catch_up_sync",
        summary="Serialized read-path inline catch-up sync avoiding peer query self-preemption on ast:db",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock="ast:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def catch_up_sync(self, req: SyncInput, ctx: TaskContext) -> SyncOutput:
        """Serialized incremental read-path catch-up sync under ast:db SERIALIZE lock."""
        cfg = ctx.load_config(AstConfig)
        eff_req = SyncInput(spaces=req.spaces, rebuild=False) if req.rebuild else req
        return sync_index(
            ctx,
            self._require_store(),
            self._get_registry(ctx),
            self._get_l0(ctx),
            cfg,
            eff_req,
            report_progress=ctx.report_progress,
        )

    @task(
        cli=None,
        name="ast.resolve",
        summary="Batch deterministic symbol selector disambiguation over L1 snapshot",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def resolve(self, req: ResolveInput, ctx: TaskContext) -> ResolveOutput:
        """Deterministically resolve symbol selectors with tri-state catch-up."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).resolve(ctx, req, cfg)

    @task(
        cli=("find",),
        name="ast.query_nodes",
        summary="Search symbols across spaces with orthogonal filters, --min-lines, and --orphans-only",
        usage_pros=("全倉結構化符號檢索、零外部入邊死碼審計與巨型方法體量篩選",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def query_nodes(self, req: QueryNodesInput, ctx: TaskContext) -> QueryNodesOutput:
        """Lock-free orthogonal L1 symbol table query."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).query_nodes(ctx, req, cfg)

    @task(
        cli=("grep",),
        name="ast.grep",
        summary="Batch exact literal search across all registered AST spaces with adaptive output folding",
        usage_pros=("單次並發掃描多個常數、字串、設定鍵或文檔關鍵詞，零鎖直掃納管空間並自動折疊防爆 Context",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def grep(self, req: GrepInput, ctx: TaskContext) -> GrepOutput:
        """Lock-free multi-pattern exact literal scan across registered spaces."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).grep(ctx, req, cfg)

    @task(
        cli=("traverse",),
        name="ast.traverse_edges",
        summary="Traverse directed symbol graph with custom direction, edge kinds, depth, and status filter",
        usage_pros=("通用有向圖多邊種組合遍歷，支援 --status-filter unresolved 靜態攔截懸空呼叫",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def traverse_edges(self, req: TraverseEdgesInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Lock-free bounded hop-by-hop BFS directed graph traversal over SQLite WAL snapshots."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).traverse_edges(ctx, req, cfg)

    @task(
        cli=("callers",),
        name="ast.callers",
        summary="Find upstream callers of one or more symbols (preserves recursive self-calls)",
        usage_pros=("反向查上游程式碼呼叫者，預設僅含 CALLS 並保留遞迴自呼叫邊",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def callers(self, req: CallersCliInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Convenience CLI facade delegating to traverse_edges(direction=IN, CALLS)."""
        cfg = ctx.load_config(AstConfig)
        kinds = (EdgeKind.CALLS, EdgeKind.REFERENCES) if req.include_refs else (EdgeKind.CALLS,)
        return self._get_service(ctx).traverse_edges(
            ctx,
            TraverseEdgesInput(
                seeds=req.seeds,
                direction=TraverseDirection.IN,
                edge_kinds=kinds,
                depth=req.depth,
                spaces=req.spaces,
                expand_overrides=False,
                sync=req.sync,
                limit=req.limit,
            ),
            cfg,
        )

    @task(
        cli=("callees",),
        name="ast.callees",
        summary="Find downstream callees of one or more symbols (expands abstract/interface implementations)",
        usage_pros=("正向查下游被呼叫目標，預設自動展開抽象／介面具象覆寫實作",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def callees(self, req: CalleesCliInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Convenience CLI facade delegating to traverse_edges(direction=OUT, CALLS)."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).traverse_edges(
            ctx,
            TraverseEdgesInput(
                seeds=req.seeds,
                direction=TraverseDirection.OUT,
                edge_kinds=(EdgeKind.CALLS,),
                depth=req.depth,
                spaces=req.spaces,
                expand_overrides=req.expand_overrides,
                sync=req.sync,
                limit=req.limit,
            ),
            cfg,
        )

    @task(
        cli=("impact",),
        name="ast.impact",
        summary="Compute multi-hop upstream blast radius (CALLS, INHERITS, IMPLEMENTS)",
        usage_pros=("多跳 BFS 上游修改爆炸半徑評估，預設 depth=3",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def impact(self, req: ImpactCliInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Convenience CLI facade delegating to traverse_edges(direction=IN, depth=3)."""
        cfg = ctx.load_config(AstConfig)
        kinds = (
            (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS, EdgeKind.REFERENCES)
            if req.include_refs
            else (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS)
        )
        return self._get_service(ctx).traverse_edges(
            ctx,
            TraverseEdgesInput(
                seeds=req.seeds,
                direction=TraverseDirection.IN,
                edge_kinds=kinds,
                depth=req.depth,
                spaces=req.spaces,
                expand_overrides=False,
                sync=req.sync,
                limit=req.limit,
            ),
            cfg,
        )

    @task(
        cli=("hierarchy",),
        name="ast.hierarchy",
        summary="Inspect type inheritance, interface implementations, and partial/header-impl folding",
        usage_pros=("展開繼承鏈、介面實作與跨檔 partial / header-impl 同體關係",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def hierarchy(self, req: HierarchyCliInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Convenience CLI facade delegating to traverse_edges(INHERITS/IMPLEMENTS/MERGES_WITH/DECLARES)."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).traverse_edges(
            ctx,
            TraverseEdgesInput(
                seeds=req.seeds,
                direction=req.direction,
                edge_kinds=(EdgeKind.INHERITS, EdgeKind.IMPLEMENTS, EdgeKind.MERGES_WITH, EdgeKind.DECLARES),
                depth=req.depth,
                spaces=req.spaces,
                expand_overrides=False,
                sync=req.sync,
                limit=req.limit,
            ),
            cfg,
        )

    @task(
        cli=("refs",),
        name="ast.refs",
        summary="Audit all incoming code and documentation references across spaces before deletion",
        usage_pros=("刪碼前全空間防線：一次展開 CALLS/INHERITS/IMPLEMENTS/IMPORTS/REFERENCES 全引用邊",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def refs(self, req: RefsCliInput, ctx: TaskContext) -> TraverseEdgesOutput:
        """Convenience CLI facade delegating to traverse_edges(direction=IN, all reference kinds)."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).traverse_edges(
            ctx,
            TraverseEdgesInput(
                seeds=req.seeds,
                direction=TraverseDirection.IN,
                edge_kinds=(
                    EdgeKind.CALLS,
                    EdgeKind.INHERITS,
                    EdgeKind.IMPLEMENTS,
                    EdgeKind.IMPORTS,
                    EdgeKind.REFERENCES,
                ),
                depth=1,
                spaces=req.spaces,
                expand_overrides=False,
                sync=req.sync,
                limit=req.limit,
            ),
            cfg,
        )

    @on_event(SPACE_UPDATED_EVENT, mapper=_fold_space_updates, background_only=True)
    @task(
        cli=None,
        name="ast.bg_sync",
        summary="Lock-free event gate that filters untracked spaces before delegating to ast.bg_sync_exec",
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        security=SecurityTier.SAFE,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def _bg_sync(self, req: SyncInput, ctx: TaskContext) -> SyncOutput:
        """Filter irrelevant space updates lock-free before delegating tracked spaces to serialized ast.bg_sync_exec."""
        cfg = ctx.load_config(AstConfig)
        reg = self._get_registry(ctx)
        tracked = normalize_space_ids((), fallback=reg.spaces or cfg.default_spaces)
        if not tracked:
            return _noop_sync_output()
        tracked_set = set(tracked)
        relevant_list: list[str] = []
        for sp in normalize_space_ids(req.spaces, fallback=()):
            if sp in tracked_set:
                if sp not in relevant_list:
                    relevant_list.append(sp)
            elif sp.startswith("/"):
                for t in tracked:
                    if t.endswith(sp) and t not in relevant_list:
                        relevant_list.append(t)
            elif "/" in sp:
                union_sp = f"/{sp.split('/', 1)[1]}"
                if union_sp in tracked_set and union_sp not in relevant_list:
                    relevant_list.append(union_sp)
        if req.spaces and not relevant_list:
            return _noop_sync_output()
        target_spaces = tuple(relevant_list) if relevant_list else tracked
        outcome = ctx.call(_AST_BG_SYNC_EXEC_REF, SyncInput(spaces=target_spaces, rebuild=False))
        if not outcome.ok:
            err = outcome.error
            if err is not None and err.code in (ErrorCode.TASK_PREEMPTED, ErrorCode.TASK_CANCELLED):
                return _noop_sync_output()
            raise YscbError(
                err.code if err is not None else ErrorCode.BUSINESS_FAILURE,
                err.message if err is not None else "AST background sync execution failed.",
            )
        return outcome.value if outcome.value is not None else _noop_sync_output()

    @task(
        cli=None,
        name="ast.bg_sync_exec",
        summary="Serialized background incremental sync worker protected against self-preemption livelock",
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        security=SecurityTier.SAFE,
        lock="ast:db",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def _bg_sync_exec(self, req: SyncInput, ctx: TaskContext) -> SyncOutput:
        """Execute incremental background sync under serialized ast:db lock with skip_scan=True and cooperative cancel."""
        cfg = ctx.load_config(AstConfig)
        reg = self._get_registry(ctx)
        return sync_index(
            ctx,
            self._require_store(),
            reg,
            self._get_l0(ctx),
            cfg,
            req,
            skip_scan=True,
            report_progress=ctx.report_progress,
        )

    @task(
        cli=None,
        name="ast.health_check",
        summary="Read-only check of AST index spaces, DB presence, and staleness (never builds index)",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
        concurrency=ConcurrencyMode.PARALLEL,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        """Report AST index readiness without opening or creating index.db when absent."""
        _ = req
        st = self.status(StatusInput(), ctx)
        if not st.spaces:
            msg = "No AST spaces configured (configure via config://ast/contribute.json)."
            return HealthCheckResult(
                status="warn",
                summary=msg,
                items=(HealthCheckItem(code="ast.no_spaces", severity="warn", message=msg, remediation_cmd="python yscb.py ast status"),),
            )
        total_dirty = sum(sp.pending_dirty_files for sp in st.spaces)
        if not st.db_exists:
            msg = f"AST index DB is not built yet ({total_dirty} file(s) pending across {len(st.spaces)} space(s))."
            return HealthCheckResult(
                status="warn",
                summary=msg,
                items=(HealthCheckItem(code="ast.db_missing", severity="warn", message=msg, remediation_cmd="python yscb.py ast sync"),),
            )
        if st.is_stale:
            msg = f"AST index is stale ({total_dirty} dirty file(s) pending, gen={st.ast_generation})."
            return HealthCheckResult(
                status="warn",
                summary=msg,
                items=(HealthCheckItem(code="ast.index_stale", severity="warn", message=msg, remediation_cmd="python yscb.py ast sync"),),
            )
        msg = f"AST index up to date (gen={st.ast_generation}, files={st.total_files}, symbols={st.total_symbols}, edges={st.total_edges})."
        return HealthCheckResult(
            status="ok",
            summary=msg,
            items=(HealthCheckItem(code="ast.index_ok", severity="ok", message=msg),),
        )

    @task(
        cli=("clean",),
        name="ast.clean",
        summary="Safely purge storage.local://ast/index.db and reset AST space cursors (COLD_ONLY)",
        usage_pros=("冷啟動安全清除索引資料庫與空間游標，釋放句柄防 Windows 檔鎖",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
        lock="ast:db",
        concurrency=ConcurrencyMode.PREEMPT,
    )
    def clean(self, req: CleanInput, ctx: TaskContext) -> CleanOutput:
        """Cold-only conditional purge of AST index database or selected spaces."""
        cfg = ctx.load_config(AstConfig)
        return self._get_service(ctx).clean(ctx, req, cfg)
