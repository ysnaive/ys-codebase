"""Implementations of the 8 self-contributed agents-workflow 2.0 compiler macros."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import JsonValue, TaskId
from yscb.agents_workflow.sdk import (
    AwConfig,
    InsertSpec,
    MacroCallItem,
    MacroDiagnostic,
    MacroEvalRequest,
    MacroEvalResult,
    MacroLiteral,
    MacroSpanBranch,
    SkillSpec,
    TargetSpec,
    TokenSpec,
)

_CORE_CONFIG_INSPECT_TASK: Final[TaskId] = TaskId("core.config.inspect")


@dataclass(frozen=True, slots=True)
class _CoreConfigInspectReq:
    module: str


@dataclass(frozen=True, slots=True)
class _CoreSystemViewWire:
    summary: str
    data: Mapping[str, JsonValue] = field(default_factory=dict)
    code: int = 0


_CORE_CONFIG_INSPECT_REF: Final[TaskRef[_CoreConfigInspectReq, _CoreSystemViewWire]] = TaskRef(
    task_id=_CORE_CONFIG_INSPECT_TASK,
    input_type=_CoreConfigInspectReq,
    output_type=_CoreSystemViewWire,
)


@dataclass(slots=True)
class BuiltinMacroContext:
    """Per-compile-run read-only state & caches shared across the 8 built-in macros."""

    ctx: TaskContext
    aw_config: AwConfig
    tokens: Mapping[str, TokenSpec]
    inserts: tuple[InsertSpec, ...]
    insert_owners: tuple[str, ...]
    targets: Mapping[str, TargetSpec]
    skills: Mapping[str, SkillSpec]
    live_skills: frozenset[str]
    eff_skill_names: Mapping[str, str]
    locale_def_keys: frozenset[str]
    locale_dialect_keys: Mapping[str, frozenset[str]]
    installed_cache: dict[str, bool] = field(default_factory=dict)
    config_cache: dict[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]] = field(
        default_factory=dict
    )
    phys_cache: dict[str, Optional[str]] = field(default_factory=dict)
    donor_uri_remap: Optional[tuple[str, SemanticUri]] = None


def _is_module_installed(mctx: BuiltinMacroContext, mod_id: str) -> bool:
    cached = mctx.installed_cache.get(mod_id)
    if cached is not None:
        return cached
    if mod_id == "core":
        mctx.installed_cache[mod_id] = True
        return True
    try:
        exists = mctx.ctx.vfs.exists(SemanticUri("module", f"{mod_id}/manifest.json"))
    except (ValueError, YscbError):
        exists = False
    mctx.installed_cache[mod_id] = exists
    return exists


def _inspect_module_config(
    mctx: BuiltinMacroContext, mod_id: str
) -> tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]:
    cached = mctx.config_cache.get(mod_id)
    if cached is not None:
        return cached
    outcome = mctx.ctx.call(_CORE_CONFIG_INSPECT_REF, _CoreConfigInspectReq(module=mod_id))
    if not outcome.ok or outcome.value is None:
        res: tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]] = ({}, None)
        mctx.config_cache[mod_id] = res
        return res
    data = outcome.value.data
    raw_eff = data.get("effective")
    raw_sc = data.get("schema")
    eff_map: Mapping[str, JsonValue] = raw_eff if isinstance(raw_eff, Mapping) else {}
    sc_map: Optional[Mapping[str, JsonValue]] = raw_sc if isinstance(raw_sc, Mapping) else None
    res = (eff_map, sc_map)
    mctx.config_cache[mod_id] = res
    return res


def _deref_schema(
    node: Mapping[str, JsonValue],
    defs: Mapping[str, JsonValue],
) -> Mapping[str, JsonValue]:
    cur: Mapping[str, JsonValue] = node
    for _ in range(12):
        ref = cur.get("$ref")
        if type(ref) is not str or not ref.startswith("#/$defs/"):
            break
        def_key = ref[len("#/$defs/") :]
        target = defs.get(def_key)
        if not isinstance(target, Mapping):
            break
        cur = target
    any_of = cur.get("anyOf")
    if isinstance(any_of, (list, tuple)):
        non_null = [b for b in any_of if isinstance(b, Mapping) and b.get("type") != "null"]
        if len(non_null) == 1:
            return _deref_schema(non_null[0], defs)
    return cur


def _lookup_schema_property(
    schema: Mapping[str, JsonValue],
    dotted_key: str,
) -> tuple[Optional[Mapping[str, JsonValue]], Optional[str]]:
    raw_defs = schema.get("$defs")
    defs: Mapping[str, JsonValue] = raw_defs if isinstance(raw_defs, Mapping) else {}
    cur = _deref_schema(schema, defs)
    for seg in dotted_key.split("."):
        props = cur.get("properties")
        if not isinstance(props, Mapping) or seg not in props:
            return (None, f"Unknown config key '{dotted_key}' (missing segment '{seg}' in config.schema.json).")
        child = props[seg]
        if not isinstance(child, Mapping):
            return (None, f"Invalid schema node for config key '{dotted_key}'.")
        cur = _deref_schema(child, defs)
    if cur.get("writeOnly") is True or cur.get("x-yscb-secret") is True:
        return (None, f"Config key '{dotted_key}' is a secret_field and cannot be referenced in @{{if}}.")
    return (cur, None)


def _lookup_effective_value(eff: Mapping[str, JsonValue], dotted_key: str) -> tuple[bool, JsonValue]:
    cur: JsonValue = dict(eff)
    for seg in dotted_key.split("."):
        if not isinstance(cur, Mapping) or seg not in cur:
            return (False, None)
        cur = cur[seg]
    return (True, cur)


def eval_macro_ignore(req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 1 ignore span macro: erase maintainer notes completely."""
    return MacroEvalResult(values={it.call_id: "" for it in req.items})


