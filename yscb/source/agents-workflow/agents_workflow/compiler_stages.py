"""Two-stage batch macro compilation, locale validation, and multi-tier asset rendering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import json
from typing import Final, Literal, Optional

from core.surface.sdk import SemanticUri, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import (
    AwConfig,
    EnclosingRegion,
    EntryProjectionSpec,
    MacroCallItem,
    MacroDiagnostic,
    MacroEvalRequest,
    MacroEvalResult,
    MacroSpec,
    TargetSpec,
)
from yscb.ast.sdk import SyntaxRegion

from ._prof import prof_scope
from ._vfs_cache import (
    mark_compile_non_cacheable,
    vfs_exists_cached,
    vfs_iter_entries_cached,
    vfs_read_json_cached,
    vfs_read_text_cached,
)
from .affix import resolve_effective_skill_names
from .ast_adapter import (
    MarkdownRegionItem,
    extract_html_comment_byte_spans,
    query_markdown_regions_chunked,
)
from .autonum import apply_autonum_pass
from .builtins_macros import (
    BuiltinMacroContext,
    eval_macro_if,
    eval_macro_ignore,
    eval_macro_include,
    eval_macro_lang,
    eval_macro_literal,
    eval_macro_locale,
    eval_macro_num,
    eval_macro_path,
    eval_macro_skill,
    eval_macro_slot,
    eval_macro_task,
    eval_macro_workflows_catalog,
)
from ._config_inspect import compute_config_fingerprint
from .compiler_state import (
    CompiledFileArtifact,
    CompiledWorkspaceBundle,
    DonorCompileOverlay,
    _LoadedPackagingState,
    _group_entry_projections,
    _group_skills_dirs,
    _read_dir_children_bytes,
    _read_dir_children_text,
    _standard_output_name,
    _template_output_name,
    _validate_macro_registry,
)
from .frontmatter import (
    has_frontmatter_delimiters,
    parse_frontmatter,
    rewrite_frontmatter_name,
    upsert_frontmatter_bool,
)
from .i18n import template_candidate_uris
from .macro_parser import ParsedMacroInvocation, parse_macro_invocations

_MAX_STAGE_PASSES: Final[int] = 8
_MAX_LIVENESS_PASSES: Final[int] = 4
_MAX_SKILL_DESCRIPTION_CHARS: Final[int] = 1024
_COMPILER_REGION_KINDS: Final[tuple[str, ...]] = (
    "frontmatter",
    "fenced_code_block",
    "table_row",
    "code_span",
    "link_destination",
    "html_block",
    "html_tag",
)
_REGION_PRIORITY: Final[dict[str, int]] = {
    "frontmatter": 5,
    "link_destination": 4,
    "fenced_code_block": 3,
    "table_row": 2,
    "code_span": 1,
}
_RANK_TO_REGION: Final[tuple[EnclosingRegion, ...]] = (
    "prose",
    "code_span",
    "table_row",
    "fenced_code_block",
    "link_destination",
    "frontmatter",
)


def _classify_enclosing_region(byte_offset: int, regions: Sequence[SyntaxRegion]) -> EnclosingRegion:
    """Classify enclosing syntax region with GFM table-row precedence over inline code_span."""
    best_rank = 0
    for reg in regions:
        sp = reg.span
        if sp.start_byte <= byte_offset < sp.end_byte:
            rk = _REGION_PRIORITY.get(reg.kind, 0)
            if rk > best_rank:
                best_rank = rk
                if best_rank == 5:
                    return "frontmatter"
    return _RANK_TO_REGION[best_rank]


def _apply_char_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping (start_char, end_char, replacement) edits directly on str without UTF-8 round-trips."""
    if not edits:
        return text
    if len(edits) > 1:
        edits.sort(key=lambda item: (item[0], item[1]))
    chunks: list[str] = []
    cursor = 0
    for s_c, e_c, rep in edits:
        if s_c < cursor or e_c < s_c:
            raise ValueError(f"Overlapping or inverted char edit [{s_c}, {e_c}) after cursor {cursor}")
        if s_c > cursor:
            chunks.append(text[cursor:s_c])
        if rep:
            chunks.append(rep)
        cursor = e_c
    if cursor < len(text):
        chunks.append(text[cursor:])
    return "".join(chunks)


def _merge_target_values(
    active_targets: tuple[str, ...],
    per_target: Mapping[str, str],
    enclosing_region: EnclosingRegion,
) -> str:
    ordered_vals: list[str] = []
    seen: set[str] = set()
    for tid in active_targets:
        val = per_target.get(tid)
        if val is None or val == "":
            continue
        if val not in seen:
            seen.add(val)
            ordered_vals.append(val)
    if not ordered_vals:
        return ""
    if len(ordered_vals) == 1 or enclosing_region == "link_destination":
        return ordered_vals[0]
    sep = " \\| " if enclosing_region == "table_row" else " | "
    return sep.join(ordered_vals)


