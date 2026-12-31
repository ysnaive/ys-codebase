"""Implementations of the self-contributed agents-workflow 2.0 compiler macros."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue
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
    StepSpec,
    TargetSpec,
    TokenSpec,
    WorkflowSpec,
)

from ._config_inspect import inspect_donor_source_config, inspect_module_config_live
from ._vfs_cache import vfs_exists_cached, vfs_read_text_cached, vfs_try_phys_cached
from .autonum import VALID_NUM_STYLES, format_counter
from .i18n import format_language_directive, resolve_effective_locale_chain


@dataclass(slots=True)
class BuiltinMacroContext:
    """Per-compile-run read-only state & caches shared across the built-in compiler macros."""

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
    locale_chain: tuple[str, ...] = ()
    installed_cache: dict[str, bool] = field(default_factory=dict)
    config_cache: dict[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]] = field(
        default_factory=dict
    )
    phys_cache: dict[str, Optional[str]] = field(default_factory=dict)
    tasks_index_cache: dict[str, Optional[Mapping[str, JsonValue]]] = field(default_factory=dict)
    tasks_by_id_cache: dict[str, dict[str, Mapping[str, JsonValue]]] = field(default_factory=dict)
    skill_subpath_cache: dict[tuple[str, str], bool] = field(default_factory=dict)
    cli_prefix_cache: Optional[str] = None
    donor_uri_remap: Optional[tuple[str, SemanticUri]] = None
    donor_tasks_index: Optional[tuple[str, Mapping[str, JsonValue]]] = None
    included_uris: set[str] = field(default_factory=set)


def _is_module_installed(mctx: BuiltinMacroContext, mod_id: str) -> bool:
    cached = mctx.installed_cache.get(mod_id)
    if cached is not None:
        return cached
    if mod_id == "core":
        mctx.installed_cache[mod_id] = True
        return True
    if mctx.donor_uri_remap is not None and mod_id == mctx.donor_uri_remap[0]:
        src_root = mctx.donor_uri_remap[1]
        try:
            exists = vfs_exists_cached(mctx.ctx, src_root.join("manifest.json"))
        except (ValueError, YscbError):
            exists = False
        mctx.installed_cache[mod_id] = exists
        return exists
    try:
        exists = vfs_exists_cached(mctx.ctx, SemanticUri("module", f"{mod_id}/manifest.json"))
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
    eff_map, schema_map = inspect_module_config_live(mctx.ctx, mod_id)
    if schema_map is None and mctx.donor_uri_remap is not None and mod_id == mctx.donor_uri_remap[0]:
        eff_map, schema_map = inspect_donor_source_config(
            mctx.ctx,
            mod_id,
            str(mctx.donor_uri_remap[1]),
            existing_effective=eff_map,
        )
    res = (eff_map, schema_map)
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
                try:
                    ins_txt = vfs_read_text_cached(mctx.ctx, ins.uri)
                except FileNotFoundError:
                    diags.append(
                        MacroDiagnostic(
                            call_id=it.call_id,
                            line=it.line,
                            message=f"Slot '{tok}' insert URI not found: '{ins.uri}'.",
                        )
                    )
                    ok_all = False
                    break
                parts.append(ins_txt.rstrip("\n"))
        if ok_all:
            vals[it.call_id] = _join_slot_parts(parts)
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def _is_uri_under_root(uri: Optional[SemanticUri], root: SemanticUri) -> bool:
    """Return True iff uri equals root or is a descendant path under root."""
    if uri is None:
        return False
    return uri == root or (uri.scheme == root.scheme and uri.rel_path.startswith(f"{root.rel_path}/"))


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
            elif parsed.rel_path.startswith("@/") and _is_uri_under_root(it.source_uri, d_root):
                parsed = d_root.join(parsed.rel_path[2:])
        try:
            inc_txt = vfs_read_text_cached(mctx.ctx, parsed)
        except FileNotFoundError:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Included URI not found: '{parsed}'.",
                    fix_hint="Verify the module:// or config:// path exists.",
                )
            )
            continue
        mctx.included_uris.add(str(parsed))
        vals[it.call_id] = inc_txt.rstrip("\n")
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
    norm = vfs_try_phys_cached(mctx.ctx, uri)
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


def _split_phys_root(raw_phys: str) -> tuple[tuple[str, ...], str, list[str]]:
    """Classify POSIX, Windows drive, UNC, or relative physical path without host-OS path APIs."""
    norm = raw_phys.replace("\\", "/") if "\\" in raw_phys else raw_phys
    if norm.startswith("//") and not norm.startswith("///"):
        tail = norm[2:]
        segs = [p for p in tail.split("/") if p and p != "."]
        if len(segs) >= 2:
            server, share = segs[0], segs[1]
            rest = segs[2:]
            display = f"//{server}/{share}/{'/'.join(rest)}" if rest else f"//{server}/{share}"
            return (("unc", server.lower(), share.lower()), display, rest)
    if len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":":
        drive = norm[0].upper()
        rest = [p for p in norm[2:].split("/") if p and p != "."]
        display = f"{drive}:/{'/'.join(rest)}" if rest else f"{drive}:/"
        return (("drive", drive), display, rest)
    if norm.startswith("/"):
        rest = [p for p in norm.split("/") if p and p != "."]
        display = "/" + "/".join(rest)
        return (("posix", "/"), display, rest)
    rest = [p for p in norm.split("/") if p and p != "."]
    return (("rel", ""), "/".join(rest) or ".", rest)


def _compute_rel_posix(target_phys: str, base_phys: str) -> str:
    t_root, t_display, t_parts = _split_phys_root(target_phys)
    b_root, _b_display, b_parts = _split_phys_root(base_phys)
    if t_root != b_root:
        return t_display
    common = 0
    limit = min(len(t_parts), len(b_parts))
    while common < limit and t_parts[common] == b_parts[common]:
        common += 1
    up = [".."] * (len(b_parts) - common)
    down = t_parts[common:]
    joined = "/".join((*up, *down))
    return joined if joined else "."


def _skill_subpath_exists(mctx: BuiltinMacroContext, skill_id: str, sub_rel: str) -> bool:
    clean_rel = sub_rel.strip("/")
    if not clean_rel:
        return skill_id in mctx.skills
    cache_key = (skill_id, clean_rel)
    cached = mctx.skill_subpath_cache.get(cache_key)
    if cached is not None:
        return cached
    sspec = mctx.skills.get(skill_id)
    if sspec is None:
        mctx.skill_subpath_cache[cache_key] = False
        return False
    res = False
    if clean_rel == "SKILL.md":
        res = sspec.source is not None and vfs_exists_cached(mctx.ctx, sspec.source.join("SKILL.md"))
    else:
        matched_prefix = False
        for prefix, mounted in (
            ("references", sspec.references),
            ("scripts", sspec.scripts),
            ("assets", sspec.assets),
        ):
            if clean_rel == prefix:
                res = bool(mounted) or (sspec.source is not None and vfs_exists_cached(mctx.ctx, sspec.source.join(prefix)))
                matched_prefix = True
                break
            if clean_rel.startswith(f"{prefix}/"):
                key = clean_rel[len(prefix) + 1 :]
                if key in mounted and vfs_exists_cached(mctx.ctx, mounted[key]):
                    res = True
                    matched_prefix = True
                    break
        if not matched_prefix and sspec.source is not None:
            try:
                res = vfs_exists_cached(mctx.ctx, sspec.source.join(clean_rel))
            except (ValueError, YscbError):
                res = False
    mctx.skill_subpath_cache[cache_key] = res
    return res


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

        if parsed_u.scheme == "aw.standard":
            if parsed_u.rel_path and known_standards and parsed_u.rel_path not in known_standards:
                diags.append(
                    MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unknown standard asset '{raw_uri}'.")
                )
                continue
            backing_u = SemanticUri("storage.local", f"agents-workflow/published/standards/{parsed_u.rel_path}".rstrip("/"))
            t_phys = _uri_to_posix_phys(mctx, backing_u)
        elif parsed_u.scheme == "aw.template":
            if parsed_u.rel_path and known_templates and parsed_u.rel_path not in known_templates:
                diags.append(
                    MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unknown template asset '{raw_uri}'.")
                )
                continue
            backing_u = SemanticUri("storage.local", f"agents-workflow/published/templates/{parsed_u.rel_path}".rstrip("/"))
            t_phys = _uri_to_posix_phys(mctx, backing_u)
        else:
            check_u = parsed_u
            phys_u = parsed_u
            if mctx.donor_uri_remap is not None and parsed_u.scheme == "module":
                d_mod, d_root = mctx.donor_uri_remap
                if parsed_u.rel_path == d_mod:
                    check_u = d_root
                elif parsed_u.rel_path.startswith(f"{d_mod}/"):
                    check_u = d_root.join(parsed_u.rel_path[len(d_mod) + 1 :])
                elif parsed_u.rel_path.startswith("@/") and _is_uri_under_root(it.source_uri, d_root):
                    sub = parsed_u.rel_path[2:]
                    check_u = d_root.join(sub)
                    phys_u = SemanticUri("module", f"{d_mod}/{sub}")
            t_phys = _uri_to_posix_phys(mctx, phys_u)
            if t_phys is None:
                diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unresolvable URI '{raw_uri}'."))
                continue
            if parsed_u.scheme in ("module", "config") and parsed_u.rel_path and not vfs_exists_cached(mctx.ctx, check_u):
                diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Dead asset URI '{raw_uri}'."))
                continue

        if t_phys is None:
            diags.append(MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Unresolvable URI '{raw_uri}'."))
            continue
        vals[it.call_id] = _compute_rel_posix(t_phys, base_phys)

    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))


def _effective_locale_chain(mctx: BuiltinMacroContext) -> tuple[str, ...]:
    """Return cached BCP-47 fallback chain, inspecting core.locale when language is 'auto'."""
    if mctx.locale_chain:
        return mctx.locale_chain
    raw_lang = (mctx.aw_config.language or "").strip()
    if not raw_lang or raw_lang.lower() == "auto":
        core_eff, _sc = _inspect_module_config(mctx, "core")
        chain = resolve_effective_locale_chain(mctx.ctx, mctx.aw_config, core_eff=core_eff)
    else:
        chain = resolve_effective_locale_chain(mctx.ctx, mctx.aw_config)
    mctx.locale_chain = chain
    return chain


def eval_macro_locale(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 locale macro: validate key existence and translate per target dialect chain."""
    vals: dict[str, str] = {}
    per_target: dict[str, dict[str, str]] = {}
    diags: list[MacroDiagnostic] = []
    eff_chain = _effective_locale_chain(mctx)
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
            vals[it.call_id] = mctx.ctx.locale.translate(key, chain=eff_chain, params=params or None)
            continue
        t_map: dict[str, str] = {}
        for tid in it.active_targets:
            tspec = mctx.targets.get(tid)
            dialect = tspec.dialect if tspec is not None else ""
            chain = tuple(dict.fromkeys((dialect, *eff_chain))) if dialect else eff_chain
            translated = mctx.ctx.locale.translate(key, chain=chain, params=params or None)
            t_map[tid] = translated
        per_target[it.call_id] = t_map
    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))


