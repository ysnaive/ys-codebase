"""職責：實作CoreSystemModule六大TaskGroup與SpaceClient後端；不含求解、VFS驅動與組裝。
信任：CLI路徑、跨倉與模組呼叫、磁碟JSON及IPC皆不可信，經隔離、O_NOFOLLOW與值物件校驗。
並發與I/O：套件守installer->tx_orchestrator->package_engine鎖序配靜默喚醒；空間組態持鎖互斥並拒重解析點。
"""

from __future__ import annotations

import ast
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from types import MappingProxyType
from typing import Annotated, Callable, ClassVar, Final, Iterable, Mapping, Optional, Protocol, Sequence
import weakref

from core.execution.daemon import (
    DaemonQuiesceControl,
    DaemonReloadControl,
    DaemonResumeControl,
    DaemonStopControl,
    query_daemon_control,
)
from core.execution.rpc import FrameKind, probe_daemon_endpoint, read_daemon_endpoint_file
from core.execution.runtime import (
    BoundTask,
    CONFIG_CHANGED_EVENT,
    CORE_MODULE_ID,
    ConfigChangedEventPayload,
    DispatchMode,
    Empty,
    EncodedStepOutput,
    MODULE_INSTALLED_EVENT,
    MODULE_REMOVING_EVENT,
    ModuleLifecycleEventPayload,
    SPACE_REGISTRY_CHANGED_EVENT,
    SPACE_UPDATED_EVENT,
    SecurityTier,
    SelfMutationScope,
    SpaceUpdatedEventPayload,
    TaskContext,
    TaskExposure,
    TaskMetadata,
    TaskRouteSpec,
    WORKSPACE_RELOADED_EVENT,
    YscbModule,
    resolve_active_call_tree_id,
    resolve_active_caller_module,
)
from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    assert_no_symlink_raw_path,
    has_symlink_raw_path,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.filesystem.space import (
    GitignoreMaterializer,
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceMatchExplain,
    SpaceRegistry,
    SpaceScanner,
    SpaceSpec,
    SpaceStatusSnapshot,
)
from core.filesystem.vfs import KernelVfs, ReadonlyPolicy, ScopedVfs, UriMountTable, VfsCapabilities
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    SchemaExporter,
    ErrorCode,
    HostPath,
    INT64_MAX,
    INT64_MIN,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemVer4,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    TaskId,
    YscbError,
    is_process_alive,
    require_pure_int,
    require_pure_str,
    safe_exception_summary,
    strict_parse_json_object,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
    SnapshotVault,
    parse_manifest_dict,
    register_compiled_module_surface_meta,
)
from core.metadata.contributes import ContributesAggregator, discover_installed_manifests_map, is_active_cross_workspace_call
from core.packaging.env import EnvGarbageCollector, EnvHealthProbe, EnvSpec, ImmutableVenvPool
from core.packaging.installer import (
    DeploymentReport,
    OfflinePackageEngine,
    PackageRequest,
    ProviderClient,
    PurgeLevel,
    UpdateChecker,
)
from core.surface.cli import CLI_DEFAULT_PROVIDER_URL
from core.surface.sdk import (
    Arg,
    ExitCodeProvider,
    HumanRenderable,
    MigrationRequest,
    Module,
    Option,
    TaskGroup,
    task,
)

_SPACE_MUTATION_LOCK: Final[str] = "core:space_state"

_MUTATION_SCOPE_BY_TASK: Final[Mapping[str, SelfMutationScope]] = MappingProxyType({
    "core.reload": SelfMutationScope.MUTATES_MODULES,
    "core.restore": SelfMutationScope.MUTATES_MODULES,
    "core.remove": SelfMutationScope.MUTATES_MODULES,
    "core.purge": SelfMutationScope.MUTATES_MODULES,
    "core.env.repair": SelfMutationScope.MUTATES_MODULES,
    "core.env.gc": SelfMutationScope.MUTATES_MODULES,
    "core.install": SelfMutationScope.MUTATES_CORE,
    "core.update": SelfMutationScope.MUTATES_CORE,
    "core.rollback": SelfMutationScope.MUTATES_CORE,
})
_INTERNAL_TRIGGER_TASKS: Final[frozenset[str]] = frozenset(
    {"core.watcher", "core.config.on_changed"}
)
_KERNEL_ONLY_LOCK_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "module",
        "module.mirror",
        "snapshot",
        "yscb.venv",
    }
)

class SystemKernelPort(Protocol):
    """內核協作Protocol，解耦WorkspaceKernel"""

    @property
    def is_closed(self) -> bool:
        """入self->讀關閉態->回bool"""
        ...

    @property
    def is_closing(self) -> bool:
        """入self->讀關閉中態->回bool"""
        ...

    @property
    def is_managed_child(self) -> bool:
        """入self->讀子分派態->回bool"""
        ...

    @property
    def host_dir(self) -> HostPath:
        """入self->讀宿主目錄->回HostPath"""
        ...

    @property
    def yscb_root(self) -> HostPath:
        """入self->讀控制面根->回HostPath"""
        ...

    @property
    def cache_dir(self) -> HostPath:
        """入self->讀快取目錄->回HostPath"""
        ...

    @property
    def config_store(self) -> ConfigStore:
        """入self->取組態庫->回ConfigStore"""
        ...

    @property
    def snapshot_vault(self) -> SnapshotVault:
        """入self->取快照庫->回SnapshotVault"""
        ...

    @property
    def contributes_aggregator(self) -> ContributesAggregator:
        """入self->取擴充聚合->回Aggregator"""
        ...

    @property
    def mount_table(self) -> UriMountTable:
        """入self->取掛載表->回UriMountTable"""
        ...

    @property
    def readonly_policy(self) -> ReadonlyPolicy:
        """入self->取唯讀策略->回ReadonlyPolicy"""
        ...

    @property
    def kernel_vfs(self) -> KernelVfs:
        """入self->取內核VFS->回KernelVfs"""
        ...

    def scoped_vfs_for_module(self, module_id: Optional[ModuleId]) -> ScopedVfs:
        """入ModuleId->建隔離VFS->回ScopedVfs"""
        ...

    @property
    def space_registry(self) -> SpaceRegistry:
        """入self->取空間表->回SpaceRegistry"""
        ...

    @property
    def space_scanner(self) -> SpaceScanner:
        """入self->取掃描器->回SpaceScanner"""
        ...

    @property
    def gitignore_materializer(self) -> GitignoreMaterializer:
        """入self->取忽略物化->回Materializer"""
        ...

    @property
    def env_pool(self) -> ImmutableVenvPool:
        """入self->取環境池->回ImmutableVenvPool"""
        ...

    @property
    def env_probe(self) -> EnvHealthProbe:
        """入self->取環境探針->回EnvHealthProbe"""
        ...

    @property
    def env_gc(self) -> EnvGarbageCollector:
        """入self->取環境回收->回EnvGarbageCollector"""
        ...

    @property
    def package_engine(self) -> OfflinePackageEngine:
        """入self->取套件引擎->回OfflinePackageEngine"""
        ...

    def list_route_specs(self) -> Sequence[TaskRouteSpec]:
        """入self->列路由->回TaskRouteSpec序列"""
        ...

    def ensure_installed_tasks_indices(self, module_ids: Optional[Iterable[ModuleId]] = None) -> None:
        """入模組集->補索引檔->回None"""
        ...

    def resolve_module_config_type(self, module_id: ModuleId) -> Optional[type[object]]:
        """入ModuleId->查組態型別->回type"""
        ...

    def compile_module_source_contracts(
        self,
        module_id: ModuleId,
        source_dir: HostPath,
    ) -> CompileContractsOutput:
        """入模組ID與源碼路徑->校驗清單並隔離編譯契約->回CompileContractsOutput"""
        ...

    def invoke_internal_migration(
        self,
        module_id: ModuleId,
        mig_req: MigrationRequest,
        call_tree_id: Optional[str],
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """入模組,請求->跑遷移->回None/拋錯"""
        ...

    def installer_transaction_lock(self, cancel_token: Optional[CancellationToken] = None) -> AbstractContextManager[None]:
        """入權杖->取交易鎖->回管理器"""
        ...

    def space_sync_guard(self) -> AbstractContextManager[None]:
        """入self->取同步鎖->回管理器"""
        ...

    def has_running_daemon(self) -> bool:
        """入self->探Daemon->回bool"""
        ...

    def is_daemon_quiesced(self) -> bool:
        """入self->查靜默態->回bool"""
        ...

    def refresh_dynamic_spaces_only(self) -> tuple[str, ...]:
        """入self->刷動態空間->回str元組"""
        ...

    def reload_config_only(self, changed_paths: Sequence[str] = ()) -> bool:
        """入路徑->重載組態空間->回bool"""
        ...

    def evict_local_modules_before_remove(self, modules: Sequence[ModuleId]) -> None:
        """入模組集->逐本機容器->回None"""
        ...

    def reload_workspace_metadata(self) -> None:
        """入self->重載元資料->回None"""
        ...

    def schedule_post_close_daemon_sync(self, *, quiesced: bool, quiesce_epoch: Optional[int], core_restart: bool = False) -> None:
        """入參數->排程補發IPC->回None"""
        ...

    def flush_pending_daemon_sync(self) -> None:
        """入self->沖刷待發IPC->回None"""
        ...

    def rebuild_tasks_index_cache(self) -> None:
        """入self->重建索引快取->回None"""
        ...

    def set_dynamic_space(self, owner: ModuleId, name: str, spec: SpaceSpec) -> bool:
        """入owner,name,spec->寫空間->回bool"""
        ...

    def clear_dynamic_spaces(self, owner: ModuleId, name: Optional[str] = None, *, sync: bool = True) -> int:
        """入owner,name->清空間->回int"""
        ...

    def is_reserved_control_plane_path(
        self,
        hp: HostPath,
        *,
        owner: Optional[str] = None,
        allow_any_module_storage: bool = False,
    ) -> bool:
        """入HostPath,owner->判控制面->回bool"""
        ...

    def sync_gitignore_and_readonly(self) -> JsonObject:
        """入self->同步忽略唯讀->回JsonObject"""
        ...

    def collect_active_env_specs(self) -> tuple[EnvSpec, ...]:
        """入self->收活躍環境->回EnvSpec元組"""
        ...

    def discover_installed_manifests(self) -> Mapping[ModuleId, ModuleManifest]:
        """入self->掃清單->回Manifest映射"""
        ...

    def spawn_or_run_daemon(self, *, console: bool, detach: bool, supervisor: bool = False) -> JsonObject:
        """入旗標->啟動Daemon->回JsonObject"""
        ...


class _SystemKernelRegistry:
    """內核LIFO弱引用表；RLock保護惰性建構"""

    _LOCK: ClassVar[threading.RLock] = threading.RLock()
    _STACKS_INSTANCE: ClassVar[Optional[dict[str, list[weakref.ReferenceType[SystemKernelPort]]]]] = None

    @classmethod
    def _stacks_locked(cls) -> dict[str, list[weakref.ReferenceType[SystemKernelPort]]]:
        """入持鎖態->惰性建表->回dict"""
        if cls._STACKS_INSTANCE is None:
            cls._STACKS_INSTANCE = {}
        return cls._STACKS_INSTANCE

    @classmethod
    def bind(cls, yscb_root: HostPath, kernel: SystemKernelPort) -> None:
        """入root,k->持鎖壓弱引用->回None"""
        key = yscb_root.comparison_key
        # Why: 以 _STACKS_INSTANCE=None 於 RLock 下惰性建表，守 Gate 0 禁類別可變屬性。
        with cls._LOCK:
            cur = cls._stacks_locked().get(key, [])
            alive = [ref for ref in cur if (obj := ref()) is not None and not obj.is_closed and obj is not kernel]
            alive.append(weakref.ref(kernel))
            cls._stacks_locked()[key] = alive

    @classmethod
    def unbind(cls, yscb_root: HostPath, kernel: SystemKernelPort) -> None:
        """入root,k->持鎖刪弱引用->回None"""
        key = yscb_root.comparison_key
        with cls._LOCK:
            cur = cls._stacks_locked().get(key)
            if cur is None:
                return
            alive = [ref for ref in cur if (obj := ref()) is not None and not obj.is_closed and obj is not kernel]
            if alive:
                cls._stacks_locked()[key] = alive
            else:
                cls._stacks_locked().pop(key, None)

    @classmethod
    def lookup(cls, yscb_root: HostPath) -> Optional[SystemKernelPort]:
        """入root->持鎖取活躍內核->回Port"""
        key = yscb_root.comparison_key
        with cls._LOCK:
            cur = cls._stacks_locked().get(key)
            if cur is None:
                return None
            alive: list[weakref.ReferenceType[SystemKernelPort]] = []
            resolved: Optional[SystemKernelPort] = None
            for ref in cur:
                obj = ref()
                if obj is not None and not obj.is_closed:
                    alive.append(ref)
                    if not obj.is_closing and not obj.is_managed_child:
                        resolved = obj
            if alive:
                cls._stacks_locked()[key] = alive
            else:
                cls._stacks_locked().pop(key, None)
            return resolved

    @classmethod
    def require(cls, yscb_root: HostPath) -> SystemKernelPort:
        """入root->查活躍內核->回Port/拋錯"""
        found = cls.lookup(yscb_root)
        if found is not None:
            return found
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"No active WorkspaceKernel bound for '{yscb_root}'.",
        )


def _resolve_bound_kernel(owner: TaskGroup | CoreSystemModule, yscb_root: HostPath) -> SystemKernelPort:
    """入owner,root->取內核->回Port/拋錯"""
    mod = owner if isinstance(owner, CoreSystemModule) else owner.parent_module
    if isinstance(mod, CoreSystemModule):
        bound_obj = mod.kernel
        if bound_obj is not None:
            if bound_obj.is_closed:
                raise YscbError(
                    ErrorCode.DAEMON_UNAVAILABLE,
                    f"WorkspaceKernel bound for '{yscb_root}' is already closed.",
                )
            if bound_obj.yscb_root == yscb_root:
                return bound_obj
    return _SystemKernelRegistry.require(yscb_root)


