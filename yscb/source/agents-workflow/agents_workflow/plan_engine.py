"""Plan lifecycle engine: Axiom-0 DAG state machine, anti-tamper check, override, resume, archive, and search."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Annotated, Final, Literal, Optional

from core.surface.sdk import (
    Arg,
    ErrorCode,
    ExitCodeProvider,
    HumanRenderable,
    Option,
    SemanticUri,
    TaskContext,
    TaskRef,
    YscbError,
)
from core.surface.sdk.advanced import TaskId
from yscb.agents_workflow.sdk import (
    AW_PLAN_ARCHIVED_EVENT,
    AW_PLAN_COMPLETED_EVENT,
    AW_STEP_PASSED_EVENT,
    AwConfig,
    AwPlanArchivedPayload,
    AwPlanCompletedPayload,
    AwStepPassedPayload,
    GateVerdict,
    LedgerStepSnapshot,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    PlanPrepareRequest,
    PlanPrepareResult,
    PlanResumeRequest,
    PlanResumeResult,
    StepSpec,
    WireSpec,
    WorkflowSpec,
)

from .builtins_plan_hooks import (
    run_check_batch_plan,
    run_check_batch_review,
    run_check_close,
    run_check_discuss,
    run_check_handoff,
    run_check_outputs,
    run_check_research_analyze,
    run_check_research_conclude,
    run_check_research_frame,
    run_check_revision,
    run_check_sub_plan,
    run_check_todo,
    run_prepare_batch_plan,
    run_prepare_close,
    run_prepare_discuss,
    run_prepare_handoff,
    run_prepare_research,
    run_prepare_revision,
    run_prepare_sub_plan,
    run_prepare_todo,
    run_resume_handoff,
    run_scaffold_outputs,
)
from .affix import resolve_effective_skill_names
from .ast_adapter import begin_region_cache_scope
from .compiler import _load_packaging_state
from .markdown_verifier import _display_uri_rel_to_project
from .plan_ledger import (
    PLAN_LEDGER_FILENAME,
    AuditLogEntry,
    ParsedPlanLedger,
    PlanState,
    classify_plan_state,
    list_active_plan_dirs,
    normalize_single_frontier,
    parse_plan_ledger,
    read_active_plan_rel,
    render_plan_ledger,
    resolve_plan_selector,
    utc_now_label,
    utc_now_slug_prefix,
    write_active_plan_rel,
)
from .workflow_dag import FlattenedStepRef, flatten_workflow_node, format_step_instance_id, split_step_ref

_VERDICT_SEVERITY: Final[dict[GateVerdict, int]] = {
    "PASS": 0,
    "IN_PROGRESS": 1,
    "NOT_STARTED": 2,
    "FAIL": 3,
}
_SUB_DIR_RE: Final[re.Pattern[str]] = re.compile(r"^sub_(\d{2})_")
_SLUG_CLEAN_RE: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9_-]+")
_DR_ID_RE: Final[re.Pattern[str]] = re.compile(r"\bDR-\d+\b")
_DR_SEARCH_RE: Final[re.Pattern[str]] = re.compile(r"(?:\bDR-\d+\b|決策)", re.IGNORECASE)
_CHECKBOX_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$")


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


def _resolve_model_label(ctx: TaskContext, explicit: Optional[str]) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    env_model = ctx.caller_env.get("YSCB_MODEL", "").strip()
    if env_model:
        return env_model
    return "Unknown"


def _on_resume_step_ids(steps: Mapping[str, StepSpec]) -> frozenset[str]:
    return frozenset(sid for sid, sp in steps.items() if sp.on_resume is not None)


def _load_workflow_registries(
    ctx: TaskContext,
) -> tuple[dict[str, StepSpec], dict[str, WorkflowSpec], tuple[WireSpec, ...]]:
    agg = ctx.load_contributes()
    steps = dict(agg.decode_point("steps", dict[str, StepSpec])) if agg.has_point("steps") else {}
    workflows = dict(agg.decode_point("workflows", dict[str, WorkflowSpec])) if agg.has_point("workflows") else {}
    wires = tuple(agg.decode_point("wires", tuple[WireSpec, ...])) if agg.has_point("wires") else ()
    return (steps, workflows, wires)


def _invoke_prepare(ctx: TaskContext, task_id: TaskId, req: PlanPrepareRequest) -> PlanPrepareResult:
    tid = task_id.value
    if tid == "agents-workflow.scaffold_outputs":
        return run_scaffold_outputs(ctx, req)
    if tid == "agents-workflow.prepare_discuss":
        return run_prepare_discuss(ctx, req)
    if tid == "agents-workflow.prepare_revision":
        return run_prepare_revision(ctx, req)
    if tid == "agents-workflow.prepare_handoff":
        return run_prepare_handoff(ctx, req)
    if tid == "agents-workflow.prepare_todo":
        return run_prepare_todo(ctx, req)
    if tid == "agents-workflow.prepare_sub_plan":
        return run_prepare_sub_plan(ctx, req)
    if tid == "agents-workflow.prepare_close":
        return run_prepare_close(ctx, req)
    if tid == "agents-workflow.prepare_research":
        return run_prepare_research(ctx, req)
    if tid == "agents-workflow.prepare_batch_plan":
        return run_prepare_batch_plan(ctx, req)
    ref = TaskRef(task_id=task_id, input_type=PlanPrepareRequest, output_type=PlanPrepareResult)
    out = ctx.call(ref, req)
    if not out.ok or out.value is None:
        msg = out.error.message if out.error is not None else f"Prepare hook '{tid}' failed."
        raise YscbError(ErrorCode.BUSINESS_FAILURE, msg)
    return out.value


def _invoke_gate(ctx: TaskContext, task_id: TaskId, req: PlanGateRequest) -> PlanGateResult:
    tid = task_id.value
    if tid == "agents-workflow.check_outputs":
        return run_check_outputs(ctx, req)
    if tid == "agents-workflow.check_discuss":
        return run_check_discuss(ctx, req)
    if tid == "agents-workflow.check_revision":
        return run_check_revision(ctx, req)
    if tid == "agents-workflow.check_handoff":
        return run_check_handoff(ctx, req)
    if tid == "agents-workflow.check_todo":
        return run_check_todo(ctx, req)
    if tid == "agents-workflow.check_sub_plan":
        return run_check_sub_plan(ctx, req)
    if tid == "agents-workflow.check_close":
        return run_check_close(ctx, req)
    if tid == "agents-workflow.check_research_frame":
        return run_check_research_frame(ctx, req)
    if tid == "agents-workflow.check_research_analyze":
        return run_check_research_analyze(ctx, req)
    if tid == "agents-workflow.check_research_conclude":
        return run_check_research_conclude(ctx, req)
    if tid == "agents-workflow.check_batch_plan":
        return run_check_batch_plan(ctx, req)
    if tid == "agents-workflow.check_batch_review":
        return run_check_batch_review(ctx, req)
    ref = TaskRef(task_id=task_id, input_type=PlanGateRequest, output_type=PlanGateResult)
    out = ctx.call(ref, req)
    if not out.ok or out.value is None:
        msg = out.error.message if out.error is not None else f"Gate hook '{tid}' failed."
        return PlanGateResult(
            status="FAIL",
            issues=(PlanGateIssue(PLAN_LEDGER_FILENAME, "GATE_ERROR", msg, f"Inspect gate task '{tid}'."),),
        )
    return out.value


def _invoke_on_resume(ctx: TaskContext, task_id: TaskId, req: PlanResumeRequest) -> PlanResumeResult:
    tid = task_id.value
    if tid == "agents-workflow.resume_handoff":
        return run_resume_handoff(ctx, req)
    ref = TaskRef(task_id=task_id, input_type=PlanResumeRequest, output_type=PlanResumeResult)
    out = ctx.call(ref, req)
    if not out.ok or out.value is None:
        msg = out.error.message if out.error is not None else f"on_resume hook '{tid}' failed."
        raise YscbError(ErrorCode.BUSINESS_FAILURE, msg)
    return out.value


def _evaluate_step_gates(
    ctx: TaskContext,
    plan_dir: SemanticUri,
    step: LedgerStepSnapshot,
    spec: StepSpec,
    ledger_steps: tuple[LedgerStepSnapshot, ...],
    *,
    prior_state: Optional[Literal["pending", "active", "passed"]] = None,
    auto: bool = False,
) -> tuple[GateVerdict, Optional[str], tuple[str, ...], tuple[PlanGateIssue, ...], Optional[str]]:
    if not spec.gates:
        return ("PASS", step.summary or spec.title or None, step.files, (), None)
    eff_prior: Literal["pending", "active", "passed"] = (
        prior_state
        if prior_state is not None
        else (step.state if step.state in ("pending", "active", "passed") else "active")
    )
    eff_outputs = spec.auto_outputs if (auto and spec.auto_outputs) else spec.outputs
    req = PlanGateRequest(
        plan_dir=plan_dir,
        instance_id=step.instance_id,
        step_id=step.step_id,
        param=step.param,
        outputs=eff_outputs,
        ledger_steps=ledger_steps,
        instance_key=step.instance_key,
        prior_state=eff_prior,
        auto=auto,
    )
    worst: GateVerdict = "PASS"
    summary: Optional[str] = step.summary or None
    files: list[str] = list(step.files)
    issues: list[PlanGateIssue] = []
    in_progress_labels: list[str] = []
    has_unlabeled_in_progress = False
    for gate_tid in spec.gates:
        res = _invoke_gate(ctx, gate_tid, req)
        if _VERDICT_SEVERITY[res.status] > _VERDICT_SEVERITY[worst]:
            worst = res.status
        if res.status == "IN_PROGRESS":
            lbl = res.status_label.strip() if isinstance(res.status_label, str) and res.status_label.strip() else None
            if lbl is None:
                has_unlabeled_in_progress = True
            else:
                in_progress_labels.append(lbl)
        if res.summary:
            summary = res.summary
        for fn in res.files:
            if fn not in files:
                files.append(fn)
        issues.extend(res.issues)
    eff_label = (
        in_progress_labels[0]
        if (worst == "IN_PROGRESS" and not has_unlabeled_in_progress and in_progress_labels)
        else None
    )
    return (worst, summary, tuple(files), tuple(issues), eff_label)


def _prepare_steps_for_plan(
    ctx: TaskContext,
    plan_dir: SemanticUri,
    node_refs: Sequence[str],
    existing_steps: Sequence[LedgerStepSnapshot],
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
    wires: Sequence[WireSpec] = (),
    *,
    parent_plan: Optional[str] = None,
    auto: bool = False,
) -> list[LedgerStepSnapshot]:
    flattened: list[FlattenedStepRef] = []
    for raw_ref in node_refs:
        base_id, top_param = split_step_ref(raw_ref)
        if base_id in workflows:
            wf_spec = workflows[base_id]
            if wf_spec.param == "required" and not (top_param and top_param.strip()):
                hint = wf_spec.param_hint or "param"
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Workflow '{base_id}' requires '@<{hint}>' parameter.",
                    remediation=f"Pass '{base_id}@<{hint}>'.",
                )
        elif base_id in steps:
            st_spec = steps[base_id]
            if st_spec.param == "required" and not (top_param and top_param.strip()):
                hint = st_spec.param_hint or "param"
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Step '{base_id}' requires '@<{hint}>' parameter.",
                    remediation=f"Pass '{base_id}@<{hint}>'.",
                )
        flattened.extend(flatten_workflow_node(raw_ref, steps, workflows, wires))

    seen_ids = {s.instance_id for s in existing_steps}
    running_ledger = list(existing_steps)
    created: list[LedgerStepSnapshot] = []
    for fstep in flattened:
        resolved_param = fstep.raw_param
        instance_key: Optional[str] = None
        summary = fstep.spec.title
        files: tuple[str, ...] = ()
        if fstep.spec.prepare is not None:
            eff_outputs = fstep.spec.auto_outputs if (auto and fstep.spec.auto_outputs) else fstep.spec.outputs
            p_req = PlanPrepareRequest(
                plan_dir=plan_dir,
                step_id=fstep.step_id,
                raw_param=fstep.raw_param,
                outputs=eff_outputs,
                ledger_steps=tuple(running_ledger),
                parent_plan=parent_plan,
                auto=auto,
            )
            p_res = _invoke_prepare(ctx, fstep.spec.prepare, p_req)
            if p_res.issues:
                msgs = "; ".join(i.message for i in p_res.issues)
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Prepare failed for '{fstep.step_id}': {msgs}")
            if fstep.param_locked and p_res.resolved_param is not None and p_res.resolved_param != fstep.raw_param:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Broadcast-locked param '{fstep.raw_param}' for '{fstep.step_id}' cannot be mutated by prepare to '{p_res.resolved_param}'.",
                )
            if p_res.resolved_param is not None:
                resolved_param = p_res.resolved_param
            elif p_res.instance_key is not None and not fstep.param_locked:
                resolved_param = None
            instance_key = p_res.instance_key
            if p_res.summary:
                summary = p_res.summary
            files = p_res.files
        inst_id = format_step_instance_id(fstep.step_id, resolved_param, instance_key)
        if inst_id in seen_ids:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Duplicate step instance '{inst_id}' already exists in plan ledger.",
                remediation="Use a distinct @<param> suffix or remove/archive the existing step.",
            )
        seen_ids.add(inst_id)
        snap = LedgerStepSnapshot(
            instance_id=inst_id,
            step_id=fstep.step_id,
            param=resolved_param,
            instance_key=instance_key,
            state="pending",
            summary=summary,
            files=files,
        )
        running_ledger.append(snap)
        created.append(snap)
    return created


def _active_frontier_index(steps: Sequence[LedgerStepSnapshot]) -> Optional[int]:
    for idx, st in enumerate(steps):
        if st.state == "active":
            return idx
    return None


def _prepend_audit(ledger: ParsedPlanLedger, action: str, model: str, summary: str) -> ParsedPlanLedger:
    entry = AuditLogEntry(timestamp=utc_now_label(), action=action, model=model, summary=summary)
    return ParsedPlanLedger(
        plan_name=ledger.plan_name,
        created_at=ledger.created_at,
        parent_plan=ledger.parent_plan,
        steps=ledger.steps,
        audit_log=(entry, *ledger.audit_log),
    )


def _read_plan_ledger(ctx: TaskContext, plan_dir: SemanticUri, fallback_name: str) -> ParsedPlanLedger:
    cl_u = plan_dir.join(PLAN_LEDGER_FILENAME)
    if not ctx.vfs.exists(cl_u):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Missing plan ledger '{cl_u}'.")
    return parse_plan_ledger(ctx.vfs.read_text(cl_u), fallback_name=fallback_name)


def _write_plan_ledger(ctx: TaskContext, plan_dir: SemanticUri, ledger: ParsedPlanLedger) -> None:
    ctx.vfs.write_text(plan_dir.join(PLAN_LEDGER_FILENAME), render_plan_ledger(ledger))


def _ensure_frontier_scaffolded(
    ctx: TaskContext,
    plan_u: SemanticUri,
    plan_rel: str,
    steps: Sequence[LedgerStepSnapshot],
    model_lbl: str,
) -> tuple[LedgerStepSnapshot, ...]:
    """JIT-scaffold child sub_{key}_{slug}/plan.md when active frontier lands on aw.sub-plan."""
    f_idx = _active_frontier_index(steps)
    if f_idx is None:
        return tuple(steps)
    st = steps[f_idx]
    if st.step_id != "aw.sub-plan" or not st.param or not st.instance_key:
        return tuple(steps)
    sub_dir_name = f"sub_{st.instance_key}_{st.param}"
    sub_rel_plan = f"{sub_dir_name}/{PLAN_LEDGER_FILENAME}"
    sub_dir_u = plan_u.join(sub_dir_name)
    sub_plan_u = sub_dir_u.join(PLAN_LEDGER_FILENAME)
    if not ctx.vfs.exists(sub_plan_u):
        ctx.vfs.mkdir(sub_dir_u, parents=True)
        child_rel = f"{plan_rel}/{sub_dir_name}"
        child_ledger = ParsedPlanLedger(
            plan_name=child_rel,
            created_at=utc_now_label(),
            parent_plan=plan_rel,
            steps=(),
            audit_log=(AuditLogEntry(utc_now_label(), "PLAN_NEW", model_lbl, "由父計畫前沿 JIT 初始化子計畫帳本"),),
        )
        _write_plan_ledger(ctx, sub_dir_u, child_ledger)
    if sub_rel_plan in st.files:
        return tuple(steps)
    updated = list(steps)
    updated[f_idx] = LedgerStepSnapshot(
        st.instance_id, st.step_id, st.param, st.instance_key, st.state, st.summary, (sub_rel_plan,)
    )
    return tuple(updated)


def _classify_ledger_status(
    steps: Sequence[LedgerStepSnapshot],
    step_specs: Mapping[str, StepSpec],
    on_resume_steps: frozenset[str],
) -> tuple[PlanState, str, int, int]:
    norm = normalize_single_frontier(steps, on_resume_steps=on_resume_steps)
    total = len(norm)
    done = sum(1 for s in norm if s.state in ("passed", "skipped"))
    f_idx = _active_frontier_index(norm)
    paused = False
    f_id = ""
    if f_idx is not None:
        f_id = norm[f_idx].instance_id
        f_spec = step_specs.get(norm[f_idx].step_id)
        paused = f_spec is not None and f_spec.on_resume is not None
    return (classify_plan_state(norm, paused=paused), f_id, done, total)


def _format_plan_status_bracket(
    steps: Sequence[LedgerStepSnapshot],
    step_specs: Mapping[str, StepSpec],
    on_resume_steps: frozenset[str],
    *,
    is_top_level: bool,
) -> str:
    p_state, f_id, done, total = _classify_ledger_status(steps, step_specs, on_resume_steps)
    if p_state == "CLOSED":
        suffix = " - ready to archive" if is_top_level else ""
        return f"[CLOSED: {done}/{total}{suffix}]"
    if p_state == "IDLE" or not f_id:
        return f"[IDLE: {done}/{total} - ready for plan add or aw.close]"
    if p_state == "PAUSED":
        return f"[PAUSED: {f_id} | {done}/{total}]"
    return f"[ACTIVE: {f_id} | {done}/{total}]"


def _resolve_closed_plan_summary_rel(
    ctx: TaskContext,
    top_u: SemanticUri,
    ld: ParsedPlanLedger,
    step_specs: Mapping[str, StepSpec],
) -> str:
    p07_u = top_u.join("P07_walkthrough.md")
    if ctx.vfs.exists(p07_u):
        return _display_uri_rel_to_project(ctx, p07_u)
    for st in reversed(ld.steps):
        if st.step_id == "aw.close":
            continue
        for fn in reversed(st.files):
            if fn.endswith(".md") and ctx.vfs.exists(top_u.join(fn)):
                return _display_uri_rel_to_project(ctx, top_u.join(fn))
        spec = step_specs.get(st.step_id)
        if spec is not None:
            for out_spec in reversed(spec.outputs):
                if "{" not in out_spec.path and out_spec.path.endswith(".md") and ctx.vfs.exists(top_u.join(out_spec.path)):
                    return _display_uri_rel_to_project(ctx, top_u.join(out_spec.path))
    return _display_uri_rel_to_project(ctx, top_u.join(PLAN_LEDGER_FILENAME))


def run_plan_status(ctx: TaskContext) -> PlanStatusOutput:
    """List all active top-level plans and sub_XX child plans with progress, paused state, and archive hints."""
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, _workflows, _wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    active_rel = read_active_plan_rel(ctx)
    rows: list[str] = []
    known_rels: set[str] = set()
    has_open_plan = False
    closed_top_plans: list[tuple[tuple[str, str, str], str, SemanticUri, ParsedPlanLedger]] = []
    for top_rel, top_u, subs in list_active_plan_dirs(ctx, aw_cfg):
        known_rels.add(top_rel)
        mark = "*" if active_rel == top_rel else " "
        ld = _read_plan_ledger(ctx, top_u, top_rel)
        top_state, _fid, _done, _tot = _classify_ledger_status(ld.steps, step_specs, on_resume_steps)
        if top_state != "CLOSED":
            has_open_plan = True
        else:
            last_ts = ld.audit_log[0].timestamp if ld.audit_log else ""
            closed_top_plans.append(((last_ts, ld.created_at, top_rel), top_rel, top_u, ld))
        bracket = _format_plan_status_bracket(ld.steps, step_specs, on_resume_steps, is_top_level=True)
        rows.append(f"{mark} {top_rel} {bracket}")
        for sub_rel, sub_u in subs:
            known_rels.add(sub_rel)
            s_mark = "*" if active_rel == sub_rel else " "
            s_ld = _read_plan_ledger(ctx, sub_u, sub_rel)
            sub_state, _sf, _sd, _st = _classify_ledger_status(s_ld.steps, step_specs, on_resume_steps)
            if sub_state != "CLOSED":
                has_open_plan = True
            s_bracket = _format_plan_status_bracket(s_ld.steps, step_specs, on_resume_steps, is_top_level=False)
            rows.append(f"  {s_mark} {sub_rel} {s_bracket}")
    warning: Optional[str] = None
    if active_rel is not None and active_rel not in known_rels:
        warning = (
            f"Active plan '{active_rel}' not found on disk (may have been deleted or archived). "
            "Run 'yscb aw plan set-active none' to clear."
        )
    recent_closed: Optional[str] = None
    if not has_open_plan and closed_top_plans:
        _sort_key, latest_rel, latest_u, latest_ld = max(closed_top_plans, key=lambda item: item[0])
        summary_rel = _resolve_closed_plan_summary_rel(ctx, latest_u, latest_ld, step_specs)
        recent_closed = f"{latest_rel} (summary: {summary_rel})"
    return PlanStatusOutput(
        active_plan=active_rel,
        rows=tuple(rows),
        warning=warning,
        recent_closed=recent_closed,
    )


def run_plan_current(ctx: TaskContext) -> PlanCurrentOutput:
    """Print local active_plan pointer or 'none' (always EXIT 0)."""
    return PlanCurrentOutput(active_plan=read_active_plan_rel(ctx) or "none")


def run_plan_set_active(ctx: TaskContext, req: PlanSetActiveInput) -> PlanMutationOutput:
    """Set or clear local active_plan.json pointer."""
    raw = req.selector.strip()
    if raw.lower() == "none":
        write_active_plan_rel(ctx, None)
        return PlanMutationOutput(plan_rel="none", active_step=None, added_or_changed=(), message="Cleared active plan focus.")
    aw_cfg = ctx.load_config(AwConfig)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, raw)
    write_active_plan_rel(ctx, rel)
    ld = _read_plan_ledger(ctx, plan_u, rel)
    norm_steps = normalize_single_frontier(ld.steps)
    f_idx = _active_frontier_index(norm_steps)
    return PlanMutationOutput(
        plan_rel=rel,
        active_step=norm_steps[f_idx].instance_id if f_idx is not None else None,
        added_or_changed=(),
        message=f"Active plan set to '{rel}'.",
    )


def _sync_parent_for_new_sub_plan(
    ctx: TaskContext,
    p_uri: SemanticUri,
    p_rel: str,
    clean_slug: str,
    on_resume_steps: frozenset[str],
    model_lbl: str,
) -> tuple[str, ParsedPlanLedger]:
    """Allocate/reuse sub_NN_<slug> and return (dir_name, updated_parent_ledger) for bidirectional sync."""
    p_ld = _read_plan_ledger(ctx, p_uri, p_rel)
    p_steps = list(p_ld.steps)
    match_idx = next(
        (i for i, st in enumerate(p_steps) if st.step_id == "aw.sub-plan" and st.param == clean_slug and st.instance_key),
        None,
    )
    if match_idx is not None:
        st = p_steps[match_idx]
        if not st.instance_key:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Sub-plan step '{st.instance_id}' is missing instance key.")
        dir_name = f"sub_{st.instance_key}_{clean_slug}"
        if ctx.vfs.exists(p_uri.join(dir_name).join(PLAN_LEDGER_FILENAME)):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Sub-plan '{dir_name}' already exists under '{p_rel}'.",
            )
        sub_rel_plan = f"{dir_name}/{PLAN_LEDGER_FILENAME}"
        p_steps[match_idx] = LedgerStepSnapshot(
            st.instance_id, st.step_id, st.param, st.instance_key, st.state, st.summary, (sub_rel_plan,)
        )
        p_norm = normalize_single_frontier(p_steps, on_resume_steps=on_resume_steps)
        p_updated = _prepend_audit(
            ParsedPlanLedger(p_ld.plan_name, p_ld.created_at, p_ld.parent_plan, p_norm, p_ld.audit_log),
            "SUB_PLAN_LINK",
            model_lbl,
            f"綁定子計畫 `{st.instance_id}` -> `{sub_rel_plan}`",
        )
        return (dir_name, p_updated)

    max_sub = 0
    for ent in ctx.vfs.iter_entries(p_uri, recursive=False):
        m = _SUB_DIR_RE.match(ent.name)
        if m is not None:
            max_sub = max(max_sub, int(m.group(1)))
    for st in p_steps:
        if st.step_id == "aw.sub-plan" and st.instance_key and st.instance_key.isdigit():
            max_sub = max(max_sub, int(st.instance_key))
    nn = f"{max_sub + 1:02d}"
    dir_name = f"sub_{nn}_{clean_slug}"
    sub_rel_plan = f"{dir_name}/{PLAN_LEDGER_FILENAME}"
    inst_id = format_step_instance_id("aw.sub-plan", clean_slug, nn)
    new_step = LedgerStepSnapshot(
        inst_id, "aw.sub-plan", clean_slug, nn, "pending", f"子計畫 {clean_slug}", (sub_rel_plan,)
    )
    insert_idx = len(p_steps)
    while (
        insert_idx > 0
        and p_steps[insert_idx - 1].state in ("pending", "active")
        and p_steps[insert_idx - 1].step_id in ("aw.close", "aw.batch-review")
    ):
        insert_idx -= 1
    p_steps.insert(insert_idx, new_step)
    p_norm = normalize_single_frontier(p_steps, on_resume_steps=on_resume_steps)
    p_updated = _prepend_audit(
        ParsedPlanLedger(p_ld.plan_name, p_ld.created_at, p_ld.parent_plan, p_norm, p_ld.audit_log),
        "SUB_PLAN_LINK",
        model_lbl,
        f"登記並連結子計畫 `{inst_id}` -> `{sub_rel_plan}`",
    )
    return (dir_name, p_updated)


def run_plan_new(ctx: TaskContext, req: PlanNewInput) -> PlanMutationOutput:
    """Create a new top-level plan or sub_XX child plan (max 2 levels) and initialize plan.md."""
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, workflows, wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    clean_slug = _SLUG_CLEAN_RE.sub("_", req.slug.strip()).strip("_")
    if not clean_slug:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid plan slug {req.slug!r}.")

    model_lbl = _resolve_model_label(ctx, req.model)
    parent_rel: Optional[str] = None
    parent_uri: Optional[SemanticUri] = None
    pending_parent_ledger: Optional[ParsedPlanLedger] = None
    if req.parent and req.parent.strip():
        p_rel, p_uri = resolve_plan_selector(ctx, aw_cfg, req.parent.strip(), top_level_only=True)
        if "/" in p_rel:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, "Maximum plan nesting depth is 2 (top-level -> sub_XX).")
        parent_rel = p_rel
        parent_uri = p_uri
        dir_name, pending_parent_ledger = _sync_parent_for_new_sub_plan(
            ctx, p_uri, p_rel, clean_slug, on_resume_steps, model_lbl
        )
        plan_rel = f"{p_rel}/{dir_name}"
        plan_uri = p_uri.join(dir_name)
    else:
        dir_name = f"{utc_now_slug_prefix()}_{clean_slug}"
        plan_rel = dir_name
        plan_uri = aw_cfg.paths.plans.join(dir_name)
        suffix = 1
        while ctx.vfs.exists(plan_uri):
            suffix += 1
            dir_name = f"{utc_now_slug_prefix()}_{clean_slug}_{suffix}"
            plan_rel = dir_name
            plan_uri = aw_cfg.paths.plans.join(dir_name)

    ctx.vfs.mkdir(plan_uri, parents=True)
    init_refs = req.steps if req.steps else ("aw.discuss",)
    prepared = _prepare_steps_for_plan(
        ctx, plan_uri, init_refs, (), step_specs, workflows, wires, parent_plan=parent_rel, auto=req.auto
    )
    norm_steps = normalize_single_frontier(prepared, on_resume_steps=on_resume_steps)
    norm_steps = _ensure_frontier_scaffolded(ctx, plan_uri, plan_rel, norm_steps, model_lbl)
    ledger = ParsedPlanLedger(
        plan_name=plan_rel,
        created_at=utc_now_label(),
        parent_plan=parent_rel,
        steps=norm_steps,
        audit_log=(AuditLogEntry(utc_now_label(), "PLAN_NEW", model_lbl, f"建立計畫並排入 {len(norm_steps)} 步"),),
    )
    _write_plan_ledger(ctx, plan_uri, ledger)
    if parent_uri is not None and pending_parent_ledger is not None:
        _write_plan_ledger(ctx, parent_uri, pending_parent_ledger)
    if not req.no_active:
        write_active_plan_rel(ctx, plan_rel)
    f_idx = _active_frontier_index(norm_steps)
    out_hints, guide_hints, skill_hints = _resolve_active_frontier_guidance(
        ctx, aw_cfg, norm_steps, f_idx, step_specs, auto=req.auto
    )
    return PlanMutationOutput(
        plan_rel=plan_rel,
        active_step=norm_steps[f_idx].instance_id if f_idx is not None else None,
        added_or_changed=tuple(s.instance_id for s in norm_steps),
        message=f"Created plan '{plan_rel}'.",
        frontier_outputs=out_hints,
        frontier_guides=guide_hints,
        frontier_skills=skill_hints,
    )


def run_plan_add(ctx: TaskContext, req: PlanMutateStepsInput) -> PlanMutationOutput:
    """Append flattened workflow step(s) to the tail of the plan ledger."""
    if not req.nodes:
        raise YscbError(ErrorCode.CONFIG_INVALID, "At least one workflow step or workflow reference is required.")
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, workflows, wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.plan)
    ld = _read_plan_ledger(ctx, plan_u, rel)
    model_lbl = _resolve_model_label(ctx, req.model)
    prepared = _prepare_steps_for_plan(
        ctx, plan_u, req.nodes, ld.steps, step_specs, workflows, wires, parent_plan=ld.parent_plan, auto=req.auto
    )
    norm_steps = normalize_single_frontier((*ld.steps, *prepared), on_resume_steps=on_resume_steps)
    norm_steps = _ensure_frontier_scaffolded(ctx, plan_u, rel, norm_steps, model_lbl)
    updated = _prepend_audit(
        ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, norm_steps, ld.audit_log),
        "PLAN_ADD",
        model_lbl,
        f"追加步階：{', '.join(s.instance_id for s in prepared)}",
    )
    _write_plan_ledger(ctx, plan_u, updated)
    f_idx = _active_frontier_index(norm_steps)
    out_hints, guide_hints, skill_hints = _resolve_active_frontier_guidance(
        ctx, aw_cfg, norm_steps, f_idx, step_specs, auto=req.auto
    )
    return PlanMutationOutput(
        plan_rel=rel,
        active_step=norm_steps[f_idx].instance_id if f_idx is not None else None,
        added_or_changed=tuple(s.instance_id for s in prepared),
        message=f"Appended {len(prepared)} step(s) to '{rel}'.",
        frontier_outputs=out_hints,
        frontier_guides=guide_hints,
        frontier_skills=skill_hints,
    )


def run_plan_insert(ctx: TaskContext, req: PlanMutateStepsInput) -> PlanMutationOutput:
    """Insert flattened workflow step(s) immediately ahead of the current active frontier."""
    if not req.nodes:
        raise YscbError(ErrorCode.CONFIG_INVALID, "At least one workflow step or workflow reference is required.")
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, workflows, wires = _load_workflow_registries(ctx)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.plan)
    ld = _read_plan_ledger(ctx, plan_u, rel)
    on_resume_steps = _on_resume_step_ids(step_specs)
    model_lbl = _resolve_model_label(ctx, req.model)
    base_steps = normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps)
    prepared = _prepare_steps_for_plan(
        ctx, plan_u, req.nodes, base_steps, step_specs, workflows, wires, parent_plan=ld.parent_plan, auto=req.auto
    )
    f_idx = _active_frontier_index(base_steps)
    if f_idx is None:
        merged = (*base_steps, *prepared)
    else:
        merged = (*base_steps[:f_idx], *prepared, *base_steps[f_idx:])
    norm_steps = normalize_single_frontier(merged, on_resume_steps=on_resume_steps)
    norm_steps = _ensure_frontier_scaffolded(ctx, plan_u, rel, norm_steps, model_lbl)
    updated = _prepend_audit(
        ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, norm_steps, ld.audit_log),
        "PLAN_INSERT",
        model_lbl,
        f"前沿插隊：{', '.join(s.instance_id for s in prepared)}",
    )
    _write_plan_ledger(ctx, plan_u, updated)
    next_f = _active_frontier_index(norm_steps)
    out_hints, guide_hints, skill_hints = _resolve_active_frontier_guidance(
        ctx, aw_cfg, norm_steps, next_f, step_specs, auto=req.auto
    )
    return PlanMutationOutput(
        plan_rel=rel,
        active_step=norm_steps[next_f].instance_id if next_f is not None else None,
        added_or_changed=tuple(s.instance_id for s in prepared),
        message=f"Inserted {len(prepared)} step(s) ahead of frontier in '{rel}'.",
        frontier_outputs=out_hints,
        frontier_guides=guide_hints,
        frontier_skills=skill_hints,
    )


def run_plan_check(ctx: TaskContext, req: PlanSelectorInput) -> PlanCheckOutput:
    """Verify prior passed steps (anti-tamper) and greedily advance frontier with incremental persistence."""
    with begin_region_cache_scope():
        return _run_plan_check_scoped(ctx, req)


def _run_plan_check_scoped(ctx: TaskContext, req: PlanSelectorInput) -> PlanCheckOutput:
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, _workflows, _wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.effective_selector())
    ld = _read_plan_ledger(ctx, plan_u, rel)
    model_lbl = _resolve_model_label(ctx, req.model)

    norm_init = normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps)
    initial_states: dict[str, Literal["pending", "active", "passed"]] = {
        s.instance_id: (s.state if s.state in ("pending", "active", "passed") else "active")
        for s in norm_init
    }
    cur_steps = list(_ensure_frontier_scaffolded(ctx, plan_u, rel, norm_init, model_lbl))
    cur_ledger = ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, tuple(cur_steps), ld.audit_log)
    if tuple(cur_steps) != ld.steps:
        _write_plan_ledger(ctx, plan_u, cur_ledger)

    # Anti-tamper re-verification of all previously passed [x] steps (skip [-] steps)
    f_idx = _active_frontier_index(cur_steps)
    reverify_limit = f_idx if f_idx is not None else len(cur_steps)
    for idx in range(reverify_limit):
        st = cur_steps[idx]
        if st.state != "passed":
            continue
        spec = step_specs.get(st.step_id)
        if spec is None:
            continue
        verdict, _sum, _files, issues, _lbl = _evaluate_step_gates(
            ctx, plan_u, st, spec, tuple(cur_steps), prior_state="passed", auto=req.auto
        )
        if verdict != "PASS":
            cur_steps[idx] = LedgerStepSnapshot(
                st.instance_id, st.step_id, st.param, st.instance_key, "pending", st.summary, st.files
            )
            reverted = normalize_single_frontier(cur_steps, on_resume_steps=on_resume_steps)
            rev_ledger = _prepend_audit(
                ParsedPlanLedger(cur_ledger.plan_name, cur_ledger.created_at, cur_ledger.parent_plan, reverted, cur_ledger.audit_log),
                "ANTI_TAMPER",
                model_lbl,
                f"前置步階 `{st.instance_id}` 重驗未通過（{verdict}），前沿已退回",
            )
            _write_plan_ledger(ctx, plan_u, rev_ledger)
            return PlanCheckOutput(
                plan_rel=rel,
                verdict="FAIL",
                paused=False,
                completed=False,
                passed_steps=(),
                frontier_step=st.instance_id,
                issues=issues,
                message=f"Anti-tamper re-verification failed on previously passed step '{st.instance_id}'; frontier rolled back.",
                plan_state="ACTIVE",
            )

    passed_now: list[str] = []
    passed_notes: list[str] = []
    while True:
        f_idx = _active_frontier_index(cur_steps)
        if f_idx is None:
            p_state = classify_plan_state(cur_steps)
            if p_state == "CLOSED":
                if passed_now:
                    ctx.emit(
                        AW_PLAN_COMPLETED_EVENT,
                        AwPlanCompletedPayload(plan_dir=str(plan_u), total_steps=len(cur_steps)),
                    )
                return PlanCheckOutput(
                    plan_rel=rel,
                    verdict="PASS",
                    paused=False,
                    completed=True,
                    passed_steps=tuple(passed_now),
                    frontier_step=None,
                    issues=(),
                    message="Plan closed and ready to archive.",
                    plan_state="CLOSED",
                    passed_notes=tuple(passed_notes),
                )
            return PlanCheckOutput(
                plan_rel=rel,
                verdict="PASS",
                paused=False,
                completed=False,
                passed_steps=tuple(passed_now),
                frontier_step=None,
                issues=(),
                message="All queued steps passed (IDLE). If final closure was requested, run 'yscb aw plan add aw.close' then 'yscb aw plan check' to seal CLOSED; otherwise run 'yscb aw plan add <step>' for next iteration or stop.",
                plan_state="IDLE",
                passed_notes=tuple(passed_notes),
            )

        st = cur_steps[f_idx]
        spec = step_specs.get(st.step_id)
        if spec is None:
            return PlanCheckOutput(
                plan_rel=rel,
                verdict="FAIL",
                paused=False,
                completed=False,
                passed_steps=tuple(passed_now),
                frontier_step=st.instance_id,
                issues=(PlanGateIssue(PLAN_LEDGER_FILENAME, "UNKNOWN_STEP", f"Unknown step '{st.step_id}'.", "Install owning module or fix step ID."),),
                message=f"Step '{st.step_id}' is not registered.",
                plan_state="ACTIVE",
                passed_notes=tuple(passed_notes),
            )

        verdict, new_sum, new_files, issues, step_label = _evaluate_step_gates(
            ctx,
            plan_u,
            st,
            spec,
            tuple(cur_steps),
            prior_state=initial_states.get(st.instance_id, "active"),
            auto=req.auto,
        )
        if verdict == "PASS":
            eff_sum = new_sum or st.summary
            eff_files = new_files if new_files else st.files
            if spec.on_resume is not None:
                cur_steps[f_idx] = LedgerStepSnapshot(
                    st.instance_id, st.step_id, st.param, st.instance_key, "active", eff_sum, eff_files
                )
                cur_ledger = ParsedPlanLedger(
                    cur_ledger.plan_name, cur_ledger.created_at, cur_ledger.parent_plan, tuple(cur_steps), cur_ledger.audit_log
                )
                _write_plan_ledger(ctx, plan_u, cur_ledger)
                return PlanCheckOutput(
                    plan_rel=rel,
                    verdict="PASS",
                    paused=True,
                    completed=False,
                    passed_steps=tuple(passed_now),
                    frontier_step=st.instance_id,
                    issues=issues,
                    message=f"Step '{st.instance_id}' passed gate and is paused awaiting 'yscb aw plan resume'.",
                    plan_state="PAUSED",
                    passed_notes=tuple(passed_notes),
                )

            cur_steps[f_idx] = LedgerStepSnapshot(
                st.instance_id, st.step_id, st.param, st.instance_key, "passed", eff_sum, eff_files
            )
            next_norm = normalize_single_frontier(cur_steps, on_resume_steps=on_resume_steps)
            cur_steps = list(_ensure_frontier_scaffolded(ctx, plan_u, rel, next_norm, model_lbl))
            cur_ledger = _prepend_audit(
                ParsedPlanLedger(
                    cur_ledger.plan_name, cur_ledger.created_at, cur_ledger.parent_plan, tuple(cur_steps), cur_ledger.audit_log
                ),
                f"PASS {st.instance_id}",
                model_lbl,
                eff_sum or "通過門禁驗收",
            )
            _write_plan_ledger(ctx, plan_u, cur_ledger)
            passed_now.append(st.instance_id)
            clean_sum = (eff_sum or "").strip()
            clean_title = (spec.title or "").strip()
            if clean_sum and clean_sum != clean_title:
                passed_notes.append(f"[{st.instance_id}] {clean_sum}")
            ctx.emit(
                AW_STEP_PASSED_EVENT,
                AwStepPassedPayload(
                    plan_dir=str(plan_u),
                    instance_id=st.instance_id,
                    step_id=st.step_id,
                    files=eff_files,
                ),
            )
            continue

        out_hints, guide_hints, skill_hints = _resolve_frontier_guidance(
            ctx, aw_cfg, spec, step_files=st.files, auto=req.auto
        )
        prior_done = sum(1 for s in cur_steps if s.state in ("passed", "skipped"))
        if verdict == "NOT_STARTED" and passed_now:
            msg = f"Advanced {len(passed_now)} step(s); next frontier '{st.instance_id}' is ready to start."
        elif verdict == "NOT_STARTED" and prior_done > 0:
            msg = f"Prior {prior_done}/{len(cur_steps)} step(s) passed; frontier '{st.instance_id}' has not started yet."
        elif verdict == "IN_PROGRESS" and step_label:
            msg = f"Frontier '{st.instance_id}' held at {step_label}."
        else:
            msg = f"Frontier stopped at '{st.instance_id}' with verdict {verdict}."
        return PlanCheckOutput(
            plan_rel=rel,
            verdict=verdict,
            paused=False,
            completed=False,
            passed_steps=tuple(passed_now),
            frontier_step=st.instance_id,
            issues=issues,
            message=msg,
            frontier_outputs=out_hints,
            frontier_guides=guide_hints,
            frontier_skills=skill_hints,
            status_label=step_label,
            plan_state="ACTIVE",
            passed_notes=tuple(passed_notes),
        )


def run_plan_override(ctx: TaskContext, req: PlanOverrideInput) -> PlanMutationOutput:
    """Binary GATED override: strictly --skip ([-]) OR --truncate, with mandatory -m justification."""
    reason = req.message.strip()
    if not reason:
        raise YscbError(ErrorCode.CONFIG_INVALID, "plan override requires a non-empty -m/--message justification.")
    if req.skip == req.truncate:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "plan override requires exactly one of --skip or --truncate.",
            remediation="Use --skip to mark a step [-] or --truncate to drop remaining steps.",
        )
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, _workflows, _wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.plan)
    ld = _read_plan_ledger(ctx, plan_u, rel)
    steps = list(normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps))
    model_lbl = _resolve_model_label(ctx, req.model)

    if req.skip:
        target_idx: Optional[int] = None
        if req.step and req.step.strip():
            for i, s in enumerate(steps):
                if s.instance_id == req.step.strip():
                    target_idx = i
                    break
            if target_idx is None:
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Step '{req.step}' not found in '{rel}'.")
        else:
            target_idx = _active_frontier_index(steps)
            if target_idx is None:
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Plan '{rel}' has no active frontier step to skip.")
        st = steps[target_idx]
        steps[target_idx] = LedgerStepSnapshot(
            st.instance_id, st.step_id, st.param, st.instance_key, "skipped", st.summary, st.files
        )
        norm = normalize_single_frontier(steps, on_resume_steps=on_resume_steps)
        norm = _ensure_frontier_scaffolded(ctx, plan_u, rel, norm, model_lbl)
        updated = _prepend_audit(
            ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, norm, ld.audit_log),
            f"OVERRIDE_SKIP {st.instance_id}",
            model_lbl,
            reason,
        )
        _write_plan_ledger(ctx, plan_u, updated)
        f_idx = _active_frontier_index(norm)
        return PlanMutationOutput(
            plan_rel=rel,
            active_step=norm[f_idx].instance_id if f_idx is not None else None,
            added_or_changed=(st.instance_id,),
            message=f"Skipped '{st.instance_id}' [-] in '{rel}'.",
        )

    f_idx = _active_frontier_index(steps)
    if f_idx is None:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Plan '{rel}' has no remaining steps to truncate.")
    dropped = tuple(s.instance_id for s in steps[f_idx:])
    kept = tuple(steps[:f_idx])
    updated = _prepend_audit(
        ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, kept, ld.audit_log),
        "OVERRIDE_TRUNCATE",
        model_lbl,
        f"{reason} (截斷 {len(dropped)} 步)",
    )
    _write_plan_ledger(ctx, plan_u, updated)
    return PlanMutationOutput(
        plan_rel=rel,
        active_step=None,
        added_or_changed=dropped,
        message=f"Truncated {len(dropped)} trailing step(s) in '{rel}'.",
    )


def _build_recovery_capsule(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    rel: str,
    plan_u: SemanticUri,
    ld: ParsedPlanLedger,
    steps: Sequence[LedgerStepSnapshot],
    f_idx: Optional[int],
    step_specs: Mapping[str, StepSpec],
) -> str:
    """Build a deterministic recovery capsule with frontier checklist, DR decisions, impacted files, and recent audit."""
    capsule_lines = [f"Plan: {rel}"]
    if f_idx is not None:
        st = steps[f_idx]
        spec = step_specs.get(st.step_id)
        label = st.summary or (spec.title if spec is not None else "")
        capsule_lines.append(f"Current frontier: {st.instance_id} — {label}" if label else f"Current frontier: {st.instance_id}")
        if st.files:
            capsule_lines.append("Files: " + ", ".join(st.files))
            done_cnt = 0
            unchecked_items: list[str] = []
            for fn in st.files:
                f_u = plan_u.join(fn)
                if not fn.endswith(".md") or not ctx.vfs.exists(f_u):
                    continue
                for raw_ln in ctx.vfs.read_text(f_u).splitlines():
                    m_cb = _CHECKBOX_ITEM_RE.match(raw_ln)
                    if m_cb is None:
                        continue
                    if m_cb.group(1).lower() == "x":
                        done_cnt += 1
                    else:
                        unchecked_items.append(m_cb.group(2).strip())
            total_cb = done_cnt + len(unchecked_items)
            if total_cb > 0:
                capsule_lines.append(f"Checklist progress: {done_cnt}/{total_cb} completed")
                for item in unchecked_items[:3]:
                    capsule_lines.append(f"  - [ ] {item}")
        if spec is not None and spec.refs.skills:
            live_ref_skills = _filter_live_skill_hints(ctx, aw_cfg, spec.refs.skills)
            if live_ref_skills:
                capsule_lines.append("Recommended skills: " + ", ".join(live_ref_skills))
        if spec is not None and spec.refs.docs:
            resolved_docs = tuple(_resolve_doc_ref_display(ctx, aw_cfg, d) for d in spec.refs.docs)
            capsule_lines.append("Reference docs: " + ", ".join(resolved_docs))
    else:
        p_state = classify_plan_state(steps)
        capsule_lines.append(
            "Status: Plan CLOSED (ready to archive)."
            if p_state == "CLOSED"
            else "Status: Plan IDLE (ready for 'plan add' or 'aw.close')."
        )

    plan_files: list[str] = []
    decisions: list[str] = []
    seen_dr: set[str] = set()
    if ctx.vfs.exists(plan_u):
        for ent in sorted(ctx.vfs.iter_entries(plan_u, recursive=False), key=lambda u: u.name):
            est = ctx.vfs.stat(ent)
            if not est.exists or est.is_dir:
                continue
            plan_files.append(ent.name)
            if ent.name.endswith(".md") and (ent.name.startswith("discuss") or ent.name.startswith("P01")):
                for raw_ln in ctx.vfs.read_text(ent).splitlines():
                    stripped = raw_ln.strip()
                    if _DR_ID_RE.search(stripped) is not None and stripped not in seen_dr:
                        seen_dr.add(stripped)
                        decisions.append(stripped)
                        if len(decisions) >= 5:
                            break
    if decisions:
        capsule_lines.append("Key decisions:")
        for d in decisions:
            capsule_lines.append(f"  - {d}")
    if plan_files:
        shown = ", ".join(plan_files[:5])
        more = f" (+{len(plan_files) - 5} more)" if len(plan_files) > 5 else ""
        capsule_lines.append(f"Impacted files: {shown}{more}")
    if ld.audit_log:
        capsule_lines.append("Recent audit events:")
        for row in ld.audit_log[:3]:
            capsule_lines.append(f"  - [{row.timestamp}] {row.action} ({row.model}): {row.summary}")
    return "\n".join(capsule_lines)


def run_plan_resume(ctx: TaskContext, req: PlanSelectorInput) -> PlanResumeOutput:
    """Consume paused on_resume frontier (e.g. aw.handoff burn-after-reading) or emit deterministic CST recovery capsule."""
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, _workflows, _wires = _load_workflow_registries(ctx)
    on_resume_steps = _on_resume_step_ids(step_specs)
    rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.effective_selector())
    ld = _read_plan_ledger(ctx, plan_u, rel)
    model_lbl = _resolve_model_label(ctx, req.model)
    steps = list(normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps))
    f_idx = _active_frontier_index(steps)

    if f_idx is not None:
        st = steps[f_idx]
        spec = step_specs.get(st.step_id)
        if spec is not None and spec.on_resume is not None:
            verdict, _sum, _files, issues, _lbl = _evaluate_step_gates(
                ctx, plan_u, st, spec, tuple(steps), auto=req.auto
            )
            if verdict != "PASS":
                detail = "; ".join(i.message for i in issues) or f"verdict={verdict}"
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Cannot resume '{st.instance_id}' because its gate did not pass: {detail}",
                )
            res = _invoke_on_resume(
                ctx,
                spec.on_resume,
                PlanResumeRequest(
                    plan_dir=plan_u,
                    instance_id=st.instance_id,
                    step_id=st.step_id,
                    param=st.param,
                    outputs=spec.outputs,
                    ledger_steps=tuple(steps),
                    instance_key=st.instance_key,
                ),
            )
            eff_sum = res.summary if res.summary is not None else st.summary
            steps[f_idx] = LedgerStepSnapshot(
                st.instance_id, st.step_id, st.param, st.instance_key, "passed", eff_sum, res.files
            )
            norm = normalize_single_frontier(steps, on_resume_steps=on_resume_steps)
            norm = _ensure_frontier_scaffolded(ctx, plan_u, rel, norm, model_lbl)
            updated = _prepend_audit(
                ParsedPlanLedger(ld.plan_name, ld.created_at, ld.parent_plan, norm, ld.audit_log),
                f"RESUME {st.instance_id}",
                model_lbl,
                eff_sum or "恢復執行並消費暫停交接點",
            )
            _write_plan_ledger(ctx, plan_u, updated)
            ctx.emit(
                AW_STEP_PASSED_EVENT,
                AwStepPassedPayload(plan_dir=str(plan_u), instance_id=st.instance_id, step_id=st.step_id, files=res.files),
            )
            next_idx = _active_frontier_index(norm)
            return PlanResumeOutput(
                plan_rel=rel,
                consumed_step=st.instance_id,
                frontier_step=norm[next_idx].instance_id if next_idx is not None else None,
                output_text=res.output_text,
            )

    return PlanResumeOutput(
        plan_rel=rel,
        consumed_step=None,
        frontier_step=steps[f_idx].instance_id if f_idx is not None else None,
        output_text=_build_recovery_capsule(ctx, aw_cfg, rel, plan_u, ld, steps, f_idx, step_specs),
    )


def _resolve_doc_ref_display(ctx: TaskContext, aw_cfg: AwConfig, raw_ref: str) -> str:
    """Resolve `skill://`, `standard://`, `template://`, or VFS URI to an affix-aware workspace-readable path."""
    if raw_ref.startswith("skill://"):
        tail = raw_ref[len("skill://") :].lstrip("/")
        try:
            state = _load_packaging_state(ctx)
            first_tid = aw_cfg.release_targets[0] if aw_cfg.release_targets else ""
            target_spec = state.targets.get(first_tid) if first_tid else None
            if target_spec is not None and target_spec.skills_dir is not None:
                parts = tail.split("/", 1)
                skill_id = parts[0]
                rest = parts[1] if len(parts) > 1 else ""
                skill_flags = {sid: sp.apply_affix for sid, sp in state.skills.items()}
                if skill_id and skill_id not in skill_flags:
                    skill_flags[skill_id] = True
                eff_names = resolve_effective_skill_names(
                    skill_flags,
                    aw_cfg.skill_prefix,
                    aw_cfg.skill_postfix,
                )
                eff_dir = eff_names.get(skill_id, skill_id)
                eff_tail = f"{eff_dir}/{rest}" if rest else eff_dir
                return _display_uri_rel_to_project(ctx, target_spec.skills_dir.join(eff_tail))
        except (ValueError, YscbError):
            pass
        return raw_ref
    try:
        return _display_uri_rel_to_project(ctx, SemanticUri.parse(raw_ref))
    except (ValueError, YscbError):
        return raw_ref


def _filter_live_skill_hints(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    raw_skills: Sequence[str],
) -> tuple[str, ...]:
    """Filter out compile-pruned skills when the primary target's skills_dir has been materialized."""
    if not raw_skills:
        return ()
    try:
        state = _load_packaging_state(ctx)
        first_tid = aw_cfg.release_targets[0] if aw_cfg.release_targets else ""
        target_spec = state.targets.get(first_tid) if first_tid else None
        if target_spec is None or target_spec.skills_dir is None or not ctx.vfs.exists(target_spec.skills_dir):
            return tuple(raw_skills)
        skill_flags = {sid: sp.apply_affix for sid, sp in state.skills.items()}
        eff_names = resolve_effective_skill_names(
            skill_flags,
            aw_cfg.skill_prefix,
            aw_cfg.skill_postfix,
        )
        kept: list[str] = []
        for sid in raw_skills:
            skill_md_u = target_spec.skills_dir.join(eff_names.get(sid, sid)).join("SKILL.md")
            if ctx.vfs.exists(skill_md_u):
                disp_path = _display_uri_rel_to_project(ctx, skill_md_u)
                kept.append(f"{sid} ({disp_path})")
        return tuple(kept)
    except (ValueError, YscbError):
        return tuple(raw_skills)


