"""Pure-memory two-stage batch macro compiler and 9 static gates for agents-workflow 2.0."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
import hashlib
import json
from typing import Final, Literal, Optional, TypeVar

from core.surface.sdk import SemanticUri, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import AggregatedContributes, JsonValue, TaskId
from yscb.agents_workflow.sdk import (
    AssetSpec,
    AwConfig,
    EnclosingRegion,
    EntryProjectionSpec,
    InsertSpec,
    MacroCallItem,
    MacroDiagnostic,
    MacroEvalRequest,
    MacroEvalResult,
    MacroLiteral,
    MacroParamSpec,
    MacroSpec,
    SkillSpec,
    StepSpec,
    TargetSpec,
    TokenSpec,
    WorkflowSpec,
)
from yscb.ast.sdk import SyntaxRegion

from ._prof import prof_scope

from ._validation_cache import (
    ValidationDiskEntry,
    build_validation_disk_entry,
    compute_validation_env_fp,
    load_validation_disk_cache,
    revalidate_validation_disk_entry,
    revalidate_vfs_probes,
    save_validation_disk_cache,
    verify_donor_deps_against_source,
    verify_donor_matches_validation_entry,
)
from ._vfs_cache import (
    CompileDependencyRecorder,
    begin_compile_dep_recorder,
    get_active_module_root_key,
    mark_compile_non_cacheable,
    vfs_exists_cached,
    vfs_iter_entries_cached,
    vfs_read_bytes_cached,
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
    inspect_module_config_live,
)
from .frontmatter import (
    has_frontmatter_delimiters,
    parse_frontmatter,
    rewrite_frontmatter_name,
    upsert_frontmatter_bool,
)
from .i18n import resolve_effective_locale_chain, template_candidate_uris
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


@dataclass(frozen=True, slots=True)
class CompiledFileArtifact:
    """Single compiled output file ready for Tier 1 / Tier 2 / Tier 3 materialization."""

    output_uri: SemanticUri
    tier: Literal[1, 2, 3]
    kind: Literal["entry_inject", "entry_copy", "skill_md", "skill_ref", "skill_script", "skill_asset", "standard", "template"]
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
) -> tuple[frozenset[str], dict[str, frozenset[str]], list[MacroDiagnostic]]:
    diags: list[MacroDiagnostic] = []
    def_keys: set[str] = set()
    dialect_keys: dict[str, frozenset[str]] = {}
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
        if tspec is None or not tspec.dialect:
            continue
        if tspec.dialect in dialect_keys:
            continue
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
            dialect_keys[tspec.dialect] = d_set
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
    return (frozenset(def_keys), dialect_keys, diags)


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


def _merge_donor_overlay(state: _LoadedPackagingState, overlay: DonorCompileOverlay) -> _LoadedPackagingState:
    raw = overlay.raw_contributes
    src_root = SemanticUri.parse(overlay.source_root_uri)
    d_mod = overlay.module_id

    def _remap_uri(raw_val: JsonValue) -> SemanticUri:
        return _remap_donor_uri(raw_val, d_mod=d_mod, src_root=src_root)

    skills = dict(state.skills)
    standards = dict(state.standards)
    templates = dict(state.templates)
    tokens = dict(state.tokens)
    inserts: list[InsertSpec] = []
    owners: list[str] = []
    for ins_item, ins_owner in zip(state.inserts, state.insert_owners):
        if ins_owner != d_mod:
            inserts.append(ins_item)
            owners.append(ins_owner)
    macros = dict(state.macros)
    targets = dict(state.targets)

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


_TDirVal = TypeVar("_TDirVal", str, bytes)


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


_COMPILE_CACHE_MAX_ENTRIES: Final[int] = 8


@dataclass(frozen=True, slots=True)
class _CachedBundleEntry:
    bundle: CompiledWorkspaceBundle
    deps: CompileDependencyRecorder
    config_snapshots: tuple[tuple[str, Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]], ...]


@dataclass(frozen=True, slots=True)
class _BaseStateMemo:
    """Strong-reference memo preventing id(agg) ABA reuse across reloads."""

    agg_ref: object
    root_key: str
    target_filter: Optional[str]
    aw_cfg: AwConfig
    locale_chain: tuple[str, ...]
    base_state: _LoadedPackagingState
    base_key: str


@dataclass(slots=True)
class CompileBundleCache:
    """Bounded instance-owned compile cache revalidated against non-`module://` VFS reads and config."""

    entries: dict[str, _CachedBundleEntry] = field(default_factory=dict)
    base_memos: list[_BaseStateMemo] = field(default_factory=list)
    validation_entries: dict[str, ValidationDiskEntry] = field(default_factory=dict)
    validation_disk_loaded: bool = False
    validation_env_key: tuple[str, str] = ("", "")
    validation_env_fp: str = ""
    verified_module_disk_keys: set[tuple[str, str]] = field(default_factory=set)

    def clear(self) -> None:
        self.entries.clear()
        self.base_memos.clear()
        self.validation_entries.clear()
        self.validation_disk_loaded = False
        self.validation_env_key = ("", "")
        self.validation_env_fp = ""
        self.verified_module_disk_keys.clear()


_COMPILE_CACHE_VAR: Final[ContextVar[Optional[CompileBundleCache]]] = ContextVar(
    "aw_compile_bundle_cache",
    default=None,
)


@contextmanager
def begin_compile_cache_scope(
    backing: Optional[CompileBundleCache] = None,
) -> Iterator[CompileBundleCache]:
    """Activate a bounded workspace compile cache for the current invocation."""
    existing = _COMPILE_CACHE_VAR.get()
    if existing is not None:
        yield existing
        return
    cache = backing if backing is not None else CompileBundleCache()
    token = _COMPILE_CACHE_VAR.set(cache)
    try:
        yield cache
    finally:
        _COMPILE_CACHE_VAR.reset(token)


def _compute_compile_cache_key(
    ctx: TaskContext,
    root_key: str,
    target_filter: Optional[str],
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    state: _LoadedPackagingState,
    donor_overlay: Optional[DonorCompileOverlay],
) -> str:
    h = hashlib.sha256()
    agg = ctx.load_contributes()
    steps = dict(agg.decode_point("steps", dict[str, StepSpec])) if agg.has_point("steps") else {}
    workflows = dict(agg.decode_point("workflows", dict[str, WorkflowSpec])) if agg.has_point("workflows") else {}
    parts: list[str] = [
        root_key,
        repr(target_filter),
        repr(aw_cfg),
        repr(locale_chain),
        repr(state),
        repr(sorted(steps.items())),
        repr(sorted(workflows.items())),
    ]
    if donor_overlay is not None:
        parts.append(
            json.dumps(
                {
                    "module_id": donor_overlay.module_id,
                    "source_root_uri": donor_overlay.source_root_uri,
                    "raw_contributes": donor_overlay.raw_contributes,
                    "donor_tasks_index": donor_overlay.donor_tasks_index,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                default=lambda o: dict(o) if isinstance(o, Mapping) else repr(o),
            )
        )
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _revalidate_compile_entry(ctx: TaskContext, entry: _CachedBundleEntry) -> bool:
    deps = entry.deps
    if deps.non_cacheable:
        return False
    if not revalidate_vfs_probes(
        ctx,
        file_stats=deps.file_stats.items(),
        exists_probes=deps.exists_probes.items(),
        dir_entries=((u, rec, val) for (u, rec), val in deps.dir_entries.items()),
    ):
        return False
    for mod_id, expected_eff, expected_sc in entry.config_snapshots:
        live_eff, live_sc = inspect_module_config_live(ctx, mod_id)
        if live_eff != expected_eff or live_sc != expected_sc:
            return False
    return True


def _canonical_json(val: object) -> str:
    """Serialize nested Mapping/list/tuple JSON trees canonically (treating mappingproxy==dict, tuple==list)."""
    return json.dumps(
        val,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=lambda o: dict(o) if isinstance(o, Mapping) else repr(o),
    )


def compute_config_fingerprint(
    eff: Mapping[str, JsonValue],
    sc: Optional[Mapping[str, JsonValue]],
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a module's live effective config and schema."""
    return hashlib.sha256(_canonical_json((eff, sc)).encode("utf-8")).hexdigest()


