"""職責:CLI錯誤碼映射、BrokenPipe防護、JSON/人類雙軌渲染與派發前飛行日誌紀錄。
信任:錯誤訊息與參數經機密與--approve權杖遮罩後寫入飛行日誌。
並發:純無狀態輸出與日誌輔助函式。
"""

from __future__ import annotations

from datetime import datetime, timezone
import errno
import io
import json
import os
import re
import stat
import time
from typing import Final, Mapping, Optional

from core.execution.rpc import read_daemon_endpoint_file
from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    ExitCodeProvider,
    TaskOutcome,
    format_output,
)
from core.filesystem.fs import (
    has_symlink_raw_path,
    is_symlink_or_reparse,
    resolve_contained_subpath,
)
import core.foundation as _fnd
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    ErrorDetail,
    HostPath,
    JsonObject,
    JsonValue,
    LogLevel,
    YscbError,
    require_pure_int,
)
import core.metadata.config as _cfg
from core.surface.cli.caller_mode import CliOutputStream
from core.surface.cli.fast_session import CliKernelSession
from core.surface.cli.index import IndexedTaskEntry
from core.surface.cli.parser import cli_redaction_flag_spec

_INLINE_APPROVE_FLAG_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(--approve(?:=|\s+))(\S+)")
_INLINE_QUOTED_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(\btoken\s+['\"])([^'\"]+)(['\"])")


def map_error_exit_code(code: ErrorCode) -> int:
    """入ErrorCode -> 將取消映射130、驗證失敗映射2、權限閘控映射4、未找到任務映射3、逾時映射124、其餘映射1（無I/O） -> 回標準CLI退出碼int。"""
    if code == ErrorCode.TASK_CANCELLED:
        return 130
    if code == ErrorCode.CODEC_VALIDATION_FAILED:
        return 2
    if code in (ErrorCode.SECURITY_GATED, ErrorCode.ACCESS_DENIED, ErrorCode.TTY_REQUIRED):
        return 4
    if code == ErrorCode.TASK_NOT_FOUND:
        return 3
    if code == ErrorCode.TASK_TIMEOUT:
        return 124
    return 1


def _is_broken_pipe_os_error(exc: OSError) -> bool:
    """入OSError -> 判定是否屬下游管道關閉引發之BrokenPipeError、EPIPE或Windows EINVAL -> 回bool。"""
    if isinstance(exc, BrokenPipeError):
        return True
    return exc.errno == errno.EPIPE or (os.name == "nt" and exc.errno == errno.EINVAL)


def _silence_closed_pipe_stream(stream: CliOutputStream) -> None:
    """入輸出流物件 -> 若底層fd為真實OS管道則dup2導向devnull並排空Python緩衝區，防Py_FinalizeEx二次崩潰 -> 回None。"""
    if not isinstance(stream, io.IOBase):
        return
    try:
        fd = stream.fileno()
        if type(fd) is not int or fd < 0 or os.isatty(fd):
            return
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            return
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, fd)
        finally:
            os.close(devnull_fd)
        stream.flush()
    except (AttributeError, io.UnsupportedOperation, OSError, ValueError):
        return


def safe_write_cli_stream(stream: CliOutputStream, text: str) -> None:
    """入CLI輸出流與字串 -> 寫入並沖刷緩衝，攔截下游管道關閉錯誤並導向devnull排空殘留緩衝 -> 回None。"""
    if not text:
        return
    try:
        stream.write(text)
        stream.flush()
    except OSError as exc:
        if _is_broken_pipe_os_error(exc):
            _silence_closed_pipe_stream(stream)
            return
        raise


def write_json_outcome(stdout_stream: CliOutputStream, outcome: TaskOutcome[object]) -> None:
    """入stdout流與TaskOutcome -> 經DataclassCodec編碼並剔除內部展示欄位後安全輸出單行UTF-8 JSON -> 回None。"""
    raw = DataclassCodec.encode_object(outcome)
    encoded = {k: v for k, v in raw.items() if k not in ("rendered_text", "exit_code")}
    safe_write_cli_stream(stdout_stream, json.dumps(encoded, ensure_ascii=False) + "\n")


