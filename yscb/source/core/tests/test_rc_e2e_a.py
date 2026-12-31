"""Live RC E2E verification suite (part A: RC-01 through RC-04)."""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass
from enum import IntEnum
import errno
import functools
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import typing
from typing import Mapping, Optional, Sequence

if os.name != "nt":
    import pty

from dev.testing import e2e_test, test_timeout

from core.execution.event import EventSubscriptionSpec
from core.execution.rpc import (
    FrameKind,
    PersistentRpcSession,
    probe_daemon_endpoint,
    query_daemon_control,
    read_daemon_endpoint_file,
)
from core.execution.runtime import (
    CallPropagationContext,
    ClientRoutingPolicy,
    ExecutionPriority,
    InvokeRequest,
    RuntimeDispatcher,
    TaskMetadata,
)
from core.filesystem.fs import FileLock, atomic_write_bytes, atomic_write_json, read_json_dict
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    EventId,
    HostPath,
    JsonObject,
    ModuleId,
    TaskId,
    is_process_alive,
)
from _boot import (
    build_dispatcher_for_workspace,
    live_host_boot_script_path,
    resolve_dedicated_venv_py,
)
from _e2e_fixture import _IsolatedVenvE2EFixture
from _e2e_harness import (
    AST_OUTLINE_META,
    ECHO_TIER0_META,
    EchoInDto,
    GdriveOutDto,
    IndexOutDto,
    KDB_SEARCH_META,
    OutlineInDto,
    SandboxOutDto,
    SearchInDto,
    SearchOutDto,
    SimpleOutDto,
    provision_live_workspace,
    reap_popen_quietly,
    run_cli_subproc,
    stop_daemon_cleanly,
    wait_for_daemon_online,
)
from _unit_helpers import (
    check,
    expect_yscb_code,
    jfloat,
    jint,
    jlist,
    log,
    scoped_timer,
    wait_file_marker,
    wait_until,
)


@dataclass(frozen=True, slots=True)
class Rc02StageRig:
    """Shared live workspace and dispatcher rig handed from stage 02 to stage 03."""

    ws: HostPath
    ws_path: Path
    dispatcher: RuntimeDispatcher


