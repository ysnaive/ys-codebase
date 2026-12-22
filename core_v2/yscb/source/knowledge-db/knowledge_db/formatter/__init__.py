"""L3 3-tier search result formatter: score-drop cutoff, 8000-char stepped decay, and dual redundancy filter."""

from __future__ import annotations

from typing import Final

from .redundancy import (
    UniversalRedundancyFilter,
    deduplicate_file_hits,
    purify_snippet_lines,
)
from .renderer import (
    AUTO_FILE_CAP,
    AUTO_HARD_CHAR_BUDGET,
    AUTO_MIN_RENDERED_ITEMS,
    SearchResultFormatter,
    apply_auto_score_drop_cutoff,
    compute_stepped_line_budget,
)

__all__: Final[tuple[str, ...]] = (
    "AUTO_FILE_CAP",
    "AUTO_HARD_CHAR_BUDGET",
    "AUTO_MIN_RENDERED_ITEMS",
    "SearchResultFormatter",
    "UniversalRedundancyFilter",
    "apply_auto_score_drop_cutoff",
    "compute_stepped_line_budget",
    "deduplicate_file_hits",
    "purify_snippet_lines",
)
