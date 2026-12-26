"""Orthogonal content, declaration-contract, and comment-free semantic hashing utilities."""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
import re
from types import ModuleType
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    import tree_sitter as ts

from .models import (
    ImportSpec,
    SymbolNode,
    detail_to_dict,
)

_WS_COLLAPSE_RE = re.compile(r"\s+")
_COMMENT_NODE_TYPES: frozenset[str] = frozenset(
    {
        "comment",
        "line_comment",
        "block_comment",
        "html_comment",
        "documentation_comment",
    }
)
_STRING_LITERAL_EXACT: frozenset[str] = frozenset(
    {
        "string",
        "string_literal",
        "raw_string_literal",
        "verbatim_string_literal",
        "template_string",
        "char_literal",
        "character_literal",
        "interpolated_string_expression",
        "interpreted_string_literal",
        "rune_literal",
        "system_lib_string",
    }
)

_TS_CACHE: list[ModuleType] = []
_EMPTY_SPAN_QUERY: object = object()
_SPAN_QUERY_CACHE: dict[int, tuple[object, Optional[object]]] = {}
_SPAN_PATTERNS_CACHE: dict[int, tuple[object, Optional[tuple[tuple[str, ...], int, int]]]] = {}


def _is_comment_kind(ntype: str) -> bool:
    return ntype in _COMMENT_NODE_TYPES or "comment" in ntype


def _is_string_literal_kind(ntype: str) -> bool:
    return ntype in _STRING_LITERAL_EXACT or ntype.endswith(("_string_literal", "_char_literal"))


def is_python_docstring_stmt(node: ts.Node) -> bool:
    """Return True iff node is a leading expression_statement(string) in a Python module/block."""
    parent = node.parent
    if parent is None or parent.type not in ("module", "block"):
        return False
    named = node.named_children
    if len(named) != 1 or named[0].type != "string":
        return False
    prev = node.prev_named_sibling
    while prev is not None:
        if not _is_comment_kind(prev.type):
            return False
        prev = prev.prev_named_sibling
    return True


def _build_span_patterns_and_query(
    ts_lang: object,
    *,
    ign_cap: str,
    str_cap: str,
    doc_cap: str,
) -> tuple[Optional[tuple[tuple[str, ...], int, int]], Optional[object]]:
    ts = _get_ts()
    if not isinstance(ts_lang, ts.Language):
        return (None, None)
    comment_kinds: set[str] = set()
    string_kinds: set[str] = set()
    named_kinds: set[str] = set()
    has_unnamed_special = False
    for kind_id in range(ts_lang.node_kind_count):
        kind_name = ts_lang.node_kind_for_id(kind_id)
        if not kind_name:
            continue
        if not ts_lang.node_kind_is_named(kind_id):
            if _is_comment_kind(kind_name) or _is_string_literal_kind(kind_name):
                has_unnamed_special = True
            continue
        named_kinds.add(kind_name)
        if _is_comment_kind(kind_name):
            comment_kinds.add(kind_name)
        elif _is_string_literal_kind(kind_name):
            string_kinds.add(kind_name)
    ign_lines = [f"({k}) @{ign_cap}" for k in sorted(comment_kinds)]
    str_lines = [f"({k}) @{str_cap}" for k in sorted(string_kinds)]
    base_lines = ign_lines + str_lines
    if not base_lines:
        if has_unnamed_special:
            return (None, None)
        return (((), 0, 0), _EMPTY_SPAN_QUERY)
    with_doc = base_lines + (
        [f"(expression_statement (string)) @{doc_cap}"]
        if "expression_statement" in named_kinds and "string" in named_kinds
        else []
    )
    try:
        compiled = ts.Query(ts_lang, "\n".join(with_doc))
        return ((tuple(with_doc), len(ign_lines), len(str_lines)), compiled)
    except Exception:
        try:
            compiled = ts.Query(ts_lang, "\n".join(base_lines))
            return ((tuple(base_lines), len(ign_lines), len(str_lines)), compiled)
        except Exception:
            return (None, None)


