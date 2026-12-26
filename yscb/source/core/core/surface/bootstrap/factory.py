"""職責邊界：跨六域組裝根，串接組態、VFS、空間、venv、套件引擎、派發器與Daemon；無Task或CLI解析。
信任等級：HostPath已驗；磁碟JSON、Tier1輸出與RPC不可信，防穿透驗Codec。
並發與I/O：鎖序_installer/_space_sync/child->_reload_lock（持鎖禁I/O）；三層檔鎖無環，Win附CREATE_NO_WINDOW。
"""

from __future__ import annotations

import inspect
import os
import sys
import threading
import uuid
import weakref
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Iterable, Iterator, Mapping, Optional, Sequence

import core.execution.daemon as _daemon
from core.execution.rpc import DaemonConnectionConfig, probe_daemon_endpoint
from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    DispatcherHostOptions,
    ModuleRuntimeServices,
    ProtectedModuleLoader,
    RuntimeDispatcher,
    TaskRouteSpec,
    YscbModule,
    bind_locale_getter_dialect,
    bind_locale_getter_owner,
    resolve_active_call_tree_id,
    resolve_vfs_access_policy,
    unbind_locale_getter_dialect,
    unbind_locale_getter_owner,
)
from core.filesystem.fs import resolve_contained_subpath
from core.filesystem.space import GitignoreMaterializer, SpaceRegistry, SpaceScanner, SpaceSpec
from core.filesystem.storage import ModuleDatabase
from core.filesystem.vfs import KernelVfs, ReadonlyPolicy, ScopedVfs, UriMountTable, VfsEchoGuard
from core.foundation import (
    CancellationToken,
    ErrorCode,
    FlightLogRouter,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    JsonValue,
    LocaleCatalog,
    ModuleId,
    NullProfiler,
    Profiler,
    ProfilerNodeSnapshot,
    ProfilerRingBuffer,
    SemanticUri,
    TaskId,
    YscbError,
    is_test_sandbox_active,
    read_flight_log_env,
    read_public_env_value,
    require_pure_bool,
)
from core.metadata.config import ConfigStore, ModuleManifest, SnapshotVault
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    ExtensionPointSpec,
    core_builtin_extension_points,
    is_control_plane_reserved_path,
)
import core.packaging.env as _env
import core.packaging.installer as _installer
from core.surface.cli import (
    CliKernelSession,
    IndexedTaskEntry,
    ModuleTasksIndex,
    WorkspaceTasksIndexCache,
    compile_tasks_index,
)
from core.surface.sdk import MigrationRequest, Module
from core.surface.sdk.advanced import (
    InMemoryModule,
    SdkCoreSessionHandle,
    lookup_compiled_module_contracts,
)
from core.surface.bootstrap.contract_compiler import (
    ContractsCompileRuntimeCache,
    Tier0OutputCacheEntry,
    resolve_task_presentation_impl,
    persist_core_disk_index_if_present,
    compile_module_source_contracts_impl,
    ensure_installed_tasks_indices_impl,
)
from core.surface.bootstrap.lazy_sessions import (
    DeferredDaemonOutcome,
    ChildKernelPool,
    DaemonConfigViewAdapter,
    LazySdkKernelPort,
    LazyCliKernelSession,
    open_sdk_child_dispatcher_pool,
)
from core.surface.bootstrap.provider_adapter import (
    filter_authorized_readonly_schemes,
    resolve_managed_env_dir_for_python,
    safe_aggregate_core,
    resolve_launcher_script_path,
    ModuleProviderAdapter,
    create_boot_module_provider,
    compute_peer_workspace_fingerprint,
    compute_config_and_contributes_fingerprint,
    load_daemon_connection_config,
    load_flight_log_config,
    coerce_extra_modules,
    discover_allowed_manifests_for_workspace,
    collect_active_env_specs_from_manifests,
    compute_tier0_code_fingerprint,
    build_daemon_spawner_for_workspace,
)
from core.surface.bootstrap.space_sync import (
    build_vfs_from_core_agg,
    sync_gitignore_and_readonly_impl,
    deliver_daemon_sync_pair,
    notify_dynamic_space_mutation,
    build_daemon_impl,
    spawn_background_daemon_impl,
    teardown_kernel_resources,
    ReentrantFileLockGuard,
    build_space_and_services_bundle,
    refresh_dynamic_spaces_bundle,
    prune_retired_mount_records_impl,
    invoke_internal_migration_impl,
    rebuild_locale_and_services_for_dialect,
)
from core.surface.bootstrap.system_contracts import (
    SystemKernelPort,
    bind_system_kernel,
    unbind_system_kernel,
    CompileContractsOutput,
)
from core.surface.bootstrap.system_module import CoreSystemModule


@dataclass(frozen=True, slots=True)
class _PendingDaemonSync:
    """延後Daemon恢復或重啟停機凍結指令"""
    quiesced: bool
    quiesce_epoch: Optional[int]
    core_restart: bool = False


def _capture_kernel_profiler_caller() -> Optional[str]:
    """入->擷呼叫檔行->回str?"""
    frame = inspect.currentframe()
    try:
        cur = frame.f_back if frame is not None else None
        if cur is not None:
            cur = cur.f_back
        if cur is None:
            return None
        fname = os.path.basename(cur.f_code.co_filename) or "<unknown>"
        return f"{fname}:{cur.f_lineno}"
    finally:
        del frame