def verify_rc01_cold_storm_and_sandbox(tmp_root: Path, venv_py: Path) -> None:
    """Verify static CLI short-circuit, cold no-spawn, 10-process spawn storm, warming queue, and restricted sandbox."""
    log("[RC-01] Testing static help, AUTO_NO_SPAWN, 10-proc storm (spawn_count==1), stale JSON & sandbox...")
    ws1_path = tmp_root / "ws_rc01"
    provision_live_workspace(ws1_path)
    ws1 = HostPath(ws1_path)
    stale_json = ws1.join(".cache", "daemon", "daemon.json")
    atomic_write_json(stale_json, {"pid": 999999, "host": "127.0.0.1", "port": 65431, "boot_id": "s", "auth_token": "s", "workspace_root": str(ws1)})
    check(query_daemon_control(ws1.join(".cache"), ws1, FrameKind.CONTROL_STATUS) is None)
    check(stale_json.path.is_file())

    help_r = run_cli_subproc(ws1, venv_py, str(ws1), "--help", {}, ClientRoutingPolicy.AUTO_SPAWN)
    check(help_r["ok"] is True and not ws1.join(".cache", "ast_lazy_inited.json").path.exists())
    check(jint(read_json_dict(ws1.join(".cache", "daemon_spawn_count.json")), "spawns", 0) == 0)

    sub_cwd = str(ws1_path / "sub_dir")
    nospawn_cold = run_cli_subproc(ws1, venv_py, sub_cwd, "ast.outline", {"rel_file": "./sample.py"}, ClientRoutingPolicy.AUTO_NO_SPAWN)
    check(nospawn_cold["ok"] is True and nospawn_cold["executed_hot"] is False)
    check(jint(read_json_dict(ws1.join(".cache", "daemon_spawn_count.json")), "spawns", 0) == 0)

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        storm_results = list(
            pool.map(lambda _i: run_cli_subproc(ws1, venv_py, sub_cwd, "ast.outline", {"rel_file": "./sample.py"}, ClientRoutingPolicy.AUTO_SPAWN), range(10))
        )
    for r in storm_results:
        val = r["value"]
        check(r["ok"] is True and isinstance(val, dict) and val["exists"] is True and val["lazy_ready"] is True)
        check(Path(str(val["resolved_path"])) == (ws1_path / "sub_dir" / "sample.py").resolve())

    st1 = wait_for_daemon_online(ws1)
    check(st1["state"] == "ready")
    check(jint(read_json_dict(ws1.join(".cache", "daemon_spawn_count.json")), "spawns", 0) == 1)
    time.sleep(0.15)
    ttl_before = jfloat(wait_for_daemon_online(ws1), "idle_ttl_remaining_sec", 99.0)
    check(run_cli_subproc(ws1, venv_py, str(ws1), "--help", {}, ClientRoutingPolicy.AUTO_SPAWN)["ok"] is True)
    ttl_after = jfloat(wait_for_daemon_online(ws1), "idle_ttl_remaining_sec", 99.0)
    check(ttl_after <= ttl_before + 0.02)
    typo_r = run_cli_subproc(ws1, venv_py, str(ws1), "unknown.outline", {}, ClientRoutingPolicy.AUTO_SPAWN)
    check(typo_r["ok"] is False and isinstance(typo_r.get("suggestions"), list) and len(typo_r["suggestions"]) >= 1)
    nospawn_hot = run_cli_subproc(ws1, venv_py, sub_cwd, "ast.outline", {"rel_file": "./sample.py"}, ClientRoutingPolicy.AUTO_NO_SPAWN)
    check(nospawn_hot["ok"] is True and nospawn_hot["executed_hot"] is True)
    stop_daemon_cleanly(ws1)
    _verify_rc01_booting_warming_queue(tmp_root, venv_py)
    _verify_rc01_restricted_sandbox(tmp_root, venv_py)
    log("  -> PASS: RC-01 verified.")


def _poll_warming_state(ws_w: HostPath, warming_ev: threading.Event, stop_ev: threading.Event) -> None:
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and not stop_ev.is_set():
        st_raw = query_daemon_control(ws_w.join(".cache"), ws_w, FrameKind.CONTROL_STATUS)
        if st_raw and isinstance(st_raw.get("status"), Mapping) and st_raw["status"].get("state") == "warming":
            warming_ev.set()
            return
        time.sleep(0.015)


def _verify_rc01_booting_warming_queue(tmp_root: Path, venv_py: Path) -> None:
    ws_w_path = tmp_root / "ws_rc01_warming"
    provision_live_workspace(ws_w_path)
    ws_w = HostPath(ws_w_path)
    atomic_write_json(ws_w.join("config", "kdb.json"), {"warmup_delay_ms": 650})
    disp_w = build_dispatcher_for_workspace(ws_w, HostPath(venv_py), ttl_sec=8.0).dispatcher
    warming_ev = threading.Event()
    stop_poll = threading.Event()
    poller = threading.Thread(target=_poll_warming_state, args=(ws_w, warming_ev, stop_poll), daemon=True)
    poller.start()
    try:
        disp_w.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="trigger_spawn"))
        check(warming_ev.wait(timeout=5.0), "Expected observable ContainerState.WARMING window!")
        queued_hot = disp_w.invoke_typed(
            AST_OUTLINE_META,
            OutlineInDto(rel_file="./sample.py"),
            caller_cwd=HostPath(ws_w_path / "sub_dir"),
            routing_policy=ClientRoutingPolicy.STRICT_HOT,
        )
        check(queued_hot.ok and queued_hot.executed_hot is True)
    finally:
        stop_poll.set()
        poller.join(timeout=1.0)
        stop_daemon_cleanly(ws_w)
        disp_w.shutdown()


