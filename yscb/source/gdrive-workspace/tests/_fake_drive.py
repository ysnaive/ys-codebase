"""In-memory Google Drive v3 test double for deterministic regression of Scenarios A-K."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Callable, Mapping, Optional, Sequence

from core.surface.sdk import (
    CancellationToken,
    ErrorCode,
    HostPath,
    ProcessResult,
    ScopedVfs,
    SemanticUri,
    TaskOutcome,
    YscbError,
)
from core.surface.sdk.advanced import ModuleId
from core.filesystem.vfs import ReadonlyPolicy, UriMountTable, VfsEchoGuard, VfsHub, build_standard_mount_rules
from yscb.gcp_support.sdk import GcpResumableSessionExpiredError

from gdrive_workspace.classifier import normalize_nfc
from gdrive_workspace.config import DRIVE_FOLDER_MIME
from gdrive_workspace.drive_client import DriveEntry


@dataclass
class _MemNode:
    file_id: str
    name: str
    mime_type: str
    parents: list[str]
    content: bytes = b""
    trashed: bool = False
    created_time: str = "2026-12-27T00:00:00Z"
    can_trash: bool = True
    drive_id: str = ""
    revisions: list[tuple[str, bytes]] = field(default_factory=list)

    @property
    def sha256(self) -> Optional[str]:
        if self.mime_type == DRIVE_FOLDER_MIME or self.mime_type.startswith("application/vnd.google-apps."):
            return None
        return hashlib.sha256(self.content).hexdigest()

    @property
    def head_revision_id(self) -> Optional[str]:
        return self.revisions[-1][0] if self.revisions else None

    def to_entry(self) -> DriveEntry:
        return DriveEntry(
            file_id=self.file_id,
            name=normalize_nfc(self.name),
            mime_type=self.mime_type,
            sha256=self.sha256,
            size_bytes=len(self.content),
            parents=tuple(self.parents),
            trashed=self.trashed,
            created_time=self.created_time,
            modified_time=self.created_time,
            head_revision_id=self.head_revision_id,
            can_trash=self.can_trash,
            drive_id=self.drive_id,
        )


class FakeDriveClient:
    """In-memory DriveClient double supporting concurrent state races, 403 revisions, 410 resumable, and changes."""

    def __init__(self, *, root_id: str = "root_folder_1", drive_id: str = "") -> None:
        self._drive_id = drive_id
        self._seq = 10
        self._rev_seq = 1
        self.nodes: dict[str, _MemNode] = {}
        self.changes_log: list[Mapping[str, object]] = []
        self.token_counter = 100
        self.fail_revisions_403 = False
        self.fail_next_resumable_410 = False
        self.on_before_state_upload: Optional[Callable[[FakeDriveClient], None]] = None
        self.network_calls = 0
        self.batch_calls = 0
        self.upload_calls = 0
        self.listed_parent_ids: list[str] = []
        self.resumable_sessions_started = 0
        self.resumable_resumes_used = 0

        self.nodes[root_id] = _MemNode(
            file_id=root_id, name="workspace_root", mime_type=DRIVE_FOLDER_MIME, parents=[], drive_id=drive_id
        )

    def set_drive_id(self, drive_id: str) -> None:
        self._drive_id = drive_id

    def _next_id(self, prefix: str = "id") -> str:
        self._seq += 1
        return f"{prefix}_{self._seq:04d}"

    def add_folder(self, parent_id: str, name: str, *, file_id: Optional[str] = None, created_time: Optional[str] = None) -> str:
        fid = file_id or self._next_id("fld")
        ts = created_time or f"2026-12-27T00:{self._seq:02d}:00Z"
        self.nodes[fid] = _MemNode(fid, name, DRIVE_FOLDER_MIME, [parent_id], created_time=ts, drive_id=self._drive_id)
        return fid

    def add_file(
        self,
        parent_id: str,
        name: str,
        content: bytes,
        *,
        mime_type: str = "application/octet-stream",
        can_trash: bool = True,
        file_id: Optional[str] = None,
        created_time: Optional[str] = None,
    ) -> str:
        fid = file_id or self._next_id("fil")
        ts = created_time or f"2026-12-27T00:{self._seq:02d}:00Z"
        self._rev_seq += 1
        node = _MemNode(
            fid, name, mime_type, [parent_id], content=content,
            created_time=ts, can_trash=can_trash, drive_id=self._drive_id,
            revisions=[(f"rev_{self._rev_seq}", content)],
        )
        self.nodes[fid] = node
        return fid

    def update_file_bytes(self, file_id: str, content: bytes) -> None:
        node = self.nodes[file_id]
        self._rev_seq += 1
        node.content = content
        node.revisions.append((f"rev_{self._rev_seq}", content))

    def get_file(self, _ctx: object, file_id: str, *, fields: str = "") -> DriveEntry:
        _ = fields
        self.network_calls += 1
        node = self.nodes.get(file_id)
        if node is None:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"404 not found: {file_id}")
        return node.to_entry()

    def list_children(
        self,
        _ctx: object,
        parent_id: str,
        *,
        name: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> list[DriveEntry]:
        self.network_calls += 1
        self.listed_parent_ids.append(parent_id)
        nfc_name = normalize_nfc(name) if name is not None else None
        out: list[DriveEntry] = []
        for n in self.nodes.values():
            if n.trashed or parent_id not in n.parents:
                continue
            if nfc_name is not None and normalize_nfc(n.name) != nfc_name:
                continue
            if mime_type is not None and n.mime_type != mime_type:
                continue
            out.append(n.to_entry())
        out.sort(key=lambda e: (e.created_time, e.file_id))
        return out

    def list_children_batch(
        self,
        ctx: object,
        parent_ids: Sequence[str],
        *,
        max_batch_ids: int = 25,
        max_query_chars: int = 2048,
    ) -> dict[str, list[DriveEntry]]:
        _ = max_query_chars
        unique_ids = list(dict.fromkeys(pid for pid in parent_ids if pid))
        if not unique_ids:
            return {}
        if len(unique_ids) == 1:
            return {unique_ids[0]: self.list_children(ctx, unique_ids[0])}
        grouped: dict[str, list[DriveEntry]] = {pid: [] for pid in unique_ids}
        for i in range(0, len(unique_ids), max(1, max_batch_ids)):
            chunk = unique_ids[i : i + max(1, max_batch_ids)]
            self.network_calls += 1
            self.batch_calls += 1
            self.listed_parent_ids.extend(chunk)
            chunk_set = set(chunk)
            for n in self.nodes.values():
                if n.trashed:
                    continue
                entry = n.to_entry()
                for pid in entry.parents:
                    if pid in chunk_set:
                        grouped[pid].append(entry)
        for pid in grouped:
            grouped[pid].sort(key=lambda e: (e.created_time, e.file_id))
        return grouped

    def ensure_folder(self, ctx: object, parent_id: str, name: str) -> str:
        existing = self.list_children(ctx, parent_id, name=name, mime_type=DRIVE_FOLDER_MIME)
        if existing:
            return existing[0].file_id
        return self.add_folder(parent_id, name)

    def upload_file(
        self,
        ctx: object,
        *,
        src_uri: SemanticUri | str,
        parent_id: str,
        name: str,
        existing_file_id: Optional[str] = None,
        resume_session_uri: Optional[str] = None,
        on_session_created: Optional[Callable[[str], None]] = None,
    ) -> DriveEntry:
        self.network_calls += 1
        self.upload_calls += 1
        if resume_session_uri:
            self.resumable_resumes_used += 1
            if self.fail_next_resumable_410:
                self.fail_next_resumable_410 = False
                raise GcpResumableSessionExpiredError(410, "Simulated HTTP 410 Gone")
        if on_session_created is not None and not resume_session_uri:
            self.resumable_sessions_started += 1
            on_session_created(f"https://example.invalid/session/{self._next_id('sess')}")
        data = ctx.vfs.read_bytes(src_uri)
        if existing_file_id and existing_file_id in self.nodes:
            self.update_file_bytes(existing_file_id, data)
            return self.nodes[existing_file_id].to_entry()
        fid = self.add_file(parent_id, name, data)
        return self.nodes[fid].to_entry()

    def upload_raw_bytes(
        self,
        _ctx: object,
        *,
        payload: bytes,
        parent_id: str,
        name: str,
        existing_file_id: Optional[str] = None,
        content_type: str = "application/json",
    ) -> DriveEntry:
        _ = content_type
        self.network_calls += 1
        self.upload_calls += 1
        if self.on_before_state_upload is not None:
            hook = self.on_before_state_upload
            self.on_before_state_upload = None
            hook(self)
        if existing_file_id and existing_file_id in self.nodes:
            self.update_file_bytes(existing_file_id, payload)
            return self.nodes[existing_file_id].to_entry()
        fid = self.add_file(parent_id, name, payload)
        return self.nodes[fid].to_entry()

    def download_file_to_vfs(
        self,
        ctx: object,
        file_id: str,
        dst_uri: SemanticUri | str,
        *,
        expected_sha256: Optional[str] = None,
    ) -> str:
        self.network_calls += 1
        node = self.nodes[file_id]
        actual = hashlib.sha256(node.content).hexdigest()
        if expected_sha256 is not None and actual != expected_sha256:
            raise YscbError(ErrorCode.STORAGE_CORRUPT, "SHA-256 mismatch")
        ctx.vfs.write_bytes(dst_uri, node.content)
        return actual

    def download_small_bytes(self, _ctx: object, file_id: str) -> bytes:
        self.network_calls += 1
        return self.nodes[file_id].content

    def move_entry(self, _ctx: object, file_id: str, *, old_parents: tuple[str, ...], new_parent_id: str) -> None:
        self.network_calls += 1
        node = self.nodes[file_id]
        rem = [p for p in node.parents if p not in old_parents]
        if new_parent_id not in rem:
            rem.append(new_parent_id)
        node.parents = rem

    def trash_file(self, _ctx: object, file_id: str) -> None:
        self.network_calls += 1
        node = self.nodes[file_id]
        if not node.can_trash:
            raise YscbError(ErrorCode.ACCESS_DENIED, "403 insufficientFilePermissions")
        node.trashed = True

    def list_revisions(self, _ctx: object, file_id: str) -> list[tuple[str, str]]:
        self.network_calls += 1
        if self.fail_revisions_403:
            raise YscbError(ErrorCode.ACCESS_DENIED, "403 revisions forbidden")
        return [(rid, hashlib.md5(data).hexdigest()) for rid, data in self.nodes[file_id].revisions]

    def download_revision_bytes(self, _ctx: object, file_id: str, revision_id: str) -> bytes:
        self.network_calls += 1
        if self.fail_revisions_403:
            raise YscbError(ErrorCode.ACCESS_DENIED, "403 revision download forbidden")
        for rid, data in self.nodes[file_id].revisions:
            if rid == revision_id:
                return data
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"404 revision {revision_id}")

    def get_start_page_token(self, _ctx: object) -> str:
        self.network_calls += 1
        self.token_counter += 1
        return str(self.token_counter)

    def list_changes(self, _ctx: object, page_token: str) -> tuple[list[Mapping[str, object]], str]:
        _ = page_token
        self.network_calls += 1
        out = list(self.changes_log)
        self.changes_log.clear()
        self.token_counter += 1
        return out, str(self.token_counter)


class _DummySpaces:
    """In-memory /gdws_sync space double backed by ScopedVfs (configurable for opt-in vs zero-default tests)."""

    def __init__(self, vfs: ScopedVfs, workspace_root: HostPath, *, schemes: tuple[str, ...] = ("project",)) -> None:
        self._vfs = vfs
        self._workspace_root = workspace_root
        self._schemes = schemes

    def list_files(self, _space_id: str) -> tuple[object, ...]:
        from pathlib import Path
        from types import SimpleNamespace

        root_p = Path(str(self._workspace_root))
        out: list[object] = []
        for sch in self._schemes:
            base_hp = self._vfs.try_get_physical_path(f"{sch}://")
            if base_hp is None:
                continue
            base_p = Path(str(base_hp))
            rel_prefix = ""
            if base_p != root_p:
                rel_prefix = base_p.relative_to(root_p).as_posix().rstrip("/") + "/"
            for uri in self._vfs.iter_entries(f"{sch}://", recursive=True):
                st = self._vfs.stat(uri)
                if st.exists and not st.is_dir and uri.rel_path:
                    out.append(
                        SimpleNamespace(
                            rel_path=f"{rel_prefix}{uri.rel_path}",
                            size_bytes=int(st.size_bytes),
                            mtime_ns=int(st.mtime_ns or 0),
                            content_hash="",
                        )
                    )
        return tuple(out)

    def match_spaces(self, target: SemanticUri | str) -> tuple[object, ...]:
        from core.surface.sdk import SpaceId

        uri = target if isinstance(target, SemanticUri) else SemanticUri.parse(str(target))
        if uri.scheme in self._schemes:
            return (SpaceId(owner="project", name="gdws_sync"),)
        return ()


class _NoopLogger:
    """Minimal structured logger double for unit/workspace tests."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def info(self, msg: str) -> None:
        self.messages.append(("info", msg))

    def warning(self, msg: str) -> None:
        self.messages.append(("warning", msg))


