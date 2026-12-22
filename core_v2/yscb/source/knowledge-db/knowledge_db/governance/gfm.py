"""Deterministic GitHub Flavored Markdown (GFM) heading anchor slug computation."""

from __future__ import annotations

import re
import unicodedata
from typing import Final

_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:```|~~~)")
_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_INLINE_MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def compute_gfm_slug(heading_text: str) -> str:
    """Compute deterministic GFM anchor slug preserving Unicode letters/digits/CJK/hyphen/underscore."""
    cleaned = _INLINE_MD_LINK_RE.sub(r"\1", heading_text).replace("`", "").strip().lower()
    out_chars: list[str] = []
    for ch in cleaned:
        if ch in ("-", "_"):
            out_chars.append(ch)
        elif ch.isspace():
            out_chars.append("-")
        else:
            cat = unicodedata.category(ch)
            if cat.startswith(("L", "N")):
                out_chars.append(ch)
    return "".join(out_chars)


def extract_markdown_heading_slugs(raw_text: str) -> frozenset[str]:
    """Scan a Markdown document outside frontmatter and fenced code blocks for all GFM slugs."""
    norm = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break

    in_fence = False
    counts: dict[str, int] = {}
    slugs: set[str] = set()
    for line in lines[start_idx:]:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if not m:
            continue
        base = compute_gfm_slug(m.group(1))
        if not base:
            continue
        seen_n = counts.get(base, 0)
        slug = base if seen_n == 0 else f"{base}-{seen_n}"
        counts[base] = seen_n + 1
        slugs.add(slug)
    return frozenset(slugs)
