"""Zero-language-branch universal dual-layer Tree-sitter driver (`TreeSitterDriver`)."""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Optional

from ..grammar_registry import GrammarRegistry, RegisteredLanguage, get_ts, parse_tree_bytes, run_query_matches
from ..hashing import (
    CstTokenStream,
    build_cst_token_stream,
    build_cst_token_stream_from_spans,
    compute_content_hash,
    compute_cst_semantic_hash,
    compute_decl_sig_hash,
    get_span_query_patterns,
    hash_cst_token_slice,
    is_python_docstring_stmt,
)
from ..models import (
    CallableDetail,
    EdgeKind,
    FileSymbolGraph,
    ImportSpec,
    RelationEdge,
    ResolutionStatus,
    SectionDetail,
    Span,
    SymbolDetail,
    SymbolNode,
    SyntaxRegion,
    TypeDetail,
    ValueDetail,
    make_span_from_points,
)
from .regions import _INLINE_HOST_NODE_TYPES, _byte_to_point, build_line_starts, extract_regions_from_tree
from .ts_helpers import (
    clean_doc_summary,
    extract_call_arg_count,
    extract_dunder_all_names,
    extract_imports_from_node,
    extract_local_export_names,
    extract_modifiers_and_decorators,
    extract_param_types_and_arg_count,
    resolve_out_of_line_name,
    resolve_visibility,
)

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})
_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union", "namespace"})
_VALUE_KINDS: frozenset[str] = frozenset({"field", "property", "constant", "variable", "event", "macro"})
_SECTION_KINDS: frozenset[str] = frozenset({"section", "heading"})


@dataclass
class _RawSymbol:
    """Mutable intermediate symbol builder used only inside a single parse_file call."""

    kind: str
    name: str
    node: object
    span: Span
    doc_summary: str = ""
    signature: str = ""
    return_type: str = ""
    type_expr: str = ""
    param_types: tuple[str, ...] = ()
    arg_count: int = 0
    bases: list[str] = field(default_factory=list)
    base_relations: list[tuple[int, str, EdgeKind]] = field(default_factory=list)
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()
    level: int = 1
    parts: dict[str, Span] = field(default_factory=dict)
    children: list[_RawSymbol] = field(default_factory=list)


def _node_span(node: object, source_bytes: bytes) -> Span:
    ts = get_ts()
    if isinstance(node, ts.Node):
        sp = node.start_point
        ep = node.end_point
        if sp[0] == ep[0]:
            sb = node.start_byte
            eb = node.end_byte
            return Span(sb, eb, sp[0] + 1, sp[1], ep[0] + 1, ep[1])
        return make_span_from_points(source_bytes, node.start_byte, node.end_byte, sp, ep)
    return Span(0, 0, 1, 0, 1, 0)


def _node_text(node: object, source_bytes: bytes) -> str:
    ts = get_ts()
    if isinstance(node, ts.Node):
        return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip()
    return ""


def _heading_level_from_node(node: object, source_bytes: bytes) -> int:
    ts = get_ts()
    if not isinstance(node, ts.Node):
        return 1
    heading_node = node
    if node.type == "section":
        for ch in node.named_children:
            if ch.type in ("atx_heading", "setext_heading"):
                heading_node = ch
                break
    for ch in heading_node.children:
        ct = ch.type
        if ct.startswith("atx_h") and ct.endswith("_marker") and len(ct) >= 13 and ct[5].isdigit():
            return int(ct[5])
        if ct == "setext_h1_underline":
            return 1
        if ct == "setext_h2_underline":
            return 2
    txt = _node_text(heading_node, source_bytes)
    hashes = len(txt) - len(txt.lstrip("#"))
    return max(1, min(6, hashes)) if hashes > 0 else 1


def _trim_trailing_ws_span(
    source_bytes: bytes,
    start_byte: int,
    end_byte: int,
    start_point: tuple[int, int],
) -> Span:
    sb = max(0, min(start_byte, len(source_bytes)))
    eb = max(sb, min(end_byte, len(source_bytes)))
    while eb > sb and source_bytes[eb - 1 : eb] in (b" ", b"\t", b"\r", b"\n"):
        eb -= 1
    seg = source_bytes[sb:eb]
    nl_count = seg.count(b"\n")
    if nl_count == 0:
        end_point = (start_point[0], start_point[1] + (eb - sb))
    else:
        last_nl = seg.rfind(b"\n")
        end_point = (start_point[0] + nl_count, len(seg) - last_nl - 1)
    return make_span_from_points(source_bytes, sb, eb, start_point, end_point)


def _build_signature_line(def_node: object, body_node: object, source_bytes: bytes, fallback_name: str) -> str:
    ts = get_ts()
    if not isinstance(def_node, ts.Node):
        return fallback_name
    end_b = body_node.start_byte if isinstance(body_node, ts.Node) and body_node.start_byte > def_node.start_byte else def_node.end_byte
    raw = source_bytes[def_node.start_byte : end_b].decode("utf-8", errors="replace")
    header_lines = [
        part.strip()
        for part in raw.splitlines()
        if part.strip() and not part.strip().startswith(("#", "//", "/*", "*"))
    ]
    joined = " ".join(header_lines).rstrip(":{").strip()
    return joined[:260] if joined else fallback_name


