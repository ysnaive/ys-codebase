"""L1 Google Drive API v3 client with Shared Drive parity, 2.5 writes/s pacing, and duplicate folder merge."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Callable, Mapping, Optional, Sequence
import uuid

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import JsonObject
from yscb.gcp_support.sdk import GcpRestRequest, GcpRestResponse, GcpTransport

from ._prof import prof_scope
from .classifier import normalize_nfc
from .config import (
    DRIVE_API_BASE,
    DRIVE_FOLDER_MIME,
    DRIVE_SCOPE,
    DRIVE_UPLOAD_BASE,
    RESUMABLE_CHUNK_BYTES,
    WRITE_RATE_LIMIT_RPS,
)


@dataclass(frozen=True, slots=True)
class DriveEntry:
    """Normalized Google Drive v3 file or folder metadata."""

    file_id: str
    name: str
    mime_type: str
    sha256: Optional[str]
    size_bytes: int
    parents: tuple[str, ...]
    trashed: bool
    created_time: str
    modified_time: str
    head_revision_id: Optional[str]
    can_trash: bool
    drive_id: str

    @property
    def is_folder(self) -> bool:
        return self.mime_type == DRIVE_FOLDER_MIME


def _escape_drive_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _parse_drive_entry(raw: Mapping[str, object]) -> DriveEntry:
    caps = raw.get("capabilities")
    can_trash = bool(caps.get("canTrash", True)) if isinstance(caps, Mapping) else True
    raw_parents = raw.get("parents")
    parents = tuple(str(p) for p in raw_parents) if isinstance(raw_parents, list) else ()
    raw_size = raw.get("size")
    try:
        size_bytes = int(str(raw_size)) if raw_size is not None else 0
    except ValueError:
        size_bytes = 0
    raw_sha = raw.get("sha256Checksum")
    sha256 = raw_sha.lower() if isinstance(raw_sha, str) and len(raw_sha) == 64 else None
    raw_rev = raw.get("headRevisionId")
    return DriveEntry(
        file_id=str(raw.get("id") or ""),
        name=normalize_nfc(str(raw.get("name") or "")),
        mime_type=str(raw.get("mimeType") or ""),
        sha256=sha256,
        size_bytes=size_bytes,
        parents=parents,
        trashed=bool(raw.get("trashed", False)),
        created_time=str(raw.get("createdTime") or ""),
        modified_time=str(raw.get("modifiedTime") or ""),
        head_revision_id=str(raw_rev) if isinstance(raw_rev, str) and raw_rev else None,
        can_trash=can_trash,
        drive_id=str(raw.get("driveId") or ""),
    )


class DriveClient:
    """Thin Drive v3 REST + streaming facade built strictly atop yscb.gcp_support.sdk.GcpTransport."""

    def __init__(
        self,
        transport: GcpTransport,
        *,
        drive_id: str = "",
        write_rate_limit_rps: float = WRITE_RATE_LIMIT_RPS,
    ) -> None:
        self._transport = transport
        self._drive_id = drive_id
        self._min_write_interval = (1.0 / write_rate_limit_rps) if write_rate_limit_rps > 0 else 0.0
        self._last_write_mono = 0.0

    @property
    def drive_id(self) -> str:
        return self._drive_id

    def set_drive_id(self, drive_id: str) -> None:
        self._drive_id = drive_id

    def _pace_write(self, ctx: TaskContext) -> None:
        if self._min_write_interval <= 0.0:
            return
        now = time.monotonic()
        wait = self._min_write_interval - (now - self._last_write_mono)
        if wait > 0.0:
            ctx.cancel_token.raise_if_cancelled()
            with prof_scope(ctx, "Drive/PaceWrite"):
                time.sleep(wait)
        self._last_write_mono = time.monotonic()

    def _base_params(self, *, is_list: bool = False, include_corpora: bool = True) -> dict[str, str]:
        params: dict[str, str] = {"supportsAllDrives": "true"}
        if is_list:
            params["includeItemsFromAllDrives"] = "true"
            if self._drive_id:
                if include_corpora:
                    params["corpora"] = "drive"
                params["driveId"] = self._drive_id
        elif self._drive_id:
            params["driveId"] = self._drive_id
        return params

    def get_file(
        self,
        ctx: TaskContext,
        file_id: str,
        *,
        fields: str = "id,name,mimeType,sha256Checksum,size,parents,trashed,createdTime,modifiedTime,headRevisionId,driveId,capabilities(canTrash)",
    ) -> DriveEntry:
        """Fetch Drive file/folder metadata with supportsAllDrives=true."""
        params = {"supportsAllDrives": "true", "fields": fields}
        with prof_scope(ctx, "Drive/GetFile"):
            resp = self._transport.request_json(
                ctx,
                GcpRestRequest(
                    method="GET",
                    url=f"{DRIVE_API_BASE}/files/{file_id}",
                    params=params,
                    include_quota_project=False,
                    required_scopes=(DRIVE_SCOPE,),
                ),
            )
        if not isinstance(resp.body, Mapping):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive files.get payload for {file_id}.")
        return _parse_drive_entry(resp.body)

    def list_children(
        self,
        ctx: TaskContext,
        parent_id: str,
        *,
        name: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> list[DriveEntry]:
        """List all non-trashed children under parent_id (paginated, Shared Drive compatible)."""
        clauses = [f"'{_escape_drive_q(parent_id)}' in parents", "trashed = false"]
        if name is not None:
            clauses.append(f"name = '{_escape_drive_q(name)}'")
        if mime_type is not None:
            clauses.append(f"mimeType = '{_escape_drive_q(mime_type)}'")
        query = " and ".join(clauses)
        fields = (
            "nextPageToken,files(id,name,mimeType,sha256Checksum,size,parents,trashed,"
            "createdTime,modifiedTime,headRevisionId,driveId,capabilities(canTrash))"
        )
        entries: list[DriveEntry] = []
        page_token: Optional[str] = None
        with prof_scope(ctx, "Drive/ListChildren"):
            while True:
                ctx.cancel_token.raise_if_cancelled()
                params = self._base_params(is_list=True)
                params["q"] = query
                params["pageSize"] = "1000"
                params["fields"] = fields
                if page_token:
                    params["pageToken"] = page_token
                resp = self._transport.request_json(
                    ctx,
                    GcpRestRequest(
                        method="GET",
                        url=f"{DRIVE_API_BASE}/files",
                        params=params,
                        include_quota_project=False,
                        required_scopes=(DRIVE_SCOPE,),
                    ),
                )
                if not isinstance(resp.body, Mapping):
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive files.list payload for parent {parent_id}.")
                raw_files = resp.body.get("files")
                if isinstance(raw_files, list):
                    for item in raw_files:
                        if isinstance(item, Mapping):
                            entries.append(_parse_drive_entry(item))
                nxt = resp.body.get("nextPageToken")
                if isinstance(nxt, str) and nxt:
                    page_token = nxt
                else:
                    break
        entries.sort(key=lambda e: (e.created_time, e.file_id))
        return entries

    def list_children_batch(
        self,
        ctx: TaskContext,
        parent_ids: Sequence[str],
        *,
        max_batch_ids: int = 25,
        max_query_chars: int = 2048,
    ) -> dict[str, list[DriveEntry]]:
        """List non-trashed children across multiple parent folders in chunked Drive v3 OR queries."""
        unique_ids = list(dict.fromkeys(pid for pid in parent_ids if pid))
        if not unique_ids:
            return {}
        if len(unique_ids) == 1:
            return {unique_ids[0]: self.list_children(ctx, unique_ids[0])}

        grouped: dict[str, list[DriveEntry]] = {pid: [] for pid in unique_ids}
        fields = (
            "nextPageToken,files(id,name,mimeType,sha256Checksum,size,parents,trashed,"
            "createdTime,modifiedTime,headRevisionId,driveId,capabilities(canTrash))"
        )
        idx = 0
        while idx < len(unique_ids):
            batch: list[str] = []
            clauses: list[str] = []
            q_len = 24
            while idx < len(unique_ids) and len(batch) < max_batch_ids:
                pid = unique_ids[idx]
                clause = f"'{_escape_drive_q(pid)}' in parents"
                added_len = len(clause) + (4 if clauses else 0)
                if batch and q_len + added_len > max_query_chars:
                    break
                batch.append(pid)
                clauses.append(clause)
                q_len += added_len
                idx += 1

            batch_set = set(batch)
            query = f"({' or '.join(clauses)}) and trashed = false"
            page_token: Optional[str] = None
            with prof_scope(ctx, "Drive/ListChildrenBatch"):
                while True:
                    ctx.cancel_token.raise_if_cancelled()
                    params = self._base_params(is_list=True)
                    params["q"] = query
                    params["pageSize"] = "1000"
                    params["fields"] = fields
                    if page_token:
                        params["pageToken"] = page_token
                    resp = self._transport.request_json(
                        ctx,
                        GcpRestRequest(
                            method="GET",
                            url=f"{DRIVE_API_BASE}/files",
                            params=params,
                            include_quota_project=False,
                            required_scopes=(DRIVE_SCOPE,),
                        ),
                    )
                    if not isinstance(resp.body, Mapping):
                        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Unexpected Drive batch files.list payload.")
                    raw_files = resp.body.get("files")
                    if isinstance(raw_files, list):
                        for item in raw_files:
                            if isinstance(item, Mapping):
                                entry = _parse_drive_entry(item)
                                for pid in entry.parents:
                                    if pid in batch_set:
                                        grouped[pid].append(entry)
                    nxt = resp.body.get("nextPageToken")
                    if isinstance(nxt, str) and nxt:
                        page_token = nxt
                    else:
                        break
        for pid in grouped:
            grouped[pid].sort(key=lambda e: (e.created_time, e.file_id))
        return grouped

    def ensure_folder(self, ctx: TaskContext, parent_id: str, name: str) -> str:
        """Find or create folder under parent_id with post-create duplicate check choosing oldest (createdTime, id)."""
        nfc_name = normalize_nfc(name)
        existing = self.list_children(ctx, parent_id, name=nfc_name, mime_type=DRIVE_FOLDER_MIME)
        if existing:
            return existing[0].file_id
        self._pace_write(ctx)
        resp = self._transport.request_json(
            ctx,
            GcpRestRequest(
                method="POST",
                url=f"{DRIVE_API_BASE}/files",
                params={"supportsAllDrives": "true", "fields": "id,createdTime"},
                body={"name": nfc_name, "mimeType": DRIVE_FOLDER_MIME, "parents": [parent_id]},
                include_quota_project=False,
                idempotent=False,
                required_scopes=(DRIVE_SCOPE,),
            ),
        )
        if not isinstance(resp.body, Mapping):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive folder create payload for {nfc_name}.")
        created_id = str(resp.body.get("id") or "")
        if not created_id:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Drive folder create omitted 'id' for {nfc_name}.")
        # Post-create double check to deterministically converge concurrent folder creation
        after = self.list_children(ctx, parent_id, name=nfc_name, mime_type=DRIVE_FOLDER_MIME)
        if after:
            return after[0].file_id
        return created_id

    def upload_file(
        self,
        ctx: TaskContext,
        *,
        src_uri: SemanticUri | str,
        parent_id: str,
        name: str,
        existing_file_id: Optional[str] = None,
        resume_session_uri: Optional[str] = None,
        on_session_created: Optional[Callable[[str], None]] = None,
    ) -> DriveEntry:
        """Create or in-place update a Drive file via GcpTransport.upload_stream (auto media/multipart/resumable)."""
        self._pace_write(ctx)
        nfc_name = normalize_nfc(name)
        fields = "id,name,mimeType,sha256Checksum,size,parents,trashed,createdTime,modifiedTime,headRevisionId,driveId,capabilities(canTrash)"
        if existing_file_id:
            url = f"{DRIVE_UPLOAD_BASE}/files/{existing_file_id}?supportsAllDrives=true&fields={fields}"
            method = "PATCH"
            meta: Optional[JsonObject] = None
        else:
            url = f"{DRIVE_UPLOAD_BASE}/files?supportsAllDrives=true&fields={fields}"
            method = "POST"
            meta = {"name": nfc_name, "parents": [parent_id]}
        resp: GcpRestResponse = self._transport.upload_stream(
            ctx,
            method=method,
            url=url,
            src_uri=src_uri,
            metadata=meta,
            mode="auto",
            chunk_bytes=RESUMABLE_CHUNK_BYTES,
            resume_session_uri=resume_session_uri,
            on_session_created=on_session_created,
            include_quota_project=False,
            required_scopes=(DRIVE_SCOPE,),
        )
        if not isinstance(resp.body, Mapping):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive upload response for {nfc_name}.")
        return _parse_drive_entry(resp.body)

    def upload_raw_bytes(
        self,
        ctx: TaskContext,
        *,
        payload: bytes,
        parent_id: str,
        name: str,
        existing_file_id: Optional[str] = None,
        content_type: str = "application/json; charset=UTF-8",
    ) -> DriveEntry:
        """Create or media-PATCH small control JSON file (e.g. .yscb_workspace_state.json) without keepRevisionForever."""
        self._pace_write(ctx)
        tmp_uri = f"storage.local://@/staging/state_{uuid.uuid4().hex}.json"
        ctx.vfs.write_bytes(tmp_uri, payload)
        try:
            fields = "id,name,mimeType,sha256Checksum,size,parents,trashed,createdTime,modifiedTime,headRevisionId,driveId,capabilities(canTrash)"
            if existing_file_id:
                url = f"{DRIVE_UPLOAD_BASE}/files/{existing_file_id}?supportsAllDrives=true&fields={fields}"
                resp = self._transport.upload_stream(
                    ctx,
                    method="PATCH",
                    url=url,
                    src_uri=tmp_uri,
                    content_type=content_type,
                    mode="media",
                    include_quota_project=False,
                    required_scopes=(DRIVE_SCOPE,),
                )
            else:
                url = f"{DRIVE_UPLOAD_BASE}/files?supportsAllDrives=true&fields={fields}"
                resp = self._transport.upload_stream(
                    ctx,
                    method="POST",
                    url=url,
                    src_uri=tmp_uri,
                    content_type=content_type,
                    metadata={"name": normalize_nfc(name), "parents": [parent_id]},
                    mode="multipart",
                    include_quota_project=False,
                    required_scopes=(DRIVE_SCOPE,),
                )
        finally:
            if ctx.vfs.exists(tmp_uri):
                ctx.vfs.delete(tmp_uri)
        if not isinstance(resp.body, Mapping):
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive upload_raw_bytes response for {name}.")
        return _parse_drive_entry(resp.body)

    def download_file_to_vfs(
        self,
        ctx: TaskContext,
        file_id: str,
        dst_uri: SemanticUri | str,
        *,
        expected_sha256: Optional[str] = None,
    ) -> str:
        """Stream-download Drive file content into dst_uri via GcpTransport.download_to_vfs."""
        return self._transport.download_to_vfs(
            ctx,
            url=f"{DRIVE_API_BASE}/files/{file_id}",
            dst_uri=dst_uri,
            params={"alt": "media", "supportsAllDrives": "true"},
            expected_sha256=expected_sha256,
            include_quota_project=False,
            required_scopes=(DRIVE_SCOPE,),
        )

    def download_small_bytes(self, ctx: TaskContext, file_id: str) -> bytes:
        """Download small JSON file bytes via staging VFS."""
        tmp_uri = f"storage.local://@/staging/dl_{file_id}_{uuid.uuid4().hex}.tmp"
        with prof_scope(ctx, "Drive/DownloadSmall"):
            try:
                self.download_file_to_vfs(ctx, file_id, tmp_uri)
                return ctx.vfs.read_bytes(tmp_uri)
            finally:
                if ctx.vfs.exists(tmp_uri):
                    ctx.vfs.delete(tmp_uri)

    def move_entry(self, ctx: TaskContext, file_id: str, *, old_parents: tuple[str, ...], new_parent_id: str) -> None:
        """Relocate a Drive file or folder by updating addParents/removeParents."""
        self._pace_write(ctx)
        params: dict[str, str] = {"supportsAllDrives": "true", "addParents": new_parent_id}
        rem = [p for p in old_parents if p and p != new_parent_id]
        if rem:
            params["removeParents"] = ",".join(rem)
        self._transport.request_json(
            ctx,
            GcpRestRequest(
                method="PATCH",
                url=f"{DRIVE_API_BASE}/files/{file_id}",
                params=params,
                body={},
                include_quota_project=False,
                idempotent=True,
                required_scopes=(DRIVE_SCOPE,),
            ),
        )

    def trash_file(self, ctx: TaskContext, file_id: str) -> None:
        """Move Drive file or folder to trash (trashed=true)."""
        self._pace_write(ctx)
        self._transport.request_json(
            ctx,
            GcpRestRequest(
                method="PATCH",
                url=f"{DRIVE_API_BASE}/files/{file_id}",
                params={"supportsAllDrives": "true"},
                body={"trashed": True},
                include_quota_project=False,
                idempotent=True,
                required_scopes=(DRIVE_SCOPE,),
            ),
        )

    def list_revisions(self, ctx: TaskContext, file_id: str) -> list[tuple[str, str]]:
        """Paginate revisions.list to the final page; returns list of (revision_id, md5Checksum)."""
        revs: list[tuple[str, str]] = []
        page_token: Optional[str] = None
        while True:
            ctx.cancel_token.raise_if_cancelled()
            params: dict[str, str] = {
                "pageSize": "1000",
                "fields": "nextPageToken,revisions(id,md5Checksum)",
            }
            if page_token:
                params["pageToken"] = page_token
            resp = self._transport.request_json(
                ctx,
                GcpRestRequest(
                    method="GET",
                    url=f"{DRIVE_API_BASE}/files/{file_id}/revisions",
                    params=params,
                    include_quota_project=False,
                    required_scopes=(DRIVE_SCOPE,),
                ),
            )
            if not isinstance(resp.body, Mapping):
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unexpected Drive revisions.list payload for {file_id}.")
            items = resp.body.get("revisions")
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, Mapping):
                        rid = str(item.get("id") or "")
                        md5 = str(item.get("md5Checksum") or "")
                        if rid:
                            revs.append((rid, md5))
            nxt = resp.body.get("nextPageToken")
            if isinstance(nxt, str) and nxt:
                page_token = nxt
            else:
                break
        return revs

    def download_revision_bytes(self, ctx: TaskContext, file_id: str, revision_id: str) -> bytes:
        """Best-effort download of a specific Drive file revision media body."""
        tmp_uri = f"storage.local://@/staging/rev_{file_id}_{revision_id}_{uuid.uuid4().hex}.tmp"
        try:
            self._transport.download_to_vfs(
                ctx,
                url=f"{DRIVE_API_BASE}/files/{file_id}/revisions/{revision_id}",
                dst_uri=tmp_uri,
                params={"alt": "media"},
                include_quota_project=False,
                required_scopes=(DRIVE_SCOPE,),
            )
            return ctx.vfs.read_bytes(tmp_uri)
        finally:
            if ctx.vfs.exists(tmp_uri):
                ctx.vfs.delete(tmp_uri)

    def get_start_page_token(self, ctx: TaskContext) -> str:
        """Obtain current Google Drive changes.getStartPageToken (Shared Drive aware)."""
        with prof_scope(ctx, "Drive/StartPageToken"):
            params = self._base_params(is_list=False)
            resp = self._transport.request_json(
                ctx,
                GcpRestRequest(
                    method="GET",
                    url=f"{DRIVE_API_BASE}/changes/startPageToken",
                    params=params,
                    include_quota_project=False,
                    required_scopes=(DRIVE_SCOPE,),
                ),
            )
            if not isinstance(resp.body, Mapping) or not isinstance(resp.body.get("startPageToken"), str):
                raise YscbError(ErrorCode.BUSINESS_FAILURE, "Drive changes.getStartPageToken omitted token.")
            return str(resp.body["startPageToken"])

    def list_changes(self, ctx: TaskContext, page_token: str) -> tuple[list[Mapping[str, object]], str]:
        """Fetch incremental changes from changes.list starting at page_token; return (changes, new_start_token)."""
        changes: list[Mapping[str, object]] = []
        cur_token = page_token
        new_start_token = page_token
        with prof_scope(ctx, "Drive/ListChanges"):
            while True:
                ctx.cancel_token.raise_if_cancelled()
                params = self._base_params(is_list=True, include_corpora=False)
                params["pageToken"] = cur_token
                params["pageSize"] = "1000"
                params["fields"] = (
                    "nextPageToken,newStartPageToken,"
                    "changes(fileId,removed,file(id,name,mimeType,parents,trashed))"
                )
                resp = self._transport.request_json(
                    ctx,
                    GcpRestRequest(
                        method="GET",
                        url=f"{DRIVE_API_BASE}/changes",
                        params=params,
                        include_quota_project=False,
                        required_scopes=(DRIVE_SCOPE,),
                    ),
                )
                if not isinstance(resp.body, Mapping):
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, "Unexpected Drive changes.list payload.")
                raw_changes = resp.body.get("changes")
                if isinstance(raw_changes, list):
                    for ch in raw_changes:
                        if isinstance(ch, Mapping):
                            changes.append(ch)
                nxt = resp.body.get("nextPageToken")
                if isinstance(nxt, str) and nxt:
                    cur_token = nxt
                    continue
                nst = resp.body.get("newStartPageToken")
                if isinstance(nst, str) and nst:
                    new_start_token = nst
                break
        return changes, new_start_token
