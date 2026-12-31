"""Packaging state models, donor overlay merging, and directory/asset grouping for compiler."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, Optional, Protocol, Sequence, TypeVar

from core.surface.sdk import SemanticUri, TaskContext
from core.surface.sdk.advanced import JsonValue, TaskId
from yscb.agents_workflow.sdk import (
    AssetSpec,
    EntryProjectionSpec,
    InsertSpec,
    MacroDiagnostic,
    MacroLiteral,
    MacroParamSpec,
    MacroSpec,
    SkillSpec,
    TargetSpec,
    TokenSpec,
)

from ._vfs_cache import (
    vfs_iter_entries_cached,
    vfs_read_bytes_cached,
    vfs_read_text_cached,
)

_TDirVal = TypeVar("_TDirVal", str, bytes)


@dataclass(frozen=True, slots=True)
class CompiledFileArtifact:
    """Single compiled output file ready for Tier 1 / Tier 2 / Tier 3 materialization."""

    output_uri: SemanticUri
    tier: Literal[1, 2, 3]
    kind: Literal[
        "entry_inject",
        "entry_copy",
        "skill_md",
        "skill_ref",
        "skill_script",
        "skill_asset",
        "standard",
        "template",
    ]
    content_bytes: bytes
    executable: bool = False
    marker: str = ""


@dataclass(frozen=True, slots=True)
class DonorCompileOverlay:
    """In-memory overlay used by dev check to dry-run an uninstalled module's contributes."""

    module_id: str
    source_root_uri: str
    raw_contributes: Mapping[str, JsonValue]
    donor_tasks_index: Optional[Mapping[str, JsonValue]] = None


@dataclass(frozen=True, slots=True)
class CompiledWorkspaceBundle:
    """Complete pure-memory output of compile_workspace_bundle."""

    artifacts: tuple[CompiledFileArtifact, ...]
    active_targets: tuple[str, ...]
    live_skills: frozenset[str]
    eff_skill_names: Mapping[str, str]
    managed_skill_dir_rels: tuple[str, ...]
    diagnostics: tuple[MacroDiagnostic, ...]
    skill_descriptions: Mapping[str, str] = field(default_factory=dict)
    included_uris: tuple[str, ...] = ()
    config_fingerprints: Mapping[str, str] = field(default_factory=dict)
    non_cacheable: bool = False


class _OriginLike(Protocol):
    @property
    def contributors(self) -> Sequence[str]: ...
    @property
    def final_owner(self) -> str: ...


class _ProvenanceLike(Protocol):
    def origin_for(self, ptr: str) -> Optional[_OriginLike]: ...


@dataclass(frozen=True, slots=True)
class _LoadedPackagingState:
    skills: dict[str, SkillSpec]
    standards: dict[str, AssetSpec]
    templates: dict[str, AssetSpec]
    tokens: dict[str, TokenSpec]
    inserts: tuple[InsertSpec, ...]
    insert_owners: tuple[str, ...]
    macros: dict[str, MacroSpec]
    targets: dict[str, TargetSpec]
    provenance: Optional[_ProvenanceLike] = field(default=None, repr=False, compare=False)


def _decode_uri(raw: JsonValue) -> SemanticUri:
    if type(raw) is not str:
        raise ValueError(f"Expected URI string, got {type(raw).__name__}")
    return SemanticUri.parse(raw)


def _remap_donor_uri(raw_val: JsonValue, *, d_mod: str, src_root: SemanticUri) -> SemanticUri:
    u = _decode_uri(raw_val)
    if u.scheme == "module":
        if u.rel_path == d_mod:
            return src_root
        if u.rel_path.startswith(f"{d_mod}/"):
            return src_root.join(u.rel_path[len(d_mod) + 1 :])
        if u.rel_path.startswith("@/"):
            return src_root.join(u.rel_path[2:])
    return u


def _build_donor_inserts(
    raw_inserts: object,
    *,
    d_mod: str,
    src_root: SemanticUri,
) -> list[InsertSpec]:
    built: list[InsertSpec] = []
    if isinstance(raw_inserts, (list, tuple)):
        for iv in raw_inserts:
            if not isinstance(iv, Mapping):
                continue
            mode_s = str(iv.get("mode", "below"))
            mode_lit: Literal["above", "replace", "below"] = (
                "above" if mode_s == "above" else ("replace" if mode_s == "replace" else "below")
            )
            built.append(
                InsertSpec(
                    token=str(iv.get("token", "")),
                    mode=mode_lit,
                    uri=_remap_donor_uri(iv["uri"], d_mod=d_mod, src_root=src_root) if iv.get("uri") is not None else None,
                    const=str(iv["const"]) if iv.get("const") is not None else None,
                )
            )
    return built


