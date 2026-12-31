"""Lock-free space validation and tri-state L1 SQLite WAL snapshot catch-up."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from ._prof import prof_scope
from .grammar_registry import GrammarRegistry, normalize_space_ids
from .models import AST_CATCH_UP_SYNC_REF, AstConfig, SyncInput
from .store import AstStore, expand_union_target_spaces, get_meta
from .sync_engine import (
    _META_CONFIG_HASH_KEY,
    _read_space_dirty_counts,
    _space_watermark_key,
    compute_ast_config_hash,
)


def validate_requested_spaces(
    registry: GrammarRegistry,
    cfg: AstConfig,
    req_spaces: Sequence[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Validate explicit -s/--spaces against configured L1 spaces, returning (matched, warnings)."""
    avail = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
    if not req_spaces:
        return (avail, ())
    norm_req = normalize_space_ids(req_spaces, fallback=())
    matched: list[str] = []
    unknown: list[str] = []
    for sp in norm_req:
        union_sp = f"/{sp.split('/', 1)[1]}" if ("/" in sp and not sp.startswith("/")) else ""
        is_hit = (
            sp in avail
            or (sp.startswith("/") and any(a.endswith(sp) for a in avail))
            or (bool(union_sp) and union_sp in avail)
        )
        if is_hit:
            matched.append(sp)
        else:
            unknown.append(sp.lstrip("/") if sp.startswith("/") and sp not in req_spaces else sp)
    if not unknown:
        return (tuple(matched), ())
    avail_str = ", ".join(avail) if avail else "(none configured)"
    warn = (
        f"[WARNING] Unknown space(s): {', '.join(unknown)}. "
        f"Available spaces: {avail_str} (omit -s to search all spaces)."
    )
    return (tuple(matched), (warn,))


