"""Dual-source lexicon merge, bidirectional synonym reverse index, means lookup, and query expansion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Final

from ...sdk import LexiconEntry, LexiconSourceKind
from ..config import LexiconContribSpec
from ..lexical.tokenizer import tokenize_text
from .store import ProjectLexiconRecord, normalize_term_key

WEIGHT_BASE: Final[float] = 1.0
WEIGHT_SYNONYM: Final[float] = 0.6
WEIGHT_ALIAS: Final[float] = 0.6
WEIGHT_RELATED: Final[float] = 0.25
_EXPAND_CACHE_MAXSIZE: Final[int] = 1024


@dataclass(frozen=True, slots=True)
class ExpandedQueryTerms:
    """Query-time tokenized weights with Max-Weight Retention (1.0 > 0.6 > 0.25)."""

    term_weights: Mapping[str, float]
    base_tokens: frozenset[str]
    expanded_terms: tuple[str, ...]


def _merge_unique(groups: Sequence[Sequence[str]], *, exclude_norm: frozenset[str] = frozenset()) -> tuple[str, ...]:
    seen: set[str] = set(exclude_norm)
    out: list[str] = []
    for grp in groups:
        for item in grp:
            cleaned = " ".join(item.strip().split())
            nk = normalize_term_key(cleaned)
            if cleaned and nk not in seen:
                seen.add(nk)
                out.append(cleaned)
    return tuple(out)


class LexiconIndex:
    """In-memory merged domain lexicon supporting bidirectional synonyms and 0 ms query expansion."""

    __slots__ = (
        "_entries_by_norm",
        "_synonym_to_primary",
        "_alias_to_primary",
        "_ascii_word_re",
        "_phrase_primary_keys",
        "_phrase_synonym_keys",
        "_expand_cache",
    )

    def __init__(
        self,
        entries: Sequence[LexiconEntry],
    ) -> None:
        by_norm: dict[str, LexiconEntry] = {}
        syn_rev: dict[str, list[str]] = {}
        alias_rev: dict[str, list[str]] = {}
        for entry in entries:
            nk = normalize_term_key(entry.term)
            by_norm[nk] = entry
            for syn in entry.synonyms:
                sk = normalize_term_key(syn)
                syn_rev.setdefault(sk, [])
                if nk not in syn_rev[sk]:
                    syn_rev[sk].append(nk)
            for ali in entry.aliases:
                ak = normalize_term_key(ali)
                alias_rev.setdefault(ak, [])
                if nk not in alias_rev[ak]:
                    alias_rev[ak].append(nk)
        self._entries_by_norm = by_norm
        self._synonym_to_primary = {k: tuple(v) for k, v in syn_rev.items()}
        self._alias_to_primary = {k: tuple(v) for k, v in alias_rev.items()}

        ascii_word_keys: set[str] = set()
        phrase_prim: list[str] = []
        phrase_syn: list[str] = []
        for nk in by_norm:
            if len(nk) < 2:
                continue
            if nk.isascii() and " " not in nk:
                ascii_word_keys.add(nk)
            else:
                phrase_prim.append(nk)
        for sk in self._synonym_to_primary:
            if len(sk) < 2:
                continue
            if sk.isascii() and " " not in sk:
                ascii_word_keys.add(sk)
            else:
                phrase_syn.append(sk)
        if ascii_word_keys:
            alts = "|".join(re.escape(k) for k in sorted(ascii_word_keys, key=len, reverse=True))
            self._ascii_word_re: re.Pattern[str] | None = re.compile(
                rf"(?<![A-Za-z0-9_])(?:{alts})(?![A-Za-z0-9_])"
            )
        else:
            self._ascii_word_re = None
        self._phrase_primary_keys: tuple[str, ...] = tuple(phrase_prim)
        self._phrase_synonym_keys: tuple[str, ...] = tuple(phrase_syn)
        self._expand_cache: dict[str, ExpandedQueryTerms] = {}

    def list_entries(
        self,
        *,
        source: str | None = None,
        query: str | None = None,
    ) -> tuple[LexiconEntry, ...]:
        """List merged lexicon entries filtered optionally by source or substring query."""
        q_norm = normalize_term_key(query) if query else ""
        matched: list[LexiconEntry] = []
        for entry in sorted(self._entries_by_norm.values(), key=lambda e: normalize_term_key(e.term)):
            if source and entry.source != source:
                continue
            if q_norm:
                hay = " ".join(
                    (entry.term, entry.definition, *entry.synonyms, *entry.aliases, *entry.related)
                ).lower()
                if q_norm not in hay:
                    continue
            matched.append(entry)
        return tuple(matched)

    def lookup_means(self, term: str, *, exact: bool = False) -> tuple[tuple[LexiconEntry, ...], tuple[LexiconEntry, ...]]:
        """Look up exact (key/bidirectional synonym/alias) and optional substring-related entries."""
        q_norm = normalize_term_key(term)
        if not q_norm:
            return ((), ())
        exact_keys: list[str] = []
        if q_norm in self._entries_by_norm:
            exact_keys.append(q_norm)
        for pk in self._synonym_to_primary.get(q_norm, ()):
            if pk not in exact_keys:
                exact_keys.append(pk)
        for pk in self._alias_to_primary.get(q_norm, ()):
            if pk not in exact_keys:
                exact_keys.append(pk)
        exact_entries = tuple(self._entries_by_norm[k] for k in exact_keys)
        if exact:
            return (exact_entries, ())
        exact_set = set(exact_keys)
        related_entries: list[LexiconEntry] = []
        for nk, entry in sorted(self._entries_by_norm.items()):
            if nk in exact_set:
                continue
            hay_terms = (entry.term, *entry.synonyms, *entry.aliases, *entry.related)
            if any(q_norm in normalize_term_key(t) for t in hay_terms):
                related_entries.append(entry)
        return (exact_entries, tuple(related_entries))

    def expand_query(self, raw_query: str) -> ExpandedQueryTerms:
        """Tokenize query and expand matched lexicon phrases with Max-Weight Retention (1.0/0.6/0.25)."""
        cached = self._expand_cache.get(raw_query)
        if cached is not None:
            return cached
        base_toks = tokenize_text(raw_query)
        weights: dict[str, float] = {}
        for tok in base_toks:
            weights[tok] = WEIGHT_BASE
        base_set = frozenset(base_toks)
        q_norm = normalize_term_key(raw_query)
        q_lower = raw_query.lower()

        matched_primaries: list[tuple[str, bool]] = []
        seen_primary: set[str] = set()

        def _add_primary(pk: str, via_synonym: bool) -> None:
            if pk not in seen_primary:
                seen_primary.add(pk)
                matched_primaries.append((pk, via_synonym))

        ascii_hits: set[str] = set()
        if self._ascii_word_re is not None:
            for m in self._ascii_word_re.finditer(q_lower):
                ascii_hits.add(m.group(0))

        if q_norm in self._entries_by_norm:
            _add_primary(q_norm, False)
        for pk in self._synonym_to_primary.get(q_norm, ()):
            _add_primary(pk, True)

        for tok in base_set:
            if len(tok) < 2:
                continue
            if tok in self._entries_by_norm:
                _add_primary(tok, False)
        for hit in ascii_hits:
            if hit in self._entries_by_norm:
                _add_primary(hit, False)
        for nk in self._phrase_primary_keys:
            if nk in q_lower:
                _add_primary(nk, False)

        for tok in base_set:
            if len(tok) < 2:
                continue
            for pk in self._synonym_to_primary.get(tok, ()):
                _add_primary(pk, True)
        for hit in ascii_hits:
            for pk in self._synonym_to_primary.get(hit, ()):
                _add_primary(pk, True)
        for sk in self._phrase_synonym_keys:
            if sk in q_lower:
                for pk in self._synonym_to_primary.get(sk, ()):
                    _add_primary(pk, True)

        expanded_phrases: list[str] = []
        seen_phrases: set[str] = set()

        def _add_weighted_phrase(phrase: str, w: float) -> None:
            pk = normalize_term_key(phrase)
            if pk and pk != q_norm and pk not in seen_phrases:
                seen_phrases.add(pk)
                expanded_phrases.append(phrase)
            for tok in tokenize_text(phrase):
                prev = weights.get(tok, 0.0)
                if w > prev:
                    weights[tok] = w

        for pk, via_synonym in matched_primaries:
            entry = self._entries_by_norm[pk]
            if via_synonym:
                _add_weighted_phrase(entry.term, WEIGHT_SYNONYM)
            for syn in entry.synonyms:
                _add_weighted_phrase(syn, WEIGHT_SYNONYM)
            for ali in entry.aliases:
                _add_weighted_phrase(ali, WEIGHT_ALIAS)
            for rel in entry.related:
                _add_weighted_phrase(rel, WEIGHT_RELATED)

        result = ExpandedQueryTerms(
            term_weights=weights,
            base_tokens=base_set,
            expanded_terms=tuple(expanded_phrases),
        )
        if len(self._expand_cache) >= _EXPAND_CACHE_MAXSIZE:
            self._expand_cache.clear()
        self._expand_cache[raw_query] = result
        return result


def build_lexicon_index(
    contributed: Mapping[str, LexiconContribSpec],
    project_records: Mapping[str, ProjectLexiconRecord],
    *,
    contributors_by_term: Mapping[str, tuple[str, ...]] | None = None,
) -> LexiconIndex:
    """Merge read-only Contributes base lexicon with Git-tracked project overrides."""
    base_by_norm: dict[str, tuple[str, LexiconContribSpec]] = {}
    base_syn_to_norm: dict[str, str] = {}
    for raw_term, spec in contributed.items():
        cleaned = " ".join(raw_term.strip().split())
        if not cleaned:
            continue
        nk = normalize_term_key(cleaned)
        base_by_norm[nk] = (cleaned, spec)
        for syn in spec.synonyms:
            base_syn_to_norm.setdefault(normalize_term_key(syn), nk)

    merged_entries: list[LexiconEntry] = []
    consumed_proj: set[str] = set()

    for nk, (base_term, spec) in sorted(base_by_norm.items()):
        proj = project_records.get(nk)
        if proj is not None:
            consumed_proj.add(nk)
        else:
            for p_nk, p_rec in project_records.items():
                if p_nk in consumed_proj:
                    continue
                if any(normalize_term_key(s) == nk for s in p_rec.synonyms) or base_syn_to_norm.get(p_nk) == nk:
                    proj = p_rec
                    consumed_proj.add(p_nk)
                    break

        contribs = contributors_by_term.get(nk, ()) if contributors_by_term else ()
        if proj is None:
            merged_entries.append(
                LexiconEntry(
                    term=base_term,
                    definition=spec.definition.strip(),
                    synonyms=_merge_unique((spec.synonyms,), exclude_norm=frozenset({nk})),
                    aliases=_merge_unique((spec.aliases,), exclude_norm=frozenset({nk})),
                    related=_merge_unique((spec.related,), exclude_norm=frozenset({nk})),
                    source="contributes",
                    contributors=contribs,
                )
            )
            continue

        primary_term = proj.term if normalize_term_key(proj.term) == nk else base_term
        primary_norm = normalize_term_key(primary_term)
        extra_syns = (proj.term,) if normalize_term_key(proj.term) != primary_norm else ()
        source_kind: LexiconSourceKind = "merged"
        merged_entries.append(
            LexiconEntry(
                term=primary_term,
                definition=proj.definition or spec.definition.strip(),
                synonyms=_merge_unique((spec.synonyms, proj.synonyms, extra_syns), exclude_norm=frozenset({primary_norm})),
                aliases=_merge_unique((spec.aliases, proj.aliases), exclude_norm=frozenset({primary_norm})),
                related=_merge_unique((spec.related, proj.related), exclude_norm=frozenset({primary_norm})),
                source=source_kind,
                contributors=contribs,
            )
        )

    for p_nk, proj in sorted(project_records.items()):
        if p_nk in consumed_proj:
            continue
        merged_entries.append(
            LexiconEntry(
                term=proj.term,
                definition=proj.definition,
                synonyms=_merge_unique((proj.synonyms,), exclude_norm=frozenset({p_nk})),
                aliases=_merge_unique((proj.aliases,), exclude_norm=frozenset({p_nk})),
                related=_merge_unique((proj.related,), exclude_norm=frozenset({p_nk})),
                source="project",
                contributors=(),
            )
        )

    return LexiconIndex(merged_entries)
