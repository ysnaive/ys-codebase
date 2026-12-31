"""職責邊界:CLI主入口管線編排(零匯入路由->4x3安全閘門->內核派發->雙軌輸出與飛行日誌);安全組態、渲染與提示委派同層子模組。
信任等級:命令列argv、環境變數與標準流皆視為不可信外部輸入,經HostPath邊界驗證與組態損毀防降級保護。
並發與I/O:單次CLI調用主執行緒串行協調內核會話,SIGINT交由取消權杖優雅中斷。
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import os
import signal
import sys
import threading
import time
from typing import Callable, ClassVar, Final, Mapping, Optional, Sequence

from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    InvokeRequest,
    SecurityTier,
    TaskOutcome,
    format_output,
    sanitize_caller_env,
)
from core.filesystem.fs import resolve_contained_subpath
import core.foundation as _fnd
from core.foundation import (
    CancellationToken,
    ErrorCode,
    ErrorDetail,
    HostPath,
    IS_WINDOWS,
    JsonValue,
    LogLevel,
    YscbError,
    guard_standard_streams,
    require_pure_bool,
    require_pure_int,
    safe_exception_summary,
)
import core.metadata.config as _cfg
from core.surface.cli.approval import ApprovalTokenStore, SecurityGateResult, evaluate_security_gate
from core.surface.cli.caller_mode import (
    CallerEnvironment,
    CallerMode,
    CliInputStream,
    CliOutputStream,
    detect_caller_environment,
)
from core.surface.cli.fast_session import (
    CliKernelFactoryFn,
    CliKernelSession,
    FastHotCliSession,
    wrap_fast_hot_cli_factory,
)
from core.surface.cli.help_renderer import HelpRenderer
from core.surface.cli.index import (
    IndexedTaskEntry,
    ModuleTasksIndex,
    WorkspaceTasksIndexCache,
)
from core.surface.cli.notices import (
    enrich_unknown_command_remediation,
    maybe_emit_module_drift_notice as _maybe_emit_module_drift_notice,
    maybe_emit_update_notice,
)
from core.surface.cli.parser import (
    CliRouteKind,
    CliRouteResolution,
    GlobalCliFlags,
    build_cli_command_tree,
    cli_redaction_flag_spec,
    extract_contextual_global_flags,
    format_canonical_cli_command,
    resolve_cli_invocation_with_tree,
)
from core.surface.cli.progress import CliProgressRenderer, stream_is_tty
from core.surface.cli.render import (
    collect_dispatched_tasks_from_tree,
    emit_pre_dispatch_error,
    fallback_decode_output,
    load_cli_flight_log_config,
    map_error_exit_code,
    now_utc_and_epoch_ms,
    open_cli_flight_router,
    read_live_daemon_boot_id,
    redacted_error_detail_dict,
    render_human_outcome as _render_human_outcome,
    safe_write_cli_stream,
    scrub_log_text,
    write_json_outcome,
)
from core.surface.cli.security_policy import (
    TRUTHY_ENV_VALUES,
    CliSecurityPolicySnapshot,
    CoreDocLocaleView,
    load_cli_security_policy as _load_cli_security_policy,
    lookup_env_case_insensitive,
    resolve_effective_gated_allow_patterns,
)

CORE_BOOTSTRAP_PROTOCOL_VERSION: Final[int] = 2
_DRIFT_NOTICE_SUPPRESSED_TASKS: Final[frozenset[str]] = frozenset(
    {"core.restore", "core.reload", "core.rollback", "core.status", "core.doctor"}
)
_CLI_CANCEL_SIGNALS: Final[tuple[int, ...]] = (
    (int(signal.SIGINT), int(signal.SIGTERM), int(signal.SIGBREAK))
    if IS_WINDOWS
    else (int(signal.SIGINT), int(signal.SIGTERM))
)


class _CliKernelRegistry:
    """保存組裝根注入之CLI內核會話工廠與內建任務索引回呼之執行緒安全註冊表；以類別級_LOCK保護。"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _FACTORY: ClassVar[Optional[CliKernelFactoryFn]] = None
    _BUILTIN_INDICES_FN: ClassVar[Optional[Callable[[], Sequence[ModuleTasksIndex]]]] = None

    @classmethod
    def register(
        cls,
        factory: Optional[CliKernelFactoryFn],
        *,
        builtin_indices_fn: Optional[Callable[[], Sequence[ModuleTasksIndex]]] = None,
    ) -> None:
        """入選配factory與builtin_indices_fn -> 持_LOCK更新或清除全域CLI內核工廠與內建索引提供者 -> 回None。"""
        with cls._LOCK:
            cls._FACTORY = factory
            if builtin_indices_fn is not None or factory is None:
                cls._BUILTIN_INDICES_FN = builtin_indices_fn

    @classmethod
    def get_factory(cls) -> Optional[CliKernelFactoryFn]:
        """入cls -> 持_LOCK讀取目前已註冊之CLI內核會話工廠函式 -> 回CliKernelFactoryFn或None。"""
        with cls._LOCK:
            return cls._FACTORY

    @classmethod
    def get_builtin_indices(cls) -> tuple[ModuleTasksIndex, ...]:
        """入cls -> 持_LOCK呼叫內建索引回呼並凍結為元組，未註冊時回空元組 -> 回ModuleTasksIndex元組。"""
        with cls._LOCK:
            fn = cls._BUILTIN_INDICES_FN
        if fn is None:
            return ()
        return tuple(fn())


def register_cli_kernel_factory(
    factory: Optional[CliKernelFactoryFn],
    *,
    builtin_indices_fn: Optional[Callable[[], Sequence[ModuleTasksIndex]]] = None,
) -> None:
    """入選配factory與builtin_indices_fn -> 寫入_CliKernelRegistry供啟動器接線 -> 回None。"""
    _CliKernelRegistry.register(factory, builtin_indices_fn=builtin_indices_fn)


