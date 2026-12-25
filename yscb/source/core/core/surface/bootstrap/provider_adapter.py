"""職責：ModuleProviderAdapter、清單/掛載/空間解析與程式碼/組態指紋輔助。
信任：磁碟 manifest.json、tasks.index.json 與組態路徑皆不可信，嚴防符號連結與非法貢獻。
並發與I/O：ModuleProviderAdapter 以 RLock 保護模組索引快取並支援鎖外重載回呼。
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final, Mapping, Optional, Sequence

from core.execution.daemon import SingleFlightDaemonSpawner
from core.execution.rpc import DaemonConnectionConfig
from core.execution.runtime import (
    CORE_MODULE_ID,
    MODULES_DIRNAME,
    ModuleDescriptor,
    ModuleProviderPort,
    ModuleSdkCatalogEntry,
    TaskRouteSpec,
    YscbModule,
)
from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.filesystem.space import (
    HashPolicy,
    SpaceSpec,
)
from core.filesystem.vfs import (
    MountRule,
    UriMountTable,
    VfsCapabilities,
    build_standard_mount_rules,
)
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    FlightLogConfig,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    ModuleId,
    SemanticUri,
    YscbError,
    is_public_env_truthy,
    is_test_sandbox_active,
    strict_parse_json_object,
    validate_relative_segment,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
)
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    ExtensionPointSpec,
    ProvenanceGraph,
    ResolvedProjectRoot,
    discover_installed_manifests_map,
    extract_parsed_space_contributions,
    extract_validated_uri_schemes,
    hash_workspace_surface_trees,
    is_permitted_contributed_mount_root,
    probe_workspace_host_dir,
)
from core.packaging.env import EnvSpec, ImmutableVenvPool
from core.surface.cli import (
    CLI_DEFAULT_PROVIDER_URL,
    CLI_DEFAULT_SELF_UPDATE_URL,
    ModuleTasksIndex,
)
from core.surface.sdk import Module
from core.surface.sdk.advanced import InMemoryModule, lookup_compiled_module_contracts


DEFAULT_PROVIDER_URL: Final[str] = CLI_DEFAULT_PROVIDER_URL
DEFAULT_SELF_UPDATE_URL: Final[str] = CLI_DEFAULT_SELF_UPDATE_URL
_NON_READONLY_SPACE_GRANT_SCHEMES: Final[frozenset[str]] = frozenset({"storage", "config"})


def filter_authorized_readonly_schemes(
    extra_writable_schemes: Mapping[ModuleId, frozenset[str]],
) -> dict[str, frozenset[str]]:
    """入extra_writable_schemes->濾除storage與config並略過空集合->回dict"""
    out: dict[str, frozenset[str]] = {}
    for mid, schs in extra_writable_schemes.items():
        filtered = schs - _NON_READONLY_SPACE_GRANT_SCHEMES
        if filtered:
            out[mid.value] = filtered
    return out


def resolve_manifest_direct_dependencies(
    mf: ModuleManifest,
    installed_manifests: Mapping[ModuleId, ModuleManifest],
) -> tuple[ModuleId, ...]:
    """入清單與已安裝表->取非core非自身直接依賴->回排序元組"""
    deps = {
        dep
        for dep in (*mf.dependencies.keys(), *mf.optional.keys())
        if dep != CORE_MODULE_ID and dep != mf.id and dep in installed_manifests
    }
    return tuple(sorted(deps, key=lambda m: m.value))


def build_manifest_sdk_catalog(
    yscb_root: HostPath,
    manifests: Mapping[ModuleId, ModuleManifest],
) -> tuple[ModuleSdkCatalogEntry, ...]:
    """入倉根與清單表->建全工作區公開SDK目錄->回排序元組"""
    entries: list[ModuleSdkCatalogEntry] = []
    for mod_id in sorted(manifests.keys(), key=lambda m: m.value):
        if mod_id == CORE_MODULE_ID:
            continue
        mod_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, mod_id.value)
        if mod_dir is None or not os.path.isdir(str(mod_dir)) or is_symlink_or_reparse(str(mod_dir)):
            continue
        entries.append(
            ModuleSdkCatalogEntry(
                module_id=mod_id,
                module_dir=mod_dir,
                direct_dependencies=resolve_manifest_direct_dependencies(manifests[mod_id], manifests),
            )
        )
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class ProbedModuleArtifacts:
    """索引與Schema凍結產物"""
    tasks_index: ModuleTasksIndex
    config_schema: Optional[JsonObject] = None
    contributes_schema: Optional[JsonObject] = None


def resolve_managed_env_dir_for_python(yscb_root: HostPath, venv_python: HostPath) -> Optional[HostPath]:
    """入根/py->防穿透查venv->回HostPath?"""
    venv_root = try_resolve_contained_subpath(yscb_root, ".venv")
    if venv_root is None or not os.path.isdir(str(venv_root)) or is_symlink_or_reparse(str(venv_root)):
        return None
    venv_root_key = venv_root.comparison_key
    cur_p = venv_python.path.parent
    env_dir_path: Optional[Path] = None
    while True:
        parent_p = cur_p.parent
        if parent_p == cur_p:
            break
        if os.path.normcase(str(parent_p)) == venv_root_key:
            env_dir_path = cur_p
            break
        cur_p = parent_p
    if env_dir_path is None or env_dir_path.name.startswith("."):
        return None
    env_dir = try_resolve_contained_subpath(venv_root, env_dir_path.name)
    if env_dir is None or is_symlink_or_reparse(str(env_dir)) or not os.path.isdir(str(env_dir)):
        return None
    return env_dir


def build_unready_tier1_sentinel(yscb_root: HostPath, token: str) -> HostPath:
    """入根/tok->組Tier1哨兵->回HostPath"""
    stem = f".yscb_unready_tier1_{token}"
    cand_dir = yscb_root.path / stem
    suffix_idx = 1
    while os.path.lexists(cand_dir):
        cand_dir = yscb_root.path / f"{stem}_{suffix_idx}"
        suffix_idx += 1
    rel_py = ("Scripts", "python.exe") if IS_WINDOWS else ("bin", "python")
    return HostPath(cand_dir.joinpath(*rel_py))


def safe_aggregate_core(contributes: ContributesAggregator) -> AggregatedContributes:
    """入聚合器->聚core降級->回結果"""
    try:
        return contributes.aggregate(CORE_MODULE_ID, strict=False)
    except YscbError:
        return AggregatedContributes(
            target_module=CORE_MODULE_ID,
            raw_merged={},
            provenance=ProvenanceGraph({}),
        )


def build_extra_mount_rules(
    host_dir: HostPath,
    yscb_root: HostPath,
    proj_info: ResolvedProjectRoot,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
) -> tuple[MountRule, ...]:
    """入路徑/組態->濾越界URI->回tuple"""
    rules: list[MountRule] = []
    caps = (
        VfsCapabilities.READABLE
        | VfsCapabilities.WRITABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
        | VfsCapabilities.GIT_TRACKED
    )
    for item in extract_validated_uri_schemes(host_dir, cfg_store, core_agg):
        eff_target_path = item.target_path
        eff_target_uri = item.target_uri
        if eff_target_path is None and eff_target_uri is not None and eff_target_uri.scheme == "yscb":
            if not eff_target_uri.rel_path:
                continue
            mat_hp = try_resolve_contained_subpath(yscb_root, *eff_target_uri.rel_path.split("/"))
            if mat_hp is None:
                continue
            eff_target_path = mat_hp
            eff_target_uri = None
        try:
            cand_rule = MountRule(
                scheme=item.scheme,
                target_path=eff_target_path,
                target_uri=eff_target_uri,
                capabilities=caps,
                provider_module=item.provider_module,
                config_binding=item.config_binding,
                description=item.description,
            )
            probe_table = UriMountTable(
                build_standard_mount_rules(
                    host_dir,
                    yscb_root,
                    project_root=proj_info.project_root,
                    extra_rules=(*rules, cand_rule),
                )
            )
        except (ValueError, YscbError):
            continue
        resolved_hp: Optional[HostPath] = None
        try:
            resolved_hp = probe_table.resolve_physical(SemanticUri(item.scheme, ""))
        except YscbError as exc:
            if exc.detail.code != ErrorCode.URI_UNDEFINED:
                continue
            resolved_hp = None
        if not is_permitted_contributed_mount_root(
            resolved_hp,
            owner=item.owner,
            host_dir=host_dir,
            yscb_root=yscb_root,
            proj_info=proj_info,
        ):
            continue
        rules.append(cand_rule)
    return tuple(rules)


def extract_contributed_spaces(
    core_agg: AggregatedContributes,
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[SpaceSpec, ...]:
    """入貢獻->轉SpaceSpec->回tuple"""
    return tuple(
        SpaceSpec(
            space_id=item.space_id,
            entries=item.entries,
            include=item.include,
            exclude=item.exclude,
            presets=item.presets,
            compose=item.compose,
            watch=item.watch,
            hash_policy=HashPolicy(item.hash_policy_name),
            description=item.description,
        )
        for item in extract_parsed_space_contributions(
            core_agg,
            authorized_readonly_schemes=authorized_readonly_schemes,
        )
    )


def load_valid_disk_tasks_index(
    idx_hp: Optional[HostPath], expected_module: ModuleId
) -> Optional[ModuleTasksIndex]:
    """入p/mid->防穿透讀並驗索引->回ModuleTasksIndex或None"""
    if idx_hp is None or not os.path.isfile(str(idx_hp)) or is_symlink_or_reparse(str(idx_hp)):
        return None
    try:
        raw_bytes = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        return None
    if raw_bytes is None:
        return None
    try:
        doc = strict_parse_json_object(raw_bytes.decode("utf-8"))
        parsed = ModuleTasksIndex.from_json_dict(doc)
    except (UnicodeDecodeError, ValueError, YscbError):
        return None
    return parsed if parsed.module_id == expected_module else None


def is_valid_disk_tasks_index(idx_hp: Optional[HostPath], expected_module: ModuleId) -> bool:
    """入p/mid->防穿透驗索引->回bool"""
    return load_valid_disk_tasks_index(idx_hp, expected_module) is not None


def resolve_launcher_script_path(host_dir: HostPath, explicit: Optional[HostPath]) -> Optional[HostPath]:
    """入host/p->防穿透探腳本->回HostPath?"""
    if explicit is not None:
        return explicit
    resolved_self = Path(__file__).resolve()
    candidates: list[Path] = [Path(host_dir.path) / "yscb.py"]
    for depth in (5, 6, 4):
        if len(resolved_self.parents) > depth:
            candidates.append(resolved_self.parents[depth] / "yscb.py")
    for cand in candidates:
        if (cand.drive or cand.anchor) and not cand.is_absolute():
            continue
        raw_cand = str(cand)
        if has_symlink_raw_path(raw_cand) or is_symlink_or_reparse(raw_cand):
            continue
        if os.path.isfile(raw_cand):
            return HostPath(raw_cand)
    return None


def discover_peer_workspace_host_dir(peer_ws: HostPath) -> HostPath:
    """入peer->查宿主根->回HostPath或拋錯"""
    raw_peer = str(peer_ws)
    if has_symlink_raw_path(raw_peer) or is_symlink_or_reparse(raw_peer) or not os.path.isdir(raw_peer):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Target workspace '{peer_ws}' does not exist or traverses a symlink.")
    found_host = probe_workspace_host_dir(peer_ws)
    if found_host is not None:
        return found_host
    raise YscbError(
        ErrorCode.ACCESS_DENIED,
        f"Target workspace '{peer_ws}' is not a valid initialized YS-Codebase workspace.",
    )


def extract_registered_mids_strict(host_hp: HostPath, expected_yscb_root: HostPath) -> Optional[frozenset[ModuleId]]:
    """入host/根->驗根取模組->回frozenset?"""
    cfg_hp = try_resolve_contained_subpath(host_hp, "yscb.config.json")
    if cfg_hp is None or is_symlink_or_reparse(str(cfg_hp)) or not os.path.isfile(str(cfg_hp)):
        return None
    try:
        raw_b = read_nofollow_regular_bytes(str(cfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
        if raw_b is None:
            return frozenset({CORE_MODULE_ID})
        doc = strict_parse_json_object(raw_b.decode("utf-8"))
        lcfg_hp = try_resolve_contained_subpath(host_hp, "yscb.config.local.json")
        ldoc: Optional[Mapping[str, object]] = None
        if lcfg_hp is not None:
            if is_symlink_or_reparse(str(lcfg_hp)):
                return frozenset({CORE_MODULE_ID})
            if os.path.lexists(str(lcfg_hp)):
                lraw_b = read_nofollow_regular_bytes(str(lcfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
                if lraw_b is None:
                    return frozenset({CORE_MODULE_ID})
                ldoc = strict_parse_json_object(lraw_b.decode("utf-8"))
        raw_yr = (
            ldoc.get("yscb_root")
            if (ldoc is not None and "yscb_root" in ldoc and ldoc.get("yscb_root") is not None)
            else doc.get("yscb_root", ".yscb")
        )
        if type(raw_yr) is not str or not raw_yr.strip():
            return frozenset({CORE_MODULE_ID})
        root_cand = Path(raw_yr.strip())
        if (root_cand.drive or root_cand.anchor) and not root_cand.is_absolute():
            return frozenset({CORE_MODULE_ID})
        raw_root_cand = root_cand if root_cand.is_absolute() else (host_hp.path / root_cand)
        if has_symlink_raw_path(str(raw_root_cand)) or is_symlink_or_reparse(str(raw_root_cand)):
            return frozenset({CORE_MODULE_ID})
        if HostPath(raw_root_cand) != expected_yscb_root:
            return None
        raw_im = doc.get("installed_modules")
        if not isinstance(raw_im, Mapping):
            return frozenset({CORE_MODULE_ID})
        mids: set[ModuleId] = {CORE_MODULE_ID}
        for k, v in raw_im.items():
            if type(k) is str and isinstance(v, Mapping):
                try:
                    mids.add(ModuleId(k))
                except ValueError:
                    pass
        return frozenset(mids)
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return frozenset({CORE_MODULE_ID})


class ModuleProviderAdapter(ModuleProviderPort):
    """清單/venv/索引配接器；_lock護快取"""

    def __init__(
        self,
        *,
        yscb_root: HostPath,
        env_pool: ImmutableVenvPool,
        core_route_specs: Sequence[TaskRouteSpec],
        on_reload: Optional[Callable[[], None]] = None,
        host_dir: Optional[HostPath] = None,
    ) -> None:
        """入根/池/路由->驗型建鎖->回None"""
        if host_dir is not None and not isinstance(host_dir, HostPath):
            raise TypeError(f"host_dir must be HostPath or None, got {type(host_dir).__name__}")
        self._yscb_root = yscb_root
        self._host_dir = host_dir
        self._env_pool = env_pool
        self._core_routes = tuple(core_route_specs)
        self._on_reload = on_reload
        self._lock = threading.RLock()
        self._cached: Optional[tuple[ModuleDescriptor, ...]] = None
        self._pending_evicted: frozenset[ModuleId] = frozenset()
        self._initial_tasks_indices: Optional[dict[ModuleId, ModuleTasksIndex]] = None
        self._initial_manifests: Optional[dict[ModuleId, ModuleManifest]] = None

    @property
    def pending_evicted(self) -> frozenset[ModuleId]:
        """入->_lock讀驅逐->回frozenset"""
        with self._lock:
            return self._pending_evicted

    def set_pending_evicted(self, modules: frozenset[ModuleId]) -> None:
        """入m->_lock設驅逐->回None"""
        with self._lock:
            had_evicted = bool(self._pending_evicted)
            self._pending_evicted = modules
            if not modules and had_evicted:
                self._cached = None

    def _resolve_registered_module_ids(self) -> Optional[frozenset[ModuleId]]:
        """入->尋組態模組->回frozenset?"""
        cands: list[Path] = []
        if self._host_dir is not None:
            cands.append(self._host_dir.path)
        cur_p = self._yscb_root.path
        for _ in range(64):
            if is_symlink_or_reparse(str(cur_p)):
                break
            if cur_p not in cands:
                cands.append(cur_p)
            if cur_p.parent == cur_p:
                break
            cur_p = cur_p.parent
        for cand_p in cands:
            if has_symlink_raw_path(str(cand_p)) or is_symlink_or_reparse(str(cand_p)):
                continue
            cand_hp = HostPath(cand_p)
            cfg_hp = try_resolve_contained_subpath(cand_hp, "yscb.config.json")
            if cfg_hp is not None and not is_symlink_or_reparse(str(cfg_hp)) and os.path.isfile(str(cfg_hp)):
                is_direct_host = (
                    (self._host_dir is not None and cand_p == self._host_dir.path)
                    or cand_p == self._yscb_root.path
                    or (self._yscb_root.path.name == ".yscb" and cand_p == self._yscb_root.path.parent)
                )
                extracted = extract_registered_mids_strict(cand_hp, self._yscb_root)
                if extracted is not None:
                    return extracted
                if is_direct_host:
                    return frozenset({CORE_MODULE_ID})
        return None

    def _build_descriptors(self) -> tuple[ModuleDescriptor, ...]:
        """入->聚清單索引venv->回tuple"""
        core_dir = resolve_contained_subpath(self._yscb_root, MODULES_DIRNAME, CORE_MODULE_ID.value)
        descs: list[ModuleDescriptor] = [
            ModuleDescriptor(
                module_id=CORE_MODULE_ID,
                module_dir=core_dir,
                declared_tasks=self._core_routes,
            )
        ]
        init_mfs = self._initial_manifests
        self._initial_manifests = None
        if init_mfs is not None:
            manifests = init_mfs
        else:
            raw_manifests = discover_installed_manifests_map(self._yscb_root)
            allowed_mids = self._resolve_registered_module_ids()
            manifests = (
                {mid: mf for mid, mf in raw_manifests.items() if mid in allowed_mids}
                if allowed_mids is not None
                else raw_manifests
            )
        active_manifests = {mid: mf for mid, mf in manifests.items() if mid not in self._pending_evicted}
        active_mfs = tuple(active_manifests.values())
        group_specs = ImmutableVenvPool.resolve_group_specs(active_mfs)
        init_idx_map = self._initial_tasks_indices
        self._initial_tasks_indices = None
        for mod_id in sorted(manifests.keys(), key=lambda m: m.value):
            if mod_id == CORE_MODULE_ID or mod_id in self._pending_evicted:
                continue
            mf = manifests[mod_id]
            mod_dir = try_resolve_contained_subpath(self._yscb_root, MODULES_DIRNAME, mod_id.value)
            if mod_dir is None:
                continue
            declared: tuple[TaskRouteSpec, ...] = ()
            pre_idx = init_idx_map.get(mod_id) if init_idx_map is not None else None
            if pre_idx is not None and pre_idx.module_id == mod_id:
                declared = pre_idx.to_route_specs()
            else:
                idx_hp = try_resolve_contained_subpath(mod_dir, "tasks.index.json")
                if idx_hp is not None and not is_symlink_or_reparse(str(idx_hp)):
                    try:
                        raw_idx = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
                    except OSError:
                        raw_idx = None
                    if raw_idx is not None:
                        try:
                            doc = strict_parse_json_object(raw_idx.decode("utf-8"))
                            idx_obj = ModuleTasksIndex.from_json_dict(doc)
                            declared = idx_obj.to_route_specs() if idx_obj.module_id == mod_id else ()
                        except (UnicodeDecodeError, ValueError, YscbError):
                            declared = ()

            venv_py: Optional[HostPath] = None
            env_spec = group_specs.get(mod_id)
            if env_spec is not None:
                venv_py = self._env_pool.get_python_executable(env_spec)
                if venv_py is None:
                    venv_py = build_unready_tier1_sentinel(self._yscb_root, env_spec.group)
            elif mf.is_tier1:
                try:
                    raw_grp = mf.venv_group if mf.venv_group is not None else f"mod_{mod_id.value}"
                    unready_tok = validate_relative_segment(raw_grp, label="venv group")
                except ValueError:
                    unready_tok = f"mod_{mod_id.value}"
                venv_py = build_unready_tier1_sentinel(self._yscb_root, unready_tok)

            descs.append(
                ModuleDescriptor(
                    module_id=mod_id,
                    module_dir=mod_dir,
                    entry_file=mf.entry,
                    venv_group=mf.venv_group,
                    venv_python=venv_py,
                    eager_warmup=mf.eager_warmup,
                    declared_tasks=declared,
                    direct_dependencies=resolve_manifest_direct_dependencies(mf, active_manifests),
                )
            )
        return tuple(descs)

    def list_modules(self) -> Sequence[ModuleDescriptor]:
        """入->_lock建快取->回Sequence"""
        with self._lock:
            if self._cached is None:
                self._cached = self._build_descriptors()
            return self._cached

    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        """入mid->查描述元->回描述元?"""
        for desc in self.list_modules():
            if desc.module_id == module_id:
                return desc
        return None

    def invalidate_cache(self) -> None:
        """入->_lock清快取->回None"""
        with self._lock:
            self._cached = None
            self._initial_tasks_indices = None
            self._initial_manifests = None

    def reload(self) -> None:
        """入->清快取呼回呼->回None"""
        with self._lock:
            self._cached = None
            self._initial_tasks_indices = None
            self._initial_manifests = None
        if self._on_reload is not None:
            self._on_reload()


class _BootModuleProviderAdapter(ModuleProviderAdapter):
    """啟動期單次複用已驗 tasks.index.json 之內部配接器子類。"""

    def __init__(
        self,
        *,
        yscb_root: HostPath,
        env_pool: ImmutableVenvPool,
        core_route_specs: Sequence[TaskRouteSpec],
        on_reload: Optional[Callable[[], None]] = None,
        host_dir: Optional[HostPath] = None,
        initial_tasks_indices: Optional[Mapping[ModuleId, ModuleTasksIndex]] = None,
        initial_manifests: Optional[Mapping[ModuleId, ModuleManifest]] = None,
    ) -> None:
        super().__init__(
            yscb_root=yscb_root,
            env_pool=env_pool,
            core_route_specs=core_route_specs,
            on_reload=on_reload,
            host_dir=host_dir,
        )
        if initial_tasks_indices:
            self._initial_tasks_indices = dict(initial_tasks_indices)
        if initial_manifests is not None:
            self._initial_manifests = dict(initial_manifests)


def create_boot_module_provider(
    *,
    yscb_root: HostPath,
    env_pool: ImmutableVenvPool,
    core_route_specs: Sequence[TaskRouteSpec],
    on_reload: Optional[Callable[[], None]] = None,
    host_dir: Optional[HostPath] = None,
    initial_tasks_indices: Optional[Mapping[ModuleId, ModuleTasksIndex]] = None,
    initial_manifests: Optional[Mapping[ModuleId, ModuleManifest]] = None,
) -> ModuleProviderAdapter:
    """建立啟動期可單次複用已驗 tasks.index.json 之 ModuleProviderAdapter。"""
    return _BootModuleProviderAdapter(
        yscb_root=yscb_root,
        env_pool=env_pool,
        core_route_specs=core_route_specs,
        on_reload=on_reload,
        host_dir=host_dir,
        initial_tasks_indices=initial_tasks_indices,
        initial_manifests=initial_manifests,
    )


def compute_dir_py_fingerprint(mod_dir: HostPath) -> str:
    """入dir->掃無連結py->回str"""
    h = hashlib.sha256()
    root_s = str(mod_dir)
    stack: list[tuple[str, str]] = [("", root_s)]
    while stack:
        rel_pfx, cur_p = stack.pop()
        try:
            with os.scandir(cur_p) as it_d:
                entries = sorted(it_d, key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for ent in entries:
            if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            rel_name = f"{rel_pfx}/{ent.name}" if rel_pfx else ent.name
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append((rel_name, ent.path))
                elif ent.name.endswith(".py") and ent.is_file(follow_symlinks=False):
                    st_p = os.stat(ent.path, follow_symlinks=False)
                    h.update(f"{rel_name}:{st_p.st_mtime_ns}:{st_p.st_size}\n".encode("utf-8"))
            except OSError:
                continue
    return h.hexdigest()


def compute_peer_workspace_fingerprint(peer_host_dir: HostPath, peer_ws: HostPath) -> str:
    """入peer->雜湊組態與Tier0->回str"""
    h = hashlib.sha256()
    h.update(f"host:{peer_host_dir}\nws:{peer_ws}\n".encode("utf-8"))
    for root_cfg_name in ("yscb.config.json", "yscb.config.local.json"):
        cand_cfg = os.path.join(str(peer_host_dir), root_cfg_name)
        try:
            if not has_symlink_raw_path(cand_cfg) and not is_symlink_or_reparse(cand_cfg):
                st = os.stat(cand_cfg, follow_symlinks=False)
                h.update(f"rcfg:{root_cfg_name}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))
        except OSError:
            pass
    hash_workspace_surface_trees(
        h.update,
        peer_ws,
        include_space_db=True,
        include_tasks_index=True,
    )
    manifests_map = discover_installed_manifests_map(peer_ws)
    mods_root = try_resolve_contained_subpath(peer_ws, MODULES_DIRNAME)
    if mods_root is not None and not is_symlink_or_reparse(str(mods_root)) and os.path.isdir(str(mods_root)):
        try:
            with os.scandir(str(mods_root)) as it_mods:
                mod_entries = sorted(it_mods, key=lambda e: e.name)
            for mod_ent in mod_entries:
                if (
                    mod_ent.name.startswith(".")
                    or mod_ent.name == CORE_MODULE_ID.value
                    or mod_ent.is_symlink()
                    or is_symlink_or_reparse(mod_ent.path)
                ):
                    continue
                if not mod_ent.is_dir(follow_symlinks=False):
                    continue
                try:
                    cand_mid = ModuleId(mod_ent.name)
                except ValueError:
                    cand_mid = None
                mf_obj = manifests_map.get(cand_mid) if cand_mid is not None else None
                if mf_obj is None or not mf_obj.is_tier1:
                    mod_hp = try_resolve_contained_subpath(mods_root, mod_ent.name)
                    if mod_hp is not None:
                        h.update(f"mpy:{mod_ent.name}:{compute_dir_py_fingerprint(mod_hp)}\n".encode("utf-8"))
        except OSError:
            pass
    return h.hexdigest()


def compute_config_and_contributes_fingerprint(host_dir: HostPath, yscb_root: HostPath, cfg_fp: str) -> str:
    """入p/fp->雜湊組態表面->回str"""
    h = hashlib.sha256()
    h.update(f"cfg:{cfg_fp}\n".encode("utf-8"))
    hash_workspace_surface_trees(
        h.update,
        yscb_root,
        include_space_db=False,
        include_tasks_index=False,
    )
    _ = host_dir
    return h.hexdigest()


def load_flight_log_config(cfg_store: ConfigStore) -> FlightLogConfig:
    """入store->解碼觀測組態->回設定"""
    try:
        raw_obs = cfg_store.get_module_value(CORE_MODULE_ID, "observability", default=None)
    except (OSError, ValueError, YscbError):
        return FlightLogConfig()
    if isinstance(raw_obs, Mapping):
        try:
            return DataclassCodec.decode(FlightLogConfig, raw_obs)
        except (ValueError, TypeError, KeyError, YscbError):
            return FlightLogConfig()
    return FlightLogConfig()


def load_daemon_connection_config(cfg_store: ConfigStore) -> DaemonConnectionConfig:
    """入store->解碼Daemon連線組態->回設定"""
    enabled = True
    auto_spawn = True
    strict_hot_dispatch = False
    try:
        raw_daemon = cfg_store.get_module_value(CORE_MODULE_ID, "daemon", default=None)
    except (OSError, ValueError, YscbError):
        return DaemonConnectionConfig()
    if isinstance(raw_daemon, Mapping):
        try:
            decoded = DataclassCodec.decode(DaemonConnectionConfig, raw_daemon)
            return decoded
        except (ValueError, TypeError, KeyError, YscbError):
            raw_en = raw_daemon.get("enabled")
            if type(raw_en) is bool:
                enabled = raw_en
            raw_as = raw_daemon.get("auto_spawn")
            if type(raw_as) is bool:
                auto_spawn = raw_as
            raw_sh = raw_daemon.get("strict_hot_dispatch")
            if type(raw_sh) is bool:
                strict_hot_dispatch = raw_sh
    else:
        try:
            raw_en = cfg_store.get_module_value(CORE_MODULE_ID, "daemon.enabled", default=None)
        except (OSError, ValueError, YscbError):
            raw_en = None
        if type(raw_en) is bool:
            enabled = raw_en
    return DaemonConnectionConfig(
        enabled=enabled,
        auto_spawn=auto_spawn,
        strict_hot_dispatch=strict_hot_dispatch,
    )


@dataclass(frozen=True, slots=True)
class CoercedExtraModules:
    """extra_modules 正規化與靜態契約彙整結果"""
    modules: tuple[YscbModule, ...]
    config_types: Mapping[ModuleId, type[object]]
    live_specs: Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]


def coerce_extra_modules(
    extra_modules: Sequence[Module | InMemoryModule | YscbModule],
) -> CoercedExtraModules:
    """入額外模組序列->轉換為YscbModule並彙整組態型別與擴充點->回CoercedExtraModules"""
    coerced: list[YscbModule] = []
    extra_cfg_types: dict[ModuleId, type[object]] = {}
    extra_live_specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = {}
    for item in extra_modules:
        if isinstance(item, Module):
            ym = item.to_yscb_module()
            coerced.append(ym)
            if item.config_type is not None:
                extra_cfg_types[ym.module_id] = item.config_type
            if item.extension_points:
                extra_live_specs[ym.module_id] = item.extension_points
        elif isinstance(item, InMemoryModule):
            coerced.append(item.to_yscb_module())
        elif isinstance(item, YscbModule):
            coerced.append(item)
            m_cfg, m_eps = lookup_compiled_module_contracts(item)
            if m_cfg is not None:
                extra_cfg_types[item.module_id] = m_cfg
            if m_eps:
                extra_live_specs[item.module_id] = m_eps
        else:
            raise TypeError(f"Unsupported extra_modules entry: {item!r}")
    return CoercedExtraModules(
        modules=tuple(coerced),
        config_types=extra_cfg_types,
        live_specs=extra_live_specs,
    )


def discover_allowed_manifests_for_workspace(
    host_dir: HostPath,
    yscb_root: HostPath,
    extra_module_ids: frozenset[ModuleId],
) -> dict[ModuleId, ModuleManifest]:
    """入路徑與額外ID->依宿主組態白名單篩選已安裝清單->回dict"""
    raw_mfs = discover_installed_manifests_map(yscb_root)
    cfg_hp = try_resolve_contained_subpath(host_dir, "yscb.config.json")
    has_host_cfg = cfg_hp is not None and not is_symlink_or_reparse(str(cfg_hp)) and os.path.isfile(str(cfg_hp))
    if not has_host_cfg:
        return raw_mfs
    extracted = extract_registered_mids_strict(host_dir, yscb_root)
    allowed = (extracted if extracted is not None else frozenset({CORE_MODULE_ID})) | extra_module_ids
    return {mid: mf for mid, mf in raw_mfs.items() if mid in allowed}


def collect_active_env_specs_from_manifests(
    manifests: Mapping[ModuleId, ModuleManifest],
) -> tuple[EnvSpec, ...]:
    """入清單映射->去重推導活躍Tier1虛擬環境規格->回tuple"""
    group_specs = ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
    specs: list[EnvSpec] = []
    seen: set[str] = set()
    for mod_id in sorted(group_specs.keys(), key=lambda m: m.value):
        spec = group_specs[mod_id]
        if spec.dirname not in seen:
            seen.add(spec.dirname)
            specs.append(spec)
    return tuple(specs)


def compute_tier0_code_fingerprint(
    yscb_root: HostPath,
    manifests: Mapping[ModuleId, ModuleManifest],
) -> str:
    """入根與清單->雜湊所有非core之Tier0模組源碼->回SHA256 hex"""
    h = hashlib.sha256()
    for mod_id in sorted(manifests.keys(), key=lambda m: m.value):
        if mod_id == CORE_MODULE_ID or manifests[mod_id].is_tier1:
            continue
        mod_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, mod_id.value)
        if mod_dir is not None and os.path.isdir(str(mod_dir)):
            h.update(f"{mod_id.value}:{compute_dir_py_fingerprint(mod_dir)}\n".encode("utf-8"))
    return h.hexdigest()


def build_daemon_spawner_for_workspace(
    host_dir: HostPath,
    cache_dir: HostPath,
    resolved_script_path: Optional[HostPath],
) -> SingleFlightDaemonSpawner:
    """入路徑->建單飛啟動器(尊重YSCB_FORCE_DAEMON與沙盒旗標)->回Spawner"""
    script_hp = resolved_script_path
    force_daemon = is_public_env_truthy("YSCB_FORCE_DAEMON")
    sandbox = (is_test_sandbox_active() and not force_daemon) or script_hp is None
    host_flag = f"--host-dir={host_dir}"

    def _build_argv(_ws: HostPath) -> Sequence[str]:
        if script_hp is None:
            return (sys.executable, "-X", "utf8", "-c", "pass")
        return (sys.executable, "-X", "utf8", str(script_hp), host_flag, "daemon", "start", "--supervisor")

    return SingleFlightDaemonSpawner(
        cache_dir,
        _build_argv,
        lease_cooldown_sec=(5.0 if IS_WINDOWS else 1.5),
        sandbox_restricted=sandbox,
    )