def _verify_rc01_restricted_sandbox(tmp_root: Path, venv_py: Path) -> None:
    ws_sb_path = tmp_root / "ws_rc01_sb"
    provision_live_workspace(ws_sb_path)
    disp_sb = build_dispatcher_for_workspace(HostPath(ws_sb_path), HostPath(venv_py), sandbox_restricted=True).dispatcher
    try:
        d_only = disp_sb.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=HostPath(ws_sb_path), caller_cwd=HostPath(ws_sb_path)))
        check(not d_only.ok and d_only.error is not None and d_only.error.code == ErrorCode.DAEMON_UNAVAILABLE)

        sb_out = disp_sb.invoke_typed(
            AST_OUTLINE_META,
            OutlineInDto(rel_file="./sample.py", call_tier0=True),
            caller_cwd=HostPath(ws_sb_path / "sub_dir"),
            routing_policy=ClientRoutingPolicy.AUTO_NO_SPAWN,
        )
        check(sb_out.ok and sb_out.value is not None and sb_out.value.lazy_ready is True)
        check(sb_out.value.tier0_echo == "tier0:v1:SPACE_H:from_oneshot_tier1")
        check((ws_sb_path / ".cache" / "tier1_imm_seen.json").is_file())
        sb_strict_fail = disp_sb.invoke_typed(
            AST_OUTLINE_META,
            OutlineInDto(rel_file="./sample.py", call_tier0=True, fail_imm_strict=True),
            caller_cwd=HostPath(ws_sb_path / "sub_dir"),
            routing_policy=ClientRoutingPolicy.AUTO_NO_SPAWN,
        )
        check(not sb_strict_fail.ok and sb_strict_fail.error is not None)
        check(not (ws_sb_path / ".cache" / "daemon" / "daemon.json").exists())
    finally:
        disp_sb.shutdown()


def verify_rc02_warmup_events_and_preempt(tmp_root: Path, venv_py: Path) -> Rc02StageRig:
    """Verify co-located Tier 1 fault isolation, lazy/stateless zero-boot, static filter, and PREEMPT."""
    log("[RC-02] Testing co-located Tier 1 warmup fault isolation, lazy/stateless zero-boot, Tier 0 filter & PREEMPT proof...")
    ws2_path = tmp_root / "ws_rc02"
    provision_live_workspace(ws2_path, include_broken_opt=True)
    ws2 = HostPath(ws2_path)
    disp2 = build_dispatcher_for_workspace(ws2, HostPath(venv_py), ttl_sec=20.0).dispatcher
    try:
        check(disp2.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="boot")).ok)
        st2 = wait_for_daemon_online(ws2)

        check("broken_opt" in jlist(st2, "degraded_modules"))
        workers_boot = jlist(st2, "active_tier1_workers")
        check(len(workers_boot) == 1 and isinstance(workers_boot[0], dict) and workers_boot[0].get("group") == "idx_group")

        time.sleep(0.22)
        check(not ws2.join(".cache", "ast_state.json").path.exists())
        check(not ws2.join(".cache", "ast_lazy_inited.json").path.exists())

        deg_out = disp2.invoke(InvokeRequest(task_id=TaskId("broken_opt.ping"), raw_input={}, workspace_root=ws2, caller_cwd=ws2))
        check(not deg_out.ok and deg_out.error is not None and deg_out.error.code == ErrorCode.MODULE_DEGRADED)
        exp_denied = disp2.invoke(InvokeRequest(task_id=TaskId("space.scan"), raw_input={}, workspace_root=ws2, caller_cwd=ws2))
        check(not exp_denied.ok and exp_denied.error is not None and exp_denied.error.code == ErrorCode.EXPOSURE_DENIED)

        _verify_rc02_preempt_and_static_filter(ws2, ws2_path, disp2)
        log("  -> PASS: RC-02 verified.")
        return Rc02StageRig(ws2, ws2_path, disp2)
    except BaseException:
        stop_daemon_cleanly(ws2)
        disp2.shutdown()
        raise


