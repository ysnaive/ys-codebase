"""Public SDK contract facade for knowledge-db 2.0 (yscb.knowledge_db.sdk)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Final, Literal, Optional

from core.surface.sdk import (
    Arg,
    ExitCodeProvider,
    HumanRenderable,
    Option,
    TaskRef,
)

SearchTier = Literal["auto", "simple", "preview", "detail"]
RetrievalMode = Literal["hybrid_rrf", "lexical_bm25_degraded", "lexical_bm25_only"]
LexiconSourceKind = Literal["contributes", "project", "merged"]
DocStatus = Literal["draft", "active", "deprecated", "archived"]
DocScopeFilter = Literal["all", "managed", "unmanaged"]


class DocIssueSeverity(Enum):
    """Deterministic managed document validation severity."""

    ERROR = "error"
    WARN = "warn"


class DocCheckCategory(Enum):
    """Managed document D1-D4 validation rule categories."""

    D1_HEADER_SCHEMA = "D1_HEADER_SCHEMA"
    D2_SOURCE_PATH_MISSING = "D2_SOURCE_PATH_MISSING"
    D3_BROKEN_LINK_OR_ANCHOR = "D3_BROKEN_LINK_OR_ANCHOR"
    D4_BROKEN_SYMBOL_ANCHOR = "D4_BROKEN_SYMBOL_ANCHOR"
    D4_STALE_MEMBER_REF = "D4_STALE_MEMBER_REF"


@dataclass(frozen=True, slots=True)
class SearchInput:
    """Input DTO for knowledge-db.search / CLI 'yscb kdb search'."""

    query: Annotated[
        tuple[str, ...],
        Arg(summary="Search keywords, symbol selector, or natural-language concept"),
    ] = ()
    queries: Annotated[
        tuple[str, ...],
        Option(
            short="q",
            long_name="query",
            summary="Batch multiple independent queries in one call (repeatable; mutually exclusive with positional query)",
        ),
    ] = ()
    preview: Annotated[
        bool,
        Option(short="s", summary="Tier 2 preview mode with line-numbered code/doc snippets", group="view"),
    ] = False
    detail: Annotated[
        bool,
        Option(short="d", summary="Tier 3 full diagnostic mode with matched terms and symbol IDs", group="view"),
    ] = False
    simple: Annotated[
        bool,
        Option(summary="Tier 1 compact file/symbol outline without snippets", group="view"),
    ] = False
    space: Annotated[
        Optional[str],
        Option(summary="Restrict search to a single registered space ID"),
    ] = None
    ftype: Annotated[
        Optional[str],
        Option(summary="Filter by file extension(s) without dot; supports comma-separated list (e.g. py,md,cs)"),
    ] = None
    kind: Annotated[
        tuple[str, ...],
        Option(summary="Filter by AST symbol kinds (e.g. class, function, method, section)"),
    ] = ()
    lang: Annotated[
        tuple[str, ...],
        Option(summary="Filter by language IDs (e.g. python, markdown, csharp)"),
    ] = ()
    limit: Annotated[
        str,
        Option(summary="Maximum returned items ('auto' or positive integer)"),
    ] = "auto"
    max_snippet_lines: Annotated[
        int,
        Option(summary="Maximum preview lines per symbol before truncation hint"),
    ] = 40
    lexical_only: Annotated[
        bool,
        Option(summary="Bypass ONNX vector inference and run pure weighted BM25"),
    ] = False
    file_uri: Annotated[
        bool,
        Option(summary="Include full file:/// URI in output"),
    ] = False


@dataclass(frozen=True, slots=True)
class SearchCodeSnippet:
    """Line-bounded source or Markdown snippet attached in preview/detail tiers."""

    code: str
    code_lines: tuple[int, int]
    full_code_lines: Optional[tuple[int, int]] = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class SearchMatchItem:
    """Single ranked symbol match within a file group."""

    name: str
    kind: str
    line_number: int
    end_line: int
    score: float
    signature: str = ""
    summary: str = ""
    snippet: Optional[SearchCodeSnippet] = None
    symbol_id: Optional[str] = None
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FileSearchGroup:
    """File-grouped ranked hits (total_score = max(S_i) + 0.2 * sum(S_j)) after redundancy filtering."""

    file_path: str
    total_score: float
    language: str
    items: tuple[SearchMatchItem, ...]
    file_uri: Optional[str] = None
    spaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BatchQueryResult:
    """Per-query result slice inside a repeatable `-q/--query` batch SearchOutput."""

    query: str
    total: int
    results: tuple[FileSearchGroup, ...]
    expanded_terms: tuple[str, ...] = ()
    omitted_groups: int = 0


def _append_rendered_groups(
    lines: list[str],
    results: tuple[FileSearchGroup, ...],
    *,
    tier: Literal["simple", "preview", "detail"],
    omitted_groups: int,
    budget_label: str = "8,000-char auto budget",
) -> None:
    for grp in results:
        uri_tail = f" ({grp.file_uri})" if grp.file_uri else ""
        sp_tail = f" spaces={list(grp.spaces)}" if (tier == "detail" and grp.spaces) else ""
        lines.append(f"  {grp.file_path} [{grp.language}, score={grp.total_score:.4f}]{sp_tail}{uri_tail}")
        for itm in grp.items:
            sig = f" :: {itm.signature}" if itm.signature else f" :: {itm.name}"
            lines.append(
                f"    L{itm.line_number}-L{itm.end_line} [{itm.kind}, {itm.score:.4f}]{sig}"
            )
            if tier == "detail":
                if itm.symbol_id:
                    lines.append(f"      id: {itm.symbol_id}")
                if itm.matched_terms:
                    lines.append(f"      matched_terms: {', '.join(itm.matched_terms)}")
            if itm.summary and tier in ("preview", "detail"):
                lines.append(f"      doc: {itm.summary}")
            if itm.snippet is not None:
                shown_lines = itm.snippet.code.splitlines()
                for raw_ln in shown_lines:
                    lines.append(f"      | {raw_ln}")
                if itm.snippet.truncated and itm.snippet.full_code_lines is not None:
                    f_start, f_end = itm.snippet.full_code_lines
                    omitted = max(1, (f_end - f_start + 1) - len(shown_lines))
                    lines.append(
                        f"      | ... [truncated {omitted} lines; "
                        f"target spans lines {f_start}-{f_end}, use 'yscb ast slice' to view]"
                    )
    if omitted_groups > 0:
        lines.append(
            f"  ... [omitted {omitted_groups} file group(s) due to {budget_label}; "
            "pass --limit=<N> to view more]"
        )


@dataclass(frozen=True, slots=True)
class SearchOutput(HumanRenderable):
    """Output DTO for knowledge-db.search preserving 3-tier token density and [GUARD] notices."""

    query: str
    tier: Literal["simple", "preview", "detail"]
    retrieval_mode: RetrievalMode
    ast_generation: int
    total: int
    results: tuple[FileSearchGroup, ...]
    guard_notice: str = ""
    degraded_notice: str = ""
    expanded_terms: tuple[str, ...] = ()
    omitted_groups: int = 0
    batch_results: tuple[BatchQueryResult, ...] = ()

    def render_text(self) -> str:
        lines: list[str] = []
        if self.guard_notice:
            lines.append(self.guard_notice)
        if self.degraded_notice:
            lines.append(self.degraded_notice)
        if self.batch_results:
            n_q = len(self.batch_results)
            lines.append(
                f"[knowledge-db] 批次查詢 ({n_q} queries, tier={self.tier}, "
                f"mode={self.retrieval_mode}, gen={self.ast_generation}):"
            )
            for idx, bq in enumerate(self.batch_results, start=1):
                if not bq.results:
                    lines.append(f"=== [{idx}/{n_q}] 查詢 {bq.query!r}: 查無匹配結果 ===")
                    continue
                lines.append(f"=== [{idx}/{n_q}] 查詢 {bq.query!r} (命中 {bq.total} 個檔案群組) ===")
                _append_rendered_groups(
                    lines,
                    bq.results,
                    tier=self.tier,
                    omitted_groups=bq.omitted_groups,
                    budget_label="shared batch char budget",
                )
            return "\n".join(lines)
        if not self.results:
            lines.append(f"[knowledge-db] 查無匹配結果: {self.query!r} (mode={self.retrieval_mode})")
            return "\n".join(lines)
        lines.append(
            f"[knowledge-db] 查詢 {self.query!r} 命中 {self.total} 個檔案群組 "
            f"(tier={self.tier}, mode={self.retrieval_mode}, gen={self.ast_generation}):"
        )
        _append_rendered_groups(
            lines,
            self.results,
            tier=self.tier,
            omitted_groups=self.omitted_groups,
        )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class LexiconEntry:
    """Unified merged domain lexicon entry feeding both 'kdb means' and query-time expansion."""

    term: str
    definition: str = ""
    synonyms: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    source: LexiconSourceKind = "project"
    contributors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MeansInput:
    """Input DTO for knowledge-db.means / CLI 'yscb kdb means'."""

    term: Annotated[str, Arg(summary="Domain term, concept name, or acronym to look up")]
    exact: Annotated[
        bool,
        Option(summary="Match normalized term/synonym/alias keys only without substring fallback"),
    ] = False


@dataclass(frozen=True, slots=True)
class MeansOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for knowledge-db.means."""

    query: str
    exact_matches: tuple[LexiconEntry, ...]
    related_matches: tuple[LexiconEntry, ...] = ()

    def exit_code(self) -> int:
        return 0 if (self.exact_matches or self.related_matches) else 1

    def render_text(self) -> str:
        if not self.exact_matches and not self.related_matches:
            return f"[knowledge-db] 詞典未收錄術語: {self.query!r}（可使用 'yscb kdb search' 進行全文語意檢索）"
        lines: list[str] = []
        for entry in (*self.exact_matches, *self.related_matches):
            lines.append(f"=== {entry.term} [{entry.source}] ===")
            if entry.definition:
                lines.append(f"  定義: {entry.definition}")
            if entry.synonyms:
                lines.append(f"  同義詞 (0.6x 雙向): {', '.join(entry.synonyms)}")
            if entry.aliases:
                lines.append(f"  別名展開 (0.6x 單向): {', '.join(entry.aliases)}")
            if entry.related:
                lines.append(f"  關聯詞 (0.25x): {', '.join(entry.related)}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ManagedDocRecord:
    """Row representation of a header-governed Markdown file in managed_docs (multi-space via file_spaces)."""

    file_path: str
    spaces: tuple[str, ...]
    doc_type: str
    status: str
    source_paths: tuple[str, ...] = ()
    related_docs: tuple[str, ...] = ()
    last_updated: str = ""
    has_header_error: bool = False


@dataclass(frozen=True, slots=True)
class UnmanagedDocRecord:
    """Row representation of an un-governed Markdown file in unmanaged_docs (multi-space via file_spaces)."""

    file_path: str
    spaces: tuple[str, ...]
    title: str
    frontmatter_kind: Literal["none", "other"] = "none"


@dataclass(frozen=True, slots=True)
class DocsListInput:
    """Input DTO for knowledge-db.docs_list / CLI 'yscb kdb docs list'."""

    scope: Annotated[
        DocScopeFilter,
        Option(summary="Table filter: all | managed | unmanaged"),
    ] = "all"
    space: Annotated[
        Optional[str],
        Option(summary="Filter by space ID"),
    ] = None
    status: Annotated[
        Optional[DocStatus],
        Option(summary="Filter managed docs by lifecycle status"),
    ] = None


@dataclass(frozen=True, slots=True)
class DocsListOutput(HumanRenderable):
    """Dual-table inventory snapshot output DTO for knowledge-db.docs_list."""

    ast_generation: int
    managed: tuple[ManagedDocRecord, ...]
    unmanaged: tuple[UnmanagedDocRecord, ...]

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] 文檔託管雙表清冊 (gen={self.ast_generation}, "
            f"已託管={len(self.managed)}, 未託管={len(self.unmanaged)}):"
        ]
        if self.managed:
            lines.append("  [Managed Docs]")
            for doc in self.managed:
                err_flag = " [HEADER_ERROR]" if doc.has_header_error else ""
                sp_str = ",".join(doc.spaces)
                lines.append(
                    f"    {doc.file_path} (spaces=[{sp_str}], type={doc.doc_type}, "
                    f"status={doc.status}, sources={len(doc.source_paths)}){err_flag}"
                )
        if self.unmanaged:
            lines.append("  [Unmanaged Docs Inventory]")
            for udoc in self.unmanaged:
                sp_str = ",".join(udoc.spaces)
                lines.append(
                    f"    {udoc.file_path} (spaces=[{sp_str}], fm={udoc.frontmatter_kind}, title={udoc.title!r})"
                )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class DocValidationIssue:
    """Single deterministic D1-D4 validation diagnostic on a managed Markdown document."""

    file_path: str
    line: int
    category: DocCheckCategory
    severity: DocIssueSeverity
    message: str
    fix_hint: str = ""


