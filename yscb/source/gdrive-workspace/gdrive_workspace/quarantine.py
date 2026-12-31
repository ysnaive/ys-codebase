"""L2 symmetric local/remote quarantine safety net with canTrash fallback and aged cleanup."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
import time
from typing import Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError

from .classifier import normalize_rel_path
from .config import LOCAL_QUARANTINE_PREFIX, REMOTE_QUARANTINE_DIR
from .drive_client import DriveClient, DriveEntry


@dataclass(frozen=True, slots=True)
class LocalQuarantineStats:
    """Summary of local storage.local://@/quarantine/ usage."""

    file_count: int
    total_bytes: int


def make_batch_stamp(tag: str = "sync") -> str:
    """UTC batch timestamp directory name (e.g. 20261227_140500_sync)."""
    return f"{time.strftime('%Y%m%d_%H%M%S', time.gmtime())}_{tag}"


def resolve_workspace_uri(
    ctx: TaskContext,
    rel_path: str,
    *,
    host_root: Optional[str] = None,
    project_root: Optional[str] = None,
    yscb_prefix: Optional[str] = None,
) -> SemanticUri:
    """Resolve a workspace-root-relative POSIX path to its exact Core SemanticUri."""
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise YscbError(ErrorCode.ACCESS_DENIED, "Empty workspace relative path.")
    trim_chars = "/\\"
    if host_root is None:
        host_hp = ctx.vfs.try_get_physical_path("yscb.host://")
        host_root = str(host_hp).rstrip(trim_chars) if host_hp is not None else ""
    if project_root is None:
        proj_hp = ctx.vfs.try_get_physical_path("project://")
        project_root = str(proj_hp).rstrip(trim_chars) if proj_hp is not None else ""
    if host_root and project_root and host_root != project_root:
        # Separate project_root vs host_dir: route yscb_root-resident mounts (e.g. .yscb/source/) under host_root first.
        if yscb_prefix is None:
            ws_str = str(ctx.workspace_root).rstrip(trim_chars)
            yscb_name = ws_str.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            yscb_prefix = f"{yscb_name}/" if yscb_name else ""
        if yscb_prefix and norm.startswith(yscb_prefix):
            return ctx.resolve_uri(f"{host_root}/{norm}")
        return ctx.resolve_uri(f"{project_root}/{norm}")
    base_root = host_root or project_root or str(ctx.workspace_root).rstrip(trim_chars)
    return ctx.resolve_uri(f"{base_root}/{norm}")


def quarantine_local_file(
    ctx: TaskContext,
    rel_path: str,
    *,
    batch_stamp: str,
    delete: bool = False,
) -> bool:
    """Move workspace file to local quarantine (or unlink when delete=True)."""
    norm = normalize_rel_path(rel_path)
    src_uri = resolve_workspace_uri(ctx, norm)
    if not ctx.vfs.exists(src_uri):
        return False
    if delete:
        return bool(ctx.vfs.delete(src_uri))
    dst_uri = f"{LOCAL_QUARANTINE_PREFIX}/{batch_stamp}/{norm}"
    parsed = SemanticUri.parse(dst_uri)
    parent = PurePosixPath(parsed.rel_path).parent
    if str(parent) not in ("", "."):
        ctx.vfs.mkdir(SemanticUri(parsed.scheme, parent.as_posix()), parents=True)
    ctx.vfs.move(src_uri, dst_uri)
    return True


def backup_local_file_to_quarantine(
    ctx: TaskContext,
    rel_path: str,
    *,
    batch_stamp: str,
) -> bool:
    """Copy local file bytes into local quarantine (for non-Git large file fast-forward overwrite backup)."""
    norm = normalize_rel_path(rel_path)
    src_uri = resolve_workspace_uri(ctx, norm)
    if not ctx.vfs.exists(src_uri):
        return False
    dst_uri = f"{LOCAL_QUARANTINE_PREFIX}/{batch_stamp}/{norm}"
    parsed = SemanticUri.parse(dst_uri)
    parent = PurePosixPath(parsed.rel_path).parent
    if str(parent) not in ("", "."):
        ctx.vfs.mkdir(SemanticUri(parsed.scheme, parent.as_posix()), parents=True)
    with ctx.vfs.open_read(src_uri) as fh:
        def _chunks() -> Iterator[bytes]:
            while True:
                blk = fh.read(256 * 1024)
                if not blk:
                    break
                yield blk
        ctx.vfs.write_stream(dst_uri, _chunks())
    return True


