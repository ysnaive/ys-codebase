"""L3 incremental Markdown doc-table sync coordinator and SpaceId normalization."""

from __future__ import annotations

from typing import Final

from .coordinator import (
    DocClassifierFn,
    SyncResult,
    compute_config_hash,
    sync_docs_workspace,
)
from .spaces import (
    ResolvedDocSpace,
    normalize_space_key,
    resolve_effective_spaces,
)

__all__: Final[tuple[str, ...]] = (
    "DocClassifierFn",
    "ResolvedDocSpace",
    "SyncResult",
    "compute_config_hash",
    "normalize_space_key",
    "resolve_effective_spaces",
    "sync_docs_workspace",
)
