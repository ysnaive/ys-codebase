"""Public zero-I/O SDK facade for agents-workflow 2.0 (yscb.agents_workflow.sdk).

Exports typed configuration, packaging & workflow Contributes 2.0 contracts, macro & plan
hook DTOs, VerifyMarkdown TaskRef, lifecycle events, and pure requirement-ID extraction.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re
from typing import Annotated, Final, Literal, Optional, Union

from core.surface.sdk import (
    ContribField,
    EventMetadata,
    ExtensionPointSpec,
    MergeStrategy,
    SemanticUri,
    TaskRef,
    define_event,
)
from core.surface.sdk.advanced import TaskId

MacroLiteral = Union[str, int, bool]
EnclosingRegion = Literal[
    "prose",
    "frontmatter",
    "table_row",
    "link_destination",
    "fenced_code_block",
    "code_span",
]
GateVerdict = Literal["PASS", "IN_PROGRESS", "NOT_STARTED", "FAIL"]


@dataclass(frozen=True, slots=True)
class AwPathsConfig:
    """Workspace plan path mapping configuration."""

    plans: SemanticUri = SemanticUri.parse("project://plans")
    archived: SemanticUri = SemanticUri.parse("project://plans/archived")
    roadmap: SemanticUri = SemanticUri.parse("project://plans/roadmap")


@dataclass(frozen=True, slots=True)
class AwConfig:
    """agents-workflow 2.0 microkernel configuration (supports config.local.json override)."""

    release_targets: tuple[str, ...] = ("antigravity",)
    language: str = "auto"
    skill_prefix: str = ""
    skill_postfix: str = ""
    enable_entry_projection: bool = True
    auto_sync: bool = True
    cli_prefix: str = "auto"
    paths: AwPathsConfig = field(default_factory=AwPathsConfig)


@dataclass(frozen=True, slots=True)
class AssetSpec:
    """Workspace singleton engineering standard (aw.standard://) or template (aw.template://) spec."""

    source: SemanticUri
    description: str = ""


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """Four-element Agent Skill spec supporting cross-module mounts and single-file override."""

    source: Optional[SemanticUri] = None
    apply_affix: bool = True
    kind: Literal["command", "protocol", "standard", "manual", "how", "specialist", "meta", "workflow"] = "command"
    trigger: Literal["explicit", "passive", "hybrid"] = "explicit"
    references: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)
    scripts: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)
    assets: Annotated[
        Mapping[str, SemanticUri],
        ContribField(merge=MergeStrategy.MERGE),
    ] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TokenSpec:
    """Stage 1 named static slot anchor."""

    description: str = ""


@dataclass(frozen=True, slots=True)
class InsertSpec:
    """Stage 1 static slot injection (mutually exclusive uri or const)."""

    token: str
    mode: Literal["above", "replace", "below"] = "below"
    uri: Optional[SemanticUri] = None
    const: Optional[str] = None


@dataclass(frozen=True, slots=True)
class MacroParamSpec:
    """Static literal parameter contract for a compiler macro."""

    name: str
    type: Literal["str", "int", "bool", "scalar"] = "str"
    required: bool = True
    default: Optional[MacroLiteral] = None


@dataclass(frozen=True, slots=True)
class MacroSpec:
    """Unified compiler macro extension spec (used identically by built-ins and downstream)."""

    task: TaskId
    kind: Literal["call", "span"] = "call"
    stage: Literal["stage1", "stage2"] = "stage2"
    parse_inner: bool = True
    params: Annotated[
        tuple[MacroParamSpec, ...],
        ContribField(merge=MergeStrategy.REPLACE),
    ] = ()
    allow_kwargs: bool = False
    description: str = ""


@dataclass(frozen=True, slots=True)
class EntryProjectionSpec:
    """Host root entry constitution projection rule (inject managed block or copy whole file)."""

    target: SemanticUri
    source: str = "aw.standard://AgentsStandards.md"
    mode: Literal["inject", "copy"] = "inject"
    marker: str = "YSCB_AGENTS"


@dataclass(frozen=True, slots=True)
class TargetSpec:
    """Multi-IDE/CLI host projection target definition."""

    description: str = ""
    dialect: str = ""
    skills_dir: Optional[SemanticUri] = None
    supports_disable_model_invocation: bool = False
    entries: Annotated[
        tuple[EntryProjectionSpec, ...],
        ContribField(merge=MergeStrategy.REPLACE),
    ] = ()


@dataclass(frozen=True, slots=True)
class MacroSpanBranch:
    """Single clause branch of a span macro (begin + optional intermediate clauses)."""

    clause: str
    line: int
    args: tuple[MacroLiteral, ...] = ()
    kwargs: Mapping[str, MacroLiteral] = field(default_factory=dict)
    raw_body: str = ""


