"""Query ranking, bottom-up ancestor collapse for ast.find, and import/type_expr ref helpers."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import json
import re
from typing import Final, Optional

from core.surface.sdk.advanced import SnapshotReader

from .models import EdgeKind, RelationEdge, ResolutionStatus, Span, SymbolNode

_TOP_CONTAINER_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "interface", "struct", "enum", "type_alias", "function", "trait", "protocol", "module"}
)
_TYPE_REF_SEED_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "interface", "struct", "enum", "type_alias", "trait", "protocol"}
)
_PLURAL_KIND: Final[dict[str, str]] = {
    "class": "classes",
    "property": "properties",
    "method": "methods",
    "field": "fields",
    "function": "functions",
    "constant": "constants",
}


def _format_collapsed_counts(counts: Counter[str]) -> str:
    parts: list[str] = []
    for k in sorted(counts.keys()):
        n = counts[k]
        label = k if n == 1 else _PLURAL_KIND.get(k, f"{k}s")
        parts.append(f"{n} {label}")
    return "+" + ", ".join(parts)


def rank_and_collapse_find_nodes(
    nodes: Sequence[SymbolNode],
    *,
    parent_by_id: Mapping[str, Optional[str]],
    query: str,
    collapse: bool,
) -> tuple[tuple[SymbolNode, ...], tuple[tuple[str, str], ...]]:
    """Rank matched nodes (exact > prefix > substring, top-level > member) and collapse leaf children under matched parents."""
    if not nodes:
        return ((), ())

    collapsed_by_parent: dict[str, Counter[str]] = {}
    kept: list[SymbolNode]
    if collapse:
        by_id = {n.id: n for n in nodes}
        # Track which matched nodes have at least one matched descendant
        has_matched_child: set[str] = set()
        for n in nodes:
            pid = parent_by_id.get(n.id)
            if pid and pid in by_id:
                has_matched_child.add(pid)

        kept = []
        for n in nodes:
            # Leaf match whose parent is also matched -> fold up into parent's summary
            pid = parent_by_id.get(n.id)
            if pid and pid in by_id and n.id not in has_matched_child:
                collapsed_by_parent.setdefault(pid, Counter())[n.kind] += 1
            else:
                kept.append(n)
    else:
        kept = list(nodes)

    q_low = query.strip().lower()

    def _sort_key(n: SymbolNode) -> tuple[int, int, str, int, int]:
        if q_low:
            n_low = n.name.lower()
            if n_low == q_low:
                match_tier = 0
            elif n_low.startswith(q_low):
                match_tier = 1
            else:
                match_tier = 2
            kind_tier = 0 if n.kind in _TOP_CONTAINER_KINDS else 1
        else:
            match_tier = 0
            kind_tier = 0
        return (match_tier, kind_tier, n.file_path, n.span.start_line, n.span.start_byte)

    kept.sort(key=_sort_key)
    notes = tuple(
        (pid, _format_collapsed_counts(cnt))
        for pid, cnt in collapsed_by_parent.items()
        if cnt
    )
    return (tuple(kept), notes)


def query_import_and_type_refs(
    reader: SnapshotReader,
    seed_nodes: Sequence[SymbolNode],
    *,
    include_imports: bool,
    include_type_refs: bool,
    sp_clause: str,
    sp_extra: tuple[object, ...],
) -> tuple[list[tuple[str, RelationEdge]], set[str]]:
    """Discover extra incoming symbol-level import_bindings and type_expr references for seed nodes."""
    extra_edges: list[tuple[str, RelationEdge]] = []
    extra_source_ids: set[str] = set()
    seed_by_id = {s.id: s for s in seed_nodes}
    seed_id_set = set(seed_by_id.keys())

    if include_imports and seed_id_set:
        # Match import_bindings rows whose target_ids_json references any seed symbol_id
        for seed in seed_nodes:
            like_pat = f'%"{seed.id}"%'
            imp_rows = reader.query_all(
                "SELECT ib.source_file, ib.local_alias, ib.target_expr, ib.target_ids_json "
                "FROM import_bindings ib "
                "WHERE ib.target_ids_json LIKE ?",
                (like_pat,),
            )
            for row in imp_rows:
                src_file = str(row[0])
                if src_file == seed.file_path:
                    continue
                try:
                    t_ids = json.loads(str(row[3] or "[]"))
                except json.JSONDecodeError:
                    continue
                if seed.id not in t_ids:
                    continue
                file_sym_row = reader.query_one(
                    f"SELECT s.symbol_id FROM symbols s WHERE s.file_path = ? AND s.kind = 'file'{sp_clause} LIMIT 1",
                    (src_file, *sp_extra),
                )
                if file_sym_row is None:
                    continue
                src_id = str(file_sym_row[0])
                if src_id in seed_id_set:
                    continue
                extra_source_ids.add(src_id)
                extra_edges.append(
                    (
                        src_id,
                        RelationEdge(
                            source_id=src_id,
                            target_expr=str(row[2] or seed.name),
                            kind=EdgeKind.IMPORTS,
                            span=Span(0, 0, 1, 0, 1, 0),
                            snippet=f"import {row[1] or seed.name}",
                            status=ResolutionStatus.RESOLVED,
                            resolved_target_ids=(seed.id,),
                        ),
                    )
                )

    if include_type_refs:
        type_seeds = [s for s in seed_nodes if s.kind in _TYPE_REF_SEED_KINDS and len(s.name) >= 2]
        for seed in type_seeds:
            pat = re.compile(rf"\b{re.escape(seed.name)}\b")
            rows = reader.query_all(
                "SELECT s.symbol_id, s.file_path, s.start_byte, s.end_byte, s.start_line, s.start_col, "
                "s.end_line, s.end_col, s.detail_json "
                f"FROM symbols s WHERE s.is_code_domain = 1 AND s.detail_json LIKE '%\"type_expr\"%' "
                f"AND s.detail_json LIKE ?{sp_clause}",
                (f"%{seed.name}%", *sp_extra),
            )
            for r in rows:
                src_id = str(r[0])
                if src_id in seed_id_set:
                    continue
                try:
                    detail = json.loads(str(r[8] or "{}"))
                except json.JSONDecodeError:
                    continue
                t_expr = str(detail.get("type_expr", "") or "")
                if not t_expr or pat.search(t_expr) is None:
                    continue
                extra_source_ids.add(src_id)
                extra_edges.append(
                    (
                        src_id,
                        RelationEdge(
                            source_id=src_id,
                            target_expr=t_expr,
                            kind=EdgeKind.REFERENCES,
                            span=Span(int(str(r[2])), int(str(r[3])), int(str(r[4])), int(str(r[5])), int(str(r[6])), int(str(r[7]))),
                            snippet=f"type: {t_expr}",
                            status=ResolutionStatus.RESOLVED,
                            resolved_target_ids=(seed.id,),
                        ),
                    )
                )

    return (extra_edges, extra_source_ids)
