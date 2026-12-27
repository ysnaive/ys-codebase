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

LexiconSourceKind = Literal["contributes", "project", "merged"]
DocStatus = Literal["draft", "active", "deprecated", "archived"]
DocScopeFilter = Literal["all", "managed", "unmanaged"]

_DOCS_CHECK_DEFAULT_CAP: Final[int] = 25
_DOCS_CHECK_CHAR_BUDGET: Final[int] = 4_500
_DOCS_LIST_FOLD_THRESHOLD: Final[int] = 30


class DocIssueSeverity(Enum):
    """Deterministic managed document validation severity."""

    ERROR = "error"
    WARN = "warn"


class DocCheckCategory(Enum):
    """Managed document D1-D4 and custom downstream checker validation rule categories."""

    D1_HEADER_SCHEMA = "D1_HEADER_SCHEMA"
    D2_SOURCE_PATH_MISSING = "D2_SOURCE_PATH_MISSING"
    D3_BROKEN_LINK_OR_ANCHOR = "D3_BROKEN_LINK_OR_ANCHOR"
    D4_BROKEN_SYMBOL_ANCHOR = "D4_BROKEN_SYMBOL_ANCHOR"
    D4_STALE_MEMBER_REF = "D4_STALE_MEMBER_REF"
    CUSTOM_RULE = "CUSTOM_RULE"


@dataclass(frozen=True, slots=True)
class LexiconEntry:
    """Unified merged domain lexicon entry feeding 'kdb means' and 'kdb lexicon'."""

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

    terms: Annotated[
        tuple[str, ...],
        Arg(name="term", summary="One or more domain terms, concept names, or acronyms to look up"),
    ] = ()
    exact: Annotated[
        bool,
        Option(summary="Match normalized term/synonym/alias keys only without substring fallback"),
    ] = False


@dataclass(frozen=True, slots=True)
class MeansOutput(HumanRenderable):
    """Output DTO for knowledge-db.means (returns exit 0 even on 0 matches for safe CLI chaining)."""

    queries: tuple[str, ...]
    exact_matches: tuple[LexiconEntry, ...]
    related_matches: tuple[LexiconEntry, ...] = ()
    unmatched_terms: tuple[str, ...] = ()

    @property
    def query(self) -> str:
        return self.queries[0] if self.queries else ""

    def render_text(self) -> str:
        lines: list[str] = []
        for entry in (*self.exact_matches, *self.related_matches):
            lines.append(f"=== {entry.term} [{entry.source}] ===")
            if entry.definition:
                lines.append(f"  定義: {entry.definition}")
            if entry.synonyms:
                lines.append(f"  同義詞: {', '.join(entry.synonyms)}")
            if entry.aliases:
                lines.append(f"  別名: {', '.join(entry.aliases)}")
            if entry.related:
                lines.append(f"  關聯詞: {', '.join(entry.related)}")
        if self.unmatched_terms or (not self.exact_matches and not self.related_matches):
            miss_list = self.unmatched_terms or self.queries
            miss_disp = ", ".join(repr(t) for t in miss_list)
            lines.append(f"[knowledge-db] 詞典未收錄術語: {miss_disp}（可使用 'yscb ast grep' 搜尋工作區關鍵詞）")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ManagedDocRecord:
    """Row representation of a header-governed Markdown file in managed_docs."""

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
    """Row representation of an un-governed Markdown file in unmanaged_docs."""

    file_path: str
    spaces: tuple[str, ...]
    title: str
    frontmatter_kind: Literal["none", "other"] = "none"


@dataclass(frozen=True, slots=True)
class DocsListInput:
    """Input DTO for knowledge-db.docs_list / CLI 'yscb kdb docs list'."""

    path_prefixes: Annotated[
        tuple[str, ...],
        Arg(summary="Optional file or directory prefix filter(s); omit for workspace summary"),
    ] = ()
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
    full: Annotated[
        bool,
        Option(summary="Expand all individual document rows without directory folding"),
    ] = False


