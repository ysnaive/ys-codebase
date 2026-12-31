"""L1 OAuth 2.0 User S256 PKCE single-thread Loopback HTTP server and token exchange."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import ssl
import sys
import time
from typing import Callable, Final, Mapping, Optional, Protocol
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from .config import GOOGLE_REVOKE_URL, LOOPBACK_TIMEOUT_SEC
from .credential_store import OAuthClientConfig

_STATIC_OK_HTML: Final[bytes] = (
    b"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Authorized</title></head>"
    b"<body><h2>YS-Codebase Google Authorization Received</h2>"
    b"<p>You may now close this browser tab and return to the terminal.</p></body></html>"
)
_STATIC_ERR_HTML: Final[bytes] = (
    b"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Authorization Error</title></head>"
    b"<body><h2>YS-Codebase Authorization Failed</h2>"
    b"<p>Please return to the terminal for details.</p></body></html>"
)


class _TokenRespLike(Protocol):
    status: int

    def read(self, amt: Optional[int] = None) -> bytes: ...

    def __enter__(self) -> _TokenRespLike: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None: ...


TokenHttpOpener = Callable[[urllib.request.Request, float], _TokenRespLike]


def default_token_opener(req: urllib.request.Request, timeout_sec: float) -> _TokenRespLike:
    """Default HTTPS opener for Google OAuth token/revoke endpoints."""
    ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout_sec, context=ctx)


@dataclass(frozen=True, slots=True)
class TokenExchangeResult:
    """Normalized OAuth 2.0 token response."""

    access_token: str
    refresh_token: Optional[str]
    expires_at_ms: int
    granted_scopes: tuple[str, ...]


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 (code_verifier, S256 code_challenge) pair."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorization_url(
    client: OAuthClientConfig,
    *,
    redirect_uri: str,
    scopes: tuple[str, ...],
    state: str,
    code_challenge: str,
) -> str:
    """Build Google OAuth 2.0 authorization URL with offline consent and incremental scopes."""
    query = urllib.parse.urlencode(
        {
            "client_id": client.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(sorted({s.strip() for s in scopes if s.strip()})),
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{client.auth_uri}?{query}"


class _LoopbackState:
    """Single-thread mutable callback receiver closed over by handler."""

    def __init__(self, expected_state: str) -> None:
        self.expected_state = expected_state
        self.done = False
        self.code: Optional[str] = None
        self.error: Optional[str] = None


def run_loopback_authorization(
    ctx: TaskContext,
    client: OAuthClientConfig,
    *,
    scopes: tuple[str, ...],
    code_challenge: str,
    timeout_sec: float = LOOPBACK_TIMEOUT_SEC,
    open_browser: bool = True,
    on_listening: Optional[Callable[[str, str], None]] = None,
) -> tuple[str, str]:
    """Run single-thread 127.0.0.1 ephemeral Loopback HTTPServer; return (auth_code, redirect_uri)."""
    expected_state = secrets.token_urlsafe(32)
    recv = _LoopbackState(expected_state)
    deadline = time.monotonic() + timeout_sec

    class _CallbackHandler(BaseHTTPRequestHandler):
        timeout = min(1.0, max(0.05, timeout_sec))

        def setup(self) -> None:
            remaining = deadline - time.monotonic()
            self.timeout = min(1.0, max(0.05, remaining))
            super().setup()

        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

        def _send_static(self, status_code: int, body: bytes) -> None:
            self.send_response(status_code)
            self.send_header("Connection", "close")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            if body:
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if parsed.path != "/callback" or ("code" not in qs and "error" not in qs):
                self._send_static(204, b"")
                return
            got_state = (qs.get("state") or [""])[0]
            if not secrets.compare_digest(got_state, recv.expected_state):
                recv.error = "OAuth state mismatch (CSRF check failed)."
                recv.done = True
                self._send_static(400, _STATIC_ERR_HTML)
                return
            if "error" in qs:
                recv.error = f"Google OAuth authorization denied: {(qs.get('error') or ['unknown'])[0]}"
                recv.done = True
                self._send_static(400, _STATIC_ERR_HTML)
                return
            recv.code = (qs.get("code") or [""])[0]
            recv.done = True
            self._send_static(200, _STATIC_OK_HTML)

    server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    try:
        port = int(server.server_address[1])
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        auth_url = build_authorization_url(
            client,
            redirect_uri=redirect_uri,
            scopes=scopes,
            state=expected_state,
            code_challenge=code_challenge,
        )
        if on_listening is not None:
            on_listening(auth_url, expected_state)
        elif open_browser:
            env = ctx.caller_env
            is_headless = (
                sys.platform != "win32"
                and sys.platform != "darwin"
                and not env.get("DISPLAY")
                and not env.get("WAYLAND_DISPLAY")
            ) or bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY") or env.get("REMOTE_CONTAINERS"))
            if is_headless:
                ctx.tty_write(
                    "Headless/remote environment detected; if browser launch fails, cancel (Ctrl+C) and re-run with "
                    "'python yscb.py gcp auth login --no-browser'.\n"
                )
            ctx.tty_write(f"Opening browser for Google OAuth authorization...\nIf it does not open, visit:\n{auth_url}\n")
            webbrowser.open(auth_url)

        deadline = time.monotonic() + timeout_sec
        while not recv.done:
            ctx.cancel_token.raise_if_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise YscbError(
                    ErrorCode.TASK_TIMEOUT,
                    "Timed out waiting for Google OAuth callback. Re-run with '--no-browser' in headless environments.",
                )
            server.timeout = min(0.25, remaining)
            server.handle_request()
    finally:
        server.server_close()

    if recv.error:
        raise YscbError(ErrorCode.ACCESS_DENIED, recv.error)
    if not recv.code:
        raise YscbError(ErrorCode.ACCESS_DENIED, "Google OAuth callback did not include an authorization code.")
    return recv.code, redirect_uri


def _post_form_token(
    token_uri: str,
    form_fields: Mapping[str, str],
    *,
    timeout_sec: float,
    opener: TokenHttpOpener,
) -> tuple[int, dict[str, object]]:
    body = urllib.parse.urlencode(form_fields).encode("utf-8")
    req = urllib.request.Request(
        token_uri,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with opener(req, timeout_sec) as resp:
            raw = resp.read()
            status = int(resp.status)
    except urllib.error.HTTPError as exc:
        try:
            status = int(exc.code)
            try:
                raw = exc.read()
            except OSError:
                raw = b""
        finally:
            exc.close()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        raise YscbError(ErrorCode.TRANSPORT_LOST, f"Failed to reach Google OAuth endpoint: {reason}") from exc

    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _parse_token_result(
    status: int,
    payload: Mapping[str, object],
    *,
    fallback_scopes: tuple[str, ...],
) -> TokenExchangeResult:
    if status != 200:
        err_code = str(payload.get("error") or f"http_{status}")
        err_desc = str(payload.get("error_description") or "")
        if status == 400 and err_code == "invalid_grant":
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "invalid_grant: Google refresh token expired or revoked (GCP OAuth Testing apps expire tokens after 7 days). "
                "Please re-authenticate with 'yscb gcp auth login'.",
            )
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Google OAuth token exchange failed ({status} {err_code}): {err_desc}")
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise YscbError(ErrorCode.ACCESS_DENIED, "Google OAuth token response omitted access_token.")
    expires_raw = payload.get("expires_in", 3600)
    expires_sec = int(expires_raw) if isinstance(expires_raw, (int, float)) and not isinstance(expires_raw, bool) else 3600
    expires_at_ms = int(time.time() * 1000) + max(60, expires_sec) * 1000
    raw_refresh = payload.get("refresh_token")
    refresh_token = raw_refresh.strip() if isinstance(raw_refresh, str) and raw_refresh.strip() else None
    raw_scope = payload.get("scope")
    if isinstance(raw_scope, str) and raw_scope.strip():
        scopes = tuple(sorted({s for s in raw_scope.split() if s}))
    else:
        scopes = tuple(sorted({s for s in fallback_scopes if s}))
    return TokenExchangeResult(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at_ms=expires_at_ms,
        granted_scopes=scopes,
    )


def exchange_authorization_code(
    client: OAuthClientConfig,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    requested_scopes: tuple[str, ...],
    timeout_sec: float = 30.0,
    opener: TokenHttpOpener = default_token_opener,
) -> TokenExchangeResult:
    """Exchange authorization code + PKCE verifier for OAuth tokens."""
    status, payload = _post_form_token(
        client.token_uri,
        {
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        timeout_sec=timeout_sec,
        opener=opener,
    )
    return _parse_token_result(status, payload, fallback_scopes=requested_scopes)


def refresh_access_token(
    client: OAuthClientConfig,
    *,
    refresh_token: str,
    existing_scopes: tuple[str, ...],
    timeout_sec: float = 30.0,
    opener: TokenHttpOpener = default_token_opener,
) -> TokenExchangeResult:
    """Refresh OAuth access token using persisted refresh_token."""
    status, payload = _post_form_token(
        client.token_uri,
        {
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout_sec=timeout_sec,
        opener=opener,
    )
    return _parse_token_result(status, payload, fallback_scopes=existing_scopes)


def revoke_remote_token_best_effort(
    token: str,
    *,
    timeout_sec: float = 15.0,
    opener: TokenHttpOpener = default_token_opener,
) -> bool:
    """Best-effort call to Google OAuth token revocation endpoint; never raises on network failure."""
    try:
        status, _ = _post_form_token(
            GOOGLE_REVOKE_URL,
            {"token": token},
            timeout_sec=timeout_sec,
            opener=opener,
        )
        return status == 200
    except YscbError:
        return False
