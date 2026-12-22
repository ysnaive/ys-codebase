"""Dual-layer UniversalRedundancyFilter: intra-snippet purification + parent-child span dedup."""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Final

from ..retrieval.rrf import FusedSymbolHit

_LICENSE_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:spdx-license-identifier|copyright\s*\(?c\)?|all rights reserved|licensed under)",
    re.IGNORECASE,
)


def deduplicate_file_hits(hits: Sequence[FusedSymbolHit]) -> tuple[FusedSymbolHit, ...]:
    """Layer 2: drop redundant enclosing parent container hits when a focused child hit is present."""
    if len(hits) <= 1:
        return tuple(hits)

    kept: list[FusedSymbolHit] = []
    for idx, cand in enumerate(hits):
        c_start = cand.symbol.start_line
        c_end = cand.symbol.end_line
        c_span = max(1, c_end - c_start + 1)
        is_redundant_parent = False
        for o_idx, other in enumerate(hits):
            if o_idx == idx:
                continue
            o_start = other.symbol.start_line
            o_end = other.symbol.end_line
            o_span = max(1, o_end - o_start + 1)
            strictly_contains = (c_start <= o_start and c_end >= o_end) and (c_span > o_span)
            if strictly_contains and other.score >= cand.score * 0.85:
                is_redundant_parent = True
                break
        if not is_redundant_parent:
            kept.append(cand)
    return tuple(kept) if kept else (hits[0],)


def purify_numbered_snippet_lines(
    raw_lines: Sequence[tuple[int, str]],
    *,
    language: str,
    summary: str = "",
) -> tuple[tuple[int, str], ...]:
    """Layer 1: strip SPDX/license boilerplate, overlapping doc/heading lines, and extra blanks while keeping 1-based line numbers."""
    if not raw_lines:
        return ()

    lang_low = language.lower()
    summary_norm = " ".join(summary.strip().split()).lower()
    cleaned: list[tuple[int, str]] = []
    in_py_doc = False
    py_quote = ""
    in_c_block = False
    prev_blank = False

    for idx, (ln_no, line) in enumerate(raw_lines):
        stripped = line.strip()
        if idx > 0 and _LICENSE_HEADER_RE.search(stripped):
            continue

        if idx > 0 and summary_norm and lang_low == "python":
            if in_py_doc:
                if py_quote in stripped:
                    in_py_doc = False
                continue
            if stripped.startswith(('"""', "'''")):
                q = stripped[:3]
                rest = stripped[3:]
                if q in rest:
                    body_norm = " ".join(rest.split(q, 1)[0].strip().split()).lower()
                    if body_norm and (body_norm in summary_norm or summary_norm.startswith(body_norm)):
                        continue
                else:
                    in_py_doc = True
                    py_quote = q
                    continue

        if idx > 0 and summary_norm and lang_low in ("c", "cpp", "csharp", "javascript", "typescript"):
            if in_c_block:
                if "*/" in stripped:
                    in_c_block = False
                continue
            if stripped.startswith("/*"):
                if "*/" not in stripped:
                    in_c_block = True
                continue

        if lang_low == "markdown" and stripped.startswith("#") and summary_norm:
            heading_txt = stripped.lstrip("#").strip().lower()
            if heading_txt and heading_txt == summary_norm:
                continue

        if not stripped:
            if prev_blank:
                continue
            prev_blank = True
        else:
            prev_blank = False
        cleaned.append((ln_no, line))

    while cleaned and not cleaned[-1][1].strip():
        cleaned.pop()
    return tuple(cleaned) if cleaned else (raw_lines[0],)


def purify_snippet_lines(
    raw_lines: Sequence[str],
    *,
    language: str,
    summary: str = "",
) -> tuple[str, ...]:
    """Layer 1 convenience wrapper preserving plain string line output."""
    numbered = tuple((idx + 1, line) for idx, line in enumerate(raw_lines))
    return tuple(txt for _, txt in purify_numbered_snippet_lines(numbered, language=language, summary=summary))


class UniversalRedundancyFilter:
    """Facade combining Layer 1 intra-snippet purification and Layer 2 parent-child span dedup."""

    __slots__ = ()

    def filter_group_hits(self, hits: Sequence[FusedSymbolHit]) -> tuple[FusedSymbolHit, ...]:
        """Deduplicate overlapping parent/child hits within one file group."""
        return deduplicate_file_hits(hits)

    def purify_snippet(
        self,
        raw_lines: Sequence[str],
        *,
        language: str,
        summary: str = "",
    ) -> tuple[str, ...]:
        """Purify noisy headers, duplicate docstrings, and excess blank lines inside one snippet."""
        return purify_snippet_lines(raw_lines, language=language, summary=summary)

    def purify_numbered_snippet(
        self,
        raw_lines: Sequence[tuple[int, str]],
        *,
        language: str,
        summary: str = "",
    ) -> tuple[tuple[int, str], ...]:
        """Purify noisy headers and overlapping lines while preserving original 1-based line numbers."""
        return purify_numbered_snippet_lines(raw_lines, language=language, summary=summary)