@dataclass(frozen=True, slots=True)
class _CliInvocationEnv:
    """單次CLI執行之標準化路徑、串流、環境與呼叫者上下文"""

    host_dir: HostPath
    yscb_root: HostPath
    caller_cwd: HostPath
    env_map: Mapping[str, str]
    argv_tup: tuple[str, ...]
    stdin_stream: CliInputStream
    stdout_stream: CliOutputStream
    stderr_stream: CliOutputStream
    cli_entry_ns: int
    sec_policy: CliSecurityPolicySnapshot
    caller_env: CallerEnvironment


@dataclass(slots=True)
class _CliRunState:
    """單次CLI主流程跨階段共用的執行期狀態(用於例外與收尾路徑精確回報)"""

    json_mode_requested: bool = False
    shared_cfg_store: Optional[_cfg.ConfigStore] = None
    session: Optional[CliKernelSession] = None
    session_closed: bool = False
    emitted_ready: bool = False
    post_close_rc: Optional[int] = None


@dataclass(frozen=True, slots=True)
class _ResolvedRouteResult:
    """CLI路由解析產物"""

    flags: GlobalCliFlags
    route: CliRouteResolution


def _resolve_cli_route(
    cli_env: _CliInvocationEnv,
    builtin_indices: Optional[Sequence[ModuleTasksIndex]],
    state: _CliRunState,
) -> _ResolvedRouteResult:
    """入CLI環境、內建索引與狀態->快路徑或全量載入索引、萃取全域旗標並解析路由->回_ResolvedRouteResult|拋YscbError"""
    argv_tup = cli_env.argv_tup
    dd_stop = argv_tup.index("--") if "--" in argv_tup else len(argv_tup)
    state.json_mode_requested = "--json" in argv_tup[:dd_stop]
    fast_resolved = False
    if builtin_indices is None:
        idx_cache = WorkspaceTasksIndexCache(cli_env.yscb_root, builtin_indices=(), host_dir=cli_env.host_dir)
        fast_indices = idx_cache.load_for_argv(argv_tup)
        if fast_indices is not None:
            try:
                fast_tree = build_cli_command_tree(fast_indices)
                fast_flags = extract_contextual_global_flags(argv_tup, fast_indices, prebuilt_root=fast_tree)
                fast_route = resolve_cli_invocation_with_tree(fast_flags, fast_tree)
                if fast_route.kind == CliRouteKind.TASK and fast_route.task_entry is not None:
                    flags = fast_flags
                    route = fast_route
                    fast_resolved = True
            except YscbError:
                fast_resolved = False
    if not fast_resolved:
        if builtin_indices is not None:
            indices = WorkspaceTasksIndexCache(
                cli_env.yscb_root,
                builtin_indices=tuple(builtin_indices),
                host_dir=cli_env.host_dir,
            ).load_all()
        else:
            indices = WorkspaceTasksIndexCache(cli_env.yscb_root, builtin_indices=(), host_dir=cli_env.host_dir).load_all()
            if not any(m.module_id == CORE_MODULE_ID for m in indices):
                fallback_builtins = _CliKernelRegistry.get_builtin_indices()
                if fallback_builtins:
                    indices = WorkspaceTasksIndexCache(
                        cli_env.yscb_root,
                        builtin_indices=fallback_builtins,
                        host_dir=cli_env.host_dir,
                    ).load_all()
        cmd_tree = build_cli_command_tree(indices)
        flags = extract_contextual_global_flags(argv_tup, indices, prebuilt_root=cmd_tree)
        rem_dd = flags.remaining_args.index("--") if "--" in flags.remaining_args else len(flags.remaining_args)
        pre_dd_rem = flags.remaining_args[:rem_dd]
        state.json_mode_requested = flags.json_output or (bool(pre_dd_rem) and pre_dd_rem[-1] == "--json")
        route = resolve_cli_invocation_with_tree(flags, cmd_tree)
    state.json_mode_requested = flags.json_output
    if (route.kind == CliRouteKind.HELP or route.task_entry is None) and flags.approve_token is not None:
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            "Approval token '--approve' requires a concrete target task invocation.",
            remediation="Pass '--approve <token>' together with the exact gated command being approved.",
        )
    return _ResolvedRouteResult(flags=flags, route=route)


