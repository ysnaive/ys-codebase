"""L0 configuration, constants, and Contributes 2.0 extension points for gcp-support."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Final

from core.surface.sdk import (
    ErrorCode,
    ExtensionPointSpec,
    MergeStrategy,
    YscbError,
    secret_field,
)
from core.surface.sdk.advanced import AggregatedContributes

OAUTH_SCOPES_POINT: Final[str] = "oauth_scopes"
CLIENT_SECRET_URI: Final[str] = "config.local://@/client_secret.json"
CREDENTIALS_URI: Final[str] = "config.local://@/credentials.json"

GOOGLE_AUTH_URL: Final[str] = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL: Final[str] = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL: Final[str] = "https://oauth2.googleapis.com/revoke"

LOOPBACK_TIMEOUT_SEC: Final[float] = 180.0
TOKEN_PREEMPTIVE_REFRESH_MS: Final[int] = 60_000
MIN_HTTP_TIMEOUT_SEC: Final[float] = 1.0
MAX_HTTP_TIMEOUT_SEC: Final[float] = 600.0

GCP_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name=OAUTH_SCOPES_POINT,
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.UNIQUE,
        description="Required Google OAuth 2.0 scope URLs contributed by installed modules.",
    ),
)


@dataclass(frozen=True, slots=True)
class GcpSupportConfig:
    """Strongly-typed project + machine-local secret configuration for gcp-support."""

    project_id: str = ""
    quota_project_id: str = ""
    http_timeout_sec: float = 30.0
    client_id: str = secret_field(default="")
    client_secret: str = secret_field(default="")

    def __post_init__(self) -> None:
        if (
            isinstance(self.http_timeout_sec, bool)
            or not isinstance(self.http_timeout_sec, (int, float))
            or not math.isfinite(self.http_timeout_sec)
            or self.http_timeout_sec < MIN_HTTP_TIMEOUT_SEC
            or self.http_timeout_sec > MAX_HTTP_TIMEOUT_SEC
        ):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"gcp-support.http_timeout_sec must be finite and between {MIN_HTTP_TIMEOUT_SEC} and {MAX_HTTP_TIMEOUT_SEC}.",
            )

    def effective_quota_project_id(self) -> str:
        """Resolve quota project ID falling back to project_id when empty."""
        return self.quota_project_id.strip() or self.project_id.strip()


def load_contributed_oauth_scopes(agg: AggregatedContributes) -> tuple[str, ...]:
    """Safely decode deduplicated workspace-wide OAuth scopes from AggregatedContributes."""
    if not agg.has_point(OAUTH_SCOPES_POINT):
        return ()
    raw = agg.decode_point(OAUTH_SCOPES_POINT, tuple[str, ...])
    seen: list[str] = []
    for item in raw:
        clean = item.strip()
        if clean and clean not in seen:
            seen.append(clean)
    return tuple(seen)
