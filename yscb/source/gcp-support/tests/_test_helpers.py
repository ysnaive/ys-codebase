"""Shared test doubles and sandbox VFS helpers for gcp-support test suites."""

from __future__ import annotations

import io
import time
import urllib.error
from typing import Callable, Mapping, Optional

from core.filesystem.vfs import ReadonlyPolicy, UriMountTable, VfsEchoGuard, VfsHub, build_standard_mount_rules
from core.surface.sdk import (
    CancellationToken,
    HostPath,
    TaskOutcome,
)
from core.surface.sdk.advanced import (
    AggregatedContributes,
    ModuleId,
    ProvenanceGraph,
)

from gcp_support.config import GcpSupportConfig
from sdk import GCP_ENSURE_TOKEN_REF, EnsureTokenInput, GcpAccessGrant


class TrackingBytesIO(io.BytesIO):
    """BytesIO subclass tracking explicit close() calls on HTTPError streams."""

    def __init__(self, initial_bytes: bytes = b"") -> None:
        super().__init__(initial_bytes)
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        super().close()


def make_tracking_http_error(
    url: str,
    code: int,
    msg: str,
    body: bytes = b"",
    *,
    headers: Optional[Mapping[str, str]] = None,
) -> tuple[urllib.error.HTTPError, TrackingBytesIO]:
    """Build an HTTPError paired with a TrackingBytesIO stream to assert close() hygiene."""
    fp = TrackingBytesIO(body)
    err = urllib.error.HTTPError(url, code, msg, hdrs=dict(headers or {}), fp=fp)
    return err, fp


class StreamHttpResponse:
    """Context-managed HTTP response double supporting single-body, chunked reads, and mid-stream failures."""

    def __init__(
        self,
        status: int,
        chunks: bytes | list[bytes],
        *,
        headers: Optional[Mapping[str, str]] = None,
        fail_after_chunks: Optional[int] = None,
    ) -> None:
        self.status = status
        self._chunks = [chunks] if isinstance(chunks, bytes) else list(chunks)
        self.headers: Mapping[str, str] = dict(headers or {})
        self._fail_after = fail_after_chunks
        self._read_count = 0

    def read(self, amt: Optional[int] = None) -> bytes:
        if self._fail_after is not None and self._read_count >= self._fail_after:
            raise OSError("simulated mid-stream disconnect")
        if not self._chunks:
            return b""
        self._read_count += 1
        if amt is None:
            return self._chunks.pop(0)
        head = self._chunks[0]
        if len(head) <= amt:
            return self._chunks.pop(0)
        self._chunks[0] = head[amt:]
        return head[:amt]

    def close(self) -> None:
        return None

    def __enter__(self) -> StreamHttpResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class FakeTaskContext:
    """Unified TaskContext double backed by a real ScopedVfs for OAuth, CLI, and GcpTransport tests."""

    def __init__(
        self,
        vfs: object,
        cfg: Optional[GcpSupportConfig] = None,
        *,
        contributed_scopes: tuple[str, ...] = (),
        tty_inputs: tuple[str, ...] = (),
        resolve_uri_fn: Optional[Callable[[str], object]] = None,
        grant_fn: Optional[Callable[[EnsureTokenInput], GcpAccessGrant]] = None,
    ) -> None:
        self.vfs = vfs
        self._cfg = cfg if cfg is not None else GcpSupportConfig()
        self._contributed_scopes = contributed_scopes
        self._tty_inputs = list(tty_inputs)
        self.tty_outputs: list[str] = []
        self.cancel_token = CancellationToken()
        self._resolve_uri_fn = resolve_uri_fn
        self._grant_fn = grant_fn
        self.ensure_calls: list[EnsureTokenInput] = []

    def call(self, ref: object, req: object) -> TaskOutcome[GcpAccessGrant]:
        assert ref == GCP_ENSURE_TOKEN_REF
        assert isinstance(req, EnsureTokenInput)
        assert self._grant_fn is not None
        self.ensure_calls.append(req)
        return TaskOutcome(ok=True, value=self._grant_fn(req))

    def load_config(self, _cls: object) -> GcpSupportConfig:
        return self._cfg

    def load_contributes(self) -> AggregatedContributes:
        raw = {"oauth_scopes": list(self._contributed_scopes)} if self._contributed_scopes else {}
        return AggregatedContributes(
            target_module=ModuleId("gcp-support"),
            raw_merged=raw,
            provenance=ProvenanceGraph(entries={}),
        )

    def resolve_uri(self, raw_path: str) -> object:
        if self._resolve_uri_fn is not None:
            return self._resolve_uri_fn(raw_path)
        return self.vfs.resolve_caller_uri(raw_path)

    def tty_write(self, text: str) -> None:
        self.tty_outputs.append(text)

    def tty_read_line(self, prompt: str = "") -> str:
        if prompt:
            self.tty_outputs.append(prompt)
        return self._tty_inputs.pop(0) if self._tty_inputs else ""

    def tty_read_secret(self, prompt: str = "") -> str:
        return self.tty_read_line(prompt)


def provision_sandbox_vfs(sandbox: object, mod_id: str) -> object:
    """Create a real module-scoped ScopedVfs rooted in the test sandbox."""
    rules = build_standard_mount_rules(
        host_dir=HostPath(sandbox.host_dir),
        yscb_root=HostPath(sandbox.yscb_root),
        project_root=HostPath(sandbox.project_dir),
    )
    hub = VfsHub(UriMountTable(rules), readonly_policy=ReadonlyPolicy(), echo_guard=VfsEchoGuard())
    return hub.for_module(ModuleId(mod_id))


def make_fresh_grant(
    access_token: str = "tok-live",
    *,
    quota_project: str = "quota-b",
    scopes: tuple[str, ...] = ("https://www.googleapis.com/auth/drive",),
    ttl_ms: int = 3_600_000,
) -> GcpAccessGrant:
    """Build a non-expired GcpAccessGrant for transport tests."""
    return GcpAccessGrant(
        access_token=access_token,
        effective_quota_project_id=quota_project,
        expires_at_ms=int(time.time() * 1000) + ttl_ms,
        granted_scopes=scopes,
    )
