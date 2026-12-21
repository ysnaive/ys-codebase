"""YS-Codebase 2.0 AST module declarative entry point (`module_entry.py`)."""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from core.surface.sdk import (
    ConcurrencyMode,
    DispatchMode,
    Module,
    ModuleEnv,
    SecurityTier,
    TaskContext,
    task,
)

from yscb.ast.sdk import (
    AST_EXTENSION_POINTS,
    AstConfig,
    CustomParseInput,
    OutlineInput,
    OutlineOutput,
    ParseFilesInput,
    ParseFilesOutput,
    PartialSiblingHint,
    PostParseRefineInput,
    QueryRegionsInput,
    QueryRegionsOutput,
    SlicePartsInput,
    SlicePartsOutput,
    StatusInput,
    StatusOutput,
    SyncInput,
    SyncOutput,
)

from .ast_engine.grammar_registry import GrammarRegistry, normalize_space_ids
from .ast_engine.l0_service import L0Service
from .ast_engine.parsers.custom_parsers import (
    parse_css_items,
    parse_html_items,
    parse_spice_items,
    refine_markdown_items,
)
from .ast_engine.store import AST_SCHEMA_MIGRATIONS, DB_FILENAME, AstStore
from .ast_engine.sync_engine import collect_status_stats, sync_index


class AstModule(Module):
    """Pure read-only polyglot syntax tree and deterministic symbol graph engine (Tier 1)."""

    id = "ast"
    description = "Polyglot syntax tree, L0 region extractor, and deterministic SQLite WAL symbol graph engine"
    config_type = AstConfig
    extension_points = AST_EXTENSION_POINTS

    def __init__(self) -> None:
        self._env: Optional[ModuleEnv] = None
        self._registry: Optional[GrammarRegistry] = None
        self._l0: Optional[L0Service] = None
        self._store: Optional[AstStore] = None

    def on_init(self, env: ModuleEnv) -> None:
        """Initialize Contributes registry and lazy AstStore without creating index.db eagerly."""
        self._env = env
        cfg = env.load_config(AstConfig)
        agg = env.load_contributes()
        reg = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)
        self._registry = reg
        self._l0 = L0Service(reg)
        self._store = AstStore(lambda: env.open_database(DB_FILENAME, migrations=AST_SCHEMA_MIGRATIONS))

    def on_close(self) -> None:
        """Release cached ModuleDatabase handle cleanly on teardown."""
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
        return self._get_l0(ctx).parse_files(ctx, req, cfg)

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
        """Stateless L0 file outline with optional lock-free L1 partial sibling annotations."""
        cfg = ctx.load_config(AstConfig)
        store = self._store

        def _sib_provider(fp: str) -> dict[str, tuple[PartialSiblingHint, ...]]:
            if store is None or not store.db_exists(ctx.vfs):
                return {}
            db = store.get_or_open()
            with db.read_snapshot() as reader:
                return store.read_partial_siblings(reader, fp)

        return self._get_l0(ctx).outline(ctx, req, cfg, partial_siblings_provider=_sib_provider)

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
        """Lossless read-only symbol part slicer."""
        cfg = ctx.load_config(AstConfig)
        return self._get_l0(ctx).slice_parts(ctx, req, cfg)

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
        target_spaces = normalize_space_ids(req.spaces, fallback=reg.spaces or cfg.default_spaces)
        avail, missing = reg.probe_grammars()
        gen, db_ok, is_stale, n_files, n_syms, n_edges, sp_stats = collect_status_stats(
            ctx, store, reg, target_spaces
        )
        cfg_payload = json.dumps(
            {"spaces": list(target_spaces), "languages": [r.lang_id for r in reg.all_languages()]},
            sort_keys=True,
            separators=(",", ":"),
        )
        cfg_hash = hashlib.sha256(cfg_payload.encode("utf-8")).hexdigest()[:16]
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
        return sync_index(ctx, self._require_store(), self._get_registry(ctx), self._get_l0(ctx), cfg, req)