def _ensure_cached_folder(
    ctx: TaskContext,
    drive: DriveClient,
    parent_id: str,
    name: str,
    folder_cache: Optional[dict[tuple[str, str], str]],
) -> str:
    if folder_cache is not None:
        key = (parent_id, name)
        cached = folder_cache.get(key)
        if cached is not None:
            return cached
        fid = drive.ensure_folder(ctx, parent_id, name)
        folder_cache[key] = fid
        return fid
    return drive.ensure_folder(ctx, parent_id, name)


def quarantine_or_delete_remote_entry(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    root_folder_id: str,
    entry: DriveEntry,
    rel_path: str,
    batch_stamp: str,
    delete: bool = False,
    quarantine_root_id: Optional[str] = None,
    folder_cache: Optional[dict[tuple[str, str], str]] = None,
) -> tuple[bool, bool]:
    """Quarantine or trash remote entry with canTrash=False automatic fallback.

    Returns (was_deleted_directly, fell_back_to_quarantine).
    """
    if delete and entry.can_trash:
        drive.trash_file(ctx, entry.file_id)
        return True, False

    tag_stamp = f"{batch_stamp}_untrashable" if (delete and not entry.can_trash) else batch_stamp
    q_root = quarantine_root_id or _ensure_cached_folder(
        ctx, drive, root_folder_id, REMOTE_QUARANTINE_DIR, folder_cache
    )
    batch_folder = _ensure_cached_folder(ctx, drive, q_root, tag_stamp, folder_cache)
    norm = normalize_rel_path(rel_path)
    parent_rel = PurePosixPath(norm).parent
    target_parent = batch_folder
    if str(parent_rel) not in ("", "."):
        for seg in parent_rel.parts:
            target_parent = _ensure_cached_folder(ctx, drive, target_parent, seg, folder_cache)
    try:
        drive.move_entry(ctx, entry.file_id, old_parents=entry.parents, new_parent_id=target_parent)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.ACCESS_DENIED:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Insufficient Google Drive permission to move '{rel_path}' into {REMOTE_QUARANTINE_DIR}/. "
                "Verify folder Editor/Contributor permissions.",
            ) from exc
        raise
    return False, (delete and not entry.can_trash)


def inspect_local_quarantine(ctx: TaskContext) -> LocalQuarantineStats:
    """Count files and bytes currently stored in local quarantine (read-only)."""
    if not ctx.vfs.exists(LOCAL_QUARANTINE_PREFIX):
        return LocalQuarantineStats(file_count=0, total_bytes=0)
    count = 0
    total = 0
    for uri in ctx.vfs.iter_entries(LOCAL_QUARANTINE_PREFIX, recursive=True):
        st = ctx.vfs.stat(uri)
        if st.exists and not st.is_dir:
            count += 1
            total += int(st.size_bytes)
    return LocalQuarantineStats(file_count=count, total_bytes=total)


def clean_local_quarantine(ctx: TaskContext, *, older_than_days: int, dry_run: bool = False) -> tuple[int, int]:
    """Remove (or preview when dry_run=True) local quarantine batch directories older than older_than_days."""
    if isinstance(older_than_days, bool) or not isinstance(older_than_days, int) or older_than_days < 0:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"older_than_days must be a non-negative integer, got {older_than_days!r}.",
        )
    if not ctx.vfs.exists(LOCAL_QUARANTINE_PREFIX):
        return 0, 0
    cutoff_ns = int(max(0.0, time.time() - older_than_days * 86400.0) * 1_000_000_000)
    removed = 0
    reclaimed = 0
    for batch_uri in list(ctx.vfs.iter_entries(LOCAL_QUARANTINE_PREFIX, recursive=False)):
        b_st = ctx.vfs.stat(batch_uri)
        if not b_st.exists:
            continue
        if b_st.mtime_ns is not None and b_st.mtime_ns > cutoff_ns and older_than_days > 0:
            continue
        if b_st.is_dir:
            for child in ctx.vfs.iter_entries(batch_uri, recursive=True):
                c_st = ctx.vfs.stat(child)
                if c_st.exists and not c_st.is_dir:
                    removed += 1
                    reclaimed += int(c_st.size_bytes)
            if not dry_run:
                ctx.vfs.delete(batch_uri, recursive=True)
        else:
            removed += 1
            reclaimed += int(b_st.size_bytes)
            if not dry_run:
                ctx.vfs.delete(batch_uri)
    return removed, reclaimed