def _is_solely_owned(prov: Optional[_ProvenanceLike], ptr: str, mod_id: str) -> bool:
    origin = prov.origin_for(ptr) if prov is not None else None
    if origin is None:
        return False
    contribs = tuple(origin.contributors)
    if contribs:
        return contribs == (mod_id,)
    return origin.final_owner == mod_id


def _has_contributor(prov: Optional[_ProvenanceLike], ptr: str, mod_id: str) -> bool:
    origin = prov.origin_for(ptr) if prov is not None else None
    if origin is None:
        return False
    contribs = tuple(origin.contributors)
    if contribs:
        return mod_id in contribs
    return origin.final_owner == mod_id


def _strip_donor_state(state: _LoadedPackagingState, d_mod: str) -> tuple[
    dict[str, SkillSpec],
    dict[str, AssetSpec],
    dict[str, AssetSpec],
    dict[str, TokenSpec],
    list[InsertSpec],
    list[str],
    dict[str, MacroSpec],
    dict[str, TargetSpec],
]:
    prov = state.provenance
    skills: dict[str, SkillSpec] = {}
    for sid, sspec in state.skills.items():
        if _is_solely_owned(prov, f"/skills/{sid}", d_mod):
            continue
        if _has_contributor(prov, f"/skills/{sid}", d_mod):
            src = None if _is_solely_owned(prov, f"/skills/{sid}/source", d_mod) else sspec.source
            refs = {
                rk: rv
                for rk, rv in sspec.references.items()
                if not _is_solely_owned(prov, f"/skills/{sid}/references/{rk}", d_mod)
            }
            scripts = {
                sk: sv
                for sk, sv in sspec.scripts.items()
                if not _is_solely_owned(prov, f"/skills/{sid}/scripts/{sk}", d_mod)
            }
            assets = {
                ak: av
                for ak, av in sspec.assets.items()
                if not _is_solely_owned(prov, f"/skills/{sid}/assets/{ak}", d_mod)
            }
            skills[sid] = SkillSpec(
                source=src,
                apply_affix=sspec.apply_affix,
                kind=sspec.kind,
                trigger=sspec.trigger,
                references=refs,
                scripts=scripts,
                assets=assets,
            )
        else:
            skills[sid] = sspec

    standards = {k: v for k, v in state.standards.items() if not _is_solely_owned(prov, f"/standards/{k}", d_mod)}
    templates = {k: v for k, v in state.templates.items() if not _is_solely_owned(prov, f"/templates/{k}", d_mod)}
    tokens = {k: v for k, v in state.tokens.items() if not _is_solely_owned(prov, f"/tokens/{k}", d_mod)}
    macros = {k: v for k, v in state.macros.items() if not _is_solely_owned(prov, f"/macros/{k}", d_mod)}
    targets = {k: v for k, v in state.targets.items() if not _is_solely_owned(prov, f"/targets/{k}", d_mod)}

    inserts: list[InsertSpec] = []
    owners: list[str] = []
    for ins_item, ins_owner in zip(state.inserts, state.insert_owners):
        if ins_owner != d_mod:
            inserts.append(ins_item)
            owners.append(ins_owner)
    return (skills, standards, templates, tokens, inserts, owners, macros, targets)