_VALID_LANG_MODES: Final[frozenset[str]] = frozenset({"tag", "directive", "chain"})


def eval_macro_lang(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 lang macro: emit effective BCP-47 tag, agent interaction directive, or fallback chain."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    eff_chain = _effective_locale_chain(mctx)
    primary = eff_chain[0] if eff_chain else "en"
    for it in req.items:
        mode = str(it.args[0]) if it.args else str(it.kwargs.get("mode", "tag"))
        mode_clean = mode.strip().lower() if mode.strip() else "tag"
        if mode_clean not in _VALID_LANG_MODES:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Unknown @{{lang}} mode '{mode}'.",
                    fix_hint="Use mode='tag', 'directive', or 'chain'.",
                )
            )
            continue
        if mode_clean == "tag":
            vals[it.call_id] = primary
        elif mode_clean == "directive":
            vals[it.call_id] = format_language_directive(primary)
        else:
            vals[it.call_id] = ", ".join(eff_chain)
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def eval_macro_num(req: MacroEvalRequest) -> MacroEvalResult:
    """Standalone @task fallback for @{num}(); full compile runs post-pruning apply_autonum_pass."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    counters: dict[tuple[str, str], int] = {}
    for it in req.items:
        group = str(it.args[0]) if len(it.args) >= 1 else str(it.kwargs.get("group", ""))
        raw_style = str(it.args[1]) if len(it.args) >= 2 else str(it.kwargs.get("style", ""))
        if raw_style and raw_style not in VALID_NUM_STYLES:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Unknown @{{num}} style '{raw_style}'.",
                    fix_hint="Supported styles: arabic, alpha, ALPHA, roman, ROMAN, greek, GREEK, circled.",
                )
            )
            continue
        eff_style = raw_style or "arabic"
        key = (str(it.source_uri), group)
        nxt = counters.get(key, 0) + 1
        counters[key] = nxt
        vals[it.call_id] = format_counter(nxt, eff_style)
    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def eval_macro_skill(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 skill macro: resolve effective affixed skill ID and host trigger syntax."""
    vals: dict[str, str] = {}
    per_target: dict[str, dict[str, str]] = {}
    diags: list[MacroDiagnostic] = []
    eff_chain = _effective_locale_chain(mctx)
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
            rendered = mctx.ctx.locale.translate("agent_syntax.skill_trigger", chain=eff_chain, params={"name": eff_name})
            if rendered == "agent_syntax.skill_trigger":
                rendered = f"/{eff_name}"
            vals[it.call_id] = rendered
            continue
        t_map: dict[str, str] = {}
        for tid in it.active_targets:
            tspec = mctx.targets.get(tid)
            dialect = tspec.dialect if tspec is not None else ""
            chain = tuple(dict.fromkeys((dialect, *eff_chain))) if dialect else eff_chain
            rendered = mctx.ctx.locale.translate("agent_syntax.skill_trigger", chain=chain, params={"name": eff_name})
            if rendered == "agent_syntax.skill_trigger":
                rendered = f"/{eff_name}"
            t_map[tid] = rendered
        per_target[it.call_id] = t_map
    return MacroEvalResult(values=vals, per_target_values=per_target, diagnostics=tuple(diags))


