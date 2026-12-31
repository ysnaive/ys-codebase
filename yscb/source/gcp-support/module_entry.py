"""L4 declarative module entrypoint for gcp-support 2.0."""

from __future__ import annotations

from dataclasses import dataclass
import json
import secrets
import time
from typing import Annotated, Optional
import urllib.parse

from core.surface.sdk import (
    ConcurrencyMode,
    DispatchMode,
    ErrorCode,
    ExitCodeProvider,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    HumanRenderable,
    Module,
    Option,
    SecurityTier,
    TaskContext,
    TaskGroup,
    YscbError,
    task,
)

from gcp_support.config import (
    GCP_EXTENSION_POINTS,
    GcpSupportConfig,
)
from gcp_support.credential_store import (
    OAuthClientConfig,
    delete_credentials,
    load_client_config,
    load_credentials,
    save_client_secret_json,
    save_credentials_merging_refresh_token,
)
from gcp_support.oauth_loopback import (
    TokenHttpOpener,
    build_authorization_url,
    default_token_opener,
    exchange_authorization_code,
    generate_pkce_pair,
    revoke_remote_token_best_effort,
    run_loopback_authorization,
)
from gcp_support.token_manager import (
    compute_required_scopes,
    ensure_access_grant_data,
)
from sdk import (
    EnsureTokenInput,
    GcpAccessGrant,
    GcpOperationResult,
    GcpPollOperationRequest,
    GcpRestRequest,
    GcpRestResponse,
    GcpTransport,
    HttpOpener,
    _default_urlopen,
)


@dataclass(frozen=True, slots=True)
class AuthLoginInput:
    """CLI input for 'yscb gcp auth login'."""

    client_secret: Annotated[Optional[str], Option(summary="Workspace-managed path/URI to OAuth client_secret.json")] = None
    rm_source: Annotated[bool, Option(summary="Delete workspace source file after secure import")] = False
    no_browser: Annotated[bool, Option(summary="Use manual copy/paste authorization flow without launching a browser")] = False


@dataclass(frozen=True, slots=True)
class AuthLoginOutput(HumanRenderable, ExitCodeProvider):
    """Structured output for 'yscb gcp auth login' (never exposes secret values)."""

    authenticated: bool
    granted_scopes: tuple[str, ...]
    expires_at_ms: int
    effective_quota_project_id: str

    def exit_code(self) -> int:
        return 0 if self.authenticated else 1

    def render_text(self) -> str:
        return (
            f"Google OAuth login succeeded.\n"
            f"  Granted scopes ({len(self.granted_scopes)}): {', '.join(self.granted_scopes) or '(none)'}\n"
            f"  Quota project : {self.effective_quota_project_id or '(unset)'}"
        )