def _evaluate_cli_security_gate(
    cli_env: _CliInvocationEnv,
    flags: GlobalCliFlags,
    route: CliRouteResolution,
    task_entry: IndexedTaskEntry,
    eff_factory: Optional[CliKernelFactoryFn],
) -> tuple[SecurityGateResult, CliKernelFactoryFn]:
    """入CLI環境、旗標、路由與工廠->驗TTY/工廠/白名單並執行4x3安全審批閘門->回(SecurityGateResult,factory)|拋YscbError"""
    if task_entry.interactive_tty and (cli_env.caller_env.mode != CallerMode.HUMAN_TTY or flags.json_output):
        raise YscbError(
            ErrorCode.TTY_REQUIRED,
            f"Task '{task_entry.task_id}' requires an interactive human terminal without '--json'.",
            remediation=f"Run '{' '.join(route.node.canonical_path)}' directly in an interactive terminal without --json.",
            source_task=task_entry.task_id.value,
        )
    if eff_factory is None:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "No CLI kernel factory is registered; import core.surface.bootstrap or pass kernel_factory.",
            remediation="Import 'core.surface.bootstrap' before invoking core.surface.cli.main(), or pass an explicit kernel_factory.",
            source_task=task_entry.task_id.value,
        )
    cache_dir = resolve_contained_subpath(cli_env.yscb_root, DEFAULT_CACHE_DIRNAME)
    token_store = ApprovalTokenStore(cache_dir)
    bound_gate_input: dict[str, JsonValue] = dict(route.normalized_input)
    bound_gate_input["__yscb_cli_ctx__"] = {
        "caller_cwd": cli_env.caller_cwd.comparison_key,
        "force_cold": flags.force_cold,
        "host_dir": cli_env.host_dir.comparison_key,
    }
    canonical_cmd: Optional[str] = None
    eff_allow_pats: tuple[str, ...] = ()
    if task_entry.security_tier == SecurityTier.GATED:
        canon_task_path = (
            task_entry.command_path
            if task_entry.task_id.module_id == CORE_MODULE_ID
            else (task_entry.task_id.module_id.value, *task_entry.command_path)
        )
        canonical_cmd = format_canonical_cli_command(
            canon_task_path,
            task_entry,
            route.normalized_input,
        )
        eff_allow_pats = resolve_effective_gated_allow_patterns(cli_env.yscb_root, cli_env.host_dir, cli_env.sec_policy)
    gate_res = evaluate_security_gate(
        task_id=task_entry.task_id,
        security_tier=task_entry.security_tier,
        caller_mode=cli_env.caller_env.mode,
        normalized_input=bound_gate_input,
        summary=task_entry.summary,
        token_store=token_store,
        approve_token=flags.approve_token,
        allow_noninteractive_approve=cli_env.sec_policy.allow_noninteractive_approve,
        ci_approve_gated=cli_env.sec_policy.ci_approve_gated,
        stdin_stream=cli_env.stdin_stream,
        stderr_stream=cli_env.stderr_stream,
        canonical_command=canonical_cmd,
        gated_allow_patterns=eff_allow_pats,
    )
    return gate_res, eff_factory


def _open_session_and_build_request(
    cli_env: _CliInvocationEnv,
    *,
    state: _CliRunState,
    eff_factory: CliKernelFactoryFn,
    flags: GlobalCliFlags,
    route: CliRouteResolution,
    task_entry: IndexedTaskEntry,
    gate_res: SecurityGateResult,
    trace_id: str,
    eff_profile_mem: bool,
    root_profiler: _fnd.ProfilerSession,
) -> tuple[CliKernelSession, InvokeRequest]:
    """入CLI環境、狀態與閘門產物->開啟內核會話、解析語系鏈並組裝InvokeRequest->回(session,request)"""
    with root_profiler.scope("Bootstrap/OpenSession"):
        session = eff_factory(cli_env.host_dir, cli_env.yscb_root, flags.force_cold)
        state.session = session
        if isinstance(session, FastHotCliSession):
            session.bind_resolved_task_entry(task_entry, core_config_doc=cli_env.sec_policy.core_doc)
    sanitized_env = dict(sanitize_caller_env(cli_env.env_map))
    raw_user_loc = lookup_env_case_insensitive(cli_env.env_map, "YSCB_LOCALE") or sanitized_env.get("YSCB_LOCALE", "")
    session.apply_caller_dialect(cli_env.caller_env.dialect, raw_user_loc)
    if isinstance(session, FastHotCliSession) and session.peek_delegate() is None and cli_env.sec_policy.core_doc is not None:
        eff_chain = _cfg.parse_locale_chain_tokens(
            raw_user_loc if raw_user_loc else None,
            CoreDocLocaleView(cli_env.sec_policy.core_doc),
            dialect=cli_env.caller_env.dialect,
        )
    else:
        sess_cfg = session.config_store
        if sess_cfg is not None:
            cfg_for_loc = sess_cfg
        else:
            if state.shared_cfg_store is None:
                state.shared_cfg_store = _cfg.ConfigStore(host_dir=cli_env.host_dir, yscb_root=cli_env.yscb_root)
            cfg_for_loc = state.shared_cfg_store
        eff_chain = _cfg.parse_locale_chain_tokens(
            raw_user_loc if raw_user_loc else None,
            cfg_for_loc,
            dialect=cli_env.caller_env.dialect,
        )
    sanitized_env["YSCB_LOCALE"] = ",".join(eff_chain)
    req = InvokeRequest(
        task_id=task_entry.task_id,
        raw_input=route.normalized_input,
        workspace_root=cli_env.yscb_root,
        caller_cwd=cli_env.caller_cwd,
        caller_env=sanitized_env,
        caller_surface=CallerSurface.CLI,
        routing_policy=(
            ClientRoutingPolicy.FORCE_COLD if flags.force_cold else ClientRoutingPolicy.AUTO_SPAWN
        ),
        approval_scope=gate_res.approval_scope,
        allow_conditional=True,
        propagation=CallPropagationContext(
            call_tree_id=trace_id,
            profile_mem=eff_profile_mem,
        ),
        profile_mem=eff_profile_mem,
        external_flight_owner=True,
        active_profiler=root_profiler,
        include_presentation=True,
    )
    return session, req


