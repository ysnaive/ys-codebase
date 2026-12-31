"""Lexicon caching (with racy-clean check), means lookup, and project lexicon CRUD handlers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import time
from typing import Final, Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from yscb.knowledge_db.sdk import LexiconEntry, MeansInput, MeansOutput

from ..entry_dtos import LexiconMutateInput, LexiconMutationOutput, LexiconRemoveInput
from ..governance.hooks import extract_contributed_lexicon
from .engine import LexiconIndex, build_lexicon_index
from .store import (
    LEXICON_STORAGE_URI,
    ProjectLexiconRecord,
    load_project_lexicon,
    normalize_term_key,
    save_project_lexicon,
    validate_lexicon_term_allowed,
)

_LEXICON_RACY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000


@dataclass(frozen=True, slots=True)
class LexiconCacheEntry:
    """Cached merged LexiconIndex guarded by VFS stat, contributes signature, and racy-clean content hash."""

    file_sig: tuple[bool, int, int]
    contrib_sig: tuple[tuple[object, ...], ...]
    cached_at_ns: int
    racy_hash: str
    index: LexiconIndex


def split_csv_terms(raw: Optional[str]) -> tuple[str, ...]:
    """Split comma-separated lexicon synonyms/aliases/related terms with normalized deduplication."""
    if not raw:
        return ()
    seen: set[str] = set()
    out: list[str] = []
    for part in raw.split(","):
        cleaned = " ".join(part.strip().split())
        nk = normalize_term_key(cleaned)
        if cleaned and nk not in seen:
            seen.add(nk)
            out.append(cleaned)
    return tuple(out)


def _hash_lexicon_file(ctx: TaskContext) -> Optional[str]:
    try:
        raw = ctx.vfs.read_bytes(LEXICON_STORAGE_URI)
    except (AttributeError, FileNotFoundError, OSError, ValueError, YscbError):
        return None
    return hashlib.blake2b(raw, digest_size=16).hexdigest()


def load_merged_lexicon_cached(
    ctx: TaskContext,
    cached: Optional[LexiconCacheEntry],
    agg: Optional[object] = None,
) -> tuple[LexiconIndex, LexiconCacheEntry]:
    """Load merged Contributes + project lexicon with VfsStat.exists and 2s racy-clean validation."""
    contributed = extract_contributed_lexicon(ctx, agg)
    contrib_sig = tuple(
        (k, spec.definition, spec.synonyms, spec.aliases, spec.related)
        for k, spec in sorted(contributed.items())
    )
    try:
        st = ctx.vfs.stat(LEXICON_STORAGE_URI)
        if st.exists and not st.is_dir:
            file_sig: tuple[bool, int, int] = (True, int(st.mtime_ns), int(st.size_bytes))
        else:
            file_sig = (False, 0, 0)
    except (AttributeError, FileNotFoundError, OSError, ValueError, YscbError):
        file_sig = (False, 0, 0)

    now_ns = time.time_ns()
    if cached is not None and cached.file_sig == file_sig and cached.contrib_sig == contrib_sig:
        if not file_sig[0]:
            return (cached.index, cached)
        mtime_ns = file_sig[1]
        in_racy_window = (
            abs(cached.cached_at_ns - mtime_ns) < _LEXICON_RACY_CLEAN_WINDOW_NS
            or abs(now_ns - mtime_ns) < _LEXICON_RACY_CLEAN_WINDOW_NS
        )
        if not in_racy_window:
            return (cached.index, cached)
        if cached.racy_hash:
            cur_hash = _hash_lexicon_file(ctx)
            if cur_hash is not None and cur_hash == cached.racy_hash:
                return (cached.index, cached)

    project_records = load_project_lexicon(ctx.vfs)
    built = build_lexicon_index(contributed, project_records)
    racy_hash = ""
    if file_sig[0] and abs(now_ns - file_sig[1]) < _LEXICON_RACY_CLEAN_WINDOW_NS:
        racy_hash = _hash_lexicon_file(ctx) or ""
    entry = LexiconCacheEntry(
        file_sig=file_sig,
        contrib_sig=contrib_sig,
        cached_at_ns=now_ns,
        racy_hash=racy_hash,
        index=built,
    )
    return (built, entry)


def execute_means(req: MeansInput, lex: LexiconIndex) -> MeansOutput:
    """Resolve one or more domain terms against the merged lexicon index."""
    clean_terms = tuple(t.strip() for t in req.terms if t and t.strip())
    if not clean_terms:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "請至少提供一個查詢術語（例：yscb kdb means \"TermA\" \"TermB\"）。",
        )
    exact_list: list[LexiconEntry] = []
    exact_seen: set[str] = set()
    rel_candidates: list[LexiconEntry] = []
    unmatched: list[str] = []
    for q_term in clean_terms:
        ex_m, rl_m = lex.lookup_means(q_term, exact=req.exact)
        if not ex_m and not rl_m:
            if q_term not in unmatched:
                unmatched.append(q_term)
            continue
        for ent in ex_m:
            nk = normalize_term_key(ent.term)
            if nk not in exact_seen:
                exact_seen.add(nk)
                exact_list.append(ent)
        rel_candidates.extend(rl_m)
    rel_list: list[LexiconEntry] = []
    rel_seen: set[str] = set(exact_seen)
    for ent in rel_candidates:
        nk = normalize_term_key(ent.term)
        if nk not in rel_seen:
            rel_seen.add(nk)
            rel_list.append(ent)
    return MeansOutput(
        queries=clean_terms,
        exact_matches=tuple(exact_list),
        related_matches=tuple(rel_list),
        unmatched_terms=tuple(unmatched),
    )


def execute_lexicon_add(req: LexiconMutateInput, ctx: TaskContext) -> tuple[LexiconMutationOutput, LexiconCacheEntry]:
    """Add a new project lexicon term and return mutation output with refreshed cache entry."""
    cleaned = validate_lexicon_term_allowed(req.term)
    nk = normalize_term_key(cleaned)
    records = load_project_lexicon(ctx.vfs)
    if nk in records:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"詞條 '{cleaned}' 已存在於專案詞典，請改用 'yscb kdb lexicon set' 更新。",
        )
    records[nk] = ProjectLexiconRecord(
        term=cleaned,
        definition=req.definition.strip(),
        synonyms=split_csv_terms(req.synonyms),
        aliases=split_csv_terms(req.aliases),
        related=split_csv_terms(req.related),
    )
    save_project_lexicon(ctx.vfs, records)
    merged, cache_entry = load_merged_lexicon_cached(ctx, None)
    exact_m, _ = merged.lookup_means(cleaned, exact=True)
    return (LexiconMutationOutput(action="added", term=cleaned, entry=exact_m[0] if exact_m else None), cache_entry)


def execute_lexicon_set(req: LexiconMutateInput, ctx: TaskContext) -> tuple[LexiconMutationOutput, LexiconCacheEntry]:
    """Create or merge-update a project lexicon term and return mutation output with refreshed cache entry."""
    cleaned = validate_lexicon_term_allowed(req.term)
    nk = normalize_term_key(cleaned)
    records = load_project_lexicon(ctx.vfs)
    existed = nk in records
    prev = records.get(nk)
    records[nk] = ProjectLexiconRecord(
        term=cleaned,
        definition=req.definition.strip() if req.definition.strip() else (prev.definition if prev else ""),
        synonyms=split_csv_terms(req.synonyms) if req.synonyms is not None else (prev.synonyms if prev else ()),
        aliases=split_csv_terms(req.aliases) if req.aliases is not None else (prev.aliases if prev else ()),
        related=split_csv_terms(req.related) if req.related is not None else (prev.related if prev else ()),
    )
    save_project_lexicon(ctx.vfs, records)
    merged, cache_entry = load_merged_lexicon_cached(ctx, None)
    exact_m, _ = merged.lookup_means(cleaned, exact=True)
    return (
        LexiconMutationOutput(
            action="updated" if existed else "added",
            term=cleaned,
            entry=exact_m[0] if exact_m else None,
        ),
        cache_entry,
    )


def execute_lexicon_remove(req: LexiconRemoveInput, ctx: TaskContext) -> LexiconMutationOutput:
    """Remove a project-authored lexicon term (rejecting read-only Contributes base terms)."""
    nk = normalize_term_key(req.term)
    records = load_project_lexicon(ctx.vfs)
    if nk not in records:
        contributed = extract_contributed_lexicon(ctx)
        if any(normalize_term_key(k) == nk for k in contributed):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"詞條 '{req.term}' 僅存在於唯讀模組 Contributes 基底，無法自專案詞典移除。",
            )
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"專案詞典中找不到詞條 '{req.term}'。")
    removed_rec = records.pop(nk)
    save_project_lexicon(ctx.vfs, records)
    return LexiconMutationOutput(action="removed", term=removed_rec.term)