def _merge_donor_overlay(state: _LoadedPackagingState, overlay: DonorCompileOverlay) -> _LoadedPackagingState:
    raw = overlay.raw_contributes
    src_root = SemanticUri.parse(overlay.source_root_uri)
    d_mod = overlay.module_id

    def _remap_uri(raw_val: JsonValue) -> SemanticUri:
        return _remap_donor_uri(raw_val, d_mod=d_mod, src_root=src_root)

    skills, standards, templates, tokens, inserts, owners, macros, targets = _strip_donor_state(state, d_mod)

    raw_skills = raw.get("skills")
    if isinstance(raw_skills, Mapping):
        for sid, sval in raw_skills.items():
            if not isinstance(sval, Mapping):
                continue
            prev = skills.get(str(sid))
            src = _remap_uri(sval["source"]) if sval.get("source") is not None else (prev.source if prev else None)
            aff = bool(sval["apply_affix"]) if "apply_affix" in sval else (prev.apply_affix if prev else True)
            raw_kind = str(sval["kind"]) if "kind" in sval else (prev.kind if prev else "command")
            kind_lit: Literal["command", "protocol", "standard", "manual", "how", "specialist", "meta", "workflow"] = (
                raw_kind
                if raw_kind in ("command", "protocol", "standard", "manual", "how", "specialist", "meta", "workflow")
                else "command"
            )
            raw_trig = str(sval["trigger"]) if "trigger" in sval else (prev.trigger if prev else "explicit")
            trig_lit: Literal["explicit", "passive", "hybrid"] = (
                raw_trig if raw_trig in ("explicit", "passive", "hybrid") else "explicit"
            )
            refs = dict(prev.references) if prev else {}
            scripts = dict(prev.scripts) if prev else {}
            assets = dict(prev.assets) if prev else {}
            for bucket, key_name in ((refs, "references"), (scripts, "scripts"), (assets, "assets")):
                rmap = sval.get(key_name)
                if isinstance(rmap, Mapping):
                    for rk, rv in rmap.items():
                        bucket[str(rk)] = _remap_uri(rv)
            skills[str(sid)] = SkillSpec(
                source=src,
                apply_affix=aff,
                kind=kind_lit,
                trigger=trig_lit,
                references=refs,
                scripts=scripts,
                assets=assets,
            )

    for key_name, target_dict in (("standards", standards), ("templates", templates)):
        rmap = raw.get(key_name)
        if isinstance(rmap, Mapping):
            for ak, av in rmap.items():
                if isinstance(av, Mapping) and av.get("source") is not None:
                    target_dict[str(ak)] = AssetSpec(source=_remap_uri(av["source"]), description=str(av.get("description", "")))

    raw_tokens = raw.get("tokens")
    if isinstance(raw_tokens, Mapping):
        for tk, tv in raw_tokens.items():
            if isinstance(tv, Mapping):
                tokens[str(tk)] = TokenSpec(description=str(tv.get("description", "")))

    donor_inserts = _build_donor_inserts(raw.get("inserts"), d_mod=d_mod, src_root=src_root)
    if donor_inserts:
        inserts.extend(donor_inserts)
        owners.extend([overlay.module_id] * len(donor_inserts))

    raw_macros = raw.get("macros")
    if isinstance(raw_macros, Mapping):
        for mk, mv in raw_macros.items():
            if not isinstance(mv, Mapping) or type(mv.get("task")) is not str or not str(mv["task"]).strip():
                continue
            try:
                task_id = TaskId(str(mv["task"]))
            except ValueError:
                continue
            kind_lit: Literal["call", "span"] = "span" if str(mv.get("kind", "call")) == "span" else "call"
            stage_lit: Literal["stage1", "stage2"] = "stage1" if str(mv.get("stage", "stage2")) == "stage1" else "stage2"
            params_list: list[MacroParamSpec] = []
            raw_params = mv.get("params")
            if isinstance(raw_params, (list, tuple)):
                for pv in raw_params:
                    if not isinstance(pv, Mapping) or type(pv.get("name")) is not str:
                        continue
                    pt_s = str(pv.get("type", "str"))
                    pt_lit: Literal["str", "int", "bool", "scalar"] = (
                        "int" if pt_s == "int" else ("bool" if pt_s == "bool" else ("scalar" if pt_s == "scalar" else "str"))
                    )
                    raw_def = pv.get("default")
                    def_val: Optional[MacroLiteral] = raw_def if isinstance(raw_def, (str, int, bool)) else None
                    params_list.append(
                        MacroParamSpec(
                            name=str(pv["name"]),
                            type=pt_lit,
                            required=bool(pv.get("required", True)),
                            default=def_val,
                        )
                    )
            macros[str(mk)] = MacroSpec(
                task=task_id,
                kind=kind_lit,
                stage=stage_lit,
                parse_inner=bool(mv.get("parse_inner", True)),
                params=tuple(params_list),
                allow_kwargs=bool(mv.get("allow_kwargs", False)),
                description=str(mv.get("description", "")),
            )


    raw_targets = raw.get("targets")
    if isinstance(raw_targets, Mapping):
        for tk, tv in raw_targets.items():
            if not isinstance(tv, Mapping):
                continue
            prev_t = targets.get(str(tk))
            desc = str(tv["description"]) if "description" in tv else (prev_t.description if prev_t else "")
            dialect = str(tv["dialect"]) if "dialect" in tv else (prev_t.dialect if prev_t else "")
            if "skills_dir" in tv:
                sdir = _remap_uri(tv["skills_dir"]) if tv["skills_dir"] is not None else None
            else:
                sdir = prev_t.skills_dir if prev_t else None
            if "entries" in tv and isinstance(tv["entries"], (list, tuple)):
                ep_list: list[EntryProjectionSpec] = []
                for ev in tv["entries"]:
                    if not isinstance(ev, Mapping) or ev.get("target") is None:
                        continue
                    ep_mode: Literal["inject", "copy"] = "copy" if str(ev.get("mode", "inject")) == "copy" else "inject"
                    ep_src_raw = str(ev.get("source", "aw.standard://AgentsStandards.md"))
                    if ep_src_raw.startswith("module://"):
                        ep_src_raw = str(_remap_uri(ep_src_raw))
                    ep_list.append(
                        EntryProjectionSpec(
                            target=_remap_uri(ev["target"]),
                            source=ep_src_raw,
                            mode=ep_mode,
                            marker=str(ev.get("marker", "YSCB_AGENTS")),
                        )
                    )
                entries_t = tuple(ep_list)
            else:
                entries_t = prev_t.entries if prev_t else ()
            supports_dmi = (
                bool(tv["supports_disable_model_invocation"])
                if "supports_disable_model_invocation" in tv
                else (prev_t.supports_disable_model_invocation if prev_t else False)
            )
            targets[str(tk)] = TargetSpec(
                description=desc,
                dialect=dialect,
                skills_dir=sdir,
                supports_disable_model_invocation=supports_dmi,
                entries=entries_t,
            )

    return _LoadedPackagingState(
        skills=skills,
        standards=standards,
        templates=templates,
        tokens=tokens,
        inserts=tuple(inserts),
        insert_owners=tuple(owners),
        macros=macros,
        targets=targets,
        provenance=state.provenance,
    )