def _invoke_session_with_guards(
    cli_env: _CliInvocationEnv,
    *,
    session: CliKernelSession,
    req: InvokeRequest,
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
    cancel_token: CancellationToken,
    install_signal_guard: bool,
) -> TaskOutcome[JsonValue]:
    """入會話與請求->掛載標準流守衛、進度渲染與訊號取消後呼叫派發器->回TaskOutcome"""
    outcome: TaskOutcome[JsonValue] = TaskOutcome(
        ok=False,
        error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Invocation aborted.", source_task=task_entry.task_id.value),
    )
    progress_renderer = CliProgressRenderer(
        cli_env.stderr_stream,
        root_task_id=task_entry.task_id.value,
        caller_mode=cli_env.caller_env.mode,
        is_tty=stream_is_tty(cli_env.stderr_stream),
        enabled=not task_entry.interactive_tty,
        persist_final_line=not flags.json_output,
    )
    with guard_standard_streams(allow_interactive_tty=task_entry.interactive_tty):
        progress_renderer.start()
        try:
            if install_signal_guard and threading.current_thread() is threading.main_thread():
                sig_guard = _fnd.SignalWakeupGuard(
                    _CLI_CANCEL_SIGNALS,
                    lambda: cancel_token.cancel(reason="Signal interrupt"),
                )
                sig_guard.install()
                try:
                    outcome = session.dispatcher.invoke(
                        req,
                        cancel_token=cancel_token,
                        on_progress=progress_renderer.on_progress,
                    )
                finally:
                    sig_guard.close()
            else:
                outcome = session.dispatcher.invoke(
                    req,
                    cancel_token=cancel_token,
                    on_progress=progress_renderer.on_progress,
                )
        finally:
            progress_renderer.close(ok=outcome.ok)
    return outcome


def _run_deferred_daemon_flow(
    cli_env: _CliInvocationEnv,
    *,
    state: _CliRunState,
    session: CliKernelSession,
    outcome: TaskOutcome[JsonValue],
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
) -> tuple[TaskOutcome[JsonValue], int]:
    """入延遲Daemon會話與結果->預渲染輸出、關會話後執行前景Daemon並回報就緒或競爭狀態->回(outcome,exit_code)"""
    if flags.json_output:
        if outcome.exit_code is not None:
            exit_code = outcome.exit_code
        else:
            _unused_txt, custom_exit = fallback_decode_output(
                session,
                task_entry,
                outcome.value,
                render_human=False,
            )
            exit_code = custom_exit if custom_exit is not None else (1 if task_entry.custom_exit_code else 0)
        pre_human_txt = ""
    elif outcome.rendered_text is not None or outcome.exit_code is not None:
        pre_human_txt = outcome.rendered_text or ""
        exit_code = outcome.exit_code if outcome.exit_code is not None else 0
    else:
        custom_txt, custom_exit = fallback_decode_output(
            session,
            task_entry,
            outcome.value,
            render_human=True,
        )
        if custom_txt is not None or custom_exit is not None:
            pre_human_txt = custom_txt or ""
            exit_code = custom_exit if custom_exit is not None else 0
        elif task_entry.void_output and outcome.value == {}:
            pre_human_txt = ""
            exit_code = 0
        else:
            pre_human_txt, exit_code = format_output(outcome.value)

    session.close()
    state.session_closed = True

    def _emit_daemon_ready() -> None:
        state.emitted_ready = True
        if flags.json_output:
            # Why: --json 模式嚴格保證 stdout 僅輸出單一 TaskOutcome JSON 物件，所有更新提示均被抑制。
            write_json_outcome(cli_env.stdout_stream, outcome)
        elif pre_human_txt:
            safe_write_cli_stream(
                cli_env.stdout_stream,
                pre_human_txt if pre_human_txt.endswith("\n") else f"{pre_human_txt}\n",
            )

    acquired_lock, daemon_rc = session.run_deferred_daemon(on_ready=_emit_daemon_ready)
    state.post_close_rc = daemon_rc
    final_outcome = outcome
    if not state.emitted_ready:
        if not acquired_lock and daemon_rc == 0:
            contended_val = outcome.value
            if isinstance(contended_val, Mapping):
                inner_data = contended_val.get("data")
                if isinstance(inner_data, Mapping):
                    patched_data = dict(inner_data)
                    patched_data["already_running"] = True
                    patched_data["started"] = False
                    patched_val = dict(contended_val)
                    patched_val["data"] = patched_data
                    patched_val["summary"] = "Daemon is already running."
                    final_outcome = TaskOutcome(
                        ok=True,
                        value=patched_val,
                        event_diagnostics=outcome.event_diagnostics,
                        teardown_diagnostics=outcome.teardown_diagnostics,
                        executed_hot=outcome.executed_hot,
                    )
            if flags.json_output:
                write_json_outcome(cli_env.stdout_stream, final_outcome)
            else:
                safe_write_cli_stream(cli_env.stdout_stream, "Daemon is already running.\n")
        else:
            fail_rc = daemon_rc if daemon_rc != 0 else 1
            state.post_close_rc = fail_rc
            exit_code = fail_rc
            boot_err = ErrorDetail(
                ErrorCode.DAEMON_UNAVAILABLE,
                f"Foreground daemon exited before ready (code={fail_rc}).",
                source_task=task_entry.task_id.value,
            )
            final_outcome = TaskOutcome(
                ok=False,
                error=boot_err,
                event_diagnostics=outcome.event_diagnostics,
                teardown_diagnostics=outcome.teardown_diagnostics,
                executed_hot=outcome.executed_hot,
            )
            if flags.json_output:
                write_json_outcome(cli_env.stdout_stream, final_outcome)
            else:
                safe_write_cli_stream(cli_env.stderr_stream, f"Error [{boot_err.code.value}]: {boot_err.message}\n")
    return final_outcome, exit_code


