"""Unit and integration tests for GcpTransport, DataclassCodec roundtrips, and CLI status/revoke."""

from __future__ import annotations

import hashlib
import io
import json
import time
import urllib.error
import urllib.request
from types import MappingProxyType

from core.surface.sdk import (
    ErrorCode,
    HealthCheckInput,
    YscbError,
)
from dev.testing import WorkspaceTestFixture

from gcp_support.config import GcpSupportConfig
from gcp_support.credential_store import save_client_secret_json, save_credentials_merging_refresh_token
from gcp_support.token_manager import compute_required_scopes
from module_entry import AuthStatusOutput, GcpSupportModule
from sdk import (
    GCP_POLL_OPERATION_REF,
    GCP_REST_CALL_REF,
    EnsureTokenInput,
    GcpAccessGrant,
    GcpOperationResult,
    GcpPollOperationRequest,
    GcpRestRequest,
    GcpRestResponse,
    GcpResumableSessionExpiredError,
    GcpTransport,
)
from tests._test_helpers import (
    FakeTaskContext,
    StreamHttpResponse,
    make_fresh_grant,
    make_tracking_http_error,
    provision_sandbox_vfs,
)


class TestTransportAndCli(WorkspaceTestFixture):
    """Verify GcpTransport streaming, resumable expiration, idempotent retry, quota header, LRO, and revoke."""

    def _provision_vfs(self, mod_id: str) -> object:
        return provision_sandbox_vfs(self.sandbox, mod_id)

    def _fresh_grant(self, _req: EnsureTokenInput) -> GcpAccessGrant:
        return make_fresh_grant()

    def _make_ctx(self, vfs: object, grant_fn: object = None) -> FakeTaskContext:
        return FakeTaskContext(
            vfs,
            GcpSupportConfig(project_id="proj-a", quota_project_id="quota-b"),
            contributed_scopes=("https://www.googleapis.com/auth/drive",),
            grant_fn=grant_fn if callable(grant_fn) else self._fresh_grant,
        )

    def test_download_to_vfs_staging_cleanup_and_sha256_verify(self) -> None:
        vfs = self._provision_vfs("caller-mod")
        ctx = self._make_ctx(vfs)
        payload = b"streamed-payload-" * 2048
        expected_sha = hashlib.sha256(payload).hexdigest()

        # 1. Mid-stream disconnect leaves zero .part files under storage.local://@/staging/
        drop_transport = GcpTransport(
            opener=lambda _r, _t: StreamHttpResponse(200, [payload[:1024], payload[1024:]], fail_after_chunks=1)
        )
        with self.assertRaises(YscbError) as drop_ctx:
            drop_transport.download_to_vfs(ctx, url="https://example.invalid/file", dst_uri="project://out/a.bin")
        self.assertEqual(drop_ctx.exception.detail.code, ErrorCode.TRANSPORT_LOST)
        staging_leftovers = list(vfs.iter_entries("storage.local://@/staging", recursive=True)) if vfs.exists("storage.local://@/staging") else []
        self.assertEqual(staging_leftovers, [])

        # 2. SHA-256 mismatch raises STORAGE_CORRUPT and cleans staging .part
        bad_hash_transport = GcpTransport(opener=lambda _r, _t: StreamHttpResponse(200, [payload]))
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
        ok_transport = GcpTransport(opener=lambda _r, _t: StreamHttpResponse(200, [payload[:4096], payload[4096:]]))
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
        ctx = self._make_ctx(vfs)

        # 1. Non-idempotent POST without If-Match must NOT retry on HTTP 503
        post_calls = 0
        seen_headers: list[dict[str, str]] = []

        def _post_503(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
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

        def _get_flaky(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            nonlocal get_calls
            get_calls += 1
            get_headers.append({k.lower(): v for k, v in req.header_items()})
            if get_calls == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs={"Retry-After": "0.01"}, fp=io.BytesIO(b""))
            return StreamHttpResponse(200, [b'{"done":true,"name":"ops/1","response":{"ok":1}}'])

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
        mod = GcpSupportModule(token_opener=lambda _r, _t: StreamHttpResponse(200, [b"{}"]))
        tasks_by_id = {t.task_id.value: t for t in mod.to_yscb_module().tasks()}
        rev_out = tasks_by_id["gcp-support.auth.revoke"].run(None, self._make_ctx(gcp_vfs))
        self.assertTrue(rev_out.remote_revoked)
        self.assertTrue(rev_out.local_removed)
        self.assertTrue(gcp_vfs.exists("config.local://@/client_secret.json"))
        self.assertFalse(gcp_vfs.exists("config.local://@/credentials.json"))

    def test_transport_serializes_frozen_mappingproxy_payloads(self) -> None:
        """DataclassCodec-frozen MappingProxyType bodies and metadata serialize cleanly in JSON/multipart/resumable paths."""
        vfs = self._provision_vfs("caller-mod")
        vfs.write_bytes("project://note.txt", b"hello frozen")
        ctx = self._make_ctx(vfs)
        seen_payloads: list[bytes] = []

        def _opener(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            seen_payloads.append(req.data if isinstance(req.data, bytes) else b"")
            if "uploadType=resumable" in req.full_url:
                return StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/session/frozen"})
            return StreamHttpResponse(200, [b'{"id":"f1","trashed":true}'])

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
        ctx = self._make_ctx(gcp_vfs)
        hc_missing = mod.health_check(HealthCheckInput(), ctx)
        self.assertEqual(hc_missing.status, "action_required")
        self.assertEqual(hc_missing.items[0].code, "gcp.client_missing")

        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-h", "client_secret": "csec-h"}}))
        hc_no_creds = mod.health_check(HealthCheckInput(), ctx)
        self.assertEqual(hc_no_creds.status, "action_required")
        self.assertEqual(hc_no_creds.items[0].code, "gcp.credentials_missing")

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

    def test_401_refresh_and_retry_across_rest_upload_download_and_httperror_close(self) -> None:
        vfs = self._provision_vfs("caller-mod")
        vfs.write_bytes("project://up.bin", b"upload-payload-bytes")
        tracked_fps = []

        def _make_rotating_ctx(stale_tok: str, fresh_tok: str):
            def _grant_fn(req: EnsureTokenInput) -> GcpAccessGrant:
                if req.failed_access_token == stale_tok:
                    return make_fresh_grant(fresh_tok)
                return make_fresh_grant(stale_tok)

            return self._make_ctx(vfs, grant_fn=_grant_fn)

        def _reject_stale_then_ok(stale_tok: str, body: bytes, *, location: str = ""):
            def _opener(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
                auth = req.get_header("Authorization")
                if auth == f"Bearer {stale_tok}":
                    err, fp = make_tracking_http_error(req.full_url, 401, "Unauthorized", b'{"error":"expired"}')
                    tracked_fps.append(fp)
                    raise err
                hdrs = {"Location": location} if (location and "uploadType=resumable" in req.full_url) else {}
                return StreamHttpResponse(200, [body], headers=hdrs)

            return _opener

        # 1. request_json GET + non-idempotent POST + PATCH all refresh once on 401
        for method in ("GET", "POST", "PATCH"):
            ctx = _make_rotating_ctx("tok-stale", "tok-fresh")
            t = GcpTransport(opener=_reject_stale_then_ok("tok-stale", b'{"ok":true}'))
            resp = t.request_json(
                ctx,
                GcpRestRequest(method=method, url="https://example.invalid/items", body={"k": 1} if method != "GET" else None),
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual([c.failed_access_token for c in ctx.ensure_calls], [None, "tok-stale"])

        # 2. Double 401 fails closed after single refresh retry
        ctx_dup = _make_rotating_ctx("tok-stale", "tok-still-bad")

        def _always_401(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            err, fp = make_tracking_http_error(req.full_url, 401, "Unauthorized", b"denied")
            tracked_fps.append(fp)
            raise err

        with self.assertRaises(YscbError) as dup_err:
            GcpTransport(opener=_always_401).request_json(ctx_dup, GcpRestRequest(method="POST", url="https://example.invalid/x"))
        self.assertEqual(dup_err.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertEqual(len(ctx_dup.ensure_calls), 2)

        # 3. upload_stream media and resumable (init + chunk PUT) refresh on 401
        ctx_media = _make_rotating_ctx("tok-m0", "tok-m1")
        r_media = GcpTransport(opener=_reject_stale_then_ok("tok-m0", b'{"id":"m1"}')).upload_stream(
            ctx_media, method="POST", url="https://example.invalid/upload", src_uri="project://up.bin", mode="media"
        )
        self.assertEqual(r_media.status_code, 200)
        self.assertEqual([c.failed_access_token for c in ctx_media.ensure_calls], [None, "tok-m0"])

        ctx_res = _make_rotating_ctx("tok-r0", "tok-r1")
        chunk_seen = 0

        def _res_401_init_and_chunk(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            nonlocal chunk_seen
            auth = req.get_header("Authorization")
            if "uploadType=resumable" in req.full_url:
                if auth == "Bearer tok-r0":
                    err, fp = make_tracking_http_error(req.full_url, 401, "Unauthorized", b"expired-init")
                    tracked_fps.append(fp)
                    raise err
                return StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/sess/401"})
            chunk_seen += 1
            if chunk_seen == 1:
                err, fp = make_tracking_http_error(req.full_url, 401, "Unauthorized", b"expired-chunk")
                tracked_fps.append(fp)
                raise err
            return StreamHttpResponse(200, [b'{"id":"r1"}'])

        r_res = GcpTransport(opener=_res_401_init_and_chunk).upload_stream(
            ctx_res, method="POST", url="https://example.invalid/upload", src_uri="project://up.bin", mode="resumable"
        )
        self.assertEqual(r_res.status_code, 200)
        self.assertEqual(chunk_seen, 2)

        # 4. download_to_vfs refreshes on 401 and verifies content
        ctx_dl = _make_rotating_ctx("tok-d0", "tok-d1")
        dl_bytes = b"downloaded-after-401-refresh"
        sha = GcpTransport(opener=_reject_stale_then_ok("tok-d0", dl_bytes)).download_to_vfs(
            ctx_dl, url="https://example.invalid/dl", dst_uri="project://out/dl401.bin"
        )
        self.assertEqual(sha, hashlib.sha256(dl_bytes).hexdigest())
        self.assertEqual(vfs.read_bytes("project://out/dl401.bin"), dl_bytes)
        self.assertEqual([c.failed_access_token for c in ctx_dl.ensure_calls], [None, "tok-d0"])

        # 5. Every HTTPError stream was explicitly closed (zero socket leaks)
        self.assertGreaterEqual(len(tracked_fps), 8)
        for fp in tracked_fps:
            self.assertTrue(fp.closed)
            self.assertGreaterEqual(fp.close_calls, 1)

    def test_resumable_multichunk_short_read_lro_errors_offline_revoke_and_public_refs(self) -> None:
        vfs = self._provision_vfs("caller-mod")
        ctx = self._make_ctx(vfs)

        # 1. Multi-chunk 308 resumable upload with 503 backoff retry on chunk 2
        chunk_sz = 256 * 1024
        payload = (b"A" * chunk_sz) + (b"B" * 1024)
        vfs.write_bytes("project://multi.bin", payload)
        sessions: list[str] = []
        acks: list[tuple[int, int]] = []
        chunk2_attempts = 0

        def _multi_opener(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            nonlocal chunk2_attempts
            if "uploadType=resumable" in req.full_url:
                return StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/sess/m1"})
            cr = req.get_header("Content-range") or req.get_header("Content-Range") or ""
            if cr.startswith("bytes 0-"):
                err, _ = make_tracking_http_error(req.full_url, 308, "Resume Incomplete", headers={"Range": f"bytes=0-{chunk_sz - 1}"})
                raise err
            chunk2_attempts += 1
            if chunk2_attempts == 1:
                err, _ = make_tracking_http_error(req.full_url, 503, "Unavailable", b"retry", headers={"Retry-After": "0.01"})
                raise err
            return StreamHttpResponse(200, [b'{"id":"multi-ok"}'])

        multi_res = GcpTransport(opener=_multi_opener).upload_stream(
            ctx,
            method="POST",
            url="https://example.invalid/upload",
            src_uri="project://multi.bin",
            mode="resumable",
            chunk_bytes=chunk_sz,
            on_session_created=sessions.append,
            on_chunk_acked=lambda done, tot: acks.append((done, tot)),
        )
        self.assertEqual(multi_res.status_code, 200)
        self.assertEqual(sessions, ["https://example.invalid/sess/m1"])
        self.assertEqual(acks, [(chunk_sz, len(payload)), (len(payload), len(payload))])
        self.assertEqual(chunk2_attempts, 2)

        # 2. Resumable network error, short-read truncation, 0-byte 308, and 308 missing Range all fail fast as TRANSPORT_LOST
        t_net = GcpTransport(opener=lambda _r, _t: (_ for _ in ()).throw(TimeoutError("chunk timed out")))
        with self.assertRaises(YscbError) as net_err:
            t_net.upload_stream(
                ctx, method="PUT", url="https://example.invalid/u", src_uri="project://multi.bin", mode="resumable", chunk_bytes=chunk_sz
            )
        self.assertEqual(net_err.exception.detail.code, ErrorCode.TRANSPORT_LOST)

        trunc_put_ranges: list[str] = []

        def _trunc_opener(req: urllib.request.Request, _t: float) -> StreamHttpResponse:
            if "uploadType=resumable" in req.full_url:
                return StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/sess/trunc"})
            cr = req.get_header("Content-range") or req.get_header("Content-Range") or ""
            trunc_put_ranges.append(cr)
            return StreamHttpResponse(308, [b""], headers={"Range": f"bytes=0-{chunk_sz - 1}"})

        t_trunc = GcpTransport(opener=_trunc_opener)
        with self.assertRaises(YscbError) as trunc_err:
            t_trunc._upload_resumable(
                ctx,
                method="POST",
                url="https://example.invalid/u",
                stream=io.BytesIO(b"A" * (chunk_sz + 10)),
                total_bytes=chunk_sz * 2,
                content_type="application/octet-stream",
                metadata=None,
                chunk_bytes=chunk_sz,
                resume_session_uri=None,
                on_session_created=None,
                on_chunk_acked=None,
                include_quota_project=False,
                required_scopes=(),
                timeout=5.0,
            )
        self.assertEqual(trunc_err.exception.detail.code, ErrorCode.TRANSPORT_LOST)
        self.assertEqual(trunc_put_ranges, [f"bytes 0-{chunk_sz - 1}/{chunk_sz * 2}"])

        vfs.write_bytes("project://empty.bin", b"")
        t_308_empty = GcpTransport(
            opener=lambda req, _t: StreamHttpResponse(200, [b""], headers={"Location": "https://example.invalid/sess/e0"})
            if "uploadType=resumable" in req.full_url
            else StreamHttpResponse(308, [b""])
        )
        with self.assertRaises(YscbError) as e308:
            t_308_empty.upload_stream(ctx, method="POST", url="https://example.invalid/u", src_uri="project://empty.bin", mode="resumable")
        self.assertEqual(e308.exception.detail.code, ErrorCode.TRANSPORT_LOST)

        with self.assertRaises(YscbError) as missing_range:
            t_308_empty.upload_stream(
                ctx, method="POST", url="https://example.invalid/u", src_uri="project://multi.bin", mode="resumable", chunk_bytes=chunk_sz
            )
        self.assertEqual(missing_range.exception.detail.code, ErrorCode.TRANSPORT_LOST)

        # 3. poll_operation error and timeout paths
        with self.assertRaises(YscbError) as lro_err:
            GcpTransport(
                opener=lambda _r, _t: StreamHttpResponse(200, [b'{"done":true,"error":{"message":"quota exceeded"}}'])
            ).poll_operation(ctx, GcpPollOperationRequest(operation_url="https://example.invalid/ops/err"))
        self.assertEqual(lro_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)
        self.assertIn("quota exceeded", lro_err.exception.detail.message)

        with self.assertRaises(YscbError) as lro_timeout:
            GcpTransport(opener=lambda _r, _t: StreamHttpResponse(200, [b'{"done":false}'])).poll_operation(
                ctx, GcpPollOperationRequest(operation_url="https://example.invalid/ops/slow", poll_interval_sec=0.01, timeout_sec=0.05)
            )
        self.assertEqual(lro_timeout.exception.detail.code, ErrorCode.TASK_TIMEOUT)

        # 4. auth revoke offline best-effort still removes local credentials when remote times out
        gcp_vfs = self._provision_vfs("gcp-support")
        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-off", "client_secret": "csec-off"}}))
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-off",
            new_refresh_token="ref-off",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("scope.off",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-off",
        )
        mod_off = GcpSupportModule(token_opener=lambda _r, _t: (_ for _ in ()).throw(TimeoutError("offline")))
        tasks_off = {t.task_id.value: t for t in mod_off.to_yscb_module().tasks()}
        rev_off = tasks_off["gcp-support.auth.revoke"].run(None, self._make_ctx(gcp_vfs))
        self.assertFalse(rev_off.remote_revoked)
        self.assertTrue(rev_off.local_removed)
        self.assertTrue(gcp_vfs.exists("config.local://@/client_secret.json"))
        self.assertFalse(gcp_vfs.exists("config.local://@/credentials.json"))

        # 5. Public TaskRefs GCP_REST_CALL_REF & GCP_POLL_OPERATION_REF execute end-to-end
        self.assertEqual(GCP_REST_CALL_REF.task_id.value, "gcp-support.rest_call")
        self.assertEqual(GCP_POLL_OPERATION_REF.task_id.value, "gcp-support.poll_operation")
        mod_pub = GcpSupportModule(
            http_opener=lambda req, _t: StreamHttpResponse(
                200,
                [b'{"done":true,"name":"ops/pub","response":{"ok":true}}' if "/ops/" in req.full_url else b'{"value":42}'],
            )
        )
        tasks_pub = {t.task_id.value: t for t in mod_pub.to_yscb_module().tasks()}
        rest_out = tasks_pub[GCP_REST_CALL_REF.task_id.value].run(
            GcpRestRequest(method="GET", url="https://example.invalid/v1/items"), ctx
        )
        self.assertIsInstance(rest_out, GcpRestResponse)
        self.assertEqual(rest_out.body, {"value": 42})
        op_out = tasks_pub[GCP_POLL_OPERATION_REF.task_id.value].run(
            GcpPollOperationRequest(operation_url="https://example.invalid/ops/pub"), ctx
        )
        self.assertIsInstance(op_out, GcpOperationResult)
        self.assertEqual(op_out.name, "ops/pub")
        self.assertEqual(op_out.response, {"ok": True})