def _resolve_active_frontier_guidance(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    steps: Sequence[LedgerStepSnapshot],
    f_idx: Optional[int],
    step_specs: Mapping[str, StepSpec],
    *,
    auto: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Resolve Output / Guide / Skills hints for the active frontier step if registered."""
    if f_idx is None:
        return ((), (), ())
    st = steps[f_idx]
    spec = step_specs.get(st.step_id)
    if spec is None:
        return ((), (), ())
    return _resolve_frontier_guidance(ctx, aw_cfg, spec, step_files=st.files, auto=auto)


def _resolve_frontier_guidance(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    spec: StepSpec,
    *,
    step_files: Sequence[str] = (),
    auto: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Build actionable Output / Guide / Skills hints for the current frontier step."""
    eff_outputs = spec.auto_outputs if (auto and spec.auto_outputs) else spec.outputs
    eff_refs = spec.auto_refs if (auto and spec.auto_refs is not None) else spec.refs
    out_hints: list[str] = []
    for o in eff_outputs:
        if o.template:
            tpl_disp = _resolve_doc_ref_display(ctx, aw_cfg, o.template)
            out_hints.append(f"{o.path} (template: {tpl_disp})")
        else:
            out_hints.append(o.path)
    if not out_hints and step_files:
        out_hints.extend(step_files)
    guide_hints = tuple(_resolve_doc_ref_display(ctx, aw_cfg, d) for d in eff_refs.docs)
    skill_hints = _filter_live_skill_hints(ctx, aw_cfg, eff_refs.skills)
    return (tuple(out_hints), guide_hints, skill_hints)


def _archive_copy_through_readonly(
    ctx: TaskContext,
    src_dir: SemanticUri,
    dst_dir: SemanticUri,
) -> None:
    """Copy a completed plan subtree into readonly-protected `workflow.archived://` atomically."""
    for ent in sorted(ctx.vfs.iter_entries(src_dir, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if not st.exists:
            continue
        dst_ent = dst_dir.join(ent.name)
        if st.is_dir:
            _archive_copy_through_readonly(ctx, ent, dst_ent)
        else:
            ctx.vfs.write_bytes_through_readonly(dst_ent, ctx.vfs.read_bytes(ent))


def _verify_plan_ready_for_archive(
    ctx: TaskContext,
    plan_u: SemanticUri,
    plan_rel: str,
    step_specs: Mapping[str, StepSpec],
) -> None:
    ld = _read_plan_ledger(ctx, plan_u, plan_rel)
    norm = normalize_single_frontier(ld.steps, on_resume_steps=_on_resume_step_ids(step_specs))
    f_idx = _active_frontier_index(norm)
    if f_idx is not None:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Cannot archive '{plan_rel}': unfinished frontier step '{norm[f_idx].instance_id}'.",
            remediation="Complete remaining steps with 'yscb aw plan check' or override with '--skip'/'--truncate'.",
        )
    p_state = classify_plan_state(norm)
    if p_state != "CLOSED":
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Cannot archive '{plan_rel}': plan is in '{p_state}' state (must be CLOSED via 'aw.close').",
            remediation="Run 'yscb aw plan add aw.close' and 'yscb aw plan check' to close the plan before archiving.",
        )
    for st in norm:
        if st.state != "passed":
            continue
        spec = step_specs.get(st.step_id)
        if spec is None:
            continue
        verdict, _s, _f, issues, _lbl = _evaluate_step_gates(
            ctx, plan_u, st, spec, norm, prior_state="passed"
        )
        if verdict != "PASS":
            detail = "; ".join(i.message for i in issues) or f"verdict={verdict}"
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Archive blocked: anti-tamper re-verification failed on '{plan_rel}' step '{st.instance_id}': {detail}",
            )