def _comment_prefix_class(text: str) -> str:
    stripped = text.lstrip()
    if stripped.startswith("/*"):
        return ""
    if stripped.startswith("///"):
        return "///"
    if stripped.startswith("//"):
        return "//"
    if stripped.startswith("#"):
        return "#"
    return ""


def _is_standalone_line_start(start_byte: int, source_bytes: bytes) -> bool:
    line_start = source_bytes.rfind(b"\n", 0, start_byte) + 1
    return not source_bytes[line_start:start_byte].strip()


def _extract_leading_comment_doc(def_node: object, source_bytes: bytes) -> tuple[str, Optional[Span]]:
    ts = get_ts()
    if not isinstance(def_node, ts.Node):
        return ("", None)
    anchor = def_node
    while anchor.parent is not None and anchor.parent.type in (
        "decorated_definition",
        "lexical_declaration",
        "variable_declaration",
        "export_statement",
    ):
        anchor = anchor.parent
    prev = anchor.prev_named_sibling
    if prev is None or "comment" not in prev.type:
        return ("", None)
    if anchor.start_point[0] - prev.end_point[0] > 1:
        return ("", None)
    first = prev
    prefix_cls = _comment_prefix_class(_node_text(prev, source_bytes))
    if prefix_cls and _is_standalone_line_start(prev.start_byte, source_bytes):
        while True:
            cand = first.prev_named_sibling
            if cand is None or "comment" not in cand.type:
                break
            if first.start_point[0] - cand.end_point[0] > 1:
                break
            if not _is_standalone_line_start(cand.start_byte, source_bytes):
                break
            if _comment_prefix_class(_node_text(cand, source_bytes)) != prefix_cls:
                break
            first = cand
    if first is prev:
        return (clean_doc_summary(_node_text(prev, source_bytes)), _node_span(prev, source_bytes))
    raw_block = source_bytes[first.start_byte : prev.end_byte].decode("utf-8", errors="replace")
    block_span = make_span_from_points(source_bytes, first.start_byte, prev.end_byte, first.start_point, prev.end_point)
    return (clean_doc_summary(raw_block), block_span)


def _extract_module_doc(root_node: object, source_bytes: bytes) -> str:
    ts = get_ts()
    if not isinstance(root_node, ts.Node):
        return ""
    for ch in root_node.named_children:
        if "comment" in ch.type:
            summary = clean_doc_summary(_node_text(ch, source_bytes))
            if summary:
                return summary
        if ch.type == "expression_statement" and len(ch.named_children) == 1 and ch.named_children[0].type == "string":
            return clean_doc_summary(_node_text(ch.named_children[0], source_bytes))
        break
    return ""


def _nest_raw_symbols(raw_items: list[_RawSymbol]) -> list[_RawSymbol]:
    """Nest raw symbols by Span containment (outer-first), preserving document order."""
    ordered = sorted(raw_items, key=lambda r: (r.span.start_byte, -r.span.end_byte))
    roots: list[_RawSymbol] = []
    stack: list[_RawSymbol] = []
    for item in ordered:
        if item.kind in _SECTION_KINDS:
            while stack and stack[-1].kind in _SECTION_KINDS and stack[-1].level >= item.level:
                stack.pop()
            if stack and stack[-1].kind in _SECTION_KINDS:
                stack[-1].children.append(item)
            else:
                roots.append(item)
            stack.append(item)
            continue
        while stack and not stack[-1].span.contains(item.span):
            stack.pop()
        if item.kind == "field" and stack and stack[-1].kind in _CALLABLE_KINDS:
            target_type: Optional[_RawSymbol] = None
            for anc in reversed(stack):
                if anc.kind in _TYPE_KINDS:
                    target_type = anc
                    break
            if target_type is not None:
                existing_idx = next(
                    (i for i, ch in enumerate(target_type.children) if ch.kind == "field" and ch.name == item.name),
                    None,
                )
                if existing_idx is None:
                    target_type.children.append(item)
                elif not target_type.children[existing_idx].type_expr and item.type_expr:
                    target_type.children[existing_idx] = item
                continue
        if stack and stack[-1].kind not in _VALUE_KINDS:
            stack[-1].children.append(item)
        else:
            roots.append(item)
        stack.append(item)
    return roots


def _make_symbol_detail(
    raw: _RawSymbol,
    vis: str,
) -> Optional[SymbolDetail]:
    if raw.kind in _CALLABLE_KINDS:
        return CallableDetail(
            signature=raw.signature,
            return_type=raw.return_type,
            arg_count=raw.arg_count,
            visibility=vis,
            modifiers=raw.modifiers,
            decorators=raw.decorators,
        )
    if raw.kind in _TYPE_KINDS:
        return TypeDetail(
            signature=raw.signature,
            bases=tuple(raw.bases),
            visibility=vis,
            modifiers=raw.modifiers,
            decorators=raw.decorators,
        )
    if raw.kind in _VALUE_KINDS:
        return ValueDetail(
            type_expr=raw.type_expr or raw.return_type,
            visibility=vis,
            modifiers=raw.modifiers,
        )
    if raw.kind in _SECTION_KINDS:
        return SectionDetail(level=raw.level)
    return None


