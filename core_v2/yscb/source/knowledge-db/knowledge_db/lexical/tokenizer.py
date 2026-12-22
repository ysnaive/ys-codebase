"""Multilingual CamelCase/snake_case/CJK tokenizer with v1-compatible stopword filtering."""

from __future__ import annotations

from collections import Counter
import re
from typing import Final

_CJK_OR_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\uffef]+|[A-Za-z0-9_]+"
)
_CAMEL_BOUNDARY_1: Final[re.Pattern[str]] = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY_2: Final[re.Pattern[str]] = re.compile(r"([a-z0-9])([A-Z])")
_NON_ALNUM_RE: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9]+")
_IDENT_CACHE_MAXSIZE: Final[int] = 16_384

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

    __slots__ = ("_stopwords", "_keep_original_identifier", "_ident_cache")

    def __init__(
        self,
        *,
        stopwords: frozenset[str] = DEFAULT_STOPWORDS,
        keep_original_identifier: bool = True,
    ) -> None:
        self._stopwords = stopwords
        self._keep_original_identifier = keep_original_identifier
        self._ident_cache: dict[str, tuple[str, ...]] = {}

    def tokenize(self, text: str) -> tuple[str, ...]:
        """Tokenize mixed English/code identifiers and CJK spans into normalized lowercase tokens."""
        if not text:
            return ()
        out: list[str] = []
        for match in _CJK_OR_WORD_RE.finditer(text):
            chunk = match.group(0)
            if not chunk.isascii():
                self._emit_cjk(chunk, out)
            else:
                out.extend(self._split_identifier_cached(chunk))
        return tuple(out)

    def _emit_cjk(self, span: str, out: list[str]) -> None:
        n = len(span)
        stops = self._stopwords
        for ch in span:
            if ch not in stops:
                out.append(ch)
        for idx in range(n - 1):
            out.append(span[idx : idx + 2])

    def _split_identifier_cached(self, raw_ident: str) -> tuple[str, ...]:
        cached = self._ident_cache.get(raw_ident)
        if cached is not None:
            return cached
        spaced = _CAMEL_BOUNDARY_1.sub(r"\1 \2", raw_ident)
        spaced = _CAMEL_BOUNDARY_2.sub(r"\1 \2", spaced)
        stops = self._stopwords
        raw_parts = [p.lower() for p in _NON_ALNUM_RE.split(spaced) if p]
        filtered = [p for p in raw_parts if len(p) >= 2 and p not in stops]
        if not filtered and raw_parts:
            filtered = [p for p in raw_parts if p not in stops]
        if self._keep_original_identifier and len(raw_parts) > 1:
            joined = _NON_ALNUM_RE.sub("", raw_ident).lower()
            if joined and joined not in stops and joined not in filtered:
                filtered.append(joined)
        result = tuple(filtered)
        if len(self._ident_cache) >= _IDENT_CACHE_MAXSIZE:
            self._ident_cache.clear()
        self._ident_cache[raw_ident] = result
        return result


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