class FakeSyncTaskContext:
    """Lightweight TaskContext double backed by a real ScopedVfs for reconciler/status/CLI tests."""

    def __init__(
        self,
        vfs: ScopedVfs,
        cfg: object,
        *,
        run_process_fn: object = None,
        sync_schemes: tuple[str, ...] = ("project",),
        call_fn: Optional[Callable[[object, object], TaskOutcome[object]]] = None,
        progress_log: Optional[list[object]] = None,
        profiler: object = None,
    ) -> None:
        self.vfs = vfs
        self._cfg = cfg
        self.profiler = profiler
        self.cancel_token = CancellationToken()
        self._run_process_fn = run_process_fn
        self._call_fn = call_fn
        self._progress_log = progress_log
        self.logger = _NoopLogger()
        self.workspace_root = vfs.try_get_physical_path("project://")
        assert self.workspace_root is not None
        self.spaces = _DummySpaces(vfs, self.workspace_root, schemes=sync_schemes)

    def resolve_uri(self, raw_path: str) -> SemanticUri:
        return self.vfs.resolve_caller_uri(raw_path, self.workspace_root)

    def load_config(self, _cls: object) -> object:
        return self._cfg

    def has_foreground_waiters(self) -> bool:
        return False

    def call(self, ref: object, payload: object) -> TaskOutcome[object]:
        if self._call_fn is not None:
            return self._call_fn(ref, payload)
        return TaskOutcome(ok=False, value=None)

    def report_progress(self, progress: object) -> None:
        if self._progress_log is not None:
            self._progress_log.append(progress)

    def run_process(
        self,
        argv: object,
        *,
        cwd: object = None,
        env: object = None,
        input: Optional[bytes | str] = None,
        inherit_toolchain_env: bool = True,
        timeout_sec: float = 60.0,
        max_output_bytes: int = 1048576,
    ) -> ProcessResult:
        _ = (cwd, env, inherit_toolchain_env, timeout_sec, max_output_bytes)
        if callable(self._run_process_fn):
            in_b = input.encode("utf-8") if isinstance(input, str) else input
            return self._run_process_fn(argv, in_b)
        return ProcessResult(1, "", "", 1, False, False, b"", b"")