def _freeze_symbol_list(
    raw_list: list[_RawSymbol],
    file_path: str,
    lang: RegisteredLanguage,
    source_bytes: bytes,
    parent_scope: tuple[str, ...],
    parent_kind: Optional[str],
    include_parts: bool,
    seen_ids: dict[str, int],
    base_edges: list[RelationEdge],
    token_stream: Optional[CstTokenStream] = None,
) -> tuple[SymbolNode, ...]:
    ts = get_ts()
    sep = lang.spec.scope_rules.separator or "."
    resolved_entries: list[tuple[_RawSymbol, str, tuple[str, ...], str, str]] = []
    callable_fqn_counts: dict[str, int] = {}
    for raw in raw_list:
        kind = raw.kind
        if kind == "function" and parent_kind in ("class", "struct", "interface"):
            kind = "method"
        short_name, eff_scope, kind = resolve_out_of_line_name(raw.name, parent_scope, kind, lang.spec.scope_rules)
        fqn = sep.join((*eff_scope, short_name)) if eff_scope else short_name
        if kind in _CALLABLE_KINDS:
            callable_fqn_counts[fqn] = callable_fqn_counts.get(fqn, 0) + 1
        resolved_entries.append((raw, short_name, eff_scope, kind, fqn))

    frozen_out: list[SymbolNode] = []
    for raw, short_name, eff_scope, kind, fqn in resolved_entries:
        vis = resolve_visibility(
            raw.node,
            source_bytes,
            lang.spec.visibility_rules,
            parent_kind,
            short_name,
            raw.modifiers,
        )
        base_id = f"{file_path}::{fqn}"
        if kind in _CALLABLE_KINDS and callable_fqn_counts.get(fqn, 0) > 1:
            param_sig = ", ".join(raw.param_types)
            base_id = f"{base_id}({param_sig})"
        prev_cnt = seen_ids.get(base_id, 0) + 1
        seen_ids[base_id] = prev_cnt
        sym_id = base_id if prev_cnt == 1 else f"{base_id}#{prev_cnt}"

        child_scope = (*eff_scope, short_name)
        frozen_children = _freeze_symbol_list(
            raw.children,
            file_path,
            lang,
            source_bytes,
            child_scope,
            kind,
            include_parts,
            seen_ids,
            base_edges,
            token_stream,
        )
        ordered_base_rels = sorted(raw.base_relations, key=lambda r: (r[0], r[1]))
        if ordered_base_rels:
            dedup_bases: list[str] = []
            for _sb, b_txt, _ek in ordered_base_rels:
                if b_txt not in dedup_bases:
                    dedup_bases.append(b_txt)
            raw.bases = dedup_bases
        raw.kind = kind
        detail = _make_symbol_detail(raw, vis)
        if token_stream is not None and isinstance(raw.node, ts.Node):
            sym_sem_hash = hash_cst_token_slice(token_stream, raw.node.start_byte, raw.node.end_byte)
        else:
            sym_sem_hash = compute_cst_semantic_hash(raw.node, source_bytes)
        parts_map = dict(raw.parts) if include_parts else {}
        frozen_out.append(
            SymbolNode(
                id=sym_id,
                name=short_name,
                scope_path=eff_scope,
                fqn=fqn,
                kind=kind,
                language=lang.lang_id,
                span=raw.span,
                doc_summary=raw.doc_summary,
                semantic_hash=sym_sem_hash,
                detail=detail,
                parts=parts_map,
                children=frozen_children,
            )
        )
        if ordered_base_rels:
            seen_base_edges: set[tuple[str, EdgeKind]] = set()
            for _sb, base_expr, edge_k in ordered_base_rels:
                bkey = (base_expr, edge_k)
                if bkey in seen_base_edges:
                    continue
                seen_base_edges.add(bkey)
                base_edges.append(
                    RelationEdge(
                        source_id=sym_id,
                        target_expr=base_expr,
                        kind=edge_k,
                        span=raw.span,
                        status=ResolutionStatus.UNRESOLVED,
                    )
                )
    return tuple(frozen_out)


@dataclass(frozen=True, slots=True)
class _SpanLevelIndex:
    """Precomputed start_byte and prefix-max end_byte arrays for O(log N) bisect lookup."""

    nodes: tuple[SymbolNode, ...]
    starts: tuple[int, ...]
    prefix_max_end: tuple[int, ...]
    children: tuple[Optional[_SpanLevelIndex], ...]


def _build_span_level_index(nodes: tuple[SymbolNode, ...]) -> Optional[_SpanLevelIndex]:
    if not nodes:
        return None
    starts: list[int] = []
    prefix_max: list[int] = []
    kids: list[Optional[_SpanLevelIndex]] = []
    cur_max = -1
    for nd in nodes:
        starts.append(nd.span.start_byte)
        if nd.span.end_byte > cur_max:
            cur_max = nd.span.end_byte
        prefix_max.append(cur_max)
        kids.append(_build_span_level_index(nd.children) if nd.children else None)
    return _SpanLevelIndex(nodes, tuple(starts), tuple(prefix_max), tuple(kids))


