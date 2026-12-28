"""External dev check validator (`agents-workflow.validate_module_contributes`).

Uses Core 2.0 `optional: dev` with local structurally-identical DTO fallback so downstream
workspaces without `dev` installed load `agents-workflow` cleanly with zero hard dependency.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import AggregatedContributes, JsonValue, TaskId
from yscb.agents_workflow.sdk import StepSpec, WireSpec, WorkflowSpec

from ._cli_dtos import (
    DevCheckFinding as DevCheckFinding,
    DevCheckValidatorInput as DevCheckValidatorInput,
    DevCheckValidatorOutput as DevCheckValidatorOutput,
)
from .compiler import DonorCompileOverlay, compile_workspace_bundle
from ._prof import prof_scope
from ._vfs_cache import get_active_module_vfs_cache
from .workflow_dag import (
    STEP_OR_WORKFLOW_ID_RE,
    flatten_workflow_node,
    split_step_ref,
    validate_workflow_registries,
)

_ALLOWED_SKILL_KINDS: Final[frozenset[str]] = frozenset(
    {"command", "protocol", "standard", "manual", "how", "specialist", "meta", "workflow"}
)
_ALLOWED_SKILL_TRIGGERS: Final[frozenset[str]] = frozenset({"explicit", "passive", "hybrid"})


@dataclass(frozen=True, slots=True)
class _CompileContractsReq:
    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class _CompileContractsResp:
    module_id: str
    version: str
    tier: int
    tasks_index: Mapping[str, JsonValue]
    config_schema: Optional[Mapping[str, JsonValue]] = None
    contributes_schema: Optional[Mapping[str, JsonValue]] = None
    compiled_with: str = "core_subprocess"


@dataclass(frozen=True, slots=True)
class _TasksListReq:
    module_id: Optional[str] = None


_COMPILE_CONTRACTS_REF: Final[TaskRef[_CompileContractsReq, _CompileContractsResp]] = TaskRef(
    task_id=TaskId("core.compile_contracts"),
    input_type=_CompileContractsReq,
    output_type=_CompileContractsResp,
)
_TASKS_LIST_REF: Final[TaskRef[_TasksListReq, Mapping[str, JsonValue]]] = TaskRef(
    task_id=TaskId("core.tasks.list"),
    input_type=_TasksListReq,
    output_type=dict,
)


def _collect_known_task_ids(
    ctx: TaskContext,
    target_mod: str,
    source_root_uri: str,
    *,
    need_workspace_tasks: bool = True,
    referenced_task_ids: Optional[frozenset[str]] = None,
    precompiled_tasks_index: Optional[Mapping[str, JsonValue]] = None,
) -> tuple[set[str], Optional[Mapping[str, JsonValue]]]:
    known: set[str] = set()
    donor_tasks_index: Optional[Mapping[str, JsonValue]] = precompiled_tasks_index
    has_donor_index = donor_tasks_index is not None
    if not has_donor_index:
        cc_out = ctx.call(_COMPILE_CONTRACTS_REF, _CompileContractsReq(module_id=target_mod, source_uri=source_root_uri))
        has_donor_index = cc_out.ok and cc_out.value is not None
        if has_donor_index and cc_out.value is not None:
            donor_tasks_index = cc_out.value.tasks_index
    if need_workspace_tasks:
        if donor_tasks_index is not None:
            raw_idx_tasks = donor_tasks_index.get("tasks")
            if isinstance(raw_idx_tasks, (list, tuple)):
                for item in raw_idx_tasks:
                    if isinstance(item, Mapping) and type(item.get("task_id")) is str:
                        known.add(str(item["task_id"]))
        need_ws_list = (
            referenced_task_ids is None
            or not has_donor_index
            or bool(referenced_task_ids - known)
        )
        if need_ws_list:
            tl_out = ctx.call(_TASKS_LIST_REF, _TasksListReq())
            if tl_out.ok and isinstance(tl_out.value, Mapping):
                raw_tasks = tl_out.value.get("tasks")
                if isinstance(raw_tasks, (list, tuple)):
                    for item in raw_tasks:
                        if not isinstance(item, Mapping) or type(item.get("task_id")) is not str:
                            continue
                        if has_donor_index and item.get("module_id") == target_mod:
                            continue
                        known.add(str(item["task_id"]))
    return (known, donor_tasks_index)


@dataclass(frozen=True, slots=True)
class _CachedWorkspaceWorkflowRegs:
    ws_steps: dict[str, StepSpec]
    ws_workflows: dict[str, WorkflowSpec]
    ws_wires: tuple[WireSpec, ...]
    owned_mods: frozenset[str]


def _validate_donor_workflow_contributes(
    ctx: TaskContext,
    module_id: str,
    raw_obj: Mapping[str, JsonValue],
    findings: list[DevCheckFinding],
    *,
    agg: Optional[AggregatedContributes] = None,
) -> None:
    for legacy_key, new_key in (("actions", "steps"), ("composites", "workflows")):
        if legacy_key in raw_obj:
            findings.append(
                DevCheckFinding(
                    "AW_WORKFLOW_INVALID",
                    "CONTRACT",
                    f"Legacy extension point '{legacy_key}' is removed; migrate to '{new_key}'.",
                    0,
                    "contributes/agents-workflow.json",
                    "FAIL",
                )
            )
    raw_steps = raw_obj.get("steps")
    raw_workflows = raw_obj.get("workflows")
    raw_wires = raw_obj.get("wires")
    has_donor_decls = any(isinstance(x, (Mapping, list, tuple)) and x for x in (raw_steps, raw_workflows, raw_wires))

    eff_agg = agg if agg is not None else ctx.load_contributes()
    active_cache = get_active_module_vfs_cache()
    cached_regs: Optional[_CachedWorkspaceWorkflowRegs] = None
    if active_cache is not None and active_cache.decoded_workflow_regs is not None:
        cached_agg, cached_val = active_cache.decoded_workflow_regs
        if cached_agg is eff_agg and isinstance(cached_val, _CachedWorkspaceWorkflowRegs):
            cached_regs = cached_val
    if cached_regs is None:
        ws_steps_d: dict[str, StepSpec] = (
            dict(eff_agg.decode_point("steps", dict[str, StepSpec])) if eff_agg.has_point("steps") else {}
        )
        ws_workflows_d: dict[str, WorkflowSpec] = (
            dict(eff_agg.decode_point("workflows", dict[str, WorkflowSpec])) if eff_agg.has_point("workflows") else {}
        )
        ws_wires_d: tuple[WireSpec, ...] = (
            tuple(eff_agg.decode_point("wires", tuple[WireSpec, ...])) if eff_agg.has_point("wires") else ()
        )
        owned_mods_set: set[str] = set()
        for sid in ws_steps_d:
            origin = eff_agg.provenance.origin_for(f"/steps/{sid}")
            if origin is not None:
                owned_mods_set.update(origin.contributors)
        for wid in ws_workflows_d:
            origin = eff_agg.provenance.origin_for(f"/workflows/{wid}")
            if origin is not None:
                owned_mods_set.update(origin.contributors)
        for idx in range(len(ws_wires_d)):
            origin = eff_agg.provenance.origin_for(f"/wires/{idx}")
            if origin is not None and origin.final_owner:
                owned_mods_set.add(origin.final_owner)
        cached_regs = _CachedWorkspaceWorkflowRegs(
            ws_steps=ws_steps_d,
            ws_workflows=ws_workflows_d,
            ws_wires=ws_wires_d,
            owned_mods=frozenset(owned_mods_set),
        )
        if active_cache is not None:
            active_cache.decoded_workflow_regs = (eff_agg, cached_regs)
    ws_steps = cached_regs.ws_steps
    ws_workflows = cached_regs.ws_workflows
    ws_wires = cached_regs.ws_wires
    if not has_donor_decls and module_id not in cached_regs.owned_mods:
        return
    steps: dict[str, StepSpec] = {}
    removed_steps: set[str] = set()
    for sid, spec in ws_steps.items():
        origin = eff_agg.provenance.origin_for(f"/steps/{sid}")
        if origin is not None and origin.contributors == (module_id,):
            removed_steps.add(sid)
        else:
            steps[sid] = spec
    workflows: dict[str, WorkflowSpec] = {}
    removed_wfs: set[str] = set()
    stripped_chain_wfs: set[str] = set()
    for wid, wspec in ws_workflows.items():
        origin = eff_agg.provenance.origin_for(f"/workflows/{wid}")
        if origin is not None and origin.contributors == (module_id,):
            removed_wfs.add(wid)
        elif origin is not None and module_id in origin.contributors:
            kept_chain: list[str] = []
            stripped_any = False
            for c_idx, step_ref in enumerate(wspec.chain):
                el_origin = eff_agg.provenance.origin_for(f"/workflows/{wid}/chain/{c_idx}")
                if el_origin is not None and el_origin.contributors == (module_id,):
                    stripped_any = True
                else:
                    kept_chain.append(step_ref)
            if stripped_any:
                stripped_chain_wfs.add(wid)
            workflows[wid] = WorkflowSpec(title=wspec.title, summary=wspec.summary, chain=tuple(kept_chain))
        else:
            workflows[wid] = wspec
    merged_wires: list[WireSpec] = []
    for idx, w in enumerate(ws_wires):
        origin = eff_agg.provenance.origin_for(f"/wires/{idx}")
        if origin is None or origin.final_owner != module_id:
            merged_wires.append(w)

    if (
        not has_donor_decls
        and not removed_steps
        and not removed_wfs
        and not stripped_chain_wfs
        and len(merged_wires) == len(ws_wires)
    ):
        return

    donor_wf_ids: list[str] = []
    donor_wires: list[WireSpec] = []
    if isinstance(raw_steps, Mapping):
        for step_id, step_val in raw_steps.items():
            if not isinstance(step_val, Mapping):
                continue
            sid_s = str(step_id)
            removed_steps.discard(sid_s)
            steps[sid_s] = StepSpec(
                title=str(step_val.get("title", "")),
                summary=str(step_val.get("summary", "")),
            )

    if isinstance(raw_workflows, Mapping):
        for wf_id, wf_val in raw_workflows.items():
            if not isinstance(wf_val, Mapping):
                continue
            wid = str(wf_id)
            removed_wfs.discard(wid)
            donor_wf_ids.append(wid)
            raw_chain = wf_val.get("chain")
            chain = tuple(str(x) for x in raw_chain) if isinstance(raw_chain, (list, tuple)) else ()
            prev_wf = workflows.get(wid)
            if prev_wf is not None:
                prev_set = set(prev_wf.chain)
                eff_chain = (*prev_wf.chain, *(x for x in chain if x not in prev_set))
            else:
                eff_chain = chain
            workflows[wid] = WorkflowSpec(
                title=str(wf_val.get("title", prev_wf.title if prev_wf else "")),
                summary=str(wf_val.get("summary", prev_wf.summary if prev_wf else "")),
                chain=eff_chain,
            )

    if isinstance(raw_wires, (list, tuple)):
        for wv in raw_wires:
            if not isinstance(wv, Mapping):
                continue
            raw_after = wv.get("after")
            raw_before = wv.get("before")
            raw_scope = wv.get("scope")
            after_t = tuple(str(x) for x in raw_after) if isinstance(raw_after, (list, tuple)) else ()
            before_t = tuple(str(x) for x in raw_before) if isinstance(raw_before, (list, tuple)) else ()
            scope_t = (
                tuple(str(x) for x in raw_scope)
                if ("scope" in wv and isinstance(raw_scope, (list, tuple)))
                else ("*",)
            )
            spec = WireSpec(step=str(wv.get("step", "")), after=after_t, before=before_t, scope=scope_t)
            donor_wires.append(spec)
            merged_wires.append(spec)

    reg_errs = validate_workflow_registries(steps, workflows, merged_wires)
    if reg_errs:
        for err in reg_errs:
            findings.append(
                DevCheckFinding("AW_WORKFLOW_INVALID", "CONTRACT", err, 0, "contributes/agents-workflow.json", "FAIL")
            )
        return

    targets_to_flatten: list[str] = list(dict.fromkeys(donor_wf_ids))
    has_global_wire = any("*" in w.scope for w in donor_wires)
    if has_global_wire or removed_steps or removed_wfs or stripped_chain_wfs:
        for wid in sorted(workflows.keys()):
            if wid not in targets_to_flatten:
                targets_to_flatten.append(wid)
    for w in donor_wires:
        for sc in w.scope:
            if sc != "*" and sc in workflows and sc not in targets_to_flatten:
                targets_to_flatten.append(sc)
        for anchor in (*w.after, *w.before):
            try:
                a_id, _ = split_step_ref(anchor)
            except YscbError as exc:
                findings.append(
                    DevCheckFinding("AW_WORKFLOW_INVALID", "CONTRACT", exc.detail.message, 0, "contributes/agents-workflow.json", "FAIL")
                )
                continue
            if a_id in steps and a_id not in targets_to_flatten:
                targets_to_flatten.append(a_id)

    for target_node in targets_to_flatten:
        try:
            flatten_workflow_node(target_node, steps, workflows, merged_wires)
        except YscbError as exc:
            findings.append(
                DevCheckFinding(
                    "AW_WORKFLOW_INVALID",
                    "CONTRACT",
                    f"Workflow node '{target_node}' failed validation: {exc.detail.message}",
                    0,
                    "contributes/agents-workflow.json",
                    "FAIL",
                )
            )


def validate_module_aw_contributes(
    ctx: TaskContext,
    req: DevCheckValidatorInput,
) -> DevCheckValidatorOutput:
    """Validate a source module's contributes/agents-workflow.json via dry-run compile & task existence."""
    findings: list[DevCheckFinding] = []
    ctb_uri = SemanticUri.parse(req.source_root_uri).join("contributes").join("agents-workflow.json")
    try:
        raw_obj = json.loads(ctx.vfs.read_text(ctb_uri))
    except FileNotFoundError:
        return DevCheckValidatorOutput()
    except (ValueError, YscbError) as exc:
        return DevCheckValidatorOutput(
            findings=(
                DevCheckFinding(
                    rule_id="AW_CONTRIBUTES_INVALID",
                    category="CONTRACT",
                    message=f"Invalid contributes/agents-workflow.json: {exc}",
                    file_path="contributes/agents-workflow.json",
                    severity="FAIL",
                ),
            )
        )
    if not isinstance(raw_obj, dict):
        return DevCheckValidatorOutput()

    raw_steps = raw_obj.get("steps")
    raw_macros = raw_obj.get("macros")
    referenced_task_ids: set[str] = set()
    if isinstance(raw_steps, Mapping):
        for step_val in raw_steps.values():
            if not isinstance(step_val, Mapping):
                continue
            for hook_k in ("prepare", "on_resume"):
                tid = step_val.get(hook_k)
                if type(tid) is str and tid:
                    referenced_task_ids.add(tid)
            gates = step_val.get("gates")
            if isinstance(gates, (list, tuple)):
                for tid in gates:
                    if type(tid) is str and tid:
                        referenced_task_ids.add(tid)
    if isinstance(raw_macros, Mapping):
        for m_val in raw_macros.values():
            if not isinstance(m_val, Mapping):
                continue
            tid = m_val.get("task")
            if type(tid) is str and tid:
                referenced_task_ids.add(tid)
    need_workspace_tasks = bool(referenced_task_ids)
    with prof_scope(ctx, "Aw/DevValidateCollectTasks"):
        known_tasks, donor_tasks_index = _collect_known_task_ids(
            ctx,
            req.module_id,
            req.source_root_uri,
            need_workspace_tasks=need_workspace_tasks,
            referenced_task_ids=frozenset(referenced_task_ids),
            precompiled_tasks_index=req.tasks_index,
        )
    raw_skills = raw_obj.get("skills")
    if isinstance(raw_skills, Mapping):
        for sid, sval in raw_skills.items():
            if not isinstance(sval, Mapping):
                continue
            if "kind" in sval and sval["kind"] not in _ALLOWED_SKILL_KINDS:
                findings.append(
                    DevCheckFinding(
                        "AW_SKILL_INVALID",
                        "CONTRACT",
                        f"Skill '{sid}' has invalid kind {sval['kind']!r}; allowed: {', '.join(sorted(_ALLOWED_SKILL_KINDS))}.",
                        0,
                        "contributes/agents-workflow.json",
                        "FAIL",
                    )
                )
            if "trigger" in sval and sval["trigger"] not in _ALLOWED_SKILL_TRIGGERS:
                findings.append(
                    DevCheckFinding(
                        "AW_SKILL_INVALID",
                        "CONTRACT",
                        f"Skill '{sid}' has invalid trigger {sval['trigger']!r}; allowed: {', '.join(sorted(_ALLOWED_SKILL_TRIGGERS))}.",
                        0,
                        "contributes/agents-workflow.json",
                        "FAIL",
                    )
                )

    raw_steps = raw_obj.get("steps")
    if isinstance(raw_steps, Mapping):
        for step_id, step_val in raw_steps.items():
            if not isinstance(step_val, Mapping):
                continue
            if STEP_OR_WORKFLOW_ID_RE.match(str(step_id)) is None:
                findings.append(
                    DevCheckFinding(
                        "AW_STEP_ID_INVALID",
                        "CONTRACT",
                        f"Step ID '{step_id}' must match strict lowercase kebab-case '^[a-z0-9][a-z0-9-]*\\.[a-z0-9][a-z0-9-]*$'.",
                        0,
                        "contributes/agents-workflow.json",
                        "FAIL",
                    )
                )
            for hook_k in ("prepare", "on_resume"):
                tid = step_val.get(hook_k)
                if type(tid) is str and tid and known_tasks and tid not in known_tasks:
                    findings.append(
                        DevCheckFinding(
                            "AW_UNKNOWN_TASK",
                            "CONTRACT",
                            f"Step '{step_id}' {hook_k} task '{tid}' is not registered.",
                            0,
                            "contributes/agents-workflow.json",
                            "FAIL",
                        )
                    )
            gates = step_val.get("gates")
            if isinstance(gates, (list, tuple)):
                for tid in gates:
                    if type(tid) is str and tid and known_tasks and tid not in known_tasks:
                        findings.append(
                            DevCheckFinding(
                                "AW_UNKNOWN_TASK",
                                "CONTRACT",
                                f"Step '{step_id}' gate task '{tid}' is not registered.",
                                0,
                                "contributes/agents-workflow.json",
                                "FAIL",
                            )
                        )

    raw_macros = raw_obj.get("macros")
    if isinstance(raw_macros, Mapping):
        for m_name, m_val in raw_macros.items():
            if not isinstance(m_val, Mapping):
                continue
            tid = m_val.get("task")
            if type(tid) is str and tid and known_tasks and tid not in known_tasks:
                findings.append(
                    DevCheckFinding("AW_UNKNOWN_TASK", "CONTRACT", f"Macro '{m_name}' task '{tid}' is not registered.", 0, "contributes/agents-workflow.json", "FAIL")
                )

    preloaded_agg = ctx.load_contributes()
    with prof_scope(ctx, "Aw/DevValidateWorkflowDag"):
        _validate_donor_workflow_contributes(ctx, req.module_id, raw_obj, findings, agg=preloaded_agg)

    overlay = DonorCompileOverlay(
        module_id=req.module_id,
        source_root_uri=req.source_root_uri,
        raw_contributes=raw_obj,
        donor_tasks_index=donor_tasks_index,
    )
    with prof_scope(ctx, "Aw/DevValidateDryCompile"):
        bundle = compile_workspace_bundle(
            ctx,
            donor_overlay=overlay,
            diagnostics_only=True,
            _preloaded_agg=preloaded_agg,
        )
    for diag in bundle.diagnostics:
        sev = "WARN" if diag.severity == "WARN" else "FAIL"
        rule = "AW_ORPHAN_REFERENCE" if diag.call_id.startswith("orphan_ref:") else "AW_COMPILE_DIAGNOSTIC"
        findings.append(
            DevCheckFinding(
                rule_id=rule,
                category="CONTRACT",
                message=diag.message,
                line=diag.line or 0,
                file_path="contributes/agents-workflow.json",
                severity=sev,
            )
        )
    return DevCheckValidatorOutput(findings=tuple(findings))
