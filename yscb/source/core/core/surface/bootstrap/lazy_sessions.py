"""職責：CLI/SDK 延遲建核會期、跨倉子核池與 Daemon 組態檢視配接器。
信任：熱 RPC 路徑驗證輸入深度與任務元資料，受理後斷線嚴格 fail-closed。
並發與I/O：以 RLock 保護延遲內核單例與退休子核回收，所有實際關閉於鎖外執行。
"""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Iterator, Mapping, Optional, Sequence, TypeVar, overload, Protocol

from core.execution.lifecycle import ContainerState
from core.execution.rpc import (
    DAEMON_ENDPOINT_FILENAME,
    DAEMON_SUBDIR,
    call_ephemeral_daemon_rpc,
    probe_daemon_endpoint,
)
from core.execution.runtime import (
    CORE_MODULE_ID,
    ClientRoutingPolicy,
    ConfigViewPort,
    DEFAULT_CACHE_DIRNAME,
    DaemonRpcInvokeEnvelope,
    DaemonRpcInvokeReply,
    DispatchMode,
    InvokeRequest,
    RuntimeDispatcher,
    SelfMutationScope,
    TaskOutcome,
    TaskRouteSpec,
    YscbModule,
    is_active_cross_workspace_call,
    resolve_active_call_tree_id,
    resolve_active_caller_module,
    sanitize_caller_env,
)
from core.filesystem.fs import resolve_contained_subpath
from core.filesystem.space import (
    GitignoreMaterializer,
    SpaceRegistry,
    SpaceScanner,
    SpaceSpec,
)
from core.filesystem.vfs import (
    KernelVfs,
    ReadonlyPolicy,
    ScopedVfs,
    UriMountTable,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    FlightLogConfig,
    FlightLogRouter,
    HostPath,
    JsonObject,
    JsonValue,
    MAX_USER_JSON_DEPTH,
    ModuleId,
    Profiler,
    decode_profiler_snapshot,
    TaskId,
    YscbError,
    guard_standard_streams,
    read_flight_log_env,
    require_non_none,
    require_pure_int,
    safe_exception_summary,
    validate_wire_json_object,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
    SnapshotVault,
)
from core.metadata.contributes import (
    ContributesAggregator,
    ExtensionPointSpec,
    probe_workspace_host_dir,
)
from core.packaging.env import (
    EnvGarbageCollector,
    EnvHealthProbe,
    EnvSpec,
    ImmutableVenvPool,
)
from core.packaging.installer import OfflinePackageEngine
from core.surface.cli import (
    CliDispatcherPort,
    CliKernelSession,
    IndexedTaskEntry,
    WorkspaceTasksIndexCache,
    compile_tasks_index,
)
from core.surface.sdk import (
    ExitCodeProvider,
    MigrationRequest,
)
from core.surface.sdk.advanced import (
    format_output,
    lookup_compiled_module_contracts,
)
from core.surface.bootstrap.provider_adapter import (
    discover_peer_workspace_host_dir,
    compute_peer_workspace_fingerprint,
    load_daemon_connection_config,
    load_flight_log_config,
)
from core.surface.bootstrap.system_contracts import (
    SystemKernelPort,
    unbind_system_kernel,
    lookup_active_system_kernel,
    SystemResultView,
    CompileContractsOutput,
    DaemonStartInput,
)
from core.surface.bootstrap.system_module import CoreSystemModule


@dataclass(frozen=True, slots=True)
class DeferredDaemonOutcome:
    """前景Daemon奪鎖與退出碼凍結紀錄"""
    acquired_lock: bool
    daemon_rc: int
    post_close_rc: int


class ManagedKernelPort(SystemKernelPort, CliKernelSession, Protocol):
    """內核生命週期與惰性會期協作協定，隔離 lazy_sessions 與 factory 循環匯入"""

    @property
    def is_daemon_host(self) -> bool:
        """入self->讀是否Daemon宿主->回bool"""
        ...

    @property
    def is_force_cold(self) -> bool:
        """入self->讀是否強制冷派發->回bool"""
        ...

    @property
    def has_extra_modules(self) -> bool:
        """入self->讀是否掛載記憶體模組->回bool"""
        ...

    @property
    def dispatcher(self) -> RuntimeDispatcher:
        """入self->讀派發器->回RuntimeDispatcher"""
        ...

    def apply_caller_dialect(
        self,
        dialect: Optional[str],
        raw_env_locale: Optional[str] = None,
    ) -> None:
        """入方言->套用呼叫端語系->回None"""
        ...

    def on_config_view_reload_requested(self) -> None:
        """入self->回應ConfigView重載->回None"""
        ...

    def close(self) -> None:
        """入self->釋放內核資源->回None"""
        ...