def _json_tree_equal(a: object, b: object) -> bool:
    """Short-circuit structural equality matching _canonical_json (Mapping==dict, tuple==list, strict scalar types)."""
    if a is b:
        return True
    if isinstance(a, Mapping):
        if not isinstance(b, Mapping) or len(a) != len(b):
            return False
        for k, va in a.items():
            if k not in b or not _json_tree_equal(va, b[k]):
                return False
        return True
    if isinstance(a, (list, tuple)):
        if not isinstance(b, (list, tuple)) or len(a) != len(b):
            return False
        return all(_json_tree_equal(xa, xb) for xa, xb in zip(a, b))
    return type(a) is type(b) and a == b


def _is_donor_metadata_equivalent(
    ctx: TaskContext,
    base_state: _LoadedPackagingState,
    donor_overlay: DonorCompileOverlay,
) -> bool:
    """Return True iff donor contributes/tasks metadata match the installed module & base state."""
    d_mod = donor_overlay.module_id
    if donor_overlay.donor_tasks_index is None:
        return False
    try:
        inst_ctb = vfs_read_json_cached(ctx, SemanticUri("module", f"{d_mod}/contributes/agents-workflow.json"))
    except (FileNotFoundError, ValueError, YscbError, OSError):
        return False
    if not _json_tree_equal(inst_ctb, donor_overlay.raw_contributes):
        return False
    try:
        inst_ti = vfs_read_json_cached(ctx, SemanticUri("module", f"{d_mod}/tasks.index.json"))
    except (FileNotFoundError, ValueError, YscbError, OSError):
        return False
    if not _json_tree_equal(inst_ti, donor_overlay.donor_tasks_index):
        return False
    raw_ctb = donor_overlay.raw_contributes
    has_mapping_cats = any(
        isinstance(raw_ctb.get(cat), Mapping) and raw_ctb.get(cat)
        for cat in ("skills", "standards", "templates", "tokens", "macros", "targets")
    )
    if not has_mapping_cats:
        base_own_inserts = [ins for ins, own in zip(base_state.inserts, base_state.insert_owners) if own == d_mod]
        expected_own_inserts = _build_donor_inserts(
            raw_ctb.get("inserts"),
            d_mod=d_mod,
            src_root=SemanticUri("module", d_mod),
        )
        return base_own_inserts == expected_own_inserts
    remapped = DonorCompileOverlay(
        module_id=d_mod,
        source_root_uri=f"module://{d_mod}",
        raw_contributes=donor_overlay.raw_contributes,
        donor_tasks_index=donor_overlay.donor_tasks_index,
    )
    merged = _merge_donor_overlay(base_state, remapped)
    if (
        merged.skills != base_state.skills
        or merged.standards != base_state.standards
        or merged.templates != base_state.templates
        or merged.tokens != base_state.tokens
        or merged.macros != base_state.macros
        or merged.targets != base_state.targets
    ):
        return False
    base_own_inserts = [ins for ins, own in zip(base_state.inserts, base_state.insert_owners) if own == d_mod]
    merged_own_inserts = [ins for ins, own in zip(merged.inserts, merged.insert_owners) if own == d_mod]
    return base_own_inserts == merged_own_inserts