def _render_and_close_session(
    cli_env: _CliInvocationEnv,
    *,
    state: _CliRunState,
    session: CliKernelSession,
    outcome: TaskOutcome[JsonValue],
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
    cancel_token: CancellationToken,
    root_profiler: _fnd.ProfilerSession,
) -> tuple[TaskOutcome[JsonValue], int]:
    """入常規會話與結果->緩衝渲染JSON或人類輸出、關閉會話再寫出標準流->回(outcome,exit_code)"""
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    final_outcome = outcome
    with root_profiler.scope("Cli/RenderOutput"):
        if flags.json_output:
            if outcome.ok:
                if outcome.exit_code is not None:
                    exit_code = outcome.exit_code
                else:
                    _unused_txt, custom_exit = fallback_decode_output(
                        session,
                        task_entry,
                        outcome.value,
                        render_human=False,
                    )
                    if custom_exit is not None:
                        exit_code = custom_exit
                    elif task_entry.custom_exit_code:
                        exit_code = 1
                        final_outcome = TaskOutcome(
                            ok=False,
                            error=ErrorDetail(
                                ErrorCode.BUSINESS_FAILURE,
                                f"Task '{task_entry.task_id}' declared custom exit code but produced none.",
                                source_task=task_entry.task_id.value,
                            ),
                            event_diagnostics=outcome.event_diagnostics,
                            teardown_diagnostics=outcome.teardown_diagnostics,
                            executed_hot=outcome.executed_hot,
                        )
                    else:
                        exit_code = 0
            else:
                exit_code = (
                    130
                    if cancel_token.is_cancelled
                    else map_error_exit_code(
                        outcome.error.code if outcome.error is not None else ErrorCode.BUSINESS_FAILURE
                    )
                )
        else:
            exit_code = _render_human_outcome(outcome, task_entry, session, buf_out, buf_err)
            if not outcome.ok and cancel_token.is_cancelled:
                exit_code = 130

    with root_profiler.scope("Cli/CloseSession"):
        try:
            session.close()
            state.session_closed = True
            state.post_close_rc = session.consume_post_close_exit_code()
        except BaseException as close_exc:
            state.session_closed = True
            if final_outcome.ok or not isinstance(close_exc, Exception):
                raise

    if flags.json_output:
        write_json_outcome(cli_env.stdout_stream, final_outcome)
    else:
        safe_write_cli_stream(cli_env.stdout_stream, buf_out.getvalue())
        safe_write_cli_stream(cli_env.stderr_stream, buf_err.getvalue())
    return final_outcome, exit_code


def _finalize_cli_flight_logs(
    cli_env: _CliInvocationEnv,
    *,
    state: _CliRunState,
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
    outcome: TaskOutcome[JsonValue],
    exit_code: int,
    trace_id: str,
    flight_cfg: _fnd.FlightLogConfig,
    flight_router: Optional[_fnd.FlightLogRouter],
    flight_enabled: bool,
    rss_before: int,
    initial_boot_id: str,
    eff_profile_mem: bool,
    show_profile_stderr: bool,
    root_profiler: _fnd.ProfilerSession,
) -> int:
    """入執行收尾上下文->補關會話、彙總退出碼、寫入OUT與效能追蹤並印出分析樹->回最終退出碼int"""
    snap: Optional[_fnd.ProfilerNodeSnapshot] = None
    final_exit = exit_code
    try:
        if state.session is not None and not state.session_closed:
            try:
                state.session.close()
            except (YscbError, OSError):
                pass
            finally:
                if state.post_close_rc is None:
                    try:
                        state.post_close_rc = state.session.consume_post_close_exit_code()
                    except Exception:
                        state.post_close_rc = None

        if state.post_close_rc is not None and outcome.ok:
            final_exit = int(state.post_close_rc)

        try:
            snap = root_profiler.snapshot()
        except Exception:
            snap = None
        duration_ms = round(max(0.0, (time.perf_counter_ns() - cli_env.cli_entry_ns) / 1_000_000.0), 4)
        rss_after = _fnd.read_process_rss_kb() if flight_enabled else 0
        if not outcome.executed_hot or not flight_enabled:
            eff_boot_id = ""
        elif initial_boot_id and not task_entry.task_id.value.startswith("core.daemon"):
            eff_boot_id = initial_boot_id
        else:
            eff_boot_id = read_live_daemon_boot_id(cli_env.yscb_root) or initial_boot_id
        exec_mode_out = "hot" if outcome.executed_hot else "cold"
        dispatched_tasks = (
            collect_dispatched_tasks_from_tree(task_entry.task_id.value, snap) if snap is not None else ()
        )
        err_obj = outcome.error if not outcome.ok else None
        err_code = err_obj.code.value if err_obj is not None else ""
        attach_diag = (not outcome.ok) or (duration_ms >= flight_cfg.slow_threshold_ms)
        if flight_router is not None and flight_router.enabled:
            out_ts, out_ms = now_utc_and_epoch_ms()
            flight_router.record_daily(
                _fnd.DailyEventRecord(
                    ts_utc=out_ts,
                    epoch_ms=out_ms,
                    kind="OUT",
                    trace_id=trace_id,
                    daemon_boot_id=eff_boot_id,
                    pid=os.getpid(),
                    exec_mode=exec_mode_out,
                    module=task_entry.task_id.module_id.value,
                    task_id=task_entry.task_id.value,
                    level=LogLevel.INFO if outcome.ok else LogLevel.ERROR,
                    ok=outcome.ok,
                    duration_ms=duration_ms,
                    exit_code=final_exit,
                    message=(
                        scrub_log_text(err_obj.message, raw_approve_token=flags.approve_token)
                        if err_obj is not None
                        else f"cli_done:{task_entry.task_id.value}"
                    ),
                )
            )
            is_long_lived_daemon_proc = (
                task_entry.task_id.value == "core.daemon.start"
                and any(a in ("--supervisor", "--console") for a in cli_env.argv_tup)
            )
            if not is_long_lived_daemon_proc and snap is not None:
                flight_router.record_perf(
                    _fnd.ExecutionTraceRecord(
                        ts_utc=out_ts,
                        epoch_ms=out_ms,
                        trace_id=trace_id,
                        daemon_boot_id=eff_boot_id,
                        pid=os.getpid(),
                        task_id=task_entry.task_id.value,
                        args=_fnd.redact_cli_args(cli_env.argv_tup, flag_spec=cli_redaction_flag_spec()),
                        caller_mode=cli_env.caller_env.mode.value,
                        caller_cwd=str(cli_env.caller_cwd),
                        executed_hot=outcome.executed_hot,
                        exit_code=final_exit,
                        ok=outcome.ok,
                        duration_ms=duration_ms,
                        rss_kb=rss_after,
                        rss_delta_kb=rss_after - rss_before,
                        mem_tracked=eff_profile_mem,
                        dispatched_tasks=dispatched_tasks,
                        profiler_tree=snap,
                        error_code=err_code,
                        error_detail=(
                            redacted_error_detail_dict(err_obj, raw_approve_token=flags.approve_token)
                            if attach_diag
                            else None
                        ),
                        runtime_snapshot=(
                            {
                                "caller_mode": cli_env.caller_env.mode.value,
                                "executed_hot": outcome.executed_hot,
                                "exit_code": final_exit,
                            }
                            if attach_diag
                            else None
                        ),
                    )
                )
    finally:
        if flight_router is not None:
            flight_router.close()
    if show_profile_stderr and snap is not None:
        safe_write_cli_stream(cli_env.stderr_stream, _fnd.render_profiler_tree(snap, include_mem=eff_profile_mem) + "\n")
    return final_exit