def fallback_decode_output(
    session: CliKernelSession,
    task_entry: IndexedTaskEntry,
    raw_value: JsonValue,
    *,
    render_human: bool,
) -> tuple[Optional[str], Optional[int]]:
    """入會話、任務索引項、原始JSON值與render_human -> 先委派會話展示解析，未命中再回退本地DTO解碼格式化 -> 回(文本或None, 退出碼或None)。"""
    try:
        resolved_txt, resolved_code = session.resolve_task_presentation(
            task_entry,
            raw_value,
            render_human=render_human,
        )
        if resolved_txt is not None or resolved_code is not None:
            return (resolved_txt, resolved_code)
    except (AttributeError, TypeError, ValueError, YscbError):
        pass

    if not render_human and not task_entry.custom_exit_code:
        return (None, 0)
    out_tp = session.resolve_task_output_type(task_entry.task_id)
    if out_tp is not None:
        try:
            typed_val = DataclassCodec.decode(out_tp, raw_value)
            if not render_human:
                code_only = (
                    require_pure_int(typed_val.exit_code(), "ExitCodeProvider.exit_code()", min_val=None, max_val=None)
                    if isinstance(typed_val, ExitCodeProvider)
                    else 0
                )
                return (None, code_only)
            txt, code = format_output(typed_val)
            return (txt, code if isinstance(typed_val, ExitCodeProvider) else 0)
        except (TypeError, ValueError, YscbError):
            pass
    return (None, None)


def _emit_human_outcome_diagnostics(
    outcome: TaskOutcome[JsonValue],
    stderr_stream: CliOutputStream,
) -> None:
    """入TaskOutcome與stderr->精簡輸出事件與清理診斷告警至stderr防靜默失敗->回None"""
    diag_lines: list[str] = []
    for ev in outcome.event_diagnostics:
        if ev.code == ErrorCode.DAEMON_UNAVAILABLE and ev.message.startswith("Deferred background_only subscriber "):
            continue
        src = f"{ev.source_task}: " if ev.source_task else ""
        diag_lines.append(f"[Event Diagnostic] [{ev.code.value}] {src}{ev.message}\n")
        if ev.remediation:
            diag_lines.append(f"  Hint: {ev.remediation}\n")
    for td in outcome.teardown_diagnostics:
        src = f"{td.source_task}: " if td.source_task else ""
        diag_lines.append(f"[Teardown Diagnostic] [{td.code.value}] {src}{td.message}\n")
        if td.remediation:
            diag_lines.append(f"  Hint: {td.remediation}\n")
    if diag_lines:
        for line in diag_lines:
            safe_write_cli_stream(stderr_stream, line)


def render_human_outcome(
    outcome: TaskOutcome[JsonValue],
    task_entry: IndexedTaskEntry,
    session: CliKernelSession,
    stdout_stream: CliOutputStream,
    stderr_stream: CliOutputStream,
) -> int:
    """入TaskOutcome、任務項、會話與標準輸出錯誤流 -> 失敗印錯誤與補救建議至stderr，成功格式化人類文本至stdout -> 回最終退出碼int。"""
    _emit_human_outcome_diagnostics(outcome, stderr_stream)
    if not outcome.ok:
        err = outcome.error or ErrorDetail(ErrorCode.BUSINESS_FAILURE, "Task execution failed.")
        stderr_stream.write(f"Error [{err.code.value}]: {err.message}\n")
        if err.remediation:
            stderr_stream.write(f"Hint: {err.remediation}\n")
        stderr_stream.flush()
        return map_error_exit_code(err.code)

    if outcome.rendered_text is not None:
        if outcome.rendered_text:
            stdout_stream.write(
                outcome.rendered_text if outcome.rendered_text.endswith("\n") else f"{outcome.rendered_text}\n"
            )
            stdout_stream.flush()
        return outcome.exit_code if outcome.exit_code is not None else 0

    if outcome.exit_code is not None:
        if not (task_entry.void_output and outcome.value == {}):
            txt, _unused_rc = format_output(outcome.value)
            if txt:
                stdout_stream.write(txt if txt.endswith("\n") else f"{txt}\n")
                stdout_stream.flush()
        return outcome.exit_code

    custom_txt, custom_code = fallback_decode_output(
        session,
        task_entry,
        outcome.value,
        render_human=True,
    )
    if custom_txt is not None or custom_code is not None:
        if custom_txt:
            stdout_stream.write(custom_txt if custom_txt.endswith("\n") else f"{custom_txt}\n")
            stdout_stream.flush()
        return custom_code if custom_code is not None else 0

    if task_entry.custom_exit_code:
        stderr_stream.write(
            f"Error [{ErrorCode.BUSINESS_FAILURE.value}]: Task '{task_entry.task_id}' declared custom exit code but returned none.\n"
        )
        stderr_stream.flush()
        return 1

    if task_entry.void_output and outcome.value == {}:
        return 0

    txt, exit_code = format_output(outcome.value)
    if txt:
        stdout_stream.write(txt if txt.endswith("\n") else f"{txt}\n")
        stdout_stream.flush()
    return exit_code


