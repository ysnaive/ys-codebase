"""3-tier formatter with adaptive score-drop cutoff and 8,000-char stepped budget decay."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Optional

from core.surface.sdk import ScopedVfs

from ...sdk import FileSearchGroup, SearchCodeSnippet, SearchMatchItem
from ..retrieval.rrf import RankedFileGroup
from .redundancy import UniversalRedundancyFilter

AUTO_FILE_CAP: Final[int] = 15
AUTO_HARD_CHAR_BUDGET: Final[int] = 8000
AUTO_MIN_RENDERED_ITEMS: Final[int] = 5
AUTO_TOP_RATIO_CUTOFF: Final[float] = 0.38
AUTO_PREV_RATIO_CUTOFF: Final[float] = 0.55
_FILE_LINE_CACHE_MAXSIZE: Final[int] = 32


def select_ranked_groups(
    groups: Sequence[RankedFileGroup],
    *,
    limit_spec: str,
) -> tuple[RankedFileGroup, ...]:
    """Truncate ranked file groups via auto score-drop cutoff or explicit limit."""
    if limit_spec.strip().lower() == "auto":
        return apply_auto_score_drop_cutoff(groups)
    try:
        explicit_limit = max(1, int(limit_spec.strip()))
    except ValueError:
        explicit_limit = AUTO_FILE_CAP
    return tuple(groups[:explicit_limit])


def apply_auto_score_drop_cutoff(groups: Sequence[RankedFileGroup]) -> tuple[RankedFileGroup, ...]:
    """Prune low-score long-tail groups after top 3 when limit='auto'."""
    if not groups:
        return ()
    capped = groups[:AUTO_FILE_CAP]
    top_score = capped[0].total_score
    kept: list[RankedFileGroup] = []
    prev_score = top_score
    for idx, grp in enumerate(capped):
        if idx >= 3 and top_score > 0.0:
            if grp.total_score < top_score * AUTO_TOP_RATIO_CUTOFF:
                break
            if prev_score > 0.0 and grp.total_score < prev_score * AUTO_PREV_RATIO_CUTOFF:
                break
        kept.append(grp)
        prev_score = grp.total_score
    return tuple(kept)


def compute_stepped_line_budget(accumulated_chars: int, *, user_cap: int) -> int:
    """Compute stepped preview line budget across 3500/6000/7000 char thresholds."""
    safe_cap = max(1, user_cap)
    if accumulated_chars < 3500:
        tier_cap = 30
    elif accumulated_chars < 6000:
        ratio = (accumulated_chars - 3500) / 2500.0
        tier_cap = max(10, int(round(30.0 - 20.0 * ratio)))
    elif accumulated_chars < 7000:
        tier_cap = 10
    else:
        return 0
    return min(safe_cap, tier_cap)


def _summarize_doc(doc_text: str) -> str:
    for line in doc_text.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned[:160]
    return ""


@dataclass(frozen=True, slots=True)
class FormattedSearchGroups:
    """Rendered file groups plus count of groups omitted by 8,000-char auto budget."""

    groups: tuple[FileSearchGroup, ...]
    omitted_groups: int = 0


class SearchResultFormatter:
    """Format ranked file groups into 3-tier FileSearchGroup DTOs under token budgets."""

    __slots__ = ("_redundancy", "_file_line_cache")

    def __init__(self) -> None:
        self._redundancy = UniversalRedundancyFilter()
        self._file_line_cache: dict[str, tuple[int, int, tuple[str, ...]]] = {}

    def format_groups(
        self,
        vfs: ScopedVfs,
        groups: Sequence[RankedFileGroup],
        *,
        tier: Literal["files", "simple", "preview", "detail"],
        limit_spec: str,
        max_snippet_lines: int,
        include_file_uri: bool,
        file_uri_map: Mapping[str, str],
        char_budget: Optional[int] = None,
        exact_hits_by_file: Optional[Mapping[str, tuple[int, tuple[int, ...]]]] = None,
    ) -> FormattedSearchGroups:
        """Apply redundancy filtering, score-drop cutoff, and 8,000-char stepped decay."""
        is_auto = limit_spec.strip().lower() == "auto"
        selected_groups = select_ranked_groups(groups, limit_spec=limit_spec)
        hard_budget = char_budget if char_budget is not None else AUTO_HARD_CHAR_BUDGET
        enforce_budget = is_auto or (char_budget is not None)
        min_items = 1 if char_budget is not None else AUTO_MIN_RENDERED_ITEMS

        file_lines_cache: dict[str, tuple[str, ...]] = {}
        out_groups: list[FileSearchGroup] = []
        char_budget_used = 0
        items_rendered = 0
        omitted_groups = 0

        for idx, grp in enumerate(selected_groups):
            if enforce_budget and char_budget_used >= hard_budget and items_rendered >= min_items:
                omitted_groups = len(selected_groups) - idx
                break

            dedup_hits = self._redundancy.filter_group_hits(grp.hits)
            rendered_items: list[SearchMatchItem] = []

            for hit in dedup_hits:
                sym = hit.symbol
                summary_line = _summarize_doc(sym.docstring) if tier in ("preview", "detail") else ""
                snippet_obj: Optional[SearchCodeSnippet] = None

                if tier in ("preview", "detail"):
                    line_cap = (
                        compute_stepped_line_budget(char_budget_used, user_cap=max_snippet_lines)
                        if is_auto
                        else max(1, max_snippet_lines)
                    )
                    if line_cap > 0:
                        snippet_obj = self._build_snippet(
                            vfs=vfs,
                            file_path=grp.file_path,
                            uri_str=file_uri_map.get(grp.file_path, f"project://{grp.file_path}"),
                            start_line=sym.start_line,
                            end_line=sym.end_line,
                            language=grp.language,
                            summary=summary_line,
                            line_cap=line_cap,
                            cache=file_lines_cache,
                        )

                item = SearchMatchItem(
                    name=sym.name,
                    kind=sym.kind,
                    line_number=sym.start_line,
                    end_line=sym.end_line,
                    score=hit.score,
                    signature=sym.signature,
                    summary=summary_line,
                    snippet=snippet_obj,
                    symbol_id=sym.symbol_id if tier == "detail" else None,
                    matched_terms=hit.matched_terms if tier == "detail" else (),
                )
                rendered_items.append(item)
                items_rendered += 1
                if tier == "files":
                    char_budget_used += len(grp.file_path) + len(sym.name) + 32
                    break
                char_budget_used += len(sym.signature or sym.name) + len(summary_line) + 64
                if snippet_obj is not None:
                    char_budget_used += len(snippet_obj.code)

            if not rendered_items:
                continue

            f_uri: Optional[str] = None
            if include_file_uri:
                hp = vfs.try_get_physical_path(file_uri_map.get(grp.file_path, f"project://{grp.file_path}"))
                if hp is not None:
                    f_uri = f"file:///{str(hp).replace(chr(92), '/').lstrip('/')}"
                else:
                    f_uri = file_uri_map.get(grp.file_path, f"project://{grp.file_path}")

            ex_cnt, ex_lines = (0, ())
            if exact_hits_by_file is not None and grp.file_path in exact_hits_by_file:
                ex_cnt, ex_lines = exact_hits_by_file[grp.file_path]

            out_groups.append(
                FileSearchGroup(
                    file_path=grp.file_path,
                    total_score=grp.total_score,
                    language=grp.language,
                    items=tuple(rendered_items),
                    file_uri=f_uri,
                    spaces=grp.spaces,
                    exact_matches=ex_cnt,
                    exact_lines=ex_lines,
                )
            )
        return FormattedSearchGroups(groups=tuple(out_groups), omitted_groups=omitted_groups)

    def _build_snippet(
        self,
        *,
        vfs: ScopedVfs,
        file_path: str,
        uri_str: str,
        start_line: int,
        end_line: int,
        language: str,
        summary: str,
        line_cap: int,
        cache: dict[str, tuple[str, ...]],
    ) -> Optional[SearchCodeSnippet]:
        lines = cache.get(file_path)
        if lines is None:
            cached_entry = self._file_line_cache.get(uri_str)
            try:
                st = vfs.stat(uri_str)
                sig = (st.mtime_ns, st.size_bytes)
            except Exception:
                if not vfs.exists(uri_str):
                    return None
                sig = None
            if sig is not None and cached_entry is not None and cached_entry[0] == sig[0] and cached_entry[1] == sig[1]:
                lines = cached_entry[2]
            else:
                try:
                    raw_text = vfs.read_bytes(uri_str).decode("utf-8", errors="replace")
                except Exception:
                    return None
                lines = tuple(raw_text.splitlines())
                if sig is not None:
                    if uri_str in self._file_line_cache:
                        del self._file_line_cache[uri_str]
                    elif len(self._file_line_cache) >= _FILE_LINE_CACHE_MAXSIZE:
                        oldest_key = next(iter(self._file_line_cache))
                        del self._file_line_cache[oldest_key]
                    self._file_line_cache[uri_str] = (sig[0], sig[1], lines)
            cache[file_path] = lines
        if not lines:
            return None
        s_idx = max(0, start_line - 1)
        e_idx = min(len(lines), max(start_line, end_line))
        slice_numbered = tuple((s_idx + 1 + offset, line) for offset, line in enumerate(lines[s_idx:e_idx]))
        if not slice_numbered:
            return None
        purified = self._redundancy.purify_numbered_snippet(slice_numbered, language=language, summary=summary)
        truncated = len(purified) > line_cap
        shown_pairs = purified[:line_cap]
        shown_start = shown_pairs[0][0]
        shown_end = shown_pairs[-1][0]
        formatted_lines = tuple(f"{ln_no:>4d}: {txt}" for ln_no, txt in shown_pairs)
        return SearchCodeSnippet(
            code="\n".join(formatted_lines),
            code_lines=(shown_start, shown_end),
            full_code_lines=(start_line, max(start_line, end_line)),
            truncated=truncated,
        )
