"""Surface CLI observability profiler, spaces, greenfield migrate, and dx E2E suite."""

from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field, replace
from enum import Enum
import gc
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec
import io
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import threading
import time
from types import ModuleType
from typing import Annotated, Generic, Literal, Mapping, Optional, Sequence, TypeVar
import unittest.mock
import zipfile

from dev.testing import e2e_test, test_timeout

from core.execution.daemon import query_daemon_control
from core.execution.lifecycle import ContainerState
from core.execution.rpc import FrameKind, probe_daemon_endpoint
from core.execution.runtime import (
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DispatchMode,
    InvokeRequest,
    ModuleDescriptor,
    ProtectedModuleLoader,
    SecurityTier,
    TaskContext,
    TaskExposure,
    TaskOutcome,
    bind_locale_getter_dialect,
    build_workspace_module_services_factory,
    lookup_cold_workspace_dialect,
    lookup_cold_workspace_dialect_state,
)
from core.filesystem.fs import FileLock, atomic_write_json
from core.filesystem.space import SpaceDiffBatch, SpaceSpec
from core.foundation import (
    DataclassCodec,
    EnvHash,
    ErrorCode,
    EventId,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    ProfilerSession,
    ProgressEvent,
    SemVer4,
    SemanticUri,
    SpaceId,
    TaskId,
    YscbError,
)
from core.metadata.config import ConfigStore
from core.metadata.contributes import (
    discover_installed_manifests_map,
    is_control_plane_reserved_path,
)
from core.packaging.env import EnvGarbageCollector, EnvSpec, ImmutableVenvPool
from core.packaging.installer import DeploymentReport, PackageRequest, ProviderClient, UpgradeTransition
from core.surface.bootstrap import (
    ClearDynamicSpaceInput,
    ConfigGetInput,
    ConfigSetInput,
    CoreSystemModule,
    SetDynamicSpaceInput,
    SpaceAckCursorInput,
    SpaceScanInput,
    SystemResultView,
    TasksListInput,
    WorkspaceKernel,
    WorkspaceKernelFactory,
)
from core.surface.cli import (
    ApprovalTokenStore,
    CallerMode,
    CliOptionSpec,
    CliRouteKind,
    GlobalCliFlags,
    HelpRenderer,
    IndexedTaskEntry,
    ModuleTasksIndex,
    WorkspaceTasksIndexCache,
    build_cli_command_tree,
    compile_tasks_index,
    detect_caller_environment,
    evaluate_security_gate,
    extract_global_flags,
    format_canonical_cli_command,
    main as cli_main,
    render_task_help,
    resolve_cli_invocation,
)
from core.surface.sdk import (
    Arg,
    ExitCodeProvider,
    HumanRenderable,
    MigrationRequest,
    Module,
    ModuleEnv,
    Option,
    TaskGroup,
    on_migrate,
    periodic,
    task,
)
from core.surface.sdk.advanced import (
    InMemoryModule,
    YscbClient,
    format_output,
)
from _e2e_fixture import _OrphanAwareE2EFixture
from _e2e_harness import stop_daemon_cleanly
from _paths import CORE_SRC_ROOT, CORE_V2_ROOT, LAUNCHER_2_0_PATH
from _unit_helpers import (
    check,
    expect_yscb_code,
    init_minimal_workspace as _init_minimal_workspace,
    log,
    subprocess_creationflags,
    unlink_dir_symlink,
)
from _cli_e2e_helpers import (
    _MockTtyInput,
    _MockTtyOutput,
    _build_sanitized_subproc_env,
    _package_core_release_zip,
    _package_demo_module_zip,
    _pkg_simple_module_zip,
    _readline_subproc_with_timeout,
    _run_gated_cli_two_step,
    _run_gated_cli_two_step_expect_fail,
    _run_yscb_subproc,
    _terminate_and_close_subproc,
    load_launcher_module,
)


