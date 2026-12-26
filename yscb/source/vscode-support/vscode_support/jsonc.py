"""Token-preserving top-level JSONC patcher for .vscode/settings.json."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Final, Optional

from core.surface.sdk import ErrorCode, YscbError
from core.surface.sdk.advanced import JsonValue

MANAGED_SETTINGS_KEYS: Final[frozenset[str]] = frozenset(
    {
        "python.analysis.stubPath",
        "python.analysis.extraPaths",
        "files.watcherExclude",
        "search.exclude",
        "json.schemas",
        "_yscb_managed",
    }
)


@dataclass(frozen=True, slots=True)
class TopLevelPropertySpan:
    """Exact character offsets of a top-level JSONC object property."""

    key_name: str
    key_start: int
    key_end: int
    value_start: int
    value_end: int
    comma_span: Optional[tuple[int, int]]


def _reject_nonfinite_json_constant(token: str) -> object:
    raise ValueError(f"Non-finite JSON constant not allowed: {token!r}")


def _skip_string(text: str, pos: int) -> int:
    """Advance past a double-quoted JSON string starting at pos; raise CONFIG_INVALID on EOF."""
    n = len(text)
    i = pos + 1
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return i + 1
        i += 1
    raise YscbError(ErrorCode.CONFIG_INVALID, "Unterminated string literal in JSONC.")


def _skip_ws_and_comments(text: str, pos: int) -> int:
    """Advance past whitespace, // line comments, and /* ... */ block comments."""
    n = len(text)
    i = pos
    while i < n:
        ch = text[i]
        if ch in " \t\r\n\ufeff":
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                nl = text.find("\n", i + 2)
                i = n if nl < 0 else nl + 1
                continue
            if nxt == "*":
                end_blk = text.find("*/", i + 2)
                if end_blk < 0:
                    raise YscbError(ErrorCode.CONFIG_INVALID, "Unterminated block comment in JSONC.")
                i = end_blk + 2
                continue
        break
    return i


def _skip_json_value(text: str, pos: int) -> int:
    """Advance past a complete JSON value starting at pos; return exact end offset before whitespace/comments."""
    n = len(text)
    if pos >= n:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Unexpected end of JSONC while reading value.")
    ch = text[pos]
    if ch == '"':
        return _skip_string(text, pos)
    if ch in "{[":
        stack = [ch]
        i = pos + 1
        while i < n and stack:
            cur = text[i]
            if cur == '"':
                i = _skip_string(text, i)
                continue
            if cur == "/" and i + 1 < n and text[i + 1] in ("/", "*"):
                i = _skip_ws_and_comments(text, i)
                continue
            if cur in "{[":
                stack.append(cur)
                i += 1
                continue
            if cur in "}]":
                opener = stack.pop()
                if (opener == "{" and cur != "}") or (opener == "[" and cur != "]"):
                    raise YscbError(ErrorCode.CONFIG_INVALID, "Mismatched bracket/brace in JSONC.")
                i += 1
                if not stack:
                    return i
                continue
            i += 1
        raise YscbError(ErrorCode.CONFIG_INVALID, "Unclosed container in JSONC.")
    i = pos
    while i < n:
        cur = text[i]
        if cur in " \t\r\n,}]":
            break
        if cur == "/" and i + 1 < n and text[i + 1] in ("/", "*"):
            break
        i += 1
    if i == pos:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Unexpected token at offset {pos} in JSONC.")
    return i


