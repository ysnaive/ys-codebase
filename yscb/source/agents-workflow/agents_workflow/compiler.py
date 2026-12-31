"""Pure-memory two-stage batch macro compiler orchestration and concurrency-safe bundle caching."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
import hashlib
import json
from typing import Final, Optional

from core.surface.sdk import ScopedVfs, SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import AggregatedContributes, JsonValue
from yscb.agents_workflow.sdk import AwConfig, MacroDiagnostic, StepSpec, WorkflowSpec

from ._config_inspect import _canonical_json, compute_config_fingerprint, inspect_module_config_live
from ._prof import prof_scope
from ._validation_cache import (
    ValidationDepIndex,
    ValidationDiskEntry,
    build_dep_index_from_disk_entry,
    build_dep_index_from_recorder,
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
    BoundedFifoMap,
    CompileDependencyRecorder,
    begin_compile_dep_recorder,
    get_active_module_root_key,
    vfs_read_json_cached,
)
from .compiler_stages import (
    _DocCompileInput,
    _MAX_LIVENESS_PASSES,
    _MAX_SKILL_DESCRIPTION_CHARS,
    _MAX_STAGE_PASSES,
    _apply_char_edits,
    _classify_enclosing_region,
    _compile_all_tiers,
    _compile_skill_companions_and_other_tiers,
    _compile_workspace_bundle_uncached,
    _dispatch_macro_batch,
    _load_locale_key_sets,
    _merge_target_values,
    _run_stage_batch,
)
from .compiler_state import (
    CompiledFileArtifact,
    CompiledWorkspaceBundle,
    DonorCompileOverlay,
    _LoadedPackagingState,
    _build_donor_inserts,
    _decode_uri,
    _group_entry_projections,
    _group_skills_dirs,
    _load_packaging_state,
    _merge_donor_overlay,
    _read_dir_children,
    _read_dir_children_bytes,
    _read_dir_children_text,
    _remap_donor_uri,
    _standard_output_name,
    _template_output_name,
    _validate_macro_registry,
)
from .i18n import resolve_effective_locale_chain

_COMPILE_CACHE_MAX_ENTRIES: Final[int] = 8


@dataclass(frozen=True, slots=True)
class _CachedBundleEntry:
    bundle: CompiledWorkspaceBundle
    deps: CompileDependencyRecorder
    config_snapshots: tuple[tuple[str, Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]], ...]
    dep_index: Optional[ValidationDepIndex] = None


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


@dataclass(frozen=True, slots=True)
class _ValidationEnvSnapshot:
    """Atomic immutable snapshot binding validation env key and fingerprint together."""

    env_key: tuple[str, str] = ("", "")
    env_fp: str = ""
    disk_loaded: bool = False


@dataclass(slots=True)
class _VfsGenState:
    """Lock-free cache valid strictly while ctx.vfs is vfs_ref (strong ref prevents ABA)."""

    vfs_ref: object
    root_key: str
    aw_cfg: Optional[AwConfig] = None
    agg: Optional[AggregatedContributes] = None
    locale_info: Optional[
        tuple[tuple[str, ...], Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]]
    ] = None
    inspected_configs: BoundedFifoMap[
        str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]
    ] = field(default_factory=lambda: BoundedFifoMap(32))
    verified_config_entries: BoundedFifoMap[str, bool] = field(
        default_factory=lambda: BoundedFifoMap(32)
    )


@dataclass(frozen=True, slots=True)
class _CompileCacheSnapshot:
    entries: BoundedFifoMap[str, _CachedBundleEntry] = field(
        default_factory=lambda: BoundedFifoMap(_COMPILE_CACHE_MAX_ENTRIES)
    )
    base_memos: deque[_BaseStateMemo] = field(
        default_factory=lambda: deque(maxlen=_COMPILE_CACHE_MAX_ENTRIES)
    )
    validation_entries: BoundedFifoMap[str, ValidationDiskEntry] = field(
        default_factory=lambda: BoundedFifoMap(_COMPILE_CACHE_MAX_ENTRIES)
    )
    verified_module_disk_keys: BoundedFifoMap[tuple[str, str], bool] = field(
        default_factory=lambda: BoundedFifoMap(_COMPILE_CACHE_MAX_ENTRIES * 2)
    )
    donor_meta_equiv: BoundedFifoMap[tuple[str, str], bool] = field(
        default_factory=lambda: BoundedFifoMap(64)
    )
    donor_source_hashes: BoundedFifoMap[
        tuple[str, str], tuple[tuple[bool, bool, int, int], str, int]
    ] = field(default_factory=lambda: BoundedFifoMap(512))
    val_dep_indices: BoundedFifoMap[str, ValidationDepIndex] = field(
        default_factory=lambda: BoundedFifoMap(_COMPILE_CACHE_MAX_ENTRIES)
    )
    verified_config_fps: BoundedFifoMap[
        tuple[str, str], tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]
    ] = field(default_factory=lambda: BoundedFifoMap(32))


@dataclass(slots=True)
class CompileBundleCache:
    """Bounded lock-free instance-owned compile cache using atomic snapshots and FIFO eviction."""

    _snap: _CompileCacheSnapshot = field(default_factory=_CompileCacheSnapshot)
    _val_env: _ValidationEnvSnapshot = field(default_factory=_ValidationEnvSnapshot)
    _vfs_gen: Optional[_VfsGenState] = None

    def clear(self) -> None:
        self._snap = _CompileCacheSnapshot()
        self._val_env = _ValidationEnvSnapshot()
        self._vfs_gen = None

    def _get_vfs_gen(self, ctx: TaskContext, root_key: str) -> Optional[_VfsGenState]:
        if not root_key or not isinstance(ctx.vfs, ScopedVfs):
            return None
        cur = self._vfs_gen
        if cur is not None and cur.vfs_ref is ctx.vfs and cur.root_key == root_key:
            return cur
        fresh = _VfsGenState(vfs_ref=ctx.vfs, root_key=root_key)
        self._vfs_gen = fresh
        return fresh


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


def invalidate_active_compile_vfs_gen() -> None:
    """Drop per-ScopedVfs memoized state for the active compile cache after in-process config mutations."""
    compile_cache = _COMPILE_CACHE_VAR.get()
    if compile_cache is not None:
        compile_cache._vfs_gen = None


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


def _get_cached_contributes(ctx: TaskContext) -> AggregatedContributes:
    """Return cached workspace contributes for the current ScopedVfs generation, or load live."""
    compile_cache = _COMPILE_CACHE_VAR.get()
    root_key = get_active_module_root_key() if compile_cache is not None else ""
    vfs_gen = compile_cache._get_vfs_gen(ctx, root_key) if compile_cache is not None else None
    if vfs_gen is not None and vfs_gen.agg is not None:
        return vfs_gen.agg
    agg = ctx.load_contributes()
    if vfs_gen is not None:
        vfs_gen.agg = agg
    return agg


def _inspect_config_with_gen(
    ctx: TaskContext,
    mod_id: str,
    vfs_gen: Optional[_VfsGenState],
) -> tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]:
    if vfs_gen is not None:
        found, val = vfs_gen.inspected_configs.lookup(mod_id)
        if found and val is not None:
            return val
    res = inspect_module_config_live(ctx, mod_id)
    if vfs_gen is not None:
        vfs_gen.inspected_configs.put(mod_id, res)
    return res


def _revalidate_compile_entry(
    ctx: TaskContext,
    entry: _CachedBundleEntry,
    *,
    vfs_gen: Optional[_VfsGenState] = None,
    prefetched_configs: Optional[Mapping[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]] = None,
    cache_key: str = "",
) -> bool:
    deps = entry.deps
    if deps.non_cacheable:
        return False
    gen_key = f"m:{cache_key}" if cache_key else ""
    skip_cfg = vfs_gen is not None and bool(gen_key) and vfs_gen.verified_config_entries.get(gen_key) is True
    if not revalidate_vfs_probes(
        ctx,
        file_stats=deps.file_stats.items(),
        exists_probes=deps.exists_probes.items(),
        dir_entries=((u, rec, val) for (u, rec), val in deps.dir_entries.items()),
        file_hashes=deps.file_hashes,
        written_at_ns=deps.recorded_at_ns,
        skip_config_schemes=skip_cfg,
    ):
        return False
    if not skip_cfg:
        for mod_id, expected_eff, expected_sc in entry.config_snapshots:
            if prefetched_configs is not None and mod_id in prefetched_configs:
                live_eff, live_sc = prefetched_configs[mod_id]
            else:
                live_eff, live_sc = _inspect_config_with_gen(ctx, mod_id, vfs_gen)
            if live_eff != expected_eff or live_sc != expected_sc:
                return False
        if vfs_gen is not None and gen_key:
            vfs_gen.verified_config_entries.put(gen_key, True)
    return True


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
    *,
    compile_cache: Optional[CompileBundleCache] = None,
    base_key: str = "",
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
    if compile_cache is not None and base_key:
        found, memo_val = compile_cache._snap.donor_meta_equiv.lookup((base_key, d_mod))
        if found and isinstance(memo_val, bool):
            return memo_val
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
        res = base_own_inserts == expected_own_inserts
        if compile_cache is not None and base_key:
            compile_cache._snap.donor_meta_equiv.put((base_key, d_mod), res)
        return res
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
        if compile_cache is not None and base_key:
            compile_cache._snap.donor_meta_equiv.put((base_key, d_mod), False)
        return False
    base_own_inserts = [ins for ins, own in zip(base_state.inserts, base_state.insert_owners) if own == d_mod]
    merged_own_inserts = [ins for ins, own in zip(merged.inserts, merged.insert_owners) if own == d_mod]
    res = base_own_inserts == merged_own_inserts
    if compile_cache is not None and base_key:
        compile_cache._snap.donor_meta_equiv.put((base_key, d_mod), res)
    return res


def _verify_donor_source_matches_module_deps(
    ctx: TaskContext,
    donor_overlay: DonorCompileOverlay,
    deps: CompileDependencyRecorder,
    *,
    dep_index: Optional[ValidationDepIndex] = None,
    compile_cache: Optional[CompileBundleCache] = None,
    root_key: str = "",
) -> bool:
    """Verify every recorded module://<donor>/... dependency matches source_root_uri by content/entries."""
    src_cache = compile_cache._snap.donor_source_hashes if compile_cache is not None else None
    if dep_index is not None:
        d_mod = donor_overlay.module_id
        return verify_donor_deps_against_source(
            ctx,
            module_id=d_mod,
            source_root_uri=donor_overlay.source_root_uri,
            has_donor_tasks_index=donor_overlay.donor_tasks_index is not None,
            text_items=dep_index.text_by_mod.get(d_mod, ()),
            bytes_items=dep_index.bytes_by_mod.get(d_mod, ()),
            exists_items=dep_index.exists_by_mod.get(d_mod, ()),
            dir_items=dep_index.dir_by_mod.get(d_mod, ()),
            hash_content=True,
            source_hash_cache=src_cache,
            cache_root_key=root_key,
        )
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
        snap = compile_cache._snap
        snap.entries.put(
            cache_key,
            _CachedBundleEntry(
                bundle=bundle,
                deps=dep_rec,
                config_snapshots=tuple((k, v[0], v[1]) for k, v in sorted(recorded_configs.items())),
                dep_index=build_dep_index_from_recorder(dep_rec),
            ),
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
        snap = compile_cache._snap
        for memo in tuple(snap.base_memos):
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
        compile_cache._snap.base_memos.append(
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
    val_env = compile_cache._val_env
    if val_env.env_key != env_key or not val_env.env_fp:
        new_fp = compute_validation_env_fp(ctx, aw_cfg, locale_chain=locale_chain)
        val_env = _ValidationEnvSnapshot(env_key=env_key, env_fp=new_fp, disk_loaded=val_env.disk_loaded)
        compile_cache._val_env = val_env
    snap = compile_cache._snap
    if not val_env.disk_loaded:
        loaded = load_validation_disk_cache(ctx)
        for k, v in loaded.items():
            snap.validation_entries.put(k, v)
        val_env = _ValidationEnvSnapshot(env_key=val_env.env_key, env_fp=val_env.env_fp, disk_loaded=True)
        compile_cache._val_env = val_env
    disk_key = f"{val_env.env_fp}:{base_key}"
    hit = snap.validation_entries.get(disk_key)
    return (disk_key, hit if isinstance(hit, ValidationDiskEntry) else None)


def _revalidate_disk_entry_with_memo(
    ctx: TaskContext,
    compile_cache: CompileBundleCache,
    root_key: str,
    disk_key: str,
    val_entry: ValidationDiskEntry,
    *,
    vfs_gen: Optional[_VfsGenState] = None,
    prefetched_configs: Optional[Mapping[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]] = None,
) -> bool:
    snap = compile_cache._snap
    memo_k = (root_key, disk_key)
    skip_mod = snap.verified_module_disk_keys.get(memo_k) is True
    gen_key = f"d:{disk_key}"
    skip_cfg = vfs_gen is not None and vfs_gen.verified_config_entries.get(gen_key) is True
    ok = revalidate_validation_disk_entry(
        ctx,
        val_entry,
        lambda c, m: _inspect_config_with_gen(c, m, vfs_gen),
        compute_config_fingerprint,
        skip_module_deps=skip_mod,
        skip_config_schemes=skip_cfg,
        skip_config_fingerprints=skip_cfg,
        prefetched_configs=prefetched_configs,
        verified_config_fp_cache=snap.verified_config_fps,
    )
    if ok:
        if not skip_mod:
            snap.verified_module_disk_keys.put(memo_k, True)
        if vfs_gen is not None and not skip_cfg:
            vfs_gen.verified_config_entries.put(gen_key, True)
    else:
        snap.verified_module_disk_keys.put(memo_k, False)
    return ok


def _get_or_build_val_dep_index(
    compile_cache: CompileBundleCache,
    disk_key: str,
    val_entry: ValidationDiskEntry,
) -> ValidationDepIndex:
    snap = compile_cache._snap
    hit = snap.val_dep_indices.get(disk_key)
    if isinstance(hit, ValidationDepIndex):
        return hit
    built = build_dep_index_from_disk_entry(val_entry)
    snap.val_dep_indices.put(disk_key, built)
    return built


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
    snap = compile_cache._snap
    evicted_dk = snap.validation_entries.put(disk_key, entry)
    if evicted_dk is not None:
        snap.verified_module_disk_keys.put((root_key, evicted_dk), False)
    snap.verified_module_disk_keys.put((root_key, disk_key), False)
    snap.val_dep_indices.put(disk_key, build_dep_index_from_disk_entry(entry))
    save_validation_disk_cache(ctx, snap.validation_entries.snapshot())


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
        compile_cache = _COMPILE_CACHE_VAR.get()
        root_key = get_active_module_root_key() if compile_cache is not None else ""
        vfs_gen = compile_cache._get_vfs_gen(ctx, root_key) if compile_cache is not None else None
        aw_cfg = ctx.load_config(AwConfig)
        if compile_cache is not None and vfs_gen is not None:
            if vfs_gen.aw_cfg is None:
                vfs_gen.aw_cfg = aw_cfg
            elif vfs_gen.aw_cfg != aw_cfg:
                vfs_gen = _VfsGenState(vfs_ref=ctx.vfs, root_key=root_key, aw_cfg=aw_cfg)
                compile_cache._vfs_gen = vfs_gen
        if vfs_gen is not None and vfs_gen.locale_info is not None:
            locale_chain, core_config_snapshot = vfs_gen.locale_info
        else:
            raw_lang = (aw_cfg.language or "").strip()
            if not raw_lang or raw_lang.lower() == "auto":
                core_eff, core_sc = _inspect_config_with_gen(ctx, "core", vfs_gen)
                locale_chain = resolve_effective_locale_chain(ctx, aw_cfg, core_eff=core_eff)
                core_config_snapshot: Optional[tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]] = (
                    core_eff,
                    core_sc,
                )
            else:
                locale_chain = resolve_effective_locale_chain(ctx, aw_cfg)
                core_config_snapshot = None
            if vfs_gen is not None:
                vfs_gen.locale_info = (locale_chain, core_config_snapshot)
        eff_preloaded_agg = _preloaded_agg
        if eff_preloaded_agg is None and vfs_gen is not None and vfs_gen.agg is not None:
            eff_preloaded_agg = vfs_gen.agg
        base_state, base_key = _resolve_base_state_and_key(
            ctx,
            compile_cache,
            root_key,
            target_filter,
            aw_cfg,
            locale_chain,
            preloaded_agg=eff_preloaded_agg,
        )

    prefetched_cfgs = {"core": core_config_snapshot} if core_config_snapshot is not None else None
    if (
        donor_overlay is not None
        and compile_cache is not None
        and root_key
        and _is_donor_metadata_equivalent(
            ctx, base_state, donor_overlay, compile_cache=compile_cache, base_key=base_key
        )
    ):
        base_entry_raw = compile_cache._snap.entries.get(base_key)
        base_entry = base_entry_raw if isinstance(base_entry_raw, _CachedBundleEntry) else None
        if base_entry is not None and _revalidate_compile_entry(
            ctx, base_entry, vfs_gen=vfs_gen, prefetched_configs=prefetched_cfgs, cache_key=base_key
        ):
            if not base_entry.bundle.diagnostics and _verify_donor_source_matches_module_deps(
                ctx,
                donor_overlay,
                base_entry.deps,
                dep_index=base_entry.dep_index,
                compile_cache=compile_cache,
                root_key=root_key,
            ):
                return base_entry.bundle
        elif diagnostics_only:
            disk_key, val_entry = _lookup_validation_disk_entry(
                ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key
            )
            if (
                val_entry is not None
                and not val_entry.diagnostics
                and _revalidate_disk_entry_with_memo(
                    ctx,
                    compile_cache,
                    root_key,
                    disk_key,
                    val_entry,
                    vfs_gen=vfs_gen,
                    prefetched_configs=prefetched_cfgs,
                )
                and verify_donor_matches_validation_entry(
                    ctx,
                    donor_overlay.module_id,
                    donor_overlay.source_root_uri,
                    donor_overlay.donor_tasks_index is not None,
                    val_entry,
                    dep_index=_get_or_build_val_dep_index(compile_cache, disk_key, val_entry),
                    source_hash_cache=compile_cache._snap.donor_source_hashes,
                    cache_root_key=root_key,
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
                ctx,
                donor_overlay,
                base_deps,
                compile_cache=compile_cache,
                root_key=root_key,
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
                ctx,
                donor_overlay,
                base_deps,
                compile_cache=compile_cache,
                root_key=root_key,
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
        cached_raw = compile_cache._snap.entries.get(cache_key)
        if isinstance(cached_raw, _CachedBundleEntry) and _revalidate_compile_entry(
            ctx, cached_raw, vfs_gen=vfs_gen, prefetched_configs=prefetched_cfgs, cache_key=cache_key
        ):
            return cached_raw.bundle
        if diagnostics_only and donor_overlay is None:
            disk_key, val_entry = _lookup_validation_disk_entry(
                ctx, compile_cache, root_key, aw_cfg, locale_chain, base_key
            )
            if val_entry is not None and _revalidate_disk_entry_with_memo(
                ctx,
                compile_cache,
                root_key,
                disk_key,
                val_entry,
                vfs_gen=vfs_gen,
                prefetched_configs=prefetched_cfgs,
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


__all__ = [
    "CompileBundleCache",
    "CompiledFileArtifact",
    "CompiledWorkspaceBundle",
    "DonorCompileOverlay",
    "_DocCompileInput",
    "_LoadedPackagingState",
    "_MAX_LIVENESS_PASSES",
    "_MAX_SKILL_DESCRIPTION_CHARS",
    "_MAX_STAGE_PASSES",
    "_apply_char_edits",
    "_build_donor_inserts",
    "_canonical_json",
    "_classify_enclosing_region",
    "_compile_all_tiers",
    "_compile_skill_companions_and_other_tiers",
    "_compile_workspace_bundle_uncached",
    "_decode_uri",
    "_dispatch_macro_batch",
    "_group_entry_projections",
    "_group_skills_dirs",
    "_load_locale_key_sets",
    "_load_packaging_state",
    "_merge_donor_overlay",
    "_merge_target_values",
    "_read_dir_children",
    "_read_dir_children_bytes",
    "_read_dir_children_text",
    "_remap_donor_uri",
    "_run_stage_batch",
    "_standard_output_name",
    "_template_output_name",
    "_validate_macro_registry",
    "begin_compile_cache_scope",
    "compile_workspace_bundle",
    "compute_config_fingerprint",
    "invalidate_active_compile_vfs_gen",
]