def _verify_donor_source_matches_module_deps(
    ctx: TaskContext,
    donor_overlay: DonorCompileOverlay,
    deps: CompileDependencyRecorder,
) -> bool:
    """Verify every recorded module://<donor>/... dependency matches source_root_uri by content/entries."""
    return verify_donor_deps_against_source(
        ctx,
        module_id=donor_overlay.module_id,
        source_root_uri=donor_overlay.source_root_uri,
        has_donor_tasks_index=donor_overlay.donor_tasks_index is not None,
        text_items=deps.module_text_reads.items(),
        bytes_items=deps.module_bytes_reads.items(),
        exists_items=deps.module_exists_probes.items(),
        dir_items=((u, rec, val) for (u, rec), val in deps.module_dir_entries.items()),
        hash_content=False,
    )


def _compile_and_store_cached(
    ctx: TaskContext,
    *,
    compile_cache: Optional[CompileBundleCache],
    cache_key: str,
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    core_config_snapshot: Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]],
    state: _LoadedPackagingState,
    target_filter: Optional[str],
    donor_overlay: Optional[DonorCompileOverlay],
) -> tuple[CompiledWorkspaceBundle, CompileDependencyRecorder]:
    with begin_compile_dep_recorder() as dep_rec:
        recorded_configs: dict[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]] = {}
        bundle = _compile_workspace_bundle_uncached(
            ctx,
            aw_cfg=aw_cfg,
            locale_chain=locale_chain,
            core_config_snapshot=core_config_snapshot,
            state=state,
            target_filter=target_filter,
            donor_overlay=donor_overlay,
            recorded_configs=recorded_configs,
        )
    if dep_rec.non_cacheable:
        bundle = replace(bundle, non_cacheable=True)
    if compile_cache is not None and cache_key and not dep_rec.non_cacheable:
        if len(compile_cache.entries) >= _COMPILE_CACHE_MAX_ENTRIES and cache_key not in compile_cache.entries:
            compile_cache.entries.pop(next(iter(compile_cache.entries)))
        compile_cache.entries[cache_key] = _CachedBundleEntry(
            bundle=bundle,
            deps=dep_rec,
            config_snapshots=tuple((k, v[0], v[1]) for k, v in sorted(recorded_configs.items())),
        )
    return (bundle, dep_rec)


