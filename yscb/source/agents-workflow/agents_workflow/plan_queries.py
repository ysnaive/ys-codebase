"""Shared read-only plan & roadmap query helpers (acyclic layer below plan_engine, backlog, and vscode_providers)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Final, Literal, Optional

from core.surface.sdk import SemanticUri, TaskContext, TaskRef
from core.surface.sdk.advanced import TaskId
from yscb.agents_workflow.sdk import (
    GateVerdict,
    LedgerStepSnapshot,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    StepSpec,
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
)
from .plan_ledger import (
    PLAN_LEDGER_FILENAME,
    PlanState,
    classify_plan_state,
    normalize_single_frontier,
)

VERDICT_SEVERITY: Final[dict[GateVerdict, int]] = {
    "PASS": 0,
    "IN_PROGRESS": 1,
    "NOT_STARTED": 2,
    "FAIL": 3,
}
_ROADMAP_H1_RE: Final[re.Pattern[str]] = re.compile(r"^#\s+(.+?)\s*$")
_ROADMAP_META_RE: Final[re.Pattern[str]] = re.compile(r"^>\s*(?:\*\*)?([^:*：]+?)(?:\*\*)?[：:]\s*(.+?)\s*$")


def active_frontier_index(steps: Sequence[LedgerStepSnapshot]) -> Optional[int]:
    """Return the index of the single active frontier step, or None if none is active."""
    for idx, st in enumerate(steps):
        if st.state == "active":
            return idx
    return None


def on_resume_step_ids(steps: Mapping[str, StepSpec]) -> frozenset[str]:
    """Return the set of step IDs that declare an on_resume hook."""
    return frozenset(sid for sid, sp in steps.items() if sp.on_resume is not None)


def classify_ledger_status(
    steps: Sequence[LedgerStepSnapshot],
    step_specs: Mapping[str, StepSpec],
    on_resume_steps: frozenset[str],
) -> tuple[PlanState, str, int, int]:
    """Normalize steps and compute (plan_state, frontier_instance_id, done_count, total_count)."""
    norm = normalize_single_frontier(steps, on_resume_steps=on_resume_steps)
    total = len(norm)
    done = sum(1 for s in norm if s.state in ("passed", "skipped"))
    f_idx = active_frontier_index(norm)
    paused = False
    f_id = ""
    if f_idx is not None:
        f_id = norm[f_idx].instance_id
        f_spec = step_specs.get(norm[f_idx].step_id)
        paused = f_spec is not None and f_spec.on_resume is not None
    return (classify_plan_state(norm, paused=paused), f_id, done, total)


def invoke_gate(ctx: TaskContext, task_id: TaskId, req: PlanGateRequest) -> PlanGateResult:
    """Invoke a built-in or external plan gate hook and normalize failures into PlanGateResult."""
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


def evaluate_step_gates(
    ctx: TaskContext,
    plan_dir: SemanticUri,
    step: LedgerStepSnapshot,
    spec: StepSpec,
    ledger_steps: tuple[LedgerStepSnapshot, ...],
    *,
    prior_state: Optional[Literal["pending", "active", "passed"]] = None,
    auto: bool = False,
) -> tuple[GateVerdict, Optional[str], tuple[str, ...], tuple[PlanGateIssue, ...], Optional[str]]:
    """Evaluate all gate hooks configured on a step and aggregate verdict, summary, files, and issues."""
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
        res = invoke_gate(ctx, gate_tid, req)
        if VERDICT_SEVERITY[res.status] > VERDICT_SEVERITY[worst]:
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


def parse_roadmap_summary(text: str) -> tuple[str, str, str]:
    """Extract (title, status, created_date) metadata from a roadmap proposal Markdown file."""
    title = ""
    topic_meta = ""
    doc_status = ""
    created_date = ""
    for raw_ln in text.splitlines()[:40]:
        stripped = raw_ln.strip()
        if not title:
            mh = _ROADMAP_H1_RE.match(stripped)
            if mh is not None:
                title = mh.group(1).strip()
                continue
        mm = _ROADMAP_META_RE.match(stripped)
        if mm is None:
            continue
        k = mm.group(1).strip()
        v = mm.group(2).strip()
        if "提案主題" in k and v and not v.startswith("["):
            topic_meta = v
        elif "狀態" in k:
            doc_status = v
        elif "建立日期" in k:
            created_date = v
    effective_title = topic_meta or title
    return (effective_title, doc_status, created_date)
