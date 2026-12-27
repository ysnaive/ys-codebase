"""Unit and integration tests for GcpTransport, DataclassCodec roundtrips, and CLI status/revoke."""

from __future__ import annotations

import hashlib
import io
import json
import time
import urllib.error
import urllib.request
from types import MappingProxyType
from typing import Mapping, Optional

from core.filesystem.vfs import ReadonlyPolicy, UriMountTable, VfsEchoGuard, VfsHub, build_standard_mount_rules
from core.surface.sdk import (
    CancellationToken,
    ErrorCode,
    HostPath,
    SemanticUri,
    TaskOutcome,
    YscbError,
)
from core.surface.sdk.advanced import (
    AggregatedContributes,
    ModuleId,
    ProvenanceGraph,
)
from dev.testing import LogicalTestFixture, WorkspaceTestFixture

from gcp_support.config import GcpSupportConfig
from gcp_support.credential_store import save_client_secret_json, save_credentials_merging_refresh_token
from module_entry import GcpSupportModule
from sdk import (
    GCP_ENSURE_TOKEN_REF,
    EnsureTokenInput,
    GcpAccessGrant,
    GcpOperationResult,
    GcpPollOperationRequest,
    GcpRestRequest,
    GcpRestResponse,
    GcpResumableSessionExpiredError,
    GcpTransport,
)


class _StreamHttpResponse:
    """Chunked HTTP response double supporting simulated mid-stream drop."""

    def __init__(
        self,
        status: int,
        chunks: list[bytes],
        *,
        headers: Optional[Mapping[str, str]] = None,
        fail_after_chunks: Optional[int] = None,
    ) -> None:
        self.status = status
        self._chunks = list(chunks)
        self.headers: Mapping[str, str] = dict(headers or {})
        self._fail_after = fail_after_chunks
        self._read_count = 0

    def read(self, _amt: Optional[int] = None) -> bytes:
        if self._fail_after is not None and self._read_count >= self._fail_after:
            raise OSError("simulated mid-download disconnect")
        if not self._chunks:
            return b""
        self._read_count += 1
        return self._chunks.pop(0)

    def close(self) -> None:
        return None

    def __enter__(self) -> _StreamHttpResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class _TransportTaskCtx:
    """TaskContext double wiring GCP_ENSURE_TOKEN_REF to a programmable grant supplier."""

    def __init__(self, vfs: object, grant_fn: object) -> None:
        self.vfs = vfs
        self._grant_fn = grant_fn
        self.cancel_token = CancellationToken()
        self.ensure_calls: list[EnsureTokenInput] = []

    def call(self, ref: object, req: object) -> TaskOutcome[GcpAccessGrant]:
        assert ref == GCP_ENSURE_TOKEN_REF
        assert isinstance(req, EnsureTokenInput)
        self.ensure_calls.append(req)
        grant = self._grant_fn(req)
        return TaskOutcome(ok=True, value=grant)

    def load_config(self, _cls: object) -> GcpSupportConfig:
        return GcpSupportConfig(project_id="proj-a", quota_project_id="quota-b")

    def load_contributes(self) -> AggregatedContributes:
        return AggregatedContributes(
            target_module=ModuleId("gcp-support"),
            raw_merged={"oauth_scopes": ["https://www.googleapis.com/auth/drive"]},
            provenance=ProvenanceGraph(entries={}),
        )