def _resolve_base_state_and_key(
    ctx: TaskContext,
    compile_cache: Optional[CompileBundleCache],
    root_key: str,
    target_filter: Optional[str],
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    *,
    preloaded_agg: Optional[AggregatedContributes] = None,
) -> tuple[_LoadedPackagingState, str]:
    agg = preloaded_agg if preloaded_agg is not None else ctx.load_contributes()
    if compile_cache is not None and root_key:
        for memo in compile_cache.base_memos:
            if (
                memo.agg_ref is agg
                and memo.root_key == root_key
                and memo.target_filter == target_filter
                and memo.aw_cfg == aw_cfg
                and memo.locale_chain == locale_chain
            ):
                return (memo.base_state, memo.base_key)
    base_state = _load_packaging_state(ctx, donor_overlay=None)
    base_key = (
        _compute_compile_cache_key(ctx, root_key, target_filter, aw_cfg, locale_chain, base_state, None)
        if (compile_cache is not None and root_key)
        else ""
    )
    if compile_cache is not None and root_key:
        if len(compile_cache.base_memos) >= _COMPILE_CACHE_MAX_ENTRIES:
            compile_cache.base_memos.pop(0)
        compile_cache.base_memos.append(
            _BaseStateMemo(agg, root_key, target_filter, aw_cfg, locale_chain, base_state, base_key)
        )
    return (base_state, base_key)


def _diagnostics_only_bundle(diags: tuple[MacroDiagnostic, ...]) -> CompiledWorkspaceBundle:
    return CompiledWorkspaceBundle(
        artifacts=(),
        active_targets=(),
        live_skills=frozenset(),
        eff_skill_names={},
        managed_skill_dir_rels=(),
        diagnostics=diags,
    )