def _load_locale_key_sets(
    ctx: TaskContext,
    targets: Mapping[str, TargetSpec],
    active_targets: tuple[str, ...],
    *,
    donor_overlay: Optional[DonorCompileOverlay] = None,
) -> tuple[frozenset[str], list[MacroDiagnostic]]:
    diags: list[MacroDiagnostic] = []
    def_keys: set[str] = set()
    checked_dialects: set[str] = set()
    locale_root = (
        SemanticUri.parse(donor_overlay.source_root_uri).join("locales")
        if (donor_overlay is not None and donor_overlay.module_id == "agents-workflow")
        else SemanticUri("module", "agents-workflow/locales")
    )
    def_uri = locale_root.join("definition.json")
    try:
        raw_def_txt = vfs_read_text_cached(ctx, def_uri)
    except FileNotFoundError:
        raw_def_txt = None
    if raw_def_txt is not None:
        try:
            raw_def = json.loads(raw_def_txt)
            if isinstance(raw_def, Mapping):
                def_keys = {str(k) for k in raw_def.keys()}
        except (ValueError, YscbError) as exc:
            diags.append(MacroDiagnostic(call_id="locale:def", message=f"Invalid locales/definition.json: {exc}"))
    for tid in active_targets:
        tspec = targets.get(tid)
        if tspec is None or not tspec.dialect or tspec.dialect in checked_dialects:
            continue
        checked_dialects.add(tspec.dialect)
        d_uri = locale_root.join(f"{tspec.dialect}.json")
        try:
            raw_d_txt = vfs_read_text_cached(ctx, d_uri)
        except FileNotFoundError:
            if def_keys:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"locale:{tspec.dialect}",
                        message=f"Missing dialect locale bundle '{d_uri}' for active target '{tid}'.",
                    )
                )
            continue
        try:
            raw_d = json.loads(raw_d_txt)
            d_set = frozenset(str(k) for k in raw_d.keys()) if isinstance(raw_d, Mapping) else frozenset()
            missing = sorted(def_keys - d_set)
            if missing:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"locale:{tspec.dialect}",
                        message=f"Dialect bundle '{tspec.dialect}.json' is missing required keys: {', '.join(missing)}.",
                        fix_hint="Add all keys declared in locales/definition.json to this dialect bundle.",
                    )
                )
        except (ValueError, YscbError) as exc:
            diags.append(MacroDiagnostic(call_id=f"locale:{tspec.dialect}", message=f"Invalid dialect bundle '{d_uri}': {exc}"))
    return (frozenset(def_keys), diags)


@dataclass(frozen=True, slots=True)
class _DocCompileInput:
    doc_id: str
    text: str
    source_uri: SemanticUri
    output_uri: Optional[SemanticUri]
    active_targets: tuple[str, ...]
    shared_target_output: bool = False


def _dispatch_macro_batch(
    mctx: BuiltinMacroContext,
    macro_name: str,
    spec: MacroSpec,
    req: MacroEvalRequest,
    *,
    known_standards: frozenset[str],
    known_templates: frozenset[str],
) -> MacroEvalResult:
    tid_str = spec.task.value
    if tid_str == "agents-workflow.macro_ignore":
        return eval_macro_ignore(req)
    if tid_str == "agents-workflow.macro_slot":
        return eval_macro_slot(mctx, req)
    if tid_str == "agents-workflow.macro_include":
        return eval_macro_include(mctx, req)
    if tid_str == "agents-workflow.macro_literal":
        return eval_macro_literal(req)
    if tid_str == "agents-workflow.macro_if":
        return eval_macro_if(mctx, req)
    if tid_str == "agents-workflow.macro_path":
        return eval_macro_path(mctx, req, known_standards=known_standards, known_templates=known_templates)
    if tid_str == "agents-workflow.macro_locale":
        return eval_macro_locale(mctx, req)
    if tid_str == "agents-workflow.macro_lang":
        return eval_macro_lang(mctx, req)
    if tid_str == "agents-workflow.macro_num":
        return eval_macro_num(req)
    if tid_str == "agents-workflow.macro_skill":
        return eval_macro_skill(mctx, req)
    if tid_str == "agents-workflow.macro_task":
        return eval_macro_task(mctx, req)
    if tid_str == "agents-workflow.macro_workflows_catalog":
        return eval_macro_workflows_catalog(mctx.ctx, req)
    if mctx.donor_tasks_index is not None:
        donor_mod_id, donor_idx = mctx.donor_tasks_index
        if tid_str.startswith(f"{donor_mod_id}."):
            raw_tasks = donor_idx.get("tasks")
            has_donor_task = isinstance(raw_tasks, (list, tuple)) and any(
                isinstance(item, Mapping) and item.get("task_id") == tid_str for item in raw_tasks
            )
            if has_donor_task:
                inst_has_task = False
                if vfs_exists_cached(mctx.ctx, SemanticUri("module", f"{donor_mod_id}/manifest.json")):
                    try:
                        inst_idx = vfs_read_json_cached(
                            mctx.ctx, SemanticUri("module", f"{donor_mod_id}/tasks.index.json")
                        )
                        inst_tasks = inst_idx.get("tasks") if isinstance(inst_idx, Mapping) else None
                        inst_has_task = isinstance(inst_tasks, (list, tuple)) and any(
                            isinstance(item, Mapping) and item.get("task_id") == tid_str for item in inst_tasks
                        )
                    except (FileNotFoundError, ValueError, YscbError, OSError):
                        inst_has_task = False
                if not inst_has_task:
                    return MacroEvalResult(
                        values={it.call_id: f"[dry-run:{macro_name}]" for it in req.items}
                    )
    ref = TaskRef(task_id=spec.task, input_type=MacroEvalRequest, output_type=MacroEvalResult)
    mark_compile_non_cacheable()
    outcome = mctx.ctx.call(ref, req)
    if not outcome.ok or outcome.value is None:
        err_msg = outcome.error.message if outcome.error is not None else f"Macro task '{tid_str}' failed."
        return MacroEvalResult(
            diagnostics=tuple(
                MacroDiagnostic(call_id=it.call_id, line=it.line, message=f"Macro '@{{{macro_name}}}' task failed: {err_msg}")
                for it in req.items
            )
        )
    return outcome.value


