"""Internal CLI DTOs (7 operational subcommands) and optional agents-workflow fallback DTOs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Annotated, Literal, Optional


def _empty_str_mapping() -> Mapping[str, str]:
    return MappingProxyType({})

from core.surface.sdk import (
    Arg,
    HumanRenderable,
    Option,
)

from ..sdk import LexiconEntry

try:
    from yscb.agents_workflow.sdk import (
        LedgerStepSnapshot as AwLedgerStepSnapshot,
        MacroCallItem as AwMacroCallItem,
        MacroEvalRequest as AwMacroEvalRequest,
        MacroEvalResult as AwMacroEvalResult,
        PlanGateIssue as AwPlanGateIssue,
        PlanGateRequest as AwPlanGateRequest,
        PlanGateResult as AwPlanGateResult,
    )
except ImportError:
    @dataclass(frozen=True, slots=True)
    class _FallbackMacroCallItem:
        call_id: str

    @dataclass(frozen=True, slots=True)
    class _FallbackMacroEvalRequest:
        macro_name: str
        stage: Literal["stage1", "stage2"]
        items: tuple[_FallbackMacroCallItem, ...] = ()

    @dataclass(frozen=True, slots=True)
    class _FallbackMacroEvalResult:
        values: Mapping[str, str] = field(default_factory=_empty_str_mapping)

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
    class _FallbackPlanGateRequest:
        plan_dir: str
        instance_id: str
        step_id: str
        param: Optional[str] = None
        instance_key: Optional[str] = None
        ledger_steps: tuple[_FallbackLedgerStepSnapshot, ...] = ()
        prior_state: Literal["pending", "active", "passed"] = "active"

    @dataclass(frozen=True, slots=True)
    class _FallbackPlanGateResult:
        status: Literal["PASS", "IN_PROGRESS", "NOT_STARTED", "FAIL"]
        summary: Optional[str] = None
        files: tuple[str, ...] = ()
        issues: tuple[_FallbackPlanGateIssue, ...] = ()
        status_label: Optional[str] = None

    AwMacroCallItem = _FallbackMacroCallItem
    AwMacroEvalRequest = _FallbackMacroEvalRequest
    AwMacroEvalResult = _FallbackMacroEvalResult
    AwLedgerStepSnapshot = _FallbackLedgerStepSnapshot
    AwPlanGateIssue = _FallbackPlanGateIssue
    AwPlanGateRequest = _FallbackPlanGateRequest
    AwPlanGateResult = _FallbackPlanGateResult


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
class ModelStatusInput:
    """Input DTO for CLI 'yscb kdb model status'."""


@dataclass(frozen=True, slots=True)
class ModelStatusOutput(HumanRenderable):
    """Output DTO for CLI 'yscb kdb model status'."""

    model_name: str
    cache_uri: str
    downloaded: bool
    dimension: int
    error_message: str = ""

    def render_text(self) -> str:
        state = "ready" if self.downloaded else "missing"
        lines = [
            f"[knowledge-db] Embedding Model: {self.model_name} ({state}, dim={self.dimension})",
            f"  cache: {self.cache_uri}",
        ]
        if self.error_message:
            lines.append(f"  error: {self.error_message}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ModelDownloadInput:
    """Input DTO for CLI 'yscb kdb model download [-f]'."""

    force: Annotated[bool, Option(short="f", summary="Force re-download local ONNX weights")] = False


@dataclass(frozen=True, slots=True)
class ModelDownloadOutput(HumanRenderable):
    """Output DTO for CLI 'yscb kdb model download'."""

    model_name: str
    cache_uri: str
    dimension: int

    def render_text(self) -> str:
        return (
            f"[knowledge-db] Model downloaded: {self.model_name} "
            f"(dim={self.dimension}, cache={self.cache_uri})"
        )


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
    synonyms: Annotated[
        Optional[str],
        Option(summary="Comma-separated bidirectional equivalent terms (weight 0.6)"),
    ] = None
    aliases: Annotated[
        Optional[str],
        Option(summary="Comma-separated directional alias expansions (weight 0.6)"),
    ] = None
    related: Annotated[
        Optional[str],
        Option(summary="Comma-separated associative related terms (weight 0.25)"),
    ] = None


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