def _load_packaging_state(
    ctx: TaskContext,
    donor_overlay: Optional[DonorCompileOverlay] = None,
) -> _LoadedPackagingState:
    agg = ctx.load_contributes()
    skills = dict(agg.decode_point("skills", dict[str, SkillSpec])) if agg.has_point("skills") else {}
    standards = dict(agg.decode_point("standards", dict[str, AssetSpec])) if agg.has_point("standards") else {}
    templates = dict(agg.decode_point("templates", dict[str, AssetSpec])) if agg.has_point("templates") else {}
    tokens = dict(agg.decode_point("tokens", dict[str, TokenSpec])) if agg.has_point("tokens") else {}
    inserts = agg.decode_point("inserts", tuple[InsertSpec, ...]) if agg.has_point("inserts") else ()
    macros = dict(agg.decode_point("macros", dict[str, MacroSpec])) if agg.has_point("macros") else {}
    targets = dict(agg.decode_point("targets", dict[str, TargetSpec])) if agg.has_point("targets") else {}

    insert_owners: list[str] = []
    for idx in range(len(inserts)):
        entry = agg.provenance.origin_for(f"/inserts/{idx}")
        insert_owners.append(entry.final_owner if entry is not None else "module")

    state = _LoadedPackagingState(
        skills=skills,
        standards=standards,
        templates=templates,
        tokens=tokens,
        inserts=inserts,
        insert_owners=tuple(insert_owners),
        macros=macros,
        targets=targets,
        provenance=agg.provenance,
    )
    if donor_overlay is not None:
        state = _merge_donor_overlay(state, donor_overlay)
    return state


def _validate_macro_registry(macros: Mapping[str, MacroSpec]) -> list[MacroDiagnostic]:
    diags: list[MacroDiagnostic] = []
    span_names = {k for k, v in macros.items() if v.kind == "span"}
    for mname, spec in sorted(macros.items()):
        if mname.endswith(".begin") or mname.endswith(".end"):
            diags.append(
                MacroDiagnostic(
                    call_id=f"macro:{mname}",
                    message=f"Macro name '{mname}' uses reserved suffix '.begin' or '.end'.",
                )
            )
        if spec.kind == "call":
            for sp in span_names:
                if mname.startswith(f"{sp}."):
                    diags.append(
                        MacroDiagnostic(
                            call_id=f"macro:{mname}",
                            message=f"Call macro '{mname}' collides with span macro namespace '{sp}.*'.",
                        )
                    )
    return diags