def now_utc_and_epoch_ms() -> tuple[str, int]:
    """無參 -> 擷取當前UTC ISO8601微秒字串與非負毫秒時間戳（無I/O） -> 回(str, int)元組。"""
    now_dt = datetime.now(timezone.utc)
    return (now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), max(0, int(now_dt.timestamp() * 1000.0)))


def is_initialized_workspace(host_dir: HostPath, yscb_root: HostPath) -> bool:
    """入host_dir與yscb_root -> 無連結檢查雙根目錄與yscb.config.json皆存在且非重解析點 -> 已初始化回True，否則回False。"""
    raw_host = str(host_dir)
    raw_root = str(yscb_root)
    if not os.path.isdir(raw_host) or is_symlink_or_reparse(raw_host) or has_symlink_raw_path(raw_host):
        return False
    if not os.path.isdir(raw_root) or is_symlink_or_reparse(raw_root) or has_symlink_raw_path(raw_root):
        return False
    cfg_path = os.path.join(raw_host, "yscb.config.json")
    return os.path.isfile(cfg_path) and not is_symlink_or_reparse(cfg_path)


def load_cli_flight_log_config(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    core_doc: Optional[Mapping[str, JsonValue]] = None,
) -> _fnd.FlightLogConfig:
    """入host_dir、yscb_root與可選預載core_doc -> 讀取core.observability解碼FlightLogConfig，異常回退預設值 -> 回FlightLogConfig。"""
    raw_obs: JsonValue = None
    if core_doc is not None:
        raw_obs = core_doc.get("observability")
    else:
        try:
            store = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
            raw_obs = store.get_module_value(CORE_MODULE_ID, "observability", default=None)
        except (OSError, ValueError, YscbError):
            return _fnd.FlightLogConfig()
    if isinstance(raw_obs, Mapping):
        try:
            return DataclassCodec.decode(_fnd.FlightLogConfig, raw_obs)
        except (ValueError, TypeError, KeyError, YscbError):
            return _fnd.FlightLogConfig()
    return _fnd.FlightLogConfig()


def open_cli_flight_router(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    config: _fnd.FlightLogConfig,
) -> Optional[_fnd.FlightLogRouter]:
    """入雙根、環境映射與FlightLogConfig -> 確認工作區已初始化後建立指向.cache/logs之FlightLogRouter -> 回路由器或None。"""
    if not is_initialized_workspace(host_dir, yscb_root):
        return None
    try:
        logs_root = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME, "logs")
        return _fnd.FlightLogRouter(logs_root, config=config, env=env_map)
    except (OSError, ValueError, YscbError):
        return None


def read_live_daemon_boot_id(yscb_root: HostPath) -> str:
    """入yscb_root -> 讀取快取下daemon.json端點檔提取當前存活boot_id，不存在或異常回空字串 -> 回str。"""
    try:
        cache_dir = resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME)
        ep = read_daemon_endpoint_file(cache_dir, yscb_root)
        return ep.boot_id if ep is not None else ""
    except (OSError, ValueError, YscbError):
        return ""


def scrub_log_text(text: str, *, raw_approve_token: Optional[str] = None) -> str:
    """入原始字串與選配approve權杖 -> 套用通用機密遮罩並抹除行內--approve與引號權杖明文（無I/O） -> 回脫敏字串。"""
    redacted = _fnd.redact_sensitive_value(text)
    out = redacted if isinstance(redacted, str) else text
    out = _INLINE_APPROVE_FLAG_RE.sub(r"\1[REDACTED]", out)
    out = _INLINE_QUOTED_TOKEN_RE.sub(r"\1[REDACTED]\3", out)
    if isinstance(raw_approve_token, str):
        for cand in dict.fromkeys((raw_approve_token, raw_approve_token.strip(), raw_approve_token.strip().lower())):
            if cand:
                out = out.replace(cand, "[REDACTED]")
    return out


def redacted_error_detail_dict(
    err: Optional[ErrorDetail],
    *,
    raw_approve_token: Optional[str] = None,
) -> Optional[JsonObject]:
    """入選配ErrorDetail與原始approve權杖 -> 編碼錯誤結構並遞迴遮罩敏感值與審批權杖供飛行日誌落盤 -> 回JsonObject或None。"""
    if err is None:
        return None
    raw = DataclassCodec.encode_object(err)
    redacted = _fnd.redact_sensitive_value(raw)
    if not isinstance(redacted, Mapping):
        return None
    cleaned: dict[str, JsonValue] = dict(redacted)
    for txt_key in ("message", "remediation"):
        val = cleaned.get(txt_key)
        if isinstance(val, str) and val:
            cleaned[txt_key] = scrub_log_text(val, raw_approve_token=raw_approve_token)
    return cleaned


