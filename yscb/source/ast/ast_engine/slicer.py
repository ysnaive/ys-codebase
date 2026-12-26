"""L0 outline filter/builder and lossless 8-slot (including SKELETON) source part slicer."""

from __future__ import annotations

from collections.abc import Mapping
import difflib
from typing import Optional

from .models import (
    CallableDetail,
    FileOutline,
    FileSymbolGraph,
    OutlineInput,
    OutlineNode,
    ParsedSelector,
    PartialSiblingHint,
    SectionDetail,
    SlicePartKind,
    Span,
    SymbolNode,
    TypeDetail,
    ValueDetail,
)

from .selector import extract_signature_param_inner, split_top_level_params

_METHOD_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})
_FIELD_KINDS: frozenset[str] = frozenset({"field", "property", "constant", "variable", "event", "macro"})
_PROPERTY_KINDS: frozenset[str] = frozenset({"property"})
_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union", "namespace", "subcircuit"})
_CATEGORY_KIND_SETS: Mapping[str, frozenset[str]] = {
    "methods": _METHOD_KINDS,
    "fields": _FIELD_KINDS,
    "properties": _PROPERTY_KINDS,
    "types": _TYPE_KINDS,
}


def _node_visibility_and_mods(node: SymbolNode) -> tuple[str, tuple[str, ...]]:
    if isinstance(node.detail, (CallableDetail, TypeDetail, ValueDetail)):
        return (node.detail.visibility, node.detail.modifiers)
    return ("public", ())


def _node_signature(node: SymbolNode) -> str:
    if isinstance(node.detail, (CallableDetail, TypeDetail)) and node.detail.signature:
        return node.detail.signature
    if isinstance(node.detail, ValueDetail) and node.detail.type_expr:
        return f"{node.name} : {node.detail.type_expr}"
    if isinstance(node.detail, SectionDetail):
        return f"{'#' * node.detail.level} {node.name}"
    return node.name


def matches_outline_filter_values(
    kind: str,
    visibility: str,
    modifiers: tuple[str, ...],
    req: OutlineInput,
) -> bool:
    """Evaluate OutlineInput visibility/binding/kind filters against raw symbol metadata."""
    if req.visibility is not None:
        if req.visibility == "non-private":
            if visibility == "private":
                return False
        elif visibility != req.visibility:
            return False
    if req.binding is not None:
        is_static = "static" in modifiers
        if req.binding == "static" and not is_static:
            return False
        if req.binding == "non-static" and is_static:
            return False
    if req.kind is not None:
        cats = tuple(p.strip() for p in req.kind.split(",") if p.strip())
        if not any(kind in _CATEGORY_KIND_SETS.get(c, frozenset()) for c in cats):
            return False
    return True


def _matches_outline_filters(node: SymbolNode, req: OutlineInput) -> bool:
    vis, mods = _node_visibility_and_mods(node)
    return matches_outline_filter_values(node.kind, vis, mods, req)


def _build_outline_nodes(
    nodes: tuple[SymbolNode, ...],
    req: OutlineInput,
    partial_siblings_by_fqn: Mapping[str, tuple[PartialSiblingHint, ...]],
    source_file_tag: str = "",
) -> tuple[OutlineNode, ...]:
    out: list[OutlineNode] = []
    for node in nodes:
        filtered_children = _build_outline_nodes(node.children, req, partial_siblings_by_fqn, source_file_tag)
        self_ok = _matches_outline_filters(node, req)
        if not self_ok and not filtered_children:
            continue
        vis, mods = _node_visibility_and_mods(node)
        sibs = partial_siblings_by_fqn.get(node.fqn, ())
        out.append(
            OutlineNode(
                name=node.name,
                fqn=node.fqn,
                kind=node.kind,
                span=node.span,
                signature=_node_signature(node),
                doc_summary=node.doc_summary if req.doc else "",
                visibility=vis,
                modifiers=mods,
                children=filtered_children,
                partial_siblings=sibs,
                source_file=source_file_tag,
            )
        )
    return tuple(out)


