"""Built-in self-injected batch parser_task (HTML, CSS, SPICE) and Markdown post_parse_task."""

from __future__ import annotations

import bisect
from dataclasses import replace
from pathlib import PurePosixPath
import re
from typing import Optional

from ..hashing import compute_content_hash, compute_decl_sig_hash, compute_text_semantic_hash
from ..models import (
    CallableDetail,
    CustomParseInput,
    EdgeKind,
    FileSymbolGraph,
    ImportSpec,
    ParseFilesOutput,
    PostParseRefineInput,
    RelationEdge,
    ResolutionStatus,
    SectionDetail,
    Span,
    SymbolNode,
    TypeDetail,
    ValueDetail,
)

_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)(?:</title>|$)", re.IGNORECASE | re.DOTALL)
_HTML_HEADING_RE = re.compile(r"<h([1-6])[^>]*>(.*?)(?:</h\1>|$)", re.IGNORECASE | re.DOTALL)
_HTML_ID_RE = re.compile(r'<([a-zA-Z0-9-]+)[^>]*\bid=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HTML_SEMANTIC_RE = re.compile(r"<(main|header|footer|section|article|template|dialog|nav|aside)(?:\s[^>]*)?>", re.IGNORECASE)

_CSS_CLASS_RE = re.compile(r"^\s*\.([a-zA-Z0-9_-]+)(?:\s*,\s*\.[a-zA-Z0-9_-]+)*\s*(?:\{|$)")
_CSS_ID_RE = re.compile(r"^\s*#([a-zA-Z0-9_-]+)(?:\s*,\s*#[a-zA-Z0-9_-]+)*\s*(?:\{|$)")
_CSS_KEYFRAMES_RE = re.compile(r"^\s*@(?:-webkit-|-moz-)?keyframes\s+([a-zA-Z0-9_-]+)")
_CSS_VAR_RE = re.compile(r"^\s*(--[a-zA-Z0-9_-]+)\s*:")
_SASS_VAR_RE = re.compile(r"^\s*\$([a-zA-Z0-9_-]+)\s*:")
_LESS_VAR_RE = re.compile(r"^\s*@([a-zA-Z0-9_-]+)\s*:")

_MD_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\((?:file:///)?([^)\s]+)(?:\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\)))?\)')
_MD_BACKTICK_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?:\([^`]*\))?`")


def _find_inline_code_spans(line: str) -> list[tuple[int, int]]:
    """Return [start, end) character intervals of CommonMark inline backtick code spans on one line."""
    spans: list[tuple[int, int]] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        run_start = i
        while i < n and line[i] == "`":
            i += 1
        tick_len = i - run_start
        j = i
        closed = False
        while j < n:
            if line[j] != "`":
                j += 1
                continue
            close_start = j
            while j < n and line[j] == "`":
                j += 1
            if j - close_start == tick_len:
                spans.append((run_start, j))
                i = j
                closed = True
                break
        if not closed:
            break
    return spans


def _line_byte_offsets(source_bytes: bytes) -> list[int]:
    offs = [0]
    pos = 0
    while True:
        idx = source_bytes.find(b"\n", pos)
        if idx < 0:
            break
        offs.append(idx + 1)
        pos = idx + 1
    return offs


def _span_for_lines(source_bytes: bytes, offsets: list[int], start_line: int, end_line: int) -> Span:
    total_lines = len(offsets)
    sl = max(1, min(start_line, total_lines))
    el = max(sl, min(end_line, total_lines))
    sb = offsets[sl - 1]
    eb = offsets[el] if el < total_lines else len(source_bytes)
    eff_eb = eb
    if eff_eb > sb and source_bytes[eff_eb - 1 : eff_eb] == b"\n":
        eff_eb -= 1
        if eff_eb > sb and source_bytes[eff_eb - 1 : eff_eb] == b"\r":
            eff_eb -= 1
    end_col = eff_eb - offsets[el - 1]
    return Span(sb, eb, sl, 0, el, max(0, end_col))


def _unique_id(seen: dict[str, int], base_id: str) -> str:
    cnt = seen.get(base_id, 0) + 1
    seen[base_id] = cnt
    return base_id if cnt == 1 else f"{base_id}#{cnt}"


def parse_html_items(req: CustomParseInput) -> ParseFilesOutput:
    """Batch custom parser_task for HTML files producing immutable FileSymbolGraphs."""
    graphs: list[FileSymbolGraph] = []
    for item in req.items:
        norm_path = item.file_path.replace("\\", "/")
        raw_bytes = item.content.encode("utf-8")
        offsets = _line_byte_offsets(raw_bytes)
        lines = item.content.splitlines()
        nodes: list[SymbolNode] = []
        seen: dict[str, int] = {}
        for idx, line in enumerate(lines, start=1):
            sp = _span_for_lines(raw_bytes, offsets, idx, idx)
            m_title = _HTML_TITLE_RE.search(line)
            if m_title is not None:
                title = " ".join(_HTML_TAG_STRIP_RE.sub("", m_title.group(1)).split())
                if title:
                    sid = _unique_id(seen, f"{norm_path}::{title}")
                    nodes.append(
                        SymbolNode(
                            id=sid, name=title, scope_path=(), fqn=title, kind="section", language=item.language,
                            span=sp, semantic_hash=compute_text_semantic_hash(line),
                            detail=SectionDetail(level=1), parts={"outer": sp, "signature": sp} if item.include_parts else {},
                        )
                    )
            m_h = _HTML_HEADING_RE.search(line)
            if m_h is not None:
                lvl = int(m_h.group(1))
                htxt = " ".join(_HTML_TAG_STRIP_RE.sub("", m_h.group(2)).split())
                if htxt:
                    sid = _unique_id(seen, f"{norm_path}::{htxt}")
                    nodes.append(
                        SymbolNode(
                            id=sid, name=htxt, scope_path=(), fqn=htxt, kind="section", language=item.language,
                            span=sp, semantic_hash=compute_text_semantic_hash(line),
                            detail=SectionDetail(level=lvl), parts={"outer": sp, "signature": sp} if item.include_parts else {},
                        )
                    )
            m_id = _HTML_ID_RE.search(line)
            if m_id is not None:
                elem_id = f"#{m_id.group(2)}"
                sid = _unique_id(seen, f"{norm_path}::{elem_id}")
                nodes.append(
                    SymbolNode(
                        id=sid, name=elem_id, scope_path=(), fqn=elem_id, kind="variable", language=item.language,
                        span=sp, semantic_hash=compute_text_semantic_hash(line),
                        detail=ValueDetail(type_expr=m_id.group(1).lower()),
                        parts={"outer": sp, "signature": sp} if item.include_parts else {},
                    )
                )
            else:
                m_sem = _HTML_SEMANTIC_RE.search(line)
                if m_sem is not None:
                    tag = m_sem.group(1).lower()
                    sid = _unique_id(seen, f"{norm_path}::{tag}")
                    nodes.append(
                        SymbolNode(
                            id=sid, name=tag, scope_path=(), fqn=tag, kind="section", language=item.language,
                            span=sp, semantic_hash=compute_text_semantic_hash(line),
                            detail=SectionDetail(level=2), parts={"outer": sp, "signature": sp} if item.include_parts else {},
                        )
                    )
        root_tup = tuple(nodes)
        c_hash = item.content_hash or compute_content_hash(raw_bytes)
        d_hash = compute_decl_sig_hash((), False, (), root_tup)
        s_hash = compute_text_semantic_hash(item.content)
        graphs.append(FileSymbolGraph(norm_path, item.language, c_hash, d_hash, s_hash, root_nodes=root_tup))
    return ParseFilesOutput(graphs=tuple(graphs))


def parse_css_items(req: CustomParseInput) -> ParseFilesOutput:
    """Batch custom parser_task for CSS/SCSS/LESS files."""
    graphs: list[FileSymbolGraph] = []
    for item in req.items:
        norm_path = item.file_path.replace("\\", "/")
        raw_bytes = item.content.encode("utf-8")
        offsets = _line_byte_offsets(raw_bytes)
        lines = item.content.splitlines()
        nodes: list[SymbolNode] = []
        seen: dict[str, int] = {}
        in_comment = False
        pending_doc = ""
        for idx, raw_line in enumerate(lines, start=1):
            stripped = raw_line.strip()
            if in_comment:
                if "*/" in stripped:
                    before, after = stripped.split("*/", 1)
                    if before.strip() and not pending_doc:
                        pending_doc = before.strip()
                    in_comment = False
                    stripped = after.strip()
                else:
                    if stripped and not pending_doc:
                        pending_doc = stripped.lstrip("* ").strip()
                    continue
            if stripped.startswith("/*"):
                if "*/" in stripped:
                    c_txt, after = stripped[2:].split("*/", 1)
                    if c_txt.strip():
                        pending_doc = c_txt.strip()
                    stripped = after.strip()
                else:
                    pending_doc = stripped[2:].strip()
                    in_comment = True
                    continue
            if not stripped:
                continue
            sp = _span_for_lines(raw_bytes, offsets, idx, idx)
            matched_name: Optional[str] = None
            matched_kind = "variable"
            m_kf = _CSS_KEYFRAMES_RE.match(stripped)
            if m_kf is not None:
                matched_name, matched_kind = f"@keyframes {m_kf.group(1)}", "function"
            else:
                for rx, prefix, kind in (
                    (_CSS_VAR_RE, "", "variable"),
                    (_SASS_VAR_RE, "$", "variable"),
                    (_LESS_VAR_RE, "@", "variable"),
                    (_CSS_CLASS_RE, ".", "class"),
                    (_CSS_ID_RE, "#", "variable"),
                ):
                    m = rx.match(stripped)
                    if m is not None:
                        matched_name = f"{prefix}{m.group(1)}"
                        matched_kind = kind
                        break
            if matched_name is not None:
                sid = _unique_id(seen, f"{norm_path}::{matched_name}")
                det = TypeDetail(signature=stripped) if matched_kind == "class" else (
                    CallableDetail(signature=stripped) if matched_kind == "function" else ValueDetail(type_expr="css")
                )
                nodes.append(
                    SymbolNode(
                        id=sid, name=matched_name, scope_path=(), fqn=matched_name, kind=matched_kind,
                        language=item.language, span=sp, doc_summary=pending_doc,
                        semantic_hash=compute_text_semantic_hash(stripped),
                        detail=det, parts={"outer": sp, "signature": sp} if item.include_parts else {},
                    )
                )
                pending_doc = ""
        root_tup = tuple(nodes)
        c_hash = item.content_hash or compute_content_hash(raw_bytes)
        d_hash = compute_decl_sig_hash((), False, (), root_tup)
        s_hash = compute_text_semantic_hash(item.content)
        graphs.append(FileSymbolGraph(norm_path, item.language, c_hash, d_hash, s_hash, root_nodes=root_tup))
    return ParseFilesOutput(graphs=tuple(graphs))


def _flatten_section_lines(nodes: tuple[SymbolNode, ...]) -> tuple[list[int], list[str]]:
    """Flatten heading/section tree in pre-order DFS into parallel (start_lines, symbol_ids) lists."""
    sec_lines: list[int] = []
    sec_ids: list[str] = []
    stack: list[SymbolNode] = list(reversed(nodes))
    while stack:
        nd = stack.pop()
        sec_lines.append(nd.span.start_line)
        sec_ids.append(nd.id)
        if nd.children:
            stack.extend(reversed(nd.children))
    return (sec_lines, sec_ids)


def _find_enclosing_section_id(nodes: tuple[SymbolNode, ...], line_no: int, fallback: str) -> str:
    sec_lines, sec_ids = _flatten_section_lines(nodes)
    pos = bisect.bisect_right(sec_lines, line_no) - 1
    return sec_ids[pos] if pos >= 0 else fallback


def refine_markdown_items(req: PostParseRefineInput) -> ParseFilesOutput:
    """Built-in post_parse_tasks hook extracting backtick/link REFERENCES edges and headingless doc_section fallback."""
    out_graphs: list[FileSymbolGraph] = []
    for item in req.items:
        g = item.graph
        raw_bytes = item.content.encode("utf-8")
        offsets = _line_byte_offsets(raw_bytes)
        lines = item.content.splitlines()
        eff_roots = g.root_nodes
        if not eff_roots and item.content.strip():
            non_empty = [ln.strip() for ln in lines if ln.strip()]
            sec_name = non_empty[0][:60] if non_empty else PurePosixPath(g.file_path).name
            doc_sp = _span_for_lines(raw_bytes, offsets, 1, max(1, len(lines)))
            first_sp = _span_for_lines(raw_bytes, offsets, 1, 1)
            fallback_sym = SymbolNode(
                id=f"{g.file_path}::{sec_name}",
                name=sec_name,
                scope_path=(),
                fqn=sec_name,
                kind="doc_section",
                language=g.language,
                span=doc_sp,
                doc_summary=non_empty[0][:240] if non_empty else "",
                semantic_hash=compute_text_semantic_hash(item.content),
                detail=SectionDetail(level=1),
                parts={"outer": doc_sp, "signature": first_sp},
            )
            eff_roots = (fallback_sym,)
        file_scope_id = f"{g.file_path}::__file__"
        sec_lines, sec_ids = _flatten_section_lines(eff_roots)
        new_edges: list[RelationEdge] = list(g.outgoing_edges)
        seen_keys: set[tuple[str, str, int]] = {(e.source_id, e.target_expr, e.span.start_line) for e in new_edges}
        active_fence: Optional[str] = None
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            fm = _MD_FENCE_RE.match(stripped)
            if fm is not None:
                marker = fm.group(1)
                if active_fence is None:
                    if marker[0] != "`" or "`" not in stripped[len(marker) :]:
                        active_fence = marker
                        continue
                elif stripped == active_fence[0] * len(stripped) and len(stripped) >= len(active_fence):
                    active_fence = None
                    continue
            if active_fence is not None:
                continue
            has_link = "](" in line
            has_bt = "`" in line
            if not has_link and not has_bt:
                continue
            sp = _span_for_lines(raw_bytes, offsets, idx, idx)
            sec_pos = bisect.bisect_right(sec_lines, idx) - 1
            src_id = sec_ids[sec_pos] if sec_pos >= 0 else file_scope_id
            if has_link:
                code_spans = _find_inline_code_spans(line) if has_bt else ()
                for m_link in _MD_LINK_RE.finditer(line):
                    close_bracket_pos = m_link.start(1) + len(m_link.group(1))
                    if code_spans and any(cs <= close_bracket_pos < ce for cs, ce in code_spans):
                        continue
                    tgt = m_link.group(2).strip()
                    if tgt.startswith(("http://", "https://", "mailto:")):
                        continue
                    ek = (src_id, tgt, idx)
                    if ek not in seen_keys:
                        seen_keys.add(ek)
                        new_edges.append(
                            RelationEdge(src_id, tgt, EdgeKind.REFERENCES, sp, snippet=m_link.group(0)[:120], status=ResolutionStatus.UNRESOLVED)
                        )
            if has_bt:
                for m_bt in _MD_BACKTICK_RE.finditer(line):
                    sym_expr = m_bt.group(1).strip()
                    is_camel = any(c.isupper() for c in sym_expr[1:]) and any(c.islower() for c in sym_expr)
                    if "." not in sym_expr and "_" not in sym_expr and not is_camel:
                        continue
                    ek = (src_id, sym_expr, idx)
                    if ek not in seen_keys:
                        seen_keys.add(ek)
                        new_edges.append(
                            RelationEdge(src_id, sym_expr, EdgeKind.REFERENCES, sp, snippet=m_bt.group(0)[:120], status=ResolutionStatus.UNRESOLVED)
                        )
        out_graphs.append(replace(g, root_nodes=eff_roots, outgoing_edges=tuple(new_edges)))
    return ParseFilesOutput(graphs=tuple(out_graphs))


def _strip_spice_inline_comment(line: str) -> str:
    in_s = False
    in_d = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d and ch in (";", "$"):
            return line[:idx].strip()
    return line.strip()


def _aggregate_spice_lines(raw_lines: list[str]) -> list[tuple[int, int, str, str]]:
    logical: list[tuple[int, int, str, str]] = []
    pending_docs: list[str] = []
    cur_parts: list[str] = []
    cur_doc = ""
    s_ln = 1
    e_ln = 1

    def _flush() -> None:
        nonlocal cur_parts, cur_doc
        if cur_parts:
            merged = " ".join(p for p in cur_parts if p).strip()
            if merged:
                logical.append((s_ln, e_ln, merged, cur_doc))
            cur_parts = []
            cur_doc = ""

    for idx, raw in enumerate(raw_lines, start=1):
        st = raw.strip()
        if not st:
            continue
        if st.startswith(("*", ";", "$")):
            _flush()
            body = st.lstrip("*;$").strip()
            if body and not pending_docs:
                pending_docs.append(body)
            continue
        if st.startswith("+") and cur_parts:
            cleaned = _strip_spice_inline_comment(st[1:].strip())
            if cleaned:
                cur_parts.append(cleaned)
            e_ln = idx
            continue
        _flush()
        cleaned = _strip_spice_inline_comment(st)
        if cleaned:
            s_ln = idx
            e_ln = idx
            cur_parts = [cleaned]
            cur_doc = pending_docs.pop(0) if pending_docs else ""
            pending_docs.clear()
    _flush()
    return logical


def parse_spice_items(req: CustomParseInput) -> ParseFilesOutput:
    """Batch custom parser_task for SPICE netlists (.subckt/.ends, .model, .param, .include, X calls)."""
    graphs: list[FileSymbolGraph] = []
    for item in req.items:
        norm_path = item.file_path.replace("\\", "/")
        raw_bytes = item.content.encode("utf-8")
        offsets = _line_byte_offsets(raw_bytes)
        raw_lines = item.content.splitlines()
        total_lines = max(1, len(raw_lines))
        logical = _aggregate_spice_lines(raw_lines)

        roots: list[SymbolNode] = []
        subckt_stack: list[tuple[str, int, str, str, list[SymbolNode]]] = []
        imports: list[ImportSpec] = []
        edges: list[RelationEdge] = []
        seen: dict[str, int] = {}
        file_scope = f"{norm_path}::__file__"

        def _append_node(nd: SymbolNode) -> None:
            if subckt_stack:
                subckt_stack[-1][4].append(nd)
            else:
                roots.append(nd)

        def _cur_scope() -> tuple[str, ...]:
            return tuple(frame[0] for frame in subckt_stack)

        def _cur_source_id() -> str:
            if subckt_stack:
                fqn = ".".join(_cur_scope())
                return f"{norm_path}::{fqn}"
            return file_scope

        for s_ln, e_ln, text, doc in logical:
            toks = text.split()
            if not toks:
                continue
            head = toks[0].lower()
            sp = _span_for_lines(raw_bytes, offsets, s_ln, e_ln)
            if head == ".subckt" and len(toks) >= 2:
                subckt_stack.append((toks[1], s_ln, text[:240], doc, []))
            elif head == ".ends":
                if subckt_stack:
                    name, start_l, sig, s_doc, children = subckt_stack.pop()
                    scope = _cur_scope()
                    fqn = ".".join((*scope, name)) if scope else name
                    full_sp = _span_for_lines(raw_bytes, offsets, start_l, e_ln)
                    sid = _unique_id(seen, f"{norm_path}::{fqn}")
                    _append_node(
                        SymbolNode(
                            id=sid, name=name, scope_path=scope, fqn=fqn, kind="subcircuit", language=item.language,
                            span=full_sp, doc_summary=s_doc, semantic_hash=compute_text_semantic_hash(sig),
                            detail=TypeDetail(signature=sig),
                            parts={"outer": full_sp, "signature": _span_for_lines(raw_bytes, offsets, start_l, start_l)} if item.include_parts else {},
                            children=tuple(children),
                        )
                    )
            elif head == ".model" and len(toks) >= 2:
                name = toks[1]
                scope = _cur_scope()
                fqn = ".".join((*scope, name)) if scope else name
                sid = _unique_id(seen, f"{norm_path}::{fqn}")
                _append_node(
                    SymbolNode(
                        id=sid, name=name, scope_path=scope, fqn=fqn, kind="model", language=item.language,
                        span=sp, doc_summary=doc, semantic_hash=compute_text_semantic_hash(text),
                        detail=TypeDetail(signature=text[:240]),
                        parts={"outer": sp, "signature": sp} if item.include_parts else {},
                    )
                )
            elif head == ".param":
                for p_name, p_val in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\s]+)", " ".join(toks[1:])):
                    scope = _cur_scope()
                    fqn = ".".join((*scope, p_name)) if scope else p_name
                    sid = _unique_id(seen, f"{norm_path}::{fqn}")
                    _append_node(
                        SymbolNode(
                            id=sid, name=p_name, scope_path=scope, fqn=fqn, kind="constant", language=item.language,
                            span=sp, doc_summary=doc, semantic_hash=compute_text_semantic_hash(f"{p_name}={p_val}"),
                            detail=ValueDetail(type_expr=p_val),
                            parts={"outer": sp, "signature": sp} if item.include_parts else {},
                        )
                    )
            elif head in (".include", ".inc", ".lib") and len(toks) >= 2:
                inc_path = toks[1].strip("\"'")
                imports.append(ImportSpec(inc_path, inc_path, sp, relative_level=1))
            elif head.startswith("x") and len(toks) >= 3:
                non_kv = [t for t in toks[1:] if "=" not in t]
                if non_kv:
                    target_subckt = non_kv[-1]
                    edges.append(
                        RelationEdge(_cur_source_id(), target_subckt, EdgeKind.CALLS, sp, snippet=text[:140], status=ResolutionStatus.UNRESOLVED)
                    )

        while subckt_stack:
            name, start_l, sig, s_doc, children = subckt_stack.pop()
            scope = _cur_scope()
            fqn = ".".join((*scope, name)) if scope else name
            full_sp = _span_for_lines(raw_bytes, offsets, start_l, total_lines)
            sid = _unique_id(seen, f"{norm_path}::{fqn}")
            _append_node(
                SymbolNode(
                    id=sid, name=name, scope_path=scope, fqn=fqn, kind="subcircuit", language=item.language,
                    span=full_sp, doc_summary=s_doc, semantic_hash=compute_text_semantic_hash(sig),
                    detail=TypeDetail(signature=sig),
                    parts={"outer": full_sp, "signature": _span_for_lines(raw_bytes, offsets, start_l, start_l)} if item.include_parts else {},
                    children=tuple(children),
                )
            )

        root_tup = tuple(roots)
        imp_tup = tuple(imports)
        c_hash = item.content_hash or compute_content_hash(raw_bytes)
        d_hash = compute_decl_sig_hash(imp_tup, False, tuple(n.name for n in root_tup), root_tup)
        s_hash = compute_text_semantic_hash(item.content)
        graphs.append(
            FileSymbolGraph(
                norm_path, item.language, c_hash, d_hash, s_hash,
                exported_names=tuple(n.name for n in root_tup),
                root_nodes=root_tup, imports=imp_tup, outgoing_edges=tuple(edges),
            )
        )
    return ParseFilesOutput(graphs=tuple(graphs))