@dataclass(frozen=True, slots=True)
class DocsCheckInput:
    """Input DTO for knowledge-db.docs_check / CLI 'yscb kdb docs check'."""

    path_prefix: Annotated[
        Optional[str],
        Arg(summary="Optional file or directory prefix filter; omit for full-workspace check & watermark stamp"),
    ] = None
    strict: Annotated[
        bool,
        Option(summary="Promote D4 scoped backtick member drift warnings (WARN) to hard errors (ERROR)"),
    ] = False


@dataclass(frozen=True, slots=True)
class DocsCheckOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for knowledge-db.docs_check."""

    ast_generation: int
    checked_managed_count: int
    unmanaged_count: int
    error_count: int
    warn_count: int
    watermark_stamped: bool
    issues: tuple[DocValidationIssue, ...] = ()

    def exit_code(self) -> int:
        return 1 if self.error_count > 0 else 0

    def render_text(self) -> str:
        stamp_note = " [stamped last_docs_check_gen]" if self.watermark_stamped else ""
        lines = [
            f"[knowledge-db] 文檔一致性檢核 (gen={self.ast_generation}, 已檢核託管文檔={self.checked_managed_count}, "
            f"未託管略過={self.unmanaged_count}, errors={self.error_count}, warns={self.warn_count}){stamp_note}"
        ]
        for iss in self.issues:
            lines.append(
                f"  [{iss.severity.value.upper()}] {iss.file_path}:L{iss.line} ({iss.category.value}) {iss.message}"
            )
            if iss.fix_hint:
                lines.append(f"    Hint: {iss.fix_hint}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class SpaceCorpusStats:
    """Per-space weight, watermark alignment, and indexed document/symbol counts."""

    space_id: str
    weight: float
    space_generation: int
    acked_space_generation: int
    in_sync: bool
    indexed_files: int
    symbol_count: int
    managed_doc_count: int
    unmanaged_doc_count: int


@dataclass(frozen=True, slots=True)
class VectorIndexStats:
    """ONNX vector table coverage and dimensionality summary."""

    enabled: bool
    model_name: str
    model_downloaded: bool
    dimension: int
    embedded_symbols: int
    total_symbols: int
    coverage_pct: float
    stage2_busy_elapsed_ms: int = 0


@dataclass(frozen=True, slots=True)
class KdbStatusInput:
    """Input DTO for knowledge-db.status / CLI 'yscb kdb status'."""

    space: Annotated[
        Optional[str],
        Arg(summary="Optional space ID filter; omit for all weighted spaces"),
    ] = None
    all_spaces: Annotated[
        bool,
        Option(short="a", long_name="all", summary="Display all weighted spaces"),
    ] = False


@dataclass(frozen=True, slots=True)
class KdbStatusOutput(HumanRenderable):
    """Lock-free O(1) observability snapshot output DTO for knowledge-db.status."""

    db_exists: bool
    retrieval_mode: RetrievalMode
    ast_generation: int
    acked_ast_generation: int
    last_docs_check_gen: int
    total_symbols: int
    total_postings_terms: int
    lexicon_term_count: int
    managed_doc_count: int
    unmanaged_doc_count: int
    vector: VectorIndexStats
    spaces: tuple[SpaceCorpusStats, ...]

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] Status: db={'ready' if self.db_exists else 'missing'} "
            f"mode={self.retrieval_mode} ast_gen={self.acked_ast_generation}/{self.ast_generation} "
            f"docs_checked_gen={self.last_docs_check_gen}",
            f"  corpus: symbols={self.total_symbols} terms={self.total_postings_terms} "
            f"lexicon={self.lexicon_term_count} managed_docs={self.managed_doc_count} "
            f"unmanaged_docs={self.unmanaged_doc_count}",
            f"  vector: enabled={self.vector.enabled} model={self.vector.model_name} "
            f"downloaded={self.vector.model_downloaded} dim={self.vector.dimension} "
            f"coverage={self.vector.embedded_symbols}/{self.vector.total_symbols} ({self.vector.coverage_pct:.1f}%) "
            f"stage2_busy_ms={self.vector.stage2_busy_elapsed_ms}",
        ]
        for sp in self.spaces:
            lines.append(
                f"  space {sp.space_id} (w={sp.weight}): gen={sp.acked_space_generation}/{sp.space_generation} "
                f"files={sp.indexed_files} symbols={sp.symbol_count} "
                f"docs(managed={sp.managed_doc_count}, unmanaged={sp.unmanaged_doc_count})"
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class KdbIndexInput:
    """Input DTO for knowledge-db.index / CLI 'yscb kdb index'."""

    space: Annotated[
        Optional[str],
        Arg(summary="Optional target space ID; omit to index union of all space_weights spaces"),
    ] = None
    all_spaces: Annotated[
        bool,
        Option(short="a", long_name="all", summary="Index all weighted spaces"),
    ] = False
    force: Annotated[
        bool,
        Option(short="f", summary="Force full rebuild of BM25 postings, vectors, and doc tables"),
    ] = False


@dataclass(frozen=True, slots=True)
class KdbIndexOutput(HumanRenderable):
    """Output DTO for knowledge-db.index."""

    acked_ast_generation: int
    updated_files: int
    deleted_files: int
    total_symbols: int
    reused_vectors: int
    computed_vectors: int
    managed_docs: int
    unmanaged_docs: int
    elapsed_ms: float

    def render_text(self) -> str:
        return (
            f"[knowledge-db] Index Synced (gen={self.acked_ast_generation}): "
            f"updated_files={self.updated_files} deleted_files={self.deleted_files} "
            f"symbols={self.total_symbols} vectors(reused={self.reused_vectors}, computed={self.computed_vectors}) "
            f"docs(managed={self.managed_docs}, unmanaged={self.unmanaged_docs}) ({self.elapsed_ms:.1f}ms)"
        )


KDB_SEARCH_REF: Final[TaskRef[SearchInput, SearchOutput]] = TaskRef(
    "knowledge-db.search", SearchInput, SearchOutput
)
KDB_MEANS_REF: Final[TaskRef[MeansInput, MeansOutput]] = TaskRef(
    "knowledge-db.means", MeansInput, MeansOutput
)
KDB_DOCS_LIST_REF: Final[TaskRef[DocsListInput, DocsListOutput]] = TaskRef(
    "knowledge-db.docs_list", DocsListInput, DocsListOutput
)
KDB_DOCS_CHECK_REF: Final[TaskRef[DocsCheckInput, DocsCheckOutput]] = TaskRef(
    "knowledge-db.docs_check", DocsCheckInput, DocsCheckOutput
)
KDB_STATUS_REF: Final[TaskRef[KdbStatusInput, KdbStatusOutput]] = TaskRef(
    "knowledge-db.status", KdbStatusInput, KdbStatusOutput
)
KDB_INDEX_REF: Final[TaskRef[KdbIndexInput, KdbIndexOutput]] = TaskRef(
    "knowledge-db.index", KdbIndexInput, KdbIndexOutput
)

__all__: Final[tuple[str, ...]] = (
    "BatchQueryResult",
    "DocCheckCategory",
    "DocIssueSeverity",
    "DocScopeFilter",
    "DocStatus",
    "DocValidationIssue",
    "DocsCheckInput",
    "DocsCheckOutput",
    "DocsListInput",
    "DocsListOutput",
    "FileSearchGroup",
    "KDB_DOCS_CHECK_REF",
    "KDB_DOCS_LIST_REF",
    "KDB_INDEX_REF",
    "KDB_MEANS_REF",
    "KDB_SEARCH_REF",
    "KDB_STATUS_REF",
    "KdbIndexInput",
    "KdbIndexOutput",
    "KdbStatusInput",
    "KdbStatusOutput",
    "LexiconEntry",
    "LexiconSourceKind",
    "ManagedDocRecord",
    "MeansInput",
    "MeansOutput",
    "RetrievalMode",
    "SearchCodeSnippet",
    "SearchInput",
    "SearchMatchItem",
    "SearchOutput",
    "SearchTier",
    "SpaceCorpusStats",
    "UnmanagedDocRecord",
    "VectorIndexStats",
)