def eval_macro_literal(req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 literal span macro: strip outer markers and preserve inner text verbatim."""
    vals: dict[str, str] = {}
    for it in req.items:
        vals[it.call_id] = it.branches[0].raw_body if it.branches else ""
    return MacroEvalResult(values=vals)


def _is_table_row_block(text: str) -> bool:
    lines = [ln.lstrip() for ln in text.splitlines() if ln.strip()]
    return bool(lines) and all(ln.startswith("|") for ln in lines)


def _join_slot_parts(parts: list[str]) -> str:
    non_empty = [p for p in parts if p != ""]
    if len(non_empty) <= 1:
        return non_empty[0] if non_empty else ""
    out: list[str] = [non_empty[0]]
    prev_table = _is_table_row_block(non_empty[0])
    for part in non_empty[1:]:
        cur_table = _is_table_row_block(part)
        out.append("\n" if (prev_table and cur_table) else "\n\n")
        out.append(part)
        prev_table = cur_table
    return "".join(out)


def eval_macro_slot(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 1 slot macro: assemble static inserts in above -> replace -> below topological order."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    for it in req.items:
        tok = str(it.args[0]) if it.args else str(it.kwargs.get("token", ""))
        if tok not in mctx.tokens:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Unknown slot token '{tok}'.",
                    fix_hint="Declare this token in 'tokens' before referencing it with @{slot}(...).",
                )
            )
            continue
        mod_replaces: list[tuple[int, InsertSpec]] = []
        proj_replaces: list[tuple[int, InsertSpec]] = []
        aboves: list[tuple[int, InsertSpec]] = []
        belows: list[tuple[int, InsertSpec]] = []
        for idx, ins in enumerate(mctx.inserts):
            if ins.token != tok:
                continue
            owner = mctx.insert_owners[idx] if idx < len(mctx.insert_owners) else "module"
            if ins.mode == "replace":
                if owner == "project":
                    proj_replaces.append((idx, ins))
                else:
                    mod_replaces.append((idx, ins))
            elif ins.mode == "above":
                aboves.append((idx, ins))
            else:
                belows.append((idx, ins))
        if len(mod_replaces) >= 2:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Conflicting module-level mode='replace' inserts on slot '{tok}' ({len(mod_replaces)}).",
                    fix_hint="Keep at most one module-level replace insert per token.",
                )
            )
            continue
        if len(proj_replaces) >= 2:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Conflicting project-level mode='replace' inserts on slot '{tok}' ({len(proj_replaces)}).",
                    fix_hint="Keep at most one project-level replace insert per token.",
                )
            )
            continue
        chosen = proj_replaces if proj_replaces else (aboves + mod_replaces + belows)
        parts: list[str] = []
        ok_all = True
        for _idx, ins in chosen:
            if (ins.uri is None) == (ins.const is None):
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=it.line,
                        message=f"InsertSpec on slot '{tok}' must set exactly one of 'uri' or 'const'.",
                    )
                )
                ok_all = False
                break
            if ins.const is not None:
                parts.append(ins.const)
            elif ins.uri is not None:
                if not mctx.ctx.vfs.exists(ins.uri):
                    diags.append(
                        MacroDiagnostic(
                            call_id=it.call_id,
                            line=it.line,
                            message=f"Slot '{tok}' insert URI not found: '{ins.uri}'.",
                        )
                    )
                    ok_all = False
                    break
                parts.append(mctx.ctx.vfs.read_text(ins.uri).rstrip("\n"))
        if ok_all:
            vals[it.call_id] = _join_slot_parts(parts)
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def eval_macro_include(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 1 include macro: inline a VFS Markdown fragment."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    for it in req.items:
        raw_uri = str(it.args[0]) if it.args else str(it.kwargs.get("uri", ""))
        try:
            parsed = SemanticUri.parse(raw_uri)
        except ValueError as exc:
            diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Invalid include URI {raw_uri!r}: {exc}"))
            continue
        if mctx.donor_uri_remap is not None and parsed.scheme == "module":
            d_mod, d_root = mctx.donor_uri_remap
            if parsed.rel_path == d_mod:
                parsed = d_root
            elif parsed.rel_path.startswith(f"{d_mod}/"):
                parsed = d_root.join(parsed.rel_path[len(d_mod) + 1 :])
            elif parsed.rel_path.startswith("@/"):
                parsed = d_root.join(parsed.rel_path[2:])
        if not mctx.ctx.vfs.exists(parsed):
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Included URI not found: '{parsed}'.",
                    fix_hint="Verify the module:// or config:// path exists.",
                )
            )
            continue
        vals[it.call_id] = mctx.ctx.vfs.read_text(parsed).rstrip("\n")
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def _eval_if_branch_condition(
    mctx: BuiltinMacroContext,
    item: MacroCallItem,
    branch: MacroSpanBranch,
) -> tuple[bool, Optional[MacroDiagnostic]]:
    if branch.args:
        return (
            False,
            MacroDiagnostic(
                call_id=item.call_id,
                line=branch.line,
                message=f"@{{if.{branch.clause}}} only accepts keyword arguments (target/module/has_skill/config/value/expect).",
            ),
        )
    allowed = {"target", "module", "has_skill", "config", "value", "expect"}
    for k in branch.kwargs.keys():
        if k not in allowed:
            return (
                False,
                MacroDiagnostic(
                    call_id=item.call_id,
                    line=branch.line,
                    message=f"@{{if.{branch.clause}}} unknown keyword parameter '{k}'.",
                ),
            )
    target_v = branch.kwargs.get("target", "")
    module_v = branch.kwargs.get("module", "")
    has_skill_v = branch.kwargs.get("has_skill", "")
    config_v = branch.kwargs.get("config", "")
    value_v: MacroLiteral = branch.kwargs.get("value", True)
    expect_v = branch.kwargs.get("expect", True)
    if type(target_v) is not str or type(module_v) is not str or type(has_skill_v) is not str or type(config_v) is not str:
        return (
            False,
            MacroDiagnostic(call_id=item.call_id, line=branch.line, message="target/module/has_skill/config must be str."),
        )
    if type(expect_v) is not bool:
        return (False, MacroDiagnostic(call_id=item.call_id, line=branch.line, message="expect must be bool."))

    checks: list[bool] = []
    if target_v:
        checks.append(target_v in item.active_targets)
    if module_v:
        checks.append(_is_module_installed(mctx, module_v))
    if has_skill_v:
        checks.append(has_skill_v in mctx.live_skills)
    if config_v:
        if ":" not in config_v:
            return (
                False,
                MacroDiagnostic(
                    call_id=item.call_id,
                    line=branch.line,
                    message=f"@{{if}} config '{config_v}' must include mandatory '<module>:<dotted.key>' prefix.",
                    fix_hint="Write config=\"<module>:<dotted.key>\" with explicit module prefix.",
                ),
            )
        mod_id, dotted_key = config_v.split(":", 1)
        if not mod_id or not dotted_key:
            return (
                False,
                MacroDiagnostic(call_id=item.call_id, line=branch.line, message=f"Malformed config key '{config_v}'."),
            )
        if not _is_module_installed(mctx, mod_id):
            checks.append(False)
        else:
            eff_map, schema_map = _inspect_module_config(mctx, mod_id)
            if schema_map is None:
                return (
                    False,
                    MacroDiagnostic(
                        call_id=item.call_id,
                        line=branch.line,
                        message=f"Installed module '{mod_id}' has no Config Schema for '{config_v}'.",
                    ),
                )
            prop_sc, err_msg = _lookup_schema_property(schema_map, dotted_key)
            if err_msg is not None or prop_sc is None:
                return (False, MacroDiagnostic(call_id=item.call_id, line=branch.line, message=err_msg or "Invalid config key."))
            raw_enum = prop_sc.get("enum")
            if isinstance(raw_enum, (list, tuple)):
                if not any(type(ev) is type(value_v) and ev == value_v for ev in raw_enum):
                    return (
                        False,
                        MacroDiagnostic(
                            call_id=item.call_id,
                            line=branch.line,
                            message=f"Value {value_v!r} is not in allowed enum {list(raw_enum)!r} for '{config_v}'.",
                        ),
                    )
            found, actual = _lookup_effective_value(eff_map, dotted_key)
            checks.append(found and type(actual) is type(value_v) and actual == value_v)

    if not checks:
        return (
            False,
            MacroDiagnostic(
                call_id=item.call_id,
                line=branch.line,
                message=f"@{{if.{branch.clause}}} requires at least one of target/module/has_skill/config.",
            ),
        )
    matched = all(checks)
    return (matched if expect_v else (not matched), None)


def eval_macro_if(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 conditional span macro supporting if.begin / if.elif / if.else / if.end."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    for it in req.items:
        seen_else = False
        valid_struct = True
        for idx, br in enumerate(it.branches):
            if idx == 0 and br.clause != "begin":
                diags.append(MacroDiagnostic(call_id=it.call_id, line=br.line, message="First branch must be 'if.begin'."))
                valid_struct = False
                break
            if idx > 0 and br.clause not in ("elif", "else"):
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=br.line,
                        message=f"Unsupported intermediate clause '@{{if.{br.clause}}}'; expected 'if.elif' or 'if.else'.",
                    )
                )
                valid_struct = False
                break
            if seen_else:
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=br.line,
                        message=f"Clause '@{{if.{br.clause}}}' cannot follow '@{{if.else}}'.",
                    )
                )
                valid_struct = False
                break
            if br.clause == "else":
                seen_else = True
                if br.args or br.kwargs:
                    diags.append(
                        MacroDiagnostic(
                            call_id=it.call_id,
                            line=br.line,
                            message="'@{if.else}()' does not accept any arguments.",
                        )
                    )
                    valid_struct = False
                    break
        if not valid_struct:
            continue

        chosen_body = ""
        had_err = False
        for br in it.branches:
            if br.clause == "else":
                chosen_body = br.raw_body
                break
            ok_cond, c_diag = _eval_if_branch_condition(mctx, it, br)
            if c_diag is not None:
                diags.append(c_diag)
                had_err = True
                break
            if ok_cond:
                chosen_body = br.raw_body
                break
        if not had_err:
            vals[it.call_id] = chosen_body
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def _uri_to_posix_phys(mctx: BuiltinMacroContext, uri: SemanticUri) -> Optional[str]:
    key = str(uri)
    if key in mctx.phys_cache:
        return mctx.phys_cache[key]
    try:
        hp = mctx.ctx.vfs.try_get_physical_path(uri)
    except (ValueError, YscbError):
        hp = None
    norm = str(hp).replace("\\", "/") if hp is not None else None
    mctx.phys_cache[key] = norm
    return norm


def _resolve_base_phys(mctx: BuiltinMacroContext, item: MacroCallItem, base_raw: str) -> Optional[str]:
    if base_raw == ".":
        if item.output_uri is not None:
            parent_uri = item.output_uri.parent
            return _uri_to_posix_phys(mctx, parent_uri)
        return _uri_to_posix_phys(mctx, SemanticUri.parse("project://"))
    try:
        parsed_base = SemanticUri.parse(base_raw)
    except ValueError:
        return None
    return _uri_to_posix_phys(mctx, parsed_base)


def _compute_rel_posix(target_phys: str, base_phys: str) -> str:
    t_parts = [p for p in PurePosixPath(target_phys.replace("\\", "/")).parts if p not in ("", ".")]
    b_parts = [p for p in PurePosixPath(base_phys.replace("\\", "/")).parts if p not in ("", ".")]
    common = 0
    limit = min(len(t_parts), len(b_parts))
    while common < limit and t_parts[common] == b_parts[common]:
        common += 1
    up = [".."] * (len(b_parts) - common)
    down = t_parts[common:]
    joined = "/".join((*up, *down))
    return joined if joined else "."


def _skill_subpath_exists(mctx: BuiltinMacroContext, skill_id: str, sub_rel: str) -> bool:
    sspec = mctx.skills.get(skill_id)
    if sspec is None:
        return False
    clean_rel = sub_rel.strip("/")
    if not clean_rel:
        return True
    if clean_rel == "SKILL.md":
        return sspec.source is not None and mctx.ctx.vfs.exists(sspec.source.join("SKILL.md"))
    for prefix, mounted in (
        ("references", sspec.references),
        ("scripts", sspec.scripts),
        ("assets", sspec.assets),
    ):
        if clean_rel == prefix:
            if mounted:
                return True
            return sspec.source is not None and mctx.ctx.vfs.exists(sspec.source.join(prefix))
        if clean_rel.startswith(f"{prefix}/"):
            key = clean_rel[len(prefix) + 1 :]
            if key in mounted and mctx.ctx.vfs.exists(mounted[key]):
                return True
    if sspec.source is not None:
        try:
            if mctx.ctx.vfs.exists(sspec.source.join(clean_rel)):
                return True
        except (ValueError, YscbError):
            return False
    return False


def eval_macro_path(
    mctx: BuiltinMacroContext,
    req: MacroEvalRequest,
    *,
    known_standards: frozenset[str] = frozenset(),
    known_templates: frozenset[str] = frozenset(),
) -> MacroEvalResult:
    """Stage 2 path macro: resolve VFS and logical skill:// URIs to POSIX relative paths."""
    vals: dict[str, str] = {}
    per_target: dict[str, dict[str, str]] = {}
    diags: list[MacroDiagnostic] = []

    for it in req.items:
        raw_uri = str(it.args[0]) if it.args else str(it.kwargs.get("uri", ""))
        base_raw = str(it.args[1]) if len(it.args) >= 2 else str(it.kwargs.get("base", "project://"))
        base_phys = _resolve_base_phys(mctx, it, base_raw)
        if base_phys is None:
            diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Cannot resolve base URI {base_raw!r}."))
            continue

        if raw_uri.startswith("skill://"):
            rest = raw_uri[len("skill://") :].strip("/")
            parts = rest.split("/", 1)
            skill_id = parts[0]
            sub_rel = parts[1] if len(parts) > 1 else ""
            if skill_id not in mctx.live_skills:
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=it.line,
                        message=f"@{{path}} references unknown or empty-pruned skill '{skill_id}'.",
                        fix_hint="Guard optional skill paths with @{if.begin}(has_skill=...).",
                    )
                )
                continue
            if sub_rel and not _skill_subpath_exists(mctx, skill_id, sub_rel):
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=it.line,
                        message=f"Dead skill sub-path '{raw_uri}' (not found in skill '{skill_id}').",
                        fix_hint=f"Verify '{sub_rel}' exists in skill '{skill_id}' source or mounted references/scripts/assets.",
                    )
                )
                continue
            eff_name = mctx.eff_skill_names.get(skill_id, skill_id)
            t_map: dict[str, str] = {}
            for tid in it.active_targets:
                tspec = mctx.targets.get(tid)
                if tspec is None or tspec.skills_dir is None:
                    continue
                target_u = tspec.skills_dir.join(eff_name)
                if sub_rel:
                    target_u = target_u.join(sub_rel)
                t_phys = _uri_to_posix_phys(mctx, target_u)
                if t_phys is not None:
                    t_map[tid] = _compute_rel_posix(t_phys, base_phys)
            if not t_map:
                diags.append(
                    MacroDiagnostic(
                        call_id=it.call_id,
                        line=it.line,
                        message=f"No active target with skills_dir to resolve '{raw_uri}'.",
                    )
                )
                continue
            per_target[it.call_id] = t_map
            continue

        try:
            parsed_u = SemanticUri.parse(raw_uri)
        except ValueError as exc:
            diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Invalid URI {raw_uri!r}: {exc}"))
            continue

        if parsed_u.scheme == "standard":
            if parsed_u.rel_path and known_standards and parsed_u.rel_path not in known_standards:
                diags.append(
                    MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unknown standard asset '{raw_uri}'.")
                )
                continue
            backing_u = SemanticUri("storage.local", f"agents-workflow/published/standards/{parsed_u.rel_path}".rstrip("/"))
            t_phys = _uri_to_posix_phys(mctx, backing_u)
        elif parsed_u.scheme == "template":
            if parsed_u.rel_path and known_templates and parsed_u.rel_path not in known_templates:
                diags.append(
                    MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unknown template asset '{raw_uri}'.")
                )
                continue
            backing_u = SemanticUri("storage.local", f"agents-workflow/published/templates/{parsed_u.rel_path}".rstrip("/"))
            t_phys = _uri_to_posix_phys(mctx, backing_u)
        else:
            t_phys = _uri_to_posix_phys(mctx, parsed_u)
            if t_phys is None:
                diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unresolvable URI '{raw_uri}'."))
                continue
            if parsed_u.scheme in ("module", "config") and parsed_u.rel_path and not mctx.ctx.vfs.exists(parsed_u):
                diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Dead asset URI '{raw_uri}'."))
                continue

        if t_phys is None:
            diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unresolvable URI '{raw_uri}'."))
            continue
        vals[it.call_id] = _compute_rel_posix(t_phys, base_phys)

    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))