def _run_stage_batch(
    mctx: BuiltinMacroContext,
    docs: Sequence[_DocCompileInput],
    macro_specs: Mapping[str, MacroSpec],
    *,
    stage: Literal["stage1", "stage2"],
    known_standards: frozenset[str] = frozenset(),
    known_templates: frozenset[str] = frozenset(),
    diverged_outputs: Optional[dict[str, tuple[str, ...]]] = None,
    region_cache: Optional[dict[str, tuple[SyntaxRegion, ...]]] = None,
) -> tuple[dict[str, str], list[MacroDiagnostic]]:
    cur_texts: dict[str, str] = {d.doc_id: d.text for d in docs}
    doc_meta: dict[str, _DocCompileInput] = {d.doc_id: d for d in docs}
    diags: list[MacroDiagnostic] = []
    dirty_ids: list[str] = [d.doc_id for d in docs]
    literal_stash: dict[str, str] = {}
    literal_seq = 0
    cache: dict[str, tuple[SyntaxRegion, ...]] = region_cache if region_cache is not None else {}
    deferred_num_invs: dict[str, tuple[ParsedMacroInvocation, ...]] = {}
    cycled_ids: set[str] = set()

    for pass_idx in range(_MAX_STAGE_PASSES):
        candidates = [did for did in dirty_ids if "@{" in cur_texts[did]]
        if not candidates:
            break
        uncached_by_text: dict[str, str] = {}
        for did in candidates:
            txt = cur_texts[did]
            if txt not in cache and txt not in uncached_by_text:
                uncached_by_text[txt] = did
        if uncached_by_text:
            region_items = tuple(
                MarkdownRegionItem(path=did, content=txt) for txt, did in uncached_by_text.items()
            )
            with prof_scope(mctx.ctx, "Aw/CompileQueryRegions"):
                fetched = query_markdown_regions_chunked(mctx.ctx, region_items, kinds=_COMPILER_REGION_KINDS)
            for txt, did in uncached_by_text.items():
                cache[txt] = fetched[did].regions if did in fetched else ()

        parsed_by_doc: dict[str, tuple[ParsedMacroInvocation, ...]] = {}
        grouped_items: dict[str, list[tuple[str, ParsedMacroInvocation, MacroCallItem]]] = {}

        for did in candidates:
            text = cur_texts[did]
            regs = cache.get(text, ())
            html_spans = (
                extract_html_comment_byte_spans(text.encode("utf-8"), regs)
                if (regs and "<!--" in text)
                else ()
            )
            invs, p_diags = parse_macro_invocations(text, macro_specs, stage=stage, html_comment_spans=html_spans)
            for pd in p_diags:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"{did}:{pd.call_id}",
                        line=pd.line,
                        message=f"[{did}] {pd.message}",
                        fix_hint=pd.fix_hint,
                        severity=pd.severity,
                    )
                )
            if not invs:
                deferred_num_invs.pop(did, None)
                continue
            if stage == "stage2":
                num_invs = tuple(
                    inv for inv in invs if macro_specs[inv.macro_name].task.value == "agents-workflow.macro_num"
                )
                if num_invs:
                    deferred_num_invs[did] = num_invs
                else:
                    deferred_num_invs.pop(did, None)
                active_invs = tuple(
                    inv for inv in invs if macro_specs[inv.macro_name].task.value != "agents-workflow.macro_num"
                )
                if not active_invs:
                    continue
            else:
                active_invs = invs
            parsed_by_doc[did] = active_invs
            meta = doc_meta[did]
            need_byte_off = bool(regs)
            is_ascii = text.isascii() if need_byte_off else True
            last_c = 0
            last_b = 0
            for inv_i, inv in enumerate(active_invs):
                call_id = f"{did}#{pass_idx}:{inv_i}"
                if need_byte_off:
                    if is_ascii:
                        b_off = inv.start_char
                    else:
                        s_c = inv.start_char
                        if s_c >= last_c:
                            last_b += len(text[last_c:s_c].encode("utf-8"))
                        else:
                            last_b = len(text[:s_c].encode("utf-8"))
                        last_c = s_c
                        b_off = last_b
                    enclosing = _classify_enclosing_region(b_off, regs)
                else:
                    enclosing = "prose"
                item = MacroCallItem(
                    call_id=call_id,
                    source_uri=meta.source_uri,
                    output_uri=meta.output_uri,
                    line=inv.line,
                    enclosing_region=enclosing,
                    active_targets=meta.active_targets,
                    args=inv.args,
                    kwargs=inv.kwargs,
                    branches=inv.branches,
                )
                grouped_items.setdefault(inv.macro_name, []).append((did, inv, item))
        if not grouped_items:
            break

        resolved_by_doc: dict[str, list[tuple[ParsedMacroInvocation, str]]] = {}
        for mname in sorted(grouped_items.keys()):
            entries = grouped_items[mname]
            spec = macro_specs[mname]
            req = MacroEvalRequest(macro_name=mname, stage=stage, items=tuple(e[2] for e in entries))
            res = _dispatch_macro_batch(
                mctx, mname, spec, req, known_standards=known_standards, known_templates=known_templates
            )
            for rd in res.diagnostics:
                diags.append(rd)
            is_opaque_span = spec.kind == "span" and not spec.parse_inner
            for did, inv, item in entries:
                meta = doc_meta[did]
                if item.call_id in res.per_target_values:
                    pt_vals = res.per_target_values[item.call_id]
                    rep_str = _merge_target_values(item.active_targets, pt_vals, item.enclosing_region)
                    resolved_by_doc.setdefault(did, []).append((inv, rep_str))
                elif item.call_id in res.values:
                    if (
                        diverged_outputs is not None
                        and mname == "if"
                        and meta.shared_target_output
                        and meta.output_uri is not None
                        and len(item.active_targets) > 1
                        and any(
                            type(br.kwargs.get("target")) is str
                            and br.kwargs["target"] in item.active_targets
                            for br in item.branches
                        )
                    ):
                        diverged_outputs[str(meta.output_uri)] = item.active_targets
                    rep_val = res.values[item.call_id]
                    if is_opaque_span and "@{" in rep_val:
                        sentinel = f"\x00AW_LITERAL_{literal_seq}\x00"
                        literal_seq += 1
                        literal_stash[sentinel] = rep_val
                        rep_val = sentinel
                    resolved_by_doc.setdefault(did, []).append((inv, rep_val))

        next_dirty: list[str] = []
        for did, pairs in resolved_by_doc.items():
            text = cur_texts[did]
            char_edits: list[tuple[int, int, str]] = []
            for inv, rep_str in pairs:
                if inv.kind == "call" and rep_str == "" and inv.is_standalone:
                    s_c, e_c = inv.standalone_start, inv.standalone_end
                else:
                    s_c, e_c = inv.start_char, inv.end_char
                char_edits.append((s_c, e_c, rep_str))
            new_text = _apply_char_edits(text, char_edits)
            if new_text != text:
                cur_texts[did] = new_text
                deferred_num_invs.pop(did, None)
                next_dirty.append(did)
        dirty_ids = next_dirty
        if not dirty_ids:
            break
    else:
        for did in dirty_ids:
            if "@{" in cur_texts[did]:
                cycled_ids.add(did)
                diags.append(
                    MacroDiagnostic(
                        call_id=f"cycle:{did}",
                        message=f"[{did}] Exceeded max {stage} macro expansion passes ({_MAX_STAGE_PASSES}); possible include/slot cycle.",
                    )
                )

    if stage == "stage2" and deferred_num_invs:
        for did, num_invs in deferred_num_invs.items():
            if did in cycled_ids or not num_invs:
                continue
            numbered_txt, num_diags = apply_autonum_pass(did, cur_texts[did], num_invs)
            cur_texts[did] = numbered_txt
            diags.extend(num_diags)

    if literal_stash:
        for did, txt in list(cur_texts.items()):
            if "\x00AW_LITERAL_" in txt:
                for sent, orig_body in literal_stash.items():
                    if sent in txt:
                        txt = txt.replace(sent, orig_body)
                cur_texts[did] = txt
    return (cur_texts, diags)


