"""Space-aware exact literal full-text scanning helpers for knowledge-db.search."""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Final

from core.surface.sdk import TaskContext

from ...sdk import GrepFileHit, GrepQueryResult
from ..store.repository import KdbRepository

_MAX_GREP_FILE_BYTES: Final[int] = 1_048_576
_MAX_GREP_LINES_PER_FILE: Final[int] = 8
_GREP_CHAR_BUDGET: Final[int] = 4000
_SINGLE_IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_.:/\-]+$")
_CAMEL_CASE_RE: Final[re.Pattern[str]] = re.compile(r"[a-z][A-Z]")


def parse_file_filters(raw_files: Sequence[str]) -> tuple[str, ...]:
    """Parse repeatable / comma-separated -f/--file filters into normalized lowercase fragments."""
    out: list[str] = []
    for item in raw_files:
        for part in item.split(","):
            norm = part.strip().replace("\\", "/").lstrip("./").lower()
            if norm and norm not in out:
                out.append(norm)
    return tuple(out)


def matches_file_filters(file_path: str, file_filters: Sequence[str]) -> bool:
    """Return True if file_path matches any normalized exact path or substring filter."""
    if not file_filters:
        return True
    fp_low = file_path.replace("\\", "/").lower()
    return any(fp_low == flt or flt in fp_low for flt in file_filters)


def matches_ftypes(file_path: str, ftypes: Sequence[str]) -> bool:
    """Return True if file_path matches any normalized extension filter."""
    if not ftypes:
        return True
    fp_low = file_path.lower()
    for ext in ftypes:
        if fp_low.endswith(f".{ext}"):
            return True
    return False


def is_single_identifier_query(raw_query: str) -> bool:
    """True when query is a single code-like identifier/key worth exact literal fan-out."""
    q = raw_query.strip()
    if len(q) < 3 or any(ch.isspace() for ch in q):
        return False
    if _SINGLE_IDENT_RE.match(q) is None:
        return False
    return any(ch in q for ch in ("_", ":", ".", "-", "/")) or (_CAMEL_CASE_RE.search(q) is not None)


def collect_candidate_file_uris(
    ctx: TaskContext,
    repo: KdbRepository,
    *,
    space_ids: Sequence[str],
    ftypes: Sequence[str],
    file_filters: Sequence[str],
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Collect sorted (file_path, semantic_uri, spaces) across effective indexed spaces."""
    by_space = repo.list_indexed_files_by_space()
    sp_set = set(space_ids)
    file_spaces: dict[str, list[str]] = {}
    for sp_id in space_ids:
        if sp_id not in sp_set:
            continue
        for fp in by_space.get(sp_id, ()):
            if not matches_ftypes(fp, ftypes) or not matches_file_filters(fp, file_filters):
                continue
            file_spaces.setdefault(fp, []).append(sp_id)

    resolved: list[tuple[str, str, tuple[str, ...]]] = []
    for fp in sorted(file_spaces.keys()):
        sps = tuple(file_spaces[fp])
        try:
            uri = str(ctx.spaces.resolve_uri(sps[0], fp))
        except Exception:
            uri = f"project://{fp}"
        resolved.append((fp, uri, sps))
    return tuple(resolved)


def scan_exact_literals(
    ctx: TaskContext,
    candidates: Sequence[tuple[str, str, tuple[str, ...]]],
    patterns: Sequence[str],
    *,
    char_budget: int = _GREP_CHAR_BUDGET,
) -> tuple[GrepQueryResult, ...]:
    """Single-pass streaming literal scan across candidate files for one or more exact patterns."""
    clean_pats = tuple(p for p in patterns if p)
    if not clean_pats:
        return ()
    raw_hits: dict[str, list[GrepFileHit]] = {p: [] for p in clean_pats}
    per_pat_matches: dict[str, int] = {p: 0 for p in clean_pats}

    for fp, uri, _sps in candidates:
        try:
            st = ctx.vfs.stat(uri)
            if not st.exists or st.is_dir or st.size_bytes > _MAX_GREP_FILE_BYTES:
                continue
            raw_bytes = ctx.vfs.read_bytes(uri)
        except Exception:
            continue
        if b"\x00" in raw_bytes[:4096]:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        matched_pats = [p for p in clean_pats if p in text]
        if not matched_pats:
            continue
        lines = text.splitlines()
        for pat in matched_pats:
            line_nos: list[int] = []
            sample = ""
            count = 0
            for idx, ln in enumerate(lines, start=1):
                c = ln.count(pat)
                if c > 0:
                    count += c
                    if len(line_nos) < _MAX_GREP_LINES_PER_FILE:
                        line_nos.append(idx)
                    if not sample:
                        sample = " ".join(ln.strip().split())[:100]
            if count > 0:
                per_pat_matches[pat] += count
                raw_hits[pat].append(
                    GrepFileHit(
                        file_path=fp,
                        match_count=count,
                        lines=tuple(line_nos),
                        sample=sample,
                    )
                )

    per_pat_budget = max(1200, char_budget // max(1, len(clean_pats)))
    results: list[GrepQueryResult] = []
    for pat in clean_pats:
        ordered = sorted(raw_hits[pat], key=lambda h: (-h.match_count, h.file_path))
        kept: list[GrepFileHit] = []
        used = 0
        for h in ordered:
            est = len(h.file_path) + len(h.sample) + 32
            if kept and used + est > per_pat_budget:
                break
            kept.append(h)
            used += est
        results.append(
            GrepQueryResult(
                pattern=pat,
                total_files=len(ordered),
                total_matches=per_pat_matches[pat],
                hits=tuple(kept),
                omitted_files=max(0, len(ordered) - len(kept)),
            )
        )
    return tuple(results)
