"""Unit tests for core.execution (event, lifecycle, rpc, runtime concurrency, worker_pool, daemon spawn_probe)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time
from typing import Callable, Optional, Sequence
import unittest.mock
from unittest import mock

from dev.testing import LogicalTestFixture

from core.execution.event import (
    CausalLineage,
    DoubleBufferedEventQueue,
    EventMetadata,
    EventOrdering,
    RawEventRecord,
    TaskLocalOutbox,
    hop_conflicts,
)
from core.execution.lifecycle import (
    ColdTurnRunner,
    ContainerState,
    LifoResourceStack,
    StepExecutionResult,
    TurnEngine,
    TurnExecutionReport,
    TurnKind,
    TurnScope,
    WorkerContainerLifecycle,
)
from core.execution.rpc import (
    FrameKind,
    InboundCallHandler,
    MAX_FRAME_BYTES,
    MultiplexedChannel,
    RpcServerListener,
    accept_worker_handshake,
    bind_loopback_ephemeral,
    connect_and_handshake,
)
from core.execution.runtime import (
    CallPropagationContext,
    ConcurrencyMode,
    ExecutionPriority,
    ModuleDescriptor,
    TaskExposure,
    TaskRouteSpec,
    WORKER_AUTH_ENV_KEY,
    sanitize_caller_env,
)
from core.filesystem.fs import FileLock
from core.foundation import (
    CancellationToken,
    ErrorCode,
    ErrorDetail,
    EventId,
    HostPath,
    ModuleId,
    TaskId,
    YscbError,
)
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code
from test_foundation import _CodecLeafDto, _ToxicStrError


class _SampleStepExecutor:
    def __init__(self, *, fail_event: bool = False) -> None:
        self.calls: list[str] = []
        self._fail_event = fail_event

    def run_primary_step(self, request: str, turn: TurnScope) -> StepExecutionResult[str]:
        self.calls.append(f"primary:{request}")
        turn.scoped_stack.push_closeable("primary.res", lambda: self.calls.append("close:primary"))
        outbox = TaskLocalOutbox(TaskId("demo.primary"), CausalLineage())
        outbox.stage(EventId("demo.ev"), {"item": request}, ordering=EventOrdering.ORDERED)
        return StepExecutionResult(ok=True, outcome=f"done:{request}", committed_events=outbox.drain_committed())

    def run_event_step(self, batch: object, turn: TurnScope) -> Sequence[StepExecutionResult[str]]:
        _ = batch
        self.calls.append("event")
        if self._fail_event:
            diag = ErrorDetail(ErrorCode.BUSINESS_FAILURE, "event failed", source_task="demo.sub")
            turn.record_event_diagnostic(diag)
            return (StepExecutionResult(ok=False, error=diag, fatal_abort_turn=True),)
        return (StepExecutionResult(ok=True, outcome="sub_ok"),)

    def finalize_turn_events(self, _turn: TurnScope, *, abort_only: bool = False) -> Optional[ErrorDetail]:
        self.calls.append(f"finalize:{abort_only}")
        return None


class _CustomFatalBaseError(BaseException):
    pass


def _verify_event_and_lifecycle(tmp_root: Path) -> None:
    _ = tmp_root
    ev_u = EventId("mod.unord")
    ev_o = EventId("mod.ord")
    ev_meta = EventMetadata(ev_o, _CodecLeafDto, ordering=EventOrdering.ORDERED, description="ordered ev")
    check(ev_meta.event_id == ev_o and ev_meta.ordering == EventOrdering.ORDERED, "EventMetadata mismatch")

    queue = DoubleBufferedEventQueue()
    check(not queue.has_pending, "New queue should be empty")
    lin_root = CausalLineage().advance(EventId("mod.seed"), workspace_scope="ws_a")
    rec_first = RawEventRecord(ev_o, TaskId("mod.emit"), {"seq": 1}, EventOrdering.ORDERED, lin_root)
    rec_u_first = RawEventRecord(ev_u, TaskId("mod.emit"), {"k": "a"}, EventOrdering.UNORDERED, lin_root)
    rec_u_second = RawEventRecord(ev_u, TaskId("mod.emit"), {"k": "b"}, EventOrdering.UNORDERED, lin_root)
    rec_second = RawEventRecord(ev_o, TaskId("mod.emit"), {"seq": 2}, EventOrdering.ORDERED, lin_root)
    queue.append_committed((rec_first, rec_u_first, rec_u_second, rec_second))
    check(queue.has_pending, "Queue must report pending records")

    envelopes = queue.freeze_and_swap()
    check(not queue.has_pending, "Queue must empty after swap")
    ordered_seqs = [e.payloads[0]["seq"] for e in envelopes if e.event_id == ev_o]
    check(ordered_seqs == [1, 2], f"ORDERED batches broke FIFO: {ordered_seqs}")
    unord_envs = [e for e in envelopes if e.event_id == ev_u]
    check(len(unord_envs) == 1 and len(unord_envs[0].payloads) == 2, f"UNORDERED should merge: {unord_envs}")
    queue.append_committed((rec_first,))
    queue.clear()
    check(not queue.has_pending, "Queue clear failed")

    hop_a = lin_root.scoped_hops()[0]
    check(hop_conflicts(hop_a, "ws_a", EventId("mod.seed")), "Same scope+event should conflict")
    check(not hop_conflicts(hop_a, "ws_b", EventId("mod.seed")), "Different workspace scope should not conflict")
    lin_next = lin_root.advance(EventId("mod.step"), workspace_scope="ws_b")
    lin_merged = CausalLineage.merge((lin_root, lin_next))
    check(len(lin_merged.chain) >= 2, "CausalLineage merge lost hops")

    order: list[str] = []
    stack = LifoResourceStack()
    stack.push_closeable("first", lambda: order.append("first"))
    stack.push_closeable("toxic", lambda: (_ for _ in ()).throw(_ToxicStrError()))
    stack.push_closeable("sys_exit", lambda: (_ for _ in ()).throw(SystemExit(3)))
    stack.push_closeable("last", lambda: order.append("last"))
    teardown_errs = stack.close_all_lifo()
    check(order == ["last", "first"], f"LIFO order mismatch: {order}")
    check(len(teardown_errs) == 2, f"Expected 2 TEARDOWN_ERROR entries: {teardown_errs}")
    check(all(err.code == ErrorCode.TEARDOWN_ERROR for err in teardown_errs), "Wrong teardown error code")
    check(any("<unprintable exception>" in err.message for err in teardown_errs), "Toxic str leaked in teardown")

    base_order: list[str] = []
    base_stack = LifoResourceStack()
    base_stack.push_closeable("bottom", lambda: base_order.append("bottom"))
    base_stack.push_closeable("fatal", lambda: (_ for _ in ()).throw(_CustomFatalBaseError("ctrl_break")))
    base_stack.push_closeable("top", lambda: base_order.append("top"))
    try:
        base_stack.close_all_lifo()
    except _CustomFatalBaseError:
        pass
    else:
        raise AssertionError("Custom BaseException must propagate after LIFO cleanup")
    check(base_order == ["top", "bottom"], f"BaseException skipped LIFO closers: {base_order}")

    life = WorkerContainerLifecycle()
    check(life.state == ContainerState.UNINITIALIZED, "Initial state must be UNINITIALIZED")
    assert_raises_val_error(lambda: life.transition_boot_phase(ContainerState.DRAINING))
    life.transition_boot_phase(ContainerState.BOOTING)
    life.transition_boot_phase(ContainerState.WARMING)
    warm_ok: list[str] = []
    life.warmup(
        {
            ModuleId("bad_mod"): lambda: (_ for _ in ()).throw(_ToxicStrError()),
            ModuleId("good_mod"): lambda: warm_ok.append("good"),
        }
    )
    check(warm_ok == ["good"], "Warmup must isolate failing module hook")
    check(ModuleId("bad_mod") in life.degraded_modules, "Failed warmup must mark module degraded")
    life.transition_boot_phase(ContainerState.READY)
    hot_scope = life.begin_hot_turn(TurnKind.HOT_FOREGROUND, turn_id="hot_t1")
    check(hot_scope is not None and hot_scope.turn_id == "hot_t1", "begin_hot_turn failed in READY")
    life.quiesce()
    check(life.state == ContainerState.QUIESCED and life.base_state == ContainerState.READY, "Lifecycle failed to enter QUIESCED")
    life.resume()
    check(life.state == ContainerState.READY, "Lifecycle resume did not restore READY")
    drain_errs = life.drain_and_stop(grace_period_ms=500)
    check(life.state == ContainerState.STOPPED and drain_errs == (), "drain_and_stop failed")
    check(life.begin_hot_turn(TurnKind.HOT_FOREGROUND) is None, "STOPPED must reject new hot turns")

    ok_exec = _SampleStepExecutor(fail_event=False)
    ok_engine = TurnEngine(ok_exec)
    ok_rep: TurnExecutionReport = ok_engine.execute_turn("alpha", TurnKind.COLD, turn_id="cold_t1")
    check(ok_rep.primary_result.ok and ok_rep.fatal_event_error is None, "TurnEngine turn failed")
    check("event" in ok_exec.calls and "close:primary" in ok_exec.calls, f"Missing turn stages: {ok_exec.calls}")

    fail_exec = _SampleStepExecutor(fail_event=True)
    fail_runner = ColdTurnRunner(
        TurnEngine(fail_exec),
        on_bootstrap_check=lambda st: st.push_closeable("boot", lambda: fail_exec.calls.append("close:boot")),
    )
    bad_scope = TurnScope("cold_t2", TurnKind.COLD, CancellationToken())
    bad_rep = fail_runner.execute_leased_turn("beta", scope=bad_scope, fallback_task="demo.primary")
    check(bad_rep.fatal_event_error is not None, "Fatal event error not surfaced")
    check("close:boot" in fail_exec.calls, "ColdTurnRunner failed to close bootstrap closer")


class _RpcProbeHandler(InboundCallHandler):
    def __init__(self) -> None:
        self.call_started = threading.Event()
        self.allow_finish = threading.Event()
        self.saw_peer_cancel = threading.Event()

    def on_call(
        self,
        _stream_id: int,
        payload: dict[str, object],
        ack_accepted: Callable[[], bool],
        emit_progress: Callable[[dict[str, object]], None],
        peer_cancel_token: CancellationToken,
    ) -> tuple[bool, dict[str, object]]:
        _ = ack_accepted()
        self.call_started.set()
        mode = str(payload.get("mode", "fast"))
        emit_progress({"phase": mode})
        if mode == "hold":
            self.allow_finish.wait(timeout=4.0)
        elif mode == "wait_cancel":
            if peer_cancel_token.wait(timeout_sec=3.0):
                self.saw_peer_cancel.set()
            return (False, {"cancelled": True})
        return (True, {"echo": payload.get("val")})

    def on_control(self, kind: FrameKind, payload: dict[str, object]) -> dict[str, object]:
        return {"ok": True, "kind": kind.value, "keys": list(payload.keys())}


def _verify_execution_rpc(tmp_root: Path) -> None:
    check(MAX_FRAME_BYTES == 67108864, f"Unexpected MAX_FRAME_BYTES: {MAX_FRAME_BYTES}")
    rpc_ws = HostPath(tmp_root / "ws_rpc")
    rpc_ws.path.mkdir(parents=True, exist_ok=True)
    probe_handler = _RpcProbeHandler()

    srv = RpcServerListener(rpc_ws, probe_handler, boot_id="boot_rpc_1", auth_token="rpc_secret")
    ep = srv.start()
    cli_ep_ch = None
    try:
        cli_ep_ch = connect_and_handshake(ep, handler=probe_handler, connect_timeout_sec=2.0)
        check(cli_ep_ch is not None and cli_ep_ch.ping(timeout_ms=2000), "RpcServerListener handshake/ping failed")
    finally:
        if cli_ep_ch is not None:
            cli_ep_ch.close()
        srv.close_all()

    hs_sock = bind_loopback_ephemeral()
    bad_cli: Optional[socket.socket] = None
    accepted_conn: Optional[socket.socket] = None
    try:
        hs_addr = hs_sock.getsockname()
        bad_cli = socket.create_connection((str(hs_addr[0]), int(hs_addr[1])), timeout=2.0)
        bad_cli.sendall(struct.pack(">I", 65537) + b"{}")
        accepted_conn, _addr = hs_sock.accept()
        accepted_ch = accept_worker_handshake(
            accepted_conn,
            expected_auth_token="rpc_secret",
            boot_id="boot_hs",
            handler=probe_handler,
            expected_workspace_root=rpc_ws,
        )
        check(accepted_ch is None, "Pre-auth oversized frame must be rejected")
    finally:
        for sock_obj in (accepted_conn, bad_cli, hs_sock):
            if sock_obj is not None:
                try:
                    sock_obj.close()
                except OSError:
                    pass

    left_sock, right_sock = socket.socketpair()
    cli_ch: Optional[MultiplexedChannel] = None
    srv_ch: Optional[MultiplexedChannel] = None
    try:
        cli_ch = MultiplexedChannel(left_sock, is_initiator=True, handler=probe_handler, max_frame_bytes=512)
        srv_ch = MultiplexedChannel(right_sock, is_initiator=False, handler=probe_handler, max_frame_bytes=512)
        if left_sock.family in (socket.AF_INET, socket.AF_INET6):
            nodelay_val = left_sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
            check(nodelay_val != 0, f"TCP_NODELAY not enabled on MultiplexedChannel: {nodelay_val}")

        big_out = cli_ch.call({"mode": "fast", "val": "x" * 1024})
        check(
            (not big_out.was_accepted) and big_out.error_code == ErrorCode.PAYLOAD_TOO_LARGE,
            f"Oversized payload should fail PAYLOAD_TOO_LARGE: {big_out}",
        )

        pre_cancel = CancellationToken()
        pre_cancel.cancel(reason="pre_aborted")
        unsent_out = cli_ch.call({"mode": "fast", "val": 1}, cancel_token=pre_cancel)
        check(
            (not unsent_out.was_accepted) and unsent_out.error_code == ErrorCode.TASK_CANCELLED,
            f"Pre-cancelled call should never be accepted: {unsent_out}",
        )

        probe_handler.call_started.clear()
        hold_res: list[object] = []

        def _run_hold() -> None:
            hold_res.append(cli_ch.call({"mode": "hold", "val": 99}))

        hold_thr = threading.Thread(target=_run_hold, daemon=True)
        hold_thr.start()
        check(probe_handler.call_started.wait(timeout=2.0), "Hold call did not start")
        srv_ch.close_when_idle()
        check(not srv_ch.is_closed, "close_when_idle must keep retiring channel alive while call in-flight")
        probe_handler.allow_finish.set()
        hold_thr.join(timeout=3.0)
        check(bool(hold_res) and srv_ch.wait_until_closed(timeout_sec=3.0), "Retiring channel failed to drain and close")
    finally:
        if cli_ch is not None:
            cli_ch.close()
        if srv_ch is not None:
            srv_ch.close()
        for raw_s in (left_sock, right_sock):
            try:
                raw_s.close()
            except OSError:
                pass

    c_left, c_right = socket.socketpair()
    cancel_cli: Optional[MultiplexedChannel] = None
    cancel_srv: Optional[MultiplexedChannel] = None
    try:
        probe_handler.call_started.clear()
        probe_handler.saw_peer_cancel.clear()
        cancel_cli = MultiplexedChannel(c_left, is_initiator=True, handler=probe_handler)
        cancel_srv = MultiplexedChannel(c_right, is_initiator=False, handler=probe_handler)
        live_tok = CancellationToken()
        progress_seen = threading.Event()

        def _trigger_cancel() -> None:
            if progress_seen.wait(timeout=2.0):
                live_tok.cancel(reason="abort_in_flight")

        canceller = threading.Thread(target=_trigger_cancel, daemon=True)
        canceller.start()
        in_flight_out = cancel_cli.call(
            {"mode": "wait_cancel"},
            on_progress=lambda _p: progress_seen.set(),
            cancel_token=live_tok,
        )
        canceller.join(timeout=2.0)
        check(in_flight_out.was_accepted and probe_handler.saw_peer_cancel.is_set(), "Accepted cancel failed to propagate")
    finally:
        if cancel_cli is not None:
            cancel_cli.close()
        if cancel_srv is not None:
            cancel_srv.close()
        for raw_s in (c_left, c_right):
            try:
                raw_s.close()
            except OSError:
                pass


def _verify_worker_pool_hot_fast_path(base_root: Path) -> None:
    from core.execution.runtime.worker_pool import (
        HotWorkerPool,
        PoolHostCallbacks,
        WorkerCallSpec,
        _compute_group_desc_fingerprint,
        tier1_group_key_for,
    )
    from core.execution.runtime.wire import (
        ModuleSdkCatalogEntry,
        WorkerCallbackContext,
        WorkerCommandEnvelope,
        WorkerCommandKind,
    )
    # 2. HotWorkerPool._ensure_worker uses consistent sdk_catalog and zero full SHA-256 rehash on hot RPC
    ws_wp = base_root / "wp_fast_path"
    dep_dir = ws_wp / ".modules" / "dep_a"
    con_dir = ws_wp / ".modules" / "con_b"
    dep_dir.mkdir(parents=True, exist_ok=True)
    con_dir.mkdir(parents=True, exist_ok=True)
    (dep_dir / "sdk.py").write_text("VER = 'v1'\n", encoding="utf-8")
    (con_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from yscb.dep_a.sdk import VER\n\n"
        "class ConB(Module):\n"
        "    id = 'con_b'\n"
        "    @task(name='ping')\n"
        "    def ping(self, ctx: TaskContext) -> str:\n"
        "        _ = (self, ctx)\n"
        "        return VER\n\n"
        "def create_module():\n"
        "    return ConB().to_yscb_module()\n",
        encoding="utf-8",
    )
    con_desc = ModuleDescriptor(
        module_id=ModuleId("con_b"),
        module_dir=HostPath(con_dir),
        venv_group="grp_wp_fast",
        venv_python=HostPath(sys.executable),
        declared_tasks=(TaskRouteSpec(task_id=TaskId("con_b.ping"), exposure=TaskExposure.SDK_ONLY),),
        direct_dependencies=(ModuleId("dep_a"),),
    )
    sdk_cat = (ModuleSdkCatalogEntry(module_id=ModuleId("dep_a"), module_dir=HostPath(dep_dir)),)

    class _NoopCb(InboundCallHandler):
        def on_call(self, stream_id, payload, ack_accepted, emit_progress, peer_cancel_token):
            _ = (stream_id, payload, ack_accepted, emit_progress, peer_cancel_token)
            return (True, {"ok": True})

    fp_calls: list[int] = []
    orig_fp = _compute_group_desc_fingerprint

    def _spy_fp(descs, cat=()):
        fp_calls.append(len(cat))
        return orig_fp(descs, cat)

    pool = HotWorkerPool(
        HostPath(ws_wp),
        _NoopCb(),
        host_callbacks=PoolHostCallbacks(resolve_sdk_catalog=lambda: sdk_cat),
        cache_dir=HostPath(ws_wp / ".cache"),
    )
    try:
        cb_ctx = WorkerCallbackContext(
            propagation=CallPropagationContext(turn_id="t1"),
            caller_cwd=HostPath(ws_wp),
            caller_env={},
        )
        spec = WorkerCallSpec(
            group_descriptors=(con_desc,),
            command=WorkerCommandEnvelope(
                action=WorkerCommandKind.RUN_STEP,
                task_id=TaskId("con_b.ping"),
                caller_cwd=HostPath(ws_wp),
                callback_context=cb_ctx,
            ),
            timeout_ms=10000,
        )
        with unittest.mock.patch("core.execution.runtime.worker_pool._compute_group_desc_fingerprint", side_effect=_spy_fp):
            out1, _ = pool.call_worker_with_guard(spec)
            check(out1.error_code is None and out1.result_payload is not None, f"First hot worker call failed: {out1}")
            check(fp_calls == [1], f"Expected single sdk_catalog fingerprint on boot: {fp_calls}")
            fp_calls.clear()
            for _ in range(3):
                out_hot, _ = pool.call_worker_with_guard(spec)
                check(out_hot.error_code is None and out_hot.result_payload is not None, f"Hot call failed: {out_hot}")
            check(fp_calls == [], f"Expected zero full-module SHA-256 fingerprint calls on hot RPC, got {fp_calls}")
            # Epoch bump + upstream SDK edit triggers single recompute with sdk_catalog and respawn
            (dep_dir / "sdk.py").write_text("VER = 'v2'\n", encoding="utf-8")
            pool.bump_groups_epoch(frozenset({ModuleId("con_b")}), (con_desc,))
            out2, _ = pool.call_worker_with_guard(spec)
            check(out2.error_code is None and out2.result_payload is not None, f"Post-bump call failed: {out2}")
            check(fp_calls == [1], f"Expected single sdk_catalog recompute after epoch bump: {fp_calls}")
            check(out2.result_payload.get("raw_output") == "v2", f"Expected respawned worker to see VER='v2': {out2.result_payload}")
            _ = tier1_group_key_for(con_desc)
    finally:
        pool.prepare_lifo_shutdown(grace_ms=500)
        pool.collect_lifo_shutdown_diagnostics()




def _verify_runtime_caller_env_allowlist() -> None:
    from core.execution.runtime.cli_contracts import _ALLOWED_ENV_EXACT
    from core.foundation import PRIVATE_ENV_PREFIX, TEST_SANDBOX_ENV_KEY, TREE_ID_ENV_KEY

    check(WORKER_AUTH_ENV_KEY.startswith(PRIVATE_ENV_PREFIX), "WORKER_AUTH_ENV_KEY must carry PRIVATE_ENV_PREFIX")
    check("YSCB_AGENT_MODEL" in _ALLOWED_ENV_EXACT, "YSCB_AGENT_MODEL missing from _ALLOWED_ENV_EXACT")
    san = sanitize_caller_env(
        {
            WORKER_AUTH_ENV_KEY: "forged_auth",
            WORKER_AUTH_ENV_KEY.lower(): "forged_lower",
            TREE_ID_ENV_KEY: "forged_tree",
            TEST_SANDBOX_ENV_KEY: "1",
            f"{PRIVATE_ENV_PREFIX}INJECTED": "blocked",
            "YSCB_LOCALE": "en,zh",
            "YSCB_OFFLINE": "1",
            "YSCB_AGENT_MODEL": "gemini-2.5-pro",
            "UNLISTED_RANDOM_VAR": "dropped",
        }
    )
    check(
        san == {"YSCB_LOCALE": "en,zh", "YSCB_OFFLINE": "1", "YSCB_AGENT_MODEL": "gemini-2.5-pro"},
        f"sanitize_caller_env leak: {san}",
    )


class TestExecutionCore(LogicalTestFixture):
    """Logical unit tests for core.execution subsystems."""

    def test_event_and_lifecycle(self) -> None:
        _verify_event_and_lifecycle(self.temp_dir)

    def test_execution_rpc(self) -> None:
        _verify_execution_rpc(self.temp_dir)

    def test_worker_pool_hot_fast_path(self) -> None:
        _verify_worker_pool_hot_fast_path(self.temp_dir)

    def test_runtime_caller_env_allowlist(self) -> None:
        _verify_runtime_caller_env_allowlist()

    def test_inspect_spawn_probe_readonly_and_offline_boot_catchup(self) -> None:
        from core.execution.daemon import REAP_THRESHOLD, WorkspaceDaemon, DaemonWatcherConfig, inspect_spawn_probe, record_spawn
        from core.execution.daemon.spawn_probe import is_reaping_env

        cache_dir = self.temp_dir / "probe_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_hp = HostPath(cache_dir)
        self.assertEqual(inspect_spawn_probe(cache_hp), (False, 0))
        record_spawn(cache_hp, 999999)
        self.assertEqual(inspect_spawn_probe(cache_hp), (False, 0))
        for _ in range(REAP_THRESHOLD):
            record_spawn(cache_hp, 999999)
            _ = is_reaping_env(cache_hp, daemon_active=False)
        paused, cnt = inspect_spawn_probe(cache_hp)
        self.assertTrue(paused)
        self.assertGreaterEqual(cnt, REAP_THRESHOLD)

        ws_root = self.temp_dir / "fp_ws"
        cfg_dir = ws_root / "config" / "demo"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cfg_dir / "config.project.json"
        cfg_file.write_text(json.dumps({"k": 1}), encoding="utf-8")
        fp_cache = ws_root / ".cache"
        fp_cache.mkdir(parents=True, exist_ok=True)
        wcfg = DaemonWatcherConfig(
            config_watch_roots=(HostPath(ws_root / "config"),),
            enable_offline_boot_catchup=True,
        )
        dummy = object.__new__(WorkspaceDaemon)
        dummy._workspace_root = HostPath(ws_root)
        dummy._cache_dir = HostPath(fp_cache)
        dummy._watch_cfg = wcfg
        self.assertTrue(dummy._check_and_update_offline_sync_fp())
        self.assertFalse(dummy._check_and_update_offline_sync_fp())
        cfg_file.write_text(json.dumps({"k": 2}), encoding="utf-8")
        self.assertTrue(dummy._check_and_update_offline_sync_fp())
        self.assertFalse(dummy._check_and_update_offline_sync_fp())

    def test_coordinator_release_promotes_waiter_even_on_os_lock_release_error(self) -> None:
        from core.execution.runtime.coordinator import ResourceAcquireSpec, ResourceCoordinator

        ws = self.temp_dir / "coord_release_ws"
        cache_dir = ws / ".cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        coord = ResourceCoordinator(workspace_root=HostPath(ws), cache_dir=HostPath(cache_dir), is_daemon_host=False)
        spec_a = ResourceAcquireSpec(
            resource_key="shared_res",
            mode=ConcurrencyMode.SERIALIZE,
            priority=ExecutionPriority.FOREGROUND,
            turn_id="turn_a",
            call_stack=((HostPath(ws), TaskId("demo.a")),),
            cancel_token=CancellationToken(),
            timeout_ms=5000,
        )
        spec_b = ResourceAcquireSpec(
            resource_key="shared_res",
            mode=ConcurrencyMode.SERIALIZE,
            priority=ExecutionPriority.FOREGROUND,
            turn_id="turn_b",
            call_stack=((HostPath(ws), TaskId("demo.b")),),
            cancel_token=CancellationToken(),
            timeout_ms=5000,
        )
        entered_a = threading.Event()
        release_a = threading.Event()
        waiter_acquired = threading.Event()
        errors: list[BaseException] = []

        def _run_a() -> None:
            orig_release = FileLock.release
            failed_once = [False]

            def _failing_release(self_lk: FileLock) -> None:
                if not failed_once[0]:
                    failed_once[0] = True
                    orig_release(self_lk)
                    raise OSError("simulated release failure")
                orig_release(self_lk)

            try:
                with mock.patch.object(FileLock, "release", _failing_release):
                    coord.execute(spec_a, lambda _p, _t: (entered_a.set(), release_a.wait(timeout=5.0)))
            except OSError:
                pass
            except BaseException as exc:
                errors.append(exc)

        def _run_b() -> None:
            try:
                coord.execute(spec_b, lambda _p, _t: waiter_acquired.set())
            except BaseException as exc:
                errors.append(exc)

        th_a = threading.Thread(target=_run_a, daemon=True)
        th_b = threading.Thread(target=_run_b, daemon=True)
        th_a.start()
        check(entered_a.wait(timeout=3.0), f"Holder A never entered critical section: errors={errors}")
        th_b.start()
        bucket = coord._get_bucket("shared_res", spec_a.call_stack)
        dl = time.monotonic() + 3.0
        while time.monotonic() < dl:
            with bucket.cond:
                if bucket.waiters:
                    break
            time.sleep(0.01)
        release_a.set()
        check(waiter_acquired.wait(timeout=4.0), "Waiter B deadlocked after holder A FileLock.release raised OSError")
        th_a.join(timeout=3.0)
        th_b.join(timeout=3.0)
        check(not errors, f"Unexpected errors in coordinator test: {errors}")

    def test_cold_event_turn_enforces_op_lock_before_reentry_lock(self) -> None:
        from core.execution.runtime.gates import ColdInstallerLockManager

        ws = self.temp_dir / "cold_gate_order_ws"
        cache_dir = ws / ".cache"
        (cache_dir / "locks").mkdir(parents=True, exist_ok=True)
        mgr = ColdInstallerLockManager(HostPath(ws), HostPath(cache_dir), TurnEngine(lambda _req: None), lambda: None)

        op_lock_held = threading.Event()
        release_op_lock = threading.Event()
        release_first = threading.Event()
        second_entered = threading.Event()
        second_shared_refs: list[int] = []
        errors: list[BaseException] = []
        lock_key = mgr._lock_scope_key("shared_turn")
        tok = CancellationToken()

        def _turn1() -> None:
            def _body() -> TurnExecutionReport:
                cur_lease = mgr.leases[lock_key]
                with cur_lease.op_lock:
                    op_lock_held.set()
                    release_op_lock.wait(timeout=5.0)
                release_first.wait(timeout=5.0)
                return TurnExecutionReport("shared_turn", StepExecutionResult(ok=True, outcome=None))

            try:
                mgr.run_cold_event_turn(TurnScope(turn_id="shared_turn", kind=TurnKind.COLD, cancel_token=tok), _body)
            except BaseException as exc:
                errors.append(exc)

        def _turn2() -> None:
            def _body() -> TurnExecutionReport:
                cur_lease = mgr.leases[lock_key]
                second_shared_refs.append(cur_lease.shared_refs)
                second_entered.set()
                return TurnExecutionReport("shared_turn", StepExecutionResult(ok=True, outcome=None))

            try:
                mgr.run_cold_event_turn(TurnScope(turn_id="shared_turn", kind=TurnKind.COLD, cancel_token=tok), _body)
            except BaseException as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_turn1, name="first-cold-turn", daemon=True)
        t2 = threading.Thread(target=_turn2, name="second-cold-turn", daemon=True)
        t1.start()
        check(op_lock_held.wait(timeout=3.0), "First cold event turn did not acquire lease op_lock")
        t2.start()
        time.sleep(0.08)
        cur_lease = mgr.leases.get(lock_key)
        check(
            cur_lease is not None and cur_lease.shared_refs == 1 and not second_entered.is_set(),
            f"Second cold event turn bypassed cur.op_lock before incrementing shared_refs: refs={getattr(cur_lease, 'shared_refs', None)}",
        )
        release_op_lock.set()
        check(second_entered.wait(timeout=4.0), "Second cold event turn did not proceed after op_lock release")
        release_first.set()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)
        check(not errors, f"Unexpected errors in cold event turn test: {errors}")
        check(second_shared_refs == [2], f"Expected shared_refs == 2 while both cold turns active: {second_shared_refs}")
        check(not mgr.leases, f"Expected all cold leases released after turns complete: {mgr.leases}")

    def test_worker_signal_transport_lost_annotation(self) -> None:
        import signal
        from core.execution.rpc import RemoteCallOutcome
        from core.execution.runtime.worker_handle import annotate_transport_lost_outcome

        class _FakeProc:
            def __init__(self, rc: int) -> None:
                self._rc = rc

            def poll(self) -> int:
                return self._rc

        class _FakeHandle:
            def __init__(self, rc: int) -> None:
                self.proc_tree = _FakeProc(rc)

        lost = RemoteCallOutcome(
            was_accepted=True,
            transport_lost=True,
            error_code=ErrorCode.TRANSPORT_LOST,
            error_message="Peer socket closed before CALL_RESULT.",
        )
        sig_num = -int(signal.SIGBUS) if hasattr(signal, "SIGBUS") else -9
        annotated = annotate_transport_lost_outcome(_FakeHandle(sig_num), lost)  # type: ignore[arg-type]
        check("worker exited with code" in (annotated.error_message or ""), f"Missing exit code annotation: {annotated}")
        if hasattr(signal, "SIGBUS"):
            check("SIGBUS" in (annotated.error_message or ""), f"Missing SIGBUS label: {annotated}")
        ok_out = RemoteCallOutcome(was_accepted=True, transport_lost=False, error_message="ok")
        check(annotate_transport_lost_outcome(_FakeHandle(sig_num), ok_out) is ok_out)

    def test_worker_pool_single_fingerprint_reuse_and_toctou_consistency(self) -> None:
        from core.execution.runtime.wire import (
            ModuleSdkCatalogEntry,
            WorkerCallbackContext,
            WorkerCommandEnvelope,
            WorkerCommandKind,
        )
        from core.execution.runtime.worker_pool import (
            HotWorkerPool,
            PoolHostCallbacks,
            WorkerCallSpec,
            _compute_group_desc_fingerprint,
            _compute_group_meta_fingerprint,
            tier1_group_key_for,
        )

        ws_root = self.temp_dir / "wp_single_fp"
        dep_dir = ws_root / ".modules" / "dep_a"
        good_dir = ws_root / ".modules" / "good_m"
        bad_dir = ws_root / ".modules" / "bad_m"
        for d in (dep_dir, good_dir, bad_dir):
            d.mkdir(parents=True, exist_ok=True)
        (dep_dir / "sdk.py").write_text("VER = 'v1'\n", encoding="utf-8")
        (good_dir / "module_entry.py").write_text(
            "from core.surface.sdk import Module, TaskContext, task\n"
            "from yscb.dep_a.sdk import VER\n\n"
            "class GoodM(Module):\n"
            "    id = 'good_m'\n"
            "    @task(name='ping')\n"
            "    def ping(self, ctx: TaskContext) -> str:\n"
            "        _ = (self, ctx)\n"
            "        return VER\n\n"
            "def create_module():\n"
            "    return GoodM().to_yscb_module()\n",
            encoding="utf-8",
        )
        (bad_dir / "module_entry.py").write_text(
            "import os\n"
            "from core.surface.sdk import Module\n\n"
            "class BadM(Module):\n"
            "    id = 'bad_m'\n"
            "    def on_init(self, ctx) -> None:\n"
            "        _ = (self, ctx)\n"
            "        os._exit(2)\n\n"
            "def create_module():\n"
            "    return BadM().to_yscb_module()\n",
            encoding="utf-8",
        )
        good_desc = ModuleDescriptor(
            module_id=ModuleId("good_m"),
            module_dir=HostPath(good_dir),
            venv_group="grp_single_fp",
            venv_python=HostPath(sys.executable),
            eager_warmup=True,
            declared_tasks=(TaskRouteSpec(task_id=TaskId("good_m.ping"), exposure=TaskExposure.SDK_ONLY),),
            direct_dependencies=(ModuleId("dep_a"),),
        )
        bad_desc = ModuleDescriptor(
            module_id=ModuleId("bad_m"),
            module_dir=HostPath(bad_dir),
            venv_group="grp_single_fp",
            venv_python=HostPath(sys.executable),
            eager_warmup=True,
        )
        sdk_cat = (ModuleSdkCatalogEntry(module_id=ModuleId("dep_a"), module_dir=HostPath(dep_dir)),)

        class _NoopCb(InboundCallHandler):
            def on_call(self, stream_id, payload, ack_accepted, emit_progress, peer_cancel_token):
                _ = (stream_id, payload, ack_accepted, emit_progress, peer_cancel_token)
                return (True, {"ok": True})

        degraded: set[ModuleId] = set()
        fp_results: list[str] = []
        orig_fp = _compute_group_desc_fingerprint

        def _spy_fp(descs, cat=()):
            fp = orig_fp(descs, cat)
            fp_results.append(fp)
            if len(fp_results) == 1:
                # Simulate on-disk change between flight fingerprint and worker spawn
                (dep_dir / "sdk.py").write_text("VER = 'v1_mutated'\n", encoding="utf-8")
            return fp

        pool = HotWorkerPool(
            HostPath(ws_root),
            _NoopCb(),
            host_callbacks=PoolHostCallbacks(
                resolve_sdk_catalog=lambda: sdk_cat,
                is_module_degraded=lambda m: m in degraded,
                on_module_crashed=lambda m, _err: degraded.add(m),
            ),
            cache_dir=HostPath(ws_root / ".cache"),
        )
        try:
            cb_ctx = WorkerCallbackContext(
                propagation=CallPropagationContext(turn_id="t_fp"),
                caller_cwd=HostPath(ws_root),
                caller_env={},
            )
            spec = WorkerCallSpec(
                group_descriptors=(good_desc, bad_desc),
                command=WorkerCommandEnvelope(
                    action=WorkerCommandKind.RUN_STEP,
                    task_id=TaskId("good_m.ping"),
                    caller_cwd=HostPath(ws_root),
                    callback_context=cb_ctx,
                ),
                timeout_ms=15000,
                forbid_retiring_wait=True,
            )
            gkey = tier1_group_key_for(good_desc)
            with unittest.mock.patch(
                "core.execution.runtime.worker_pool._compute_group_desc_fingerprint",
                side_effect=_spy_fp,
            ):
                out1, _ = pool.call_worker_with_guard(spec)
                check(out1.error_code is None and out1.result_payload is not None, f"Boot+isolation call failed: {out1}")
                check(len(fp_results) == 1, f"Expected single fingerprint scan across boot+isolation respawn, got {len(fp_results)}")
                check(ModuleId("bad_m") in degraded, f"Expected poison-pill module isolated as degraded: {degraded}")
                committed = pool._workers.get(gkey)
                expected_meta = _compute_group_meta_fingerprint((good_desc, bad_desc), sdk_cat)
                check(committed is not None and committed.boot_fingerprint == fp_results[0], "Committed boot_fingerprint must match flight target_fp")
                check(committed.boot_meta_key == expected_meta, "Committed boot_meta_key must match flight target_meta")
                pool.bump_groups_epoch(frozenset({ModuleId("good_m")}), (good_desc, bad_desc))
                out2, _ = pool.call_worker_with_guard(
                    WorkerCallSpec(
                        group_descriptors=(good_desc, bad_desc),
                        command=spec.command,
                        timeout_ms=15000,
                    )
                )
                check(out2.error_code is None and out2.result_payload is not None, f"Post-bump call failed: {out2}")
                check(len(fp_results) == 2, f"Expected exactly one recompute after epoch bump, got {len(fp_results)}")
                check(fp_results[1] != fp_results[0], "Post-bump fingerprint should reflect mutated sdk.py")
                check(out2.result_payload.get("raw_output") == "v1_mutated", f"Expected respawned worker output 'v1_mutated': {out2.result_payload}")
                committed2 = pool._workers.get(gkey)
                check(committed2 is not None and committed2.boot_fingerprint == fp_results[1], "Respawned boot_fingerprint must match updated target_fp")
        finally:
            pool.prepare_lifo_shutdown(grace_ms=500)
            pool.collect_lifo_shutdown_diagnostics()
