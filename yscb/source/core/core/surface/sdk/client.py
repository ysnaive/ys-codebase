"""職責:YscbClient雙鎖生命週期狀態機、熱重綁、租約呼叫與優雅關閉;探索與橋接委派同層子模組。
信任:入站請求與進度回呼經DataclassCodec與嚴格型別驗證。
並發:嚴守_disk_sync_lock -> _lifecycle_cond雙鎖階層,拒絕同執行緒重入關閉。
"""

from __future__ import annotations

import dataclasses
import threading
from typing import Callable, ClassVar, Final, Mapping, Optional, Sequence, TypeVar, cast, overload
import uuid
import weakref

from core.execution.rpc import DaemonConnectionConfig, PersistentRpcSession
from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DispatcherHostOptions,
    Empty,
    InvokeRequest,
    RuntimeDispatcher,
    SelfMutationScope,
    TaskOutcome,
    TaskRef,
    TaskRouteSpec,
    YscbModule,
    resolve_active_call_tree_id,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    FlightLogRouter,
    HostPath,
    JsonObject,
    JsonValue,
    ProgressEvent,
    TaskId,
    YscbError,
    is_public_env_truthy,
    read_flight_log_env,
    require_pure_bool,
    require_pure_str,
)
from core.surface.sdk.client_discovery import (
    SdkWorkspaceModuleProvider,
    compute_sdk_disk_tokens,
    has_forbidden_symlink_in_path,
    is_symlink_or_reparse_path,
    load_disk_core_route_specs,
)
from core.surface.sdk.client_support import (
    FallbackSdkChildDispatcherPool,
    LazySdkWorkspaceContext as _LazySdkWorkspaceContext,
    _SdkBootstrapRegistry,
    SdkCoreSessionHandle,
    UnboundCoreRouteStubModule,
    build_sdk_flight_log_config,
    coerce_yscb_modules,
    encode_call_input,
    extract_sdk_live_extension_specs,
)
from core.surface.sdk.declarative import InMemoryModule, Module

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")


