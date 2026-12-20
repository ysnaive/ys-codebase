"""Generic `.regions.scm` SyntaxRegion extractor with dual-layer inline grammar support."""

from __future__ import annotations

import bisect
from collections.abc import Callable
from typing import Optional

from ..grammar_registry import GrammarRegistry, RegisteredLanguage, parse_tree_bytes, run_query_matches
from ..models import JsonScalar, Span, SyntaxRegion, make_span_from_points

_INLINE_HOST_NODE_TYPES: frozenset[str] = frozenset({"inline", "pipe_table_cell"})


def _build_line_starts(source_bytes: bytes) -> list[int]:
    starts = [0]
    pos = 0
    while True:
        idx = source_bytes.find(b"\n", pos)
        if idx < 0:
            break
        starts.append(idx + 1)
        pos = idx + 1
    return starts


def _byte_to_point(line_starts: list[int], byte_offset: int) -> tuple[int, int]:
    idx = bisect.bisect_right(line_starts, byte_offset) - 1
    if idx < 0:
        idx = 0
    return (idx, byte_offset - line_starts[idx])


def _extract_regions_single_layer(
    ts_lang: object,
    query_sources: tuple[str, ...],
    root_node: object,
    full_source_bytes: bytes,
    line_starts: list[int],
    byte_offset: int,
    kinds_filter: frozenset[str],
) -> list[SyntaxRegion]:
    import tree_sitter as ts

    if not isinstance(root_node, ts.Node):
        return []
    regions: list[SyntaxRegion] = []
    seen_keys: set[tuple[str, int, int]] = set()
    for q_src in query_sources:
        if not q_src.strip():
            continue
        query_obj, matches = run_query_matches(ts_lang, q_src, root_node)
        if not isinstance(query_obj, ts.Query):
            continue
        for pat_idx, cap_map in matches:
            settings = query_obj.pattern_settings(pat_idx)
            static_attrs: dict[str, JsonScalar] = {}
            for s_key, s_val in settings.items():
                if s_key.startswith("attr."):
                    attr_name = s_key[5:]
                    static_attrs[attr_name] = s_val if s_val is not None else True

            dyn_attrs: dict[str, JsonScalar] = dict(static_attrs)
            region_nodes: list[tuple[str, ts.Node]] = []
            for cap_name, node_list in cap_map.items():
                if cap_name.startswith("region."):
                    r_kind = cap_name[7:]
                    for nd in node_list:
                        if isinstance(nd, ts.Node):
                            region_nodes.append((r_kind, nd))
                elif cap_name.startswith("attr."):
                    a_key = cap_name[5:]
                    for nd in node_list:
                        if isinstance(nd, ts.Node):
                            sb = byte_offset + nd.start_byte
                            eb = byte_offset + nd.end_byte
                            dyn_attrs[a_key] = full_source_bytes[sb:eb].decode("utf-8", errors="replace").strip()
                            break
                elif cap_name.startswith("span."):
                    s_prefix = cap_name[5:]
                    for nd in node_list:
                        if isinstance(nd, ts.Node):
                            dyn_attrs[f"{s_prefix}_start_byte"] = byte_offset + nd.start_byte
                            dyn_attrs[f"{s_prefix}_end_byte"] = byte_offset + nd.end_byte
                            break

            for r_kind, nd in region_nodes:
                if kinds_filter and r_kind not in kinds_filter:
                    continue
                abs_sb = byte_offset + nd.start_byte
                abs_eb = byte_offset + nd.end_byte
                dedup_key = (r_kind, abs_sb, abs_eb)
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                sp_start = _byte_to_point(line_starts, abs_sb)
                sp_end = _byte_to_point(line_starts, abs_eb)
                span = make_span_from_points(full_source_bytes, abs_sb, abs_eb, sp_start, sp_end)
                regions.append(SyntaxRegion(kind=r_kind, span=span, attributes=dict(dyn_attrs)))
    return regions


def _assign_parent_indices(regions: list[SyntaxRegion]) -> tuple[SyntaxRegion, ...]:
    """Sort regions outer-first by (start_byte, -end_byte) and assign direct enclosing parent_index."""
    ordered = sorted(regions, key=lambda r: (r.span.start_byte, -r.span.end_byte, r.kind))
    result: list[SyntaxRegion] = []
    stack: list[tuple[int, Span]] = []
    for idx, reg in enumerate(ordered):
        while stack and not stack[-1][1].contains(reg.span):
            stack.pop()
        parent_idx: Optional[int] = stack[-1][0] if stack else None
        result.append(
            SyntaxRegion(
                kind=reg.kind,
                span=reg.span,
                attributes=reg.attributes,
                parent_index=parent_idx,
            )
        )
        stack.append((idx, reg.span))
    return tuple(result)


def extract_regions_from_tree(
    registry: GrammarRegistry,
    query_loader: Callable[[str], str],
    lang: RegisteredLanguage,
    primary_ts_lang: object,
    primary_root: object,
    source_bytes: bytes,
    *,
    kinds: tuple[str, ...] = (),
) -> tuple[SyntaxRegion, ...]:
    """Extract primary and optional dual-layer inline SyntaxRegions ordered outer-first with parent_index."""
    import tree_sitter as ts

    kinds_filter = frozenset(k.strip() for k in kinds if k.strip())
    line_starts = _build_line_starts(source_bytes)
    collected: list[SyntaxRegion] = []

    primary_queries = tuple(query_loader(str(u)) for u in lang.spec.region_query_files)
    if primary_queries:
        collected.extend(
            _extract_regions_single_layer(
                primary_ts_lang,
                primary_queries,
                primary_root,
                source_bytes,
                line_starts,
                0,
                kinds_filter,
            )
        )

    inline_spec = lang.spec.inline
    if inline_spec is not None and inline_spec.grammar and inline_spec.region_query_files and isinstance(primary_root, ts.Node):
        inline_ts_lang = registry.load_ts_language(inline_spec.grammar)
        inline_queries = tuple(query_loader(str(u)) for u in inline_spec.region_query_files)
        stack: list[ts.Node] = [primary_root]
        while stack:
            nd = stack.pop()
            if nd.type in _INLINE_HOST_NODE_TYPES:
                slice_bytes = source_bytes[nd.start_byte : nd.end_byte]
                if slice_bytes:
                    inline_tree = parse_tree_bytes(inline_ts_lang, slice_bytes)
                    if isinstance(inline_tree, ts.Tree):
                        collected.extend(
                            _extract_regions_single_layer(
                                inline_ts_lang,
                                inline_queries,
                                inline_tree.root_node,
                                source_bytes,
                                line_starts,
                                nd.start_byte,
                                kinds_filter,
                            )
                        )
                continue
            for ch in reversed(nd.named_children):
                stack.append(ch)

    return _assign_parent_indices(collected)