def _lookup_enclosing_in_index(
    level_idx: Optional[_SpanLevelIndex],
    start_byte: int,
    fallback_file_id: str,
) -> str:
    """Locate the innermost SymbolNode containing start_byte in O(depth * log(siblings))."""
    best = fallback_file_id
    cur = level_idx
    while cur is not None:
        pos = bisect.bisect_right(cur.starts, start_byte) - 1
        if pos < 0 or cur.prefix_max_end[pos] <= start_byte:
            break
        match_idx = -1
        if pos == 0 or cur.prefix_max_end[pos - 1] <= start_byte:
            if start_byte < cur.nodes[pos].span.end_byte:
                match_idx = pos
        else:
            j = pos
            while j >= 0 and cur.prefix_max_end[j] > start_byte:
                if start_byte < cur.nodes[j].span.end_byte:
                    match_idx = j
                j -= 1
        if match_idx < 0:
            break
        best = cur.nodes[match_idx].id
        cur = cur.children[match_idx]
    return best


def _primary_grammar_ref(lang: RegisteredLanguage, file_path: str) -> str:
    ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
    return lang.grammar_ref_for_extension(ext) if ext else lang.spec.grammar


def _extract_call_snippet(source_bytes: bytes, start_byte: int, end_byte: int) -> str:
    nl_pos = source_bytes.find(b"\n", start_byte, end_byte)
    line_eb = nl_pos if nl_pos >= 0 else end_byte
    snip_eb = min(line_eb, start_byte + 564)
    snip_raw = source_bytes[start_byte:snip_eb]
    if snip_raw.endswith(b"\r"):
        snip_raw = snip_raw[:-1]
    return snip_raw.decode("utf-8", errors="replace").strip()[:140]


def _record_call_capture(
    cap_map: dict[str, list[object]],
    source_bytes: bytes,
    raw_calls: list[tuple[object, str, Span, Optional[int], str]],
    seen_calls: set[tuple[int, int, str]],
    *,
    base_offset: int = 0,
    line_starts: Optional[list[int]] = None,
    eager_arg_count: bool = False,
) -> bool:
    """Extract and deduplicate a @call.site + @call.target/@call.name capture into raw_calls."""
    ts = get_ts()
    call_list = cap_map.get("call.site")
    if not call_list or not isinstance(call_list[0], ts.Node):
        return False
    call_site = call_list[0]
    fn_list = cap_map.get("call.target") or cap_map.get("call.name")
    if not fn_list or not isinstance(fn_list[0], ts.Node):
        return False
    fn_nd = fn_list[0]
    abs_fn_sb = base_offset + fn_nd.start_byte
    abs_fn_eb = base_offset + fn_nd.end_byte
    target_expr = source_bytes[abs_fn_sb:abs_fn_eb].decode("utf-8", errors="replace").strip()
    if not target_expr:
        return False
    abs_sb = base_offset + call_site.start_byte
    abs_eb = base_offset + call_site.end_byte
    c_key = (abs_sb, abs_eb, target_expr)
    if c_key in seen_calls:
        return True
    seen_calls.add(c_key)
    if line_starts is not None:
        c_span = make_span_from_points(
            source_bytes,
            abs_sb,
            abs_eb,
            _byte_to_point(line_starts, abs_sb),
            _byte_to_point(line_starts, abs_eb),
        )
    else:
        c_span = _node_span(call_site, source_bytes)
    snip = _extract_call_snippet(source_bytes, abs_sb, abs_eb)
    arg_cnt = extract_call_arg_count(call_site) if eager_arg_count else -1
    raw_calls.append((call_site, target_expr, c_span, arg_cnt, snip))
    return True


def _collect_inline_host_edges(
    inline_ts_lang: object,
    inline_parser: object,
    inline_grammar: str,
    inline_queries: list[tuple[str, object]],
    source_bytes: bytes,
    line_starts: list[int],
    host_start: int,
    host_end: int,
    raw_calls: list[tuple[object, str, Span, Optional[int], str]],
    seen_calls: set[tuple[int, int, str]],
    raw_refs: list[tuple[str, Span, str]],
    seen_refs: set[tuple[int, int, str]],
) -> None:
    """Parse one inline host node slice and collect call/reference edges with absolute file spans."""
    ts = get_ts()
    slice_bytes = source_bytes[host_start:host_end]
    if not slice_bytes:
        return
    inline_tree = parse_tree_bytes(inline_ts_lang, slice_bytes, parser=inline_parser)
    if not isinstance(inline_tree, ts.Tree):
        return
    for q_src, compiled_q in inline_queries:
        _q, matches = run_query_matches(
            inline_ts_lang,
            q_src,
            inline_tree.root_node,
            compiled_query=compiled_q,
            grammar_ref=inline_grammar,
        )
        for _pat_idx, cap_map in matches:
            _record_call_capture(
                cap_map,
                source_bytes,
                raw_calls,
                seen_calls,
                base_offset=host_start,
                line_starts=line_starts,
                eager_arg_count=True,
            )
            ref_list = cap_map.get("reference.target") or cap_map.get("reference.site")
            if not ref_list or not isinstance(ref_list[0], ts.Node):
                continue
            ref_nd = ref_list[0]
            abs_sb = host_start + ref_nd.start_byte
            abs_eb = host_start + ref_nd.end_byte
            t_expr = source_bytes[abs_sb:abs_eb].decode("utf-8", errors="replace").strip()
            if not t_expr:
                continue
            rk = (abs_sb, abs_eb, t_expr)
            if rk in seen_refs:
                continue
            seen_refs.add(rk)
            sp = make_span_from_points(
                source_bytes,
                abs_sb,
                abs_eb,
                _byte_to_point(line_starts, abs_sb),
                _byte_to_point(line_starts, abs_eb),
            )
            raw_refs.append((t_expr, sp, t_expr[:140]))


