"""Pure-stdlib YAML-subset frontmatter parser, validator, and lossless name rewriter.

Used in two phases:
1. Pre-Stage 2: lightweight delimiter check (`has_frontmatter_delimiters`).
2. Post-Stage 2: strict stdlib YAML-subset parse rejecting duplicate keys and unquoted
   ': ' / trailing ':' scalars, validating `name` / `description`, and rewriting `name:`
   to the effective affixed skill name.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Final, Optional

_DELIM_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^---[ \t]*\r?$")
_KEY_VAL_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z0-9_-]+)[ \t]*:(?:[ \t]+(.*)|[ \t]*)$")
_LIST_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]+-[ \t]+(.*)$")


@dataclass(frozen=True, slots=True)
class ParsedFrontmatter:
    """Parsed frontmatter dictionary plus exact byte/char boundaries for lossless editing."""

    fields: Mapping[str, object]
    name_line_span: Optional[tuple[int, int]]


def _find_frontmatter_block(text: str) -> Optional[tuple[int, int]]:
    """Return (content_start, content_end) character offsets if text starts with --- block."""
    if not text.startswith("---"):
        return None
    lines = text.splitlines(keepends=True)
    if not lines or _DELIM_LINE_RE.match(lines[0].rstrip("\r\n")) is None:
        return None
    pos = len(lines[0])
    content_start = pos
    for idx in range(1, len(lines)):
        raw_line = lines[idx]
        if _DELIM_LINE_RE.match(raw_line.rstrip("\r\n")) is not None:
            return (content_start, pos)
        pos += len(raw_line)
    return None


def has_frontmatter_delimiters(text: str) -> bool:
    """Return True if text begins with a properly closed YAML frontmatter block."""
    return _find_frontmatter_block(text) is not None


_DQ_ESCAPE_RE: Final[re.Pattern[str]] = re.compile(r'\\(["\\ntr])')
_DQ_ESCAPE_MAP: Final[dict[str, str]] = {
    '"': '"',
    "\\": "\\",
    "n": "\n",
    "t": "\t",
    "r": "\r",
}
_INLINE_COMMENT_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]+#")


def _strip_unquoted_comment(s: str) -> str:
    """Strip a trailing YAML '#' comment outside single/double quotes before quote parsing."""
    if not s:
        return s
    if s[0] == '"':
        idx = 1
        n = len(s)
        while idx < n:
            ch = s[idx]
            if ch == "\\" and idx + 1 < n:
                idx += 2
                continue
            if ch == '"':
                tail = s[idx + 1 :]
                if not tail:
                    return s
                if tail[0] in (" ", "\t") and tail.lstrip(" \t").startswith("#"):
                    return s[: idx + 1]
                return s
            idx += 1
        return s
    if s[0] == "'":
        idx = 1
        n = len(s)
        while idx < n:
            if s[idx] == "'":
                if idx + 1 < n and s[idx + 1] == "'":
                    idx += 2
                    continue
                tail = s[idx + 1 :]
                if not tail:
                    return s
                if tail[0] in (" ", "\t") and tail.lstrip(" \t").startswith("#"):
                    return s[: idx + 1]
                return s
            idx += 1
        return s
    if s.startswith("#"):
        return ""
    m_c = _INLINE_COMMENT_RE.search(s)
    if m_c is not None:
        return s[: m_c.start()].rstrip(" \t")
    return s


def _parse_scalar(raw: str) -> object:
    s = _strip_unquoted_comment(raw.strip())
    if not s:
        return ""
    if s[0] == '"' and len(s) >= 2 and s[-1] == '"':
        inner = s[1:-1]
        return _DQ_ESCAPE_RE.sub(lambda m: _DQ_ESCAPE_MAP[m.group(1)], inner)
    if s[0] == "'" and len(s) >= 2 and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s[0] in ("'", '"'):
        raise ValueError(f"Unterminated quoted YAML scalar: {raw!r}")
    if s[0] == "@":
        raise ValueError(f"Unquoted reserved YAML indicator '@' in scalar: {raw!r}")
    if ": " in s or s.endswith(":"):
        raise ValueError(
            f"Unquoted YAML scalar contains ': ' or trailing ':' (invalid in strict YAML 1.2): {raw!r}. "
            "Wrap the scalar value in single or double quotes."
        )
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?[0-9]+", s):
        return int(s)
    return s


def _collect_block_scalar(
    lines: list[str], start_idx: int, style: str
) -> tuple[str, int]:
    """Read indented YAML literal '|' or folded '>' block scalar lines."""
    collected: list[str] = []
    idx = start_idx
    base_indent: Optional[int] = None
    while idx < len(lines):
        raw = lines[idx].rstrip("\r\n")
        if not raw.strip():
            collected.append("")
            idx += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0:
            break
        if base_indent is None:
            base_indent = indent
        cut = min(indent, base_indent)
        collected.append(raw[cut:])
        idx += 1
    while collected and collected[-1] == "":
        collected.pop()
    if style.startswith(">"):
        text_val = " ".join(part.strip() for part in collected if part.strip())
    else:
        text_val = "\n".join(collected)
    return (text_val, idx)


def parse_frontmatter(text: str) -> ParsedFrontmatter:
    """Strictly parse top YAML-subset frontmatter, rejecting malformed syntax and duplicate keys."""
    bounds = _find_frontmatter_block(text)
    if bounds is None:
        raise ValueError("Missing or unclosed YAML frontmatter '---' delimiters.")
    c_start, c_end = bounds
    block_text = text[c_start:c_end]
    lines = block_text.splitlines(keepends=True)

    fields: dict[str, object] = {}
    name_line_span: Optional[tuple[int, int]] = None
    idx = 0
    char_pos = c_start
    while idx < len(lines):
        raw_line = lines[idx]
        line_start = char_pos
        line_end = char_pos + len(raw_line)
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            char_pos = line_end
            idx += 1
            continue
        if stripped.startswith("@"):
            raise ValueError(f"Unexpanded macro or reserved '@' in YAML frontmatter: {stripped!r}")
        m = _KEY_VAL_RE.match(raw_line.rstrip("\r\n"))
        if m is None:
            raise ValueError(f"Invalid YAML frontmatter line: {stripped!r}")
        key = m.group(1)
        if key in fields:
            raise ValueError(f"Duplicate YAML frontmatter key: {key!r}")
        val_part = (m.group(2) or "").strip()
        if key == "name":
            name_line_span = (line_start, line_end)
        if val_part in ("|", "|-", "|+", ">", ">-", ">+"):
            text_val, next_idx = _collect_block_scalar(lines, idx + 1, val_part)
            fields[key] = text_val
            for consumed in range(idx, next_idx):
                char_pos += len(lines[consumed])
            idx = next_idx
            continue
        if val_part == "":
            items: list[object] = []
            scan = idx + 1
            while scan < len(lines):
                sub_raw = lines[scan].rstrip("\r\n")
                if not sub_raw.strip() or sub_raw.strip().startswith("#"):
                    scan += 1
                    continue
                lm = _LIST_ITEM_RE.match(sub_raw)
                if lm is None:
                    break
                items.append(_parse_scalar(lm.group(1)))
                scan += 1
            fields[key] = tuple(items) if items else ""
            for consumed in range(idx, scan):
                char_pos += len(lines[consumed])
            idx = scan
            continue
        fields[key] = _parse_scalar(val_part)
        char_pos = line_end
        idx += 1

    return ParsedFrontmatter(fields=fields, name_line_span=name_line_span)


def rewrite_frontmatter_name(text: str, new_name: str) -> str:
    """Losslessly rewrite the frontmatter `name:` line to `new_name` preserving EOL style."""
    parsed = parse_frontmatter(text)
    if parsed.name_line_span is None:
        raise ValueError("Frontmatter does not contain a 'name:' field.")
    start, end = parsed.name_line_span
    old_line = text[start:end]
    eol = "\r\n" if old_line.endswith("\r\n") else ("\n" if old_line.endswith("\n") else "")
    return f"{text[:start]}name: {new_name}{eol}{text[end:]}"


def upsert_frontmatter_bool(text: str, key: str, value: bool) -> str:
    """Insert `key: true|false` at the end of frontmatter if absent; idempotent when already present."""
    parsed = parse_frontmatter(text)
    if key in parsed.fields:
        return text
    bounds = _find_frontmatter_block(text)
    if bounds is None:
        raise ValueError("Missing or unclosed YAML frontmatter '---' delimiters.")
    c_start, c_end = bounds
    eol = "\r\n" if "\r\n" in text[:c_end] else "\n"
    prefix = text[:c_end]
    sep = "" if (not prefix[c_start:] or prefix.endswith("\n")) else eol
    bool_lit = "true" if value else "false"
    return f"{prefix}{sep}{key}: {bool_lit}{eol}{text[c_end:]}"