class ChildKernelPool:
    """父內核持有的跨倉子核快取與退休回收池；依賴父內核鎖序"""

    def __init__(
        self,
        *,
        kernel_cls: Callable[..., ManagedKernelPort],
        kernel_type: type[object],
        reload_lock: threading.RLock,
    ) -> None:
        """入建構子與鎖->初始化子核快取容器->回None"""
        self._kernel_cls = kernel_cls
        self._kernel_type = kernel_type
        self._reload_lock = reload_lock
        self._owned_kernels: dict[str, ManagedKernelPort] = {}
        self._owned_fingerprints: dict[str, str] = {}
        self._owned_sync_locks: dict[str, threading.RLock] = {}
        self._last_checkout_mono: dict[int, float] = {}
        self._retired_kernels: list[ManagedKernelPort] = []

    def _collect_expired_locked(self, now_mono: float) -> list[ManagedKernelPort]:
        """入now->篩逾2秒可關閉退休子核->回list"""
        expired: list[ManagedKernelPort] = []
        still_retired: list[ManagedKernelPort] = []
        for ret_k in self._retired_kernels:
            if ret_k.is_closed or ret_k.is_closing:
                self._last_checkout_mono.pop(id(ret_k), None)
                continue
            last_co = self._last_checkout_mono.get(id(ret_k), 0.0)
            if ret_k.dispatcher.active_turn_count == 0 and (now_mono - last_co) >= 2.0:
                self._last_checkout_mono.pop(id(ret_k), None)
                expired.append(ret_k)
            else:
                still_retired.append(ret_k)
        self._retired_kernels = still_retired
        return expired

    def reap_expired(self, is_closed_fn: Callable[[], bool]) -> None:
        """入關閉檢查->持鎖取過期子核並於鎖外關閉->回None"""
        with self._reload_lock:
            if is_closed_fn() or not self._retired_kernels:
                return
            expired = self._collect_expired_locked(time.monotonic())
        close_retired_kernels_safely(expired)

    def drain_all_locked(self, *, clear_checkout: bool = False) -> list[ManagedKernelPort]:
        """入旗標->於父鎖下清空並取回所有活躍與退休子核->回list"""
        drained = [*self._retired_kernels, *self._owned_kernels.values()]
        self._retired_kernels.clear()
        self._owned_kernels.clear()
        self._owned_fingerprints.clear()
        self._owned_sync_locks.clear()
        if clear_checkout:
            self._last_checkout_mono.clear()
        return drained

    def resolve_child(
        self,
        peer_ws: HostPath,
        *,
        parent_yscb_root: HostPath,
        parent_dispatcher: RuntimeDispatcher,
        is_daemon_host: bool,
        yscb_script_path: Optional[HostPath],
        inherit_host_env_locale: bool,
        is_closed_fn: Callable[[], bool],
        read_dialect_override_fn: Callable[[], tuple[Optional[str], Optional[str]]],
    ) -> RuntimeDispatcher:
        """入peer與父內核狀態->複用、重載或新建跨倉子核->回派發器或拋錯"""
        if is_closed_fn():
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Parent WorkspaceKernel is closed.")
        if peer_ws == parent_yscb_root:
            return parent_dispatcher
        active_peer = lookup_active_system_kernel(peer_ws)
        if (
            isinstance(active_peer, self._kernel_type)
            and not active_peer.is_managed_child
            and not active_peer.is_daemon_host
            and (
                not active_peer.is_force_cold
                or active_peer.has_extra_modules
                or active_peer.dispatcher.active_turn_count > 0
            )
            and not active_peer.is_closed
            and not active_peer.is_closing
            and active_peer.dispatcher.container_lifecycle.state != ContainerState.STOPPED
        ):
            return active_peer.dispatcher
        peer_host_dir = discover_peer_workspace_host_dir(peer_ws)
        peer_fp = compute_peer_workspace_fingerprint(peer_host_dir, peer_ws)
        key = peer_ws.comparison_key
        now_mono = time.monotonic()
        stale_to_close: list[ManagedKernelPort] = []
        fast_child: Optional[ManagedKernelPort] = None
        child_sync_lk: Optional[threading.RLock] = None
        with self._reload_lock:
            if is_closed_fn():
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Parent WorkspaceKernel is closed.")
            parent_dial, parent_loc_ovr = read_dialect_override_fn()
            stale_to_close.extend(self._collect_expired_locked(now_mono))
            cached_child = self._owned_kernels.get(key)
            cached_fp = self._owned_fingerprints.get(key)
            if cached_child is not None:
                child_stopped = cached_child.dispatcher.container_lifecycle.state == ContainerState.STOPPED
                if (
                    not cached_child.is_closed
                    and not cached_child.is_closing
                    and not child_stopped
                    and cached_child.host_dir == peer_host_dir
                    and cached_fp == peer_fp
                ):
                    self._last_checkout_mono[id(cached_child)] = now_mono
                    fast_child = cached_child
            if fast_child is None:
                child_sync_lk = self._owned_sync_locks.setdefault(key, threading.RLock())
        close_retired_kernels_safely(stale_to_close)
        if fast_child is not None:
            if not is_daemon_host:
                fast_child.apply_caller_dialect(parent_dial, parent_loc_ovr)
            return fast_child.dispatcher

        with require_non_none(child_sync_lk):
            evicted_to_close: list[ManagedKernelPort] = []
            reload_existing: Optional[ManagedKernelPort] = None
            matched_cur_child: Optional[ManagedKernelPort] = None
            with self._reload_lock:
                if is_closed_fn():
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Parent WorkspaceKernel is closed.")
                parent_dial, parent_loc_ovr = read_dialect_override_fn()
                cur_child = self._owned_kernels.get(key)
                cur_fp = self._owned_fingerprints.get(key)
                if cur_child is not None:
                    cur_stopped = cur_child.dispatcher.container_lifecycle.state == ContainerState.STOPPED
                    if (
                        not cur_child.is_closed
                        and not cur_child.is_closing
                        and not cur_stopped
                        and cur_child.host_dir == peer_host_dir
                    ):
                        if cur_fp == peer_fp:
                            self._last_checkout_mono[id(cur_child)] = time.monotonic()
                            matched_cur_child = cur_child
                        else:
                            reload_existing = cur_child
                            self._last_checkout_mono[id(cur_child)] = time.monotonic()
                    else:
                        self._owned_kernels.pop(key, None)
                        self._owned_fingerprints.pop(key, None)
                        if not cur_child.is_closed and not cur_child.is_closing:
                            last_co2 = self._last_checkout_mono.get(id(cur_child), 0.0)
                            if cur_child.dispatcher.active_turn_count == 0 and (time.monotonic() - last_co2) >= 2.0:
                                self._last_checkout_mono.pop(id(cur_child), None)
                                evicted_to_close.append(cur_child)
                            else:
                                unbind_system_kernel(peer_ws, cur_child)
                                self._retired_kernels.append(cur_child)
            close_retired_kernels_safely(evicted_to_close)
            if matched_cur_child is not None:
                if not is_daemon_host:
                    matched_cur_child.apply_caller_dialect(parent_dial, parent_loc_ovr)
                return matched_cur_child.dispatcher

            if reload_existing is not None:
                child_closed_during_reload = False
                try:
                    reload_existing.ensure_installed_tasks_indices()
                    reload_existing.reload_workspace_metadata()
                except YscbError as exc:
                    if exc.detail.code == ErrorCode.DAEMON_UNAVAILABLE:
                        child_closed_during_reload = True
                    else:
                        raise
                refreshed_fp = compute_peer_workspace_fingerprint(peer_host_dir, peer_ws)
                parent_closed_during_reload = False
                reloaded_usable = False
                reload_evicted_to_close: list[ManagedKernelPort] = []
                with self._reload_lock:
                    if is_closed_fn():
                        parent_closed_during_reload = True
                    elif (
                        not child_closed_during_reload
                        and not reload_existing.is_closed
                        and not reload_existing.is_closing
                        and reload_existing.dispatcher.container_lifecycle.state != ContainerState.STOPPED
                    ):
                        if self._owned_kernels.get(key) is reload_existing:
                            self._owned_fingerprints[key] = refreshed_fp
                        self._last_checkout_mono[id(reload_existing)] = time.monotonic()
                        reloaded_usable = True
                    else:
                        if self._owned_kernels.get(key) is reload_existing:
                            self._owned_kernels.pop(key, None)
                            self._owned_fingerprints.pop(key, None)
                        if not reload_existing.is_closed and not reload_existing.is_closing:
                            last_co_rel = self._last_checkout_mono.get(id(reload_existing), 0.0)
                            if (
                                reload_existing.dispatcher.active_turn_count == 0
                                and (time.monotonic() - last_co_rel) >= 2.0
                            ):
                                self._last_checkout_mono.pop(id(reload_existing), None)
                                reload_evicted_to_close.append(reload_existing)
                            else:
                                unbind_system_kernel(peer_ws, reload_existing)
                                if all(k is not reload_existing for k in self._retired_kernels):
                                    self._retired_kernels.append(reload_existing)
                        else:
                            self._last_checkout_mono.pop(id(reload_existing), None)
                close_retired_kernels_safely(reload_evicted_to_close)
                if parent_closed_during_reload:
                    reload_existing.close()
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Parent WorkspaceKernel is closed.")
                if reloaded_usable:
                    if not is_daemon_host:
                        reload_existing.apply_caller_dialect(parent_dial, parent_loc_ovr)
                    return reload_existing.dispatcher

            built_child = self._kernel_cls(
                host_dir=peer_host_dir,
                yscb_root=peer_ws,
                is_daemon_host=False,
                force_cold=False,
                extra_modules=(),
                yscb_script_path=yscb_script_path,
                dialect=parent_dial,
                is_managed_child=True,
                allow_auto_spawn=False,
                inherit_host_env_locale=((not is_daemon_host) and inherit_host_env_locale),
                raw_env_locale_override=parent_loc_ovr,
            )
            built_fp = compute_peer_workspace_fingerprint(peer_host_dir, peer_ws)
            abort_closed = False
            with self._reload_lock:
                if is_closed_fn():
                    abort_closed = True
                else:
                    self._owned_kernels[key] = built_child
                    self._owned_fingerprints[key] = built_fp
                    self._last_checkout_mono[id(built_child)] = time.monotonic()
            if abort_closed:
                built_child.close()
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Parent WorkspaceKernel is closed.")
            return built_child.dispatcher



