"""L3 read-only MVCC status projector (zero DB writes; zero network unless --remote)."""

from __future__ import annotations

from typing import Literal, Optional

from core.surface.sdk import ModuleDatabase, TaskContext

from sdk import ConflictItem, StatusInput, StatusOutput

from ._prof import prof_scope
from ._space_matcher import build_sync_space_fast_matcher
from .classifier import CompiledEligibilityClassifier, normalize_nfc
from .config import GdriveWorkspaceConfig
from .drive_client import DriveClient
from .git_probe import (
    GitBranchState,
    detect_large_git_file_warnings,
    probe_git_branch,
    resolve_branch_keys,
)
from .quarantine import inspect_local_quarantine
from .reconciler import (
    classify_three_way,
    compute_precheck_blocks,
    resolve_effective_remote_entry,
)
from .remote_state import load_canonical_remote_state_with_dups
from .scanner import (
    LocalFileInfo,
    hoist_workspace_roots,
    is_path_in_sync_space,
    scan_local_workspace,
    scan_remote_tree,
)
from .state_store import (
    BaselineRow,
    WatermarkSnapshot,
    enforce_rebind_fence,
    load_baselines_snapshot,
    read_watermarks_snapshot,
)


def _compute_remote_status(
    ctx: TaskContext,
    drive: DriveClient,
    cfg: GdriveWorkspaceConfig,
    *,
    wm: WatermarkSnapshot,
    wm_init: bool,
    branch_state: GitBranchState,
    base_branch: str,
    local_files: dict[str, LocalFileInfo],
    local_path_set: set[str],
    known_local_paths: frozenset[str],
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]],
    ws_roots: tuple[str, str, str],
    baselines: dict[tuple[str, str], BaselineRow],
    case_sensitive_fs: Optional[bool],
) -> tuple[str, int, list[str], int, list[ConflictItem], tuple[str, ...]]:
    """Compare local workspace against live remote Drive snapshot in strictly read-only mode."""
    root_id = cfg.root_folder_id.strip()
    resolved_drive_id = wm.drive_id
    if not wm_init:
        with prof_scope(ctx, "Gdws/Status/InitDriveId"):
            root_meta = drive.get_file(ctx, root_id)
        resolved_drive_id = root_meta.drive_id
        drive.set_drive_id(resolved_drive_id)
    elif wm.drive_id:
        drive.set_drive_id(wm.drive_id)

    tree = scan_remote_tree(
        ctx, drive, cfg,
        root_folder_id=root_id, active_branch=branch_state.active_branch,
        allow_dedupe_write=False, batch_stamp="status",
        known_local_paths=known_local_paths, space_match_cache=space_match_cache,
        cached_repo_folder_id=wm.repo_folder_id,
        cached_base_folder_id=wm.base_folder_id,
        allow_cache_write=False,
        workspace_roots=ws_roots,
    )
    with prof_scope(ctx, "Gdws/RemoteState/Load"):
        _, remote_state, _ = load_canonical_remote_state_with_dups(
            ctx, drive, root_id, prelisted_entries=tree.state_entries, allow_cache_write=False
        )
    conflicts: list[ConflictItem] = list(tree.duplicate_conflicts)
    union_paths = sorted(local_path_set | set(tree.main_files.keys()) | set(tree.overlay_files.keys()))
    with prof_scope(ctx, "Gdws/GitProbe/BranchKeys"):
        path_to_branch, _ = resolve_branch_keys(ctx, branch_state, union_paths, default_branch=base_branch)
    with prof_scope(ctx, "Gdws/Status/Precheck"):
        blocked_paths, extra_conflicts = compute_precheck_blocks(
            ctx,
            active_branch=branch_state.active_branch,
            base_branch=base_branch,
            target_paths=union_paths,
            collision_universe=union_paths,
            local_files=local_files,
            path_to_branch=path_to_branch,
            tree=tree,
            case_sensitive_fs=case_sensitive_fs,
        )
        conflicts.extend(extra_conflicts)

    pending_push = 0
    pending_push_paths: list[str] = []
    pending_pull = 0
    with prof_scope(ctx, "Gdws/Status/RemoteCompare"):
        for p in union_paths:
            if p in blocked_paths:
                continue
            bk = path_to_branch.get(p, base_branch)
            b_row = baselines.get((bk, p))
            eff_b = None if (b_row is None or b_row.is_pending_delete) else b_row.baseline_sha256
            seen_seq = b_row.seen_seq if b_row is not None else 0
            r_entry, _, tomb_conflict = resolve_effective_remote_entry(
                bk, p, tree=tree, remote_state=remote_state, local_pending_delete_row=b_row, default_branch=base_branch
            )
            l_sha = local_files[p].sha256 if p in local_files else None
            r_sha = r_entry.sha256 if r_entry is not None else None
            rule = classify_three_way(
                l_sha=l_sha, r_sha=r_sha, eff_b_sha=eff_b,
                seen_seq=seen_seq, m_entry=remote_state.get_pushed(bk, p), tombstone_conflict=tomb_conflict,
            )
            if rule == "local_only":
                pending_push += 1
                pending_push_paths.append(p)
            elif rule in ("fast_forward", "remote_only"):
                pending_pull += 1
            elif rule == "conflict":
                conflicts.append(
                    ConflictItem(
                        bk, p, "CONTENT_CONFLICT", l_sha, r_sha,
                        f'Resolve with "yscb gdrive-workspace sync \\"{p}\\" --prefer local|remote".',
                    )
                )
    return (resolved_drive_id, pending_push, pending_push_paths, pending_pull, conflicts, tuple(tree.skipped_security_excluded))