class TestTransportAndCli(WorkspaceTestFixture):
    """Verify GcpTransport streaming, resumable expiration, idempotent retry, quota header, LRO, and revoke."""

    def _provision_vfs(self, mod_id: str) -> object:
        rules = build_standard_mount_rules(
            host_dir=HostPath(self.sandbox.host_dir),
            yscb_root=HostPath(self.sandbox.yscb_root),
            project_root=HostPath(self.sandbox.project_dir),
        )
        hub = VfsHub(UriMountTable(rules), readonly_policy=ReadonlyPolicy(), echo_guard=VfsEchoGuard())
        return hub.for_module(ModuleId(mod_id))

    def _fresh_grant(self, _req: EnsureTokenInput) -> GcpAccessGrant:
        return GcpAccessGrant(
            access_token="tok-live",
            effective_quota_project_id="quota-b",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("https://www.googleapis.com/auth/drive",),
        )

    def test_download_to_vfs_staging_cleanup_and_sha256_verify(self) -> None:
        vfs = self._provision_vfs("caller-mod")
        ctx = _TransportTaskCtx(vfs, self._fresh_grant)
        payload = b"streamed-payload-" * 2048
        expected_sha = hashlib.sha256(payload).hexdigest()

        # 1. Mid-stream disconnect leaves zero .part files under storage.local://@/staging/
        drop_transport = GcpTransport(
            opener=lambda _r, _t: _StreamHttpResponse(200, [payload[:1024], payload[1024:]], fail_after_chunks=1)
        )
        with self.assertRaises(YscbError) as drop_ctx:
            drop_transport.download_to_vfs(ctx, url="https://example.invalid/file", dst_uri="project://out/a.bin")
        self.assertEqual(drop_ctx.exception.detail.code, ErrorCode.TRANSPORT_LOST)
        staging_leftovers = list(vfs.iter_entries("storage.local://@/staging", recursive=True)) if vfs.exists("storage.local://@/staging") else []
        self.assertEqual(staging_leftovers, [])

        # 2. SHA-256 mismatch raises STORAGE_CORRUPT and cleans staging .part
        bad_hash_transport = GcpTransport(opener=lambda _r, _t: _StreamHttpResponse(200, [payload]))
        with self.assertRaises(YscbError) as hash_ctx:
            bad_hash_transport.download_to_vfs(
                ctx,
                url="https://example.invalid/file",
                dst_uri="project://out/a.bin",
                expected_sha256="0" * 64,
            )
        self.assertEqual(hash_ctx.exception.detail.code, ErrorCode.STORAGE_CORRUPT)
        staging_leftovers2 = list(vfs.iter_entries("storage.local://@/staging", recursive=True)) if vfs.exists("storage.local://@/staging") else []
        self.assertEqual(staging_leftovers2, [])

        # 3. Happy path atomically moves to dst_uri and returns verified SHA-256
        ok_transport = GcpTransport(opener=lambda _r, _t: _StreamHttpResponse(200, [payload[:4096], payload[4096:]]))
        got_sha = ok_transport.download_to_vfs(
            ctx,
            url="https://example.invalid/file",
            dst_uri="project://out/nested/a.bin",
            expected_sha256=expected_sha,
        )
        self.assertEqual(got_sha, expected_sha)
        self.assertEqual(vfs.read_bytes("project://out/nested/a.bin"), payload)

    def test_non_idempotent_post_no_retry_and_quota_header_and_resumable_410(self) -> None:
        vfs = self._provision_vfs("caller-mod")
        ctx = _TransportTaskCtx(vfs, self._fresh_grant)

        # 1. Non-idempotent POST without If-Match must NOT retry on HTTP 503
        post_calls = 0
        seen_headers: list[dict[str, str]] = []

        def _post_503(req: urllib.request.Request, _t: float) -> _StreamHttpResponse:
            nonlocal post_calls
            post_calls += 1
            seen_headers.append({k.lower(): v for k, v in req.header_items()})
            raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs={}, fp=io.BytesIO(b"busy"))

        t_post = GcpTransport(opener=_post_503)
        with self.assertRaises(YscbError) as post_err:
            t_post.request_json(ctx, GcpRestRequest(method="POST", url="https://example.invalid/jobs:run", body={"x": 1}))
        self.assertEqual(post_err.exception.detail.code, ErrorCode.TRANSPORT_LOST)
        self.assertEqual(post_calls, 1)
        self.assertNotIn("x-goog-user-project", seen_headers[0])

        # 2. Idempotent GET retries 503 -> 200 and injects X-Goog-User-Project when include_quota_project=True
        get_calls = 0
        get_headers: list[dict[str, str]] = []

        def _get_flaky(req: urllib.request.Request, _t: float) -> _StreamHttpResponse:
            nonlocal get_calls
            get_calls += 1
            get_headers.append({k.lower(): v for k, v in req.header_items()})
            if get_calls == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs={"Retry-After": "0.01"}, fp=io.BytesIO(b""))
            return _StreamHttpResponse(200, [b'{"done":true,"name":"ops/1","response":{"ok":1}}'])

        t_lro = GcpTransport(opener=_get_flaky)
        op_res = t_lro.poll_operation(ctx, GcpPollOperationRequest(operation_url="https://example.invalid/ops/1"))
        self.assertEqual(get_calls, 2)
        self.assertEqual(op_res.name, "ops/1")
        self.assertEqual(get_headers[0].get("x-goog-user-project"), "quota-b")

        # 3. Resumable upload_stream throws GcpResumableSessionExpiredError on HTTP 410 and rejects unaligned chunks
        vfs.write_bytes("project://big.bin", b"x" * (512 * 1024))
        t_410 = GcpTransport(
            opener=lambda req, _t: (_ for _ in ()).throw(
                urllib.error.HTTPError(req.full_url, 410, "Gone", hdrs={}, fp=io.BytesIO(b"expired"))
            )
        )
        with self.assertRaises(YscbError) as align_err:
            t_410.upload_stream(ctx, method="PUT", url="https://example.invalid/upload", src_uri="project://big.bin", chunk_bytes=1000)
        self.assertEqual(align_err.exception.detail.code, ErrorCode.CONFIG_INVALID)

        with self.assertRaises(GcpResumableSessionExpiredError) as exp_err:
            t_410.upload_stream(
                ctx,
                method="PUT",
                url="https://example.invalid/upload",
                src_uri="project://big.bin",
                mode="resumable",
                chunk_bytes=256 * 1024,
                resume_session_uri="https://example.invalid/session/1",
            )
        self.assertEqual(exp_err.exception.status_code, 410)

        # 4. auth revoke removes local credentials.json while keeping client_secret.json
        gcp_vfs = self._provision_vfs("gcp-support")
        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-r", "client_secret": "csec-r"}}))
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-r",
            new_refresh_token="ref-r",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("scope.r",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-r",
        )
        mod = GcpSupportModule(token_opener=lambda _r, _t: _StreamHttpResponse(200, [b"{}"]))
        tasks_by_id = {t.task_id.value: t for t in mod.to_yscb_module().tasks()}
        rev_out = tasks_by_id["gcp-support.auth.revoke"].run(None, _TransportTaskCtx(gcp_vfs, self._fresh_grant))
        self.assertTrue(rev_out.remote_revoked)
        self.assertTrue(rev_out.local_removed)
        self.assertTrue(gcp_vfs.exists("config.local://@/client_secret.json"))
        self.assertFalse(gcp_vfs.exists("config.local://@/credentials.json"))

    def test_transport_serializes_frozen_mappingproxy_payloads(self) -> None:
        """DataclassCodec-frozen MappingProxyType bodies and metadata serialize cleanly in JSON/multipart/resumable paths."""
        vfs = self._provision_vfs("caller-mod")
        vfs.write_bytes("project://note.txt", b"hello frozen")
        ctx = _TransportTaskCtx(vfs, self._fresh_grant)
        seen_payloads: list[bytes] = []

        def _opener(req: urllib.request.Request, _t: float) -> _StreamHttpResponse:
            seen_payloads.append(req.data if isinstance(req.data, bytes) else b"")
            if "uploadType=resumable" in req.full_url:
                return _StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/session/frozen"})
            return _StreamHttpResponse(200, [b'{"id":"f1","trashed":true}'])

        transport = GcpTransport(opener=_opener)
        frozen_body = MappingProxyType({"trashed": True, "nested": MappingProxyType({"tags": ("a", "b")})})
        resp = transport.request_json(
            ctx,
            GcpRestRequest(method="PATCH", url="https://example.invalid/files/f1", body=frozen_body),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(json.loads(seen_payloads[0].decode("utf-8")), {"trashed": True, "nested": {"tags": ["a", "b"]}})

        frozen_meta = MappingProxyType({"name": "note.txt", "appProperties": MappingProxyType({"k": "v"})})
        mp_resp = transport.upload_stream(
            ctx,
            method="POST",
            url="https://example.invalid/upload/files",
            src_uri="project://note.txt",
            content_type="text/plain",
            metadata=frozen_meta,
            mode="multipart",
        )
        self.assertEqual(mp_resp.status_code, 200)
        self.assertIn(b'{"name":"note.txt","appProperties":{"k":"v"}}', seen_payloads[1])

        res_resp = transport.upload_stream(
            ctx,
            method="POST",
            url="https://example.invalid/upload/files",
            src_uri="project://note.txt",
            content_type="text/plain",
            metadata=frozen_meta,
            mode="resumable",
        )
        self.assertEqual(res_resp.status_code, 200)
        self.assertEqual(json.loads(seen_payloads[2].decode("utf-8")), {"name": "note.txt", "appProperties": {"k": "v"}})

    def test_auth_status_tiered_guidance_and_local_health_check(self) -> None:
        """Verify AuthStatusOutput tiered guidance and pure local gcp-support.health_check."""
        from core.surface.sdk import HealthCheckInput
        from module_entry import AuthStatusOutput

        # Tier 1: client_secret missing
        s1 = AuthStatusOutput(False, False, False, 0, (), ("scope.a",), ("scope.a",), "")
        self.assertIn("Google Cloud Console", s1.render_text())
        # Tier 2: client ok, credentials missing
        s2 = AuthStatusOutput(True, False, False, 0, (), ("scope.a",), ("scope.a",), "")
        self.assertIn("--no-browser", s2.render_text())
        # Tier 3: ready with expired access token -> auto-refresh note
        s3 = AuthStatusOutput(True, True, False, 1, ("scope.a",), ("scope.a",), (), "proj-1")
        self.assertIn("auto-refresh", s3.render_text())

        gcp_vfs = self._provision_vfs("gcp-support")
        mod = GcpSupportModule()
        ctx = _TransportTaskCtx(gcp_vfs, self._fresh_grant)
        hc_missing = mod.health_check(HealthCheckInput(), ctx)
        self.assertEqual(hc_missing.status, "action_required")
        self.assertEqual(hc_missing.items[0].code, "gcp.client_missing")

        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-h", "client_secret": "csec-h"}}))
        hc_no_creds = mod.health_check(HealthCheckInput(), ctx)
        self.assertEqual(hc_no_creds.status, "action_required")
        self.assertEqual(hc_no_creds.items[0].code, "gcp.credentials_missing")

        from gcp_support.token_manager import compute_required_scopes

        req_scopes = compute_required_scopes(ctx)
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-h",
            new_refresh_token="ref-h",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=req_scopes or ("openid",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-h",
        )
        hc_ok = mod.health_check(HealthCheckInput(), ctx)
        self.assertEqual(hc_ok.status, "ok")
