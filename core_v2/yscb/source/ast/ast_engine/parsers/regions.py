"""Generic `.regions.scm` SyntaxRegion extractor with dual-layer inline grammar support."""

from __future__ import annotations

import bisect
from collections.abc import Callable, Sequence
import re
from types import ModuleType
from typing import Final, Optional

from ..grammar_registry import GrammarRegistry, RegisteredLanguage, parse_tree_bytes, run_query_matches
from ..models import JsonScalar, Span, SyntaxRegion, make_span_from_points

_INLINE_HOST_NODE_TYPES: Final[frozenset[str]] = frozenset({"inline", "pipe_table_cell"})
_REGION_CAP_RE: Final[re.Pattern[str]] = re.compile(r"@region\.([A-Za-z0-9_]+)")
_FAST_MD_INLINE_KINDS: Final[frozenset[str]] = frozenset({"code_span", "link_destination", "html_tag"})
_TS_CACHE: list[ModuleType] = []


def _get_ts() -> ModuleType:
    if not _TS_CACHE:
        import tree_sitter as ts

        _TS_CACHE.append(ts)
    return _TS_CACHE[0]


def _extract_declared_region_kinds(query_sources: Sequence[str]) -> frozenset[str]:
    found: set[str] = set()
    for q_src in query_sources:
        if q_src:
            found.update(_REGION_CAP_RE.findall(q_src))
    return frozenset(found)


