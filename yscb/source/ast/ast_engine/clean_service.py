"""Cold-only full index purge and space-scoped M:N clean service."""

from __future__ import annotations

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from .grammar_registry import GrammarRegistry, normalize_space_ids
from .linker import run_full_4pass_link
from .models import AST_INDEX_UPDATED_EVENT, AstConfig, AstIndexUpdatedPayload, CleanInput, CleanOutput
from .store import (
    DB_URI,
    AstStore,
    clean_space,
    list_matching_space_keys,
    save_status_stats_cache,
    space_key_matches_targets,
    write_edges_diff,
    write_folded_and_bindings,
)
from .store_planner import load_link_projections

_CONSUMER_ID: str = "ast"
_NON_FATAL_RESET_ERRORS: tuple[ErrorCode, ...] = (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED)


def _reset_space_cursors(ctx: TaskContext, spaces: tuple[str, ...]) -> None:
    for sp_id in spaces:
        try:
            ctx.spaces.reset_cursor(sp_id, consumer=_CONSUMER_ID)
        except YscbError as exc:
            if exc.detail.code not in _NON_FATAL_RESET_ERRORS:
                raise


def execute_clean(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    req: CleanInput,
    cfg: AstConfig,
) -> CleanOutput:
    """Purge the full AST SQLite index or selected spaces and reset consumer space cursors."""
    all_spaces = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
    if not req.spaces:
        deleted_all: tuple[str, ...] = ()
        if store.db_exists(ctx.vfs):
            db = store.get_or_open()
            with db.read_snapshot() as reader:
                deleted_all = tuple(str(r[0]) for r in reader.query_all("SELECT file_path FROM files ORDER BY file_path"))
        store.close()
        db_removed = False
        for suffix in ("", "-wal", "-shm"):
            uri = DB_URI + suffix
            if ctx.vfs.exists(uri):
                ctx.vfs.delete(uri)
                if suffix == "":
                    db_removed = True
        _reset_space_cursors(ctx, all_spaces)
        ctx.emit(
            AST_INDEX_UPDATED_EVENT,
            AstIndexUpdatedPayload(
                action="cleaned",
                ast_generation=0,
                space_generations={},
                deleted_files=deleted_all,
                spaces_cleaned=all_spaces,
            ),
        )
        return CleanOutput(purged_spaces=all_spaces, db_removed=db_removed)

    target_spaces = normalize_space_ids(req.spaces, fallback=all_spaces)
    ast_gen = 0
    deleted_files: tuple[str, ...] = ()
    reset_candidates: list[str] = [sp for sp in all_spaces if space_key_matches_targets(sp, target_spaces)]
    reset_candidates.extend(target_spaces)
    if store.db_exists(ctx.vfs):
        db = store.get_or_open()
        with db.read_snapshot() as r_wm:
            for wm_key in r_wm.list_watermarks():
                if wm_key.startswith("space_gen:"):
                    wm_sp = wm_key[len("space_gen:") :]
                    if wm_sp and space_key_matches_targets(wm_sp, target_spaces):
                        reset_candidates.append(wm_sp)
        with db.write_transaction(cancel_token=ctx.cancel_token) as tx:
            matched_db_spaces = list_matching_space_keys(tx, target_spaces)
            reset_spaces = tuple(dict.fromkeys((*matched_db_spaces, *reset_candidates)))
            deleted_files = clean_space(tx, target_spaces)
            if deleted_files:
                all_records, prev_fps = load_link_projections(tx)
                if all_records:
                    outcome = run_full_4pass_link(all_records, registry, cancel_token=ctx.cancel_token)
                    write_folded_and_bindings(tx, outcome.folded_groups, outcome.import_bindings)
                    write_edges_diff(tx, outcome.edges_by_file, prev_fps)
                else:
                    write_folded_and_bindings(tx, (), ())
                    tx.execute("DELETE FROM edges")
            for sp_id in reset_spaces:
                tx.set_watermark(f"space_gen:{sp_id}", "0")
            ast_gen = int(tx.mark_generation_bumped().value)
            save_status_stats_cache(tx, ast_gen)
    else:
        reset_spaces = tuple(dict.fromkeys(reset_candidates))
    _reset_space_cursors(ctx, reset_spaces)
    ctx.emit(
        AST_INDEX_UPDATED_EVENT,
        AstIndexUpdatedPayload(
            action="cleaned",
            ast_generation=ast_gen,
            space_generations={},
            deleted_files=deleted_files,
            spaces_cleaned=target_spaces,
        ),
    )
    return CleanOutput(purged_spaces=target_spaces, db_removed=False)
