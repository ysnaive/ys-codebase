"""Workflow DAG flattener, Composite@{param} broadcast resolver, and static validation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import difflib
from typing import Optional

from core.surface.sdk import (
    DagCycleError,
    DagNodeSpec,
    ErrorCode,
    YscbError,
    compile_dag,
)
from yscb.agents_workflow.sdk import ActionNodeSpec, CompositeNodeSpec


@dataclass(frozen=True, slots=True)
class FlattenedStepRef:
    """Single flattened leaf action node produced by expanding an action or composite reference."""

    action_id: str
    raw_param: Optional[str]
    param_locked: bool
    spec: ActionNodeSpec


def split_node_ref(raw_ref: str) -> tuple[str, Optional[str]]:
    """Split `{node_id}` or `{node_id}@{param}` at the first `@` character."""
    clean = raw_ref.strip()
    if not clean:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Workflow node reference cannot be empty.")
    if "@" not in clean:
        return (clean, None)
    node_id, param = clean.split("@", 1)
    if not node_id or not param or any(ch.isspace() or ch == "`" for ch in param):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed workflow node reference {raw_ref!r}: param must be non-empty single-line text without whitespace or backticks.",
        )
    return (node_id, param)


def validate_workflow_registries(
    actions: Mapping[str, ActionNodeSpec],
    composites: Mapping[str, CompositeNodeSpec],
) -> list[str]:
    """Validate base IDs contain no '@' and actions/composites namespaces are disjoint."""
    errors: list[str] = []
    for aid in sorted(actions.keys()):
        if "@" in aid:
            errors.append(f"Action node ID '{aid}' must not contain '@'.")
    for cid in sorted(composites.keys()):
        if "@" in cid:
            errors.append(f"Composite node ID '{cid}' must not contain '@'.")
        if cid in actions:
            errors.append(f"Workflow node ID '{cid}' collides across both 'actions' and 'composites'.")
    return errors


def _unknown_node_error(
    node_id: str,
    actions: Mapping[str, ActionNodeSpec],
    composites: Mapping[str, CompositeNodeSpec],
) -> YscbError:
    all_ids = sorted((*actions.keys(), *composites.keys()))
    matches = difflib.get_close_matches(node_id, all_ids, n=3)
    hint = f"Did you mean: {', '.join(matches)}?" if matches else f"Available nodes: {', '.join(all_ids)}."
    return YscbError(
        ErrorCode.CONFIG_INVALID,
        f"Unknown workflow node '{node_id}'.",
        remediation=hint,
    )


def _expand_composite_recursive(
    comp_id: str,
    outer_param: Optional[str],
    actions: Mapping[str, ActionNodeSpec],
    composites: Mapping[str, CompositeNodeSpec],
    stack: tuple[str, ...],
) -> tuple[FlattenedStepRef, ...]:
    if comp_id in stack:
        cycle_path = " -> ".join((*stack[stack.index(comp_id) :], comp_id))
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Composite workflow nesting cycle detected: {cycle_path}.")
    comp = composites[comp_id]
    next_stack = (*stack, comp_id)

    expanded_chain: list[FlattenedStepRef] = []
    for item_ref in comp.chain:
        item_id, item_param = split_node_ref(item_ref)
        eff_param = item_param if item_param is not None else outer_param
        is_locked = (item_param is not None) or (outer_param is not None)
        if item_id in actions:
            expanded_chain.append(
                FlattenedStepRef(action_id=item_id, raw_param=eff_param, param_locked=is_locked, spec=actions[item_id])
            )
        elif item_id in composites:
            expanded_chain.extend(
                _expand_composite_recursive(item_id, eff_param, actions, composites, next_stack)
            )
        else:
            raise _unknown_node_error(item_id, actions, composites)

    wired_refs: dict[str, FlattenedStepRef] = {}
    base_order: dict[str, int] = {}
    after_edges: dict[str, set[str]] = {}
    before_edges: dict[str, set[str]] = {}

    def _key_of(step: FlattenedStepRef) -> str:
        return f"{step.action_id}@{step.raw_param}" if step.raw_param is not None else step.action_id

    for idx, st in enumerate(expanded_chain):
        k = _key_of(st)
        if k in wired_refs:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Duplicate flattened step instance '{k}' inside composite '{comp_id}'.",
            )
        wired_refs[k] = st
        base_order[k] = idx
        after_edges[k] = set()
        before_edges[k] = set()
        if idx > 0:
            prev_k = _key_of(expanded_chain[idx - 1])
            after_edges[k].add(prev_k)

    def _resolve_wire_target(raw_t: str) -> str:
        t_id, t_p = split_node_ref(raw_t)
        if t_p is not None:
            cand = f"{t_id}@{t_p}"
            if cand in wired_refs:
                return cand
        if outer_param is not None:
            cand_b = f"{t_id}@{outer_param}"
            if cand_b in wired_refs:
                return cand_b
        if t_id in wired_refs:
            return t_id
        for k in wired_refs:
            if k == t_id or k.startswith(f"{t_id}@"):
                return k
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Composite '{comp_id}' wire references unknown node '{raw_t}'.")

    for w_idx, (w_raw, w_spec) in enumerate(comp.wires.items()):
        w_id, w_p = split_node_ref(w_raw)
        eff_p = w_p if w_p is not None else outer_param
        w_key = f"{w_id}@{eff_p}" if eff_p is not None else w_id
        if w_key not in wired_refs:
            if w_id not in actions:
                raise _unknown_node_error(w_id, actions, composites)
            wired_refs[w_key] = FlattenedStepRef(
                action_id=w_id, raw_param=eff_p, param_locked=(eff_p is not None), spec=actions[w_id]
            )
            base_order[w_key] = len(expanded_chain) + w_idx
            after_edges[w_key] = set()
            before_edges[w_key] = set()
        for aft in w_spec.after:
            after_edges[w_key].add(_resolve_wire_target(aft))
        for bef in w_spec.before:
            before_edges[w_key].add(_resolve_wire_target(bef))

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
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Composite '{comp_id}' contains a DAG cycle: {exc}.") from exc
    return tuple(wired_refs[k] for k in compiled.order)


def flatten_workflow_node(
    raw_ref: str,
    actions: Mapping[str, ActionNodeSpec],
    composites: Mapping[str, CompositeNodeSpec],
) -> tuple[FlattenedStepRef, ...]:
    """Flatten a single action or composite reference (with optional @{param} broadcast) into ordered leaf steps."""
    reg_errs = validate_workflow_registries(actions, composites)
    if reg_errs:
        raise YscbError(ErrorCode.CONFIG_INVALID, "; ".join(reg_errs))
    node_id, param = split_node_ref(raw_ref)
    if node_id in actions:
        return (FlattenedStepRef(action_id=node_id, raw_param=param, param_locked=False, spec=actions[node_id]),)
    if node_id in composites:
        return _expand_composite_recursive(node_id, param, actions, composites, ())
    raise _unknown_node_error(node_id, actions, composites)
