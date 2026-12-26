"""Deterministic L1 symbol selector resolution over SQLite WAL snapshots."""

from __future__ import annotations

from collections.abc import Sequence
import json
import re
from typing import Final, Optional

from core.surface.sdk.advanced import SnapshotReader

from .models import (
    CallableDetail,
    ParsedSelector,
    ResolutionStatus,
    ResolvedSelectorItem,
    Span,
    SymbolNode,
    parse_selector,
)
from .store import build_space_filter_clause, decode_detail_json, iter_chunks

SYMBOL_SELECT_COLS: Final[str] = (
    "s.symbol_id, s.name, s.scope_json, s.fqn, s.kind, s.language, "
    "s.start_byte, s.end_byte, s.start_line, s.start_col, s.end_line, s.end_col, "
    "s.doc_summary, s.semantic_hash, s.detail_json, s.file_path, s.parent_id"
)


def row_to_symbol_node(row: Sequence[object]) -> SymbolNode:
    """Reconstruct an immutable SymbolNode from a standard SYMBOL_SELECT_COLS SQL row."""
    raw_scope = str(row[2]) if row[2] else "[]"
    scope_list = json.loads(raw_scope)
    scope_tuple = tuple(str(x) for x in scope_list) if isinstance(scope_list, list) else ()
    r6, r7, r8, r9, r10, r11 = row[6], row[7], row[8], row[9], row[10], row[11]
    span = Span(
        start_byte=r6 if type(r6) is int else int(str(r6)),
        end_byte=r7 if type(r7) is int else int(str(r7)),
        start_line=r8 if type(r8) is int else int(str(r8)),
        start_col=r9 if type(r9) is int else int(str(r9)),
        end_line=r10 if type(r10) is int else int(str(r10)),
        end_col=r11 if type(r11) is int else int(str(r11)),
    )
    detail_raw = str(row[14]) if row[14] is not None else None
    return SymbolNode(
        id=str(row[0]),
        name=str(row[1]),
        scope_path=scope_tuple,
        fqn=str(row[3]),
        kind=str(row[4]),
        language=str(row[5]),
        span=span,
        doc_summary=str(row[12]) if row[12] is not None else "",
        semantic_hash=str(row[13]) if row[13] is not None else "",
        detail=decode_detail_json(detail_raw),
    )


from yscb.ast.sdk import _split_selector_params


def split_top_level_params(inner: str) -> list[str]:
    return list(_split_selector_params(inner))