def _compute_offline_status(
    ctx: TaskContext,
    *,
    branch_state: GitBranchState,
    base_branch: str,
    local_files: dict[str, LocalFileInfo],
    all_local_paths: list[str],
    baselines: dict[tuple[str, str], BaselineRow],
) -> tuple[int, list[str]]:
    """Compute offline pending_push count and paths with zero network calls and minimal git probes."""
    pending_push = 0
    pending_push_paths: list[str] = []

    def _is_offline_dirty(bk: str, rel_p: str, l_sha: Optional[str]) -> bool:
        b_row = baselines.get((bk, rel_p))
        eff_b = None if (b_row is None or b_row.is_pending_delete) else b_row.baseline_sha256
        return l_sha != eff_b or (b_row is not None and b_row.pending_pushed_sha is not None)

    with prof_scope(ctx, "Gdws/Status/OfflineCompare"):
        if branch_state.has_git and branch_state.active_branch != base_branch:
            ambiguous_paths: list[str] = []
            for p in all_local_paths:
                l_sha = local_files[p].sha256 if p in local_files else None
                dirty_base = _is_offline_dirty(base_branch, p, l_sha)
                dirty_active = _is_offline_dirty(branch_state.active_branch, p, l_sha)
                if dirty_base == dirty_active:
                    if dirty_base:
                        pending_push += 1
                        pending_push_paths.append(p)
                else:
                    ambiguous_paths.append(p)
            if ambiguous_paths:
                with prof_scope(ctx, "Gdws/GitProbe/BranchKeys"):
                    path_to_branch, _ = resolve_branch_keys(
                        ctx, branch_state, ambiguous_paths, default_branch=base_branch
                    )
                for p in ambiguous_paths:
                    bk = path_to_branch.get(p, base_branch)
                    l_sha = local_files[p].sha256 if p in local_files else None
                    if _is_offline_dirty(bk, p, l_sha):
                        pending_push += 1
                        pending_push_paths.append(p)
        else:
            for p in all_local_paths:
                l_sha = local_files[p].sha256 if p in local_files else None
                if _is_offline_dirty(base_branch, p, l_sha):
                    pending_push += 1
                    pending_push_paths.append(p)
    return pending_push, pending_push_paths