def _group_doc_paths_by_dir(file_paths: tuple[str, ...]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for fp in file_paths:
        d_key = fp.rsplit("/", 1)[0] if "/" in fp else "."
        counts[d_key] = counts.get(d_key, 0) + 1
    return sorted(counts.items(), key=lambda kv: kv[0])


@dataclass(frozen=True, slots=True)
class DocsListOutput(HumanRenderable):
    """Dual-table inventory snapshot output DTO for knowledge-db.docs_list."""

    ast_generation: int
    managed: tuple[ManagedDocRecord, ...]
    unmanaged: tuple[UnmanagedDocRecord, ...]
    filtered_prefixes: tuple[str, ...] = ()
    full: bool = False

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] 文檔託管雙表清冊 (gen={self.ast_generation}, "
            f"已託管={len(self.managed)}, 未託管={len(self.unmanaged)}):"
        ]
        can_fold = not self.full and not self.filtered_prefixes
        did_fold = False
        if self.managed:
            if can_fold and len(self.managed) > _DOCS_LIST_FOLD_THRESHOLD:
                did_fold = True
                err_docs = [d for d in self.managed if d.has_header_error]
                lines.append(f"  [Managed Docs — Directory Summary ({len(self.managed)} files)]")
                for doc in err_docs:
                    lines.append(f"    [HEADER_ERROR] {doc.file_path} (type={doc.doc_type}, status={doc.status})")
                for d_key, cnt in _group_doc_paths_by_dir(tuple(d.file_path for d in self.managed)):
                    label = f"{d_key}/" if d_key != "." else "(root)"
                    lines.append(f"    {label} ({cnt} managed)")
            else:
                lines.append("  [Managed Docs]")
                for doc in self.managed:
                    err_flag = " [HEADER_ERROR]" if doc.has_header_error else ""
                    sp_str = ",".join(doc.spaces)
                    lines.append(
                        f"    {doc.file_path} (spaces=[{sp_str}], type={doc.doc_type}, "
                        f"status={doc.status}, sources={len(doc.source_paths)}){err_flag}"
                    )
        if self.unmanaged:
            if can_fold and len(self.unmanaged) > _DOCS_LIST_FOLD_THRESHOLD:
                did_fold = True
                lines.append(f"  [Unmanaged Docs Inventory — Directory Summary ({len(self.unmanaged)} files)]")
                for d_key, cnt in _group_doc_paths_by_dir(tuple(u.file_path for u in self.unmanaged)):
                    label = f"{d_key}/" if d_key != "." else "(root)"
                    lines.append(f"    {label} ({cnt} unmanaged)")
            else:
                lines.append("  [Unmanaged Docs Inventory]")
                for udoc in self.unmanaged:
                    sp_str = ",".join(udoc.spaces)
                    lines.append(
                        f"    {udoc.file_path} (spaces=[{sp_str}], fm={udoc.frontmatter_kind}, title={udoc.title!r})"
                    )
        if did_fold:
            lines.append(
                "  Hint: pass path prefix(es) (e.g. 'yscb kdb docs list <dir_prefix>') or '--full' to expand individual files."
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class DocValidationIssue:
    """Single deterministic D1-D4 or downstream checker diagnostic on a managed Markdown document."""

    file_path: str
    line: int
    category: DocCheckCategory
    severity: DocIssueSeverity
    message: str
    fix_hint: str = ""
    rule_id: str = ""


@dataclass(frozen=True, slots=True)
class DocCheckHookRequest:
    """Input DTO dispatched by knowledge-db to downstream contributes.knowledge-db.checkers @task hooks."""

    managed_docs: tuple[ManagedDocRecord, ...]
    unmanaged_docs: tuple[UnmanagedDocRecord, ...]
    path_prefixes: tuple[str, ...] = ()
    strict: bool = False
    registered_doc_types: tuple[str, ...] = ()
    docs_root: str = ""


@dataclass(frozen=True, slots=True)
class DocCheckHookResult:
    """Output DTO returned by downstream contributes.knowledge-db.checkers @task hooks."""

    issues: tuple[DocValidationIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class DocsCheckInput:
    """Input DTO for knowledge-db.docs_check / CLI 'yscb kdb docs check'."""

    path_prefixes: Annotated[
        tuple[str, ...],
        Arg(summary="Optional file or directory prefix filter(s); omit for full-workspace check & watermark stamp"),
    ] = ()
    strict: Annotated[
        bool,
        Option(summary="Promote D4 scoped backtick member drift warnings (WARN) to hard errors (ERROR)"),
    ] = False


@dataclass(frozen=True, slots=True)
class DocsCheckOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for knowledge-db.docs_check with adaptive issue folding."""

    ast_generation: int
    checked_managed_count: int
    unmanaged_count: int
    error_count: int
    warn_count: int
    watermark_stamped: bool
    issues: tuple[DocValidationIssue, ...] = ()
    max_rendered_issues: int = _DOCS_CHECK_DEFAULT_CAP
    warnings: tuple[str, ...] = ()

    def exit_code(self) -> int:
        return 1 if self.error_count > 0 else 0

    def render_text(self) -> str:
        stamp_note = " [stamped last_docs_check_gen]" if self.watermark_stamped else ""
        lines = [
            f"[knowledge-db] 文檔一致性檢核 (gen={self.ast_generation}, 已檢核託管文檔={self.checked_managed_count}, "
            f"未託管略過={self.unmanaged_count}, errors={self.error_count}, warns={self.warn_count}){stamp_note}"
        ]
        for w in self.warnings:
            lines.append(f"  [WARN] {w}")
        ordered = sorted(
            self.issues,
            key=lambda i: (0 if i.severity == DocIssueSeverity.ERROR else 1, i.file_path, i.line),
        )
        cap = self.max_rendered_issues if self.max_rendered_issues > 0 else _DOCS_CHECK_DEFAULT_CAP
        char_used = sum(len(ln) + 1 for ln in lines)
        shown = 0
        omitted_by_file: dict[str, int] = {}
        for iss in ordered:
            if shown >= cap or char_used >= _DOCS_CHECK_CHAR_BUDGET:
                omitted_by_file[iss.file_path] = omitted_by_file.get(iss.file_path, 0) + 1
                continue
            cat_label = f"{iss.category.value}:{iss.rule_id}" if iss.rule_id else iss.category.value
            l1 = f"  [{iss.severity.value.upper()}] {iss.file_path}:L{iss.line} ({cat_label}) {iss.message}"
            lines.append(l1)
            char_used += len(l1) + 1
            if iss.fix_hint:
                l2 = f"    Hint: {iss.fix_hint}"
                lines.append(l2)
                char_used += len(l2) + 1
            shown += 1
        omitted_total = len(ordered) - shown
        if omitted_total > 0:
            top_files = sorted(omitted_by_file.items(), key=lambda kv: (-kv[1], kv[0]))
            file_summ = ", ".join(f"{fp}({cnt})" for fp, cnt in top_files[:8])
            more_f = f", +{len(top_files) - 8} files" if len(top_files) > 8 else ""
            lines.append(f"  ... [folded {omitted_total} issue(s) across {len(top_files)} file(s): {file_summ}{more_f}]")
            lines.append("  Hint: run 'yscb kdb docs check <file_or_dir_prefix>' to inspect a specific document or directory.")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class SpaceCorpusStats:
    """Per-space watermark alignment and indexed Markdown document counts."""

    space_id: str
    space_generation: int
    acked_space_generation: int
    in_sync: bool
    indexed_files: int
    managed_doc_count: int
    unmanaged_doc_count: int


@dataclass(frozen=True, slots=True)
class KdbStatusInput:
    """Input DTO for knowledge-db.status / CLI 'yscb kdb status'."""

    space: Annotated[Optional[str], Arg(summary="Optional space ID filter; omit for all doc spaces")] = None
    all_spaces: Annotated[bool, Option(short="a", long_name="all", summary="Display all doc spaces")] = False


@dataclass(frozen=True, slots=True)
class KdbStatusOutput(HumanRenderable):
    """Lock-free O(1) observability snapshot output DTO for knowledge-db.status."""

    db_exists: bool
    ast_generation: int
    acked_ast_generation: int
    last_docs_check_gen: int
    lexicon_term_count: int
    managed_doc_count: int
    unmanaged_doc_count: int
    spaces: tuple[SpaceCorpusStats, ...]
    unwatched_spaces: tuple[str, ...] = ()

    def render_text(self) -> str:
        lines = [
            f"[knowledge-db] Status: db={'ready' if self.db_exists else 'missing'} "
            f"ast_gen={self.acked_ast_generation}/{self.ast_generation} "
            f"docs_checked_gen={self.last_docs_check_gen}",
            f"  governance: lexicon={self.lexicon_term_count} managed_docs={self.managed_doc_count} "
            f"unmanaged_docs={self.unmanaged_doc_count}",
        ]
        any_stale = False
        for sp in self.spaces:
            sync_tag = "" if sp.in_sync else " [STALE]"
            if not sp.in_sync:
                any_stale = True
            lines.append(
                f"  space {sp.space_id}: gen={sp.acked_space_generation}/{sp.space_generation}{sync_tag} "
                f"files={sp.indexed_files} docs(managed={sp.managed_doc_count}, unmanaged={sp.unmanaged_doc_count})"
            )
        if self.unwatched_spaces:
            lines.append(
                "  [WARN] Doc space(s) not indexed by ast (auto bg_sync inactive): "
                f"{', '.join(self.unwatched_spaces)}; add them to config://ast/contribute.json."
            )
        if (not self.db_exists) or any_stale:
            lines.append("  Hint: run 'python yscb.py kdb docs check' to sync and verify managed docs.")
        return "\n".join(lines)


KDB_MEANS_REF: Final[TaskRef[MeansInput, MeansOutput]] = TaskRef("knowledge-db.means", MeansInput, MeansOutput)
KDB_DOCS_LIST_REF: Final[TaskRef[DocsListInput, DocsListOutput]] = TaskRef("knowledge-db.docs_list", DocsListInput, DocsListOutput)
KDB_DOCS_CHECK_REF: Final[TaskRef[DocsCheckInput, DocsCheckOutput]] = TaskRef("knowledge-db.docs_check", DocsCheckInput, DocsCheckOutput)
KDB_STATUS_REF: Final[TaskRef[KdbStatusInput, KdbStatusOutput]] = TaskRef("knowledge-db.status", KdbStatusInput, KdbStatusOutput)

__all__: Final[tuple[str, ...]] = (
    "DocCheckCategory",
    "DocCheckHookRequest",
    "DocCheckHookResult",
    "DocIssueSeverity",
    "DocScopeFilter",
    "DocStatus",
    "DocValidationIssue",
    "DocsCheckInput",
    "DocsCheckOutput",
    "DocsListInput",
    "DocsListOutput",
    "KDB_DOCS_CHECK_REF",
    "KDB_DOCS_LIST_REF",
    "KDB_MEANS_REF",
    "KDB_STATUS_REF",
    "KdbStatusInput",
    "KdbStatusOutput",
    "LexiconEntry",
    "LexiconSourceKind",
    "ManagedDocRecord",
    "MeansInput",
    "MeansOutput",
    "SpaceCorpusStats",
    "UnmanagedDocRecord",
)