def _verify_rc02_preempt_and_static_filter(ws2: HostPath, ws2_path: Path, disp2: RuntimeDispatcher) -> None:
    (ws2_path / "spaces" / "ignored_logs" / "noise.log").write_text("isolated_noise\n", encoding="utf-8")
    time.sleep(0.24)
    check(not ws2.join(".cache", "ast_state.json").path.exists())
    check(not ws2.join(".cache", "ast_lazy_inited.json").path.exists())

    atomic_write_json(ws2.join("config", "kdb.json"), {"bg_wave1_ms": 1800})
    (ws2_path / "spaces" / "source" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (ws2_path / "spaces" / "docs" / "b.md").write_text("# doc\n", encoding="utf-8")
    deadline_in = time.monotonic() + 4.0
    while time.monotonic() < deadline_in:
        if jint(read_json_dict(ws2.join(".cache", "kdb_bg_inflight.json")), "in_flight_gen", 0) >= 1:
            break
        time.sleep(0.02)
    check(jint(read_json_dict(ws2.join(".cache", "kdb_bg_inflight.json")), "in_flight_gen", 0) == 1)
    (ws2_path / "spaces" / "ignored_logs" / "inflight_noise.log").write_text("no_preempt\n", encoding="utf-8")
    time.sleep(0.14)
    check(jint(read_json_dict(ws2.join(".cache", "kdb_preempt_stats.json")), "preempted_count", 0) == 0)

    (ws2_path / "spaces" / "source" / "a.py").write_text("x = 2\n", encoding="utf-8")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        bg_st = read_json_dict(ws2.join(".cache", "kdb_bg_state.json"))
        ast_st = read_json_dict(ws2.join(".cache", "ast_state.json"))
        if bg_st and ast_st and jint(ast_st, "ast_gen") >= 2 and jint(bg_st, "acked_ast_gen") == jint(ast_st, "ast_gen"):
            break
        time.sleep(0.04)
    bg_st = read_json_dict(ws2.join(".cache", "kdb_bg_state.json"))
    ast_st = read_json_dict(ws2.join(".cache", "ast_state.json"))
    p_stats = read_json_dict(ws2.join(".cache", "kdb_preempt_stats.json"))
    check(jint(ast_st, "ast_gen") >= 2 and jint(bg_st, "acked_ast_gen") == jint(ast_st, "ast_gen"))
    check(jint(p_stats, "preempted_count") >= 1, lambda: f"Expected real PREEMPT abort proof, got {p_stats}")

    check(disp2.invoke(InvokeRequest(task_id=TaskId("vsc.sync"), raw_input={}, workspace_root=ws2, caller_cwd=ws2)).ok)
    runs_after_vsc = jint(read_json_dict(ws2.join(".cache", "ast_state.json")), "runs")
    time.sleep(0.25)
    check(jint(read_json_dict(ws2.join(".cache", "ast_state.json")), "runs") == runs_after_vsc)


def verify_rc03_coalesce_priority_and_nested_group(ws2: HostPath, ws2_path: Path, disp2: RuntimeDispatcher) -> None:
    """Verify snapshot reads, priority inheritance, serialized execution, and subscriber fault isolation."""
    log("[RC-03] Testing snapshot read, priority inheritance, serialized lock, cancel & subscriber fault isolation...")
    bg_sleep_ms = 600 if os.name == "nt" else 360
    bg_in_loop = threading.Event()
    progress_seen: list[JsonObject] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        f_bg = pool.submit(
            disp2.invoke,
            InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"sleep_ms": bg_sleep_ms}, workspace_root=ws2, caller_cwd=ws2, priority=ExecutionPriority.BACKGROUND),
            output_type=IndexOutDto,
            on_progress=lambda _p: bg_in_loop.set(),
        )
        check(bg_in_loop.wait(timeout=5.0), "Background kdb.index did not enter progress loop")
        f_fg_diff = pool.submit(
            disp2.invoke,
            InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"force": True, "export_path": "./exported_bundle.json", "sleep_ms": 60}, workspace_root=ws2, caller_cwd=HostPath(ws2_path / "sub_dir")),
            output_type=IndexOutDto,
            on_progress=progress_seen.append,
        )
        read_out = disp2.invoke_typed(KDB_SEARCH_META, SearchInDto(query="fast", sync=False))
        check(not f_bg.done(), "Lock-free read should finish while slow kdb.index still holds kdb lock!")
        r_bg, r_fg_diff = f_bg.result(timeout=10), f_fg_diff.result(timeout=10)

    check(read_out.ok and read_out.value is not None and read_out.value.warm_model_ready is True, lambda: f"Unexpected read_out: {read_out}")
    check(
        r_bg.ok and r_bg.value is not None and r_bg.value.observed_priority == "foreground",
        lambda: f"Expected background leader elevated to foreground: r_bg={r_bg}",
    )
    check(
        r_fg_diff.ok and (ws2_path / "sub_dir" / "exported_bundle.json").is_file(),
        lambda: f"Unexpected foreground outcome: r_fg_diff={r_fg_diff}",
    )
    check(len(progress_seen) >= 2 and progress_seen[0].get("phase") == "indexing", lambda: f"Unexpected progress_seen: {progress_seen}")

    _verify_rc03_custom_equiv_cancel_and_step5(ws2, ws2_path, disp2)
    _verify_rc03_cross_layer_and_step5_fatal_coalesce(ws2, disp2)
    log("  -> PASS: RC-03 verified.")


