"""職責：CLI 熱路徑直連 Daemon RPC 之輕量會期包裝器，延遲載入 bootstrap 與重型內核。
信任：熱 RPC 輸入經深層 wire 校驗，CALL_ACCEPTED 後斷線嚴格 fail-closed 不自動重跑。
並發與I/O：以 RLock 保護延遲委派會期單例與方言快取，熱路徑僅做端點檢查與單次 RPC。
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import os
import threading
from typing import Callable, Mapping, Optional, Protocol, TypeVar, overload

from core.execution.rpc import (
    DAEMON_ENDPOINT_FILENAME,
    DAEMON_SUBDIR,
    DaemonConnectionConfig,
    call_ephemeral_daemon_rpc,
)
from core.execution.runtime import (
    CORE_MODULE_ID,
    CallPropagationContext,
    ClientRoutingPolicy,
    DEFAULT_CACHE_DIRNAME,
    DaemonRpcInvokeEnvelope,
    DaemonRpcInvokeReply,
    DispatchMode,
    InvokeRequest,
    SelfMutationScope,
    TaskOutcome,
    resolve_active_call_tree_id,
    resolve_active_caller_module,
    sanitize_caller_env,
)
from core.filesystem.fs import resolve_contained_subpath
import core.foundation as _fnd
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    HostPath,
    JsonObject,
    JsonValue,
    MAX_USER_JSON_DEPTH,
    TaskId,
    YscbError,
    require_pure_bool,
    safe_exception_summary,
    validate_wire_json_object,
)
import core.metadata.config as _cfg
from core.surface.cli.index import IndexedTaskEntry, WorkspaceTasksIndexCache

_TCliDispOut = TypeVar("_TCliDispOut")


class CliDispatcherPort(Protocol):
    """CLI會話對外暴露之極簡派發Protocol契約；同時相容RuntimeDispatcher與延遲建核代理。"""

    @property
    def active_turn_count(self) -> int:
        """入self -> 查詢當前活躍調度輪次數 -> 回int。"""
        ...

    def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入self -> 排空並回傳關閉期診斷錯誤清單 -> 回tuple[ErrorDetail, ...]。"""
        ...

    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: type[_TCliDispOut],
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut]: ...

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
        output_type: Optional[type[_TCliDispOut]] = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut] | TaskOutcome[JsonValue]:
        """入InvokeRequest與選配output_type/cancel_token/on_progress -> 執行任務派發 -> 回TaskOutcome。"""
        ...


def invoke_ephemeral_daemon_rpc_for_entry(
    *,
    cache_dir: HostPath,
    ws_root: HostPath,
    request: InvokeRequest,
    prop: CallPropagationContext,
    matched_entry: IndexedTaskEntry,
    eff_tok: CancellationToken,
    on_progress: Optional[Callable[[JsonObject], None]] = None,
) -> Optional[TaskOutcome[JsonValue]]:
    """入已驗證任務條目與暫態連線資訊 -> 以單次 Daemon RPC 派發並解碼回覆 -> 回 TaskOutcome 或 None(回退冷路徑)。"""
    fallback_task = str(request.task_id)
    if (
        matched_entry.dispatch_mode == DispatchMode.COLD_ONLY
        or matched_entry.mutation_scope != SelfMutationScope.NONE
        or matched_entry.interactive_tty
    ):
        return None
    req_tmo = matched_entry.timeout_ms
    rpc_tmo = None if req_tmo is None else req_tmo + 250
    eff_tree_id = resolve_active_call_tree_id() or prop.call_tree_id or os.urandom(16).hex()
    eff_prop = replace(prop, call_tree_id=eff_tree_id, profile_mem=request.profile_mem)
    rpc_scope = (
        request.active_profiler.scope_relative("DaemonRPC")
        if request.active_profiler is not None
        else nullcontext()
    )
    with rpc_scope:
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
            trusted_payload=True,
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
                    remediation="Check daemon health with 'python yscb.py daemon status', verify whether the operation already completed, or retry with '--cold'.",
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
                    remediation="Check daemon health with 'python yscb.py daemon status' or retry with '--cold'.",
                    source_task=fallback_task,
                ),
                executed_hot=True,
            )
        raw_res_payload = raw_out.result_payload
        raw_prof_tree: Optional[JsonValue] = None
        if "profiler_tree" in raw_res_payload:
            raw_prof_tree = raw_res_payload["profiler_tree"]
            decode_payload: JsonObject = {k: v for k, v in raw_res_payload.items() if k != "profiler_tree"}
        else:
            decode_payload = raw_res_payload
        try:
            reply = DataclassCodec.decode_envelope(DaemonRpcInvokeReply, decode_payload)
        except YscbError as exc:
            return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(fallback_task), executed_hot=True)
        if request.active_profiler is not None and raw_prof_tree is not None:
            decoded_prof = _fnd.decode_profiler_snapshot(raw_prof_tree)
            if decoded_prof is not None:
                request.active_profiler.merge_subtree(decoded_prof)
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


