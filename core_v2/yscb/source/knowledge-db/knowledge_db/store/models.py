"""L2 SQLite WAL 3-table doc-stewardship repository models for knowledge-db 2.0."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal


@dataclass(frozen=True, slots=True)
class ManagedDocRow:
    """Row stored in `managed_docs` for a header-governed Markdown file."""

    file_path: str
    doc_type: str
    status: str
    source_paths_json: str
    related_docs_json: str
    last_updated: str
    header_issues_json: str
    doc_refs_json: str
    content_hash: str


@dataclass(frozen=True, slots=True)
class UnmanagedDocRow:
    """Row stored in `unmanaged_docs` for a non-governed Markdown file."""

    file_path: str
    title: str
    frontmatter_kind: Literal["none", "other"]
    content_hash: str


@dataclass(frozen=True, slots=True)
class CorpusSummarySnapshot:
    """O(1) lock-free doc inventory summary read from SQLite WAL snapshot."""

    managed_doc_count: int
    unmanaged_doc_count: int
    watermarks: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class FileDocDelta:
    """Per-file Markdown doc-table and space-membership payload."""

    file_path: str
    spaces: tuple[str, ...]
    managed_doc: ManagedDocRow | None = None
    unmanaged_doc: UnmanagedDocRow | None = None


__all__: Final[tuple[str, ...]] = (
    "CorpusSummarySnapshot",
    "FileDocDelta",
    "ManagedDocRow",
    "UnmanagedDocRow",
)