@dataclass(frozen=True, slots=True)
class MacroCallItem:
    """Single macro invocation context handed to batch macro evaluator @task."""

    call_id: str
    source_uri: SemanticUri
    output_uri: Optional[SemanticUri]
    line: int
    enclosing_region: EnclosingRegion
    active_targets: tuple[str, ...]
    args: tuple[MacroLiteral, ...] = ()
    kwargs: Mapping[str, MacroLiteral] = field(default_factory=dict)
    branches: tuple[MacroSpanBranch, ...] = ()


@dataclass(frozen=True, slots=True)
class MacroDiagnostic:
    """Structured diagnostic emitted during macro parsing or evaluation."""

    call_id: str
    message: str
    line: Optional[int] = None
    fix_hint: str = ""
    severity: Literal["ERROR", "WARN"] = "ERROR"


@dataclass(frozen=True, slots=True)
class MacroEvalRequest:
    """Batch macro evaluation request grouped by (stage, pass_index, macro_name)."""

    macro_name: str
    stage: Literal["stage1", "stage2"]
    items: tuple[MacroCallItem, ...]


@dataclass(frozen=True, slots=True)
class MacroEvalResult:
    """Batch macro evaluation result supporting shared values and per-target divergence."""

    values: Mapping[str, str] = field(default_factory=dict)
    per_target_values: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    diagnostics: tuple[MacroDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class StepRefsSpec:
    """Pre-step knowledge references separating logical skill IDs and reference doc URIs."""

    skills: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    docs: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()


@dataclass(frozen=True, slots=True)
class StepOutputSpec:
    """Static deliverable & template hint for a workflow step."""

    path: str
    template: Optional[str] = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class StepSpec:
    """Pure declarative workflow step specification delegating hooks to @tasks."""

    title: str = ""
    summary: str = ""
    param: Literal["none", "optional", "required"] = "none"
    param_hint: str = ""
    standalone: bool = True
    refs: StepRefsSpec = field(default_factory=StepRefsSpec)
    outputs: Annotated[tuple[StepOutputSpec, ...], ContribField(merge=MergeStrategy.REPLACE)] = ()
    auto_refs: Optional[StepRefsSpec] = None
    auto_outputs: Annotated[tuple[StepOutputSpec, ...], ContribField(merge=MergeStrategy.REPLACE)] = ()
    prepare: Optional[TaskId] = None
    gates: Annotated[tuple[TaskId, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()
    on_resume: Optional[TaskId] = None


@dataclass(frozen=True, slots=True)
class WireSpec:
    """Top-level topological wiring rule attaching `step` relative to anchors within `scope`."""

    step: str
    after: tuple[str, ...] = ()
    before: tuple[str, ...] = ()
    scope: tuple[str, ...] = ("*",)


@dataclass(frozen=True, slots=True)
class WorkflowSpec:
    """Pure named workflow container composing ordered steps and sub-workflows."""

    title: str = ""
    summary: str = ""
    param: Literal["none", "optional", "required"] = "none"
    param_hint: str = ""
    chain: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()


@dataclass(frozen=True, slots=True)
class LedgerStepSnapshot:
    """Parsed snapshot of a plan.md §1 Timeline step line."""

    instance_id: str
    step_id: str
    param: Optional[str] = None
    instance_key: Optional[str] = None
    state: Literal["pending", "active", "passed", "skipped"] = "pending"
    summary: str = ""
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanGateIssue:
    """Structured plan verification issue with actionable Fix Hint."""

    file: str
    category: str
    message: str
    fix_hint: str
    severity: Literal["FAIL", "WARN", "INFO"] = "FAIL"
    line: Optional[int] = None


@dataclass(frozen=True, slots=True)
class PlanPrepareRequest:
    """Context passed to a step's prepare @task during plan new/add/insert."""

    plan_dir: SemanticUri
    step_id: str
    raw_param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]
    parent_plan: Optional[str] = None
    auto: bool = False


@dataclass(frozen=True, slots=True)
class PlanPrepareResult:
    """Output of prepare @task (resolved_param, instance_key, initial summary/files, or blocking issues)."""

    resolved_param: Optional[str] = None
    instance_key: Optional[str] = None
    summary: Optional[str] = None
    files: tuple[str, ...] = ()
    issues: tuple[PlanGateIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanGateRequest:
    """Read-only context passed to a step's gates @task during plan check/archive."""

    plan_dir: SemanticUri
    instance_id: str
    step_id: str
    param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]
    instance_key: Optional[str] = None
    prior_state: Literal["pending", "active", "passed"] = "active"
    auto: bool = False


@dataclass(frozen=True, slots=True)
class PlanGateResult:
    """Four-state gate verdict plus optional downstream semantic hold label, summary, files, and issues."""

    status: GateVerdict
    summary: Optional[str] = None
    files: tuple[str, ...] = ()
    issues: tuple[PlanGateIssue, ...] = ()
    status_label: Optional[str] = None


@dataclass(frozen=True, slots=True)
class PlanResumeRequest:
    """Context passed to an on_resume @task when plan resume hits a paused frontier."""

    plan_dir: SemanticUri
    instance_id: str
    step_id: str
    param: Optional[str]
    outputs: tuple[StepOutputSpec, ...]
    ledger_steps: tuple[LedgerStepSnapshot, ...]
    instance_key: Optional[str] = None


@dataclass(frozen=True, slots=True)
class PlanResumeResult:
    """Output of on_resume @task (e.g. handoff burn-after-reading output and cleared files)."""

    output_text: str = ""
    summary: Optional[str] = None
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VerifyMarkdownInput:
    """Request DTO for AW_VERIFY_MARKDOWN_REF (full file or scoped H2 sections)."""

    file_uri: SemanticUri
    template_uri: SemanticUri
    section_heading_prefix: Optional[str] = None
    check_portability: bool = True
    ignore_extra_sections: bool = False


@dataclass(frozen=True, slots=True)
class VerifyMarkdownOutput:
    """Output DTO for AW_VERIFY_MARKDOWN_REF with per-section unchecked counts and bodies."""

    issues: tuple[PlanGateIssue, ...] = ()
    warnings: tuple[PlanGateIssue, ...] = ()
    unchecked_count: int = 0
    unchecked_by_section: Mapping[str, int] = field(default_factory=dict)
    section_bodies: Mapping[str, str] = field(default_factory=dict)


AW_VERIFY_MARKDOWN_REF: Final[TaskRef[VerifyMarkdownInput, VerifyMarkdownOutput]] = TaskRef(
    task_id=TaskId("agents-workflow.verify_markdown"),
    input_type=VerifyMarkdownInput,
    output_type=VerifyMarkdownOutput,
)


@dataclass(frozen=True, slots=True)
class AwStepPassedPayload:
    """One-way event payload emitted when a workflow step transitions to passed."""

    plan_dir: str
    instance_id: str
    step_id: str
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AwPlanCompletedPayload:
    """One-way event payload emitted when all steps of a plan reach terminal completion."""

    plan_dir: str
    total_steps: int


@dataclass(frozen=True, slots=True)
class AwPlanArchivedPayload:
    """One-way event payload emitted when a top-level plan is archived."""

    plan_dir: str
    archived_dir: str


AW_STEP_PASSED_EVENT: Final[EventMetadata[AwStepPassedPayload]] = define_event(
    "aw.step_passed", AwStepPassedPayload
)
AW_PLAN_COMPLETED_EVENT: Final[EventMetadata[AwPlanCompletedPayload]] = define_event(
    "aw.plan_completed", AwPlanCompletedPayload
)
AW_PLAN_ARCHIVED_EVENT: Final[EventMetadata[AwPlanArchivedPayload]] = define_event(
    "aw.plan_archived", AwPlanArchivedPayload
)


AW_PACKAGING_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="skills",
        payload_type=dict[str, SkillSpec],
        description="4-element Agent Skills and cross-module mounted references/scripts/assets.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="standards",
        payload_type=dict[str, AssetSpec],
        description="Workspace singleton engineering standards materialized to aw.standard://.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="templates",
        payload_type=dict[str, AssetSpec],
        description="Workspace singleton *.tmpl.md workflow templates materialized to aw.template://.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="tokens",
        payload_type=dict[str, TokenSpec],
        description="Named Stage-1 static slot anchors.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="inserts",
        payload_type=tuple[InsertSpec, ...],
        description="Static Stage-1 slot injections (uri or const) ordered by module dependency topology.",
        merge_strategy=MergeStrategy.EXTEND,
    ),
    ExtensionPointSpec(
        name="macros",
        payload_type=dict[str, MacroSpec],
        description="Self-contributed and domain-extended @{fn}(...) compiler macros.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="targets",
        payload_type=dict[str, TargetSpec],
        description="Multi-IDE/CLI host entry and skill projection targets.",
        merge_strategy=MergeStrategy.MERGE,
    ),
)

