"""LaTeX-style compile-time auto-numbering engine for @{num}() macro."""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Final, Optional

from yscb.agents_workflow.sdk import MacroDiagnostic

from .macro_parser import ParsedMacroInvocation

VALID_NUM_STYLES: Final[frozenset[str]] = frozenset(
    {"arabic", "alpha", "ALPHA", "roman", "ROMAN", "greek", "GREEK", "circled"}
)

_ASCII_LOWER: Final[str] = "abcdefghijklmnopqrstuvwxyz"
_ASCII_UPPER: Final[str] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GREEK_LOWER: Final[str] = "αβγδεζηθικλμνξοπρστυφχψω"
_GREEK_UPPER: Final[str] = "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
_ROMAN_PAIRS: Final[tuple[tuple[int, str], ...]] = (
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
)
_FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)$")
_HEADING_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+")


def _format_bijective(value: int, alphabet: str) -> str:
    if value <= 0:
        return str(value)
    base = len(alphabet)
    chars: list[str] = []
    cur = value
    while cur > 0:
        cur, rem = divmod(cur - 1, base)
        chars.append(alphabet[rem])
    return "".join(reversed(chars))


def _format_roman(value: int, *, upper: bool) -> str:
    if value <= 0 or value >= 4000:
        return str(value)
    parts: list[str] = []
    rem = value
    for num, sym in _ROMAN_PAIRS:
        while rem >= num:
            parts.append(sym)
            rem -= num
    res = "".join(parts)
    return res if upper else res.lower()


def _format_circled(value: int) -> str:
    if 1 <= value <= 20:
        return chr(0x2460 + value - 1)
    if 21 <= value <= 35:
        return chr(0x3251 + value - 21)
    if 36 <= value <= 50:
        return chr(0x32B1 + value - 36)
    return f"({value})"


def format_counter(value: int, style: str) -> str:
    """Format a positive integer counter using one of the 8 supported numbering styles."""
    if style == "arabic":
        return str(value)
    if style == "alpha":
        return _format_bijective(value, _ASCII_LOWER)
    if style == "ALPHA":
        return _format_bijective(value, _ASCII_UPPER)
    if style == "roman":
        return _format_roman(value, upper=False)
    if style == "ROMAN":
        return _format_roman(value, upper=True)
    if style == "greek":
        return _format_bijective(value, _GREEK_LOWER)
    if style == "GREEK":
        return _format_bijective(value, _GREEK_UPPER)
    if style == "circled":
        return _format_circled(value)
    raise ValueError(f"Unsupported numbering style: {style!r}")


def _scan_heading_levels_by_line(text: str) -> dict[int, int]:
    """Map 1-based line numbers of non-fenced Markdown headings to their '#' depth (1..6)."""
    levels: dict[int, int] = {}
    fence: Optional[tuple[str, int]] = None
    for line_no, raw_ln in enumerate(text.split("\n"), start=1):
        raw_ln = raw_ln[:-1] if raw_ln.endswith("\r") else raw_ln
        stripped = raw_ln.strip()
        if fence is None:
            m_open = _FENCE_OPEN_RE.match(raw_ln)
            if m_open is not None:
                marker, info = m_open.group(1), m_open.group(2)
                if not (marker[0] == "`" and "`" in info):
                    fence = (marker[0], len(marker))
                    continue
        else:
            f_char, f_len = fence
            if stripped and len(stripped) >= f_len and all(ch == f_char for ch in stripped):
                fence = None
            continue
        m_h = _HEADING_LINE_RE.match(raw_ln)
        if m_h is not None:
            levels[line_no] = len(m_h.group(1))
    return levels


def _extract_num_args(inv: ParsedMacroInvocation) -> tuple[str, str]:
    group = str(inv.args[0]) if len(inv.args) >= 1 else str(inv.kwargs.get("group", ""))
    style = str(inv.args[1]) if len(inv.args) >= 2 else str(inv.kwargs.get("style", ""))
    return (group, style)


def apply_autonum_pass(
    doc_id: str,
    text: str,
    invocations: Sequence[ParsedMacroInvocation],
) -> tuple[str, list[MacroDiagnostic]]:
    """Evaluate all surviving @{num}() invocations in a single document in top-to-bottom order."""
    if not invocations:
        return (text, [])
    ordered = sorted(invocations, key=lambda iv: iv.start_char)
    heading_by_line = _scan_heading_levels_by_line(text)

    used_heading_levels = [
        heading_by_line[inv.line]
        for inv in ordered
        if _extract_num_args(inv)[0] == "" and inv.line in heading_by_line
    ]
    base_level = min(used_heading_levels) if used_heading_levels else 0

    heading_counters: list[int] = []
    group_counters: dict[str, int] = {}
    diags: list[MacroDiagnostic] = []
    edits: list[tuple[int, int, str]] = []

    for idx, inv in enumerate(ordered):
        group, raw_style = _extract_num_args(inv)
        if raw_style and raw_style not in VALID_NUM_STYLES:
            diags.append(
                MacroDiagnostic(
                    call_id=f"{doc_id}:num:{idx}",
                    line=inv.line,
                    message=f"[{doc_id}] Unknown @{{num}} style '{raw_style}'.",
                    fix_hint="Supported styles: arabic, alpha, ALPHA, roman, ROMAN, greek, GREEK, circled.",
                )
            )
            continue
        eff_style = raw_style or "arabic"
        if group == "" and inv.line in heading_by_line:
            depth = heading_by_line[inv.line] - base_level + 1
            if len(heading_counters) < depth:
                heading_counters.extend([0] * (depth - len(heading_counters)))
            else:
                heading_counters = heading_counters[:depth]
            heading_counters[depth - 1] += 1
            if depth == 1:
                head_txt = format_counter(heading_counters[0], eff_style)
                rep = head_txt if eff_style == "circled" else f"{head_txt}."
            else:
                leaf_txt = format_counter(heading_counters[depth - 1], eff_style)
                rep = ".".join((*map(str, heading_counters[: depth - 1]), leaf_txt))
        else:
            next_val = group_counters.get(group, 0) + 1
            group_counters[group] = next_val
            rep = format_counter(next_val, eff_style)
        edits.append((inv.start_char, inv.end_char, rep))

    if not edits:
        return (text, diags)
    chunks: list[str] = []
    cursor = 0
    for s_c, e_c, rep in edits:
        if s_c > cursor:
            chunks.append(text[cursor:s_c])
        chunks.append(rep)
        cursor = e_c
    if cursor < len(text):
        chunks.append(text[cursor:])
    return ("".join(chunks), diags)
