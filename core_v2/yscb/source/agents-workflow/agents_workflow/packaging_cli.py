"""Packaging CLI input/output DTOs and handlers for compile, release, target, and list."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
from typing import Annotated, Final, Optional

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
from core.surface.sdk.advanced import JsonValue, TaskId
from yscb.agents_workflow.sdk import AwConfig, TargetSpec

from .builtins_macros import BuiltinMacroContext, _CoreSystemViewWire
from .compiler import (
    _load_locale_key_sets,
    _load_packaging_state,
    compile_workspace_bundle,
)
from .markdown_verifier import _display_uri_rel_to_project
from .releaser import ReleaseReport, materialize_workspace_bundle

RELEASE_LOCK: Final[str] = "agents-workflow:release"
_PROJECT_CONFIG_URI: Final[SemanticUri] = SemanticUri("config", "agents-workflow/config.project.json")


@dataclass(frozen=True, slots=True)
class _CoreConfigSetReq:
    module: str
    key: str
    value: str
    local: bool = False


_CORE_CONFIG_SET_REF: Final[TaskRef[_CoreConfigSetReq, _CoreSystemViewWire]] = TaskRef(
    task_id=TaskId("core.config.set"),
    input_type=_CoreConfigSetReq,
    output_type=_CoreSystemViewWire,
)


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


def build_standalone_macro_context(ctx: TaskContext) -> BuiltinMacroContext:
    """Build a fresh BuiltinMacroContext for standalone @task macro calls."""
    aw_cfg = ctx.load_config(AwConfig)
    state = _load_packaging_state(ctx)
    def_keys, dialect_keys, _diags = _load_locale_key_sets(ctx, state.targets, aw_cfg.release_targets)
    all_skills = frozenset(state.skills.keys())
    eff_names = {sid: sid for sid in all_skills}
    return BuiltinMacroContext(
        ctx=ctx,
        aw_config=aw_cfg,
        tokens=state.tokens,
        inserts=state.inserts,
        insert_owners=state.insert_owners,
        targets=state.targets,
        skills=state.skills,
        live_skills=all_skills,
        eff_skill_names=eff_names,
        locale_def_keys=def_keys,
        locale_dialect_keys=dialect_keys,
    )


def run_compile_cli(ctx: TaskContext, req: CompileCliInput) -> CompileCliOutput:
    """Execute dry-run compilation without modifying disk."""
    bundle = compile_workspace_bundle(ctx, target_filter=req.target)
    errors = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "ERROR"))
    warnings = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "WARN"))
    return CompileCliOutput(
        ok=not errors,
        active_targets=bundle.active_targets,
        artifact_count=len(bundle.artifacts),
        live_skill_count=len(bundle.live_skills),
        errors=errors,
        warnings=warnings,
    )


def run_release_cli(ctx: TaskContext, req: ReleaseCliInput) -> ReleaseReport:
    """Execute 3-tier materialization."""
    return materialize_workspace_bundle(ctx, force=req.force, dry_run=req.dry_run)


def _summarize_target(spec: TargetSpec) -> str:
    parts: list[str] = []
    if spec.description.strip():
        parts.append(spec.description.strip())
    elif spec.dialect:
        parts.append(f"dialect={spec.dialect}")
    meta: list[str] = []
    if spec.skills_dir is not None:
        meta.append(f"skills={spec.skills_dir}")
    if spec.entries:
        meta.append("entries=" + ", ".join(str(e.target) for e in spec.entries))
    if meta:
        parts.append("[" + "; ".join(meta) + "]")
    return " ".join(parts)


def _load_project_release_targets(ctx: TaskContext) -> list[str]:
    """Read release_targets strictly from shared config.project.json without local overrides."""
    default_targets = list(AwConfig().release_targets)
    if not ctx.vfs.exists(_PROJECT_CONFIG_URI):
        return default_targets
    try:
        raw = json.loads(ctx.vfs.read_text(_PROJECT_CONFIG_URI))
    except (ValueError, YscbError):
        return default_targets
    if not isinstance(raw, Mapping) or "release_targets" not in raw:
        return default_targets
    raw_targets = raw.get("release_targets")
    if isinstance(raw_targets, (list, tuple)):
        return [str(t) for t in raw_targets if type(t) is str]
    return default_targets


def run_target_list(ctx: TaskContext) -> TargetListOutput:
    """List active and registered projection targets with descriptions and orphan warnings."""
    aw_cfg = ctx.load_config(AwConfig)
    state = _load_packaging_state(ctx)
    registered = tuple(sorted(state.targets.keys()))
    registered_set = set(registered)
    orphans = tuple(dict.fromkeys(tid for tid in aw_cfg.release_targets if tid not in registered_set))
    descriptions = {tid: _summarize_target(state.targets[tid]) for tid in registered}
    return TargetListOutput(
        active_targets=aw_cfg.release_targets,
        registered_targets=registered,
        orphan_targets=orphans,
        target_descriptions=descriptions,
    )


def run_target_mutate(
    ctx: TaskContext,
    req: TargetMutateInput,
    *,
    action: str,
) -> ReleaseReport:
    """Add, remove, or set release_targets via core.config.set and materialize delta."""
    aw_cfg = ctx.load_config(AwConfig)
    state = _load_packaging_state(ctx)
    if action in ("add", "set"):
        for tid in req.targets:
            if tid not in state.targets:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Unknown release target '{tid}'. Registered: {', '.join(sorted(state.targets.keys()))}.",
                )
    cur = _load_project_release_targets(ctx) if req.project else list(aw_cfg.release_targets)
    if action == "add":
        for tid in req.targets:
            if tid not in cur:
                cur.append(tid)
    elif action == "remove":
        rem = set(req.targets)
        cur = [tid for tid in cur if tid not in rem]
    else:
        seen: set[str] = set()
        next_list: list[str] = []
        for tid in req.targets:
            if tid not in seen:
                seen.add(tid)
                next_list.append(tid)
        cur = next_list

    outcome = ctx.call(
        _CORE_CONFIG_SET_REF,
        _CoreConfigSetReq(
            module="agents-workflow",
            key="release_targets",
            value=json.dumps(cur),
            local=(not req.project),
        ),
    )
    if not outcome.ok:
        msg = outcome.error.message if outcome.error is not None else "core.config.set failed"
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Failed to update release_targets: {msg}")
    return materialize_workspace_bundle(ctx, force=False, dry_run=False)


def run_aw_list(ctx: TaskContext, req: AwListInput) -> AwListOutput:
    """Inspect aggregated skills, standards, templates, slots, macros, or targets."""
    cat = (req.category or "skills").strip().lower()
    state = _load_packaging_state(ctx)
    if cat == "skills":
        bundle = compile_workspace_bundle(ctx)
        rows = [
            f"{sid} -> {bundle.eff_skill_names.get(sid, sid)}"
            + f" [kind={state.skills[sid].kind}, trigger={state.skills[sid].trigger}]"
            + ("" if sid in bundle.live_skills else " [pruned]")
            + (f" — {bundle.skill_descriptions[sid]}" if sid in bundle.skill_descriptions else "")
            for sid in sorted(state.skills.keys())
        ]
        return AwListOutput(
            category="skills",
            items=tuple(rows),
            data={
                "skills": {
                    sid: {
                        "effective_name": bundle.eff_skill_names.get(sid, sid),
                        "kind": state.skills[sid].kind,
                        "trigger": state.skills[sid].trigger,
                        "live": sid in bundle.live_skills,
                        "description": bundle.skill_descriptions.get(sid, ""),
                    }
                    for sid in sorted(state.skills.keys())
                }
            },
        )
    if cat == "standards":
        items = tuple(
            f"{k} -> {_display_uri_rel_to_project(ctx, SemanticUri('standard', f'{k}.md'))} (src: {v.source})"
            for k, v in sorted(state.standards.items())
        )
        return AwListOutput("standards", items, {"standards": sorted(state.standards.keys())})
    if cat == "templates":
        items = tuple(
            f"{k} -> {_display_uri_rel_to_project(ctx, SemanticUri('template', f'{k}.tmpl.md'))} (src: {v.source})"
            for k, v in sorted(state.templates.items())
        )
        return AwListOutput("templates", items, {"templates": sorted(state.templates.keys())})
    if cat == "slots":
        items = tuple(f"{k} — {v.description}" for k, v in sorted(state.tokens.items()))
        return AwListOutput("slots", items, {"slots": sorted(state.tokens.keys())})
    if cat == "macros":
        items = tuple(f"{k} ({v.kind}/{v.stage} -> {v.task.value})" for k, v in sorted(state.macros.items()))
        return AwListOutput("macros", items, {"macros": sorted(state.macros.keys())})
    if cat == "targets":
        aw_cfg = ctx.load_config(AwConfig)
        items = tuple(
            f"{'* ' if k in aw_cfg.release_targets else '  '}{k} ({v.dialect or 'default'})"
            for k, v in sorted(state.targets.items())
        )
        return AwListOutput("targets", items, {"targets": sorted(state.targets.keys()), "active": list(aw_cfg.release_targets)})
    raise YscbError(
        ErrorCode.CONFIG_INVALID,
        f"Unknown list category '{cat}'. Expected one of: skills, standards, templates, slots, macros, targets.",
    )