def _verify_rc03_custom_equiv_cancel_and_step5(ws2: HostPath, ws2_path: Path, disp2: RuntimeDispatcher) -> None:
    nested_prog: list[JsonObject] = []
    ast_probe = disp2.invoke_typed(AST_OUTLINE_META, OutlineInDto(rel_file="./sample.py"), caller_cwd=HostPath(ws2_path / "sub_dir"))
    synced = disp2.invoke(
        InvokeRequest(task_id=TaskId("kdb.search"), raw_input={"query": "aligned", "sync": True}, workspace_root=ws2, caller_cwd=ws2),
        output_type=SearchOutDto,
        on_progress=nested_prog.append,
    )
    check(ast_probe.ok and ast_probe.value is not None and synced.ok and synced.value is not None)
    check(ast_probe.value.worker_pid == synced.value.worker_pid and len(nested_prog) >= 1)

    o1 = disp2.invoke(InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"sleep_ms": 60, "trigger_step5_error": True}, workspace_root=ws2, caller_cwd=ws2))
    check(o1.ok and len(o1.event_diagnostics) == 1, f"Expected step5 error diagnostic: o1={o1}")
    check(ws2.join(".cache", "sibling_sub_ok.json").path.is_file())
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fb1 = pool.submit(disp2.emit_background_event, EventId("kdb.trigger_step5_fail"), {"query": "x"})
        fb2 = pool.submit(disp2.emit_background_event, EventId("kdb.trigger_step5_fail"), {"query": "x"})
        rb1, rb2 = fb1.result(timeout=10), fb2.result(timeout=10)
    check(len(rb1.event_diagnostics) == 1 and len(rb2.event_diagnostics) == 1)

    oc1 = disp2.invoke(InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"sleep_ms": 40, "fail_primary": True}, workspace_root=ws2, caller_cwd=ws2))
    check(not oc1.ok and oc1.error is not None and oc1.error.code == ErrorCode.BUSINESS_FAILURE, f"Expected primary failure: oc1={oc1}")


