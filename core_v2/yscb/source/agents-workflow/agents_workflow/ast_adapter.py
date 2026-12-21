"""AST 2.0 built-in Markdown L0 adapter (chunked query_regions + parse_files + HTML comment filter).

Directly reuses AST 2.0's built-in `language="markdown"` (which already extracts frontmatter,
fenced_code_block, table_row, code_span, link_destination, html_block, html_tag, list_item,
task_checkbox, and headings) without registering a duplicate dialect.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from yscb.ast.sdk import (
    AST_PARSE_FILES_REF,
    AST_QUERY_REGIONS_REF,
    FileParseItem,
    FileRegionsResult,
    FileSymbolGraph,
    ParseFilesInput,
    QueryRegionsInput,
    SyntaxRegion,
)

MAX_AST_REGION_BATCH: Final[int] = 128


@dataclass(frozen=True, slots=True)
class MarkdownRegionItem:
    """Logical path + inline UTF-8 content pair submitted to AST L0 Markdown analysis."""

    path: str
    content: str


def query_markdown_regions_chunked(
    ctx: TaskContext,
    items: Sequence[MarkdownRegionItem],
    *,
    kinds: tuple[str, ...] = (),
) -> dict[str, FileRegionsResult]:
    """Batch-query AST built-in Markdown regions while honoring AstConfig.max_batch_size."""
    if not items:
        return {}
    out: dict[str, FileRegionsResult] = {}
    for start in range(0, len(items), MAX_AST_REGION_BATCH):
        chunk = items[start : start + MAX_AST_REGION_BATCH]
        req = QueryRegionsInput(
            items=tuple(
                FileParseItem(
                    target=it.path,
                    language="markdown",
                    inline_content=it.content,
                )
                for it in chunk
            ),
            kinds=kinds,
        )
        outcome = ctx.call(AST_QUERY_REGIONS_REF, req)
        if not outcome.ok or outcome.value is None:
            msg = outcome.error.message if outcome.error is not None else "ast.query_regions failed"
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Markdown region extraction failed: {msg}")
        for res in outcome.value.results:
            out[res.target] = res
    return out


def parse_markdown_files_chunked(
    ctx: TaskContext,
    items: Sequence[MarkdownRegionItem],
) -> dict[str, FileSymbolGraph]:
    """Batch-parse AST built-in Markdown headings/symbols while honoring batch limits."""
    if not items:
        return {}
    out: dict[str, FileSymbolGraph] = {}
    for start in range(0, len(items), MAX_AST_REGION_BATCH):
        chunk = items[start : start + MAX_AST_REGION_BATCH]
        req = ParseFilesInput(
            items=tuple(
                FileParseItem(
                    target=it.path,
                    language="markdown",
                    inline_content=it.content,
                )
                for it in chunk
            ),
        )
        outcome = ctx.call(AST_PARSE_FILES_REF, req)
        if not outcome.ok or outcome.value is None:
            msg = outcome.error.message if outcome.error is not None else "ast.parse_files failed"
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Markdown CST parse failed: {msg}")
        for graph in outcome.value.graphs:
            out[graph.file_path] = graph
    return out


def extract_html_comment_byte_spans(
    raw_bytes: bytes,
    regions: Sequence[SyntaxRegion],
) -> tuple[tuple[int, int], ...]:
    """Identify exact byte spans of HTML comments (`<!-- ... -->`) from html_block/html_tag regions."""
    spans: list[tuple[int, int]] = []
    for reg in regions:
        if reg.kind not in ("html_block", "html_tag"):
            continue
        start = reg.span.start_byte
        end = reg.span.end_byte
        if start < 0 or end > len(raw_bytes) or end <= start:
            continue
        chunk = raw_bytes[start:end]
        pos = 0
        while True:
            open_idx = chunk.find(b"<!--", pos)
            if open_idx < 0:
                break
            close_idx = chunk.find(b"-->", open_idx + 4)
            if close_idx < 0:
                spans.append((start + open_idx, end))
                break
            spans.append((start + open_idx, start + close_idx + 3))
            pos = close_idx + 3
    spans.sort()
    return tuple(spans)


def byte_offset_in_spans(offset: int, spans: Sequence[tuple[int, int]]) -> bool:
    """Return True if byte offset lies strictly inside any [start, end) span."""
    for start, end in spans:
        if offset < start:
            return False
        if start <= offset < end:
            return True
    return False
