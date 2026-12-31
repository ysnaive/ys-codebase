"""L3 incremental Drive changes.list poller with dynamic-invalidation ancestry_cache noise filter."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final, Mapping, Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from ._prof import prof_scope
from .config import ANCESTRY_CACHE_MAX_ENTRIES, DRIVE_FOLDER_MIME, REMOTE_STATE_FILENAME
from .drive_client import DriveClient


@dataclass(frozen=True, slots=True)
class PollChangesResult:
    """Outcome of one incremental changes.list poll cycle."""

    needs_sync: bool
    needs_full_rescan: bool
    new_page_token: str
    cache_invalidated: bool
    matched_file_ids: tuple[str, ...]


class AncestryNoiseFilter:
    """My Drive account-wide change noise filter with folder/removal cache invalidation guard."""

    def __init__(self, root_folder_id: str, *, max_entries: int = ANCESTRY_CACHE_MAX_ENTRIES) -> None:
        self._root_folder_id = root_folder_id
        self._max_entries = max_entries
        self._cache: dict[str, bool] = {root_folder_id: True}
        self._known_managed_folders: set[str] = {root_folder_id}

    @property
    def root_folder_id(self) -> str:
        return self._root_folder_id

    @property
    def known_managed_folders(self) -> frozenset[str]:
        return frozenset(self._known_managed_folders)

    @property
    def cache_size(self) -> int:
        return len(self._cache)

    def seed_managed_folders(self, folder_ids: list[str]) -> None:
        """Pre-populate known managed folder IDs from a full tree scan (survives cache invalidation)."""
        self._cache[self._root_folder_id] = True
        self._known_managed_folders.add(self._root_folder_id)
        for fid in folder_ids:
            if not fid:
                continue
            if len(self._known_managed_folders) < self._max_entries:
                self._known_managed_folders.add(fid)
            if len(self._cache) < self._max_entries:
                self._cache[fid] = True

    def invalidate_all(self) -> None:
        """Clear entire cache except root_folder_id on any folder move/create/delete event."""
        self._cache.clear()
        self._cache[self._root_folder_id] = True

    def is_under_root(self, ctx: TaskContext, drive: DriveClient, folder_id: str) -> bool:
        """Walk parent chain upward to root_folder_id with bounded memoization."""
        if not folder_id:
            return False
        if folder_id in self._cache:
            return self._cache[folder_id]

        visited: list[str] = []
        cur = folder_id
        result = False
        for _depth in range(64):
            if cur in self._cache:
                result = self._cache[cur]
                break
            visited.append(cur)
            try:
                meta = drive.get_file(ctx, cur, fields="id,parents,trashed,mimeType,name")
            except YscbError as exc:
                if exc.detail.code == ErrorCode.BUSINESS_FAILURE:
                    result = False
                    break
                raise
            if not meta.parents:
                result = False
                break
            nxt = meta.parents[0]
            if nxt in visited:
                result = False
                break
            cur = nxt

        if len(self._cache) + len(visited) > self._max_entries:
            self.invalidate_all()
        for node_id in visited:
            self._cache[node_id] = result
        return result


_EXPIRED_TOKEN_HTTP_410_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bHTTP\s+410\b|\b410\s+Gone\b|\bcode[\"']?\s*[:=]\s*410\b)",
    re.IGNORECASE,
)


def _is_expired_change_token_error(exc: YscbError) -> bool:
    """Return True strictly for Drive HTTP 410 / expired change pageToken errors (never transient TRANSPORT_LOST)."""
    if exc.detail.code != ErrorCode.BUSINESS_FAILURE:
        return False
    msg = exc.detail.message
    if _EXPIRED_TOKEN_HTTP_410_RE.search(msg):
        return True
    low = msg.lower()
    return "pagetoken" in low and ("expired" in low or "invalid" in low)


def poll_drive_changes(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    page_token: str,
    ancestry: AncestryNoiseFilter,
    root_folder_id: Optional[str] = None,
    tracked_file_ids: frozenset[str] = frozenset(),
) -> PollChangesResult:
    """Poll Drive changes.list and classify whether managed workspace requires sync or full rescan."""
    with prof_scope(ctx, "Gdws/Watcher/PollChanges"):
        if not page_token:
            fresh_token = drive.get_start_page_token(ctx)
            return PollChangesResult(
                needs_sync=True,
                needs_full_rescan=True,
                new_page_token=fresh_token,
                cache_invalidated=False,
                matched_file_ids=(),
            )

        try:
            changes, new_token = drive.list_changes(ctx, page_token)
        except YscbError as exc:
            if _is_expired_change_token_error(exc):
                ancestry.invalidate_all()
                return PollChangesResult(
                    needs_sync=True,
                    needs_full_rescan=True,
                    new_page_token="",
                    cache_invalidated=True,
                    matched_file_ids=(),
                )
            raise

        with prof_scope(ctx, "Gdws/Watcher/ClassifyChanges"):
            cache_invalidated = False
            for ch in changes:
                removed = bool(ch.get("removed", False))
                f_obj = ch.get("file")
                mime = str(f_obj.get("mimeType") or "") if isinstance(f_obj, Mapping) else ""
                if removed or mime == DRIVE_FOLDER_MIME:
                    ancestry.invalidate_all()
                    cache_invalidated = True
                    break

            matched: list[str] = []
            needs_rescan = False
            for ch in changes:
                fid = str(ch.get("fileId") or "")
                removed = bool(ch.get("removed", False))
                f_obj = ch.get("file")
                if removed or not isinstance(f_obj, Mapping):
                    needs_rescan = True
                    if fid:
                        matched.append(fid)
                    continue
                mime = str(f_obj.get("mimeType") or "")
                name = str(f_obj.get("name") or "")
                parents = f_obj.get("parents")
                parent_ids = [str(p) for p in parents] if isinstance(parents, list) else []
                is_tracked_moved_out = bool(fid and fid in tracked_file_ids)
                is_known_managed_folder = bool(
                    fid and (fid in ancestry.known_managed_folders or fid == ancestry.root_folder_id)
                )
                is_root_state_update = bool(
                    root_folder_id and name == REMOTE_STATE_FILENAME and root_folder_id in parent_ids
                )
                in_scope = (
                    is_tracked_moved_out
                    or is_known_managed_folder
                    or is_root_state_update
                    or any(ancestry.is_under_root(ctx, drive, pid) for pid in parent_ids)
                )
                if in_scope:
                    if fid:
                        matched.append(fid)
                    if (
                        mime == DRIVE_FOLDER_MIME
                        or bool(f_obj.get("trashed", False))
                        or is_tracked_moved_out
                        or is_known_managed_folder
                    ):
                        needs_rescan = True

        return PollChangesResult(
            needs_sync=bool(matched) or needs_rescan,
            needs_full_rescan=needs_rescan,
            new_page_token=new_token,
            cache_invalidated=cache_invalidated,
            matched_file_ids=tuple(matched),
        )