class _KernelActiveProfiler:
    """雙階Profiler配接器；固定slots"""

    __slots__ = ("_init_profiler", "_svc_profiler")

    def __init__(self, init_profiler: Optional[Profiler] = None) -> None:
        """入prof->設雙階指標->回None"""
        self._init_profiler: Optional[Profiler] = init_profiler
        self._svc_profiler: Optional[Profiler] = None

    def bind_runtime_profiler(self, profiler: Profiler) -> None:
        """入prof->綁執行剖析->回None"""
        self._svc_profiler = profiler

    def finish_init(self) -> None:
        """入->清啟動指標->回None"""
        self._init_profiler = None

    def _target(self) -> Profiler:
        """入->取有效剖析器->回Profiler"""
        if self._init_profiler is not None:
            return self._init_profiler
        if self._svc_profiler is not None:
            return self._svc_profiler
        return NullProfiler()

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """入p/n->開絕對區間->回CtxMgr"""
        target = self._target()
        if isinstance(target, NullProfiler):
            return target.scope(path, name, caller=caller)
        eff_caller = caller if caller is not None else _capture_kernel_profiler_caller()
        return target.scope(path, name, caller=eff_caller)

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """入p/n->開相對區間->回CtxMgr"""
        target = self._target()
        if isinstance(target, NullProfiler):
            return target.scope_relative(path, name, caller=caller)
        eff_caller = caller if caller is not None else _capture_kernel_profiler_caller()
        return target.scope_relative(path, name, caller=eff_caller)

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """入tree->合併子樹->回None"""
        self._target().merge_subtree(subtree, mount_path=mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """入->取快照->回Snapshot"""
        return self._target().snapshot()

    def current_span_path(self) -> str:
        """入->讀span路徑->回str"""
        return self._target().current_span_path()


def _run_deferred_daemon_host(
    host_dir: HostPath,
    yscb_root: HostPath,
    yscb_script_path: Optional[HostPath],
    run_mode: bool,
    on_ready: Optional[Callable[[], None]],
    ttl_override_sec: Optional[float] = None,
) -> DeferredDaemonOutcome:
    """入p/mode->建核跑Daemon->回結果"""
    daemon_kernel = WorkspaceKernelFactory.create(
        host_dir,
        yscb_root,
        is_daemon_host=True,
        yscb_script_path=yscb_script_path,
        dialect=None,
    )
    ready_fired = False

    def _handle_ready() -> None:
        nonlocal ready_fired
        ready_fired = True
        if on_ready is not None:
            on_ready()

    try:
        daemon = daemon_kernel.build_daemon()
        rc = int(
            daemon.run_forever(
                ttl_override_sec=ttl_override_sec,
                console_mode=run_mode,
                ready_callback=_handle_ready,
            )
        )
        acquired_lock = ready_fired or daemon.snapshot_status().state != _daemon.DaemonRunState.BOOTING
        post_rc = rc if (ready_fired or not acquired_lock or rc != 0) else 1
        return DeferredDaemonOutcome(acquired_lock=acquired_lock, daemon_rc=rc, post_close_rc=post_rc)
    finally:
        daemon_kernel.close()


# Why: 組裝根集中串聯 VFS、Config、Contributes、EnvPool 與 RuntimeDispatcher，維持下層子系統零反向耦合。
class WorkspaceKernel(SystemKernelPort, CliKernelSession):
    """六域微內核；_reload_lock與交易/空間鎖護資源"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        is_daemon_host: bool,
        force_cold: bool,
        extra_modules: Sequence[YscbModule],
        yscb_script_path: Optional[HostPath],
        dialect: Optional[str] = None,
        extra_config_types: Mapping[ModuleId, type[object]] = MappingProxyType({}),
        extra_live_specs: Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]] = MappingProxyType({}),
        allow_deferred_daemon_console: bool = False,
        is_managed_child: bool = False,
        allow_auto_spawn: bool = True,
        inherit_host_env_locale: bool = True,
        raw_env_locale_override: Optional[str] = None,
        profiler: Optional[Profiler] = None,
    ) -> None:
        """入路徑/參數->驗特權組六域或回滾->回None或拋錯"""
        self._kernel_profiler = _KernelActiveProfiler(profiler)
        self._daemon_boot_id: str = uuid.uuid4().hex if is_daemon_host else ""
        self._profiler_ring_buffer: Optional[ProfilerRingBuffer] = (
            ProfilerRingBuffer(maxlen=512) if is_daemon_host else None
        )
        self._host_dir = host_dir
        self._yscb_root = yscb_root
        self._cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        self._is_daemon_host = is_daemon_host
        self._force_cold = bool(force_cold)
        self._has_extra_modules = bool(extra_modules)
        self._is_managed_child = bool(is_managed_child)
        self._inherit_host_env_locale = bool(inherit_host_env_locale) and not is_daemon_host
        self._yscb_script_path = yscb_script_path
        self._resolved_script_path = resolve_launcher_script_path(host_dir, yscb_script_path)
        self._dialect: Optional[str] = (
            None
            if is_daemon_host
            else (dialect.strip() if isinstance(dialect, str) and dialect.strip() else None)
        )
        self._raw_env_locale_override: Optional[str] = (
            None
            if is_daemon_host
            else (raw_env_locale_override.strip() if isinstance(raw_env_locale_override, str) else None)
        )

        def _get_locale() -> LocaleCatalog:
            return self._current_locale()

        self._locale_getter_fn: Callable[[], LocaleCatalog] = _get_locale
        self._extra_config_types: dict[ModuleId, type[object]] = dict(extra_config_types)
        self._live_specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = {
            CORE_MODULE_ID: core_builtin_extension_points(),
            **dict(extra_live_specs),
        }
        for ym_extra in extra_modules:
            m_cfg_t, m_ext_pts = lookup_compiled_module_contracts(ym_extra)
            if m_cfg_t is not None and ym_extra.module_id not in self._extra_config_types:
                self._extra_config_types[ym_extra.module_id] = m_cfg_t
            if m_ext_pts and ym_extra.module_id not in self._live_specs:
                self._live_specs[ym_extra.module_id] = m_ext_pts
        self._reload_lock = threading.RLock()
        self._refresh_depth_by_tid: dict[int, int] = {}
        self._installer_lock_guard = ReentrantFileLockGuard(
            self._cache_dir, 'tx_orchestrator.lock', timeout_sec=120.0
        )
        self._space_sync_lock_guard = ReentrantFileLockGuard(
            self._cache_dir, 'space_sync.lock', timeout_sec=30.0
        )
        self._deferred_quiesce_space_sync = False
        self._has_mount_table = False
        self._retired_mount_tables: list[UriMountTable] = []
        self._active_custom_mount_roots: tuple[HostPath, ...] = ()
        self._retired_custom_mount_roots: list[HostPath] = []
        self._closing = False
        self._closed = False
        self._built_daemons: list[weakref.ReferenceType[_daemon.WorkspaceDaemon]] = []
        self._allow_deferred_daemon_console = bool(allow_deferred_daemon_console)
        self._deferred_daemon_console_mode: Optional[bool] = None
        self._deferred_daemon_ttl_sec: Optional[float] = None
        self._pending_daemon_sync: Optional[_PendingDaemonSync] = None
        self._pending_dynamic_space_notify: bool = False
        self._post_close_exit_code: Optional[int] = None
        self._tier0_loaded_pkgs: list[str] = []
        self._tier0_output_cache: dict[ModuleId, Tier0OutputCacheEntry] = {}
        self._contracts_runtime_cache = ContractsCompileRuntimeCache()
        self._child_pool = ChildKernelPool(
            kernel_cls=WorkspaceKernel,
            kernel_type=WorkspaceKernel,
            reload_lock=self._reload_lock,
        )
        self._module_provider_opt: Optional[ModuleProviderAdapter] = None
        self._project_root: Optional[HostPath] = None
        self._project_root_disabled: bool = False
        self._applied_metadata_fp: str = ""
        self._applied_tier0_code_fp: str = ""
        self._last_notified_cfg_fp: str = ""
        self._extra_module_ids: frozenset[ModuleId] = frozenset(ym.module_id for ym in extra_modules)

        with self._kernel_profiler.scope_relative("Kernel/ConfigAndVfs"):
            self._config_store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
            self._flight_log_router = FlightLogRouter(
                resolve_contained_subpath(self._cache_dir, "logs"),
                config=load_flight_log_config(self._config_store),
                env=read_flight_log_env(),
                daemon_boot_id=self._daemon_boot_id,
            )
            try:
                self._snapshot_vault = SnapshotVault(host_dir=host_dir, yscb_root=yscb_root)
                self._readonly_policy = ReadonlyPolicy()
                self._echo_guard = VfsEchoGuard()
                self._env_pool = _env.ImmutableVenvPool(yscb_root=yscb_root, cache_dir=self._cache_dir)
                self._env_probe: Optional[_env.EnvHealthProbe] = None
                self._env_gc: Optional[_env.EnvGarbageCollector] = None
                self._package_engine: Optional[_installer.OfflinePackageEngine] = None

                manifests_map = self._discover_allowed_manifests()
                init_acc_policy = resolve_vfs_access_policy(self._config_store)
                init_auth_ro = filter_authorized_readonly_schemes(
                    init_acc_policy.extra_writable_schemes
                )
                self._contributes = ContributesAggregator(
                    yscb_root=yscb_root,
                    manifests=tuple(manifests_map.values()),
                    live_specs=self._live_specs,
                    authorized_readonly_schemes=init_auth_ro,
                )
                core_agg = safe_aggregate_core(self._contributes)
                self._rebuild_vfs_from_core_agg(core_agg)
            except BaseException:
                self._flight_log_router.close()
                self._kernel_profiler.finish_init()
                raise

        try:
            os.makedirs(str(resolve_contained_subpath(yscb_root, "storage.local", "core", "space")), exist_ok=True)
            with self._kernel_profiler.scope_relative("Kernel/SpaceDb"):
                self._space_db = ModuleDatabase(
                    self._kernel_vfs,
                    SemanticUri("storage.local", "core/space/state.db"),
                    profiler=self._kernel_profiler,
                )
        except BaseException:
            self._flight_log_router.close()
            self._kernel_profiler.finish_init()
            raise
        try:
            with self._kernel_profiler.scope_relative("Kernel/SpaceAndServices"):
                self._rebuild_space_and_services_locked(core_agg)
            initial_idx_map: dict[ModuleId, ModuleTasksIndex] = {}
            with self._kernel_profiler.scope_relative("Kernel/TasksIndex"):
                self._ensure_installed_tasks_indices_with_cache(
                    parsed_indices_out=initial_idx_map,
                    initial_manifests=manifests_map,
                )

            with self._kernel_profiler.scope_relative("Kernel/Dispatcher"):
                core_mod = CoreSystemModule(self).to_yscb_module()
                core_task_ids = frozenset(bt.task_id.value for bt in core_mod.tasks())
                all_in_mem = (core_mod, *extra_modules)
                self._output_types: dict[TaskId, object] = {
                    bt.task_id: bt.metadata.output_type
                    for ym in all_in_mem
                    for bt in ym.tasks()
                }
                self._module_provider = create_boot_module_provider(
                    yscb_root=yscb_root,
                    env_pool=self._env_pool,
                    core_route_specs=tuple(bt.route_spec for bt in core_mod.tasks()),
                    on_reload=self._on_provider_reloaded,
                    host_dir=host_dir,
                    initial_tasks_indices=initial_idx_map,
                    initial_manifests=manifests_map,
                )
                self._module_provider_opt = self._module_provider
                self._applied_metadata_fp = self._compute_metadata_state_fingerprint_locked()
                if not (force_cold and not is_daemon_host):
                    self._applied_tier0_code_fp = compute_tier0_code_fingerprint(self._yscb_root, manifests_map)
                    self._last_notified_cfg_fp = self.config_and_contributes_fingerprint()
                spawner = (
                    None
                    if (force_cold and not is_daemon_host)
                    else build_daemon_spawner_for_workspace(self._host_dir, self._cache_dir, self._resolved_script_path)
                )
                daemon_cfg = load_daemon_connection_config(self._config_store)
                conn_cfg = DaemonConnectionConfig(
                    enabled=(not is_daemon_host and not force_cold and daemon_cfg.enabled),
                    auto_spawn=(
                        not is_daemon_host
                        and not force_cold
                        and daemon_cfg.enabled
                        and daemon_cfg.auto_spawn
                        and bool(allow_auto_spawn)
                        and spawner is not None
                        and spawner.can_spawn_in_environment()
                    ),
                    strict_hot_dispatch=(
                        not is_daemon_host
                        and not force_cold
                        and daemon_cfg.strict_hot_dispatch
                    ),
                )
                self._spawner: Optional[_daemon.SingleFlightDaemonSpawner] = spawner
                self._dispatcher = RuntimeDispatcher(
                    workspace_root=yscb_root,
                    cache_dir=self._cache_dir,
                    module_provider=self._module_provider,
                    options=DispatcherHostOptions(
                        config_view=DaemonConfigViewAdapter(self),
                        daemon_spawner=spawner,
                        connection_config=conn_cfg,
                        is_daemon_host=is_daemon_host,
                        child_dispatcher_factory=self._resolve_child_dispatcher,
                        peer_cache_dir_resolver=lambda peer_ws: resolve_contained_subpath(peer_ws, DEFAULT_CACHE_DIRNAME),
                        owns_child_dispatchers=False,
                        is_managed_child=self._is_managed_child,
                        in_memory_modules=all_in_mem,
                        module_services_factory=self._resolve_module_services,
                        worker_host_dir=host_dir,
                        env_lease_acquire=self._acquire_env_lease,
                        env_touch_used=self._touch_env_used_for_python,
                        flight_log_router=self._flight_log_router,
                        daemon_boot_id=self._daemon_boot_id,
                        profiler_ring_buffer=self._profiler_ring_buffer,
                        on_post_call_sync=self.flush_pending_daemon_sync,
                    ),
                )
                bind_locale_getter_owner(self._dispatcher, self._locale_getter_fn)
                self._persist_core_disk_index_if_present(expected_task_ids=core_task_ids)
                if not self._is_managed_child:
                    bind_system_kernel(yscb_root, self)
        except BaseException:
            unbind_locale_getter_dialect(self._locale_getter_fn)
            self._space_db.close()
            self._flight_log_router.close()
            raise
        finally:
            self._kernel_profiler.finish_init()

    def _acquire_env_lease(self, venv_python: HostPath) -> Optional[Callable[[], None]]:
        """入py->取venv租約->回回呼?"""
        lease = _env.acquire_env_lease_for_python(self._env_pool, venv_python)
        return lease.release if lease is not None else None

    def _touch_env_used_for_python(self, venv_python: HostPath) -> None:
        """入py->刷venv時戳->回None"""
        env_dir = resolve_managed_env_dir_for_python(self._yscb_root, venv_python)
        if env_dir is not None:
            _env.touch_env_last_used(env_dir)

    def _rebuild_vfs_from_core_agg(self, core_agg: AggregatedContributes) -> None:
        """入貢獻->建掛載與VfsHub->回None"""
        prev_mt = self._mount_table if self._has_mount_table else None
        prev_roots = self._active_custom_mount_roots if self._has_mount_table else ()
        rebuilt = build_vfs_from_core_agg(
            self._host_dir,
            self._yscb_root,
            self._config_store,
            core_agg,
            readonly_policy=self._readonly_policy,
            echo_guard=self._echo_guard,
        )
        self._project_root = rebuilt.project_root
        self._project_root_disabled = rebuilt.project_root_disabled
        self._active_custom_mount_roots = rebuilt.active_custom_mount_roots
        self._mount_table = rebuilt.mount_table
        self._has_mount_table = True
        if prev_mt is not None:
            self._retired_mount_tables.append(prev_mt)
            if len(self._retired_mount_tables) > 32:
                del self._retired_mount_tables[:-32]
        for old_r in prev_roots:
            if all(x.comparison_key != old_r.comparison_key for x in self._retired_custom_mount_roots):
                self._retired_custom_mount_roots.append(old_r)
        if len(self._retired_custom_mount_roots) > 64:
            del self._retired_custom_mount_roots[:-64]
        self._authorized_readonly_schemes = rebuilt.authorized_readonly_schemes
        self._vfs_hub = rebuilt.vfs_hub
        self._kernel_vfs = rebuilt.kernel_vfs

    def _rebuild_space_and_services_locked(self, core_agg: AggregatedContributes) -> None:
        """入貢獻->持鎖建空間與工廠->回None"""
        bundle = build_space_and_services_bundle(
            host_dir=self._host_dir,
            yscb_root=self._yscb_root,
            config_store=self._config_store,
            contributes=self._contributes,
            core_agg=core_agg,
            vfs_hub=self._vfs_hub,
            kernel_vfs=self._kernel_vfs,
            space_db=self._space_db,
            authorized_readonly_schemes=self._authorized_readonly_schemes,
            readonly_policy=self._readonly_policy,
            is_reserved_path_fn=self.is_reserved_control_plane_path,
            dialect=(None if self._is_daemon_host else self._dialect),
            raw_env_locale=self._effective_raw_env_locale(),
            locale_getter_fn=self._locale_getter_fn,
            kernel_profiler=self._kernel_profiler,
        )
        self._space_registry = bundle.space_registry
        self._gitignore = bundle.gitignore
        self._package_engine = None
        self._locale = bundle.locale
        self._sync_bound_locale_dialect_locked()
        self._svc_factory = bundle.svc_factory
        self._kernel_profiler.bind_runtime_profiler(self._svc_factory(CORE_MODULE_ID).profiler)
        self._space_scanner = bundle.space_scanner

    def _is_closed_or_closing(self) -> bool:
        """入->讀關閉或關閉中旗標->回bool"""
        return self._closed or self._closing

    def _read_dialect_override(self) -> tuple[Optional[str], Optional[str]]:
        """入->讀非Daemon宿主之方言與環境語系覆寫->回tuple"""
        if self._is_daemon_host:
            return (None, None)
        return (self._dialect, self._raw_env_locale_override)

    def _reap_expired_retired_children(self) -> None:
        """入->取過期鎖外關->回None"""
        self._child_pool.reap_expired(self._is_closed_or_closing)

    def _resolve_child_dispatcher(self, peer_ws: HostPath) -> RuntimeDispatcher:
        """入peer->複用或建子核->回派發器或拋錯"""
        return self._child_pool.resolve_child(
            peer_ws,
            parent_yscb_root=self._yscb_root,
            parent_dispatcher=self._dispatcher,
            is_daemon_host=self._is_daemon_host,
            yscb_script_path=self._yscb_script_path,
            inherit_host_env_locale=self._inherit_host_env_locale,
            is_closed_fn=self._is_closed_or_closing,
            read_dialect_override_fn=self._read_dialect_override,
        )

    def _resolve_module_services(self, module_id: ModuleId) -> ModuleRuntimeServices:
        """入mid->鎖外建服務->回服務"""
        with self._reload_lock:
            factory = self._svc_factory
        return factory(module_id)

    def _current_locale(self) -> LocaleCatalog:
        """入->讀_locale->回語系"""
        return self._locale

    def resolve_module_config_type(self, module_id: ModuleId) -> Optional[type[object]]:
        """入mid->查組態型別->回type?"""
        return self._extra_config_types.get(module_id)

    def _effective_raw_env_locale(self) -> Optional[str]:
        """入->解析環境語系->回str?"""
        if self._is_daemon_host or not self._inherit_host_env_locale or self._raw_env_locale_override is not None:
            return self._raw_env_locale_override or None
        return read_public_env_value("YSCB_LOCALE")

    def _sync_bound_locale_dialect_locked(self) -> None:
        """入->持鎖同步方言->回None"""
        if self._closed or self._closing:
            return
        eff_inherit = (not self._is_daemon_host) and self._inherit_host_env_locale
        bind_locale_getter_dialect(
            self._locale_getter_fn,
            self._yscb_root,
            self._dialect,
            is_daemon_host=self._is_daemon_host,
            register_cold_root=((not self._is_daemon_host) and (not self._is_managed_child) and self._inherit_host_env_locale),
            inherit_host_env_locale=eff_inherit,
            raw_env_locale_override=self._raw_env_locale_override,
        )

    def apply_caller_dialect(
        self,
        dialect: Optional[str],
        raw_env_locale: Optional[str] = None,
    ) -> None:
        """入方言->重建語系與服務->回None"""
        if self._is_daemon_host:
            return
        norm_dial = dialect.strip() if isinstance(dialect, str) and dialect.strip() else None
        norm_raw = raw_env_locale.strip() if isinstance(raw_env_locale, str) else None
        with self._reload_lock:
            if self._closed or self._closing:
                return
            self._dialect = norm_dial
            self._raw_env_locale_override = norm_raw
            self._locale, self._svc_factory = rebuild_locale_and_services_for_dialect(
                host_dir=self._host_dir,
                yscb_root=self._yscb_root,
                config_store=self._config_store,
                contributes=self._contributes,
                vfs_hub=self._vfs_hub,
                dialect=self._dialect,
                raw_env_locale=self._effective_raw_env_locale(),
                locale_getter_fn=self._locale_getter_fn,
            )
            self._sync_bound_locale_dialect_locked()
            self._kernel_profiler.bind_runtime_profiler(self._svc_factory(CORE_MODULE_ID).profiler)

    def consume_post_close_exit_code(self) -> Optional[int]:
        """入->取清退出碼->回int?"""
        rc = self._post_close_exit_code
        self._post_close_exit_code = None
        return rc

    def _evict_cached_tier0_output_pkgs_locked(self) -> None:
        """入->清Tier0卸包->回None"""
        self._tier0_output_cache.clear()
        while self._tier0_loaded_pkgs:
            pkg = self._tier0_loaded_pkgs.pop()
            ProtectedModuleLoader.cleanup_package(pkg)

    def is_reserved_control_plane_path(
        self,
        hp: HostPath,
        *,
        owner: Optional[str] = None,
        allow_any_module_storage: bool = False,
    ) -> bool:
        """入hp->判控制面路徑->回bool"""
        owner_auth = self._authorized_readonly_schemes.get(owner, frozenset()) if owner else frozenset()
        return is_control_plane_reserved_path(
            hp,
            yscb_root=self._yscb_root,
            host_dir=self._host_dir,
            project_root=self._project_root,
            project_root_disabled=self._project_root_disabled,
            owner=owner,
            allow_any_module_storage=allow_any_module_storage,
            authorized_schemes=owner_auth,
        )

    @property
    def is_closed(self) -> bool:
        """入->讀_closed->回bool"""
        return self._closed

    @property
    def is_closing(self) -> bool:
        """入->讀關閉中->回bool"""
        return self._closing or self._closed

    @property
    def is_managed_child(self) -> bool:
        """入->讀子核旗標->回bool"""
        return self._is_managed_child

    @property
    def is_daemon_host(self) -> bool:
        """入->讀宿主旗標->回bool"""
        return self._is_daemon_host

    @property
    def is_force_cold(self) -> bool:
        """入->讀冷跑旗標->回bool"""
        return self._force_cold

    @property
    def has_extra_modules(self) -> bool:
        """入->讀額外模組->回bool"""
        return self._has_extra_modules

    @property
    def host_dir(self) -> HostPath:
        """入->讀宿主根->回HostPath"""
        return self._host_dir

    @property
    def yscb_root(self) -> HostPath:
        """入->讀控制根->回HostPath"""
        return self._yscb_root

    @property
    def cache_dir(self) -> HostPath:
        """入->讀快取根->回HostPath"""
        return self._cache_dir

    @property
    def config_store(self) -> ConfigStore:
        """入->讀組態庫->回CfgStore"""
        return self._config_store

    @property
    def snapshot_vault(self) -> SnapshotVault:
        """入->讀快照庫->回Vault"""
        return self._snapshot_vault

    @property
    def contributes_aggregator(self) -> ContributesAggregator:
        """入->讀聚合器->回聚合器"""
        return self._contributes

    @property
    def mount_table(self) -> UriMountTable:
        """入->持鎖讀掛載->回掛載表"""
        with self._reload_lock:
            return self._mount_table

    @property
    def readonly_policy(self) -> ReadonlyPolicy:
        """入->讀唯讀策略->回策略"""
        return self._readonly_policy

    @property
    def echo_guard(self) -> VfsEchoGuard:
        """入->讀回聲守衛->回守衛"""
        return self._echo_guard

    @property
    def kernel_vfs(self) -> KernelVfs:
        """入->持鎖讀VFS->回Vfs"""
        with self._reload_lock:
            return self._kernel_vfs

    def scoped_vfs_for_module(self, module_id: Optional[ModuleId]) -> ScopedVfs:
        """入mid->持鎖取VFS->回ScopedVfs"""
        target_mod = module_id if module_id is not None else ModuleId("project")
        with self._reload_lock:
            return self._vfs_hub.for_module(target_mod)

    @property
    def space_registry(self) -> SpaceRegistry:
        """入->持鎖讀空間->回空間表"""
        with self._reload_lock:
            return self._space_registry

    @property
    def space_scanner(self) -> SpaceScanner:
        """入->持鎖讀掃描->回掃描器"""
        with self._reload_lock:
            return self._space_scanner

    @property
    def gitignore_materializer(self) -> GitignoreMaterializer:
        """入->持鎖讀物化->回物化器"""
        with self._reload_lock:
            return self._gitignore

    @property
    def env_pool(self) -> _env.ImmutableVenvPool:
        """入->讀環境池->回環境池"""
        return self._env_pool

    @property
    def env_probe(self) -> _env.EnvHealthProbe:
        """入->按需建探測器->回探測器"""
        if self._env_probe is None:
            self._env_probe = _env.EnvHealthProbe(self._env_pool)
        return self._env_probe

    @property
    def env_gc(self) -> _env.EnvGarbageCollector:
        """入->按需建回收器->回回收器"""
        if self._env_gc is None:
            self._env_gc = _env.EnvGarbageCollector(self._env_pool)
        return self._env_gc

    @property
    def package_engine(self) -> _installer.OfflinePackageEngine:
        """入->持鎖按需建置套件引擎->回引擎"""
        with self._reload_lock:
            if self._package_engine is None:
                self._package_engine = _installer.OfflinePackageEngine(
                    host_dir=self._host_dir,
                    yscb_root=self._yscb_root,
                    config_store=self._config_store,
                    snapshot_vault=self._snapshot_vault,
                    env_pool=self._env_pool,
                    vfs=self._kernel_vfs,
                )
            return self._package_engine

    @property
    def module_provider(self) -> ModuleProviderAdapter:
        """入->讀提供者->回配接器"""
        return self._module_provider

    @property
    def dispatcher(self) -> RuntimeDispatcher:
        """入->讀派發器->回派發器"""
        return self._dispatcher

    def resolve_task_output_type(self, task_id: TaskId) -> Optional[object]:
        """入tid->查輸出型別->回object?"""
        return self._output_types.get(task_id)

    def resolve_task_presentation(
        self,
        task_entry: IndexedTaskEntry,
        raw_value: JsonValue,
        *,
        render_human: bool,
    ) -> tuple[Optional[str], Optional[int]]:
        """入t/v->解碼排版->回tuple"""
        return resolve_task_presentation_impl(
            self._yscb_root,
            self._module_provider,
            self._output_types,
            task_entry,
            raw_value,
            render_human=render_human,
            reload_lock=self._reload_lock,
            is_closed_fn=self._is_closed_or_closing,
            tier0_output_cache=self._tier0_output_cache,
            tier0_loaded_pkgs=self._tier0_loaded_pkgs,
        )

    def list_route_specs(self) -> Sequence[TaskRouteSpec]:
        """入->列路由->回Sequence"""
        return self._dispatcher.list_route_specs()

    def _persist_core_disk_index_if_present(self, *, expected_task_ids: Optional[frozenset[str]] = None) -> None:
        """入->寫core索引->回None"""
        persist_core_disk_index_if_present(self._yscb_root, expected_task_ids=expected_task_ids)

    def compile_module_source_contracts(
        self,
        module_id: ModuleId,
        source_dir: HostPath,
    ) -> CompileContractsOutput:
        """入模組ID與源碼路徑->驗證manifest.json並隔離編譯三份靜態契約->回CompileContractsOutput"""
        return compile_module_source_contracts_impl(
            self._yscb_root,
            self._env_pool,
            self._discover_allowed_manifests,
            module_id,
            source_dir,
            runtime_cache=self._contracts_runtime_cache,
            cache_lock=self._reload_lock,
        )

    def _ensure_installed_tasks_indices_with_cache(
        self,
        module_ids: Optional[Iterable[ModuleId]] = None,
        *,
        parsed_indices_out: Optional[dict[ModuleId, ModuleTasksIndex]] = None,
        initial_manifests: Optional[Mapping[ModuleId, ModuleManifest]] = None,
    ) -> None:
        """入m->補索引Schema並選填回寫已解析索引->回None"""
        synthesized_any_schema = ensure_installed_tasks_indices_impl(
            self._yscb_root,
            self._config_store,
            self._env_pool,
            self._discover_allowed_manifests,
            reload_lock=self._reload_lock,
            is_closed_fn=self._is_closed_or_closing,
            module_ids=module_ids,
            parsed_indices_out=parsed_indices_out,
            initial_manifests=initial_manifests,
        )
        if synthesized_any_schema:
            with self._reload_lock:
                if not self._closed and not self._closing:
                    self._config_store.reload()
                    fresh_mfs = self._discover_allowed_manifests()
                    fresh_auth_ro = filter_authorized_readonly_schemes(
                        resolve_vfs_access_policy(self._config_store).extra_writable_schemes
                    )
                    self._contributes = ContributesAggregator(
                        yscb_root=self._yscb_root,
                        manifests=tuple(fresh_mfs.values()),
                        live_specs=self._live_specs,
                        authorized_readonly_schemes=fresh_auth_ro,
                    )
                    core_agg = safe_aggregate_core(self._contributes)
                    self._rebuild_vfs_from_core_agg(core_agg)
                    self._rebuild_space_and_services_locked(core_agg)

    def ensure_installed_tasks_indices(self, module_ids: Optional[Iterable[ModuleId]] = None) -> None:
        """入m->補索引Schema->回None"""
        self._ensure_installed_tasks_indices_with_cache(module_ids=module_ids)

    def _discover_allowed_manifests(self) -> dict[ModuleId, ModuleManifest]:
        """入->白名單濾清單->回dict"""
        return discover_allowed_manifests_for_workspace(
            self._host_dir,
            self._yscb_root,
            self._extra_module_ids,
        )

    def discover_installed_manifests(self) -> Mapping[ModuleId, ModuleManifest]:
        """入->包唯讀清單->回Mapping"""
        return MappingProxyType(self._discover_allowed_manifests())

    def collect_active_env_specs(self) -> tuple[_env.EnvSpec, ...]:
        """入->去重環境規格->回tuple"""
        return collect_active_env_specs_from_manifests(self._discover_allowed_manifests())

    def _compute_metadata_state_fingerprint_locked(self) -> str:
        """入->組狀態指紋->回str"""
        evicted_part = ",".join(sorted(m.value for m in self._module_provider_opt.pending_evicted)) if self._module_provider_opt is not None else ""
        return f"{self._config_store.fingerprint()}|{compute_peer_workspace_fingerprint(self._host_dir, self._yscb_root)}|{evicted_part}"

    def _compute_tier0_code_fingerprint(self) -> str:
        """入->雜湊Tier0碼->回str"""
        return compute_tier0_code_fingerprint(self._yscb_root, self._discover_allowed_manifests())

    def _refresh_kernel_components_locked(self, *, clear_tier0_output_cache: bool) -> None:
        """入f->持鎖重載組件->回None"""
        if clear_tier0_output_cache:
            self._evict_cached_tier0_output_pkgs_locked()
        self._contracts_runtime_cache.clear()
        if self._module_provider_opt is not None:
            self._module_provider_opt.invalidate_cache()
        self._config_store.reload()
        manifests_map = self._discover_allowed_manifests()
        ref_acc_policy = resolve_vfs_access_policy(self._config_store)
        ref_auth_ro = filter_authorized_readonly_schemes(
            ref_acc_policy.extra_writable_schemes
        )
        self._contributes.reload(
            manifests=tuple(manifests_map.values()),
            live_specs=self._live_specs,
            authorized_readonly_schemes=ref_auth_ro,
        )
        core_agg = safe_aggregate_core(self._contributes)
        self._rebuild_vfs_from_core_agg(core_agg)
        self._rebuild_space_and_services_locked(core_agg)
        self._applied_metadata_fp = self._compute_metadata_state_fingerprint_locked()
        self._applied_tier0_code_fp = self._compute_tier0_code_fingerprint()

    def _is_current_thread_refreshing_locked(self) -> bool:
        """入->查重整中->回bool"""
        return self._refresh_depth_by_tid.get(threading.get_ident(), 0) > 0

    @contextmanager
    def _kernel_refresh_guard(self) -> Iterator[None]:
        """入->防遞迴重載->回CtxMgr"""
        tid_num = threading.get_ident()
        with self._reload_lock:
            self._refresh_depth_by_tid[tid_num] = self._refresh_depth_by_tid.get(tid_num, 0) + 1
        try:
            yield
        finally:
            with self._reload_lock:
                rem = self._refresh_depth_by_tid.get(tid_num, 1) - 1
                if rem <= 0:
                    self._refresh_depth_by_tid.pop(tid_num, None)
                else:
                    self._refresh_depth_by_tid[tid_num] = rem

    @contextmanager
    def installer_transaction_lock(self, cancel_token: Optional[CancellationToken] = None) -> Iterator[None]:
        """入tok->取tx排他鎖->回CtxMgr"""
        with self._installer_lock_guard.acquire(cancel_token=cancel_token):
            yield

    def _on_provider_reloaded(self) -> None:
        """入->驗指紋刷新->回None"""
        with self._reload_lock:
            if self._closed or self._closing or self._is_current_thread_refreshing_locked():
                return
        with self._kernel_refresh_guard():
            with self._reload_lock:
                if self._closed or self._closing:
                    return
                cur_t0_fp = self._compute_tier0_code_fingerprint()
                if self._applied_tier0_code_fp and cur_t0_fp != self._applied_tier0_code_fp:
                    self._evict_cached_tier0_output_pkgs_locked()
                self._applied_tier0_code_fp = cur_t0_fp
                if self._compute_metadata_state_fingerprint_locked() != self._applied_metadata_fp:
                    self._refresh_kernel_components_locked(clear_tier0_output_cache=False)

    def is_daemon_quiesced(self) -> bool:
        """入->判宿主靜默->回bool"""
        return bool(self._is_daemon_host and self._dispatcher.reload_gate.is_globally_quiesced())

    def on_config_view_reload_requested(self) -> None:
        """入->延後或重載->回None"""
        if self.is_daemon_quiesced():
            with self._reload_lock:
                self._deferred_quiesce_space_sync = True
            return
        with self._reload_lock:
            if self._closed or self._closing:
                return
            if self._is_current_thread_refreshing_locked():
                self._config_store.reload()
                return
        with self._kernel_refresh_guard():
            need_sync = False
            with self._reload_lock:
                if self._closed or self._closing:
                    return
                if self.is_daemon_quiesced():
                    self._deferred_quiesce_space_sync = True
                    return
                self._config_store.reload()
                need_sync = self._deferred_quiesce_space_sync
                self._deferred_quiesce_space_sync = False
                if self._compute_metadata_state_fingerprint_locked() != self._applied_metadata_fp:
                    self._refresh_kernel_components_locked(clear_tier0_output_cache=False)
                    need_sync = True
            if need_sync and not self._closed and not self._closing:
                _ = self.sync_gitignore_and_readonly()
            self._reap_expired_retired_children()

    def has_running_daemon(self) -> bool:
        """入->查運行Daemon->回bool"""
        with self._reload_lock:
            refs = list(self._built_daemons)
        return any(
            (d := ref()) is not None and d.snapshot_status().state not in (_daemon.DaemonRunState.BOOTING, _daemon.DaemonRunState.STOPPED)
            for ref in refs
        )

    def refresh_dynamic_spaces_only(self) -> tuple[str, ...]:
        """入->重建空間算差異->回tuple或拋錯"""
        with self._kernel_refresh_guard():
            with self._reload_lock:
                if self._closed:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                if self._closing:
                    return ()
                res = refresh_dynamic_spaces_bundle(
                    prev_space_registry=self._space_registry,
                    contributes=self._contributes,
                    kernel_vfs=self._kernel_vfs,
                    space_db=self._space_db,
                    authorized_readonly_schemes=self._authorized_readonly_schemes,
                    readonly_policy=self._readonly_policy,
                    is_reserved_path_fn=self.is_reserved_control_plane_path,
                    kernel_profiler=self._kernel_profiler,
                )
                self._space_registry = res.space_registry
                self._space_scanner = res.space_scanner
                self._gitignore = res.gitignore
                diff_ids = res.diff_ids
            _ = self.sync_gitignore_and_readonly()
            return diff_ids

    def config_and_contributes_fingerprint(self) -> str:
        """入->算組態指紋->回str"""
        return compute_config_and_contributes_fingerprint(
            self._host_dir,
            self._yscb_root,
            self._config_store.fingerprint(),
        )

    def reload_config_only(self, changed_paths: Sequence[str] = ()) -> bool:
        """入p->刷新組態->回bool或拋錯"""
        with self._kernel_refresh_guard():
            with self._reload_lock:
                if self._closed:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                if self._closing:
                    return False
                self._refresh_kernel_components_locked(clear_tier0_output_cache=False)
                cur_cfg_fp = self.config_and_contributes_fingerprint()
                meta_changed = cur_cfg_fp != self._last_notified_cfg_fp
                self._last_notified_cfg_fp = cur_cfg_fp
            disp_changed = self._dispatcher.reload_config_and_contributes(
                changed_paths=tuple(str(p) for p in changed_paths),
                emit_event=False,
            )
            self._reap_expired_retired_children()
            return bool(disp_changed or meta_changed)

    def evict_local_modules_before_remove(self, modules: Sequence[ModuleId]) -> None:
        """入m->預驅逐卸載->回None或拋錯"""
        with self._reload_lock:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
        targets = frozenset(m for m in modules if m != CORE_MODULE_ID)
        if not targets:
            return
        _ = self._module_provider.list_modules()
        self._module_provider.set_pending_evicted(targets)
        try:
            self._dispatcher.reload_affected_modules(targets)
        finally:
            self._module_provider.set_pending_evicted(frozenset())

    def reload_workspace_metadata(self) -> None:
        """入->重建全組件->回None或拋錯"""
        with self._kernel_refresh_guard():
            with self._reload_lock:
                if self._closed or self._closing:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                self._refresh_kernel_components_locked(clear_tier0_output_cache=True)
            self._dispatcher.reload_affected_modules(frozenset())
            self._reap_expired_retired_children()

    def schedule_post_close_daemon_sync(
        self,
        *,
        quiesced: bool,
        quiesce_epoch: Optional[int],
        core_restart: bool = False,
    ) -> None:
        """入p->持鎖排同步->回None"""
        with self._reload_lock:
            prev = self._pending_daemon_sync
            if prev is None:
                self._pending_daemon_sync = _PendingDaemonSync(
                    quiesced=quiesced,
                    quiesce_epoch=quiesce_epoch,
                    core_restart=core_restart,
                )
            else:
                self._pending_daemon_sync = _PendingDaemonSync(
                    quiesced=(prev.quiesced or quiesced),
                    quiesce_epoch=(quiesce_epoch if (quiesced and quiesce_epoch is not None) else prev.quiesce_epoch),
                    core_restart=(prev.core_restart or core_restart),
                )

    def _deliver_daemon_sync_pair(self, pending_sync: _PendingDaemonSync) -> None:
        """入s->發停機恢復重載->回None"""
        deliver_daemon_sync_pair(
            self._cache_dir,
            self._yscb_root,
            quiesced=pending_sync.quiesced,
            quiesce_epoch=pending_sync.quiesce_epoch,
            core_restart=pending_sync.core_restart,
        )

    def flush_pending_daemon_sync(self) -> None:
        """入->鎖外派同步->回None"""
        with self._reload_lock:
            pending_sync = self._pending_daemon_sync
            self._pending_daemon_sync = None
            notify_space = self._pending_dynamic_space_notify
            self._pending_dynamic_space_notify = False
        if pending_sync is not None:
            self._deliver_daemon_sync_pair(pending_sync)
        if notify_space:
            self._notify_dynamic_space_mutation()

    def rebuild_tasks_index_cache(self) -> None:
        """入->重建索引快取->回None"""
        self._persist_core_disk_index_if_present()
        core_idx = compile_tasks_index(CoreSystemModule)
        cache = WorkspaceTasksIndexCache(self._yscb_root, builtin_indices=(core_idx,), host_dir=self._host_dir)
        _ = cache.load_all(force_rebuild=True)

    def _notify_dynamic_space_mutation(self) -> None:
        """入->發空間RPC->回None"""
        if self._is_daemon_host or self.has_running_daemon():
            return
        if notify_dynamic_space_mutation(self._cache_dir, self._host_dir, self._yscb_root):
            with self._reload_lock:
                if not self._closed:
                    self._pending_dynamic_space_notify = True

    def _schedule_or_notify_dynamic_space_mutation(self) -> None:
        """入->即發或排鉤->回None"""
        if self._is_daemon_host or self.has_running_daemon() or resolve_active_call_tree_id() is None:
            self._notify_dynamic_space_mutation()
            return
        with self._reload_lock:
            if not self._closed:
                self._pending_dynamic_space_notify = True

    def set_dynamic_space(self, owner: ModuleId, name: str, spec: SpaceSpec) -> bool:
        """入p->空間鎖寫入同步->回bool或拋錯"""
        with self.space_sync_guard():
            with self._reload_lock:
                if self._closed or (self._closing and self._dispatcher.active_turn_count == 0):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                changed = self._space_registry.set_dynamic_space(owner, name, spec)
            if changed:
                _ = self.sync_gitignore_and_readonly()
        if changed:
            self._schedule_or_notify_dynamic_space_mutation()
        return changed

    def clear_dynamic_spaces(self, owner: ModuleId, name: Optional[str] = None, *, sync: bool = True) -> int:
        """入p->空間鎖清除同步->回int或拋錯"""
        with self.space_sync_guard():
            with self._reload_lock:
                if self._closed or (self._closing and self._dispatcher.active_turn_count == 0):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                if name is not None:
                    removed = 1 if self._space_registry.remove_dynamic_space(owner, name) else 0
                else:
                    removed = self._space_registry.clear_dynamic_spaces(owner)
            if removed > 0 and sync:
                _ = self.sync_gitignore_and_readonly()
        if removed > 0 and sync:
            self._schedule_or_notify_dynamic_space_mutation()
        return removed

    @contextmanager
    def space_sync_guard(self) -> Iterator[None]:
        """入->入空間互斥->回CtxMgr"""
        with self._space_sync_lock_guard.acquire():
            yield

    def _prune_retired_mount_records(
        self,
        cur_mt: UriMountTable,
        carryover_locked: Sequence[HostPath],
    ) -> None:
        """入掛載表與留存鎖->清退管掛載與自訂根->回None"""
        with self._reload_lock:
            if self._mount_table is cur_mt and (self._retired_mount_tables or self._retired_custom_mount_roots):
                next_mts, next_roots = prune_retired_mount_records_impl(
                    cur_mt,
                    self._retired_mount_tables,
                    self._retired_custom_mount_roots,
                    carryover_locked,
                )
                self._retired_mount_tables = next_mts
                self._retired_custom_mount_roots = next_roots

    def sync_gitignore_and_readonly(self) -> JsonObject:
        """入->同步忽略唯讀鎖->回dict或拋錯"""
        with self.space_sync_guard():
            with self._reload_lock:
                if self._closed:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
                gi_mat = self._gitignore
                sp_reg = self._space_registry
                cur_mt = self._mount_table
                retired_mts = tuple(self._retired_mount_tables)
                active_roots = self._active_custom_mount_roots
                retired_roots = tuple(self._retired_custom_mount_roots)
            return sync_gitignore_and_readonly_impl(
                self._host_dir,
                self._yscb_root,
                gi_mat,
                sp_reg,
                cur_mt,
                retired_mts=retired_mts,
                active_roots=active_roots,
                retired_roots=retired_roots,
                readonly_policy=self._readonly_policy,
                is_reserved_path_fn=self.is_reserved_control_plane_path,
                on_prune_retired=self._prune_retired_mount_records,
            )

    def invoke_internal_migration(
        self,
        module_id: ModuleId,
        mig_req: MigrationRequest,
        call_tree_id: Optional[str],
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """入m/r->冷派發遷移->回None或拋錯"""
        invoke_internal_migration_impl(
            self._dispatcher,
            self._host_dir,
            self._yscb_root,
            module_id,
            mig_req,
            call_tree_id,
            cancel_token=cancel_token,
        )

    def build_daemon(
        self,
        *,
        watcher_debounce_sec: float = 0.5,
    ) -> _daemon.WorkspaceDaemon:
        """入p->組裝Daemon->回實例或拋錯"""
        with self._reload_lock:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
        daemon = build_daemon_impl(
            self._host_dir,
            self._yscb_root,
            self._cache_dir,
            echo_guard=self._echo_guard,
            space_registry=self.space_registry,
            dispatcher=self._dispatcher,
            config_view=DaemonConfigViewAdapter(self),
            flight_log_router=self._flight_log_router,
            daemon_boot_id=self._daemon_boot_id,
            watcher_debounce_sec=watcher_debounce_sec,
        )
        with self._reload_lock:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
            self._built_daemons.append(weakref.ref(daemon))
        return daemon

    def has_deferred_daemon(self) -> bool:
        """入->查延遲旗標->回bool"""
        return self._deferred_daemon_console_mode is not None

    def run_deferred_daemon(self, *, on_ready: Optional[Callable[[], None]] = None) -> tuple[bool, int]:
        """入cb->跑延遲Daemon->回tuple"""
        run_mode = self._deferred_daemon_console_mode
        ttl_sec = self._deferred_daemon_ttl_sec
        self._deferred_daemon_console_mode = None
        self._deferred_daemon_ttl_sec = None
        if run_mode is None:
            return (False, 0)
        res = _run_deferred_daemon_host(
            self._host_dir,
            self._yscb_root,
            self._yscb_script_path,
            run_mode,
            on_ready,
            ttl_sec,
        )
        self._post_close_exit_code = res.post_close_rc
        return (res.acquired_lock, res.daemon_rc)

    def spawn_or_run_daemon(
        self,
        *,
        console: bool,
        detach: bool,
        supervisor: bool = False,
        ttl_override_sec: Optional[float] = None,
    ) -> JsonObject:
        """入f->排前景或拉背景->回dict或拋錯"""
        with self._reload_lock:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "WorkspaceKernel is closed.")
        if (console or supervisor) and not detach:
            eff_console = bool(console and not supervisor)
            mode_label = "console" if eff_console else "supervisor"
            if not self._is_daemon_host:
                if not self._allow_deferred_daemon_console:
                    raise YscbError(
                        ErrorCode.EXPOSURE_DENIED,
                        f"Foreground daemon '{mode_label}' mode requires a CLI host session (use detach=True from SDK).",
                    )
                if probe_daemon_endpoint(self._cache_dir, self._yscb_root) is not None:
                    return {"mode": mode_label, "already_running": True, "started": False}
                self._deferred_daemon_console_mode = eff_console
                self._deferred_daemon_ttl_sec = ttl_override_sec
                return {"mode": mode_label, "started": True}
            daemon = self.build_daemon()
            rc = daemon.run_forever(ttl_override_sec=ttl_override_sec, console_mode=eff_console)
            return {"mode": mode_label, "exit_code": rc}
        eff_spawner = self._spawner
        if ttl_override_sec is not None:
            script_hp = self._resolved_script_path
            host_flag = f"--host-dir={self._host_dir}"
            ttl_flag = f"--ttl={ttl_override_sec}"

            def _build_ttl_argv(_ws: HostPath) -> Sequence[str]:
                if script_hp is None:
                    return (sys.executable, "-X", "utf8", "-c", "pass")
                return (
                    sys.executable,
                    "-X",
                    "utf8",
                    str(script_hp),
                    host_flag,
                    "daemon",
                    "start",
                    "--supervisor",
                    ttl_flag,
                )

            eff_spawner = _daemon.SingleFlightDaemonSpawner(
                self._cache_dir,
                _build_ttl_argv,
                lease_cooldown_sec=(5.0 if IS_WINDOWS else 1.5),
                sandbox_restricted=(is_test_sandbox_active() or script_hp is None),
            )
        elif eff_spawner is None:
            eff_spawner = build_daemon_spawner_for_workspace(self._host_dir, self._cache_dir, self._resolved_script_path)
            self._spawner = eff_spawner
        return spawn_background_daemon_impl(self._cache_dir, self._yscb_root, eff_spawner)

    def close(self) -> None:
        """入->關子核Daemon派發DB日誌->回None或拋錯"""
        with self._reload_lock:
            if self._closed or self._closing:
                return
            self._closing = True
            owned_children = self._child_pool.drain_all_locked()
            daemon_refs = list(self._built_daemons)
            self._built_daemons.clear()
            pending_sync = self._pending_daemon_sync
            self._pending_daemon_sync = None
            notify_space = self._pending_dynamic_space_notify
            self._pending_dynamic_space_notify = False

        def _mark_closed_and_drain() -> tuple[Sequence[Callable[[], None]], bool]:
            with self._reload_lock:
                self._closed = True
                late_children = self._child_pool.drain_all_locked(clear_checkout=True)
                extra_notify = False
                if self._pending_dynamic_space_notify:
                    extra_notify = True
                    self._pending_dynamic_space_notify = False
                self._evict_cached_tier0_output_pkgs_locked()
            return (tuple(k.close for k in late_children), extra_notify)

        def _unbind_hooks() -> None:
            unbind_locale_getter_owner(self._dispatcher)
            unbind_locale_getter_dialect(self._locale_getter_fn)
            unbind_system_kernel(self._yscb_root, self)

        def _close_space_db() -> None:
            with self._space_sync_lock_guard.op_lock:
                self._space_db.close()

        def _deliver_sync() -> None:
            if pending_sync is not None:
                self._deliver_daemon_sync_pair(pending_sync)

        teardown_kernel_resources(
            owned_children=tuple(k.close for k in owned_children),
            daemon_refs=daemon_refs,
            dispatcher=self._dispatcher,
            mark_closed_and_drain_fn=_mark_closed_and_drain,
            unbind_hooks_fn=_unbind_hooks,
            close_space_db_fn=_close_space_db,
            flight_log_router=self._flight_log_router,
            deliver_pending_sync_fn=(_deliver_sync if pending_sync is not None else None),
            notify_space_fn=self._notify_dynamic_space_mutation,
            initial_notify_space=notify_space,
        )


class WorkspaceKernelFactory:
    """頂層組裝根靜態工廠；無狀態"""

    @staticmethod
    def create(
        host_dir: HostPath,
        yscb_root: HostPath,
        *,
        is_daemon_host: bool = False,
        force_cold: bool = False,
        extra_modules: Sequence[Module | InMemoryModule | YscbModule] = (),
        yscb_script_path: Optional[HostPath] = None,
        dialect: Optional[str] = None,
    ) -> WorkspaceKernel:
        """入p/m->建核->回內核或拋錯"""
        if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
            raise TypeError("host_dir and yscb_root must be HostPath instances")
        require_pure_bool(is_daemon_host, "is_daemon_host")
        require_pure_bool(force_cold, "force_cold")
        coerced_res = coerce_extra_modules(extra_modules)
        return WorkspaceKernel(
            host_dir=host_dir,
            yscb_root=yscb_root,
            is_daemon_host=is_daemon_host,
            force_cold=force_cold,
            extra_modules=coerced_res.modules,
            yscb_script_path=yscb_script_path,
            dialect=dialect,
            extra_config_types=coerced_res.config_types,
            extra_live_specs=coerced_res.live_specs,
        )

    @staticmethod
    def open_cli_session(
        host_dir: HostPath,
        yscb_root: HostPath,
        force_cold: bool = False,
        *,
        yscb_script_path: Optional[HostPath] = None,
    ) -> CliKernelSession:
        """入p/c->建會期->回會期或拋錯"""
        if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
            raise TypeError("host_dir and yscb_root must be HostPath instances")
        require_pure_bool(force_cold, "force_cold")
        return LazyCliKernelSession(
            host_dir=host_dir,
            yscb_root=yscb_root,
            force_cold=force_cold,
            yscb_script_path=yscb_script_path,
            kernel_cls=WorkspaceKernel,
            run_deferred_daemon_fn=_run_deferred_daemon_host,
        )

    @staticmethod
    def open_sdk_core_session(
        host_dir: HostPath,
        yscb_root: HostPath,
    ) -> SdkCoreSessionHandle:
        """入p->組裝DI句柄至core->回SdkCoreSessionHandle"""
        lazy_port = LazySdkKernelPort(host_dir=host_dir, yscb_root=yscb_root, kernel_cls=WorkspaceKernel)
        ymod = CoreSystemModule(lazy_port).to_yscb_module()

        def _close_lazy_port() -> None:
            lazy_port.close()

        return SdkCoreSessionHandle(
            core_module=ymod,
            close=_close_lazy_port,
            bind_modules=lazy_port.bind_user_modules,
            bind_dispatcher=lazy_port.bind_dispatcher_binder,
            flush_post_call=lazy_port.flush_pending_daemon_sync,
        )

    @staticmethod
    def builtin_cli_indices() -> tuple[ModuleTasksIndex, ...]:
        """入->編core索引->回tuple"""
        return (compile_tasks_index(CoreSystemModule),)

    @staticmethod
    def open_sdk_child_dispatcher_pool(
        host_dir: Optional[HostPath],
        yscb_root: HostPath,
    ) -> tuple[Callable[[HostPath], object], Callable[[], None]]:
        """入p->建立跨工作區子派發器池->回(resolver, close)"""
        return open_sdk_child_dispatcher_pool(
            host_dir, yscb_root, kernel_cls=WorkspaceKernel, kernel_type=WorkspaceKernel
        )


__all__: tuple[str, ...] = (
    "WorkspaceKernel",
    "WorkspaceKernelFactory",
)