@dataclass(frozen=True, slots=True)
class AuthStatusOutput(HumanRenderable, ExitCodeProvider):
    """Read-only status summary for 'yscb gcp auth status' (zero secret plaintext)."""

    client_configured: bool
    credentials_present: bool
    token_valid: bool
    expires_at_ms: int
    granted_scopes: tuple[str, ...]
    required_scopes: tuple[str, ...]
    missing_scopes: tuple[str, ...]
    effective_quota_project_id: str

    def exit_code(self) -> int:
        return 0 if (self.client_configured and self.credentials_present and not self.missing_scopes) else 1

    def render_text(self) -> str:
        state = "READY" if self.exit_code() == 0 else "ACTION_REQUIRED"
        lines = [
            f"[gcp-support auth] status={state}",
            f"  client_configured : {self.client_configured}",
            f"  credentials       : {'present' if self.credentials_present else 'missing'} (fresh={self.token_valid})",
            f"  quota_project     : {self.effective_quota_project_id or '(unset)'}",
            f"  granted_scopes    : {', '.join(self.granted_scopes) or '(none)'}",
            f"  required_scopes   : {', '.join(self.required_scopes) or '(none)'}",
        ]
        if self.missing_scopes:
            lines.append(f"  missing_scopes    : {', '.join(self.missing_scopes)} -> run 'python yscb.py gcp auth login'")
        if not self.client_configured:
            lines.append(
                "  next_step         : Download an OAuth Desktop App client_secret.json from Google Cloud Console "
                "(APIs & Services -> Credentials), then run 'python yscb.py gcp auth login' "
                "(or pass '--client-secret <path> --rm-source')."
            )
        elif not self.credentials_present:
            lines.append(
                "  next_step         : Run 'python yscb.py gcp auth login' "
                "(pass '--no-browser' in SSH, container, or headless environments)."
            )
        elif not self.missing_scopes and not self.token_valid:
            lines.append(
                "  note              : Access token expired locally; it will auto-refresh transparently using refresh_token on the next API call."
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class AuthRevokeOutput(HumanRenderable, ExitCodeProvider):
    """Structured output for 'yscb gcp auth revoke'."""

    remote_revoked: bool
    local_removed: bool

    def exit_code(self) -> int:
        return 0

    def render_text(self) -> str:
        return f"Google OAuth credentials revoked (remote={self.remote_revoked}, local_removed={self.local_removed})."


def _read_pasted_client_secret_json(ctx: TaskContext) -> str:
    """Read single-line or multi-line OAuth client_secret JSON interactively from controlled TTY."""
    ctx.tty_write(
        "OAuth Desktop client credentials are not configured yet.\n"
        "Paste your downloaded Google OAuth client_secret JSON (single or multi-line), "
        "or enter 'id' to input client_id and client_secret manually:\n"
    )
    first = ctx.tty_read_line("> ").strip()
    if first.lower() == "id":
        cid = ctx.tty_read_line("OAuth Client ID: ").strip()
        csec = ctx.tty_read_secret("OAuth Client Secret: ").strip()
        if not cid or not csec:
            raise YscbError(ErrorCode.CONFIG_INVALID, "Both OAuth Client ID and Client Secret are required.")
        return json.dumps({"installed": {"client_id": cid, "client_secret": csec}})
    if not first:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Empty OAuth client_secret input.")
    lines = [first]
    while True:
        candidate = "\n".join(lines)
        try:
            json.loads(candidate)
            return candidate
        except ValueError:
            if candidate.count("{") > 0 and candidate.count("}") >= candidate.count("{"):
                return candidate
            nxt = ctx.tty_read_line("")
            if not nxt and len(lines) > 1:
                return candidate
            lines.append(nxt)


def _import_client_secret_from_workspace(ctx: TaskContext, raw_path: str, *, rm_source: bool) -> OAuthClientConfig:
    """Import OAuth client_secret JSON from a workspace-managed path into config.local://@/."""
    try:
        src_uri = ctx.resolve_uri(raw_path)
    except YscbError as exc:
        if exc.detail.code in (ErrorCode.URI_UNDEFINED, ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Sandbox prevents reading files outside workspace mounts. "
                "Run 'yscb gcp auth login' directly and paste the JSON content when prompted, "
                "or copy the file into the workspace and pass '--client-secret <path> --rm-source'.",
            ) from exc
        raise
    if not ctx.vfs.exists(src_uri):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"OAuth client_secret file not found: {src_uri}")
    raw_text = ctx.vfs.read_text(src_uri)
    client_cfg = save_client_secret_json(ctx.vfs, raw_text)
    if rm_source and src_uri.scheme == "project":
        ctx.vfs.delete(src_uri)
    return client_cfg


def _extract_code_from_manual_input(raw_value: str, *, expected_state: Optional[str] = None) -> str:
    """Parse authorization code from a pasted redirect URL, query string, or bare code; enforce error/state checks."""
    clean = raw_value.strip()
    if not clean:
        raise YscbError(ErrorCode.ACCESS_DENIED, "Authorization code cannot be empty.")
    is_url = clean.startswith(("http://", "https://"))
    has_query_tokens = clean.startswith("?") or any(tok in clean for tok in ("code=", "error=", "state="))
    if is_url or has_query_tokens:
        query_str = urllib.parse.urlsplit(clean).query if is_url else clean.lstrip("?")
        qs = urllib.parse.parse_qs(query_str, keep_blank_values=True)
        if "error" in qs:
            err_val = (qs.get("error") or ["unknown"])[0].strip() or "unknown"
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Google OAuth authorization denied: {err_val}")
        if expected_state is not None:
            got_state = (qs.get("state") or [""])[0]
            if not got_state or not secrets.compare_digest(got_state, expected_state):
                raise YscbError(ErrorCode.ACCESS_DENIED, "OAuth state mismatch (CSRF check failed).")
        codes = qs.get("code")
        if not codes or not codes[0].strip():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Redirect input did not include an authorization code.")
        return codes[0].strip()
    return clean


