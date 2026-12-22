"""Workflow DAG flattener, Workflow@{param} broadcast resolver, instance ID codec, and static validation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import difflib
import re
from typing import Final, Optional

from core.surface.sdk import (
    DagCycleError,
    DagNodeSpec,
    ErrorCode,
    YscbError,
    compile_dag,
)
from yscb.agents_workflow.sdk import StepSpec, WireSpec, WorkflowSpec

STEP_OR_WORKFLOW_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*$")


@dataclass(frozen=True, slots=True)
class FlattenedStepRef:
    """Single flattened leaf workflow step produced by expanding a step or workflow reference."""

    step_id: str
    raw_param: Optional[str]
    param_locked: bool
    spec: StepSpec


def format_step_instance_id(
    step_id: str,
    param: Optional[str] = None,
    instance_key: Optional[str] = None,
) -> str:
    """Format canonical step instance ID as `<step_id>[@<param>][#<key>]`."""
    out = step_id
    if param:
        out = f"{out}@{param}"
    if instance_key:
        out = f"{out}#{instance_key}"
    return out


def parse_step_instance_id(instance_id: str) -> tuple[str, Optional[str], Optional[str]]:
    """Parse `<step_id>[@<param>][#<key>]` into `(step_id, param, instance_key)`."""
    clean = instance_id.strip()
    base_part = clean
    instance_key: Optional[str] = None
    if "#" in clean:
        base_part, key_part = clean.split("#", 1)
        instance_key = key_part or None
    if "@" in base_part:
        step_id, param_part = base_part.split("@", 1)
        param: Optional[str] = param_part or None
    else:
        step_id = base_part
        param = None
    return (step_id, param, instance_key)


def split_step_ref(raw_ref: str) -> tuple[str, Optional[str]]:
    """Split user-supplied `{step_id}` or `{step_id}@{param}` (rejects `#` instance keys)."""
    clean = raw_ref.strip()
    if not clean:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Workflow step reference cannot be empty.")
    if "#" in clean:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed workflow reference {raw_ref!r}: '#' instance keys are assigned automatically by prepare hooks.",
            remediation="Pass '<step-id>' or '<step-id>@<param>' without '#<key>'.",
        )
    if "@" not in clean:
        return (clean, None)
    step_id, param = clean.split("@", 1)
    if not step_id or not param or any(ch.isspace() or ch in ("`", "@", "#") for ch in param):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed workflow step reference {raw_ref!r}: param must be non-empty single-line text without whitespace, backticks, '@', or '#'.",
        )
    return (step_id, param)


def validate_workflow_registries(
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
    wires: Sequence[WireSpec] = (),
) -> list[str]:
    """Validate lowercase kebab-case IDs, disjoint namespaces, and well-formed wire rules."""
    errors: list[str] = []
    for sid in sorted(steps.keys()):
        if STEP_OR_WORKFLOW_ID_RE.match(sid) is None:
            errors.append(
                f"Step ID '{sid}' must match strict lowercase kebab-case '^[a-z0-9][a-z0-9-]*\\.[a-z0-9][a-z0-9-]*$'."
            )
    for wid in sorted(workflows.keys()):
        if STEP_OR_WORKFLOW_ID_RE.match(wid) is None:
            errors.append(
                f"Workflow ID '{wid}' must match strict lowercase kebab-case '^[a-z0-9][a-z0-9-]*\\.[a-z0-9][a-z0-9-]*$'."
            )
        if wid in steps:
            errors.append(f"Workflow ID '{wid}' collides across both 'steps' and 'workflows'.")
    for idx, wire in enumerate(wires):
        if not wire.step.strip():
            errors.append(f"Wire rule #{idx} is missing a target 'step'.")
        if not wire.after and not wire.before:
            errors.append(f"Wire rule #{idx} for '{wire.step}' must declare at least one 'after' or 'before' anchor.")
        if not wire.scope:
            errors.append(f"Wire rule #{idx} for '{wire.step}' must declare a non-empty 'scope' (use ['*'] for global).")
    return errors


def _unknown_node_error(
    node_id: str,
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
) -> YscbError:
    all_ids = sorted((*steps.keys(), *workflows.keys()))
    matches = difflib.get_close_matches(node_id, all_ids, n=3)
    hint = f"Did you mean: {', '.join(matches)}?" if matches else f"Available nodes: {', '.join(all_ids)}."
    return YscbError(
        ErrorCode.CONFIG_INVALID,
        f"Unknown workflow step or workflow '{node_id}'.",
        remediation=hint,
    )


def _apply_wires_and_compile_dag(
    label: str,
    base_steps: Sequence[FlattenedStepRef],
    outer_param: Optional[str],
    broadcast_lock: bool,
    active_scopes: frozenset[str],
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
    wires: Sequence[WireSpec],
) -> tuple[FlattenedStepRef, ...]:
    wired_refs: dict[str, FlattenedStepRef] = {}
    base_order: dict[str, tuple[int, int]] = {}
    after_edges: dict[str, set[str]] = {}
    before_edges: dict[str, set[str]] = {}

    def _key_of(step: FlattenedStepRef) -> str:
        return f"{step.step_id}@{step.raw_param}" if step.raw_param is not None else step.step_id

    for idx, st in enumerate(base_steps):
        k = _key_of(st)
        if k in wired_refs:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Duplicate flattened step instance '{k}' inside workflow '{label}'.",
            )
        wired_refs[k] = st
        base_order[k] = (idx * 1000, 0)
        after_edges[k] = set()
        before_edges[k] = set()
        if idx > 0:
            prev_k = _key_of(base_steps[idx - 1])
            after_edges[k].add(prev_k)

    def _find_present_anchor(raw_t: str) -> Optional[str]:
        t_id, t_p = split_step_ref(raw_t)
        if t_p is not None:
            cand = f"{t_id}@{t_p}"
            return cand if cand in wired_refs else None
        if outer_param is not None:
            cand_b = f"{t_id}@{outer_param}"
            if cand_b in wired_refs:
                return cand_b
        if t_id in wired_refs:
            return t_id
        for k in wired_refs:
            if k == t_id or k.startswith(f"{t_id}@"):
                return k
        return None

    for _pass in range(len(wires) + 1):
        changed = False
        for w_idx, w_spec in enumerate(wires):
            if not any(sc in active_scopes for sc in w_spec.scope):
                continue
            matched_after = [t for t in (_find_present_anchor(a) for a in w_spec.after) if t is not None]
            matched_before = [t for t in (_find_present_anchor(b) for b in w_spec.before) if t is not None]
            if not matched_after and not matched_before:
                continue
            w_id, w_p = split_step_ref(w_spec.step)
            eff_p = w_p if w_p is not None else outer_param
            w_key = f"{w_id}@{eff_p}" if eff_p is not None else w_id
            if w_key not in wired_refs:
                if w_id not in steps:
                    raise _unknown_node_error(w_id, steps, workflows)
                pos = (
                    max(base_order[a][0] for a in matched_after) + 1
                    if matched_after
                    else min(base_order[b][0] for b in matched_before) - 1
                )
                wired_refs[w_key] = FlattenedStepRef(
                    step_id=w_id,
                    raw_param=eff_p,
                    param_locked=(w_p is not None) or (broadcast_lock and eff_p is not None),
                    spec=steps[w_id],
                )
                base_order[w_key] = (pos, w_idx + 1)
                after_edges[w_key] = set()
                before_edges[w_key] = set()
                changed = True
            for aft in matched_after:
                if aft not in after_edges[w_key]:
                    after_edges[w_key].add(aft)
                    changed = True
            for bef in matched_before:
                if bef not in before_edges[w_key]:
                    before_edges[w_key].add(bef)
                    changed = True
        if not changed:
            break

    dag_nodes = tuple(
        DagNodeSpec(
            id=k,
            after=tuple(sorted(after_edges[k])),
            before=tuple(sorted(before_edges[k])),
        )
        for k in wired_refs.keys()
    )
    try:
        compiled = compile_dag(dag_nodes, key_fn=lambda k: base_order[k])
    except DagCycleError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Workflow '{label}' contains a DAG cycle: {exc}.") from exc
    return tuple(wired_refs[k] for k in compiled.order)


def _expand_workflow_recursive(
    wf_id: str,
    outer_param: Optional[str],
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
    wires: Sequence[WireSpec],
    stack: tuple[str, ...],
) -> tuple[FlattenedStepRef, ...]:
    if wf_id in stack:
        cycle_path = " -> ".join((*stack[stack.index(wf_id) :], wf_id))
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Workflow nesting cycle detected: {cycle_path}.")
    wf = workflows[wf_id]
    next_stack = (*stack, wf_id)

    expanded_chain: list[FlattenedStepRef] = []
    for item_ref in wf.chain:
        item_id, item_param = split_step_ref(item_ref)
        eff_param = item_param if item_param is not None else outer_param
        is_locked = (item_param is not None) or (outer_param is not None)
        if item_id in steps:
            expanded_chain.append(
                FlattenedStepRef(step_id=item_id, raw_param=eff_param, param_locked=is_locked, spec=steps[item_id])
            )
        elif item_id in workflows:
            expanded_chain.extend(
                _expand_workflow_recursive(item_id, eff_param, steps, workflows, wires, next_stack)
            )
        else:
            raise _unknown_node_error(item_id, steps, workflows)

    return _apply_wires_and_compile_dag(
        label=wf_id,
        base_steps=expanded_chain,
        outer_param=outer_param,
        broadcast_lock=(outer_param is not None),
        active_scopes=frozenset({"*", wf_id}),
        steps=steps,
        workflows=workflows,
        wires=wires,
    )


def flatten_workflow_node(
    raw_ref: str,
    steps: Mapping[str, StepSpec],
    workflows: Mapping[str, WorkflowSpec],
    wires: Sequence[WireSpec] = (),
) -> tuple[FlattenedStepRef, ...]:
    """Flatten a single step or workflow reference with orthogonal global/scoped wires into ordered leaf steps."""
    reg_errs = validate_workflow_registries(steps, workflows, wires)
    if reg_errs:
        raise YscbError(ErrorCode.CONFIG_INVALID, "; ".join(reg_errs))
    node_id, param = split_step_ref(raw_ref)
    if node_id in steps:
        root = FlattenedStepRef(step_id=node_id, raw_param=param, param_locked=False, spec=steps[node_id])
        return _apply_wires_and_compile_dag(
            label=raw_ref,
            base_steps=(root,),
            outer_param=param,
            broadcast_lock=False,
            active_scopes=frozenset({"*"}),
            steps=steps,
            workflows=workflows,
            wires=wires,
        )
    if node_id in workflows:
        return _expand_workflow_recursive(node_id, param, steps, workflows, wires, ())
    raise _unknown_node_error(node_id, steps, workflows)