def get_span_query_patterns(ts_lang: object) -> Optional[tuple[tuple[str, ...], int, int]]:
    """Return cached (patterns, n_ign, n_str) with reserved @__yscb_* capture names, or None for cursor fallback."""
    lang_key = id(ts_lang)
    cached = _SPAN_PATTERNS_CACHE.get(lang_key)
    if cached is not None and cached[0] is ts_lang:
        return cached[1]
    spec, _compiled = _build_span_patterns_and_query(
        ts_lang,
        ign_cap="__yscb_ign",
        str_cap="__yscb_str",
        doc_cap="__yscb_doc",
    )
    if len(_SPAN_PATTERNS_CACHE) >= 64:
        _SPAN_PATTERNS_CACHE.clear()
    _SPAN_PATTERNS_CACHE[lang_key] = (ts_lang, spec)
    return spec


def _get_span_query(ts_lang: object) -> Optional[object]:
    """Return a cached C-level Tree-sitter query capturing @ign, @str, and optional @doc spans."""
    lang_key = id(ts_lang)
    cached = _SPAN_QUERY_CACHE.get(lang_key)
    if cached is not None and cached[0] is ts_lang:
        return cached[1]
    _spec, compiled = _build_span_patterns_and_query(
        ts_lang,
        ign_cap="ign",
        str_cap="str",
        doc_cap="doc",
    )
    if len(_SPAN_QUERY_CACHE) >= 64:
        _SPAN_QUERY_CACHE.clear()
    _SPAN_QUERY_CACHE[lang_key] = (ts_lang, compiled)
    return compiled


def _get_ts() -> ModuleType:
    if not _TS_CACHE:
        import tree_sitter as ts

        _TS_CACHE.append(ts)
    return _TS_CACHE[0]


def compute_content_hash(source_bytes: bytes) -> str:
    """Return full lowercase SHA-256 hex digest of raw UTF-8 source bytes."""
    return hashlib.sha256(source_bytes).hexdigest()


def _symbol_contract_dict(node: SymbolNode) -> dict[str, object]:
    """Project a SymbolNode to its line- and body-independent declaration contract."""
    return {
        "id": node.id,
        "name": node.name,
        "scope_path": list(node.scope_path),
        "fqn": node.fqn,
        "kind": node.kind,
        "language": node.language,
        "detail": detail_to_dict(node.detail),
        "children": [_symbol_contract_dict(child) for child in node.children],
    }


