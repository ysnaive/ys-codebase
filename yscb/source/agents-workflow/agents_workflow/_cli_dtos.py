"""Lightweight CLI input/output DTOs for agents-workflow TaskGroups and module entrypoints."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Final, Literal, Optional

from core.surface.sdk import (
    Arg,
    ErrorCode,
    ExitCodeProvider,
    HumanRenderable,
    Option,
    YscbError,
)
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import GateVerdict, PlanGateIssue

RELEASE_LOCK: Final[str] = "agents-workflow:release"
PlanState = Literal["ACTIVE", "PAUSED", "IDLE", "CLOSED"]


@dataclass(frozen=True, slots=True)
class DevCheckFinding:
    """Wire-compatible mirror of dev.sdk.CheckFinding (zero hard dependency on dev)."""

    rule_id: str
    category: str
    message: str
    line: int = 0
    file_path: str = ""
    severity: str = "FAIL"


@dataclass(frozen=True, slots=True)
class DevCheckValidatorInput:
    """Wire-compatible mirror of dev.sdk.CheckValidatorInput."""

    module_id: str
    source_root_uri: str
    contributes_targets: tuple[str, ...] = ()
    tasks_index: Optional[Mapping[str, JsonValue]] = None


@dataclass(frozen=True, slots=True)
class DevCheckValidatorOutput:
    """Wire-compatible mirror of dev.sdk.CheckValidatorOutput."""

    findings: tuple[DevCheckFinding, ...] = ()


@dataclass(frozen=True, slots=True)
class ReleaseReport(HumanRenderable, ExitCodeProvider):
    """Structured report of a 3-tier materialization pass."""

    ok: bool
    dry_run: bool
    active_targets: tuple[str, ...]
    written: tuple[str, ...]
    unchanged: tuple[str, ...]
    removed: tuple[str, ...]
    soft_unmerged: tuple[str, ...]
    warnings: tuple[str, ...]
    errors: tuple[str, ...]

    def exit_code(self) -> int:
        return 0 if self.ok else 1

    def render_text(self) -> str:
        prefix = "[Dry-Run] " if self.dry_run else ""
        if not self.ok:
            lines = [f"{prefix}Release blocked ({len(self.errors)} error(s)):"]
            lines.extend(f"  - [ERROR] {e}" for e in self.errors)
            return "\n".join(lines)
        lines = [
            f"{prefix}Release completed (targets={', '.join(self.active_targets) or '(none)'}): "
            f"written={len(self.written)}, unchanged={len(self.unchanged)}, "
            f"removed={len(self.removed)}, unmerged={len(self.soft_unmerged)}, warnings={len(self.warnings)}"
        ]
        for w in self.warnings:
            lines.append(f"  - [WARN] {w}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class CompileCliInput:
    """CLI input for `yscb aw compile`."""

    target: Annotated[Optional[str], Option(summary="Compile only for a single target ID")] = None


@dataclass(frozen=True, slots=True)
class CompileCliOutput(HumanRenderable, ExitCodeProvider):
    """CLI output for `yscb aw compile`."""

    ok: bool
    active_targets: tuple[str, ...]
    artifact_count: int
    live_skill_count: int
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    def exit_code(self) -> int:
        return 0 if self.ok else 1

    def render_text(self) -> str:
        header = (
            f"[PASS] Compile dry-run OK (targets={', '.join(self.active_targets) or '(none)'}, "
            f"artifacts={self.artifact_count}, skills={self.live_skill_count}, warnings={len(self.warnings)})"
            if self.ok
            else f"[FAIL] Compile dry-run failed ({len(self.errors)} error(s), {len(self.warnings)} warning(s))"
        )
        lines = [header]
        for err in self.errors:
            lines.append(f"  - [ERROR] {err}")
        for warn in self.warnings:
            lines.append(f"  - [WARN] {warn}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ReleaseCliInput:
    """CLI input for `yscb aw release`."""

    force: Annotated[bool, Option(short="f", summary="Force rewrite all artifacts ignoring manifest hashes")] = False
    dry_run: Annotated[bool, Option(summary="Preview changes without modifying disk")] = False


@dataclass(frozen=True, slots=True)
class TargetMutateInput:
    """CLI input for `yscb aw target add|remove|set`."""

    targets: Annotated[tuple[str, ...], Arg(name="target", summary="Target host ID(s)")]
    project: Annotated[bool, Option(summary="Write to shared config.project.json instead of local override")] = False


@dataclass(frozen=True, slots=True)
class TargetListOutput(HumanRenderable):
    """CLI output for `yscb aw target list`."""

    active_targets: tuple[str, ...]
    registered_targets: tuple[str, ...]
    orphan_targets: tuple[str, ...] = ()
    target_descriptions: Mapping[str, str] = field(default_factory=dict)

    def render_text(self) -> str:
        lines = ["Active targets: " + (", ".join(self.active_targets) or "(none)"), "Registered targets:"]
        active_set = set(self.active_targets)
        for tid in self.registered_targets:
            mark = "*" if tid in active_set else " "
            desc = self.target_descriptions.get(tid, "")
            suffix = f" — {desc}" if desc else ""
            lines.append(f"  {mark} {tid}{suffix}")
        for tid in self.orphan_targets:
            lines.append(f"  * {tid} [ORPHAN]")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class AwListInput:
    """CLI input for `yscb aw list [category]`."""

    category: Annotated[
        Optional[str],
        Arg(name="category", summary="Optional category: skills|standards|templates|slots|macros|targets"),
    ] = None


@dataclass(frozen=True, slots=True)
class AwListOutput(HumanRenderable):
    """CLI output for `yscb aw list`."""

    category: str
    items: tuple[str, ...]
    data: Mapping[str, JsonValue]

    def render_text(self) -> str:
        lines = [f"agents-workflow {self.category} ({len(self.items)}):"]
        for it in self.items:
            lines.append(f"  - {it}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class RoadmapListOutput(HumanRenderable):
    """Output for `yscb aw roadmap list`."""

    items: tuple[str, ...]

    def render_text(self) -> str:
        if not self.items:
            return "Roadmap is empty."
        return "Roadmap proposals:\n" + "\n".join(f"  - {it}" for it in self.items)


@dataclass(frozen=True, slots=True)
class RoadmapPromoteInput:
    """Input for `yscb aw roadmap promote <topic> [--slug <slug>] [--plan <selector>]`."""

    topic: Annotated[str, Arg(name="topic", summary="Roadmap topic filename, stem, or unique substring")]
    slug: Annotated[Optional[str], Option(summary="Optional override slug for the promoted plan")] = None
    plan: Annotated[
        Optional[str],
        Option(short="p", summary="Attach roadmap proposal into an existing plan instead of creating a new one"),
    ] = None
    steps: Annotated[tuple[str, ...], Option(short="s", summary="Optional initial workflow steps (default aw.discuss)")] = ()
    no_active: Annotated[bool, Option(summary="Do not set the newly created plan as local active focus")] = False
    model: Annotated[Optional[str], Option(summary="Model name for audit log")] = None


@dataclass(frozen=True, slots=True)
class RoadmapPromoteOutput(HumanRenderable):
    """Output for `yscb aw roadmap promote`."""

    source_file: str
    plan_rel: str
    moved_to: str

    def render_text(self) -> str:
        return f"Promoted roadmap '{self.source_file}' -> plan '{self.plan_rel}' ({self.moved_to})."


@dataclass(frozen=True, slots=True)
class TodoAddInput:
    """Input for `yscb aw todo add <text>`."""

    text: Annotated[str, Arg(name="text", summary="Concise description of the TODO item")]
    tag: Annotated[Optional[str], Option(summary="Optional short category tag")] = None


@dataclass(frozen=True, slots=True)
class TodoAddOutput(HumanRenderable):
    """Output for `yscb aw todo add`."""

    todo_id: str
    file_uri: str

    def render_text(self) -> str:
        return f"Appended {self.todo_id} to {self.file_uri}."


@dataclass(frozen=True, slots=True)
class TodoListInput:
    """Input for `yscb aw todo list`."""

    all_items: Annotated[bool, Option(short="a", summary="Include already completed [x] TODO items")] = False
    tag: Annotated[Optional[str], Option(summary="Filter TODO items by [tag] (case-insensitive)")] = None


@dataclass(frozen=True, slots=True)
class TodoListOutput(HumanRenderable):
    """Output for `yscb aw todo list`."""

    items: tuple[str, ...]

    def render_text(self) -> str:
        if not self.items:
            return "No matching TODO items."
        return "TODO items:\n" + "\n".join(f"  - {it}" for it in self.items)


@dataclass(frozen=True, slots=True)
class TodoPromoteInput:
    """Input for `yscb aw todo promote <ids...> [--slug <slug>]`."""

    todo_ids: Annotated[tuple[str, ...], Arg(name="todo_id", summary="One or more TODO-XX identifiers")]
    slug: Annotated[Optional[str], Option(summary="Create a new plan with this slug; omit to append to active plan")] = None
    plan: Annotated[Optional[str], Option(short="p", summary="Target plan selector when omitting --slug")] = None
    no_active: Annotated[bool, Option(summary="Do not set the newly created plan as local active focus")] = False
    model: Annotated[Optional[str], Option(summary="Model name for audit log")] = None


@dataclass(frozen=True, slots=True)
class TodoPromoteOutput(HumanRenderable):
    """Output for `yscb aw todo promote`."""

    plan_rel: str
    created_new: bool
    added_steps: tuple[str, ...]

    def render_text(self) -> str:
        verb = "Created plan" if self.created_new else "Appended to plan"
        return f"{verb} '{self.plan_rel}' with steps: {', '.join(self.added_steps)}."


@dataclass(frozen=True, slots=True)
class QueueAddInput:
    """Input for `yscb aw queue add <entry>` (always appends to tail)."""

    entry: Annotated[str, Arg(name="entry", summary="Task description or plan reference")]


@dataclass(frozen=True, slots=True)
class QueueItemInput:
    """Input for `yscb aw queue insert <entry> [--index N]`."""

    entry: Annotated[str, Arg(name="entry", summary="Task description or plan reference")]
    index: Annotated[Optional[int], Option(summary="1-based position for insert (defaults to 1)")] = None


@dataclass(frozen=True, slots=True)
class QueueRemoveInput:
    """Input for `yscb aw queue remove <index>`."""

    index: Annotated[int, Arg(name="index", summary="1-based index of the item to remove")]


@dataclass(frozen=True, slots=True)
class QueueStateOutput(HumanRenderable):
    """Output for all `yscb aw queue` operations."""

    action: str
    popped: Optional[str]
    items: tuple[str, ...]

    def render_text(self) -> str:
        lines: list[str] = []
        if self.popped is not None:
            lines.append(f"Popped: {self.popped}")
        if not self.items:
            lines.append("Queue is empty (no QUEUE.md file on disk).")
        else:
            lines.append(f"Queue ({len(self.items)} item(s)):")
            for idx, it in enumerate(self.items, start=1):
                lines.append(f"  {idx}. {it}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PlanNewInput:
    """CLI input for `yscb aw plan new`."""

    slug: Annotated[str, Arg(name="slug", summary="Plan slug name")]
    steps: Annotated[tuple[str, ...], Option(short="s", summary="Initial step/workflow refs")] = ()
    parent: Annotated[Optional[str], Option(summary="Parent top-level plan selector for sub_XX")] = None
    no_active: Annotated[bool, Option(summary="Do not set the newly created plan as local active focus")] = False
    model: Annotated[Optional[str], Option(summary="Model name recorded in plan.md changelog")] = None
    auto: Annotated[bool, Option(summary="Pass explicit /auto mode context to step guidance and downstream hooks")] = False


@dataclass(frozen=True, slots=True)
class PlanSelectorInput:
    """CLI input targeting a single plan via optional positional selector or -p override."""

    selector: Annotated[Optional[str], Arg(name="plan", summary="Optional plan selector (defaults to local active_plan)")] = None
    plan: Annotated[Optional[str], Option(short="p", summary="Plan selector override (alias for positional plan)")] = None
    model: Annotated[Optional[str], Option(summary="Model name recorded in plan.md changelog")] = None
    auto: Annotated[bool, Option(summary="Pass explicit /auto mode context to step guidance and downstream hooks")] = False

    def effective_selector(self) -> Optional[str]:
        """Resolve positional selector and -p/--plan override consistently."""
        pos = (self.selector or "").strip() or None
        opt = (self.plan or "").strip() or None
        if pos is not None and opt is not None and pos != opt:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Conflicting plan selectors: positional '{pos}' vs --plan '{opt}'.",
            )
        return opt or pos


@dataclass(frozen=True, slots=True)
class PlanSetActiveInput:
    """CLI input for `yscb aw plan set-active <plan|none>`."""

    selector: Annotated[str, Arg(name="plan", summary="Plan selector or 'none' to clear focus")]


@dataclass(frozen=True, slots=True)
class PlanMutateStepsInput:
    """CLI input for `yscb aw plan add|insert`."""

    nodes: Annotated[tuple[str, ...], Arg(name="node", summary="Action or composite node reference(s)")]
    plan: Annotated[Optional[str], Option(short="p", summary="Plan selector override")] = None
    model: Annotated[Optional[str], Option(summary="Model name recorded in changelog audit log")] = None
    auto: Annotated[bool, Option(summary="Pass explicit /auto mode context to step guidance and downstream hooks")] = False


@dataclass(frozen=True, slots=True)
class PlanOverrideInput:
    """CLI input for `yscb aw plan override --skip|--truncate -m <reason>`."""

    message: Annotated[str, Option(short="m", summary="Mandatory audit justification for override")]
    skip: Annotated[bool, Option(summary="Mark frontier (or --step) as skipped [-] without executing gates")] = False
    truncate: Annotated[bool, Option(summary="Truncate frontier and all trailing pending steps")] = False
    step: Annotated[Optional[str], Option(summary="Specific instance_id to skip (only with --skip)")] = None
    plan: Annotated[Optional[str], Option(short="p", summary="Plan selector override")] = None
    model: Annotated[Optional[str], Option(summary="Model name recorded in changelog audit log")] = None


@dataclass(frozen=True, slots=True)
class PlanArchiveInput:
    """CLI input for `yscb aw plan archive [selector]`."""

    selector: Annotated[Optional[str], Arg(name="plan", summary="Top-level plan selector (defaults to active_plan)")] = None
    model: Annotated[Optional[str], Option(summary="Model name recorded in changelog audit log")] = None


@dataclass(frozen=True, slots=True)
class PlanSearchInput:
    """CLI input for `yscb aw plan search <query>`."""

    query: Annotated[str, Arg(name="query", summary="Case-insensitive keyword to search plans and archives")]
    include_archived: Annotated[bool, Option(summary="Include archived plans in search results")] = True
    dr_only: Annotated[
        bool,
        Option(long_name="dr", summary="Filter matches to DR-XX / 決策 decision lines only"),
    ] = False
    limit: Annotated[int, Option(summary="Maximum number of match results to return")] = 50
    plan_filter: Annotated[
        Optional[str],
        Option(long_name="plan", summary="Optional case-insensitive substring filter on plan directory path"),
    ] = None


@dataclass(frozen=True, slots=True)
class WorkflowShowInput:
    """CLI input for `yscb aw workflow show <id>`."""

    node_ref: Annotated[str, Arg(name="node", summary="Action or composite reference (supports @{param})")]


@dataclass(frozen=True, slots=True)
class PlanStatusOutput(HumanRenderable):
    """Output for `yscb aw plan status`."""

    active_plan: Optional[str]
    rows: tuple[str, ...]
    warning: Optional[str] = None
    recent_closed: Optional[str] = None

    def render_text(self) -> str:
        lines = [f"Active plan: {self.active_plan or 'none'}"]
        if self.warning:
            lines.append(f"  [WARN] {self.warning}")
        if not self.rows:
            lines.append("  (no active plans)")
        else:
            lines.extend(f"  {r}" for r in self.rows)
        if self.recent_closed:
            lines.append(f"  Recent closed: {self.recent_closed}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PlanCurrentOutput(HumanRenderable):
    """Output for `yscb aw plan current`."""

    active_plan: str

    def render_text(self) -> str:
        return self.active_plan


@dataclass(frozen=True, slots=True)
class PlanMutationOutput(HumanRenderable):
    """Output for `plan new`, `plan add`, `plan insert`, `plan override`, `plan set-active`."""

    plan_rel: str
    active_step: Optional[str]
    added_or_changed: tuple[str, ...]
    message: str
    frontier_outputs: tuple[str, ...] = ()
    frontier_guides: tuple[str, ...] = ()
    frontier_skills: tuple[str, ...] = ()

    def render_text(self) -> str:
        lines = [self.message]
        if self.active_step:
            lines.append(f"  Frontier: {self.active_step}")
        if self.added_or_changed:
            lines.append("  Steps: " + ", ".join(self.added_or_changed))
        for out_item in self.frontier_outputs:
            lines.append(f"  Output: {out_item}")
        if self.frontier_guides:
            lines.append("  Guide: " + ", ".join(self.frontier_guides))
        if self.frontier_skills:
            lines.append("  Skills: " + ", ".join(self.frontier_skills))
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PlanCheckOutput(HumanRenderable, ExitCodeProvider):
    """Output for `yscb aw plan check|verify` with deterministic exit code."""

    plan_rel: str
    verdict: GateVerdict
    paused: bool
    completed: bool
    passed_steps: tuple[str, ...]
    frontier_step: Optional[str]
    issues: tuple[PlanGateIssue, ...]
    message: str
    frontier_outputs: tuple[str, ...] = ()
    frontier_guides: tuple[str, ...] = ()
    frontier_skills: tuple[str, ...] = ()
    status_label: Optional[str] = None
    plan_state: PlanState = "ACTIVE"
    passed_notes: tuple[str, ...] = ()

    def exit_code(self) -> int:
        if self.verdict == "FAIL":
            return 1
        if self.verdict == "NOT_STARTED":
            return 0 if self.passed_steps else 1
        return 0

    def render_text(self) -> str:
        clean_label = self.status_label.strip() if isinstance(self.status_label, str) and self.status_label.strip() else None
        if self.verdict == "NOT_STARTED" and self.passed_steps:
            badge = "ADVANCE"
        elif self.verdict == "IN_PROGRESS" and clean_label:
            badge = clean_label
        else:
            badge = self.verdict
        lines = [f"[{badge}] {self.plan_rel}: {self.message}"]
        if self.passed_steps:
            lines.append("  Passed: " + ", ".join(self.passed_steps))
        for note in self.passed_notes:
            lines.append(f"  Note: {note}")
        if self.frontier_step:
            tag = " (Paused - run 'yscb aw plan resume')" if self.paused else ""
            lines.append(f"  Frontier: {self.frontier_step}{tag}")
        for out_item in self.frontier_outputs:
            lines.append(f"  Output: {out_item}")
        if self.frontier_guides:
            lines.append("  Guide: " + ", ".join(self.frontier_guides))
        if self.frontier_skills:
            lines.append("  Skills: " + ", ".join(self.frontier_skills))
        for iss in self.issues:
            loc = f"{iss.file}:{iss.line}" if iss.line else iss.file
            lines.append(f"  - [{iss.severity}] ({loc}) [{iss.category}] {iss.message}")
            if iss.fix_hint:
                lines.append(f"      Fix: {iss.fix_hint}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PlanResumeOutput(HumanRenderable):
    """Output for `yscb aw plan resume`."""

    plan_rel: str
    consumed_step: Optional[str]
    frontier_step: Optional[str]
    output_text: str

    def render_text(self) -> str:
        header = (
            f"Resumed '{self.plan_rel}' (consumed '{self.consumed_step}', next frontier: {self.frontier_step or 'COMPLETED'}):"
            if self.consumed_step
            else f"Recovery capsule for '{self.plan_rel}' (frontier: {self.frontier_step or 'COMPLETED'}):"
        )
        return f"{header}\n{self.output_text}".rstrip()


@dataclass(frozen=True, slots=True)
class PlanArchiveOutput(HumanRenderable):
    """Output for `yscb aw plan archive`."""

    plan_rel: str
    archived_uri: str
    cleared_active: bool

    def render_text(self) -> str:
        tail = " (cleared active focus)" if self.cleared_active else ""
        return f"Archived '{self.plan_rel}' -> '{self.archived_uri}'{tail}."


@dataclass(frozen=True, slots=True)
class PlanSearchOutput(HumanRenderable):
    """Output for `yscb aw plan search`."""

    query: str
    matches: tuple[str, ...]

    def render_text(self) -> str:
        if not self.matches:
            return f"No plans matched '{self.query}'."
        return f"Matches for '{self.query}' ({len(self.matches)}):\n" + "\n".join(f"  - {m}" for m in self.matches)


@dataclass(frozen=True, slots=True)
class WorkflowInspectOutput(HumanRenderable):
    """Output for `yscb aw workflow list|show`."""

    title: str
    lines: tuple[str, ...]

    def render_text(self) -> str:
        return "\n".join((self.title, *(f"  {ln}" for ln in self.lines)))
