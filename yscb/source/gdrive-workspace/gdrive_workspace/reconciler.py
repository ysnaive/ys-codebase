"""L3 5-rule hash reconciler, Model B+ routing, mass-push brake, duplicate merge, and auto-evaporation."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import PurePosixPath
import time
from typing import Final, Literal, Optional
import uuid

from core.surface.sdk import (
    ErrorCode,
    ModuleDatabase,
    ProgressEvent,
    SpaceFileEntry,
    TaskContext,
    YscbError,
)
from yscb.gcp_support.sdk import GcpResumableSessionExpiredError

from sdk import ConflictItem, StatusInput, StatusOutput, SyncInput, SyncOutput

from ._prof import prof_scope

from .classifier import (
    CompiledEligibilityClassifier,
    detect_case_collisions,
    encode_base_branch_dir,
    encode_branch_slug,
    is_illegal_posix_rel_path,
    is_illegal_remote_entry_name,
    is_illegal_windows_rel_path,
    normalize_nfc,
    normalize_rel_path,
)
from .config import (
    GOOGLE_APPS_MIME_PREFIX,
    MASS_PUSH_WARN_BYTES,
    MASS_PUSH_WARN_FILES,
    PENDING_DELETED_SENTINEL,
    REMOTE_QUARANTINE_DIR,
    REMOTE_STATE_FILENAME,
    RESUMABLE_THRESHOLD_BYTES,
    SYNC_SPACE_ID,
    SYNC_SPACE_NAME,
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
    inspect_local_quarantine,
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
    load_hash_cache_snapshot,
    load_pending_baselines,
    load_upload_session,
    read_watermarks_snapshot,
    save_upload_session,
    update_sync_watermarks,
    upsert_baseline,
    upsert_baselines_batch,
    upsert_hash_cache_entries,
)


@dataclass(frozen=True, slots=True)
class LocalFileInfo:
    """Resolved local file hash and size."""

    rel_path: str
    sha256: str
    size_bytes: int


@dataclass(slots=True)
class RemoteTreeSnapshot:
    """Scanned remote files under <repo_dir>/<default_branch>/ and <repo_dir>/<slug>/."""

    repo_folder_id: Optional[str]
    main_folder_id: Optional[str]
    active_overlay_folder_id: Optional[str]
    live_branch_slugs: frozenset[str]
    main_files: dict[str, DriveEntry]
    overlay_files: dict[str, DriveEntry]
    managed_folder_ids: list[str]
    duplicate_conflicts: list[ConflictItem]
    skipped_native_docs: list[str]
    skipped_security_excluded: list[str]
    known_folders: dict[tuple[str, str], str] = field(default_factory=dict)
    state_entries: tuple[DriveEntry, ...] = ()
    quarantine_folder_id: Optional[str] = None
    duplicate_dir_prefixes: tuple[str, ...] = ()


def _sha256_vfs_file(ctx: TaskContext, uri: str) -> str:
    hasher = hashlib.sha256()
    with ctx.vfs.open_read(uri) as fh:
        while True:
            blk = fh.read(256 * 1024)
            if not blk:
                break
            hasher.update(blk)
    return hasher.hexdigest()


def probe_case_sensitive_fs(ctx: TaskContext) -> bool:
    """Runtime probe whether workspace filesystem is case-sensitive using a UUID-scoped staging file."""
    token = uuid.uuid4().hex
    probe_a = f"storage.local://@/staging/.gdws_case_{token}_ProbeA"
    probe_b = f"storage.local://@/staging/.gdws_case_{token}_probea"
    try:
        ctx.vfs.write_bytes(probe_a, b"1")
        return not ctx.vfs.exists(probe_b)
    finally:
        if ctx.vfs.exists(probe_a):
            ctx.vfs.delete(probe_a)


_REMOTE_FOLDERS_CACHE_URI: Final[str] = "storage.local://@/cache/remote_folders.cache"
_REMOTE_FOLDERS_CACHE_MAX_ENTRIES: Final[int] = 2000


def load_cached_remote_folders(
    ctx: TaskContext,
    *,
    root_folder_id: str,
    repo_folder_id: str,
    base_folder_id: str,
) -> dict[str, str]:
    """Load cached base-branch subfolder IDs (rel_path -> folder_id) iff all 3 top folder IDs match."""
    if not (root_folder_id and repo_folder_id and base_folder_id):
        return {}
    try:
        if not ctx.vfs.exists(_REMOTE_FOLDERS_CACHE_URI):
            return {}
        raw = ctx.vfs.read_bytes(_REMOTE_FOLDERS_CACHE_URI)
        obj = json.loads(raw.decode("utf-8"))
    except (YscbError, ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(obj, dict) or obj.get("v") != 1:
        return {}
    if (
        obj.get("root_folder_id") != root_folder_id
        or obj.get("repo_folder_id") != repo_folder_id
        or obj.get("base_folder_id") != base_folder_id
    ):
        return {}
    raw_folders = obj.get("folders")
    if not isinstance(raw_folders, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in raw_folders.items()
        if isinstance(k, str) and isinstance(v, str) and k and v
    }


def _save_cached_remote_folders(
    ctx: TaskContext,
    *,
    root_folder_id: str,
    repo_folder_id: str,
    base_folder_id: str,
    folders: dict[str, str],
    prev_folders: Optional[dict[str, str]] = None,
) -> None:
    """Persist bounded base-branch subfolder topology cache when changed (skips disk write on steady-state)."""
    if not (root_folder_id and repo_folder_id and base_folder_id):
        return
    capped: dict[str, str] = {}
    for rel_p, fid in folders.items():
        if len(capped) >= _REMOTE_FOLDERS_CACHE_MAX_ENTRIES:
            break
        if rel_p and fid:
            capped[rel_p] = fid
    try:
        if prev_folders is not None and capped == prev_folders and ctx.vfs.exists(_REMOTE_FOLDERS_CACHE_URI):
            return
        payload = json.dumps(
            {
                "v": 1,
                "root_folder_id": root_folder_id,
                "repo_folder_id": repo_folder_id,
                "base_folder_id": base_folder_id,
                "folders": capped,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        ctx.vfs.write_bytes(_REMOTE_FOLDERS_CACHE_URI, payload)
    except YscbError:
        return


def _is_path_in_sync_space(
    ctx: TaskContext,
    rel_path: str,
    *,
    known_local_paths: frozenset[str],
    match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]],
    workspace_roots: Optional[tuple[str, str, str]] = None,
) -> Literal["in_space", "out_of_space", "security_denied"]:
    """Symmetric space boundary check: verify rel_path belongs to /gdws_sync (with O(1) local fast-path)."""
    if rel_path in known_local_paths:
        return "in_space"
    cached = match_cache.get(rel_path)
    if cached is not None:
        return cached
    try:
        if workspace_roots is not None:
            uri = resolve_workspace_uri(
                ctx,
                rel_path,
                host_root=workspace_roots[0],
                project_root=workspace_roots[1],
                yscb_prefix=workspace_roots[2],
            )
        else:
            uri = resolve_workspace_uri(ctx, rel_path)
        matched = ctx.spaces.match_spaces(uri)
    except YscbError as exc:
        if exc.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED):
            match_cache[rel_path] = "security_denied"
            return "security_denied"
        match_cache[rel_path] = "out_of_space"
        return "out_of_space"
    except ValueError:
        match_cache[rel_path] = "out_of_space"
        return "out_of_space"
    in_sync = any(sid.name == SYNC_SPACE_NAME for sid in matched)
    verdict: Literal["in_space", "out_of_space", "security_denied"] = "in_space" if in_sync else "out_of_space"
    match_cache[rel_path] = verdict
    return verdict


def _emit_progress(ctx: TaskContext, phase: str, completed: int, total: int, message: str) -> None:
    """Emit structured progress event when ctx supports report_progress (safe for minimal test fakes)."""
    try:
        ctx.report_progress(ProgressEvent(phase=phase, completed=completed, total=total, message=message))
    except AttributeError:
        return


def _dir_intersects_filters(dir_rel: str, filters: tuple[str, ...]) -> bool:
    """Return True iff dir_rel may contain or lie within any normalized path filter."""
    if not filters:
        return True
    dir_slash = f"{dir_rel}/"
    for f in filters:
        if f == dir_rel or f.startswith(dir_slash) or dir_rel.startswith(f"{f}/"):
            return True
    return False


def _hoist_workspace_roots(ctx: TaskContext) -> tuple[str, str, str]:
    """Resolve host_root, project_root, and yscb_prefix once per scan/reconcile."""
    trim_chars = "/\\"
    host_hp = ctx.vfs.try_get_physical_path("yscb.host://")
    proj_hp = ctx.vfs.try_get_physical_path("project://")
    host_root = str(host_hp).rstrip(trim_chars) if host_hp is not None else ""
    project_root = str(proj_hp).rstrip(trim_chars) if proj_hp is not None else ""
    ws_str = str(ctx.workspace_root).rstrip(trim_chars)
    yscb_name = ws_str.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    yscb_prefix = f"{yscb_name}/" if yscb_name else ""
    return host_root, project_root, yscb_prefix


def scan_local_workspace(
    ctx: TaskContext,
    db: ModuleDatabase,
    cfg: GdriveWorkspaceConfig,
    *,
    allow_cache_write: bool,
    hash_filters: tuple[str, ...] = (),
) -> tuple[dict[str, LocalFileInfo], dict[str, int], list[str]]:
    """Scan local files opted into /gdws_sync via SpaceClient with 2-stage SHA-256 hash cache (zero-default fail-safe)."""
    with prof_scope(ctx, "Gdws/ScanLocal"):
        with prof_scope(ctx, "SpaceFiles"):
            try:
                space_entries: tuple[SpaceFileEntry, ...] = ctx.spaces.list_files(SYNC_SPACE_ID)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                    space_entries = ()
                else:
                    raise

        raw_entries: list[tuple[str, int, int, str]] = []
        with prof_scope(ctx, "Normalize"):
            for se in space_entries:
                norm = normalize_rel_path(str(se.rel_path))
                if norm:
                    raw_entries.append((norm, int(se.size_bytes), int(se.mtime_ns), str(se.content_hash)))

        with prof_scope(ctx, "HashCacheLoad"):
            hash_cache = load_hash_cache_snapshot(db)
        local_files: dict[str, LocalFileInfo] = {}
        local_sizes: dict[str, int] = {}
        soft_excluded_paths: list[str] = []
        cache_updates: list[tuple[str, int, int, str, str]] = []
        hash_misses: list[tuple[str, int, int, str]] = []

        with prof_scope(ctx, "Classify"):
            classifier = CompiledEligibilityClassifier(cfg)
            for norm, size_b, mtime_ns, blake in raw_entries:
                cls = classifier.classify(norm, already_normalized=True)
                if cls == "hard_security":
                    continue
                if cls == "soft_excluded":
                    soft_excluded_paths.append(norm)
                    continue
                local_sizes[norm] = size_b
                if hash_filters and not _matches_path_filter(norm, hash_filters):
                    continue
                cached = hash_cache.get(norm)
                if cached is not None and cached[0] == size_b and cached[1] == mtime_ns and (
                    (blake != "" and cached[2] == blake) or blake == ""
                ):
                    local_files[norm] = LocalFileInfo(rel_path=norm, sha256=cached[3], size_bytes=size_b)
                else:
                    hash_misses.append((norm, size_b, mtime_ns, blake))

        if hash_misses:
            with prof_scope(ctx, "HashMiss"):
                host_root, project_root, yscb_prefix = _hoist_workspace_roots(ctx)
                for norm, size_b, mtime_ns, blake in hash_misses:
                    file_uri = resolve_workspace_uri(
                        ctx, norm, host_root=host_root, project_root=project_root, yscb_prefix=yscb_prefix
                    )
                    sha = _sha256_vfs_file(ctx, str(file_uri))
                    cache_updates.append((norm, size_b, mtime_ns, blake, sha))
                    local_files[norm] = LocalFileInfo(rel_path=norm, sha256=sha, size_bytes=size_b)

        if allow_cache_write and cache_updates:
            with prof_scope(ctx, "HashCacheSave"):
                upsert_hash_cache_entries(db, cache_updates)
        return local_files, local_sizes, soft_excluded_paths


def _scan_remote_subtree(
    ctx: TaskContext,
    drive: DriveClient,
    cfg: GdriveWorkspaceConfig,
    *,
    root_folder_id: str,
    subtree_folder_id: str,
    branch_label: str,
    allow_dedupe_write: bool,
    batch_stamp: str,
    managed_folder_ids: list[str],
    duplicate_conflicts: list[ConflictItem],
    skipped_native_docs: list[str],
    skipped_security_excluded: list[str],
    known_local_paths: frozenset[str],
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]],
    known_folders: dict[tuple[str, str], str],
    quarantine_folder_cache: dict[tuple[str, str], str],
    duplicate_dir_prefixes: list[str],
    path_filters: tuple[str, ...] = (),
    prefetched_children: Optional[dict[str, list[DriveEntry]]] = None,
    workspace_roots: Optional[tuple[str, str, str]] = None,
) -> dict[str, DriveEntry]:
    """BFS-scan a Drive folder tree with prefetched/batched level listing, duplicate folder/file convergence, and path pruning."""
    result: dict[str, DriveEntry] = {}
    current_level: list[tuple[str, str]] = [(subtree_folder_id, "")]
    folders_scanned = 0
    supports_batch = isinstance(drive, DriveClient)
    classifier = CompiledEligibilityClassifier(cfg)

    while current_level:
        next_level: list[tuple[str, str]] = []
        children_by_parent: dict[str, list[DriveEntry]] = {}
        missing_ids: list[str] = []
        for fid, _ in current_level:
            if prefetched_children is not None and fid in prefetched_children:
                children_by_parent[fid] = prefetched_children[fid]
            else:
                missing_ids.append(fid)
        if missing_ids:
            if supports_batch and len(missing_ids) > 1:
                children_by_parent.update(drive.list_children_batch(ctx, missing_ids))
            else:
                for fid in missing_ids:
                    children_by_parent[fid] = drive.list_children(ctx, fid)

        for folder_id, prefix in current_level:
            managed_folder_ids.append(folder_id)
            folders_scanned += 1
            if folders_scanned == 1 or folders_scanned % 5 == 0:
                _emit_progress(
                    ctx,
                    "scan",
                    folders_scanned,
                    folders_scanned + len(next_level),
                    f"scanning remote {branch_label}/{prefix or '.'}",
                )
            children = children_by_parent.get(folder_id, [])
            by_name: dict[str, list[DriveEntry]] = {}
            for ch in children:
                by_name.setdefault(ch.name, []).append(ch)

            for name, items in sorted(by_name.items()):
                rel_path = f"{prefix}/{name}" if prefix else name
                if is_illegal_remote_entry_name(name):
                    skipped_security_excluded.append(rel_path)
                    continue
                folders = [it for it in items if it.is_folder]
                files = [it for it in items if not it.is_folder]

                if folders and _dir_intersects_filters(rel_path, path_filters):
                    canonical_dir = folders[0]
                    known_folders[(branch_label, rel_path)] = canonical_dir.file_id
                    if len(folders) > 1:
                        if allow_dedupe_write:
                            for dup_dir in folders[1:]:
                                dup_children = drive.list_children(ctx, dup_dir.file_id)
                                canon_children = {c.name: c for c in drive.list_children(ctx, canonical_dir.file_id)}
                                had_conflict = False
                                for dc in dup_children:
                                    cc = canon_children.get(dc.name)
                                    if cc is None:
                                        drive.move_entry(ctx, dc.file_id, old_parents=dc.parents, new_parent_id=canonical_dir.file_id)
                                    elif (
                                        (not dc.is_folder)
                                        and (not cc.is_folder)
                                        and dc.sha256 is not None
                                        and cc.sha256 is not None
                                        and dc.sha256 == cc.sha256
                                    ):
                                        quarantine_or_delete_remote_entry(
                                            ctx, drive, root_folder_id=root_folder_id, entry=dc,
                                            rel_path=f"{rel_path}/{dc.name}", batch_stamp=batch_stamp, delete=False,
                                            folder_cache=quarantine_folder_cache,
                                        )
                                    else:
                                        had_conflict = True
                                        if dc.is_folder or cc.is_folder:
                                            duplicate_dir_prefixes.append(f"{rel_path}/{dc.name}")
                                        duplicate_conflicts.append(
                                            ConflictItem(
                                                branch_key=branch_label,
                                                rel_path=f"{rel_path}/{dc.name}",
                                                kind="REMOTE_DUPLICATE",
                                                local_sha256=None,
                                                remote_sha256=dc.sha256,
                                                remediation="Resolve conflicting duplicate entries in Google Drive manually.",
                                            )
                                        )
                                if not had_conflict:
                                    quarantine_or_delete_remote_entry(
                                        ctx, drive, root_folder_id=root_folder_id, entry=dup_dir,
                                        rel_path=rel_path, batch_stamp=batch_stamp, delete=False,
                                        folder_cache=quarantine_folder_cache,
                                    )
                            if prefetched_children is not None:
                                prefetched_children.pop(canonical_dir.file_id, None)
                        else:
                            duplicate_dir_prefixes.append(rel_path)
                            duplicate_conflicts.append(
                                ConflictItem(
                                    branch_key=branch_label,
                                    rel_path=rel_path,
                                    kind="REMOTE_DUPLICATE",
                                    local_sha256=None,
                                    remote_sha256=None,
                                    remediation=f"Multiple Drive folders named '{rel_path}' exist; run a writable sync or merge them in Drive.",
                                )
                            )
                    next_level.append((canonical_dir.file_id, rel_path))

                if not files:
                    continue
                matches_filter = (not path_filters) or _matches_path_filter(rel_path, path_filters)
                has_folder_collision_scope = bool(folders) and _dir_intersects_filters(rel_path, path_filters)
                if not matches_filter and not has_folder_collision_scope:
                    continue

                non_native = [f for f in files if not f.mime_type.startswith(GOOGLE_APPS_MIME_PREFIX)]
                if len(non_native) < len(files) and matches_filter:
                    skipped_native_docs.append(rel_path)
                if not non_native:
                    continue

                cls = classifier.classify(rel_path)
                if cls == "hard_security":
                    if matches_filter:
                        skipped_security_excluded.append(rel_path)
                    continue
                if cls == "soft_excluded":
                    continue

                space_verdict = _is_path_in_sync_space(
                    ctx,
                    rel_path,
                    known_local_paths=known_local_paths,
                    match_cache=space_match_cache,
                    workspace_roots=workspace_roots,
                )
                if space_verdict == "security_denied":
                    if matches_filter:
                        skipped_security_excluded.append(rel_path)
                    continue
                if space_verdict != "in_space":
                    continue

                if folders:
                    duplicate_dir_prefixes.append(rel_path)
                    duplicate_conflicts.append(
                        ConflictItem(
                            branch_key=branch_label,
                            rel_path=rel_path,
                            kind="REMOTE_DUPLICATE",
                            local_sha256=None,
                            remote_sha256=non_native[0].sha256,
                            remediation=f"Both a Drive folder and file named '{rel_path}' exist; rename or remove one in Drive.",
                        )
                    )
                    continue

                if len(non_native) == 1:
                    result[rel_path] = non_native[0]
                else:
                    shas = {f.sha256 for f in non_native}
                    if len(shas) == 1 and None not in shas:
                        result[rel_path] = non_native[0]
                        if allow_dedupe_write:
                            for dup_file in non_native[1:]:
                                quarantine_or_delete_remote_entry(
                                    ctx, drive, root_folder_id=root_folder_id, entry=dup_file,
                                    rel_path=rel_path, batch_stamp=batch_stamp, delete=False,
                                    folder_cache=quarantine_folder_cache,
                                )
                    else:
                        duplicate_conflicts.append(
                            ConflictItem(
                                branch_key=branch_label,
                                rel_path=rel_path,
                                kind="REMOTE_DUPLICATE",
                                local_sha256=None,
                                remote_sha256=non_native[0].sha256,
                                remediation=f"Multiple Drive files named '{rel_path}' have different hashes; remove duplicates in Drive.",
                            )
                        )
        current_level = next_level
    return result


def scan_remote_tree(
    ctx: TaskContext,
    drive: DriveClient,
    cfg: GdriveWorkspaceConfig,
    *,
    root_folder_id: str,
    active_branch: str,
    allow_dedupe_write: bool,
    batch_stamp: str,
    known_local_paths: frozenset[str] = frozenset(),
    space_match_cache: Optional[dict[str, Literal["in_space", "out_of_space", "security_denied"]]] = None,
    path_filters: tuple[str, ...] = (),
    cached_repo_folder_id: str = "",
    cached_base_folder_id: str = "",
    allow_cache_write: bool = False,
    workspace_roots: Optional[tuple[str, str, str]] = None,
) -> RemoteTreeSnapshot:
    """Scan <root>/<repo_dir>/<base_dir>/ and active <root>/<repo_dir>/<slug>/ on Google Drive."""
    with prof_scope(ctx, "Gdws/ScanRemote"):
        base_branch = normalize_nfc(cfg.default_branch)
        base_dir_name = encode_base_branch_dir(base_branch)
        eff_cache = space_match_cache if space_match_cache is not None else {}
        eff_roots = workspace_roots if workspace_roots is not None else _hoist_workspace_roots(ctx)

        prefetched: dict[str, list[DriveEntry]] = {}
        cached_subfolders: dict[str, str] = {}
        if isinstance(drive, DriveClient) and cached_repo_folder_id:
            prefetch_ids = [root_folder_id, cached_repo_folder_id]
            if cached_base_folder_id and cached_base_folder_id not in prefetch_ids:
                prefetch_ids.append(cached_base_folder_id)
                cached_subfolders = load_cached_remote_folders(
                    ctx,
                    root_folder_id=root_folder_id,
                    repo_folder_id=cached_repo_folder_id,
                    base_folder_id=cached_base_folder_id,
                )
                if cached_subfolders:
                    if path_filters:
                        for d_rel, fid in cached_subfolders.items():
                            if _dir_intersects_filters(d_rel, path_filters):
                                prefetch_ids.append(fid)
                    else:
                        prefetch_ids.extend(cached_subfolders.values())
            with prof_scope(ctx, "PrefetchTopLevels"):
                prefetched = drive.list_children_batch(ctx, prefetch_ids)
            root_top = prefetched.get(root_folder_id, [])
        else:
            with prof_scope(ctx, "ListRoot"):
                root_top = drive.list_children(ctx, root_folder_id)

        state_entries = tuple(e for e in root_top if (not e.is_folder) and e.name == REMOTE_STATE_FILENAME)
        q_root_entry = next((e for e in root_top if e.is_folder and e.name == REMOTE_QUARANTINE_DIR), None)
        repo_dir_entry = next((e for e in root_top if e.is_folder and e.name == cfg.repo_dir), None)
        if repo_dir_entry is None:
            return RemoteTreeSnapshot(
                repo_folder_id=None,
                main_folder_id=None,
                active_overlay_folder_id=None,
                live_branch_slugs=frozenset(),
                main_files={},
                overlay_files={},
                managed_folder_ids=[],
                duplicate_conflicts=[],
                skipped_native_docs=[],
                skipped_security_excluded=[],
                known_folders={},
                state_entries=state_entries,
                quarantine_folder_id=q_root_entry.file_id if q_root_entry is not None else None,
                duplicate_dir_prefixes=(),
            )

        repo_id = repo_dir_entry.file_id
        if cached_repo_folder_id and repo_id == cached_repo_folder_id and repo_id in prefetched:
            repo_children = prefetched[repo_id]
        else:
            with prof_scope(ctx, "ListRepo"):
                repo_children = drive.list_children(ctx, repo_id)
        main_dir = next((e for e in repo_children if e.is_folder and e.name == base_dir_name), None)

        managed: list[str] = [repo_id]
        dup_conflicts: list[ConflictItem] = []
        dup_dir_prefixes: list[str] = []
        skipped_native: list[str] = []
        skipped_sec: list[str] = []
        known_folders: dict[tuple[str, str], str] = {}
        quarantine_folder_cache: dict[tuple[str, str], str] = {}
        if q_root_entry is not None:
            quarantine_folder_cache[(root_folder_id, REMOTE_QUARANTINE_DIR)] = q_root_entry.file_id

        main_files: dict[str, DriveEntry] = {}
        if main_dir is not None:
            base_prefetched = (
                prefetched
                if (
                    cached_repo_folder_id
                    and repo_id == cached_repo_folder_id
                    and cached_base_folder_id
                    and main_dir.file_id == cached_base_folder_id
                    and main_dir.file_id in prefetched
                )
                else None
            )
            with prof_scope(ctx, "BaseSubtree"):
                main_files = _scan_remote_subtree(
                    ctx, drive, cfg,
                    root_folder_id=root_folder_id, subtree_folder_id=main_dir.file_id,
                    branch_label=base_branch, allow_dedupe_write=allow_dedupe_write, batch_stamp=batch_stamp,
                    managed_folder_ids=managed, duplicate_conflicts=dup_conflicts,
                    skipped_native_docs=skipped_native, skipped_security_excluded=skipped_sec,
                    known_local_paths=known_local_paths, space_match_cache=eff_cache,
                    known_folders=known_folders, quarantine_folder_cache=quarantine_folder_cache,
                    duplicate_dir_prefixes=dup_dir_prefixes,
                    path_filters=path_filters,
                    prefetched_children=base_prefetched,
                    workspace_roots=eff_roots,
                )
            if allow_cache_write and not path_filters:
                base_folders = {rel_p: fid for (b_lbl, rel_p), fid in known_folders.items() if b_lbl == base_branch}
                _save_cached_remote_folders(
                    ctx,
                    root_folder_id=root_folder_id,
                    repo_folder_id=repo_id,
                    base_folder_id=main_dir.file_id,
                    folders=base_folders,
                    prev_folders=cached_subfolders if (repo_id == cached_repo_folder_id and main_dir.file_id == cached_base_folder_id) else None,
                )

        live_slugs: set[str] = set()
        overlay_dir: Optional[DriveEntry] = None
        overlay_files: dict[str, DriveEntry] = {}
        active_slug = encode_branch_slug(active_branch) if active_branch != base_branch else ""
        for child in repo_children:
            if not child.is_folder or child.name in (base_dir_name, REMOTE_QUARANTINE_DIR):
                continue
            live_slugs.add(child.name)
            if active_slug and child.name == active_slug and overlay_dir is None:
                overlay_dir = child
        if overlay_dir is not None:
            with prof_scope(ctx, "OverlaySubtree"):
                overlay_files = _scan_remote_subtree(
                    ctx, drive, cfg,
                    root_folder_id=root_folder_id, subtree_folder_id=overlay_dir.file_id,
                    branch_label=active_branch, allow_dedupe_write=allow_dedupe_write, batch_stamp=batch_stamp,
                    managed_folder_ids=managed, duplicate_conflicts=dup_conflicts,
                    skipped_native_docs=skipped_native, skipped_security_excluded=skipped_sec,
                    known_local_paths=known_local_paths, space_match_cache=eff_cache,
                    known_folders=known_folders, quarantine_folder_cache=quarantine_folder_cache,
                    duplicate_dir_prefixes=dup_dir_prefixes,
                    path_filters=path_filters,
                    prefetched_children=None,
                    workspace_roots=eff_roots,
                )

        return RemoteTreeSnapshot(
            repo_folder_id=repo_id,
            main_folder_id=main_dir.file_id if main_dir is not None else None,
            active_overlay_folder_id=overlay_dir.file_id if overlay_dir is not None else None,
            live_branch_slugs=frozenset(live_slugs),
            main_files=main_files,
            overlay_files=overlay_files,
            managed_folder_ids=managed,
            duplicate_conflicts=dup_conflicts,
            skipped_native_docs=sorted(set(skipped_native)),
            skipped_security_excluded=sorted(set(skipped_sec)),
            known_folders=known_folders,
            state_entries=state_entries,
            quarantine_folder_id=quarantine_folder_cache.get((root_folder_id, REMOTE_QUARANTINE_DIR)),
            duplicate_dir_prefixes=tuple(sorted(set(dup_dir_prefixes))),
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

    # Entity overlay ALWAYS wins over any stale tombstone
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
    # main/ was modified after branch tombstoned it -> Rule 5 real conflict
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
                if existing_id is not None and sess.remote_file_id != existing_id:
                    valid = False
                elif existing_id is None:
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

    try:
        uploaded = drive.upload_file(
            ctx,
            src_uri=src_uri,
            parent_id=parent_id,
            name=name,
            existing_file_id=existing_id,
            resume_session_uri=resume_uri,
            on_session_created=_record_session if local_info.size_bytes > RESUMABLE_THRESHOLD_BYTES else None,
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
            on_session_created=_record_session if local_info.size_bytes > RESUMABLE_THRESHOLD_BYTES else None,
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


def _classify_three_way(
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


def _matches_path_filter(rel_path: str, filters: tuple[str, ...]) -> bool:
    if not filters:
        return True
    for raw in filters:
        f = normalize_rel_path(raw)
        if not f:
            continue
        if rel_path == f or rel_path.startswith(f + "/"):
            return True
    return False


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


def _has_casefold_candidates(paths: list[str]) -> bool:
    """O(N) pure-memory check whether any two distinct paths share a casefolded name."""
    seen: set[str] = set()
    for p in paths:
        cf = p.casefold()
        if cf in seen:
            return True
        seen.add(cf)
    return False


def _compute_precheck_blocks(
    ctx: TaskContext,
    *,
    active_branch: str,
    base_branch: str,
    target_paths: list[str],
    collision_universe: list[str],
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
    ws_roots = _hoist_workspace_roots(ctx)

    if is_full_both:
        with prof_scope(ctx, "Gdws/Reconcile/StartPageToken"):
            pre_scan_token = drive.get_start_page_token(ctx)
    else:
        pre_scan_token = ""
    tree = scan_remote_tree(
        ctx, drive, cfg,
        root_folder_id=root_id, active_branch=branch_state.active_branch,
        allow_dedupe_write=can_write_remote, batch_stamp=batch_stamp,
        known_local_paths=known_local_paths, space_match_cache=space_match_cache,
        path_filters=eff_scan_filters,
        cached_repo_folder_id=wm.repo_folder_id,
        cached_base_folder_id=wm.base_folder_id,
        allow_cache_write=(not req.dry_run),
        workspace_roots=ws_roots,
    )
    if tree.repo_folder_id is None and can_write_remote:
        with prof_scope(ctx, "Gdws/Reconcile/EnsureRepoDir"):
            tree.repo_folder_id = drive.ensure_folder(ctx, root_id, cfg.repo_dir)
        tree.managed_folder_ids.append(tree.repo_folder_id)

    with prof_scope(ctx, "Gdws/RemoteState/Load"):
        canonical_state_entry, remote_state, state_dups = load_canonical_remote_state_with_dups(
            ctx, drive, root_id, prelisted_entries=tree.state_entries, allow_cache_write=(not req.dry_run)
        )
    has_remote_state_dups = bool(state_dups)

    if can_write_remote and has_pending_crash_rows:
        with prof_scope(ctx, "Gdws/Reconcile/Step0Pending"):
            remote_state = _flush_pending_baselines_step0(
                ctx, db, drive,
                root_folder_id=root_id,
                active_branch=branch_state.active_branch,
                default_branch=base_branch,
                tree=tree, remote_state=remote_state,
            )

    with prof_scope(ctx, "Gdws/Reconcile/BaselinesLoad"):
        all_baselines = load_baselines_snapshot(db)

    stale_baseline_deletes: list[tuple[str, str]] = []
    if not req.dry_run and soft_excluded_local:
        for norm_ex in soft_excluded_local:
            for bk in (base_branch, branch_state.active_branch):
                row_ex = all_baselines.get((bk, norm_ex))
                if row_ex is not None and not row_ex.is_pending_delete:
                    stale_baseline_deletes.append((bk, norm_ex))
                    all_baselines.pop((bk, norm_ex), None)

    all_paths: set[str] = set(local_files.keys()) | set(tree.main_files.keys()) | set(tree.overlay_files.keys())
    with prof_scope(ctx, "Gdws/Reconcile/BaselineUnion"):
        classifier = CompiledEligibilityClassifier(cfg)
        for (bk, rp) in list(all_baselines.keys()):
            if bk not in (base_branch, branch_state.active_branch):
                continue
            if rp in all_paths:
                continue
            if rp in known_local_paths:
                if not norm_path_filters or _matches_path_filter(rp, norm_path_filters):
                    all_paths.add(rp)
                continue
            if classifier.classify(rp) != "eligible":
                continue
            if _is_path_in_sync_space(
                ctx, rp, known_local_paths=known_local_paths, match_cache=space_match_cache, workspace_roots=ws_roots
            ) == "in_space":
                all_paths.add(rp)
            elif not req.dry_run:
                row_out = all_baselines.get((bk, rp))
                if row_out is not None and not row_out.is_pending_delete:
                    stale_baseline_deletes.append((bk, rp))
                    all_baselines.pop((bk, rp), None)

    filtered_paths = sorted(p for p in all_paths if _matches_path_filter(p, norm_path_filters))
    with prof_scope(ctx, "Gdws/GitProbe/BranchKeys"):
        path_to_branch, gitignored_set = resolve_branch_keys(
            ctx, branch_state, filtered_paths, default_branch=base_branch
        )

    precomputed_large_ignored: Optional[frozenset[str]] = None
    if (
        branch_state.has_git
        and branch_state.active_branch != base_branch
        and not norm_path_filters
        and cfg.git_large_file_warn_mb > 0
    ):
        thresh = cfg.git_large_file_warn_mb * 1024 * 1024
        oversized_set = {p for p, sz in local_sizes.items() if sz > thresh}
        if oversized_set and oversized_set.issubset(set(filtered_paths)):
            precomputed_large_ignored = gitignored_set
    with prof_scope(ctx, "Gdws/GitProbe/LargeWarnings"):
        large_warnings = detect_large_git_file_warnings(
            ctx,
            branch_state,
            local_sizes,
            warn_threshold_mb=cfg.git_large_file_warn_mb,
            default_branch=base_branch,
            precomputed_ignored=precomputed_large_ignored,
        )

    # Pre-check: unified case collisions across all_paths (lazy FS probe), route shadows, duplicate conflicts
    conflicts: list[ConflictItem] = list(tree.duplicate_conflicts)
    with prof_scope(ctx, "Gdws/Reconcile/Precheck"):
        collision_universe = sorted(all_paths | known_local_paths)
        blocked_paths, extra_conflicts = _compute_precheck_blocks(
            ctx,
            active_branch=branch_state.active_branch,
            base_branch=base_branch,
            target_paths=filtered_paths,
            collision_universe=collision_universe,
            local_files=local_files,
            path_to_branch=path_to_branch,
            tree=tree,
            case_sensitive_fs=case_sensitive_fs,
        )
        conflicts.extend(extra_conflicts)

    # Plan pass: compute decisions + mass push brake BEFORE mutating anything
    planned: list[tuple[str, str, str, Optional[LocalFileInfo], Optional[DriveEntry], bool, Optional[BaselineRow], Optional[SeqEntry]]] = []
    push_candidates: list[tuple[str, LocalFileInfo]] = []
    with prof_scope(ctx, "Gdws/Reconcile/PlanPass"):
        for p in filtered_paths:
            if p in blocked_paths:
                continue
            bk = path_to_branch.get(p, base_branch)
            # Route migration ONLY when a path moves from active_branch to shared base_branch via .gitignore
            if not req.dry_run and bk == base_branch and branch_state.active_branch != base_branch:
                alt_key = (branch_state.active_branch, p)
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
            rule = _classify_three_way(
                l_sha=l_sha, r_sha=r_sha, eff_b_sha=eff_b,
                seen_seq=seen_seq, m_entry=m_entry, tombstone_conflict=tomb_conflict,
            )
            planned.append((p, bk, rule, l_info, r_entry, r_is_ov, b_row, m_entry))
            if l_info is not None:
                will_push = (rule == "local_only" and req.direction in ("both", "push")) or (
                    rule == "conflict" and req.prefer == "local" and req.direction in ("both", "push")
                )
                if will_push:
                    push_candidates.append((bk, l_info))

    if stale_baseline_deletes and not req.dry_run:
        delete_baselines_batch(db, stale_baseline_deletes)

    # On base_branch with Git, lazily check .gitignore only for fast-forward overwrite candidates
    if can_write_local and not req.delete and branch_state.has_git and branch_state.active_branch == base_branch:
        ff_candidates = [
            p for p, _bk, rule, l_info, r_entry, _rov, _br, _me in planned
            if rule == "fast_forward" and l_info is not None and r_entry is not None
        ]
        if ff_candidates:
            with prof_scope(ctx, "Gdws/GitProbe/FastForwardGitignore"):
                gitignored_set = find_gitignored_paths(ctx, ff_candidates, strict=False)

    _check_mass_push_brake(push_candidates, yes=req.yes, dry_run=req.dry_run)

    pushed_count = 0
    pulled_count = 0
    quarantined_count = 0
    deleted_count = 0
    evaporated_count = 0
    skipped_direction_count = 0
    skipped_illegal: list[str] = []
    skipped_protected: list[str] = []
    state_mutations: list[StateMutation] = []
    pending_to_commit: list[tuple[str, str, bool]] = []
    folder_cache: dict[tuple[str, str], str] = dict(tree.known_folders)
    quarantine_folder_cache: dict[tuple[str, str], str] = {}
    if tree.quarantine_folder_id:
        quarantine_folder_cache[(root_id, REMOTE_QUARANTINE_DIR)] = tree.quarantine_folder_id
    equal_upserts: list[BaselineRow] = []
    equal_deletes: list[tuple[str, str]] = []
    deferred_evaporations: list[tuple[str, str]] = []  # (rel_path, file_id) to trash AFTER tombstone cancel commit

    total_actions = 0
    if not req.dry_run:
        for _p, _bk, _rule, _li, _re, _rov, _br, _me in planned:
            if _rule in ("fast_forward", "remote_only") and req.direction != "push":
                total_actions += 1
            elif _rule == "local_only" and req.direction != "pull":
                total_actions += 1
            elif _rule == "conflict" and req.prefer is not None:
                if (req.prefer == "local" and can_write_remote) or (req.prefer == "remote" and can_write_local):
                    total_actions += 1
    action_done = 0

    for p, bk, rule, l_info, r_entry, r_is_ov, b_row, m_entry in planned:
        l_sha = l_info.sha256 if l_info is not None else None
        r_sha = r_entry.sha256 if r_entry is not None else None
        m_q = m_entry.q if m_entry is not None else 0
        seen_seq = b_row.seen_seq if b_row is not None else 0

        if rule == "equal":
            if l_sha is None:
                if (not req.dry_run) and b_row is not None and not b_row.is_pending_delete and b_row.pending_pushed_sha is None:
                    equal_deletes.append((bk, p))
            else:
                evap_main_ent: Optional[DriveEntry] = None
                if can_write_remote and bk != base_branch and r_is_ov and r_entry is not None and r_entry.can_trash:
                    cand_main = tree.main_files.get(p)
                    if cand_main is not None and cand_main.sha256 == r_sha:
                        evap_main_ent = cand_main

                if not req.dry_run:
                    if can_write_remote:
                        need_pend = l_sha if m_entry is None else None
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
                            else (r_entry.file_id if r_entry is not None else None)
                        ),
                        remote_is_overlay=(False if evap_main_ent is not None else r_is_ov),
                        pending_pushed_sha=need_pend,
                    )
                    if b_row != new_row:
                        equal_upserts.append(new_row)
                    if can_write_remote and need_pend is not None:
                        state_mutations.append(StateMutation("pushed", bk, p, l_sha))
                        pending_to_commit.append((bk, p, False))

                if evap_main_ent is not None and r_entry is not None:
                    tomb_cur = remote_state.get_tombstone(bk, p)
                    if tomb_cur is not None and tomb_cur.s is not None:
                        state_mutations.append(StateMutation("tombstone", bk, p, None))
                        deferred_evaporations.append((p, r_entry.file_id))
                    else:
                        with prof_scope(ctx, "Gdws/Reconcile/Evaporate"):
                            drive.trash_file(ctx, r_entry.file_id)
                        tree.overlay_files.pop(p, None)
                        evaporated_count += 1
            continue

        if rule in ("fast_forward", "remote_only"):
            if req.direction == "push":
                skipped_direction_count += 1
                continue
            if r_entry is not None:
                if (eff_is_windows and is_illegal_windows_rel_path(p)) or is_illegal_posix_rel_path(p):
                    skipped_illegal.append(p)
                    continue
                if can_write_local:
                    action_done += 1
                    _emit_progress(ctx, "sync", action_done, total_actions, f"pull {p}")
                    if rule == "fast_forward" and l_info is not None and (p in gitignored_set) and not req.delete:
                        with prof_scope(ctx, "Gdws/Reconcile/QuarantineLocal"):
                            backup_local_file_to_quarantine(ctx, p, batch_stamp=batch_stamp)
                        quarantined_count += 1
                    with prof_scope(ctx, "Gdws/Reconcile/Download"):
                        ok_dl, dl_sha = _download_with_protection(ctx, drive, entry=r_entry, rel_path=p)
                    if not ok_dl:
                        skipped_protected.append(p)
                        continue
                    upsert_baseline(
                        db,
                        BaselineRow(
                            branch=bk, rel_path=p, baseline_sha256=dl_sha or r_sha or "",
                            seen_seq=max(seen_seq, m_q),
                            remote_file_id=r_entry.file_id,
                            remote_is_overlay=r_is_ov,
                            pending_pushed_sha=None,
                        ),
                    )
                pulled_count += 1
            else:
                if p == ".gitignore":
                    skipped_protected.append(p)
                    continue
                if can_write_local:
                    action_done += 1
                    _emit_progress(ctx, "sync", action_done, total_actions, f"remove {p}")
                    with prof_scope(ctx, "Gdws/Reconcile/QuarantineLocal"):
                        q_status = _quarantine_local_with_protection(ctx, p, batch_stamp=batch_stamp, delete=req.delete)
                    if q_status == "protected":
                        skipped_protected.append(p)
                        continue
                    if q_status == "moved":
                        if req.delete:
                            deleted_count += 1
                        else:
                            quarantined_count += 1
                    if b_row is not None and not b_row.is_pending_delete:
                        delete_baseline(db, bk, p)
                else:
                    if req.delete:
                        deleted_count += 1
                    else:
                        quarantined_count += 1
            continue

        if rule == "local_only":
            if req.direction == "pull":
                skipped_direction_count += 1
                continue
            if l_info is not None:
                if can_write_remote:
                    action_done += 1
                    _emit_progress(ctx, "sync", action_done, total_actions, f"push {p}")
                    target_existing = r_entry if (bk == base_branch or r_is_ov) else None
                    with prof_scope(ctx, "Gdws/Reconcile/Upload"):
                        parent_id = _ensure_remote_parent_chain(
                            ctx, drive, root_folder_id=root_id, cfg=cfg, branch_key=bk, rel_path=p, tree=tree, folder_cache=folder_cache
                        )
                        uploaded = _upload_with_resumable_session(
                            ctx, db, drive,
                            branch_key=bk, rel_path=p, local_info=l_info,
                            parent_id=parent_id, existing_entry=target_existing,
                            expected_remote_sha=target_existing.sha256 if target_existing is not None else None,
                        )
                    if bk != base_branch:
                        tree.overlay_files[p] = uploaded
                    upsert_baseline(
                        db,
                        BaselineRow(
                            branch=bk, rel_path=p, baseline_sha256=l_info.sha256,
                            seen_seq=seen_seq,
                            remote_file_id=uploaded.file_id,
                            remote_is_overlay=(bk != base_branch),
                            pending_pushed_sha=l_info.sha256,
                        ),
                    )
                    state_mutations.append(StateMutation("pushed", bk, p, l_info.sha256))
                    if bk != base_branch:
                        tomb_prev = remote_state.get_tombstone(bk, p)
                        if tomb_prev is not None and tomb_prev.s is not None:
                            state_mutations.append(StateMutation("tombstone", bk, p, None))
                    pending_to_commit.append((bk, p, False))
                pushed_count += 1
            else:
                if can_write_remote:
                    action_done += 1
                    _emit_progress(ctx, "sync", action_done, total_actions, f"remote-remove {p}")
                    if r_entry is not None and (bk == base_branch or r_is_ov):
                        with prof_scope(ctx, "Gdws/Reconcile/QuarantineRemote"):
                            was_del, _ = quarantine_or_delete_remote_entry(
                                ctx, drive, root_folder_id=root_id, entry=r_entry,
                                rel_path=p, batch_stamp=batch_stamp, delete=req.delete,
                                folder_cache=quarantine_folder_cache,
                            )
                        if r_is_ov:
                            tree.overlay_files.pop(p, None)
                        if was_del:
                            deleted_count += 1
                        else:
                            quarantined_count += 1
                    main_ent = tree.main_files.get(p) if bk != base_branch else None
                    needs_tombstone = (bk != base_branch) and (main_ent is not None) and bool(main_ent.sha256)
                    orig_b = (
                        (main_ent.sha256 or "")
                        if needs_tombstone and main_ent is not None
                        else (b_row.baseline_sha256 if b_row is not None else (r_sha or ""))
                    )
                    upsert_baseline(
                        db,
                        BaselineRow(
                            branch=bk, rel_path=p, baseline_sha256=orig_b,
                            seen_seq=seen_seq,
                            remote_file_id=r_entry.file_id if r_entry is not None else None,
                            remote_is_overlay=(False if needs_tombstone else r_is_ov),
                            pending_pushed_sha=PENDING_DELETED_SENTINEL,
                        ),
                    )
                    state_mutations.append(StateMutation("pushed", bk, p, None))
                    if needs_tombstone:
                        state_mutations.append(StateMutation("tombstone", bk, p, orig_b))
                    pending_to_commit.append((bk, p, True))
                elif r_entry is not None and (bk == base_branch or r_is_ov):
                    if req.delete:
                        deleted_count += 1
                    else:
                        quarantined_count += 1
            continue

        # Rule 5: real conflict
        if req.prefer is None:
            conflicts.append(
                ConflictItem(
                    branch_key=bk,
                    rel_path=p,
                    kind="CONTENT_CONFLICT",
                    local_sha256=l_sha,
                    remote_sha256=r_sha,
                    remediation=f'Run "yscb gdrive-workspace sync \\"{p}\\" --prefer local" or "--prefer remote".',
                )
            )
            continue

        if req.prefer == "local":
            if can_write_remote:
                action_done += 1
                _emit_progress(ctx, "sync", action_done, total_actions, f"prefer-local {p}")
                if r_entry is not None and (bk == base_branch or r_is_ov):
                    with prof_scope(ctx, "Gdws/Reconcile/QuarantineRemote"):
                        was_del, _ = quarantine_or_delete_remote_entry(
                            ctx, drive, root_folder_id=root_id, entry=r_entry,
                            rel_path=p, batch_stamp=batch_stamp, delete=req.delete,
                            folder_cache=quarantine_folder_cache,
                        )
                    if r_is_ov:
                        tree.overlay_files.pop(p, None)
                    if was_del:
                        deleted_count += 1
                    else:
                        quarantined_count += 1
                if l_info is not None:
                    with prof_scope(ctx, "Gdws/Reconcile/PreferUpload"):
                        parent_id = _ensure_remote_parent_chain(
                            ctx, drive, root_folder_id=root_id, cfg=cfg, branch_key=bk, rel_path=p, tree=tree, folder_cache=folder_cache
                        )
                        uploaded = _upload_with_resumable_session(
                            ctx, db, drive,
                            branch_key=bk, rel_path=p, local_info=l_info,
                            parent_id=parent_id, existing_entry=None, expected_remote_sha=None,
                        )
                    if bk != base_branch:
                        tree.overlay_files[p] = uploaded
                    upsert_baseline(
                        db,
                        BaselineRow(
                            branch=bk, rel_path=p, baseline_sha256=l_info.sha256,
                            seen_seq=seen_seq, remote_file_id=uploaded.file_id,
                            remote_is_overlay=(bk != base_branch), pending_pushed_sha=l_info.sha256,
                        ),
                    )
                    state_mutations.append(StateMutation("pushed", bk, p, l_info.sha256))
                    if bk != base_branch:
                        state_mutations.append(StateMutation("tombstone", bk, p, None))
                    pending_to_commit.append((bk, p, False))
                    pushed_count += 1
                else:
                    main_ent = tree.main_files.get(p) if bk != base_branch else None
                    needs_tombstone = (bk != base_branch) and (main_ent is not None) and bool(main_ent.sha256)
                    orig_b = (
                        (main_ent.sha256 or "")
                        if needs_tombstone and main_ent is not None
                        else (r_sha or (b_row.baseline_sha256 if b_row is not None else ""))
                    )
                    upsert_baseline(
                        db,
                        BaselineRow(
                            branch=bk, rel_path=p, baseline_sha256=orig_b,
                            seen_seq=seen_seq, remote_file_id=None,
                            remote_is_overlay=(False if needs_tombstone else r_is_ov),
                            pending_pushed_sha=PENDING_DELETED_SENTINEL,
                        ),
                    )
                    state_mutations.append(StateMutation("pushed", bk, p, None))
                    if needs_tombstone:
                        state_mutations.append(StateMutation("tombstone", bk, p, orig_b))
                    pending_to_commit.append((bk, p, True))
            elif req.dry_run and req.direction in ("both", "push"):
                if r_entry is not None and (bk == base_branch or r_is_ov):
                    if req.delete:
                        deleted_count += 1
                    else:
                        quarantined_count += 1
                if l_info is not None:
                    pushed_count += 1
        elif req.prefer == "remote":
            if r_entry is not None and (
                (eff_is_windows and is_illegal_windows_rel_path(p)) or is_illegal_posix_rel_path(p)
            ):
                skipped_illegal.append(p)
                continue
            if p == ".gitignore":
                skipped_protected.append(p)
                continue
            if can_write_local:
                action_done += 1
                _emit_progress(ctx, "sync", action_done, total_actions, f"prefer-remote {p}")
                if r_entry is not None:
                    # Download & verify into staging BEFORE quarantining/deleting local file to prevent loss on failure
                    staging_uri = f"storage.local://@/staging/prefer_{uuid.uuid4().hex}.tmp"
                    try:
                        with prof_scope(ctx, "Gdws/Reconcile/PreferDownload"):
                            dl_sha = drive.download_file_to_vfs(
                                ctx, r_entry.file_id, staging_uri, expected_sha256=r_entry.sha256
                            )
                        if l_info is not None:
                            with prof_scope(ctx, "Gdws/Reconcile/QuarantineLocal"):
                                q_status = _quarantine_local_with_protection(ctx, p, batch_stamp=batch_stamp, delete=req.delete)
                            if q_status == "protected":
                                skipped_protected.append(p)
                                continue
                            if q_status == "moved":
                                if req.delete:
                                    deleted_count += 1
                                else:
                                    quarantined_count += 1
                        dst_uri = str(resolve_workspace_uri(ctx, p))
                        try:
                            ctx.vfs.move(staging_uri, dst_uri)
                        except YscbError as exc:
                            if exc.detail.code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED):
                                skipped_protected.append(p)
                                continue
                            raise
                        upsert_baseline(
                            db,
                            BaselineRow(
                                branch=bk, rel_path=p, baseline_sha256=dl_sha or r_sha or "",
                                seen_seq=max(seen_seq, m_q), remote_file_id=r_entry.file_id,
                                remote_is_overlay=r_is_ov, pending_pushed_sha=None,
                            ),
                        )
                        if can_write_remote and bk != base_branch:
                            tomb_cur = remote_state.get_tombstone(bk, p)
                            if tomb_cur is not None and tomb_cur.s is not None:
                                state_mutations.append(StateMutation("tombstone", bk, p, None))
                        pulled_count += 1
                    finally:
                        if ctx.vfs.exists(staging_uri):
                            ctx.vfs.delete(staging_uri)
                else:
                    if l_info is not None:
                        q_status = _quarantine_local_with_protection(ctx, p, batch_stamp=batch_stamp, delete=req.delete)
                        if q_status == "protected":
                            skipped_protected.append(p)
                            continue
                        if q_status == "moved":
                            if req.delete:
                                deleted_count += 1
                            else:
                                quarantined_count += 1
                    if b_row is not None and not b_row.is_pending_delete:
                        delete_baseline(db, bk, p)
            elif req.dry_run and req.direction in ("both", "pull"):
                if l_info is not None:
                    if req.delete:
                        deleted_count += 1
                    else:
                        quarantined_count += 1
                if r_entry is not None:
                    pulled_count += 1

    # Flush batched equal-rule baseline updates before remote state commit
    if not req.dry_run:
        if equal_deletes:
            delete_baselines_batch(db, equal_deletes)
        if equal_upserts:
            upsert_baselines_batch(db, equal_upserts)

    # Commit .yscb_workspace_state.json mutations at root_id with post-write verify & authoritative local WAL clear
    can_advance_cursor = is_full_both and not conflicts
    if can_write_remote and (state_mutations or can_advance_cursor or has_remote_state_dups):
        skip_prune_noop = (
            not state_mutations
            and not has_remote_state_dups
            and not has_pending_crash_rows
            and is_remote_state_prune_noop(
                remote_state,
                canonical=canonical_state_entry,
                active_branch=branch_state.active_branch,
                default_branch=base_branch,
                prune_live_slugs=tree.live_branch_slugs if can_advance_cursor else None,
            )
        )
        if not skip_prune_noop:
            _emit_progress(ctx, "commit", total_actions, total_actions, f"committing {REMOTE_STATE_FILENAME}")
            with prof_scope(ctx, "Gdws/RemoteState/Commit"):
                _, assigned = commit_state_mutations_with_verify(
                    ctx,
                    drive,
                    root_folder_id=root_id,
                    mutations=state_mutations,
                    active_branch=branch_state.active_branch,
                    default_branch=base_branch,
                    prune_live_slugs=tree.live_branch_slugs if can_advance_cursor else None,
                )
            committed = [
                (b, p, assigned[("pushed", b, p)], was_del)
                for b, p, was_del in pending_to_commit
                if ("pushed", b, p) in assigned
            ]
            clear_pending_after_verify(db, committed)
        # Safely trash overlay files whose stale tombstone cancellation has now been durably committed
        for ev_path, ev_fid in deferred_evaporations:
            with prof_scope(ctx, "Gdws/Reconcile/Evaporate"):
                drive.trash_file(ctx, ev_fid)
            tree.overlay_files.pop(ev_path, None)
            evaporated_count += 1
        # Evaporate active branch overlay folder ONLY when truly empty on Drive and trashable
        if can_advance_cursor and branch_state.active_branch != base_branch and tree.active_overlay_folder_id and not tree.overlay_files:
            with prof_scope(ctx, "Gdws/Reconcile/Evaporate"):
                remaining = drive.list_children(ctx, tree.active_overlay_folder_id)
                if not remaining:
                    ov_meta = drive.get_file(ctx, tree.active_overlay_folder_id)
                    if ov_meta.can_trash and not ov_meta.trashed:
                        drive.trash_file(ctx, tree.active_overlay_folder_id)
                        evaporated_count += 1

    if can_advance_cursor:
        update_sync_watermarks(
            db,
            changes_page_token=pre_scan_token,
            last_full_sync_ms=int(time.time() * 1000),
            last_active_branch=branch_state.active_branch,
            repo_folder_id=tree.repo_folder_id,
            base_folder_id=tree.main_folder_id,
        )

    sync_notes: list[str] = []
    if not local_files and not all_paths:
        sync_notes.append(
            "No files are opted into /gdws_sync yet; declare a 'gdws_sync' space in "
            "config://core/contribute.json (or a module's contributes/core.json) to include files."
        )
    return (
        SyncOutput(
            active_branch=branch_state.active_branch,
            direction=req.direction,
            dry_run=req.dry_run,
            pushed_count=pushed_count,
            pulled_count=pulled_count,
            quarantined_count=quarantined_count,
            deleted_count=deleted_count,
            evaporated_count=evaporated_count,
            skipped_direction_count=skipped_direction_count,
            skipped_security_excluded=tuple(tree.skipped_security_excluded),
            skipped_illegal_path=tuple(sorted(set(skipped_illegal))),
            skipped_protected=tuple(sorted(set(skipped_protected))),
            skipped_native_docs=tuple(tree.skipped_native_docs),
            conflicts=tuple(conflicts),
            large_git_file_warnings=large_warnings,
            notes=tuple(sync_notes),
        ),
        tree.managed_folder_ids,
    )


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
    local_files, local_sizes, _ = scan_local_workspace(ctx, db, cfg, allow_cache_write=False)
    if collect_local_sizes is not None:
        collect_local_sizes.update(local_sizes)
    if include_large_file_warnings:
        with prof_scope(ctx, "Gdws/GitProbe/LargeWarnings"):
            large_warnings = detect_large_git_file_warnings(
                ctx, branch_state, local_sizes, warn_threshold_mb=cfg.git_large_file_warn_mb, default_branch=cfg.default_branch
            )
    else:
        large_warnings = ()
    with prof_scope(ctx, "Gdws/Status/BaselinesLoad"):
        baselines = load_baselines_snapshot(db)
    with prof_scope(ctx, "Gdws/Status/QuarantineInspect"):
        q_stats = inspect_local_quarantine(ctx)

    base_branch = normalize_nfc(cfg.default_branch)
    known_local_paths = frozenset(local_files.keys())
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]] = {}
    ws_roots = _hoist_workspace_roots(ctx)
    with prof_scope(ctx, "Gdws/Status/BaselineUnion"):
        classifier = CompiledEligibilityClassifier(cfg)
        local_path_set: set[str] = set(local_files.keys())
        for bk, rp in baselines:
            if bk not in (base_branch, branch_state.active_branch):
                continue
            if rp in local_path_set:
                continue
            if (
                classifier.classify(rp) == "eligible"
                and _is_path_in_sync_space(
                    ctx, rp, known_local_paths=known_local_paths, match_cache=space_match_cache, workspace_roots=ws_roots
                ) == "in_space"
            ):
                local_path_set.add(rp)
        all_local_paths = sorted(local_path_set)

    pending_push = 0
    pending_push_paths: list[str] = []
    pending_pull = 0
    conflicts: list[ConflictItem] = []
    skipped_sec: tuple[str, ...] = ()
    resolved_drive_id = wm.drive_id

    if req.remote and drive is not None:
        root_id = cfg.root_folder_id.strip()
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
        skipped_sec = tuple(tree.skipped_security_excluded)
        conflicts.extend(tree.duplicate_conflicts)
        union_paths = sorted(local_path_set | set(tree.main_files.keys()) | set(tree.overlay_files.keys()))
        with prof_scope(ctx, "Gdws/GitProbe/BranchKeys"):
            path_to_branch, _ = resolve_branch_keys(ctx, branch_state, union_paths, default_branch=base_branch)
        with prof_scope(ctx, "Gdws/Status/Precheck"):
            blocked_paths, extra_conflicts = _compute_precheck_blocks(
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
                rule = _classify_three_way(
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
                        ConflictItem(bk, p, "CONTENT_CONFLICT", l_sha, r_sha, f'Resolve with "yscb gdrive-workspace sync \\"{p}\\" --prefer local|remote".')
                    )
    else:
        with prof_scope(ctx, "Gdws/Status/OfflineCompare"):
            def _is_offline_dirty(bk: str, rel_p: str, l_sha: Optional[str]) -> bool:
                b_row = baselines.get((bk, rel_p))
                eff_b = None if (b_row is None or b_row.is_pending_delete) else b_row.baseline_sha256
                return l_sha != eff_b or (b_row is not None and b_row.pending_pushed_sha is not None)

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


def compute_status(
    ctx: TaskContext,
    db: ModuleDatabase,
    cfg: GdriveWorkspaceConfig,
    req: StatusInput,
    *,
    drive: Optional[DriveClient] = None,
    initial_wm: Optional[WatermarkSnapshot] = None,
    case_sensitive_fs: Optional[bool] = None,
) -> StatusOutput:
    """100% read-only MVCC status computation (zero DB writes; zero network when req.remote=False)."""
    out, _ = compute_status_with_details(
        ctx,
        db,
        cfg,
        req,
        drive=drive,
        initial_wm=initial_wm,
        case_sensitive_fs=case_sensitive_fs,
    )
    return out