def compute_decl_sig_hash(
    imports: Sequence[ImportSpec],
    is_barrel: bool,
    exported_names: Sequence[str],
    root_nodes: Sequence[SymbolNode],
) -> str:
    """Compute declaration-signature hash excluding spans, docstrings, bodies, and comments."""
    payload = {
        "imports": [
            {
                "local_alias": imp.local_alias,
                "target_expr": imp.target_expr,
                "relative_level": imp.relative_level,
                "flags": list(imp.flags),
            }
            for imp in imports
        ],
        "is_barrel": is_barrel,
        "exported_names": list(exported_names),
        "symbols": [_symbol_contract_dict(n) for n in root_nodes],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_text_semantic_hash(text: str) -> str:
    """Compute normalized whitespace-insensitive SHA-256 hash for non-CST parsers."""
    norm = _WS_COLLAPSE_RE.sub(" ", text).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CstTokenStream:
    """Single-pass comment/docstring/string span index for O(log N) semantic hashing."""

    source_bytes: bytes
    root_start: int
    root_end: int
    span_starts: tuple[int, ...]
    span_ends: tuple[int, ...]
    span_is_str: tuple[bool, ...]
    gap_norms: tuple[bytes, ...] = ()
    gap_lead_ws: tuple[bool, ...] = ()
    gap_trail_ws: tuple[bool, ...] = ()

    def full_hash(self) -> str:
        """Compute SHA-256 over the full root span."""
        return hash_cst_token_slice(self, self.root_start, self.root_end)


def _compile_span_table(
    raw_ign: list[tuple[int, int]],
    raw_str_neg: list[tuple[int, int]],
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[bool, ...]]:
    merged_ign: list[tuple[int, int]] = []
    if raw_ign:
        raw_ign.sort()
        cs, ce = raw_ign[0]
        for s, e in raw_ign[1:]:
            if s <= ce:
                if e > ce:
                    ce = e
            else:
                merged_ign.append((cs, ce))
                cs, ce = s, e
        merged_ign.append((cs, ce))

    dedup_str: list[tuple[int, int]] = []
    if raw_str_neg:
        raw_str_neg.sort()
        max_e = -1
        for s, neg_e in raw_str_neg:
            e = -neg_e
            if e <= max_e:
                continue
            if s < max_e:
                s = max_e
            if s < e:
                dedup_str.append((s, e))
                max_e = e

    str_frags: list[tuple[int, int]] = []
    if dedup_str:
        j = 0
        n_ign = len(merged_ign)
        for ss, se in dedup_str:
            while j < n_ign and merged_ign[j][1] <= ss:
                j += 1
            cur = ss
            k = j
            while k < n_ign and merged_ign[k][0] < se:
                is_, ie = merged_ign[k]
                if cur < is_:
                    str_frags.append((cur, is_))
                if ie >= se:
                    cur = se
                    break
                cur = ie
                k += 1
            if cur < se:
                str_frags.append((cur, se))

    combined: list[tuple[int, int, bool]] = [(s, e, False) for s, e in merged_ign]
    combined.extend((s, e, True) for s, e in str_frags)
    combined.sort()
    return (
        tuple(it[0] for it in combined),
        tuple(it[1] for it in combined),
        tuple(it[2] for it in combined),
    )


def _collect_spans_via_cursor(root_node: ts.Node) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    raw_ign: list[tuple[int, int]] = []
    raw_str_neg: list[tuple[int, int]] = []
    cursor = root_node.walk()
    visited_children = False
    while True:
        if not visited_children:
            node = cursor.node
            if node is None:
                visited_children = True
                continue
            ntype = node.type
            if _is_comment_kind(ntype) or (ntype == "expression_statement" and is_python_docstring_stmt(node)):
                raw_ign.append((node.start_byte, node.end_byte))
                visited_children = True
                continue
            if _is_string_literal_kind(ntype):
                raw_str_neg.append((node.start_byte, -node.end_byte))
            if cursor.goto_first_child():
                continue
            visited_children = True
        if cursor.node == root_node:
            break
        if cursor.goto_next_sibling():
            visited_children = False
        elif not cursor.goto_parent():
            break
    return (raw_ign, raw_str_neg)


def build_cst_token_stream_from_spans(
    root_start: int,
    root_end: int,
    source_bytes: bytes,
    raw_ign: list[tuple[int, int]],
    raw_str_neg: list[tuple[int, int]],
) -> CstTokenStream:
    """Build CstTokenStream from pre-collected comment/docstring spans and (sb, -eb) string spans."""
    if not raw_ign and not raw_str_neg:
        starts: tuple[int, ...] = ()
        ends: tuple[int, ...] = ()
        is_str: tuple[bool, ...] = ()
    else:
        starts, ends, is_str = _compile_span_table(raw_ign, raw_str_neg)
    gap_norms: list[bytes] = []
    gap_lead_ws: list[bool] = []
    gap_trail_ws: list[bool] = []
    prev_end = root_start
    for sp_s, sp_e in zip(starts, ends):
        if sp_s > prev_end:
            chunk = source_bytes[prev_end:sp_s]
            parts = chunk.split()
            gap_norms.append(b" ".join(parts) if parts else b"")
            gap_lead_ws.append(chunk[:1].isspace())
            gap_trail_ws.append(chunk[-1:].isspace())
        else:
            gap_norms.append(b"")
            gap_lead_ws.append(False)
            gap_trail_ws.append(False)
        prev_end = sp_e
    if root_end > prev_end:
        chunk = source_bytes[prev_end:root_end]
        parts = chunk.split()
        gap_norms.append(b" ".join(parts) if parts else b"")
        gap_lead_ws.append(chunk[:1].isspace())
        gap_trail_ws.append(chunk[-1:].isspace())
    else:
        gap_norms.append(b"")
        gap_lead_ws.append(False)
        gap_trail_ws.append(False)
    return CstTokenStream(
        source_bytes=source_bytes,
        root_start=root_start,
        root_end=root_end,
        span_starts=starts,
        span_ends=ends,
        span_is_str=is_str,
        gap_norms=tuple(gap_norms),
        gap_lead_ws=tuple(gap_lead_ws),
        gap_trail_ws=tuple(gap_trail_ws),
    )


def build_cst_token_stream(
    root_node: object,
    source_bytes: bytes,
    *,
    ts_lang: Optional[object] = None,
) -> Optional[CstTokenStream]:
    """Build comment/docstring/string span index via C-level query (or TreeCursor fallback)."""
    ts = _get_ts()
    if not isinstance(root_node, ts.Node):
        return None
    raw_ign: list[tuple[int, int]] = []
    raw_str_neg: list[tuple[int, int]] = []
    query = _get_span_query(ts_lang) if ts_lang is not None else None
    if query is not _EMPTY_SPAN_QUERY:
        if query is not None:
            caps = ts.QueryCursor(query).captures(root_node)
            for nd in caps.get("ign", ()):
                raw_ign.append((nd.start_byte, nd.end_byte))
            for nd in caps.get("doc", ()):
                if is_python_docstring_stmt(nd):
                    raw_ign.append((nd.start_byte, nd.end_byte))
            for nd in caps.get("str", ()):
                raw_str_neg.append((nd.start_byte, -nd.end_byte))
        else:
            raw_ign, raw_str_neg = _collect_spans_via_cursor(root_node)
    return build_cst_token_stream_from_spans(
        root_node.start_byte,
        root_node.end_byte,
        source_bytes,
        raw_ign,
        raw_str_neg,
    )


def hash_cst_token_slice(stream: CstTokenStream, start_byte: int, end_byte: int) -> str:
    """Compute SHA-256 over comment/docstring-free source bytes in [start_byte, end_byte]."""
    src = stream.source_bytes
    h = hashlib.sha256()
    starts = stream.span_starts
    ends = stream.span_ends
    is_str = stream.span_is_str
    gap_norms = stream.gap_norms
    gap_lead_ws = stream.gap_lead_ws
    gap_trail_ws = stream.gap_trail_ws
    r_start = stream.root_start
    r_end = stream.root_end
    n = len(starts)
    idx = bisect.bisect_right(ends, start_byte)
    cursor = start_byte
    has_output = False
    need_sep = False

    while idx < n and starts[idx] < end_byte:
        sp_s = starts[idx]
        sp_e = ends[idx]
        if sp_s > cursor:
            gap_s = ends[idx - 1] if idx > 0 else r_start
            if cursor == gap_s and gap_norms:
                gn = gap_norms[idx]
                if gn:
                    if has_output and (need_sep or gap_lead_ws[idx]):
                        h.update(b" ")
                    h.update(gn)
                    has_output = True
                    need_sep = gap_trail_ws[idx]
                elif has_output:
                    need_sep = True
            else:
                chunk = src[cursor:sp_s]
                parts = chunk.split()
                if parts:
                    if has_output and (need_sep or chunk[:1].isspace()):
                        h.update(b" ")
                    h.update(b" ".join(parts))
                    has_output = True
                    need_sep = chunk[-1:].isspace()
                elif has_output:
                    need_sep = True
        clip_s = sp_s if sp_s >= start_byte else start_byte
        clip_e = sp_e if sp_e <= end_byte else end_byte
        if is_str[idx]:
            if clip_e > clip_s:
                if has_output and need_sep:
                    h.update(b" ")
                h.update(src[clip_s:clip_e])
                has_output = True
                need_sep = False
        elif has_output:
            need_sep = True
        cursor = clip_e
        idx += 1

    if cursor < end_byte:
        gap_s = ends[idx - 1] if idx > 0 else r_start
        gap_e = starts[idx] if idx < n else r_end
        if cursor == gap_s and end_byte == gap_e and gap_norms:
            gn = gap_norms[idx]
            if gn:
                if has_output and (need_sep or gap_lead_ws[idx]):
                    h.update(b" ")
                h.update(gn)
        else:
            chunk = src[cursor:end_byte]
            parts = chunk.split()
            if parts:
                if has_output and (need_sep or chunk[:1].isspace()):
                    h.update(b" ")
                h.update(b" ".join(parts))
    return h.hexdigest()


def compute_cst_semantic_hash(
    root_node: object,
    source_bytes: bytes,
    *,
    ts_lang: Optional[object] = None,
) -> str:
    """Compute SHA-256 over comment/docstring-free CST source normalized for whitespace."""
    stream = build_cst_token_stream(root_node, source_bytes, ts_lang=ts_lang)
    if stream is None:
        return compute_text_semantic_hash(source_bytes.decode("utf-8", errors="replace"))
    return stream.full_hash()
