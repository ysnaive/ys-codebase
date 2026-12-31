"""Unit and integration tests for gcp-support OAuth credentials, scope union, loopback, and sandbox isolation."""

from __future__ import annotations

import json
import math
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture

from gcp_support.config import (
    CLIENT_SECRET_URI,
    CREDENTIALS_URI,
    GcpSupportConfig,
)
from gcp_support.credential_store import (
    delete_credentials,
    load_credentials,
    save_client_secret_json,
    save_credentials_merging_refresh_token,
)
from gcp_support.oauth_loopback import (
    generate_pkce_pair,
    revoke_remote_token_best_effort,
    run_loopback_authorization,
)
from gcp_support.token_manager import ensure_access_grant_data
from module_entry import (
    AuthLoginInput,
    GcpSupportModule,
    _extract_code_from_manual_input,
    _import_client_secret_from_workspace,
)
from tests._test_helpers import (
    FakeTaskContext,
    StreamHttpResponse,
    make_tracking_http_error,
    provision_sandbox_vfs,
)


def _extract_redirect_base(auth_url: str) -> str:
    """Extract http://127.0.0.1:<port> from an authorization URL via urlsplit/parse_qs."""
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)
    redirect_uri = qs["redirect_uri"][0]
    parts = urllib.parse.urlsplit(redirect_uri)
    return f"{parts.scheme}://{parts.netloc}"