def eval_macro_locale(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 locale macro: validate key existence and translate per target dialect chain."""
    vals: dict[str, str] = {}
    per_target: dict[str, dict[str, str]] = {}
    diags: list[MacroDiagnostic] = []
    for it in req.items:
        key = str(it.args[0]) if it.args else str(it.kwargs.get("key", ""))
        if mctx.locale_def_keys and key not in mctx.locale_def_keys:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Unknown locale key '{key}' (not declared in locales/definition.json).",
                    fix_hint="Declare the key in locales/definition.json and all active nouns-*.json bundles.",
                )
            )
            continue
        params: dict[str, object] = {k: v for k, v in it.kwargs.items() if k != "key"}
        if not it.active_targets:
            chain = (mctx.aw_config.language,) if mctx.aw_config.language else ()
            vals[it.call_id] = mctx.ctx.locale.translate(key, chain=chain, params=params or None)
            continue
        t_map: dict[str, str] = {}
        for tid in it.active_targets:
            tspec = mctx.targets.get(tid)
            dialect = tspec.dialect if tspec is not None else ""
            chain = tuple(seg for seg in (dialect, mctx.aw_config.language) if seg)
            translated = mctx.ctx.locale.translate(key, chain=chain, params=params or None)
            t_map[tid] = translated
        per_target[it.call_id] = t_map
    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))


def eval_macro_skill(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 skill macro: resolve effective affixed skill ID and host trigger syntax."""
    vals: dict[str, str] = {}
    per_target: dict[str, dict[str, str]] = {}
    diags: list[MacroDiagnostic] = []
    for it in req.items:
        skill_id = str(it.args[0]) if it.args else str(it.kwargs.get("id", ""))
        raw_flag = bool(it.args[1]) if len(it.args) >= 2 else bool(it.kwargs.get("raw", False))
        if skill_id not in mctx.live_skills:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"@{{skill}} references unknown or empty-pruned skill '{skill_id}'.",
                    fix_hint="Verify the skill is installed or guard with @{if.begin}(has_skill=...).",
                )
            )
            continue
        eff_name = mctx.eff_skill_names.get(skill_id, skill_id)
        if raw_flag:
            vals[it.call_id] = eff_name
            continue
        if not it.active_targets:
            chain = (mctx.aw_config.language,) if mctx.aw_config.language else ()
            rendered = mctx.ctx.locale.translate("agent_syntax.skill_trigger", chain=chain, params={"name": eff_name})
            if rendered == "agent_syntax.skill_trigger":
                rendered = f"/{eff_name}"
            vals[it.call_id] = rendered
            continue
        t_map: dict[str, str] = {}
        for tid in it.active_targets:
            tspec = mctx.targets.get(tid)
            dialect = tspec.dialect if tspec is not None else ""
            chain = tuple(seg for seg in (dialect, mctx.aw_config.language) if seg)
            rendered = mctx.ctx.locale.translate("agent_syntax.skill_trigger", chain=chain, params={"name": eff_name})
            if rendered == "agent_syntax.skill_trigger":
                rendered = f"/{eff_name}"
            t_map[tid] = rendered
        per_target[it.call_id] = t_map
    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))