AW_WORKFLOW_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="steps",
        payload_type=dict[str, StepSpec],
        description="Reusable context-free functional workflow step definitions.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="workflows",
        payload_type=dict[str, WorkflowSpec],
        description="Pure named workflow containers composing steps and sub-workflows.",
        merge_strategy=MergeStrategy.MERGE,
    ),
    ExtensionPointSpec(
        name="wires",
        payload_type=tuple[WireSpec, ...],
        description="Orthogonal topological after/before wiring rules with global ('*') or workflow-scoped activation.",
        merge_strategy=MergeStrategy.EXTEND,
    ),
)

AW_ALL_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    *AW_PACKAGING_EXTENSION_POINTS,
    *AW_WORKFLOW_EXTENSION_POINTS,
)

_FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\r\n]*)\r?\n?$")
_HTML_COMMENT_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)
_STRIKE_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"~~.*?~~", re.DOTALL)
_INLINE_CODE_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"`[^`\n]+`")
_REQ_ID_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:FR|EC|NFR)-\d{2,}\b")


def _line_eol(raw_ln: str) -> str:
    if raw_ln.endswith("\r\n"):
        return "\r\n"
    if raw_ln.endswith("\n"):
        return "\n"
    if raw_ln.endswith("\r"):
        return "\r"
    return ""