def _compile_workspace_bundle_uncached(
    ctx: TaskContext,
    *,
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    core_config_snapshot: Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]],
    state: _LoadedPackagingState,
    target_filter: Optional[str],
    donor_overlay: Optional[DonorCompileOverlay],
    recorded_configs: dict[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]],
) -> CompiledWorkspaceBundle:
    diags: list[MacroDiagnostic] = []
    diags.extend(_validate_macro_registry(state.macros))

    raw_targets = (target_filter,) if target_filter else aw_cfg.release_targets
    active_targets_list: list[str] = []
    for tid in raw_targets:
        if tid not in state.targets:
            diags.append(
                MacroDiagnostic(
                    call_id=f"target:{tid}",
                    message=f"Unknown release target '{tid}'.",
                    fix_hint=f"Run 'yscb aw target remove {tid}' or register the target. Registered targets: {', '.join(sorted(state.targets.keys()))}.",
                )
            )
            continue
        if tid not in active_targets_list:
            active_targets_list.append(tid)
    active_targets = tuple(active_targets_list)

    def_keys, loc_diags = _load_locale_key_sets(
        ctx, state.targets, active_targets, donor_overlay=donor_overlay
    )
    diags.extend(loc_diags)

    entry_groups, ep_diags = _group_entry_projections(state.targets, active_targets)
    diags.extend(ep_diags)
    skill_dir_groups = _group_skills_dirs(state.targets, active_targets)

    valid_skill_flags: dict[str, bool] = {}
    skill_raw_texts: dict[str, str] = {}
    for sid, sspec in sorted(state.skills.items()):
        if sspec.source is None:
            diags.append(MacroDiagnostic(call_id=f"skill:{sid}", message=f"Skill '{sid}' is missing required 'source' URI."))
            continue
        skill_md_uri = sspec.source.join("SKILL.md")
        try:
            skill_raw_texts[sid] = vfs_read_text_cached(ctx, skill_md_uri)
        except FileNotFoundError:
            diags.append(MacroDiagnostic(call_id=f"skill:{sid}", message=f"Skill '{sid}' missing SKILL.md at '{skill_md_uri}'."))
            continue
        for rk in sorted(sspec.references.keys()):
            if "/" in rk or "\\" in rk or not rk.endswith(".md"):
                diags.append(
                    MacroDiagnostic(
                        call_id=f"skill:{sid}:ref:{rk}",
                        message=f"Skill '{sid}' reference key '{rk}' must be a 1-level-deep '*.md' filename.",
                    )
                )
        valid_skill_flags[sid] = sspec.apply_affix

    try:
        eff_names = resolve_effective_skill_names(valid_skill_flags, aw_cfg.skill_prefix, aw_cfg.skill_postfix)
    except ValueError as exc:
        diags.append(MacroDiagnostic(call_id="affix", message=str(exc)))
        eff_names = {sid: sid for sid in valid_skill_flags}

    std_names = {aid: _standard_output_name(aid, sp) for aid, sp in state.standards.items()}
    tmpl_names = {aid: _template_output_name(aid, sp) for aid, sp in state.templates.items()}
    known_stds = frozenset(std_names.values())
    known_tmpls = frozenset(tmpl_names.values())

    return _compile_all_tiers(
        ctx=ctx,
        aw_cfg=aw_cfg,
        locale_chain=locale_chain,
        core_config_snapshot=core_config_snapshot,
        state=state,
        active_targets=active_targets,
        skill_dir_groups=skill_dir_groups,
        entry_groups=entry_groups,
        eff_names=eff_names,
        skill_raw_texts=skill_raw_texts,
        std_names=std_names,
        tmpl_names=tmpl_names,
        known_stds=known_stds,
        known_tmpls=known_tmpls,
        def_keys=def_keys,
        initial_diags=diags,
        donor_uri_remap=(
            (donor_overlay.module_id, SemanticUri.parse(donor_overlay.source_root_uri))
            if donor_overlay is not None
            else None
        ),
        donor_tasks_index=(
            (donor_overlay.module_id, donor_overlay.donor_tasks_index)
            if (donor_overlay is not None and donor_overlay.donor_tasks_index is not None)
            else None
        ),
        recorded_configs=recorded_configs,
    )