def _verify_rc03_cross_layer_and_step5_fatal_coalesce(ws2: HostPath, disp2: RuntimeDispatcher) -> None:
    ser_sleep_ms = 500 if os.name == "nt" else 300
    gen_before = jint(read_json_dict(ws2.join(".cache", "kdb_state.json")), "kdb_gen", 0)
    entered_1 = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        ft = pool.submit(
            disp2.invoke,
            InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"force": False, "sleep_ms": ser_sleep_ms}, workspace_root=ws2, caller_cwd=ws2),
            on_progress=lambda _p: entered_1.set(),
        )
        check(entered_1.wait(timeout=5.0))
        fn = pool.submit(disp2.invoke_typed, KDB_SEARCH_META, SearchInDto(query="nested_serialize", sync=True))
        r_ft, r_fn = ft.result(timeout=10), fn.result(timeout=10)
        check(r_ft.ok and r_fn.ok and r_fn.value is not None)
    check(jint(read_json_dict(ws2.join(".cache", "kdb_state.json")), "kdb_gen", 0) == gen_before + 2)

    ws2.join(".cache", "sibling_sub_ok.json").path.unlink(missing_ok=True)
    sync_m = ws2.path / ".cache" / "search_sync_entered.json"
    sync_m.unlink(missing_ok=True)
    tok_top_c = CancellationToken()
    entered_2 = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        ftc = pool.submit(
            disp2.invoke,
            InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"force": False, "sleep_ms": ser_sleep_ms, "trigger_step5_error": True}, workspace_root=ws2, caller_cwd=ws2),
            cancel_token=tok_top_c,
            on_progress=lambda _p: entered_2.set(),
        )
        check(entered_2.wait(timeout=5.0))
        fnc = pool.submit(disp2.invoke_typed, KDB_SEARCH_META, SearchInDto(query="ev_err", sync=True))
        wait_file_marker(sync_m, timeout_sec=5.0)
        time.sleep(0.04)
        tok_top_c.cancel()
        rtc, rnc = ftc.result(timeout=10), fnc.result(timeout=10)
    check(not rtc.ok and rtc.error is not None and rtc.error.code == ErrorCode.TASK_CANCELLED)
    check(rnc.ok and ws2.join(".cache", "sibling_sub_ok.json").path.is_file())

    oe1 = disp2.invoke(InvokeRequest(task_id=TaskId("kdb.index"), raw_input={"sleep_ms": 40, "trigger_ev_cycle": True}, workspace_root=ws2, caller_cwd=ws2))
    check(not oe1.ok and oe1.error is not None and oe1.error.code == ErrorCode.EVENT_CYCLE_DETECTED)

    r_nf = disp2.invoke_typed(KDB_SEARCH_META, SearchInDto(query="ev_cyc", sync=True))
    check(not r_nf.ok and r_nf.error is not None and r_nf.error.code == ErrorCode.EVENT_CYCLE_DETECTED)


