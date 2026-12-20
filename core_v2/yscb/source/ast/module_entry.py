"""YS-Codebase 2.0 AST module declarative entry point (`module_entry.py`)."""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from core.surface.sdk import (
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
    ParseFilesInput,
    ParseFilesOutput,
    QueryRegionsInput,
    QueryRegionsOutput,
    StatusInput,
    StatusOutput,
)

from .ast_engine.grammar_registry import GrammarRegistry, normalize_space_ids
from .ast_engine.l0_service import L0Service


class AstModule(Module):
    """Pure read-only polyglot syntax tree and deterministic symbol graph engine (Tier 1)."""

    id = "ast"
    description = "Polyglot syntax tree, L0 region extractor, and deterministic SQLite WAL symbol graph engine"
    config_type = AstConfig
    extension_points = AST_EXTENSION_POINTS

    def __init__(self) -> None:
        self._registry: Optional[GrammarRegistry] = None
        self._l0: Optional[L0Service] = None

    def on_init(self, env: ModuleEnv) -> None:
        """Initialize lightweight Contributes registry without eager Tree-sitter loading or RPC calls."""
        cfg = env.load_config(AstConfig)
        agg = env.load_contributes()
        reg = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)
        self._registry = reg
        self._l0 = L0Service(reg)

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

    @task(
        cli=None,
        name="ast.parse_files",
        summary="Batch-parse VFS files or inline_content items into immutable FileSymbolGraphs",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def parse_files(self, req: ParseFilesInput, ctx: TaskContext) -> ParseFilesOutput:
        """Stateless L0 single-file/batch semantic parser."""
        cfg = ctx.load_config(AstConfig)
        return self._get_l0(ctx).parse_files(ctx, req, cfg)

    @task(
        cli=None,
        name="ast.query_regions",
        summary="Fast L0 SyntaxRegion extraction skipping symbol trees and post_parse_tasks",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=None,
    )
    def query_regions(self, req: QueryRegionsInput, ctx: TaskContext) -> QueryRegionsOutput:
        """Stateless L0 unnamed CST structural region extractor."""
        cfg = ctx.load_config(AstConfig)
        return self._get_l0(ctx).query_regions(ctx, req, cfg)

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
        target_spaces = normalize_space_ids(req.spaces, fallback=reg.spaces or cfg.default_spaces)
        avail, missing = reg.probe_grammars()
        cfg_payload = json.dumps(
            {
                "spaces": list(target_spaces),
                "languages": [r.lang_id for r in reg.all_languages()],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        cfg_hash = hashlib.sha256(cfg_payload.encode("utf-8")).hexdigest()[:16]
        return StatusOutput(
            ast_generation=0,
            config_hash=cfg_hash,
            db_exists=False,
            is_stale=True,
            total_files=0,
            total_symbols=0,
            total_edges=0,
            spaces=(),
            available_grammars=avail,
            missing_grammars=missing,
        )
