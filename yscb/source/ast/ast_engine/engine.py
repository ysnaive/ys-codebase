"""Coordinated L0/L1 AST service facade delegating to orthogonal query, traversal, outline, grep, and clean modules."""

from __future__ import annotations

from typing import Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from core.surface.sdk.advanced import SnapshotReader

from ._prof import get_ctx_profiler, prof_scope
from .clean_service import execute_clean
from .find_query import query_nodes_from_snapshot
from .grammar_registry import GrammarRegistry
from .graph_traversal import traverse_edges_from_snapshot
from .grep_service import GrepCache, execute_space_grep
from .l0_service import L0Service
from .models import (
    AstConfig,
    CleanInput,
    CleanOutput,
    GrepInput,
    GrepOutput,
    OutlineInput,
    OutlineOutput,
    QueryNodesInput,
    QueryNodesOutput,
    ResolutionStatus,
    ResolvedSelectorItem,
    ResolveInput,
    ResolveOutput,
    SlicePartsInput,
    SlicePartsOutput,
    SlicedPartItem,
    Span,
    TraverseEdgesInput,
    TraverseEdgesOutput,
    parse_selector,
)
from .outline_merge import outline_with_merge
from .query_helpers import RefIndexCache, build_ref_index_cache
from .selector import resolve_selectors
from .snapshot_ready import ensure_snapshot_ready, prepare_l1_query_state, validate_requested_spaces
from .store import AstStore


