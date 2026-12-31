"""職責:SDK啟動工廠註冊表、惰性工作區組態橋接、備援子倉派發池與請求編碼輔助。
信任:入站請求DTO與擴充點清單經DataclassCodec與嚴格JSON驗證。
並發:BootstrapRegistry採ClassVar鎖,LazySdkWorkspaceContext與子池各持獨立RLock。
"""

from __future__ import annotations

import dataclasses
import threading
from typing import Callable, ClassVar, Final, Mapping, Optional, Sequence, TypeAlias
import weakref

from core.execution.rpc import DaemonConnectionConfig
from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    BoundTask,
    ConfigViewPort,
    DispatcherHostOptions,
    ModuleRuntimeServices,
    RuntimeDispatcher,
    TaskContext,
    TaskRouteSpec,
    YscbModule,
    build_default_module_services,
    build_workspace_module_services_factory,
    resolve_vfs_access_policy,
)
from core.foundation import (
    SCALAR_VO_TYPES,
    DataclassCodec,
    ErrorCode,
    EventId,
    FlightLogConfig,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    TaskId,
    YscbError,
    clone_strict_json_object,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
    extract_registered_module_ids_strict,
)
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    ExtensionPointSpec,
    core_builtin_extension_points,
    discover_installed_manifests_map,
)
from core.surface.sdk.client_discovery import (
    SdkWorkspaceModuleProvider,
    compute_sdk_disk_tokens,
    discover_initialized_host_context,
    is_symlink_or_reparse_path,
    load_disk_core_route_specs,
)
from core.surface.sdk.declarative import InMemoryModule, Module, lookup_compiled_module_contracts

_NON_READONLY_SPACE_GRANT_SCHEMES: Final[frozenset[str]] = frozenset({"storage", "config"})
_CLIENT_SCALAR_VO_TYPES: Final[tuple[type[object], ...]] = tuple(SCALAR_VO_TYPES)


@dataclasses.dataclass(frozen=True, slots=True)
class SdkCoreSessionHandle:
    """SDK內核會話句柄;slots攜帶core_module與DI回呼"""

    core_module: YscbModule
    close: Callable[[], None]
    bind_modules: Optional[Callable[[Sequence[YscbModule]], None]] = None
    bind_dispatcher: Optional[Callable[[Callable[[object], None]], None]] = None
    flush_post_call: Optional[Callable[[], None]] = None


SdkCoreSessionFactory: TypeAlias = Callable[
    [HostPath, HostPath],
    Optional[SdkCoreSessionHandle],
]
SdkChildDispatcherFactory: TypeAlias = Callable[
    [Optional[HostPath], HostPath],
    Optional[tuple[Callable[[HostPath], object], Callable[[], None]]],
]