def _inline_slice_may_match(
    slice_bytes: bytes,
    *,
    need_code: bool,
    need_link: bool,
    need_html: bool,
) -> bool:
    if need_code and b"`" in slice_bytes:
        return True
    if need_html and b"<" in slice_bytes:
        return True
    if need_link and b"](" in slice_bytes:
        return True
    return False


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
    registry: GrammarRegistry,
    grammar_ref: str,
    ts_lang: object,
    query_sources: tuple[str, ...],
    root_node: object,
    full_source_bytes: bytes,
    line_starts: list[int],
    byte_offset: int,
    kinds_filter: frozenset[str],
    *,
    precompiled: Optional[Sequence[tuple[object, object]]] = None,
) -> list[SyntaxRegion]:
    ts = _get_ts()

    if not isinstance(root_node, ts.Node):
        return []
    regions: list[SyntaxRegion] = []
    seen_keys: set[tuple[str, int, int]] = set()
    query_pairs: list[tuple[object, list[tuple[int, dict[str, list[object]]]]]] = []
    if precompiled is not None:
        for query_obj, cursor_obj in precompiled:
            raw_matches = cursor_obj.matches(root_node)
            query_pairs.append((query_obj, list(raw_matches)))
    else:
        for q_src in query_sources:
            if not q_src.strip():
                continue
            compiled_q = registry.get_compiled_query(grammar_ref, q_src) if grammar_ref else None
            query_obj, matches = run_query_matches(
                ts_lang,
                q_src,
                root_node,
                compiled_query=compiled_q,
                grammar_ref=grammar_ref,
            )
            query_pairs.append((query_obj, matches))
    for query_obj, matches in query_pairs:
        if not isinstance(query_obj, ts.Query):
            continue
        for pat_idx, cap_map in matches:
            settings = query_obj.pattern_settings(pat_idx)
            static_attrs: dict[str, JsonScalar] = {}
            for s_key, s_val in settings.items():
                if s_key.startswith("attr."):
                    attr_name = s_key[5:]
                    static_attrs[attr_name] = s_val if s_val is not None else True

            region_nodes: list[tuple[str, ts.Node]] = []
            attr_nodes: list[tuple[str, ts.Node]] = []
            span_nodes: list[tuple[str, ts.Node]] = []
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
                            attr_nodes.append((a_key, nd))
                elif cap_name.startswith("span."):
                    s_prefix = cap_name[5:]
                    for nd in node_list:
                        if isinstance(nd, ts.Node):
                            span_nodes.append((s_prefix, nd))

            if not region_nodes:
                continue

            per_region_attrs: list[dict[str, JsonScalar]] = [{} for _ in region_nodes]
            if static_attrs:
                if len(region_nodes) == 1:
                    per_region_attrs[0].update(static_attrs)
                else:
                    target_idx = min(
                        range(len(region_nodes)),
                        key=lambda i: (region_nodes[i][1].end_byte - region_nodes[i][1].start_byte, -i),
                    )
                    per_region_attrs[target_idx].update(static_attrs)

            def _owner_region_idx(child_nd: ts.Node) -> Optional[int]:
                best_i: Optional[int] = None
                best_len = -1
                for i, (_rk, r_nd) in enumerate(region_nodes):
                    if r_nd.start_byte <= child_nd.start_byte and child_nd.end_byte <= r_nd.end_byte:
                        r_len = r_nd.end_byte - r_nd.start_byte
                        if best_i is None or r_len < best_len:
                            best_i = i
                            best_len = r_len
                if best_i is None and len(region_nodes) == 1:
                    return 0
                return best_i

            for a_key, a_nd in attr_nodes:
                owner = _owner_region_idx(a_nd)
                if owner is not None and a_key not in per_region_attrs[owner]:
                    sb = byte_offset + a_nd.start_byte
                    eb = byte_offset + a_nd.end_byte
                    per_region_attrs[owner][a_key] = full_source_bytes[sb:eb].decode("utf-8", errors="replace").strip()

            for s_prefix, s_nd in span_nodes:
                owner = _owner_region_idx(s_nd)
                if owner is not None and f"{s_prefix}_start_byte" not in per_region_attrs[owner]:
                    per_region_attrs[owner][f"{s_prefix}_start_byte"] = byte_offset + s_nd.start_byte
                    per_region_attrs[owner][f"{s_prefix}_end_byte"] = byte_offset + s_nd.end_byte

            for idx_r, (r_kind, nd) in enumerate(region_nodes):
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
                regions.append(SyntaxRegion(kind=r_kind, span=span, attributes=per_region_attrs[idx_r]))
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
    primary_grammar_ref: str = "",
) -> tuple[SyntaxRegion, ...]:
    """Extract primary and optional dual-layer inline SyntaxRegions ordered outer-first with parent_index."""
    ts = _get_ts()

    kinds_filter = frozenset(k.strip() for k in kinds if k.strip())
    line_starts = _build_line_starts(source_bytes)
    collected: list[SyntaxRegion] = []
    eff_primary_ref = primary_grammar_ref or lang.spec.grammar

    primary_queries = tuple(query_loader(str(u)) for u in lang.spec.region_query_files)
    if primary_queries:
        primary_kinds = _extract_declared_region_kinds(primary_queries)
        if not kinds_filter or not primary_kinds or not kinds_filter.isdisjoint(primary_kinds):
            collected.extend(
                _extract_regions_single_layer(
                    registry,
                    eff_primary_ref,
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
        inline_queries = tuple(query_loader(str(u)) for u in inline_spec.region_query_files)
        inline_kinds = _extract_declared_region_kinds(inline_queries)
        if not kinds_filter or not inline_kinds or not kinds_filter.isdisjoint(inline_kinds):
            inline_ts_lang = registry.load_ts_language(inline_spec.grammar)
            inline_parser = registry.get_parser(inline_spec.grammar)
            precompiled_inline: list[tuple[object, object]] = []
            for q_src in inline_queries:
                if not q_src.strip():
                    continue
                cq = registry.get_compiled_query(inline_spec.grammar, q_src)
                if isinstance(cq, ts.Query):
                    precompiled_inline.append((cq, ts.QueryCursor(cq)))
            use_fast_byte_guard = bool(inline_kinds) and inline_kinds.issubset(_FAST_MD_INLINE_KINDS)
            wanted_inline = (inline_kinds & kinds_filter) if kinds_filter else inline_kinds
            need_code = "code_span" in wanted_inline
            need_link = "link_destination" in wanted_inline
            need_html = "html_tag" in wanted_inline
            stack: list[ts.Node] = [primary_root]
            while stack:
                nd = stack.pop()
                if nd.type in _INLINE_HOST_NODE_TYPES:
                    slice_bytes = source_bytes[nd.start_byte : nd.end_byte]
                    if slice_bytes and (
                        not use_fast_byte_guard
                        or _inline_slice_may_match(
                            slice_bytes,
                            need_code=need_code,
                            need_link=need_link,
                            need_html=need_html,
                        )
                    ):
                        inline_tree = parse_tree_bytes(inline_ts_lang, slice_bytes, parser=inline_parser)
                        if isinstance(inline_tree, ts.Tree):
                            collected.extend(
                                _extract_regions_single_layer(
                                    registry,
                                    inline_spec.grammar,
                                    inline_ts_lang,
                                    inline_queries,
                                    inline_tree.root_node,
                                    source_bytes,
                                    line_starts,
                                    nd.start_byte,
                                    kinds_filter,
                                    precompiled=precompiled_inline,
                                )
                            )
                    continue
                for ch in reversed(nd.named_children):
                    stack.append(ch)

    return _assign_parent_indices(collected)