def _read_dir_children(
    ctx: TaskContext,
    dir_uri: SemanticUri,
    *,
    recursive: bool,
    overrides: Mapping[str, SemanticUri],
    reader: Callable[[TaskContext, SemanticUri], _TDirVal],
    flat_overrides_only: bool,
) -> tuple[dict[str, SemanticUri], dict[str, Optional[_TDirVal]]]:
    uris: dict[str, SemanticUri] = {}
    values: dict[str, Optional[_TDirVal]] = {}
    base_rel = dir_uri.rel_path.rstrip("/")
    try:
        entries = vfs_iter_entries_cached(ctx, dir_uri, recursive=recursive)
    except (FileNotFoundError, NotADirectoryError):
        entries = ()
    for ent in entries:
        ent_rel = ent.rel_path
        rel = ent_rel[len(base_rel) + 1 :] if base_rel and ent_rel.startswith(f"{base_rel}/") else ent.name
        if not rel or rel in overrides:
            continue
        try:
            values[rel] = reader(ctx, ent)
            uris[rel] = ent
        except (IsADirectoryError, FileNotFoundError):
            continue
    for ok, ou in overrides.items():
        if flat_overrides_only and ("/" in ok or "\\" in ok):
            continue
        uris[ok] = ou
        try:
            values[ok] = reader(ctx, ou)
        except FileNotFoundError:
            values[ok] = None
    return (uris, values)


def _read_dir_children_text(
    ctx: TaskContext,
    dir_uri: SemanticUri,
    *,
    recursive: bool,
    overrides: Mapping[str, SemanticUri],
) -> tuple[dict[str, SemanticUri], dict[str, Optional[str]]]:
    return _read_dir_children(
        ctx,
        dir_uri,
        recursive=recursive,
        overrides=overrides,
        reader=vfs_read_text_cached,
        flat_overrides_only=True,
    )


def _read_dir_children_bytes(
    ctx: TaskContext,
    dir_uri: SemanticUri,
    *,
    recursive: bool,
    overrides: Mapping[str, SemanticUri],
) -> tuple[dict[str, SemanticUri], dict[str, Optional[bytes]]]:
    return _read_dir_children(
        ctx,
        dir_uri,
        recursive=recursive,
        overrides=overrides,
        reader=vfs_read_bytes_cached,
        flat_overrides_only=False,
    )


def _group_skills_dirs(
    targets: Mapping[str, TargetSpec],
    active_targets: tuple[str, ...],
) -> list[tuple[SemanticUri, tuple[str, ...]]]:
    grouped: dict[str, tuple[SemanticUri, list[str]]] = {}
    for tid in active_targets:
        tspec = targets.get(tid)
        if tspec is None or tspec.skills_dir is None:
            continue
        key = str(tspec.skills_dir)
        if key not in grouped:
            grouped[key] = (tspec.skills_dir, [])
        grouped[key][1].append(tid)
    return [(uri, tuple(tids)) for uri, tids in grouped.values()]


def _group_entry_projections(
    targets: Mapping[str, TargetSpec],
    active_targets: tuple[str, ...],
) -> tuple[list[tuple[EntryProjectionSpec, tuple[str, ...]]], list[MacroDiagnostic]]:
    grouped: dict[str, tuple[EntryProjectionSpec, list[str]]] = {}
    diags: list[MacroDiagnostic] = []
    for tid in active_targets:
        tspec = targets.get(tid)
        if tspec is None:
            continue
        for ep in tspec.entries:
            key = str(ep.target)
            prev = grouped.get(key)
            if prev is None:
                grouped[key] = (ep, [tid])
            else:
                prev_ep, tids = prev
                if (prev_ep.source, prev_ep.mode, prev_ep.marker) != (ep.source, ep.mode, ep.marker):
                    diags.append(
                        MacroDiagnostic(
                            call_id=f"entry:{key}",
                            message=(
                                f"Conflicting EntryProjectionSpec on '{key}' between targets "
                                f"{tids[0]!r} and {tid!r} (source/mode/marker mismatch)."
                            ),
                        )
                    )
                    continue
                tids.append(tid)
    return ([(ep, tuple(tids)) for ep, tids in grouped.values()], diags)


def _standard_output_name(asset_id: str, spec: AssetSpec) -> str:
    if asset_id.endswith(".md"):
        return asset_id
    src_name = spec.source.name
    return src_name if src_name.endswith(".md") else f"{asset_id}.md"


def _template_output_name(asset_id: str, spec: AssetSpec) -> str:
    if asset_id.endswith(".tmpl.md"):
        return asset_id
    src_name = spec.source.name
    if src_name.endswith(".tmpl.md"):
        return src_name
    stem = asset_id[:-3] if asset_id.endswith(".md") else asset_id
    return f"{stem}.tmpl.md"