def close_retired_kernels_safely(kernels: Sequence[ManagedKernelPort]) -> None:
    """入核序列->逐關拋首錯->回None或拋錯"""
    if not kernels:
        return
    first_exc: Optional[Exception] = None
    for idx, k_inst in enumerate(kernels):
        try:
            k_inst.close()
        except Exception as exc:
            if first_exc is None:
                first_exc = exc
        except BaseException:
            for rem_k in kernels[idx + 1 :]:
                try:
                    rem_k.close()
                except BaseException:
                    pass
            raise
    if first_exc is not None:
        raise first_exc


class _SdkChildDispatcherPool:
    """SDK跨倉子核池；_lock護快取"""

    def __init__(
        self,
        host_dir: Optional[HostPath],
        yscb_root: HostPath,
        *,
        kernel_cls: Callable[..., ManagedKernelPort],
        kernel_type: type[object],
    ) -> None:
        """入p->建_lock容器->回None"""
        self._parent_host = host_dir
        self._kernel_cls = kernel_cls
        self._kernel_type = kernel_type
        self._parent_root = yscb_root
        self._lock = threading.RLock()
        self._closed = False
        self._children: dict[str, tuple[ManagedKernelPort, str]] = {}
        self._retired: list[ManagedKernelPort] = []

    def resolve_child(self, peer_ws: HostPath) -> RuntimeDispatcher:
        """入peer->複用或建子核->回派發器或拋錯"""
        active_peer = lookup_active_system_kernel(peer_ws)
        if (
            isinstance(active_peer, self._kernel_type)
            and not active_peer.is_managed_child
            and not active_peer.is_daemon_host
            and (
                not active_peer.is_force_cold
                or active_peer.has_extra_modules
                or active_peer.dispatcher.active_turn_count > 0
            )
            and not active_peer.is_closed
            and not active_peer.is_closing
            and active_peer.dispatcher.container_lifecycle.state != ContainerState.STOPPED
        ):
            return active_peer.dispatcher
        peer_host_dir = discover_peer_workspace_host_dir(peer_ws)
        peer_fp = compute_peer_workspace_fingerprint(peer_host_dir, peer_ws)
        key = peer_ws.comparison_key
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "SDK child workspace dispatcher pool is closed.")
            existing = self._children.get(key)
            if existing is not None:
                cur_k, cur_fp = existing
                cur_stopped = cur_k.dispatcher.container_lifecycle.state == ContainerState.STOPPED
                if not cur_k.is_closed and not cur_k.is_closing and not cur_stopped and cur_k.host_dir == peer_host_dir:
                    if cur_fp == peer_fp:
                        return cur_k.dispatcher
                    try:
                        cur_k.ensure_installed_tasks_indices()
                        cur_k.reload_workspace_metadata()
                        new_fp = compute_peer_workspace_fingerprint(peer_host_dir, peer_ws)
                        self._children[key] = (cur_k, new_fp)
                        return cur_k.dispatcher
                    except YscbError:
                        self._children.pop(key, None)
                        self._retired.append(cur_k)
                else:
                    self._children.pop(key, None)
                    if not cur_k.is_closed and not cur_k.is_closing:
                        self._retired.append(cur_k)
            built = self._kernel_cls(
                host_dir=peer_host_dir,
                yscb_root=peer_ws,
                is_daemon_host=False,
                force_cold=False,
                extra_modules=(),
                yscb_script_path=None,
                is_managed_child=True,
                allow_auto_spawn=False,
            )
            self._children[key] = (built, compute_peer_workspace_fingerprint(peer_host_dir, peer_ws))
            return built.dispatcher

    def close(self) -> None:
        """入->清池鎖外關核->回None"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            to_close = [*self._retired, *(k for k, _ in self._children.values())]
            self._retired.clear()
            self._children.clear()
        close_retired_kernels_safely(to_close)


def open_sdk_child_dispatcher_pool(
    host_dir: Optional[HostPath],
    yscb_root: HostPath,
    *,
    kernel_cls: Callable[..., ManagedKernelPort],
    kernel_type: type[object],
) -> tuple[Callable[[HostPath], object], Callable[[], None]]:
    """入p->建池->回tuple"""
    pool = _SdkChildDispatcherPool(host_dir, yscb_root, kernel_cls=kernel_cls, kernel_type=kernel_type)
    return (pool.resolve_child, pool.close)


class DaemonConfigViewAdapter(ConfigViewPort):
    """監看根與重載配接器；持固定引用"""

    def __init__(self, kernel: ManagedKernelPort) -> None:
        """入k->綁引用->回None"""
        self._kernel = kernel

    def get_module_value(self, module_id: ModuleId, dotted_key: str, default: JsonValue = None) -> JsonValue:
        """入m/k->攔監看根或取值->回JsonValue"""
        if module_id == CORE_MODULE_ID and dotted_key == "_yscb_space_watch_roots":
            return [str(p) for p in self._kernel.space_registry.collect_watch_roots()]
        return self._kernel.config_store.get_module_value(module_id, dotted_key, default=default)

    def fingerprint(self) -> str:
        """入->算組態指紋->回str"""
        return self._kernel.config_and_contributes_fingerprint()

    def reload(self) -> None:
        """入->觸發重載->回None"""
        self._kernel.on_config_view_reload_requested()


class LazySdkKernelPort(SystemKernelPort):
    """SDK按需建冷核惰性埠；_lock護單例"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        kernel_cls: Callable[..., ManagedKernelPort],
    ) -> None:
        """入p->建_lock空槽->回None"""
        self._host_dir = host_dir
        self._kernel_cls = kernel_cls
        self._yscb_root = yscb_root
        self._lock = threading.RLock()
        self._inner: Optional[ManagedKernelPort] = None
        self._retired_inners: list[ManagedKernelPort] = []
        self._dispatcher_binder: Optional[Callable[[object], None]] = None
        self._user_modules: tuple[YscbModule, ...] = ()
        self._bound_inner_id: Optional[int] = None
        self._closed = False

    def bind_dispatcher_binder(self, binder: Callable[[object], None]) -> None:
        """入binder->_lock存同儕派發綁定回呼->回None"""
        with self._lock:
            self._dispatcher_binder = binder

    def bind_user_modules(self, user_modules: Sequence[YscbModule]) -> None:
        """入m->_lock存契約->回None"""
        with self._lock:
            self._user_modules = tuple(m for m in user_modules if isinstance(m, YscbModule))

    def _resolve_effective_host_dir_locked(self) -> HostPath:
        """入->持鎖查宿主->回HostPath"""
        if self._host_dir != self._yscb_root or (self._host_dir.path / "yscb.config.json").is_file():
            return self._host_dir
        found_host = probe_workspace_host_dir(self._yscb_root)
        if found_host is not None:
            self._host_dir = found_host
            return found_host
        return self._host_dir

    def _ensure(self) -> SystemKernelPort:
        """入->_lock建核綁派發->回埠或拋錯"""
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"SDK core session for '{self._yscb_root}' is closed.")
            eff_host = self._resolve_effective_host_dir_locked()
            if self._inner is not None and not self._inner.is_closed and self._inner.host_dir != eff_host:
                self._retired_inners.append(self._inner)
                self._inner = None
                self._bound_inner_id = None
            if self._inner is None or self._inner.is_closed:
                extra_cfgs: dict[ModuleId, type[object]] = {}
                extra_specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = {}
                for um in self._user_modules:
                    u_cfg, u_eps = lookup_compiled_module_contracts(um)
                    if u_cfg is not None:
                        extra_cfgs[um.module_id] = u_cfg
                    if u_eps:
                        extra_specs[um.module_id] = u_eps
                self._inner = self._kernel_cls(
                    host_dir=eff_host,
                    yscb_root=self._yscb_root,
                    is_daemon_host=False,
                    force_cold=True,
                    extra_modules=(),
                    yscb_script_path=None,
                    extra_config_types=extra_cfgs,
                    extra_live_specs=extra_specs,
                    is_managed_child=True,
                    allow_auto_spawn=False,
                )
                self._bound_inner_id = None
            active_inner = self._inner
            if self._bound_inner_id != id(active_inner) and self._dispatcher_binder is not None:
                self._dispatcher_binder(active_inner.dispatcher)
                self._bound_inner_id = id(active_inner)
        return active_inner

    def close(self) -> None:
        """入->取核鎖外關->回None"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            inner = self._inner
            retired = tuple(self._retired_inners)
            self._retired_inners.clear()
            self._inner = None
        to_close: list[ManagedKernelPort] = list(retired)
        if inner is not None:
            to_close.append(inner)
        close_retired_kernels_safely(to_close)

    @property
    def is_closed(self) -> bool:
        """入->讀_closed->回bool"""
        return self._closed

    @property
    def is_closing(self) -> bool:
        """入->讀_closed->回bool"""
        return self._closed

    @property
    def is_managed_child(self) -> bool:
        """入->固定值->回True"""
        return True

    @property
    def host_dir(self) -> HostPath:
        """入->_lock解宿主->回HostPath"""
        with self._lock:
            return self._resolve_effective_host_dir_locked()

    @property
    def yscb_root(self) -> HostPath:
        """入->讀根路徑->回HostPath"""
        return self._yscb_root

    @property
    def cache_dir(self) -> HostPath:
        """入->_ensure->回HostPath"""
        return self._ensure().cache_dir

    @property
    def config_store(self) -> ConfigStore:
        """入->_ensure->回CfgStore"""
        return self._ensure().config_store

    @property
    def snapshot_vault(self) -> SnapshotVault:
        """入->_ensure->回Vault"""
        return self._ensure().snapshot_vault

    @property
    def contributes_aggregator(self) -> ContributesAggregator:
        """入->_ensure->回聚合器"""
        return self._ensure().contributes_aggregator

    @property
    def mount_table(self) -> UriMountTable:
        """入->_ensure->回掛載表"""
        return self._ensure().mount_table

    @property
    def readonly_policy(self) -> ReadonlyPolicy:
        """入->_ensure->回策略"""
        return self._ensure().readonly_policy

    @property
    def kernel_vfs(self) -> KernelVfs:
        """入->_ensure->回Vfs"""
        return self._ensure().kernel_vfs

    @property
    def space_registry(self) -> SpaceRegistry:
        """入->_ensure->回空間表"""
        return self._ensure().space_registry

    @property
    def space_scanner(self) -> SpaceScanner:
        """入->_ensure->回掃描器"""
        return self._ensure().space_scanner

    @property
    def gitignore_materializer(self) -> GitignoreMaterializer:
        """入->_ensure->回物化器"""
        return self._ensure().gitignore_materializer

    @property
    def env_pool(self) -> ImmutableVenvPool:
        """入->_ensure->回環境池"""
        return self._ensure().env_pool

    @property
    def env_probe(self) -> EnvHealthProbe:
        """入->_ensure->回探測器"""
        return self._ensure().env_probe

    @property
    def env_gc(self) -> EnvGarbageCollector:
        """入->_ensure->回回收器"""
        return self._ensure().env_gc

    @property
    def package_engine(self) -> OfflinePackageEngine:
        """入->_ensure->回引擎"""
        return self._ensure().package_engine

    def list_route_specs(self) -> Sequence[TaskRouteSpec]:
        """入->_ensure->回Sequence"""
        return self._ensure().list_route_specs()

    def ensure_installed_tasks_indices(self, module_ids: Optional[Iterable[ModuleId]] = None) -> None:
        """入m->_ensure->回None"""
        self._ensure().ensure_installed_tasks_indices(module_ids)

    def resolve_module_config_type(self, module_id: ModuleId) -> Optional[type[object]]:
        """入m->_ensure->回type?"""
        return self._ensure().resolve_module_config_type(module_id)

    def compile_module_source_contracts(
        self,
        module_id: ModuleId,
        source_dir: HostPath,
    ) -> CompileContractsOutput:
        """入模組ID與源碼路徑->_ensure編譯契約->回CompileContractsOutput"""
        return self._ensure().compile_module_source_contracts(module_id, source_dir)

    def invoke_internal_migration(
        self,
        module_id: ModuleId,
        mig_req: MigrationRequest,
        call_tree_id: Optional[str],
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """入p->_ensure->回None"""
        self._ensure().invoke_internal_migration(module_id, mig_req, call_tree_id, cancel_token=cancel_token)

    @contextmanager
    def installer_transaction_lock(self, cancel_token: Optional[CancellationToken] = None) -> Iterator[None]:
        """入t->_ensure->回CtxMgr"""
        with self._ensure().installer_transaction_lock(cancel_token):
            yield

    @contextmanager
    def space_sync_guard(self) -> Iterator[None]:
        """入->_ensure->回CtxMgr"""
        with self._ensure().space_sync_guard():
            yield

    def has_running_daemon(self) -> bool:
        """入->免物化查Daemon->回bool"""
        with self._lock:
            inner = self._inner
            closed = self._closed
        if closed or inner is None or inner.is_closed:
            return False
        return inner.has_running_daemon()

    def is_daemon_quiesced(self) -> bool:
        """入->免物化查靜默->回bool"""
        with self._lock:
            inner = self._inner
            closed = self._closed
        if closed or inner is None or inner.is_closed:
            return False
        return inner.is_daemon_quiesced()

    def refresh_dynamic_spaces_only(self) -> tuple[str, ...]:
        """入->_ensure->回tuple"""
        return self._ensure().refresh_dynamic_spaces_only()

    def reload_config_only(self, changed_paths: Sequence[str] = ()) -> bool:
        """入p->_ensure->回bool"""
        return self._ensure().reload_config_only(changed_paths)

    def evict_local_modules_before_remove(self, modules: Sequence[ModuleId]) -> None:
        """入m->_ensure->回None"""
        self._ensure().evict_local_modules_before_remove(modules)

    def reload_workspace_metadata(self) -> None:
        """入->_ensure->回None"""
        self._ensure().reload_workspace_metadata()

    def schedule_post_close_daemon_sync(
        self,
        *,
        quiesced: bool,
        quiesce_epoch: Optional[int],
        core_restart: bool = False,
    ) -> None:
        """入p->_ensure->回None"""
        self._ensure().schedule_post_close_daemon_sync(
            quiesced=quiesced,
            quiesce_epoch=quiesce_epoch,
            core_restart=core_restart,
        )

    def flush_pending_daemon_sync(self) -> None:
        """入->已建核沖同步->回None"""
        with self._lock:
            inner = self._inner
            closed = self._closed
        if not closed and inner is not None and not inner.is_closed:
            try:
                inner.flush_pending_daemon_sync()
            except (OSError, ValueError, YscbError):
                pass

    def rebuild_tasks_index_cache(self) -> None:
        """入->_ensure->回None"""
        self._ensure().rebuild_tasks_index_cache()

    def set_dynamic_space(self, owner: ModuleId, name: str, spec: SpaceSpec) -> bool:
        """入p->_ensure->回bool"""
        return self._ensure().set_dynamic_space(owner, name, spec)

    def clear_dynamic_spaces(self, owner: ModuleId, name: Optional[str] = None, *, sync: bool = True) -> int:
        """入p->_ensure->回int"""
        return self._ensure().clear_dynamic_spaces(owner, name, sync=sync)

    def is_reserved_control_plane_path(
        self,
        hp: HostPath,
        *,
        owner: Optional[str] = None,
        allow_any_module_storage: bool = False,
    ) -> bool:
        """入hp->_ensure->回bool"""
        return self._ensure().is_reserved_control_plane_path(
            hp,
            owner=owner,
            allow_any_module_storage=allow_any_module_storage,
        )

    def sync_gitignore_and_readonly(self) -> JsonObject:
        """入->_ensure->回dict"""
        return self._ensure().sync_gitignore_and_readonly()

    def collect_active_env_specs(self) -> tuple[EnvSpec, ...]:
        """入->_ensure->回tuple"""
        return self._ensure().collect_active_env_specs()

    def discover_installed_manifests(self) -> Mapping[ModuleId, ModuleManifest]:
        """入->_ensure->回Mapping"""
        return self._ensure().discover_installed_manifests()

    def spawn_or_run_daemon(
        self,
        *,
        console: bool,
        detach: bool,
        supervisor: bool = False,
        ttl_override_sec: Optional[float] = None,
    ) -> JsonObject:
        """入f->_ensure->回dict"""
        return self._ensure().spawn_or_run_daemon(
            console=console,
            detach=detach,
            supervisor=supervisor,
            ttl_override_sec=ttl_override_sec,
        )

    def scoped_vfs_for_module(self, module_id: Optional[ModuleId]) -> ScopedVfs:
        """入m->_ensure->回ScopedVfs"""
        return self._ensure().scoped_vfs_for_module(module_id)


_TDispOut = TypeVar("_TDispOut")


class _LazyCliDispatcherProxy:
    """攔前景Daemon與熱RPC之CLI精簡代理（對齊CliDispatcherPort）；無狀態"""

    def __init__(self, session: LazyCliKernelSession) -> None:
        """入s->綁會期->回None"""
        self._session = session

    @property
    def active_turn_count(self) -> int:
        """入->免物化讀輪次->回int"""
        live = self._session.peek_kernel()
        return live.dispatcher.active_turn_count if live is not None else 0

    def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入->免物化排診斷->回tuple"""
        live = self._session.peek_kernel()
        return live.dispatcher.drain_teardown_diagnostics() if live is not None else ()

    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: type[_TDispOut],
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TDispOut]: ...

    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: None = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[JsonValue]: ...

    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: Optional[type[_TDispOut]] = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TDispOut] | TaskOutcome[JsonValue]:
        """入req->驗未取消後試前景或熱RPC否則物化->回Outcome"""
        if cancel_token is not None and cancel_token.is_cancelled:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.TASK_CANCELLED,
                    cancel_token.reason or "Task cancelled.",
                    source_task=str(request.task_id),
                ),
            )
        prop = request.propagation
        if (
            request.task_id == TaskId("core.daemon.start")
            and request.workspace_root == self._session.yscb_root
            and not self._session.is_closed
            and output_type is None
            and request.allow_conditional
            and request.routing_policy != ClientRoutingPolicy.STRICT_HOT
            and not prop.in_event_chain
            and not prop.call_stack
            and not prop.from_hot_container
            and not prop.is_nested_call
            and not prop.is_internal_trigger
            and resolve_active_caller_module() is None
        ):
            try:
                decoded_start = DataclassCodec.decode(DaemonStartInput, request.raw_input)
            except (YscbError, ValueError, TypeError, KeyError):
                decoded_start = None
            if decoded_start is not None and (decoded_start.console or decoded_start.supervisor) and not decoded_start.detach:
                return self._session.handle_fast_foreground_daemon_start(
                    console=decoded_start.console,
                    supervisor=decoded_start.supervisor,
                    cancel_token=cancel_token,
                    profiler=request.active_profiler,
                    include_presentation=request.include_presentation,
                    ttl_override_sec=decoded_start.ttl_sec,
                )
        if output_type is None:
            fast_hot = self._session.try_fast_hot_invoke(
                request,
                cancel_token=cancel_token,
                on_progress=on_progress,
            )
            if fast_hot is not None:
                return fast_hot
        kernel = self._session.ensure_kernel(profiler=request.active_profiler)
        return kernel.dispatcher.invoke(
            request,
            output_type=output_type,
            cancel_token=cancel_token,
            on_progress=on_progress,
        )