def _lookup_validation_disk_entry(
    ctx: TaskContext,
    compile_cache: CompileBundleCache,
    root_key: str,
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    base_key: str,
) -> tuple[str, Optional[ValidationDiskEntry]]:
    env_key = (root_key, ",".join(locale_chain))
    if compile_cache.validation_env_key != env_key or not compile_cache.validation_env_fp:
        compile_cache.validation_env_fp = compute_validation_env_fp(ctx, aw_cfg, locale_chain=locale_chain)
        compile_cache.validation_env_key = env_key
    if not compile_cache.validation_disk_loaded:
        compile_cache.validation_entries.update(load_validation_disk_cache(ctx))
        compile_cache.validation_disk_loaded = True
    disk_key = f"{compile_cache.validation_env_fp}:{base_key}"
    return (disk_key, compile_cache.validation_entries.get(disk_key))


def _revalidate_disk_entry_with_memo(
    ctx: TaskContext,
    compile_cache: CompileBundleCache,
    root_key: str,
    disk_key: str,
    val_entry: ValidationDiskEntry,
) -> bool:
    memo_k = (root_key, disk_key)
    skip_mod = memo_k in compile_cache.verified_module_disk_keys
    ok = revalidate_validation_disk_entry(
        ctx,
        val_entry,
        inspect_module_config_live,
        compute_config_fingerprint,
        skip_module_deps=skip_mod,
    )
    if ok:
        if not skip_mod:
            if len(compile_cache.verified_module_disk_keys) >= _COMPILE_CACHE_MAX_ENTRIES * 2:
                compile_cache.verified_module_disk_keys.clear()
            compile_cache.verified_module_disk_keys.add(memo_k)
    else:
        compile_cache.verified_module_disk_keys.discard(memo_k)
    return ok


def _persist_validation_disk_entry(
    ctx: TaskContext,
    compile_cache: CompileBundleCache,
    root_key: str,
    aw_cfg: AwConfig,
    locale_chain: tuple[str, ...],
    base_key: str,
    bundle: CompiledWorkspaceBundle,
    deps: CompileDependencyRecorder,
) -> None:
    if deps.non_cacheable or not base_key:
        return
    disk_key, _existing = _lookup_validation_disk_entry(ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key)
    entry = build_validation_disk_entry(
        ctx,
        bundle.diagnostics,
        deps,
        sorted(bundle.config_fingerprints.items()),
    )
    if len(compile_cache.validation_entries) >= _COMPILE_CACHE_MAX_ENTRIES and disk_key not in compile_cache.validation_entries:
        evicted_dk = next(iter(compile_cache.validation_entries))
        compile_cache.validation_entries.pop(evicted_dk)
        compile_cache.verified_module_disk_keys.discard((root_key, evicted_dk))
    compile_cache.validation_entries[disk_key] = entry
    compile_cache.verified_module_disk_keys.discard((root_key, disk_key))
    save_validation_disk_cache(ctx, compile_cache.validation_entries)