def _build_symbol_parts(
    def_node: object,
    span: Span,
    name_nd: object,
    body_nd: object,
    header_nd: object,
    params_nd: object,
    ret_nd: object,
    doc_span: Optional[Span],
    eof_sig_end: Optional[int],
    source_bytes: bytes,
) -> dict[str, Span]:
    """Compute lossless L0 part spans for a captured definition node."""
    ts = get_ts()
    parts: dict[str, Span] = {"outer": span}
    if name_nd is not None:
        parts["name"] = _node_span(name_nd, source_bytes)
    if params_nd is not None:
        parts["parameters"] = _node_span(params_nd, source_bytes)
    if ret_nd is not None:
        parts["return_type"] = _node_span(ret_nd, source_bytes)
    if doc_span is not None:
        parts["doc"] = doc_span
    if not isinstance(def_node, ts.Node):
        return parts
    if isinstance(body_nd, ts.Node):
        parts["body"] = _node_span(body_nd, source_bytes)
        sig_end = max(def_node.start_byte, body_nd.start_byte)
        parts["signature"] = _trim_trailing_ws_span(source_bytes, def_node.start_byte, sig_end, def_node.start_point)
    elif isinstance(header_nd, ts.Node):
        parts["signature"] = _trim_trailing_ws_span(source_bytes, header_nd.start_byte, header_nd.end_byte, header_nd.start_point)
        if header_nd.end_byte < def_node.end_byte:
            parts["body"] = make_span_from_points(
                source_bytes, header_nd.end_byte, def_node.end_byte, header_nd.end_point, def_node.end_point
            )
    elif eof_sig_end is not None:
        parts["signature"] = _trim_trailing_ws_span(source_bytes, def_node.start_byte, eof_sig_end, def_node.start_point)
    else:
        parts["signature"] = _trim_trailing_ws_span(source_bytes, def_node.start_byte, def_node.end_byte, def_node.start_point)
    return parts


