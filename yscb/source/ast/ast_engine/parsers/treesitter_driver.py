"""Zero-language-branch universal dual-layer Tree-sitter driver (`TreeSitterDriver`)."""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from types import ModuleType
from typing import Optional

from ..grammar_registry import GrammarRegistry, RegisteredLanguage, parse_tree_bytes, run_query_matches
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


_TS_CACHE: list[ModuleType] = []


def _get_ts() -> ModuleType:
    if not _TS_CACHE:
        import tree_sitter as ts

        _TS_CACHE.append(ts)
    return _TS_CACHE[0]


def _node_span(node: object, source_bytes: bytes) -> Span:
    ts = _get_ts()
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
    ts = _get_ts()
    if isinstance(node, ts.Node):
        return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip()
    return ""


def _heading_level_from_node(node: object, source_bytes: bytes) -> int:
    ts = _get_ts()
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
    ts = _get_ts()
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


def _extract_leading_comment_doc(def_node: object, source_bytes: bytes) -> tuple[str, Optional[Span]]:
    ts = _get_ts()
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
    return (clean_doc_summary(_node_text(prev, source_bytes)), _node_span(prev, source_bytes))


def _extract_module_doc(root_node: object, source_bytes: bytes) -> str:
    ts = _get_ts()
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
    ts = _get_ts()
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


def _fast_call_arg_count(call_node: object, comment_starts: Optional[list[int]]) -> Optional[int]:
    """Count call arguments using O(1)/O(log C) C-level named_child_count when no CST comment overlaps arguments."""
    ts = _get_ts()
    if not isinstance(call_node, ts.Node):
        return None
    args_node = call_node.child_by_field_name("arguments")
    if args_node is None:
        for ch in call_node.named_children:
            if ch.type in ("argument_list", "arguments"):
                args_node = ch
                break
    if args_node is None:
        return None
    if comment_starts is not None:
        if not comment_starts:
            return args_node.named_child_count
        idx = bisect.bisect_left(comment_starts, args_node.start_byte)
        if idx >= len(comment_starts) or comment_starts[idx] >= args_node.end_byte:
            return args_node.named_child_count
    cnt = 0
    for ch in args_node.named_children:
        if ch.type not in ("comment", "line_comment", "block_comment"):
            cnt += 1
    return cnt