class GcpAuthGroup(TaskGroup["GcpSupportModule"]):
    """OAuth 2.0 User credential lifecycle commands ('yscb gcp auth ...')."""

    @task(
        cli=("auth", "login"),
        name="gcp-support.auth.login",
        summary="Authenticate with Google OAuth 2.0 User PKCE and store credentials under config.local://",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.COLD_ONLY,
        interactive_tty=True,
        lock="gcp:auth",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def login(self, req: AuthLoginInput, ctx: TaskContext) -> AuthLoginOutput:
        """Interactive OAuth 2.0 login with incremental scope union and refresh_token preservation."""
        cfg = ctx.load_config(GcpSupportConfig)
        client: Optional[OAuthClientConfig]
        if req.client_secret:
            client = _import_client_secret_from_workspace(ctx, req.client_secret, rm_source=req.rm_source)
        else:
            client = load_client_config(ctx.vfs, cfg)
            if client is None:
                pasted = _read_pasted_client_secret_json(ctx)
                client = save_client_secret_json(ctx.vfs, pasted)

        existing = None
        try:
            existing = load_credentials(ctx.vfs)
        except YscbError as exc:
            if exc.detail.code != ErrorCode.STORAGE_CORRUPT:
                raise
            existing = None

        required = compute_required_scopes(ctx)
        existing_scopes = existing.granted_scopes if existing is not None else ()
        requested_scopes = tuple(sorted(set(existing_scopes) | set(required)))
        if not requested_scopes:
            requested_scopes = ("openid",)

        verifier, challenge = generate_pkce_pair()
        if req.no_browser:
            redirect_uri = "http://127.0.0.1:1/callback"
            expected_state = secrets.token_urlsafe(32)
            auth_url = build_authorization_url(
                client,
                redirect_uri=redirect_uri,
                scopes=requested_scopes,
                state=expected_state,
                code_challenge=challenge,
            )
            ctx.tty_write(
                f"Open the following URL in a browser and authorize:\n{auth_url}\n\n"
                "Note: After granting consent, the browser will redirect to http://127.0.0.1:1/callback "
                "and show a connection error page — this is EXPECTED.\n"
                "Copy the full URL from your browser address bar (or the 'code=...' query parameter) and paste it below.\n"
            )
            raw_code = ctx.tty_read_line("Paste the authorization code (or full redirect URL): ")
            code = _extract_code_from_manual_input(raw_code, expected_state=expected_state)
        else:
            code, redirect_uri = run_loopback_authorization(
                ctx,
                client,
                scopes=requested_scopes,
                code_challenge=challenge,
            )

        exchanged = exchange_authorization_code(
            client,
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=verifier,
            requested_scopes=requested_scopes,
            timeout_sec=cfg.http_timeout_sec,
            opener=self.module._token_opener,
        )
        saved = save_credentials_merging_refresh_token(
            ctx.vfs,
            access_token=exchanged.access_token,
            new_refresh_token=exchanged.refresh_token,
            expires_at_ms=exchanged.expires_at_ms,
            granted_scopes=exchanged.granted_scopes or existing_scopes,
            token_uri=client.token_uri,
            client_id=client.client_id,
        )
        return AuthLoginOutput(
            authenticated=True,
            granted_scopes=saved.granted_scopes,
            expires_at_ms=saved.expires_at_ms,
            effective_quota_project_id=cfg.effective_quota_project_id(),
        )

    @task(
        cli=("auth", "status"),
        name="gcp-support.auth.status",
        summary="Inspect OAuth credential readiness, granted/missing scopes, and quota project (zero secrets)",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def status(self, ctx: TaskContext) -> AuthStatusOutput:
        """Read-only lock-free credential and scope diagnostic."""
        cfg = ctx.load_config(GcpSupportConfig)
        client_ok = load_client_config(ctx.vfs, cfg) is not None
        required = compute_required_scopes(ctx)
        creds = None
        try:
            creds = load_credentials(ctx.vfs)
        except YscbError:
            creds = None
        if creds is None:
            return AuthStatusOutput(
                client_configured=client_ok,
                credentials_present=False,
                token_valid=False,
                expires_at_ms=0,
                granted_scopes=(),
                required_scopes=required,
                missing_scopes=required,
                effective_quota_project_id=cfg.effective_quota_project_id(),
            )
        now_ms = int(time.time() * 1000)
        granted_set = set(creds.granted_scopes)
        missing = tuple(sorted(s for s in required if s not in granted_set))
        return AuthStatusOutput(
            client_configured=client_ok,
            credentials_present=True,
            token_valid=creds.expires_at_ms > now_ms,
            expires_at_ms=creds.expires_at_ms,
            granted_scopes=creds.granted_scopes,
            required_scopes=required,
            missing_scopes=missing,
            effective_quota_project_id=cfg.effective_quota_project_id(),
        )

    @task(
        cli=("auth", "revoke"),
        name="gcp-support.auth.revoke",
        summary="Best-effort revoke remote OAuth token and delete local credentials.json",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gcp:auth",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def revoke(self, ctx: TaskContext) -> AuthRevokeOutput:
        """Revoke token remotely on best effort and remove local credentials.json (preserving client_secret.json)."""
        cfg = ctx.load_config(GcpSupportConfig)
        creds = None
        try:
            creds = load_credentials(ctx.vfs)
        except YscbError:
            creds = None
        remote_ok = False
        if creds is not None:
            remote_ok = revoke_remote_token_best_effort(
                creds.refresh_token,
                timeout_sec=min(cfg.http_timeout_sec, 15.0),
                opener=self.module._token_opener,
            )
        removed = delete_credentials(ctx.vfs)
        return AuthRevokeOutput(remote_revoked=remote_ok, local_removed=removed)


class GcpSupportModule(Module):
    """Declarative Core 2.0 module for gcp-support."""

    id = "gcp-support"
    aliases = ("gcp",)
    description = "Google OAuth 2.0 User credential governance, incremental scope aggregation, and stateless streaming GCP transport"
    groups = (GcpAuthGroup,)
    group_summaries = {"auth": "Manage Google OAuth 2.0 User credentials"}
    config_type = GcpSupportConfig
    extension_points = GCP_EXTENSION_POINTS

    def __init__(
        self,
        *,
        token_opener: TokenHttpOpener = default_token_opener,
        http_opener: HttpOpener = _default_urlopen,
    ) -> None:
        self._token_opener = token_opener
        self._http_opener = http_opener

    @task(
        name="ensure_token",
        summary="Single-flight OAuth access token validation and refresh",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gcp:auth",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def ensure_token(self, req: EnsureTokenInput, ctx: TaskContext) -> GcpAccessGrant:
        """Return a fresh short-lived access token covering required scopes (never exposes refresh_token)."""
        token, quota_project, expires_at_ms, granted = ensure_access_grant_data(
            ctx,
            required_scopes=req.required_scopes,
            failed_access_token=req.failed_access_token,
            force_refresh=req.force_refresh,
            opener=self._token_opener,
        )
        return GcpAccessGrant(
            access_token=token,
            effective_quota_project_id=quota_project,
            expires_at_ms=expires_at_ms,
            granted_scopes=granted,
        )

    @task(
        name="rest_call",
        summary="Execute a control-plane JSON REST call via GcpTransport",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def rest_call(self, req: GcpRestRequest, ctx: TaskContext) -> GcpRestResponse:
        """Control-plane typed REST call task."""
        cfg = ctx.load_config(GcpSupportConfig)
        transport = GcpTransport(opener=self._http_opener, default_timeout_sec=cfg.http_timeout_sec)
        return transport.request_json(ctx, req)

    @task(
        cli=None,
        name="health_check",
        summary="Pure local check of OAuth client_secret, credentials, and required scope coverage",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        """Pure local read-only health probe for core doctor (zero network calls)."""
        _ = req
        cfg = ctx.load_config(GcpSupportConfig)
        client_ok = load_client_config(ctx.vfs, cfg) is not None
        required = compute_required_scopes(ctx)
        creds = None
        try:
            creds = load_credentials(ctx.vfs)
        except YscbError:
            creds = None
        if not client_ok:
            msg = "OAuth Desktop client_secret.json is not configured yet."
            return HealthCheckResult(
                status="action_required",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="gcp.client_missing",
                        severity="action_required",
                        message=msg,
                        remediation_cmd="python yscb.py gcp auth login",
                    ),
                ),
            )
        if creds is None:
            msg = "OAuth credentials are missing (not logged in yet)."
            return HealthCheckResult(
                status="action_required",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="gcp.credentials_missing",
                        severity="action_required",
                        message=msg,
                        remediation_cmd="python yscb.py gcp auth login",
                    ),
                ),
            )
        granted_set = set(creds.granted_scopes)
        missing = tuple(sorted(s for s in required if s not in granted_set))
        if missing:
            msg = f"OAuth credentials are missing {len(missing)} required scope(s): {', '.join(missing)}."
            return HealthCheckResult(
                status="action_required",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="gcp.missing_scopes",
                        severity="action_required",
                        message=msg,
                        remediation_cmd="python yscb.py gcp auth login",
                    ),
                ),
            )
        now_ms = int(time.time() * 1000)
        fresh_note = "fresh" if creds.expires_at_ms > now_ms else "auto-refreshable"
        msg = f"OAuth ready ({len(creds.granted_scopes)} granted scope(s), token {fresh_note})."
        return HealthCheckResult(
            status="ok",
            summary=msg,
            items=(HealthCheckItem(code="gcp.auth_ok", severity="ok", message=msg),),
        )

    @task(
        name="poll_operation",
        summary="Poll an AIP-151 long-running operation until completion",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def poll_operation(self, req: GcpPollOperationRequest, ctx: TaskContext) -> GcpOperationResult:
        """Control-plane AIP-151 operation polling task."""
        cfg = ctx.load_config(GcpSupportConfig)
        transport = GcpTransport(opener=self._http_opener, default_timeout_sec=cfg.http_timeout_sec)
        return transport.poll_operation(ctx, req)