def _compile_all_tiers(
    *,
    ctx: TaskContext,
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    core_config_snapshot: Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]],
    state: _LoadedPackagingState,
    active_targets: tuple[str, ...],
    skill_dir_groups: Sequence[tuple[SemanticUri, tuple[str, ...]]],
    entry_groups: Sequence[tuple[EntryProjectionSpec, tuple[str, ...]]],
    eff_names: Mapping[str, str],
    skill_raw_texts: Mapping[str, str],
    std_names: Mapping[str, str],
    tmpl_names: Mapping[str, str],
    known_stds: frozenset[str],
    known_tmpls: frozenset[str],
    def_keys: frozenset[str],
    initial_diags: list[MacroDiagnostic],
    donor_uri_remap: Optional[tuple[str, SemanticUri]] = None,
    donor_tasks_index: Optional[tuple[str, Mapping[str, JsonValue]]] = None,
    recorded_configs: Optional[dict[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]] = None,
) -> CompiledWorkspaceBundle:
    diags = list(initial_diags)
    artifacts: list[CompiledFileArtifact] = []
    skill_descriptions: dict[str, str] = {}

    s1_mctx = BuiltinMacroContext(
        ctx=ctx,
        aw_config=aw_cfg,
        tokens=state.tokens,
        inserts=state.inserts,
        insert_owners=state.insert_owners,
        targets=state.targets,
        skills=state.skills,
        live_skills=frozenset(eff_names.keys()),
        eff_skill_names=eff_names,
        locale_def_keys=def_keys,
        locale_chain=locale_chain,
        donor_uri_remap=donor_uri_remap,
        donor_tasks_index=donor_tasks_index,
    )
    if core_config_snapshot is not None:
        s1_mctx.config_cache["core"] = core_config_snapshot

    skill_s1_docs: list[_DocCompileInput] = []
    skill_doc_info: dict[str, tuple[str, SemanticUri, tuple[str, ...]]] = {}
    for sid in sorted(eff_names.keys()):
        sspec = state.skills[sid]
        if sspec.source is None:
            continue
        src_u = sspec.source.join("SKILL.md")
        raw_txt = skill_raw_texts[sid]
        if not raw_txt.lstrip().startswith("@{") and not has_frontmatter_delimiters(raw_txt):
            diags.append(
                MacroDiagnostic(call_id=f"fm:{sid}", message=f"Skill '{sid}' SKILL.md is missing '---' frontmatter delimiters.")
            )
            continue
        groups_to_run = skill_dir_groups if skill_dir_groups else ((SemanticUri("project", ".agents/skills"), active_targets),)
        for g_idx, (sdir_u, g_tids) in enumerate(groups_to_run):
            did = f"skill:{sid}@{g_idx}"
            out_u = sdir_u.join(eff_names[sid]).join("SKILL.md")
            skill_s1_docs.append(
                _DocCompileInput(did, raw_txt, src_u, out_u, g_tids, shared_target_output=(len(g_tids) > 1))
            )
            skill_doc_info[did] = (sid, out_u, g_tids)

    region_cache: dict[str, tuple[SyntaxRegion, ...]] = {}
    with prof_scope(ctx, "Aw/CompileSkillsStage1"):
        skill_after_s1, d_s1 = _run_stage_batch(
            s1_mctx, skill_s1_docs, state.macros, stage="stage1", region_cache=region_cache
        )
    diags.extend(d_s1)

    live_skills: frozenset[str] = frozenset(eff_names.keys())
    skill_after_s2: dict[str, str] = {}
    last_s2_diags: list[MacroDiagnostic] = []
    skill_divergences: dict[str, tuple[str, ...]] = {}
    with prof_scope(ctx, "Aw/CompileSkillsStage2"):
        for _pass in range(_MAX_LIVENESS_PASSES):
            skill_divergences = {}
            s2_mctx = replace(s1_mctx, live_skills=live_skills)
            s2_inputs = [
                _DocCompileInput(
                    d.doc_id,
                    skill_after_s1[d.doc_id],
                    d.source_uri,
                    d.output_uri,
                    d.active_targets,
                    shared_target_output=d.shared_target_output,
                )
                for d in skill_s1_docs
            ]
            skill_after_s2, last_s2_diags = _run_stage_batch(
                s2_mctx,
                s2_inputs,
                state.macros,
                stage="stage2",
                known_standards=known_stds,
                known_templates=known_tmpls,
                diverged_outputs=skill_divergences,
                region_cache=region_cache,
            )
            next_live = frozenset(
                skill_doc_info[did][0]
                for did, out_txt in skill_after_s2.items()
                if out_txt.strip() != ""
            )
            if next_live == live_skills:
                break
            live_skills = next_live
    diags.extend(last_s2_diags)

    final_mctx = replace(s1_mctx, live_skills=live_skills)

    compiled_skill_md_by_key: dict[tuple[str, str], str] = {}
    for did, out_txt in skill_after_s2.items():
        if not out_txt.strip():
            continue
        sid, out_u, _g_tids = skill_doc_info[did]
        try:
            pfm = parse_frontmatter(out_txt)
            fm_name = pfm.fields.get("name")
            fm_desc = pfm.fields.get("description")
            if fm_name != sid:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"fm:{sid}",
                        message=f"Skill '{sid}' SKILL.md frontmatter name {fm_name!r} does not match skill id '{sid}'.",
                    )
                )
                continue
            if type(fm_desc) is not str or not fm_desc.strip():
                diags.append(
                    MacroDiagnostic(
                        call_id=f"fm:{sid}",
                        message=f"Skill '{sid}' SKILL.md frontmatter must declare a non-empty 'description'.",
                    )
                )
                continue
            desc_clean = fm_desc.strip()
            if "<" in desc_clean or ">" in desc_clean:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"fm:{sid}",
                        message=f"Skill '{sid}' SKILL.md frontmatter 'description' must not contain '<' or '>'.",
                    )
                )
                continue
            if len(desc_clean) > _MAX_SKILL_DESCRIPTION_CHARS:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"fm:{sid}",
                        message=(
                            f"Skill '{sid}' SKILL.md frontmatter 'description' exceeds "
                            f"{_MAX_SKILL_DESCRIPTION_CHARS} chars ({len(desc_clean)})."
                        ),
                    )
                )
                continue
            skill_descriptions[sid] = desc_clean
            rewritten = rewrite_frontmatter_name(out_txt, eff_names[sid]).replace("\r\n", "\n").replace("\r", "\n")
            if (
                state.skills[sid].trigger == "explicit"
                and _g_tids
                and all(
                    (ts := state.targets.get(tid)) is not None and ts.supports_disable_model_invocation
                    for tid in _g_tids
                )
            ):
                rewritten = upsert_frontmatter_bool(rewritten, "disable-model-invocation", True)
        except ValueError as exc:
            diags.append(MacroDiagnostic(call_id=f"fm:{sid}", message=f"Skill '{sid}' invalid Post-Stage-2 YAML frontmatter: {exc}"))
            continue
        compiled_skill_md_by_key[(sid, str(out_u.parent))] = rewritten
        if skill_dir_groups:
            artifacts.append(CompiledFileArtifact(out_u, 2, "skill_md", rewritten.encode("utf-8")))

    other_divergences: dict[str, tuple[str, ...]] = {}
    _compile_skill_companions_and_other_tiers(
        ctx=ctx,
        aw_cfg=aw_cfg,
        state=state,
        final_mctx=final_mctx,
        active_targets=active_targets,
        skill_dir_groups=skill_dir_groups,
        entry_groups=entry_groups,
        eff_names=eff_names,
        live_skills=live_skills,
        std_names=std_names,
        tmpl_names=tmpl_names,
        known_stds=known_stds,
        known_tmpls=known_tmpls,
        compiled_skill_md_by_key=compiled_skill_md_by_key,
        artifacts=artifacts,
        diags=diags,
        diverged_outputs=other_divergences,
        region_cache=region_cache,
    )

    for div_map in (skill_divergences, other_divergences):
        for div_key in sorted(div_map.keys()):
            t_names = div_map[div_key]
            if len(t_names) > 1:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"multi_target_divergence:{div_key}",
                        message=f"Shared output '{div_key}' uses target-specific '@{{if}}(target=...)' across shared targets ({', '.join(t_names)}).",
                        severity="WARN",
                    )
                )

    seen_art_bytes: dict[str, bytes] = {}
    for art in artifacts:
        u_str = str(art.output_uri)
        prev_b = seen_art_bytes.get(u_str)
        if prev_b is not None and prev_b != art.content_bytes:
            diags.append(
                MacroDiagnostic(
                    call_id=f"shared_path_collision:{u_str}",
                    message=f"Multiple compiled artifacts collided on '{u_str}' with non-identical content.",
                    severity="WARN",
                )
            )
        else:
            seen_art_bytes[u_str] = art.content_bytes

    managed_skill_dir_rels: list[str] = []
    for sdir_uri, _tids in skill_dir_groups:
        if sdir_uri.scheme == "project":
            base_r = sdir_uri.rel_path.strip("/")
            for sid in sorted(live_skills):
                if sid not in eff_names:
                    continue
                skill_root = sdir_uri.join(eff_names[sid])
                if (sid, str(skill_root)) not in compiled_skill_md_by_key:
                    continue
                managed_skill_dir_rels.append(f"{base_r}/{eff_names[sid]}")

    if recorded_configs is not None:
        recorded_configs.update(final_mctx.config_cache)
    config_fingerprints = {
        mod_id: compute_config_fingerprint(eff, sc)
        for mod_id, (eff, sc) in sorted(final_mctx.config_cache.items())
    }

    return CompiledWorkspaceBundle(
        artifacts=tuple(sorted(artifacts, key=lambda a: (a.tier, str(a.output_uri)))),
        active_targets=active_targets,
        live_skills=live_skills,
        eff_skill_names=eff_names,
        managed_skill_dir_rels=tuple(sorted(set(managed_skill_dir_rels))),
        diagnostics=tuple(diags),
        skill_descriptions=skill_descriptions,
        included_uris=tuple(sorted(s1_mctx.included_uris)),
        config_fingerprints=config_fingerprints,
    )