_VALID_TASK_DETAILS: Final[frozenset[str]] = frozenset({"cmd", "usage", "brief", "full"})
_USAGE_MAX_OPTIONAL_OPTS: Final[int] = 6


def _has_windows_drive(path_str: str) -> Optional[str]:
    norm = path_str.replace("\\", "/")
    if len(norm) >= 2 and norm[1] == ":" and norm[0].isalpha():
        return norm[0].upper()
    return None


def _resolve_cli_prefix(mctx: BuiltinMacroContext) -> str:
    """Resolve portable CLI launcher prefix via yscb.host:// relpath to project:// (or config override)."""
    if mctx.cli_prefix_cache is not None:
        return mctx.cli_prefix_cache
    raw_override = (mctx.aw_config.cli_prefix or "auto").strip()
    if raw_override and raw_override.lower() != "auto":
        mctx.cli_prefix_cache = raw_override
        return raw_override
    host_phys = _uri_to_posix_phys(mctx, SemanticUri("yscb.host", ""))
    proj_phys = _uri_to_posix_phys(mctx, SemanticUri("project", ""))
    prefix = "python yscb.py"
    if host_phys is not None and proj_phys is not None:
        if _has_windows_drive(host_phys) == _has_windows_drive(proj_phys):
            rel = _compute_rel_posix(host_phys, proj_phys)
            prefix = "python yscb.py" if rel in ("", ".") else f"python {rel}/yscb.py"
    mctx.cli_prefix_cache = prefix
    return prefix