class AstService:
    """Coordinated L0/L1 AST service implementing queries, traversal, merged outline, slice, and clean."""

    def __init__(self, store: AstStore, registry: GrammarRegistry, l0: L0Service) -> None:
        self._store = store
        self._registry = registry
        self._l0 = l0
        self._ref_index_cache: Optional[RefIndexCache] = None
        self._grep_cache = GrepCache()

    def clear_caches(self) -> None:
        """Clear immutable snapshot-keyed query caches."""
        self._ref_index_cache = None
        self._grep_cache.clear()

    def _get_or_build_ref_index(self, db: object, reader: SnapshotReader) -> RefIndexCache:
        ast_gen = int(reader.committed_gen().value)
        stats_row = reader.query_one("SELECT value FROM ast_meta WHERE key = 'ast_stats_cache'")
        stats_sig = str(stats_row[0]) if stats_row is not None and stats_row[0] is not None else ""
        cache_key = (id(db), ast_gen, stats_sig)
        cached = self._ref_index_cache
        if cached is not None and cached.cache_key == cache_key:
            return cached
        built = build_ref_index_cache(reader, cache_key)
        self._ref_index_cache = built
        return built

    def resolve(self, ctx: TaskContext, req: ResolveInput, cfg: AstConfig) -> ResolveOutput:
        """Batch-resolve symbol selectors deterministically over a lock-free WAL snapshot."""
        target_spaces, is_stale, pending = ensure_snapshot_ready(
            ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync
        )
        if not target_spaces or not self._store.db_exists(ctx.vfs):
            empty_res = tuple(
                ResolvedSelectorItem(selector=sel, status=ResolutionStatus.NOT_FOUND) for sel in req.selectors
            )
            return ResolveOutput(
                ast_generation=0,
                is_stale=is_stale,
                pending_dirty_files=pending,
                results=empty_res,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            ast_gen = int(reader.committed_gen().value)
            with prof_scope(ctx, "Ast/ResolveSelectors"):
                results = resolve_selectors(reader, req.selectors, spaces=target_spaces if req.spaces else ())
        return ResolveOutput(
            ast_generation=ast_gen,
            is_stale=is_stale,
            pending_dirty_files=pending,
            results=results,
        )

    def query_nodes(self, ctx: TaskContext, req: QueryNodesInput, cfg: AstConfig) -> QueryNodesOutput:
        """Query L1 symbols with orthogonal filters, relevance ranking, and upward parent folding."""
        prep = prepare_l1_query_state(ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync)
        if not prep.ready:
            return QueryNodesOutput(
                ast_generation=prep.ast_gen,
                is_stale=prep.is_stale,
                pending_dirty_files=prep.pending,
                total_matched=0,
                nodes=(),
                offset=req.offset,
                warnings=prep.warnings,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            ast_gen = int(reader.committed_gen().value)
            with prof_scope(ctx, "Ast/QueryNodes"):
                total, nodes, file_counts, file_warnings, collapsed_notes = query_nodes_from_snapshot(
                    reader, req, prep.target_spaces
                )
        return QueryNodesOutput(
            ast_generation=ast_gen,
            is_stale=prep.is_stale,
            pending_dirty_files=prep.pending,
            total_matched=total,
            nodes=nodes,
            offset=req.offset,
            file_hit_counts=file_counts,
            warnings=(*prep.warnings, *file_warnings),
            collapsed_notes=collapsed_notes,
        )

    def traverse_edges(self, ctx: TaskContext, req: TraverseEdgesInput, cfg: AstConfig) -> TraverseEdgesOutput:
        """Traverse directed symbol relations with optional polymorphic override and import/type_expr expansion."""
        prep = prepare_l1_query_state(ctx, self._store, self._registry, cfg, req.spaces, force_sync=req.sync)
        if not prep.ready:
            return TraverseEdgesOutput(
                ast_generation=prep.ast_gen,
                is_stale=prep.is_stale,
                pending_dirty_files=prep.pending,
                resolution_status=ResolutionStatus.NOT_FOUND,
                seed_nodes=(),
                warnings=prep.warnings,
            )
        db = self._store.get_or_open()
        with db.read_snapshot() as reader:
            return traverse_edges_from_snapshot(
                reader,
                req,
                cfg,
                prep.target_spaces,
                is_stale=prep.is_stale,
                pending_dirty=prep.pending,
                warnings=prep.warnings,
                profiler=get_ctx_profiler(ctx),
                ref_index_getter=lambda: self._get_or_build_ref_index(db, reader),
            )

    def outline(self, ctx: TaskContext, req: OutlineInput, cfg: AstConfig) -> OutlineOutput:
        """Produce pure L0 file outlines with lock-free L1 partial sibling hints or cross-file `-m` merge."""
        return outline_with_merge(ctx, self._store, self._registry, self._l0, req, cfg)

    def slice_parts(self, ctx: TaskContext, req: SlicePartsInput, cfg: AstConfig) -> SlicePartsOutput:
        """Losslessly slice symbol parts, running pure L0 for `<path>::<fqn>` and L1-assisted resolution for bare selectors."""
        if len(req.targets) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.targets)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        bare_indices: list[int] = []
        for idx, raw_t in enumerate(req.targets):
            try:
                parsed = parse_selector(raw_t)
                if parsed.file_prefix is None:
                    bare_indices.append(idx)
            except ValueError:
                pass
        if not bare_indices:
            return self._l0.slice_parts(ctx, req, cfg)

        bare_selectors = tuple(req.targets[i] for i in bare_indices)
        res = self.resolve(ctx, ResolveInput(selectors=bare_selectors, sync=False), cfg)
        res_by_idx = {idx: res.results[pos] for pos, idx in enumerate(bare_indices)}
        plan: list[tuple[Optional[SlicedPartItem], Optional[str]]] = []
        batch_targets: list[str] = []
        for idx, raw_t in enumerate(req.targets):
            if idx not in res_by_idx:
                plan.append((None, raw_t))
                batch_targets.append(raw_t)
                continue
            r_item = res_by_idx[idx]
            if r_item.status == ResolutionStatus.NOT_FOUND:
                plan.append(
                    (
                        SlicedPartItem(
                            target=raw_t, symbol_id="", file_path="", part=req.part,
                            span=Span(0, 0, 1, 0, 1, 0), content="", error=f"Symbol not found: {raw_t!r}",
                        ),
                        None,
                    )
                )
                continue
            if r_item.status == ResolutionStatus.AMBIGUOUS:
                shown_cands = r_item.ambiguous_candidates[:15]
                cand_lines = [f"  - {c.id} [L{c.span.start_line}-L{c.span.end_line}]" for c in shown_cands]
                extra = len(r_item.ambiguous_candidates) - len(shown_cands)
                if extra > 0:
                    cand_lines.append(f"  ... (+{extra} more candidates)")
                cand_lines.append("  Hint: re-run with '<file>::<fqn>'.")
                err_msg = f"Ambiguous selector {raw_t!r} ({len(r_item.ambiguous_candidates)} matches):\n" + "\n".join(cand_lines)
                plan.append(
                    (
                        SlicedPartItem(
                            target=raw_t, symbol_id="", file_path="", part=req.part,
                            span=Span(0, 0, 1, 0, 1, 0), content="", error=err_msg,
                        ),
                        None,
                    )
                )
                continue
            for tgt in r_item.targets:
                plan.append((None, tgt.id))
                batch_targets.append(tgt.id)

        sliced_iter = iter(
            self._l0.slice_parts(
                ctx, SlicePartsInput(targets=tuple(batch_targets), part=req.part, raw=req.raw), cfg
            ).items
            if batch_targets
            else ()
        )
        items_out: list[SlicedPartItem] = []
        for err_item, _tgt_str in plan:
            if err_item is not None:
                items_out.append(err_item)
            else:
                items_out.append(next(sliced_iter))
        return SlicePartsOutput(items=tuple(items_out), raw=req.raw)

    def grep(self, ctx: TaskContext, req: GrepInput, cfg: AstConfig) -> GrepOutput:
        """Execute lock-free multi-literal exact text search across registered AST spaces."""
        target_spaces, space_warnings = validate_requested_spaces(self._registry, cfg, req.spaces)
        return execute_space_grep(ctx, req, target_spaces, space_warnings, cache=self._grep_cache)

    def clean(self, ctx: TaskContext, req: CleanInput, cfg: AstConfig) -> CleanOutput:
        """Purge the full AST SQLite index or selected spaces and reset consumer space cursors."""
        self._ref_index_cache = None
        self._grep_cache.clear()
        return execute_clean(ctx, self._store, self._registry, req, cfg)
