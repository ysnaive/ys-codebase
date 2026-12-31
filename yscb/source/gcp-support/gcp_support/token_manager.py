"""L3 single-flight token governance, scope gate, deduplicated 401 refresh, and invalid_grant stop-loss."""

from __future__ import annotations

import time

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from .config import (
    TOKEN_PREEMPTIVE_REFRESH_MS,
    GcpSupportConfig,
    load_contributed_oauth_scopes,
)
from .credential_store import (
    delete_credentials,
    load_client_config,
    load_credentials,
    save_credentials_merging_refresh_token,
)
from .oauth_loopback import (
    TokenHttpOpener,
    default_token_opener,
    refresh_access_token,
)


def compute_required_scopes(ctx: TaskContext, extra_scopes: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Compute deduplicated union of workspace contributed oauth_scopes and caller extra_scopes."""
    contributed = load_contributed_oauth_scopes(ctx.load_contributes())
    merged = {s.strip() for s in contributed if s.strip()}
    for item in extra_scopes:
        clean = item.strip()
        if clean:
            merged.add(clean)
    return tuple(sorted(merged))


def ensure_access_grant_data(
    ctx: TaskContext,
    *,
    required_scopes: tuple[str, ...] = (),
    failed_access_token: str | None = None,
    force_refresh: bool = False,
    opener: TokenHttpOpener = default_token_opener,
) -> tuple[str, str, int, tuple[str, ...]]:
    """Single-flight token validation and refresh; returns (access_token, quota_project, expires_at_ms, granted_scopes)."""
    cfg = ctx.load_config(GcpSupportConfig)
    quota_project = cfg.effective_quota_project_id()
    creds = load_credentials(ctx.vfs)
    if creds is None:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Google OAuth credentials not found. Run 'yscb gcp auth login' first.",
        )

    all_required = compute_required_scopes(ctx, required_scopes)
    granted_set = set(creds.granted_scopes)
    missing = sorted(s for s in all_required if s not in granted_set)
    if missing:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Missing required Google OAuth scope(s): {', '.join(missing)}. Run 'yscb gcp auth login' to grant them.",
        )

    now_ms = int(time.time() * 1000)
    token_still_fresh = (creds.expires_at_ms - now_ms) >= TOKEN_PREEMPTIVE_REFRESH_MS
    # Deduplicate concurrent 401 refresh: if another caller already refreshed to a different fresh token, reuse it.
    needs_refresh = force_refresh or (not token_still_fresh) or (
        failed_access_token is not None and creds.access_token == failed_access_token
    )
    if not needs_refresh:
        return creds.access_token, quota_project, creds.expires_at_ms, creds.granted_scopes

    client = load_client_config(ctx.vfs, cfg)
    if client is None:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "OAuth client configuration not found under config.local://gcp-support/. Run 'yscb gcp auth login'.",
        )

    try:
        refreshed = refresh_access_token(
            client,
            refresh_token=creds.refresh_token,
            existing_scopes=creds.granted_scopes,
            timeout_sec=cfg.http_timeout_sec,
            opener=opener,
        )
    except YscbError as exc:
        if exc.detail.code == ErrorCode.ACCESS_DENIED and "invalid_grant" in exc.detail.message:
            delete_credentials(ctx.vfs)
        raise

    saved = save_credentials_merging_refresh_token(
        ctx.vfs,
        access_token=refreshed.access_token,
        new_refresh_token=refreshed.refresh_token,
        expires_at_ms=refreshed.expires_at_ms,
        granted_scopes=refreshed.granted_scopes or creds.granted_scopes,
        token_uri=client.token_uri,
        client_id=client.client_id,
    )
    missing_after = sorted(s for s in all_required if s not in set(saved.granted_scopes))
    if missing_after:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Missing required Google OAuth scope(s) after token refresh: {', '.join(missing_after)}. "
            "Run 'yscb gcp auth login' to grant them.",
        )
    return saved.access_token, quota_project, saved.expires_at_ms, saved.granted_scopes