def _advance_fence_state(
    raw_ln: str,
    active_fence: Optional[tuple[str, int]],
) -> tuple[Optional[tuple[str, int]], bool]:
    """Advance CommonMark fenced code block state by (char, min_len) with CRLF tolerance."""
    if active_fence is None:
        m = _FENCE_OPEN_RE.match(raw_ln)
        if m is None:
            return (None, False)
        marker, info = m.group(1), m.group(2)
        if marker[0] == "`" and "`" in info:
            return (None, False)
        return ((marker[0], len(marker)), True)
    f_char, f_len = active_fence
    stripped = raw_ln.strip()
    if stripped and len(stripped) >= f_len and all(ch == f_char for ch in stripped):
        return (None, True)
    return (active_fence, False)


def strip_fenced_code_blocks(text: str) -> str:
    """Strip CommonMark fenced code blocks line-by-line (CRLF-safe and nested-fence aware)."""
    out: list[str] = []
    fence: Optional[tuple[str, int]] = None
    for raw_ln in text.splitlines(keepends=True):
        fence, is_fence_ln = _advance_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        out.append(raw_ln)
    return "".join(out)


def mask_fenced_code_lines(text: str) -> str:
    """Replace CommonMark fenced code block lines with blank lines preserving 1:1 line numbering."""
    out: list[str] = []
    fence: Optional[tuple[str, int]] = None
    for raw_ln in text.splitlines(keepends=True):
        fence, is_fence_ln = _advance_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            out.append(_line_eol(raw_ln))
        else:
            out.append(raw_ln)
    return "".join(out)


def extract_active_requirement_ids(text: str) -> frozenset[str]:
    """Extract active requirement IDs after stripping code fences, comments, strikethrough, and inline code."""
    cleaned = strip_fenced_code_blocks(text)
    cleaned = _HTML_COMMENT_STRIP_RE.sub("", cleaned)
    cleaned = _STRIKE_STRIP_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_STRIP_RE.sub("", cleaned)
    return frozenset(_REQ_ID_RE.findall(cleaned))


__all__ = [
    "AW_ALL_EXTENSION_POINTS",
    "AW_PACKAGING_EXTENSION_POINTS",
    "AW_PLAN_ARCHIVED_EVENT",
    "AW_PLAN_COMPLETED_EVENT",
    "AW_STEP_PASSED_EVENT",
    "AW_VERIFY_MARKDOWN_REF",
    "AW_WORKFLOW_EXTENSION_POINTS",
    "AssetSpec",
    "AwConfig",
    "AwPathsConfig",
    "AwPlanArchivedPayload",
    "AwPlanCompletedPayload",
    "AwStepPassedPayload",
    "EnclosingRegion",
    "EntryProjectionSpec",
    "GateVerdict",
    "InsertSpec",
    "LedgerStepSnapshot",
    "MacroCallItem",
    "MacroDiagnostic",
    "MacroEvalRequest",
    "MacroEvalResult",
    "MacroLiteral",
    "MacroParamSpec",
    "MacroSpanBranch",
    "MacroSpec",
    "PlanGateIssue",
    "PlanGateRequest",
    "PlanGateResult",
    "PlanPrepareRequest",
    "PlanPrepareResult",
    "PlanResumeRequest",
    "PlanResumeResult",
    "SkillSpec",
    "StepOutputSpec",
    "StepRefsSpec",
    "StepSpec",
    "TargetSpec",
    "TokenSpec",
    "VerifyMarkdownInput",
    "VerifyMarkdownOutput",
    "WireSpec",
    "WorkflowSpec",
    "extract_active_requirement_ids",
    "mask_fenced_code_lines",
    "strip_fenced_code_blocks",
]
