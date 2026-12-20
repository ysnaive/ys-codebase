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
    StatusInput,
    StatusOutput,
)

from .ast_engine.grammar_registry import GrammarRegistry, normalize_space_ids


class AstModule(Module):
    """Pure read-only polyglot syntax tree and deterministic symbol graph engine (Tier 1)."""

    id = "ast"
    description = "Polyglot syntax tree, L0 region extractor, and deterministic SQLite WAL symbol graph engine"
    config_type = AstConfig
    extension_points = AST_EXTENSION_POINTS

    def __init__(self) -> None:
        self._registry: Optional[GrammarRegistry] = None

    def on_init(self, env: ModuleEnv) -> None:
        """Initialize lightweight Contributes registry without eager Tree-sitter loading or RPC calls."""
        cfg = env.load_config(AstConfig)
        agg = env.load_contributes()
        self._registry = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)

    def _get_registry(self, ctx: TaskContext) -> GrammarRegistry:
        if self._registry is not None:
            return self._registry
        cfg = ctx.load_config(AstConfig)
        agg = ctx.load_contributes()
        reg = GrammarRegistry.from_aggregated(agg, fallback_spaces=cfg.default_spaces)
        self._registry = reg
        return reg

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
