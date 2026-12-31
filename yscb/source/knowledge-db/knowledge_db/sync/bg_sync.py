"""Background AST event folding and daemon doc-table sync orchestration."""

from __future__ import annotations

from collections.abc import Sequence

from core.surface.sdk import TaskContext, TaskRef
from yscb.ast.sdk import AstIndexUpdatedPayload

from ..entry_dtos import BgSyncEventBatch, KdbCleanOutput
from ..governance.frontmatter import make_doc_classifier
from ..governance.hooks import extract_contributed_spaces
from ..store.repository import KdbRepository
from .coordinator import sync_docs_workspace
from .spaces import resolve_effective_spaces

BG_SYNC_EXEC_REF: TaskRef[BgSyncEventBatch, KdbCleanOutput] = TaskRef(
    "knowledge-db.bg_sync_exec", BgSyncEventBatch, KdbCleanOutput
)


def fold_ast_events(batch: Sequence[AstIndexUpdatedPayload]) -> BgSyncEventBatch:
    """Fold coalesced AST_INDEX_UPDATED_EVENT payloads keeping only Markdown doc paths and space sets."""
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


def dispatch_bg_sync(req: BgSyncEventBatch, ctx: TaskContext) -> None:
    """Filter folded AST events against tracked doc spaces and dispatch serialized bg_sync_exec."""
    raw_spaces = extract_contributed_spaces(ctx)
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
    ctx.call(BG_SYNC_EXEC_REF, req)


def execute_bg_sync(req: BgSyncEventBatch, ctx: TaskContext, repo: KdbRepository) -> KdbCleanOutput:
    """Run serialized incremental doc-table sync under kdb:db lock without rescanning spaces or AST."""
    raw_spaces = extract_contributed_spaces(ctx)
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
