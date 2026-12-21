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
from core.surface.sdk.advanced import JsonValue, TaskId

from .compiler import DonorCompileOverlay, compile_workspace_bundle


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


@dataclass(frozen=True, slots=True)
class DevCheckValidatorOutput:
    """Wire-compatible mirror of dev.sdk.CheckValidatorOutput."""

    findings: tuple[DevCheckFinding, ...] = ()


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


def _collect_known_task_ids(ctx: TaskContext, target_mod: str, source_root_uri: str) -> set[str]:
    known: set[str] = set()
    tl_out = ctx.call(_TASKS_LIST_REF, _TasksListReq())
    if tl_out.ok and isinstance(tl_out.value, Mapping):
        raw_tasks = tl_out.value.get("tasks")
        if isinstance(raw_tasks, (list, tuple)):
            for item in raw_tasks:
                if isinstance(item, Mapping) and type(item.get("task_id")) is str:
                    known.add(str(item["task_id"]))
    cc_out = ctx.call(_COMPILE_CONTRACTS_REF, _CompileContractsReq(module_id=target_mod, source_uri=source_root_uri))
    if cc_out.ok and cc_out.value is not None:
        raw_idx_tasks = cc_out.value.tasks_index.get("tasks")
        if isinstance(raw_idx_tasks, (list, tuple)):
            for item in raw_idx_tasks:
                if isinstance(item, Mapping) and type(item.get("task_id")) is str:
                    known.add(str(item["task_id"]))
    return known


def validate_module_aw_contributes(
    ctx: TaskContext,
    req: DevCheckValidatorInput,
) -> DevCheckValidatorOutput:
    """Validate a source module's contributes/agents-workflow.json via dry-run compile & task existence."""
    findings: list[DevCheckFinding] = []
    ctb_uri = SemanticUri.parse(req.source_root_uri).join("contributes").join("agents-workflow.json")
    if not ctx.vfs.exists(ctb_uri):
        return DevCheckValidatorOutput()
    try:
        raw_obj = json.loads(ctx.vfs.read_text(ctb_uri))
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

    known_tasks = _collect_known_task_ids(ctx, req.module_id, req.source_root_uri)
    raw_actions = raw_obj.get("actions")
    if isinstance(raw_actions, Mapping):
        for act_id, act_val in raw_actions.items():
            if not isinstance(act_val, Mapping):
                continue
            if "@" in str(act_id):
                findings.append(
                    DevCheckFinding("AW_ACTION_ID_INVALID", "CONTRACT", f"Action ID '{act_id}' cannot contain '@'.", 0, "contributes/agents-workflow.json", "FAIL")
                )
            for hook_k in ("prepare", "on_resume"):
                tid = act_val.get(hook_k)
                if type(tid) is str and tid and known_tasks and tid not in known_tasks:
                    findings.append(
                        DevCheckFinding("AW_UNKNOWN_TASK", "CONTRACT", f"Action '{act_id}' {hook_k} task '{tid}' is not registered.", 0, "contributes/agents-workflow.json", "FAIL")
                    )
            gates = act_val.get("gates")
            if isinstance(gates, (list, tuple)):
                for tid in gates:
                    if type(tid) is str and tid and known_tasks and tid not in known_tasks:
                        findings.append(
                            DevCheckFinding("AW_UNKNOWN_TASK", "CONTRACT", f"Action '{act_id}' gate task '{tid}' is not registered.", 0, "contributes/agents-workflow.json", "FAIL")
                        )

    overlay = DonorCompileOverlay(module_id=req.module_id, source_root_uri=req.source_root_uri, raw_contributes=raw_obj)
    bundle = compile_workspace_bundle(ctx, donor_overlay=overlay)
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
