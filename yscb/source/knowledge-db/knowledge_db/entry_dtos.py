"""Internal CLI DTOs and optional agents-workflow fallback gate DTOs for knowledge-db."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, Optional

from core.surface.sdk import (
    Arg,
    HumanRenderable,
    Option,
)

from yscb.knowledge_db.sdk import LexiconEntry

try:
    from yscb.agents_workflow.sdk import (
        LedgerStepSnapshot as AwLedgerStepSnapshot,
        PlanGateIssue as AwPlanGateIssue,
        PlanGateRequest as AwPlanGateRequest,
        PlanGateResult as AwPlanGateResult,
        StepOutputSpec as AwStepOutputSpec,
    )
except ImportError:
    @dataclass(frozen=True, slots=True)
    class _FallbackLedgerStepSnapshot:
        instance_id: str
        step_id: str
        param: Optional[str] = None
        instance_key: Optional[str] = None
        state: Literal["pending", "active", "passed", "skipped"] = "pending"
        summary: str = ""
        files: tuple[str, ...] = ()

    @dataclass(frozen=True, slots=True)
    class _FallbackPlanGateIssue:
        file: str
        category: str
        message: str
        fix_hint: str
        severity: Literal["FAIL", "WARN", "INFO"] = "FAIL"
        line: Optional[int] = None

    @dataclass(frozen=True, slots=True)
    class _FallbackStepOutputSpec:
        path: str
        template: Optional[str] = None
        description: str = ""

    @dataclass(frozen=True, slots=True)
    class _FallbackPlanGateRequest:
        plan_dir: str
        instance_id: str
        step_id: str
        param: Optional[str]
        outputs: tuple[_FallbackStepOutputSpec, ...]
        ledger_steps: tuple[_FallbackLedgerStepSnapshot, ...]
        instance_key: Optional[str] = None
        prior_state: Literal["pending", "active", "passed"] = "active"
        auto: bool = False

    @dataclass(frozen=True, slots=True)
    class _FallbackPlanGateResult:
        status: Literal["PASS", "IN_PROGRESS", "NOT_STARTED", "FAIL"]
        summary: Optional[str] = None
        files: tuple[str, ...] = ()
        issues: tuple[_FallbackPlanGateIssue, ...] = ()
        status_label: Optional[str] = None

    AwLedgerStepSnapshot = _FallbackLedgerStepSnapshot
    AwPlanGateIssue = _FallbackPlanGateIssue
    AwPlanGateRequest = _FallbackPlanGateRequest
    AwPlanGateResult = _FallbackPlanGateResult
    AwStepOutputSpec = _FallbackStepOutputSpec


@dataclass(frozen=True, slots=True)
class BgSyncEventBatch:
    """Folded AST_INDEX_UPDATED_EVENT batch produced by @on_event mapper."""

    actions: tuple[str, ...] = ()
    updated_files: tuple[str, ...] = ()
    deleted_files: tuple[str, ...] = ()
    spaces_cleaned: tuple[str, ...] = ()
    touched_spaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class KdbCleanInput:
    """Input DTO for CLI 'yscb kdb clean [space] [-a]'."""

    space: Annotated[Optional[str], Arg(summary="Optional single space ID to clean")] = None
    all_spaces: Annotated[bool, Option(short="a", long_name="all", summary="Clean entire index.db")] = False


@dataclass(frozen=True, slots=True)
class KdbCleanOutput(HumanRenderable):
    """Output DTO for CLI 'yscb kdb clean'."""

    scope: str
    removed_count: int

    def render_text(self) -> str:
        return f"[knowledge-db] Cleaned {self.scope} (removed={self.removed_count})."


@dataclass(frozen=True, slots=True)
class LexiconListInput:
    """Input DTO for CLI 'yscb kdb lexicon list [--source] [-q]'."""

    source: Annotated[
        Optional[Literal["contributes", "project", "merged"]],
        Option(summary="Filter by entry source layer: contributes | project | merged"),
    ] = None
    query: Annotated[
        Optional[str],
        Option(short="q", summary="Case-insensitive substring filter"),
    ] = None


@dataclass(frozen=True, slots=True)
class LexiconListOutput(HumanRenderable):
    """Output DTO for CLI 'yscb kdb lexicon list'."""

    entries: tuple[LexiconEntry, ...]

    def render_text(self) -> str:
        if not self.entries:
            return "[knowledge-db] 領域詞典目前無符合條件之詞條。"
        lines = [f"[knowledge-db] 領域詞典清冊 ({len(self.entries)} 筆):"]
        for entry in self.entries:
            def_tail = f" — {entry.definition}" if entry.definition else ""
            lines.append(f"  - {entry.term} [{entry.source}]{def_tail}")
            if entry.synonyms:
                lines.append(f"      synonyms: {', '.join(entry.synonyms)}")
            if entry.aliases:
                lines.append(f"      aliases: {', '.join(entry.aliases)}")
            if entry.related:
                lines.append(f"      related: {', '.join(entry.related)}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class LexiconMutateInput:
    """Input DTO for CLI 'yscb kdb lexicon add|set <term> [-d] [--synonyms] [--aliases] [--related]'."""

    term: Annotated[str, Arg(summary="Primary domain term or acronym (DN-XX / DR-XX forbidden)")]
    definition: Annotated[str, Option(short="d", summary="Concise domain definition")] = ""
    synonyms: Annotated[Optional[str], Option(summary="Comma-separated bidirectional equivalent terms")] = None
    aliases: Annotated[Optional[str], Option(summary="Comma-separated directional alias terms")] = None
    related: Annotated[Optional[str], Option(summary="Comma-separated associative related terms")] = None


@dataclass(frozen=True, slots=True)
class LexiconRemoveInput:
    """Input DTO for CLI 'yscb kdb lexicon remove <term>'."""

    term: Annotated[str, Arg(summary="Project lexicon term to remove from storage://@/lexicon.json")]


@dataclass(frozen=True, slots=True)
class LexiconMutationOutput(HumanRenderable):
    """Output DTO for CLI 'yscb kdb lexicon add|set|remove'."""

    action: Literal["added", "updated", "removed"]
    term: str
    entry: Optional[LexiconEntry] = None

    def render_text(self) -> str:
        return f"[knowledge-db] 詞典已{self.action}: '{self.term}' (storage://knowledge-db/lexicon.json)"