class TestCredentialsAndOAuth(WorkspaceTestFixture):
    """Verify credential sandbox isolation, refresh_token preservation, scope union, dedup refresh, and loopback."""

    def _provision_vfs(self, mod_id: str) -> object:
        return provision_sandbox_vfs(self.sandbox, mod_id)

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
        ctx_out = FakeTaskContext(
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
        ctx_ws = FakeTaskContext(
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
        ctx_missing = FakeTaskContext(gcp_vfs, cfg, contributed_scopes=("scope.a", "scope.b"))
        with self.assertRaises(YscbError) as scope_ctx:
            ensure_access_grant_data(ctx_missing)
        self.assertEqual(scope_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertIn("scope.b", scope_ctx.exception.detail.message)

        # Two callers presenting same failed_access_token trigger only 1 /token refresh; refresh_token preserved
        token_calls = 0

        def _fake_refresh_opener(_req: urllib.request.Request, _timeout: float) -> StreamHttpResponse:
            nonlocal token_calls
            token_calls += 1
            body = json.dumps({"access_token": "acc-new", "expires_in": 3600}).encode("utf-8")
            return StreamHttpResponse(200, body)

        ctx_ok = FakeTaskContext(gcp_vfs, cfg, contributed_scopes=("scope.a",))
        tok1, qp1, _, _ = ensure_access_grant_data(ctx_ok, failed_access_token="acc-old", opener=_fake_refresh_opener)
        tok2, qp2, _, _ = ensure_access_grant_data(ctx_ok, failed_access_token="acc-old", opener=_fake_refresh_opener)
        self.assertEqual((tok1, tok2, qp1, qp2), ("acc-new", "acc-new", "demo-proj", "demo-proj"))
        self.assertEqual(token_calls, 1)
        stored = load_credentials(gcp_vfs)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.refresh_token, "ref-keep-me")

        # HTTP 400 invalid_grant deletes credentials.json, keeps client_secret.json, and closes HTTPError stream
        tracked_fps = []

        def _fake_invalid_grant(_req: urllib.request.Request, _timeout: float) -> StreamHttpResponse:
            err, fp = make_tracking_http_error(
                "https://oauth2.googleapis.com/token",
                400,
                "Bad Request",
                b'{"error": "invalid_grant", "error_description": "Token expired"}',
            )
            tracked_fps.append(fp)
            raise err

        with self.assertRaises(YscbError) as ig_ctx:
            ensure_access_grant_data(ctx_ok, force_refresh=True, opener=_fake_invalid_grant)
        self.assertEqual(ig_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertFalse(gcp_vfs.exists(CREDENTIALS_URI))
        self.assertTrue(gcp_vfs.exists(CLIENT_SECRET_URI))
        self.assertEqual(len(tracked_fps), 1)
        self.assertTrue(tracked_fps[0].closed)
        self.assertGreaterEqual(tracked_fps[0].close_calls, 1)

    def test_loopback_ignores_favicon_and_validates_state_and_incremental_login(self) -> None:
        gcp_vfs = self._provision_vfs("gcp-support")
        cfg = GcpSupportConfig()
        client = save_client_secret_json(
            gcp_vfs, json.dumps({"installed": {"client_id": "cid-3", "client_secret": "csec-3"}})
        )
        ctx = FakeTaskContext(gcp_vfs, cfg)
        _, challenge = generate_pkce_pair()
        favicon_status: list[int] = []
        callback_csp: list[str] = []
        worker_threads: list[threading.Thread] = []
        worker_errors: list[BaseException] = []

        def _drive_browser(auth_url: str, state: str) -> None:
            base = _extract_redirect_base(auth_url)

            def _worker() -> None:
                try:
                    with urllib.request.urlopen(f"{base}/favicon.ico", timeout=5) as r1:
                        favicon_status.append(int(r1.status))
                    with urllib.request.urlopen(f"{base}/callback?code=auth-code-99&state={state}", timeout=5) as r2:
                        callback_csp.append(str(r2.headers.get("Content-Security-Policy") or ""))
                except BaseException as exc:
                    worker_errors.append(exc)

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
        self.assertEqual(worker_errors, [])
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
            token_opener=lambda _r, _t: StreamHttpResponse(
                200,
                json.dumps({"access_token": "acc-union", "expires_in": 3600}).encode("utf-8"),
            )
        )
        ctx_login = FakeTaskContext(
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

    def test_loopback_csrf_state_rejection_oauth_error_timeout_cancel_and_idle_socket(self) -> None:
        gcp_vfs = self._provision_vfs("gcp-support")
        cfg = GcpSupportConfig()
        client = save_client_secret_json(
            gcp_vfs, json.dumps({"installed": {"client_id": "cid-4", "client_secret": "csec-4"}})
        )
        _, challenge = generate_pkce_pair()

        # 1. CSRF mismatched state returns HTTP 400 and raises ACCESS_DENIED
        csrf_statuses: list[int] = []
        worker_errors: list[BaseException] = []
        threads: list[threading.Thread] = []

        def _send_bad_state(auth_url: str, _state: str) -> None:
            base = _extract_redirect_base(auth_url)

            def _worker() -> None:
                try:
                    urllib.request.urlopen(f"{base}/callback?code=stolen&state=wrong-state", timeout=5)
                except urllib.error.HTTPError as err:
                    try:
                        csrf_statuses.append(int(err.code))
                    finally:
                        err.close()
                except BaseException as exc:
                    worker_errors.append(exc)

            t = threading.Thread(target=_worker, daemon=True)
            threads.append(t)
            t.start()

        with self.assertRaises(YscbError) as csrf_err:
            run_loopback_authorization(
                FakeTaskContext(gcp_vfs, cfg),
                client,
                scopes=("scope.a",),
                code_challenge=challenge,
                timeout_sec=5.0,
                open_browser=False,
                on_listening=_send_bad_state,
            )
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(worker_errors, [])
        self.assertEqual(csrf_statuses, [400])
        self.assertEqual(csrf_err.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertIn("state mismatch", csrf_err.exception.detail.message)

        # 2. OAuth error=access_denied with valid state returns HTTP 400 and raises ACCESS_DENIED
        denied_statuses: list[int] = []
        threads.clear()

        def _send_access_denied(auth_url: str, state: str) -> None:
            base = _extract_redirect_base(auth_url)

            def _worker() -> None:
                try:
                    urllib.request.urlopen(f"{base}/callback?error=access_denied&state={state}", timeout=5)
                except urllib.error.HTTPError as err:
                    try:
                        denied_statuses.append(int(err.code))
                    finally:
                        err.close()
                except BaseException as exc:
                    worker_errors.append(exc)

            t = threading.Thread(target=_worker, daemon=True)
            threads.append(t)
            t.start()

        with self.assertRaises(YscbError) as denied_err:
            run_loopback_authorization(
                FakeTaskContext(gcp_vfs, cfg),
                client,
                scopes=("scope.a",),
                code_challenge=challenge,
                timeout_sec=5.0,
                open_browser=False,
                on_listening=_send_access_denied,
            )
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(worker_errors, [])
        self.assertEqual(denied_statuses, [400])
        self.assertEqual(denied_err.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertIn("access_denied", denied_err.exception.detail.message)

        # 3. TASK_TIMEOUT when no callback arrives
        with self.assertRaises(YscbError) as timeout_err:
            run_loopback_authorization(
                FakeTaskContext(gcp_vfs, cfg),
                client,
                scopes=("scope.a",),
                code_challenge=challenge,
                timeout_sec=0.12,
                open_browser=False,
                on_listening=lambda _u, _s: None,
            )
        self.assertEqual(timeout_err.exception.detail.code, ErrorCode.TASK_TIMEOUT)

        # 4. CancellationToken aborts loopback promptly
        ctx_cancel = FakeTaskContext(gcp_vfs, cfg)
        threads.clear()

        def _trigger_cancel(_url: str, _state: str) -> None:
            def _worker() -> None:
                ctx_cancel.cancel_token.cancel()

            t = threading.Thread(target=_worker, daemon=True)
            threads.append(t)
            t.start()

        with self.assertRaises(YscbError) as cancel_err:
            run_loopback_authorization(
                ctx_cancel,
                client,
                scopes=("scope.a",),
                code_challenge=challenge,
                timeout_sec=10.0,
                open_browser=False,
                on_listening=_trigger_cancel,
            )
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(cancel_err.exception.detail.code, ErrorCode.TASK_CANCELLED)

        # 5. Idle browser preconnect socket times out via _CallbackHandler.timeout without hanging past timeout_sec
        threads.clear()
        idle_connected = threading.Event()
        release_idle = threading.Event()

        def _open_idle_socket(auth_url: str, _state: str) -> None:
            port = urllib.parse.urlsplit(_extract_redirect_base(auth_url)).port
            assert port is not None

            def _worker() -> None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                        idle_connected.set()
                        release_idle.wait(timeout=5.0)
                        _ = sock
                except BaseException as exc:
                    worker_errors.append(exc)

            t = threading.Thread(target=_worker, daemon=True)
            threads.append(t)
            t.start()

        try:
            with self.assertRaises(YscbError) as idle_timeout_err:
                run_loopback_authorization(
                    FakeTaskContext(gcp_vfs, cfg),
                    client,
                    scopes=("scope.a",),
                    code_challenge=challenge,
                    timeout_sec=0.25,
                    open_browser=False,
                    on_listening=_open_idle_socket,
                )
            self.assertEqual(idle_timeout_err.exception.detail.code, ErrorCode.TASK_TIMEOUT)
            self.assertTrue(idle_connected.is_set())
        finally:
            release_idle.set()
            for t in threads:
                t.join(timeout=5.0)
        self.assertEqual(worker_errors, [])

    def test_config_validation_corrupt_credentials_scope_downgrade_and_manual_paste(self) -> None:
        # 1. GcpSupportConfig rejects NaN, inf, -inf, bool, and out-of-range http_timeout_sec
        for bad_val in (math.nan, math.inf, -math.inf, 0.5, 601.0, True):
            with self.assertRaises(YscbError) as cfg_err:
                GcpSupportConfig(http_timeout_sec=bad_val)  # type: ignore[arg-type]
            self.assertEqual(cfg_err.exception.detail.code, ErrorCode.CONFIG_INVALID)

        # 2. Corrupt credentials.json raises STORAGE_CORRUPT and is not swallowed when refresh_token is omitted
        gcp_vfs = self._provision_vfs("gcp-support")
        gcp_vfs.write_text(CREDENTIALS_URI, "{corrupt-json")
        with self.assertRaises(YscbError) as corrupt_load:
            load_credentials(gcp_vfs)
        self.assertEqual(corrupt_load.exception.detail.code, ErrorCode.STORAGE_CORRUPT)
        with self.assertRaises(YscbError) as corrupt_merge:
            save_credentials_merging_refresh_token(
                gcp_vfs,
                access_token="acc-x",
                new_refresh_token=None,
                expires_at_ms=int(time.time() * 1000) + 3_600_000,
                granted_scopes=("scope.a",),
                token_uri="https://oauth2.googleapis.com/token",
                client_id="cid-c",
            )
        self.assertEqual(corrupt_merge.exception.detail.code, ErrorCode.STORAGE_CORRUPT)
        delete_credentials(gcp_vfs)

        # 3. Granular scope downgrade honored on both auth login and token refresh
        cfg = GcpSupportConfig(project_id="proj-scope")
        save_client_secret_json(gcp_vfs, json.dumps({"installed": {"client_id": "cid-5", "client_secret": "csec-5"}}))
        save_credentials_merging_refresh_token(
            gcp_vfs,
            access_token="acc-initial",
            new_refresh_token="ref-5",
            expires_at_ms=int(time.time() * 1000) + 3_600_000,
            granted_scopes=("scope.a", "scope.b"),
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid-5",
        )
        ctx_ref = FakeTaskContext(gcp_vfs, cfg, contributed_scopes=("scope.a",))
        _, _, _, refreshed_scopes = ensure_access_grant_data(
            ctx_ref,
            force_refresh=True,
            opener=lambda _r, _t: StreamHttpResponse(
                200,
                json.dumps({"access_token": "acc-downgraded", "expires_in": 3600, "scope": "scope.a"}).encode("utf-8"),
            ),
        )
        self.assertEqual(refreshed_scopes, ("scope.a",))
        loaded = load_credentials(gcp_vfs)
        assert loaded is not None
        self.assertEqual(loaded.granted_scopes, ("scope.a",))

        # 4. Manual --no-browser paste validation and random CSRF state
        self.assertEqual(
            _extract_code_from_manual_input("http://127.0.0.1:1/callback?code=ok-1&state=s123", expected_state="s123"),
            "ok-1",
        )
        for bad_paste in (
            "",
            "   ",
            "http://127.0.0.1:1/callback?code=ok-1&state=wrong",
            "http://127.0.0.1:1/callback?code=ok-1",
            "http://127.0.0.1:1/callback?error=access_denied&state=s123",
            "http://127.0.0.1:1/callback?state=s123",
        ):
            with self.assertRaises(YscbError) as paste_err:
                _extract_code_from_manual_input(bad_paste, expected_state="s123")
            self.assertEqual(paste_err.exception.detail.code, ErrorCode.ACCESS_DENIED)

        mod = GcpSupportModule(
            token_opener=lambda _r, _t: StreamHttpResponse(
                200,
                json.dumps({"access_token": "acc-manual-2", "expires_in": 3600, "scope": "scope.a"}).encode("utf-8"),
            )
        )
        tasks_by_id = {t.task_id.value: t for t in mod.to_yscb_module().tasks()}
        ctx_manual_bad = FakeTaskContext(
            gcp_vfs,
            cfg,
            contributed_scopes=("scope.a",),
            tty_inputs=("http://127.0.0.1:1/callback?code=c1&state=manual",),
        )
        with self.assertRaises(YscbError) as manual_csrf:
            tasks_by_id["gcp-support.auth.login"].run(AuthLoginInput(no_browser=True), ctx_manual_bad)
        self.assertEqual(manual_csrf.exception.detail.code, ErrorCode.ACCESS_DENIED)
        printed = "\n".join(ctx_manual_bad.tty_outputs)
        self.assertNotIn("state=manual&", printed)

        # 5. revoke_remote_token_best_effort survives TimeoutError and OSError without raising
        self.assertFalse(
            revoke_remote_token_best_effort(
                "ref-5",
                opener=lambda _r, _t: (_ for _ in ()).throw(TimeoutError("read timed out")),
            )
        )
        self.assertFalse(
            revoke_remote_token_best_effort(
                "ref-5",
                opener=lambda _r, _t: (_ for _ in ()).throw(OSError("socket reset")),
            )
        )