def _find_matching_paren(sig: str, lpar: int) -> int:
    """Return index of matching ')' for '(' at lpar, skipping quoted string literals."""
    n = len(sig)
    depth = 0
    in_quote = ""
    i = lpar
    while i < n:
        ch = sig[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = ""
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


def _skip_after_callable_name(sig: str, pos: int) -> int:
    """Skip whitespace, optional TS arrow '= [async]', and balanced generic <...>/[...] lists before '('."""
    n = len(sig)
    i = pos
    while i < n and sig[i].isspace():
        i += 1
    if i < n and sig[i] == "=" and (i + 1 >= n or sig[i + 1] not in ("=", ">")):
        i += 1
        while i < n and sig[i].isspace():
            i += 1
        if sig.startswith("async", i) and (i + 5 >= n or not (sig[i + 5].isalnum() or sig[i + 5] == "_")):
            i += 5
            while i < n and sig[i].isspace():
                i += 1
    while i < n and sig[i] in ("<", "["):
        open_ch = sig[i]
        close_ch = ">" if open_ch == "<" else "]"
        depth = 0
        p_depth = 0
        in_quote = ""
        while i < n:
            ch = sig[i]
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = ""
            else:
                if ch in ("'", '"'):
                    in_quote = ch
                elif open_ch == "<" and ch in ("=", "-") and i + 1 < n and sig[i + 1] == ">":
                    i += 2
                    continue
                elif ch == "(":
                    p_depth += 1
                elif ch == ")" and p_depth > 0:
                    p_depth -= 1
                elif p_depth == 0:
                    if ch == open_ch:
                        depth += 1
                    elif ch == close_ch:
                        depth -= 1
                        if depth == 0:
                            i += 1
                            break
            i += 1
        else:
            return n
        while i < n and sig[i].isspace():
            i += 1
    return i


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def extract_signature_param_inner(signature: str, callable_name: str = "") -> Optional[str]:
    """Extract parameter list substring inside balanced '(...)' of a callable signature across languages."""
    n = len(signature)
    want = callable_name.strip()
    if want:
        op_tail = want[8:].strip() if want.startswith("operator") and len(want) > 8 else ""
        candidates: list[tuple[int, int]] = []
        p_depth = 0
        b_depth = 0
        in_quote = ""
        i = 0
        while i < n:
            ch = signature[i]
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = ""
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                i += 1
                continue
            if b_depth == 0 and p_depth <= 1:
                matched_end = -1
                if signature.startswith(want, i):
                    end_i = i + len(want)
                    left_ok = i == 0 or not _is_ident_char(want[0]) or not _is_ident_char(signature[i - 1])
                    right_ok = end_i == n or not _is_ident_char(want[-1]) or not _is_ident_char(signature[end_i])
                    if left_ok and right_ok:
                        matched_end = end_i
                elif op_tail and signature.startswith("operator", i):
                    left_ok = i == 0 or not _is_ident_char(signature[i - 1])
                    if left_ok:
                        j = i + 8
                        while j < n and signature[j].isspace():
                            j += 1
                        if signature.startswith(op_tail, j):
                            end_j = j + len(op_tail)
                            right_ok = end_j == n or not _is_ident_char(op_tail[-1]) or not _is_ident_char(signature[end_j])
                            if right_ok:
                                matched_end = end_j
                if matched_end >= 0:
                    after = _skip_after_callable_name(signature, matched_end)
                    if after < n and signature[after] == "(":
                        candidates.append((p_depth, after))
            if ch == "(":
                p_depth += 1
            elif ch == ")" and p_depth > 0:
                p_depth -= 1
            elif ch == "[":
                b_depth += 1
            elif ch == "]" and b_depth > 0:
                b_depth -= 1
            i += 1
        for pref_depth in (0, 1):
            for cd, lpar in candidates:
                if cd == pref_depth:
                    rpar = _find_matching_paren(signature, lpar)
                    if rpar > lpar:
                        return signature[lpar + 1 : rpar]
    # Fallback: first top-level '(' outside [...] and <...>
    b_depth = 0
    a_depth = 0
    in_quote = ""
    i = 0
    while i < n:
        ch = signature[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = ""
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch in ("=", "-") and i + 1 < n and signature[i + 1] == ">":
                i += 2
                continue
            elif ch == "[":
                b_depth += 1
            elif ch == "]" and b_depth > 0:
                b_depth -= 1
            elif ch == "<":
                a_depth += 1
            elif ch == ">" and a_depth > 0:
                a_depth -= 1
            elif ch == "(" and b_depth == 0 and a_depth == 0:
                rpar = _find_matching_paren(signature, i)
                if rpar > i:
                    return signature[i + 1 : rpar]
        i += 1
    return None


def _extract_param_segments(signature: str, callable_name: str = "") -> list[str]:
    inner = extract_signature_param_inner(signature, callable_name)
    if inner is None:
        return []
    segs = split_top_level_params(inner)
    if segs and segs[0].split(":", 1)[0].strip() in ("self", "cls", "this"):
        segs = segs[1:]
    return segs


def _matches_param_types(node: SymbolNode, requested: tuple[str, ...]) -> tuple[bool, bool]:
    """Return (arg_count_match, strict_type_match) for a callable candidate."""
    if not isinstance(node.detail, CallableDetail):
        return (False, False)
    if node.detail.arg_count != len(requested):
        return (False, False)
    if not requested:
        return (True, True)
    segs = _extract_param_segments(node.detail.signature, node.name)
    if len(segs) != len(requested):
        return (True, False)
    for req_t, seg in zip(requested, segs):
        norm_req = re.sub(r"\s+", "", req_t).lower()
        norm_seg = re.sub(r"\s+", "", seg).lower()
        if norm_req not in norm_seg:
            return (True, False)
    return (True, True)


def strip_dot_slash(raw: str) -> str:
    """Strip leading './' segments without corrupting hidden dot-paths like '.agents/foo.md'."""
    s = raw.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _file_matches_prefix(file_path: str, prefix: str) -> bool:
    norm_fp = strip_dot_slash(file_path)
    norm_pre = strip_dot_slash(prefix)
    if not norm_pre:
        return True
    if "://" in norm_pre:
        norm_pre = norm_pre.split("://", 1)[1].lstrip("/")
    return norm_fp == norm_pre or norm_fp.endswith("/" + norm_pre)


def _load_symbol_group_keys(reader: SnapshotReader, symbol_ids: Sequence[str]) -> dict[str, tuple[str, int]]:
    if not symbol_ids:
        return {}
    out: dict[str, tuple[str, int]] = {}
    for chunk in iter_chunks(symbol_ids):
        placeholders = ",".join("?" for _ in chunk)
        rows = reader.query_all(
            f"SELECT symbol_id, group_key, is_primary FROM folded_groups WHERE symbol_id IN ({placeholders})",
            chunk,
        )
        for row in rows:
            out[str(row[0])] = (str(row[1]), int(str(row[2])))
    return out


def _fetch_candidate_rows(
    reader: SnapshotReader,
    parsed: ParsedSelector,
    spaces: tuple[str, ...],
) -> list[tuple[SymbolNode, str, Optional[str]]]:
    """Fetch SQLite symbol rows matching raw ID, exact FQN, FQN suffix, bare name, or bare file path."""
    params: list[object] = []
    space_clause = ""
    if spaces:
        sp_sql, sp_params = build_space_filter_clause(spaces, "s.file_path")
        space_clause = f" AND {sp_sql}"
        params.extend(sp_params)
    kind_clause = ""
    if parsed.kind_filter is not None:
        if parsed.kind_filter == "callable":
            kind_clause = " AND s.kind IN ('function', 'method', 'constructor')"
        else:
            kind_clause = " AND s.kind = ?"
            params.append(parsed.kind_filter)
    non_file_clause = "" if parsed.kind_filter == "file" else " AND s.kind != 'file'"

    qname = parsed.qualified_name
    base_sql = f"SELECT {SYMBOL_SELECT_COLS} FROM symbols s WHERE "
    # Tier 0: exact canonical symbol_id match (allows explicit '<file>::__file__')
    exact_id_rows = reader.query_all(
        base_sql + "s.symbol_id = ?" + space_clause + kind_clause + " ORDER BY s.file_path, s.start_line, s.symbol_id",
        (parsed.raw, *params),
    )
    if exact_id_rows:
        return [(row_to_symbol_node(r), str(r[15]), str(r[16]) if r[16] is not None else None) for r in exact_id_rows]

    # Tier 1: exact fqn match
    fqn_rows = reader.query_all(
        base_sql + "s.fqn = ?" + non_file_clause + space_clause + kind_clause + " ORDER BY s.file_path, s.start_line, s.symbol_id",
        (qname, *params),
    )
    if not fqn_rows and "::" in qname:
        alt_dot = qname.replace("::", ".")
        fqn_rows = reader.query_all(
            base_sql + "s.fqn = ?" + non_file_clause + space_clause + kind_clause + " ORDER BY s.file_path, s.start_line, s.symbol_id",
            (alt_dot, *params),
        )
    if not fqn_rows and "." in qname:
        alt_col = qname.replace(".", "::")
        fqn_rows = reader.query_all(
            base_sql + "s.fqn = ?" + non_file_clause + space_clause + kind_clause + " ORDER BY s.file_path, s.start_line, s.symbol_id",
            (alt_col, *params),
        )
    rows = [
        r for r in fqn_rows
        if parsed.file_prefix is None or _file_matches_prefix(str(r[15]), parsed.file_prefix)
    ]

    # Tier 2: suffix match (.qname or ::qname) or bare short name match
    if not rows:
        leaf = qname.rsplit("::", 1)[-1].rsplit(".", 1)[-1]
        name_rows = reader.query_all(
            base_sql + "s.name = ?" + non_file_clause + space_clause + kind_clause + " ORDER BY s.file_path, s.start_line, s.symbol_id",
            (leaf, *params),
        )
        for r in name_rows:
            if parsed.file_prefix is not None and not _file_matches_prefix(str(r[15]), parsed.file_prefix):
                continue
            fqn_val = str(r[3])
            if (
                fqn_val == qname
                or fqn_val.endswith("." + qname)
                or fqn_val.endswith("::" + qname)
                or (leaf == qname and str(r[1]) == qname)
            ):
                rows.append(r)

    # Tier 3: bare file-path fallback resolving to '{file_path}::__file__'
    if not rows and parsed.file_prefix is None and parsed.param_types is None and parsed.kind_filter in (None, "file"):
        norm_fp = strip_dot_slash(qname)
        if "://" in norm_fp:
            norm_fp = norm_fp.split("://", 1)[1].lstrip("/")
        if norm_fp:
            sp_only_params = tuple(params[: len(params) - (1 if parsed.kind_filter == "file" else 0)])
            file_exact = reader.query_all(
                base_sql + "s.kind = 'file' AND s.file_path = ?" + space_clause + " ORDER BY s.file_path",
                (norm_fp, *sp_only_params),
            )
            if file_exact:
                rows = list(file_exact)
            else:
                suffix = f"/{norm_fp}"
                suf_len = len(suffix)
                file_suffix = reader.query_all(
                    base_sql
                    + "s.kind = 'file' AND length(s.file_path) >= ? AND substr(s.file_path, -?) = ?"
                    + space_clause
                    + " ORDER BY s.file_path",
                    (suf_len, suf_len, suffix, *sp_only_params),
                )
                rows = list(file_suffix)

    return [
        (row_to_symbol_node(r), str(r[15]), str(r[16]) if r[16] is not None else None)
        for r in rows
    ]


def _apply_ordinal_and_params(
    cands: list[tuple[SymbolNode, str, Optional[str]]],
    parsed: ParsedSelector,
) -> list[tuple[SymbolNode, str, Optional[str]]]:
    items = list(cands)
    if parsed.param_types is not None and items:
        if not all(c[0].id == parsed.raw and not isinstance(c[0].detail, CallableDetail) for c in items):
            strict: list[tuple[SymbolNode, str, Optional[str]]] = []
            loose: list[tuple[SymbolNode, str, Optional[str]]] = []
            for c in items:
                arg_ok, type_ok = _matches_param_types(c[0], parsed.param_types)
                if type_ok:
                    strict.append(c)
                elif arg_ok:
                    loose.append(c)
            items = strict if strict else loose
    if parsed.ordinal is not None and items:
        explicit = [c for c in items if c[0].id.endswith(f"#{parsed.ordinal}")]
        if explicit:
            items = explicit
        elif 1 <= parsed.ordinal <= len(items):
            items = [items[parsed.ordinal - 1]]
        else:
            items = []
    return items


def resolve_one_selector(
    reader: SnapshotReader,
    raw_selector: str,
    *,
    spaces: tuple[str, ...] = (),
) -> ResolvedSelectorItem:
    """Deterministically resolve a single selector against an L1 SQLite snapshot."""
    try:
        parsed = parse_selector(raw_selector)
    except ValueError:
        return ResolvedSelectorItem(selector=raw_selector, status=ResolutionStatus.NOT_FOUND)
    cands = _apply_ordinal_and_params(_fetch_candidate_rows(reader, parsed, spaces), parsed)
    if not cands:
        return ResolvedSelectorItem(selector=parsed.raw, status=ResolutionStatus.NOT_FOUND)
    if len(cands) == 1:
        return ResolvedSelectorItem(
            selector=parsed.raw,
            status=ResolutionStatus.RESOLVED,
            targets=(cands[0][0],),
        )
    # Check overload group (same file, parent, fqn)
    containers = {(fp, pid, node.fqn) for node, fp, pid in cands}
    if len(containers) == 1:
        return ResolvedSelectorItem(
            selector=parsed.raw,
            status=ResolutionStatus.OVERLOAD_GROUP,
            targets=tuple(c[0] for c in cands),
        )
    # Check folded partial/header-impl group
    groups = _load_symbol_group_keys(reader, [c[0].id for c in cands])
    group_keys = {groups[c[0].id][0] for c in cands if c[0].id in groups}
    if len(group_keys) == 1 and len(groups) == len(cands):
        ordered = sorted(cands, key=lambda c: (-groups[c[0].id][1], c[1], c[0].span.start_line))
        return ResolvedSelectorItem(
            selector=parsed.raw,
            status=ResolutionStatus.RESOLVED,
            targets=tuple(c[0] for c in ordered),
        )
    ordered_amb = tuple(sorted((c[0] for c in cands), key=lambda n: (n.file_path, n.span.start_line, n.id)))
    return ResolvedSelectorItem(
        selector=parsed.raw,
        status=ResolutionStatus.AMBIGUOUS,
        ambiguous_candidates=ordered_amb,
    )


def resolve_selectors(
    reader: SnapshotReader,
    selectors: Sequence[str],
    *,
    spaces: tuple[str, ...] = (),
) -> tuple[ResolvedSelectorItem, ...]:
    """Batch-resolve symbol selectors deterministically over a lock-free snapshot."""
    return tuple(resolve_one_selector(reader, s, spaces=spaces) for s in selectors)