def run_cli_obs_and_greenfield_group(suite_dir: Path) -> None:
    """Run observability profiler, ctx.spaces, greenfield migrate/secret, Tier 1 presentation, spoof, and dx E2E checks."""
    suite_dir.mkdir(parents=True, exist_ok=True)
    boot_prov = suite_dir / "obs_releases"
    _ = _package_core_release_zip(boot_prov, "2.0.0.0", status="active")
    wheel_house_dir = suite_dir / "obs_wheels"
    wheel_house_dir.mkdir(parents=True, exist_ok=True)
    whl_path = wheel_house_dir / "dummy_dial_pkg-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as wf:
        wf.writestr("dummy_dial_pkg/__init__.py", "MARKER = 1\n")
        wf.writestr(
            "dummy_dial_pkg-1.0.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: dummy-dial-pkg\nVersion: 1.0.0\n",
        )
        wf.writestr(
            "dummy_dial_pkg-1.0.0.dist-info/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        wf.writestr("dummy_dial_pkg-1.0.0.dist-info/RECORD", "")
    wheel_house_hp = HostPath(wheel_house_dir)
    _verify_observability_profiler_and_fast_daemon_boot(suite_dir, boot_prov, wheel_house_hp)
    _verify_ctx_spaces_tier0_and_tier1_e2e(suite_dir, boot_prov, wheel_house_hp)
    _verify_greenfield_migrate_and_secret_e2e(suite_dir, boot_prov)
    _verify_greenfield_warm_tier1_presentation_e2e(suite_dir, boot_prov, wheel_house_hp)
    _verify_agent_ci_spoof_fast_hot_and_uri_masking(suite_dir, boot_prov)
    _verify_dx_schema_env_cursor_and_lifecycle_events_e2e(suite_dir, wheel_house_hp)



def _collect_profiler_tree_names(node: Mapping[str, object]) -> set[str]:
    names: set[str] = set()
    raw_name = node.get("name")
    if isinstance(raw_name, str) and raw_name:
        names.add(raw_name)
    raw_children = node.get("children")
    if isinstance(raw_children, list):
        for ch in raw_children:
            if isinstance(ch, Mapping):
                names.update(_collect_profiler_tree_names(ch))
    return names



def _verify_cli_profile_flags_and_pre_dispatch_redaction(obs_base: Path, prov_dir: Path) -> None:
    empty_ws = obs_base / "uninit_empty_ws"
    empty_ws.mkdir(parents=True, exist_ok=True)
    for empty_argv in (["--profile", "--help"], ["--profile"]):
        cp_empty = _run_yscb_subproc(
            empty_ws,
            empty_argv,
            script_override=LAUNCHER_2_0_PATH,
        )
        check(
            cp_empty.returncode == 0 and list(empty_ws.iterdir()) == [],
            f"Uninitialized workspace {empty_argv} must exit 0 with 0 disk writes: rc={cp_empty.returncode} files={list(empty_ws.iterdir())} err={cp_empty.stderr!r}",
        )

    ws_prof = obs_base / "cli_prof_ws"
    ws_prof.mkdir(parents=True, exist_ok=True)
    cp_init = _run_yscb_subproc(ws_prof, ["init", f"--provider={prov_dir}", "--json"])
    check(cp_init.returncode == 0, f"cli_prof_ws init failed: {cp_init.stdout} {cp_init.stderr}")
    logs_dir = ws_prof / ".yscb" / ".cache" / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)

    for help_argv in (["--help"], ["--profile", "--help"], ["status", "--profile", "-h"]):
        cp_h = _run_yscb_subproc(ws_prof, help_argv)
        check(cp_h.returncode == 0, f"Help command {help_argv} failed: {cp_h.stderr}")
    check(not logs_dir.exists(), f"Cold --help must produce 0 flight-log writes, found {logs_dir}")

    cp_prof = _run_yscb_subproc(ws_prof, ["status", "--profile", "--json", "--cold"])
    check(cp_prof.returncode == 0, f"status --profile --json --cold failed: {cp_prof.stdout} {cp_prof.stderr}")
    prof_doc = json.loads(cp_prof.stdout)
    check(prof_doc.get("ok") is True, f"Expected pure JSON stdout on --profile --json: {prof_doc}")
    check(
        "Bootstrap" in cp_prof.stderr and "Launcher" in cp_prof.stderr and "Total ms" in cp_prof.stderr and "Self ms" in cp_prof.stderr and "core.status" in cp_prof.stderr,
        f"Expected ImTK profiler waterfall tree on stderr: {cp_prof.stderr!r}",
    )

    cp_pmem = _run_yscb_subproc(ws_prof, ["status", "--profile-mem", "--json", "--cold"])
    check(cp_pmem.returncode == 0, f"status --profile-mem --json --cold failed: {cp_pmem.stdout} {cp_pmem.stderr}")
    pmem_doc = json.loads(cp_pmem.stdout)
    check(pmem_doc.get("ok") is True, f"Expected pure JSON stdout on --profile-mem --json: {pmem_doc}")
    check(
        "Alloc KB" in cp_pmem.stderr and "Bootstrap" in cp_pmem.stderr and "Launcher" in cp_pmem.stderr,
        f"Expected Alloc KB column in --profile-mem stderr output: {cp_pmem.stderr!r}",
    )

    cp_env_mem = _run_yscb_subproc(
        ws_prof,
        ["status", "--json", "--cold"],
        extra_env={"YSCB_PROFILE_MEM": "1"},
    )
    check(cp_env_mem.returncode == 0 and json.loads(cp_env_mem.stdout).get("ok") is True)
    check("Total ms" not in cp_env_mem.stderr, f"YSCB_PROFILE_MEM=1 alone must not print tree to stderr: {cp_env_mem.stderr!r}")

    perf_files = sorted((logs_dir / "perf").glob("*.jsonl"))
    check(len(perf_files) == 1, f"Expected perf flight log file, got {perf_files}")
    perf_rows = [json.loads(ln) for ln in perf_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
    check(
        sum(1 for r in perf_rows if r.get("task_id") == "core.status" and r.get("mem_tracked") is True) >= 2,
        f"Expected --profile-mem and YSCB_PROFILE_MEM=1 traces with mem_tracked=True: {perf_rows}",
    )

    if logs_dir.exists():
        shutil.rmtree(logs_dir)
    cp_sec_fail = _run_yscb_subproc(ws_prof, ["remove", "demo", "--approve=secret_tok_999", "--json", "--cold"])
    check(cp_sec_fail.returncode == 4, f"Expected security gate failure (4), got {cp_sec_fail.returncode}")
    cp_parse_fail = _run_yscb_subproc(
        ws_prof,
        ["config", "set", "core", "api_token", "supersecretvalue123", "--unknown-flag", "--json", "--cold"],
    )
    check(cp_parse_fail.returncode == 2, f"Expected parse failure (2), got {cp_parse_fail.returncode}")

    red_daily_files = sorted((logs_dir / "daily").glob("*.jsonl"))
    red_perf_files = sorted((logs_dir / "perf").glob("*.jsonl"))
    check(len(red_daily_files) == 1 and len(red_perf_files) == 1, "Expected daily and perf logs on pre-dispatch errors")
    red_daily_txt = red_daily_files[0].read_text(encoding="utf-8")
    red_perf_txt = red_perf_files[0].read_text(encoding="utf-8")
    for raw_secret in ("secret_tok_999", "supersecretvalue123"):
        check(raw_secret not in red_daily_txt, f"Raw secret {raw_secret!r} leaked into daily log!")
        check(raw_secret not in red_perf_txt, f"Raw secret {raw_secret!r} leaked into perf log!")
    check("[REDACTED]" in red_perf_txt, f"Expected [REDACTED] marker in perf log: {red_perf_txt}")
    red_daily_rows = [json.loads(ln) for ln in red_daily_txt.splitlines() if ln.strip()]
    red_perf_rows = [json.loads(ln) for ln in red_perf_txt.splitlines() if ln.strip()]
    check(
        len(red_perf_rows) == 2 and all(r.get("ok") is False for r in red_perf_rows),
        f"Expected strictly 2 failed perf records for 2 pre-dispatch failures: {red_perf_rows}",
    )
    check(
        sum(1 for r in red_daily_rows if r.get("kind") == "IN") == 2
        and sum(1 for r in red_daily_rows if r.get("kind") == "OUT" and r.get("ok") is False) == 2,
        f"Expected strictly 2 IN and 2 failed OUT daily records: {red_daily_rows}",
    )



def _setup_t1obs_workspace(obs_base: Path, prov_dir: Path, wheel_house_hp: HostPath) -> tuple[Path, Path]:
    ws_obs = obs_base / "three_proc_obs_ws"
    ws_obs.mkdir(parents=True, exist_ok=True)
    cp_init = _run_yscb_subproc(ws_obs, ["init", f"--provider={prov_dir}", "--json"])
    check(cp_init.returncode == 0, f"three_proc_obs_ws init failed: {cp_init.stdout} {cp_init.stderr}")
    obs_root = ws_obs / ".yscb"
    t1_dir = obs_root / ".modules" / "t1obs"
    t1_dir.mkdir(parents=True, exist_ok=True)
    (t1_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "t1obs",
                "version": "1.0.0.0",
                "description": "Tier 1 observability probe module",
                "venv_group": "obs_t1_grp",
                "pip_dependencies": {"dummy-dial-pkg": "==1.0.0"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (t1_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n\n"
        "class T1ObsMod(Module):\n"
        "    id = 't1obs'\n"
        "    @task(cli=('trace-work',), name='trace_work', summary='Emit Tier 1 spans and warning alert')\n"
        "    def trace_work(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        with ctx.profiler.scope('WorkerPhase'):\n"
        "            ctx.logger.info('t1_info_event', fields={'step': 1})\n"
        "            with ctx.profiler.scope_relative('InnerCalc'):\n"
        "                ctx.logger.warning('t1_warn_alert', fields={'code': 'W42'})\n"
        "        return {'status': 'traced'}\n\n"
        "def create_module():\n"
        "    return T1ObsMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    host_cfg_p = ws_obs / "yscb.config.json"
    host_cfg = json.loads(host_cfg_p.read_text(encoding="utf-8"))
    host_cfg["installed_modules"]["t1obs"] = {
        "version": "1.0.0.0",
        "provider": "local",
        "installed_at": "2026-11-25T00:00:00Z",
    }
    host_cfg_p.write_text(json.dumps(host_cfg, indent=2), encoding="utf-8")

    obs_host_hp = HostPath(ws_obs)
    obs_root_hp = HostPath(obs_root)
    obs_pool = ImmutableVenvPool(yscb_root=obs_root_hp, cache_dir=HostPath(obs_root / ".cache"))
    mfs_map = discover_installed_manifests_map(obs_root_hp)
    grp_specs = ImmutableVenvPool.resolve_group_specs(tuple(mfs_map.values()))
    obs_pool.ensure_env(grp_specs[ModuleId("t1obs")], offline=True, wheel_cache_dir=wheel_house_hp)
    idx_k = WorkspaceKernelFactory.create(obs_host_hp, obs_root_hp, force_cold=True)
    try:
        idx_k.ensure_installed_tasks_indices((ModuleId("t1obs"),))
        idx_k.rebuild_tasks_index_cache()
    finally:
        idx_k.close()
    return (ws_obs, obs_root)



def _verify_single_kernel_fast_daemon_boot(ws_obs: Path, obs_root: Path) -> None:
    obs_host_hp = HostPath(ws_obs)
    obs_root_hp = HostPath(obs_root)
    cache_hp = HostPath(obs_root / ".cache")
    logs_dir = obs_root / ".cache" / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)

    init_modes: list[bool] = []
    init_lock = threading.Lock()
    orig_init = WorkspaceKernel.__init__

    def _counting_init(self: WorkspaceKernel, *args: object, **kwargs: object) -> None:
        with init_lock:
            init_modes.append(bool(kwargs.get("is_daemon_host", False)))
        orig_init(self, *args, **kwargs)

    stop_done = threading.Event()
    sup_out = _MockTtyOutput(is_tty=False)
    sup_err = _MockTtyOutput(is_tty=False)

    def _stop_when_ready() -> None:
        dl = time.monotonic() + 15.0
        while time.monotonic() < dl:
            if probe_daemon_endpoint(cache_hp, obs_root_hp) is not None and bool(sup_out.getvalue()):
                _ = query_daemon_control(cache_hp, obs_root_hp, FrameKind.CONTROL_STOP, {"force": False}, timeout_ms=5000)
                stop_done.set()
                return
            time.sleep(0.05)

    WorkspaceKernel.__init__ = _counting_init
    stopper = threading.Thread(target=_stop_when_ready, daemon=True)
    stopper.start()
    try:
        rc_sup = cli_main(
            ["daemon", "start", "--supervisor", "--json"],
            host_dir=obs_host_hp,
            yscb_root=obs_root_hp,
            env={"YSCB_CALLER_MODE": "agent", "YSCB_OFFLINE": "1", "YSCB_NO_UPDATE_CHECK": "1"},
            stdin_stream=_MockTtyInput(is_tty=False),
            stdout_stream=sup_out,
            stderr_stream=sup_err,
            builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
            install_signal_guard=False,
        )
    finally:
        WorkspaceKernel.__init__ = orig_init
        stopper.join(timeout=5.0)
        stop_daemon_cleanly(obs_root_hp)

    check(stop_done.is_set(), "Timed out waiting for fast foreground daemon to become ready")
    check(rc_sup == 0, f"Expected fast supervisor boot exit 0, got {rc_sup}: out={sup_out.getvalue()!r} err={sup_err.getvalue()!r}")
    check(
        init_modes == [True],
        f"Foreground daemon start must instantiate WorkspaceKernel EXACTLY ONCE (is_daemon_host=True), got {init_modes}",
    )



def _verify_three_process_observability_e2e(ws_obs: Path, obs_root: Path) -> None:
    logs_dir = obs_root / ".cache" / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)
    try:
        cp_start = _run_yscb_subproc(ws_obs, ["daemon", "start", "-d", "--json"])
        check(
            cp_start.returncode == 0 and json.loads(cp_start.stdout).get("value", {}).get("data", {}).get("online") is True,
            f"Background daemon start failed: rc={cp_start.returncode} out={cp_start.stdout!r} err={cp_start.stderr!r}",
        )
        ep_doc = json.loads((obs_root / ".cache" / "daemon" / "daemon.json").read_text(encoding="utf-8"))
        live_boot_id = str(ep_doc["boot_id"])
        check(bool(live_boot_id), f"Expected non-empty daemon boot_id in {ep_doc}")

        cp_t1 = _run_yscb_subproc(ws_obs, ["t1obs", "trace-work", "--profile", "--json"])
        check(cp_t1.returncode == 0, f"t1obs trace-work failed: rc={cp_t1.returncode} out={cp_t1.stdout!r} err={cp_t1.stderr!r}")
        t1_doc = json.loads(cp_t1.stdout)
        check(
            t1_doc.get("ok") is True and t1_doc.get("executed_hot") is True and t1_doc.get("value") == {"status": "traced"},
            f"Expected pure hot JSON outcome for t1obs.trace_work: {t1_doc}",
        )
        check(
            "Bootstrap" in cp_t1.stderr and "Launcher" in cp_t1.stderr and "WorkerPhase" in cp_t1.stderr and "InnerCalc" in cp_t1.stderr,
            f"Expected merged 3-process ImTK tree on stderr: {cp_t1.stderr!r}",
        )

        # Verify YscbClient -> Hot Daemon single-owner write matrix (no duplicate daily/perf writes)
        with YscbClient.connect(HostPath(obs_root)) as sdk_hot_cli:
            sdk_hot_out = sdk_hot_cli.call("t1obs.trace_work")
            check(
                sdk_hot_out.ok and sdk_hot_out.executed_hot and sdk_hot_out.value == {"status": "traced"},
                f"Expected hot YscbClient call ok: {sdk_hot_out}",
            )

        # Verify nested active profiler mounts remote daemon subtree inside active scope without double-counting
        nested_prof = ProfilerSession("NestedRpcRoot", track_memory=False)
        nested_k = WorkspaceKernelFactory.create(HostPath(ws_obs), HostPath(obs_root), force_cold=False)
        try:
            with nested_prof.scope("OuterParent"):
                nested_out = nested_k.dispatcher.invoke(
                    InvokeRequest(
                        task_id=TaskId("t1obs.trace_work"),
                        raw_input={},
                        workspace_root=HostPath(obs_root),
                        caller_cwd=HostPath(ws_obs),
                        routing_policy=ClientRoutingPolicy.AUTO_NO_SPAWN,
                        external_flight_owner=True,
                        active_profiler=nested_prof,
                    )
                )
            check(nested_out.ok and nested_out.executed_hot, f"Expected nested hot RPC ok: {nested_out}")
        finally:
            nested_k.close()
        nested_snap = nested_prof.snapshot()
        top_names = {c.name for c in nested_snap.children}
        check(
            top_names == {"OuterParent"},
            f"Nested RPC subtree must mount under OuterParent rather than leaking Root/Runtime/RpcCall: {top_names}",
        )
        outer_node = nested_snap.children[0]
        outer_names = _collect_profiler_tree_names(DataclassCodec.encode_object(outer_node))
        check(
            {"Runtime", "RpcCall", "WorkerPhase", "InnerCalc"}.issubset(outer_names),
            f"Expected nested RPC daemon+worker spans inside OuterParent: {sorted(outer_names)}",
        )
        check(
            nested_snap.total_ms <= outer_node.total_ms + 1.0,
            f"Nested RPC merge must not double-count wall time: root={nested_snap.total_ms} outer={outer_node.total_ms}",
        )

        cp_stop = _run_yscb_subproc(ws_obs, ["daemon", "stop", "--json"])
        check(cp_stop.returncode == 0, f"daemon stop failed: {cp_stop.stdout} {cp_stop.stderr}")
    finally:
        stop_daemon_cleanly(HostPath(obs_root))

    daily_files = sorted((logs_dir / "daily").glob("*.jsonl"))
    perf_files = sorted((logs_dir / "perf").glob("*.jsonl"))
    daemon_files = sorted((logs_dir / "daemon").glob("daemon_*.jsonl"))
    mod_log_p = logs_dir / "modules" / "t1obs.jsonl"
    check(len(daily_files) == 1 and len(perf_files) == 1, f"Missing daily/perf logs: {daily_files} / {perf_files}")
    check(len(daemon_files) >= 1 and mod_log_p.is_file(), f"Missing daemon/module logs: {daemon_files} / {mod_log_p}")

    daily_rows = [json.loads(ln) for ln in daily_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
    perf_rows = [json.loads(ln) for ln in perf_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
    daemon_rows = [json.loads(ln) for df in daemon_files for ln in df.read_text(encoding="utf-8").splitlines() if ln.strip()]
    mod_rows = [json.loads(ln) for ln in mod_log_p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    t1_perf = [r for r in perf_rows if r.get("task_id") == "t1obs.trace_work"]
    check(
        len(t1_perf) == 2,
        f"Expected strictly 2 perf traces (1 CLI hot + 1 YscbClient hot, 0 daemon duplicates), got {len(t1_perf)}: {t1_perf}",
    )
    cli_t1_perf = [r for r in t1_perf if r.get("caller_mode") != "sdk"]
    sdk_t1_perf = [r for r in t1_perf if r.get("caller_mode") == "sdk"]
    check(len(cli_t1_perf) == 1 and len(sdk_t1_perf) == 1, f"Expected 1 CLI + 1 SDK perf trace: {t1_perf}")
    trace_id = str(cli_t1_perf[0]["trace_id"])
    sdk_trace_id = str(sdk_t1_perf[0]["trace_id"])
    check(bool(trace_id) and cli_t1_perf[0].get("daemon_boot_id") == live_boot_id and cli_t1_perf[0].get("executed_hot") is True)
    sdk_tr_daily = [r for r in daily_rows if r.get("trace_id") == sdk_trace_id]
    check(
        sum(1 for r in sdk_tr_daily if r.get("kind") == "IN") == 1
        and sum(1 for r in sdk_tr_daily if r.get("kind") == "OUT" and r.get("ok") is True) == 1,
        f"YscbClient->Hot Daemon must emit strictly 1 IN and 1 OUT in daily/ for trace_id={sdk_trace_id}: {sdk_tr_daily}",
    )
    tree_names = _collect_profiler_tree_names(cli_t1_perf[0]["profiler_tree"])
    check(
        {"Bootstrap", "Launcher", "WorkerPhase", "InnerCalc"}.issubset(tree_names),
        f"Expected CLI + Daemon + Tier 1 spans merged into single perf profiler_tree, got {sorted(tree_names)}",
    )
    check(
        any(r.get("task_id") == "daemon.boot" and r.get("daemon_boot_id") == live_boot_id and r.get("ok") is True for r in perf_rows),
        f"Expected daemon.boot trace in perf log for boot_id={live_boot_id}",
    )

    tr_daily = [r for r in daily_rows if r.get("trace_id") == trace_id]
    check(
        sum(1 for r in tr_daily if r.get("kind") == "IN") == 1
        and sum(1 for r in tr_daily if r.get("kind") == "OUT" and r.get("ok") is True) == 1,
        f"Single-owner matrix must emit strictly 1 IN and 1 OUT in daily/ for trace_id={trace_id}: {tr_daily}",
    )
    check(
        any(
            r.get("kind") == "ALERT"
            and r.get("daemon_boot_id") == live_boot_id
            and "t1_warn_alert" in str(r.get("message", ""))
            for r in tr_daily
        ),
        f"Expected Tier 1 WARNING to bubble as ALERT into daily/ with matching trace_id & daemon_boot_id: {tr_daily}",
    )
    check(
        any(r.get("event") == "ready" and r.get("daemon_boot_id") == live_boot_id for r in daemon_rows)
        and any(r.get("event") == "rpc_done" and r.get("trace_id") == trace_id and r.get("daemon_boot_id") == live_boot_id for r in daemon_rows),
        f"Expected daemon lifecycle + rpc_done for trace_id={trace_id}: {daemon_rows}",
    )
    check(
        any(r.get("trace_id") == trace_id and r.get("daemon_boot_id") == live_boot_id and "t1_info_event" in json.dumps(r) for r in mod_rows)
        and any(r.get("trace_id") == trace_id and r.get("daemon_boot_id") == live_boot_id and "t1_warn_alert" in json.dumps(r) for r in mod_rows),
        f"Expected modules/t1obs.jsonl stamped with matching trace_id & daemon_boot_id: {mod_rows}",
    )



def _verify_lazy_proxy_gates_and_sandbox_env_overrides(ws_obs: Path, obs_root: Path) -> None:
    lazy_cases: tuple[tuple[str, InvokeRequest, ErrorCode], ...] = (
        (
            "allow_conditional=False",
            InvokeRequest(
                task_id=TaskId("core.daemon.start"),
                raw_input={"supervisor": True},
                workspace_root=HostPath(obs_root),
                caller_cwd=HostPath(ws_obs),
                allow_conditional=False,
            ),
            ErrorCode.SECURITY_GATED,
        ),
        (
            "DaemonStartInput schema validation",
            InvokeRequest(
                task_id=TaskId("core.daemon.start"),
                raw_input={"supervisor": True, "unexpected_key": 1},
                workspace_root=HostPath(obs_root),
                caller_cwd=HostPath(ws_obs),
                allow_conditional=True,
            ),
            ErrorCode.CODEC_VALIDATION_FAILED,
        ),
        (
            "in_event_chain=True",
            InvokeRequest(
                task_id=TaskId("core.daemon.start"),
                raw_input={"supervisor": True},
                workspace_root=HostPath(obs_root),
                caller_cwd=HostPath(ws_obs),
                allow_conditional=True,
                propagation=CallPropagationContext(in_event_chain=True),
            ),
            ErrorCode.SECURITY_GATED,
        ),
        (
            "from_hot_container=True",
            InvokeRequest(
                task_id=TaskId("core.daemon.start"),
                raw_input={"supervisor": True},
                workspace_root=HostPath(obs_root),
                caller_cwd=HostPath(ws_obs),
                allow_conditional=True,
                propagation=CallPropagationContext(from_hot_container=True),
            ),
            ErrorCode.COLD_DISPATCH_FORBIDDEN,
        ),
        (
            "STRICT_HOT COLD_ONLY",
            InvokeRequest(
                task_id=TaskId("core.daemon.start"),
                raw_input={"supervisor": True},
                workspace_root=HostPath(obs_root),
                caller_cwd=HostPath(ws_obs),
                allow_conditional=True,
                routing_policy=ClientRoutingPolicy.STRICT_HOT,
            ),
            ErrorCode.COLD_DISPATCH_FORBIDDEN,
        ),
    )
    for case_label, req_case, expected_code in lazy_cases:
        lazy_sess = WorkspaceKernelFactory.open_cli_session(HostPath(ws_obs), HostPath(obs_root), force_cold=True)
        try:
            disp_proxy = lazy_sess.dispatcher
            check(
                type(disp_proxy).__name__ == "_LazyCliDispatcherProxy",
                f"Expected unmaterialized _LazyCliDispatcherProxy for {case_label}, got {type(disp_proxy).__name__}",
            )
            case_out = disp_proxy.invoke(req_case)
            check(
                not case_out.ok and case_out.error is not None and case_out.error.code == expected_code,
                f"Lazy daemon fast path must not bypass {case_label} gate (expected {expected_code}): {case_out}",
            )
        finally:
            lazy_sess.close()

    logs_dir = obs_root / ".cache" / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)
    sdk_probe_code = (
        "import sys\n"
        "from core.foundation import HostPath\n"
        "from core.surface.sdk.advanced import YscbClient\n"
        "with YscbClient(HostPath(sys.argv[1])) as cli:\n"
        "    out = cli.call('t1obs.trace_work', force_cold=True)\n"
        "    if not out.ok:\n"
        "        raise SystemExit(str(out))\n"
    )
    legacy_sbx_env = _build_sanitized_subproc_env(
        caller_mode=None,
        extra_env={"PYTHONPATH": str(CORE_SRC_ROOT), "YSCB_TEST_SANDBOX": "1"},
    )
    legacy_sbx_env.pop("_YSCB_TEST_SANDBOX", None)
    legacy_sbx_env.pop("_YSCB_FORCE_FLIGHT_LOGS", None)
    cp_sbx = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", "-c", sdk_probe_code, str(obs_root)],
        cwd=str(ws_obs),
        env=legacy_sbx_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    check(cp_sbx.returncode == 0, f"Legacy sandbox SDK probe failed: rc={cp_sbx.returncode} err={cp_sbx.stderr!r}")
    check(
        not (logs_dir / "daily").exists() and not (logs_dir / "perf").exists(),
        f"Legacy YSCB_TEST_SANDBOX=1 must suppress SDK/Kernel daily/perf flight logs: {list(logs_dir.rglob('*')) if logs_dir.exists() else []}",
    )

    force_env = _build_sanitized_subproc_env(
        caller_mode=None,
        extra_env={
            "PYTHONPATH": str(CORE_SRC_ROOT),
            "_YSCB_TEST_SANDBOX": "1",
            "_YSCB_FORCE_FLIGHT_LOGS": "1",
        },
    )
    cp_force = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", "-c", sdk_probe_code, str(obs_root)],
        cwd=str(ws_obs),
        env=force_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    check(cp_force.returncode == 0, f"Force-flight-logs SDK probe failed: rc={cp_force.returncode} err={cp_force.stderr!r}")
    check(
        bool(list((logs_dir / "daily").glob("*.jsonl"))) and bool(list((logs_dir / "perf").glob("*.jsonl"))),
        f"_YSCB_FORCE_FLIGHT_LOGS=1 must override _YSCB_TEST_SANDBOX=1 for SDK/Kernel flight logs",
    )



def _verify_observability_profiler_and_fast_daemon_boot(
    suite_dir: Path,
    prov_dir: Path,
    wheel_house_hp: HostPath,
) -> None:
    obs_base = suite_dir / "obs_profiler_e2e"
    obs_base.mkdir(parents=True, exist_ok=True)
    _verify_cli_profile_flags_and_pre_dispatch_redaction(obs_base, prov_dir)
    ws_obs, obs_root = _setup_t1obs_workspace(obs_base, prov_dir, wheel_house_hp)
    _verify_single_kernel_fast_daemon_boot(ws_obs, obs_root)
    _verify_three_process_observability_e2e(ws_obs, obs_root)
    _verify_lazy_proxy_gates_and_sandbox_env_overrides(ws_obs, obs_root)



def _verify_ctx_spaces_tier0_and_tier1_e2e(
    suite_dir: Path,
    prov_dir: Path,
    wheel_house_hp: HostPath,
) -> None:
    sp_ws = suite_dir / "ctx_spaces_tier0_tier1_ws"
    sp_ws.mkdir(parents=True, exist_ok=True)
    cp_init = _run_yscb_subproc(sp_ws, ["init", f"--provider={prov_dir}", "--json"])
    check(cp_init.returncode == 0, f"ctx_spaces ws init failed: {cp_init.stdout} {cp_init.stderr}")
    (sp_ws / "docs").mkdir(parents=True, exist_ok=True)
    (sp_ws / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (sp_ws / "docs" / "skip.txt").write_text("skip\n", encoding="utf-8")
    sp_root = sp_ws / ".yscb"

    def _build_mod_src(mod_id: str) -> str:
        return (
            "from core.surface.sdk import (\n"
            "    ErrorCode, Module, SPACE_UPDATED_EVENT, SemanticUri, SpaceId, SpaceSpec,\n"
            "    SpaceUpdatedEventPayload, TaskContext, YscbError, on_event, task,\n"
            ")\n\n"
            "class SpaceProbeMod(Module):\n"
            f"    id = {mod_id!r}\n"
            "    def __init__(self) -> None:\n"
            "        self.ev_hits: int = 0\n"
            "    @on_event(SPACE_UPDATED_EVENT)\n"
            "    def on_space_ev(self, ctx: TaskContext) -> None:\n"
            "        prev = int(ctx.vfs.read_text('cache://@/ev_hits.txt')) if ctx.vfs.exists('cache://@/ev_hits.txt') else 0\n"
            "        ctx.vfs.write_text('cache://@/ev_hits.txt', str(prev + 1))\n"
            "    @task(cli=('probe',), name='probe', summary='Exercise ctx.spaces and resolve_uri')\n"
            "    def probe(self, ctx: TaskContext) -> dict[str, object]:\n"
            "        resolved = ctx.resolve_uri('./docs/guide.md')\n"
            "        sid = SpaceId(ctx.module_id.value, 'docs')\n"
            "        spec = SpaceSpec(space_id=sid, entries=(SemanticUri('project', 'docs'),), include=('*.md',))\n"
            "        changed = ctx.spaces.set_dynamic('docs', spec)\n"
            "        listed = ctx.spaces.list_spaces(owner=ctx.module_id.value)\n"
            "        files = ctx.spaces.list_files(sid, pattern='*.md')\n"
            "        scanned = ctx.spaces.scan(sid)\n"
            "        st = ctx.spaces.status(sid)\n"
            "        diff1 = ctx.spaces.diff(sid)\n"
            "        acked = ctx.spaces.ack_cursor(diff1)\n"
            "        diff2 = ctx.spaces.diff(sid)\n"
            "        sp_uri = ctx.spaces.resolve_uri(sid, 'docs/guide.md')\n"
            "        sp_txt = ctx.vfs.read_text(sp_uri).strip()\n"
            "        matched_uri = [str(s) for s in ctx.spaces.match_spaces(sp_uri)]\n"
            "        matched_rel = [str(s) for s in ctx.spaces.match_spaces('./docs/guide.md')]\n"
            "        denied_core_code = ''\n"
            "        try:\n"
            "            ctx.spaces.match_spaces('yscb://.modules/core/manifest.json')\n"
            "        except YscbError as exc:\n"
            "            denied_core_code = exc.detail.code.value\n"
            "        denied_st_code = ''\n"
            "        try:\n"
            "            ctx.spaces.match_spaces('storage.local://core/space/state.db')\n"
            "        except YscbError as exc:\n"
            "            denied_st_code = exc.detail.code.value\n"
            "        denied_cfg_code = ''\n"
            "        try:\n"
            "            ctx.spaces.match_spaces('config.local://other/config.local.json')\n"
            "        except YscbError as exc:\n"
            "            denied_cfg_code = exc.detail.code.value\n"
            "        missing_code = ''\n"
            "        try:\n"
            "            ctx.spaces.status('noowner/nospace')\n"
            "        except YscbError as exc:\n"
            "            missing_code = exc.detail.code.value\n"
            "        bad_owner_code = ''\n"
            "        try:\n"
            "            ctx.spaces.set_dynamic('bad', SpaceSpec(SpaceId('other', 'bad'), entries=(SemanticUri('project', 'docs'),)))\n"
            "        except YscbError as exc:\n"
            "            bad_owner_code = exc.detail.code.value\n"
            "        cleared = ctx.spaces.clear_dynamic('docs')\n"
            "        return {\n"
            "            'mod': ctx.module_id.value,\n"
            "            'resolved': str(resolved),\n"
            "            'changed': changed,\n"
            "            'listed': [str(s.space_id) for s in listed],\n"
            "            'files': [str(f.rel_path) for f in files],\n"
            "            'scan_cnt': len(scanned),\n"
            "            'gen': st.generation.value,\n"
            "            'diff1_changes': diff1.has_changes,\n"
            "            'acked': acked,\n"
            "            'diff2_changes': diff2.has_changes,\n"
            "            'sp_uri': str(sp_uri),\n"
            "            'sp_txt': sp_txt,\n"
            "            'matched_uri': matched_uri,\n"
            "            'matched_rel': matched_rel,\n"
            "            'denied_core_code': denied_core_code,\n"
            "            'denied_st_code': denied_st_code,\n"
            "            'denied_cfg_code': denied_cfg_code,\n"
            "            'missing_code': missing_code,\n"
            "            'bad_owner_code': bad_owner_code,\n"
            "            'cleared': cleared,\n"
            "            'ev_type': SpaceUpdatedEventPayload.__name__,\n"
            "        }\n"
            "    @task(name='ev_count', summary='Return SPACE_UPDATED_EVENT hits')\n"
            "    def ev_count(self, ctx: TaskContext) -> int:\n"
            "        return int(ctx.vfs.read_text('cache://@/ev_hits.txt')) if ctx.vfs.exists('cache://@/ev_hits.txt') else 0\n"
        )

    host_cfg_p = sp_ws / "yscb.config.json"
    host_cfg = json.loads(host_cfg_p.read_text(encoding="utf-8"))
    for mod_id, is_t1 in (("sp_t0", False), ("sp_t1", True)):
        mdir = sp_root / ".modules" / mod_id
        mdir.mkdir(parents=True, exist_ok=True)
        mf_doc: dict[str, object] = {
            "id": mod_id,
            "version": "1.0.0.0",
            "description": f"SpaceClient probe {mod_id}",
        }
        if is_t1:
            mf_doc["venv_group"] = "sp_t1_grp"
            mf_doc["pip_dependencies"] = {"dummy-dial-pkg": "==1.0.0"}
        (mdir / "manifest.json").write_text(json.dumps(mf_doc, indent=2), encoding="utf-8")
        (mdir / "module_entry.py").write_text(_build_mod_src(mod_id), encoding="utf-8")
        host_cfg["installed_modules"][mod_id] = {
            "version": "1.0.0.0",
            "provider": "local",
            "installed_at": "2026-11-25T00:00:00Z",
        }
    host_cfg_p.write_text(json.dumps(host_cfg, indent=2), encoding="utf-8")

    sp_host_hp = HostPath(sp_ws)
    sp_root_hp = HostPath(sp_root)
    sp_pool = ImmutableVenvPool(yscb_root=sp_root_hp, cache_dir=HostPath(sp_root / ".cache"))
    sp_mfs = discover_installed_manifests_map(sp_root_hp)
    sp_grp_specs = ImmutableVenvPool.resolve_group_specs(tuple(sp_mfs.values()))
    sp_pool.ensure_env(sp_grp_specs[ModuleId("sp_t1")], offline=True, wheel_cache_dir=wheel_house_hp)
    idx_k = WorkspaceKernelFactory.create(sp_host_hp, sp_root_hp, force_cold=True)
    try:
        idx_k.ensure_installed_tasks_indices((ModuleId("sp_t0"), ModuleId("sp_t1")))
        idx_k.rebuild_tasks_index_cache()
    finally:
        idx_k.close()

    with YscbClient(sp_root_hp) as client:
        for mod_id in ("sp_t0", "sp_t1"):
            out = client.call(f"{mod_id}.probe", cwd=sp_host_hp, force_cold=True)
            check(out.ok and isinstance(out.value, dict), f"ctx.spaces E2E failed for {mod_id}: {out}")
            v = out.value
            check(
                v["mod"] == mod_id
                and v["resolved"] == "project://docs/guide.md"
                and v["changed"] is True
                and f"{mod_id}/docs" in v["listed"]
                and list(v["files"]) == ["docs/guide.md"]
                and v["scan_cnt"] == 1
                and int(v["gen"]) >= 1
                and v["diff1_changes"] is True
                and v["acked"] is True
                and v["diff2_changes"] is False
                and v["sp_uri"] == "project://docs/guide.md"
                and v["sp_txt"] == "# Guide"
                and f"{mod_id}/docs" in v["matched_uri"]
                and f"{mod_id}/docs" in v["matched_rel"]
                and v["denied_core_code"] == ErrorCode.ACCESS_DENIED.value
                and v["denied_st_code"] == ErrorCode.ACCESS_DENIED.value
                and v["denied_cfg_code"] == ErrorCode.ACCESS_DENIED.value
                and v["missing_code"] == ErrorCode.SPACE_NOT_FOUND.value
                and v["bad_owner_code"] == ErrorCode.CONFIG_INVALID.value
                and v["cleared"] == 1,
                f"Unexpected ctx.spaces E2E result for {mod_id}: {v}",
            )
        ev_t0 = client.call("sp_t0.ev_count", force_cold=True)
        check(ev_t0.ok and isinstance(ev_t0.value, int) and ev_t0.value >= 1, f"Expected SPACE_UPDATED_EVENT hit: {ev_t0}")



def _verify_greenfield_migrate_and_secret_e2e(suite_dir: Path, _unused_prov: Path) -> None:
    _ = _unused_prov
    gf_base = suite_dir / "greenfield_mig_sec_e2e"
    gf_prov = gf_base / "provider"
    gf_ws = gf_base / "ws"
    gf_ws.mkdir(parents=True, exist_ok=True)
    _ = _package_core_release_zip(gf_prov, "2.0.0.0", status="active")

    dbmig_v1 = (
        "from core.surface.sdk import Module, ModuleEnv, SchemaMigration, TaskContext, task\n\n"
        "class DbMigMod(Module):\n"
        "    id = 'dbmig'\n"
        "    def __init__(self) -> None:\n"
        "        self._db = None\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        "        self._db = env.open_database('state', migrations=(SchemaMigration(1, 'init', ('CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)',)),))\n"
        "        with self._db.write_transaction() as tx:\n"
        "            tx.execute(\"INSERT OR IGNORE INTO kv (k, v) VALUES ('seed', 'v1_row')\")\n"
        "    @task(cli='read', name='read', summary='Read kv')\n"
        "    def read(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        _ = ctx\n"
        "        with self._db.read_snapshot() as snap:\n"
        "            rows = snap.query_all('SELECT k, v FROM kv ORDER BY k')\n"
        "        return {str(r[0]): str(r[1]) for r in rows}\n"
    )
    dbmig_v2_fail = (
        "from core.surface.sdk import MigrationRequest, Module, ModuleEnv, SchemaMigration, TaskContext, on_migrate, task\n\n"
        "class DbMigMod(Module):\n"
        "    id = 'dbmig'\n"
        "    def __init__(self) -> None:\n"
        "        self._db = None\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        "        env.vfs.write_text('cache://@/v2_on_init_ran.txt', 'RAN')\n"
        "        self._db = env.open_database('state', migrations=(\n"
        "            SchemaMigration(1, 'init', ('CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)',)),\n"
        "            SchemaMigration(2, 'v2_col', ('ALTER TABLE kv ADD COLUMN tag TEXT DEFAULT \"v2\"',)),\n"
        "        ))\n"
        "    @on_migrate()\n"
        "    def migrate(self, req: MigrationRequest, ctx: TaskContext) -> None:\n"
        "        _ = req\n"
        "        ctx.vfs.write_bytes('storage.local://@/state.db', b'CORRUPTED_MID_MIGRATE')\n"
        "        raise RuntimeError('MID_MIGRATION_BOOM')\n"
        "    @task(cli='read', name='read', summary='Read kv')\n"
        "    def read(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        _ = ctx\n"
        "        return {'ver': '2.0'}\n"
    )
    dbmig_v2_ok = (
        "from core.surface.sdk import MigrationRequest, Module, ModuleEnv, SchemaMigration, TaskContext, on_migrate, task\n\n"
        "class DbMigMod(Module):\n"
        "    id = 'dbmig'\n"
        "    def __init__(self) -> None:\n"
        "        self._db = None\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        "        self._db = env.open_database('state', migrations=(\n"
        "            SchemaMigration(1, 'init', ('CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)',)),\n"
        "            SchemaMigration(2, 'v2_col', ('ALTER TABLE kv ADD COLUMN tag TEXT DEFAULT \"v2\"',)),\n"
        "        ))\n"
        "    @on_migrate()\n"
        "    def migrate(self, req: MigrationRequest, ctx: TaskContext) -> None:\n"
        "        ctx.vfs.write_text('storage.local://@/mig_done.txt', f'{req.old_version}->{req.new_version}')\n"
        "    @task(cli='read', name='read', summary='Read kv')\n"
        "    def read(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        with self._db.read_snapshot() as snap:\n"
        "            rows = snap.query_all('SELECT k, v, tag FROM kv ORDER BY k')\n"
        "        mig = ctx.vfs.read_text('storage.local://@/mig_done.txt') if ctx.vfs.exists('storage.local://@/mig_done.txt') else ''\n"
        "        return {'seed': f'{rows[0][1]}:{rows[0][2]}', 'mig': mig}\n"
    )
    secmod_src = (
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import Module, TaskContext, secret_field, task\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class SecCfg:\n"
        "    endpoint: str = 'https://default.example'\n"
        "    api_token: str = secret_field(default='')\n\n"
        "class SecMod(Module):\n"
        "    id = 'secmod'\n"
        "    config_type = SecCfg\n"
        "    @task(cli='read-secret', name='read_secret', summary='Read unredacted config')\n"
        "    def read_secret(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        cfg = ctx.load_config(SecCfg)\n"
        "        return {'endpoint': cfg.endpoint, 'api_token': cfg.api_token}\n"
    )
    sec_schema = {
        "type": "object",
        "properties": {
            "endpoint": {"type": "string", "default": "https://default.example"},
            "api_token": {"type": "string", "default": "", "writeOnly": True, "x-yscb-secret": True},
        },
        "additionalProperties": False,
    }
    _pkg_simple_module_zip(gf_prov, "dbmig", "1.0.0.0", dbmig_v1)
    _pkg_simple_module_zip(gf_prov, "dbmig", "1.1.0.0", dbmig_v2_fail)
    _pkg_simple_module_zip(gf_prov, "dbmig", "1.2.0.0", dbmig_v2_ok)
    _pkg_simple_module_zip(gf_prov, "secmod", "1.0.0.0", secmod_src, config_schema=sec_schema)

    check(_run_yscb_subproc(gf_ws, ["init", f"--provider={gf_prov}", "--json"]).returncode == 0)
    _ = _run_gated_cli_two_step(gf_ws, ["install", "dbmig@1.0.0.0", "secmod@1.0.0.0", "--cold"])
    cp_read_v1 = _run_yscb_subproc(gf_ws, ["dbmig", "read", "--json", "--cold"])
    check(cp_read_v1.returncode == 0 and json.loads(cp_read_v1.stdout)["value"] == {"seed": "v1_row"}, f"v1 read failed: {cp_read_v1.stdout}")

    _ = _run_gated_cli_two_step_expect_fail(
        gf_ws,
        ["install", "dbmig@1.1.0.0", "--cold"],
        expected_rc=1,
        expected_code=ErrorCode.BUSINESS_FAILURE.value,
    )
    check(
        not (gf_ws / ".yscb" / ".cache" / "dbmig" / "v2_on_init_ran.txt").exists(),
        "New module on_init() MUST NOT run during @on_migrate!",
    )
    cp_after_rb = _run_yscb_subproc(gf_ws, ["dbmig", "read", "--json", "--cold"])
    check(
        cp_after_rb.returncode == 0 and json.loads(cp_after_rb.stdout)["value"] == {"seed": "v1_row"},
        f"Rollback must restore storage.local/dbmig/ cleanly without SCHEMA_MIGRATION_ERROR: {cp_after_rb.stdout} {cp_after_rb.stderr}",
    )

    _ = _run_gated_cli_two_step(gf_ws, ["install", "dbmig@1.2.0.0", "--cold"])
    cp_v2 = _run_yscb_subproc(gf_ws, ["dbmig", "read", "--json", "--cold"])
    check(
        cp_v2.returncode == 0 and json.loads(cp_v2.stdout)["value"] == {"seed": "v1_row:v2", "mig": "1.0.0.0->1.2.0.0"},
        f"Clean v2 upgrade failed: {cp_v2.stdout} {cp_v2.stderr}",
    )

    cp_set_tok = _run_yscb_subproc(gf_ws, ["config", "set", "secmod", "api_token", '"sk-live-999"', "--local", "--json", "--cold"])
    check(cp_set_tok.returncode == 0 and "sk-live-999" not in cp_set_tok.stdout and "[REDACTED]" in cp_set_tok.stdout)
    cp_set_ep = _run_yscb_subproc(gf_ws, ["config", "set", "secmod", "endpoint", '"https://local.override"', "--local", "--json", "--cold"])
    check(
        cp_set_ep.returncode == 0 and "https://local.override" in cp_set_ep.stdout and "[REDACTED]" not in cp_set_ep.stdout,
        f"Non-secret config.local override should remain visible on config set: {cp_set_ep.stdout}",
    )
    if os.name != "nt":
        loc_f = gf_ws / ".yscb" / "config.local" / "secmod" / "config.local.json"
        check(stat.S_IMODE(loc_f.stat().st_mode) == 0o600, f"Expected 0o600 on config.local.json: {oct(loc_f.stat().st_mode)}")

    cp_get_tok = _run_yscb_subproc(gf_ws, ["config", "get", "secmod", "api_token", "--json", "--cold"])
    check(
        cp_get_tok.returncode == 0 and "sk-live-999" not in cp_get_tok.stdout and "[REDACTED]" in cp_get_tok.stdout,
        f"Secret leaked via config get api_token: {cp_get_tok.stdout}",
    )
    cp_get_ep = _run_yscb_subproc(gf_ws, ["config", "get", "secmod", "endpoint", "--json", "--cold"])
    check(
        cp_get_ep.returncode == 0 and "https://local.override" in cp_get_ep.stdout and "[REDACTED]" not in cp_get_ep.stdout,
        f"Non-secret config.local override should remain visible via config get endpoint: {cp_get_ep.stdout}",
    )
    for cfg_cmd in (
        ["config", "list", "secmod", "--json", "--cold"],
        ["config", "inspect", "secmod", "--json", "--cold"],
    ):
        cp_c = _run_yscb_subproc(gf_ws, cfg_cmd)
        check(
            cp_c.returncode == 0
            and "sk-live-999" not in cp_c.stdout
            and "[REDACTED]" in cp_c.stdout
            and "https://local.override" in cp_c.stdout,
            f"Secret leaked or non-secret config.local missing via {cfg_cmd}: {cp_c.stdout}",
        )
    cp_no_reveal = _run_yscb_subproc(gf_ws, ["config", "get", "secmod", "api_token", "--reveal", "--json", "--cold"])
    check(cp_no_reveal.returncode == 2, f"--reveal must NOT exist on config get: rc={cp_no_reveal.returncode}")

    cp_mod_read = _run_yscb_subproc(gf_ws, ["secmod", "read-secret", "--json", "--cold"])
    check(
        cp_mod_read.returncode == 0
        and json.loads(cp_mod_read.stdout)["value"] == {"endpoint": "https://local.override", "api_token": "sk-live-999"},
        f"ctx.load_config must receive real unredacted secret values: {cp_mod_read.stdout}",
    )



def _verify_greenfield_warm_tier1_presentation_e2e(
    suite_dir: Path,
    prov_dir: Path,
    wheel_house_hp: HostPath,
) -> None:
    ws_dir = suite_dir / "greenfield_t1_pres_e2e"
    ws_dir.mkdir(parents=True, exist_ok=True)
    check(_run_yscb_subproc(ws_dir, ["init", f"--provider={prov_dir}", "--json"]).returncode == 0)
    yscb_root = ws_dir / ".yscb"
    t1_dir = yscb_root / ".modules" / "t1pres"
    t1_dir.mkdir(parents=True, exist_ok=True)
    import_log_path = yscb_root / ".cache" / "t1pres_imports.log"
    (t1_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "t1pres",
                "version": "1.0.0.0",
                "description": "Tier 1 warm presentation probe",
                "venv_group": "t1pres_grp",
                "pip_dependencies": {"dummy-dial-pkg": "==1.0.0"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (t1_dir / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "import os\n"
        "from pathlib import Path\n"
        "from typing import Optional\n"
        "from core.surface.sdk import ExitCodeProvider, HumanRenderable, Module, TaskContext, task\n\n"
        f"_IMP_LOG = Path({str(import_log_path)!r})\n"
        "_IMP_LOG.parent.mkdir(parents=True, exist_ok=True)\n"
        "with _IMP_LOG.open('a', encoding='utf-8') as _f:\n"
        "    _f.write(f'{os.getpid()}\\n')\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class WarmOut(HumanRenderable, ExitCodeProvider):\n"
        "    msg: str\n"
        "    code: int\n"
        "    def render_text(self) -> str:\n"
        "        return f'WARM_T1_RENDER::{self.msg}:{os.getpid()}'\n"
        "    def exit_code(self) -> int:\n"
        "        return self.code\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class BrokenOut(HumanRenderable, ExitCodeProvider):\n"
        "    tag: str\n"
        "    def render_text(self) -> str:\n"
        "        raise RuntimeError('RENDER_CRASH_BOOM')\n"
        "    def exit_code(self) -> int:\n"
        "        return 5\n\n"
        "class T1PresMod(Module):\n"
        "    id = 't1pres'\n"
        "    @task(cli='warn', name='warn', summary='Warm custom render and exit code')\n"
        "    def warn(self, ctx: TaskContext) -> WarmOut:\n"
        "        _ = ctx\n"
        "        return WarmOut(msg='hot_ok', code=3)\n"
        "    @task(cli='boom', name='boom', summary='Crashing render_text')\n"
        "    def boom(self, ctx: TaskContext) -> BrokenOut:\n"
        "        _ = ctx\n"
        "        return BrokenOut(tag='bad')\n"
        "    @task(cli='maybe', name='maybe', summary='Optional ExitCodeProvider returning None')\n"
        "    def maybe(self, ctx: TaskContext) -> Optional[WarmOut]:\n"
        "        _ = ctx\n"
        "        return None\n",
        encoding="utf-8",
    )
    host_cfg_p = ws_dir / "yscb.config.json"
    hcfg = json.loads(host_cfg_p.read_text(encoding="utf-8"))
    hcfg["installed_modules"]["t1pres"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-26T00:00:00Z"}
    host_cfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")

    pool = ImmutableVenvPool(yscb_root=HostPath(yscb_root), cache_dir=HostPath(yscb_root / ".cache"))
    mfs = discover_installed_manifests_map(HostPath(yscb_root))
    grp_specs = ImmutableVenvPool.resolve_group_specs(tuple(mfs.values()))
    pool.ensure_env(grp_specs[ModuleId("t1pres")], offline=True, wheel_cache_dir=wheel_house_hp)
    idx_k = WorkspaceKernelFactory.create(HostPath(ws_dir), HostPath(yscb_root), force_cold=True)
    try:
        idx_k.ensure_installed_tasks_indices((ModuleId("t1pres"),))
        idx_k.rebuild_tasks_index_cache()
    finally:
        idx_k.close()
    if import_log_path.is_file():
        import_log_path.unlink()

    try:
        cp_start = _run_yscb_subproc(ws_dir, ["daemon", "start", "-d", "--json"])
        check(cp_start.returncode == 0, f"Daemon start failed for t1pres: {cp_start.stdout} {cp_start.stderr}")
        cp_j = _run_yscb_subproc(ws_dir, ["t1pres", "warn", "--json"])
        j_doc = json.loads(cp_j.stdout)
        check(
            cp_j.returncode == 3
            and j_doc.get("ok") is True
            and j_doc.get("executed_hot") is True
            and j_doc.get("value") == {"msg": "hot_ok", "code": 3}
            and "rendered_text" not in j_doc
            and "exit_code" not in j_doc,
            f"Warm Tier 1 --json presentation/purity failed (rc={cp_j.returncode}): {j_doc}",
        )
        cp_h = _run_yscb_subproc(ws_dir, ["t1pres", "warn"])
        check(
            cp_h.returncode == 3 and "WARM_T1_RENDER::hot_ok:" in cp_h.stdout,
            f"Warm Tier 1 human presentation failed (rc={cp_h.returncode}): {cp_h.stdout!r} {cp_h.stderr!r}",
        )
        imp_pids = import_log_path.read_text(encoding="utf-8").splitlines()
        check(
            len(imp_pids) == 1,
            f"Warm Tier 1 presentation must reuse the single warm worker (zero cold re-import), got imports={imp_pids}",
        )
        check(
            f"WARM_T1_RENDER::hot_ok:{imp_pids[0]}" in cp_h.stdout,
            f"render_text() must run inside the warm Tier 1 worker PID {imp_pids[0]}: {cp_h.stdout!r}",
        )
        cp_boom_j = _run_yscb_subproc(ws_dir, ["t1pres", "boom", "--json"])
        boom_doc = json.loads(cp_boom_j.stdout)
        check(
            cp_boom_j.returncode != 0
            and boom_doc.get("ok") is False
            and boom_doc.get("error", {}).get("code") == ErrorCode.BUSINESS_FAILURE.value,
            f"Broken render_text must fail explicitly (never silent exit 0): rc={cp_boom_j.returncode} doc={boom_doc}",
        )
        cp_boom_h = _run_yscb_subproc(ws_dir, ["t1pres", "boom"])
        check(cp_boom_h.returncode != 0, f"Broken render_text human mode must exit non-zero: rc={cp_boom_h.returncode}")
        cp_maybe_j = _run_yscb_subproc(ws_dir, ["t1pres", "maybe", "--json"])
        maybe_doc = json.loads(cp_maybe_j.stdout)
        check(
            cp_maybe_j.returncode == 0 and maybe_doc.get("ok") is True and maybe_doc.get("value") is None,
            f"Optional[ExitCodeProvider] returning None must succeed with exit 0 in --json: rc={cp_maybe_j.returncode} doc={maybe_doc}",
        )
        cp_maybe_h = _run_yscb_subproc(ws_dir, ["t1pres", "maybe"])
        check(cp_maybe_h.returncode == 0, f"Optional[ExitCodeProvider] returning None must exit 0 in human mode: rc={cp_maybe_h.returncode}")
    finally:
        _ = _run_yscb_subproc(ws_dir, ["daemon", "stop", "--json"])
        stop_daemon_cleanly(HostPath(yscb_root))



def _verify_agent_ci_spoof_fast_hot_and_uri_masking(suite_dir: Path, prov_dir: Path) -> None:
    ws_dir = suite_dir / "agent_spoof_fast_hot_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    check(_run_yscb_subproc(ws_dir, ["init", f"--provider={prov_dir}", "--json"]).returncode == 0)
    (ws_dir / "README.txt").write_text("hello", encoding="utf-8")
    yscb_root = ws_dir / ".yscb"

    det_spoof = detect_caller_environment(
        env={"CLAUDECODE": "1", "YSCB_CALLER_MODE": "ci", "YSCB_CI_APPROVE_GATED": "1"},
        stdin_stream=_MockTtyInput(is_tty=False),
        stdout_stream=_MockTtyOutput(is_tty=False),
    )
    check(det_spoof.mode == CallerMode.AGENT, f"Agent env spoofing YSCB_CALLER_MODE=ci must stay AGENT: {det_spoof}")

    cp_spoof = _run_yscb_subproc(
        ws_dir,
        ["restore", "--offline", "--json", "--cold"],
        extra_env={"CLAUDECODE": "1", "YSCB_CALLER_MODE": "ci", "YSCB_CI_APPROVE_GATED": "1"},
    )
    check(cp_spoof.returncode == 4, f"Spoofed CI mode inside Agent env must exit 4 on GATED task: {cp_spoof.returncode} {cp_spoof.stdout}")

    core_cfg_f = yscb_root / "config" / "core" / "config.project.json"
    core_cfg_f.parent.mkdir(parents=True, exist_ok=True)
    core_cfg_f.write_text('{"security": {"ci_approve_gated": "false"}}', encoding="utf-8")
    cp_nonbool = _run_yscb_subproc(
        ws_dir,
        ["restore", "--offline", "--json", "--cold"],
        extra_env={"CI": "true", "YSCB_CALLER_MODE": "ci", "YSCB_CI_APPROVE_GATED": "1"},
    )
    nonbool_doc = json.loads(cp_nonbool.stdout)
    check(
        cp_nonbool.returncode == 4
        and nonbool_doc.get("ok") is False
        and isinstance(nonbool_doc.get("error"), dict)
        and nonbool_doc["error"].get("code") == ErrorCode.SECURITY_GATED.value
        and "CI_PIPELINE" in str(nonbool_doc["error"].get("message", "")),
        f"Non-bool security.ci_approve_gated must fail closed with exit 4 and security_gated: rc={cp_nonbool.returncode} doc={nonbool_doc}",
    )
    core_cfg_f.write_text('{"project_root": "./"}', encoding="utf-8")

    cp_bad_opt = _run_yscb_subproc(ws_dir, ["install", "foo", "--provider", "--offline", "--json"])
    check(cp_bad_opt.returncode == 2, f"String option --provider must reject --offline flag value: rc={cp_bad_opt.returncode}")

    cp_ulist = _run_yscb_subproc(ws_dir, ["uri", "list", "--json", "--cold"])
    check(cp_ulist.returncode == 0, f"uri list failed: {cp_ulist.stdout} {cp_ulist.stderr}")
    ulist_items = json.loads(cp_ulist.stdout)["value"]["data"]["schemes"]
    listed_names = {item["scheme"] for item in ulist_items}
    check(
        not ({"config.local", "yscb", "yscb.venv", "snapshot", "module.mirror"} & listed_names)
        and {"yscb.host", "module"} <= listed_names,
        f"Expected same-ws uri list to hide kernel-only/secret schemes and expose yscb.host/module: {listed_names}",
    )
    cfg_entry = next(item for item in ulist_items if item["scheme"] == "config")
    check(isinstance(cfg_entry.get("target_path"), str), f"CLI uri list expected config target_path: {cfg_entry}")

    cp_ucheck = _run_yscb_subproc(ws_dir, ["uri", "check", "--json", "--cold"])
    check(cp_ucheck.returncode == 0, f"uri check failed: {cp_ucheck.stdout}")

    hp_dir = yscb_root / ".modules" / "hotprobe"
    hp_dir.mkdir(parents=True, exist_ok=True)
    (hp_dir / "manifest.json").write_text(
        json.dumps({"id": "hotprobe", "version": "1.0.0.0", "description": "Hot probe"}),
        encoding="utf-8",
    )
    (hp_dir / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import Module, TaskContext, task\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ProbeCfg:\n"
        "    marker: str = 'init'\n\n"
        "class HotProbeMod(Module):\n"
        "    id = 'hotprobe'\n"
        "    @task(cli='ping', name='ping', summary='Read live config marker')\n"
        "    def ping(self, ctx: TaskContext) -> dict[str, object]:\n"
        "        ul = ctx.call('core.uri.list').value\n"
        "        uc = ctx.call('core.uri.check').value\n"
        "        sl = next(x for x in ul['data']['schemes'] if x['scheme'] == 'storage.local')\n"
        "        sc = next(x for x in uc['data']['entries'] if x['scheme'] == 'storage.local')\n"
        "        return {'marker': ctx.load_config(ProbeCfg).marker, 'sl_path': sl['target_path'], 'sc_detail': sc['detail']}\n",
        encoding="utf-8",
    )
    hcfg_p = ws_dir / "yscb.config.json"
    hcfg = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg["installed_modules"]["hotprobe"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-26T00:00:00Z"}
    hcfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")
    idx_k = WorkspaceKernelFactory.create(HostPath(ws_dir), HostPath(yscb_root), force_cold=True)
    try:
        idx_k.ensure_installed_tasks_indices((ModuleId("hotprobe"),))
        idx_k.rebuild_tasks_index_cache()
    finally:
        idx_k.close()

    try:
        check(_run_yscb_subproc(ws_dir, ["daemon", "start", "-d", "--json"]).returncode == 0)
        fast_probe_code = (
            "import sys; "
            "import core.surface.bootstrap as b; "
            "from core.foundation import HostPath; "
            "from core.surface.cli import main; "
            "b.WorkspaceKernel.__init__ = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('COLD_KERNEL_FORBIDDEN')); "
            "raise SystemExit(main(['hotprobe', 'ping', '--profile', '--json'], host_dir=HostPath(sys.argv[1]), yscb_root=HostPath(sys.argv[2])))"
        )
        cp_fast = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", "-c", fast_probe_code, str(ws_dir), str(yscb_root)],
            cwd=str(ws_dir),
            env=_build_sanitized_subproc_env(caller_mode="agent", extra_env={"PYTHONPATH": str(CORE_SRC_ROOT)}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess_creationflags(),
            timeout=30.0,
            check=False,
        )
        fast_doc = json.loads(cp_fast.stdout) if cp_fast.stdout.strip() else {}
        fast_val = fast_doc.get("value") if isinstance(fast_doc, Mapping) else None
        check(
            cp_fast.returncode == 0
            and fast_doc.get("ok") is True
            and fast_doc.get("executed_hot") is True
            and isinstance(fast_val, Mapping)
            and fast_val.get("marker") == "init"
            and isinstance(fast_val.get("sl_path"), str)
            and Path(fast_val["sl_path"]).name == "storage.local"
            and isinstance(fast_val.get("sc_detail"), str)
            and fast_val["sc_detail"].endswith((f"{os.sep}storage.local", "/storage.local"))
            and "DaemonRPC" in cp_fast.stderr,
            f"Fast hot invoke in .yscb layout with --profile failed: rc={cp_fast.returncode} out={cp_fast.stdout!r} err={cp_fast.stderr!r}",
        )
    finally:
        _ = _run_yscb_subproc(ws_dir, ["daemon", "stop", "--json"])
        stop_daemon_cleanly(HostPath(yscb_root))



def _verify_dx_schema_env_cursor_and_lifecycle_events_e2e(suite_dir: Path, wheel_house_hp: HostPath) -> None:
    dx_base = suite_dir / "dx_unlocks_e2e"
    dx_prov = dx_base / "provider"
    dx_ws = dx_base / "ws"
    dx_ws.mkdir(parents=True, exist_ok=True)
    _ = _package_core_release_zip(dx_prov, "2.0.0.0", status="active")

    ev_log = dx_ws / "lifecycle_events.jsonl"
    obs_code = (
        "from dataclasses import dataclass\n"
        "import json\n"
        "from pathlib import Path\n"
        "from core.surface.sdk import (\n"
        "    MODULE_REMOVING_EVENT, WORKSPACE_RELOADED_EVENT, Module, SpaceSpec,\n"
        "    TaskContext, on_event, task,\n"
        ")\n"
        "from core.foundation import ErrorCode, SemanticUri, SpaceId, YscbError\n\n"
        f"_EV_LOG = Path({str(ev_log)!r})\n\n"
        "def _rec(tag: str, val: object) -> None:\n"
        "    with _EV_LOG.open('a', encoding='utf-8') as f:\n"
        "        f.write(json.dumps({'tag': tag, 'val': val}) + '\\n')\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class RemBatch:\n"
        "    mods: tuple[str, ...]\n\n"
        "class ObsMod(Module):\n"
        "    id = 'obsmod'\n"
        "    @on_event(MODULE_REMOVING_EVENT, mapper=lambda b: RemBatch(mods=tuple(m for x in b for m in x.modules)))\n"
        "    def on_rem(self, req: RemBatch, ctx: TaskContext) -> None:\n"
        "        _ = ctx\n"
        "        for m_name in req.mods:\n"
        "            _rec('removing', {'mod': m_name})\n"
        "    @on_event(WORKSPACE_RELOADED_EVENT)\n"
        "    def on_rel(self, ctx: TaskContext) -> None:\n"
        "        _ = ctx\n"
        "        _rec('reloaded', True)\n"
        "    @task(cli='cursor-ops', name='cursor_ops', summary='Test own vs foreign reset_cursor')\n"
        "    def cursor_ops(self, ctx: TaskContext) -> dict[str, int]:\n"
        "        sp = SpaceId('obsmod', 'src')\n"
        "        ctx.spaces.set_dynamic('src', SpaceSpec(space_id=sp, entries=(SemanticUri('project', ''),), include=('*.py',)))\n"
        "        batches = ctx.spaces.scan(sp, force=True)\n"
        "        ctx.spaces.ack_cursor(batches[0], consumer='obsmod:idx')\n"
        "        d1 = ctx.spaces.reset_cursor(sp, consumer='obsmod:idx')\n"
        "        d2 = ctx.spaces.reset_cursor(sp, consumer='obsmod:idx')\n"
        "        denied = False\n"
        "        try:\n"
        "            ctx.spaces.reset_cursor(sp, consumer='foreign:idx')\n"
        "        except YscbError as exc:\n"
        "            denied = exc.detail.code == ErrorCode.ACCESS_DENIED\n"
        "        return {'d1': d1, 'd2': d2, 'denied': 1 if denied else 0}\n"
    )
    _pkg_simple_module_zip(
        dx_prov,
        "obsmod",
        "1.0.0.0",
        obs_code,
        config_schema={"type": "object", "properties": {"depth": {"type": "integer", "default": 3}}},
    )
    _pkg_simple_module_zip(
        dx_prov,
        "tempmod",
        "1.0.0.0",
        "from core.surface.sdk import Module\nclass TempMod(Module):\n    id = 'tempmod'\n",
        pip_dependencies={"dummy-dial-pkg": "==1.0.0"},
        venv_group="dx_t1_grp",
    )

    check(_run_yscb_subproc(dx_ws, ["init", f"--provider={dx_prov}", "--json"]).returncode == 0)
    wheels_dst = dx_ws / ".yscb" / ".cache" / "wheels"
    wheels_dst.mkdir(parents=True, exist_ok=True)
    for whl_f in wheel_house_hp.path.glob("*.whl"):
        shutil.copy2(whl_f, wheels_dst / whl_f.name)

    _ = _run_gated_cli_two_step(dx_ws, ["install", "obsmod@1.0.0.0", "tempmod@1.0.0.0", "--offline", "--cold"])

    cp_sc = _run_yscb_subproc(dx_ws, ["schema", "inspect", "--json", "--cold"])
    sc_mods = json.loads(cp_sc.stdout)["value"]["data"]["modules"]
    check(
        cp_sc.returncode == 0
        and "core" in sc_mods
        and "obsmod" in sc_mods
        and isinstance(sc_mods["obsmod"].get("config_schema"), dict)
        and isinstance(sc_mods["core"].get("contributes_schema"), dict),
        f"schema inspect --json missing expected module schemas: {sc_mods}",
    )

    cp_env = _run_yscb_subproc(dx_ws, ["env", "list", "--json", "--cold"])
    env_rows = json.loads(cp_env.stdout)["value"]["data"]["environments"]
    check(cp_env.returncode == 0 and len(env_rows) >= 1, f"env list expected >= 1 Tier 1 env: {env_rows}")
    check(
        any(
            row.get("active") is True
            and "tempmod" in row.get("bound_modules", [])
            and isinstance(row.get("site_packages_dirs"), list)
            and len(row["site_packages_dirs"]) >= 1
            and isinstance(row.get("site_packages_uris"), list)
            and len(row["site_packages_uris"]) >= 1
            and all(isinstance(u, str) and u.startswith("yscb.venv://") and u.endswith("/site-packages") for u in row["site_packages_uris"])
            for row in env_rows
        ),
        f"env list missing active/bound_modules/site_packages_dirs/site_packages_uris metadata: {env_rows}",
    )

    check(_run_yscb_subproc(dx_ws, ["config", "set", "core", "project_root", '"./"', "--json", "--cold"]).returncode == 0)
    (dx_ws / "sample.py").write_text("x = 1\n", encoding="utf-8")
    cp_cur = _run_yscb_subproc(dx_ws, ["obsmod", "cursor-ops", "--json", "--cold"])
    check(
        cp_cur.returncode == 0 and json.loads(cp_cur.stdout)["value"] == {"d1": 1, "d2": 0, "denied": 1},
        f"ctx.spaces.reset_cursor contract failed: {cp_cur.stdout} {cp_cur.stderr}",
    )

    cp_rep = _run_yscb_subproc(dx_ws, ["env", "repair", "tempmod", "--offline", "--json", "--cold"])
    check(cp_rep.returncode == 0, f"env repair tempmod failed: {cp_rep.stdout} {cp_rep.stderr}")

    hcfg_f = dx_ws / "yscb.config.json"
    hdoc = json.loads(hcfg_f.read_text(encoding="utf-8"))
    del hdoc["installed_modules"]["tempmod"]
    hcfg_f.write_text(json.dumps(hdoc, indent=2), encoding="utf-8")
    _ = _run_gated_cli_two_step(dx_ws, ["restore", "--offline", "--cold"])

    recorded = [json.loads(ln) for ln in ev_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    check(
        any(r["tag"] == "removing" and r["val"]["mod"] == "tempmod" for r in recorded),
        f"restore pruning tempmod must emit MODULE_REMOVING_EVENT: {recorded}",
    )
    check(
        any(r["tag"] == "reloaded" for r in recorded),
        f"env repair must emit WORKSPACE_RELOADED_EVENT: {recorded}",
    )



class TestSurfaceCliE2EObs(_OrphanAwareE2EFixture):
    """Observability profiler, ctx.spaces, greenfield migrate/secret, and dx E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_cli_obs_and_greenfield_group(self) -> None:
        run_cli_obs_and_greenfield_group(self.make_short_temp_dir(prefix="yo_"))
