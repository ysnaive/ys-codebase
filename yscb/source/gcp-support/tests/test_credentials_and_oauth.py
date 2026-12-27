"""Unit and integration tests for gcp-support OAuth credentials, scope union, loopback, and sandbox isolation."""

from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Mapping, Optional

from core.filesystem.vfs import ReadonlyPolicy, UriMountTable, VfsEchoGuard, VfsHub, build_standard_mount_rules
from core.surface.sdk import (
    CancellationToken,
    ErrorCode,
    HostPath,
    YscbError,
)
from core.surface.sdk.advanced import (
    AggregatedContributes,
    ModuleId,
    ProvenanceGraph,
)
from dev.testing import LogicalTestFixture, WorkspaceTestFixture

from gcp_support.config import (
    CLIENT_SECRET_URI,
    CREDENTIALS_URI,
    GcpSupportConfig,
    load_contributed_oauth_scopes,
)
from gcp_support.credential_store import (
    delete_credentials,
    load_client_config,
    load_credentials,
    save_client_secret_json,
    save_credentials_merging_refresh_token,
)
from gcp_support.oauth_loopback import (
    generate_pkce_pair,
    run_loopback_authorization,
)
from gcp_support.token_manager import ensure_access_grant_data
from module_entry import (
    AuthLoginInput,
    GcpSupportModule,
    _import_client_secret_from_workspace,
)
from sdk import EnsureTokenInput


class _FakeHttpResponse:
    """Minimal context-managed HTTP response stub with zero ResourceWarning."""

    def __init__(self, status: int, body: bytes, headers: Optional[Mapping[str, str]] = None) -> None:
        self.status = status
        self._body = body
        self.headers: Mapping[str, str] = dict(headers or {})
        self._pos = 0

    def read(self, amt: Optional[int] = None) -> bytes:
        if amt is None:
            out = self._body[self._pos :]
            self._pos = len(self._body)
            return out
        out = self._body[self._pos : self._pos + amt]
        self._pos += len(out)
        return out

    def close(self) -> None:
        return None

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class _FakeTaskContext:
    """Lightweight TaskContext double backed by a real ScopedVfs for unit testing."""

    def __init__(
        self,
        vfs: object,
        cfg: GcpSupportConfig,
        *,
        contributed_scopes: tuple[str, ...] = (),
        tty_inputs: tuple[str, ...] = (),
        resolve_uri_fn: object = None,
    ) -> None:
        self.vfs = vfs
        self._cfg = cfg
        self._contributed_scopes = contributed_scopes
        self._tty_inputs = list(tty_inputs)
        self.tty_outputs: list[str] = []
        self.cancel_token = CancellationToken()
        self._resolve_uri_fn = resolve_uri_fn

    def load_config(self, _cls: object) -> GcpSupportConfig:
        return self._cfg

    def load_contributes(self) -> AggregatedContributes:
        from core.surface.sdk.advanced import ModuleId

        raw = {"oauth_scopes": list(self._contributed_scopes)} if self._contributed_scopes else {}
        return AggregatedContributes(
            target_module=ModuleId("gcp-support"),
            raw_merged=raw,
            provenance=ProvenanceGraph(entries={}),
        )

    def resolve_uri(self, raw_path: str) -> object:
        if callable(self._resolve_uri_fn):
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