class _SdkBootstrapRegistry:
    """SDK啟動器控制反轉註冊表;ClassVar鎖護雙工廠"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _CORE_SESSION_FACTORY: ClassVar[Optional[SdkCoreSessionFactory]] = None
    _CHILD_DISPATCHER_FACTORY: ClassVar[Optional[SdkChildDispatcherFactory]] = None

    @classmethod
    def register_core_session_factory(cls, factory: Optional[SdkCoreSessionFactory]) -> None:
        """入factory->驗可呼叫加鎖寫入->無|拋錯"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkCoreSessionFactory must be callable or None")
        with cls._LOCK:
            cls._CORE_SESSION_FACTORY = factory

    @classmethod
    def resolve_core_session_factory(cls) -> Optional[SdkCoreSessionFactory]:
        """入()->加鎖讀會話工廠->回工廠|None"""
        with cls._LOCK:
            return cls._CORE_SESSION_FACTORY

    @classmethod
    def register_child_dispatcher_factory(cls, factory: Optional[SdkChildDispatcherFactory]) -> None:
        """入factory->驗可呼叫加鎖寫入->無|拋錯"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkChildDispatcherFactory must be callable or None")
        with cls._LOCK:
            cls._CHILD_DISPATCHER_FACTORY = factory

    @classmethod
    def resolve_child_dispatcher_factory(cls) -> Optional[SdkChildDispatcherFactory]:
        """入()->加鎖讀子派發器工廠->回工廠|None"""
        with cls._LOCK:
            return cls._CHILD_DISPATCHER_FACTORY


def register_sdk_core_session_factory(factory: Optional[SdkCoreSessionFactory]) -> None:
    """入factory->註冊SDK內核會話工廠->無|拋錯"""
    _SdkBootstrapRegistry.register_core_session_factory(factory)


def register_sdk_child_dispatcher_factory(factory: Optional[SdkChildDispatcherFactory]) -> None:
    """入factory->註冊SDK子派發器工廠->無|拋錯"""
    _SdkBootstrapRegistry.register_child_dispatcher_factory(factory)


def coerce_yscb_modules(modules: Sequence[Module | InMemoryModule]) -> tuple[YscbModule, ...]:
    """入mods->轉YscbModule->回tuple|拋錯"""
    if isinstance(modules, (str, bytes, bytearray, memoryview)) or not isinstance(modules, Sequence):
        raise TypeError(f"modules must be a Sequence of Module or InMemoryModule, got {type(modules).__name__}")
    converted: list[YscbModule] = []
    for item in modules:
        if isinstance(item, (Module, InMemoryModule)):
            converted.append(item.to_yscb_module())
        else:
            raise TypeError(f"Expected Module or InMemoryModule instance, got {type(item).__name__}")
    return tuple(converted)


def encode_call_input(req: object) -> JsonObject:
    """入req->編DTO/dict拒VO->回dict|拋錯"""
    if req is None:
        return {}
    if isinstance(req, Mapping):
        return clone_strict_json_object(req)
    if isinstance(req, _CLIENT_SCALAR_VO_TYPES):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"YscbClient.call req must encode as a JSON object (None, Mapping, or request @dataclass DTO), got scalar value object {type(req).__name__}",
        )
    if dataclasses.is_dataclass(req) and not isinstance(req, type):
        return DataclassCodec.encode_object(req)
    raise YscbError(
        ErrorCode.CODEC_VALIDATION_FAILED,
        f"YscbClient.call req must be None, Mapping, or dataclass instance, got {type(req).__name__}",
    )


def extract_sdk_live_extension_specs(
    user_modules: Sequence[YscbModule],
) -> dict[ModuleId, Sequence[ExtensionPointSpec[object]]]:
    """入mods->收擴充點->回dict"""
    specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = {
        CORE_MODULE_ID: core_builtin_extension_points(),
    }
    for mod in user_modules:
        _cfg_cls, eps = lookup_compiled_module_contracts(mod)
        if eps:
            specs[mod.module_id] = eps
    return specs


def build_sdk_flight_log_config(config_view: ConfigViewPort) -> FlightLogConfig:
    """入view->解碼observability->回組態"""
    try:
        raw_obs = config_view.get_module_value(CORE_MODULE_ID, "observability", None)
    except (OSError, ValueError, YscbError):
        return FlightLogConfig()
    if isinstance(raw_obs, Mapping):
        try:
            return DataclassCodec.decode(FlightLogConfig, raw_obs)
        except (ValueError, TypeError, KeyError, YscbError):
            return FlightLogConfig()
    return FlightLogConfig()


class _UnboundCoreRouteStubTask(BoundTask):
    """core佔位任務;存路由規格"""

    def __init__(self, spec: TaskRouteSpec) -> None:
        """入spec->綁唯讀規格->無"""
        self._spec = spec

    @property
    def task_id(self) -> TaskId:
        """入()->回TaskId"""
        return self._spec.task_id

    @property
    def route_spec(self) -> TaskRouteSpec:
        """入()->回TaskRouteSpec"""
        return self._spec

    @property
    def interactive_tty(self) -> bool:
        """入()->回TTY bool"""
        return self._spec.interactive_tty

    def map_subscription_batch(
        self,
        event_id: EventId,
        raw_payloads: Sequence[JsonObject],
    ) -> tuple[bool, JsonObject]:
        """入id/batch->直通->回True與{}"""
        _ = (self, event_id, raw_payloads)
        return (True, {})

    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入in/ctx->冷執行攔截->拋YscbError"""
        _ = (raw_input, ctx)
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "Cold execution of built-in 'core.*' tasks requires importing 'core.surface.bootstrap' first.",
            remediation="Import 'core.surface.bootstrap' before instantiating YscbClient, or start the workspace daemon.",
            source_task=str(self._spec.task_id),
        )