def scan_top_level_properties(text: str) -> tuple[int, int, tuple[TopLevelPropertySpan, ...]]:
    """Scan top-level JSONC object; return (open_brace_idx, close_brace_idx, property_spans)."""
    n = len(text)
    i = _skip_ws_and_comments(text, 0)
    if i >= n or text[i] != "{":
        raise YscbError(ErrorCode.CONFIG_INVALID, "JSONC settings file must have a top-level JSON object.")
    open_idx = i
    i = _skip_ws_and_comments(text, i + 1)
    props: list[TopLevelPropertySpan] = []
    while i < n:
        if text[i] == "}":
            tail = _skip_ws_and_comments(text, i + 1)
            if tail != n:
                raise YscbError(ErrorCode.CONFIG_INVALID, "Unexpected trailing content after top-level JSONC object.")
            return (open_idx, i, tuple(props))
        if text[i] != '"':
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected string key at offset {i} in JSONC.")
        key_start = i
        key_end = _skip_string(text, i)
        try:
            key_raw = json.loads(text[key_start:key_end])
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid JSONC string key: {exc}") from exc
        if type(key_raw) is not str:
            raise YscbError(ErrorCode.CONFIG_INVALID, "Top-level JSONC key must decode to str.")
        i = _skip_ws_and_comments(text, key_end)
        if i >= n or text[i] != ":":
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected ':' after key {key_raw!r} in JSONC.")
        val_start = _skip_ws_and_comments(text, i + 1)
        val_end = _skip_json_value(text, val_start)
        i = _skip_ws_and_comments(text, val_end)
        comma_span: Optional[tuple[int, int]] = None
        if i < n and text[i] == ",":
            comma_span = (i, i + 1)
            i = _skip_ws_and_comments(text, i + 1)
        props.append(
            TopLevelPropertySpan(
                key_name=key_raw,
                key_start=key_start,
                key_end=key_end,
                value_start=val_start,
                value_end=val_end,
                comma_span=comma_span,
            )
        )
        if comma_span is None and i < n and text[i] != "}":
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Missing ',' after property {key_raw!r} in JSONC.")
    raise YscbError(ErrorCode.CONFIG_INVALID, "Unclosed top-level '{' in JSONC.")


def normalize_jsonc_for_validation(text: str) -> str:
    """Strip JSONC comments and trailing commas before ]/} outside strings for strict json.loads validation."""
    n = len(text)
    tokens: list[str] = []
    i = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            end_s = _skip_string(text, i)
            tokens.append(text[i:end_s])
            i = end_s
            continue
        if ch == "/" and i + 1 < n and text[i + 1] in ("/", "*"):
            i = _skip_ws_and_comments(text, i)
            tokens.append(" ")
            continue
        if ch == "\ufeff":
            tokens.append(" ")
            i += 1
            continue
        if ch == ",":
            nxt = _skip_ws_and_comments(text, i + 1)
            if nxt < n and text[nxt] in "]}":
                i += 1
                continue
        tokens.append(ch)
        i += 1
    return "".join(tokens)


def _parse_normalized_jsonc_object(text: str) -> dict[str, JsonValue]:
    """Normalize comments/BOM/trailing commas and parse top-level JSON object (caller already scanned)."""
    normalized = normalize_jsonc_for_validation(text)
    try:
        parsed = json.loads(normalized, parse_constant=_reject_nonfinite_json_constant)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid JSONC settings syntax: {exc}") from exc
    if not isinstance(parsed, dict):
        raise YscbError(ErrorCode.CONFIG_INVALID, "JSONC settings top-level value must be an object.")
    return parsed


def parse_jsonc_object(text: str) -> dict[str, JsonValue]:
    """Validate and parse a JSONC string whose top-level value must be a JSON object."""
    _ = scan_top_level_properties(text)
    return _parse_normalized_jsonc_object(text)


def _detect_format(text: str, props: tuple[TopLevelPropertySpan, ...]) -> tuple[str, str]:
    """Detect newline style and top-level indentation from existing JSONC text."""
    nl = "\r\n" if "\r\n" in text else "\n"
    if props:
        first_key = props[0].key_start
        line_start = text.rfind("\n", 0, first_key)
        prefix = text[line_start + 1 : first_key] if line_start >= 0 else text[:first_key]
        if prefix and all(c in " \t" for c in prefix):
            return (nl, prefix)
    return (nl, "  ")


def _format_indented_value(val: JsonValue, indent: str, nl: str) -> str:
    """Serialize a JSON value with deterministic indentation and no trailing commas."""
    raw = json.dumps(val, indent=2, ensure_ascii=False, allow_nan=False)
    lines = raw.split("\n")
    if len(lines) == 1:
        return raw
    return nl.join([lines[0], *(f"{indent}{ln}" for ln in lines[1:])])