def _emit_post_dispatch_notices(
    cli_env: _CliInvocationEnv,
    *,
    state: _CliRunState,
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
    route: CliRouteResolution,
    cancel_token: CancellationToken,
    exit_code: int,
) -> None:
    """入完成階段上下文->判斷離線與抑制條件並依序輸出更新與工作區漂移提示->回None"""
    argv_tup = cli_env.argv_tup
    dd_stop = argv_tup.index("--") if "--" in argv_tup else len(argv_tup)
    scanned_offline: Optional[bool] = None
    for tok in argv_tup[:dd_stop]:
        tok_low = tok.lower()
        if tok_low == "--offline":
            scanned_offline = True
        elif tok_low == "--no-offline":
            scanned_offline = False
        elif tok_low.startswith("--offline="):
            raw_ov = tok.split("=", 1)[1].strip().lower()
            if raw_ov in {"1", "true", "yes", "on"}:
                scanned_offline = True
            elif raw_ov in {"0", "false", "no", "off"}:
                scanned_offline = False
    offline_cli_requested = (
        bool(route.normalized_input["offline"])
        if "offline" in route.normalized_input
        else bool(scanned_offline)
    )
    try:
        maybe_emit_update_notice(
            cli_env.host_dir,
            cli_env.yscb_root,
            cli_env.env_map,
            cli_env.stderr_stream,
            suppress=(
                flags.json_output
                or offline_cli_requested
                or cancel_token.is_cancelled
                or exit_code == 130
                or state.emitted_ready
            ),
        )
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    try:
        _maybe_emit_module_drift_notice(
            cli_env.host_dir,
            cli_env.yscb_root,
            cli_env.stderr_stream,
            suppress=(
                flags.json_output
                or cancel_token.is_cancelled
                or exit_code == 130
                or state.emitted_ready
                or task_entry.task_id.value in _DRIFT_NOTICE_SUPPRESSED_TASKS
            ),
            cfg_store=state.shared_cfg_store,
            host_doc=cli_env.sec_policy.host_doc,
            hloc_doc=cli_env.sec_policy.hloc_doc,
            host_corrupt=cli_env.sec_policy.host_corrupt,
        )
    except (KeyboardInterrupt, BrokenPipeError):
        pass


def _seed_bootstrap_profiler_and_daily_in(
    cli_env: _CliInvocationEnv,
    *,
    task_entry: IndexedTaskEntry,
    flags: GlobalCliFlags,
    trace_id: str,
    boot_start_ns: Optional[int],
    t_sec_start: int,
    t_route_start: int,
    t_gate_start: int,
    t_gate_end: int,
    root_profiler: _fnd.ProfilerSession,
    flight_router: Optional[_fnd.FlightLogRouter],
    flight_enabled: bool,
) -> tuple[int, str]:
    """入啟動階段計時與飛行日誌路由器->掛載Bootstrap子樹並寫入每日IN事件->回(rss_before,initial_boot_id)"""
    if boot_start_ns is not None:
        launcher_ms = round(max(0.0, (cli_env.cli_entry_ns - boot_start_ns) / 1_000_000.0), 4)
        root_profiler.merge_subtree(
            _fnd.ProfilerNodeSnapshot(name="Launcher", self_ms=launcher_ms, total_ms=launcher_ms, calls=1),
            mount_path="Bootstrap",
        )
    for pre_name, pre_start, pre_end in (
        ("SecurityPolicy", t_sec_start, t_route_start),
        ("CliIndexAndRoute", t_route_start, t_gate_start),
        ("SecurityGate", t_gate_start, t_gate_end),
    ):
        pre_ms = round(max(0.0, (pre_end - pre_start) / 1_000_000.0), 4)
        root_profiler.merge_subtree(
            _fnd.ProfilerNodeSnapshot(name=pre_name, self_ms=pre_ms, total_ms=pre_ms, calls=1),
            mount_path="Bootstrap",
        )
    rss_before = _fnd.read_process_rss_kb() if flight_enabled else 0
    initial_boot_id = read_live_daemon_boot_id(cli_env.yscb_root) if (flight_enabled and not flags.force_cold) else ""
    if flight_enabled and flight_router is not None:
        in_ts, in_ms = now_utc_and_epoch_ms()
        flight_router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=in_ts,
                epoch_ms=in_ms,
                kind="IN",
                trace_id=trace_id,
                daemon_boot_id=initial_boot_id,
                pid=os.getpid(),
                exec_mode="hot" if (not flags.force_cold and bool(initial_boot_id)) else "cold",
                module=task_entry.task_id.module_id.value,
                task_id=task_entry.task_id.value,
                level=LogLevel.INFO,
                message=f"cli_start:{task_entry.task_id.value}",
            )
        )
    return rss_before, initial_boot_id