def _load_module_tasks_index(
    mctx: BuiltinMacroContext,
    mod_id: str,
) -> Optional[Mapping[str, JsonValue]]:
    if mod_id in mctx.tasks_index_cache:
        return mctx.tasks_index_cache[mod_id]
    if mctx.donor_tasks_index is not None and mctx.donor_tasks_index[0] == mod_id:
        mctx.tasks_index_cache[mod_id] = mctx.donor_tasks_index[1]
        return mctx.donor_tasks_index[1]
    idx_u = SemanticUri("module", f"{mod_id}/tasks.index.json")
    try:
        if not vfs_exists_cached(mctx.ctx, idx_u):
            mctx.tasks_index_cache[mod_id] = None
            return None
        raw = json.loads(vfs_read_text_cached(mctx.ctx, idx_u))
    except (FileNotFoundError, ValueError, YscbError):
        mctx.tasks_index_cache[mod_id] = None
        return None
    parsed: Optional[Mapping[str, JsonValue]] = raw if isinstance(raw, Mapping) else None
    mctx.tasks_index_cache[mod_id] = parsed
    return parsed


def _type_placeholder(raw_type: str) -> str:
    low = raw_type.lower()
    if low.startswith("list["):
        return "STR..."
    if low == "int":
        return "INT"
    if low == "float":
        return "FLOAT"
    return "STR"


def _format_task_arg(arg_meta: Mapping[str, JsonValue]) -> str:
    name = str(arg_meta.get("name") or arg_meta.get("field") or "arg")
    req = bool(arg_meta.get("required", True))
    suffix = "..." if str(arg_meta.get("type") or "str").lower().startswith("list[") else ""
    return f"<{name}{suffix}>" if req else f"[{name}{suffix}]"