class UnboundCoreRouteStubModule(YscbModule):
    """core佔位模組;存唯讀任務tuple"""

    def __init__(self, specs: Sequence[TaskRouteSpec]) -> None:
        """入specs->建任務tuple->無"""
        self._bound = tuple(_UnboundCoreRouteStubTask(s) for s in specs)

    @property
    def module_id(self) -> ModuleId:
        """入()->回CORE_MODULE_ID"""
        return CORE_MODULE_ID

    def tasks(self) -> Sequence[BoundTask]:
        """入()->回任務Sequence"""
        return self._bound


class LazySdkWorkspaceContext(ConfigViewPort):
    """延遲組態橋接;RLock護ConfigStore/聚合器"""

    def __init__(
        self,
        workspace_root: HostPath,
        *,
        live_specs: Optional[Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]] = None,
    ) -> None:
        """入root/specs->建RLock試綁->無"""
        self._workspace_root = workspace_root
        self._live_specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = (
            dict(live_specs) if live_specs is not None else {CORE_MODULE_ID: core_builtin_extension_points()}
        )
        self._lock = threading.RLock()
        self._host_dir: Optional[HostPath] = None
        self._config_store: Optional[ConfigStore] = None
        self._contributes: Optional[ContributesAggregator] = None
        self._svc_factory: Optional[Callable[[ModuleId], ModuleRuntimeServices]] = None
        _ = self._ensure_bound_locked()

    def _discover_filtered_manifests_locked(self) -> tuple[ModuleManifest, ...]:
        """入()/鎖->濾白名單清單->回tuple"""
        raw_mfs = discover_installed_manifests_map(self._workspace_root)
        user_mids = frozenset(self._live_specs.keys()) | {CORE_MODULE_ID}
        if self._host_dir is not None:
            extracted = extract_registered_module_ids_strict(self._host_dir, self._workspace_root)
            allowed = (extracted if extracted is not None else frozenset({CORE_MODULE_ID})) | user_mids
            return tuple(mf for mid, mf in raw_mfs.items() if mid in allowed)
        for chk_dir in (
            self._workspace_root.path,
            *( [self._workspace_root.path.parent] if self._workspace_root.path.name == ".yscb" else [] ),
        ):
            cand_cfg = chk_dir / "yscb.config.json"
            if cand_cfg.is_file() and not is_symlink_or_reparse_path(cand_cfg):
                return tuple(mf for mid, mf in raw_mfs.items() if mid in user_mids)
        return tuple(raw_mfs.values())

    def _build_contributes_aggregator_locked(self) -> ContributesAggregator:
        """入()/鎖->建聚合器->回聚合器"""
        manifests = self._discover_filtered_manifests_locked()
        auth_ro: dict[str, frozenset[str]] = {}
        if self._config_store is not None:
            acc_pol = resolve_vfs_access_policy(self._config_store)
            for mid, schs in acc_pol.extra_writable_schemes.items():
                filtered = schs - _NON_READONLY_SPACE_GRANT_SCHEMES
                if filtered:
                    auth_ro[mid.value] = filtered
        return ContributesAggregator(
            yscb_root=self._workspace_root,
            manifests=manifests,
            live_specs=self._live_specs,
            authorized_readonly_schemes=auth_ro,
        )

    def _ensure_bound_locked(self) -> Optional[ConfigStore]:
        """入()/鎖->惰性綁store->回store|None"""
        if self._host_dir is not None and not (self._host_dir.path / "yscb.config.json").is_file():
            self._host_dir = None
            self._config_store = None
            self._contributes = None
            self._svc_factory = None
        if self._config_store is None:
            disc_host, disc_cfg = discover_initialized_host_context(self._workspace_root)
            if disc_host is not None and disc_cfg is not None:
                self._host_dir = disc_host
                self._config_store = disc_cfg
                agg = self._build_contributes_aggregator_locked()
                self._contributes = agg
                self._svc_factory = build_workspace_module_services_factory(
                    disc_host,
                    self._workspace_root,
                    config_store=disc_cfg,
                    contributes_aggregator=agg,
                )
        return self._config_store

    @property
    def host_dir(self) -> Optional[HostPath]:
        """入()->鎖同步->回HostPath|None"""
        with self._lock:
            _ = self._ensure_bound_locked()
            return self._host_dir

    def get_module_value(self, module_id: ModuleId, dotted_key: str, default: JsonValue = None) -> JsonValue:
        """入id/k/dflt->鎖查值->回JsonValue"""
        with self._lock:
            cfg = self._ensure_bound_locked()
        return default if cfg is None else cfg.get_module_value(module_id, dotted_key, default=default)

    def fingerprint(self) -> str:
        """入()->鎖取指紋->回str"""
        with self._lock:
            cfg = self._ensure_bound_locked()
        return "" if cfg is None else cfg.fingerprint()

    def reload(self) -> None:
        """入()->鎖重載store/聚合器->無"""
        with self._lock:
            cfg = self._ensure_bound_locked()
            if cfg is not None and self._host_dir is not None:
                cfg.reload()
                agg = self._build_contributes_aggregator_locked()
                self._contributes = agg
                self._svc_factory = build_workspace_module_services_factory(
                    self._host_dir,
                    self._workspace_root,
                    config_store=cfg,
                    contributes_aggregator=agg,
                )
            else:
                self._contributes = None

    def resolve_module_services(self, module_id: ModuleId) -> ModuleRuntimeServices:
        """入id->取綁定或預設服務->回服務"""
        with self._lock:
            _ = self._ensure_bound_locked()
            fac = self._svc_factory
        if fac is not None:
            return fac(module_id)
        base_svcs = build_default_module_services(self._workspace_root, module_id)
        ws_root = self._workspace_root
        live_specs = self._live_specs

        def _load_uninit_contrib() -> AggregatedContributes:
            with self._lock:
                manifests = self._discover_filtered_manifests_locked()
            agg = ContributesAggregator(
                yscb_root=ws_root,
                manifests=manifests,
                live_specs=live_specs,
            )
            return agg.aggregate(module_id)

        return dataclasses.replace(base_svcs, contributes_loader=_load_uninit_contrib)