class CliKernelSession(Protocol):
    """CLI入口對組裝根內核會話之結構化Protocol契約；隔離cli套件對bootstrap與daemon之直接依賴。"""

    @property
    def dispatcher(self) -> CliDispatcherPort:
        """入self -> 取得綁定當前工作區之派發埠實例 -> 回CliDispatcherPort。"""
        ...

    @property
    def config_store(self) -> Optional[_cfg.ConfigStore]:
        """入self -> 取得會話關聯之ConfigStore（若可用） -> 回ConfigStore或None。"""
        ...

    def apply_caller_dialect(self, dialect: Optional[str], raw_env_locale: Optional[str] = None) -> None:
        """入選配dialect與raw_env_locale -> 將偵測所得宿主方言與環境語系同步至內核會話 -> 回None。"""
        ...

    def resolve_task_output_type(self, task_id: TaskId) -> Optional[object]:
        """入TaskId -> 查詢目標任務宣告之強型別輸出DTO類別 -> 回型別物件或None。"""
        ...

    def resolve_task_presentation(
        self,
        task_entry: IndexedTaskEntry,
        raw_value: JsonValue,
        *,
        render_human: bool,
    ) -> tuple[Optional[str], Optional[int]]:
        """入IndexedTaskEntry、原始JSON結果與render_human -> 解碼任務輸出並計算人類可讀文本與退出碼 -> 回(文本或None, 退出碼或None)。"""
        ...

    def has_deferred_daemon(self) -> bool:
        """入self -> 查詢會話是否排定於CLI會話釋放前轉入前景阻塞Daemon模式 -> 回bool。"""
        ...

    def run_deferred_daemon(self, *, on_ready: Optional[Callable[[], None]] = None) -> tuple[bool, int]:
        """入選配on_ready回呼 -> 執行排定之前景阻塞Daemon迴圈並回傳執行狀態與退出碼 -> 回(bool, int)。"""
        ...

    def consume_post_close_exit_code(self) -> Optional[int]:
        """入self -> 取出並清除會話關閉後需覆寫之最終進程退出碼 -> 回int或None。"""
        ...

    def close(self) -> None:
        """入self -> 冪等關閉CLI內核會話並釋放底層連接與資源 -> 回None。"""
        ...


CliKernelFactoryFn = Callable[[HostPath, HostPath, bool], CliKernelSession]


def _is_daemon_enabled_in_config(
    cfg_store: Optional[_cfg.ConfigStore],
    *,
    core_config_doc: Optional[Mapping[str, JsonValue]] = None,
) -> bool:
    """入ConfigStore或預載core組態 -> 讀取core.daemon.enabled布林旗標，損毀或缺失預設True -> 回bool。"""
    raw_daemon: JsonValue = None
    if core_config_doc is not None:
        raw_daemon = core_config_doc.get("daemon")
    elif cfg_store is not None:
        try:
            raw_daemon = cfg_store.get_module_value(CORE_MODULE_ID, "daemon", default=None)
        except (OSError, ValueError, YscbError):
            return True
    if isinstance(raw_daemon, Mapping):
        try:
            return DataclassCodec.decode(DaemonConnectionConfig, raw_daemon).enabled
        except (ValueError, TypeError, KeyError, YscbError):
            raw_en = raw_daemon.get("enabled")
            return raw_en if type(raw_en) is bool else True
    if core_config_doc is not None:
        raw_en = core_config_doc.get("daemon.enabled")
        return raw_en if type(raw_en) is bool else True
    if cfg_store is None:
        return True
    try:
        raw_en = cfg_store.get_module_value(CORE_MODULE_ID, "daemon.enabled", default=None)
    except (OSError, ValueError, YscbError):
        return True
    return raw_en if type(raw_en) is bool else True