class TreeSitterDriver:
    """Zero-language-branch Tree-sitter parser and SyntaxRegion extractor."""

    def __init__(self, registry: GrammarRegistry, query_loader: Callable[[str], str]) -> None:
        self._registry = registry
        self._query_loader = query_loader
        self._combined_query_cache: dict[tuple[str, str], Optional[tuple[object, int, int, int]]] = {}

    def _get_combined_query_bundle(
        self,
        grammar_ref: str,
        ts_lang: object,
        q_src: str,
        span_spec: tuple[tuple[str, ...], int, int],
    ) -> Optional[tuple[object, int, int, int]]:
        key = (grammar_ref, q_src)
        if key in self._combined_query_cache:
            return self._combined_query_cache[key]
        ts = _get_ts()
        base_q = self._registry.get_compiled_query(grammar_ref, q_src)
        patterns, n_ign, n_str = span_spec
        if not isinstance(base_q, ts.Query) or not isinstance(ts_lang, ts.Language):
            return self._combined_query_cache.setdefault(key, None)
        base_pat_cnt = base_q.pattern_count
        combined_src = f"{q_src}\n" + "\n".join(patterns)
        try:
            comb_q = ts.Query(ts_lang, combined_src)
        except Exception:
            comb_q = None
        if comb_q is None or comb_q.pattern_count != base_pat_cnt + len(patterns):
            return self._combined_query_cache.setdefault(key, None)
        bundle = (comb_q, base_pat_cnt, base_pat_cnt + n_ign, base_pat_cnt + n_ign + n_str)
        return self._combined_query_cache.setdefault(key, bundle)

    def _primary_grammar_ref(self, lang: RegisteredLanguage, file_path: str) -> str:
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        return lang.grammar_ref_for_extension(ext) if ext else lang.spec.grammar

    def _load_primary_ts_lang(self, lang: RegisteredLanguage, file_path: str) -> tuple[str, object]:
        ref = self._primary_grammar_ref(lang, file_path)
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
        ts = _get_ts()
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
        ts = _get_ts()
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
                slice_bytes = source_bytes[nd.start_byte : nd.end_byte]
                if slice_bytes:
                    inline_tree = parse_tree_bytes(inline_ts_lang, slice_bytes, parser=inline_parser)
                    if isinstance(inline_tree, ts.Tree):
                        base_off = nd.start_byte
                        for q_src, compiled_q in inline_queries:
                            _q, matches = run_query_matches(
                                inline_ts_lang,
                                q_src,
                                inline_tree.root_node,
                                compiled_query=compiled_q,
                                grammar_ref=inline_spec.grammar,
                            )
                            for _pat_idx, cap_map in matches:
                                call_site = cap_map.get("call.site", [None])[0]
                                if isinstance(call_site, ts.Node):
                                    fn_nd = cap_map.get("call.target", cap_map.get("call.name", [None]))[0]
                                    if isinstance(fn_nd, ts.Node):
                                        t_expr = source_bytes[base_off + fn_nd.start_byte : base_off + fn_nd.end_byte].decode("utf-8", errors="replace").strip()
                                        if t_expr:
                                            abs_sb = base_off + call_site.start_byte
                                            abs_eb = base_off + call_site.end_byte
                                            ck = (abs_sb, abs_eb, t_expr)
                                            if ck not in seen_calls:
                                                seen_calls.add(ck)
                                                sp = make_span_from_points(source_bytes, abs_sb, abs_eb, _byte_to_point(line_starts, abs_sb), _byte_to_point(line_starts, abs_eb))
                                                snip = source_bytes[abs_sb:abs_eb].decode("utf-8", errors="replace").strip().splitlines()[0][:140]
                                                raw_calls.append((call_site, t_expr, sp, extract_call_arg_count(call_site), snip))
                                ref_nd = cap_map.get("reference.target", cap_map.get("reference.site", [None]))[0]
                                if isinstance(ref_nd, ts.Node):
                                    abs_sb = base_off + ref_nd.start_byte
                                    abs_eb = base_off + ref_nd.end_byte
                                    t_expr = source_bytes[abs_sb:abs_eb].decode("utf-8", errors="replace").strip()
                                    if t_expr:
                                        rk = (abs_sb, abs_eb, t_expr)
                                        if rk not in seen_refs:
                                            seen_refs.add(rk)
                                            sp = make_span_from_points(source_bytes, abs_sb, abs_eb, _byte_to_point(line_starts, abs_sb), _byte_to_point(line_starts, abs_eb))
                                            raw_refs.append((t_expr, sp, t_expr[:140]))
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
        ts = _get_ts()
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
            if not span_collected and span_spec is not None:
                if not span_spec[0]:
                    span_collected = True
                    compiled_q = self._registry.get_compiled_query(grammar_ref, q_src)
                    _q, matches = run_query_matches(ts_lang, q_src, root_node, compiled_query=compiled_q, grammar_ref=grammar_ref)
                else:
                    bundle = self._get_combined_query_bundle(grammar_ref, ts_lang, q_src, span_spec)
                    if bundle is not None:
                        comb_q, base_pat_cnt, ign_end, str_end = bundle
                        span_collected = True
                        matches = ts.QueryCursor(comb_q).matches(root_node)
                    else:
                        compiled_q = self._registry.get_compiled_query(grammar_ref, q_src)
                        _q, matches = run_query_matches(ts_lang, q_src, root_node, compiled_query=compiled_q, grammar_ref=grammar_ref)
            else:
                compiled_q = self._registry.get_compiled_query(grammar_ref, q_src)
                _q, matches = run_query_matches(ts_lang, q_src, root_node, compiled_query=compiled_q, grammar_ref=grammar_ref)
            ts_node_cls = ts.Node
            for pat_idx, cap_map in matches:
                if base_pat_cnt >= 0 and pat_idx >= base_pat_cnt:
                    if pat_idx < ign_end:
                        nd = cap_map["__yscb_ign"][0]
                        sb = nd.start_byte
                        raw_ign.append((sb, nd.end_byte))
                        comment_starts.append(sb)
                    elif pat_idx < str_end:
                        nd = cap_map["__yscb_str"][0]
                        raw_str_neg.append((nd.start_byte, -nd.end_byte))
                    else:
                        nd = cap_map["__yscb_doc"][0]
                        if is_python_docstring_stmt(nd):
                            raw_ign.append((nd.start_byte, nd.end_byte))
                    continue
                if "call.site" in cap_map and len(cap_map) <= 2 and ("call.target" in cap_map or "call.name" in cap_map):
                    call_site = cap_map["call.site"][0]
                    fn_list = cap_map.get("call.target") or cap_map.get("call.name")
                    if fn_list:
                        fn_nd = fn_list[0]
                        target_expr = source_bytes[fn_nd.start_byte : fn_nd.end_byte].decode("utf-8", errors="replace").strip()
                        if target_expr:
                            cs_sb = call_site.start_byte
                            cs_eb = call_site.end_byte
                            c_key = (cs_sb, cs_eb, target_expr)
                            if c_key not in seen_calls:
                                seen_calls.add(c_key)
                                sp = call_site.start_point
                                ep = call_site.end_point
                                if sp[0] == ep[0]:
                                    c_span = Span(cs_sb, cs_eb, sp[0] + 1, sp[1], ep[0] + 1, ep[1])
                                else:
                                    c_span = make_span_from_points(source_bytes, cs_sb, cs_eb, sp, ep)
                                nl_pos = source_bytes.find(b"\n", cs_sb, cs_eb)
                                line_eb = nl_pos if nl_pos >= 0 else cs_eb
                                snip_eb = line_eb if line_eb <= cs_sb + 564 else cs_sb + 564
                                snip_raw = source_bytes[cs_sb:snip_eb]
                                if snip_raw.endswith(b"\r"):
                                    snip_raw = snip_raw[:-1]
                                snip = snip_raw.decode("utf-8", errors="replace")[:140]
                                raw_calls.append((call_site, target_expr, c_span, -1, snip))
                    continue
                def_kind: Optional[str] = None
                def_node: Optional[ts.Node] = None
                for cap_name, nlist in cap_map.items():
                    if cap_name.startswith("definition.") and nlist and isinstance(nlist[0], ts_node_cls):
                        def_kind = cap_name[11:]
                        def_node = nlist[0]
                        break
                if def_kind is not None and def_node is not None:
                    name_nd = cap_map.get("symbol.name", [None])[0]
                    name_txt = _node_text(name_nd, source_bytes) if name_nd is not None else _node_text(def_node, source_bytes)
                    if not name_txt:
                        continue
                    span = _node_span(def_node, source_bytes)
                    if def_node.type in eof_types and root_node.end_byte > span.end_byte:
                        span = make_span_from_points(
                            source_bytes, def_node.start_byte, root_node.end_byte, def_node.start_point, root_node.end_point
                        )
                    key = (def_kind, def_node.start_byte, def_node.end_byte)
                    if key not in raw_by_key:
                        body_nd = cap_map.get("symbol.body", [None])[0]
                        if body_nd is None:
                            body_nd = def_node.child_by_field_name("body")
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
                        if (
                            def_node.type in eof_types
                            and body_nd is None
                            and header_nd is None
                            and isinstance(name_nd, ts.Node)
                        ):
                            eof_sig_end = name_nd.end_byte
                            tail = source_bytes[eof_sig_end : min(def_node.end_byte, eof_sig_end + 8)]
                            semi_idx = tail.find(b";")
                            if semi_idx >= 0 and b"\n" not in tail[:semi_idx]:
                                eof_sig_end += semi_idx + 1
                        if eof_sig_end is not None:
                            sig = " ".join(
                                source_bytes[def_node.start_byte : eof_sig_end].decode("utf-8", errors="replace").split()
                            )[:240] or name_txt
                        else:
                            sig = (
                                _build_signature_line(header_nd, None, source_bytes, name_txt)
                                if isinstance(header_nd, ts.Node)
                                else _build_signature_line(def_node, body_nd, source_bytes, name_txt)
                            )
                        ret_txt = _node_text(ret_nd, source_bytes).lstrip(":").strip() if ret_nd is not None else ""
                        parts: dict[str, Span] = {}
                        if include_parts:
                            parts["outer"] = span
                            if name_nd is not None:
                                parts["name"] = _node_span(name_nd, source_bytes)
                            if params_nd is not None:
                                parts["parameters"] = _node_span(params_nd, source_bytes)
                            if ret_nd is not None:
                                parts["return_type"] = _node_span(ret_nd, source_bytes)
                            if doc_span is not None:
                                parts["doc"] = doc_span
                            if isinstance(body_nd, ts.Node):
                                parts["body"] = _node_span(body_nd, source_bytes)
                                sig_end = max(def_node.start_byte, body_nd.start_byte)
                                parts["signature"] = _trim_trailing_ws_span(
                                    source_bytes, def_node.start_byte, sig_end, def_node.start_point
                                )
                            elif isinstance(header_nd, ts.Node):
                                parts["signature"] = _trim_trailing_ws_span(
                                    source_bytes, header_nd.start_byte, header_nd.end_byte, header_nd.start_point
                                )
                                if header_nd.end_byte < def_node.end_byte:
                                    parts["body"] = make_span_from_points(
                                        source_bytes, header_nd.end_byte, def_node.end_byte, header_nd.end_point, def_node.end_point
                                    )
                            elif eof_sig_end is not None:
                                parts["signature"] = _trim_trailing_ws_span(
                                    source_bytes, def_node.start_byte, eof_sig_end, def_node.start_point
                                )
                            else:
                                parts["signature"] = _trim_trailing_ws_span(
                                    source_bytes, def_node.start_byte, def_node.end_byte, def_node.start_point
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
                            if isinstance(base_nd, ts.Node):
                                b_txt = _node_text(base_nd, source_bytes)
                                if b_txt:
                                    rel_item = (base_nd.start_byte, b_txt, edge_k)
                                    if rel_item not in entry.base_relations:
                                        entry.base_relations.append(rel_item)
                                    if b_txt not in entry.bases:
                                        entry.bases.append(b_txt)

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

                call_site = cap_map.get("call.site", [None])[0]
                if isinstance(call_site, ts.Node):
                    fn_nd = cap_map.get("call.target", cap_map.get("call.name", [None]))[0]
                    target_expr = _node_text(fn_nd, source_bytes) if fn_nd is not None else ""
                    if target_expr:
                        c_key = (call_site.start_byte, call_site.end_byte, target_expr)
                        if c_key not in seen_calls:
                            seen_calls.add(c_key)
                            c_span = _node_span(call_site, source_bytes)
                            cs_sb = call_site.start_byte
                            cs_eb = call_site.end_byte
                            nl_pos = source_bytes.find(b"\n", cs_sb, cs_eb)
                            line_eb = nl_pos if nl_pos >= 0 else cs_eb
                            snip_eb = line_eb if line_eb <= cs_sb + 564 else cs_sb + 564
                            snip_raw = source_bytes[cs_sb:snip_eb]
                            if snip_raw.endswith(b"\r"):
                                snip_raw = snip_raw[:-1]
                            snip = snip_raw.decode("utf-8", errors="replace")[:140]
                            raw_calls.append((call_site, target_expr, c_span, -1, snip))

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
                arg_count=_fast_call_arg_count(call_nd, resolved_comment_starts) if arg_cnt == -1 else arg_cnt,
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
        for rn in root_nodes:
            if isinstance(rn.detail, (CallableDetail, TypeDetail, ValueDetail)):
                if "exported" in rn.detail.modifiers and rn.name not in exported_names:
                    exported_names.append(rn.name)
        if not has_export_syntax:
            dunder_all = extract_dunder_all_names(root_node, source_bytes)
            if dunder_all is not None:
                exported_names = list(dunder_all)
            else:
                for rn in root_nodes:
                    if isinstance(rn.detail, (CallableDetail, TypeDetail, ValueDetail)):
                        if rn.detail.visibility == "public" and rn.name not in exported_names:
                            exported_names.append(rn.name)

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
        d_hash = compute_decl_sig_hash(imports, is_barrel, exported_names, root_nodes)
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
            exported_names=tuple(exported_names),
            root_nodes=root_nodes,
            imports=tuple(imports),
            outgoing_edges=(*base_edges, *call_edges, *ref_edges),
            regions=regions,
            total_lines=total_lines,
        )