def verify_rc04_multiplex_cancel_and_ttl(tmp_root: Path, venv_py: Path) -> None:
    """Verify multiplexed RPC streams, cancellation, idle TTL expiry, reconnect, and graceful draining."""
    log("[RC-04] Testing multiplexed streams, P2/P3 CANCEL, Idle TTL, hot session reconnect & graceful DRAINING...")
    ws4_path = tmp_root / "ws_rc04"
    provision_live_workspace(ws4_path)
    ws4 = HostPath(ws4_path)
    sess4 = PersistentRpcSession(ws4.join(".cache"), ws4)
    disp4 = build_dispatcher_for_workspace(ws4, HostPath(venv_py), ttl_sec=1.50, persistent_session=sess4).dispatcher
    try:
        disp4.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="init"))
        old_boot_id = wait_for_daemon_online(ws4)["boot_id"]
        check(disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT)).ok)
        _verify_rc04_streams_and_cancels(ws4, disp4)

        time.sleep(0.32)
        bg_ext = disp4.invoke(InvokeRequest(task_id=TaskId("space.echo_tier0"), raw_input={"tag": "bg"}, workspace_root=ws4, caller_cwd=ws4, priority=ExecutionPriority.BACKGROUND))
        check(bg_ext.ok)
        _ = query_daemon_control(ws4.join(".cache"), ws4, FrameKind.CONTROL_STATUS)
        wait_until(lambda: probe_daemon_endpoint(ws4.join(".cache"), ws4) is None, timeout_sec=4.0)

        strict_fail = disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT))
        check(not strict_fail.ok and strict_fail.error is not None and strict_fail.error.code == ErrorCode.DAEMON_UNAVAILABLE)
        daemon_cold = disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.FORCE_COLD))
        check(not daemon_cold.ok and daemon_cold.error is not None and daemon_cold.error.code == ErrorCode.COLD_DISPATCH_FORBIDDEN)

        _verify_rc04_hot_reconnect_and_draining(ws4, venv_py, disp4, str(old_boot_id))
    finally:
        sess4.close()
        stop_daemon_cleanly(ws4)
        disp4.shutdown()
    log("  -> PASS: RC-04 verified.")


def _verify_rc04_streams_and_cancels(ws4: HostPath, disp4: RuntimeDispatcher) -> None:
    finish_order: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fs = pool.submit(lambda: (disp4.invoke_typed(KDB_SEARCH_META, SearchInDto(query="slow", sleep_ms=220)), finish_order.append("slow"))[0])
        time.sleep(0.03)
        ff = pool.submit(
            lambda: (
                disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT)),
                finish_order.append("fast"),
            )[0]
        )
        check(ff.result(timeout=5).ok and fs.result(timeout=5).ok)
    check(finish_order == ["fast", "slow"])

    p2_cancel = CancellationToken()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fh = pool.submit(disp4.invoke, InvokeRequest(task_id=TaskId("space.hold_lock_ms"), raw_input={"hold_ms": 260}, workspace_root=ws4, caller_cwd=ws4))
        time.sleep(0.04)
        with scoped_timer(0.04, p2_cancel.cancel):
            p2_out = disp4.invoke(InvokeRequest(task_id=TaskId("space.hold_lock_ms"), raw_input={"hold_ms": 80}, workspace_root=ws4, caller_cwd=ws4), cancel_token=p2_cancel)
        check(fh.result(timeout=5).ok)
    check(not p2_out.ok and p2_out.error is not None and p2_out.error.code == ErrorCode.TASK_CANCELLED)

    p3_cancel = CancellationToken()
    with scoped_timer(0.05, p3_cancel.cancel):
        p3_out = disp4.invoke_typed(KDB_SEARCH_META, SearchInDto(query="cancel_me", sleep_ms=600), cancel_token=p3_cancel)
    check(not p3_out.ok and p3_out.error is not None and p3_out.error.code == ErrorCode.TASK_CANCELLED)