def run_plan_archive(ctx: TaskContext, req: PlanArchiveInput) -> PlanArchiveOutput:
    """Verify top-level plan & all sub_XX children are CLOSED, clean dangling handoff.md, record ARCHIVE audit, and move to archived://."""
    with begin_region_cache_scope():
        return _run_plan_archive_scoped(ctx, req)


def _run_plan_archive_scoped(ctx: TaskContext, req: PlanArchiveInput) -> PlanArchiveOutput:
    aw_cfg = ctx.load_config(AwConfig)
    step_specs, _workflows, _wires = _load_workflow_registries(ctx)
    top_rel, top_u = resolve_plan_selector(ctx, aw_cfg, req.selector, top_level_only=True)
    _verify_plan_ready_for_archive(ctx, top_u, top_rel, step_specs)

    sub_dirs: list[SemanticUri] = []
    for ent in sorted(ctx.vfs.iter_entries(top_u, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if st.exists and st.is_dir and ctx.vfs.exists(ent.join(PLAN_LEDGER_FILENAME)):
            _verify_plan_ready_for_archive(ctx, ent, f"{top_rel}/{ent.name}", step_specs)
            sub_dirs.append(ent)

    arch_root = aw_cfg.paths.archived
    if not ctx.vfs.exists(arch_root):
        ctx.vfs.mkdir(arch_root, parents=True)
    dst_u = arch_root.join(top_rel)
    if ctx.vfs.exists(dst_u):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Archive destination '{dst_u}' already exists.")

    for d_u in (top_u, *sub_dirs):
        h_u = d_u.join("handoff.md")
        if ctx.vfs.exists(h_u):
            ctx.vfs.delete(h_u, recursive=False)

    model_lbl = _resolve_model_label(ctx, req.model)
    top_ld = _read_plan_ledger(ctx, top_u, top_rel)
    archived_ld = _prepend_audit(top_ld, "ARCHIVE", model_lbl, f"結案封存至 {dst_u}")
    _write_plan_ledger(ctx, top_u, archived_ld)

    try:
        _archive_copy_through_readonly(ctx, top_u, dst_u)
    except Exception:
        if ctx.vfs.exists(dst_u):
            ctx.vfs.delete_through_readonly(dst_u, recursive=True)
        raise
    ctx.vfs.delete(top_u, recursive=True)

    cur_active = read_active_plan_rel(ctx)
    cleared = False
    if cur_active and (cur_active == top_rel or cur_active.startswith(f"{top_rel}/")):
        write_active_plan_rel(ctx, None)
        cleared = True

    ctx.emit(
        AW_PLAN_ARCHIVED_EVENT,
        AwPlanArchivedPayload(plan_dir=str(top_u), archived_dir=str(dst_u)),
    )
    return PlanArchiveOutput(plan_rel=top_rel, archived_uri=str(dst_u), cleared_active=cleared)


def run_plan_search(ctx: TaskContext, req: PlanSearchInput) -> PlanSearchOutput:
    """Search active and archived plans (flat & legacy YYYY/MM) with optional --dr filter, --limit, and line snippets."""
    q = req.query.strip().lower()
    if not q:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Search query cannot be empty.")
    if req.limit < 1:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Search --limit must be >= 1.")
    plan_filter_norm = (req.plan_filter or "").strip().lower()
    aw_cfg = ctx.load_config(AwConfig)
    matches: list[str] = []
    skip_dirs: frozenset[str] = frozenset({"__pycache__", ".git", ".pytest_cache"})

    def _search_plan_dir(
        label_prefix: str,
        plan_rel: str,
        entries: Sequence[SemanticUri],
    ) -> None:
        if len(matches) >= req.limit:
            return
        if plan_filter_norm and plan_filter_norm not in plan_rel.lower():
            return
        found_line = False
        for f_ent in entries:
            if len(matches) >= req.limit:
                return
            if not f_ent.name.endswith(".md"):
                continue
            f_st = ctx.vfs.stat(f_ent)
            if not (f_st.exists and not f_st.is_dir):
                continue
            raw_text = ctx.vfs.read_text(f_ent)
            if q not in raw_text.lower():
                continue
            if req.dr_only and _DR_SEARCH_RE.search(raw_text) is None:
                continue
            for ln_no, raw_ln in enumerate(raw_text.splitlines(), start=1):
                if len(matches) >= req.limit:
                    return
                if req.dr_only and _DR_SEARCH_RE.search(raw_ln) is None:
                    continue
                if q in raw_ln.lower():
                    snippet = raw_ln.strip()[:120]
                    matches.append(f"[{label_prefix}] {plan_rel}/{f_ent.name}:{ln_no}: {snippet}")
                    found_line = True
        if not found_line and not req.dr_only and q in plan_rel.lower() and len(matches) < req.limit:
            matches.append(f"[{label_prefix}] {plan_rel} (plan name match)")

    def _scan_plan_with_subs(label_prefix: str, plan_rel: str, plan_dir: SemanticUri) -> None:
        if len(matches) >= req.limit:
            return
        children = sorted(ctx.vfs.iter_entries(plan_dir, recursive=False), key=lambda u: u.name)
        has_ledger = any(c.name == PLAN_LEDGER_FILENAME for c in children)
        if has_ledger:
            _search_plan_dir(label_prefix, plan_rel, children)
        for sub in children:
            if len(matches) >= req.limit:
                return
            if sub.name in skip_dirs or sub.name.endswith(".md"):
                continue
            sub_st = ctx.vfs.stat(sub)
            if sub_st.exists and sub_st.is_dir and ctx.vfs.exists(sub.join(PLAN_LEDGER_FILENAME)):
                sub_children = sorted(ctx.vfs.iter_entries(sub, recursive=False), key=lambda u: u.name)
                _search_plan_dir(label_prefix, f"{plan_rel}/{sub.name}", sub_children)

    def _scan_active(root_u: SemanticUri) -> None:
        if not ctx.vfs.exists(root_u) or len(matches) >= req.limit:
            return
        for ent in sorted(ctx.vfs.iter_entries(root_u, recursive=False), key=lambda u: u.name):
            if len(matches) >= req.limit:
                return
            if ent.name in ("archived", "roadmap") or ent.name in skip_dirs:
                continue
            st = ctx.vfs.stat(ent)
            if not st.exists or not st.is_dir:
                continue
            _scan_plan_with_subs("active", ent.name, ent)

    def _scan_archived(root_u: SemanticUri, rel_prefix: str = "", depth: int = 0) -> None:
        if not ctx.vfs.exists(root_u) or len(matches) >= req.limit or depth > 4:
            return
        for ent in sorted(ctx.vfs.iter_entries(root_u, recursive=False), key=lambda u: u.name):
            if len(matches) >= req.limit:
                return
            if ent.name in skip_dirs:
                continue
            st = ctx.vfs.stat(ent)
            if not st.exists or not st.is_dir:
                continue
            cur_rel = f"{rel_prefix}/{ent.name}" if rel_prefix else ent.name
            if ctx.vfs.exists(ent.join(PLAN_LEDGER_FILENAME)):
                _scan_plan_with_subs("archived", cur_rel, ent)
            else:
                _scan_archived(ent, cur_rel, depth + 1)

    _scan_active(aw_cfg.paths.plans)
    if req.include_archived:
        _scan_archived(aw_cfg.paths.archived)
    return PlanSearchOutput(query=req.query, matches=tuple(matches))


def run_workflow_list(ctx: TaskContext) -> WorkflowInspectOutput:
    """List all registered workflows, standalone steps, member steps, and orthogonal wiring rules."""
    step_specs, workflows, wires = _load_workflow_registries(ctx)
    lines: list[str] = ["[Workflows]"]
    for wid in sorted(workflows.keys()):
        w = workflows[wid]
        try:
            flat_cnt = len(flatten_workflow_node(wid, step_specs, workflows, wires))
            meta = f"{flat_cnt} step(s)"
        except YscbError:
            meta = f"{len(w.chain)} chain item(s)"
        scoped_cnt = sum(1 for wr in wires if wid in wr.scope)
        if scoped_cnt:
            meta = f"{meta}, +{scoped_cnt} scoped wire(s)"
        lines.append(f"  {wid} — {w.title or w.summary} ({meta})")
    standalone_ids = [sid for sid in sorted(step_specs.keys()) if step_specs[sid].standalone]
    member_ids = [sid for sid in sorted(step_specs.keys()) if not step_specs[sid].standalone]
    lines.append("[Standalone Steps]")
    for sid in standalone_ids:
        s = step_specs[sid]
        lines.append(f"  {sid} — {s.title or s.summary}")
    if member_ids:
        lines.append("[Member Steps]")
        for sid in member_ids:
            s = step_specs[sid]
            lines.append(f"  {sid} — {s.title or s.summary}")
    if wires:
        lines.append("[Wires]")
        for wr in wires:
            parts: list[str] = []
            if wr.after:
                parts.append(f"after=[{', '.join(wr.after)}]")
            if wr.before:
                parts.append(f"before=[{', '.join(wr.before)}]")
            scope_txt = ", ".join(wr.scope)
            lines.append(f"  {wr.step} ({'; '.join(parts)}; scope=[{scope_txt}])")
    return WorkflowInspectOutput(
        title=f"Registered workflows ({len(workflows)} workflow(s), {len(step_specs)} step(s), {len(wires)} wire(s)):",
        lines=tuple(lines),
    )


def run_workflow_show(ctx: TaskContext, req: WorkflowShowInput) -> WorkflowInspectOutput:
    """Flatten and display the topological execution sequence of a step or workflow reference."""
    step_specs, workflows, wires = _load_workflow_registries(ctx)
    steps = flatten_workflow_node(req.node_ref, step_specs, workflows, wires)
    lines = tuple(
        f"{idx}. {s.step_id}{'@' + s.raw_param if s.raw_param else ''}"
        + (f" — {s.spec.title}" if s.spec.title else "")
        for idx, s in enumerate(steps, start=1)
    )
    return WorkflowInspectOutput(title=f"Workflow '{req.node_ref}' ({len(steps)} step(s)):", lines=lines)
