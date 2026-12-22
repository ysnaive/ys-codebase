"""Guarded query selector inference wrapping yscb.ast.sdk.parse_selector without NL misfires."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final

from yscb.ast.sdk import parse_selector

_DOC_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:doc|h[1-4])\s+([A-Za-z0-9_.\-/:]+)$",
    re.IGNORECASE,
)
_SINGLE_IDENT_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_~][A-Za-z0-9_.*:/\\-]*$"
)
_UNAMBIGUOUS_CODE_KIND_PREFIXES: Final[frozenset[str]] = frozenset(
    {
        "class", "cls", "struct", "interface", "iface", "enum",
        "fn", "func", "def", "function", "method", "meth",
        "trait", "protocol", "macro", "const", "var",
    }
)


def _looks_like_code_identifier(token: str) -> bool:
    return any(ch.isupper() for ch in token) or any(sep in token for sep in ("_", ".", "::", "/"))


@dataclass(frozen=True, slots=True)
class InferredQuerySelector:
    """Normalized query text and inferred AST kind filters derived from structured selector syntax."""

    effective_query: str
    raw_identifier: str
    inferred_kinds: tuple[str, ...] = ()


def _expand_kind_filter(kind_filter: str) -> tuple[str, ...]:
    low = kind_filter.lower()
    if low == "callable":
        return ("function", "method", "constructor")
    if low == "type":
        return ("class", "struct", "interface", "enum", "type_alias")
    return (low,)


def infer_query_selector(raw_query: str, *, explicit_kinds: tuple[str, ...] = ()) -> InferredQuerySelector:
    """Detect structured selector queries while leaving multi-word NL phrases untouched."""
    cleaned = " ".join(raw_query.strip().split())
    if not cleaned:
        return InferredQuerySelector(effective_query="", raw_identifier="", inferred_kinds=explicit_kinds)

    doc_match = _DOC_PREFIX_RE.match(cleaned)
    if doc_match:
        target = doc_match.group(1)
        kinds = explicit_kinds or ("section", "doc_section")
        return InferredQuerySelector(effective_query=target, raw_identifier=target, inferred_kinds=kinds)

    try:
        parsed = parse_selector(cleaned)
    except ValueError:
        return InferredQuerySelector(effective_query=cleaned, raw_identifier=cleaned, inferred_kinds=explicit_kinds)

    qname = parsed.qualified_name.strip()
    is_single_token = bool(qname) and (" " not in qname) and bool(_SINGLE_IDENT_TOKEN_RE.match(qname))

    if not is_single_token:
        return InferredQuerySelector(effective_query=cleaned, raw_identifier=cleaned, inferred_kinds=explicit_kinds)

    if parsed.kind_filter:
        first_word = cleaned.split(" ", 1)[0].lower()
        if first_word not in _UNAMBIGUOUS_CODE_KIND_PREFIXES and not _looks_like_code_identifier(qname):
            return InferredQuerySelector(effective_query=cleaned, raw_identifier=cleaned, inferred_kinds=explicit_kinds)

    inferred = explicit_kinds
    if not inferred:
        if parsed.kind_filter:
            inferred = _expand_kind_filter(parsed.kind_filter)
        elif parsed.param_types is not None:
            inferred = ("function", "method")

    if parsed.kind_filter or parsed.param_types is not None or parsed.file_prefix:
        return InferredQuerySelector(
            effective_query=qname,
            raw_identifier=qname,
            inferred_kinds=inferred,
        )
    return InferredQuerySelector(effective_query=cleaned, raw_identifier=qname, inferred_kinds=inferred)