def _bind_system_kernel_internal(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->委派綁弱引用->回None"""
    _SystemKernelRegistry.bind(yscb_root, kernel)


def _unbind_system_kernel_internal(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->委派解綁引用->回None"""
    _SystemKernelRegistry.unbind(yscb_root, kernel)


def _lookup_active_system_kernel_internal(yscb_root: HostPath) -> Optional[SystemKernelPort]:
    """入root->委派查內核->回選配Port"""
    return _SystemKernelRegistry.lookup(yscb_root)


def bind_system_kernel(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->綁定系統內核->回None/拋錯"""
    _bind_system_kernel_internal(yscb_root, kernel)


def unbind_system_kernel(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->解綁系統內核->回None/拋錯"""
    _unbind_system_kernel_internal(yscb_root, kernel)


def lookup_active_system_kernel(yscb_root: HostPath) -> Optional[SystemKernelPort]:
    """入root->查詢系統內核->回Port/拋錯"""
    return _lookup_active_system_kernel_internal(yscb_root)


def _is_raw_inspect_payload(data: Mapping[str, JsonValue]) -> bool:
    """入JSON映射->判斷是否屬原始檢視結構->回bool"""
    if "effective" in data and "schema" in data:
        return True
    if "config_schema" in data or "contributes_schema" in data:
        return True
    if "modules" in data and isinstance(data.get("modules"), Mapping):
        return True
    return "merged" in data


def _render_modules_list(summary: str, rows: Sequence[JsonValue]) -> str:
    """入摘要與模組列->對齊輸出已安裝模組->回str"""
    dict_rows = [r for r in rows if isinstance(r, Mapping)]
    if not dict_rows:
        return f"{summary}\n  (none)"
    mod_w = max(len(str(r.get("module_id", ""))) for r in dict_rows)
    ver_w = max(len(f"v{r.get('version', '')}") for r in dict_rows)
    lines: list[str] = [summary]
    for r in dict_rows:
        mid = str(r.get("module_id", ""))
        ver = f"v{r.get('version', '')}"
        tier = r.get("tier", 0)
        parts = [f"  {mid:<{mod_w}}  {ver:<{ver_w}}  Tier {tier}"]
        venv_ready = r.get("venv_ready")
        if venv_ready is True:
            parts.append("[venv]")
        elif venv_ready is False:
            parts.append("[venv: broken]")
        raw_remote = r.get("remote_versions")
        if isinstance(raw_remote, list):
            if raw_remote:
                shown = ", ".join(str(v) for v in raw_remote[:5])
                suffix = ", ..." if len(raw_remote) > 5 else ""
                parts.append(f"(remote: {shown}{suffix})")
            else:
                parts.append("(remote: none)")
        upd_cand = r.get("update_candidate")
        if type(upd_cand) is str and upd_cand:
            upd_urg = r.get("update_urgency")
            urg_s = f" [{upd_urg}]" if type(upd_urg) is str and upd_urg else ""
            parts.append(f"-> v{upd_cand}{urg_s}")
        maj_avail = r.get("major_available")
        if type(maj_avail) is str and maj_avail:
            parts.append(f"(major: v{maj_avail})")
        lines.append("  ".join(parts))
    return "\n".join(lines)


def _render_workspace_status(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與狀態映射->輸出工作區精簡鍵值表->回str"""
    lines: list[str] = [summary]
    host_dir = data.get("host_dir")
    if type(host_dir) is str and host_dir:
        lines.append(f"  Host Dir : {host_dir}")
    yscb_root = data.get("yscb_root")
    if type(yscb_root) is str and yscb_root:
        lines.append(f"  YSCB Root: {yscb_root}")
    online = data.get("daemon_online") is True
    lines.append(f"  Daemon   : {'online' if online else 'offline'}")
    lines.append(f"  Modules  : {data.get('installed_module_count', 0)}")
    if "registered_space_count" in data:
        lines.append(f"  Spaces   : {data.get('registered_space_count', 0)}")
    if "venv_count" in data:
        lines.append(f"  Venvs    : {data.get('venv_count', 0)}")
    raw_snaps = data.get("snapshots")
    if isinstance(raw_snaps, list) and raw_snaps:
        snap_parts: list[str] = []
        for s_item in raw_snaps[:3]:
            if isinstance(s_item, Mapping):
                sid = s_item.get("snapshot_id")
                stag = s_item.get("tag")
                if type(sid) is str and sid:
                    snap_parts.append(f"{sid} ({stag})" if type(stag) is str and stag else sid)
        if snap_parts:
            lines.append(f"  Snapshots: {', '.join(snap_parts)}")
    raw_drift = data.get("module_drift")
    if isinstance(raw_drift, list) and raw_drift:
        drift_parts: list[str] = []
        for d_item in raw_drift:
            if isinstance(d_item, Mapping):
                mid = d_item.get("module_id")
                dkind = d_item.get("kind")
                if type(mid) is str and mid and type(dkind) is str and dkind:
                    if dkind == "version_mismatch":
                        dv = d_item.get("disk_version")
                        ev = d_item.get("expected_version")
                        drift_parts.append(f"{mid} ({dv} != {ev})")
                    else:
                        drift_parts.append(f"{mid} ({dkind})")
        if drift_parts:
            lines.append(f"  Drift    : {', '.join(drift_parts)}  [run 'yscb restore']")
    return "\n".join(lines)


def _render_deployment_report(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與部署報告->輸出安裝更新移除摘要與導引->回str"""
    lines: list[str] = [summary]
    new_installs: list[str] = []
    updated: list[str] = []
    raw_trans = data.get("transitions")
    if isinstance(raw_trans, list):
        for tr in raw_trans:
            if not isinstance(tr, Mapping):
                continue
            mid = str(tr.get("module_id", ""))
            old_v = tr.get("old_version")
            new_v = tr.get("new_version")
            if old_v is None:
                new_installs.append(f"{mid} v{new_v}")
            else:
                updated.append(f"{mid} v{old_v} -> v{new_v}")
    raw_inst = data.get("installed")
    if new_installs:
        lines.append(f"  Installed : {', '.join(new_installs)}")
    if updated:
        lines.append(f"  Updated   : {', '.join(updated)}")
    if not new_installs and not updated and isinstance(raw_inst, Mapping) and raw_inst:
        inst_items = [f"{k} v{v}" for k, v in raw_inst.items()]
        lines.append(f"  Installed : {', '.join(inst_items)}")
    raw_rem = data.get("removed")
    if isinstance(raw_rem, list) and raw_rem:
        lines.append(f"  Removed   : {', '.join(str(m) for m in raw_rem)}")
    raw_rec = data.get("reconciled_dependencies")
    if isinstance(raw_rec, list) and raw_rec:
        lines.append(f"  Reconciled: {', '.join(str(m) for m in raw_rec)}")
    snap_id = data.get("snapshot_id")
    if type(snap_id) is str and snap_id:
        lines.append(f"  Snapshot  : {snap_id}")
    raw_hints = data.get("onboarding_hints")
    if isinstance(raw_hints, Mapping) and raw_hints:
        lines.append("  Onboarding:")
        for h_mod, h_list in raw_hints.items():
            if isinstance(h_list, list):
                for h_txt in h_list:
                    lines.append(f"    [{h_mod}] {h_txt}")
    return "\n".join(lines)


def _render_daemon_status(summary: str, data: Mapping[str, JsonValue]) -> str:
    """入摘要與Daemon狀態->離線僅摘要在線輸出重點欄位->回str"""
    if data.get("online") is not True:
        return summary
    raw_st = data.get("status")
    if not isinstance(raw_st, Mapping):
        return summary
    inner_st = raw_st.get("status")
    st: Mapping[str, JsonValue] = inner_st if isinstance(inner_st, Mapping) else raw_st
    lines: list[str] = [summary]
    pid_v = st.get("pid")
    if type(pid_v) is int:
        lines.append(f"  PID               : {pid_v}")
    state_v = st.get("state")
    if type(state_v) is str and state_v:
        lines.append(f"  State             : {state_v}")
    boot_v = st.get("boot_id")
    if type(boot_v) is str and boot_v:
        lines.append(f"  Boot ID           : {boot_v}")
    for ep_key in ("endpoint", "pipe_name", "socket_path"):
        ep_v = st.get(ep_key)
        if type(ep_v) is str and ep_v:
            lines.append(f"  Endpoint          : {ep_v}")
            break
    port_v = st.get("port")
    if type(port_v) is int and port_v > 0:
        lines.append(f"  Port              : {port_v}")
    workers = st.get("active_tier1_workers")
    if isinstance(workers, list):
        w_labels: list[str] = []
        for w in workers:
            if isinstance(w, Mapping) and type(w.get("group")) is str:
                w_pid = w.get("pid")
                w_labels.append(f"{w['group']}(pid={w_pid})" if type(w_pid) is int else str(w["group"]))
        w_desc = f"{len(workers)} ({', '.join(w_labels)})" if w_labels else str(len(workers))
        lines.append(f"  Tier 1 Workers    : {w_desc}")
    fg_v = st.get("active_foreground_calls")
    if type(fg_v) is int:
        handled_v = st.get("tasks_handled")
        fg_desc = f"{fg_v} (handled={handled_v})" if type(handled_v) is int else str(fg_v)
        lines.append(f"  Active Turns      : {fg_desc}")
    if "idle_ttl_remaining_sec" in st:
        ttl_v = st.get("idle_ttl_remaining_sec")
        if isinstance(ttl_v, (int, float)) and type(ttl_v) is not bool:
            lines.append(f"  Idle TTL          : {ttl_v:.1f}s")
        elif ttl_v is None:
            lines.append("  Idle TTL          : disabled")
    deg_mods = st.get("degraded_modules")
    if isinstance(deg_mods, list) and deg_mods:
        lines.append(f"  Degraded Modules  : {', '.join(str(m) for m in deg_mods)}")
    bg_cnt = st.get("background_error_count")
    if type(bg_cnt) is int:
        lines.append(f"  Background Errors : {bg_cnt}")
    raw_errs = st.get("recent_background_errors")
    if isinstance(raw_errs, list) and raw_errs:
        for err_item in raw_errs[:10]:
            if isinstance(err_item, Mapping):
                e_msg = err_item.get("message")
                e_code = err_item.get("code")
                e_src = err_item.get("source_task")
                prefix_parts = [str(p) for p in (e_code, e_src) if type(p) is str and p]
                prefix = f"[{' / '.join(prefix_parts)}] " if prefix_parts else ""
                body = str(e_msg) if type(e_msg) is str and e_msg else json.dumps(err_item, ensure_ascii=False)
                lines.append(f"    - {prefix}{body}")
            else:
                lines.append(f"    - {err_item}")
    return "\n".join(lines)


def _render_daemon_action(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與Daemon動作結果->輸出精簡啟停重載行->回str或None"""
    if "mode" in data and any(k in data for k in ("online", "started", "exit_code", "already_running")):
        mode = str(data.get("mode", ""))
        tags: list[str] = []
        if data.get("already_running") is True:
            tags.append("already running")
        if data.get("spawned") is True:
            tags.append("spawned")
        if data.get("online") is True:
            tags.append("online")
        elif data.get("online") is False:
            tags.append("offline")
        if data.get("sandbox_restricted") is True:
            tags.append("sandbox restricted")
        ec = data.get("exit_code")
        if type(ec) is int:
            tags.append(f"exit_code={ec}")
        if not tags:
            return f"{summary}\n  Mode: {mode}"
        return f"{summary}\n  Mode: {mode} ({', '.join(tags)})"
    if "stopped" in data:
        if data.get("stopped") is not True:
            return summary
        raw_rep = data.get("reply")
        diags = raw_rep.get("teardown_diagnostics") if isinstance(raw_rep, Mapping) else None
        if isinstance(diags, list) and diags:
            lines = [summary]
            for d_item in diags:
                if isinstance(d_item, Mapping) and type(d_item.get("message")) is str:
                    lines.append(f"  Teardown: {d_item['message']}")
                else:
                    lines.append(f"  Teardown: {d_item}")
            return "\n".join(lines)
        return summary
    if "reloaded" in data and "deferred" in data and "restart_required" in data:
        return summary
    return None


def _render_uri_payload(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與URI負載->輸出協定表或健康檢查列->回str或None"""
    raw_schemes = data.get("schemes")
    if isinstance(raw_schemes, list):
        dict_rows = [r for r in raw_schemes if isinstance(r, Mapping)]
        if not dict_rows:
            return f"{summary}\n  (none)"
        sch_w = max(len(f"{r.get('scheme', '')}://") for r in dict_rows)
        lines = [summary]
        for r in dict_rows:
            sch_s = f"{r.get('scheme', '')}://"
            tgt_p = r.get("target_path")
            tgt_u = r.get("target_uri")
            tgt = str(tgt_p) if type(tgt_p) is str and tgt_p else (str(tgt_u) if type(tgt_u) is str and tgt_u else "(virtual)")
            desc = r.get("description")
            desc_s = f"  ({desc})" if type(desc) is str and desc else ""
            lines.append(f"  {sch_s:<{sch_w}}  ->  {tgt}{desc_s}")
        return "\n".join(lines)
    if len(data) == 2 and "uri" in data and "path" in data:
        return summary
    raw_entries = data.get("entries")
    if "healthy" in data and isinstance(raw_entries, list):
        dict_ents = [e for e in raw_entries if isinstance(e, Mapping)]
        if not dict_ents:
            return summary
        sch_w = max(len(f"{e.get('scheme', '')}://") for e in dict_ents)
        lines = [summary]
        for e in dict_ents:
            tag = "[OK]  " if e.get("healthy") is True else "[FAIL]"
            sch_s = f"{e.get('scheme', '')}://"
            det = str(e.get("detail", ""))
            lines.append(f"  {tag} {sch_s:<{sch_w}}  {det}" if det else f"  {tag} {sch_s}")
        return "\n".join(lines)
    return None


def _render_file_lock_or_ls_files(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與檔案鎖或空間檔表->輸出對齊列->回str或None"""
    if "readonly_locked" in data and "gitignore_modified" in data:
        locked = data.get("readonly_locked", 0)
        already = data.get("readonly_already_locked", 0)
        unlocked = data.get("readonly_unlocked", 0)
        gi_mod = data.get("gitignore_modified", False)
        return (
            f"{summary}\n"
            f"  locked={locked}, already_locked={already}, unlocked={unlocked}, gitignore_modified={gi_mod}"
        )
    if "path" in data and "protected" in data and "os_readonly" in data:
        return summary
    if len(data) == 2 and "path" in data and ("locked" in data or "unlocked" in data):
        return summary
    raw_files = data.get("files")
    if isinstance(raw_files, list):
        dict_files = [f for f in raw_files if isinstance(f, Mapping)]
        if not dict_files:
            return f"{summary}\n  (none)"
        first = dict_files[0]
        if "os_readonly" in first:
            sp_w = max(len(str(f.get("space", ""))) for f in dict_files)
            lines = [summary]
            for f in dict_files:
                tag = "[LOCKED]  " if f.get("os_readonly") is True else "[UNLOCKED]"
                sp_s = str(f.get("space", ""))
                p_s = str(f.get("path", ""))
                lines.append(f"  {tag} {sp_s:<{sp_w}}  {p_s}")
            return "\n".join(lines)
        if "rel_path" in first:
            lines = [summary]
            for f in dict_files:
                rp = str(f.get("rel_path", ""))
                sz = f.get("size_bytes")
                ch = f.get("content_hash")
                sz_s = f"  ({sz} B)" if type(sz) is int else ""
                ch_s = f"  {ch[:12]}" if type(ch) is str and ch else ""
                lines.append(f"  {rp}{sz_s}{ch_s}")
            return "\n".join(lines)
    return None


def _render_env_payload(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與虛擬環境負載->輸出環境清冊修復或GC結果->回str或None"""
    raw_envs = data.get("environments")
    if isinstance(raw_envs, list):
        dict_envs = [e for e in raw_envs if isinstance(e, Mapping)]
        if not dict_envs:
            return f"{summary}\n  (none)"
        lines = [summary]
        for e in dict_envs:
            tag = "[ACTIVE]  " if e.get("active") is True else "[INACTIVE]"
            meta = e.get("metadata")
            label = ""
            if isinstance(meta, Mapping):
                grp = meta.get("group")
                eh = meta.get("env_hash")
                if type(grp) is str and grp:
                    label = f"{grp} ({eh[:12]})" if type(eh) is str and eh else grp
            env_dir = e.get("env_dir")
            if not label and type(env_dir) is str and env_dir:
                label = Path(env_dir).name
            mods = e.get("bound_modules")
            mod_s = f"  modules=[{', '.join(str(m) for m in mods)}]" if isinstance(mods, list) and mods else ""
            dir_s = f"  {env_dir}" if type(env_dir) is str and env_dir else ""
            lines.append(f"  {tag} {label}{mod_s}{dir_s}")
        return "\n".join(lines)
    if "reused" in data and "duration_ms" in data and "env_dir" in data:
        lines = [summary]
        lines.append(f"  Env Dir : {data.get('env_dir')}")
        py_exe = data.get("python_exe")
        if type(py_exe) is str and py_exe:
            lines.append(f"  Python  : {py_exe}")
        lines.append(f"  Reused  : {data.get('reused')} ({data.get('duration_ms')} ms)")
        return "\n".join(lines)
    if "removed_dirs" in data and "skipped_locked_dirs" in data:
        rem = data.get("removed_dirs")
        skip = data.get("skipped_locked_dirs")
        ret = data.get("retained_rollback_dirs")
        stg = data.get("cleaned_staging_dirs")
        rem_n = len(rem) if isinstance(rem, list) else 0
        skip_n = len(skip) if isinstance(skip, list) else 0
        ret_n = len(ret) if isinstance(ret, list) else 0
        stg_n = len(stg) if isinstance(stg, list) else 0
        lines = [
            summary,
            f"  removed={rem_n}, skipped_locked={skip_n}, retained_rollback={ret_n}, cleaned_staging={stg_n}",
        ]
        if isinstance(rem, list) and rem:
            for d_p in rem[:20]:
                lines.append(f"  - {d_p}")
        return "\n".join(lines)
    return None


def _render_validation_reports(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與報告清單->輸出環境或擴充校驗報告->回str或None"""
    raw_reps = data.get("reports")
    if "ok" not in data or not isinstance(raw_reps, list):
        return None
    dict_reps = [r for r in raw_reps if isinstance(r, Mapping)]
    if not dict_reps:
        return summary
    first = dict_reps[0]
    inner_rep = first.get("report")
    if isinstance(inner_rep, Mapping) and "quick_ok" in inner_rep:
        lines = [summary]
        for item in dict_reps:
            mod_s = str(item.get("module", ""))
            rep = item.get("report")
            if not isinstance(rep, Mapping):
                continue
            q_ok = rep.get("quick_ok") is True
            d_ok = rep.get("deep_import_ok")
            ok = q_ok and (d_ok is not False)
            tag = "[OK]  " if ok else "[FAIL]"
            parts = [f"quick={'ok' if q_ok else 'fail'}"]
            if d_ok is not None:
                parts.append(f"deep={'ok' if d_ok is True else 'fail'}")
            lines.append(f"  {tag} {mod_s}  ({', '.join(parts)})")
            issues = rep.get("issues")
            if isinstance(issues, list):
                for iss in issues:
                    lines.append(f"    - {iss}")
        return "\n".join(lines)
    if "target_module" in first and "issues" in first:
        lines = [summary]
        for item in dict_reps:
            tgt = str(item.get("target_module", ""))
            issues = item.get("issues")
            iss_list = issues if isinstance(issues, list) else []
            has_err = any(
                isinstance(i, Mapping) and str(i.get("severity", "")).lower() == "error"
                for i in iss_list
            )
            tag = "[FAIL]" if has_err else "[OK]  "
            lines.append(f"  {tag} {tgt} ({len(iss_list)} issues)")
            for iss in iss_list:
                if isinstance(iss, Mapping):
                    sev = str(iss.get("severity", "issue")).upper()
                    msg = str(iss.get("message", iss))
                    lines.append(f"    - [{sev}] {msg}")
                else:
                    lines.append(f"    - {iss}")
        return "\n".join(lines)
    return None


def _render_space_and_gitignore(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與空間或gitignore負載->輸出人類可讀行->回str或None"""
    if set(data.keys()) == {"groups"} and isinstance(data.get("groups"), Mapping):
        return summary
    if "changed" in data and "target_uri" in data and "groups" in data:
        lines = [summary, f"  Target: {data.get('target_uri')}"]
        raw_grps = data.get("groups")
        if isinstance(raw_grps, Mapping) and raw_grps:
            grp_parts = [f"{k}({len(v) if isinstance(v, list) else 0})" for k, v in raw_grps.items()]
            lines.append(f"  Groups: {', '.join(grp_parts)}")
        return "\n".join(lines)
    if set(data.keys()) == {"removed_rows"}:
        return summary
    if {"space", "consumer", "from_gen", "to_gen", "acked"} <= set(data.keys()):
        return summary
    raw_spaces = data.get("spaces")
    if isinstance(raw_spaces, list):
        dict_sp = [s for s in raw_spaces if isinstance(s, Mapping)]
        if not dict_sp:
            return f"{summary}\n  (none)"
        first = dict_sp[0]
        if "generation" in first and "file_count" in first:
            id_w = max(len(str(s.get("space_id", ""))) for s in dict_sp)
            lines = [summary]
            for s in dict_sp:
                sid = str(s.get("space_id", ""))
                gen = s.get("generation", 0)
                fc = s.get("file_count", 0)
                cur = s.get("cursors")
                cur_n = len(cur) if isinstance(cur, list) else 0
                lines.append(f"  {sid:<{id_w}}  gen={gen}  files={fc}  cursors={cur_n}")
            return "\n".join(lines)
        if "space_id" in first and "entries" in first:
            id_w = max(len(str(s.get("space_id", ""))) for s in dict_sp)
            lines = [summary]
            for s in dict_sp:
                sid = str(s.get("space_id", ""))
                watch_s = "on" if s.get("watch") is True else "off"
                ents = s.get("entries")
                ent_n = len(ents) if isinstance(ents, list) else 0
                desc = s.get("description")
                desc_s = f"  {desc}" if type(desc) is str and desc else ""
                lines.append(f"  {sid:<{id_w}}  watch={watch_s:<3}  entries={ent_n}{desc_s}")
            return "\n".join(lines)
    if "space_id" in data and "generation" in data and "file_count" in data:
        lines = [summary, f"  Files      : {data.get('file_count', 0)}"]
        mk = data.get("merkle_root")
        if type(mk) is str and mk:
            lines.append(f"  Merkle Root: {mk[:16]}")
        ch = data.get("config_hash")
        if type(ch) is str and ch:
            lines.append(f"  Config Hash: {ch[:16]}")
        cur = data.get("cursors")
        if isinstance(cur, list) and cur:
            cur_parts = [
                f"{c.get('consumer_id')}@{c.get('acked_gen')}"
                for c in cur
                if isinstance(c, Mapping)
            ]
            if cur_parts:
                lines.append(f"  Cursors    : {', '.join(cur_parts)}")
        return "\n".join(lines)
    if "space_id" in data and "from_gen" in data and "to_gen" in data and "added" in data:
        added = data.get("added") if isinstance(data.get("added"), list) else []
        mod = data.get("modified") if isinstance(data.get("modified"), list) else []
        deleted = data.get("deleted") if isinstance(data.get("deleted"), list) else []
        lines = [summary, f"  added={len(added)}, modified={len(mod)}, deleted={len(deleted)}"]
        shown_cnt = 0
        for sign, bucket in (("+", added), ("~", mod), ("-", deleted)):
            for p_item in bucket:
                if shown_cnt < 50:
                    lines.append(f"  {sign} {p_item}")
                shown_cnt += 1
        if shown_cnt > 50:
            lines.append(f"  ... ({shown_cnt - 50} more)")
        return "\n".join(lines)
    raw_batches = data.get("batches")
    if isinstance(raw_batches, list):
        dict_b = [b for b in raw_batches if isinstance(b, Mapping)]
        if not dict_b:
            return summary
        id_w = max(len(str(b.get("space_id", ""))) for b in dict_b)
        lines = [summary]
        for b in dict_b:
            sid = str(b.get("space_id", ""))
            fg = b.get("from_gen", 0)
            tg = b.get("to_gen", 0)
            a_n = len(b["added"]) if isinstance(b.get("added"), list) else 0
            m_n = len(b["modified"]) if isinstance(b.get("modified"), list) else 0
            d_n = len(b["deleted"]) if isinstance(b.get("deleted"), list) else 0
            lines.append(f"  {sid:<{id_w}}  gen {fg} -> {tg}  +{a_n} ~{m_n} -{d_n}")
        return "\n".join(lines)
    if "space_id" in data and "matched" in data and "reason" in data:
        lines = [summary]
        for label, key in (("Entry  ", "matched_entry"), ("Include", "matched_include"), ("Exclude", "matched_exclude"), ("Source ", "source_space")):
            val = data.get(key)
            if val is not None and val != "":
                lines.append(f"  {label}: {val}")
        return "\n".join(lines)
    if "rel_path" in data and "content_hash" in data and "size_bytes" in data:
        lines = [summary, f"  Size: {data.get('size_bytes')} B"]
        abs_p = data.get("abs_path")
        if type(abs_p) is str and abs_p:
            lines.append(f"  Path: {abs_p}")
        return "\n".join(lines)
    return None


def _flatten_config_entries(prefix: str, mapping: Mapping[str, JsonValue], out: list[str]) -> None:
    """入前綴、巢狀映射與輸出表->展開點號鍵值行->回None"""
    for k in sorted(mapping.keys()):
        v = mapping[k]
        full_k = f"{prefix}.{k}"
        if isinstance(v, Mapping) and v:
            _flatten_config_entries(full_k, v, out)
        else:
            out.append(f"  {full_k} = {json.dumps(v, ensure_ascii=False)}")


def _render_config_and_contributes(summary: str, data: Mapping[str, JsonValue]) -> Optional[str]:
    """入摘要與組態或擴充清單->輸出精簡行->回str或None"""
    if set(data.keys()) == {"value"}:
        return summary
    if {"module", "key", "value", "local"} <= set(data.keys()):
        layer = "local" if data.get("local") is True else "project"
        val_s = json.dumps(data.get("value"), ensure_ascii=False)
        return f"{summary}\n  {data.get('module')}.{data.get('key')} = {val_s} (layer={layer})"
    if {"module", "key", "removed"} <= set(data.keys()):
        return summary
    if summary == "Extension points:" and all(isinstance(v, list) for v in data.values()):
        lines = [summary]
        for mid_k in sorted(data.keys()):
            pts = data[mid_k]
            if isinstance(pts, list) and pts:
                lines.append(f"  - {mid_k}: {', '.join(str(p) for p in pts)}")
            else:
                lines.append(f"  - {mid_k}: (none)")
        return "\n".join(lines)
    if summary.startswith(("Config for '", "Workspace module configurations:")) and all(
        isinstance(v, Mapping) for v in data.values()
    ):
        lines = [summary]
        for mid_k in sorted(data.keys()):
            mod_cfg = data[mid_k]
            if isinstance(mod_cfg, Mapping) and mod_cfg:
                _flatten_config_entries(mid_k, mod_cfg, lines)
            else:
                lines.append(f"  {mid_k} (empty)")
        return "\n".join(lines)
    return None


def _format_system_result_text(summary: str, data: JsonObject) -> str:
    """入摘要與資料映射->依結構分派人類可讀格式或回退JSON->回str"""
    if not data:
        return summary
    encoded = DataclassCodec.encode(data)
    if not isinstance(encoded, Mapping):
        return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"
    if _is_raw_inspect_payload(encoded):
        return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"
    raw_mods = encoded.get("modules")
    if isinstance(raw_mods, list):
        return _render_modules_list(summary, raw_mods)
    if "daemon_online" in encoded and "installed_module_count" in encoded:
        return _render_workspace_status(summary, encoded)
    if "installed" in encoded and "removed" in encoded and "transitions" in encoded:
        return _render_deployment_report(summary, encoded)
    if "online" in encoded and ("status" in encoded or set(encoded.keys()) == {"online"}):
        return _render_daemon_status(summary, encoded)
    for renderer in (
        _render_daemon_action,
        _render_uri_payload,
        _render_file_lock_or_ls_files,
        _render_env_payload,
        _render_validation_reports,
        _render_space_and_gitignore,
        _render_config_and_contributes,
    ):
        rendered = renderer(summary, encoded)
        if rendered is not None:
            return rendered
    return f"{summary}\n{json.dumps(encoded, indent=2, ensure_ascii=False)}"


@dataclass(frozen=True, slots=True)
class SystemResultView(HumanRenderable, ExitCodeProvider):
    """任務結果與退出碼唯讀DTO"""

    summary: str
    data: JsonObject = field(default_factory=dict)
    code: int = 0

    def __post_init__(self) -> None:
        """入欄位->驗str與int->凍結/拋錯"""
        require_pure_str(self.summary, "SystemResultView.summary")
        require_pure_int(self.code, "SystemResultView.code", min_val=INT64_MIN, max_val=INT64_MAX)

    def render_text(self) -> str:
        """入self->依指令資料結構渲染人類可讀文字->回str"""
        return _format_system_result_text(self.summary, self.data)

    def exit_code(self) -> int:
        """入self->讀退出碼->回int"""
        return self.code


@dataclass(frozen=True, slots=True)
class SetDynamicSpaceInput:
    """寫動態空間唯讀DTO"""

    owner: ModuleId
    name: str
    spec: SpaceSpec


@dataclass(frozen=True, slots=True)
class ClearDynamicSpaceInput:
    """清動態空間唯讀DTO"""

    owner: ModuleId
    name: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceScanInput:
    """SDK掃空間唯讀DTO"""

    space_id: Optional[str] = None
    force: bool = False


@dataclass(frozen=True, slots=True)
class SpaceResetCursorInput:
    """重置游標DTO；驗SpaceId"""

    space_id: str
    consumer: str

    def __post_init__(self) -> None:
        """入欄位->驗SpaceId->凍結/拋錯"""
        clean_sid = require_pure_str(self.space_id, "SpaceResetCursorInput.space_id", non_empty=True).strip()
        clean_cid = require_pure_str(self.consumer, "SpaceResetCursorInput.consumer", non_empty=True).strip()
        if not clean_sid or not clean_cid:
            raise ValueError("SpaceResetCursorInput space_id and consumer must be non-empty.")
        _ = SpaceId.parse(clean_sid)
        object.__setattr__(self, "space_id", clean_sid)
        object.__setattr__(self, "consumer", clean_cid)


@dataclass(frozen=True, slots=True)
class SpaceAckCursorInput:
    """CAS游標DTO；驗單調世代"""

    space: str
    consumer: str
    from_gen: int
    to_gen: int
    config_hash: str
    merkle_root: str

    def __post_init__(self) -> None:
        """入六欄->驗SpaceId世代->凍結/拋錯"""
        clean_space = require_pure_str(self.space, "SpaceAckCursorInput.space", non_empty=True).strip()
        if not clean_space:
            raise ValueError("SpaceAckCursorInput.space cannot be blank whitespace")
        _ = SpaceId.parse(clean_space)
        clean_consumer = require_pure_str(self.consumer, "SpaceAckCursorInput.consumer", non_empty=True).strip()
        if not clean_consumer:
            raise ValueError("SpaceAckCursorInput.consumer cannot be blank whitespace")
        fg = require_pure_int(self.from_gen, "SpaceAckCursorInput.from_gen", min_val=0)
        tg = require_pure_int(self.to_gen, "SpaceAckCursorInput.to_gen", min_val=0)
        if fg > tg:
            raise ValueError(f"SpaceAckCursorInput.from_gen ({fg}) cannot exceed to_gen ({tg})")
        cfg_h = require_pure_str(self.config_hash, "SpaceAckCursorInput.config_hash")
        merkle = require_pure_str(self.merkle_root, "SpaceAckCursorInput.merkle_root")
        object.__setattr__(self, "space", clean_space)
        object.__setattr__(self, "consumer", clean_consumer)
        object.__setattr__(self, "config_hash", cfg_h)
        object.__setattr__(self, "merkle_root", merkle)


@dataclass(frozen=True, slots=True)
class CompileContractsInput:
    """SDK編譯模組靜態契約唯讀輸入DTO"""

    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class CompileContractsOutput:
    """SDK編譯模組靜態契約唯讀輸出DTO"""

    module_id: str
    version: str
    tier: int
    tasks_index: JsonObject
    config_schema: Optional[JsonObject] = None
    contributes_schema: Optional[JsonObject] = None
    compiled_with: str = "core_subprocess"


@dataclass(frozen=True, slots=True)
class TasksListInput:
    """SDK查詢工作區已註冊任務元資料唯讀輸入DTO"""

    module_id: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceListInput:
    """SDK列空間唯讀DTO"""

    owner: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceStatusInput:
    """SDK空間狀態唯讀DTO"""

    space_id: str


@dataclass(frozen=True, slots=True)
class SpaceFilesInput:
    """SDK空間檔案唯讀DTO"""

    space_id: str
    pattern: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceDiffInput:
    """SDK空間差異唯讀DTO"""

    space_id: str
    consumer: str


@dataclass(frozen=True, slots=True)
class SpaceResolveUriInput:
    """SDK轉URI 唯讀DTO"""

    space_id: str
    rel_path: str


@dataclass(frozen=True, slots=True)
class SpaceMatchSpacesInput:
    """SDK配對空間唯讀DTO"""

    target: str


@dataclass(frozen=True, slots=True)
class DaemonStartInput:
    """daemon start 唯讀DTO"""
    console: Annotated[bool, Option(summary="Run daemon supervisor in foreground console mode", group="mode")] = False
    detach: Annotated[bool, Option(short="d", summary="Spawn detached background daemon", group="mode")] = False
    supervisor: Annotated[
        bool,
        Option(long_name="supervisor", summary="Internal detached background daemon supervisor entry", group="mode"),
    ] = False


@dataclass(frozen=True, slots=True)
class DaemonStopInput:
    """daemon stop 唯讀DTO"""
    force: Annotated[bool, Option(short="f", summary="Force immediate shutdown without draining")] = False


@dataclass(frozen=True, slots=True)
class DaemonReloadInput:
    """daemon reload 唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Optional module IDs to reload")] = ()


@dataclass(frozen=True, slots=True)
class PackageListInput:
    """list選項唯讀DTO"""
    remote: Annotated[bool, Option(summary="Also query remote provider index")] = False


@dataclass(frozen=True, slots=True)
class PackageInstallInput:
    """install規格唯讀DTO"""
    specs: Annotated[tuple[str, ...], Arg(name="spec", summary="Package spec(s) <module[@constraint]>")]
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    force: Annotated[bool, Option(short="f", summary="Force reinstall even if version matches")] = False
    offline: Annotated[bool, Option(summary="Install strictly from local mirror/cache")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageUpdateInput:
    """update選項唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Optional module ID(s) to update")] = ()
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    offline: Annotated[bool, Option(summary="Update strictly from local mirror")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageRestoreInput:
    """restore選項唯讀DTO"""
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    force: Annotated[bool, Option(short="f", summary="Force rematerialization of all modules")] = False
    offline: Annotated[bool, Option(summary="Restore strictly from local mirror")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageRemoveInput:
    """remove選項唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Target module ID(s)")]
    clean: Annotated[bool, Option(summary="Also clear cache:// and storage.local://")] = False
    force: Annotated[bool, Option(short="f", summary="Force removal despite reverse dependencies")] = False


@dataclass(frozen=True, slots=True)
class PackagePurgeInput:
    """purge高危唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Target module ID(s) to permanently purge")]
    force: Annotated[bool, Option(short="f", summary="Force purge despite reverse dependencies")] = False


@dataclass(frozen=True, slots=True)
class PackageRollbackInput:
    """rollback快照唯讀DTO"""
    snapshot_id: Annotated[Optional[str], Arg(name="snapshot-id", summary="Optional snapshot ID (defaults to latest)")] = None


@dataclass(frozen=True, slots=True)
class ConfigModuleOptInput:
    """選配模組查詢唯讀DTO"""
    module: Annotated[Optional[str], Arg(name="module", summary="Optional target module ID")] = None


@dataclass(frozen=True, slots=True)
class ConfigGetInput:
    """config get 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]


@dataclass(frozen=True, slots=True)
class ConfigInspectInput:
    """config inspect 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]


@dataclass(frozen=True, slots=True)
class ConfigSetInput:
    """config set 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]
    value: Annotated[str, Arg(name="value", summary="JSON value or string literal")]
    local: Annotated[bool, Option(summary="Write to machine-local config.local/ layer")] = False


@dataclass(frozen=True, slots=True)
class ConfigUnsetInput:
    """config unset 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]
    local: Annotated[bool, Option(summary="Remove from machine-local config.local/ layer")] = False


@dataclass(frozen=True, slots=True)
class ContributesCheckInput:
    """contributes check 唯讀DTO"""
    strict: Annotated[bool, Option(summary="Treat validation issues as strict errors")] = True


@dataclass(frozen=True, slots=True)
class ContributesInspectInput:
    """contributes inspect 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    provenance: Annotated[bool, Option(summary="Include field-level ProvenanceGraph")] = False


@dataclass(frozen=True, slots=True)
class UriResolveInput:
    """uri resolve 唯讀DTO"""
    uri: Annotated[str, Arg(name="uri", summary="Semantic URI to resolve")]


@dataclass(frozen=True, slots=True)
class UriFromPathInput:
    """uri to-uri 唯讀DTO"""
    path: Annotated[str, Arg(name="path", summary="Physical path to convert to SemanticUri")]


@dataclass(frozen=True, slots=True)
class FileLockPathOptInput:
    """file-lock選配唯讀DTO"""
    path: Annotated[Optional[str], Arg(name="path", summary="Optional target file path or URI")] = None


@dataclass(frozen=True, slots=True)
class FileLockPathReqInput:
    """file-lock必填唯讀DTO"""
    path: Annotated[str, Arg(name="path", summary="Target file path or URI")]


@dataclass(frozen=True, slots=True)
class FsSpacesInput:
    """fs spaces 唯讀DTO"""
    owner: Annotated[Optional[str], Option(summary="Filter spaces by owner module ID")] = None


@dataclass(frozen=True, slots=True)
class FsMatchInput:
    """fs match 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    target: Annotated[str, Arg(name="target", summary="Target physical path or URI")]


@dataclass(frozen=True, slots=True)
class FsLsInput:
    """fs ls 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    pattern: Annotated[Optional[str], Option(summary="Optional glob filter pattern")] = None


@dataclass(frozen=True, slots=True)
class FsHashInput:
    """fs hash 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    rel_path: Annotated[str, Arg(name="rel-path", summary="Relative path inside space")]


@dataclass(frozen=True, slots=True)
class FsSpaceOptInput:
    """fs status 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None


@dataclass(frozen=True, slots=True)
class FsDiffInput:
    """fs diff 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    consumer: Annotated[str, Option(summary="Consumer cursor identifier")] = "cli"


@dataclass(frozen=True, slots=True)
class FsScanInput:
    """fs scan 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None
    force: Annotated[bool, Option(short="f", summary="Force full content re-hash")] = False


@dataclass(frozen=True, slots=True)
class FsCleanInput:
    """fs clean 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None
    consumer: Annotated[Optional[str], Option(summary="Optional consumer cursor to clear")] = None


@dataclass(frozen=True, slots=True)
class EnvCheckInput:
    """env check 唯讀DTO"""
    module: Annotated[Optional[str], Arg(name="module", summary="Optional module ID to check")] = None
    deep: Annotated[bool, Option(summary="Run subprocess deep import probe")] = False


@dataclass(frozen=True, slots=True)
class EnvRepairInput:
    """env repair 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target Tier 1 module ID to repair")]
    offline: Annotated[bool, Option(summary="Repair using cached wheels only")] = False


@dataclass(frozen=True, slots=True)
class EnvGcInput:
    """env gc 唯讀DTO"""
    all_inactive: Annotated[bool, Option(long_name="all", summary="Purge all inactive environments ignoring grace window")] = False


@dataclass(frozen=True, slots=True)
class WatcherTriggerInput:
    """髒路徑觸發唯讀DTO"""
    changed_paths: tuple[str, ...] = ()
    startup_catchup: bool = False


@dataclass(frozen=True, slots=True)
class ConfigChangedTriggerInput:
    """組態變更觸發唯讀DTO"""
    changed_paths: tuple[str, ...] = ()


def _parse_package_spec_str(raw: str, provider: Optional[str]) -> PackageRequest:
    """入規格->析版本build->回Request/拋錯"""
    clean = require_pure_str(raw, "package spec", non_empty=True).strip()
    is_build = False
    if "@" in clean:
        mod_part, ver_part = clean.split("@", 1)
        mid = ModuleId(mod_part.strip())
        v_clean = ver_part.strip()
        if not v_clean:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Missing version constraint after '@' in package spec: {raw!r}",
            )
        v_low = v_clean.lower()
        if v_low == "build":
            is_build = True
            ver_spec: Optional[str] = None
        else:
            if v_low.endswith(".build"):
                is_build = True
            ver_spec = f"=={v_clean}" if v_clean[0].isdigit() else v_clean
    else:
        mid = ModuleId(clean)
        ver_spec = None
    return PackageRequest(module_id=mid, version_spec=ver_spec, is_build=is_build, provider_override=provider)


def _normalize_cli_provider_override(
    kernel: SystemKernelPort,
    raw_provider: Optional[str],
    caller_cwd: HostPath,
) -> Optional[str]:
    """入k,來源->驗無symlink->回str/拋錯"""
    if raw_provider is None:
        return None
    clean = require_pure_str(raw_provider, "provider").strip()
    if not clean or "://" in clean:
        return clean if clean else None
    raw_abs = _build_validated_raw_cli_local_path(clean, caller_cwd)
    assert_no_symlink_raw_path(raw_abs)
    resolved_hp = HostPath(raw_abs)
    cand = Path(clean)
    if cand.is_absolute() or caller_cwd == kernel.host_dir:
        return clean
    try:
        rel_inside = resolved_hp.path.relative_to(kernel.host_dir.path).as_posix()
        return f"./{rel_inside}" if rel_inside != "." else "./"
    except ValueError:
        return str(resolved_hp)


def _build_validated_raw_cli_local_path(raw: str, caller_cwd: HostPath) -> str:
    """入路徑,cwd->拒半限定冒號->回str/拋錯"""
    clean = require_pure_str(raw, "path", non_empty=True).strip()
    cand = Path(clean)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Half-qualified drive or root-relative path is forbidden: {raw!r}")
    segs_to_check = cand.parts[1:] if cand.is_absolute() else cand.parts
    if any(":" in seg or "\x00" in seg for seg in segs_to_check):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Illegal stream or control syntax in path: {raw!r}")
    return str(cand) if cand.is_absolute() else os.path.join(str(caller_cwd), clean)


def _resolve_cli_path_or_uri(kernel: SystemKernelPort, raw: str, caller_cwd: HostPath) -> HostPath:
    """入k,路徑URI->驗無symlink->回HostPath/拋錯"""
    clean = require_pure_str(raw, "path", non_empty=True).strip()
    if "://" in clean:
        uri = SemanticUri.parse(clean)
        caller_mod = resolve_active_caller_module()
        if uri.uses_module_placeholder and caller_mod is not None and not is_active_cross_workspace_call():
            uri = uri.bind_module(caller_mod)
        return kernel.mount_table.resolve_physical(uri)
    raw_abs = _build_validated_raw_cli_local_path(clean, caller_cwd)
    assert_no_symlink_raw_path(raw_abs)
    return HostPath(raw_abs)


def _decorator_is_on_migrate(dec: ast.expr) -> bool:
    """入AST節點->判on_migrate->回bool"""
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id == "on_migrate"
    if isinstance(target, ast.Attribute):
        return target.attr == "on_migrate"
    return False


def _module_declares_on_migrate(kernel: SystemKernelPort, module_id: ModuleId) -> bool:
    """入k,ModuleId->查索引掃AST->回bool"""
    target_tid = TaskId(f"{module_id.value}.yscb_on_migrate")
    yscb_root = kernel.yscb_root
    mod_dir = try_resolve_contained_subpath(yscb_root, ".modules", module_id.value)
    if mod_dir is None or not os.path.isdir(str(mod_dir)) or is_symlink_or_reparse(str(mod_dir)):
        return any(s.task_id == target_tid for s in kernel.list_route_specs())

    idx_hp = try_resolve_contained_subpath(mod_dir, "tasks.index.json")
    if idx_hp is not None and not is_symlink_or_reparse(str(idx_hp)):
        try:
            raw = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw = None
        if raw is not None:
            try:
                doc = strict_parse_json_object(raw.decode("utf-8"))
                tasks = doc.get("tasks")
                if doc.get("schema_version") == 2 and isinstance(tasks, list):
                    target_tid_str = target_tid.value
                    return any(isinstance(t, Mapping) and t.get("task_id") == target_tid_str for t in tasks)
            except (UnicodeDecodeError, ValueError, YscbError):
                pass

    entry_rel = "module_entry.py"
    mf_hp = try_resolve_contained_subpath(mod_dir, "manifest.json")
    if mf_hp is not None and not is_symlink_or_reparse(str(mf_hp)):
        try:
            raw_mf = read_nofollow_regular_bytes(str(mf_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw_mf = None
        if raw_mf is not None:
            try:
                mf_doc = strict_parse_json_object(raw_mf.decode("utf-8"))
                mf = parse_manifest_dict(mf_doc)
                entry_rel = mf.entry
            except (UnicodeDecodeError, ValueError, YscbError):
                entry_rel = "module_entry.py"

    cand_files: list[Path] = []
    seen_py_paths: set[str] = set()
    entry_parts = tuple(p for p in entry_rel.replace("\\", "/").split("/") if p)
    entry_hp = try_resolve_contained_subpath(mod_dir, *entry_parts) if entry_parts else None
    if entry_hp is not None and not is_symlink_or_reparse(str(entry_hp)):
        cand_files.append(entry_hp.path)
        seen_py_paths.add(entry_hp.comparison_key)

    dir_stack: list[Path] = [mod_dir.path]
    while dir_stack:
        cur_d = dir_stack.pop()
        if is_symlink_or_reparse(str(cur_d)):
            continue
        try:
            with os.scandir(str(cur_d)) as it_d:
                entries = sorted(it_d, key=lambda e: e.name)
        except OSError:
            continue
        for ent in entries:
            if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                if ent.is_dir(follow_symlinks=False):
                    dir_stack.append(Path(ent.path))
                elif ent.is_file(follow_symlinks=False) and ent.name.endswith(".py"):
                    ent_hp = HostPath(ent.path)
                    if ent_hp.comparison_key not in seen_py_paths:
                        seen_py_paths.add(ent_hp.comparison_key)
                        cand_files.append(ent_hp.path)
            except (OSError, ValueError):
                continue

    for py_p in cand_files:
        if is_symlink_or_reparse(str(py_p)):
            continue
        try:
            raw_py = read_nofollow_regular_bytes(str(py_p), max_bytes=4 * MAX_JSON_FILE_BYTES)
        except OSError:
            continue
        if raw_py is None:
            continue
        try:
            tree = ast.parse(raw_py.decode("utf-8"), filename=str(py_p))
        except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(_decorator_is_on_migrate(d) for d in node.decorator_list):
                    return True
    return False


def _capture_core_install_fingerprint(kernel: SystemKernelPort) -> str:
    """入k->雜湊core版本清單->回SHA256"""
    h = hashlib.sha256()
    try:
        kernel.config_store.reload()
        host_cfg = kernel.config_store.load_host_config()
        core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
        if core_rec is not None:
            h.update(f"{core_rec.version}:{core_rec.installed_at}|".encode("utf-8"))
    except (OSError, ValueError, YscbError):
        h.update(b"no-cfg|")

    core_dir = try_resolve_contained_subpath(kernel.yscb_root, ".modules", CORE_MODULE_ID.value)
    if core_dir is not None and os.path.isdir(str(core_dir)) and not is_symlink_or_reparse(str(core_dir)):
        mf_hp = try_resolve_contained_subpath(core_dir, "manifest.json")
        if mf_hp is not None and not is_symlink_or_reparse(str(mf_hp)):
            try:
                raw_mf = read_nofollow_regular_bytes(str(mf_hp), max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                raw_mf = None
            if raw_mf is not None:
                try:
                    mf_norm = dict(strict_parse_json_object(raw_mf.decode("utf-8")))
                    if mf_norm.get("schema_version") == 2:
                        mf_norm.pop("schema_version", None)
                    if mf_norm.get("dependencies") == {}:
                        mf_norm.pop("dependencies", None)
                    mf_canon = json.dumps(mf_norm, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    h.update(hashlib.sha256(mf_canon).digest())
                except (UnicodeDecodeError, ValueError):
                    h.update(hashlib.sha256(raw_mf).digest())
    return h.hexdigest()


def _quiesce_online_daemon(kernel: SystemKernelPort) -> tuple[bool, Optional[int]]:
    """入k->發QUIESCE排空->回元組/拋錯"""
    ep = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
    if ep is None:
        return (False, None)
    payload = DataclassCodec.encode_object(DaemonQuiesceControl(lease_sec=300.0, drain_timeout_sec=5.0))
    reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_QUIESCE, payload, timeout_ms=8000)
    if reply is not None and reply.get("ok") is True:
        raw_ep = reply.get("epoch")
        ep_int = raw_ep if isinstance(raw_ep, int) and not isinstance(raw_ep, bool) else None
        return (True, ep_int)

    time.sleep(0.05)
    ep_after = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
    if ep_after is None or not is_process_alive(ep_after.pid):
        return (False, None)
    reason = str(reply.get("error") or reply.get("message") or "drain timeout") if isinstance(reply, Mapping) else "control timeout"
    raise YscbError(
        ErrorCode.DAEMON_UNAVAILABLE,
        f"Online workspace daemon (pid={ep_after.pid}) failed to enter quiesced state ({reason}); aborting package mutation.",
    )


def _resume_or_shutdown_online_daemon(
    kernel: SystemKernelPort,
    quiesced: bool,
    quiesce_epoch: Optional[int],
    *,
    core_mutated: bool,
) -> None:
    """入k,靜默態->發STOP/RESUME->回None"""
    if probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root) is None:
        return
    if core_mutated:
        stop_payload = DataclassCodec.encode_object(DaemonStopControl(force=False))
        reply_stop = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STOP, stop_payload, timeout_ms=15000)
        if reply_stop is None or reply_stop.get("ok") is not True:
            if probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root) is not None:
                kernel.schedule_post_close_daemon_sync(
                    quiesced=quiesced,
                    quiesce_epoch=quiesce_epoch,
                    core_restart=True,
                )
        return
    if quiesced:
        res_payload = DataclassCodec.encode_object(DaemonResumeControl(expected_epoch=quiesce_epoch))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RESUME, res_payload, timeout_ms=5000)
        if reply is None or reply.get("state") == "quiesced":
            kernel.schedule_post_close_daemon_sync(quiesced=True, quiesce_epoch=quiesce_epoch)
        elif reply.get("reloaded") is False and not reply.get("restart_required"):
            reload_payload = DataclassCodec.encode_object(DaemonReloadControl(modules=()))
            rel_rep = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, reload_payload, timeout_ms=5000)
            if rel_rep is None or rel_rep.get("deferred") is True:
                kernel.schedule_post_close_daemon_sync(quiesced=False, quiesce_epoch=None)
    else:
        reload_payload = DataclassCodec.encode_object(DaemonReloadControl(modules=()))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, reload_payload, timeout_ms=5000)
        if reply is None or reply.get("deferred") is True:
            kernel.schedule_post_close_daemon_sync(quiesced=False, quiesce_epoch=None)


def _run_space_scan_batches(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    *,
    space_id: Optional[str],
    force: bool,
) -> tuple[SpaceDiffBatch, ...]:
    """入k,ctx,參數->驗權掃描發事件->回元組"""
    caller_mod = resolve_active_caller_module()
    restricted_caller = caller_mod is not None and caller_mod != CORE_MODULE_ID
    changed_spaces: list[str] = []
    batches: list[SpaceDiffBatch] = []
    if space_id is not None:
        if restricted_caller:
            parsed_sid = SpaceId.parse(space_id)
            if parsed_sid.owner not in (caller_mod.value, "project") or parsed_sid.name in ("gitignore", "readonly"):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is not permitted to scan foreign or reserved space '{parsed_sid}'.",
                )
            _ = _require_visible_space_spec(kernel, parsed_sid)
        raw_batch = kernel.space_scanner.scan(space_id, force=force, cancel_token=ctx.cancel_token)
        batch = _filter_caller_diff_batch(kernel, raw_batch)
        batches.append(batch)
        if batch.has_changes:
            changed_spaces.append(str(batch.space_id))
    else:
        all_specs = kernel.space_registry.list_spaces()
        for s_spec in all_specs:
            if s_spec.space_id.name in ("gitignore", "readonly"):
                continue
            if restricted_caller and (
                s_spec.space_id.owner not in (caller_mod.value, "project")
                or not _is_space_spec_visible_to_caller(s_spec, all_specs=all_specs, kernel=kernel)
            ):
                continue
            raw_b = kernel.space_scanner.scan(s_spec.space_id, force=force, cancel_token=ctx.cancel_token)
            b = _filter_caller_diff_batch(kernel, raw_b)
            batches.append(b)
            if b.has_changes:
                changed_spaces.append(str(b.space_id))
    if changed_spaces:
        ctx.emit(SPACE_UPDATED_EVENT, SpaceUpdatedEventPayload(spaces=tuple(changed_spaces)))
    return tuple(batches)


def _verify_control_plane_mutation_access(action: str) -> None:
    """入動作->攔跨倉或非core->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action}.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{caller_mod}' is not permitted to {action}.",
        )


def _reject_cross_workspace_mutation(action: str) -> None:
    """入動作->攔跨倉呼叫->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action}.",
        )


def _is_path_inside_module_owned_storage(kernel: SystemKernelPort, hp: HostPath, mod_id: ModuleId) -> bool:
    """入k,路徑,模組->判自有空間->回bool"""
    for sub in ("storage", "storage.local", ".cache"):
        own_root = try_resolve_contained_subpath(kernel.yscb_root, sub, mod_id.value)
        if own_root is not None and own_root.path in hp.path.parents:
            return True
    return False


def _verify_file_lock_target_access(kernel: SystemKernelPort, hp: HostPath, *, action: str) -> None:
    """入k,路徑,動作->驗掛載隔離->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    hide_phys = cross_ws
    uri = kernel.mount_table.to_uri(hp)
    if uri is None:
        shown_unmapped = "<unmapped-target>" if hide_phys else str(hp)
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cannot {action} '{shown_unmapped}': path is outside workspace managed mounts.",
        )
    shown_target = str(uri) if hide_phys else str(hp)
    if caller_mod != CORE_MODULE_ID:
        if action != "inspect" and cross_ws:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cross-workspace caller is not permitted to {action} '{shown_target}'.",
            )
        strict_kernel_schemes = _KERNEL_ONLY_LOCK_SCHEMES - {"yscb"}
        if uri.scheme in strict_kernel_schemes:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cannot {action} '{shown_target}': scheme '{uri.scheme}://' is reserved for kernel control plane.",
            )
        if caller_mod is None or cross_ws:
            if cross_ws:
                if (
                    uri.scheme in {"config", "config.local", "yscb", "yscb.host", "storage", "storage.local", "cache"}
                    or kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=False)
                ):
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Cross-workspace caller is not permitted to {action} '{shown_target}'.",
                    )
            elif kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=True):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Cannot {action} '{shown_target}': path belongs to reserved workspace control plane.",
                )
        else:
            if action != "inspect" and not _is_path_inside_module_owned_storage(kernel, hp, caller_mod):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is only permitted to {action} files inside its own storage/cache spaces.",
                )
            first_seg = uri.rel_path.split("/", 1)[0] if uri.rel_path else ""
            if (
                uri.scheme in {"config", "config.local", "yscb", "yscb.host"}
                or (uri.scheme in {"storage", "storage.local", "cache"} and first_seg != caller_mod.value)
                or kernel.is_reserved_control_plane_path(hp, owner=caller_mod.value)
            ):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is not permitted to {action} '{shown_target}'.",
                )