class LazyCliKernelSession:
    """延遲建核加速熱RPC與前景啟動之CLI會期；_lock護狀態"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        force_cold: bool,
        yscb_script_path: Optional[HostPath],
        kernel_cls: Callable[..., ManagedKernelPort],
        run_deferred_daemon_fn: Callable[
            [HostPath, HostPath, Optional[HostPath], bool, Optional[Callable[[], None]], Optional[float]],
            DeferredDaemonOutcome,
        ],
    ) -> None:
        """入p/cold->建_lock代理->回None"""
        self._host_dir = host_dir
        self._kernel_cls = kernel_cls
        self._run_deferred_daemon_fn = run_deferred_daemon_fn
        self._yscb_root = yscb_root
        self._cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        self._force_cold = force_cold
        self._yscb_script_path = yscb_script_path
        self._lock = threading.RLock()
        self._kernel: Optional[ManagedKernelPort] = None
        self._config_store_cache: Optional[ConfigStore] = None
        self._core_output_types_cache: Optional[dict[TaskId, object]] = None
        self._dialect: Optional[str] = None
        self._raw_env_locale: Optional[str] = None
        self._dialect_applied = False
        self._deferred_daemon_console_mode: Optional[bool] = None
        self._deferred_daemon_ttl_sec: Optional[float] = None
        self._post_close_exit_code: Optional[int] = None
        self._closed = False
        self._proxy_dispatcher = _LazyCliDispatcherProxy(self)

    @property
    def yscb_root(self) -> HostPath:
        """入->讀根路徑->回HostPath"""
        return self._yscb_root

    @property
    def cache_dir(self) -> HostPath:
        """入->讀快取根->回HostPath"""
        return self._cache_dir

    def peek_kernel(self) -> Optional[ManagedKernelPort]:
        """入->_lock窺內核->回內核?"""
        with self._lock:
            return self._kernel

    @property
    def is_closed(self) -> bool:
        """入->_lock窺關閉->回bool"""
        with self._lock:
            return self._closed

    @property
    def dispatcher(self) -> CliDispatcherPort:
        """入->回真實或代理->回CliDispatcherPort"""
        with self._lock:
            if self._kernel is not None:
                return self._kernel.dispatcher
            return self._proxy_dispatcher

    @property
    def config_store(self) -> Optional[ConfigStore]:
        """入->_lock取CfgStore->回實例"""
        with self._lock:
            if self._kernel is not None:
                return self._kernel.config_store
            if self._config_store_cache is None:
                self._config_store_cache = ConfigStore(host_dir=self._host_dir, yscb_root=self._yscb_root)
            return self._config_store_cache

    def try_fast_hot_invoke(
        self,
        request: InvokeRequest,
        *,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> Optional[TaskOutcome[object]]:
        """入req->直連熱RPC（受理斷線禁重跑）->回結果?"""
        prop = request.propagation
        with self._lock:
            if self._closed or self._force_cold or self._kernel is not None:
                return None
            cache_dir = self._cache_dir
            ws_root = self._yscb_root
        if (
            request.workspace_root != ws_root
            or request.task_id == TaskId("core.daemon.start")
            or request.routing_policy == ClientRoutingPolicy.FORCE_COLD
            or prop.in_event_chain
            or bool(prop.call_stack)
            or prop.from_hot_container
            or prop.is_nested_call
            or prop.is_internal_trigger
            or (ws_root in prop.cold_shared_workspaces and request.routing_policy != ClientRoutingPolicy.STRICT_HOT)
            or resolve_active_caller_module() is not None
        ):
            return None
        if not (cache_dir.path / DAEMON_SUBDIR / DAEMON_ENDPOINT_FILENAME).is_file():
            return None
        has_core_cfg = (
            (ws_root.path / "config" / "core" / "config.project.json").is_file()
            or (ws_root.path / "config.local" / "core" / "config.local.json").is_file()
        )
        cfg_st = self.config_store if has_core_cfg else None
        if cfg_st is not None and not load_daemon_connection_config(cfg_st).enabled:
            return None
        if not request.external_flight_owner:
            fl_env = read_flight_log_env()
            fl_cfg = load_flight_log_config(cfg_st) if cfg_st is not None else FlightLogConfig()
            fl_router = FlightLogRouter(
                resolve_contained_subpath(cache_dir, "logs"),
                config=fl_cfg,
                env=fl_env,
            )
            fl_enabled = fl_router.enabled
            fl_router.close()
            if fl_enabled:
                return None
        eff_tok = cancel_token or CancellationToken()
        if eff_tok.is_cancelled:
            return None
        fallback_task = str(request.task_id)
        try:
            validate_wire_json_object(request.raw_input, max_depth=MAX_USER_JSON_DEPTH, label="InvokeRequest.raw_input")
        except (TypeError, ValueError) as exc:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Invalid InvokeRequest.raw_input: {safe_exception_summary(exc)}",
                    source_task=fallback_task,
                ),
            )
        try:
            idx_cache = WorkspaceTasksIndexCache(
                ws_root,
                builtin_indices=(compile_tasks_index(CoreSystemModule),),
                host_dir=self._host_dir,
            )
            all_indices = idx_cache.load_all(force_rebuild=False)
        except (OSError, ValueError, YscbError):
            return None
        matched_entry = None
        for mod_idx in all_indices:
            if mod_idx.module_id == request.task_id.module_id:
                for cand_t in mod_idx.tasks:
                    if cand_t.task_id == request.task_id:
                        matched_entry = cand_t
                        break
                break
        if matched_entry is None:
            return None
        if (
            matched_entry.dispatch_mode == DispatchMode.COLD_ONLY
            or matched_entry.mutation_scope != SelfMutationScope.NONE
            or matched_entry.interactive_tty
        ):
            return None
        req_tmo = matched_entry.timeout_ms
        rpc_tmo = None if req_tmo is None else req_tmo + 250
        eff_tree_id = resolve_active_call_tree_id() or prop.call_tree_id or uuid.uuid4().hex
        eff_prop = replace(prop, call_tree_id=eff_tree_id, profile_mem=request.profile_mem)
        try:
            wire_payload = DataclassCodec.encode_envelope(
                DaemonRpcInvokeEnvelope(
                    task_id=request.task_id,
                    raw_input=request.raw_input,
                    workspace_root=request.workspace_root,
                    caller_cwd=request.caller_cwd,
                    caller_env=sanitize_caller_env(request.caller_env),
                    caller_surface=request.caller_surface,
                    priority=request.priority,
                    approval_scope=request.approval_scope,
                    allow_conditional=request.allow_conditional,
                    timeout_ms=req_tmo,
                    propagation=eff_prop,
                    client_owns_flight_logs=request.external_flight_owner,
                    include_presentation=request.include_presentation,
                )
            )
        except (YscbError, TypeError, ValueError):
            return None
        raw_out = call_ephemeral_daemon_rpc(
            (cache_dir, ws_root),
            wire_payload,
            on_progress=on_progress,
            cancel_token=eff_tok,
            timeout_ms=rpc_tmo,
        )
        if raw_out is None:
            return None
        if not raw_out.was_accepted:
            if eff_tok.is_cancelled:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.TASK_CANCELLED,
                        eff_tok.reason or "Task cancelled.",
                        source_task=fallback_task,
                    ),
                )
            if raw_out.error_code in (
                ErrorCode.CODEC_VALIDATION_FAILED,
                ErrorCode.PAYLOAD_TOO_LARGE,
                ErrorCode.TASK_CANCELLED,
                ErrorCode.TASK_PREEMPTED,
                ErrorCode.TASK_TIMEOUT,
            ):
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        raw_out.error_code,
                        raw_out.error_message or raw_out.error_code.value,
                        source_task=fallback_task,
                    ),
                )
            return None
        if raw_out.transport_lost:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.TRANSPORT_LOST,
                    raw_out.error_message or "Daemon connection lost after CALL_ACCEPTED; refusing automatic re-run.",
                    source_task=fallback_task,
                ),
                executed_hot=True,
            )
        if raw_out.error_code is not None:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    raw_out.error_code,
                    raw_out.error_message or raw_out.error_code.value,
                    source_task=fallback_task,
                ),
                executed_hot=True,
            )
        if raw_out.result_payload is None:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.TRANSPORT_LOST,
                    "Daemon returned empty payload after CALL_ACCEPTED; refusing automatic re-run.",
                    source_task=fallback_task,
                ),
                executed_hot=True,
            )
        try:
            reply = DataclassCodec.decode_envelope(DaemonRpcInvokeReply, raw_out.result_payload)
        except YscbError as exc:
            return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(fallback_task), executed_hot=True)
        if request.active_profiler is not None and reply.profiler_tree is not None:
            decoded_prof = decode_profiler_snapshot(reply.profiler_tree)
            if decoded_prof is not None:
                request.active_profiler.merge_subtree(decoded_prof, mount_path="DaemonRPC")
        err = reply.error.with_fallback_task(fallback_task) if reply.error is not None else None
        return TaskOutcome(
            ok=reply.ok,
            value=reply.raw_value,
            error=err,
            event_diagnostics=reply.event_diagnostics,
            teardown_diagnostics=reply.teardown_diagnostics,
            executed_hot=True,
            rendered_text=reply.rendered_text,
            exit_code=reply.exit_code,
        )

    # Why: 零匯入說明與快速前景探測路徑延後實例化重型內核，避免純查詢與錯誤旗標付出啟動成本。
    def ensure_kernel(self, *, profiler: Optional[Profiler] = None) -> ManagedKernelPort:
        """入選配profiler -> 持_lock驗會話未關並按需實例化套用方言覆寫之WorkspaceKernel -> 回WorkspaceKernel或拋DAEMON_UNAVAILABLE。"""
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "CLI kernel session is closed.")
            if self._kernel is not None:
                return self._kernel
            eff_dialect = self._dialect
            eff_raw_loc = self._raw_env_locale if self._dialect_applied else None
            prof_cm = profiler.scope_relative("Bootstrap/CreateKernel") if profiler is not None else nullcontext()
            with prof_cm:
                built = self._kernel_cls(
                    host_dir=self._host_dir,
                    yscb_root=self._yscb_root,
                    is_daemon_host=False,
                    force_cold=self._force_cold,
                    extra_modules=(),
                    yscb_script_path=self._yscb_script_path,
                    dialect=eff_dialect,
                    allow_deferred_daemon_console=True,
                    raw_env_locale_override=eff_raw_loc,
                    profiler=profiler,
                )
            self._kernel = built
            return built

    def handle_fast_foreground_daemon_start(
        self,
        *,
        console: bool,
        supervisor: bool,
        cancel_token: Optional[CancellationToken],
        profiler: Optional[Profiler],
        include_presentation: bool = False,
        ttl_override_sec: Optional[float] = None,
    ) -> TaskOutcome[JsonValue]:
        """入console/supervisor旗標、取消權杖與profiler -> 驗未取消且非跨倉後先探測既有端點，未跑則排定延遲主控台或委派核心拉起 -> 回TaskOutcome。"""
        if cancel_token is not None and cancel_token.is_cancelled:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.TASK_CANCELLED,
                    cancel_token.reason or "Task cancelled.",
                    source_task="core.daemon.start",
                ),
            )
        if is_active_cross_workspace_call():
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.ACCESS_DENIED,
                    "Cross-workspace callers are not permitted to start workspace daemon.",
                    source_task="core.daemon.start",
                ),
            )
        eff_console = bool(console and not supervisor)
        mode_label = "console" if eff_console else "supervisor"
        if profiler is not None:
            with profiler.scope_relative("Daemon/FastStartProbe"):
                live_ep = probe_daemon_endpoint(self._cache_dir, self._yscb_root)
        else:
            live_ep = probe_daemon_endpoint(self._cache_dir, self._yscb_root)
        if live_ep is not None:
            view = SystemResultView(
                "Daemon start processed.",
                {"mode": mode_label, "already_running": True, "started": False},
            )
            txt, code = format_output(view) if include_presentation else (None, None)
            return TaskOutcome(
                ok=True,
                value=DataclassCodec.encode_object(view),
                executed_hot=False,
                rendered_text=txt,
                exit_code=code,
            )
        with self._lock:
            if self._closed:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.DAEMON_UNAVAILABLE,
                        "CLI kernel session is closed.",
                        source_task="core.daemon.start",
                    ),
                )
            self._deferred_daemon_console_mode = eff_console
            self._deferred_daemon_ttl_sec = ttl_override_sec
        view = SystemResultView("Daemon start processed.", {"mode": mode_label, "started": True})
        txt, code = format_output(view) if include_presentation else (None, None)
        return TaskOutcome(
            ok=True,
            value=DataclassCodec.encode_object(view),
            executed_hot=False,
            rendered_text=txt,
            exit_code=code,
        )

    def apply_caller_dialect(self, dialect: Optional[str], raw_env_locale: Optional[str] = None) -> None:
        """入選配dialect與raw_env_locale -> 持_lock記錄呼叫端方言與語系覆寫，若內核已建立則即時同步 -> 回None。"""
        with self._lock:
            self._dialect = dialect.strip() if isinstance(dialect, str) and dialect.strip() else None
            self._raw_env_locale = raw_env_locale.strip() if isinstance(raw_env_locale, str) else None
            self._dialect_applied = True
            kernel = self._kernel
        if kernel is not None:
            kernel.apply_caller_dialect(dialect, raw_env_locale)

    def _resolve_core_output_type(self, task_id: TaskId) -> Optional[object]:
        """入TaskId -> 持_lock惰性建構並快取CoreSystemModule內建任務輸出型別映射 -> 回輸出型別或None。"""
        with self._lock:
            mapping = self._core_output_types_cache
            if mapping is None:
                mapping = {
                    bt.task_id: bt.metadata.output_type
                    for bt in CoreSystemModule().to_yscb_module().tasks()
                }
                self._core_output_types_cache = mapping
            return mapping.get(task_id)

    def resolve_task_output_type(self, task_id: TaskId) -> Optional[object]:
        """入TaskId -> 已建內核委派內核查詢，未建且屬core任務走快取映射，未建且非core任務回None -> 回輸出型別或None。"""
        with self._lock:
            kernel = self._kernel
        if kernel is not None:
            return kernel.resolve_task_output_type(task_id)
        if task_id.module_id == CORE_MODULE_ID:
            return self._resolve_core_output_type(task_id)
        return None

    def resolve_task_presentation(
        self,
        task_entry: IndexedTaskEntry,
        raw_value: JsonValue,
        *,
        render_human: bool,
    ) -> tuple[Optional[str], Optional[int]]:
        """入IndexedTaskEntry、原始JSON值與render_human -> 依輸出協定解碼並提取人類可讀摘要與自訂退出碼 -> 回(文字或None, 退出碼或None)。"""
        with self._lock:
            kernel = self._kernel
        if kernel is not None:
            return kernel.resolve_task_presentation(task_entry, raw_value, render_human=render_human)
        if task_entry.task_id.module_id == CORE_MODULE_ID:
            core_tp = self._resolve_core_output_type(task_entry.task_id)
            if core_tp is None:
                return (None, None)
            if not render_human and not task_entry.custom_exit_code:
                return (None, 0)
            try:
                with guard_standard_streams():
                    typed_val = DataclassCodec.decode(core_tp, raw_value)
                    if not render_human:
                        eff_code_only = (
                            require_pure_int(
                                typed_val.exit_code(),
                                "ExitCodeProvider.exit_code()",
                                min_val=None,
                                max_val=None,
                            )
                            if isinstance(typed_val, ExitCodeProvider)
                            else 0
                        )
                        return (None, eff_code_only)
                    txt, code = format_output(typed_val)
                eff_code = int(code) if isinstance(typed_val, ExitCodeProvider) else 0
                return (txt, eff_code)
            except (TypeError, ValueError, YscbError):
                return (None, None)
        needs_custom = (render_human and task_entry.custom_render) or task_entry.custom_exit_code
        if not needs_custom:
            return (None, None)
        return self.ensure_kernel().resolve_task_presentation(task_entry, raw_value, render_human=render_human)

    def has_deferred_daemon(self) -> bool:
        """入self -> 持_lock查詢內核或本會話是否掛載待於CLI尾端阻塞執行之前景Daemon -> 回bool。"""
        with self._lock:
            if self._kernel is not None:
                return self._kernel.has_deferred_daemon()
            return self._deferred_daemon_console_mode is not None

    def run_deferred_daemon(self, *, on_ready: Optional[Callable[[], None]] = None) -> tuple[bool, int]:
        """入選配on_ready回呼 -> 消費延遲前景Daemon旗標並啟動WorkspaceKernel前景監督迴圈 -> 回(是否執行, 退出碼)元組。"""
        with self._lock:
            kernel = self._kernel
            run_mode = self._deferred_daemon_console_mode
            ttl_sec = self._deferred_daemon_ttl_sec
            self._deferred_daemon_console_mode = None
            self._deferred_daemon_ttl_sec = None
        if kernel is not None:
            return kernel.run_deferred_daemon(on_ready=on_ready)
        if run_mode is None:
            return (False, 0)
        res = self._run_deferred_daemon_fn(
            self._host_dir,
            self._yscb_root,
            self._yscb_script_path,
            run_mode,
            on_ready,
            ttl_sec,
        )
        with self._lock:
            self._post_close_exit_code = res.post_close_rc
        return (res.acquired_lock, res.daemon_rc)

    def consume_post_close_exit_code(self) -> Optional[int]:
        """入self -> 持_lock取出並清除關閉後覆寫退出碼（已建內核則委派內核消費） -> 回int或None。"""
        with self._lock:
            kernel = self._kernel
            rc = self._post_close_exit_code
            self._post_close_exit_code = None
        if kernel is not None:
            return kernel.consume_post_close_exit_code()
        return rc

    def close(self) -> None:
        """入self -> 持_lock標記會話已關閉並冪等關閉已實例化之WorkspaceKernel -> 回None。"""
        with self._lock:
            self._closed = True
            kernel = self._kernel
        if kernel is not None:
            kernel.close()