class _FastHotCliDispatcherProxy:
    """CLI輕量熱RPC派發代理，僅於未命中熱Daemon時才觸發委派會期載入。"""

    def __init__(self, session: FastHotCliSession) -> None:
        """入FastHotCliSession -> 綁定父會期 -> 回None。"""
        self._session = session

    @property
    def active_turn_count(self) -> int:
        """入self -> 免載入委派會期讀取活躍輪次數 -> 回int。"""
        delegate = self._session.peek_delegate()
        return delegate.dispatcher.active_turn_count if delegate is not None else 0

    def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入self -> 免載入委派會期排空關閉診斷 -> 回tuple[ErrorDetail, ...]。"""
        delegate = self._session.peek_delegate()
        return delegate.dispatcher.drain_teardown_diagnostics() if delegate is not None else ()

    @overload
    def invoke(
        self,
        request: InvokeRequest,
        *,
        output_type: type[_TCliDispOut],
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut]: ...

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
        output_type: Optional[type[_TCliDispOut]] = None,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> TaskOutcome[_TCliDispOut] | TaskOutcome[JsonValue]:
        """入InvokeRequest -> 先試直連熱Daemon RPC，否則回退bootstrap內核會期 -> 回TaskOutcome。"""
        if cancel_token is not None and cancel_token.is_cancelled:
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.TASK_CANCELLED,
                    cancel_token.reason or "Task cancelled.",
                    source_task=str(request.task_id),
                ),
            )
        if output_type is None:
            fast_out = self._session.try_fast_hot_invoke(
                request,
                cancel_token=cancel_token,
                on_progress=on_progress,
            )
            if fast_out is not None:
                return fast_out
        delegate = self._session.ensure_delegate()
        return delegate.dispatcher.invoke(
            request,
            output_type=output_type,
            cancel_token=cancel_token,
            on_progress=on_progress,
        )


class FastHotCliSession:
    """不匯入bootstrap即可完成熱Daemon RPC之輕量CLI會期；冷啟動或複雜任務自動回退委派工廠。"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        force_cold: bool,
        fallback_factory: CliKernelFactoryFn,
    ) -> None:
        """入雙根路徑、force_cold與回退工廠 -> 初始化輕量熱RPC會期狀態 -> 回None。"""
        if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
            raise TypeError("host_dir and yscb_root must be HostPath instances")
        require_pure_bool(force_cold, "force_cold")
        self._host_dir = host_dir
        self._yscb_root = yscb_root
        self._force_cold = force_cold
        self._fallback_factory = fallback_factory
        self._cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        self._lock = threading.RLock()
        self._delegate: Optional[CliKernelSession] = None
        self._config_store_cache: Optional[_cfg.ConfigStore] = None
        self._resolved_task_entry: Optional[IndexedTaskEntry] = None
        self._core_config_doc: Optional[Mapping[str, JsonValue]] = None
        self._dialect: Optional[str] = None
        self._raw_env_locale: Optional[str] = None
        self._dialect_applied = False
        self._closed = False
        self._proxy_dispatcher = _FastHotCliDispatcherProxy(self)

    def bind_resolved_task_entry(
        self,
        task_entry: IndexedTaskEntry,
        *,
        core_config_doc: Optional[Mapping[str, JsonValue]] = None,
    ) -> None:
        """入已解析IndexedTaskEntry與可選預載core組態 -> 綁定快取供熱RPC免重讀磁碟索引與組態 -> 回None。"""
        with self._lock:
            self._resolved_task_entry = task_entry
            if core_config_doc is not None:
                self._core_config_doc = core_config_doc

    def peek_delegate(self) -> Optional[CliKernelSession]:
        """入self -> 持鎖窺視已物化委派會期 -> 回CliKernelSession或None。"""
        with self._lock:
            return self._delegate

    def ensure_delegate(self) -> CliKernelSession:
        """入self -> 持鎖驗未關並按需呼叫回退工廠建立完整內核會期 -> 回CliKernelSession。"""
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "CLI kernel session is closed.")
            if self._delegate is not None:
                return self._delegate
            built = self._fallback_factory(self._host_dir, self._yscb_root, self._force_cold)
            if self._dialect_applied:
                try:
                    built.apply_caller_dialect(self._dialect, self._raw_env_locale)
                except TypeError:
                    built.apply_caller_dialect(self._dialect)
            self._delegate = built
            return built

    @property
    def dispatcher(self) -> CliDispatcherPort:
        """入self -> 已建委派回真實派發埠，否則回熱RPC代理 -> 回CliDispatcherPort。"""
        with self._lock:
            if self._delegate is not None:
                return self._delegate.dispatcher
            return self._proxy_dispatcher

    @property
    def config_store(self) -> Optional[_cfg.ConfigStore]:
        """入self -> 持鎖回傳委派會期或本地惰性快取之ConfigStore -> 回ConfigStore或None。"""
        with self._lock:
            if self._delegate is not None:
                return self._delegate.config_store
            if self._config_store_cache is None:
                self._config_store_cache = _cfg.ConfigStore(host_dir=self._host_dir, yscb_root=self._yscb_root)
            return self._config_store_cache

    def _lookup_task_entry(self, ws_root: HostPath, task_id: TaskId) -> Optional[IndexedTaskEntry]:
        """入ws_root與TaskId -> 優先命中已綁定條目，否則讀磁碟索引快取查找 -> 回IndexedTaskEntry或None。"""
        with self._lock:
            bound = self._resolved_task_entry
        if bound is not None and bound.task_id == task_id:
            return bound
        try:
            all_indices = WorkspaceTasksIndexCache(
                ws_root,
                builtin_indices=(),
                host_dir=self._host_dir,
            ).load_all(force_rebuild=False)
        except (OSError, ValueError, YscbError):
            return None
        for mod_idx in all_indices:
            if mod_idx.module_id == task_id.module_id:
                for cand_t in mod_idx.tasks:
                    if cand_t.task_id == task_id:
                        return cand_t
                break
        return None

    def try_fast_hot_invoke(
        self,
        request: InvokeRequest,
        *,
        cancel_token: Optional[CancellationToken] = None,
        on_progress: Optional[Callable[[JsonObject], None]] = None,
    ) -> Optional[TaskOutcome[JsonValue]]:
        """入InvokeRequest -> 條件滿足時不載入bootstrap直連熱Daemon RPC，受理後斷線嚴格fail-closed -> 回TaskOutcome或None。"""
        prop = request.propagation
        with self._lock:
            if self._closed or self._force_cold or self._delegate is not None:
                return None
            cache_dir = self._cache_dir
            ws_root = self._yscb_root
        if (
            request.workspace_root != ws_root
            or request.task_id == TaskId("core.daemon.start")
            or request.routing_policy == ClientRoutingPolicy.FORCE_COLD
            or not request.external_flight_owner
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
        with self._lock:
            preloaded_core_doc = self._core_config_doc
        if preloaded_core_doc is not None:
            if not _is_daemon_enabled_in_config(None, core_config_doc=preloaded_core_doc):
                return None
        else:
            has_core_cfg = (
                (ws_root.path / "config" / "core" / "config.project.json").is_file()
                or (ws_root.path / "config.local" / "core" / "config.local.json").is_file()
            )
            if has_core_cfg:
                cfg_st = self.config_store
                if cfg_st is not None and not _is_daemon_enabled_in_config(cfg_st):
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
        matched_entry = self._lookup_task_entry(ws_root, request.task_id)
        if matched_entry is None:
            return None
        return invoke_ephemeral_daemon_rpc_for_entry(
            cache_dir=cache_dir,
            ws_root=ws_root,
            request=request,
            prop=prop,
            matched_entry=matched_entry,
            eff_tok=eff_tok,
            on_progress=on_progress,
        )

    def apply_caller_dialect(self, dialect: Optional[str], raw_env_locale: Optional[str] = None) -> None:
        """入選配dialect與raw_env_locale -> 持鎖記錄方言與語系，若委派會期已存在則同步轉發 -> 回None。"""
        with self._lock:
            self._dialect = dialect.strip() if isinstance(dialect, str) and dialect.strip() else None
            self._raw_env_locale = raw_env_locale.strip() if isinstance(raw_env_locale, str) else None
            self._dialect_applied = True
            delegate = self._delegate
        if delegate is not None:
            try:
                delegate.apply_caller_dialect(dialect, raw_env_locale)
            except TypeError:
                delegate.apply_caller_dialect(dialect)

    def resolve_task_output_type(self, task_id: TaskId) -> Optional[object]:
        """入TaskId -> 已建委派轉發查詢，否則按需物化委派查詢 -> 回型別物件或None。"""
        with self._lock:
            delegate = self._delegate
        if delegate is not None:
            return delegate.resolve_task_output_type(task_id)
        return self.ensure_delegate().resolve_task_output_type(task_id)

    def resolve_task_presentation(
        self,
        task_entry: IndexedTaskEntry,
        raw_value: JsonValue,
        *,
        render_human: bool,
    ) -> tuple[Optional[str], Optional[int]]:
        """入IndexedTaskEntry、原始JSON值與render_human -> 無自訂渲染或退出碼時免載入bootstrap，否則委派 -> 回(文字或None, 退出碼或None)。"""
        with self._lock:
            delegate = self._delegate
        if delegate is not None:
            return delegate.resolve_task_presentation(task_entry, raw_value, render_human=render_human)
        needs_custom = (render_human and task_entry.custom_render) or task_entry.custom_exit_code
        if not needs_custom and task_entry.task_id.module_id != CORE_MODULE_ID:
            return (None, None)
        return self.ensure_delegate().resolve_task_presentation(
            task_entry,
            raw_value,
            render_human=render_human,
        )

    def has_deferred_daemon(self) -> bool:
        """入self -> 未建委派會期時必無延遲前景Daemon，否則轉發委派查詢 -> 回bool。"""
        with self._lock:
            delegate = self._delegate
        if delegate is None:
            return False
        return delegate.has_deferred_daemon()

    def run_deferred_daemon(self, *, on_ready: Optional[Callable[[], None]] = None) -> tuple[bool, int]:
        """入選配on_ready回呼 -> 轉發已建委派執行前景Daemon，未建則回(False, 0) -> 回(bool, int)。"""
        with self._lock:
            delegate = self._delegate
        if delegate is None:
            return (False, 0)
        return delegate.run_deferred_daemon(on_ready=on_ready)

    def consume_post_close_exit_code(self) -> Optional[int]:
        """入self -> 轉發已建委派消費關閉後覆寫退出碼，未建則回None -> 回int或None。"""
        with self._lock:
            delegate = self._delegate
        if delegate is None:
            return None
        return delegate.consume_post_close_exit_code()

    def close(self) -> None:
        """入self -> 持鎖標記關閉並冪等關閉已物化之委派會期 -> 回None。"""
        with self._lock:
            self._closed = True
            delegate = self._delegate
        if delegate is not None:
            delegate.close()


def wrap_fast_hot_cli_factory(fallback_factory: CliKernelFactoryFn) -> CliKernelFactoryFn:
    """入fallback_factory -> 包裝為熱RPC免載入bootstrap之輕量CLI會期工廠 -> 回CliKernelFactoryFn。"""
    def _open_fast_session(
        host_dir: HostPath,
        yscb_root: HostPath,
        force_cold: bool,
    ) -> CliKernelSession:
        return FastHotCliSession(
            host_dir=host_dir,
            yscb_root=yscb_root,
            force_cold=force_cold,
            fallback_factory=fallback_factory,
        )

    return _open_fast_session