def _execute_package_transaction(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    operation_fn: Callable[[], DeploymentReport],
    *,
    removing_modules: Sequence[ModuleId] = (),
    pre_removing_resolver: Optional[Callable[[], Sequence[ModuleId]]] = None,
    force_remove: bool = False,
    force_core_mutated: bool = False,
) -> DeploymentReport:
    """入k,ctx,閉包->持交易鎖編排->回Report"""
    with kernel.installer_transaction_lock(ctx.cancel_token):
        return _execute_package_transaction_locked(
            kernel,
            ctx,
            operation_fn,
            removing_modules=removing_modules,
            pre_removing_resolver=pre_removing_resolver,
            force_remove=force_remove,
            force_core_mutated=force_core_mutated,
        )


def _execute_package_transaction_locked(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    operation_fn: Callable[[], DeploymentReport],
    *,
    removing_modules: Sequence[ModuleId] = (),
    pre_removing_resolver: Optional[Callable[[], Sequence[ModuleId]]] = None,
    force_remove: bool = False,
    force_core_mutated: bool = False,
) -> DeploymentReport:
    # Why: 持交易鎖先令線上 Daemon 靜默排空並於 finally 喚醒，防物化撕裂。
    """入持鎖k,閉包->靜默部署或回滾->回Report"""
    quiesced, q_epoch = _quiesce_online_daemon(kernel)
    before_core_fp = _capture_core_install_fingerprint(kernel)
    core_mutated = False
    try:
        validated_removing: tuple[ModuleId, ...] = ()
        if removing_modules:
            validated_removing = kernel.package_engine.validate_remove_targets(removing_modules, force=force_remove)
        elif pre_removing_resolver is not None:
            resolved_pre = pre_removing_resolver()
            validated_removing = tuple(dict.fromkeys(m for m in resolved_pre if m != CORE_MODULE_ID))
        if validated_removing:
            ctx.emit_imm(
                MODULE_REMOVING_EVENT,
                ModuleLifecycleEventPayload(modules=tuple(m.value for m in validated_removing)),
                strict=False,
            )
            kernel.evict_local_modules_before_remove(validated_removing)

        with kernel.package_engine.migration_rollback_scope() as rollback_tx:
            for rm_target in validated_removing:
                rollback_tx.snapshot_module_storage_local(rm_target)
            try:
                report = operation_fn()
            except BaseException:
                if validated_removing:
                    kernel.reload_workspace_metadata()
                raise

            cur_mig_label = "post-deploy sync"
            try:
                after_core_fp = _capture_core_install_fingerprint(kernel)
                core_mutated = (
                    force_core_mutated
                    or (before_core_fp != after_core_fp)
                    or any(t.module_id == CORE_MODULE_ID for t in report.transitions)
                )

                kernel.ensure_installed_tasks_indices(tuple(report.installed.keys()))
                kernel.reload_workspace_metadata()
                kernel.rebuild_tasks_index_cache()

                active_ctree = resolve_active_call_tree_id()
                for trans in report.transitions:
                    if not trans.is_upgrade or trans.old_version is None or trans.new_version is None:
                        continue
                    cur_mig_label = f"'{trans.module_id}' ({trans.old_version} -> {trans.new_version})"
                    if not _module_declares_on_migrate(kernel, trans.module_id):
                        continue
                    rollback_tx.snapshot_module_storage_local(trans.module_id)
                    kernel.invoke_internal_migration(
                        trans.module_id,
                        MigrationRequest(old_version=trans.old_version, new_version=trans.new_version),
                        active_ctree,
                        cancel_token=ctx.cancel_token,
                    )
            except BaseException as mig_exc:
                try:
                    rollback_tx.restore()
                finally:
                    rb_core_fp = _capture_core_install_fingerprint(kernel)
                    core_mutated = before_core_fp != rb_core_fp
                    kernel.ensure_installed_tasks_indices(tuple(kernel.discover_installed_manifests().keys()))
                    kernel.reload_workspace_metadata()
                    kernel.rebuild_tasks_index_cache()
                    _ = kernel.sync_gitignore_and_readonly()
                if isinstance(mig_exc, YscbError) or not isinstance(mig_exc, Exception):
                    raise
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Migration failed for {cur_mig_label}; rolled back transaction state: {mig_exc}",
                ) from mig_exc

        for rm_mod in dict.fromkeys((*validated_removing, *report.removed)):
            _ = kernel.clear_dynamic_spaces(rm_mod, sync=False)
        _ = kernel.sync_gitignore_and_readonly()
        active_specs = kernel.collect_active_env_specs()
        _ = kernel.env_gc.collect(active_specs, force_all=False)

        extra_removed = tuple(str(m) for m in report.removed if m not in validated_removing and m != CORE_MODULE_ID)
        if extra_removed:
            ctx.emit(MODULE_REMOVING_EVENT, ModuleLifecycleEventPayload(modules=extra_removed))
        touched = tuple(str(m) for m in report.installed.keys())
        if touched:
            ctx.emit(MODULE_INSTALLED_EVENT, ModuleLifecycleEventPayload(modules=touched))
        ctx.emit(WORKSPACE_RELOADED_EVENT, Empty())
        return report
    finally:
        _resume_or_shutdown_online_daemon(
            kernel,
            quiesced,
            q_epoch,
            core_mutated=core_mutated,
        )