@dataclasses.dataclass(slots=True)
class _CachedPeerChildEntry:
    """子池快取項;slots存派發器與指紋"""

    dispatcher: RuntimeDispatcher
    peer_ctx: LazySdkWorkspaceContext
    closers: list[Callable[[], None]]
    mods_token: str
    cfg_token: str
    core_bound: bool = False


class FallbackSdkChildDispatcherPool:
    """子派發池;RLock護_children/_retired"""

    def __init__(self, use_rpc: bool) -> None:
        """入rpc->建RLock與池->無"""
        self._use_rpc = use_rpc
        self._lock = threading.RLock()
        self._closed = False
        self._children: dict[str, _CachedPeerChildEntry] = {}
        self._retired: list[_CachedPeerChildEntry] = []

    def resolve_child(self, peer_ws: HostPath) -> RuntimeDispatcher:
        """入ws->依指紋複用或建->回派發器|拋錯"""
        disc_host, disc_store = discover_initialized_host_context(peer_ws)
        if disc_host is None or disc_store is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Target peer workspace '{peer_ws}' is not an initialized YSCB workspace.",
            )
        cur_mods_tok, cur_cfg_tok = compute_sdk_disk_tokens(peer_ws, disc_host)
        key = peer_ws.comparison_key
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "SDK child workspace dispatcher pool is closed.")
            existing = self._children.get(key)
            if existing is not None:
                if existing.mods_token == cur_mods_tok and (
                    existing.core_bound or _SdkBootstrapRegistry.resolve_core_session_factory() is None
                ):
                    if existing.cfg_token != cur_cfg_tok:
                        existing.peer_ctx.reload()
                        existing.dispatcher.reload_config_and_contributes(emit_event=False)
                        existing.cfg_token = cur_cfg_tok
                    return existing.dispatcher
                self._retired.append(existing)
                del self._children[key]

            peer_ctx = LazySdkWorkspaceContext(peer_ws)
            peer_host = peer_ctx.host_dir or disc_host
            peer_cache = peer_ws.join(DEFAULT_CACHE_DIRNAME)
            closers: list[Callable[[], None]] = []
            in_mem: list[YscbModule] = []
            core_sess_factory = _SdkBootstrapRegistry.resolve_core_session_factory()
            core_bound = False
            core_handle: Optional[SdkCoreSessionHandle] = None
            if core_sess_factory is not None:
                built_core = core_sess_factory(peer_host, peer_ws)
                if built_core is not None:
                    if isinstance(built_core, SdkCoreSessionHandle) and isinstance(built_core.core_module, YscbModule):
                        core_handle = built_core
                        in_mem.append(built_core.core_module)
                        closers.append(built_core.close)
                        core_bound = True
                    else:
                        raise TypeError("SdkCoreSessionFactory must return an SdkCoreSessionHandle or None")
            if not core_bound:
                stub_routes = load_disk_core_route_specs(peer_ws)
                if stub_routes:
                    in_mem.append(UnboundCoreRouteStubModule(stub_routes))
            conn_cfg = DaemonConnectionConfig(
                enabled=self._use_rpc,
                auto_spawn=False,
                strict_hot_dispatch=False,
            )
            opts = DispatcherHostOptions(
                in_memory_modules=tuple(in_mem),
                config_view=peer_ctx,
                connection_config=conn_cfg,
                child_dispatcher_factory=self.resolve_child,
                peer_cache_dir_resolver=lambda p: p.join(DEFAULT_CACHE_DIRNAME),
                owns_child_dispatchers=False,
                is_managed_child=True,
                module_services_factory=peer_ctx.resolve_module_services,
                worker_host_dir=peer_host,
                on_post_call_sync=(core_handle.flush_post_call if core_handle is not None else None),
            )
            try:
                disp = RuntimeDispatcher(
                    workspace_root=peer_ws,
                    cache_dir=peer_cache,
                    module_provider=SdkWorkspaceModuleProvider(peer_ws, frozenset(), host_dir=peer_host),
                    options=opts,
                )
            except BaseException:
                for fn in reversed(closers):
                    try:
                        fn()
                    except (OSError, YscbError, RuntimeError):
                        pass
                raise
            if core_handle is not None and core_handle.bind_dispatcher is not None:
                disp_ref = weakref.ref(disp)

                def _bind_peer_child(peer_disp: object) -> None:
                    owner_disp = disp_ref()
                    if owner_disp is not None:
                        owner_disp.bind_peer_dispatcher(peer_disp)

                core_handle.bind_dispatcher(_bind_peer_child)
            entry = _CachedPeerChildEntry(
                dispatcher=disp,
                peer_ctx=peer_ctx,
                closers=closers,
                mods_token=cur_mods_tok,
                cfg_token=cur_cfg_tok,
                core_bound=core_bound,
            )
            self._children[key] = entry
            return disp

    def close(self) -> None:
        """入()->鎖關子池->無"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            items = [*self._children.values(), *self._retired]
            self._children.clear()
            self._retired.clear()
        errors: list[str] = []
        for entry in items:
            try:
                errs = entry.dispatcher.shutdown()
                errors.extend(err.message for err in errs)
            except (OSError, YscbError, RuntimeError) as exc:
                errors.append(str(exc))
            for fn in reversed(entry.closers):
                try:
                    fn()
                except (OSError, YscbError, RuntimeError) as exc:
                    errors.append(str(exc))
        if errors:
            raise YscbError(ErrorCode.TEARDOWN_ERROR, f"SDK child dispatcher pool close failed: {'; '.join(errors)}")
