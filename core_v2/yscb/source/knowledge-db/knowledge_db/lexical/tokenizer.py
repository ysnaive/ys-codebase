"""Multilingual CamelCase/snake_case/CJK tokenizer with v1-compatible stopword filtering."""

from __future__ import annotations

from collections import Counter
import re
from typing import Final

_CJK_OR_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\uffef]+|[A-Za-z0-9_]+"
)
_CJK_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf\uf900-\uffef]+$")
_CAMEL_BOUNDARY_1: Final[re.Pattern[str]] = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY_2: Final[re.Pattern[str]] = re.compile(r"([a-z0-9])([A-Z])")
_NON_ALNUM_RE: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9]+")

DEFAULT_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
        "in", "is", "it", "of", "on", "or", "that", "the", "to", "with",
        "this", "these", "those", "was", "were", "will", "not", "no",
        "self", "cls", "def", "class", "return", "import", "true", "false",
        "none", "null", "void",
        "的", "了", "在", "是", "和", "與", "或", "為", "之", "於", "由", "將", "把",
    }
)


class MultilingualTokenizer:
    """Deterministic code + CJK tokenizer supporting compound identifiers and CJK unigram+bigram."""

    __slots__ = ("_stopwords", "_keep_original_identifier")

    def __init__(
        self,
        *,
        stopwords: frozenset[str] = DEFAULT_STOPWORDS,
        keep_original_identifier: bool = True,
    ) -> None:
        self._stopwords = stopwords
        self._keep_original_identifier = keep_original_identifier

    def tokenize(self, text: str) -> tuple[str, ...]:
        """Tokenize mixed English/code identifiers and CJK spans into normalized lowercase tokens."""
        if not text:
            return ()
        out: list[str] = []
        for match in _CJK_OR_WORD_RE.finditer(text):
            chunk = match.group(0)
            if _CJK_SPAN_RE.match(chunk):
                self._emit_cjk(chunk, out)
            else:
                self._emit_identifier(chunk, out)
        return tuple(out)

    def _emit_cjk(self, span: str, out: list[str]) -> None:
        n = len(span)
        for ch in span:
            if ch not in self._stopwords:
                out.append(ch)
        for idx in range(n - 1):
            out.append(span[idx : idx + 2])

    def _emit_identifier(self, raw_ident: str, out: list[str]) -> None:
        spaced = _CAMEL_BOUNDARY_1.sub(r"\1 \2", raw_ident)
        spaced = _CAMEL_BOUNDARY_2.sub(r"\1 \2", spaced)
        raw_parts = [p.lower() for p in _NON_ALNUM_RE.split(spaced) if p]
        filtered = [p for p in raw_parts if len(p) >= 2 and p not in self._stopwords]
        if not filtered and raw_parts:
            filtered = [p for p in raw_parts if p not in self._stopwords]
        out.extend(filtered)
        if self._keep_original_identifier and len(raw_parts) > 1:
            joined = _NON_ALNUM_RE.sub("", raw_ident).lower()
            if joined and joined not in self._stopwords and joined not in filtered:
                out.append(joined)


_DEFAULT_TOKENIZER: Final[MultilingualTokenizer] = MultilingualTokenizer()


def tokenize_text(text: str) -> tuple[str, ...]:
    """Tokenize text using the default MultilingualTokenizer instance."""
    return _DEFAULT_TOKENIZER.tokenize(text)


def count_field_terms(text: str) -> tuple[dict[str, int], int]:
    """Return (term_frequency_map, total_token_length) for a single symbol field."""
    tokens = _DEFAULT_TOKENIZER.tokenize(text)
    if not tokens:
        return ({}, 0)
    return (dict(Counter(tokens)), len(tokens))


def extract_last_segment(symbol_name: str) -> str:
    """Return lowercase last identifier segment after '.' or '::' for exact-match boosting."""
    cleaned = symbol_name.strip()
    if "::" in cleaned:
        cleaned = cleaned.rsplit("::", 1)[-1]
    if "." in cleaned:
        cleaned = cleaned.rsplit(".", 1)[-1]
    return cleaned.lower()