def _format_task_opt(opt_meta: Mapping[str, JsonValue]) -> str:
    long_name = str(opt_meta.get("long_name") or opt_meta.get("field") or "").strip()
    typ = str(opt_meta.get("type") or "str").lower()
    req = bool(opt_meta.get("required", False))
    body = f"--{long_name}" if typ == "bool" else f"--{long_name} <{_type_placeholder(typ)}>"
    return body if req else f"[{body}]"


def _render_task_full(
    usage_str: str,
    sec_tier: str,
    summary: str,
    args_list: list[Mapping[str, JsonValue]],
    opts_list: list[Mapping[str, JsonValue]],
) -> str:
    lines: list[str] = [f"- **Command**: `{usage_str}`", f"- **Security**: `[{sec_tier}]`"]
    if summary:
        lines.append(f"- **Summary**: {summary}")
    if args_list:
        lines.append("- **Arguments**:")
        for a in args_list:
            a_sum = str(a.get("summary") or "").strip()
            a_tok = _format_task_arg(a)
            lines.append(f"  - `{a_tok}`: {a_sum}" if a_sum else f"  - `{a_tok}`")
    if opts_list:
        lines.append("- **Options**:")
        for o in opts_list:
            short = o.get("short")
            long_name = str(o.get("long_name") or o.get("field") or "").strip()
            flag = f"-{short}, --{long_name}" if type(short) is str and short else f"--{long_name}"
            typ = str(o.get("type") or "str").lower()
            if typ != "bool":
                flag = f"{flag} <{_type_placeholder(typ)}>"
            o_sum = str(o.get("summary") or "").strip()
            lines.append(f"  - `{flag}`: {o_sum}" if o_sum else f"  - `{flag}`")
    return "\n".join(lines)