def _ingest_definition_capture(
    cap_map: dict[str, list[object]],
    root_node: object,
    source_bytes: bytes,
    eof_types: frozenset[str],
    self_aliases: tuple[str, ...],
    include_parts: bool,
    raw_by_key: dict[tuple[str, int, int], _RawSymbol],
) -> None:
    """Ingest a @definition.<kind> capture and any attached base/implements captures."""
    ts = get_ts()
    def_kind: Optional[str] = None
    def_node: Optional[object] = None
    for cap_name, nlist in cap_map.items():
        if cap_name.startswith("definition.") and nlist and isinstance(nlist[0], ts.Node):
            def_kind = cap_name[11:]
            def_node = nlist[0]
            break
    if def_kind is None or not isinstance(def_node, ts.Node):
        return
    name_nd = cap_map.get("symbol.name", [None])[0]
    name_txt = _node_text(name_nd, source_bytes) if name_nd is not None else _node_text(def_node, source_bytes)
    if not name_txt:
        return
    span = _node_span(def_node, source_bytes)
    if isinstance(root_node, ts.Node) and def_node.type in eof_types and root_node.end_byte > span.end_byte:
        span = make_span_from_points(
            source_bytes, def_node.start_byte, root_node.end_byte, def_node.start_point, root_node.end_point
        )
    key = (def_kind, def_node.start_byte, def_node.end_byte)
    if key not in raw_by_key:
        body_nd = cap_map.get("symbol.body", [None])[0] or def_node.child_by_field_name("body")
        header_nd = cap_map.get("symbol.header", [None])[0]
        params_nd = cap_map.get("symbol.parameters", cap_map.get("symbol.signature", [None]))[0]
        ret_nd = cap_map.get("symbol.return_type", [None])[0]
        doc_nd = cap_map.get("symbol.doc", cap_map.get("symbol.docstring", [None]))[0]
        type_nd = cap_map.get("symbol.type_expr", [None])[0]
        doc_summary = clean_doc_summary(_node_text(doc_nd, source_bytes)) if doc_nd is not None else ""
        doc_span = _node_span(doc_nd, source_bytes) if doc_nd is not None else None
        if not doc_summary:
            doc_summary, doc_span = _extract_leading_comment_doc(def_node, source_bytes)
        mods, decs = extract_modifiers_and_decorators(def_node, source_bytes)
        p_types, arg_cnt = extract_param_types_and_arg_count(params_nd, source_bytes, self_aliases)
        eof_sig_end: Optional[int] = None
        if def_node.type in eof_types and body_nd is None and header_nd is None and isinstance(name_nd, ts.Node):
            eof_sig_end = name_nd.end_byte
            tail = source_bytes[eof_sig_end : min(def_node.end_byte, eof_sig_end + 8)]
            semi_idx = tail.find(b";")
            if semi_idx >= 0 and b"\n" not in tail[:semi_idx]:
                eof_sig_end += semi_idx + 1
        if eof_sig_end is not None:
            sig = " ".join(source_bytes[def_node.start_byte : eof_sig_end].decode("utf-8", errors="replace").split())[:240] or name_txt
        elif isinstance(header_nd, ts.Node):
            sig = _build_signature_line(header_nd, None, source_bytes, name_txt)
        else:
            sig = _build_signature_line(def_node, body_nd, source_bytes, name_txt)
        ret_txt = _node_text(ret_nd, source_bytes).lstrip(":").strip() if ret_nd is not None else ""
        parts = (
            _build_symbol_parts(def_node, span, name_nd, body_nd, header_nd, params_nd, ret_nd, doc_span, eof_sig_end, source_bytes)
            if include_parts
            else {}
        )
        raw_by_key[key] = _RawSymbol(
            kind="section" if def_kind == "heading" else def_kind,
            name=name_txt,
            node=def_node,
            span=span,
            doc_summary=doc_summary,
            signature=sig,
            return_type=ret_txt,
            type_expr=_node_text(type_nd, source_bytes).lstrip(":").strip() if type_nd is not None else ret_txt,
            param_types=p_types,
            arg_count=arg_cnt,
            modifiers=mods,
            decorators=decs,
            level=_heading_level_from_node(def_node, source_bytes) if def_kind in _SECTION_KINDS else 1,
            parts=parts,
        )
    entry = raw_by_key[key]
    for cap_k, edge_k in (
        ("symbol.base", EdgeKind.INHERITS),
        ("reference.inherits", EdgeKind.INHERITS),
        ("symbol.implements", EdgeKind.IMPLEMENTS),
        ("reference.implements", EdgeKind.IMPLEMENTS),
    ):
        for base_nd in cap_map.get(cap_k, ()):
            if not isinstance(base_nd, ts.Node):
                continue
            b_txt = _node_text(base_nd, source_bytes)
            if not b_txt:
                continue
            rel_item = (base_nd.start_byte, b_txt, edge_k)
            if rel_item not in entry.base_relations:
                entry.base_relations.append(rel_item)
            if b_txt not in entry.bases:
                entry.bases.append(b_txt)


def _ingest_import_export_captures(
    cap_map: dict[str, list[object]],
    source_bytes: bytes,
    imports: list[ImportSpec],
    seen_imports: set[tuple[str, str, int]],
    exported_names: list[str],
) -> None:
    """Ingest @import.stmt and @export.stmt captures into deduplicated imports and exported_names."""
    for imp_nd in cap_map.get("import.stmt", ()):
        for spec in extract_imports_from_node(imp_nd, source_bytes):
            ikey = (spec.local_alias, spec.target_expr, spec.span.start_byte)
            if ikey not in seen_imports:
                seen_imports.add(ikey)
                imports.append(spec)
    for exp_nd in cap_map.get("export.stmt", ()):
        for spec in extract_imports_from_node(exp_nd, source_bytes):
            ikey = (spec.local_alias, spec.target_expr, spec.span.start_byte)
            if ikey not in seen_imports:
                seen_imports.add(ikey)
                imports.append(spec)
                if spec.local_alias and spec.local_alias not in exported_names:
                    exported_names.append(spec.local_alias)
        for local_exp in extract_local_export_names(exp_nd, source_bytes):
            if local_exp not in exported_names:
                exported_names.append(local_exp)


def _collect_exported_names(
    root_node: object,
    root_nodes: tuple[SymbolNode, ...],
    source_bytes: bytes,
    exported_names: list[str],
    has_export_syntax: bool,
) -> tuple[str, ...]:
    """Finalize exported symbol names from modifiers, explicit __all__, or public top-level fallback."""
    out = list(exported_names)
    for rn in root_nodes:
        if isinstance(rn.detail, (CallableDetail, TypeDetail, ValueDetail)):
            if "exported" in rn.detail.modifiers and rn.name not in out:
                out.append(rn.name)
    if not has_export_syntax:
        dunder_all = extract_dunder_all_names(root_node, source_bytes)
        if dunder_all is not None:
            return tuple(dunder_all)
        for rn in root_nodes:
            if isinstance(rn.detail, (CallableDetail, TypeDetail, ValueDetail)):
                if rn.detail.visibility == "public" and rn.name not in out:
                    out.append(rn.name)
    return tuple(out)


