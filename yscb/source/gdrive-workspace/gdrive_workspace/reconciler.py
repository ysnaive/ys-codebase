"""L3 5-rule hash reconciler, Model B+ routing, mass-push brake, and sparse overlay auto-evaporation."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import PurePosixPath
import time
from typing import Literal, Optional, Sequence
import uuid

from core.surface.sdk import (
    ErrorCode,
    ModuleDatabase,
    TaskContext,
    YscbError,
)
from yscb.gcp_support.sdk import GcpResumableSessionExpiredError

from sdk import ConflictItem, SyncInput, SyncOutput

from ._prof import prof_scope
from .classifier import (
    CompiledEligibilityClassifier,
    detect_case_collisions,
    encode_base_branch_dir,
    encode_branch_slug,
    is_illegal_posix_rel_path,
    is_illegal_windows_rel_path,
    normalize_nfc,
    normalize_rel_path,
)
from .config import (
    MASS_PUSH_WARN_BYTES,
    MASS_PUSH_WARN_FILES,
    PENDING_DELETED_SENTINEL,
    REMOTE_QUARANTINE_DIR,
    REMOTE_STATE_FILENAME,
    RESUMABLE_THRESHOLD_BYTES,
    GdriveWorkspaceConfig,
)
from .drive_client import DriveClient, DriveEntry
from .git_probe import (
    GitBranchState,
    detect_large_git_file_warnings,
    find_gitignored_paths,
    probe_git_branch,
    resolve_branch_keys,
)
from .quarantine import (
    backup_local_file_to_quarantine,
    make_batch_stamp,
    quarantine_local_file,
    quarantine_or_delete_remote_entry,
    resolve_workspace_uri,
)
from .remote_state import (
    RemoteWorkspaceState,
    SeqEntry,
    StateMutation,
    commit_state_mutations_with_verify,
    is_remote_state_prune_noop,
    load_canonical_remote_state_with_dups,
)
from .scanner import (
    LocalFileInfo,
    RemoteTreeSnapshot,
    emit_progress,
    hoist_workspace_roots,
    is_path_in_sync_space,
    matches_path_filter,
    probe_case_sensitive_fs,
    scan_local_workspace,
    scan_remote_tree,
)
from .state_store import (
    BaselineRow,
    UploadSessionRow,
    WatermarkSnapshot,
    clear_pending_after_verify,
    delete_baseline,
    delete_baselines_batch,
    delete_upload_session,
    enforce_rebind_fence,
    initialize_watermarks,
    load_baselines_snapshot,
    load_pending_baselines,
    load_upload_session,
    read_watermarks_snapshot,
    save_upload_session,
    update_sync_watermarks,
    upsert_baseline,
    upsert_baselines_batch,
)


def resolve_effective_remote_entry(
    branch_key: str,
    rel_path: str,
    *,
    tree: RemoteTreeSnapshot,
    remote_state: RemoteWorkspaceState,
    local_pending_delete_row: Optional[BaselineRow],
    default_branch: str = "main",
) -> tuple[Optional[DriveEntry], bool, bool]:
    """Evaluate EffectiveRemote(branch_key) = (base - active_tombstones[branch_key]) ⊕ <slug>.

    Returns (entry_or_none, is_overlay, is_tombstone_conflict_with_updated_base).
    """
    if branch_key == normalize_nfc(default_branch):
        return tree.main_files.get(rel_path), False, False

    ov = tree.overlay_files.get(rel_path)
    if ov is not None:
        return ov, True, False

    main_entry = tree.main_files.get(rel_path)
    if main_entry is None:
        return None, False, False

    deleted_main_sha: Optional[str] = None
    tomb = remote_state.get_tombstone(branch_key, rel_path)
    if tomb is not None and tomb.s is not None:
        deleted_main_sha = tomb.s
    elif (
        local_pending_delete_row is not None
        and local_pending_delete_row.is_pending_delete
        and not local_pending_delete_row.remote_is_overlay
    ):
        deleted_main_sha = local_pending_delete_row.baseline_sha256

    if deleted_main_sha is None:
        return main_entry, False, False
    if main_entry.sha256 == deleted_main_sha:
        return None, False, False
    return main_entry, False, True


def _flush_pending_baselines_step0(
    ctx: TaskContext,
    db: ModuleDatabase,
    drive: DriveClient,
    *,
    root_folder_id: str,
    active_branch: str,
    default_branch: str,
    tree: RemoteTreeSnapshot,
    remote_state: RemoteWorkspaceState,
) -> RemoteWorkspaceState:
    """Step 0: flush crash-leftover pending_pushed_sha markers for active/base branches before main reconcile."""
    pending = load_pending_baselines(db)
    if not pending:
        return remote_state
    base_branch = normalize_nfc(default_branch)
    eligible_branches = {base_branch, active_branch}
    mutations: list[StateMutation] = []
    clear_stale: list[tuple[str, str, int, bool]] = []
    to_commit: list[tuple[str, str, bool]] = []

    for row in pending:
        if row.branch not in eligible_branches:
            continue
        r_entry, r_is_ov, _ = resolve_effective_remote_entry(
            row.branch,
            row.rel_path,
            tree=tree,
            remote_state=remote_state,
            local_pending_delete_row=None,
            default_branch=base_branch,
        )
        r_sha = r_entry.sha256 if r_entry is not None else None
        m_entry = remote_state.get_pushed(row.branch, row.rel_path)
        if row.is_pending_delete:
            if row.branch == base_branch:
                is_stale = m_entry is not None and m_entry.q > row.seen_seq and r_sha is not None
            else:
                is_stale = (
                    m_entry is not None
                    and m_entry.q > row.seen_seq
                    and (r_is_ov or (r_sha is not None and r_sha != row.baseline_sha256))
                )
            if is_stale:
                clear_stale.append((row.branch, row.rel_path, row.seen_seq, True))
                continue
        elif m_entry is not None and m_entry.q > row.seen_seq and r_sha != row.pending_pushed_sha:
            clear_stale.append((row.branch, row.rel_path, row.seen_seq, False))
            continue
        if row.is_pending_delete:
            mutations.append(StateMutation(kind="pushed", branch=row.branch, rel_path=row.rel_path, sha256=None))
            if row.branch != base_branch and not row.remote_is_overlay and row.baseline_sha256:
                mutations.append(
                    StateMutation(kind="tombstone", branch=row.branch, rel_path=row.rel_path, sha256=row.baseline_sha256)
                )
            to_commit.append((row.branch, row.rel_path, True))
        else:
            mutations.append(
                StateMutation(kind="pushed", branch=row.branch, rel_path=row.rel_path, sha256=row.pending_pushed_sha)
            )
            to_commit.append((row.branch, row.rel_path, False))

    if clear_stale:
        clear_pending_after_verify(db, clear_stale)
    if not mutations:
        return remote_state

    new_state, assigned = commit_state_mutations_with_verify(
        ctx,
        drive,
        root_folder_id=root_folder_id,
        mutations=mutations,
        active_branch=active_branch,
        default_branch=base_branch,
    )
    committed = [
        (b, p, assigned[("pushed", b, p)], was_del)
        for b, p, was_del in to_commit
        if ("pushed", b, p) in assigned
    ]
    clear_pending_after_verify(db, committed)
    return new_state


def _ensure_remote_parent_chain(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    root_folder_id: str,
    cfg: GdriveWorkspaceConfig,
    branch_key: str,
    rel_path: str,
    tree: RemoteTreeSnapshot,
    folder_cache: dict[tuple[str, str], str],
) -> str:
    """Lazily create <repo_dir>/<base_dir>/ or <repo_dir>/<slug>/ and intermediate parent folders for rel_path."""
    repo_id = tree.repo_folder_id
    if not repo_id:
        repo_id = drive.ensure_folder(ctx, root_folder_id, cfg.repo_dir)
        tree.repo_folder_id = repo_id
        if repo_id not in tree.managed_folder_ids:
            tree.managed_folder_ids.append(repo_id)

    base_branch = normalize_nfc(cfg.default_branch)
    if branch_key == base_branch:
        base_id = tree.main_folder_id
        if not base_id:
            base_id = drive.ensure_folder(ctx, repo_id, encode_base_branch_dir(base_branch))
            tree.main_folder_id = base_id
    else:
        base_id = tree.active_overlay_folder_id
        if not base_id:
            slug = encode_branch_slug(branch_key)
            base_id = drive.ensure_folder(ctx, repo_id, slug)
            tree.active_overlay_folder_id = base_id

    parent_rel = PurePosixPath(rel_path).parent
    cur_id = base_id
    if str(parent_rel) not in ("", "."):
        acc = ""
        for seg in parent_rel.parts:
            acc = f"{acc}/{seg}" if acc else seg
            cache_key = (branch_key, acc)
            cached = folder_cache.get(cache_key)
            if cached:
                cur_id = cached
            else:
                cur_id = drive.ensure_folder(ctx, cur_id, seg)
                folder_cache[cache_key] = cur_id
    return cur_id


def _upload_with_resumable_session(
    ctx: TaskContext,
    db: ModuleDatabase,
    drive: DriveClient,
    *,
    branch_key: str,
    rel_path: str,
    local_info: LocalFileInfo,
    parent_id: str,
    existing_entry: Optional[DriveEntry],
    expected_remote_sha: Optional[str],
) -> DriveEntry:
    """Upload file with resumable session validation (local hash drift + remote drift + 404/410 recovery)."""
    name = PurePosixPath(rel_path).name
    src_uri = str(resolve_workspace_uri(ctx, rel_path))
    existing_id = existing_entry.file_id if existing_entry is not None else None
    resume_uri: Optional[str] = None

    if local_info.size_bytes > RESUMABLE_THRESHOLD_BYTES:
        sess = load_upload_session(db, branch_key, rel_path)
        if sess is not None:
            valid = sess.local_sha256 == local_info.sha256
            if valid and sess.remote_file_id:
                if existing_id is None or sess.remote_file_id != existing_id:
                    valid = False
                else:
                    try:
                        cur_r = drive.get_file(ctx, sess.remote_file_id)
                        valid = (
                            (not cur_r.trashed)
                            and (parent_id in cur_r.parents)
                            and (cur_r.sha256 == sess.expected_remote_sha256)
                        )
                    except YscbError:
                        valid = False
            elif valid and sess.remote_file_id is None:
                found = drive.list_children(ctx, parent_id, name=name)
                valid = len(found) == 0
            if valid:
                resume_uri = sess.session_uri
            else:
                delete_upload_session(db, branch_key, rel_path)

    def _record_session(uri: str) -> None:
        save_upload_session(
            db,
            UploadSessionRow(
                branch=branch_key,
                rel_path=rel_path,
                local_sha256=local_info.sha256,
                expected_remote_sha256=expected_remote_sha,
                remote_file_id=existing_id,
                session_uri=uri,
                created_at_ms=int(time.time() * 1000),
            ),
        )

    on_created = _record_session if local_info.size_bytes > RESUMABLE_THRESHOLD_BYTES else None
    try:
        uploaded = drive.upload_file(
            ctx,
            src_uri=src_uri,
            parent_id=parent_id,
            name=name,
            existing_file_id=existing_id,
            resume_session_uri=resume_uri,
            on_session_created=on_created,
        )
    except GcpResumableSessionExpiredError:
        delete_upload_session(db, branch_key, rel_path)
        uploaded = drive.upload_file(
            ctx,
            src_uri=src_uri,
            parent_id=parent_id,
            name=name,
            existing_file_id=existing_id,
            resume_session_uri=None,
            on_session_created=on_created,
        )
    delete_upload_session(db, branch_key, rel_path)
    return uploaded


def _check_mass_push_brake(
    push_candidates: list[tuple[str, LocalFileInfo]],
    *,
    yes: bool,
    dry_run: bool,
) -> None:
    """Deterministic non-TTY mass-push brake (>500 files or >500 MiB) listing top 5 folders."""
    if yes or dry_run:
        return
    total_files = len(push_candidates)
    total_bytes = sum(info.size_bytes for _, info in push_candidates)
    if total_files <= MASS_PUSH_WARN_FILES and total_bytes <= MASS_PUSH_WARN_BYTES:
        return
    by_dir: dict[str, list[int]] = {}
    for _bk, info in push_candidates:
        top = info.rel_path.split("/", 1)[0] if "/" in info.rel_path else "(root)"
        stat_pair = by_dir.setdefault(top, [0, 0])
        stat_pair[0] += 1
        stat_pair[1] += info.size_bytes
    top5 = sorted(by_dir.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))[:5]
    summary = ", ".join(f"{d} ({cnt} files, {sz / (1024 * 1024):.1f} MiB)" for d, (cnt, sz) in top5)
    raise YscbError(
        ErrorCode.SECURITY_GATED,
        f"Mass upload brake triggered: {total_files} file(s), {total_bytes / (1024 * 1024):.1f} MiB planned. "
        f"Top folders: {summary}. Review with 'yscb gdrive-workspace sync --dry-run' or re-run with '--confirm-large'.",
    )


def classify_three_way(
    *,
    l_sha: Optional[str],
    r_sha: Optional[str],
    eff_b_sha: Optional[str],
    seen_seq: int,
    m_entry: Optional[SeqEntry],
    tombstone_conflict: bool,
) -> Literal["equal", "fast_forward", "local_only", "remote_only", "conflict"]:
    """Evaluate 5-tier pure-hash reconciliation rule table."""
    if tombstone_conflict:
        return "conflict"
    if l_sha == r_sha:
        return "equal"
    if m_entry is not None and seen_seq < m_entry.q and l_sha == m_entry.s and r_sha != l_sha:
        return "fast_forward"
    if eff_b_sha == r_sha and l_sha != eff_b_sha:
        return "local_only"
    if eff_b_sha == l_sha and r_sha != eff_b_sha:
        return "remote_only"
    return "conflict"


def _download_with_protection(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    entry: DriveEntry,
    rel_path: str,
) -> tuple[bool, Optional[str]]:
    """Download remote file to its resolved workspace URI; returns (ok, actual_sha256). Protected files return (False, None)."""
    if rel_path == ".gitignore":
        return False, None
    try:
        dst_uri = str(resolve_workspace_uri(ctx, rel_path))
        sha = drive.download_file_to_vfs(ctx, entry.file_id, dst_uri, expected_sha256=entry.sha256)
        return True, sha
    except YscbError as exc:
        if exc.detail.code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED):
            return False, None
        raise


def _quarantine_local_with_protection(
    ctx: TaskContext,
    rel_path: str,
    *,
    batch_stamp: str,
    delete: bool = False,
) -> Literal["moved", "absent", "protected"]:
    """Quarantine or unlink a workspace file while treating .gitignore and READONLY/ACCESS_DENIED as protected skip."""
    if rel_path == ".gitignore":
        return "protected"
    try:
        moved = quarantine_local_file(ctx, rel_path, batch_stamp=batch_stamp, delete=delete)
        return "moved" if moved else "absent"
    except YscbError as exc:
        if exc.detail.code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED):
            return "protected"
        raise


def _has_casefold_candidates(paths: Sequence[str]) -> bool:
    """O(N) pure-memory check whether any two distinct paths share a casefolded name."""
    seen: set[str] = set()
    for p in paths:
        cf = p.casefold()
        if cf in seen:
            return True
        seen.add(cf)
    return False


def compute_precheck_blocks(
    ctx: TaskContext,
    *,
    active_branch: str,
    base_branch: str,
    target_paths: Sequence[str],
    collision_universe: Sequence[str],
    local_files: dict[str, LocalFileInfo],
    path_to_branch: dict[str, str],
    tree: RemoteTreeSnapshot,
    case_sensitive_fs: Optional[bool] = None,
) -> tuple[set[str], list[ConflictItem]]:
    """Shared pre-check computing blocked paths (duplicates, duplicate folder descendants, case collisions, route shadows)."""
    extra_conflicts: list[ConflictItem] = []
    blocked_paths: set[str] = {c.rel_path for c in tree.duplicate_conflicts}
    if tree.duplicate_dir_prefixes:
        dir_prefixes = tuple(f"{d}/" for d in tree.duplicate_dir_prefixes)
        for p in target_paths:
            if p.startswith(dir_prefixes):
                blocked_paths.add(p)

    if _has_casefold_candidates(collision_universe):
        fs_case_sensitive = case_sensitive_fs if case_sensitive_fs is not None else probe_case_sensitive_fs(ctx)
        target_set = set(target_paths)
        for _k, colliding in detect_case_collisions(
            active_branch, collision_universe, case_sensitive_fs=fs_case_sensitive
        ).items():
            if not any(cp in target_set for cp in colliding):
                continue
            for cp in colliding:
                blocked_paths.add(cp)
                if cp in target_set:
                    extra_conflicts.append(
                        ConflictItem(
                            branch_key=path_to_branch.get(cp, active_branch),
                            rel_path=cp,
                            kind="CASE_COLLISION",
                            local_sha256=local_files[cp].sha256 if cp in local_files else None,
                            remote_sha256=None,
                            remediation=f"Case collision on case-insensitive disk among {list(colliding)}; rename in Drive or locally.",
                        )
                    )

    if active_branch != base_branch:
        for p in target_paths:
            if path_to_branch.get(p) == base_branch and p in tree.overlay_files:
                blocked_paths.add(p)
                extra_conflicts.append(
                    ConflictItem(
                        branch_key=active_branch,
                        rel_path=p,
                        kind="ROUTE_SHADOW",
                        local_sha256=local_files[p].sha256 if p in local_files else None,
                        remote_sha256=tree.overlay_files[p].sha256,
                        remediation=f"'{p}' is routed to {base_branch}/ locally via .gitignore but exists in branch overlay; align .gitignore.",
                    )
                )
    return blocked_paths, extra_conflicts


def _prune_empty_overlay_subtree(
    ctx: TaskContext,
    drive: DriveClient,
    folder_id: str,
    *,
    is_root: bool = False,
    depth: int = 0,
) -> bool:
    """Bottom-up prune truly empty nested subfolders under a branch overlay; returns True iff folder_id is now empty/trashed."""
    if depth > 64:
        return False
    children = drive.list_children(ctx, folder_id)
    all_empty = True
    for ch in children:
        if not ch.is_folder:
            all_empty = False
            continue
        child_empty = _prune_empty_overlay_subtree(ctx, drive, ch.file_id, is_root=False, depth=depth + 1)
        if child_empty and ch.can_trash and not ch.trashed:
            drive.trash_file(ctx, ch.file_id)
        else:
            all_empty = False
    if not is_root:
        return all_empty
    if not all_empty:
        return False
    ov_meta = drive.get_file(ctx, folder_id)
    if ov_meta.can_trash and not ov_meta.trashed:
        drive.trash_file(ctx, folder_id)
        return True
    return False


@dataclass(frozen=True, slots=True)
class _PlannedItem:
    """Single reconciled file decision produced by the plan pass."""

    rel_path: str
    branch_key: str
    rule: Literal["equal", "fast_forward", "local_only", "remote_only", "conflict"]
    local_info: Optional[LocalFileInfo]
    remote_entry: Optional[DriveEntry]
    remote_is_overlay: bool
    baseline_row: Optional[BaselineRow]
    pushed_entry: Optional[SeqEntry]


@dataclass(slots=True)
class _ReconcileExecContext:
    """Mutable counters and accumulators shared across reconcile action handlers."""

    ctx: TaskContext
    db: ModuleDatabase
    drive: DriveClient
    cfg: GdriveWorkspaceConfig
    req: SyncInput
    root_id: str
    base_branch: str
    eff_is_windows: bool
    can_write_remote: bool
    can_write_local: bool
    batch_stamp: str
    tree: RemoteTreeSnapshot
    remote_state: RemoteWorkspaceState
    gitignored_set: frozenset[str]
    total_actions: int
    folder_cache: dict[tuple[str, str], str]
    quarantine_folder_cache: dict[tuple[str, str], str]
    conflicts: list[ConflictItem]
    action_done: int = 0
    pushed_count: int = 0
    pulled_count: int = 0
    quarantined_count: int = 0
    deleted_count: int = 0
    evaporated_count: int = 0
    skipped_direction_count: int = 0
    skipped_illegal: list[str] = field(default_factory=list)
    skipped_protected: list[str] = field(default_factory=list)
    state_mutations: list[StateMutation] = field(default_factory=list)
    pending_to_commit: list[tuple[str, str, bool]] = field(default_factory=list)
    equal_upserts: list[BaselineRow] = field(default_factory=list)
    equal_deletes: list[tuple[str, str]] = field(default_factory=list)
    deferred_evaporations: list[tuple[str, str]] = field(default_factory=list)


def _apply_equal_rule(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    p, bk = item.rel_path, item.branch_key
    l_sha = item.local_info.sha256 if item.local_info is not None else None
    r_sha = item.remote_entry.sha256 if item.remote_entry is not None else None
    b_row = item.baseline_row
    m_q = item.pushed_entry.q if item.pushed_entry is not None else 0
    seen_seq = b_row.seen_seq if b_row is not None else 0

    if l_sha is None:
        if (not ex.req.dry_run) and b_row is not None and not b_row.is_pending_delete and b_row.pending_pushed_sha is None:
            ex.equal_deletes.append((bk, p))
        return

    evap_main_ent: Optional[DriveEntry] = None
    if ex.can_write_remote and bk != ex.base_branch and item.remote_is_overlay and item.remote_entry is not None and item.remote_entry.can_trash:
        cand_main = ex.tree.main_files.get(p)
        if cand_main is not None and cand_main.sha256 == r_sha:
            evap_main_ent = cand_main

    if not ex.req.dry_run:
        if ex.can_write_remote:
            need_pend = l_sha if item.pushed_entry is None else None
        else:
            need_pend = b_row.pending_pushed_sha if b_row is not None else None
        new_row = BaselineRow(
            branch=bk,
            rel_path=p,
            baseline_sha256=l_sha,
            seen_seq=max(seen_seq, m_q),
            remote_file_id=(
                evap_main_ent.file_id
                if evap_main_ent is not None
                else (item.remote_entry.file_id if item.remote_entry is not None else None)
            ),
            remote_is_overlay=(False if evap_main_ent is not None else item.remote_is_overlay),
            pending_pushed_sha=need_pend,
        )
        if b_row != new_row:
            ex.equal_upserts.append(new_row)
        if ex.can_write_remote and need_pend is not None:
            ex.state_mutations.append(StateMutation("pushed", bk, p, l_sha))
            ex.pending_to_commit.append((bk, p, False))

    if evap_main_ent is not None and item.remote_entry is not None:
        tomb_cur = ex.remote_state.get_tombstone(bk, p)
        if tomb_cur is not None and tomb_cur.s is not None:
            ex.state_mutations.append(StateMutation("tombstone", bk, p, None))
            ex.deferred_evaporations.append((p, item.remote_entry.file_id))
        else:
            with prof_scope(ex.ctx, "Gdws/Reconcile/Evaporate"):
                ex.drive.trash_file(ex.ctx, item.remote_entry.file_id)
            ex.tree.overlay_files.pop(p, None)
            ex.evaporated_count += 1


def _apply_remote_to_local_rule(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    if ex.req.direction == "push":
        ex.skipped_direction_count += 1
        return
    p, bk = item.rel_path, item.branch_key
    r_entry = item.remote_entry
    b_row = item.baseline_row
    m_q = item.pushed_entry.q if item.pushed_entry is not None else 0
    seen_seq = b_row.seen_seq if b_row is not None else 0

    if r_entry is not None:
        if (ex.eff_is_windows and is_illegal_windows_rel_path(p)) or is_illegal_posix_rel_path(p):
            ex.skipped_illegal.append(p)
            return
        if ex.can_write_local:
            ex.action_done += 1
            emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"pull {p}")
            if item.rule == "fast_forward" and item.local_info is not None and (p in ex.gitignored_set) and not ex.req.delete:
                with prof_scope(ex.ctx, "Gdws/Reconcile/QuarantineLocal"):
                    backup_local_file_to_quarantine(ex.ctx, p, batch_stamp=ex.batch_stamp)
                ex.quarantined_count += 1
            with prof_scope(ex.ctx, "Gdws/Reconcile/Download"):
                ok_dl, dl_sha = _download_with_protection(ex.ctx, ex.drive, entry=r_entry, rel_path=p)
            if not ok_dl:
                ex.skipped_protected.append(p)
                return
            upsert_baseline(
                ex.db,
                BaselineRow(
                    branch=bk, rel_path=p, baseline_sha256=dl_sha or r_entry.sha256 or "",
                    seen_seq=max(seen_seq, m_q), remote_file_id=r_entry.file_id,
                    remote_is_overlay=item.remote_is_overlay, pending_pushed_sha=None,
                ),
            )
        ex.pulled_count += 1
        return

    if p == ".gitignore":
        ex.skipped_protected.append(p)
        return
    if ex.can_write_local:
        ex.action_done += 1
        emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"remove {p}")
        with prof_scope(ex.ctx, "Gdws/Reconcile/QuarantineLocal"):
            q_status = _quarantine_local_with_protection(ex.ctx, p, batch_stamp=ex.batch_stamp, delete=ex.req.delete)
        if q_status == "protected":
            ex.skipped_protected.append(p)
            return
        if q_status == "moved":
            if ex.req.delete:
                ex.deleted_count += 1
            else:
                ex.quarantined_count += 1
        if b_row is not None and not b_row.is_pending_delete:
            delete_baseline(ex.db, bk, p)
    else:
        if ex.req.delete:
            ex.deleted_count += 1
        else:
            ex.quarantined_count += 1


def _apply_local_to_remote_rule(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    if ex.req.direction == "pull":
        ex.skipped_direction_count += 1
        return
    p, bk = item.rel_path, item.branch_key
    l_info = item.local_info
    r_entry = item.remote_entry
    b_row = item.baseline_row
    seen_seq = b_row.seen_seq if b_row is not None else 0

    if l_info is not None:
        if ex.can_write_remote:
            ex.action_done += 1
            emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"push {p}")
            target_existing = r_entry if (bk == ex.base_branch or item.remote_is_overlay) else None
            with prof_scope(ex.ctx, "Gdws/Reconcile/Upload"):
                parent_id = _ensure_remote_parent_chain(
                    ex.ctx, ex.drive, root_folder_id=ex.root_id, cfg=ex.cfg,
                    branch_key=bk, rel_path=p, tree=ex.tree, folder_cache=ex.folder_cache,
                )
                uploaded = _upload_with_resumable_session(
                    ex.ctx, ex.db, ex.drive, branch_key=bk, rel_path=p, local_info=l_info,
                    parent_id=parent_id, existing_entry=target_existing,
                    expected_remote_sha=target_existing.sha256 if target_existing is not None else None,
                )
            if bk != ex.base_branch:
                ex.tree.overlay_files[p] = uploaded
            upsert_baseline(
                ex.db,
                BaselineRow(
                    branch=bk, rel_path=p, baseline_sha256=l_info.sha256, seen_seq=seen_seq,
                    remote_file_id=uploaded.file_id, remote_is_overlay=(bk != ex.base_branch),
                    pending_pushed_sha=l_info.sha256,
                ),
            )
            ex.state_mutations.append(StateMutation("pushed", bk, p, l_info.sha256))
            if bk != ex.base_branch:
                tomb_prev = ex.remote_state.get_tombstone(bk, p)
                if tomb_prev is not None and tomb_prev.s is not None:
                    ex.state_mutations.append(StateMutation("tombstone", bk, p, None))
            ex.pending_to_commit.append((bk, p, False))
        ex.pushed_count += 1
        return

    if ex.can_write_remote:
        ex.action_done += 1
        emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"remote-remove {p}")
        if r_entry is not None and (bk == ex.base_branch or item.remote_is_overlay):
            with prof_scope(ex.ctx, "Gdws/Reconcile/QuarantineRemote"):
                was_del, _ = quarantine_or_delete_remote_entry(
                    ex.ctx, ex.drive, root_folder_id=ex.root_id, entry=r_entry,
                    rel_path=p, batch_stamp=ex.batch_stamp, delete=ex.req.delete,
                    folder_cache=ex.quarantine_folder_cache,
                )
            if item.remote_is_overlay:
                ex.tree.overlay_files.pop(p, None)
            if was_del:
                ex.deleted_count += 1
            else:
                ex.quarantined_count += 1
        r_sha = r_entry.sha256 if r_entry is not None else None
        main_ent = ex.tree.main_files.get(p) if bk != ex.base_branch else None
        needs_tombstone = (bk != ex.base_branch) and (main_ent is not None) and bool(main_ent.sha256)
        orig_b = (
            (main_ent.sha256 or "")
            if needs_tombstone and main_ent is not None
            else (b_row.baseline_sha256 if b_row is not None else (r_sha or ""))
        )
        upsert_baseline(
            ex.db,
            BaselineRow(
                branch=bk, rel_path=p, baseline_sha256=orig_b, seen_seq=seen_seq,
                remote_file_id=r_entry.file_id if r_entry is not None else None,
                remote_is_overlay=(False if needs_tombstone else item.remote_is_overlay),
                pending_pushed_sha=PENDING_DELETED_SENTINEL,
            ),
        )
        ex.state_mutations.append(StateMutation("pushed", bk, p, None))
        if needs_tombstone:
            ex.state_mutations.append(StateMutation("tombstone", bk, p, orig_b))
        ex.pending_to_commit.append((bk, p, True))
    elif r_entry is not None and (bk == ex.base_branch or item.remote_is_overlay):
        if ex.req.delete:
            ex.deleted_count += 1
        else:
            ex.quarantined_count += 1


def _apply_prefer_local(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    p, bk = item.rel_path, item.branch_key
    l_info, r_entry, b_row = item.local_info, item.remote_entry, item.baseline_row
    seen_seq = b_row.seen_seq if b_row is not None else 0
    if ex.can_write_remote:
        ex.action_done += 1
        emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"prefer-local {p}")
        if r_entry is not None and (bk == ex.base_branch or item.remote_is_overlay):
            with prof_scope(ex.ctx, "Gdws/Reconcile/QuarantineRemote"):
                was_del, _ = quarantine_or_delete_remote_entry(
                    ex.ctx, ex.drive, root_folder_id=ex.root_id, entry=r_entry,
                    rel_path=p, batch_stamp=ex.batch_stamp, delete=ex.req.delete,
                    folder_cache=ex.quarantine_folder_cache,
                )
            if item.remote_is_overlay:
                ex.tree.overlay_files.pop(p, None)
            if was_del:
                ex.deleted_count += 1
            else:
                ex.quarantined_count += 1
        if l_info is not None:
            with prof_scope(ex.ctx, "Gdws/Reconcile/PreferUpload"):
                parent_id = _ensure_remote_parent_chain(
                    ex.ctx, ex.drive, root_folder_id=ex.root_id, cfg=ex.cfg,
                    branch_key=bk, rel_path=p, tree=ex.tree, folder_cache=ex.folder_cache,
                )
                uploaded = _upload_with_resumable_session(
                    ex.ctx, ex.db, ex.drive, branch_key=bk, rel_path=p, local_info=l_info,
                    parent_id=parent_id, existing_entry=None, expected_remote_sha=None,
                )
            if bk != ex.base_branch:
                ex.tree.overlay_files[p] = uploaded
            upsert_baseline(
                ex.db,
                BaselineRow(
                    branch=bk, rel_path=p, baseline_sha256=l_info.sha256, seen_seq=seen_seq,
                    remote_file_id=uploaded.file_id, remote_is_overlay=(bk != ex.base_branch),
                    pending_pushed_sha=l_info.sha256,
                ),
            )
            ex.state_mutations.append(StateMutation("pushed", bk, p, l_info.sha256))
            if bk != ex.base_branch:
                ex.state_mutations.append(StateMutation("tombstone", bk, p, None))
            ex.pending_to_commit.append((bk, p, False))
            ex.pushed_count += 1
        else:
            r_sha = r_entry.sha256 if r_entry is not None else None
            main_ent = ex.tree.main_files.get(p) if bk != ex.base_branch else None
            needs_tombstone = (bk != ex.base_branch) and (main_ent is not None) and bool(main_ent.sha256)
            orig_b = (
                (main_ent.sha256 or "")
                if needs_tombstone and main_ent is not None
                else (r_sha or (b_row.baseline_sha256 if b_row is not None else ""))
            )
            upsert_baseline(
                ex.db,
                BaselineRow(
                    branch=bk, rel_path=p, baseline_sha256=orig_b, seen_seq=seen_seq,
                    remote_file_id=None, remote_is_overlay=(False if needs_tombstone else item.remote_is_overlay),
                    pending_pushed_sha=PENDING_DELETED_SENTINEL,
                ),
            )
            ex.state_mutations.append(StateMutation("pushed", bk, p, None))
            if needs_tombstone:
                ex.state_mutations.append(StateMutation("tombstone", bk, p, orig_b))
            ex.pending_to_commit.append((bk, p, True))
    elif ex.req.dry_run and ex.req.direction in ("both", "push"):
        if r_entry is not None and (bk == ex.base_branch or item.remote_is_overlay):
            if ex.req.delete:
                ex.deleted_count += 1
            else:
                ex.quarantined_count += 1
        if l_info is not None:
            ex.pushed_count += 1


def _apply_prefer_remote(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    p, bk = item.rel_path, item.branch_key
    l_info, r_entry, b_row = item.local_info, item.remote_entry, item.baseline_row
    m_q = item.pushed_entry.q if item.pushed_entry is not None else 0
    seen_seq = b_row.seen_seq if b_row is not None else 0

    if r_entry is not None and (
        (ex.eff_is_windows and is_illegal_windows_rel_path(p)) or is_illegal_posix_rel_path(p)
    ):
        ex.skipped_illegal.append(p)
        return
    if p == ".gitignore":
        ex.skipped_protected.append(p)
        return
    if ex.can_write_local:
        ex.action_done += 1
        emit_progress(ex.ctx, "sync", ex.action_done, ex.total_actions, f"prefer-remote {p}")
        if r_entry is not None:
            staging_uri = f"storage.local://@/staging/prefer_{uuid.uuid4().hex}.tmp"
            try:
                with prof_scope(ex.ctx, "Gdws/Reconcile/PreferDownload"):
                    dl_sha = ex.drive.download_file_to_vfs(
                        ex.ctx, r_entry.file_id, staging_uri, expected_sha256=r_entry.sha256
                    )
                if l_info is not None:
                    with prof_scope(ex.ctx, "Gdws/Reconcile/QuarantineLocal"):
                        q_status = _quarantine_local_with_protection(ex.ctx, p, batch_stamp=ex.batch_stamp, delete=ex.req.delete)
                    if q_status == "protected":
                        ex.skipped_protected.append(p)
                        return
                    if q_status == "moved":
                        if ex.req.delete:
                            ex.deleted_count += 1
                        else:
                            ex.quarantined_count += 1
                dst_uri = str(resolve_workspace_uri(ex.ctx, p))
                try:
                    ex.ctx.vfs.move(staging_uri, dst_uri)
                except YscbError as exc:
                    if exc.detail.code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED):
                        ex.skipped_protected.append(p)
                        return
                    raise
                upsert_baseline(
                    ex.db,
                    BaselineRow(
                        branch=bk, rel_path=p, baseline_sha256=dl_sha or r_entry.sha256 or "",
                        seen_seq=max(seen_seq, m_q), remote_file_id=r_entry.file_id,
                        remote_is_overlay=item.remote_is_overlay, pending_pushed_sha=None,
                    ),
                )
                if ex.can_write_remote and bk != ex.base_branch:
                    tomb_cur = ex.remote_state.get_tombstone(bk, p)
                    if tomb_cur is not None and tomb_cur.s is not None:
                        ex.state_mutations.append(StateMutation("tombstone", bk, p, None))
                ex.pulled_count += 1
            finally:
                if ex.ctx.vfs.exists(staging_uri):
                    ex.ctx.vfs.delete(staging_uri)
        else:
            if l_info is not None:
                q_status = _quarantine_local_with_protection(ex.ctx, p, batch_stamp=ex.batch_stamp, delete=ex.req.delete)
                if q_status == "protected":
                    ex.skipped_protected.append(p)
                    return
                if q_status == "moved":
                    if ex.req.delete:
                        ex.deleted_count += 1
                    else:
                        ex.quarantined_count += 1
            if b_row is not None and not b_row.is_pending_delete:
                delete_baseline(ex.db, bk, p)
    elif ex.req.dry_run and ex.req.direction in ("both", "pull"):
        if l_info is not None:
            if ex.req.delete:
                ex.deleted_count += 1
            else:
                ex.quarantined_count += 1
        if r_entry is not None:
            ex.pulled_count += 1


def _apply_conflict_rule(ex: _ReconcileExecContext, item: _PlannedItem) -> None:
    if ex.req.prefer is None:
        l_sha = item.local_info.sha256 if item.local_info is not None else None
        r_sha = item.remote_entry.sha256 if item.remote_entry is not None else None
        ex.conflicts.append(
            ConflictItem(
                branch_key=item.branch_key,
                rel_path=item.rel_path,
                kind="CONTENT_CONFLICT",
                local_sha256=l_sha,
                remote_sha256=r_sha,
                remediation=f'Run "yscb gdrive-workspace sync \\"{item.rel_path}\\" --prefer local" or "--prefer remote".',
            )
        )
        return
    if ex.req.prefer == "local":
        _apply_prefer_local(ex, item)
    elif ex.req.prefer == "remote":
        _apply_prefer_remote(ex, item)


def _commit_state_and_evaporate(
    ex: _ReconcileExecContext,
    *,
    active_branch: str,
    can_advance_cursor: bool,
    has_remote_state_dups: bool,
    has_pending_crash_rows: bool,
    canonical_state_entry: Optional[DriveEntry],
) -> None:
    """Commit remote workspace state mutations, clear local pending flags, and evaporate empty overlay folders."""
    if not ex.req.dry_run:
        if ex.equal_deletes:
            delete_baselines_batch(ex.db, ex.equal_deletes)
        if ex.equal_upserts:
            upsert_baselines_batch(ex.db, ex.equal_upserts)

    if not (ex.can_write_remote and (ex.state_mutations or can_advance_cursor or has_remote_state_dups)):
        return
    skip_prune_noop = (
        not ex.state_mutations
        and not has_remote_state_dups
        and not has_pending_crash_rows
        and is_remote_state_prune_noop(
            ex.remote_state,
            canonical=canonical_state_entry,
            active_branch=active_branch,
            default_branch=ex.base_branch,
            prune_live_slugs=ex.tree.live_branch_slugs if can_advance_cursor else None,
        )
    )
    if not skip_prune_noop:
        emit_progress(ex.ctx, "commit", ex.total_actions, ex.total_actions, f"committing {REMOTE_STATE_FILENAME}")
        with prof_scope(ex.ctx, "Gdws/RemoteState/Commit"):
            _, assigned = commit_state_mutations_with_verify(
                ex.ctx, ex.drive, root_folder_id=ex.root_id, mutations=ex.state_mutations,
                active_branch=active_branch, default_branch=ex.base_branch,
                prune_live_slugs=ex.tree.live_branch_slugs if can_advance_cursor else None,
            )
        committed = [
            (b, p, assigned[("pushed", b, p)], was_del)
            for b, p, was_del in ex.pending_to_commit
            if ("pushed", b, p) in assigned
        ]
        clear_pending_after_verify(ex.db, committed)
    for ev_path, ev_fid in ex.deferred_evaporations:
        with prof_scope(ex.ctx, "Gdws/Reconcile/Evaporate"):
            ex.drive.trash_file(ex.ctx, ev_fid)
        ex.tree.overlay_files.pop(ev_path, None)
        ex.evaporated_count += 1
    if can_advance_cursor and active_branch != ex.base_branch and ex.tree.active_overlay_folder_id and not ex.tree.overlay_files:
        with prof_scope(ex.ctx, "Gdws/Reconcile/Evaporate"):
            if _prune_empty_overlay_subtree(ex.ctx, ex.drive, ex.tree.active_overlay_folder_id, is_root=True):
                ex.evaporated_count += 1


def _collect_baseline_union(
    ctx: TaskContext,
    cfg: GdriveWorkspaceConfig,
    *,
    base_branch: str,
    active_branch: str,
    local_files: dict[str, LocalFileInfo],
    tree: RemoteTreeSnapshot,
    all_baselines: dict[tuple[str, str], BaselineRow],
    soft_excluded_local: list[str],
    known_local_paths: frozenset[str],
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]],
    ws_roots: tuple[str, str, str],
    norm_path_filters: tuple[str, ...],
    dry_run: bool,
) -> tuple[set[str], list[tuple[str, str]]]:
    """Build union of local, remote, and eligible baseline paths while collecting stale excluded baselines."""
    stale_baseline_deletes: list[tuple[str, str]] = []
    if not dry_run and soft_excluded_local:
        for norm_ex in soft_excluded_local:
            for bk in (base_branch, active_branch):
                row_ex = all_baselines.get((bk, norm_ex))
                if row_ex is not None and not row_ex.is_pending_delete:
                    stale_baseline_deletes.append((bk, norm_ex))
                    all_baselines.pop((bk, norm_ex), None)

    all_paths: set[str] = set(local_files.keys()) | set(tree.main_files.keys()) | set(tree.overlay_files.keys())
    with prof_scope(ctx, "Gdws/Reconcile/BaselineUnion"):
        classifier = CompiledEligibilityClassifier(cfg)
        for bk, rp in list(all_baselines.keys()):
            if bk not in (base_branch, active_branch) or rp in all_paths:
                continue
            if rp in known_local_paths:
                if not norm_path_filters or matches_path_filter(rp, norm_path_filters):
                    all_paths.add(rp)
                continue
            if classifier.classify(rp) != "eligible":
                continue
            if is_path_in_sync_space(
                ctx, rp, known_local_paths=known_local_paths, match_cache=space_match_cache, workspace_roots=ws_roots
            ) == "in_space":
                all_paths.add(rp)
            elif not dry_run:
                row_out = all_baselines.get((bk, rp))
                if row_out is not None and not row_out.is_pending_delete:
                    stale_baseline_deletes.append((bk, rp))
                    all_baselines.pop((bk, rp), None)
    return all_paths, stale_baseline_deletes


def _build_reconcile_plan(
    ctx: TaskContext,
    *,
    filtered_paths: list[str],
    blocked_paths: set[str],
    path_to_branch: dict[str, str],
    base_branch: str,
    active_branch: str,
    all_baselines: dict[tuple[str, str], BaselineRow],
    stale_baseline_deletes: list[tuple[str, str]],
    local_files: dict[str, LocalFileInfo],
    tree: RemoteTreeSnapshot,
    remote_state: RemoteWorkspaceState,
    req: SyncInput,
) -> tuple[list[_PlannedItem], list[tuple[str, LocalFileInfo]]]:
    """Compute per-path 5-rule reconciliation plan and mass-push candidates before mutating any state."""
    planned: list[_PlannedItem] = []
    push_candidates: list[tuple[str, LocalFileInfo]] = []
    with prof_scope(ctx, "Gdws/Reconcile/PlanPass"):
        for p in filtered_paths:
            if p in blocked_paths:
                continue
            bk = path_to_branch.get(p, base_branch)
            if not req.dry_run and bk == base_branch and active_branch != base_branch:
                alt_key = (active_branch, p)
                alt_row = all_baselines.get(alt_key)
                if alt_row is not None and not alt_row.is_pending_delete:
                    stale_baseline_deletes.append(alt_key)
                    all_baselines.pop(alt_key, None)

            b_row = all_baselines.get((bk, p))
            eff_b = None if (b_row is None or b_row.is_pending_delete) else b_row.baseline_sha256
            seen_seq = b_row.seen_seq if b_row is not None else 0
            r_entry, r_is_ov, tomb_conflict = resolve_effective_remote_entry(
                bk, p, tree=tree, remote_state=remote_state, local_pending_delete_row=b_row, default_branch=base_branch
            )
            l_info = local_files.get(p)
            l_sha = l_info.sha256 if l_info is not None else None
            r_sha = r_entry.sha256 if r_entry is not None else None
            m_entry = remote_state.get_pushed(bk, p)
            rule = classify_three_way(
                l_sha=l_sha, r_sha=r_sha, eff_b_sha=eff_b,
                seen_seq=seen_seq, m_entry=m_entry, tombstone_conflict=tomb_conflict,
            )
            planned.append(_PlannedItem(p, bk, rule, l_info, r_entry, r_is_ov, b_row, m_entry))
            if l_info is not None:
                will_push = (rule == "local_only" and req.direction in ("both", "push")) or (
                    rule == "conflict" and req.prefer == "local" and req.direction in ("both", "push")
                )
                if will_push:
                    push_candidates.append((bk, l_info))
    return planned, push_candidates


def _count_planned_actions(planned: Sequence[_PlannedItem], req: SyncInput, can_write_remote: bool, can_write_local: bool) -> int:
    if req.dry_run:
        return 0
    total = 0
    for it in planned:
        if it.rule in ("fast_forward", "remote_only") and req.direction != "push":
            total += 1
        elif it.rule == "local_only" and req.direction != "pull":
            total += 1
        elif it.rule == "conflict" and req.prefer is not None:
            if (req.prefer == "local" and can_write_remote) or (req.prefer == "remote" and can_write_local):
                total += 1
    return total


def run_reconcile(
    ctx: TaskContext,
    db: ModuleDatabase,
    drive: DriveClient,
    cfg: GdriveWorkspaceConfig,
    req: SyncInput,
    *,
    is_windows: Optional[bool] = None,
    case_sensitive_fs: Optional[bool] = None,
    initial_wm: Optional[WatermarkSnapshot] = None,
) -> tuple[SyncOutput, list[str]]:
    """Execute full or partial, bidirectional or unidirectional 5-rule reconciliation."""
    if req.direction == "pull" and req.prefer == "local":
        raise YscbError(ErrorCode.CONFIG_INVALID, "--pull cannot be combined with --prefer local.")
    if req.direction == "push" and req.prefer == "remote":
        raise YscbError(ErrorCode.CONFIG_INVALID, "--push cannot be combined with --prefer remote.")

    eff_is_windows = (os.name == "nt") if is_windows is None else is_windows
    wm = initial_wm if initial_wm is not None else read_watermarks_snapshot(db)
    wm_init = enforce_rebind_fence(cfg.root_folder_id, wm)
    root_id = cfg.root_folder_id.strip()

    if not wm_init:
        with prof_scope(ctx, "Gdws/Reconcile/InitDriveId"):
            root_meta = drive.get_file(ctx, root_id)
        drive.set_drive_id(root_meta.drive_id)
        if not req.dry_run:
            initialize_watermarks(db, root_folder_id=root_id, drive_id=root_meta.drive_id)
    elif wm.drive_id:
        drive.set_drive_id(wm.drive_id)

    with prof_scope(ctx, "Gdws/GitProbe/Head"):
        branch_state: GitBranchState = probe_git_branch(ctx, cfg)
    if branch_state.detached_head and req.direction != "pull":
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            "Git repository is in Detached HEAD state; only read-only 'yscb gdrive-workspace sync --pull' is allowed. "
            "Switch to a named branch with 'git switch <branch>' first.",
        )

    base_branch = normalize_nfc(cfg.default_branch)
    norm_path_filters = tuple(p for p in (normalize_rel_path(r) for r in req.paths) if p)
    is_full_both = (not norm_path_filters) and (req.direction == "both") and (not req.dry_run)
    can_write_remote = (req.direction in ("both", "push")) and (not req.dry_run)
    can_write_local = (req.direction in ("both", "pull")) and (not req.dry_run)
    batch_stamp = make_batch_stamp("sync")

    has_pending_crash_rows = can_write_remote and bool(load_pending_baselines(db))
    eff_scan_filters = () if has_pending_crash_rows else norm_path_filters
    local_files, local_sizes, soft_excluded_local = scan_local_workspace(
        ctx, db, cfg, allow_cache_write=(not req.dry_run), hash_filters=eff_scan_filters
    )
    known_local_paths = frozenset(local_sizes.keys())
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]] = {}
    ws_roots = hoist_workspace_roots(ctx)

    pre_scan_token = ""
    if is_full_both:
        with prof_scope(ctx, "Gdws/Reconcile/StartPageToken"):
            pre_scan_token = drive.get_start_page_token(ctx)
    tree = scan_remote_tree(
        ctx, drive, cfg,
        root_folder_id=root_id, active_branch=branch_state.active_branch,
        allow_dedupe_write=can_write_remote, batch_stamp=batch_stamp,
        known_local_paths=known_local_paths, space_match_cache=space_match_cache,
        path_filters=eff_scan_filters,
        cached_repo_folder_id=wm.repo_folder_id, cached_base_folder_id=wm.base_folder_id,
        allow_cache_write=(not req.dry_run), workspace_roots=ws_roots,
    )
    if tree.repo_folder_id is None and can_write_remote:
        with prof_scope(ctx, "Gdws/Reconcile/EnsureRepoDir"):
            tree.repo_folder_id = drive.ensure_folder(ctx, root_id, cfg.repo_dir)
        tree.managed_folder_ids.append(tree.repo_folder_id)

    with prof_scope(ctx, "Gdws/RemoteState/Load"):
        canonical_state_entry, remote_state, state_dups = load_canonical_remote_state_with_dups(
            ctx, drive, root_id, prelisted_entries=tree.state_entries, allow_cache_write=(not req.dry_run)
        )
    if can_write_remote and has_pending_crash_rows:
        with prof_scope(ctx, "Gdws/Reconcile/Step0Pending"):
            remote_state = _flush_pending_baselines_step0(
                ctx, db, drive, root_folder_id=root_id,
                active_branch=branch_state.active_branch, default_branch=base_branch,
                tree=tree, remote_state=remote_state,
            )

    with prof_scope(ctx, "Gdws/Reconcile/BaselinesLoad"):
        all_baselines = load_baselines_snapshot(db)
    all_paths, stale_baseline_deletes = _collect_baseline_union(
        ctx, cfg, base_branch=base_branch, active_branch=branch_state.active_branch,
        local_files=local_files, tree=tree, all_baselines=all_baselines,
        soft_excluded_local=soft_excluded_local, known_local_paths=known_local_paths,
        space_match_cache=space_match_cache, ws_roots=ws_roots,
        norm_path_filters=norm_path_filters, dry_run=req.dry_run,
    )

    filtered_paths = sorted(p for p in all_paths if matches_path_filter(p, norm_path_filters))
    with prof_scope(ctx, "Gdws/GitProbe/BranchKeys"):
        path_to_branch, gitignored_set = resolve_branch_keys(
            ctx, branch_state, filtered_paths, default_branch=base_branch
        )

    precomputed_large_ignored: Optional[frozenset[str]] = None
    if branch_state.has_git and branch_state.active_branch != base_branch and not norm_path_filters and cfg.git_large_file_warn_mb > 0:
        thresh = cfg.git_large_file_warn_mb * 1024 * 1024
        oversized_set = {p for p, sz in local_sizes.items() if sz > thresh}
        if oversized_set and oversized_set.issubset(set(filtered_paths)):
            precomputed_large_ignored = gitignored_set
    with prof_scope(ctx, "Gdws/GitProbe/LargeWarnings"):
        large_warnings = detect_large_git_file_warnings(
            ctx, branch_state, local_sizes,
            warn_threshold_mb=cfg.git_large_file_warn_mb, default_branch=base_branch,
            precomputed_ignored=precomputed_large_ignored,
        )

    conflicts: list[ConflictItem] = list(tree.duplicate_conflicts)
    with prof_scope(ctx, "Gdws/Reconcile/Precheck"):
        blocked_paths, extra_conflicts = compute_precheck_blocks(
            ctx, active_branch=branch_state.active_branch, base_branch=base_branch,
            target_paths=filtered_paths, collision_universe=sorted(all_paths | known_local_paths),
            local_files=local_files, path_to_branch=path_to_branch,
            tree=tree, case_sensitive_fs=case_sensitive_fs,
        )
        conflicts.extend(extra_conflicts)

    planned, push_candidates = _build_reconcile_plan(
        ctx, filtered_paths=filtered_paths, blocked_paths=blocked_paths,
        path_to_branch=path_to_branch, base_branch=base_branch, active_branch=branch_state.active_branch,
        all_baselines=all_baselines, stale_baseline_deletes=stale_baseline_deletes,
        local_files=local_files, tree=tree, remote_state=remote_state, req=req,
    )
    if stale_baseline_deletes and not req.dry_run:
        delete_baselines_batch(db, stale_baseline_deletes)

    if can_write_local and not req.delete and branch_state.has_git and branch_state.active_branch == base_branch:
        ff_candidates = [it.rel_path for it in planned if it.rule == "fast_forward" and it.local_info is not None and it.remote_entry is not None]
        if ff_candidates:
            with prof_scope(ctx, "Gdws/GitProbe/FastForwardGitignore"):
                gitignored_set = find_gitignored_paths(ctx, ff_candidates, strict=False)

    _check_mass_push_brake(push_candidates, yes=req.yes, dry_run=req.dry_run)

    quarantine_folder_cache: dict[tuple[str, str], str] = {}
    if tree.quarantine_folder_id:
        quarantine_folder_cache[(root_id, REMOTE_QUARANTINE_DIR)] = tree.quarantine_folder_id
    ex = _ReconcileExecContext(
        ctx=ctx, db=db, drive=drive, cfg=cfg, req=req, root_id=root_id, base_branch=base_branch,
        eff_is_windows=eff_is_windows, can_write_remote=can_write_remote, can_write_local=can_write_local,
        batch_stamp=batch_stamp, tree=tree, remote_state=remote_state, gitignored_set=gitignored_set,
        total_actions=_count_planned_actions(planned, req, can_write_remote, can_write_local),
        folder_cache=dict(tree.known_folders), quarantine_folder_cache=quarantine_folder_cache, conflicts=conflicts,
    )
    for item in planned:
        if item.rule == "equal":
            _apply_equal_rule(ex, item)
        elif item.rule in ("fast_forward", "remote_only"):
            _apply_remote_to_local_rule(ex, item)
        elif item.rule == "local_only":
            _apply_local_to_remote_rule(ex, item)
        else:
            _apply_conflict_rule(ex, item)

    can_advance_cursor = is_full_both and not ex.conflicts
    _commit_state_and_evaporate(
        ex, active_branch=branch_state.active_branch, can_advance_cursor=can_advance_cursor,
        has_remote_state_dups=bool(state_dups), has_pending_crash_rows=has_pending_crash_rows,
        canonical_state_entry=canonical_state_entry,
    )
    if can_advance_cursor:
        update_sync_watermarks(
            db, changes_page_token=pre_scan_token, last_full_sync_ms=int(time.time() * 1000),
            repo_folder_id=tree.repo_folder_id, base_folder_id=tree.main_folder_id,
        )

    sync_notes: list[str] = []
    if not local_files and not all_paths:
        sync_notes.append(
            "No files are opted into /gdws_sync yet; declare a 'gdws_sync' space in "
            "config://core/contribute.json (or a module's contributes/core.json) to include files."
        )
    return (
        SyncOutput(
            active_branch=branch_state.active_branch, direction=req.direction, dry_run=req.dry_run,
            pushed_count=ex.pushed_count, pulled_count=ex.pulled_count,
            quarantined_count=ex.quarantined_count, deleted_count=ex.deleted_count,
            evaporated_count=ex.evaporated_count, skipped_direction_count=ex.skipped_direction_count,
            skipped_security_excluded=tuple(tree.skipped_security_excluded),
            skipped_illegal_path=tuple(sorted(set(ex.skipped_illegal))),
            skipped_protected=tuple(sorted(set(ex.skipped_protected))),
            skipped_native_docs=tuple(tree.skipped_native_docs),
            conflicts=tuple(ex.conflicts), large_git_file_warnings=large_warnings, notes=tuple(sync_notes),
        ),
        tree.managed_folder_ids,
    )
