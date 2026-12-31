"""L2 isolated credential storage under config.local://@/ with atomic 0o600 writes."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Mapping, Optional

from core.surface.sdk import ErrorCode, ScopedVfs, YscbError
from core.surface.sdk.advanced import JsonObject, JsonValue

from .config import (
    CLIENT_SECRET_URI,
    CREDENTIALS_URI,
    GOOGLE_AUTH_URL,
    GOOGLE_TOKEN_URL,
    GcpSupportConfig,
)


@dataclass(frozen=True, slots=True)
class OAuthClientConfig:
    """Resolved Desktop OAuth 2.0 client configuration."""

    client_id: str
    client_secret: str
    auth_uri: str = GOOGLE_AUTH_URL
    token_uri: str = GOOGLE_TOKEN_URL


@dataclass(frozen=True, slots=True)
class StoredCredentials:
    """Persisted OAuth 2.0 user token bundle under config.local://@/credentials.json."""

    access_token: str
    refresh_token: str
    expires_at_ms: int
    granted_scopes: tuple[str, ...]
    token_uri: str = GOOGLE_TOKEN_URL
    client_id: str = ""


def parse_installed_client_secret_json(raw_text: str) -> OAuthClientConfig:
    """Validate Google Desktop OAuth JSON ('installed' block) and extract client config."""
    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid OAuth client_secret JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise YscbError(ErrorCode.CONFIG_INVALID, "OAuth client_secret JSON must be an object.")
    installed = parsed.get("installed")
    if not isinstance(installed, dict):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "OAuth client_secret JSON must contain an 'installed' Desktop app object.",
        )
    cid = installed.get("client_id")
    csec = installed.get("client_secret")
    if not isinstance(cid, str) or not cid.strip() or not isinstance(csec, str) or not csec.strip():
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "OAuth 'installed' block requires non-empty string 'client_id' and 'client_secret'.",
        )
    auth_uri = installed.get("auth_uri")
    token_uri = installed.get("token_uri")
    return OAuthClientConfig(
        client_id=cid.strip(),
        client_secret=csec.strip(),
        auth_uri=auth_uri.strip() if isinstance(auth_uri, str) and auth_uri.strip() else GOOGLE_AUTH_URL,
        token_uri=token_uri.strip() if isinstance(token_uri, str) and token_uri.strip() else GOOGLE_TOKEN_URL,
    )


def save_client_secret_json(vfs: ScopedVfs, raw_text: str) -> OAuthClientConfig:
    """Validate and atomically persist client_secret.json into config.local://@/ with 0o600 mode."""
    cfg = parse_installed_client_secret_json(raw_text)
    payload: dict[str, JsonValue] = {
        "installed": {
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
            "auth_uri": cfg.auth_uri,
            "token_uri": cfg.token_uri,
        }
    }
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    vfs.write_bytes(CLIENT_SECRET_URI, encoded, owner_only=True)
    return cfg


def load_client_config(vfs: ScopedVfs, cfg: GcpSupportConfig) -> Optional[OAuthClientConfig]:
    """Load OAuth client config from config.local.json secrets or config.local://@/client_secret.json."""
    if cfg.client_id.strip() and cfg.client_secret.strip():
        return OAuthClientConfig(
            client_id=cfg.client_id.strip(),
            client_secret=cfg.client_secret.strip(),
        )
    if not vfs.exists(CLIENT_SECRET_URI):
        return None
    raw_text = vfs.read_text(CLIENT_SECRET_URI)
    return parse_installed_client_secret_json(raw_text)


def load_credentials(vfs: ScopedVfs) -> Optional[StoredCredentials]:
    """Read stored OAuth credentials from config.local://@/credentials.json; return None if absent."""
    if not vfs.exists(CREDENTIALS_URI):
        return None
    try:
        raw_obj = vfs.read_json(CREDENTIALS_URI)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeDecodeError) as exc:
        raise YscbError(ErrorCode.STORAGE_CORRUPT, f"Stored credentials.json contains invalid JSON: {exc}") from exc
    if not isinstance(raw_obj, Mapping):
        raise YscbError(ErrorCode.STORAGE_CORRUPT, "Stored credentials.json must be a JSON object.")
    access_token = raw_obj.get("access_token")
    refresh_token = raw_obj.get("refresh_token")
    expires_at_ms = raw_obj.get("expires_at_ms")
    raw_scopes = raw_obj.get("granted_scopes")
    token_uri = raw_obj.get("token_uri")
    client_id = raw_obj.get("client_id")
    if (
        not isinstance(access_token, str)
        or not isinstance(refresh_token, str)
        or not refresh_token.strip()
        or isinstance(expires_at_ms, bool)
        or not isinstance(expires_at_ms, int)
        or not isinstance(raw_scopes, list)
        or not all(isinstance(s, str) for s in raw_scopes)
    ):
        raise YscbError(ErrorCode.STORAGE_CORRUPT, "Stored credentials.json is malformed or missing refresh_token.")
    return StoredCredentials(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at_ms=expires_at_ms,
        granted_scopes=tuple(sorted({s.strip() for s in raw_scopes if s.strip()})),
        token_uri=token_uri if isinstance(token_uri, str) and token_uri.strip() else GOOGLE_TOKEN_URL,
        client_id=client_id if isinstance(client_id, str) else "",
    )


def save_credentials_merging_refresh_token(
    vfs: ScopedVfs,
    *,
    access_token: str,
    new_refresh_token: Optional[str],
    expires_at_ms: int,
    granted_scopes: tuple[str, ...],
    token_uri: str,
    client_id: str,
) -> StoredCredentials:
    """Persist credentials.json preserving existing refresh_token when omitted by Google; reject empty refresh_token."""
    eff_refresh = (new_refresh_token or "").strip()
    if not eff_refresh and vfs.exists(CREDENTIALS_URI):
        existing = load_credentials(vfs)
        if existing is not None:
            eff_refresh = existing.refresh_token
    if not eff_refresh:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Google OAuth response omitted refresh_token and no existing refresh_token is available. "
            "Re-run 'yscb gcp auth login' with consent to obtain an offline refresh_token.",
        )
    merged_scopes = tuple(sorted({s.strip() for s in granted_scopes if s.strip()}))
    doc: JsonObject = {
        "access_token": access_token,
        "refresh_token": eff_refresh,
        "expires_at_ms": expires_at_ms,
        "granted_scopes": list(merged_scopes),
        "token_uri": token_uri,
        "client_id": client_id,
    }
    encoded = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    vfs.write_bytes(CREDENTIALS_URI, encoded, owner_only=True)
    return StoredCredentials(
        access_token=access_token,
        refresh_token=eff_refresh,
        expires_at_ms=expires_at_ms,
        granted_scopes=merged_scopes,
        token_uri=token_uri,
        client_id=client_id,
    )


def delete_credentials(vfs: ScopedVfs) -> bool:
    """Remove config.local://@/credentials.json while preserving client_secret.json."""
    if not vfs.exists(CREDENTIALS_URI):
        return False
    return bool(vfs.delete(CREDENTIALS_URI))