def _rmtree_readonly(target: Path) -> None:
    """Remove a directory tree across Python 3.11 (onerror) and 3.12+ (onexc) without following symlinks."""
    if target.is_symlink():
        target.unlink()
        return
    if target.is_file():
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        target.unlink()
        return
    if not target.exists():
        return

    root_norm = os.path.normpath(os.fspath(target))

    def _handle_readonly(func: Callable[[str], None], path: str, _exc: object) -> None:
        parent = os.path.dirname(os.path.normpath(path))
        if (
            parent
            and (parent == root_norm or parent.startswith(root_norm + os.sep))
            and not os.path.islink(parent)
            and os.path.isdir(parent)
        ):
            os.chmod(parent, stat.S_IRWXU)
        if not os.path.islink(path):
            mode = stat.S_IRWXU if os.path.isdir(path) else (stat.S_IWRITE | stat.S_IREAD)
            os.chmod(path, mode)
        func(path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=_handle_readonly)
    else:
        shutil.rmtree(target, onerror=_handle_readonly)


def clear_project_files(project_dir: Path, vfs: ScopedVfs) -> None:
    """Clean sandbox project files including Windows readonly .git objects."""
    _rmtree_readonly(project_dir / ".git")
    for uri in list(vfs.iter_entries("project://", recursive=False)):
        if uri.rel_path and not uri.rel_path.startswith("."):
            vfs.delete(uri, recursive=True)


def make_sandbox_vfs(sandbox: object, mod_id: str, *, colocated: bool = False) -> ScopedVfs:
    """Build real ScopedVfs bound to the test sandbox workspace."""
    rules = build_standard_mount_rules(
        host_dir=HostPath(sandbox.host_dir),
        yscb_root=HostPath(sandbox.yscb_root),
        project_root=HostPath(sandbox.host_dir if colocated else sandbox.project_dir),
    )
    hub = VfsHub(UriMountTable(rules), readonly_policy=ReadonlyPolicy(), echo_guard=VfsEchoGuard())
    return hub.for_module(ModuleId(mod_id))