class DaemonTaskGroup(TaskGroup):
    """Daemon啟停重載無狀態群組"""

    @task(
        cli=("daemon", "status"),
        name="core.daemon.status",
        summary="Query live workspace daemon status without extending Idle TTL",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def daemon_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->查STATUS遮敏->回View/拋錯"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STATUS, {}, timeout_ms=2000)
        if reply is None:
            return SystemResultView("Daemon is offline.", {"online": False})
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_STATUS rejected")
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Daemon status query failed: {err_msg}")
        caller_mod = resolve_active_caller_module()
        if is_active_cross_workspace_call() or (caller_mod is not None and caller_mod != CORE_MODULE_ID):
            hidden_keys = (
                "pid",
                "port",
                "boot_id",
                "active_tier1_workers",
                "profiler_summary",
                "endpoint",
                "pipe_name",
                "socket_path",
            )
            redacted_status: MutableJsonObject = {
                k: ([] if k == "recent_background_errors" else v)
                for k, v in reply.items()
                if k not in hidden_keys
            }
            inner_status = redacted_status.get("status")
            if isinstance(inner_status, Mapping):
                redacted_inner: MutableJsonObject = {
                    k: ([] if k == "recent_background_errors" else v)
                    for k, v in inner_status.items()
                    if k not in hidden_keys
                }
                redacted_status["status"] = redacted_inner
            return SystemResultView("Daemon is online.", {"online": True, "status": redacted_status})
        return SystemResultView("Daemon is online.", {"online": True, "status": reply})

    @task(
        cli=("daemon", "start"),
        name="core.daemon.start",
        summary="Start the per-workspace warm daemon supervisor",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_start(self, req: DaemonStartInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權啟Daemon->回View"""
        _verify_control_plane_mutation_access("start workspace daemon")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        eff_detach = req.detach or (not req.console and not req.supervisor)
        info = kernel.spawn_or_run_daemon(console=req.console, detach=eff_detach, supervisor=req.supervisor)
        if (
            info.get("mode") == "background"
            and info.get("online") is not True
            and info.get("already_running") is not True
            and info.get("sandbox_restricted") is not True
        ):
            return SystemResultView("Daemon failed to start within startup window.", info, code=1)
        return SystemResultView("Daemon start processed.", info)

    @task(
        cli=("daemon", "stop"),
        name="core.daemon.stop",
        summary="Stop the active workspace daemon and report teardown diagnostics",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_stop(self, req: DaemonStopInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->發STOP輪詢->回View/拋錯"""
        _verify_control_plane_mutation_access("stop workspace daemon")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        ep_before = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
        payload = DataclassCodec.encode_object(DaemonStopControl(force=req.force))
        stop_timeout_ms = 5000 if req.force else 15000
        reply = query_daemon_control(
            kernel.cache_dir,
            kernel.yscb_root,
            FrameKind.CONTROL_STOP,
            payload,
            timeout_ms=stop_timeout_ms,
        )
        if reply is None:
            if ep_before is not None:
                wait_dl = time.monotonic() + 0.25
                while time.monotonic() < wait_dl:
                    ep_chk = read_daemon_endpoint_file(kernel.cache_dir, kernel.yscb_root)
                    if ep_chk is None or ep_chk.boot_id != ep_before.boot_id or not is_process_alive(ep_chk.pid):
                        break
                    time.sleep(0.02)
            ep_after = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
            ep_file = read_daemon_endpoint_file(kernel.cache_dir, kernel.yscb_root) if ep_before is not None else None
            still_draining = ep_after is not None or (
                ep_before is not None
                and ep_file is not None
                and ep_file.boot_id == ep_before.boot_id
                and is_process_alive(ep_file.pid)
            )
            if still_draining:
                live_pid = (
                    ep_after.pid
                    if ep_after is not None
                    else (ep_file.pid if ep_file is not None else (ep_before.pid if ep_before is not None else 0))
                )
                raise YscbError(
                    ErrorCode.DAEMON_UNAVAILABLE,
                    f"Workspace daemon (pid={live_pid}) did not finish stopping within {stop_timeout_ms}ms; retry with --force.",
                )
            if ep_before is not None:
                return SystemResultView(
                    "Daemon stop acknowledged.",
                    {"stopped": True, "reply": {"ok": True, "teardown_diagnostics": []}},
                )
            return SystemResultView("Daemon was already stopped.", {"stopped": False})
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_STOP rejected")
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Daemon stop failed: {err_msg}")
        return SystemResultView("Daemon stop acknowledged.", {"stopped": True, "reply": reply})

    @task(
        cli=("daemon", "reload"),
        name="core.daemon.reload",
        summary="Trigger warm reload of installed modules or safe stop on core change",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_reload(self, req: DaemonReloadInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->發RELOAD->回View/拋錯"""
        _verify_control_plane_mutation_access("reload workspace daemon")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        payload = DataclassCodec.encode_object(DaemonReloadControl(modules=mods))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, payload, timeout_ms=5000)
        if reply is None:
            return SystemResultView(
                "Daemon is offline; nothing to reload.",
                {"reloaded": False, "deferred": False, "restart_required": False},
            )
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_RELOAD rejected")
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Daemon reload failed: {err_msg}")
        reloaded = reply.get("reloaded") is True
        deferred = reply.get("deferred") is True
        restart_required = reply.get("restart_required") is True
        if restart_required:
            summary = "Daemon stopping for core restart (next call will auto-spawn)."
        elif deferred:
            summary = "Daemon reload deferred."
        else:
            summary = "Daemon reload completed."
        return SystemResultView(
            summary,
            {"reloaded": reloaded, "deferred": deferred, "restart_required": restart_required, "reply": reply},
        )


class PackageTaskGroup(TaskGroup):
    """套件交易安裝清除回滾無狀態群組"""

    @task(
        cli="list",
        name="list",
        summary="List installed workspace modules, versions, tiers, and environment status",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_modules(self, req: PackageListInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列模組（跨倉遮本機源）->回View"""
        cross_ws = is_active_cross_workspace_call()
        if cross_ws and req.remote:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to trigger remote provider probes via 'core.list'.",
            )
        mask_local_prov = cross_ws
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        host_cfg = kernel.config_store.load_host_config()
        manifests = kernel.discover_installed_manifests()
        group_specs = ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        rows: list[JsonValue] = []
        prov_url = host_cfg.default_provider.strip() or CLI_DEFAULT_PROVIDER_URL
        prov_client = ProviderClient(yscb_root=kernel.yscb_root, default_provider=prov_url, host_dir=kernel.host_dir) if req.remote else None
        core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
        effective_core: Optional[SemVer4] = (
            core_rec.version if (core_rec is not None and not core_rec.version.is_build) else None
        )

        for mod_id in sorted(host_cfg.installed_modules.keys(), key=lambda m: (0 if m == CORE_MODULE_ID else 1, m.value)):
            rec = host_cfg.installed_modules[mod_id]
            mf = manifests.get(mod_id)
            tier = (1 if mf.is_tier1 else 0) if mf is not None else 0
            venv_ready: Optional[bool] = None
            mod_env_spec = group_specs.get(mod_id)
            if mod_env_spec is not None:
                venv_ready = kernel.env_probe.check_quick(mod_env_spec).quick_ok
            shown_prov: Optional[str] = rec.provider
            if mask_local_prov and shown_prov and not shown_prov.strip().lower().startswith(("http://", "https://")):
                shown_prov = None
            entry_doc: MutableJsonObject = {
                "module_id": mod_id.value,
                "version": str(rec.version),
                "tier": tier,
                "venv_ready": venv_ready,
                "provider": shown_prov,
            }
            if prov_client is not None:
                try:
                    r_idx = prov_client.fetch_index(mod_id, provider=rec.provider or None)
                    seen_rem: set[SemVer4] = set()
                    filtered_rem: list[SemVer4] = []
                    for rv in r_idx.versions:
                        if rv.is_build or rv in seen_rem:
                            continue
                        rel_r = r_idx.releases.get(str(rv))
                        if rel_r is not None and rel_r.yanked:
                            continue
                        seen_rem.add(rv)
                        filtered_rem.append(rv)
                    filtered_rem.sort(reverse=True)
                    entry_doc["remote_versions"] = [str(v) for v in filtered_rem]
                    if not rec.version.is_build:
                        cand = UpdateChecker.evaluate_module_candidate(
                            mod_id,
                            rec.version,
                            r_idx,
                            effective_core_version=(None if mod_id == CORE_MODULE_ID else effective_core),
                        )
                        if cand is not None:
                            if mod_id == CORE_MODULE_ID and (
                                effective_core is None or cand.latest_version > effective_core
                            ):
                                effective_core = cand.latest_version
                            entry_doc["update_candidate"] = str(cand.latest_version)
                            entry_doc["update_urgency"] = cand.max_urgency.value
                        higher_majors: list[SemVer4] = []
                        for rv in r_idx.versions:
                            if rv.is_build or rv.major <= rec.version.major:
                                continue
                            rel_m = r_idx.releases.get(str(rv))
                            if rel_m is not None and (rel_m.status != "active" or rel_m.yanked):
                                continue
                            if rv not in higher_majors:
                                higher_majors.append(rv)
                        for rel_m in r_idx.releases.values():
                            rv = rel_m.version
                            if (
                                not rv.is_build
                                and rv.major > rec.version.major
                                and rel_m.status == "active"
                                and not rel_m.yanked
                                and rv not in higher_majors
                            ):
                                higher_majors.append(rv)
                        if higher_majors:
                            entry_doc["major_available"] = str(max(higher_majors))
                except (OSError, ValueError, YscbError):
                    entry_doc["remote_versions"] = []
            rows.append(entry_doc)
        return SystemResultView(f"Installed modules ({len(rows)}):", {"modules": rows})

    @task(
        cli="status",
        name="status",
        summary="Inspect overall workspace, daemon, module, and virtual environment health",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def workspace_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->彙整工作區健康脫敏->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        host_cfg = kernel.config_store.load_host_config()
        ep = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
        envs = kernel.env_pool.list_envs()
        spaces = kernel.space_registry.list_spaces()
        cross_ws = is_active_cross_workspace_call()
        expose_physical = not cross_ws
        try:
            recent_snaps = kernel.snapshot_vault.list_snapshots()[:3]
        except (OSError, ValueError, YscbError):
            recent_snaps = ()
        snapshots_out: list[JsonValue] = [
            {
                "snapshot_id": s.snapshot_id,
                "created_at_utc": s.created_at_utc,
                "tag": s.tag,
            }
            for s in recent_snaps
        ]
        drift_out: list[JsonValue] = list(kernel.config_store.detect_installed_module_drift())
        return SystemResultView(
            "Workspace status:",
            {
                "host_dir": str(kernel.host_dir) if expose_physical else None,
                "yscb_root": str(kernel.yscb_root) if expose_physical else None,
                "daemon_online": ep is not None,
                "installed_module_count": len(host_cfg.installed_modules),
                "registered_space_count": len(spaces),
                "venv_count": len(envs),
                "snapshots": snapshots_out,
                "module_drift": drift_out,
            },
        )

    @task(
        cli="reload",
        name="reload",
        summary="Rematerialize installed modules from local mirror and synchronize workspace state",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def reload_workspace(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖自鏡像重物化->回View"""
        _verify_control_plane_mutation_access("reload workspace modules")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.reload_from_mirror(offline=True),
        )
        return SystemResultView("Workspace reloaded from mirror.", DataclassCodec.encode_object(report))

    @task(
        cli="install",
        name="install",
        summary="Install or upgrade module(s) transactionally with dependency solving and migration",
        usage_pros=("交易式安裝模組並自動建置獨立 Tier 1 虛擬環境與靜態索引",),
        usage_cons=("需通過兩段式授權或人類終端互動確認",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def install_packages(self, req: PackageInstallInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖交易安裝遷移->回View"""
        _verify_control_plane_mutation_access("install packages")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        norm_prov = _normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd)
        pkg_reqs = tuple(_parse_package_spec_str(s, norm_prov) for s in req.specs)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.install(
                pkg_reqs,
                force=req.force,
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
        )
        return SystemResultView("Package installation completed.", DataclassCodec.encode_object(report))

    @task(
        cli="update",
        name="update",
        summary="Upgrade installed module(s) within major version bounds with core-first ordering",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def update_packages(self, req: PackageUpdateInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖同主版升級->回View"""
        _verify_control_plane_mutation_access("update packages")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        target_mods = tuple(ModuleId(m) for m in req.modules)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.update(
                target_mods,
                provider=_normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd),
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
        )
        return SystemResultView("Package update completed.", DataclassCodec.encode_object(report))

    @task(
        cli="restore",
        name="restore",
        summary="Restore all modules declared in yscb.config.json including pruned same-triplet fallback",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def restore_packages(self, req: PackageRestoreInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->推算多餘並還原->回View"""
        _verify_control_plane_mutation_access("restore packages")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)

        def _resolve_restore_pruned() -> Sequence[ModuleId]:
            try:
                kernel.config_store.reload()
                desired_restore = set(kernel.config_store.load_host_config().installed_modules.keys())
            except YscbError:
                raise
            except (OSError, ValueError) as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Cannot load host configuration before restore: {safe_exception_summary(exc)}",
                ) from exc
            cur_disk_mods = set(discover_installed_manifests_map(kernel.yscb_root).keys())
            return tuple(sorted(cur_disk_mods - desired_restore - {CORE_MODULE_ID}, key=lambda m: m.value))

        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.restore(
                provider=_normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd),
                force=req.force,
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
            pre_removing_resolver=_resolve_restore_pruned,
            force_core_mutated=req.force,
        )
        return SystemResultView("Workspace modules restored.", DataclassCodec.encode_object(report))

    @task(
        cli="remove",
        name="remove",
        aliases=("rm",),
        summary="Uninstall module(s) while preserving config and storage",
        usage_pros=("移除不再使用之擴充模組",),
        usage_cons=("若欲連同設定與資料永久清除，請改由人類終端執行 critical 指令 yscb purge",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def remove_packages(self, req: PackageRemoveInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖卸載留資料->回View"""
        _verify_control_plane_mutation_access("remove packages")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        p_level = PurgeLevel.CLEAN if req.clean else PurgeLevel.NONE
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.remove(mods, purge_level=p_level, force=req.force),
            removing_modules=mods,
            force_remove=req.force,
        )
        return SystemResultView("Module removal completed.", DataclassCodec.encode_object(report))

    @task(
        cli="purge",
        name="purge",
        summary="Uninstall module(s) and permanently erase all five config/cache/storage data spaces",
        usage_pros=("徹底清除廢棄模組及其全部本地與共享資料空間",),
        usage_cons=("屬不可逆高危操作，僅允許人類互動終端親自輸入確認詞執行",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CRITICAL,
    )
    def purge_packages(self, req: PackagePurgeInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖卸載清5空間->回View"""
        _verify_control_plane_mutation_access("purge packages")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.remove(mods, purge_level=PurgeLevel.PURGE, force=req.force),
            removing_modules=mods,
            force_remove=req.force,
        )
        return SystemResultView("Module purge completed.", DataclassCodec.encode_object(report))

    @task(
        cli="rollback",
        name="rollback",
        summary="Restore SnapshotVault configuration and rematerialize modules from local mirror",
        usage_pros=("於升級異常時離線秒級還原工作區組態與模組版本",),
        usage_cons=("屬全域狀態回溯高危指令，僅限人類互動終端確認執行",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CRITICAL,
    )
    def rollback_workspace(self, req: PackageRollbackInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->比對快照交易還原->回View"""
        _verify_control_plane_mutation_access("rollback workspace")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)

        def _resolve_rollback_removed() -> Sequence[ModuleId]:
            try:
                snaps = kernel.snapshot_vault.list_snapshots()
                target_sid = req.snapshot_id if req.snapshot_id is not None else (snaps[0].snapshot_id if snaps else None)
                if target_sid is None:
                    return ()
                snap_cfg_hp = try_resolve_contained_subpath(kernel.yscb_root, ".snapshots", target_sid, "payload", "host", "yscb.config.json")
                if snap_cfg_hp is None or is_symlink_or_reparse(str(snap_cfg_hp)):
                    return ()
                raw_sc = read_nofollow_regular_bytes(str(snap_cfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
                if raw_sc is None:
                    return ()
                sc_doc = strict_parse_json_object(raw_sc.decode("utf-8"))
                raw_im = sc_doc.get("installed_modules")
                if not isinstance(raw_im, Mapping):
                    return ()
                desired_rb = {ModuleId(str(k)) for k in raw_im.keys() if type(k) is str}
                cur_all = set(discover_installed_manifests_map(kernel.yscb_root).keys()) | set(
                    kernel.config_store.load_host_config().installed_modules.keys()
                )
                return tuple(sorted(cur_all - desired_rb - {CORE_MODULE_ID}, key=lambda m: m.value))
            except (OSError, UnicodeDecodeError, ValueError, YscbError):
                return ()

        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.rollback(req.snapshot_id),
            pre_removing_resolver=_resolve_rollback_removed,
        )
        return SystemResultView("Workspace rollback completed.", DataclassCodec.encode_object(report))


def _reject_nonfinite_json_constant(token: str) -> object:
    """入符號->拒NaN/Inf->恆拋ValueError"""
    raise ValueError(f"Non-standard JSON constant forbidden: {token}")


def _mask_cross_ws_core_config(mid: ModuleId, doc: Mapping[str, JsonValue]) -> MutableJsonObject:
    """入ModuleId,dict->遮根路徑->回dict"""
    out = dict(doc)
    if is_active_cross_workspace_call() and mid == CORE_MODULE_ID:
        raw_pr = out.get("project_root")
        if type(raw_pr) is str and raw_pr and Path(raw_pr).is_absolute():
            out["project_root"] = "[REDACTED]"
    return out


def _sanitize_isolated_path_error(exc: YscbError, target_label: str, *, hide_phys: bool) -> YscbError:
    """入例外,旗標->脫敏路徑->回YscbError"""
    if not hide_phys:
        return exc
    return YscbError(
        exc.detail.code,
        f"Access or path validation failed for '{target_label}'.",
        remediation=exc.detail.remediation,
    )


def _verify_config_read_access(target_module: Optional[ModuleId]) -> None:
    """入ModuleId->驗跨倉組態讀權（同倉放行已脫敏跨模組唯讀）->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    if is_active_cross_workspace_call():
        if caller_mod != CORE_MODULE_ID and target_module != CORE_MODULE_ID:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is only permitted to read 'core' public configuration.",
            )


def _verify_config_write_access(target_module: Optional[ModuleId], *, action: str) -> None:
    """入ModuleId->驗組態寫權->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action} workspace configuration.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if target_module is None or target_module != caller_mod:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to {action} configuration for '{target_module or '*'}'.",
            )


_PRIVATE_INTERNAL_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        "yscb",
        "yscb.host",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "module",
        "module.mirror",
        "snapshot",
    }
)
_SAME_WS_DENIED_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        "yscb",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "module.mirror",
        "snapshot",
    }
)
_HOST_SECRET_FILENAMES_CF: Final[frozenset[str]] = frozenset({"yscb.config.local.json"})
_SAME_WS_DENIED_YSCB_TOP_DIRS_CF: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        ".temp",
        ".venv",
        ".snapshots",
        ".mirror",
    }
)
_RESERVED_STORAGE_SEGS_CF: Final[frozenset[str]] = frozenset(
    {"", "core", "locks", "wheels", "daemon", "logs", "project"}
)


def _is_host_secret_uri(uri: SemanticUri) -> bool:
    """入URI->判是否命中宿主本機機密組態->回bool"""
    if uri.scheme != "yscb.host" or not uri.rel_path:
        return False
    return uri.rel_path.split("/", 1)[0].casefold() in _HOST_SECRET_FILENAMES_CF


def _has_deeper_allowed_mount_under_yscb(kernel: SystemKernelPort, hp: HostPath, yr: Path) -> bool:
    """入k,路徑,yscb根->查是否具深於yscb根之非黑名單涵蓋掛載->回bool"""
    for m_sch, _m_uri in kernel.mount_table.iter_covering_mounts(hp):
        if m_sch in _SAME_WS_DENIED_URI_SCHEMES:
            continue
        try:
            m_root = kernel.mount_table.resolve_physical(SemanticUri(m_sch, "")).path
        except YscbError:
            continue
        if yr in m_root.parents:
            return True
    return False


def _is_same_ws_uri_read_denied_path(kernel: SystemKernelPort, hp: HostPath) -> bool:
    """入k,路徑->判同倉URI檢視是否命中機密、純yscb根區或四純內核目錄->回bool"""
    p = hp.path
    yr = kernel.yscb_root.path
    hd = kernel.host_dir.path
    if p.parent == hd and p.name.casefold() in _HOST_SECRET_FILENAMES_CF:
        return True
    proj_p: Optional[Path] = None
    try:
        proj_p = kernel.mount_table.resolve_physical(SemanticUri("project", "")).path
    except YscbError:
        proj_p = None
    is_colocated = (yr == hd) or (proj_p is not None and yr == proj_p)
    if p == yr:
        return not is_colocated
    if yr in p.parents:
        rel_parts = p.relative_to(yr).parts
        norm_segs = [seg.casefold() for seg in rel_parts if seg and seg != "."]
        if not norm_segs or any(seg == ".git" for seg in norm_segs):
            return True
        top = norm_segs[0]
        if (
            top in _SAME_WS_DENIED_YSCB_TOP_DIRS_CF
            or top in _HOST_SECRET_FILENAMES_CF
            or top.startswith((".staging_", ".tmp_"))
        ):
            return True
        if not is_colocated and not _has_deeper_allowed_mount_under_yscb(kernel, hp, yr):
            return True
    for base_dir in (hd, proj_p):
        if base_dir is None:
            continue
        try:
            rel_out = p.relative_to(base_dir).parts
        except ValueError:
            continue
        if any(seg.casefold() == ".git" for seg in rel_out):
            return True
    return False


def _verify_uri_inspection_access(kernel: SystemKernelPort, uri: Optional[SemanticUri], hp: Optional[HostPath], *, action: str) -> None:
    """入k,URI,路徑->攔越權查機密與內核目錄->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    if caller_mod == CORE_MODULE_ID:
        return
    if is_active_cross_workspace_call():
        if uri is not None and uri.scheme in (_PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"}):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-workspace caller cannot {action} private scheme '{uri.scheme}://'.")
        if hp is not None and kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=False):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-workspace caller cannot {action} reserved control-plane path.")
        return
    if caller_mod is not None:
        if uri is not None:
            if uri.scheme in _SAME_WS_DENIED_URI_SCHEMES:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{caller_mod}' cannot {action} scheme '{uri.scheme}://'.")
            if _is_host_secret_uri(uri):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' cannot {action} secret host configuration '{uri}'.",
                )
        if hp is not None and _is_same_ws_uri_read_denied_path(kernel, hp):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{caller_mod}' cannot {action} reserved control-plane path.")


def _is_space_file_visible_to_caller(
    kernel: SystemKernelPort,
    abs_hp: HostPath,
    caller_mod: Optional[ModuleId],
    cross_ws: bool,
) -> bool:
    """入k,路徑,身分->判非控制面->回bool"""
    if caller_mod == CORE_MODULE_ID and not cross_ws:
        return True
    if cross_ws:
        return not kernel.is_reserved_control_plane_path(abs_hp, owner=None, allow_any_module_storage=False)
    if caller_mod is not None:
        return not kernel.is_reserved_control_plane_path(
            abs_hp,
            owner=caller_mod.value,
            allow_any_module_storage=True,
        )
    return True


def _filter_caller_space_entries(
    kernel: SystemKernelPort,
    space_id_raw: str | SpaceId,
    entries: Sequence[SpaceFileEntry],
) -> tuple[list[SpaceFileEntry], bool]:
    """入k,空間,項目->濾控制面禁外倉->回元組"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if caller_mod == CORE_MODULE_ID and not cross_ws:
        return (list(entries), False)
    if caller_mod is None and not cross_ws:
        return (list(entries), False)
    sid = space_id_raw if isinstance(space_id_raw, SpaceId) else SpaceId.parse(space_id_raw)
    visible = [e for e in entries if _is_space_file_visible_to_caller(kernel, e.abs_path, caller_mod, cross_ws)]
    if len(visible) < len(entries) and sid.owner not in ("core", "project") and (
        cross_ws or (caller_mod is not None and sid.owner != caller_mod.value)
    ):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
        )
    return (visible, cross_ws)


def _filter_caller_diff_batch(
    kernel: SystemKernelPort,
    batch: SpaceDiffBatch,
) -> SpaceDiffBatch:
    """入k,批次->驗閉包濾路徑->回批次/拋錯"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod == CORE_MODULE_ID or caller_mod is None) and not cross_ws:
        return batch
    sid = batch.space_id
    is_foreign_mod_space = sid.owner not in ("core", "project") and (
        cross_ws or (caller_mod is not None and sid.owner != caller_mod.value)
    )
    all_specs_map = {s.space_id: s for s in kernel.space_registry.list_spaces()}
    closure_specs: list[SpaceSpec] = []
    seen_sids: set[SpaceId] = set()
    queue_sids: list[SpaceId] = [sid]
    while queue_sids:
        cur_sid = queue_sids.pop(0)
        if cur_sid in seen_sids:
            continue
        seen_sids.add(cur_sid)
        cur_s = all_specs_map.get(cur_sid)
        if cur_s is None:
            continue
        closure_specs.append(cur_s)
        for comp_raw in cur_s.compose:
            comp_sid = _resolve_compose_ref_sid(comp_raw, cur_s.space_id.owner)
            if comp_sid is not None and comp_sid not in seen_sids:
                queue_sids.append(comp_sid)
    entry_roots: list[HostPath] = []
    for cur_spec in closure_specs:
        spec_owner = cur_spec.space_id.owner
        cur_foreign = is_foreign_mod_space or (
            spec_owner not in ("", "core", "project")
            and (cross_ws or (caller_mod is not None and spec_owner != caller_mod.value))
        )
        for ent_raw in cur_spec.entries:
            ent_uri: Optional[SemanticUri] = None
            if isinstance(ent_raw, SemanticUri):
                ent_uri = ent_raw
            elif isinstance(ent_raw, str) and "://" in ent_raw:
                try:
                    ent_uri = SemanticUri.parse(ent_raw)
                except (ValueError, YscbError):
                    ent_uri = None
            if ent_uri is not None:
                if spec_owner not in ("", "core", "project") and (
                    ent_uri.rel_path == "@" or ent_uri.rel_path.startswith("@/")
                ):
                    try:
                        ent_uri = ent_uri.bind_module(ModuleId(spec_owner))
                    except ValueError:
                        pass
                if cur_foreign:
                    if cross_ws:
                        if ent_uri.scheme in (_PRIVATE_INTERNAL_URI_SCHEMES | {"storage", "storage.local", "cache", "config"}):
                            raise YscbError(
                                ErrorCode.ACCESS_DENIED,
                                f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                            )
                    elif caller_mod is not None:
                        first_seg = ent_uri.rel_path.split("/", 1)[0].casefold() if ent_uri.rel_path else ""
                        if (
                            ent_uri.scheme in (_SAME_WS_DENIED_URI_SCHEMES | {"config"})
                            or _is_host_secret_uri(ent_uri)
                            or (
                                ent_uri.scheme in {"storage", "storage.local", "cache"}
                                and first_seg in _RESERVED_STORAGE_SEGS_CF
                            )
                        ):
                            raise YscbError(
                                ErrorCode.ACCESS_DENIED,
                                f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                            )
                try:
                    phys_root = kernel.mount_table.resolve_physical(ent_uri)
                except YscbError:
                    phys_root = None
                if phys_root is not None:
                    if cur_foreign and not _is_space_file_visible_to_caller(kernel, phys_root, caller_mod, cross_ws):
                        raise YscbError(
                            ErrorCode.ACCESS_DENIED,
                            f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                        )
                    entry_roots.append(phys_root)

    try:
        live_entries = list(kernel.space_registry.iter_files(sid))
    except YscbError:
        live_entries = []
    if live_entries:
        _, _ = _filter_caller_space_entries(kernel, sid, live_entries)
    live_abs_by_rel = {fe.rel_path: fe.abs_path for fe in live_entries}

    def _is_rel_visible(rel_sp: SpacePath) -> bool:
        live_hp = live_abs_by_rel.get(rel_sp)
        if live_hp is not None:
            return _is_space_file_visible_to_caller(kernel, live_hp, caller_mod, cross_ws)
        parts = tuple(p for p in rel_sp.value.split("/") if p)
        cand_roots = (*entry_roots, kernel.host_dir, kernel.yscb_root)
        for base_hp in cand_roots:
            cand_hp = try_resolve_contained_subpath(base_hp, *parts) if parts else base_hp
            if cand_hp is not None and not _is_space_file_visible_to_caller(kernel, cand_hp, caller_mod, cross_ws):
                return False
        return True

    def _filter_seq(seq: Sequence[SpacePath]) -> tuple[SpacePath, ...]:
        kept: list[SpacePath] = []
        for sp in seq:
            if _is_rel_visible(sp):
                kept.append(sp)
            elif is_foreign_mod_space:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                )
        return tuple(kept)

    return replace(
        batch,
        added=_filter_seq(batch.added),
        modified=_filter_seq(batch.modified),
        deleted=_filter_seq(batch.deleted),
    )


def _resolve_compose_ref_sid(raw_comp: str, cur_owner: str) -> Optional[SpaceId]:
    """入字串,owner->展相對名->回選配SpaceId"""
    cleaned = raw_comp.strip()
    if not cleaned:
        return None
    body = cleaned[1:].strip() if cleaned.startswith("!") else cleaned
    if not body:
        return None
    if body.startswith(("@.", "@/")):
        if not cur_owner:
            return None
        body = f"{cur_owner}/{body[2:]}"
    elif "/" not in body:
        body = f"/{body}"
    try:
        return SpaceId.parse(body)
    except ValueError:
        return None


def _spec_has_private_foreign_entries(
    spec: SpaceSpec,
    caller_mod: Optional[ModuleId],
    cross_ws: bool,
    *,
    kernel: Optional[SystemKernelPort] = None,
) -> bool:
    """入SpaceSpec,身分->查越權入口->回bool"""
    hidden_schemes = (
        (_PRIVATE_INTERNAL_URI_SCHEMES | {"config", "config.local", "storage", "storage.local", "cache"})
        if cross_ws
        else (_SAME_WS_DENIED_URI_SCHEMES | {"config", "config.local"})
    )
    spec_owner = spec.space_id.owner
    for ent in spec.entries:
        eff_ent = ent
        if spec_owner not in ("", "core", "project") and (ent.rel_path == "@" or ent.rel_path.startswith("@/")):
            try:
                eff_ent = ent.bind_module(ModuleId(spec_owner))
            except ValueError:
                eff_ent = ent
        check_uris = [eff_ent]
        if kernel is not None:
            try:
                term_u = kernel.kernel_vfs.resolve_terminal_uri(eff_ent)
            except YscbError:
                term_u = eff_ent
            if term_u != eff_ent:
                check_uris.append(term_u)
        for cand_u in check_uris:
            if cand_u.scheme in hidden_schemes or _is_host_secret_uri(cand_u):
                return True
            if not cross_ws and cand_u.scheme in ("storage", "storage.local", "cache"):
                first_seg = cand_u.rel_path.split("/", 1)[0].casefold() if cand_u.rel_path else ""
                if first_seg in _RESERVED_STORAGE_SEGS_CF:
                    return True
        if kernel is not None:
            try:
                phys_hp = kernel.mount_table.resolve_physical(eff_ent)
            except YscbError:
                phys_hp = None
            if phys_hp is not None:
                p_obj = phys_hp.path
                yr_obj = kernel.yscb_root.path
                if (p_obj == yr_obj or yr_obj in p_obj.parents) and not _is_space_file_visible_to_caller(
                    kernel, phys_hp, caller_mod, cross_ws
                ):
                    return True
    return False


def _is_space_spec_visible_to_caller(
    spec: SpaceSpec,
    *,
    all_specs: Optional[Sequence[SpaceSpec]] = None,
    kernel: Optional[SystemKernelPort] = None,
) -> bool:
    """入SpaceSpec,全集->BFS驗可見->回bool"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return True
    source_specs = (
        all_specs
        if all_specs is not None
        else (kernel.space_registry.list_spaces() if kernel is not None else (spec,))
    )
    specs_by_id = {s.space_id: s for s in source_specs}
    specs_by_id.setdefault(spec.space_id, spec)
    visited: set[SpaceId] = set()
    queue: list[SpaceSpec] = [spec]
    while queue:
        cur_spec = queue.pop(0)
        cur_sid = cur_spec.space_id
        if cur_sid in visited:
            continue
        visited.add(cur_sid)
        if cur_sid.owner == "" or cur_sid.name in ("gitignore", "readonly"):
            return False
        if cross_ws and cur_sid.owner not in ("core", "project"):
            return False
        if _spec_has_private_foreign_entries(cur_spec, caller_mod, cross_ws, kernel=kernel):
            return False
        for raw_comp in cur_spec.compose:
            comp_sid = _resolve_compose_ref_sid(raw_comp, cur_sid.owner)
            if comp_sid is None:
                return False
            comp_spec = specs_by_id.get(comp_sid)
            if comp_spec is None:
                return False
            if comp_sid not in visited:
                queue.append(comp_spec)
    return True


def _require_visible_space_spec(kernel: SystemKernelPort, raw_space_id: str | SpaceId) -> SpaceSpec:
    """入k,ID->查空間驗可見->回SpaceSpec/拋錯"""
    sid = raw_space_id if isinstance(raw_space_id, SpaceId) else SpaceId.parse(raw_space_id)
    all_specs = kernel.space_registry.list_spaces()
    matched = next((s for s in all_specs if s.space_id == sid), None)
    if matched is None:
        raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Logical space '{sid}' is not registered.")
    if not _is_space_spec_visible_to_caller(matched, all_specs=all_specs, kernel=kernel):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to access foreign or reserved space '{sid}'.",
        )
    return matched


def _is_caller_owned_cursor_name(owner: str, consumer: str) -> bool:
    """入owner,consumer->驗前綴歸屬->回bool"""
    return (
        consumer == owner
        or consumer.startswith(f"{owner}:")
        or consumer.startswith(f"{owner}/")
        or consumer.startswith(f"{owner}.")
    )


def _verify_space_cursor_read_access(consumer: str) -> None:
    """入consumer->禁跨倉驗前綴->回None/拋錯"""
    clean_cons = require_pure_str(consumer, "consumer", non_empty=True)
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return
    if cross_ws:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Cross-workspace caller is not permitted to inspect consumer cursors.",
        )
    if caller_mod is not None and not _is_caller_owned_cursor_name(caller_mod.value, clean_cons):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{caller_mod}' is not permitted to inspect cursor '{clean_cons}'.",
        )


def _scrub_space_spec_for_caller(spec: SpaceSpec) -> SpaceSpec:
    """入SpaceSpec->剔越權入口->回SpaceSpec"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return spec
    hidden_schemes = (
        (_PRIVATE_INTERNAL_URI_SCHEMES | {"config", "config.local", "storage", "storage.local", "cache"})
        if cross_ws
        else (_SAME_WS_DENIED_URI_SCHEMES | {"config", "config.local"})
    )
    spec_owner = spec.space_id.owner
    kept_entries: list[SemanticUri] = []
    for ent in spec.entries:
        eff_ent = ent
        if spec_owner not in ("", "core", "project") and (ent.rel_path == "@" or ent.rel_path.startswith("@/")):
            try:
                eff_ent = ent.bind_module(ModuleId(spec_owner))
            except ValueError:
                eff_ent = ent
        if eff_ent.scheme in hidden_schemes or _is_host_secret_uri(eff_ent):
            continue
        if not cross_ws and eff_ent.scheme in ("storage", "storage.local", "cache"):
            first_seg = eff_ent.rel_path.split("/", 1)[0].casefold() if eff_ent.rel_path else ""
            if first_seg in _RESERVED_STORAGE_SEGS_CF:
                continue
        kept_entries.append(ent)
    if len(kept_entries) == len(spec.entries):
        return spec
    return replace(spec, entries=tuple(kept_entries))


def _filter_visible_space_specs_for_caller(
    specs: Sequence[SpaceSpec],
    *,
    all_specs: Optional[Sequence[SpaceSpec]] = None,
    kernel: Optional[SystemKernelPort] = None,
) -> list[SpaceSpec]:
    """入空間集->篩可見並淨化->回清單"""
    eff_all = all_specs if all_specs is not None else (kernel.space_registry.list_spaces() if kernel is not None else specs)
    return [
        _scrub_space_spec_for_caller(s)
        for s in specs
        if _is_space_spec_visible_to_caller(s, all_specs=eff_all, kernel=kernel)
    ]


def _scrub_space_status_for_caller(st: SpaceStatusSnapshot) -> SpaceStatusSnapshot:
    """入快照->脫敏非自有游標->回快照"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return st
    if cross_ws:
        return replace(st, cursors=())
    if caller_mod is not None:
        own = caller_mod.value
        kept_cur = tuple(c for c in st.cursors if _is_caller_owned_cursor_name(own, c.consumer_id))
        if len(kept_cur) != len(st.cursors):
            return replace(st, cursors=kept_cur)
    return st


def _resolve_visible_space_status(kernel: SystemKernelPort, raw_space_id: str | SpaceId) -> SpaceStatusSnapshot:
    """入k,ID->驗可見讀淨化快照->回快照/拋錯"""
    sid = raw_space_id if isinstance(raw_space_id, SpaceId) else SpaceId.parse(raw_space_id)
    all_specs = kernel.space_registry.list_spaces()
    matched = next((s for s in all_specs if s.space_id == sid), None)
    if matched is not None and not _is_space_spec_visible_to_caller(matched, all_specs=all_specs, kernel=kernel):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to inspect status for foreign or reserved space '{sid}'.",
        )
    return _scrub_space_status_for_caller(kernel.space_scanner.status(sid))


def _verify_fs_clean_access(req: FsCleanInput) -> None:
    """入req->禁跨倉限清自有空間->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Cross-workspace caller is not permitted to clean logical space state.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if req.space_id is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' cannot clean all workspace spaces; specify an owned space_id.",
            )
        sp_id = SpaceId.parse(req.space_id)
        if sp_id.owner != caller_mod.value:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to clean space '{sp_id}'.",
            )
        if req.consumer is not None:
            _verify_space_cursor_owner_access(req.consumer, action="clean")


def _verify_space_cursor_owner_access(consumer: str, *, action: str) -> None:
    """入consumer,動作->驗游標權->回None/拋錯"""
    _reject_cross_workspace_mutation(f"{action} space consumer cursor")
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if not _is_caller_owned_cursor_name(caller_mod.value, consumer):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to {action} cursor '{consumer}'.",
            )


def _resolve_module_config_schema(kernel: SystemKernelPort, mid: ModuleId) -> Optional[JsonObject]:
    """入k,ModuleId->O_NOFOLLOW讀Schema->回dict"""
    schema_hp = try_resolve_contained_subpath(kernel.yscb_root, ".modules", mid.value, "config.schema.json")
    if schema_hp is not None and not is_symlink_or_reparse(str(schema_hp)):
        try:
            raw_b = read_nofollow_regular_bytes(str(schema_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw_b = None
        if raw_b is not None:
            try:
                return strict_parse_json_object(raw_b.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                pass
    schema_cls = kernel.resolve_module_config_type(mid)
    if schema_cls is not None:
        try:
            return SchemaExporter.export(schema_cls, title=f"{mid.value}Config")
        except (ValueError, TypeError, YscbError):
            return None
    return None


def _lookup_dotted_config_value(doc: JsonObject, dotted_key: str) -> JsonValue:
    """入dict,鍵->查巢狀或平鋪鍵->回值/拋錯"""
    clean = require_pure_str(dotted_key, "config key", non_empty=True).strip()
    parts = clean.split(".")
    if any(not p for p in parts):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid dotted configuration key: {dotted_key!r}")
    cur: JsonValue = doc
    nested_found = True
    for seg in parts:
        if not isinstance(cur, Mapping) or seg not in cur:
            nested_found = False
            break
        cur = cur[seg]
    if nested_found:
        return cur
    if clean in doc:
        return doc[clean]
    if dotted_key in doc:
        return doc[dotted_key]
    return None


class ConfigContributesTaskGroup(TaskGroup):
    """2x2組態與擴充群組，寫持鎖"""

    @task(
        cli=("config", "list"),
        name="core.config.list",
        summary="List merged 2x2 configuration values for one or all installed modules",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_list(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權遮罩列組態->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        if req.module is not None:
            mid = ModuleId(req.module)
            _verify_config_read_access(mid)
            redacted = _mask_cross_ws_core_config(
                mid,
                kernel.config_store.get_module_redacted_dict(
                    mid, schema_cls=kernel.resolve_module_config_type(mid),
                ),
            )
            return SystemResultView(f"Config for '{mid}':", {mid.value: redacted})
        _verify_config_read_access(None)
        host_cfg = kernel.config_store.load_host_config()
        merged_all: MutableJsonObject = {}
        for mid in sorted(host_cfg.installed_modules.keys(), key=lambda m: m.value):
            merged_all[mid.value] = _mask_cross_ws_core_config(
                mid,
                kernel.config_store.get_module_redacted_dict(
                    mid, schema_cls=kernel.resolve_module_config_type(mid),
                ),
            )
        return SystemResultView("Workspace module configurations:", merged_all)

    @task(
        cli=("config", "get"),
        name="core.config.get",
        summary="Read an effective dotted configuration key for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_get(self, req: ConfigGetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權讀點號鍵->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        _verify_config_read_access(mid)
        redacted = _mask_cross_ws_core_config(
            mid,
            kernel.config_store.get_module_redacted_dict(
                mid, schema_cls=kernel.resolve_module_config_type(mid),
            ),
        )
        val = _lookup_dotted_config_value(redacted, req.key)
        return SystemResultView(f"{mid}.{req.key} = {json.dumps(val, ensure_ascii=False)}", {"value": val})

    @task(
        cli=("config", "inspect"),
        name="core.config.inspect",
        summary="Inspect merged configuration and packaged JSON schema for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_inspect(self, req: ConfigInspectInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->輸出組態與Schema->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        _verify_config_read_access(mid)
        merged = _mask_cross_ws_core_config(
            mid,
            kernel.config_store.get_module_redacted_dict(
                mid, schema_cls=kernel.resolve_module_config_type(mid),
            ),
        )
        schema_doc = _resolve_module_config_schema(kernel, mid)
        return SystemResultView(
            f"Configuration inspection for '{mid}':",
            {"module": mid.value, "effective": merged, "schema": schema_doc},
        )

    @task(
        cli=("schema", "inspect"),
        name="core.schema.inspect",
        summary="Inspect public configuration and extension-point JSON Schemas without exposing effective values",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def schema_inspect(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->彙整公開Schema->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        target = ModuleId(req.module) if req.module is not None else None
        ext_bundles = kernel.contributes_aggregator.list_extension_points(target)
        if target is not None:
            cfg_sc = _resolve_module_config_schema(kernel, target)
            ctb_bundle = ext_bundles.get(target)
            ctb_sc = ctb_bundle.points_schema if ctb_bundle is not None else None
            entry_single: JsonObject = {"config_schema": cfg_sc, "contributes_schema": ctb_sc}
            return SystemResultView(
                f"Public schemas for '{target}':",
                {
                    "module": target.value,
                    "config_schema": cfg_sc,
                    "contributes_schema": ctb_sc,
                    "modules": {target.value: entry_single},
                },
            )
        known_mods: set[ModuleId] = {
            CORE_MODULE_ID,
            *ext_bundles.keys(),
            *kernel.discover_installed_manifests().keys(),
            *(rt.task_id.module_id for rt in kernel.list_route_specs()),
        }
        try:
            known_mods.update(kernel.config_store.load_host_config().installed_modules.keys())
        except (OSError, ValueError, YscbError):
            pass
        modules_out: MutableJsonObject = {}
        for m_item in sorted(known_mods, key=lambda m: m.value):
            c_sc = _resolve_module_config_schema(kernel, m_item)
            b_item = ext_bundles.get(m_item)
            modules_out[m_item.value] = {
                "config_schema": c_sc,
                "contributes_schema": b_item.points_schema if b_item is not None else None,
            }
        return SystemResultView("Workspace public module schemas:", {"modules": modules_out})

    @task(
        cli=("config", "set"),
        name="core.config.set",
        summary="Validate and atomically set a module configuration key",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def config_set(self, req: ConfigSetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖驗Schema寫入->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        _verify_config_write_access(mid, action="modify")
        try:
            parsed_val: JsonValue = json.loads(req.value, parse_constant=_reject_nonfinite_json_constant)
        except ValueError:
            parsed_val = req.value
        schema_cls = kernel.resolve_module_config_type(mid)
        kernel.config_store.set_value(mid, req.key, parsed_val, local=req.local, schema_cls=schema_cls)
        kernel.reload_config_only((f"{mid.value}:{req.key}",))
        _ = kernel.sync_gitignore_and_readonly()
        ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=(f"{mid.value}:{req.key}",)))
        redacted = kernel.config_store.get_module_redacted_dict(mid, schema_cls=schema_cls)
        safe_val = _lookup_dotted_config_value(redacted, req.key)
        return SystemResultView(f"Updated {mid}.{req.key}.", {"module": mid.value, "key": req.key, "value": safe_val, "local": req.local})

    @task(
        cli=("config", "unset"),
        name="core.config.unset",
        summary="Remove a configuration key from project or machine-local config layer",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def config_unset(self, req: ConfigUnsetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖刪鍵發事件->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        _verify_config_write_access(mid, action="unset")
        removed = kernel.config_store.unset_value(mid, req.key, local=req.local)
        if removed:
            kernel.reload_config_only((f"{mid.value}:{req.key}",))
            _ = kernel.sync_gitignore_and_readonly()
            ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=(f"{mid.value}:{req.key}",)))
        return SystemResultView(
            f"Unset {mid}.{req.key} (removed={removed}).",
            {"module": mid.value, "key": req.key, "removed": removed},
        )

    @task(
        cli=("config", "reload"),
        name="core.config.reload",
        summary="Reload workspace configuration matrix, contributes, spaces, and locale catalog",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def config_reload(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖重載同步發事件->回View"""
        _verify_config_write_access(None, action="reload")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        kernel.reload_config_only(())
        sync_res = kernel.sync_gitignore_and_readonly()
        ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload())
        return SystemResultView("Configuration reloaded.", sync_res)

    @task(
        cli=("contributes", "list"),
        name="core.contributes.list",
        summary="List declared Contributes 2.0 extension points",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_list(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列擴充點名->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        target = ModuleId(req.module) if req.module is not None else None
        bundles = kernel.contributes_aggregator.list_extension_points(target)
        out: MutableJsonObject = {}
        for mid, bundle in sorted(bundles.items(), key=lambda kv: kv[0].value):
            raw_props = bundle.points_schema.get("properties")
            pt_names = sorted(k for k in raw_props.keys() if type(k) is str) if isinstance(raw_props, Mapping) else []
            out[mid.value] = pt_names
        return SystemResultView("Extension points:", out)

    @task(
        cli=("contributes", "check"),
        name="core.contributes.check",
        summary="Validate all donor contributes payloads against target _schema.json contracts",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_check(self, req: ContributesCheckInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->限core驗擴充貢獻->回View"""
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        if cross_ws or (caller_mod is not None and caller_mod != CORE_MODULE_ID):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Caller is not permitted to run workspace-wide contributes validation.",
            )
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        reports = kernel.contributes_aggregator.validate_all(strict=req.strict)
        all_ok = all(r.ok for r in reports)
        encoded = [DataclassCodec.encode_object(r) for r in reports]
        return SystemResultView(
            f"Contributes validation ok={all_ok}.",
            {"ok": all_ok, "reports": encoded},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("contributes", "inspect"),
        name="core.contributes.inspect",
        summary="Inspect merged Contributes 2.0 payload and optional ProvenanceGraph for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_inspect(self, req: ContributesInspectInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權輸出聚合溯源->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        if cross_ws or (caller_mod is not None and caller_mod != CORE_MODULE_ID and mid != caller_mod):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller is not permitted to inspect contributes metadata for '{mid}'.",
            )
        agg = kernel.contributes_aggregator.aggregate(mid, strict=False)
        res: MutableJsonObject = {
            "target_module": mid.value,
            "merged": agg.raw_merged,
        }
        if req.provenance:
            res["provenance"] = agg.provenance.to_json()
        return SystemResultView(f"Aggregated contributes for '{mid}':", res)


class VfsReadonlyTaskGroup(TaskGroup):
    """URI與唯讀鎖群組，寫持鎖"""

    @task(
        cli=("uri", "list"),
        name="core.uri.list",
        summary="List all mounted Scheme B semantic URI protocols and capabilities",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_list(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->列可見URI遮路徑->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        private_schemes = (
            (_PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"})
            if cross_ws
            else _SAME_WS_DENIED_URI_SCHEMES
        )
        enforce_filter = cross_ws or caller_mod != CORE_MODULE_ID
        rules: list[JsonValue] = []
        for r in kernel.mount_table.list_rules():
            if enforce_filter and r.scheme in private_schemes:
                continue
            prov_caps = kernel.mount_table.get_provider(r.scheme).base_capabilities
            expose_phys = VfsCapabilities.PHYSICAL_PATH in prov_caps and not cross_ws
            rules.append(
                {
                    "scheme": r.scheme,
                    "target_path": str(r.target_path) if (expose_phys and r.target_path is not None) else None,
                    "target_uri": str(r.target_uri) if r.target_uri is not None else None,
                    "description": r.description,
                }
            )
        return SystemResultView(f"Mounted URI schemes ({len(rules)}):", {"schemes": rules})

    @task(
        cli=("uri", "resolve"),
        name="core.uri.resolve",
        summary="Resolve a semantic URI to its canonical physical HostPath",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_resolve(self, req: UriResolveInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權解析路徑->回View/拋錯"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot resolve physical host paths.")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        uri = SemanticUri.parse(req.uri)
        caller_mod = resolve_active_caller_module()
        if uri.uses_module_placeholder:
            if caller_mod is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {uri}")
            uri = uri.bind_module(caller_mod)
        _verify_uri_inspection_access(kernel, uri, None, action="resolve")
        eff_caps = kernel.mount_table.get_provider(uri.scheme).get_capabilities(uri)
        if VfsCapabilities.PHYSICAL_PATH not in eff_caps:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Scheme '{uri.scheme}://' does not expose physical host paths.",
            )
        resolved = kernel.mount_table.resolve_physical(uri)
        _verify_uri_inspection_access(kernel, uri, resolved, action="resolve")
        return SystemResultView(str(resolved), {"uri": str(uri), "path": str(resolved)})

    @task(
        cli=("uri", "to-uri"),
        name="core.uri.to_uri",
        summary="Convert a physical filesystem path to its canonical SemanticUri",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_from_path(self, req: UriFromPathInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->隔離VFS反查URI->回View/拋錯"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot inspect physical host paths.")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        if caller_mod is not None and caller_mod != CORE_MODULE_ID:
            clean_p = require_pure_str(req.path, "path", non_empty=True).strip()
            if "://" in clean_p:
                pre_u = SemanticUri.parse(clean_p)
                if pre_u.uses_module_placeholder:
                    pre_u = pre_u.bind_module(caller_mod)
                _verify_uri_inspection_access(kernel, pre_u, None, action="inspect")
                clean_p = str(pre_u)
            caller_vfs = kernel.scoped_vfs_for_module(caller_mod)
            resolved_u = caller_vfs.resolve_caller_uri(clean_p, ctx.caller_cwd)
            _verify_uri_inspection_access(kernel, resolved_u, None, action="inspect")
            hp_opt = caller_vfs.try_get_physical_path(resolved_u)
            _verify_uri_inspection_access(kernel, resolved_u, hp_opt, action="inspect")
            shown_p = str(hp_opt) if hp_opt is not None else str(resolved_u)
            return SystemResultView(str(resolved_u), {"path": shown_p, "uri": str(resolved_u)})
        clean_cli = require_pure_str(req.path, "path", non_empty=True).strip()
        if "://" in clean_cli:
            cli_u = SemanticUri.parse(clean_cli)
            if cli_u.uses_module_placeholder:
                if caller_mod is None:
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {cli_u}")
                cli_u = cli_u.bind_module(caller_mod)
            clean_cli = str(cli_u)
        hp = _resolve_cli_path_or_uri(kernel, clean_cli, ctx.caller_cwd)
        uri = kernel.mount_table.to_uri(hp)
        _verify_uri_inspection_access(kernel, uri, hp, action="inspect")
        uri_str = str(uri) if uri is not None else None
        return SystemResultView(uri_str or "Unmapped path", {"path": str(hp), "uri": uri_str})

    @task(
        cli=("uri", "check"),
        name="core.uri.check",
        summary="Verify health of all mounted standard and contributed URI schemes",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_check(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->查掛載健康脫敏->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        private_schemes = (
            (_PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"})
            if cross_ws
            else _SAME_WS_DENIED_URI_SCHEMES
        )
        enforce_filter = cross_ws or caller_mod != CORE_MODULE_ID
        raw_entries = kernel.mount_table.check_health()
        all_ok = all(e.healthy for e in raw_entries if not (enforce_filter and e.scheme in private_schemes))
        out_entries: list[JsonValue] = []
        for e in raw_entries:
            if enforce_filter and e.scheme in private_schemes:
                continue
            prov_caps = kernel.mount_table.get_provider(e.scheme).base_capabilities
            can_expose_path = VfsCapabilities.PHYSICAL_PATH in prov_caps and not cross_ws
            encoded_e = dict(DataclassCodec.encode_object(e))
            if not can_expose_path:
                encoded_e["detail"] = "healthy" if e.healthy else f"Mount '{e.scheme}://' is unhealthy."
            out_entries.append(encoded_e)
        return SystemResultView(
            f"URI mount health ok={all_ok}.",
            {"healthy": all_ok, "entries": out_entries},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("file-lock", "status"),
        name="core.file_lock.status",
        summary="Inspect VFS readonly protection and OS readonly attribute status",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def file_lock_status(self, req: FileLockPathOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權查唯讀鎖->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        st_caller = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (st_caller is not None and st_caller != CORE_MODULE_ID) or cross_ws
        expose_physical = not cross_ws
        if req.path is not None:
            clean_st = require_pure_str(req.path, "path", non_empty=True).strip()
            if enforce_isolation and "://" not in clean_st:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Module and cross-workspace callers must pass a SemanticUri to 'core.file_lock.status'.",
                )
            if "://" in clean_st:
                pre_st_u = SemanticUri.parse(clean_st)
                if pre_st_u.uses_module_placeholder:
                    if st_caller is not None and not cross_ws:
                        pre_st_u = pre_st_u.bind_module(st_caller)
                    else:
                        raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {pre_st_u}")
                _verify_uri_inspection_access(kernel, pre_st_u, None, action="inspect")
                clean_st = str(pre_st_u)
            try:
                hp = _resolve_cli_path_or_uri(kernel, clean_st, ctx.caller_cwd)
            except YscbError as exc:
                raise _sanitize_isolated_path_error(exc, clean_st, hide_phys=cross_ws) from exc
            mapped_uri = kernel.mount_table.to_uri(hp)
            if mapped_uri is None:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Cannot inspect target: path is outside workspace managed mounts.",
                )
            if enforce_isolation:
                _verify_file_lock_target_access(kernel, hp, action="inspect")
            prot = kernel.readonly_policy.is_protected(hp)
            os_ro = kernel.readonly_policy.is_os_readonly(hp)
            shown_path = str(hp) if expose_physical else str(mapped_uri)
            return SystemResultView(
                f"{shown_path}: protected={prot}, os_readonly={os_ro}",
                {"path": shown_path, "protected": prot, "os_readonly": os_ro},
            )
        ro_spaces = [
            s
            for s in kernel.space_registry.list_spaces()
            if s.space_id.name == "readonly" and s.space_id.owner != ""
        ]
        files: list[JsonValue] = []
        for sp_spec in ro_spaces:
            sp_owner = sp_spec.space_id.owner
            try:
                iter_entries = list(kernel.space_registry.iter_files(sp_spec.space_id))
            except YscbError:
                continue
            for fe in iter_entries:
                if sp_owner != "core" and kernel.is_reserved_control_plane_path(fe.abs_path, owner=sp_owner):
                    continue
                if enforce_isolation:
                    try:
                        _verify_file_lock_target_access(kernel, fe.abs_path, action="inspect")
                    except YscbError:
                        continue
                if expose_physical:
                    out_path_str = str(fe.abs_path)
                else:
                    fe_uri = kernel.mount_table.to_uri(fe.abs_path)
                    if fe_uri is None:
                        continue
                    out_path_str = str(fe_uri)
                files.append(
                    {
                        "space": str(sp_spec.space_id),
                        "path": out_path_str,
                        "os_readonly": kernel.readonly_policy.is_os_readonly(fe.abs_path),
                    }
                )
        return SystemResultView(f"Readonly-protected files ({len(files)}):", {"files": files})

    @task(
        cli=("file-lock", "sync"),
        name="core.file_lock.sync",
        summary="Synchronize OS readonly attributes across all <owner>/readonly spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def file_lock_sync(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖同步忽略唯讀->回View"""
        _verify_control_plane_mutation_access("synchronize workspace file locks")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        res = kernel.sync_gitignore_and_readonly()
        return SystemResultView("Readonly file locks synchronized.", res)

    @task(
        cli=("file-lock", "lock"),
        name="core.file_lock.lock",
        summary="Apply OS readonly lock to a specific file",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def file_lock_lock(self, req: FileLockPathReqInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持雙鎖加唯讀鎖->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        st_caller = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (st_caller is not None and st_caller != CORE_MODULE_ID) or cross_ws
        expose_physical = not cross_ws
        clean_raw = require_pure_str(req.path, "path", non_empty=True).strip()
        if enforce_isolation and "://" not in clean_raw:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Module and cross-workspace callers must pass a SemanticUri to 'core.file_lock.lock'.",
            )
        if cross_ws and st_caller != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller is not permitted to lock files.")
        eff_raw = clean_raw
        if "://" in clean_raw:
            parsed_u = SemanticUri.parse(clean_raw)
            if parsed_u.uses_module_placeholder:
                if st_caller is not None and not cross_ws:
                    parsed_u = parsed_u.bind_module(st_caller)
                else:
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {parsed_u}")
            _verify_uri_inspection_access(kernel, parsed_u, None, action="lock")
            eff_raw = str(parsed_u)
        with kernel.space_sync_guard():
            try:
                hp = _resolve_cli_path_or_uri(kernel, eff_raw, ctx.caller_cwd)
            except YscbError as exc:
                raise _sanitize_isolated_path_error(exc, eff_raw, hide_phys=cross_ws) from exc
            mapped_uri = kernel.mount_table.to_uri(hp)
            _verify_file_lock_target_access(kernel, hp, action="lock")
            locked = kernel.readonly_policy.lock_file(hp)
        shown_path = str(hp) if expose_physical else str(mapped_uri or eff_raw)
        return SystemResultView(f"Locked {shown_path}: {locked}", {"path": shown_path, "locked": locked})

    @task(
        cli=("file-lock", "unlock"),
        name="core.file_lock.unlock",
        summary="Unlock OS readonly attribute on a managed file for emergency maintenance",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.GATED,
        lock=_SPACE_MUTATION_LOCK,
    )
    def file_lock_unlock(self, req: FileLockPathReqInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持雙鎖解唯讀鎖->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        st_caller = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (st_caller is not None and st_caller != CORE_MODULE_ID) or cross_ws
        expose_physical = not cross_ws
        clean_raw = require_pure_str(req.path, "path", non_empty=True).strip()
        if enforce_isolation and "://" not in clean_raw:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Module and cross-workspace callers must pass a SemanticUri to 'core.file_lock.unlock'.",
            )
        if cross_ws and st_caller != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller is not permitted to unlock files.")
        eff_raw = clean_raw
        if "://" in clean_raw:
            parsed_u = SemanticUri.parse(clean_raw)
            if parsed_u.uses_module_placeholder:
                if st_caller is not None and not cross_ws:
                    parsed_u = parsed_u.bind_module(st_caller)
                else:
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {parsed_u}")
            _verify_uri_inspection_access(kernel, parsed_u, None, action="unlock")
            eff_raw = str(parsed_u)
        with kernel.space_sync_guard():
            try:
                hp = _resolve_cli_path_or_uri(kernel, eff_raw, ctx.caller_cwd)
            except YscbError as exc:
                raise _sanitize_isolated_path_error(exc, eff_raw, hide_phys=cross_ws) from exc
            mapped_uri = kernel.mount_table.to_uri(hp)
            _verify_file_lock_target_access(kernel, hp, action="unlock")
            unlocked = kernel.readonly_policy.unlock_file(hp)
        shown_path = str(hp) if expose_physical else str(mapped_uri or eff_raw)
        return SystemResultView(f"Unlocked {shown_path}: {unlocked}", {"path": shown_path, "unlocked": unlocked})


class SpaceGitignoreTaskGroup(TaskGroup):
    """空間WAL與gitignore群組，寫持鎖"""

    @task(
        cli=("fs", "spaces"),
        name="core.fs.spaces",
        summary="List compiled logical file spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_spaces(self, req: FsSpacesInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->篩選可見空間->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        all_specs = kernel.space_registry.list_spaces()
        target_specs = all_specs if req.owner is None else kernel.space_registry.list_spaces(owner=req.owner)
        specs = _filter_visible_space_specs_for_caller(target_specs, all_specs=all_specs, kernel=kernel)
        return SystemResultView(
            f"Registered spaces ({len(specs)}):",
            {"spaces": [DataclassCodec.encode_object(s) for s in specs]},
        )

    @task(
        cli=("fs", "match"),
        name="core.fs.match",
        summary="Explain rule matching provenance for a path against a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_match(self, req: FsMatchInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->防symlink釋規則->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        sp_id = _require_visible_space_spec(kernel, req.space_id).space_id
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (caller_mod is not None and caller_mod != CORE_MODULE_ID) or cross_ws
        if enforce_isolation:
            clean_tgt = require_pure_str(req.target, "target", non_empty=True).strip()
            if cross_ws:
                if "://" not in clean_tgt:
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        "Cross-workspace caller must pass a SemanticUri to 'core.fs.match'.",
                    )
                if SemanticUri.parse(clean_tgt).uses_module_placeholder:
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Unbound module placeholder '@/' in cross-workspace URI: {clean_tgt}",
                    )
            caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
            resolved_u = caller_vfs.resolve_caller_uri(clean_tgt, ctx.caller_cwd)
            target_hp = caller_vfs.try_get_physical_path(resolved_u)
            _verify_uri_inspection_access(kernel, resolved_u, target_hp, action="match")
            explain = kernel.space_registry.match_path(
                sp_id,
                target_hp if target_hp is not None else resolved_u,
            )
        elif "://" in req.target:
            cli_match_u = SemanticUri.parse(req.target.strip())
            if cli_match_u.uses_module_placeholder:
                if caller_mod is not None and not cross_ws:
                    cli_match_u = cli_match_u.bind_module(caller_mod)
                else:
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Unbound module placeholder '@/' in URI: {cli_match_u}",
                    )
            explain = kernel.space_registry.match_path(sp_id, cli_match_u)
        else:
            raw_abs = _build_validated_raw_cli_local_path(req.target, ctx.caller_cwd)
            if has_symlink_raw_path(raw_abs) or is_symlink_or_reparse(raw_abs):
                if not any(s.space_id == sp_id for s in kernel.space_registry.list_spaces()):
                    raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Logical space '{sp_id}' is not registered.")
                explain = SpaceMatchExplain(
                    space_id=sp_id,
                    matched=False,
                    reason="symlink_rejected",
                )
            else:
                explain = kernel.space_registry.match_path(sp_id, HostPath(raw_abs))
        return SystemResultView(
            f"Match {explain.space_id}: matched={explain.matched} ({explain.reason})",
            DataclassCodec.encode_object(explain),
        )

    @task(
        cli=("fs", "ls"),
        name="core.fs.ls",
        summary="Enumerate matched files inside a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_ls(self, req: FsLsInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列可見檔遮路徑->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        _ = _require_visible_space_spec(kernel, req.space_id)
        raw_entries = list(kernel.space_registry.iter_files(req.space_id, pattern=req.pattern))
        entries, cross_ws = _filter_caller_space_entries(kernel, req.space_id, raw_entries)
        encoded_files: list[JsonValue] = []
        for entry in entries:
            enc = dict(DataclassCodec.encode_object(entry))
            if cross_ws:
                enc["abs_path"] = None
            encoded_files.append(enc)
        return SystemResultView(
            f"Files in '{req.space_id}' ({len(entries)}):",
            {"files": encoded_files},
        )

    @task(
        cli=("fs", "hash"),
        name="core.fs.hash",
        summary="Resolve and hash a single file inside a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_hash(self, req: FsHashInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->查空間單檔雜湊->回View/拋錯"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        sp_spec = _require_visible_space_spec(kernel, req.space_id)
        target_rel = SpacePath.parse(req.rel_path)
        raw_entries = list(kernel.space_registry.iter_files(sp_spec.space_id))
        visible_entries, cross_ws = _filter_caller_space_entries(kernel, sp_spec.space_id, raw_entries)
        for entry in visible_entries:
            if entry.rel_path == target_rel:
                enc_entry = dict(DataclassCodec.encode_object(entry))
                if cross_ws:
                    enc_entry["abs_path"] = None
                return SystemResultView(
                    f"{entry.rel_path}: {entry.content_hash}",
                    enc_entry,
                )
        raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"File '{target_rel}' not found in space '{req.space_id}'.")

    @task(
        cli=("fs", "status"),
        name="core.fs.status",
        summary="Inspect SQLite WAL generation, Merkle root, and consumer cursors for space(s)",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_status(self, req: FsSpaceOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->讀空間WAL快照->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        if req.space_id is not None:
            st = _resolve_visible_space_status(kernel, req.space_id)
            return SystemResultView(f"Space '{st.space_id}' gen={st.generation}:", DataclassCodec.encode_object(st))
        all_specs = kernel.space_registry.list_spaces()
        visible_specs = _filter_visible_space_specs_for_caller(all_specs, all_specs=all_specs, kernel=kernel)
        snaps = [
            DataclassCodec.encode_object(_scrub_space_status_for_caller(kernel.space_scanner.status(s.space_id)))
            for s in visible_specs
        ]
        return SystemResultView(f"Space statuses ({len(snaps)}):", {"spaces": snaps})

    @task(
        cli=("fs", "diff"),
        name="core.fs.diff",
        summary="Read unacknowledged delta batch for a consumer cursor without advancing it",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_diff(self, req: FsDiffInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權回過濾差異->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        _ = _require_visible_space_spec(kernel, req.space_id)
        _verify_space_cursor_read_access(req.consumer)
        batch = _filter_caller_diff_batch(kernel, kernel.space_scanner.diff(req.space_id, req.consumer))
        return SystemResultView(
            f"Diff for '{batch.space_id}' ({batch.from_gen} -> {batch.to_gen}):",
            DataclassCodec.encode_object(batch),
        )

    @task(
        cli=("fs", "scan"),
        name="core.fs.scan",
        summary="Run incremental two-stage SQLite WAL scan across one or all spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def fs_scan(self, req: FsScanInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖增量掃描->回View"""
        _reject_cross_workspace_mutation("scan workspace spaces")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        batches = _run_space_scan_batches(kernel, ctx, space_id=req.space_id, force=req.force)
        changed_cnt = sum(1 for b in batches if b.has_changes)
        res_data: JsonObject = (
            DataclassCodec.encode_object(batches[0])
            if req.space_id is not None and len(batches) == 1
            else {"batches": [DataclassCodec.encode_object(b) for b in batches]}
        )
        return SystemResultView(f"Scan completed (changed={changed_cnt}).", res_data)

    @task(
        cli=("fs", "clean"),
        name="core.fs.clean",
        summary="Clear stored space snapshots or consumer cursors safely preserving monotonicity",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def fs_clean(self, req: FsCleanInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖清快照游標->回View"""
        _verify_fs_clean_access(req)
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        removed = kernel.space_scanner.clean(req.space_id, consumer_id=req.consumer)
        return SystemResultView(f"Cleaned {removed} space state rows.", {"removed_rows": removed})

    @task(
        cli=("fs", "ack-cursor"),
        name="core.space.ack_cursor",
        summary="Acknowledge a consumer cursor generation for a logical space using CAS verification",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def fs_ack_cursor(self, req: SpaceAckCursorInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖CAS推游標->回View"""
        _verify_space_cursor_owner_access(req.consumer, action="acknowledge")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        resolved_id = _require_visible_space_spec(kernel, req.space).space_id
        batch = SpaceDiffBatch(
            space_id=resolved_id,
            from_gen=SnapshotGen(req.from_gen),
            to_gen=SnapshotGen(req.to_gen),
            config_hash=req.config_hash,
            merkle_root=req.merkle_root,
        )
        acked = kernel.space_scanner.ack_cursor(resolved_id, req.consumer, batch)
        return SystemResultView(
            f"Ack cursor '{req.consumer}' for '{resolved_id}' ({req.from_gen} -> {req.to_gen}): acked={acked}.",
            {
                "space": str(resolved_id),
                "consumer": req.consumer,
                "from_gen": req.from_gen,
                "to_gen": req.to_gen,
                "acked": acked,
            },
        )

    @task(
        cli=("gitignore", "status"),
        name="core.gitignore.status",
        summary="Preview managed #<owner> ignore rule groups for project://.gitignore",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def gitignore_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->預覽gitignore區塊->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        block_txt, groups = kernel.gitignore_materializer.render_managed_block()
        return SystemResultView(
            block_txt,
            {"groups": {k: list(v) for k, v in groups.items()}},
        )

    @task(
        cli=("gitignore", "sync"),
        name="core.gitignore.sync",
        summary="Synchronize the managed block inside project://.gitignore with Zero-Touch idempotency",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=_SPACE_MUTATION_LOCK,
    )
    def gitignore_sync(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持雙鎖同步gitignore->回View"""
        _verify_control_plane_mutation_access("synchronize workspace .gitignore")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        with kernel.space_sync_guard():
            sync_res = kernel.gitignore_materializer.sync()
        return SystemResultView(
            f"Gitignore sync modified={sync_res.changed}.",
            DataclassCodec.encode_object(sync_res),
        )


class EnvTaskGroup(TaskGroup):
    """Tier1環境探測修復回收無狀態群組"""

    @task(
        cli=("env", "list"),
        name="core.env.list",
        summary="List content-addressed Tier 1 virtual environments in yscb.venv://",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def env_list(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->列環境、實體套件目錄與語意URI（跨倉遮蔽）->回View"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        cross_ws = is_active_cross_workspace_call()
        expose_physical = not cross_ws
        expose_uris = not cross_ws
        manifests = kernel.discover_installed_manifests()
        group_specs = ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        hash_to_mods: dict[str, list[str]] = {}
        dirname_to_mods: dict[str, list[str]] = {}
        for m_id, g_spec in sorted(group_specs.items(), key=lambda kv: kv[0].value):
            hash_to_mods.setdefault(g_spec.env_hash.value, []).append(m_id.value)
            dirname_to_mods.setdefault(g_spec.dirname, []).append(m_id.value)
        items: list[JsonValue] = []
        for env_dir, meta in kernel.env_pool.list_envs():
            bound_mods = list(
                hash_to_mods.get(meta.env_hash.value, ())
                if meta is not None
                else dirname_to_mods.get(env_dir.path.name, ())
            )
            env_dirname = env_dir.path.name
            sp_dirs: list[str] = []
            sp_uris: list[str] = []
            win_sp = try_resolve_contained_subpath(env_dir, "Lib", "site-packages")
            if win_sp is not None and not is_symlink_or_reparse(str(win_sp)) and os.path.isdir(str(win_sp)):
                if is_contained_nonsymlink_path(env_dir.path, win_sp.path, is_dir=True):
                    sp_dirs.append(str(win_sp))
                    sp_uris.append(str(SemanticUri("yscb.venv", f"{env_dirname}/Lib/site-packages")))
            for lib_sub in ("lib", "lib64"):
                lib_hp = try_resolve_contained_subpath(env_dir, lib_sub)
                if lib_hp is None or is_symlink_or_reparse(str(lib_hp)) or not os.path.isdir(str(lib_hp)):
                    continue
                try:
                    with os.scandir(str(lib_hp)) as it_py:
                        py_dirs = sorted(it_py, key=lambda e: e.name)
                except OSError:
                    continue
                for py_ent in py_dirs:
                    if not py_ent.name.startswith("python") or py_ent.is_symlink() or is_symlink_or_reparse(py_ent.path):
                        continue
                    sp_cand = Path(py_ent.path) / "site-packages"
                    if not is_symlink_or_reparse(str(sp_cand)) and os.path.isdir(str(sp_cand)):
                        if is_contained_nonsymlink_path(env_dir.path, sp_cand, is_dir=True):
                            sp_s = str(HostPath(sp_cand))
                            if sp_s not in sp_dirs:
                                sp_dirs.append(sp_s)
                            uri_s = str(SemanticUri("yscb.venv", f"{env_dirname}/{lib_sub}/{py_ent.name}/site-packages"))
                            if uri_s not in sp_uris:
                                sp_uris.append(uri_s)
            items.append(
                {
                    "env_dir": str(env_dir) if expose_physical else None,
                    "metadata": DataclassCodec.encode_object(meta) if meta is not None else None,
                    "active": bool(bound_mods),
                    "bound_modules": bound_mods,
                    "site_packages_dirs": sp_dirs if expose_physical else [],
                    "site_packages_uris": sp_uris if expose_uris else [],
                }
            )
        return SystemResultView(f"Virtual environments ({len(items)}):", {"environments": items})

    @task(
        cli=("env", "check"),
        name="core.env.check",
        summary="Run quick O(1) marker check or deep subprocess import probe on Tier 1 environments",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def env_check(self, req: EnvCheckInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->禁跨倉深檢跑探針->回View"""
        cross_ws = is_active_cross_workspace_call()
        if cross_ws and req.deep:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to run deep subprocess environment probes.",
            )
        expose_physical = not cross_ws
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        manifests = kernel.discover_installed_manifests()
        group_specs = ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        if req.module is not None:
            target_mid = ModuleId(req.module)
            single_mf = manifests.get(target_mid)
            if single_mf is None:
                raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Installed module '{target_mid}' not found.")
            targets = [single_mf] if target_mid in group_specs else []
        else:
            targets = [mf for mf in manifests.values() if mf.id in group_specs]
        reports: list[JsonValue] = []
        all_ok = True
        for mf in targets:
            spec = group_specs.get(mf.id)
            if spec is None:
                continue
            rep = (
                kernel.env_probe.check_deep(spec)
                if req.deep
                else kernel.env_probe.check_quick(spec)
            )
            ok = rep.quick_ok and (rep.deep_import_ok is not False)
            all_ok = all_ok and ok
            encoded_rep = dict(DataclassCodec.encode_object(rep))
            if not expose_physical:
                encoded_rep["env_dir"] = None
            reports.append({"module": mf.id.value, "report": encoded_rep})
        return SystemResultView(
            f"Environment check ok={all_ok}.",
            {"ok": all_ok, "reports": reports},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("env", "repair"),
        name="core.env.repair",
        summary="Rebuild a corrupted Tier 1 virtual environment under hash lock",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def env_repair(self, req: EnvRepairInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖靜默重建環境->回View"""
        _verify_control_plane_mutation_access("repair workspace virtual environments")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        with kernel.installer_transaction_lock(ctx.cancel_token):
            manifests = kernel.discover_installed_manifests()
            group_specs = ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
            spec = group_specs.get(mid)
            if spec is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Module '{mid}' is not an installed Tier 1 module.")
            quiesced, q_epoch = _quiesce_online_daemon(kernel)
            try:
                wheel_dir: Optional[HostPath] = None
                fallback_wheel_dir: Optional[HostPath] = None
                for w_parts in ((".cache", "wheels"), (".mirror", "wheels")):
                    w_cand = try_resolve_contained_subpath(kernel.yscb_root, *w_parts)
                    if w_cand is None or not os.path.isdir(str(w_cand)) or is_symlink_or_reparse(str(w_cand)):
                        continue
                    if fallback_wheel_dir is None:
                        fallback_wheel_dir = w_cand
                    try:
                        has_whl = any(
                            ent.name.lower().endswith(".whl")
                            and not ent.is_symlink()
                            and ent.is_file(follow_symlinks=False)
                            and ent.stat(follow_symlinks=False).st_size > 0
                            for ent in os.scandir(str(w_cand))
                        )
                    except OSError:
                        has_whl = False
                    if has_whl:
                        wheel_dir = w_cand
                        break
                if wheel_dir is None:
                    wheel_dir = fallback_wheel_dir
                res = kernel.env_probe.repair(
                    spec,
                    offline=req.offline,
                    wheel_cache_dir=wheel_dir,
                    cancel_token=ctx.cancel_token,
                )
                affected_mods = tuple(
                    m_id for m_id, g_spec in group_specs.items() if g_spec.env_hash == spec.env_hash
                )
                kernel.ensure_installed_tasks_indices(affected_mods)
                kernel.reload_workspace_metadata()
                kernel.rebuild_tasks_index_cache()
                ctx.emit(WORKSPACE_RELOADED_EVENT, Empty())
            finally:
                _resume_or_shutdown_online_daemon(kernel, quiesced, q_epoch, core_mutated=False)
        return SystemResultView(f"Repaired environment for '{mid}'.", DataclassCodec.encode_object(res))

    @task(
        cli=("env", "gc"),
        name="core.env.gc",
        summary="Garbage-collect orphan staging dirs and expired inactive virtual environments",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def env_gc(self, req: EnvGcInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖按需靜默回收->回View"""
        _verify_control_plane_mutation_access("garbage-collect workspace virtual environments")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        with kernel.installer_transaction_lock(ctx.cancel_token):
            quiesced, q_epoch = _quiesce_online_daemon(kernel) if req.all_inactive else (False, None)
            try:
                active_specs = kernel.collect_active_env_specs()
                gc_res = kernel.env_gc.collect(active_specs, force_all=req.all_inactive)
            finally:
                if quiesced:
                    _resume_or_shutdown_online_daemon(kernel, quiesced, q_epoch, core_mutated=False)
        return SystemResultView("Environment GC completed.", DataclassCodec.encode_object(gc_res))


class _CustomizedBoundTask(BoundTask):
    """特權元資料BoundTask唯讀轉接器"""

    def __init__(
        self,
        inner: BoundTask,
        metadata: TaskMetadata[object, object],
    ) -> None:
        """入任務,元資料->快取路由->建構"""
        self._inner = inner
        self._meta = metadata
        self._route = metadata.to_route_spec()

    @property
    def task_id(self):
        """入self->讀任務ID->回TaskId"""
        return self._meta.task_id

    @property
    def route_spec(self) -> TaskRouteSpec:
        """入self->讀路由->回TaskRouteSpec"""
        return self._route

    @property
    def interactive_tty(self) -> bool:
        """入self->讀TTY旗標->回bool"""
        return self._meta.interactive_tty

    @property
    def metadata(self) -> TaskMetadata[object, object]:
        """入self->讀元資料->回TaskMetadata"""
        return self._meta

    def compute_normalized_equivalence(self, raw_input: JsonObject) -> str:
        """入JsonObject->算指紋->回str"""
        return self._inner.compute_normalized_equivalence(raw_input)

    def map_subscription_batch(self, event_id, raw_payloads):
        """入事件,負載->映射批次->回序列"""
        return self._inner.map_subscription_batch(event_id, raw_payloads)

    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入輸入,ctx->委派執行->回JsonValue"""
        return self._inner.execute_encoded(raw_input, ctx)

    def execute_encoded_with_presentation(
        self,
        raw_input: JsonObject,
        ctx: TaskContext,
        *,
        include_presentation: bool = False,
    ) -> EncodedStepOutput:
        """入輸入,旗標->執行附排版->回StepOutput"""
        return self._inner.execute_encoded_with_presentation(
            raw_input,
            ctx,
            include_presentation=include_presentation,
        )


class _CustomizedYscbModule(YscbModule):
    """特權任務YscbModule唯讀轉接器"""

    def __init__(self, inner: YscbModule, tasks: tuple[BoundTask, ...]) -> None:
        """入模組,任務集->綁唯讀->建構"""
        self._inner = inner
        self._tasks = tasks

    @property
    def module_id(self) -> ModuleId:
        """入self->讀模組ID->回ModuleId"""
        return self._inner.module_id

    def tasks(self) -> Sequence[BoundTask]:
        """入self->回特權任務->回序列"""
        return self._tasks

    def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入HostPath->取初始化鉤子->回Callable"""
        return self._inner.on_init(workspace_root)

    def on_start(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入HostPath->取啟動鉤子->回Callable"""
        return self._inner.on_start(workspace_root)


class CoreSystemModule(Module):
    """Tier0系統模組；弱引用綁內核統轄六群組"""

    id = "core"
    description = "YS-Codebase Core Microkernel"
    group_summaries = MappingProxyType(
        {
            "config": "Manage workspace and machine-local module configurations",
            "contributes": "Inspect and validate Contributes 2.0 extension points and payloads",
            "daemon": "Manage the background workspace warm daemon",
            "env": "Inspect, repair, and garbage-collect Tier 1 virtual environments",
            "file-lock": "Manage VFS readonly protection and OS readonly file locks",
            "fs": "Inspect and scan compiled logical file spaces and SQLite WAL cursors",
            "gitignore": "Preview and synchronize managed project://.gitignore rule blocks",
            "schema": "Inspect public module configuration and extension-point JSON Schemas",
            "uri": "Inspect, resolve, and verify Scheme B semantic URI mounts",
        }
    )
    groups = (
        DaemonTaskGroup,
        PackageTaskGroup,
        ConfigContributesTaskGroup,
        VfsReadonlyTaskGroup,
        SpaceGitignoreTaskGroup,
        EnvTaskGroup,
    )

    def __init__(self, kernel: Optional[SystemKernelPort] = None) -> None:
        """入內核->建基底弱引用->建構"""
        super().__init__()
        self._kernel_ref: Optional[weakref.ReferenceType[SystemKernelPort]] = (
            weakref.ref(kernel) if kernel is not None else None
        )

    @property
    def kernel(self) -> Optional[SystemKernelPort]:
        """入self->解弱引用->回選配Port"""
        return self._kernel_ref() if self._kernel_ref is not None else None

    @task(
        name="core.space.set_dynamic",
        summary="Register or update a dynamic logical space owned by the calling module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def set_dynamic_space(self, req: SetDynamicSpaceInput, ctx: TaskContext) -> bool:
        """入req,ctx->持鎖驗權寫空間->回bool"""
        _reject_cross_workspace_mutation("modify dynamic spaces")
        caller_mod = resolve_active_caller_module()
        if caller_mod is None or (caller_mod != CORE_MODULE_ID and caller_mod != req.owner):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller '{caller_mod}' cannot modify dynamic spaces owned by '{req.owner}'.",
            )
        if req.owner == CORE_MODULE_ID and caller_mod != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "External callers cannot overwrite 'core' spaces.")
        expected_sid = SpaceId(req.owner.value, req.name)
        if req.spec.space_id != expected_sid:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Dynamic space_id '{req.spec.space_id}' must match '{expected_sid}'.",
            )
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        changed = kernel.set_dynamic_space(req.owner, req.name, req.spec)
        if changed:
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=(str(expected_sid),)))
        return changed

    @task(
        name="core.space.clear_dynamic",
        summary="Remove one or all dynamic logical spaces owned by the calling module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def clear_dynamic_space(self, req: ClearDynamicSpaceInput, ctx: TaskContext) -> int:
        """入req,ctx->持鎖驗權清空間->回int"""
        _reject_cross_workspace_mutation("clear dynamic spaces")
        caller_mod = resolve_active_caller_module()
        if caller_mod is None or (caller_mod != CORE_MODULE_ID and caller_mod != req.owner):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller '{caller_mod}' cannot clear dynamic spaces owned by '{req.owner}'.",
            )
        if req.owner == CORE_MODULE_ID and caller_mod != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "External callers cannot clear 'core' spaces.")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        before_specs = {str(s.space_id): s for s in kernel.space_registry.list_spaces(owner=req.owner.value)}
        removed = kernel.clear_dynamic_spaces(req.owner, req.name)
        if removed > 0:
            if req.name is not None:
                cleared_ids: tuple[str, ...] = (str(SpaceId(req.owner.value, req.name)),)
            else:
                after_specs = {str(s.space_id): s for s in kernel.space_registry.list_spaces(owner=req.owner.value)}
                diff_ids = sorted(sid for sid, old_sp in before_specs.items() if after_specs.get(sid) != old_sp)
                cleared_ids = tuple(diff_ids) if diff_ids else tuple(sorted(before_specs.keys()))
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=cleared_ids))
        return removed

    @task(
        name="core.compile_contracts",
        summary="Validate manifest.json and compile tasks.index.json, config.schema.json, and contributes/_schema.json for a module source directory",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def compile_contracts(self, req: CompileContractsInput, ctx: TaskContext) -> CompileContractsOutput:
        """入req,ctx->隔離VFS定位源碼並委派內核編譯契約->回CompileContractsOutput"""
        raw_mid = require_pure_str(req.module_id, "CompileContractsInput.module_id", non_empty=True).strip()
        try:
            mid = ModuleId(raw_mid)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid module_id '{raw_mid}': {exc}",
            ) from exc
        raw_uri = require_pure_str(req.source_uri, "CompileContractsInput.source_uri").strip()
        target_uri_str = raw_uri if raw_uri else f"module.source://{mid.value}"
        try:
            parsed_uri = SemanticUri.parse(target_uri_str)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid source_uri '{target_uri_str}': {exc}",
            ) from exc
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        if parsed_uri.uses_module_placeholder:
            if caller_mod is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {parsed_uri}")
            parsed_uri = parsed_uri.bind_module(caller_mod)
        caller_vfs = kernel.scoped_vfs_for_module(caller_mod)
        src_hp = caller_vfs.try_get_physical_path(parsed_uri)
        if src_hp is None:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Source URI '{parsed_uri}' does not resolve to an accessible physical directory.",
            )
        return kernel.compile_module_source_contracts(mid, src_hp)

    @task(
        name="core.tasks.list",
        summary="List registered workspace tasks metadata",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def tasks_list(self, req: TasksListInput, ctx: TaskContext) -> JsonObject:
        """入req,ctx->依可選模組過濾並排序列出已註冊任務元資料->回JsonObject"""
        filter_mod: Optional[ModuleId] = None
        if req.module_id is not None:
            try:
                raw_mid = require_pure_str(req.module_id, "TasksListInput.module_id", non_empty=True).strip()
                filter_mod = ModuleId(raw_mid)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Invalid module_id '{req.module_id}': {exc}",
                ) from exc
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        items: list[JsonValue] = []
        for spec in sorted(kernel.list_route_specs(), key=lambda s: s.task_id.value):
            if filter_mod is not None and spec.task_id.module_id != filter_mod:
                continue
            cli_path_val: list[JsonValue] = list(spec.cli.command_path) if spec.cli is not None else []
            items.append(
                {
                    "task_id": spec.task_id.value,
                    "module_id": spec.task_id.module_id.value,
                    "cli_path": cli_path_val,
                    "exposure": spec.exposure.value,
                    "security": spec.security_tier.value,
                    "summary": spec.cli.summary if spec.cli is not None else "",
                }
            )
        return {
            "module_id": filter_mod.value if filter_mod is not None else None,
            "count": len(items),
            "tasks": items,
        }

    @task(
        name="core.space.list",
        summary="List compiled logical file spaces via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_spaces(self, req: SpaceListInput, ctx: TaskContext) -> tuple[SpaceSpec, ...]:
        """入req,ctx->過濾淨化->回SpaceSpec元組"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        all_specs = kernel.space_registry.list_spaces()
        target_specs = all_specs if req.owner is None else kernel.space_registry.list_spaces(owner=req.owner)
        return tuple(_filter_visible_space_specs_for_caller(target_specs, all_specs=all_specs, kernel=kernel))

    @task(
        name="core.space.status",
        summary="Inspect SQLite WAL generation, Merkle root, and consumer cursors for a space via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def get_space_status(self, req: SpaceStatusInput, ctx: TaskContext) -> SpaceStatusSnapshot:
        """入req,ctx->驗可見回快照->回快照"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        return _resolve_visible_space_status(kernel, req.space_id)

    @task(
        name="core.space.files",
        summary="Enumerate matched files inside a logical space via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_space_files(self, req: SpaceFilesInput, ctx: TaskContext) -> tuple[SpaceFileEntry, ...]:
        """入req,ctx->禁跨倉濾控制面->回元組"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot enumerate physical SpaceFileEntry records.")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        _ = _require_visible_space_spec(kernel, req.space_id)
        raw_entries = list(kernel.space_registry.iter_files(req.space_id, pattern=req.pattern))
        filtered, _cross = _filter_caller_space_entries(kernel, req.space_id, raw_entries)
        return tuple(filtered)

    @task(
        name="core.space.diff",
        summary="Read unacknowledged delta batch for a consumer cursor via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def diff_space(self, req: SpaceDiffInput, ctx: TaskContext) -> SpaceDiffBatch:
        """入req,ctx->驗權回差異->回SpaceDiffBatch"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        _ = _require_visible_space_spec(kernel, req.space_id)
        _verify_space_cursor_read_access(req.consumer)
        return _filter_caller_diff_batch(kernel, kernel.space_scanner.diff(req.space_id, req.consumer))

    @task(
        name="core.space.resolve_uri",
        summary="Resolve a space-relative SpacePath into a caller-validated SemanticUri via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def resolve_space_uri(self, req: SpaceResolveUriInput, ctx: TaskContext) -> SemanticUri:
        """入req,ctx->驗隔離轉URI->回SemanticUri"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        _ = _require_visible_space_spec(kernel, req.space_id)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
        resolved_hp = kernel.space_registry.resolve_file_path(req.space_id, req.rel_path)
        if not _is_space_file_visible_to_caller(kernel, resolved_hp, caller_mod, cross_ws):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller is not permitted to resolve reserved path '{req.rel_path}' in space '{req.space_id}'.",
            )
        resolved_uri = caller_vfs.resolve_caller_uri(str(resolved_hp), ctx.caller_cwd)
        _verify_uri_inspection_access(kernel, resolved_uri, resolved_hp, action="resolve")
        return resolved_uri

    @task(
        name="core.space.match_spaces",
        summary="List all compiled logical SpaceIds matching a caller-readable URI or path via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def match_spaces(self, req: SpaceMatchSpacesInput, ctx: TaskContext) -> tuple[SpaceId, ...]:
        """入req,ctx->隔離VFS配對->回SpaceId元組"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        clean_target = require_pure_str(req.target, "target", non_empty=True).strip()
        if cross_ws:
            if "://" not in clean_target:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Cross-workspace caller must pass a SemanticUri to 'core.space.match_spaces'.",
                )
            if SemanticUri.parse(clean_target).uses_module_placeholder:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Unbound module placeholder '@/' in cross-workspace URI: {clean_target}",
                )
        caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
        uri = caller_vfs.resolve_caller_uri(clean_target, ctx.caller_cwd)
        target_hp = caller_vfs.try_get_physical_path(uri)
        _verify_uri_inspection_access(kernel, uri, target_hp, action="match")
        if target_hp is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cannot match logical spaces against virtual URI without physical path: '{req.target}'.",
            )
        if not _is_space_file_visible_to_caller(kernel, target_hp, caller_mod, cross_ws):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Caller is not permitted to match reserved control-plane path.",
            )
        matched: list[SpaceId] = []
        all_specs = kernel.space_registry.list_spaces()
        for spec in all_specs:
            if spec.space_id.owner == "" or not _is_space_spec_visible_to_caller(spec, all_specs=all_specs, kernel=kernel):
                continue
            try:
                if kernel.space_registry.match_path(spec.space_id, target_hp).matched:
                    matched.append(spec.space_id)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                    continue
                raise
        matched.sort(key=lambda sid: str(sid))
        return tuple(matched)

    @task(
        name="core.space.scan",
        summary="Run incremental two-stage SQLite WAL scan via SDK with single-point space mutex",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def scan_space(self, req: SpaceScanInput, ctx: TaskContext) -> tuple[SpaceDiffBatch, ...]:
        """入req,ctx->持鎖增量掃描->回批次元組"""
        _reject_cross_workspace_mutation("scan workspace spaces")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        return _run_space_scan_batches(kernel, ctx, space_id=req.space_id, force=req.force)

    @task(
        name="core.space.reset_cursor",
        summary="Reset an owned consumer cursor for a logical space via SDK without touching snapshots",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def reset_space_cursor(self, req: SpaceResetCursorInput, ctx: TaskContext) -> int:
        """入req,ctx->持鎖清游標->回int"""
        _verify_space_cursor_owner_access(req.consumer, action="reset")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        resolved_id = _require_visible_space_spec(kernel, req.space_id).space_id
        return kernel.space_scanner.clean(resolved_id, consumer_id=req.consumer)

    @task(
        name="watcher",
        summary="Internal daemon watcher callback patching SpaceScanner and emitting core.space_updated",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def on_watcher_dirty(self, req: WatcherTriggerInput, ctx: TaskContext) -> None:
        """入req,ctx->持鎖追平補髒路徑->回None"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        changed_ids: list[str] = []
        if req.startup_catchup:
            for spec in kernel.space_registry.list_spaces():
                if not spec.watch or spec.space_id.name in ("gitignore", "readonly"):
                    continue
                batch = kernel.space_scanner.scan(spec.space_id, force=False, cancel_token=ctx.cancel_token)
                if batch.has_changes:
                    changed_ids.append(str(batch.space_id))
        elif req.changed_paths:
            dirty_hps: set[HostPath] = set()
            saw_symlink_or_unresolvable = False
            for raw_p in req.changed_paths:
                if not raw_p:
                    continue
                try:
                    if is_symlink_or_reparse(raw_p) or has_symlink_raw_path(raw_p):
                        saw_symlink_or_unresolvable = True
                        continue
                except OSError:
                    saw_symlink_or_unresolvable = True
                    continue
                try:
                    dirty_hps.add(HostPath(raw_p))
                except (OSError, RuntimeError):
                    saw_symlink_or_unresolvable = True
                except (ValueError, YscbError):
                    continue
            seen_changed: set[str] = set()
            if dirty_hps:
                for batch in kernel.space_scanner.patch_paths(frozenset(dirty_hps), cancel_token=ctx.cancel_token):
                    if batch.has_changes:
                        sid_s = str(batch.space_id)
                        if sid_s not in seen_changed:
                            seen_changed.add(sid_s)
                            changed_ids.append(sid_s)
            if saw_symlink_or_unresolvable:
                for spec in kernel.space_registry.list_spaces():
                    if not spec.watch or spec.space_id.name in ("gitignore", "readonly"):
                        continue
                    batch = kernel.space_scanner.scan(spec.space_id, force=False, cancel_token=ctx.cancel_token)
                    if batch.has_changes:
                        sid_s = str(batch.space_id)
                        if sid_s not in seen_changed:
                            seen_changed.add(sid_s)
                            changed_ids.append(sid_s)
        if changed_ids:
            ctx.emit(SPACE_UPDATED_EVENT, SpaceUpdatedEventPayload(spaces=tuple(changed_ids)))

    @task(
        name="core.config.on_changed",
        summary="Internal daemon config watcher callback reloading metadata, spaces, readonly, and gitignore",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def on_config_changed(self, req: ConfigChangedTriggerInput, ctx: TaskContext) -> None:
        """入req,ctx->持鎖避靜默重載->回None"""
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        if kernel.is_daemon_quiesced():
            return
        if kernel.has_running_daemon():
            _ = kernel.sync_gitignore_and_readonly()
            return
        changed = kernel.reload_config_only(req.changed_paths)
        _ = kernel.sync_gitignore_and_readonly()
        if changed:
            ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=tuple(str(p) for p in req.changed_paths)))

    @task(
        name="core.space.on_dynamic_mutated",
        summary="Refresh online daemon dynamic space registry from SQLite without restarting modules or core",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=_SPACE_MUTATION_LOCK,
    )
    def on_dynamic_space_mutated(self, ctx: TaskContext) -> tuple[str, ...]:
        """入ctx->持鎖刷動態空間->回str元組"""
        _verify_control_plane_mutation_access("refresh dynamic spaces")
        kernel = _resolve_bound_kernel(self, ctx.workspace_root)
        diff_spaces = kernel.refresh_dynamic_spaces_only()
        if diff_spaces:
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=diff_spaces))
        return diff_spaces

    def to_yscb_module(self) -> YscbModule:
        """入self->套特權轉接器->回YscbModule"""
        base_mod = super().to_yscb_module()
        customized: list[BoundTask] = []
        for bt in base_mod.tasks():
            tid_s = bt.task_id.value
            meta: TaskMetadata[object, object] = bt.metadata
            mut_scope = _MUTATION_SCOPE_BY_TASK.get(tid_s)
            if mut_scope is not None:
                meta = replace(meta, mutation_scope=mut_scope)
            if tid_s in _INTERNAL_TRIGGER_TASKS:
                meta = replace(meta, exposure=TaskExposure.INTERNAL_TRIGGER, cli=None)
            if meta is not bt.metadata:
                customized.append(_CustomizedBoundTask(bt, meta))
            else:
                customized.append(bt)
        wrapped = _CustomizedYscbModule(base_mod, tuple(customized))
        register_compiled_module_surface_meta(
            wrapped,
            aliases=tuple(type(self).aliases),
            description=type(self).description,
            group_summaries=type(self).group_summaries,
        )
        return wrapped
