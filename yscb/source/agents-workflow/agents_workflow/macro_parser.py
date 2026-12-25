"""Unified @{fn}(args...) and @{fn.begin}/.<clause>/.end macro lexer, span matcher, and static param validator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import difflib
import re
from typing import Final, Literal, Optional

from yscb.agents_workflow.sdk import (
    MacroDiagnostic,
    MacroLiteral,
    MacroParamSpec,
    MacroSpanBranch,
    MacroSpec,
)

from .ast_adapter import byte_offset_in_spans

_MACRO_HEAD_RE: Final[re.Pattern[str]] = re.compile(r"@\{([A-Za-z0-9_.-]+)\}")
_IDENT_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_INT_RE: Final[re.Pattern[str]] = re.compile(r"-?[0-9]+")


@dataclass(frozen=True, slots=True)
class _RawMarker:
    raw_name: str
    base_name: str
    clause: Optional[str]
    start_char: int
    end_char: int
    line: int
    args: tuple[MacroLiteral, ...]
    kwargs: Mapping[str, MacroLiteral]
    standalone_start: int
    standalone_end: int
    is_standalone: bool


@dataclass(frozen=True, slots=True)
class ParsedMacroInvocation:
    """Single top-level parsed macro invocation (call or span) with exact char/byte spans."""

    macro_name: str
    kind: Literal["call", "span"]
    start_char: int
    end_char: int
    standalone_start: int
    standalone_end: int
    is_standalone: bool
    line: int
    args: tuple[MacroLiteral, ...] = ()
    kwargs: Mapping[str, MacroLiteral] = field(default_factory=dict)
    branches: tuple[MacroSpanBranch, ...] = ()


def _standalone_bounds(text: str, start_char: int, end_char: int) -> tuple[bool, int, int]:
    line_start = text.rfind("\n", 0, start_char) + 1
    nl_pos = text.find("\n", end_char)
    line_end = nl_pos + 1 if nl_pos >= 0 else len(text)
    prefix = text[line_start:start_char]
    suffix = text[end_char:line_end]
    if prefix.strip(" \t") == "" and suffix.strip(" \t\r\n") == "":
        return (True, line_start, line_end)
    return (False, start_char, end_char)


def _parse_string_literal(text: str, pos: int) -> tuple[str, int]:
    start = pos + 1
    end_q = text.find('"', start)
    if end_q != -1:
        raw_slice = text[start:end_q]
        if "\\" not in raw_slice and "\n" not in raw_slice:
            return (raw_slice, end_q + 1)
    chars: list[str] = []
    idx = start
    n = len(text)
    while idx < n:
        ch = text[idx]
        if ch == '"':
            return ("".join(chars), idx + 1)
        if ch == "\\":
            if idx + 1 >= n:
                raise ValueError("Unterminated escape sequence in macro string literal.")
            nxt = text[idx + 1]
            if nxt == "n":
                chars.append("\n")
            elif nxt == "t":
                chars.append("\t")
            elif nxt in ('"', "\\"):
                chars.append(nxt)
            else:
                chars.append("\\")
                chars.append(nxt)
            idx += 2
            continue
        if ch == "\n":
            raise ValueError("Unterminated string literal in macro arguments.")
        chars.append(ch)
        idx += 1
    raise ValueError("Unterminated string literal in macro arguments.")


def _parse_literal_value(text: str, pos: int) -> tuple[MacroLiteral, int]:
    n = len(text)
    while pos < n and text[pos] in " \t":
        pos += 1
    if pos >= n:
        raise ValueError("Unexpected end of macro argument list.")
    ch = text[pos]
    if ch == '"':
        return _parse_string_literal(text, pos)
    for tok, val in (("true", True), ("True", True), ("false", False), ("False", False)):
        if text.startswith(tok, pos):
            end_p = pos + len(tok)
            if end_p >= n or text[end_p] in " \t,)":
                return (val, end_p)
    m_int = _INT_RE.match(text, pos)
    if m_int is not None:
        end_p = m_int.end()
        if end_p >= n or text[end_p] in " \t,)":
            return (int(m_int.group(0)), end_p)
    raise ValueError(f"Unsupported macro literal near {text[pos : pos + 16]!r}; expected str, int, or bool.")


def _parse_arg_list(text: str, open_paren_pos: int) -> tuple[tuple[MacroLiteral, ...], dict[str, MacroLiteral], int]:
    pos = open_paren_pos + 1
    n = len(text)
    if pos < n:
        ch0 = text[pos]
        if ch0 == ")":
            return ((), {}, pos + 1)
        if ch0 == '"':
            end_q = text.find('"', pos + 1)
            if end_q != -1 and end_q + 1 < n and text[end_q + 1] == ")":
                raw_slice = text[pos + 1 : end_q]
                if "\\" not in raw_slice and "\n" not in raw_slice:
                    return ((raw_slice,), {}, end_q + 2)
    args: list[MacroLiteral] = []
    kwargs: dict[str, MacroLiteral] = {}
    seen_kw = False
    while pos < n:
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos >= n:
            raise ValueError("Unclosed '(' in macro invocation.")
        cur_ch = text[pos]
        if cur_ch == ")":
            return (tuple(args), kwargs, pos + 1)
        is_kw = False
        if cur_ch != '"':
            m_id = _IDENT_RE.match(text, pos)
            if m_id is not None:
                after_id = m_id.end()
                while after_id < n and text[after_id] in " \t":
                    after_id += 1
                if after_id < n and text[after_id] == "=":
                    is_kw = True
                    key = m_id.group(0)
                    if key in kwargs:
                        raise ValueError(f"Duplicate keyword argument '{key}' in macro invocation.")
                    val, pos = _parse_literal_value(text, after_id + 1)
                    kwargs[key] = val
                    seen_kw = True
        if not is_kw:
            if seen_kw:
                raise ValueError("Positional argument cannot follow keyword argument in macro invocation.")
            val, pos = _parse_literal_value(text, pos)
            args.append(val)
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos < n and text[pos] == ",":
            pos += 1
            continue
        if pos < n and text[pos] == ")":
            return (tuple(args), kwargs, pos + 1)
        raise ValueError(f"Expected ',' or ')' in macro argument list near {text[pos : pos + 12]!r}.")
    raise ValueError("Unclosed '(' in macro invocation.")


def _matches_param_type(val: MacroLiteral, ptype: Literal["str", "int", "bool", "scalar"]) -> bool:
    if ptype == "str":
        return type(val) is str
    if ptype == "bool":
        return type(val) is bool
    if ptype == "int":
        return type(val) is int
    return type(val) in (str, int, bool)


def validate_macro_params(
    macro_name: str,
    spec: MacroSpec,
    args: tuple[MacroLiteral, ...],
    kwargs: Mapping[str, MacroLiteral],
    *,
    line: int,
    call_id: str,
) -> Optional[MacroDiagnostic]:
    """Validate positional & keyword literal args against MacroSpec.params before IPC."""
    param_map: dict[str, MacroParamSpec] = {p.name: p for p in spec.params}
    if len(args) > len(spec.params):
        return MacroDiagnostic(
            call_id=call_id,
            line=line,
            message=f"Macro '@{{{macro_name}}}' expects at most {len(spec.params)} positional arg(s), got {len(args)}.",
            fix_hint="Remove excess positional arguments or use named keyword parameters.",
        )
    bound: dict[str, MacroLiteral] = {}
    for idx, val in enumerate(args):
        pspec = spec.params[idx]
        if not _matches_param_type(val, pspec.type):
            return MacroDiagnostic(
                call_id=call_id,
                line=line,
                message=f"Macro '@{{{macro_name}}}' param '{pspec.name}' expects {pspec.type}, got {type(val).__name__}.",
                fix_hint=f"Pass a valid {pspec.type} literal for '{pspec.name}'.",
            )
        bound[pspec.name] = val
    for k, val in kwargs.items():
        if k in bound:
            return MacroDiagnostic(
                call_id=call_id,
                line=line,
                message=f"Macro '@{{{macro_name}}}' received duplicate value for parameter '{k}'.",
                fix_hint="Pass each parameter either positionally or by keyword, not both.",
            )
        pspec_opt = param_map.get(k)
        if pspec_opt is None:
            if not spec.allow_kwargs:
                return MacroDiagnostic(
                    call_id=call_id,
                    line=line,
                    message=f"Macro '@{{{macro_name}}}' does not accept unknown parameter '{k}'.",
                    fix_hint=f"Allowed parameters: {', '.join(p.name for p in spec.params) or '(none)'}.",
                )
            continue
        if not _matches_param_type(val, pspec_opt.type):
            return MacroDiagnostic(
                call_id=call_id,
                line=line,
                message=f"Macro '@{{{macro_name}}}' param '{k}' expects {pspec_opt.type}, got {type(val).__name__}.",
                fix_hint=f"Pass a valid {pspec_opt.type} literal for '{k}'.",
            )
        bound[k] = val
    for pspec in spec.params:
        if pspec.required and pspec.name not in bound:
            return MacroDiagnostic(
                call_id=call_id,
                line=line,
                message=f"Macro '@{{{macro_name}}}' missing required parameter '{pspec.name}'.",
                fix_hint=f"Provide '{pspec.name}' ({pspec.type}) when calling '@{{{macro_name}}}(...)'.",
            )
    return None


def _resolve_marker_spec(
    raw_name: str,
    specs: Mapping[str, MacroSpec],
) -> tuple[Optional[str], Optional[str], Optional[MacroSpec]]:
    direct = specs.get(raw_name)
    if direct is not None and direct.kind == "call":
        return (raw_name, None, direct)
    if "." in raw_name:
        base, clause = raw_name.rsplit(".", 1)
        span_spec = specs.get(base)
        if span_spec is not None and span_spec.kind == "span":
            return (base, clause, span_spec)
    if direct is not None and direct.kind == "span":
        return (raw_name, None, direct)
    return (None, None, None)


def _extract_body_slice(text: str, prev_m: _RawMarker, next_m: _RawMarker) -> str:
    b_start = prev_m.standalone_end if prev_m.is_standalone else prev_m.end_char
    b_end = next_m.standalone_start if next_m.is_standalone else next_m.start_char
    return text[b_start:b_end] if b_end >= b_start else ""


def parse_macro_invocations(
    text: str,
    specs: Mapping[str, MacroSpec],
    *,
    stage: Literal["stage1", "stage2"],
    html_comment_spans: Sequence[tuple[int, int]] = (),
) -> tuple[tuple[ParsedMacroInvocation, ...], tuple[MacroDiagnostic, ...]]:
    """Parse outer-first macro invocations for `stage`, respecting opaque shields and HTML comments."""
    invocations: list[ParsedMacroInvocation] = []
    diags: list[MacroDiagnostic] = []
    all_names: Optional[list[str]] = None

    # Active outer span frame: (base_name, spec, is_shield_only, depth, branch_markers)
    active_span: Optional[tuple[str, MacroSpec, bool, int, list[_RawMarker]]] = None
    # Nested opaque span shield active inside a parse_inner=True outer span: (opaque_name, depth, open_line)
    inner_opaque: Optional[tuple[str, int, int]] = None
    pos = 0
    n = len(text)
    call_seq = 0
    is_ascii = text.isascii() if html_comment_spans else True
    last_byte_c = 0
    last_byte_off = 0
    last_line_c = 0
    cur_line = 1

    while pos < n:
        at_pos = text.find("@{", pos)
        if at_pos == -1:
            break
        m = _MACRO_HEAD_RE.match(text, at_pos)
        if m is None:
            pos = at_pos + 2
            continue
        start_c = at_pos
        if html_comment_spans:
            if is_ascii:
                b_off = start_c
            else:
                last_byte_off += len(text[last_byte_c:start_c].encode("utf-8"))
                last_byte_c = start_c
                b_off = last_byte_off
            if byte_offset_in_spans(b_off, html_comment_spans):
                pos = m.end()
                continue

        raw_name = m.group(1)
        cur_line += text.count("\n", last_line_c, start_c)
        last_line_c = start_c
        line_no = cur_line
        base_name, clause, spec = _resolve_marker_spec(raw_name, specs)

        if active_span is not None:
            sp_name, sp_spec, is_shield, sp_depth, sp_markers = active_span
            if not sp_spec.parse_inner:
                if base_name != sp_name or clause not in ("begin", "end"):
                    pos = m.end()
                    continue
                if m.end() >= n or text[m.end()] != "(":
                    pos = m.end()
                    continue
                try:
                    m_args, m_kwargs, end_c = _parse_arg_list(text, m.end())
                except ValueError as exc:
                    diags.append(MacroDiagnostic(call_id=f"parse:{line_no}", line=line_no, message=str(exc)))
                    pos = m.end()
                    continue
                pos = end_c
                if clause == "begin":
                    active_span = (sp_name, sp_spec, is_shield, sp_depth + 1, sp_markers)
                    continue
                if sp_depth > 1:
                    active_span = (sp_name, sp_spec, is_shield, sp_depth - 1, sp_markers)
                    continue
                is_st, st_s, st_e = _standalone_bounds(text, start_c, end_c)
                end_m = _RawMarker(raw_name, sp_name, "end", start_c, end_c, line_no, m_args, m_kwargs, st_s, st_e, is_st)
                if not is_shield:
                    beg_m = sp_markers[0]
                    raw_body = _extract_body_slice(text, beg_m, end_m)
                    o_start = beg_m.standalone_start if beg_m.is_standalone else beg_m.start_char
                    o_end = end_m.standalone_end if end_m.is_standalone else end_m.end_char
                    invocations.append(
                        ParsedMacroInvocation(
                            macro_name=sp_name,
                            kind="span",
                            start_char=o_start,
                            end_char=o_end,
                            standalone_start=o_start,
                            standalone_end=o_end,
                            is_standalone=(beg_m.is_standalone and end_m.is_standalone),
                            line=beg_m.line,
                            branches=(MacroSpanBranch(clause="begin", line=beg_m.line, args=beg_m.args, kwargs=beg_m.kwargs, raw_body=raw_body),),
                        )
                    )
                active_span = None
                continue

            if inner_opaque is not None:
                op_name, op_depth, op_line = inner_opaque
                if base_name == op_name and clause in ("begin", "end") and m.end() < n and text[m.end()] == "(":
                    try:
                        _op_args, _op_kwargs, end_c = _parse_arg_list(text, m.end())
                    except ValueError as exc:
                        diags.append(MacroDiagnostic(call_id=f"parse:{line_no}", line=line_no, message=str(exc)))
                        pos = m.end()
                        continue
                    pos = end_c
                    if clause == "begin":
                        inner_opaque = (op_name, op_depth + 1, op_line)
                    elif op_depth > 1:
                        inner_opaque = (op_name, op_depth - 1, op_line)
                    else:
                        inner_opaque = None
                    continue
                pos = m.end()
                continue

            if (
                spec is not None
                and base_name is not None
                and spec.kind == "span"
                and not spec.parse_inner
                and clause == "begin"
                and m.end() < n
                and text[m.end()] == "("
            ):
                try:
                    _op_args, _op_kwargs, end_c = _parse_arg_list(text, m.end())
                except ValueError as exc:
                    diags.append(MacroDiagnostic(call_id=f"parse:{line_no}", line=line_no, message=str(exc)))
                    pos = m.end()
                    continue
                pos = end_c
                inner_opaque = (base_name, 1, line_no)
                continue

            if base_name == sp_name and clause is not None and m.end() < n and text[m.end()] == "(":
                try:
                    m_args, m_kwargs, end_c = _parse_arg_list(text, m.end())
                except ValueError as exc:
                    diags.append(MacroDiagnostic(call_id=f"parse:{line_no}", line=line_no, message=str(exc)))
                    pos = m.end()
                    continue
                pos = end_c
                is_st, st_s, st_e = _standalone_bounds(text, start_c, end_c)
                cur_m = _RawMarker(raw_name, sp_name, clause, start_c, end_c, line_no, m_args, m_kwargs, st_s, st_e, is_st)
                if clause == "begin":
                    active_span = (sp_name, sp_spec, is_shield, sp_depth + 1, sp_markers)
                elif clause == "end":
                    if sp_depth > 1:
                        active_span = (sp_name, sp_spec, is_shield, sp_depth - 1, sp_markers)
                    else:
                        branches: list[MacroSpanBranch] = []
                        all_marks = [*sp_markers, cur_m]
                        for bi in range(len(sp_markers)):
                            bm = all_marks[bi]
                            nm = all_marks[bi + 1]
                            branches.append(
                                MacroSpanBranch(
                                    clause=bm.clause or "begin",
                                    line=bm.line,
                                    args=bm.args,
                                    kwargs=bm.kwargs,
                                    raw_body=_extract_body_slice(text, bm, nm),
                                )
                            )
                        beg_m = sp_markers[0]
                        o_start = beg_m.standalone_start if beg_m.is_standalone else beg_m.start_char
                        o_end = cur_m.standalone_end if cur_m.is_standalone else cur_m.end_char
                        invocations.append(
                            ParsedMacroInvocation(
                                macro_name=sp_name,
                                kind="span",
                                start_char=o_start,
                                end_char=o_end,
                                standalone_start=o_start,
                                standalone_end=o_end,
                                is_standalone=(beg_m.is_standalone and cur_m.is_standalone),
                                line=beg_m.line,
                                branches=tuple(branches),
                            )
                        )
                        active_span = None
                elif sp_depth == 1:
                    sp_markers.append(cur_m)
                continue
            pos = m.end()
            continue

        if m.end() >= n or text[m.end()] != "(":
            if spec is not None or stage == "stage2":
                diags.append(
                    MacroDiagnostic(
                        call_id=f"parse:{line_no}",
                        line=line_no,
                        message=f"Macro '@{{{raw_name}}}' must include parentheses '()'.",
                        fix_hint=f"Write '@{{{raw_name}}}()' with explicit parentheses.",
                    )
                )
            pos = m.end()
            continue

        try:
            m_args, m_kwargs, end_c = _parse_arg_list(text, m.end())
        except ValueError as exc:
            diags.append(MacroDiagnostic(call_id=f"parse:{line_no}", line=line_no, message=str(exc)))
            pos = m.end()
            continue
        pos = end_c

        if spec is None or base_name is None:
            if stage == "stage2":
                if all_names is None:
                    all_names = sorted(specs.keys())
                hint_matches = difflib.get_close_matches(raw_name.split(".", 1)[0], all_names, n=3)
                hint = f"Did you mean: {', '.join(hint_matches)}?" if hint_matches else f"Registered macros: {', '.join(all_names)}."
                diags.append(
                    MacroDiagnostic(
                        call_id=f"unknown:{line_no}",
                        line=line_no,
                        message=f"Unknown macro '@{{{raw_name}}}'.",
                        fix_hint=hint,
                    )
                )
            continue

        if spec.kind == "span":
            if clause is None:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"span:{line_no}",
                        line=line_no,
                        message=f"Span macro '@{{{base_name}}}' must be called with '.begin(...)' and '.end()'.",
                        fix_hint=f"Use '@{{{base_name}.begin}}(...) ... @{{{base_name}.end}}()'.",
                    )
                )
                continue
            if clause != "begin":
                if spec.stage == stage or not spec.parse_inner:
                    diags.append(
                        MacroDiagnostic(
                            call_id=f"orphan:{line_no}",
                            line=line_no,
                            message=f"Unexpected '@{{{raw_name}}}' without a matching '@{{{base_name}.begin}}(...)'.",
                            fix_hint=f"Ensure '@{{{base_name}.begin}}(...)' precedes '@{{{raw_name}}}'.",
                        )
                    )
                continue
            is_shield_only = (spec.stage != stage) and (not spec.parse_inner)
            if spec.stage != stage and not is_shield_only:
                continue
            call_seq += 1
            if not is_shield_only:
                p_err = validate_macro_params(base_name, spec, m_args, m_kwargs, line=line_no, call_id=f"p:{call_seq}")
                if p_err is not None:
                    diags.append(p_err)
            is_st, st_s, st_e = _standalone_bounds(text, start_c, end_c)
            beg_m = _RawMarker(raw_name, base_name, "begin", start_c, end_c, line_no, m_args, m_kwargs, st_s, st_e, is_st)
            active_span = (base_name, spec, is_shield_only, 1, [beg_m])
            continue

        if spec.stage != stage:
            continue
        call_seq += 1
        p_err = validate_macro_params(base_name, spec, m_args, m_kwargs, line=line_no, call_id=f"p:{call_seq}")
        if p_err is not None:
            diags.append(p_err)
            continue
        is_st, st_s, st_e = _standalone_bounds(text, start_c, end_c)
        invocations.append(
            ParsedMacroInvocation(
                macro_name=base_name,
                kind="call",
                start_char=start_c,
                end_char=end_c,
                standalone_start=st_s,
                standalone_end=st_e,
                is_standalone=is_st,
                line=line_no,
                args=m_args,
                kwargs=m_kwargs,
            )
        )

    if inner_opaque is not None:
        op_name, _op_depth, op_line = inner_opaque
        diags.append(
            MacroDiagnostic(
                call_id=f"unclosed:{op_line}",
                line=op_line,
                message=f"Unclosed span macro '@{{{op_name}.begin}}' opened at line {op_line}.",
                fix_hint=f"Add matching '@{{{op_name}.end}}()'.",
            )
        )

    if active_span is not None:
        sp_name, _sp_spec, _is_sh, _sp_depth, sp_markers = active_span
        open_line = sp_markers[0].line
        diags.append(
            MacroDiagnostic(
                call_id=f"unclosed:{open_line}",
                line=open_line,
                message=f"Unclosed span macro '@{{{sp_name}.begin}}' opened at line {open_line}.",
                fix_hint=f"Add matching '@{{{sp_name}.end}}()'.",
            )
        )

    return (tuple(invocations), tuple(diags))