class TreeSitterDriver:
    """Zero-language-branch Tree-sitter parser and SyntaxRegion extractor."""

    def __init__(self, registry: GrammarRegistry, query_loader: Callable[[str], str]) -> None:
        self._registry = registry
        self._query_loader = query_loader

    def _load_primary_ts_lang(self, lang: RegisteredLanguage, file_path: str) -> tuple[str, object]:
        ref = _primary_grammar_ref(lang, file_path)
        return (ref, self._registry.load_ts_language(ref))

    def extract_regions(
        self,
        lang: RegisteredLanguage,
        file_path: str,
        source_bytes: bytes,
        *,
        kinds: tuple[str, ...] = (),
    ) -> tuple[SyntaxRegion, ...]:
        """Fast L0 region-only path skipping symbol tree construction and post_parse_tasks."""
        ts = get_ts()
        grammar_ref, ts_lang = self._load_primary_ts_lang(lang, file_path)
        parser = self._registry.get_parser(grammar_ref)
        tree = parse_tree_bytes(ts_lang, source_bytes, parser=parser)
        if not isinstance(tree, ts.Tree):
            return ()
        return extract_regions_from_tree(
            self._registry,
            self._query_loader,
            lang,
            ts_lang,
            tree.root_node,
            source_bytes,
            kinds=kinds,
            primary_grammar_ref=grammar_ref,
        )

    def _collect_inline_query_edges(
        self,
        lang: RegisteredLanguage,
        root_node: object,
        source_bytes: bytes,
        raw_calls: list[tuple[object, str, Span, Optional[int], str]],
        seen_calls: set[tuple[int, int, str]],
        raw_refs: list[tuple[str, Span, str]],
        seen_refs: set[tuple[int, int, str]],
    ) -> None:
        """Execute optional InlineGrammarSpec.query_files over inline host nodes with absolute file spans."""
        ts = get_ts()
        inline_spec = lang.spec.inline
        if inline_spec is None or not inline_spec.grammar or not inline_spec.query_files or not isinstance(root_node, ts.Node):
            return
        inline_ts_lang = self._registry.load_ts_language(inline_spec.grammar)
        inline_parser = self._registry.get_parser(inline_spec.grammar)
        inline_queries = [
            (q_src, self._registry.get_compiled_query(inline_spec.grammar, q_src))
            for u in inline_spec.query_files
            for q_src in (self._query_loader(str(u)),)
            if q_src.strip()
        ]
        if not inline_queries:
            return
        line_starts = build_line_starts(source_bytes)
        stack: list[ts.Node] = [root_node]
        while stack:
            nd = stack.pop()
            if nd.type in _INLINE_HOST_NODE_TYPES:
                _collect_inline_host_edges(
                    inline_ts_lang,
                    inline_parser,
                    inline_spec.grammar,
                    inline_queries,
                    source_bytes,
                    line_starts,
                    nd.start_byte,
                    nd.end_byte,
                    raw_calls,
                    seen_calls,
                    raw_refs,
                    seen_refs,
                )
                continue
            for ch in reversed(nd.named_children):
                stack.append(ch)

    def parse_file(
        self,
        lang: RegisteredLanguage,
        file_path: str,
        source_bytes: bytes,
        *,
        include_parts: bool = False,
        include_regions: bool = False,
        region_kinds: tuple[str, ...] = (),
    ) -> FileSymbolGraph:
        """Parse a single file into an immutable FileSymbolGraph using only declarative LanguageSpec rules."""
        ts = get_ts()
        norm_path = file_path.replace("\\", "/")
        grammar_ref, ts_lang = self._load_primary_ts_lang(lang, norm_path)
        parser = self._registry.get_parser(grammar_ref)
        tree = parse_tree_bytes(ts_lang, source_bytes, parser=parser)
        if not isinstance(tree, ts.Tree):
            c_hash = compute_content_hash(source_bytes)
            return FileSymbolGraph(norm_path, lang.lang_id, c_hash, c_hash, c_hash)
        root_node = tree.root_node
        eof_types = frozenset(lang.spec.scope_rules.eof_container_nodes)
        self_aliases = lang.spec.receiver_aliases.self_aliases

        raw_by_key: dict[tuple[str, int, int], _RawSymbol] = {}
        imports: list[ImportSpec] = []
        seen_imports: set[tuple[str, str, int]] = set()
        raw_calls: list[tuple[object, str, Span, Optional[int], str]] = []
        seen_calls: set[tuple[int, int, str]] = set()
        raw_refs: list[tuple[str, Span, str]] = []
        seen_refs: set[tuple[int, int, str]] = set()
        exported_names: list[str] = []
        has_export_syntax = False
        span_spec = get_span_query_patterns(ts_lang)
        span_collected = False
        raw_ign: list[tuple[int, int]] = []
        raw_str_neg: list[tuple[int, int]] = []
        comment_starts: list[int] = []

        for q_uri in lang.spec.query_files:
            q_src = self._query_loader(str(q_uri))
            if not q_src.strip():
                continue
            if "@export.stmt" in q_src:
                has_export_syntax = True
            base_pat_cnt = -1
            ign_end = -1
            str_end = -1
            if not span_collected and span_spec is not None and span_spec[0]:
                bundle = self._registry.get_combined_query_bundle(grammar_ref, ts_lang, q_src, span_spec)
                if bundle is not None:
                    comb_q, base_pat_cnt, ign_end, str_end = bundle
                    span_collected = True
                    matches = ts.QueryCursor(comb_q).matches(root_node)
                else:
                    compiled_q = self._registry.get_compiled_query(grammar_ref, q_src)
                    _q, matches = run_query_matches(ts_lang, q_src, root_node, compiled_query=compiled_q, grammar_ref=grammar_ref)
            else:
                if not span_collected and span_spec is not None and not span_spec[0]:
                    span_collected = True
                compiled_q = self._registry.get_compiled_query(grammar_ref, q_src)
                _q, matches = run_query_matches(ts_lang, q_src, root_node, compiled_query=compiled_q, grammar_ref=grammar_ref)
            for pat_idx, cap_map in matches:
                if base_pat_cnt >= 0 and pat_idx >= base_pat_cnt:
                    if pat_idx < ign_end:
                        nd = cap_map["__yscb_ign"][0]
                        raw_ign.append((nd.start_byte, nd.end_byte))
                        comment_starts.append(nd.start_byte)
                    elif pat_idx < str_end:
                        nd = cap_map["__yscb_str"][0]
                        raw_str_neg.append((nd.start_byte, -nd.end_byte))
                    else:
                        nd = cap_map["__yscb_doc"][0]
                        if is_python_docstring_stmt(nd):
                            raw_ign.append((nd.start_byte, nd.end_byte))
                    continue
                if "call.site" in cap_map and len(cap_map) <= 2 and ("call.target" in cap_map or "call.name" in cap_map):
                    _record_call_capture(cap_map, source_bytes, raw_calls, seen_calls)
                    continue
                _ingest_definition_capture(cap_map, root_node, source_bytes, eof_types, self_aliases, include_parts, raw_by_key)
                _ingest_import_export_captures(cap_map, source_bytes, imports, seen_imports, exported_names)
                _record_call_capture(cap_map, source_bytes, raw_calls, seen_calls)

        self._collect_inline_query_edges(lang, root_node, source_bytes, raw_calls, seen_calls, raw_refs, seen_refs)
        nested_raw = _nest_raw_symbols(list(raw_by_key.values()))
        if span_collected:
            comment_starts.sort()
            token_stream: Optional[CstTokenStream] = build_cst_token_stream_from_spans(
                root_node.start_byte,
                root_node.end_byte,
                source_bytes,
                raw_ign,
                raw_str_neg,
            )
            resolved_comment_starts: Optional[list[int]] = comment_starts
        else:
            token_stream = build_cst_token_stream(root_node, source_bytes, ts_lang=ts_lang)
            resolved_comment_starts = None
        base_edges: list[RelationEdge] = []
        seen_ids: dict[str, int] = {}
        root_nodes = _freeze_symbol_list(
            nested_raw, norm_path, lang, source_bytes, (), None, include_parts, seen_ids, base_edges, token_stream
        )
        file_scope_id = f"{norm_path}::__file__"
        span_idx = _build_span_level_index(root_nodes)
        call_edges = [
            RelationEdge(
                source_id=_lookup_enclosing_in_index(span_idx, c_span.start_byte, file_scope_id),
                target_expr=t_expr,
                kind=EdgeKind.CALLS,
                span=c_span,
                arg_count=extract_call_arg_count(call_nd, resolved_comment_starts) if arg_cnt == -1 else arg_cnt,
                snippet=snip,
                status=ResolutionStatus.UNRESOLVED,
            )
            for call_nd, t_expr, c_span, arg_cnt, snip in raw_calls
        ]
        ref_edges = [
            RelationEdge(
                source_id=_lookup_enclosing_in_index(span_idx, r_span.start_byte, file_scope_id),
                target_expr=t_expr,
                kind=EdgeKind.REFERENCES,
                span=r_span,
                snippet=snip,
                status=ResolutionStatus.UNRESOLVED,
            )
            for t_expr, r_span, snip in raw_refs
        ]
        final_exported = _collect_exported_names(root_node, root_nodes, source_bytes, exported_names, has_export_syntax)

        fname = PurePosixPath(norm_path).name
        is_barrel = fname in lang.spec.barrel_filenames
        regions = (
            extract_regions_from_tree(
                self._registry,
                self._query_loader,
                lang,
                ts_lang,
                root_node,
                source_bytes,
                kinds=region_kinds,
                primary_grammar_ref=grammar_ref,
            )
            if include_regions
            else ()
        )
        c_hash = compute_content_hash(source_bytes)
        d_hash = compute_decl_sig_hash(imports, is_barrel, final_exported, root_nodes)
        s_hash = (
            token_stream.full_hash()
            if token_stream is not None
            else compute_cst_semantic_hash(root_node, source_bytes, ts_lang=ts_lang)
        )
        total_lines = source_bytes.count(b"\n") + (1 if source_bytes and not source_bytes.endswith(b"\n") else 0)
        return FileSymbolGraph(
            file_path=norm_path,
            language=lang.lang_id,
            content_hash=c_hash,
            decl_sig_hash=d_hash,
            semantic_hash=s_hash,
            module_doc_summary=_extract_module_doc(root_node, source_bytes),
            is_barrel=is_barrel,
            exported_names=final_exported,
            root_nodes=root_nodes,
            imports=tuple(imports),
            outgoing_edges=(*base_edges, *call_edges, *ref_edges),
            regions=regions,
            total_lines=total_lines,
        )