def _verify_rc04_hot_reconnect_and_draining(
    ws4: HostPath,
    venv_py: Path,
    disp4: RuntimeDispatcher,
    old_boot_id: str,
) -> None:
    run_cli_subproc(ws4, venv_py, str(ws4), "space.echo_tier0", {"tag": "boot2"}, ClientRoutingPolicy.AUTO_SPAWN)
    st_b2 = wait_for_daemon_online(ws4)
    check(st_b2["boot_id"] != old_boot_id)
    hot_b2 = disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT))
    check(hot_b2.ok and hot_b2.executed_hot)
    rel_core = query_daemon_control(ws4.join(".cache"), ws4, FrameKind.CONTROL_RELOAD, {"modules": ["core"]})
    check(rel_core is not None and rel_core.get("restart_required") is True)
    wait_until(lambda: probe_daemon_endpoint(ws4.join(".cache"), ws4) is None, timeout_sec=10.0)
    run_cli_subproc(ws4, venv_py, str(ws4), "space.echo_tier0", {"tag": "boot3"}, ClientRoutingPolicy.AUTO_SPAWN)
    st_b3 = wait_for_daemon_online(ws4)
    check(st_b3["boot_id"] != st_b2["boot_id"])
    hot_b3 = disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT))
    check(hot_b3.ok and hot_b3.executed_hot)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        inflight_f = pool.submit(disp4.invoke, InvokeRequest(task_id=TaskId("space.hold_lock_ms"), raw_input={"hold_ms": 800}, workspace_root=ws4, caller_cwd=ws4))
        fg_dl = time.monotonic() + 2.0
        while time.monotonic() < fg_dl:
            st_fg = query_daemon_control(ws4.join(".cache"), ws4, FrameKind.CONTROL_STATUS)
            if (
                st_fg
                and st_fg.get("ok")
                and isinstance(st_fg.get("status"), Mapping)
                and jint(st_fg["status"], "active_foreground_calls") >= 1
            ):
                break
            time.sleep(0.01)
        stop_f = pool.submit(query_daemon_control, ws4.join(".cache"), ws4, FrameKind.CONTROL_STOP, {"force": False})
        drain_dl = time.monotonic() + 3.0
        while time.monotonic() < drain_dl and probe_daemon_endpoint(ws4.join(".cache"), ws4) is not None:
            time.sleep(0.01)
        drain_strict = disp4.invoke(InvokeRequest(task_id=TaskId("space.daemon_metrics"), raw_input={}, workspace_root=ws4, caller_cwd=ws4, routing_policy=ClientRoutingPolicy.STRICT_HOT))
        drain_hybrid = disp4.invoke_typed(ECHO_TIER0_META, EchoInDto(tag="during_drain"), routing_policy=ClientRoutingPolicy.AUTO_NO_SPAWN)
        check(
            not drain_strict.ok and drain_strict.error is not None and drain_strict.error.code == ErrorCode.DAEMON_UNAVAILABLE,
            lambda: f"Expected STRICT_HOT during DRAINING to fail with DAEMON_UNAVAILABLE, got {drain_strict}",
        )
        check(
            drain_hybrid.ok and drain_hybrid.executed_hot is False,
            lambda: f"Expected HYBRID during DRAINING to fall back cold, got {drain_hybrid}",
        )
        check(inflight_f.result(timeout=5).ok)
        stop_rep = stop_f.result(timeout=5)
        check(isinstance(stop_rep, Mapping) and stop_rep.get("ok") is True)


def run_rc02_and_rc03_paired(tmp_root: Path, venv_py: Path) -> None:
    """Execute stage 02 and stage 03 against a shared live workspace and clean up."""
    ws2 = HostPath(tmp_root / "ws_rc02")
    disp2: Optional[RuntimeDispatcher] = None
    try:
        rc02 = verify_rc02_warmup_events_and_preempt(tmp_root, venv_py)
        ws2, disp2 = rc02.ws, rc02.dispatcher
        verify_rc03_coalesce_priority_and_nested_group(rc02.ws, rc02.ws_path, rc02.dispatcher)
    finally:
        stop_daemon_cleanly(ws2)
        if disp2 is not None:
            disp2.shutdown()




class TestRcE2EPartA(_IsolatedVenvE2EFixture):
    """Core 2.0 end-to-end RC stages (part A)."""

    _venv_prefix = "yscb_rc_venv_"

    @e2e_test
    @test_timeout(240_000)
    def test_rc01_cold_storm_and_sandbox(self) -> None:
        verify_rc01_cold_storm_and_sandbox(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc02_and_rc03_paired(self) -> None:
        run_rc02_and_rc03_paired(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc04_multiplex_cancel_and_ttl(self) -> None:
        verify_rc04_multiplex_cancel_and_ttl(self.temp_dir, self._venv_py)