def ensure_snapshot_ready(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    cfg: AstConfig,
    req_spaces: Sequence[str],
    *,
    force_sync: bool,
) -> tuple[tuple[str, ...], bool, int]:
    """Tri-state lock-free catch-up before opening a WAL read snapshot."""
    with prof_scope(ctx, "Ast/EnsureSnapshotReady"):
        configured_spaces = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
        target_spaces = expand_union_target_spaces(
            normalize_space_ids(req_spaces, fallback=configured_spaces),
            configured_spaces,
        )
        if not target_spaces:
            return ((), False, 0)

        if force_sync:
            out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=target_spaces, rebuild=False))
            if not out.ok:
                err = out.error
                if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                    _sg, dirty_counts, _sf = _read_space_dirty_counts(
                        ctx, registry, target_spaces, indexed_watermarks=None
                    )
                    return (target_spaces, True, sum(dirty_counts.values()))
                msg = err.message if err is not None else "AST catch-up sync failed"
                code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
                raise YscbError(code, msg)
            return (target_spaces, False, 0)

        indexed_gens: Optional[dict[str, int]] = None
        config_drifted = False
        if store.db_exists(ctx.vfs):
            db = store.get_or_open()
            with db.read_snapshot() as r_wm:
                ast_gen = int(r_wm.committed_gen().value)
                stored_cfg_hash = get_meta(r_wm, _META_CONFIG_HASH_KEY)
                cur_cfg_hash = compute_ast_config_hash(registry, registry.spaces or cfg.default_spaces)
                config_drifted = stored_cfg_hash is not None and stored_cfg_hash != cur_cfg_hash
                if ast_gen > 0 and not config_drifted:
                    wms = r_wm.list_watermarks()
                    indexed_gens = {sp_id: int(wms.get(_space_watermark_key(sp_id), "0")) for sp_id in target_spaces}

        space_gens, dirty_counts, space_files = _read_space_dirty_counts(
            ctx, registry, target_spaces, indexed_watermarks=indexed_gens
        )
        zero_gen_spaces = [sp_id for sp_id in target_spaces if space_gens.get(sp_id, 0) == 0]
        if zero_gen_spaces:
            if len(zero_gen_spaces) >= 2:
                try:
                    ctx.spaces.scan_many(zero_gen_spaces)
                except YscbError as exc:
                    if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        raise
                    for sp_id in zero_gen_spaces:
                        try:
                            ctx.spaces.scan(sp_id)
                        except YscbError as sub_exc:
                            if sub_exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                                raise
            else:
                try:
                    ctx.spaces.scan(zero_gen_spaces[0])
                except YscbError as exc:
                    if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        raise
            space_gens, dirty_counts, space_files = _read_space_dirty_counts(
                ctx, registry, target_spaces, indexed_watermarks=indexed_gens
            )

        pending_dirty = sum(dirty_counts.values())
        if config_drifted:
            total_configured_files = 0
            extra_spaces = [sp_id for sp_id in configured_spaces if sp_id not in space_files]
            for sp_id in configured_spaces:
                if sp_id in space_files:
                    total_configured_files += space_files[sp_id]
            if extra_spaces:
                if len(extra_spaces) >= 2:
                    try:
                        for st_sp in ctx.spaces.status_many(extra_spaces):
                            total_configured_files += int(st_sp.file_count)
                        extra_spaces = []
                    except YscbError as exc:
                        if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                            raise
                for sp_id in extra_spaces:
                    try:
                        st_sp = ctx.spaces.status(sp_id)
                        total_configured_files += int(st_sp.file_count)
                    except YscbError as exc:
                        if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                            raise
            effective_dirty = max(pending_dirty, total_configured_files)
            if cfg.auto_sync_max_dirty_files > 0 and effective_dirty <= cfg.auto_sync_max_dirty_files:
                out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=(), rebuild=False))
                if not out.ok:
                    err = out.error
                    if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                        return (target_spaces, True, effective_dirty)
                    msg = err.message if err is not None else "AST catch-up sync failed"
                    code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
                    raise YscbError(code, msg)
                return (target_spaces, False, 0)
            return (target_spaces, True, effective_dirty)

        need_sync = 1 <= pending_dirty <= cfg.auto_sync_max_dirty_files
        if need_sync:
            out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput(spaces=target_spaces, rebuild=False))
            if not out.ok:
                err = out.error
                if err is not None and err.code == ErrorCode.TASK_PREEMPTED:
                    return (target_spaces, True, pending_dirty)
                msg = err.message if err is not None else "AST catch-up sync failed"
                code = err.code if err is not None else ErrorCode.BUSINESS_FAILURE
                raise YscbError(code, msg)
            return (target_spaces, False, 0)
        if pending_dirty > cfg.auto_sync_max_dirty_files:
            return (target_spaces, True, pending_dirty)
        return (target_spaces, False, 0)


@dataclass(frozen=True, slots=True)
class PreparedL1Query:
    """Normalized L1 snapshot readiness state shared by query_nodes and traverse_edges."""

    ready: bool
    target_spaces: tuple[str, ...]
    ast_gen: int
    is_stale: bool
    pending: int
    warnings: tuple[str, ...]


def prepare_l1_query_state(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    cfg: AstConfig,
    spaces: tuple[str, ...],
    *,
    force_sync: bool,
) -> PreparedL1Query:
    """Validate requested spaces and ensure L1 snapshot readiness with zero-DB fast path."""
    valid_spaces, space_warnings = validate_requested_spaces(registry, cfg, spaces)
    if spaces and not valid_spaces:
        ast_gen = 0
        if store.db_exists(ctx.vfs):
            with store.get_or_open().read_snapshot() as r_gen:
                ast_gen = int(r_gen.committed_gen().value)
        return PreparedL1Query(False, (), ast_gen, False, 0, space_warnings)
    target_spaces, is_stale, pending = ensure_snapshot_ready(
        ctx, store, registry, cfg, valid_spaces if spaces else (), force_sync=force_sync
    )
    if not target_spaces or not store.db_exists(ctx.vfs):
        return PreparedL1Query(False, (), 0, is_stale, pending, space_warnings)
    return PreparedL1Query(True, target_spaces, 0, is_stale, pending, space_warnings)