def compute_status_with_details(
    ctx: TaskContext,
    db: ModuleDatabase,
    cfg: GdriveWorkspaceConfig,
    req: StatusInput,
    *,
    drive: Optional[DriveClient] = None,
    initial_wm: Optional[WatermarkSnapshot] = None,
    case_sensitive_fs: Optional[bool] = None,
    include_large_file_warnings: bool = True,
    collect_local_sizes: Optional[dict[str, int]] = None,
) -> tuple[StatusOutput, tuple[str, ...]]:
    """100% read-only MVCC status computation returning (StatusOutput, sorted pending_push_paths)."""
    if initial_wm is not None:
        wm = initial_wm
    else:
        with prof_scope(ctx, "Gdws/Status/WatermarksRead"):
            wm = read_watermarks_snapshot(db)
    wm_init = enforce_rebind_fence(cfg.root_folder_id, wm)
    with prof_scope(ctx, "Gdws/GitProbe/Head"):
        branch_state = probe_git_branch(ctx, cfg)
    with prof_scope(ctx, "Gdws/Status/BaselinesLoad"):
        baselines = load_baselines_snapshot(db)

    base_branch = normalize_nfc(cfg.default_branch)
    is_remote = bool(req.remote and drive is not None)
    classifier = CompiledEligibilityClassifier(cfg)
    offline_targets: Optional[dict[str, frozenset[str]]] = None
    if not is_remote:
        relevant_branches = (
            (base_branch, branch_state.active_branch)
            if (branch_state.has_git and branch_state.active_branch != base_branch)
            else (base_branch,)
        )
        raw_targets: dict[str, set[str]] = {}
        for (bk, rp), b_row in baselines.items():
            if bk not in relevant_branches:
                continue
            if not b_row.is_pending_delete and b_row.pending_pushed_sha is None:
                raw_targets.setdefault(rp, set()).add(b_row.baseline_sha256)
        offline_targets = {rp: frozenset(shas) for rp, shas in raw_targets.items()}

    local_files, local_sizes, _ = scan_local_workspace(
        ctx,
        db,
        cfg,
        allow_cache_write=False,
        offline_baseline_targets=offline_targets,
        classifier=classifier,
    )
    if collect_local_sizes is not None:
        collect_local_sizes.update(local_sizes)
    if include_large_file_warnings:
        with prof_scope(ctx, "Gdws/GitProbe/LargeWarnings"):
            large_warnings = detect_large_git_file_warnings(
                ctx, branch_state, local_sizes, warn_threshold_mb=cfg.git_large_file_warn_mb, default_branch=cfg.default_branch
            )
    else:
        large_warnings = ()
    with prof_scope(ctx, "Gdws/Status/QuarantineInspect"):
        q_stats = inspect_local_quarantine(ctx)

    known_local_paths = frozenset(local_files.keys())
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]] = {}
    ws_roots = hoist_workspace_roots(ctx)
    with prof_scope(ctx, "Gdws/Status/BaselineUnion"):
        local_path_set: set[str] = set(local_files.keys())
        union_branches = (base_branch, branch_state.active_branch)
        missing_candidates: list[str] = []
        seen_candidates: set[str] = set()
        for bk, rp in baselines:
            if bk not in union_branches or rp in local_path_set or rp in seen_candidates:
                continue
            seen_candidates.add(rp)
            if classifier.classify(rp) == "eligible":
                missing_candidates.append(rp)

        if missing_candidates:
            fast_matcher = (
                build_sync_space_fast_matcher(
                    ctx, workspace_roots=ws_roots, known_local_paths=known_local_paths
                )
                if len(missing_candidates) >= 2
                else None
            )
            for rp in missing_candidates:
                verdict = (
                    fast_matcher.try_match(rp, allow_out_of_space=(not is_remote))
                    if fast_matcher is not None
                    else None
                )
                if verdict is not None:
                    if verdict == "in_space":
                        space_match_cache[rp] = "in_space"
                        local_path_set.add(rp)
                    elif verdict == "security_denied":
                        space_match_cache[rp] = "security_denied"
                elif (
                    is_path_in_sync_space(
                        ctx,
                        rp,
                        known_local_paths=known_local_paths,
                        match_cache=space_match_cache,
                        workspace_roots=ws_roots,
                    )
                    == "in_space"
                ):
                    local_path_set.add(rp)
        all_local_paths = sorted(local_path_set)

    resolved_drive_id = wm.drive_id
    pending_pull = 0
    conflicts: list[ConflictItem] = []
    skipped_sec: tuple[str, ...] = ()
    if req.remote and drive is not None:
        resolved_drive_id, pending_push, pending_push_paths, pending_pull, conflicts, skipped_sec = _compute_remote_status(
            ctx, drive, cfg,
            wm=wm, wm_init=wm_init, branch_state=branch_state, base_branch=base_branch,
            local_files=local_files, local_path_set=local_path_set,
            known_local_paths=known_local_paths, space_match_cache=space_match_cache,
            ws_roots=ws_roots, baselines=baselines, case_sensitive_fs=case_sensitive_fs,
        )
    else:
        pending_push, pending_push_paths = _compute_offline_status(
            ctx, branch_state=branch_state, base_branch=base_branch,
            local_files=local_files, all_local_paths=all_local_paths, baselines=baselines,
        )

    out = StatusOutput(
        root_folder_id=cfg.root_folder_id.strip(),
        drive_id=resolved_drive_id,
        watermark_initialized=wm_init,
        active_branch=branch_state.active_branch,
        detached_head=branch_state.detached_head,
        watch_enabled=cfg.watch_enabled,
        last_full_sync_ms=wm.last_full_sync_ms,
        local_quarantine_files=q_stats.file_count,
        local_quarantine_bytes=q_stats.total_bytes,
        pending_push_count=pending_push,
        pending_pull_count=pending_pull,
        skipped_security_excluded=skipped_sec,
        conflicts=tuple(conflicts),
        large_git_file_warnings=large_warnings,
        remote_checked=bool(req.remote and drive is not None),
        opted_in_files=len(local_files),
    )
    return (out, tuple(sorted(pending_push_paths)))
