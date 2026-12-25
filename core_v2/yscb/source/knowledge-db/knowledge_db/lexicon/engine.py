"""Dual-source lexicon merge, bidirectional synonym reverse index, and means lookup."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ...sdk import LexiconEntry, LexiconSourceKind
from ..config import LexiconContribSpec
from .store import ProjectLexiconRecord, normalize_term_key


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
    """In-memory merged domain lexicon supporting bidirectional synonyms and aliases."""

    __slots__ = ("_entries_by_norm", "_synonym_to_primary", "_alias_to_primary")

    def __init__(self, entries: Sequence[LexiconEntry]) -> None:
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