def build_file_outline(
    graph: FileSymbolGraph,
    req: OutlineInput,
    *,
    partial_siblings_by_fqn: Optional[Mapping[str, tuple[PartialSiblingHint, ...]]] = None,
) -> FileOutline:
    """Build a filtered Outline view directly from a FileSymbolGraph (pure L0 when merged=False)."""
    sib_map = partial_siblings_by_fqn if partial_siblings_by_fqn is not None else {}
    nodes = _build_outline_nodes(graph.root_nodes, req, sib_map)
    total_lines = graph.total_lines
    if total_lines <= 0 and graph.root_nodes:
        total_lines = max(n.span.end_line for n in graph.root_nodes)
    return FileOutline(
        file_path=graph.file_path,
        language=graph.language,
        module_doc_summary=graph.module_doc_summary if req.doc else "",
        merged=req.merged,
        nodes=nodes,
        total_lines=total_lines,
    )


def _iter_all_symbols(nodes: tuple[SymbolNode, ...]) -> list[SymbolNode]:
    out: list[SymbolNode] = []
    for n in nodes:
        out.append(n)
        if n.children:
            out.extend(_iter_all_symbols(n.children))
    return out


def _find_trailing_paren_open(text: str) -> int:
    """Find matching '(' for trailing ')' in text using backward balanced-paren scan."""
    if not text.endswith(")"):
        return -1
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _extract_sig_param_types(
    signature: str,
    arg_count: int,
    callable_name: str = "",
) -> Optional[tuple[str, ...]]:
    inner_raw = extract_signature_param_inner(signature, callable_name)
    if inner_raw is None:
        return () if arg_count == 0 else None
    inner = inner_raw.strip()
    if not inner:
        return ()
    parts = [seg for seg in split_top_level_params(inner) if seg not in ("/", "*")]
    if len(parts) == arg_count + 1 and parts[0].split(":", 1)[0].strip() in ("self", "cls", "this"):
        parts = parts[1:]
    out: list[str] = []
    for raw_p in parts:
        if ":" in raw_p:
            t_part = raw_p.split(":", 1)[1].split("=", 1)[0].strip()
            out.append(" ".join(t_part.split()))
        else:
            toks = raw_p.split("=", 1)[0].strip().split()
            if len(toks) >= 2:
                out.append(" ".join(toks[:-1]))
            elif toks:
                out.append(toks[0])
    return tuple(out)


def _callable_matches_param_types(node: SymbolNode, want_types: tuple[str, ...]) -> bool:
    if node.kind not in _METHOD_KINDS or not isinstance(node.detail, CallableDetail):
        return False
    norm_want = tuple(" ".join(p.split()) for p in want_types)
    if node.detail.arg_count != len(norm_want):
        return False
    if not norm_want:
        return True
    id_body = node.id.split("#", 1)[0]
    lpar = _find_trailing_paren_open(id_body)
    if lpar >= 0:
        inner = id_body[lpar + 1 : -1].strip()
        id_types = () if not inner else tuple(" ".join(p.split()) for p in split_top_level_params(inner))
        return id_types == norm_want
    sig_types = _extract_sig_param_types(node.detail.signature, node.detail.arg_count, node.name)
    if sig_types is None:
        return False
    return sig_types == norm_want


def find_symbols_in_graph(graph: FileSymbolGraph, sel: ParsedSelector) -> list[SymbolNode]:
    """Deterministically match a ParsedSelector inside a single FileSymbolGraph."""
    all_nodes = _iter_all_symbols(graph.root_nodes)
    exact: list[SymbolNode] = []
    suffix: list[SymbolNode] = []
    qname = sel.qualified_name
    for node in all_nodes:
        if sel.kind_filter is not None:
            if sel.kind_filter == "callable":
                if node.kind not in _METHOD_KINDS:
                    continue
            elif node.kind != sel.kind_filter:
                continue
        if sel.param_types is not None and not _callable_matches_param_types(node, sel.param_types):
            continue
        if node.fqn == qname:
            exact.append(node)
        elif node.name == qname or node.fqn.endswith(f".{qname}") or node.fqn.endswith(f"::{qname}"):
            suffix.append(node)
    candidates = exact if exact else suffix
    if not candidates and sel.param_types is not None and sel.kind_filter != "callable":
        raw_qname = sel.raw.strip()
        if sel.kind_filter is not None and " " in raw_qname:
            raw_qname = raw_qname.split(None, 1)[1].strip()
        if sel.ordinal is not None:
            hash_pos = raw_qname.rfind("#")
            if hash_pos > 0:
                raw_qname = raw_qname[:hash_pos].strip()
        if sel.file_prefix is not None and "::" in raw_qname:
            raw_qname = raw_qname.split("::", 1)[1].strip()
        if raw_qname:
            fb_exact: list[SymbolNode] = []
            fb_suffix: list[SymbolNode] = []
            for node in all_nodes:
                if node.kind in _METHOD_KINDS:
                    continue
                if sel.kind_filter is not None and node.kind != sel.kind_filter:
                    continue
                if node.fqn == raw_qname:
                    fb_exact.append(node)
                elif (
                    node.name == raw_qname
                    or node.fqn.endswith(f".{raw_qname}")
                    or node.fqn.endswith(f"::{raw_qname}")
                ):
                    fb_suffix.append(node)
            candidates = fb_exact if fb_exact else fb_suffix
    if sel.ordinal is not None:
        idx = sel.ordinal - 1
        return [candidates[idx]] if 0 <= idx < len(candidates) else []
    return candidates