def eval_macro_task(mctx: BuiltinMacroContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 task macro: resolve CLI syntax from module tasks.index.json with static link verification."""
    vals: dict[str, str] = {}
    diags: list[MacroDiagnostic] = []
    cli_prefix = _resolve_cli_prefix(mctx)

    for it in req.items:
        raw_tid = str(it.args[0] if it.args else it.kwargs.get("id", "")).strip()
        detail = str(it.args[1] if len(it.args) >= 2 else it.kwargs.get("detail", "cmd")).strip().lower()
        use_alias = bool(it.args[2] if len(it.args) >= 3 else it.kwargs.get("alias", True))

        if not raw_tid or "." not in raw_tid:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Invalid task ID '{raw_tid}' in @{{task}} (expected '<module>.<task>').",
                    fix_hint="Pass a fully-qualified task ID such as 'agents-workflow.plan_check' or 'core.status'.",
                )
            )
            continue
        if detail not in _VALID_TASK_DETAILS:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"Invalid @{{task}} detail '{detail}' (expected one of: cmd, usage, brief, full).",
                )
            )
            continue

        mod_id = raw_tid.split(".", 1)[0]
        raw_idx = _load_module_tasks_index(mctx, mod_id)
        if raw_idx is None:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"@{{task}} references module '{mod_id}' which is not installed or missing tasks.index.json.",
                    fix_hint=f"Install '{mod_id}' or guard optional module references with @{{if.begin}}(module=\"{mod_id}\").",
                )
            )
            continue

        task_by_id = mctx.tasks_by_id_cache.get(mod_id)
        if task_by_id is None:
            task_by_id = {}
            raw_tasks = raw_idx.get("tasks")
            if isinstance(raw_tasks, (list, tuple)):
                for entry in raw_tasks:
                    if isinstance(entry, Mapping):
                        etid = entry.get("task_id")
                        if type(etid) is str and etid not in task_by_id:
                            task_by_id[etid] = entry
            mctx.tasks_by_id_cache[mod_id] = task_by_id
        task_meta = task_by_id.get(raw_tid)
        if task_meta is None:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"@{{task}} references unknown task '{raw_tid}' in module '{mod_id}'.",
                    fix_hint=f"Check module://{mod_id}/tasks.index.json for valid CLI task IDs.",
                )
            )
            continue

        exposure = str(task_meta.get("exposure") or "cli_and_sdk").lower()
        raw_path = task_meta.get("command_path")
        cmd_path = [str(seg) for seg in raw_path if type(seg) is str and seg] if isinstance(raw_path, (list, tuple)) else []
        if exposure == "sdk_only" or not cmd_path:
            diags.append(
                MacroDiagnostic(
                    call_id=it.call_id,
                    line=it.line,
                    message=f"@{{task}} task '{raw_tid}' is not CLI-invocable (exposure='{exposure}', command_path={cmd_path}).",
                    fix_hint="Reference only CLI-exposed tasks with a non-empty command_path.",
                )
            )
            continue

        cmd_parts: list[str] = [cli_prefix]
        if mod_id != "core":
            raw_aliases = raw_idx.get("module_aliases")
            mod_tok = (
                str(raw_aliases[0])
                if (use_alias and isinstance(raw_aliases, (list, tuple)) and raw_aliases and type(raw_aliases[0]) is str and raw_aliases[0])
                else mod_id
            )
            cmd_parts.append(mod_tok)
        cmd_parts.extend(cmd_path)
        cmd_str = " ".join(cmd_parts)
        if detail == "cmd":
            vals[it.call_id] = cmd_str
            continue

        raw_args = task_meta.get("args")
        args_list = [a for a in raw_args if isinstance(a, Mapping)] if isinstance(raw_args, (list, tuple)) else []
        raw_opts = task_meta.get("options")
        opts_list = [o for o in raw_opts if isinstance(o, Mapping)] if isinstance(raw_opts, (list, tuple)) else []

        usage_parts: list[str] = [cmd_str]
        for a in args_list:
            usage_parts.append(_format_task_arg(a))
        req_opts = [o for o in opts_list if bool(o.get("required", False))]
        opt_opts = [o for o in opts_list if not bool(o.get("required", False))]
        for o in req_opts:
            usage_parts.append(_format_task_opt(o))
        for o in opt_opts[:_USAGE_MAX_OPTIONAL_OPTS]:
            usage_parts.append(_format_task_opt(o))
        if len(opt_opts) > _USAGE_MAX_OPTIONAL_OPTS:
            usage_parts.append("[...]")
        usage_str = " ".join(usage_parts)
        if detail == "usage":
            vals[it.call_id] = usage_str
            continue

        sec_tier = str(task_meta.get("security_tier") or "safe").upper()
        summary = str(task_meta.get("summary") or "").strip()
        if detail == "brief":
            vals[it.call_id] = f"{usage_str} [{sec_tier}] — {summary}" if summary else f"{usage_str} [{sec_tier}]"
            continue

        vals[it.call_id] = _render_task_full(usage_str, sec_tier, summary, args_list, opts_list)

    return MacroEvalResult(values=vals, diagnostics=tuple(diags))


def _format_catalog_param(param: str, param_hint: str) -> str:
    if param == "required":
        return f"required (`@{param_hint}`)" if param_hint else "required"
    if param == "optional":
        return f"optional (`@{param_hint}`)" if param_hint else "optional"
    return "none"


def _escape_catalog_cell(text: str) -> str:
    return " ".join(text.splitlines()).strip().replace("|", r"\|")


def eval_macro_workflows_catalog(ctx: TaskContext, req: MacroEvalRequest) -> MacroEvalResult:
    """Stage 2 macro rendering registered workflows and standalone steps as Markdown tables."""
    agg = ctx.load_contributes()
    steps: dict[str, StepSpec] = (
        dict(agg.decode_point("steps", dict[str, StepSpec])) if agg.has_point("steps") else {}
    )
    workflows: dict[str, WorkflowSpec] = (
        dict(agg.decode_point("workflows", dict[str, WorkflowSpec])) if agg.has_point("workflows") else {}
    )

    wf_lines = [
        "### Standard Workflows",
        "",
        "| Workflow | Param | When to Use |",
        "| :--- | :--- | :--- |",
    ]
    for wid in sorted(workflows.keys()):
        w = workflows[wid]
        param_txt = _format_catalog_param(w.param, w.param_hint)
        desc_txt = _escape_catalog_cell(w.summary or w.title)
        wf_lines.append(f"| `{wid}` | {param_txt} | {desc_txt} |")

    step_lines = [
        "### Standalone Steps",
        "",
        "| Step | Param | Description |",
        "| :--- | :--- | :--- |",
    ]
    for sid in sorted(steps.keys()):
        s = steps[sid]
        if not s.standalone:
            continue
        param_txt = _format_catalog_param(s.param, s.param_hint)
        desc_txt = _escape_catalog_cell(s.summary or s.title)
        step_lines.append(f"| `{sid}` | {param_txt} | {desc_txt} |")

    rendered = "\n".join(wf_lines) + "\n\n" + "\n".join(step_lines)
    return MacroEvalResult(values={it.call_id: rendered for it in req.items})