def _compute_removal_span(text: str, prop: TopLevelPropertySpan) -> tuple[int, int]:
    """Compute exact [start, end) slice removing a top-level property without touching comments."""
    line_start = text.rfind("\n", 0, prop.key_start)
    prefix_start = line_start + 1 if line_start >= 0 else 0
    only_ws_before = all(c in " \t" for c in text[prefix_start : prop.key_start])
    del_start = prefix_start if only_ws_before else prop.key_start
    core_end = prop.comma_span[1] if prop.comma_span is not None else prop.value_end
    j = core_end
    n = len(text)
    while j < n and text[j] in " \t":
        j += 1
    if j < n and text[j] == "\r" and j + 1 < n and text[j + 1] == "\n":
        return (del_start, j + 2 if only_ws_before else core_end)
    if j < n and text[j] == "\n":
        return (del_start, j + 1 if only_ws_before else core_end)
    return (del_start, core_end)


def patch_jsonc_top_level(
    text: str,
    *,
    updates: Mapping[str, JsonValue],
    removals: frozenset[str] = frozenset(),
    managed_keys: frozenset[str] = MANAGED_SETTINGS_KEYS,
) -> str:
    """Apply token-preserving updates/removals to managed top-level keys only, with pre-write validation."""
    for k in (*updates.keys(), *removals):
        if k not in managed_keys:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Refusing to patch non-managed settings key: {k!r}")
    open_idx, close_idx, props = scan_top_level_properties(text)
    nl, indent = _detect_format(text, props)
    existing_keys = {p.key_name for p in props}
    new_keys = [k for k in updates.keys() if k not in existing_keys and k not in removals]
    retained_indices = [idx for idx, p in enumerate(props) if p.key_name not in removals]
    edits: list[tuple[int, int, str]] = []

    for idx, p in enumerate(props):
        if p.key_name in removals:
            r_start, r_end = _compute_removal_span(text, p)
            edits.append((r_start, r_end, ""))
        elif p.key_name in updates:
            formatted_val = _format_indented_value(updates[p.key_name], indent, nl)
            edits.append((p.value_start, p.value_end, formatted_val))

    if retained_indices:
        last_retained = props[retained_indices[-1]]
        if new_keys and last_retained.comma_span is None:
            edits.append((last_retained.value_end, last_retained.value_end, ","))
        elif not new_keys and last_retained.comma_span is not None:
            # Strip trailing comma on final property when trailing keys were removed or the final managed key is updated
            if retained_indices[-1] < len(props) - 1 or last_retained.key_name in updates:
                edits.append((last_retained.comma_span[0], last_retained.comma_span[1], ""))

    if new_keys:
        rendered_new = [
            f"{indent}{json.dumps(k, ensure_ascii=False)}: {_format_indented_value(updates[k], indent, nl)}"
            for k in new_keys
        ]
        block = f",{nl}".join(rendered_new)
        before_close = text[:close_idx]
        prefix_sep = "" if before_close.endswith("\n") else nl
        if close_idx == open_idx + 1 or (not retained_indices and text[open_idx + 1 : close_idx].strip() == ""):
            insert_text = f"{nl}{block}{nl}"
            edits.append((open_idx + 1, close_idx, insert_text))
        else:
            last_nl = before_close.rfind("\n")
            close_line_prefix = before_close[last_nl + 1 :] if last_nl >= 0 else ""
            if last_nl >= 0 and all(c in " \t" for c in close_line_prefix):
                edits.append((last_nl + 1, last_nl + 1, f"{block}{nl}"))
            else:
                edits.append((close_idx, close_idx, f"{prefix_sep}{block}{nl}"))

    # Apply non-overlapping edits right-to-left; at identical zero-width offsets apply later-queued edits first
    indexed_edits = [(start, end, seq, repl) for seq, (start, end, repl) in enumerate(edits)]
    indexed_edits.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    result = text
    for start, end, _seq, repl in indexed_edits:
        result = f"{result[:start]}{repl}{result[end:]}"

    # Pre-write two-step verification: no trailing comma on mutated tail + full strict parse
    _o2, _c2, props_after = scan_top_level_properties(result)
    if props_after and (new_keys or removals):
        tail_prop = props_after[-1]
        if tail_prop.key_name in updates or (removals and (not props or tail_prop.key_name != props[-1].key_name)):
            if tail_prop.comma_span is not None:
                raise YscbError(ErrorCode.CONFIG_INVALID, "Patched JSONC left a trailing comma on final property.")
    _ = _parse_normalized_jsonc_object(result)
    return result