def _compile_skill_companions_and_other_tiers(
    *,
    ctx: TaskContext,
    aw_cfg: AwConfig,
    state: _LoadedPackagingState,
    final_mctx: BuiltinMacroContext,
    active_targets: tuple[str, ...],
    skill_dir_groups: Sequence[tuple[SemanticUri, tuple[str, ...]]],
    entry_groups: Sequence[tuple[EntryProjectionSpec, tuple[str, ...]]],
    eff_names: Mapping[str, str],
    live_skills: frozenset[str],
    std_names: Mapping[str, str],
    tmpl_names: Mapping[str, str],
    known_stds: frozenset[str],
    known_tmpls: frozenset[str],
    compiled_skill_md_by_key: Mapping[tuple[str, str], str],
    artifacts: list[CompiledFileArtifact],
    diags: list[MacroDiagnostic],
    diverged_outputs: Optional[dict[str, tuple[str, ...]]] = None,
    region_cache: Optional[dict[str, tuple[SyntaxRegion, ...]]] = None,
) -> None:
    text_docs: list[_DocCompileInput] = []
    text_meta: dict[str, tuple[Literal[1, 2, 3], Literal["entry_inject", "entry_copy", "skill_ref", "standard", "template"], SemanticUri, str, Optional[tuple[str, str, str]]]] = {}

    for sid in sorted(live_skills):
        sspec = state.skills[sid]
        if sspec.source is None:
            continue
        active_groups = [
            (g_idx, sdir_u.join(eff_names[sid]), g_tids)
            for g_idx, (sdir_u, g_tids) in enumerate(skill_dir_groups)
            if (sid, str(sdir_u.join(eff_names[sid]))) in compiled_skill_md_by_key
        ]
        if not active_groups:
            continue
        try:
            skill_root_names = {ent.name for ent in vfs_iter_entries_cached(ctx, sspec.source, recursive=False)}
        except (FileNotFoundError, NotADirectoryError):
            skill_root_names = set()
        if "references" in skill_root_names or sspec.references:
            merged_refs, ref_texts = _read_dir_children_text(
                ctx,
                sspec.source.join("references"),
                recursive=False,
                overrides=sspec.references,
            )
        else:
            merged_refs, ref_texts = {}, {}
        if "scripts" in skill_root_names or sspec.scripts:
            merged_scripts, script_bytes = _read_dir_children_bytes(
                ctx,
                sspec.source.join("scripts"),
                recursive=True,
                overrides=sspec.scripts,
            )
        else:
            merged_scripts, script_bytes = {}, {}
        if "assets" in skill_root_names or sspec.assets:
            merged_assets, asset_bytes = _read_dir_children_bytes(
                ctx,
                sspec.source.join("assets"),
                recursive=True,
                overrides=sspec.assets,
            )
        else:
            merged_assets, asset_bytes = {}, {}

        for g_idx, skill_root, g_tids in active_groups:
            for rk, ru in sorted(merged_refs.items()):
                r_txt = ref_texts[rk]
                if r_txt is None:
                    diags.append(MacroDiagnostic(call_id=f"ref:{sid}:{rk}", message=f"Skill '{sid}' reference URI not found: '{ru}'."))
                    continue
                did = f"ref:{sid}:{rk}@{g_idx}"
                out_u = skill_root.join("references").join(rk)
                text_docs.append(
                    _DocCompileInput(did, r_txt, ru, out_u, g_tids, shared_target_output=(len(g_tids) > 1))
                )
                text_meta[did] = (2, "skill_ref", out_u, "", (sid, str(skill_root), rk))
            for sk, su in sorted(merged_scripts.items()):
                s_data = script_bytes[sk]
                if s_data is None:
                    diags.append(MacroDiagnostic(call_id=f"script:{sid}:{sk}", message=f"Skill '{sid}' script URI not found: '{su}'."))
                    continue
                artifacts.append(CompiledFileArtifact(skill_root.join("scripts").join(sk), 2, "skill_script", s_data, executable=True))
            for ak, au in sorted(merged_assets.items()):
                a_data = asset_bytes[ak]
                if a_data is None:
                    diags.append(MacroDiagnostic(call_id=f"asset:{sid}:{ak}", message=f"Skill '{sid}' asset URI not found: '{au}'."))
                    continue
                artifacts.append(CompiledFileArtifact(skill_root.join("assets").join(ak), 2, "skill_asset", a_data, executable=False))

    std_src_by_name: dict[str, tuple[SemanticUri, str]] = {}
    for aid, aspec in sorted(state.standards.items()):
        try:
            raw_std = vfs_read_text_cached(ctx, aspec.source)
        except FileNotFoundError:
            diags.append(MacroDiagnostic(call_id=f"std:{aid}", message=f"Standard '{aid}' source not found: '{aspec.source}'."))
            continue
        fname = std_names[aid]
        std_src_by_name[fname] = (aspec.source, raw_std)
        out_u = SemanticUri("storage.local", f"agents-workflow/published/standards/{fname}")
        did = f"std:{fname}"
        text_docs.append(_DocCompileInput(did, raw_std, aspec.source, out_u, active_targets))
        text_meta[did] = (3, "standard", out_u, "", None)

    for aid, aspec in sorted(state.templates.items()):
        resolved_tmpl_u: Optional[SemanticUri] = None
        raw_tmpl: Optional[str] = None
        for cand_u in template_candidate_uris(aspec.source, final_mctx.locale_chain):
            if vfs_exists_cached(ctx, cand_u):
                try:
                    raw_tmpl = vfs_read_text_cached(ctx, cand_u)
                    resolved_tmpl_u = cand_u
                    break
                except FileNotFoundError:
                    continue
        if resolved_tmpl_u is None or raw_tmpl is None:
            diags.append(MacroDiagnostic(call_id=f"tmpl:{aid}", message=f"Template '{aid}' source not found: '{aspec.source}'."))
            continue
        fname = tmpl_names[aid]
        out_u = SemanticUri("storage.local", f"agents-workflow/published/templates/{fname}")
        did = f"tmpl:{fname}"
        text_docs.append(_DocCompileInput(did, raw_tmpl, resolved_tmpl_u, out_u, active_targets))
        text_meta[did] = (3, "template", out_u, "", None)

    if aw_cfg.enable_entry_projection:
        for e_idx, (ep, e_tids) in enumerate(entry_groups):
            src_raw = ep.source
            src_u: Optional[SemanticUri] = None
            src_txt: Optional[str] = None
            if src_raw.startswith("aw.standard://"):
                std_pair = std_src_by_name.get(src_raw[len("aw.standard://") :].strip("/"))
                if std_pair is not None:
                    src_u, src_txt = std_pair
            else:
                try:
                    cand_u = SemanticUri.parse(src_raw)
                    src_txt = vfs_read_text_cached(ctx, cand_u)
                    src_u = cand_u
                except (ValueError, FileNotFoundError):
                    src_u = None
                    src_txt = None
            if src_u is None or src_txt is None:
                diags.append(MacroDiagnostic(call_id=f"entry:{e_idx}", message=f"Entry projection source '{src_raw}' not found."))
                continue
            did = f"entry:{e_idx}:{ep.target}"
            kind_val: Literal["entry_inject", "entry_copy"] = "entry_inject" if ep.mode == "inject" else "entry_copy"
            text_docs.append(
                _DocCompileInput(did, src_txt, src_u, ep.target, e_tids, shared_target_output=(len(e_tids) > 1))
            )
            text_meta[did] = (1, kind_val, ep.target, ep.marker, None)

    after_s1, d1 = _run_stage_batch(
        final_mctx, text_docs, state.macros, stage="stage1", region_cache=region_cache
    )
    diags.extend(d1)
    s2_docs = [
        _DocCompileInput(
            d.doc_id,
            after_s1[d.doc_id],
            d.source_uri,
            d.output_uri,
            d.active_targets,
            shared_target_output=d.shared_target_output,
        )
        for d in text_docs
    ]
    after_s2, d2 = _run_stage_batch(
        final_mctx,
        s2_docs,
        state.macros,
        stage="stage2",
        known_standards=known_stds,
        known_templates=known_tmpls,
        diverged_outputs=diverged_outputs,
        region_cache=region_cache,
    )
    diags.extend(d2)

    for did, out_txt in after_s2.items():
        if not out_txt.strip():
            continue
        tier, kind, out_u, marker, ref_info = text_meta[did]
        if ref_info is not None:
            sid, skill_root_s, ref_name = ref_info
            skill_md_txt = compiled_skill_md_by_key.get((sid, skill_root_s), "")
            if f"references/{ref_name}" not in skill_md_txt and ref_name not in skill_md_txt:
                diags.append(
                    MacroDiagnostic(
                        call_id=f"orphan_ref:{sid}:{ref_name}",
                        message=f"Skill '{sid}' reference 'references/{ref_name}' is not referenced in SKILL.md.",
                        fix_hint=f"Link './references/{ref_name}' from '{sid}/SKILL.md' or a slot insert.",
                        severity="WARN",
                    )
                )
        norm_out_txt = out_txt.replace("\r\n", "\n").replace("\r", "\n")
        artifacts.append(CompiledFileArtifact(out_u, tier, kind, norm_out_txt.encode("utf-8"), marker=marker))