def _fmt_line_span(sp: Span) -> str:
    return f"L{sp.start_line}" if sp.start_line == sp.end_line else f"L{sp.start_line}-{sp.end_line}"


def _join_bounded(entries: list[str], budget: int) -> str:
    shown: list[str] = []
    used = 0
    for idx, entry in enumerate(entries):
        add = len(entry) + (2 if shown else 0)
        if shown and used + add > budget:
            shown.append(f"(+{len(entries) - idx} more)")
            break
        shown.append(entry)
        used += add
    return ", ".join(shown)


def suggest_similar_symbols(graph: FileSymbolGraph, qname: str, *, char_budget: int = 1400) -> str:
    """Return a compact mini-outline (with line spans) of available symbols in the missed scope or file."""
    all_nodes = _iter_all_symbols(graph.root_nodes)
    if not all_nodes:
        return ""
    if "." in qname:
        scope, member = qname.rsplit(".", 1)
        scope_prefix = f"{scope}."
        suffix_prefix = f".{scope}."
        scope_node: Optional[SymbolNode] = None
        direct: list[SymbolNode] = []
        for n in all_nodes:
            if n.fqn == scope or n.fqn.endswith(f".{scope}"):
                scope_node = n
            if n.fqn.startswith(scope_prefix) and "." not in n.fqn[len(scope_prefix) :]:
                direct.append(n)
            elif suffix_prefix in n.fqn:
                tail = n.fqn.split(suffix_prefix, 1)[1]
                if "." not in tail:
                    direct.append(n)
        same_member = [n for n in all_nodes if n.name == member and n.fqn != qname]
        if direct:
            header_span = f" ({_fmt_line_span(scope_node.span)})" if scope_node is not None else ""
            lines = [f"Available in {scope}{header_span}:"]
            methods = [f"{n.name}({_fmt_line_span(n.span)})" for n in direct if n.kind in _METHOD_KINDS]
            others = [f"{n.name}({_fmt_line_span(n.span)})" for n in direct if n.kind not in _METHOD_KINDS]
            if methods:
                lines.append(f"    methods: {_join_bounded(methods, int(char_budget * 0.6))}")
            if others:
                lines.append(f"    members: {_join_bounded(others, int(char_budget * 0.3))}")
            if same_member:
                also = [f"{n.fqn}({_fmt_line_span(n.span)})" for n in same_member[:5]]
                lines.append(f"    also matched in file: {', '.join(also)}")
            return "\n".join(lines)
    qlow = qname.lower()
    by_fqn = {n.fqn: n for n in all_nodes}
    fqns = list(by_fqn.keys())
    close_fqns = difflib.get_close_matches(qname, fqns, n=8, cutoff=0.4)
    substr_fqns = [f for f in fqns if qlow in f.lower() and f not in close_fqns]
    top_fqns = [n.fqn for n in graph.root_nodes if n.fqn not in close_fqns and n.fqn not in substr_fqns]
    ordered = close_fqns + substr_fqns + top_fqns
    if not ordered:
        return ""
    formatted = [f"{by_fqn[f].kind} {f}({_fmt_line_span(by_fqn[f].span)})" for f in ordered[:24]]
    return f"Available in '{graph.file_path}':\n    {_join_bounded(formatted, char_budget)}"


