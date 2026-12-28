"""Three-tier materializer, release_manifest.json SHA-256 ledger, dynamic spaces, and Soft-Unmerge."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import re
import time
from typing import Final, Optional

from core.surface.sdk import (
    ErrorCode,
    SemanticUri,
    SpaceId,
    SpaceSpec,
    TaskContext,
    YscbError,
)
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import AwConfig

from ._cli_dtos import ReleaseReport as ReleaseReport
from ._prof import prof_scope
from .builtins_macros import inspect_module_config_live
from .compiler import (
    CompiledFileArtifact,
    CompiledWorkspaceBundle,
    _LoadedPackagingState,
    _load_packaging_state,
    compile_workspace_bundle,
    compute_config_fingerprint,
)
from .i18n import resolve_effective_locale_chain, template_candidate_uris

MANIFEST_URI: Final[SemanticUri] = SemanticUri("storage.local", "agents-workflow/release_manifest.json")
_MANIFEST_SCHEMA_VERSION: Final[int] = 1
_RACILY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _marker_begin(marker: str) -> str:
    return f"<!-- === {marker} BEGIN === -->"


def _marker_end(marker: str) -> str:
    return f"<!-- === {marker} END === -->"


def _inject_managed_block(existing: Optional[str], block_body: str, marker: str) -> str:
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    clean_body = block_body.strip("\n")
    managed = f"{b_tag}\n{clean_body}\n{e_tag}"
    if existing is None or not existing.strip():
        return f"{managed}\n"
    b_idx = existing.find(b_tag)
    e_idx = existing.find(e_tag)
    if (b_idx >= 0) != (e_idx >= 0) or (b_idx >= 0 and e_idx < b_idx):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Corrupted managed block markers for '{marker}': mismatched BEGIN/END tags.",
            remediation=f"Restore or remove the incomplete '{marker}' BEGIN/END marker pair in the entry file, then re-run 'python yscb.py aw release --force'.",
        )
    pat = re.compile(rf"{re.escape(b_tag)}.*?{re.escape(e_tag)}", re.DOTALL)
    if pat.search(existing) is not None:
        return pat.sub(lambda _m: managed, existing, count=1)
    base = existing.rstrip("\n")
    return f"{managed}\n\n{base}\n" if base else f"{managed}\n"


def _is_managed_block_intact(existing: str, expected_body: str, marker: str) -> bool:
    """Verify both begin/end markers exist in order and the managed body matches expected_body."""
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    b_idx = existing.find(b_tag)
    if b_idx < 0:
        return False
    e_idx = existing.find(e_tag, b_idx + len(b_tag))
    if e_idx < 0:
        return False
    expected_managed = f"{b_tag}\n{expected_body.strip(chr(10))}\n{e_tag}"
    return existing[b_idx : e_idx + len(e_tag)] == expected_managed


def _soft_unmerge_managed_block(existing: str, marker: str) -> Optional[str]:
    """Strip managed block; return remaining trimmed text or None if nothing handwritten remains."""
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    pat = re.compile(rf"[ \t]*{re.escape(b_tag)}.*?{re.escape(e_tag)}[ \t]*\r?\n?", re.DOTALL)
    if pat.search(existing) is None:
        return existing
    stripped = pat.sub("", existing, count=1).strip()
    return f"{stripped}\n" if stripped else None


def _load_manifest_doc(ctx: TaskContext) -> dict[str, JsonValue]:
    if not ctx.vfs.exists(MANIFEST_URI):
        return {}
    try:
        raw = json.loads(ctx.vfs.read_text(MANIFEST_URI))
    except (ValueError, YscbError):
        return {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def _load_manifest(ctx: TaskContext) -> dict[str, dict[str, JsonValue]]:
    raw = _load_manifest_doc(ctx)
    files_obj = raw.get("files")
    if not isinstance(files_obj, Mapping):
        return {}
    out: dict[str, dict[str, JsonValue]] = {}
    for k, v in files_obj.items():
        if isinstance(v, Mapping):
            out[str(k)] = dict(v)
    return out


def _collect_vfs_files_safe(ctx: TaskContext, root: SemanticUri, *, recursive: bool, out: set[str]) -> None:
    try:
        if not ctx.vfs.exists(root):
            return
        for ent in ctx.vfs.iter_entries(root, recursive=recursive):
            st = ctx.vfs.stat(ent)
            if st.exists and not st.is_dir:
                out.add(str(ent))
    except (ValueError, YscbError):
        return


def _collect_source_uris(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    state: _LoadedPackagingState,
    extra_uris: Sequence[str] = (),
    *,
    locale_chain: Optional[Sequence[str]] = None,
) -> tuple[str, ...]:
    eff_chain = tuple(locale_chain) if locale_chain is not None else resolve_effective_locale_chain(ctx, aw_cfg)
    uris: set[str] = set()
    for sspec in state.skills.values():
        if sspec.source is None:
            continue
        uris.add(str(sspec.source.join("SKILL.md")))
        _collect_vfs_files_safe(ctx, sspec.source.join("references"), recursive=False, out=uris)
        _collect_vfs_files_safe(ctx, sspec.source.join("scripts"), recursive=True, out=uris)
        _collect_vfs_files_safe(ctx, sspec.source.join("assets"), recursive=True, out=uris)
        for u in (*sspec.references.values(), *sspec.scripts.values(), *sspec.assets.values()):
            uris.add(str(u))
    for aspec in state.standards.values():
        uris.add(str(aspec.source))
    for aspec in state.templates.values():
        for cand_u in template_candidate_uris(aspec.source, eff_chain):
            uris.add(str(cand_u))
    for ins in state.inserts:
        if ins.uri is not None:
            uris.add(str(ins.uri))
    uris.add("module://agents-workflow/locales/definition.json")
    for loc_tag in eff_chain:
        uris.add(f"module://agents-workflow/locales/{loc_tag}.json")
    for tid in aw_cfg.release_targets:
        tspec = state.targets.get(tid)
        if tspec is None:
            continue
        if tspec.dialect:
            uris.add(f"module://agents-workflow/locales/{tspec.dialect}.json")
        for ep in tspec.entries:
            if not ep.source.startswith("aw.standard://"):
                uris.add(ep.source)
    _collect_vfs_files_safe(ctx, SemanticUri.parse("config://"), recursive=True, out=uris)
    try:
        mod_root = SemanticUri.parse("module://")
        if ctx.vfs.exists(mod_root):
            for ent in ctx.vfs.iter_entries(mod_root, recursive=False):
                st = ctx.vfs.stat(ent)
                if not st.exists or not st.is_dir:
                    continue
                for fname in ("manifest.json", "tasks.index.json"):
                    cand = ent.join(fname)
                    if ctx.vfs.exists(cand):
                        uris.add(str(cand))
                _collect_vfs_files_safe(ctx, ent.join("contributes"), recursive=False, out=uris)
    except (ValueError, YscbError):
        pass
    for extra in extra_uris:
        if extra:
            uris.add(str(extra))
    return tuple(sorted(uris))


def _compute_meta_fingerprint(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    state: _LoadedPackagingState,
    source_uris: Sequence[str],
    *,
    locale_chain: Optional[Sequence[str]] = None,
) -> str:
    eff_chain = tuple(locale_chain) if locale_chain is not None else resolve_effective_locale_chain(ctx, aw_cfg)
    phys_roots: dict[str, str] = {}
    for scheme_u in ("project://", "storage.local://", "yscb.host://"):
        try:
            hp = ctx.vfs.try_get_physical_path(SemanticUri.parse(scheme_u))
            phys_roots[scheme_u] = str(hp) if hp is not None else ""
        except (ValueError, YscbError):
            phys_roots[scheme_u] = ""

    payload = {
        "schema_version": _MANIFEST_SCHEMA_VERSION,
        "phys_roots": phys_roots,
        "effective_locale_chain": list(eff_chain),
        "aw_cfg": {
            "release_targets": list(aw_cfg.release_targets),
            "language": aw_cfg.language,
            "skill_prefix": aw_cfg.skill_prefix,
            "skill_postfix": aw_cfg.skill_postfix,
            "enable_entry_projection": aw_cfg.enable_entry_projection,
            "cli_prefix": aw_cfg.cli_prefix,
            "paths": {
                "plans": str(aw_cfg.paths.plans),
                "archived": str(aw_cfg.paths.archived),
                "roadmap": str(aw_cfg.paths.roadmap),
            },
        },
        "skills": {
            k: {
                "source": str(v.source) if v.source is not None else None,
                "trigger": v.trigger,
                "apply_affix": v.apply_affix,
                "references": {rk: str(ru) for rk, ru in sorted(v.references.items())},
                "scripts": {sk: str(su) for sk, su in sorted(v.scripts.items())},
                "assets": {ak: str(au) for ak, au in sorted(v.assets.items())},
            }
            for k, v in sorted(state.skills.items())
        },
        "standards": {k: (str(v.source), v.description) for k, v in sorted(state.standards.items())},
        "templates": {k: (str(v.source), v.description) for k, v in sorted(state.templates.items())},
        "tokens": {k: v.description for k, v in sorted(state.tokens.items())},
        "inserts": [
            (ins.token, ins.mode, str(ins.uri) if ins.uri is not None else None, ins.const, owner)
            for ins, owner in zip(state.inserts, state.insert_owners)
        ],
        "macros": {
            k: (
                v.task.value,
                v.kind,
                v.stage,
                v.parse_inner,
                v.allow_kwargs,
                [(p.name, p.type, p.required, p.default) for p in v.params],
            )
            for k, v in sorted(state.macros.items())
        },
        "targets": {
            k: (
                v.description,
                v.dialect,
                str(v.skills_dir) if v.skills_dir is not None else None,
                v.supports_disable_model_invocation,
                [(str(e.target), e.source, e.mode, e.marker) for e in v.entries],
            )
            for k, v in sorted(state.targets.items())
        },
        "source_uris": list(source_uris),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return _sha256_hex(raw.encode("utf-8"))


def _sync_dynamic_spaces(
    ctx: TaskContext,
    bundle: CompiledWorkspaceBundle,
    aw_cfg: AwConfig,
    *,
    extra_ro_uris: Sequence[str] = (),
) -> None:
    """Register dynamic agents-workflow/readonly and per-managed-skill-subdir agents-workflow/gitignore."""
    ro_entries: list[str] = ["storage.local://agents-workflow/published", str(aw_cfg.paths.archived)]
    ro_includes: list[str] = [
        "storage.local://agents-workflow/published/**",
        f"{str(aw_cfg.paths.archived).rstrip('/')}/**",
    ]
    for extra_u in extra_ro_uris:
        if extra_u:
            ro_entries.append(extra_u)
            ro_includes.append(extra_u)
            parsed_extra = SemanticUri.parse(extra_u)
            parent_extra = str(parsed_extra.parent)
            if parent_extra and parent_extra not in ("project://", "storage.local://"):
                ro_entries.append(parent_extra)
                ro_includes.append(f"{parent_extra.rstrip('/')}/**")
    gi_includes: list[str] = []
    for rel_dir in bundle.managed_skill_dir_rels:
        clean_rel = rel_dir.strip("/")
        if not clean_rel:
            continue
        ro_entries.append(f"project://{clean_rel}")
        ro_includes.append(f"project://{clean_rel}/**")
        gi_includes.append(f"/{clean_rel}/")
    for art in bundle.artifacts:
        if art.kind != "entry_copy":
            continue
        uri_str = str(art.output_uri)
        ro_entries.append(uri_str)
        ro_includes.append(uri_str)
        if art.output_uri.scheme == "project":
            clean_rel = art.output_uri.rel_path.strip("/")
            if clean_rel:
                gi_includes.append(f"/{clean_rel}")

    ro_spec = SpaceSpec(
        space_id=SpaceId("agents-workflow", "readonly"),
        entries=tuple(SemanticUri.parse(u) for u in sorted(set(ro_entries))),
        include=tuple(sorted(set(ro_includes))),
        watch=False,
    )
    ctx.spaces.set_dynamic("readonly", ro_spec)

    if gi_includes:
        gi_spec = SpaceSpec(
            space_id=SpaceId("agents-workflow", "gitignore"),
            entries=(SemanticUri.parse("project://"),),
            include=tuple(sorted(set(gi_includes))),
            watch=False,
        )
        ctx.spaces.set_dynamic("gitignore", gi_spec)
    else:
        ctx.spaces.clear_dynamic("gitignore")


def _prune_empty_parent_dirs(ctx: TaskContext, removed_uri: SemanticUri) -> None:
    cur = removed_uri.parent
    for _ in range(8):
        clean_rel = cur.rel_path.strip("/")
        if (
            not clean_rel
            or cur.name == "published"
            or clean_rel in ("published", "agents-workflow", "agents-workflow/published")
        ):
            break
        if not ctx.vfs.exists(cur):
            break
        has_children = any(True for _ in ctx.vfs.iter_entries(cur, recursive=False))
        if has_children:
            break
        try:
            ctx.vfs.delete_through_readonly(cur, recursive=False)
        except (OSError, YscbError):
            break
        cur = cur.parent


def _build_source_file_records(
    ctx: TaskContext,
    source_uris: Sequence[str],
) -> dict[str, dict[str, JsonValue]]:
    records: dict[str, dict[str, JsonValue]] = {}
    for uri_str in source_uris:
        try:
            u = SemanticUri.parse(uri_str)
            st = ctx.vfs.stat(u)
        except (ValueError, YscbError):
            records[uri_str] = {"exists": False}
            continue
        if st.exists and not st.is_dir:
            records[uri_str] = {
                "exists": True,
                "size": st.size_bytes,
                "mtime_ns": st.mtime_ns,
                "sha256": _sha256_hex(ctx.vfs.read_bytes(u)),
            }
        else:
            records[uri_str] = {"exists": False}
    return records


def _try_short_circuit_release(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    state: _LoadedPackagingState,
    prev_doc: Mapping[str, JsonValue],
) -> Optional[ReleaseReport]:
    if prev_doc.get("schema_version") != _MANIFEST_SCHEMA_VERSION:
        return None
    if prev_doc.get("non_cacheable") is True:
        return None
    prev_fp = prev_doc.get("source_fingerprint")
    prev_files = prev_doc.get("files")
    prev_sources = prev_doc.get("source_files")
    prev_targets = prev_doc.get("active_targets")
    prev_cfg_fps = prev_doc.get("config_fingerprints")
    if (
        type(prev_fp) is not str
        or not prev_fp
        or not isinstance(prev_files, Mapping)
        or not isinstance(prev_sources, Mapping)
        or not isinstance(prev_targets, list)
        or not isinstance(prev_cfg_fps, Mapping)
    ):
        return None

    prev_included_raw = prev_doc.get("included_uris")
    prev_included = (
        [str(u) for u in prev_included_raw if type(u) is str]
        if isinstance(prev_included_raw, list)
        else []
    )
    prev_written_raw = prev_doc.get("written_at_ns")
    prev_written_ns = prev_written_raw if type(prev_written_raw) is int else 0

    eff_chain = resolve_effective_locale_chain(ctx, aw_cfg)
    cur_source_uris = _collect_source_uris(ctx, aw_cfg, state, prev_included, locale_chain=eff_chain)
    cur_fp = _compute_meta_fingerprint(ctx, aw_cfg, state, cur_source_uris, locale_chain=eff_chain)
    if cur_fp != prev_fp or len(prev_sources) != len(cur_source_uris):
        return None

    for mod_id_raw, expected_fp in prev_cfg_fps.items():
        if type(mod_id_raw) is not str or type(expected_fp) is not str:
            return None
        live_eff, live_sc = inspect_module_config_live(ctx, mod_id_raw)
        if compute_config_fingerprint(live_eff, live_sc) != expected_fp:
            return None

    for uri_str in cur_source_uris:
        prev_src = prev_sources.get(uri_str)
        if not isinstance(prev_src, Mapping):
            return None
        try:
            u = SemanticUri.parse(uri_str)
            st = ctx.vfs.stat(u)
        except (ValueError, YscbError):
            if prev_src.get("exists") is not False:
                return None
            continue
        exists_file = st.exists and not st.is_dir
        if prev_src.get("exists") is not exists_file:
            return None
        if not exists_file:
            continue
        if st.size_bytes != prev_src.get("size") or st.mtime_ns != prev_src.get("mtime_ns"):
            return None
        if prev_written_ns == 0 or abs(prev_written_ns - st.mtime_ns) < _RACILY_CLEAN_WINDOW_NS:
            if _sha256_hex(ctx.vfs.read_bytes(u)) != prev_src.get("sha256"):
                return None

    unchanged_uris: list[str] = []
    for uri_str, prev_entry in sorted(prev_files.items()):
        if not isinstance(prev_entry, Mapping):
            return None
        try:
            out_u = SemanticUri.parse(str(uri_str))
            st = ctx.vfs.stat(out_u)
        except (ValueError, YscbError):
            return None
        if not st.exists or st.is_dir:
            return None
        if st.size_bytes != prev_entry.get("size") or st.mtime_ns != prev_entry.get("mtime_ns"):
            return None
        is_entry_inject = prev_entry.get("kind") == "entry_inject"
        if is_entry_inject or prev_written_ns == 0 or abs(prev_written_ns - st.mtime_ns) < _RACILY_CLEAN_WINDOW_NS:
            expected_disk_sha = prev_entry.get("disk_sha256")
            if type(expected_disk_sha) is not str or _sha256_hex(ctx.vfs.read_bytes(out_u)) != expected_disk_sha:
                return None
        unchanged_uris.append(str(uri_str))

    prev_warnings_raw = prev_doc.get("warnings")
    prev_warnings = (
        tuple(str(w) for w in prev_warnings_raw if type(w) is str)
        if isinstance(prev_warnings_raw, list)
        else ()
    )
    return ReleaseReport(
        ok=True,
        dry_run=False,
        active_targets=tuple(str(t) for t in prev_targets if type(t) is str),
        written=(),
        unchanged=tuple(unchanged_uris),
        removed=(),
        soft_unmerged=(),
        warnings=prev_warnings,
        errors=(),
    )


LAST_RELEASE_STATUS_URI: Final[SemanticUri] = SemanticUri("cache", "@/last_release_status.json")


@dataclass(frozen=True, slots=True)
class ReleaseFreshnessReport:
    """Pure read-only release freshness inspection DTO."""

    status: str  # "fresh" | "stale" | "missing" | "error_last_release"
    reasons: tuple[str, ...] = ()
    active_targets: tuple[str, ...] = ()


def _record_last_release_status(ctx: TaskContext, report: ReleaseReport) -> None:
    """Persist structured last release outcome to cache:// for doctor/status visibility."""
    try:
        payload: dict[str, JsonValue] = {
            "ok": report.ok,
            "active_targets": list(report.active_targets),
            "errors": list(report.errors),
            "warnings": list(report.warnings),
            "recorded_at_ns": time.time_ns(),
        }
        ctx.vfs.write_text(LAST_RELEASE_STATUS_URI, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    except (OSError, ValueError, YscbError):
        pass


def check_release_freshness(ctx: TaskContext) -> ReleaseFreshnessReport:
    """Pure read-only freshness probe (zero disk writes, zero lock contention)."""
    aw_cfg = ctx.load_config(AwConfig)
    state = _load_packaging_state(ctx)
    orphans = tuple(tid for tid in aw_cfg.release_targets if tid not in state.targets)
    if orphans:
        return ReleaseFreshnessReport(
            status="stale",
            reasons=(f"Orphan release target(s): {', '.join(orphans)}. Run 'python yscb.py aw target remove <id>'.",),
            active_targets=aw_cfg.release_targets,
        )
    if ctx.vfs.exists(LAST_RELEASE_STATUS_URI):
        try:
            last_doc = json.loads(ctx.vfs.read_text(LAST_RELEASE_STATUS_URI))
            if isinstance(last_doc, Mapping) and last_doc.get("ok") is False:
                errs = last_doc.get("errors")
                err_msgs = tuple(str(e) for e in errs if type(e) is str and e) if isinstance(errs, list) else ("Last auto-release failed.",)
                return ReleaseFreshnessReport(
                    status="error_last_release",
                    reasons=err_msgs,
                    active_targets=aw_cfg.release_targets,
                )
        except (OSError, ValueError, YscbError):
            pass
    prev_doc = _load_manifest_doc(ctx)
    if not prev_doc:
        return ReleaseFreshnessReport(
            status="missing",
            reasons=("Workflow release manifest is missing; run 'python yscb.py aw release'.",),
            active_targets=aw_cfg.release_targets,
        )
    cached = _try_short_circuit_release(ctx, aw_cfg, state, prev_doc)
    if cached is None:
        return ReleaseFreshnessReport(
            status="stale",
            reasons=("Workflow sources, config, or materialized outputs changed since last release; run 'python yscb.py aw release'.",),
            active_targets=aw_cfg.release_targets,
        )
    return ReleaseFreshnessReport(status="fresh", reasons=(), active_targets=cached.active_targets)


def materialize_workspace_bundle(
    ctx: TaskContext,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> ReleaseReport:
    """Compile and incrementally materialize Tier 1, Tier 2, and Tier 3 workflow artifacts."""
    aw_cfg = ctx.load_config(AwConfig)
    with prof_scope(ctx, "Aw/ReleaseShortCircuit"):
        prev_doc = _load_manifest_doc(ctx)
        state = _load_packaging_state(ctx)
        if not force and not dry_run and prev_doc:
            cached_report = _try_short_circuit_release(ctx, aw_cfg, state, prev_doc)
            if cached_report is not None:
                _record_last_release_status(ctx, cached_report)
                return cached_report

    with prof_scope(ctx, "Aw/ReleaseCompile"):
        bundle = compile_workspace_bundle(ctx)
    errors = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "ERROR"))
    warnings = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "WARN"))
    if errors:
        fail_rep = ReleaseReport(
            ok=False,
            dry_run=dry_run,
            active_targets=bundle.active_targets,
            written=(),
            unchanged=(),
            removed=(),
            soft_unmerged=(),
            warnings=warnings,
            errors=errors,
        )
        if not dry_run:
            _record_last_release_status(ctx, fail_rep)
        return fail_rep

    prev_manifest = _load_manifest(ctx)
    next_manifest: dict[str, dict[str, JsonValue]] = {}
    desired_by_uri: dict[str, CompiledFileArtifact] = {str(a.output_uri): a for a in bundle.artifacts}

    written: list[str] = []
    unchanged: list[str] = []
    removed: list[str] = []
    soft_unmerged: list[str] = []

    with prof_scope(ctx, "Aw/ReleaseRetireAndSyncSpaces"):
        retired_entries = [
            (uri_str, prev_entry)
            for uri_str, prev_entry in sorted(prev_manifest.items())
            if uri_str not in desired_by_uri
        ]
        retired_ro_uris = tuple(
            u for u, e in retired_entries if str(e.get("kind", "")) != "entry_inject"
        )
        if not dry_run and retired_ro_uris:
            # Ensure owner readonly tunnel covers retired readonly artifacts even if spaces.json was stale or mid-recovery.
            _sync_dynamic_spaces(
                ctx,
                bundle,
                aw_cfg,
                extra_ro_uris=retired_ro_uris,
            )

        for uri_str, prev_entry in retired_entries:
            prev_kind = str(prev_entry.get("kind", ""))
            prev_marker = str(prev_entry.get("marker", "YSCB_AGENTS"))
            target_u = SemanticUri.parse(uri_str)
            if prev_kind == "entry_inject":
                if ctx.vfs.exists(target_u):
                    cur_txt = ctx.vfs.read_text(target_u)
                    remaining = _soft_unmerge_managed_block(cur_txt, prev_marker)
                    if not dry_run:
                        if remaining is None:
                            ctx.vfs.delete_through_readonly(target_u, recursive=False)
                        else:
                            ctx.vfs.write_text(target_u, remaining)
                    soft_unmerged.append(uri_str)
            else:
                if ctx.vfs.exists(target_u):
                    if not dry_run:
                        ctx.vfs.delete_through_readonly(target_u, recursive=False)
                        _prune_empty_parent_dirs(ctx, target_u)
                    removed.append(uri_str)

        if not dry_run:
            _sync_dynamic_spaces(ctx, bundle, aw_cfg)

    prev_written_raw = prev_doc.get("written_at_ns")
    prev_written_ns = prev_written_raw if type(prev_written_raw) is int else 0

    with prof_scope(ctx, "Aw/ReleaseWriteArtifacts"):
        for uri_str, art in sorted(desired_by_uri.items()):
            digest = _sha256_hex(art.content_bytes)
            prev_entry = prev_manifest.get(uri_str)
            prev_sha = str(prev_entry.get("sha256", "")) if prev_entry is not None else ""
            st_before = ctx.vfs.stat(art.output_uri)
            exists_now = st_before.exists and not st_before.is_dir

            prev_kind = str(prev_entry.get("kind", "")) if prev_entry is not None else ""
            prev_marker = str(prev_entry.get("marker", "")) if prev_entry is not None else ""
            kind_match = prev_kind == art.kind and (
                art.kind != "entry_inject" or prev_marker == (art.marker or "YSCB_AGENTS")
            )
            is_unchanged = (not force) and exists_now and kind_match and (prev_sha == digest)
            disk_bytes_for_hash: Optional[bytes] = None
            if is_unchanged and art.kind == "entry_inject":
                eff_marker = art.marker or "YSCB_AGENTS"
                existing_txt = ctx.vfs.read_text(art.output_uri)
                is_unchanged = _is_managed_block_intact(
                    existing_txt,
                    art.content_bytes.decode("utf-8"),
                    eff_marker,
                )
                if is_unchanged:
                    disk_bytes_for_hash = existing_txt.encode("utf-8")
            elif is_unchanged and prev_entry is not None:
                stat_match = (
                    st_before.size_bytes == prev_entry.get("size")
                    and st_before.mtime_ns == prev_entry.get("mtime_ns")
                    and prev_written_ns > 0
                    and abs(prev_written_ns - st_before.mtime_ns) >= _RACILY_CLEAN_WINDOW_NS
                )
                if not stat_match:
                    cur_disk_bytes = ctx.vfs.read_bytes(art.output_uri)
                    if _sha256_hex(cur_disk_bytes) != digest:
                        is_unchanged = False
                    else:
                        disk_bytes_for_hash = cur_disk_bytes

            if is_unchanged:
                unchanged.append(uri_str)
            else:
                if not dry_run:
                    if art.kind == "entry_inject":
                        cur_txt = ctx.vfs.read_text(art.output_uri) if exists_now else None
                        merged = (
                            _inject_managed_block(cur_txt, art.content_bytes.decode("utf-8"), art.marker or "YSCB_AGENTS")
                            .replace("\r\n", "\n")
                            .replace("\r", "\n")
                        )
                        ctx.vfs.write_text(art.output_uri, merged)
                        disk_bytes_for_hash = merged.encode("utf-8")
                    elif art.kind in ("skill_script", "skill_asset"):
                        ctx.vfs.write_bytes_through_readonly(
                            art.output_uri, art.content_bytes, executable=(True if art.executable else None)
                        )
                        disk_bytes_for_hash = art.content_bytes
                    else:
                        ctx.vfs.write_text_through_readonly(art.output_uri, art.content_bytes.decode("utf-8"))
                        disk_bytes_for_hash = art.content_bytes
                written.append(uri_str)

            entry_rec: dict[str, JsonValue] = {
                "sha256": digest,
                "tier": art.tier,
                "kind": art.kind,
                "marker": art.marker,
            }
            if not dry_run:
                st_after = st_before if is_unchanged else ctx.vfs.stat(art.output_uri)
                entry_rec["size"] = st_after.size_bytes
                entry_rec["mtime_ns"] = st_after.mtime_ns
                if disk_bytes_for_hash is not None:
                    entry_rec["disk_sha256"] = _sha256_hex(disk_bytes_for_hash)
                elif art.kind == "entry_inject":
                    entry_rec["disk_sha256"] = _sha256_hex(ctx.vfs.read_bytes(art.output_uri))
                else:
                    entry_rec["disk_sha256"] = digest
            next_manifest[uri_str] = entry_rec

    if not dry_run:
        with prof_scope(ctx, "Aw/ReleaseSaveManifest"):
            eff_chain = resolve_effective_locale_chain(ctx, aw_cfg)
            source_uris = _collect_source_uris(ctx, aw_cfg, state, bundle.included_uris, locale_chain=eff_chain)
            source_fp = _compute_meta_fingerprint(ctx, aw_cfg, state, source_uris, locale_chain=eff_chain)
            source_records = _build_source_file_records(ctx, source_uris)
        payload: dict[str, JsonValue] = {
            "schema_version": _MANIFEST_SCHEMA_VERSION,
            "written_at_ns": time.time_ns(),
            "source_fingerprint": source_fp,
            "config_fingerprints": dict(bundle.config_fingerprints),
            "non_cacheable": bundle.non_cacheable,
            "included_uris": list(bundle.included_uris),
            "warnings": list(warnings),
            "active_targets": list(bundle.active_targets),
            "source_files": source_records,
            "files": next_manifest,
        }
        ctx.vfs.write_json(MANIFEST_URI, payload)

    final_report = ReleaseReport(
        ok=True,
        dry_run=dry_run,
        active_targets=bundle.active_targets,
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
        soft_unmerged=tuple(soft_unmerged),
        warnings=warnings,
        errors=(),
    )
    if not dry_run:
        _record_last_release_status(ctx, final_report)
    return final_report


def cleanup_on_self_uninstall(ctx: TaskContext) -> None:
    """Soft-unmerge Tier 1 entries and remove Tier 2/3 artifacts when agents-workflow is uninstalled."""
    prev_manifest = _load_manifest(ctx)
    for uri_str, prev_entry in sorted(prev_manifest.items()):
        target_u = SemanticUri.parse(uri_str)
        if not ctx.vfs.exists(target_u):
            continue
        prev_kind = str(prev_entry.get("kind", ""))
        prev_marker = str(prev_entry.get("marker", "YSCB_AGENTS"))
        if prev_kind == "entry_inject":
            remaining = _soft_unmerge_managed_block(ctx.vfs.read_text(target_u), prev_marker)
            if remaining is None:
                ctx.vfs.delete_through_readonly(target_u, recursive=False)
            else:
                ctx.vfs.write_text(target_u, remaining)
        else:
            ctx.vfs.delete_through_readonly(target_u, recursive=False)
            _prune_empty_parent_dirs(ctx, target_u)
    if ctx.vfs.exists(MANIFEST_URI):
        ctx.vfs.delete_through_readonly(MANIFEST_URI, recursive=False)