def compile_workspace_bundle(
    ctx: TaskContext,
    *,
    target_filter: Optional[str] = None,
    donor_overlay: Optional[DonorCompileOverlay] = None,
    diagnostics_only: bool = False,
    _preloaded_agg: Optional[AggregatedContributes] = None,
) -> CompiledWorkspaceBundle:
    """Compile all Tier 1, Tier 2, and Tier 3 workflow assets purely in memory with 9 static gates."""
    with prof_scope(ctx, "Aw/CompileCacheAndState"):
        aw_cfg = ctx.load_config(AwConfig)
        raw_lang = (aw_cfg.language or "").strip()
        if not raw_lang or raw_lang.lower() == "auto":
            core_eff, core_sc = inspect_module_config_live(ctx, "core")
            locale_chain = resolve_effective_locale_chain(ctx, aw_cfg, core_eff=core_eff)
            core_config_snapshot: Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]] = (
                core_eff,
                core_sc,
            )
        else:
            locale_chain = resolve_effective_locale_chain(ctx, aw_cfg)
            core_config_snapshot = None
        compile_cache = _COMPILE_CACHE_VAR.get()
        root_key = get_active_module_root_key() if compile_cache is not None else ""
        base_state, base_key = _resolve_base_state_and_key(
            ctx,
            compile_cache,
            root_key,
            target_filter,
            aw_cfg,
            locale_chain,
            preloaded_agg=_preloaded_agg,
        )

    if (
        donor_overlay is not None
        and compile_cache is not None
        and root_key
        and _is_donor_metadata_equivalent(ctx, base_state, donor_overlay)
    ):
        base_entry = compile_cache.entries.get(base_key)
        if base_entry is not None and _revalidate_compile_entry(ctx, base_entry):
            if not base_entry.bundle.diagnostics and _verify_donor_source_matches_module_deps(
                ctx, donor_overlay, base_entry.deps
            ):
                return base_entry.bundle
        elif diagnostics_only:
            disk_key, val_entry = _lookup_validation_disk_entry(
                ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key
            )
            if (
                val_entry is not None
                and not val_entry.diagnostics
                and _revalidate_disk_entry_with_memo(ctx, compile_cache, root_key, disk_key, val_entry)
                and verify_donor_matches_validation_entry(
                    ctx,
                    donor_overlay.module_id,
                    donor_overlay.source_root_uri,
                    donor_overlay.donor_tasks_index is not None,
                    val_entry,
                )
            ):
                return _diagnostics_only_bundle(val_entry.diagnostics)
            base_bundle, base_deps = _compile_and_store_cached(
                ctx,
                compile_cache=compile_cache,
                cache_key=base_key,
                aw_cfg=aw_cfg,
                locale_chain=locale_chain,
                core_config_snapshot=core_config_snapshot,
                state=base_state,
                target_filter=target_filter,
                donor_overlay=None,
            )
            _persist_validation_disk_entry(
                ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key, base_bundle, base_deps
            )
            if not base_bundle.diagnostics and _verify_donor_source_matches_module_deps(
                ctx, donor_overlay, base_deps
            ):
                return base_bundle
        else:
            base_bundle, base_deps = _compile_and_store_cached(
                ctx,
                compile_cache=compile_cache,
                cache_key=base_key,
                aw_cfg=aw_cfg,
                locale_chain=locale_chain,
                core_config_snapshot=core_config_snapshot,
                state=base_state,
                target_filter=target_filter,
                donor_overlay=None,
            )
            if not base_bundle.diagnostics and _verify_donor_source_matches_module_deps(
                ctx, donor_overlay, base_deps
            ):
                return base_bundle

    state = _merge_donor_overlay(base_state, donor_overlay) if donor_overlay is not None else base_state
    cache_key = ""
    if compile_cache is not None and root_key:
        cache_key = (
            base_key
            if donor_overlay is None
            else _compute_compile_cache_key(ctx, root_key, target_filter, aw_cfg, locale_chain, state, donor_overlay)
        )
        cached_entry = compile_cache.entries.get(cache_key)
        if cached_entry is not None and _revalidate_compile_entry(ctx, cached_entry):
            return cached_entry.bundle
        if diagnostics_only and donor_overlay is None:
            disk_key, val_entry = _lookup_validation_disk_entry(
                ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key
            )
            if val_entry is not None and _revalidate_disk_entry_with_memo(
                ctx, compile_cache, root_key, disk_key, val_entry
            ):
                return _diagnostics_only_bundle(val_entry.diagnostics)

    bundle, dep_rec = _compile_and_store_cached(
        ctx,
        compile_cache=compile_cache,
        cache_key=cache_key,
        aw_cfg=aw_cfg,
        locale_chain=locale_chain,
        core_config_snapshot=core_config_snapshot,
        state=state,
        target_filter=target_filter,
        donor_overlay=donor_overlay,
    )
    if diagnostics_only and donor_overlay is None and compile_cache is not None and root_key:
        _persist_validation_disk_entry(ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key, bundle, dep_rec)
    return bundle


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

    def_keys, dialect_keys, loc_diags = _load_locale_key_sets(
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
        dialect_keys=dialect_keys,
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
    dialect_keys: Mapping[str, frozenset[str]],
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
        locale_dialect_keys=dialect_keys,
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
