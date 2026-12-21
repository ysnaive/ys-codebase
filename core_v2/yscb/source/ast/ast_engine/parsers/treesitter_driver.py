"""Zero-language-branch universal dual-layer Tree-sitter driver (`TreeSitterDriver`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Optional

from ..grammar_registry import GrammarRegistry, RegisteredLanguage, parse_tree_bytes, run_query_matches
from ..hashing import compute_content_hash, compute_cst_semantic_hash, compute_decl_sig_hash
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
from .regions import extract_regions_from_tree
from .ts_helpers import (
    clean_doc_summary,
    extract_call_arg_count,
    extract_imports_from_node,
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
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()
    level: int = 1
    parts: dict[str, Span] = field(default_factory=dict)
    children: list[_RawSymbol] = field(default_factory=list)


def _node_span(node: object, source_bytes: bytes) -> Span:
    import tree_sitter as ts

    if isinstance(node, ts.Node):
        return make_span_from_points(source_bytes, node.start_byte, node.end_byte, node.start_point, node.end_point)
    return Span(0, 0, 1, 0, 1, 0)


def _node_text(node: object, source_bytes: bytes) -> str:
    import tree_sitter as ts

    if isinstance(node, ts.Node):
        return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip()
    return ""


def _heading_level_from_node(node: object, source_bytes: bytes) -> int:
    import tree_sitter as ts

    if not isinstance(node, ts.Node):
        return 1
    for ch in node.children:
        ct = ch.type
        if ct.startswith("atx_h") and ct.endswith("_marker") and len(ct) >= 13 and ct[5].isdigit():
            return int(ct[5])
        if ct == "setext_h1_underline":
            return 1
        if ct == "setext_h2_underline":
            return 2
    txt = _node_text(node, source_bytes)
    hashes = len(txt) - len(txt.lstrip("#"))
    return max(1, min(6, hashes)) if hashes > 0 else 1


def _build_signature_line(def_node: object, body_node: object, source_bytes: bytes, fallback_name: str) -> str:
    import tree_sitter as ts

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
    import tree_sitter as ts

    if not isinstance(def_node, ts.Node):
        return ("", None)
    anchor = def_node.parent if (def_node.parent is not None and def_node.parent.type in ("decorated_definition", "export_statement")) else def_node
    prev = anchor.prev_named_sibling
    if prev is None or "comment" not in prev.type:
        return ("", None)
    if anchor.start_point[0] - prev.end_point[0] > 1:
        return ("", None)
    return (clean_doc_summary(_node_text(prev, source_bytes)), _node_span(prev, source_bytes))


def _extract_module_doc(root_node: object, source_bytes: bytes) -> str:
    import tree_sitter as ts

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
) -> tuple[SymbolNode, ...]:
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
        )
        raw.kind = kind
        detail = _make_symbol_detail(raw, vis)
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
        if raw.bases:
            for base_expr in raw.bases:
                edge_k = EdgeKind.IMPLEMENTS if kind == "interface" else EdgeKind.INHERITS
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


def _find_enclosing_symbol_id(
    roots: tuple[SymbolNode, ...],
    start_byte: int,
    fallback_file_id: str,
) -> str:
    """Locate the innermost SymbolNode containing start_byte, else fallback to file scope."""
    best = fallback_file_id
    cur_list = roots
    while cur_list:
        matched: Optional[SymbolNode] = None
        for node in cur_list:
            if node.span.start_byte <= start_byte < node.span.end_byte:
                matched = node
                break
        if matched is None:
            break
        best = matched.id
        cur_list = matched.children
    return best


class TreeSitterDriver:
    """Zero-language-branch Tree-sitter parser and SyntaxRegion extractor."""

    def __init__(self, registry: GrammarRegistry, query_loader: Callable[[str], str]) -> None:
        self._registry = registry
        self._query_loader = query_loader

    def _load_primary_ts_lang(self, lang: RegisteredLanguage, file_path: str) -> object:
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        ref = lang.grammar_ref_for_extension(ext) if ext else lang.spec.grammar
        return self._registry.load_ts_language(ref)

    def extract_regions(
        self,
        lang: RegisteredLanguage,
        file_path: str,
        source_bytes: bytes,
        *,
        kinds: tuple[str, ...] = (),
    ) -> tuple[SyntaxRegion, ...]:
        """Fast L0 region-only path skipping symbol tree construction and post_parse_tasks."""
        import tree_sitter as ts

        ts_lang = self._load_primary_ts_lang(lang, file_path)
        tree = parse_tree_bytes(ts_lang, source_bytes)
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
        )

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
        import tree_sitter as ts

        norm_path = file_path.replace("\\", "/")
        ts_lang = self._load_primary_ts_lang(lang, norm_path)
        tree = parse_tree_bytes(ts_lang, source_bytes)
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
        exported_names: list[str] = []

        for q_uri in lang.spec.query_files:
            q_src = self._query_loader(str(q_uri))
            if not q_src.strip():
                continue
            _q, matches = run_query_matches(ts_lang, q_src, root_node)
            for _pat_idx, cap_map in matches:
                def_kind: Optional[str] = None
                def_node: Optional[ts.Node] = None
                for cap_name, nlist in cap_map.items():
                    if cap_name.startswith("definition.") and nlist and isinstance(nlist[0], ts.Node):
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
                        sig = _build_signature_line(def_node, body_nd, source_bytes, name_txt)
                        ret_txt = _node_text(ret_nd, source_bytes).lstrip(":").strip() if ret_nd is not None else ""
                        parts: dict[str, Span] = {"outer": span}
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
                            parts["signature"] = make_span_from_points(
                                source_bytes, def_node.start_byte, sig_end, def_node.start_point, body_nd.start_point
                            )
                        else:
                            parts["signature"] = span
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
                    for base_nd in cap_map.get("symbol.base", ()):
                        b_txt = _node_text(base_nd, source_bytes)
                        if b_txt and b_txt not in entry.bases:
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

                call_site = cap_map.get("call.site", [None])[0]
                if isinstance(call_site, ts.Node):
                    fn_nd = cap_map.get("call.target", cap_map.get("call.name", [None]))[0]
                    target_expr = _node_text(fn_nd, source_bytes) if fn_nd is not None else ""
                    if target_expr:
                        c_key = (call_site.start_byte, call_site.end_byte, target_expr)
                        if c_key not in seen_calls:
                            seen_calls.add(c_key)
                            c_span = _node_span(call_site, source_bytes)
                            snip = _node_text(call_site, source_bytes).splitlines()[0][:140]
                            raw_calls.append((call_site, target_expr, c_span, extract_call_arg_count(call_site), snip))

        nested_raw = _nest_raw_symbols(list(raw_by_key.values()))
        base_edges: list[RelationEdge] = []
        seen_ids: dict[str, int] = {}
        root_nodes = _freeze_symbol_list(
            nested_raw, norm_path, lang, source_bytes, (), None, include_parts, seen_ids, base_edges
        )
        file_scope_id = f"{norm_path}::__file__"
        call_edges = [
            RelationEdge(
                source_id=_find_enclosing_symbol_id(root_nodes, c_span.start_byte, file_scope_id),
                target_expr=t_expr,
                kind=EdgeKind.CALLS,
                span=c_span,
                arg_count=arg_cnt,
                snippet=snip,
                status=ResolutionStatus.UNRESOLVED,
            )
            for _nd, t_expr, c_span, arg_cnt, snip in raw_calls
        ]
        if not exported_names:
            for rn in root_nodes:
                if isinstance(rn.detail, (CallableDetail, TypeDetail, ValueDetail)):
                    if "exported" in rn.detail.modifiers or rn.detail.visibility == "public":
                        exported_names.append(rn.name)

        fname = PurePosixPath(norm_path).name
        is_barrel = fname in lang.spec.barrel_filenames
        regions = (
            extract_regions_from_tree(
                self._registry, self._query_loader, lang, ts_lang, root_node, source_bytes, kinds=region_kinds
            )
            if include_regions
            else ()
        )
        c_hash = compute_content_hash(source_bytes)
        d_hash = compute_decl_sig_hash(imports, is_barrel, exported_names, root_nodes)
        s_hash = compute_cst_semantic_hash(root_node, source_bytes)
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
            outgoing_edges=(*base_edges, *call_edges),
            regions=regions,
        )
