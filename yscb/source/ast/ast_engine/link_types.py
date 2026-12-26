"""Internal immutable projection records shared across store, linker, and sync_engine."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Optional

from .models import EdgeKind, ImportSpec, RelationEdge, ResolutionStatus, Span


def normalize_rel_ref_path(source_file: str, raw_path: str) -> str:
    """Resolve a relative or slash-prefixed POSIX reference path against source_file's directory."""
    src_dir = PurePosixPath(source_file).parent
    raw = raw_path.strip()
    cand_base = str((src_dir / raw).as_posix()) if (raw.startswith(".") or not raw.startswith("/")) else raw.lstrip("/")
    norm_parts: list[str] = []
    for seg in cand_base.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if norm_parts:
                norm_parts.pop()
            continue
        norm_parts.append(seg)
    return "/".join(norm_parts)


@dataclass(frozen=True, slots=True)
class LinkSymbolHeader:
    """Lightweight symbol header projected from L0 FileSymbolGraph or SQLite symbols table."""

    symbol_id: str
    file_path: str
    parent_id: Optional[str]
    name: str
    fqn: str
    scope_path: tuple[str, ...]
    kind: str
    language: str
    is_code_domain: bool
    visibility: str
    is_exported: bool
    is_partial: bool
    span: Span
    arg_count: Optional[int] = None
    type_expr: str = ""
    bases: tuple[str, ...] = ()
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LinkRawEdge:
    """Original unresolved outgoing edge (is_synthetic=0, target_ord=0) for deterministic relinking."""

    edge_ord: int
    source_id: str
    target_expr: str
    kind: EdgeKind
    is_code_edge: bool
    span: Span
    arg_count: Optional[int] = None
    snippet: str = ""


@dataclass(frozen=True, slots=True)
class LinkFileRecord:
    """Complete per-file projection needed to execute 4-Pass linking without re-parsing source."""

    file_path: str
    space_key: str
    language: str
    is_code_domain: bool
    is_barrel: bool
    decl_sig_hash: str
    exported_names: tuple[str, ...]
    imports: tuple[ImportSpec, ...]
    symbols: tuple[LinkSymbolHeader, ...]
    raw_edges: tuple[LinkRawEdge, ...] = ()
    outgoing_edges: tuple[RelationEdge, ...] = ()


@dataclass(frozen=True, slots=True)
class FoldedGroupRow:
    """Row for SQLite folded_groups table."""

    group_key: str
    symbol_id: str
    file_path: str
    is_primary: bool


@dataclass(frozen=True, slots=True)
class ImportBindingRow:
    """Row for SQLite import_bindings table."""

    source_file: str
    local_alias: str
    target_expr: str
    is_wildcard: bool
    is_reexport: bool
    target_file: Optional[str]
    target_ids: tuple[str, ...]
    resolution_status: ResolutionStatus


@dataclass(frozen=True, slots=True)
class ResolvedEdgeRow:
    """Expanded row for SQLite edges table (supports multi-target OVERLOAD_GROUP via target_ord)."""

    source_file: str
    is_synthetic: bool
    edge_ord: int
    target_ord: int
    source_id: str
    target_id: Optional[str]
    target_file: Optional[str]
    edge_kind: EdgeKind
    is_code_edge: bool
    target_expr: str
    arg_count: Optional[int]
    resolution_status: ResolutionStatus
    span: Span
    snippet: str = ""


@dataclass(frozen=True, slots=True)
class LinkOutcome:
    """Complete deterministic output of 4-Pass linking."""

    folded_groups: tuple[FoldedGroupRow, ...]
    import_bindings: tuple[ImportBindingRow, ...]
    edges_by_file: Mapping[str, tuple[ResolvedEdgeRow, ...]] = field(default_factory=dict)