class TestCredentialsAndOAuth(WorkspaceTestFixture):
    """Verify credential sandbox isolation, refresh_token preservation, scope union, dedup refresh, and loopback."""

    def _provision_vfs(self, mod_id: str) -> object:
        rules = build_standard_mount_rules(
            host_dir=HostPath(self.sandbox.host_dir),
            yscb_root=HostPath(self.sandbox.yscb_root),
            project_root=HostPath(self.sandbox.project_dir),
        )
        hub = VfsHub(UriMountTable(rules), readonly_policy=ReadonlyPolicy(), echo_guard=VfsEchoGuard())
        return hub.for_module(ModuleId(mod_id))

    def test_credential_isolation_and_client_secret_import_guards(self) -> None:
        gcp_vfs = self._provision_vfs("gcp-support")
        other_vfs = self._provision_vfs("other-mod")

        sample_secret = json.dumps({"installed": {"client_id": "cid-1", "client_secret": "csec-super-secret"}})
        save_client_secret_json(gcp_vfs, sample_secret)
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-secret-1",
            new_refresh_token="ref-secret-1",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("https://www.googleapis.com/auth/drive",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-1",
        )
        # Other module cannot read or write config.local://gcp-support/
        with self.assertRaises(YscbError) as read_ctx:
            other_vfs.read_text("config.local://gcp-support/credentials.json")
        self.assertEqual(read_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        with self.assertRaises(YscbError) as write_ctx:
            other_vfs.write_text("config.local://gcp-support/credentials.json", "{}")
        self.assertEqual(write_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)

        # Outside-workspace --client-secret yields clear interactive paste guidance
        ctx_out = _FakeTaskContext(
            gcp_vfs,
            GcpSupportConfig(),
            resolve_uri_fn=lambda _p: (_ for _ in ()).throw(YscbError(ErrorCode.ACCESS_DENIED, "outside")),
        )
        with self.assertRaises(YscbError) as ext_ctx:
            _import_client_secret_from_workspace(ctx_out, "/tmp/outside_client_secret.json", rm_source=False)
        self.assertEqual(ext_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertIn("yscb gcp auth login", ext_ctx.exception.detail.message)

        # Workspace-managed --client-secret with --rm-source imports and deletes source copy
        gcp_vfs.write_text("project://tmp_client_secret.json", sample_secret)
        ctx_ws = _FakeTaskContext(
            gcp_vfs,
            GcpSupportConfig(),
            resolve_uri_fn=lambda _p: gcp_vfs.bind_uri("project://tmp_client_secret.json"),
        )
        imported = _import_client_secret_from_workspace(ctx_ws, "project://tmp_client_secret.json", rm_source=True)
        self.assertEqual(imported.client_id, "cid-1")
        self.assertFalse(gcp_vfs.exists("project://tmp_client_secret.json"))

    def test_refresh_token_preservation_scope_union_dedup_and_invalid_grant(self) -> None:
        gcp_vfs = self._provision_vfs("gcp-support")
        delete_credentials(gcp_vfs)
        cfg = GcpSupportConfig(project_id="demo-proj")
        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-2", "client_secret": "csec-2"}}))
        # Reject initial save without refresh_token
        with self.assertRaises(YscbError) as no_ref_ctx:
            save_credentials_merging_refresh_token(
                gcp_vfs,
                access_token="acc-0",
                new_refresh_token=None,
                expires_at_ms=int(time.time() * 1000) + 3_600_000,
                granted_scopes=("scope.a",),
                token_uri="https://oauth2.googleapis.com/token",
                client_id="cid-2",
            )
        self.assertEqual(no_ref_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)

        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-old",
            new_refresh_token="ref-keep-me",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("scope.a",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-2",
        )
        # Missing scope fails closed with remediation
        ctx_missing = _FakeTaskContext(gcp_vfs, cfg, contributed_scopes=("scope.a", "scope.b"))
        with self.assertRaises(YscbError) as scope_ctx:
            ensure_access_grant_data(ctx_missing)
        self.assertEqual(scope_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertIn("scope.b", scope_ctx.exception.detail.message)

        # Two callers presenting same failed_access_token trigger only 1 /token refresh; refresh_token preserved
        token_calls = 0

        def _fake_refresh_opener(_req: urllib.request.Request, _timeout: float) -> _FakeHttpResponse:
            nonlocal token_calls
            token_calls += 1
            body = json.dumps({"access_token": "acc-new", "expires_in": 3600}).encode("utf-8")
            return _FakeHttpResponse(200, body)

        ctx_ok = _FakeTaskContext(gcp_vfs, cfg, contributed_scopes=("scope.a",))
        tok1, qp1, _, _ = ensure_access_grant_data(ctx_ok, failed_access_token="acc-old", opener=_fake_refresh_opener)
        tok2, qp2, _, _ = ensure_access_grant_data(ctx_ok, failed_access_token="acc-old", opener=_fake_refresh_opener)
        self.assertEqual((tok1, tok2, qp1, qp2), ("acc-new", "acc-new", "demo-proj", "demo-proj"))
        self.assertEqual(token_calls, 1)
        stored = load_credentials(gcp_vfs)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.refresh_token, "ref-keep-me")

        # HTTP 400 invalid_grant deletes credentials.json but keeps client_secret.json
        def _fake_invalid_grant(_req: urllib.request.Request, _timeout: float) -> _FakeHttpResponse:
            raise urllib.error.HTTPError(
                "https://oauth2.googleapis.com/token",
                400,
                "Bad Request",
                hdrs={},
                fp=io.BytesIO(b'{"error": "invalid_grant", "error_description": "Token expired"}'),
            )

        with self.assertRaises(YscbError) as ig_ctx:
            ensure_access_grant_data(ctx_ok, force_refresh=True, opener=_fake_invalid_grant)
        self.assertEqual(ig_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertFalse(gcp_vfs.exists(CREDENTIALS_URI))
        self.assertTrue(gcp_vfs.exists(CLIENT_SECRET_URI))

    def test_loopback_ignores_favicon_and_validates_state_and_incremental_login(self) -> None:
        gcp_vfs = self._provision_vfs("gcp-support")
        cfg = GcpSupportConfig()
        client = save_client_secret_json(
            gcp_vfs, json.dumps({"installed": {"client_id": "cid-3", "client_secret": "csec-3"}})
        )
        ctx = _FakeTaskContext(gcp_vfs, cfg)
        _, challenge = generate_pkce_pair()
        favicon_status: list[int] = []
        callback_csp: list[str] = []
        worker_threads: list[threading.Thread] = []

        def _drive_browser(auth_url: str, state: str) -> None:
            port_str = auth_url.split("127.0.0.1%3A", 1)[1].split("%2F", 1)[0]
            base = f"http://127.0.0.1:{port_str}"

            def _worker() -> None:
                with urllib.request.urlopen(f"{base}/favicon.ico", timeout=5) as r1:
                    favicon_status.append(int(r1.status))
                with urllib.request.urlopen(f"{base}/callback?code=auth-code-99&state={state}", timeout=5) as r2:
                    callback_csp.append(str(r2.headers.get("Content-Security-Policy") or ""))

            t = threading.Thread(target=_worker, daemon=True)
            worker_threads.append(t)
            t.start()

        code, redirect_uri = run_loopback_authorization(
            ctx,
            client,
            scopes=("scope.a", "scope.b"),
            code_challenge=challenge,
            timeout_sec=10.0,
            open_browser=False,
            on_listening=_drive_browser,
        )
        for t in worker_threads:
            t.join(timeout=5.0)
        self.assertEqual(code, "auth-code-99")
        self.assertIn("http://127.0.0.1:", redirect_uri)
        self.assertEqual(favicon_status, [204])
        self.assertEqual(callback_csp, ["default-src 'none'"])

        # Verify incremental scope union on --no-browser login and zero secrets in auth status
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-prev",
            new_refresh_token="ref-prev",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("scope.old",),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-3",
        )
        mod = GcpSupportModule(
            token_opener=lambda _r, _t: _FakeHttpResponse(
                200,
                json.dumps({"access_token": "acc-union", "expires_in": 3600}).encode("utf-8"),
            )
        )
        ctx_login = _FakeTaskContext(
            gcp_vfs,
            cfg,
            contributed_scopes=("scope.new",),
            tty_inputs=("manual-auth-code",),
        )
        tasks_by_id = {t.task_id.value: t for t in mod.to_yscb_module().tasks()}
        out_login = tasks_by_id["gcp-support.auth.login"].run(AuthLoginInput(no_browser=True), ctx_login)
        self.assertEqual(out_login.granted_scopes, ("scope.new", "scope.old"))
        status_out = tasks_by_id["gcp-support.auth.status"].run(None, ctx_login)
        status_json = json.dumps(
            {
                "client_configured": status_out.client_configured,
                "credentials_present": status_out.credentials_present,
                "granted_scopes": list(status_out.granted_scopes),
                "missing_scopes": list(status_out.missing_scopes),
                "text": status_out.render_text(),
            }
        )
        for secret_val in ("acc-union", "ref-prev", "csec-3"):
            self.assertNotIn(secret_val, status_json)
