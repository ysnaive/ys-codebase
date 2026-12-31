"""L3 local/remote workspace scanner, topology cache, and duplicate folder convergence."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Final, Literal, Mapping, Optional, Sequence
import uuid

from core.surface.sdk import (
    ErrorCode,
    ModuleDatabase,
    ProgressEvent,
    SpaceFileEntry,
    TaskContext,
    YscbError,
)
from sdk import ConflictItem

from ._prof import prof_scope
from .classifier import (
    CompiledEligibilityClassifier,
    encode_base_branch_dir,
    encode_branch_slug,
    is_illegal_remote_entry_name,
    normalize_nfc,
    normalize_rel_path,
)
from .config import (
    GOOGLE_APPS_MIME_PREFIX,
    REMOTE_QUARANTINE_DIR,
    REMOTE_STATE_FILENAME,
    SYNC_SPACE_ID,
    SYNC_SPACE_NAME,
    GdriveWorkspaceConfig,
)
from .drive_client import DriveClient, DriveEntry
from .quarantine import quarantine_or_delete_remote_entry, resolve_workspace_uri
from .state_store import load_hash_cache_snapshot, upsert_hash_cache_entries

_REMOTE_FOLDERS_CACHE_URI: Final[str] = "storage.local://@/cache/remote_folders.cache"
_REMOTE_FOLDERS_CACHE_MAX_ENTRIES: Final[int] = 2000
UNHASHED_DIRTY_SHA256: Final[str] = "!unhashed_dirty"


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


@dataclass(slots=True)
class _SubtreeScanContext:
    """Shared mutable accumulators and options for scanning a remote Drive subtree."""

    ctx: TaskContext
    drive: DriveClient
    cfg: GdriveWorkspaceConfig
    classifier: CompiledEligibilityClassifier
    root_folder_id: str
    branch_label: str
    allow_dedupe_write: bool
    batch_stamp: str
    managed_folder_ids: list[str]
    duplicate_conflicts: list[ConflictItem]
    skipped_native_docs: list[str]
    skipped_security_excluded: list[str]
    known_local_paths: frozenset[str]
    space_match_cache: dict[str, Literal["in_space", "out_of_space", "security_denied"]]
    known_folders: dict[tuple[str, str], str]
    quarantine_folder_cache: dict[tuple[str, str], str]
    duplicate_dir_prefixes: list[str]
    path_filters: tuple[str, ...]
    prefetched_children: Optional[dict[str, list[DriveEntry]]]
    workspace_roots: tuple[str, str, str]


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


def is_path_in_sync_space(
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
        verdict: Literal["in_space", "out_of_space", "security_denied"] = (
            "security_denied" if exc.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED) else "out_of_space"
        )
        match_cache[rel_path] = verdict
        return verdict
    except ValueError:
        match_cache[rel_path] = "out_of_space"
        return "out_of_space"
    in_sync = any(sid.name == SYNC_SPACE_NAME for sid in matched)
    out: Literal["in_space", "out_of_space", "security_denied"] = "in_space" if in_sync else "out_of_space"
    match_cache[rel_path] = out
    return out


def emit_progress(ctx: TaskContext, phase: str, completed: int, total: int, message: str) -> None:
    """Emit structured progress event when ctx supports report_progress (safe for minimal test fakes)."""
    try:
        ctx.report_progress(ProgressEvent(phase=phase, completed=completed, total=total, message=message))
    except AttributeError:
        return


def dir_intersects_filters(dir_rel: str, filters: tuple[str, ...]) -> bool:
    """Return True iff dir_rel may contain or lie within any normalized path filter."""
    if not filters:
        return True
    dir_slash = f"{dir_rel}/"
    return any(f == dir_rel or f.startswith(dir_slash) or dir_rel.startswith(f"{f}/") for f in filters)


def matches_path_filter(rel_path: str, filters: tuple[str, ...]) -> bool:
    """Return True iff rel_path matches any normalized file or directory prefix filter."""
    if not filters:
        return True
    for raw in filters:
        f = normalize_rel_path(raw)
        if f and (rel_path == f or rel_path.startswith(f + "/")):
            return True
    return False


def hoist_workspace_roots(ctx: TaskContext) -> tuple[str, str, str]:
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
    offline_baseline_targets: Optional[Mapping[str, frozenset[str]]] = None,
    classifier: Optional[CompiledEligibilityClassifier] = None,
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
        can_skip_dirty_hash = (not allow_cache_write) and (offline_baseline_targets is not None)

        with prof_scope(ctx, "Classify"):
            clf = classifier if classifier is not None else CompiledEligibilityClassifier(cfg)
            for norm, size_b, mtime_ns, blake in raw_entries:
                cls = clf.classify(norm, already_normalized=True)
                if cls == "hard_security":
                    continue
                if cls == "soft_excluded":
                    soft_excluded_paths.append(norm)
                    continue
                local_sizes[norm] = size_b
                if hash_filters and not matches_path_filter(norm, hash_filters):
                    continue
                cached = hash_cache.get(norm)
                if cached is not None and cached[0] == size_b and cached[1] == mtime_ns and (
                    (blake != "" and cached[2] == blake) or blake == ""
                ):
                    local_files[norm] = LocalFileInfo(rel_path=norm, sha256=cached[3], size_bytes=size_b)
                elif can_skip_dirty_hash:
                    targets = offline_baseline_targets.get(norm) if offline_baseline_targets is not None else None
                    if not targets or (
                        cached is not None and len(targets) == 1 and cached[3] in targets and size_b != cached[0]
                    ):
                        local_files[norm] = LocalFileInfo(
                            rel_path=norm, sha256=UNHASHED_DIRTY_SHA256, size_bytes=size_b
                        )
                    else:
                        hash_misses.append((norm, size_b, mtime_ns, blake))
                else:
                    hash_misses.append((norm, size_b, mtime_ns, blake))

        if hash_misses:
            with prof_scope(ctx, "HashMiss"):
                host_root, project_root, yscb_prefix = hoist_workspace_roots(ctx)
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


def _fetch_level_children(
    ctx: TaskContext,
    drive: DriveClient,
    level: Sequence[tuple[str, str]],
    prefetched_children: Optional[dict[str, list[DriveEntry]]],
) -> dict[str, list[DriveEntry]]:
    """Fetch children for all folders in a BFS level using prefetched data or Drive batch listing."""
    children_by_parent: dict[str, list[DriveEntry]] = {}
    missing_ids: list[str] = []
    for fid, _ in level:
        if prefetched_children is not None and fid in prefetched_children:
            children_by_parent[fid] = prefetched_children[fid]
        else:
            missing_ids.append(fid)
    if missing_ids:
        if len(missing_ids) > 1:
            children_by_parent.update(drive.list_children_batch(ctx, missing_ids))
        else:
            children_by_parent[missing_ids[0]] = drive.list_children(ctx, missing_ids[0])
    return children_by_parent


def _merge_duplicate_folder_group(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    root_folder_id: str,
    folders: Sequence[DriveEntry],
    rel_prefix: str,
    branch_label: str,
    batch_stamp: str,
    quarantine_folder_cache: dict[tuple[str, str], str],
    duplicate_conflicts: list[ConflictItem],
    duplicate_dir_prefixes: list[str],
    prefetched_children: Optional[dict[str, list[DriveEntry]]] = None,
    is_repo_root: bool = False,
    base_dir_name: str = "",
    base_branch: str = "",
    depth: int = 0,
) -> bool:
    """Recursively merge duplicate Drive folders into oldest canonical folder; returns True iff any conflict occurred."""
    if len(folders) <= 1 or depth > 32:
        return False
    canonical_dir = folders[0]
    any_conflict = False
    for dup_dir in folders[1:]:
        dup_children = drive.list_children(ctx, dup_dir.file_id)
        canon_children = {c.name: c for c in drive.list_children(ctx, canonical_dir.file_id)}
        had_conflict = False
        for dc in dup_children:
            child_rel = "" if is_repo_root else (f"{rel_prefix}/{dc.name}" if rel_prefix else dc.name)
            child_branch = (
                (base_branch if dc.name == base_dir_name else dc.name) if is_repo_root else branch_label
            )
            cc = canon_children.get(dc.name)
            if cc is None:
                drive.move_entry(ctx, dc.file_id, old_parents=dc.parents, new_parent_id=canonical_dir.file_id)
                canon_children[dc.name] = dc
            elif dc.is_folder and cc.is_folder:
                sub_conflict = _merge_duplicate_folder_group(
                    ctx, drive, root_folder_id=root_folder_id, folders=(cc, dc),
                    rel_prefix=child_rel, branch_label=child_branch, batch_stamp=batch_stamp,
                    quarantine_folder_cache=quarantine_folder_cache,
                    duplicate_conflicts=duplicate_conflicts, duplicate_dir_prefixes=duplicate_dir_prefixes,
                    prefetched_children=prefetched_children, is_repo_root=False, depth=depth + 1,
                )
                if sub_conflict:
                    had_conflict = True
            elif (
                (not dc.is_folder) and (not cc.is_folder)
                and dc.sha256 is not None and cc.sha256 is not None and dc.sha256 == cc.sha256
            ):
                quarantine_or_delete_remote_entry(
                    ctx, drive, root_folder_id=root_folder_id, entry=dc,
                    rel_path=child_rel or dc.name, batch_stamp=batch_stamp, delete=False,
                    folder_cache=quarantine_folder_cache,
                )
            else:
                had_conflict = True
                if child_rel and (dc.is_folder or cc.is_folder):
                    duplicate_dir_prefixes.append(child_rel)
                duplicate_conflicts.append(
                    ConflictItem(
                        branch_key=child_branch, rel_path=child_rel or dc.name, kind="REMOTE_DUPLICATE",
                        local_sha256=None, remote_sha256=dc.sha256,
                        remediation="Resolve conflicting duplicate entries in Google Drive manually.",
                    )
                )
        if not had_conflict:
            quarantine_or_delete_remote_entry(
                ctx, drive, root_folder_id=root_folder_id, entry=dup_dir,
                rel_path=rel_prefix or dup_dir.name, batch_stamp=batch_stamp, delete=False,
                folder_cache=quarantine_folder_cache,
            )
        else:
            any_conflict = True
    if prefetched_children is not None:
        prefetched_children.pop(canonical_dir.file_id, None)
    return any_conflict


def _process_remote_folder_group(
    sc: _SubtreeScanContext,
    rel_path: str,
    folders: list[DriveEntry],
    next_level: list[tuple[str, str]],
) -> None:
    """Process one or more same-named Drive folders at rel_path during BFS scanning."""
    canonical_dir = folders[0]
    sc.known_folders[(sc.branch_label, rel_path)] = canonical_dir.file_id
    if len(folders) > 1:
        if sc.allow_dedupe_write:
            _merge_duplicate_folder_group(
                sc.ctx, sc.drive,
                root_folder_id=sc.root_folder_id,
                folders=folders,
                rel_prefix=rel_path,
                branch_label=sc.branch_label,
                batch_stamp=sc.batch_stamp,
                quarantine_folder_cache=sc.quarantine_folder_cache,
                duplicate_conflicts=sc.duplicate_conflicts,
                duplicate_dir_prefixes=sc.duplicate_dir_prefixes,
                prefetched_children=sc.prefetched_children,
            )
        else:
            sc.duplicate_dir_prefixes.append(rel_path)
            sc.duplicate_conflicts.append(
                ConflictItem(
                    branch_key=sc.branch_label,
                    rel_path=rel_path,
                    kind="REMOTE_DUPLICATE",
                    local_sha256=None,
                    remote_sha256=None,
                    remediation=f"Multiple Drive folders named '{rel_path}' exist; run a writable sync or merge them in Drive.",
                )
            )
    next_level.append((canonical_dir.file_id, rel_path))


def _process_remote_file_group(
    sc: _SubtreeScanContext,
    rel_path: str,
    files: list[DriveEntry],
    has_sibling_folder: bool,
    result: dict[str, DriveEntry],
) -> None:
    """Classify and converge one or more same-named Drive files at rel_path."""
    matches_filter = (not sc.path_filters) or matches_path_filter(rel_path, sc.path_filters)
    has_folder_collision_scope = has_sibling_folder and dir_intersects_filters(rel_path, sc.path_filters)
    if not matches_filter and not has_folder_collision_scope:
        return

    non_native = [f for f in files if not f.mime_type.startswith(GOOGLE_APPS_MIME_PREFIX)]
    if len(non_native) < len(files) and matches_filter:
        sc.skipped_native_docs.append(rel_path)
    if not non_native:
        return

    cls = sc.classifier.classify(rel_path)
    if cls == "hard_security":
        if matches_filter:
            sc.skipped_security_excluded.append(rel_path)
        return
    if cls == "soft_excluded":
        return

    space_verdict = is_path_in_sync_space(
        sc.ctx,
        rel_path,
        known_local_paths=sc.known_local_paths,
        match_cache=sc.space_match_cache,
        workspace_roots=sc.workspace_roots,
    )
    if space_verdict == "security_denied":
        if matches_filter:
            sc.skipped_security_excluded.append(rel_path)
        return
    if space_verdict != "in_space":
        return

    if has_sibling_folder:
        sc.duplicate_dir_prefixes.append(rel_path)
        sc.duplicate_conflicts.append(
            ConflictItem(
                branch_key=sc.branch_label,
                rel_path=rel_path,
                kind="REMOTE_DUPLICATE",
                local_sha256=None,
                remote_sha256=non_native[0].sha256,
                remediation=f"Both a Drive folder and file named '{rel_path}' exist; rename or remove one in Drive.",
            )
        )
        return

    if len(non_native) == 1:
        result[rel_path] = non_native[0]
        return

    shas = {f.sha256 for f in non_native}
    if len(shas) == 1 and None not in shas:
        result[rel_path] = non_native[0]
        if sc.allow_dedupe_write:
            for dup_file in non_native[1:]:
                quarantine_or_delete_remote_entry(
                    sc.ctx, sc.drive, root_folder_id=sc.root_folder_id, entry=dup_file,
                    rel_path=rel_path, batch_stamp=sc.batch_stamp, delete=False,
                    folder_cache=sc.quarantine_folder_cache,
                )
    else:
        sc.duplicate_conflicts.append(
            ConflictItem(
                branch_key=sc.branch_label,
                rel_path=rel_path,
                kind="REMOTE_DUPLICATE",
                local_sha256=None,
                remote_sha256=non_native[0].sha256,
                remediation=f"Multiple Drive files named '{rel_path}' have different hashes; remove duplicates in Drive.",
            )
        )


def _scan_remote_subtree(sc: _SubtreeScanContext, subtree_folder_id: str) -> dict[str, DriveEntry]:
    """BFS-scan a Drive folder tree with prefetched/batched level listing, duplicate convergence, and path pruning."""
    result: dict[str, DriveEntry] = {}
    current_level: list[tuple[str, str]] = [(subtree_folder_id, "")]
    folders_scanned = 0

    while current_level:
        next_level: list[tuple[str, str]] = []
        children_by_parent = _fetch_level_children(sc.ctx, sc.drive, current_level, sc.prefetched_children)

        for folder_id, prefix in current_level:
            sc.managed_folder_ids.append(folder_id)
            folders_scanned += 1
            if folders_scanned == 1 or folders_scanned % 5 == 0:
                emit_progress(
                    sc.ctx,
                    "scan",
                    folders_scanned,
                    folders_scanned + len(next_level),
                    f"scanning remote {sc.branch_label}/{prefix or '.'}",
                )
            by_name: dict[str, list[DriveEntry]] = {}
            for ch in children_by_parent.get(folder_id, []):
                by_name.setdefault(ch.name, []).append(ch)

            for name, items in sorted(by_name.items()):
                rel_path = f"{prefix}/{name}" if prefix else name
                if is_illegal_remote_entry_name(name):
                    sc.skipped_security_excluded.append(rel_path)
                    continue
                folders = [it for it in items if it.is_folder]
                files = [it for it in items if not it.is_folder]
                if folders and dir_intersects_filters(rel_path, sc.path_filters):
                    _process_remote_folder_group(sc, rel_path, folders, next_level)
                if files:
                    _process_remote_file_group(sc, rel_path, files, bool(folders), result)
        current_level = next_level
    return result


def _merge_readonly_file_maps(
    per_folder_files: Sequence[dict[str, DriveEntry]],
    *,
    branch_label: str,
    duplicate_conflicts: list[ConflictItem],
) -> dict[str, DriveEntry]:
    """Merge file maps scanned from duplicate top-level folders without dropping unique entries."""
    merged: dict[str, DriveEntry] = {}
    conflicted_paths: set[str] = set()
    for fmap in per_folder_files:
        for rel_path, entry in fmap.items():
            if rel_path in conflicted_paths:
                continue
            prev = merged.get(rel_path)
            if prev is None:
                merged[rel_path] = entry
                continue
            if prev.sha256 is not None and entry.sha256 is not None and prev.sha256 == entry.sha256:
                if (entry.created_time, entry.file_id) < (prev.created_time, prev.file_id):
                    merged[rel_path] = entry
                continue
            conflicted_paths.add(rel_path)
            merged.pop(rel_path, None)
            duplicate_conflicts.append(
                ConflictItem(
                    branch_key=branch_label,
                    rel_path=rel_path,
                    kind="REMOTE_DUPLICATE",
                    local_sha256=None,
                    remote_sha256=prev.sha256,
                    remediation=f"Multiple top-level Drive folders contain conflicting copies of '{rel_path}'; merge in Drive.",
                )
            )
    return merged


def _scan_branch_folder_group(
    sc: _SubtreeScanContext,
    branch_dirs: Sequence[DriveEntry],
) -> dict[str, DriveEntry]:
    """Scan one or more duplicate top-level branch folders (converging on Drive when writable, in-memory otherwise)."""
    if not branch_dirs:
        return {}
    if len(branch_dirs) == 1:
        return _scan_remote_subtree(sc, branch_dirs[0].file_id)
    if sc.allow_dedupe_write:
        _merge_duplicate_folder_group(
            sc.ctx, sc.drive,
            root_folder_id=sc.root_folder_id,
            folders=branch_dirs,
            rel_prefix="",
            branch_label=sc.branch_label,
            batch_stamp=sc.batch_stamp,
            quarantine_folder_cache=sc.quarantine_folder_cache,
            duplicate_conflicts=sc.duplicate_conflicts,
            duplicate_dir_prefixes=sc.duplicate_dir_prefixes,
            prefetched_children=sc.prefetched_children,
        )
        sc.prefetched_children = None
        return _scan_remote_subtree(sc, branch_dirs[0].file_id)
    sc.prefetched_children = None
    per_folder = [_scan_remote_subtree(sc, d.file_id) for d in branch_dirs]
    return _merge_readonly_file_maps(
        per_folder, branch_label=sc.branch_label, duplicate_conflicts=sc.duplicate_conflicts
    )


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
        eff_roots = workspace_roots if workspace_roots is not None else hoist_workspace_roots(ctx)
        classifier = CompiledEligibilityClassifier(cfg)

        prefetched: dict[str, list[DriveEntry]] = {}
        cached_subfolders: dict[str, str] = {}
        if cached_repo_folder_id:
            prefetch_ids = [root_folder_id, cached_repo_folder_id]
            if cached_base_folder_id and cached_base_folder_id not in prefetch_ids:
                prefetch_ids.append(cached_base_folder_id)
                cached_subfolders = load_cached_remote_folders(
                    ctx, root_folder_id=root_folder_id,
                    repo_folder_id=cached_repo_folder_id, base_folder_id=cached_base_folder_id,
                )
                if cached_subfolders:
                    if path_filters:
                        prefetch_ids.extend(
                            fid for d_rel, fid in cached_subfolders.items() if dir_intersects_filters(d_rel, path_filters)
                        )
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
        repo_dirs = [e for e in root_top if e.is_folder and e.name == cfg.repo_dir]
        if not repo_dirs:
            return RemoteTreeSnapshot(
                repo_folder_id=None, main_folder_id=None, active_overlay_folder_id=None,
                live_branch_slugs=frozenset(), main_files={}, overlay_files={},
                managed_folder_ids=[], duplicate_conflicts=[], skipped_native_docs=[],
                skipped_security_excluded=[], known_folders={}, state_entries=state_entries,
                quarantine_folder_id=q_root_entry.file_id if q_root_entry is not None else None,
                duplicate_dir_prefixes=(),
            )

        repo_id = repo_dirs[0].file_id
        managed: list[str] = [repo_id]
        dup_conflicts: list[ConflictItem] = []
        dup_dir_prefixes: list[str] = []
        skipped_native: list[str] = []
        skipped_sec: list[str] = []
        known_folders: dict[tuple[str, str], str] = {}
        quarantine_folder_cache: dict[tuple[str, str], str] = {}
        if q_root_entry is not None:
            quarantine_folder_cache[(root_folder_id, REMOTE_QUARANTINE_DIR)] = q_root_entry.file_id

        if len(repo_dirs) > 1:
            prefetched.clear()
            if allow_dedupe_write:
                _merge_duplicate_folder_group(
                    ctx, drive, root_folder_id=root_folder_id, folders=repo_dirs,
                    rel_prefix="", branch_label=base_branch, batch_stamp=batch_stamp,
                    quarantine_folder_cache=quarantine_folder_cache,
                    duplicate_conflicts=dup_conflicts, duplicate_dir_prefixes=dup_dir_prefixes,
                    is_repo_root=True, base_dir_name=base_dir_name, base_branch=base_branch,
                )
                with prof_scope(ctx, "ListRepo"):
                    repo_children = drive.list_children(ctx, repo_id)
            else:
                repo_ids = [d.file_id for d in repo_dirs]
                managed = list(repo_ids)
                with prof_scope(ctx, "ListRepo"):
                    grouped_repos = drive.list_children_batch(ctx, repo_ids)
                repo_children = sorted(
                    (ch for rid in repo_ids for ch in grouped_repos.get(rid, ())),
                    key=lambda e: (e.created_time, e.file_id),
                )
        elif cached_repo_folder_id and repo_id == cached_repo_folder_id and repo_id in prefetched:
            repo_children = prefetched[repo_id]
        else:
            with prof_scope(ctx, "ListRepo"):
                repo_children = drive.list_children(ctx, repo_id)

        main_dirs = [e for e in repo_children if e.is_folder and e.name == base_dir_name]
        main_dir = main_dirs[0] if main_dirs else None
        main_files: dict[str, DriveEntry] = {}
        if main_dirs:
            base_prefetched = (
                prefetched
                if (
                    len(repo_dirs) == 1
                    and len(main_dirs) == 1
                    and cached_repo_folder_id
                    and repo_id == cached_repo_folder_id
                    and cached_base_folder_id
                    and main_dir is not None
                    and main_dir.file_id == cached_base_folder_id
                    and main_dir.file_id in prefetched
                )
                else None
            )
            base_sc = _SubtreeScanContext(
                ctx=ctx, drive=drive, cfg=cfg, classifier=classifier, root_folder_id=root_folder_id,
                branch_label=base_branch, allow_dedupe_write=allow_dedupe_write, batch_stamp=batch_stamp,
                managed_folder_ids=managed, duplicate_conflicts=dup_conflicts,
                skipped_native_docs=skipped_native, skipped_security_excluded=skipped_sec,
                known_local_paths=known_local_paths, space_match_cache=eff_cache,
                known_folders=known_folders, quarantine_folder_cache=quarantine_folder_cache,
                duplicate_dir_prefixes=dup_dir_prefixes, path_filters=path_filters,
                prefetched_children=base_prefetched, workspace_roots=eff_roots,
            )
            with prof_scope(ctx, "BaseSubtree"):
                main_files = _scan_branch_folder_group(base_sc, main_dirs)
            if allow_cache_write and not path_filters and len(repo_dirs) == 1 and len(main_dirs) == 1 and main_dir is not None:
                base_folders = {rel_p: fid for (b_lbl, rel_p), fid in known_folders.items() if b_lbl == base_branch}
                _save_cached_remote_folders(
                    ctx, root_folder_id=root_folder_id, repo_folder_id=repo_id, base_folder_id=main_dir.file_id,
                    folders=base_folders,
                    prev_folders=cached_subfolders if (repo_id == cached_repo_folder_id and main_dir.file_id == cached_base_folder_id) else None,
                )

        live_slugs: set[str] = set()
        overlay_dirs: list[DriveEntry] = []
        active_slug = encode_branch_slug(active_branch) if active_branch != base_branch else ""
        for child in repo_children:
            if not child.is_folder or child.name in (base_dir_name, REMOTE_QUARANTINE_DIR):
                continue
            live_slugs.add(child.name)
            if active_slug and child.name == active_slug:
                overlay_dirs.append(child)
        overlay_files: dict[str, DriveEntry] = {}
        if overlay_dirs:
            ov_sc = _SubtreeScanContext(
                ctx=ctx, drive=drive, cfg=cfg, classifier=classifier, root_folder_id=root_folder_id,
                branch_label=active_branch, allow_dedupe_write=allow_dedupe_write, batch_stamp=batch_stamp,
                managed_folder_ids=managed, duplicate_conflicts=dup_conflicts,
                skipped_native_docs=skipped_native, skipped_security_excluded=skipped_sec,
                known_local_paths=known_local_paths, space_match_cache=eff_cache,
                known_folders=known_folders, quarantine_folder_cache=quarantine_folder_cache,
                duplicate_dir_prefixes=dup_dir_prefixes, path_filters=path_filters,
                prefetched_children=None, workspace_roots=eff_roots,
            )
            with prof_scope(ctx, "OverlaySubtree"):
                overlay_files = _scan_branch_folder_group(ov_sc, overlay_dirs)

        return RemoteTreeSnapshot(
            repo_folder_id=repo_id,
            main_folder_id=main_dir.file_id if main_dir is not None else None,
            active_overlay_folder_id=overlay_dirs[0].file_id if overlay_dirs else None,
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
