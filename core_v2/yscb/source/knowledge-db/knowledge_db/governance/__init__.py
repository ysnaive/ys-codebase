"""L1 zero-directory-assumption Markdown doc stewardship: dual-table classifier, GFM slugs, and D1-D4 checks."""

from __future__ import annotations

from typing import Final

from .checker import run_docs_check
from .frontmatter import (
    ALLOWED_DOC_STATUSES,
    MANAGED_SIGNATURE_KEYS,
    ParsedDocClassification,
    classify_markdown_document,
    make_doc_classifier,
)
from .gfm import compute_gfm_slug, extract_markdown_heading_slugs

__all__: Final[tuple[str, ...]] = (
    "ALLOWED_DOC_STATUSES",
    "MANAGED_SIGNATURE_KEYS",
    "ParsedDocClassification",
    "classify_markdown_document",
    "compute_gfm_slug",
    "extract_markdown_heading_slugs",
    "make_doc_classifier",
    "run_docs_check",
)