def main(
    argv: Sequence[str],
    *,
    host_dir: HostPath,
    yscb_root: HostPath,
    caller_cwd: Optional[HostPath] = None,
    env: Optional[Mapping[str, str]] = None,
    stdin_stream: Optional[CliInputStream] = None,
    stdout_stream: Optional[CliOutputStream] = None,
    stderr_stream: Optional[CliOutputStream] = None,
    kernel_factory: Optional[CliKernelFactoryFn] = None,
    builtin_indices: Optional[Sequence[ModuleTasksIndex]] = None,
    install_signal_guard: bool = True,
    boot_start_ns: Optional[int] = None,
) -> int:
    """入argv、雙根路徑與可選流/環境/工廠覆寫 -> 串聯呼叫端偵測、零匯入路由、4x3審批閘門、內核派發、雙軌輸出與飛行日誌 -> 回進程退出碼int。"""
    cli_entry_ns = time.perf_counter_ns()
    if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
        raise TypeError("cli.main requires explicit HostPath host_dir and yscb_root")
    require_pure_bool(install_signal_guard, "install_signal_guard")
    if boot_start_ns is not None:
        require_pure_int(boot_start_ns, "boot_start_ns", min_val=0)
    for custom_st, std_st in ((stdout_stream, sys.stdout), (stderr_stream, sys.stderr)):
        if custom_st is None and isinstance(std_st, io.TextIOWrapper):
            try:
                std_st.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    eff_cwd = caller_cwd if caller_cwd is not None else host_dir
    env_map: Mapping[str, str] = dict(env) if env is not None else dict(os.environ)
    eff_in: CliInputStream = stdin_stream if stdin_stream is not None else sys.stdin
    eff_out: CliOutputStream = stdout_stream if stdout_stream is not None else sys.stdout
    eff_err: CliOutputStream = stderr_stream if stderr_stream is not None else sys.stderr
    argv_tup = tuple(str(a) for a in argv)

    state = _CliRunState()
    t_sec_start = time.perf_counter_ns()
    sec_policy = _load_cli_security_policy(state.shared_cfg_store, env_map, host_dir=host_dir, yscb_root=yscb_root)
    caller_env: CallerEnvironment = detect_caller_environment(
        env=env_map,
        stdin_stream=eff_in,
        stdout_stream=eff_out,
        extra_agent_env_prefixes=sec_policy.agent_env_prefixes,
    )
    # Why: 安全組態層若發生型別損毀須強制由 HUMAN_TTY 降級為 NON_TTY，防止攻擊者藉損毀組態繞過自動審批限制。
    if sec_policy.corrupt_security_config and caller_env.mode == CallerMode.HUMAN_TTY:
        caller_env = CallerEnvironment(
            CallerMode.NON_TTY,
            caller_env.dialect,
            caller_env.stdin_isatty,
            caller_env.stdout_isatty,
        )
    cli_env = _CliInvocationEnv(
        host_dir=host_dir,
        yscb_root=yscb_root,
        caller_cwd=eff_cwd,
        env_map=env_map,
        argv_tup=argv_tup,
        stdin_stream=eff_in,
        stdout_stream=eff_out,
        stderr_stream=eff_err,
        cli_entry_ns=cli_entry_ns,
        sec_policy=sec_policy,
        caller_env=caller_env,
    )
    t_route_start = time.perf_counter_ns()
    try:
        resolved = _resolve_cli_route(cli_env, builtin_indices, state)
    except KeyboardInterrupt:
        pre_cancel_err = ErrorDetail(ErrorCode.TASK_CANCELLED, "Interrupted by SIGINT.", source_task="cli.parse")
        return emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=state.json_mode_requested, task_id_str="cli.parse", argv_tuple=argv_tup,
            caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd, exit_code=130,
            cli_entry_ns=cli_entry_ns, err_det=pre_cancel_err, human_text="Interrupted.\n",
        )
    except YscbError as exc:
        err_det = enrich_unknown_command_remediation(exc.detail, argv_tup, host_dir, yscb_root)
        err_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
        if err_det.remediation:
            err_msg += f"Hint: {err_det.remediation}\n"
        return emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=state.json_mode_requested, task_id_str=err_det.source_task or "cli.parse",
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=map_error_exit_code(err_det.code), cli_entry_ns=cli_entry_ns,
            err_det=err_det, human_text=err_msg,
        )

    flags = resolved.flags
    route = resolved.route
    if route.kind == CliRouteKind.HELP or route.task_entry is None:
        help_txt = HelpRenderer(caller_env.mode).render_node(route.node)
        if flags.json_output:
            write_json_outcome(
                eff_out,
                TaskOutcome(ok=True, value={"help": help_txt, "command_path": list(route.node.canonical_path)}),
            )
        else:
            safe_write_cli_stream(eff_out, help_txt)
        return 0

    task_entry = route.task_entry
    t_gate_start = time.perf_counter_ns()
    reg_factory = _CliKernelRegistry.get_factory()
    eff_factory = (
        kernel_factory
        if kernel_factory is not None
        else (wrap_fast_hot_cli_factory(reg_factory) if reg_factory is not None else None)
    )
    try:
        gate_res, bound_factory = _evaluate_cli_security_gate(cli_env, flags, route, task_entry, eff_factory)
    except KeyboardInterrupt:
        gate_cancel_err = ErrorDetail(ErrorCode.TASK_CANCELLED, "Interrupted by SIGINT.", source_task=task_entry.task_id.value)
        return emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=flags.json_output or state.json_mode_requested, task_id_str=task_entry.task_id.value,
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=130, cli_entry_ns=cli_entry_ns, err_det=gate_cancel_err, human_text="Interrupted.\n",
        )
    except YscbError as exc:
        err_det = exc.detail
        gate_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
        if err_det.remediation:
            gate_msg += f"Hint: {err_det.remediation}\n"
        return emit_pre_dispatch_error(
            host_dir, yscb_root, env_map, eff_out=eff_out, eff_err=eff_err,
            json_mode=flags.json_output or state.json_mode_requested, task_id_str=task_entry.task_id.value,
            argv_tuple=argv_tup, caller_mode_str=caller_env.mode.value, caller_cwd=eff_cwd,
            exit_code=map_error_exit_code(err_det.code), cli_entry_ns=cli_entry_ns,
            err_det=err_det, human_text=gate_msg, raw_approve_token=flags.approve_token,
        )

    t_gate_end = time.perf_counter_ns()
    cancel_token = CancellationToken()
    eff_profile_mem = bool(
        flags.profile_mem
        or lookup_env_case_insensitive(env_map, "YSCB_PROFILE_MEM").lower() in TRUTHY_ENV_VALUES
    )
    show_profile_stderr = bool(flags.profile or flags.profile_mem)
    trace_id = os.urandom(16).hex()
    flight_cfg = load_cli_flight_log_config(host_dir, yscb_root, core_doc=sec_policy.core_doc)
    flight_router = open_cli_flight_router(host_dir, yscb_root, env_map, config=flight_cfg)
    root_profiler = _fnd.ProfilerSession(root_name=task_entry.task_id.value, track_memory=eff_profile_mem)
    flight_enabled = False
    rss_before = 0
    initial_boot_id = ""
    outcome: TaskOutcome[JsonValue] = TaskOutcome(
        ok=False,
        error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Invocation aborted.", source_task=task_entry.task_id.value),
    )
    exit_code = 1
    try:
        flight_enabled = flight_router is not None and flight_router.enabled
        rss_before, initial_boot_id = _seed_bootstrap_profiler_and_daily_in(
            cli_env,
            task_entry=task_entry,
            flags=flags,
            trace_id=trace_id,
            boot_start_ns=boot_start_ns,
            t_sec_start=t_sec_start,
            t_route_start=t_route_start,
            t_gate_start=t_gate_start,
            t_gate_end=t_gate_end,
            root_profiler=root_profiler,
            flight_router=flight_router,
            flight_enabled=flight_enabled,
        )
        with _fnd.MemoryTrackingGuard(eff_profile_mem):
            session, req = _open_session_and_build_request(
                cli_env,
                state=state,
                eff_factory=bound_factory,
                flags=flags,
                route=route,
                task_entry=task_entry,
                gate_res=gate_res,
                trace_id=trace_id,
                eff_profile_mem=eff_profile_mem,
                root_profiler=root_profiler,
            )
            outcome = _invoke_session_with_guards(
                cli_env,
                session=session,
                req=req,
                task_entry=task_entry,
                flags=flags,
                cancel_token=cancel_token,
                install_signal_guard=install_signal_guard,
            )
        if outcome.ok and session.has_deferred_daemon():
            outcome, exit_code = _run_deferred_daemon_flow(
                cli_env,
                state=state,
                session=session,
                outcome=outcome,
                task_entry=task_entry,
                flags=flags,
            )
        else:
            outcome, exit_code = _render_and_close_session(
                cli_env,
                state=state,
                session=session,
                outcome=outcome,
                task_entry=task_entry,
                flags=flags,
                cancel_token=cancel_token,
                root_profiler=root_profiler,
            )
    except KeyboardInterrupt:
        exit_code = 130
        cancel_err = ErrorDetail(ErrorCode.TASK_CANCELLED, "Interrupted by SIGINT.", source_task=task_entry.task_id.value)
        outcome = TaskOutcome(ok=False, error=cancel_err)
        if (flags.json_output or state.json_mode_requested) and not state.emitted_ready:
            write_json_outcome(eff_out, outcome)
        else:
            safe_write_cli_stream(eff_err, "Interrupted.\n")
    except Exception as exc:
        err_det = (
            exc.detail
            if isinstance(exc, YscbError)
            else ErrorDetail(ErrorCode.BUSINESS_FAILURE, safe_exception_summary(exc), source_task=task_entry.task_id.value)
        )
        exit_code = map_error_exit_code(err_det.code)
        outcome = TaskOutcome(ok=False, error=err_det)
        if (flags.json_output or state.json_mode_requested) and not state.emitted_ready:
            write_json_outcome(eff_out, outcome)
        else:
            exc_msg = f"Error [{err_det.code.value}]: {err_det.message}\n"
            if err_det.remediation:
                exc_msg += f"Hint: {err_det.remediation}\n"
            safe_write_cli_stream(eff_err, exc_msg)
    finally:
        exit_code = _finalize_cli_flight_logs(
            cli_env,
            state=state,
            task_entry=task_entry,
            flags=flags,
            outcome=outcome,
            exit_code=exit_code,
            trace_id=trace_id,
            flight_cfg=flight_cfg,
            flight_router=flight_router,
            flight_enabled=flight_enabled,
            rss_before=rss_before,
            initial_boot_id=initial_boot_id,
            eff_profile_mem=eff_profile_mem,
            show_profile_stderr=show_profile_stderr,
            root_profiler=root_profiler,
        )

    _emit_post_dispatch_notices(
        cli_env,
        state=state,
        task_entry=task_entry,
        flags=flags,
        route=route,
        cancel_token=cancel_token,
        exit_code=exit_code,
    )
    return exit_code