def _build_skeleton(source_bytes: bytes, node: SymbolNode) -> tuple[str, Span, tuple[int, ...]]:
    """Fold child callable bodies into '...' while preserving exact 1-based original line numbers."""
    src_text = source_bytes.decode("utf-8", errors="replace")
    all_lines = src_text.splitlines()
    start_ln = max(1, node.span.start_line)
    end_ln = min(len(all_lines), node.span.end_line)

    fold_map: dict[int, tuple[int, str, Optional[int]]] = {}
    for child in _iter_all_symbols(node.children):
        if child.kind not in _METHOD_KINDS:
            continue
        body_sp = child.parts.get("body")
        if body_sp is None:
            continue
        c_start = child.span.start_line
        c_end = child.span.end_line
        if c_start < start_ln or c_end > end_ln or c_start in fold_map:
            continue
        doc_sp = child.parts.get("doc")
        sig_sp = child.parts.get("signature")
        if sig_sp is not None and sig_sp.start_line >= c_start and sig_sp.end_line <= c_end:
            header_end = sig_sp.end_line
            if body_sp.start_line == header_end + 1 and body_sp.start_line <= c_end:
                if all_lines[body_sp.start_line - 1].strip().startswith("{"):
                    header_end = body_sp.start_line
        elif body_sp.start_line > c_start:
            if all_lines[body_sp.start_line - 1].strip().startswith("{"):
                header_end = body_sp.start_line
            else:
                header_end = max(c_start, body_sp.start_line - 1)
        else:
            header_end = c_start
        if doc_sp is not None and doc_sp.start_line >= c_start and doc_sp.end_line <= c_end:
            fold_map[c_start] = (c_end, "with_doc", doc_sp.end_line)
        else:
            fold_map[c_start] = (c_end, "inline", header_end)

    out_lines: list[str] = []
    out_nums: list[int] = []
    ln = start_ln
    while ln <= end_ln:
        if ln in fold_map:
            c_end, mode, anchor_ln = fold_map[ln]
            if mode == "with_doc" and anchor_ln is not None:
                for k in range(ln, min(anchor_ln, c_end) + 1):
                    out_lines.append(all_lines[k - 1])
                    out_nums.append(k)
                if anchor_ln < c_end:
                    doc_line = all_lines[min(anchor_ln, c_end) - 1]
                    indent = doc_line[: len(doc_line) - len(doc_line.lstrip())]
                    ellipsis_ln = min(anchor_ln + 1, c_end)
                    out_lines.append(f"{indent}...")
                    out_nums.append(ellipsis_ln)
            else:
                end_hdr = min(anchor_ln if anchor_ln is not None else ln, c_end)
                for k in range(ln, end_hdr):
                    out_lines.append(all_lines[k - 1])
                    out_nums.append(k)
                header = all_lines[end_hdr - 1].rstrip()
                if header.endswith(":"):
                    out_lines.append(f"{header} ...")
                elif header.endswith("{"):
                    out_lines.append(f"{header} ... }}")
                else:
                    out_lines.append(f"{header} ...")
                out_nums.append(end_hdr)
            ln = c_end + 1
            continue
        out_lines.append(all_lines[ln - 1])
        out_nums.append(ln)
        ln += 1
    return ("\n".join(out_lines), node.span, tuple(out_nums))


def slice_symbol_part(
    source_bytes: bytes,
    node: SymbolNode,
    part: SlicePartKind,
) -> tuple[str, Span, tuple[int, ...]]:
    """Losslessly slice a requested slot from UTF-8 source bytes, returning (content, span, line_numbers)."""
    if part == SlicePartKind.SKELETON:
        return _build_skeleton(source_bytes, node)
    if part == SlicePartKind.OUTER:
        sp = node.parts.get("outer", node.span)
        txt = sp.slice_text(source_bytes).rstrip("\r\n")
        return (txt, sp, ())
    sp_opt = node.parts.get(part.value)
    if sp_opt is None:
        raise ValueError(f"Symbol '{node.id}' has no '{part.value}' part slot.")
    txt = sp_opt.slice_text(source_bytes).rstrip("\r\n")
    return (txt, sp_opt, ())