def collect_dispatched_tasks_from_tree(
    primary_task_id: str,
    snap: Optional[_fnd.ProfilerNodeSnapshot],
) -> tuple[str, ...]:
    """入主任務ID與選配ProfilerNodeSnapshot -> 深度優先掃描剖析樹提取所有實際派發之子任務名稱保序去重 -> 回任務名元組。"""
    seen: list[str] = [primary_task_id]
    if snap is None:
        return tuple(seen)
    stack: list[tuple[Optional[str], _fnd.ProfilerNodeSnapshot]] = [(None, snap)]
    while stack:
        parent_name, node = stack.pop()
        if parent_name in ("Task", "WorkerStep") and "." in node.name and node.name not in seen:
            seen.append(node.name)
        for child in reversed(node.children):
            stack.append((node.name, child))
    return tuple(seen)


def emit_pre_dispatch_error(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    eff_out: CliOutputStream,
    eff_err: CliOutputStream,
    json_mode: bool,
    task_id_str: str,
    argv_tuple: tuple[str, ...],
    caller_mode_str: str,
    caller_cwd: HostPath,
    exit_code: int,
    cli_entry_ns: int,
    err_det: ErrorDetail,
    human_text: str,
    raw_approve_token: Optional[str] = None,
) -> int:
    """入錯誤詳情與輸出串流 -> 雙軌輸出並登錄派發前飛行日誌失敗紀錄 -> 回exit_code。"""
    if json_mode:
        write_json_outcome(eff_out, TaskOutcome(ok=False, error=err_det))
    else:
        safe_write_cli_stream(eff_err, human_text)
    record_pre_dispatch_failure(
        host_dir,
        yscb_root,
        env_map,
        task_id_str=task_id_str,
        argv_tuple=argv_tuple,
        caller_mode_str=caller_mode_str,
        caller_cwd=caller_cwd,
        exit_code=exit_code,
        cli_entry_ns=cli_entry_ns,
        err_det=err_det,
        raw_approve_token=raw_approve_token,
    )
    return exit_code


def record_pre_dispatch_failure(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    *,
    task_id_str: str,
    argv_tuple: tuple[str, ...],
    caller_mode_str: str,
    caller_cwd: HostPath,
    exit_code: int,
    cli_entry_ns: int,
    err_det: ErrorDetail,
    raw_approve_token: Optional[str] = None,
) -> None:
    """入雙根、環境、參數、錯誤詳情與耗時 -> 於未進派發器即攔截失敗時獨立寫入脫敏之3+1飛行日誌紀錄 -> 回None。"""
    fl_cfg = load_cli_flight_log_config(host_dir, yscb_root)
    router = open_cli_flight_router(host_dir, yscb_root, env_map, config=fl_cfg)
    if router is None:
        return
    try:
        if not router.enabled:
            return
        trace_id = os.urandom(16).hex()
        ts_utc, epoch_ms = now_utc_and_epoch_ms()
        dur_ms = round(max(0.0, (time.perf_counter_ns() - cli_entry_ns) / 1_000_000.0), 4)
        mod_name = task_id_str.split(".", 1)[0] if "." in task_id_str else "core"
        pid = os.getpid()
        router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                kind="IN",
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                exec_mode="cold",
                module=mod_name,
                task_id=task_id_str,
                level=LogLevel.INFO,
                message=f"cli_start:{task_id_str}",
            )
        )
        router.record_daily(
            _fnd.DailyEventRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                kind="OUT",
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                exec_mode="cold",
                module=mod_name,
                task_id=task_id_str,
                level=LogLevel.ERROR,
                ok=False,
                duration_ms=dur_ms,
                exit_code=exit_code,
                message=scrub_log_text(err_det.message, raw_approve_token=raw_approve_token),
            )
        )
        router.record_perf(
            _fnd.ExecutionTraceRecord(
                ts_utc=ts_utc,
                epoch_ms=epoch_ms,
                trace_id=trace_id,
                daemon_boot_id="",
                pid=pid,
                task_id=task_id_str,
                args=_fnd.redact_cli_args(argv_tuple, flag_spec=cli_redaction_flag_spec()),
                caller_mode=caller_mode_str,
                caller_cwd=str(caller_cwd),
                executed_hot=False,
                exit_code=exit_code,
                ok=False,
                duration_ms=dur_ms,
                rss_kb=_fnd.read_process_rss_kb(),
                rss_delta_kb=0,
                mem_tracked=False,
                dispatched_tasks=(task_id_str,),
                profiler_tree=None,
                error_code=err_det.code.value,
                error_detail=redacted_error_detail_dict(err_det, raw_approve_token=raw_approve_token),
                runtime_snapshot={"caller_mode": caller_mode_str, "phase": "pre_dispatch", "exit_code": exit_code},
            )
        )
    finally:
        router.close()