class _ConnectContext:
    """RPC之TLS容器;以ClassVar雙檢鎖惰性初始化，避免類別定義期建立可變狀態。"""

    _STATE: ClassVar[Optional[threading.local]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _ensure_local(cls) -> threading.local:
        """入()->雙檢鎖建TLS->回local"""
        if cls._STATE is None:
            with cls._INIT_LOCK:
                if cls._STATE is None:
                    cls._STATE = threading.local()
        return cls._STATE

    @classmethod
    def begin_connect(cls) -> bool:
        """入()->設use_rpc=True->回bool"""
        tls = cls._ensure_local()
        try:
            prev = bool(tls.use_rpc)
        except AttributeError:
            prev = False
        tls.use_rpc = True
        return prev

    @classmethod
    def end_connect(cls, prev: bool) -> None:
        """入prev->還原use_rpc->無"""
        cls._ensure_local().use_rpc = prev

    @classmethod
    def is_connect_active(cls) -> bool:
        """入()->讀use_rpc->回bool"""
        tls = cls._ensure_local()
        try:
            return bool(tls.use_rpc)
        except AttributeError:
            return False


_COLD_CORE_CONFIG_SPACE_TASKS: Final[frozenset[str]] = frozenset(
    {
        "core.config.set",
        "core.config.unset",
        "core.config.reload",
        "core.config.on_changed",
        "core.space.set_dynamic",
        "core.space.clear_dynamic",
    }
)
_TRUTHY_SDK_ENV_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_PROGRESS_EVENT_KEYS: Final[frozenset[str]] = frozenset({"phase", "completed", "total", "message"})


@dataclasses.dataclass(frozen=True, slots=True)
class _DispatcherBundle:
    """派發束DTO;存dispatcher/closers"""

    dispatcher: RuntimeDispatcher
    closers: list[Callable[[], None]]
    post_syncs: list[Callable[[], None]]
    core_bound: bool
    child_factory_bound: bool
    stub_routes: tuple[TaskRouteSpec, ...]


class YscbClient:
    """SDK客戶端;雙鎖護熱重綁、租約與關閉"""

    def __init__(
        self,
        workspace_root: HostPath,
        *,
        modules: Sequence[Module | InMemoryModule] = (),
    ) -> None:
        """入root/mods->建RPC與束->無|拋錯"""
        if not isinstance(workspace_root, HostPath):
            raise TypeError(f"workspace_root must be HostPath, got {type(workspace_root).__name__}")
        user_modules = coerce_yscb_modules(modules)
        self._user_modules: tuple[YscbModule, ...] = user_modules
        self._has_user_core_module = any(m.module_id == CORE_MODULE_ID for m in user_modules)
        self._workspace_root = workspace_root
        self._owned_closers: list[Callable[[], None]] = []
        self._post_call_syncs: list[Callable[[], None]] = []
        self._core_session_bound: bool = False
        self._bound_core_stub_routes: tuple[TaskRouteSpec, ...] = ()
        cache_dir = workspace_root.join(DEFAULT_CACHE_DIRNAME)
        self._cache_dir = cache_dir
        use_rpc = _ConnectContext.is_connect_active()
        self._use_rpc = use_rpc
        self._rpc_session: Optional[PersistentRpcSession] = (
            PersistentRpcSession(cache_dir=cache_dir, workspace_root=workspace_root) if use_rpc else None
        )
        self._lazy_ws_ctx = _LazySdkWorkspaceContext(workspace_root, live_specs=extract_sdk_live_extension_specs(user_modules))
        disc_host = self._lazy_ws_ctx.host_dir
        self._bound_host_dir: Optional[HostPath] = disc_host
        try:
            bundle = self._create_dispatcher_bundle(disc_host)
        except BaseException:
            if self._rpc_session is not None:
                self._rpc_session.close()
            raise
        self._dispatcher = bundle.dispatcher
        self._owned_closers = bundle.closers
        self._post_call_syncs = bundle.post_syncs
        self._core_session_bound = bundle.core_bound
        self._child_factory_bound = bundle.child_factory_bound
        self._bound_core_stub_routes = bundle.stub_routes
        self._late_core_bundle: Optional[_DispatcherBundle] = None
        self._lifecycle_cond = threading.Condition()
        self._closing = False
        self._closed = False
        self._in_flight_calls = 0
        self._active_call_threads: dict[int, int] = {}
        self._active_call_trees: dict[str, int] = {}
        self._disk_sync_lock = threading.RLock()
        self._last_mods_token, self._last_cfg_token = compute_sdk_disk_tokens(
            workspace_root,
            disc_host,
        )

    def _create_dispatcher_bundle(
        self,
        disc_host: Optional[HostPath],
    ) -> _DispatcherBundle:
        """入host->組core/日誌/子池/派發器->回束"""
        closers: list[Callable[[], None]] = []
        post_syncs: list[Callable[[], None]] = []
        all_in_mem: list[YscbModule] = list(self._user_modules)
        core_bound = False
        child_factory_bound = False
        stub_routes: tuple[TaskRouteSpec, ...] = ()
        core_handle: Optional[SdkCoreSessionHandle] = None
        try:
            if not any(m.module_id == CORE_MODULE_ID for m in all_in_mem):
                core_sess_factory = _SdkBootstrapRegistry.resolve_core_session_factory()
                if core_sess_factory is not None:
                    built_core = core_sess_factory(disc_host or self._workspace_root, self._workspace_root)
                    if built_core is not None:
                        if not isinstance(built_core, SdkCoreSessionHandle) or not isinstance(
                            built_core.core_module, YscbModule
                        ):
                            raise TypeError("SdkCoreSessionFactory must return an SdkCoreSessionHandle or None")
                        core_handle = built_core
                        all_in_mem.insert(0, built_core.core_module)
                        closers.append(built_core.close)
                        if built_core.flush_post_call is not None:
                            post_syncs.append(built_core.flush_post_call)
                        if built_core.bind_modules is not None and self._user_modules:
                            built_core.bind_modules(self._user_modules)
                        core_bound = True
                if not core_bound:
                    stub_routes = load_disk_core_route_specs(self._workspace_root)
                    if stub_routes:
                        all_in_mem.insert(0, UnboundCoreRouteStubModule(stub_routes))

            yscb_modules = tuple(all_in_mem)
            flight_router: Optional[FlightLogRouter] = None
            if (
                disc_host is not None
                and not has_forbidden_symlink_in_path(self._cache_dir.path)
                and not is_symlink_or_reparse_path(self._cache_dir.path)
            ):
                flight_router = FlightLogRouter(
                    self._cache_dir.join("logs"),
                    config=build_sdk_flight_log_config(self._lazy_ws_ctx),
                    env=read_flight_log_env(),
                )
                closers.append(flight_router.close)
            child_disp_fn: Optional[Callable[[HostPath], RuntimeDispatcher]] = None
            child_pool_factory = _SdkBootstrapRegistry.resolve_child_dispatcher_factory()
            if child_pool_factory is not None:
                built_child_pool = child_pool_factory(disc_host, self._workspace_root)
                if built_child_pool is not None:
                    raw_child_fn, child_closer = built_child_pool
                    closers.append(child_closer)
                    child_disp_fn = cast(Callable[[HostPath], RuntimeDispatcher], raw_child_fn)
                    child_factory_bound = True
            if child_disp_fn is None:
                fb_pool = FallbackSdkChildDispatcherPool(self._use_rpc)
                closers.append(fb_pool.close)
                child_disp_fn = fb_pool.resolve_child
            conn_cfg = DaemonConnectionConfig(
                enabled=self._use_rpc,
                auto_spawn=False,
                strict_hot_dispatch=False,
            )
            options = DispatcherHostOptions(
                config_view=self._lazy_ws_ctx,
                connection_config=conn_cfg,
                persistent_rpc_session=self._rpc_session,
                child_dispatcher_factory=child_disp_fn,
                peer_cache_dir_resolver=(
                    (lambda peer_ws: peer_ws.join(DEFAULT_CACHE_DIRNAME)) if child_disp_fn is not None else None
                ),
                owns_child_dispatchers=False,
                in_memory_modules=yscb_modules,
                module_services_factory=self._lazy_ws_ctx.resolve_module_services,
                worker_host_dir=disc_host,
                flight_log_router=flight_router,
                on_post_call_sync=(core_handle.flush_post_call if core_handle is not None else None),
            )
            in_mem_ids = frozenset(m.module_id for m in yscb_modules)
            disp = RuntimeDispatcher(
                workspace_root=self._workspace_root,
                cache_dir=self._cache_dir,
                module_provider=SdkWorkspaceModuleProvider(self._workspace_root, in_mem_ids, host_dir=disc_host),
                options=options,
            )
            if core_handle is not None and core_handle.bind_dispatcher is not None:
                disp_ref = weakref.ref(disp)

                def _bind_peer_disp(peer_disp: object) -> None:
                    owner_disp = disp_ref()
                    if owner_disp is not None:
                        owner_disp.bind_peer_dispatcher(peer_disp)

                core_handle.bind_dispatcher(_bind_peer_disp)
            return _DispatcherBundle(disp, closers, post_syncs, core_bound, child_factory_bound, stub_routes)
        except BaseException:
            for closer in reversed(closers):
                try:
                    closer()
                except (OSError, YscbError, RuntimeError):
                    pass
            raise

    def _rebind_dispatcher_host_locked(self, new_host: Optional[HostPath]) -> None:
        """入host/鎖->換新束關舊束->無"""
        bundle = self._create_dispatcher_bundle(new_host)
        old_disp = self._dispatcher
        old_closers = list(self._owned_closers)
        extra_retired: list[_DispatcherBundle] = []
        if self._late_core_bundle is not None:
            extra_retired.append(self._late_core_bundle)
            self._late_core_bundle = None
        self._dispatcher = bundle.dispatcher
        self._owned_closers = bundle.closers
        self._post_call_syncs = bundle.post_syncs
        self._core_session_bound = bundle.core_bound
        self._child_factory_bound = bundle.child_factory_bound
        self._bound_core_stub_routes = bundle.stub_routes
        self._bound_host_dir = new_host
        try:
            old_disp.shutdown()
        finally:
            for closer in reversed(old_closers):
                try:
                    closer()
                except (OSError, YscbError, RuntimeError):
                    pass
            for rb in extra_retired:
                try:
                    rb.dispatcher.shutdown()
                except (OSError, YscbError, RuntimeError):
                    pass
                for rc in reversed(rb.closers):
                    try:
                        rc()
                    except (OSError, YscbError, RuntimeError):
                        pass

    @classmethod
    def local(
        cls,
        workspace_root: HostPath,
        *modules: Module | InMemoryModule,
    ) -> YscbClient:
        """入root/mods->建本地Client->回YscbClient"""
        return cls(workspace_root, modules=modules)

    @classmethod
    def connect(cls, workspace_root: HostPath) -> YscbClient:
        """入root->啟RPC建Client->回YscbClient"""
        prev = _ConnectContext.begin_connect()
        try:
            return cls(workspace_root)
        finally:
            _ConnectContext.end_connect(prev)

    @overload
    def call(
        self,
        task_id: TaskRef[Empty, TOut],
        req: Optional[Empty] = None,
        *,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskRef[TIn, TOut],
        req: TIn,
        *,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskId | str,
        req: object = None,
        *,
        output_type: type[TOut],
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskId | str,
        req: object = None,
        *,
        output_type: None = None,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[JsonValue]: ...

    def call(
        self,
        task_id: TaskRef[TIn, TOut] | TaskId | str,
        req: object = None,
        *,
        output_type: Optional[type[TOut]] = None,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入id/req->持租約派發->回TaskOutcome|拋錯"""
        ident = threading.get_ident()
        call_tree_id = resolve_active_call_tree_id() or f"sdk-{uuid.uuid4().hex}"
        with self._lifecycle_cond:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.TEARDOWN_ERROR, "YscbClient is already closed")
            self._in_flight_calls += 1
            self._active_call_threads[ident] = self._active_call_threads.get(ident, 0) + 1
            self._active_call_trees[call_tree_id] = self._active_call_trees.get(call_tree_id, 0) + 1
        try:
            return self._execute_call_under_lease(
                task_id,
                req,
                call_tree_id=call_tree_id,
                output_type=output_type,
                cwd=cwd,
                env=env,
                force_cold=force_cold,
                cancel_token=cancel_token,
                approval_scope=approval_scope,
                on_progress=on_progress,
            )
        finally:
            with self._lifecycle_cond:
                rem = self._active_call_threads.get(ident, 1) - 1
                if rem <= 0:
                    self._active_call_threads.pop(ident, None)
                else:
                    self._active_call_threads[ident] = rem
                rem_ct = self._active_call_trees.get(call_tree_id, 1) - 1
                if rem_ct <= 0:
                    self._active_call_trees.pop(call_tree_id, None)
                else:
                    self._active_call_trees[call_tree_id] = rem_ct
                self._in_flight_calls -= 1
                if self._in_flight_calls <= 0:
                    self._lifecycle_cond.notify_all()

    def _execute_call_under_lease(
        self,
        task_id: TaskRef[TIn, TOut] | TaskId | str,
        req: object,
        *,
        call_tree_id: str,
        output_type: Optional[type[TOut]],
        cwd: Optional[HostPath],
        env: Optional[Mapping[str, str]],
        force_cold: bool,
        cancel_token: Optional[CancellationToken],
        approval_scope: frozenset[TaskId],
        on_progress: Optional[Callable[[ProgressEvent], None]],
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入req/租約->同步磁碟並invoke->回TaskOutcome"""
        eff_output_type: Optional[type[object]] = output_type
        if isinstance(task_id, TaskRef):
            tid = task_id.task_id
            if output_type is not None and output_type != task_id.output_type:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        f"Conflicting output_type {output_type!r} for TaskRef '{tid}' expecting {task_id.output_type!r}.",
                        source_task=str(tid),
                    ),
                )
            eff_output_type = task_id.output_type
            if req is None:
                if task_id.input_type is Empty:
                    encoded_input: JsonObject = {}
                else:
                    return TaskOutcome(
                        ok=False,
                        error=ErrorDetail(
                            ErrorCode.CODEC_VALIDATION_FAILED,
                            f"TaskRef '{tid}' requires input of type {task_id.input_type!r}.",
                            source_task=str(tid),
                        ),
                    )
            else:
                try:
                    encoded_input = DataclassCodec.encode_object(req, expected_type=task_id.input_type)
                except YscbError as exc:
                    return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        else:
            tid = task_id if isinstance(task_id, TaskId) else TaskId(require_pure_str(task_id, "task_id", non_empty=True))
            encoded_input = encode_call_input(req)
        if cwd is not None and not isinstance(cwd, HostPath):
            raise TypeError(f"cwd must be HostPath or None, got {type(cwd).__name__}")
        if env is not None and not isinstance(env, Mapping):
            raise TypeError(f"env must be Mapping[str, str] or None, got {type(env).__name__}")
        clean_env: dict[str, str] = (
            {
                require_pure_str(k, "env key", non_empty=True): require_pure_str(v, "env value")
                for k, v in env.items()
            }
            if env is not None
            else {}
        )
        if isinstance(approval_scope, (str, bytes, bytearray, memoryview)) or not isinstance(
            approval_scope, (set, frozenset, Sequence)
        ):
            raise TypeError("approval_scope must be a frozenset of TaskId")
        policy = (
            ClientRoutingPolicy.FORCE_COLD
            if require_pure_bool(force_cold, "force_cold")
            else ClientRoutingPolicy.AUTO_NO_SPAWN
        )
        scope = frozenset(
            item if isinstance(item, TaskId) else TaskId(require_pure_str(item, "approval_scope item", non_empty=True))
            for item in approval_scope
        )
        progress_cb: Optional[Callable[[JsonObject], None]] = None
        if on_progress is not None:
            if not callable(on_progress):
                raise TypeError("on_progress must be callable or None")

            def _forward_progress(payload: JsonObject) -> None:
                filtered: dict[str, JsonValue] = {
                    k: v for k, v in payload.items() if k in _PROGRESS_EVENT_KEYS
                }
                decoded = DataclassCodec.decode(ProgressEvent, filtered)
                if isinstance(decoded, ProgressEvent):
                    on_progress(decoded)

            progress_cb = _forward_progress
        raw_env_pm: Optional[str] = None
        for ek, ev in clean_env.items():
            if ek.upper() == "YSCB_PROFILE_MEM":
                raw_env_pm = ev
        eff_profile_mem = (
            raw_env_pm.strip().lower() in _TRUTHY_SDK_ENV_VALUES
            if raw_env_pm is not None
            else is_public_env_truthy("YSCB_PROFILE_MEM")
        )
        request = InvokeRequest(
            task_id=tid,
            raw_input=encoded_input,
            workspace_root=self._workspace_root,
            caller_cwd=cwd or self._workspace_root,
            caller_env=clean_env,
            caller_surface=CallerSurface.SDK,
            routing_policy=policy,
            approval_scope=scope,
            propagation=CallPropagationContext(call_tree_id=call_tree_id, profile_mem=eff_profile_mem),
            profile_mem=eff_profile_mem,
        )
        self._sync_local_state_from_disk(allow_module_unload=(self._current_in_flight_count() <= 1))
        active_disp = self._dispatcher
        active_syncs = self._post_call_syncs
        late_core_ready = (
            not self._core_session_bound
            and not self._has_user_core_module
            and _SdkBootstrapRegistry.resolve_core_session_factory() is not None
        )
        late_child_ready = (
            not self._child_factory_bound
            and _SdkBootstrapRegistry.resolve_child_dispatcher_factory() is not None
        )
        if late_core_ready or late_child_ready:
            with self._disk_sync_lock:
                still_needs_late = (
                    (not self._core_session_bound and not self._has_user_core_module)
                    or not self._child_factory_bound
                )
                if still_needs_late:
                    if self._late_core_bundle is None:
                        self._late_core_bundle = self._create_dispatcher_bundle(self._lazy_ws_ctx.host_dir)
                    active_disp = self._late_core_bundle.dispatcher
                    active_syncs = self._late_core_bundle.post_syncs
                else:
                    active_disp = self._dispatcher
                    active_syncs = self._post_call_syncs
        try:
            outcome = cast(
                TaskOutcome[TOut] | TaskOutcome[JsonValue],
                active_disp.invoke(
                    request,
                    output_type=eff_output_type,
                    cancel_token=cancel_token,
                    on_progress=progress_cb,
                ),
            )
        finally:
            for sync_fn in active_syncs:
                try:
                    sync_fn()
                except (OSError, YscbError, RuntimeError):
                    pass
        matched_route = (
            next((s for s in active_disp.list_route_specs() if s.task_id == tid), None)
            if (outcome.ok and tid.module_id == CORE_MODULE_ID)
            else None
        )
        explicit_mods = bool(matched_route is not None and matched_route.mutation_scope != SelfMutationScope.NONE)
        explicit_cfg = bool(outcome.ok and tid.value in _COLD_CORE_CONFIG_SPACE_TASKS)
        self._sync_local_state_from_disk(
            force_mods=explicit_mods,
            force_cfg=explicit_cfg,
            allow_module_unload=True,
        )
        return outcome

    def _current_in_flight_count(self) -> int:
        """入()->鎖讀在途數->回int"""
        with self._lifecycle_cond:
            return self._in_flight_calls

    def _sync_local_state_from_disk(
        self,
        *,
        force_mods: bool = False,
        force_cfg: bool = False,
        allow_module_unload: bool = True,
    ) -> None:
        """入flags->鎖依指紋重載重綁->無"""
        with self._disk_sync_lock:
            if force_mods:
                self._last_mods_token = ""
            if force_cfg:
                self._last_cfg_token = ""
            cur_host = self._lazy_ws_ctx.host_dir
            cur_mods, cur_cfg = compute_sdk_disk_tokens(self._workspace_root, cur_host)
            host_changed = cur_host != self._bound_host_dir
            can_unload = allow_module_unload and (self._current_in_flight_count() <= 1)
            late_factory_ready = (
                (
                    not self._has_user_core_module
                    and not self._core_session_bound
                    and _SdkBootstrapRegistry.resolve_core_session_factory() is not None
                )
                or (
                    not self._child_factory_bound
                    and _SdkBootstrapRegistry.resolve_child_dispatcher_factory() is not None
                )
            )
            mods_dirty = host_changed or late_factory_ready or (cur_mods != self._last_mods_token)
            cfg_dirty = host_changed or (cur_cfg != self._last_cfg_token)
            if not mods_dirty and not cfg_dirty:
                return
            if host_changed and can_unload:
                self._lazy_ws_ctx.reload()
                self._rebind_dispatcher_host_locked(cur_host)
                refreshed_mods, refreshed_cfg = compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_mods_token = refreshed_mods
                self._last_cfg_token = refreshed_cfg
                return
            if mods_dirty and can_unload:
                self._lazy_ws_ctx.reload()
                latest_host = self._lazy_ws_ctx.host_dir
                core_stub_stale = late_factory_ready or (
                    not self._has_user_core_module
                    and not self._core_session_bound
                    and load_disk_core_route_specs(self._workspace_root) != self._bound_core_stub_routes
                )
                if latest_host != self._bound_host_dir or core_stub_stale:
                    self._rebind_dispatcher_host_locked(latest_host)
                else:
                    _ = self._dispatcher.reload_config_and_contributes(emit_event=False)
                    self._dispatcher.reload_affected_modules(frozenset())
                refreshed_mods, refreshed_cfg = compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_mods_token = refreshed_mods
                self._last_cfg_token = refreshed_cfg
            elif mods_dirty or cfg_dirty:
                self._lazy_ws_ctx.reload()
                _ = self._dispatcher.reload_config_and_contributes(emit_event=False)
                _, refreshed_cfg = compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_cfg_token = refreshed_cfg

    def close(self) -> None:
        """入()->拒重入等歸零LIFO關->無|拋錯"""
        ident = threading.get_ident()
        active_ct = resolve_active_call_tree_id()
        with self._lifecycle_cond:
            if ident in self._active_call_threads or (
                active_ct is not None and active_ct in self._active_call_trees
            ):
                raise YscbError(
                    ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                    "Cannot close YscbClient reentrantly from an active call on the same thread.",
                )
            if self._closed:
                return
            if self._closing:
                while not self._closed:
                    self._lifecycle_cond.wait()
                return
            self._closing = True
            # Why: 拒重入等歸零防死鎖
            while self._in_flight_calls > 0:
                self._lifecycle_cond.wait()
            owned_closers = list(self._owned_closers)
            self._owned_closers.clear()
        errors: list[str] = []
        try:
            try:
                errs = self._dispatcher.shutdown()
                errors.extend(err.message for err in errs)
            except Exception as exc:
                errors.append(str(exc))
            extra_bundles: list[_DispatcherBundle] = []
            if self._late_core_bundle is not None:
                extra_bundles.append(self._late_core_bundle)
                self._late_core_bundle = None
            for eb in extra_bundles:
                try:
                    eb_errs = eb.dispatcher.shutdown()
                    errors.extend(err.message for err in eb_errs)
                except Exception as exc:
                    errors.append(str(exc))
                for ec in reversed(eb.closers):
                    try:
                        ec()
                    except Exception as exc:
                        errors.append(str(exc))
            for closer in reversed(owned_closers):
                try:
                    closer()
                except Exception as exc:
                    errors.append(str(exc))
            if self._rpc_session is not None:
                try:
                    self._rpc_session.close()
                except Exception as exc:
                    errors.append(str(exc))
        finally:
            with self._lifecycle_cond:
                self._closed = True
                self._lifecycle_cond.notify_all()
        if errors:
            raise YscbError(ErrorCode.TEARDOWN_ERROR, f"YscbClient close failed: {'; '.join(errors)}")

    def __enter__(self) -> YscbClient:
        """入()->進with->回YscbClient"""
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """入exc->調close->無"""
        _ = (exc_type, exc_val, exc_tb)
        self.close()
