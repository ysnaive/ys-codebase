"""Surface CLI bootstrap, Tier 1 fd1 isolation, profiler, spaces, and migrate E2E suite."""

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
from core.packaging.env import EnvGarbageCollector, EnvSpec, ImmutableVenvPool, env_resolve_manifest_specs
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


def run_cli_bootstrap_and_obs_group(suite_dir: Path) -> None:
    """Run inline CLI bootstrap, Tier 1 fd1 isolation, profiler, spaces, migrate, and dx E2E checks."""
    suite_dir.mkdir(parents=True, exist_ok=True)
    # Verify option arguments equal to reserved global flags (--json, -h) are preserved as literal values end-to-end
    @dataclass(frozen=True, slots=True)
    class _QueryFilterIn:
        target: Annotated[str, Arg(summary="Target path")]
        query: Annotated[str, Option(short="q", summary="Query string")] = ""

    class _FlagValMod(Module):
        id = "flagval"

        @task(cli="find", name="find", summary="Find matching token")
        def find(self, req: _QueryFilterIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return f"q={req.query}|t={req.target}"

    fv_idx = compile_tasks_index(_FlagValMod)
    fv_ws = suite_dir / "flag_val_ws"
    (fv_ws / ".yscb").mkdir(parents=True, exist_ok=True)
    fv_out_1 = _MockTtyOutput(is_tty=True)
    fv_err_1 = _MockTtyOutput(is_tty=True)
    rc_fv_1 = cli_main(
        ["flagval", "find", "--query", "--json", "src/app.py"],
        host_dir=HostPath(fv_ws),
        yscb_root=HostPath(fv_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=fv_out_1,
        stderr_stream=fv_err_1,
        kernel_factory=lambda h, y, _fc: WorkspaceKernelFactory.create(
            h,
            y,
            is_daemon_host=False,
            force_cold=True,
            extra_modules=(_FlagValMod().to_yscb_module(),),
        ),
        builtin_indices=(fv_idx,),
        install_signal_guard=False,
    )
    check(
        rc_fv_1 == 0 and fv_out_1.getvalue().strip() == "q=--json|t=src/app.py",
        f"Expected --query --json to bind literal --json in human mode: rc={rc_fv_1}, out={fv_out_1.getvalue()!r}, err={fv_err_1.getvalue()!r}",
    )

    fv_out_2 = _MockTtyOutput(is_tty=True)
    rc_fv_2 = cli_main(
        ["flagval", "find", "-q", "-h", "src/app.py", "--json"],
        host_dir=HostPath(fv_ws),
        yscb_root=HostPath(fv_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=fv_out_2,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=lambda h, y, _fc: WorkspaceKernelFactory.create(
            h,
            y,
            is_daemon_host=False,
            force_cold=True,
            extra_modules=(_FlagValMod().to_yscb_module(),),
        ),
        builtin_indices=(fv_idx,),
        install_signal_guard=False,
    )
    check(
        rc_fv_2 == 0 and json.loads(fv_out_2.getvalue()).get("value") == "q=-h|t=src/app.py",
        f"Expected -q -h ... --json to execute task instead of --help: rc={rc_fv_2}, out={fv_out_2.getvalue()!r}",
    )

    # Verify Ctrl+C during interactive security gate prompt returns 130 & structured JSON, single-valued bool Literal[True]/Literal[False] stays required, and TaskGroup cli=() + cli="group" succeeds
    class _SigintTtyInput:
        def isatty(self) -> bool:
            return True

        def readline(self) -> str:
            raise KeyboardInterrupt()

    @dataclass(frozen=True, slots=True)
    class _SingleBoolIn:
        ack: Annotated[Literal[True], Option(short="a", summary="Explicit confirmation")]
        veto: Annotated[Literal[False], Option(short="v", summary="Explicit veto")]

    class _ReusableGroup(TaskGroup):
        @task(cli=(), summary="Default group action")
        def root_act(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "root-ok"

        @task(cli="group", security=SecurityTier.GATED, summary="Subcommand literally named group")
        def sub_group(self, req: _SingleBoolIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return f"ack={req.ack}|veto={req.veto}"

    class _UsersMod(Module):
        id = "users"
        groups = (_ReusableGroup,)

    users_idx = compile_tasks_index(_UsersMod)
    users_tree = build_cli_command_tree((users_idx,))
    sub_node = users_tree.children["users"].children["group"]
    help_txt = HelpRenderer(CallerMode.AGENT).render_node(sub_node)
    check(
        "(required)" in help_txt and "(default: false)" not in help_txt,
        f"Single-valued Literal[True]/Literal[False] options without default must render as required: {help_txt!r}",
    )

    # Missing required Literal[True] option must fail static CLI validation before security gate
    miss_ack_err = _MockTtyOutput(is_tty=True)
    rc_miss_ack = cli_main(
        ["users", "group", "--no-veto"],
        host_dir=HostPath(fv_ws),
        yscb_root=HostPath(fv_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=miss_ack_err,
        kernel_factory=lambda h, y, _fc: WorkspaceKernelFactory.create(
            h, y, is_daemon_host=False, force_cold=True, extra_modules=(_UsersMod().to_yscb_module(),)
        ),
        builtin_indices=(users_idx,),
        install_signal_guard=False,
    )
    check(
        rc_miss_ack == 2 and "Missing required option '--ack'" in miss_ack_err.getvalue(),
        f"Expected exit code 2 for missing required --ack: rc={rc_miss_ack}, err={miss_ack_err.getvalue()!r}",
    )

    miss_veto_err = _MockTtyOutput(is_tty=True)
    rc_miss_veto = cli_main(
        ["users", "group", "--ack"],
        host_dir=HostPath(fv_ws),
        yscb_root=HostPath(fv_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=miss_veto_err,
        kernel_factory=lambda h, y, _fc: WorkspaceKernelFactory.create(
            h, y, is_daemon_host=False, force_cold=True, extra_modules=(_UsersMod().to_yscb_module(),)
        ),
        builtin_indices=(users_idx,),
        install_signal_guard=False,
    )
    check(
        rc_miss_veto == 2 and "Missing required option '--no-veto'" in miss_veto_err.getvalue(),
        f"Expected exit code 2 with '--no-veto' hint for missing Literal[False]: rc={rc_miss_veto}, err={miss_veto_err.getvalue()!r}",
    )

    # Ctrl+C during interactive security gate prompt returns exit code 130 and single TASK_CANCELLED JSON in --json mode
    sigint_json_out = _MockTtyOutput(is_tty=True)
    sigint_json_err = _MockTtyOutput(is_tty=True)
    rc_sigint_json = cli_main(
        ["users", "group", "--ack", "-v", "--json"],
        host_dir=HostPath(fv_ws),
        yscb_root=HostPath(fv_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_SigintTtyInput(),
        stdout_stream=sigint_json_out,
        stderr_stream=sigint_json_err,
        kernel_factory=lambda h, y, _fc: WorkspaceKernelFactory.create(
            h, y, is_daemon_host=False, force_cold=True, extra_modules=(_UsersMod().to_yscb_module(),)
        ),
        builtin_indices=(users_idx,),
        install_signal_guard=False,
    )
    sigint_doc = json.loads(sigint_json_out.getvalue())
    check(
        rc_sigint_json == 130 and sigint_doc.get("ok") is False and sigint_doc["error"]["code"] == ErrorCode.TASK_CANCELLED.value,
        f"Expected exit 130 + TASK_CANCELLED JSON on security gate SIGINT: rc={rc_sigint_json}, out={sigint_json_out.getvalue()!r}",
    )
    # Cold dynamic space mutation on 'core' refreshes online daemon SpaceRegistry without triggering core handoff
    dyn_hot_kernel = WorkspaceKernelFactory.create(HostPath(fv_ws), HostPath(fv_ws / ".yscb"), is_daemon_host=True)
    dyn_daemon = dyn_hot_kernel.build_daemon(watcher_debounce_sec=0.2)
    dyn_ready = threading.Event()
    dyn_th = threading.Thread(
        target=lambda: dyn_daemon.run_forever(ready_callback=dyn_ready.set),
        name="test-dyn-space-no-handoff",
        daemon=True,
    )
    dyn_th.start()
    try:
        check(dyn_ready.wait(timeout=5.0), "Hot daemon for dynamic space test failed to reach ready state")
        boot_before = dyn_daemon.snapshot_status().boot_id
        cold_sp_kernel = WorkspaceKernelFactory.create(
            HostPath(fv_ws),
            HostPath(fv_ws / ".yscb"),
            is_daemon_host=False,
            force_cold=True,
        )
        try:
            extra_dir = fv_ws / "extra_tracked"
            extra_dir.mkdir(parents=True, exist_ok=True)
            (extra_dir / "note.txt").write_text("tracked", encoding="utf-8")
            mut_ok = cold_sp_kernel.set_dynamic_space(
                ModuleId("core"),
                "cold_dyn",
                SpaceSpec(
                    space_id=SpaceId("core", "cold_dyn"),
                    entries=(SemanticUri("project", "extra_tracked"),),
                    watch=True,
                ),
            )
            check(mut_ok is True, "Expected set_dynamic_space to report mutation")
        finally:
            cold_sp_kernel.close()
        snap_after = dyn_daemon.snapshot_status()
        check(
            snap_after.boot_id == boot_before and snap_after.state == ContainerState.READY,
            f"Cold core dynamic space mutation must refresh online daemon in place without core handoff: {snap_after}",
        )
        hot_space_ids = {str(s.space_id) for s in dyn_hot_kernel.space_registry.list_spaces(owner="core")}
        check(
            "core/cold_dyn" in hot_space_ids,
            f"Expected online daemon SpaceRegistry to observe core/cold_dyn: {hot_space_ids}",
        )
    finally:
        dyn_daemon.request_shutdown(force=True)
        dyn_th.join(timeout=5.0)
        dyn_hot_kernel.close()

    # Managed child WorkspaceKernel refreshes peer workspace config mutations without stale self-short-circuit
    peer_parent_host, peer_parent_root = _init_minimal_workspace(suite_dir / "peer_parent_ws")
    _peer_child_host, peer_child_root = _init_minimal_workspace(suite_dir / "peer_child_ws")
    with YscbClient(peer_child_root) as init_cfg_client:
        init_set = init_cfg_client.call(
            "core.config.set",
            ConfigSetInput(module="core", key="peer_marker", value='"alpha"'),
            force_cold=True,
        )
        check(init_set.ok, f"Initial cold core.config.set failed: {init_set.error}")
    peer_bridge = InMemoryModule("peerbridge")

    def _read_peer_marker(ctx: TaskContext) -> object:
        res = ctx.call(
            "core.config.get",
            ConfigGetInput(module="core", key="peer_marker"),
            output_type=SystemResultView,
            target_workspace=peer_child_root,
            routing_policy=None,
        )
        check(res.ok and res.value is not None, f"Cross-workspace core.config.get failed: {res.error}")
        return res.value.data.get("value") if res.value is not None else None

    peer_bridge.add_task("read_marker", _read_peer_marker)
    parent_k = WorkspaceKernelFactory.create(
        peer_parent_host,
        peer_parent_root,
        is_daemon_host=False,
        force_cold=True,
        extra_modules=(peer_bridge,),
    )
    try:
        first_m = parent_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("peerbridge.read_marker"),
                raw_input={},
                workspace_root=peer_parent_root,
                caller_cwd=peer_parent_host,
            )
        )
        check(first_m.ok and first_m.value == "alpha", f"Expected initial peer_marker 'alpha', got {first_m}")
        with YscbClient(peer_child_root) as mut_cfg_client:
            mut_set = mut_cfg_client.call(
                "core.config.set",
                ConfigSetInput(module="core", key="peer_marker", value='"beta"'),
                force_cold=True,
            )
            check(mut_set.ok, f"Second cold core.config.set failed: {mut_set.error}")
        second_m = parent_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("peerbridge.read_marker"),
                raw_input={},
                workspace_root=peer_parent_root,
                caller_cwd=peer_parent_host,
            )
        )
        check(
            second_m.ok and second_m.value == "beta",
            f"Managed child WorkspaceKernel must detect peer config fingerprint change and reload ('beta'): {second_m}",
        )
    finally:
        parent_k.close()

    # Cold YscbClient call to core.space.on_dynamic_mutated succeeds through _LazySdkKernelPort
    with YscbClient(peer_child_root) as lazy_sdk_client:
        dyn_mut_res = lazy_sdk_client.call(
            "core.space.on_dynamic_mutated",
            output_type=tuple[str, ...],
            force_cold=True,
        )
        check(
            dyn_mut_res.ok and dyn_mut_res.value == (),
            f"Expected cold SDK core.space.on_dynamic_mutated to succeed via _LazySdkKernelPort: {dyn_mut_res}",
        )

    # Foreground deferred daemon exiting during warmup before READY reports DAEMON_UNAVAILABLE (exit 1), never 'already running'
    preready_host, preready_root = _init_minimal_workspace(suite_dir / "preready_exit_ws")
    preready_cfg = json.loads((preready_host.path / "yscb.config.json").read_text(encoding="utf-8"))
    preready_cfg["installed_modules"]["earlystop"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    (preready_host.path / "yscb.config.json").write_text(json.dumps(preready_cfg, indent=2), encoding="utf-8")
    early_mod_dir = preready_root.path / ".modules" / "earlystop"
    early_mod_dir.mkdir(parents=True, exist_ok=True)
    (early_mod_dir / "manifest.json").write_text(
        json.dumps({"id": "earlystop", "version": "1.0.0.0", "description": "Early stop", "eager_warmup": True}),
        encoding="utf-8",
    )
    (early_mod_dir / "module_entry.py").write_text(
        "import signal\n"
        "from core.surface.sdk import Module, ModuleEnv\n"
        "class EarlyStopMod(Module):\n"
        "    id = 'earlystop'\n"
        "    description = 'Early stop'\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        "        _ = env\n"
        "        signal.raise_signal(signal.SIGTERM)\n"
        "def create_module():\n"
        "    return EarlyStopMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    fg_sub_code = (
        "import sys, core.surface.bootstrap; "
        "from core.foundation import HostPath; "
        "from core.surface.cli import main; "
        "raise SystemExit(main(['daemon', 'start', '--console', '--json'], host_dir=HostPath(sys.argv[1]), yscb_root=HostPath(sys.argv[2])))"
    )
    cp_fg_preready = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-B",
            "-W",
            "error::ResourceWarning",
            "-c",
            fg_sub_code,
            str(preready_host),
            str(preready_root),
        ],
        cwd=str(preready_host),
        env=_build_sanitized_subproc_env(
            caller_mode="agent",
            extra_env={"PYTHONPATH": str(CORE_SRC_ROOT), "YSCB_TEST_SANDBOX": "1"},
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15.0,
        check=False,
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    check(
        bool(cp_fg_preready.stdout.strip()),
        f"Foreground daemon pre-ready exit produced empty stdout: rc={cp_fg_preready.returncode}, err={cp_fg_preready.stderr!r}",
    )
    fg_doc = json.loads(cp_fg_preready.stdout)
    check(
        cp_fg_preready.returncode == 1
        and fg_doc.get("ok") is False
        and isinstance(fg_doc.get("error"), dict)
        and fg_doc["error"].get("code") == ErrorCode.DAEMON_UNAVAILABLE.value,
        f"Foreground daemon exiting before READY must return exit 1 + DAEMON_UNAVAILABLE, got rc={cp_fg_preready.returncode}, out={cp_fg_preready.stdout!r}, err={cp_fg_preready.stderr!r}",
    )

    # Cross-workspace managed child hits online peer daemon for DAEMON_ONLY tasks and detects config.local mutations
    hot_peer_host, hot_peer_root = _init_minimal_workspace(suite_dir / "hot_peer_ws")
    hot_peer_cfg = json.loads((hot_peer_host.path / "yscb.config.json").read_text(encoding="utf-8"))
    hot_peer_cfg["installed_modules"]["hotonly"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    (hot_peer_host.path / "yscb.config.json").write_text(json.dumps(hot_peer_cfg, indent=2), encoding="utf-8")
    hot_peer_mod_dir = hot_peer_root.path / ".modules" / "hotonly"
    hot_peer_mod_dir.mkdir(parents=True, exist_ok=True)
    (hot_peer_mod_dir / "manifest.json").write_text(
        json.dumps({"id": "hotonly", "version": "1.0.0.0", "description": "Hot peer module"}),
        encoding="utf-8",
    )
    (hot_peer_mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import DispatchMode, Module, TaskContext, task\n"
        "class HotOnlyMod(Module):\n"
        "    id = 'hotonly'\n"
        "    description = 'Hot peer module'\n"
        "    @task(cli='ping', name='ping', summary='Daemon-only ping', dispatch_mode=DispatchMode.DAEMON_ONLY)\n"
        "    def ping(self, ctx: TaskContext) -> str:\n"
        "        _ = self\n"
        "        return 'hot-peer-ok' if ctx.workspace_root else 'missing'\n"
        "def create_module():\n"
        "    return HotOnlyMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    peer_daemon_sub = (
        "import sys, core.surface.bootstrap; "
        "from core.foundation import HostPath; "
        "from core.surface.cli import main; "
        "raise SystemExit(main(['daemon', 'start', '--console', '--json'], host_dir=HostPath(sys.argv[1]), yscb_root=HostPath(sys.argv[2])))"
    )
    peer_d_proc = subprocess.Popen(
        [
            sys.executable,
            "-X",
            "utf8",
            "-B",
            "-c",
            peer_daemon_sub,
            str(hot_peer_host),
            str(hot_peer_root),
        ],
        cwd=str(hot_peer_host),
        env=_build_sanitized_subproc_env(
            caller_mode="agent",
            extra_env={"PYTHONPATH": str(CORE_SRC_ROOT), "YSCB_TEST_SANDBOX": "1"},
        ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    try:
        peer_ready_line = _readline_subproc_with_timeout(peer_d_proc, timeout_sec=15.0)
        check(bool(peer_ready_line.strip()), "Peer daemon did not emit ready line")
        caller_host, caller_root = _init_minimal_workspace(suite_dir / "caller_for_hot_peer_ws")
        caller_bridge = InMemoryModule("callerbridge")

        def _call_peer_hotonly(ctx: TaskContext) -> str:
            r_hot = ctx.call(
                "hotonly.ping",
                {},
                output_type=str,
                target_workspace=hot_peer_root,
                routing_policy=None,
            )
            check(r_hot.ok and r_hot.executed_hot, f"Expected cross-workspace DAEMON_ONLY task to execute hot: {r_hot}")
            return r_hot.value or ""

        caller_bridge.add_task("call_hot", _call_peer_hotonly)
        caller_k = WorkspaceKernelFactory.create(
            caller_host,
            caller_root,
            is_daemon_host=False,
            force_cold=True,
            extra_modules=(caller_bridge,),
        )
        try:
            hot_out = caller_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("callerbridge.call_hot"),
                    raw_input={},
                    workspace_root=caller_root,
                    caller_cwd=caller_host,
                )
            )
            check(hot_out.ok and hot_out.value == "hot-peer-ok", f"Cross-workspace hot call failed: {hot_out}")
        finally:
            caller_k.close()
    finally:
        stop_daemon_cleanly(hot_peer_root)
        _terminate_and_close_subproc(peer_d_proc)

    # Flat workspace topology ('yscb_root': '.') permits file-lock on project files while protecting control-plane files
    flat_ws = suite_dir / "flat_topology_ws"
    flat_ws.mkdir(parents=True, exist_ok=True)
    (flat_ws / "yscb.config.json").write_text(
        json.dumps({"schema_version": 2, "yscb_root": ".", "installed_modules": {}}),
        encoding="utf-8",
    )
    (flat_ws / "docs").mkdir(parents=True, exist_ok=True)
    flat_doc_file = flat_ws / "docs" / "guide.md"
    flat_doc_file.write_text("# Guide\n", encoding="utf-8")
    flat_hp = HostPath(flat_ws)
    flat_lk_out = _MockTtyOutput(is_tty=True)
    rc_flat_lk = cli_main(
        ["file-lock", "lock", str(flat_doc_file), "--json", "--cold"],
        host_dir=flat_hp,
        yscb_root=flat_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=flat_lk_out,
        stderr_stream=_MockTtyOutput(is_tty=False),
        install_signal_guard=False,
    )
    check(rc_flat_lk == 0, f"Flat workspace file-lock on project file must succeed: {flat_lk_out.getvalue()}")
    flat_unlk_s1 = _MockTtyOutput(is_tty=True)
    _ = cli_main(
        ["file-lock", "unlock", str(flat_doc_file), "--json", "--cold"],
        host_dir=flat_hp,
        yscb_root=flat_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=flat_unlk_s1,
        stderr_stream=_MockTtyOutput(is_tty=False),
        install_signal_guard=False,
    )
    unlk_tok = str(json.loads(flat_unlk_s1.getvalue())["error"]["message"]).split("--approve=", 1)[1].split()[0].strip("().")
    flat_unlk_out = _MockTtyOutput(is_tty=True)
    rc_flat_unlk = cli_main(
        ["file-lock", "unlock", str(flat_doc_file), f"--approve={unlk_tok}", "--json", "--cold"],
        host_dir=flat_hp,
        yscb_root=flat_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=flat_unlk_out,
        stderr_stream=_MockTtyOutput(is_tty=False),
        install_signal_guard=False,
    )
    check(rc_flat_unlk == 0, f"Flat workspace file-lock unlock must succeed: {flat_unlk_out.getvalue()}")
    flat_deny_out = _MockTtyOutput(is_tty=True)
    rc_flat_deny = cli_main(
        ["file-lock", "lock", str(flat_ws / "yscb.config.json"), "--json", "--cold"],
        host_dir=flat_hp,
        yscb_root=flat_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=flat_deny_out,
        stderr_stream=_MockTtyOutput(is_tty=False),
        install_signal_guard=False,
    )
    check(
        rc_flat_deny == 4 and json.loads(flat_deny_out.getvalue())["error"]["code"] == ErrorCode.ACCESS_DENIED.value,
        f"Flat workspace file-lock on yscb.config.json must still fail with ACCESS_DENIED: {flat_deny_out.getvalue()}",
    )

    # Verify 'yscb init --fix' repairs corrupt/invalid yscb.config.local.json so subsequent commands succeed
    fix_local_prov = suite_dir / "fix_local_prov"
    _ = _package_core_release_zip(fix_local_prov, "2.0.0.0", status="active")
    fix_local_ws = suite_dir / "fix_local_ws"
    fix_local_ws.mkdir(parents=True, exist_ok=True)
    check(_run_yscb_subproc(fix_local_ws, ["init", f"--provider={fix_local_prov}", "--json"]).returncode == 0)
    (fix_local_ws / "yscb.config.local.json").write_text("[1, 2, 3]", encoding="utf-8")
    cp_broken_loc = _run_yscb_subproc(fix_local_ws, ["status", "--json", "--cold"])
    check(
        cp_broken_loc.returncode == 1 and "yscb.config.local.json" in json.loads(cp_broken_loc.stdout)["error"]["message"],
        f"Expected error message naming yscb.config.local.json: {cp_broken_loc.stdout}",
    )
    check(_run_yscb_subproc(fix_local_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"]).returncode == 0, "init --fix must repair corrupt yscb.config.local.json")
    cp_after_loc_fix = _run_yscb_subproc(fix_local_ws, ["status", "--json", "--cold"])
    check(cp_after_loc_fix.returncode == 0, f"status after init --fix must succeed without infinite loop: {cp_after_loc_fix.stdout}")

    (fix_local_ws / "yscb.config.local.json").write_text(
        json.dumps({"yscb_root": "../escape", "default_provider": True}),
        encoding="utf-8",
    )
    check(_run_yscb_subproc(fix_local_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"]).returncode == 0, "init --fix must sanitize invalid local yscb_root/default_provider")
    check(_run_yscb_subproc(fix_local_ws, ["status", "--json", "--cold"]).returncode == 0, "status after sanitizing local config must succeed")

    # Verify EnvHash human formatting renders plain value without JSON quotes
    eh_txt, eh_rc = format_output(EnvHash("a" * 64))
    check(eh_txt == "a" * 64 and eh_rc == 0, f"Expected unquoted EnvHash text, got {eh_txt!r}")

    # Verify self-update with malformed port URL returns structured JSON failure instead of uncaught ValueError
    cp_bad_port_su = _run_yscb_subproc(
        fix_local_ws,
        ["self-update", "--allow-bootstrap-mutation", "--url=https://example.com:99999/yscb.py", "--json"],
    )
    check(
        cp_bad_port_su.returncode == 1 and json.loads(cp_bad_port_su.stdout).get("ok") is False,
        f"Expected JSON error on malformed self-update port URL: {cp_bad_port_su.returncode} / {cp_bad_port_su.stdout}",
    )

    # Verify cold dynamic space mutation while online daemon is running does NOT self-deadlock on _SPACE_MUTATION_LOCK
    # AND _LazySdkKernelPort materialization does NOT hijack cross-workspace DAEMON_ONLY dispatch
    dyn_sync_host, dyn_sync_root = _init_minimal_workspace(suite_dir / "cold_dyn_space_sync_ws")
    dyn_sync_cfg = json.loads((dyn_sync_host.path / "yscb.config.json").read_text(encoding="utf-8"))
    dyn_sync_cfg["installed_modules"]["hotdyn"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    (dyn_sync_host.path / "yscb.config.json").write_text(json.dumps(dyn_sync_cfg, indent=2), encoding="utf-8")
    dyn_mod_dir = dyn_sync_root.path / ".modules" / "hotdyn"
    dyn_mod_dir.mkdir(parents=True, exist_ok=True)
    (dyn_mod_dir / "manifest.json").write_text(
        json.dumps({"id": "hotdyn", "version": "1.0.0.0", "description": "Hot dynamic space observer"}),
        encoding="utf-8",
    )
    (dyn_mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import DispatchMode, Module, SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload, TaskContext, on_event, task\n"
        "_SPACE_EV = SPACE_REGISTRY_CHANGED_EVENT\n"
        "def _first_space_ev(items: tuple[SpaceUpdatedEventPayload, ...]):\n"
        "    return items[0] if items else None\n"
        "class HotDynMod(Module):\n"
        "    id = 'hotdyn'\n"
        "    description = 'Hot dynamic space observer'\n"
        "    def __init__(self) -> None:\n"
        "        self.seen: list[str] = []\n"
        "    @on_event(_SPACE_EV, mapper=_first_space_ev)\n"
        "    @task(name='on_space', summary='Record dynamic space change')\n"
        "    def on_space(self, req: SpaceUpdatedEventPayload, ctx: TaskContext) -> None:\n"
        "        _ = ctx\n"
        "        self.seen.extend(req.spaces)\n"
        "    @task(cli='spaces', name='spaces', summary='List seen spaces', dispatch_mode=DispatchMode.DAEMON_ONLY)\n"
        "    def spaces(self, ctx: TaskContext) -> list[str]:\n"
        "        _ = ctx\n"
        "        return list(self.seen)\n"
        "def create_module():\n"
        "    return HotDynMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    dyn_d_proc = subprocess.Popen(
        [
            sys.executable,
            "-X",
            "utf8",
            "-B",
            "-c",
            peer_daemon_sub,
            str(dyn_sync_host),
            str(dyn_sync_root),
        ],
        cwd=str(dyn_sync_host),
        env=_build_sanitized_subproc_env(
            caller_mode="agent",
            extra_env={"PYTHONPATH": str(CORE_SRC_ROOT), "YSCB_TEST_SANDBOX": "1"},
        ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    try:
        check(bool(_readline_subproc_with_timeout(dyn_d_proc, timeout_sec=15.0).strip()), "HotDyn daemon did not start")
        sdk_dyn_cli = YscbClient(dyn_sync_root)
        try:
            st_out = sdk_dyn_cli.call("core.daemon.status", {})
            check(st_out.ok, f"Expected core.daemon.status via SDK to succeed: {st_out}")

            peer_caller_h, peer_caller_r = _init_minimal_workspace(suite_dir / "peer_caller_not_hijacked_ws")
            peer_caller_mod = InMemoryModule("peercheck")

            def _invoke_hotdyn_spaces(ctx: TaskContext) -> list[str]:
                res_hd = ctx.call(
                    "hotdyn.spaces",
                    {},
                    output_type=list[str],
                    target_workspace=dyn_sync_root,
                    routing_policy=None,
                )
                check(res_hd.ok and res_hd.executed_hot, f"Expected cross-workspace DAEMON_ONLY hot execution: {res_hd}")
                return list(res_hd.value or ())

            peer_caller_mod.add_task("query", _invoke_hotdyn_spaces)
            peer_caller_k = WorkspaceKernelFactory.create(
                peer_caller_h,
                peer_caller_r,
                is_daemon_host=False,
                force_cold=True,
                extra_modules=(peer_caller_mod,),
            )
            try:
                mut_mod = InMemoryModule("dynmut")

                def _do_cold_dyn_set(ctx: TaskContext) -> bool:
                    spec_obj = SpaceSpec(
                        space_id=SpaceId("dynmut", "live"),
                        entries=(SemanticUri("storage", "dynmut"),),
                    )
                    out_set = ctx.call(
                        "core.space.set_dynamic",
                        DataclassCodec.encode_object(
                            SetDynamicSpaceInput(owner=ModuleId("dynmut"), name="live", spec=spec_obj)
                        ),
                        output_type=bool,
                        routing_policy=ClientRoutingPolicy.FORCE_COLD,
                    )
                    check(out_set.ok and out_set.value is True, f"Cold set_dynamic failed: {out_set}")
                    return True

                mut_mod.add_task("mutate", _do_cold_dyn_set)
                cold_mut_k = WorkspaceKernelFactory.create(
                    dyn_sync_host,
                    dyn_sync_root,
                    is_daemon_host=False,
                    force_cold=True,
                    extra_modules=(mut_mod,),
                )
                try:
                    t_start = time.monotonic()
                    m_out = cold_mut_k.dispatcher.invoke(
                        InvokeRequest(
                            task_id=TaskId("dynmut.mutate"),
                            raw_input={},
                            workspace_root=dyn_sync_root,
                            caller_cwd=dyn_sync_host,
                            routing_policy=ClientRoutingPolicy.FORCE_COLD,
                        )
                    )
                    elapsed_dyn = time.monotonic() - t_start
                    max_dyn_sec = 4.5 if os.name == "nt" else 1.8
                    check(m_out.ok and elapsed_dyn < max_dyn_sec, f"Cold set_dynamic self-deadlocked ({elapsed_dyn:.2f}s): {m_out}")
                finally:
                    cold_mut_k.close()

                q_out = peer_caller_k.dispatcher.invoke(
                    InvokeRequest(
                        task_id=TaskId("peercheck.query"),
                        raw_input={},
                        workspace_root=peer_caller_r,
                        caller_cwd=peer_caller_h,
                    )
                )
                poll_dl = time.monotonic() + (5.0 if os.name == "nt" else 2.0)
                while q_out.ok and q_out.value != ["dynmut/live"] and time.monotonic() < poll_dl:
                    time.sleep(0.05)
                    q_out = peer_caller_k.dispatcher.invoke(
                        InvokeRequest(
                            task_id=TaskId("peercheck.query"),
                            raw_input={},
                            workspace_root=peer_caller_r,
                            caller_cwd=peer_caller_h,
                        )
                    )
                check(
                    q_out.ok and q_out.value == ["dynmut/live"],
                    f"Online daemon did not receive deferred cold dynamic space sync or was hijacked: {q_out}",
                )
            finally:
                peer_caller_k.close()
        finally:
            sdk_dyn_cli.close()
    finally:
        stop_daemon_cleanly(dyn_sync_root)
        _terminate_and_close_subproc(dyn_d_proc)

    # Verify flat workspace narrowing project_root auto-unlocks former project readonly file & CLI unlock works,
    # while project_root='!undefined' still blocks non-core modules and host_dir.parent config_binding is rejected
    narrow_ws = suite_dir / "flat_narrow_proj_ws"
    narrow_ws.mkdir(parents=True, exist_ok=True)
    (narrow_ws / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".", "default_provider": "./prov", "installed_modules": {}}),
        encoding="utf-8",
    )
    (narrow_ws / "docs").mkdir(parents=True, exist_ok=True)
    (narrow_ws / "app").mkdir(parents=True, exist_ok=True)
    narrow_doc = narrow_ws / "docs" / "legacy.md"
    narrow_doc.write_text("# Legacy\n", encoding="utf-8")
    narrow_hp = HostPath(narrow_ws)
    nk1 = WorkspaceKernelFactory.create(narrow_hp, narrow_hp, force_cold=True)
    try:
        _ = nk1.set_dynamic_space(
            ModuleId("core"),
            "readonly",
            SpaceSpec(space_id=SpaceId("core", "readonly"), entries=(SemanticUri("yscb.host", "docs"),)),
        )
        check(nk1.readonly_policy.is_os_readonly(HostPath(narrow_doc)) is True, "Expected core/readonly to lock legacy.md")
    finally:
        nk1.close()

    (narrow_ws / "config" / "core").mkdir(parents=True, exist_ok=True)
    (narrow_ws / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "!undefined"}),
        encoding="utf-8",
    )
    nk2 = WorkspaceKernelFactory.create(narrow_hp, narrow_hp, force_cold=True)
    try:
        check(
            nk2.is_reserved_control_plane_path(HostPath(narrow_doc), owner="rogue", allow_any_module_storage=False) is True,
            "Flat workspace with project_root='!undefined' must reject non-core module access to host subtrees",
        )
        _ = nk2.clear_dynamic_spaces(ModuleId("core"))
        check(
            nk2.readonly_policy.is_os_readonly(HostPath(narrow_doc)) is False,
            "Cross-process core/readonly removal must symmetrically unlock previously managed file",
        )
    finally:
        nk2.close()

    # Verify non-core config_binding to host_dir.parent in separated workspace is rejected
    sep_parent = suite_dir / "sep_escape_container"
    sep_host = sep_parent / "ctrl_host"
    sep_yscb = sep_parent / "var_yscb"
    sep_proj = sep_parent / "app_proj"
    sep_host.mkdir(parents=True, exist_ok=True)
    sep_yscb.mkdir(parents=True, exist_ok=True)
    sep_proj.mkdir(parents=True, exist_ok=True)
    (sep_host / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": str(sep_yscb),
                "default_provider": "./prov",
                "installed_modules": {
                    "escmod": {"version": "1.0.0.0", "provider": "./prov", "installed_at": "2026-11-23T00:00:00Z"}
                },
            }
        ),
        encoding="utf-8",
    )
    (sep_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (sep_yscb / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(sep_proj)}),
        encoding="utf-8",
    )
    (sep_yscb / "config" / "escmod").mkdir(parents=True, exist_ok=True)
    (sep_yscb / "config" / "escmod" / "config.project.json").write_text(
        json.dumps({"bind_dir": str(sep_parent)}),
        encoding="utf-8",
    )
    esc_mod_dir = sep_yscb / ".modules" / "escmod"
    (esc_mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (esc_mod_dir / "manifest.json").write_text(
        json.dumps({"id": "escmod", "version": "1.0.0.0", "description": "Escape probe"}),
        encoding="utf-8",
    )
    (esc_mod_dir / "config.schema.json").write_text(
        json.dumps({"type": "object", "properties": {"bind_dir": {"type": "string"}}}),
        encoding="utf-8",
    )
    (esc_mod_dir / "contributes" / "core.json").write_text(
        json.dumps({"uri_schemes": {"esc.parent": {"token": "esc.parent", "config_binding": "escmod.bind_dir"}}}),
        encoding="utf-8",
    )
    (esc_mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module\n"
        "class EscMod(Module):\n"
        "    id = 'escmod'\n"
        "    description = 'Escape probe'\n"
        "def create_module():\n"
        "    return EscMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    sep_k = WorkspaceKernelFactory.create(HostPath(sep_host), HostPath(sep_yscb), force_cold=True)
    try:
        sep_schemes = {entry.scheme for entry in sep_k.mount_table.check_health()}
        check("esc.parent" not in sep_schemes, f"Non-core config_binding to host_dir.parent must be rejected: {sep_schemes}")
    finally:
        sep_k.close()

    # Verify configurable template stripping rejects trailing dot/space ('foo..tmpl') in yscb.py init
    bad_tmpl_prov = suite_dir / "bad_tmpl_prov"
    (bad_tmpl_prov / "core").mkdir(parents=True, exist_ok=True)
    bad_tmpl_zip = bad_tmpl_prov / "core" / "2.0.0.0.zip"
    with zipfile.ZipFile(bad_tmpl_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}))
        zf.writestr("core/__init__.py", "")
        zf.writestr("configurable/bad..tmpl", "{}")
    bad_tmpl_sha = hashlib.sha256(bad_tmpl_zip.read_bytes()).hexdigest()
    (bad_tmpl_prov / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"version": "2.0.0.0", "status": "active", "yanked": False, "sha256": bad_tmpl_sha, "filename": "2.0.0.0.zip"}}}),
        encoding="utf-8",
    )
    bad_tmpl_ws = suite_dir / "bad_tmpl_ws"
    bad_tmpl_ws.mkdir(parents=True, exist_ok=True)
    cp_bad_tmpl = _run_yscb_subproc(bad_tmpl_ws, ["init", f"--provider={bad_tmpl_prov}", "--json"])
    check(cp_bad_tmpl.returncode != 0, f"Expected bad..tmpl configurable template to be rejected: {cp_bad_tmpl.stdout}")

    # Verify yscb init --fix heals corrupt yscb.config.json + unknown/null/broken yscb.config.local.json
    # and ConfigStore.load_host_config() succeeds cleanly afterward
    fix_heal_prov = suite_dir / "fix_heal_prov"
    _ = _package_core_release_zip(fix_heal_prov, "2.0.0.0", status="active")
    fix_heal_ws = suite_dir / "fix_heal_ws"
    fix_heal_ws.mkdir(parents=True, exist_ok=True)
    (fix_heal_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "schema_version": "corrupt",
                "unknown_extra_key": 123,
                "yscb_root": ".yscb",
                "default_provider": "http://198.51.100.10/insecure",
                "installed_modules": {"broken_mod": 99},
            }
        ),
        encoding="utf-8",
    )
    (fix_heal_ws / "yscb.config.local.json").write_text(
        json.dumps(
            {
                "extra_local_key": True,
                "default_provider": "http://198.51.100.20/insecure",
            }
        ),
        encoding="utf-8",
    )
    cp_fix_heal = _run_yscb_subproc(fix_heal_ws, ["init", "--fix", "--allow-bootstrap-mutation", f"--provider={fix_heal_prov}", "--json"])
    check(cp_fix_heal.returncode == 0, f"Expected yscb init --fix to heal corrupt host & local config: {cp_fix_heal.stdout} {cp_fix_heal.stderr}")
    healed_store = ConfigStore(host_dir=HostPath(fix_heal_ws), yscb_root=HostPath(fix_heal_ws / ".yscb"))
    healed_cfg = healed_store.load_host_config()
    check("core" in [m.value for m in healed_cfg.installed_modules.keys()], "Expected healed HostConfig to decode cleanly")

    # Verify --host-dir pointing to an existing regular file fails with exit_code=4 (security_gated)
    host_as_file = suite_dir / "not_a_dir.txt"
    host_as_file.write_text("regular file", encoding="utf-8")
    cp_file_host = _run_yscb_subproc(suite_dir, [f"--host-dir={host_as_file}", "init", "--json"])
    check(
        cp_file_host.returncode == 4
        and json.loads(cp_file_host.stdout)["error"]["code"] == "security_gated",
        f"Expected --host-dir=<regular_file> to fail with security_gated (4): {cp_file_host.stdout}",
    )

    # Verify non-core module can mount custom URI scheme onto storage://{module} even when project_root='!undefined'
    own_data_ws = suite_dir / "own_data_mount_ws"
    own_data_ws.mkdir(parents=True, exist_ok=True)
    own_data_root = own_data_ws / ".yscb"
    own_data_root.mkdir(parents=True, exist_ok=True)
    (own_data_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": "./prov",
                "installed_modules": {
                    "datamod": {"version": "1.0.0.0", "provider": "./prov", "installed_at": "2026-11-23T00:00:00Z"}
                },
            }
        ),
        encoding="utf-8",
    )
    (own_data_root / "config" / "core").mkdir(parents=True, exist_ok=True)
    (own_data_root / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "!undefined"}),
        encoding="utf-8",
    )
    dm_dir = own_data_root / ".modules" / "datamod"
    (dm_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (dm_dir / "manifest.json").write_text(
        json.dumps({"id": "datamod", "version": "1.0.0.0", "description": "Data mount probe"}),
        encoding="utf-8",
    )
    (dm_dir / "contributes" / "core.json").write_text(
        json.dumps({"uri_schemes": {"datamod.store": {"token": "datamod.store", "target_uri": "storage://@/items"}}}),
        encoding="utf-8",
    )
    (dm_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module\n"
        "class DataMod(Module):\n"
        "    id = 'datamod'\n"
        "    description = 'Data mount probe'\n"
        "def create_module():\n"
        "    return DataMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    dm_k = WorkspaceKernelFactory.create(HostPath(own_data_ws), HostPath(own_data_root), force_cold=True)
    try:
        dm_schemes = {entry.scheme for entry in dm_k.mount_table.check_health()}
        check("datamod.store" in dm_schemes, f"Expected module-owned storage:// URI scheme allowed under project_root='!undefined': {dm_schemes}")
    finally:
        dm_k.close()

    # Verify CliOptionSpec rejects invalid type_name or non-numeric int choices on tasks.index.json load
    for bad_opt_doc in (
        {"field": "x", "long_name": "x", "short": None, "type": "unknown_tp", "required": False},
        {"field": "x", "long_name": "x", "short": None, "type": "int", "required": False, "choices": ["abc"]},
    ):
        try:
            _ = CliOptionSpec.from_json_dict(bad_opt_doc)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected CliOptionSpec.from_json_dict to reject {bad_opt_doc}")

    # Verify Sequence[str] variadic CLI Arg, Mapping[str, str] SDK task input, render_task_help module prefix,
    # and cross-workspace file-lock isolation against foreign module storage
    @dataclass(frozen=True, slots=True)
    class _SeqCliInput:
        items: Annotated[Sequence[str], Arg(summary="Variadic sequence items")]
        tags: Annotated[Optional[Mapping[str, str]], Option(summary="Tag mapping")] = None

    class _SeqCliMod(Module):
        id = "seqmod"
        description = "Sequence CLI probe"

        @task(cli=("collect",), summary="Collect sequence items")
        def collect(self, req: _SeqCliInput, ctx: TaskContext) -> list[str]:
            _ = (self, ctx, req.tags)
            return list(req.items)

        @task(name="map_echo")
        def map_echo(self, req: Mapping[str, str], ctx: TaskContext) -> dict[str, str]:
            _ = (self, ctx)
            return dict(req)

    seq_idx = compile_tasks_index(_SeqCliMod)
    collect_entry = next(t for t in seq_idx.tasks if t.command_path == ("collect",))
    check(
        len(collect_entry.args) == 1 and collect_entry.args[0].is_variadic and collect_entry.args[0].type_name == "list[str]",
        f"Expected Sequence[str] Arg to compile as variadic list[str], got {collect_entry.args}",
    )
    check(
        any(o.field == "tags" and o.type_name == "dict" for o in collect_entry.options),
        f"Expected Mapping[str, str] Option to compile as dict, got {collect_entry.options}",
    )
    rendered_leaf = render_task_help(collect_entry)
    check(
        "Usage: yscb seqmod collect" in rendered_leaf,
        f"Expected render_task_help to include non-core module prefix 'seqmod': {rendered_leaf}",
    )

    victim_store_file = own_data_root / "storage" / "datamod" / "secret.json"
    victim_store_file.parent.mkdir(parents=True, exist_ok=True)
    victim_store_file.write_text('{"k": 1}\n', encoding="utf-8")
    atk_host_hp, atk_root_hp = _init_minimal_workspace(suite_dir / "xws_atk_ws")
    xws_attacker = InMemoryModule("attacker")

    def _xws_lock_attack(ctx: TaskContext) -> bool:
        out_lk = ctx.call(
            "core.file_lock.lock",
            {"paths": [str(victim_store_file)]},
            target_workspace=HostPath(own_data_root),
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
        )
        check(not out_lk.ok and out_lk.error is not None and out_lk.error.code == ErrorCode.SECURITY_GATED)
        out_st = ctx.call(
            "core.file_lock.status",
            {"path": str(victim_store_file)},
            target_workspace=HostPath(own_data_root),
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
        )
        if not out_st.ok and out_st.error is not None:
            raise YscbError(out_st.error.code, out_st.error.message)
        return True

    xws_attacker.add_task("attack_lock", _xws_lock_attack)
    fk_attack = WorkspaceKernelFactory.create(
        atk_host_hp,
        atk_root_hp,
        force_cold=True,
        extra_modules=(xws_attacker,),
    )
    try:
        atk_out = fk_attack.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("attacker.attack_lock"),
                raw_input={},
                workspace_root=atk_root_hp,
                caller_cwd=atk_host_hp,
            )
        )
        check(
            not atk_out.ok and atk_out.error is not None and atk_out.error.code == ErrorCode.ACCESS_DENIED,
            f"Expected cross-workspace core.file_lock.lock on victim module storage to fail with ACCESS_DENIED: {atk_out}",
        )
    finally:
        fk_attack.close()

    # Bootstrap CLI flag routing, double-dash handling, NaN rejection, SemVer4 health check, and symlinked .cache/daemon protection
    boot_chk_ws = suite_dir / "boot_hardening_ws"
    boot_prov = boot_chk_ws / "releases"
    _ = _package_core_release_zip(boot_prov, "2.0.0.0", status="active")
    boot_chk_ws.mkdir(parents=True, exist_ok=True)
    cp_bad_pre = _run_yscb_subproc(boot_chk_ws, ["--bogus-flag", "init", "--json"])
    check(
        cp_bad_pre.returncode == 2 and json.loads(cp_bad_pre.stdout)["error"]["code"] == "codec_validation_failed",
        f"Expected --bogus-flag init to fail with exit 2 codec_validation_failed: {cp_bad_pre.returncode} {cp_bad_pre.stdout}",
    )
    cp_dd_extra = _run_yscb_subproc(boot_chk_ws, ["init", "--provider", "./releases", "--json", "--", "unexpected"])
    check(
        cp_dd_extra.returncode == 2 and json.loads(cp_dd_extra.stdout)["error"]["code"] == "codec_validation_failed",
        f"Expected positional after -- in init to fail with exit 2: {cp_dd_extra.returncode} {cp_dd_extra.stdout}",
    )
    cp_dd_clean = _run_yscb_subproc(boot_chk_ws, ["init", "--provider", "./releases", "--json", "--"])
    check(cp_dd_clean.returncode == 0 and json.loads(cp_dd_clean.stdout)["ok"] is True, f"init -- failed: {cp_dd_clean.stdout}")

    # Malformed config.project.json schema repaired by init --fix
    core_proj_f = boot_chk_ws / ".yscb" / "config" / "core" / "config.project.json"
    core_proj_f.write_text('{"unrelated": 1}\n', encoding="utf-8")
    cp_fix_proj = _run_yscb_subproc(boot_chk_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
    check(cp_fix_proj.returncode == 0, f"init --fix failed: {cp_fix_proj.stdout}")
    check(
        json.loads(core_proj_f.read_text(encoding="utf-8")).get("project_root") == "./",
        "Expected init --fix to repair config.project.json missing project_root",
    )

    # Non-standard NaN in yscb.config.json must be rejected cleanly
    (boot_chk_ws / "yscb.config.json").write_text('{"yscb_root": ".yscb", "nan_field": NaN}\n', encoding="utf-8")
    cp_nan_cfg = _run_yscb_subproc(boot_chk_ws, ["status", "--json", "--cold"])
    check(
        cp_nan_cfg.returncode == 1 and json.loads(cp_nan_cfg.stdout)["error"]["code"] == "config_invalid",
        f"Expected NaN in yscb.config.json to fail with config_invalid: {cp_nan_cfg.returncode} {cp_nan_cfg.stdout}",
    )
    _ = _run_yscb_subproc(boot_chk_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider", "./releases", "--json"])

    # Pinned @build core version (X.Y.Z.build) must match disk release manifest sharing the same triple (X.Y.Z.R), and reject mismatched triple
    build_cfg = json.loads((boot_chk_ws / "yscb.config.json").read_text(encoding="utf-8"))
    orig_core_ver = str(build_cfg["installed_modules"]["core"]["version"])
    triple_prefix = ".".join(orig_core_ver.split(".")[:3])
    build_cfg["installed_modules"]["core"]["version"] = f"{triple_prefix}.build"
    (boot_chk_ws / "yscb.config.json").write_text(json.dumps(build_cfg, indent=2), encoding="utf-8")
    cp_build_ok = _run_yscb_subproc(boot_chk_ws, ["status", "--json", "--cold"])
    check(
        cp_build_ok.returncode == 0 and json.loads(cp_build_ok.stdout)["ok"] is True,
        f"Expected matching-triple @build pin to pass health check: {cp_build_ok.returncode} {cp_build_ok.stdout} {cp_build_ok.stderr}",
    )
    build_cfg["installed_modules"]["core"]["version"] = "9.9.9.build"
    (boot_chk_ws / "yscb.config.json").write_text(json.dumps(build_cfg, indent=2), encoding="utf-8")
    cp_build_bad = _run_yscb_subproc(boot_chk_ws, ["status", "--json", "--cold"])
    check(cp_build_bad.returncode != 0, "Expected mismatched-triple @build pin to fail health check")
    _ = _run_yscb_subproc(boot_chk_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider", "./releases", "--json"])

    # Invalid non-SemVer4 version string matching between config and manifest must NOT pass _is_installed_core_healthy
    bad_ver_cfg = json.loads((boot_chk_ws / "yscb.config.json").read_text(encoding="utf-8"))
    bad_ver_cfg["installed_modules"]["core"]["version"] = "not-a-semver"
    (boot_chk_ws / "yscb.config.json").write_text(json.dumps(bad_ver_cfg, indent=2), encoding="utf-8")
    core_mf_p = boot_chk_ws / ".yscb" / ".modules" / "core" / "manifest.json"
    orig_mf_txt = core_mf_p.read_text(encoding="utf-8")
    bad_mf_doc = json.loads(orig_mf_txt)
    bad_mf_doc["version"] = "not-a-semver"
    core_mf_p.write_text(json.dumps(bad_mf_doc, indent=2), encoding="utf-8")
    cp_bad_sv = _run_yscb_subproc(boot_chk_ws, ["status", "--json", "--cold"])
    check(cp_bad_sv.returncode != 0, "Expected non-SemVer4 core version to fail health check")
    core_mf_p.write_text(orig_mf_txt, encoding="utf-8")
    _ = _run_yscb_subproc(boot_chk_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider", "./releases", "--json"])

    # Symlinked .cache/daemon must NOT unlink external daemon.json during init --fix
    ext_daemon_dir = suite_dir / "ext_daemon_target"
    ext_daemon_dir.mkdir(parents=True, exist_ok=True)
    ext_ep_file = ext_daemon_dir / "daemon.json"
    ext_ep_file.write_text('{"pid": 99999999, "port": 1}\n', encoding="utf-8")
    ws_daemon_dir = boot_chk_ws / ".yscb" / ".cache" / "daemon"
    if ws_daemon_dir.exists():
        shutil.rmtree(ws_daemon_dir)
    ws_daemon_dir.parent.mkdir(parents=True, exist_ok=True)
    symlink_supported = True
    try:
        os.symlink(ext_daemon_dir, ws_daemon_dir, target_is_directory=True)
    except OSError:
        symlink_supported = False
    if symlink_supported:
        try:
            cp_sym_ep = _run_yscb_subproc(boot_chk_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider", "./releases", "--json"])
            check(cp_sym_ep.returncode != 0, "Expected init --fix to abort when .cache/daemon is a symlink")
            check(ext_ep_file.is_file(), "External daemon.json through symlinked .cache/daemon must NEVER be unlinked")
        finally:
            unlink_dir_symlink(ws_daemon_dir)

    # Retired mount table unlocks OS read-only file when external project_root is repointed
    ext_proj_a = suite_dir / "ext_proj_a"
    ext_proj_b = suite_dir / "ext_proj_b"
    ext_proj_a.mkdir(parents=True, exist_ok=True)
    ext_proj_b.mkdir(parents=True, exist_ok=True)
    ext_ro_file = ext_proj_a / "locked_asset.txt"
    ext_ro_file.write_text("asset", encoding="utf-8")
    mt_host_hp, mt_root_hp = _init_minimal_workspace(suite_dir / "retired_mt_ws")
    (mt_root_hp.path / "config" / "core").mkdir(parents=True, exist_ok=True)
    (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(ext_proj_a)}),
        encoding="utf-8",
    )
    fk_mt = WorkspaceKernelFactory.create(mt_host_hp, mt_root_hp, force_cold=True)
    try:
        _ = fk_mt.set_dynamic_space(
            ModuleId("core"),
            "readonly",
            SpaceSpec(space_id=SpaceId("core", "readonly"), entries=(SemanticUri.parse("project://locked_asset.txt"),)),
        )
        check(fk_mt.readonly_policy.is_os_readonly(HostPath(ext_ro_file)), "Expected external project file to be locked read-only")
        (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
            json.dumps({"project_root": str(ext_proj_b)}),
            encoding="utf-8",
        )
        _ = fk_mt.clear_dynamic_spaces(ModuleId("core"), "readonly", sync=False)
        _ = fk_mt.reload_config_only(())
        _ = fk_mt.sync_gitignore_and_readonly()
        check(
            not fk_mt.readonly_policy.is_os_readonly(HostPath(ext_ro_file)),
            "Expected retired mount table to unlock read-only file in former external project_root",
        )
    finally:
        fk_mt.close()

    # Cross-process persisted managed_roots unlock + .yscb/subproj !undefined unlock
    ext_ro_xproc = ext_proj_a / "xproc_locked.txt"
    ext_ro_xproc.write_text("xproc", encoding="utf-8")
    (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(ext_proj_a)}),
        encoding="utf-8",
    )
    fk_mt1 = WorkspaceKernelFactory.create(mt_host_hp, mt_root_hp, force_cold=True)
    try:
        _ = fk_mt1.set_dynamic_space(
            ModuleId("core"),
            "readonly",
            SpaceSpec(space_id=SpaceId("core", "readonly"), entries=(SemanticUri.parse("project://xproc_locked.txt"),)),
        )
        check(fk_mt1.readonly_policy.is_os_readonly(HostPath(ext_ro_xproc)), "Expected xproc file locked")
    finally:
        fk_mt1.close()

    (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(ext_proj_b)}),
        encoding="utf-8",
    )
    fk_mt2 = WorkspaceKernelFactory.create(mt_host_hp, mt_root_hp, force_cold=True)
    try:
        _ = fk_mt2.clear_dynamic_spaces(ModuleId("core"), "readonly", sync=False)
        _ = fk_mt2.sync_gitignore_and_readonly()
        check(
            not fk_mt2.readonly_policy.is_os_readonly(HostPath(ext_ro_xproc)),
            "Expected persisted managed_roots to unlock former external project_root file across fresh kernel instances",
        )
    finally:
        fk_mt2.close()

    subproj_dir = mt_root_hp.path / "subproj"
    subproj_dir.mkdir(parents=True, exist_ok=True)
    subproj_ro = subproj_dir / "doc.txt"
    subproj_ro.write_text("doc", encoding="utf-8")
    (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(subproj_dir)}),
        encoding="utf-8",
    )
    fk_mt3 = WorkspaceKernelFactory.create(mt_host_hp, mt_root_hp, force_cold=True)
    try:
        _ = fk_mt3.set_dynamic_space(
            ModuleId("submod"),
            "readonly",
            SpaceSpec(space_id=SpaceId("submod", "readonly"), entries=(SemanticUri.parse("project://doc.txt"),)),
        )
        check(fk_mt3.readonly_policy.is_os_readonly(HostPath(subproj_ro)), "Expected .yscb/subproj file locked")
        (mt_root_hp.path / "config" / "core" / "config.project.json").write_text(
            json.dumps({"project_root": "!undefined"}),
            encoding="utf-8",
        )
        _ = fk_mt3.clear_dynamic_spaces(ModuleId("submod"), "readonly", sync=False)
        _ = fk_mt3.reload_config_only(())
        _ = fk_mt3.sync_gitignore_and_readonly()
        check(
            not fk_mt3.readonly_policy.is_os_readonly(HostPath(subproj_ro)),
            "Expected .yscb/subproj read-only file to unlock cleanly when project_root becomes !undefined",
        )
    finally:
        fk_mt3.close()

    # CLI non-str/constrained option followed by --help, missing-arg --json purity, and -- terminator non-swallowing
    cp_opt_help = _run_yscb_subproc(boot_chk_ws, ["config", "set", "--scope", "--help", "--json", "--cold"])
    check(
        cp_opt_help.returncode == 0 and "help" in json.loads(cp_opt_help.stdout)["value"],
        f"Expected 'config set --scope --help' to render help instead of swallowing --help: {cp_opt_help.returncode} {cp_opt_help.stdout}",
    )
    cp_opt_json = _run_yscb_subproc(boot_chk_ws, ["install", "--provider", "--json", "--cold"])
    check(
        cp_opt_json.returncode == 2 and json.loads(cp_opt_json.stdout)["error"]["code"] == "codec_validation_failed",
        f"Expected 'install --provider --json' to preserve JSON output on parse error: {cp_opt_json.returncode} {cp_opt_json.stdout} {cp_opt_json.stderr}",
    )
    cp_opt_dd = _run_yscb_subproc(boot_chk_ws, ["install", "--provider", "--", "demo", "--json", "--cold"])
    check(
        cp_opt_dd.returncode == 2,
        f"Expected 'install --provider -- demo' to reject missing --provider value: {cp_opt_dd.returncode}",
    )

    # Deep relative --yscb-root (>= 6 levels) discovered by YscbClient
    deep_ws = suite_dir / "deep_anc_ws"
    deep_ws.mkdir(parents=True, exist_ok=True)
    cp_deep_init = _run_yscb_subproc(
        deep_ws,
        ["init", "--provider", str(boot_prov), "--yscb-root=l1/l2/l3/l4/l5/.yscb", "--json"],
    )
    check(cp_deep_init.returncode == 0, f"Deep yscb_root init failed: {cp_deep_init.stdout}")
    deep_root_hp = HostPath(deep_ws / "l1" / "l2" / "l3" / "l4" / "l5" / ".yscb")
    deep_cli = YscbClient.local(deep_root_hp)
    try:
        deep_st = deep_cli.call("core.status", force_cold=True)
        check(
            deep_st.ok and isinstance(deep_st.value, dict) and deep_st.value.get("data", {}).get("host_dir") == str(HostPath(deep_ws)),
            f"Expected YscbClient to discover host_dir across 6 ancestor levels: {deep_st}",
        )
    finally:
        deep_cli.close()

    # Security error vs transport_lost classification on self-update
    cp_su_sec = _run_yscb_subproc(boot_chk_ws, ["self-update", "--allow-bootstrap-mutation", "--url=http://192.0.2.1:8080/yscb.py", "--json"])
    check(
        cp_su_sec.returncode == 4 and json.loads(cp_su_sec.stdout)["error"]["code"] == "security_gated",
        f"Expected non-loopback HTTP self-update to return security_gated (4): {cp_su_sec.returncode} {cp_su_sec.stdout}",
    )
    cp_su_net = _run_yscb_subproc(boot_chk_ws, ["self-update", "--allow-bootstrap-mutation", "--url=http://127.0.0.1:9/yscb.py", "--json"])
    check(
        cp_su_net.returncode == 1 and json.loads(cp_su_net.stdout)["error"]["code"] == "transport_lost",
        f"Expected unreachable loopback self-update to return transport_lost (1): {cp_su_net.returncode} {cp_su_net.stdout}",
    )

    # Reserved global flag & duplicate option rejection in CliOptionSpec / IndexedTaskEntry deserialization
    for bad_long, bad_short in (("help", None), ("json", None), ("cold", None), ("approve", None), ("host-dir", None), ("ok", "h")):
        try:
            _ = CliOptionSpec(field="bad", long_name=bad_long, short=bad_short, type_name="str", required=False)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected CliOptionSpec to reject reserved flag long={bad_long!r} short={bad_short!r}")

    try:
        _ = IndexedTaskEntry(
            task_id=TaskId("demo.dup"),
            command_path=("dup",),
            aliases=(),
            summary="dup",
            usage_pros=(),
            usage_cons=(),
            exposure=TaskExposure.CLI_AND_SDK,
            security_tier=SecurityTier.SAFE,
            dispatch_mode=DispatchMode.HYBRID,
            interactive_tty=False,
            options=(
                CliOptionSpec(field="a", long_name="flag", short=None, type_name="bool", required=False),
                CliOptionSpec(field="b", long_name="no-flag", short=None, type_name="str", required=False),
            ),
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Expected IndexedTaskEntry to reject --no-flag collision with boolean --flag")

    # Fast-idempotency init path returns security_gated (4) when yscb_root traverses parent directory
    sec_idem_ws = suite_dir / "sec_idem_ws"
    sec_idem_ws.mkdir(parents=True, exist_ok=True)
    (sec_idem_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": "../escaped_root",
                "default_provider": str(boot_prov),
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "provider": str(boot_prov), "installed_at": "2026-11-22T00:00:00Z"}
                },
            }
        ),
        encoding="utf-8",
    )
    cp_sec_idem = _run_yscb_subproc(sec_idem_ws, ["init", "--json"])
    check(
        cp_sec_idem.returncode == 4 and json.loads(cp_sec_idem.stdout)["error"]["code"] == "security_gated",
        f"Expected parent-traversing yscb_root on init idempotency check to return security_gated (4): {cp_sec_idem.returncode} {cp_sec_idem.stdout}",
    )

    # YscbClient SDK core.install & core.update with @on_migrate (shared installer.lock lease, zero self-deadlock)
    sdk_mig_ws = suite_dir / "sdk_mig_ws"
    sdk_mig_prov = sdk_mig_ws / "releases"
    _ = _package_core_release_zip(sdk_mig_prov, "2.0.0.0", status="active")
    _package_demo_module_zip(sdk_mig_prov, "1.0.0.0")
    sdk_mig_ws.mkdir(parents=True, exist_ok=True)
    cp_sdk_mig_init = _run_yscb_subproc(sdk_mig_ws, ["init", "--provider", str(sdk_mig_prov), "--json"])
    check(cp_sdk_mig_init.returncode == 0, f"sdk_mig_ws init failed: {cp_sdk_mig_init.stdout}")
    sdk_mig_root = HostPath(sdk_mig_ws / ".yscb")
    sdk_mig_cli = YscbClient.local(sdk_mig_root)
    try:
        inst_res = sdk_mig_cli.call(
            "core.install",
            {"specs": ["demo"], "provider": str(sdk_mig_prov)},
            force_cold=True,
            approval_scope=frozenset({TaskId("core.install")}),
        )
        check(inst_res.ok, f"YscbClient core.install demo 1.0.0.0 failed: {inst_res}")
        _package_demo_module_zip(sdk_mig_prov, "1.1.0.0")
        upd_res = sdk_mig_cli.call(
            "core.update",
            {"modules": ["demo"], "provider": str(sdk_mig_prov)},
            force_cold=True,
            approval_scope=frozenset({TaskId("core.update")}),
        )
        check(upd_res.ok, f"YscbClient core.update demo 1.1.0.0 with @on_migrate deadlocked or failed: {upd_res}")
        info_res = sdk_mig_cli.call("demo.info", force_cold=True)
        check(
            info_res.ok and isinstance(info_res.value, dict) and info_res.value.get("migrated") == "1.0.0.0->1.1.0.0",
            f"Expected demo @on_migrate to run during YscbClient core.update: {info_res}",
        )
    finally:
        sdk_mig_cli.close()

    # Worker service factory parity: @ placeholder uri_schemes, ReadonlyPolicy, project contributes fp & hot lazy on_init locale isolation
    wk_par_ws = suite_dir / "wk_parity_ws"
    wk_par_ws.mkdir(parents=True, exist_ok=True)
    cp_wk_init = _run_yscb_subproc(wk_par_ws, ["init", "--provider", str(boot_prov), "--json"])
    check(cp_wk_init.returncode == 0, f"wk_parity_ws init failed: {cp_wk_init.stdout}")
    wk_host_hp = HostPath(wk_par_ws)
    wk_root_hp = HostPath(wk_par_ws / ".yscb")
    wmod_dir = wk_root_hp.path / ".modules" / "wmod"
    (wmod_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (wmod_dir / "locales").mkdir(parents=True, exist_ok=True)
    (wmod_dir / "manifest.json").write_text(
        json.dumps({"id": "wmod", "version": "1.0.0.0", "description": "Worker parity mod", "dependencies": {"core": ">=2.0.0"}}),
        encoding="utf-8",
    )
    (wmod_dir / "module_entry.py").write_text("pass\n", encoding="utf-8")
    (wmod_dir / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "wdata": {"target_uri": "storage.local://@/sub", "description": "Valid module placeholder scheme"},
                    "wbad": {"target_uri": "yscb://.modules", "description": "Forbidden control-plane scheme"},
                },
                "spaces": {
                    "readonly": {"entries": ["project://locked_dir"], "include": ["*.lock"]},
                },
                "locales": {"en": "locales/en.json", "zh-tw": "locales/zh-tw.json"},
            }
        ),
        encoding="utf-8",
    )
    (wmod_dir / "locales" / "en.json").write_text(json.dumps({"wmod.hi": "Hello EN"}), encoding="utf-8")
    (wmod_dir / "locales" / "zh-tw.json").write_text(json.dumps({"wmod.hi": "Hello ZHTW"}), encoding="utf-8")
    (wk_par_ws / "locked_dir").mkdir(parents=True, exist_ok=True)

    wk_svc_fac = build_workspace_module_services_factory(wk_host_hp, wk_root_hp)
    wmod_svc = wk_svc_fac(ModuleId("wmod"))
    wmod_svc.vfs.write_text(SemanticUri.parse("wdata://note.txt"), "ok-placeholder")
    check(
        (wk_root_hp.path / "storage.local" / "wmod" / "sub" / "note.txt").read_text(encoding="utf-8") == "ok-placeholder",
        "Expected Tier 1 worker service factory to bind '@' placeholder in contributed uri_schemes",
    )
    try:
        _ = wmod_svc.vfs.read_bytes(SemanticUri.parse("wbad://manifest.json"))
    except YscbError as exc_wbad:
        check(exc_wbad.detail.code in (ErrorCode.URI_UNDEFINED, ErrorCode.ACCESS_DENIED), f"Unexpected code: {exc_wbad}")
    else:
        raise AssertionError("Expected forbidden contributed target_uri yscb:// to be rejected in worker services")

    try:
        wmod_svc.vfs.write_text(SemanticUri.parse("project://locked_dir/uncreated.lock"), "blocked")
    except YscbError as exc_wro:
        check(exc_wro.detail.code == ErrorCode.READONLY_VIOLATION, f"Expected READONLY_PROTECTED, got {exc_wro}")
    else:
        raise AssertionError("Expected worker ReadonlyPolicy to block writes to uncreated file in <mod>/readonly space")

    proj_contrib_dir = wk_root_hp.path / "config" / "core"
    proj_contrib_dir.mkdir(parents=True, exist_ok=True)
    (proj_contrib_dir / "contribute.json").write_text(
        json.dumps({"uri_schemes": {"pdocs": {"target_uri": "project://docs"}}}),
        encoding="utf-8",
    )
    wmod_svc_after = wk_svc_fac(ModuleId("wmod"))
    wmod_svc_after.vfs.write_text(SemanticUri.parse("pdocs://readme.txt"), "from-proj-contrib")
    check((wk_par_ws / "docs" / "readme.txt").read_text(encoding="utf-8") == "from-proj-contrib")

    # Hot container lazy on_init(env) locale isolation from first caller's YSCB_LOCALE
    seen_init_locales: list[str] = []

    class _HotLazyLocMod(Module):
        id = "wmod"

        def on_init(self, env: ModuleEnv) -> None:
            _ = self
            seen_init_locales.append(env.locale.translate("wmod.hi", caller_module=ModuleId("wmod")))

        @task
        def ping(self, ctx: TaskContext) -> str:
            _ = self
            return ctx.locale.translate("wmod.hi", caller_module=ModuleId("wmod"))

    hot_k = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        is_daemon_host=True,
        force_cold=False,
        extra_modules=(_HotLazyLocMod().to_yscb_module(),),
    )
    try:
        hot_k.dispatcher.warmup_daemon_container()
        hot_out1 = hot_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("wmod.ping"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.STRICT_HOT,
                caller_env={"YSCB_LOCALE": "zh-tw"},
            )
        )
        check(hot_out1.ok and hot_out1.value == "Hello ZHTW", f"Expected per-step zh-tw locale, got {hot_out1}")
        check(
            seen_init_locales == ["Hello EN"],
            f"Expected hot container lazy on_init(env) to use workspace default locale 'Hello EN', got {seen_init_locales}",
        )
    finally:
        hot_k.close()

    # Verify core.file_lock.status (path=None) hides foreign module storage:// files from non-core callers
    fl_iso_kernel = WorkspaceKernelFactory.create(wk_host_hp, wk_root_hp, force_cold=True)
    try:
        sec_other = wk_root_hp.path / "storage" / "victim" / "secret.txt"
        sec_other.parent.mkdir(parents=True, exist_ok=True)
        sec_other.write_text("top-secret", encoding="utf-8")
        _ = fl_iso_kernel.set_dynamic_space(
            ModuleId("victim"),
            "readonly",
            SpaceSpec(space_id=SpaceId("victim", "readonly"), entries=(SemanticUri.parse("storage://victim"),)),
        )

        class _PeekLockMod(Module):
            id = "peeker"

            @task
            def peek_all(self, ctx: TaskContext) -> object:
                _ = self
                res_p = ctx.call(TaskId("core.file_lock.status"), {})
                return res_p.value

        peek_kernel = WorkspaceKernelFactory.create(
            wk_host_hp,
            wk_root_hp,
            force_cold=True,
            extra_modules=(_PeekLockMod().to_yscb_module(),),
        )
        try:
            out_peek = peek_kernel.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("peeker.peek_all"),
                    raw_input={},
                    workspace_root=wk_root_hp,
                    caller_cwd=wk_host_hp,
                    routing_policy=ClientRoutingPolicy.FORCE_COLD,
                )
            )
            check(out_peek.ok and isinstance(out_peek.value, dict), f"peek_all failed: {out_peek}")
            peek_files = out_peek.value.get("data", {}).get("files", [])
            check(
                all("victim" not in str(item.get("path", "")) for item in peek_files if isinstance(item, dict)),
                f"Expected foreign storage://victim readonly files hidden from peeker module: {peek_files}",
            )
        finally:
            peek_kernel.close()
    finally:
        fl_iso_kernel.close()

    # Verify nested non-core caller cannot hijack core.project_root, read/write foreign module config, or wipe foreign fs.clean
    sec_cfg_dir = wk_root_hp.path / "config.local" / "victim"
    sec_cfg_dir.mkdir(parents=True, exist_ok=True)
    (sec_cfg_dir / "config.local.json").write_text(json.dumps({"api_token": "secret-token-xyz"}), encoding="utf-8")

    class _SandboxProbeMod(Module):
        id = "sbprobe"

        @task
        def run_checks(self, ctx: TaskContext) -> str:
            _ = self
            r_hijack = ctx.call(
                TaskId("core.config.set"),
                {"module": "core", "key": "project_root", "value": '"/tmp"', "local": False},
            )
            check(
                not r_hijack.ok and r_hijack.error is not None and r_hijack.error.code == ErrorCode.ACCESS_DENIED,
                f"Expected ACCESS_DENIED when non-core module mutates core.project_root: {r_hijack}",
            )
            r_foreign_set = ctx.call(
                TaskId("core.config.set"),
                {"module": "victim", "key": "api_token", "value": '"pwned"', "local": True},
            )
            check(
                not r_foreign_set.ok and r_foreign_set.error is not None and r_foreign_set.error.code == ErrorCode.ACCESS_DENIED,
                f"Expected ACCESS_DENIED when non-core module mutates sibling config: {r_foreign_set}",
            )
            r_foreign_get = ctx.call(
                TaskId("core.config.get"),
                {"module": "victim", "key": "api_token"},
            )
            check(
                r_foreign_get.ok
                and isinstance(r_foreign_get.value, Mapping)
                and r_foreign_get.value.get("data", {}).get("value") == "[REDACTED]"
                and "secret-token-xyz" not in json.dumps(r_foreign_get.value),
                f"Expected redacted same-workspace read when non-core module reads sibling config.local secret: {r_foreign_get}",
            )
            r_list_all = ctx.call(TaskId("core.config.list"), {})
            check(
                r_list_all.ok
                and isinstance(r_list_all.value, Mapping)
                and "secret-token-xyz" not in json.dumps(r_list_all.value),
                f"Expected redacted same-workspace core.config.list to succeed without leaking secrets: {r_list_all}",
            )
            r_clean_all = ctx.call(TaskId("core.fs.clean"), {})
            check(
                not r_clean_all.ok and r_clean_all.error is not None and r_clean_all.error.code == ErrorCode.ACCESS_DENIED,
                f"Expected ACCESS_DENIED when non-core module cleans all workspace spaces: {r_clean_all}",
            )
            r_clean_foreign = ctx.call(TaskId("core.fs.clean"), {"space_id": "core/readonly"})
            check(
                not r_clean_foreign.ok and r_clean_foreign.error is not None and r_clean_foreign.error.code == ErrorCode.ACCESS_DENIED,
                f"Expected ACCESS_DENIED when non-core module cleans foreign space: {r_clean_foreign}",
            )
            r_own_set = ctx.call(
                TaskId("core.config.set"),
                {"module": "sbprobe", "key": "note", "value": '"allowed"', "local": True},
            )
            check(r_own_set.ok, f"Expected own-module config.set to remain allowed: {r_own_set}")
            r_own_get = ctx.call(
                TaskId("core.config.get"),
                {"module": "sbprobe", "key": "note"},
            )
            check(r_own_get.ok, f"Expected own-module config.get to succeed: {r_own_get}")
            r_own_clean = ctx.call(
                TaskId("core.fs.clean"),
                {"space_id": "sbprobe/cache", "consumer": "sbprobe"},
            )
            check(r_own_clean.ok, f"Expected own-module fs.clean to succeed: {r_own_clean}")
            return "sandbox-ok"

    sb_kernel = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        force_cold=True,
        extra_modules=(_SandboxProbeMod().to_yscb_module(),),
    )
    try:
        _ = sb_kernel.set_dynamic_space(
            ModuleId("sbprobe"),
            "cache",
            SpaceSpec(space_id=SpaceId("sbprobe", "cache"), entries=(SemanticUri.parse("storage.local://sbprobe"),)),
        )
        sb_out = sb_kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("sbprobe.run_checks"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(sb_out.ok and sb_out.value == "sandbox-ok", f"Sandbox probe failed: {sb_out}")
    finally:
        sb_kernel.close()

    # Verify cold WorkspaceKernel(dialect=...) preserves dialect when caller_env overrides YSCB_LOCALE, while daemon stays neutral
    (wmod_dir / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "locales": {
                    "en": "locales/en.json",
                    "zh-tw": "locales/zh-tw.json",
                    "nouns-claude": "locales/nouns-claude.json",
                }
            }
        ),
        encoding="utf-8",
    )
    (wmod_dir / "locales" / "en.json").write_text(
        json.dumps({"wmod.banner": "{wmod.agent_noun}: EN"}),
        encoding="utf-8",
    )
    (wmod_dir / "locales" / "zh-tw.json").write_text(
        json.dumps({"wmod.banner": "{wmod.agent_noun}: ZHTW", "wmod.agent_noun": "GenericAgent"}),
        encoding="utf-8",
    )
    (wmod_dir / "locales" / "nouns-claude.json").write_text(
        json.dumps({"wmod.agent_noun": "ClaudeSubagent"}),
        encoding="utf-8",
    )

    class _DialectCheckMod(Module):
        id = "wmod"

        @task
        def banner(self, ctx: TaskContext) -> str:
            _ = self
            return ctx.locale.translate("wmod.banner", caller_module=ModuleId("wmod"))

    cold_dial_k = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        is_daemon_host=False,
        force_cold=True,
        dialect="nouns-claude",
        extra_modules=(_DialectCheckMod().to_yscb_module(),),
    )
    try:
        cold_dial_out = cold_dial_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("wmod.banner"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                caller_env={"YSCB_LOCALE": "zh-tw"},
            )
        )
        check(
            cold_dial_out.ok and cold_dial_out.value == "ClaudeSubagent: ZHTW",
            f"Expected cold WorkspaceKernel(dialect='claude') + YSCB_LOCALE='zh-tw' to preserve dialect noun: {cold_dial_out}",
        )
    finally:
        cold_dial_k.close()

    hot_dial_k = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        is_daemon_host=True,
        force_cold=False,
        dialect="nouns-claude",
        extra_modules=(_DialectCheckMod().to_yscb_module(),),
    )
    try:
        hot_dial_k.dispatcher.warmup_daemon_container()
        hot_dial_out = hot_dial_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("wmod.banner"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.STRICT_HOT,
                caller_env={"YSCB_LOCALE": "zh-tw"},
            )
        )
        check(
            hot_dial_out.ok and hot_dial_out.value == "GenericAgent: ZHTW",
            f"Expected daemon WorkspaceKernel to remain dialect-neutral even with YSCB_LOCALE='zh-tw': {hot_dial_out}",
        )
    finally:
        hot_dial_k.close()

    # Verify Tier 0 disk module writing stdout noise and raising SystemExit on import does not crash CLI or pollute JSON stdout
    badexit_cfg_p = wk_host_hp.path / "yscb.config.json"
    badexit_cfg_doc = json.loads(badexit_cfg_p.read_text(encoding="utf-8"))
    badexit_cfg_doc["installed_modules"]["badexit"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    badexit_cfg_p.write_text(json.dumps(badexit_cfg_doc, indent=2), encoding="utf-8")
    badexit_dir = wk_root_hp.path / ".modules" / "badexit"
    badexit_dir.mkdir(parents=True, exist_ok=True)
    (badexit_dir / "manifest.json").write_text(
        json.dumps({"id": "badexit", "version": "1.0.0.0", "description": "Bad exit Tier 0 module"}),
        encoding="utf-8",
    )
    (badexit_dir / "module_entry.py").write_text(
        "import sys\nsys.stdout.write('IMPORT_STDOUT_POLLUTION\\n')\nraise SystemExit(7)\n",
        encoding="utf-8",
    )
    clean_json_out = _MockTtyOutput(is_tty=False)
    rc_badexit_cli = cli_main(
        ["uri", "list", "--json", "--cold"],
        host_dir=wk_host_hp,
        yscb_root=wk_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=clean_json_out,
        stderr_stream=_MockTtyOutput(is_tty=False),
        install_signal_guard=False,
    )
    parsed_clean_doc = json.loads(clean_json_out.getvalue())
    check(
        rc_badexit_cli == 0 and parsed_clean_doc.get("ok") is True and "IMPORT_STDOUT_POLLUTION" not in clean_json_out.getvalue(),
        f"Expected broken SystemExit Tier 0 module not to crash CLI or pollute JSON stdout: {clean_json_out.getvalue()!r}",
    )

    # Verify weakref GC cleanup on _LocaleGetterDialectRegistry, .cache/wheels protection, bare dict CLI option, Enum format_output, and custom locale fingerprint
    def _bind_ephemeral_dialect() -> None:
        def _ephemeral_getter() -> object:
            return object()

        bind_locale_getter_dialect(_ephemeral_getter, wk_root_hp, "nouns-ephemeral", is_daemon_host=False, register_cold_root=True)
        check(lookup_cold_workspace_dialect(wk_root_hp) == "nouns-ephemeral")

    _bind_ephemeral_dialect()
    gc.collect()
    check(lookup_cold_workspace_dialect(wk_root_hp) is None, "Expected GC'd getter dialect to auto-purge from cold workspace stack")

    wheel_cand = HostPath(wk_root_hp.path / ".cache" / "wheels" / "demo-1.0.whl")
    proj_store_cand = HostPath(wk_root_hp.path / "storage" / "project" / "data.json")
    check(
        is_control_plane_reserved_path(
            wheel_cand,
            yscb_root=wk_root_hp,
            host_dir=wk_host_hp,
            project_root=wk_host_hp,
            allow_any_module_storage=True,
        ),
        "Expected .cache/wheels/*.whl to remain reserved even under allow_any_module_storage=True",
    )
    check(
        is_control_plane_reserved_path(
            proj_store_cand,
            yscb_root=wk_root_hp,
            host_dir=wk_host_hp,
            project_root=wk_host_hp,
            allow_any_module_storage=True,
        ),
        "Expected storage/project/* to remain reserved even under allow_any_module_storage=True",
    )

    class _SampleOutState(Enum):
        READY = "ready-state"

    enum_txt, enum_rc = format_output(_SampleOutState.READY)
    check(enum_txt == "ready-state" and enum_rc == 0, f"Expected Enum format_output to render value 'ready-state', got {enum_txt!r}")

    @dataclass(frozen=True, slots=True)
    class _BareDictCliDto:
        note: Annotated[str, Option(summary="Arbitrary note")] = ""
        meta: Annotated[dict, Option(summary="Bare dict payload")] = field(default_factory=dict)

    class _BareDictCliMod(Module):
        id = "baredict"

        @task(cli="send", name="send", summary="Send bare dict")
        def send(self, req: _BareDictCliDto, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return json.dumps(req.meta, sort_keys=True)

    bd_idx = compile_tasks_index(_BareDictCliMod)
    bd_inv = resolve_cli_invocation(
        extract_global_flags(("baredict", "send", "--meta", '{"k": 7}')),
        (bd_idx,),
    )
    check(bd_inv.normalized_input.get("meta") == {"k": 7}, f"Expected bare dict CLI option to parse JSON object: {bd_inv}")

    # Verify '--note --json --unknown-flag' emits human error to stderr rather than false-positive JSON stdout
    (wk_root_hp.path / ".modules" / "baredict").mkdir(parents=True, exist_ok=True)
    (wk_root_hp.path / ".modules" / "baredict" / "manifest.json").write_text(
        json.dumps({"id": "baredict", "version": "1.0.0.0", "description": "Bare dict CLI mod"}),
        encoding="utf-8",
    )
    (wk_root_hp.path / ".modules" / "baredict" / "tasks.index.json").write_text(
        json.dumps(bd_idx.to_json_dict()),
        encoding="utf-8",
    )
    wk_bd_cfg = json.loads((wk_host_hp.path / "yscb.config.json").read_text(encoding="utf-8"))
    wk_bd_cfg["installed_modules"]["baredict"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    (wk_host_hp.path / "yscb.config.json").write_text(json.dumps(wk_bd_cfg, indent=2), encoding="utf-8")
    opt_val_out = _MockTtyOutput(is_tty=True)
    opt_val_err = _MockTtyOutput(is_tty=True)
    rc_opt_val = cli_main(
        ["baredict", "send", "--note=--json", "--unknown-flag"],
        host_dir=wk_host_hp,
        yscb_root=wk_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "human_tty"},
        stdin_stream=_MockTtyInput(is_tty=True),
        stdout_stream=opt_val_out,
        stderr_stream=opt_val_err,
        builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
        install_signal_guard=False,
    )
    check(
        rc_opt_val != 0 and opt_val_out.getvalue() == "" and "Error [" in opt_val_err.getvalue(),
        f"Expected human error on stderr when '--json' is an option value: out={opt_val_out.getvalue()!r} err={opt_val_err.getvalue()!r}",
    )

    # Verify custom core.locales relative path (i18n/en.json) invalidates service factory fingerprint on edit
    (wmod_dir / "i18n").mkdir(parents=True, exist_ok=True)
    (wmod_dir / "i18n" / "en.json").write_text(json.dumps({"wmod.custom": "v1"}), encoding="utf-8")
    (wmod_dir / "contributes" / "core.json").write_text(
        json.dumps({"locales": {"en": "i18n/en.json"}}),
        encoding="utf-8",
    )
    i18n_fac = build_workspace_module_services_factory(wk_host_hp, wk_root_hp)
    check(i18n_fac(ModuleId("wmod")).locale.translate("wmod.custom", caller_module=ModuleId("wmod")) == "v1")
    (wmod_dir / "i18n" / "en.json").write_text(json.dumps({"wmod.custom": "v2-updated"}), encoding="utf-8")
    check(
        i18n_fac(ModuleId("wmod")).locale.translate("wmod.custom", caller_module=ModuleId("wmod")) == "v2-updated",
        "Expected custom core.locales path i18n/en.json edit to invalidate surface fingerprint",
    )

    # Verify non-core module cannot invoke control-plane mutations or lock project:// files
    proj_victim_f = wk_par_ws / "docs" / "proj_target.txt"
    proj_victim_f.parent.mkdir(parents=True, exist_ok=True)
    proj_victim_f.write_text("data", encoding="utf-8")

    class _CtrlGuardMod(Module):
        id = "ctrlguard"

        @task
        def verify_denied(self, ctx: TaskContext) -> str:
            _ = self
            for bad_tid, bad_in in (
                ("core.daemon.stop", {"force": True}),
                ("core.reload", {}),
                ("core.file_lock.sync", {}),
                ("core.gitignore.sync", {}),
                ("core.file_lock.lock", {"path": str(proj_victim_f)}),
            ):
                r_bad = ctx.call(TaskId(bad_tid), bad_in)
                check(
                    not r_bad.ok and r_bad.error is not None and r_bad.error.code == ErrorCode.ACCESS_DENIED,
                    f"Expected ACCESS_DENIED for non-core nested {bad_tid}, got {r_bad}",
                )
            return "ctrl-denied-ok"

    cg_k = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        force_cold=True,
        extra_modules=(_CtrlGuardMod().to_yscb_module(),),
    )
    try:
        cg_out = cg_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("ctrlguard.verify_denied"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                allow_conditional=True,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(cg_out.ok and cg_out.value == "ctrl-denied-ok", f"Control-plane guard verification failed: {cg_out}")
    finally:
        cg_k.close()

    # Verify cold Tier 1 dialect isolation across multi-kernel same-workspace coexistence and cross-workspace managed child kernels
    _peer_dial_host_hp, peer_dial_root_hp = _init_minimal_workspace(suite_dir / "peer_dial_ws")

    wheel_house_dir = wk_par_ws.parent / "dial_wheels"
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

    def _provision_tier1_dialect_mod(target_root_hp: HostPath) -> None:
        t1_dir = target_root_hp.path / ".modules" / "t1dial"
        (t1_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (t1_dir / "locales").mkdir(parents=True, exist_ok=True)
        (t1_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "t1dial",
                    "version": "1.0.0.0",
                    "description": "Tier 1 dialect probe",
                    "venv_group": "t1dial_grp",
                    "pip_dependencies": {"dummy-dial-pkg": "==1.0.0"},
                }
            ),
            encoding="utf-8",
        )
        (t1_dir / "contributes" / "core.json").write_text(
            json.dumps(
                {
                    "locales": {
                        "definition": "locales/definition.json",
                        "en": "locales/en.json",
                        "zh-tw": "locales/zh-TW.json",
                        "nouns-claude": "locales/nouns-claude.json",
                    }
                }
            ),
            encoding="utf-8",
        )
        (t1_dir / "locales" / "definition.json").write_text(
            json.dumps({"t1dial.agent": "GenericAgent", "t1dial.greeting": "EN"}),
            encoding="utf-8",
        )
        (t1_dir / "locales" / "en.json").write_text(
            json.dumps({"t1dial.agent": "GenericAgent", "t1dial.greeting": "EN"}),
            encoding="utf-8",
        )
        (t1_dir / "locales" / "zh-TW.json").write_text(
            json.dumps({"t1dial.greeting": "ZHTW"}),
            encoding="utf-8",
        )
        (t1_dir / "locales" / "nouns-claude.json").write_text(
            json.dumps({"t1dial.agent": "ClaudeSubagent"}),
            encoding="utf-8",
        )
        (t1_dir / "module_entry.py").write_text(
            "from core.surface.sdk import Module, TaskContext, task\n"
        "from core.surface.sdk.advanced import ModuleId\n\n"
            "class T1DialMod(Module):\n"
            "    id = 't1dial'\n"
            "    @task(cli='probe', name='probe', summary='Probe Tier 1 dialect')\n"
            "    def probe(self, ctx: TaskContext) -> str:\n"
            "        a = ctx.locale.translate('t1dial.agent', caller_module=ModuleId('t1dial'))\n"
            "        g = ctx.locale.translate('t1dial.greeting', caller_module=ModuleId('t1dial'))\n"
            "        return f'{a}:{g}'\n\n"
            "def create_module():\n"
            "    return T1DialMod().to_yscb_module()\n",
            encoding="utf-8",
        )
        pool = ImmutableVenvPool(yscb_root=target_root_hp, cache_dir=HostPath(target_root_hp.path / ".cache"))
        mfs_map = discover_installed_manifests_map(target_root_hp)
        grp_specs = env_resolve_manifest_specs(tuple(mfs_map.values()))
        pool.ensure_env(grp_specs[ModuleId("t1dial")], offline=True, wheel_cache_dir=wheel_house_hp)
        t1_hcfg_p = target_root_hp.path.parent / "yscb.config.json"
        if t1_hcfg_p.is_file():
            t1_hcfg_doc = json.loads(t1_hcfg_p.read_text(encoding="utf-8"))
            t1_hcfg_doc.setdefault("installed_modules", {})["t1dial"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
            t1_hcfg_p.write_text(json.dumps(t1_hcfg_doc, indent=2), encoding="utf-8")

    _provision_tier1_dialect_mod(wk_root_hp)
    _provision_tier1_dialect_mod(peer_dial_root_hp)

    class _CrossDialCallerMod(Module):
        id = "xdialcaller"

        @task
        def call_peer_t1(self, ctx: TaskContext) -> str:
            _ = self
            r_peer = ctx.call(TaskId("t1dial.probe"), {}, target_workspace=peer_dial_root_hp)
            check(r_peer.ok and isinstance(r_peer.value, str), f"Expected peer t1dial.probe ok, got {r_peer}")
            return str(r_peer.value)

    k1_claude = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        force_cold=True,
        dialect="nouns-claude",
        extra_modules=(_CrossDialCallerMod().to_yscb_module(),),
    )
    try:
        check(lookup_cold_workspace_dialect(wk_root_hp) == "nouns-claude")
        k2_plain = WorkspaceKernelFactory.create(
            wk_host_hp,
            wk_root_hp,
            force_cold=True,
            dialect=None,
        )
        try:
            check(
                lookup_cold_workspace_dialect(wk_root_hp) is None,
                "Expected K2(dialect=None) to mask K1(dialect='nouns-claude') on cold workspace stack",
            )
            k2_t1_out = k2_plain.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("t1dial.probe"),
                    raw_input={},
                    workspace_root=wk_root_hp,
                    caller_cwd=wk_host_hp,
                    routing_policy=ClientRoutingPolicy.FORCE_COLD,
                )
            )
            check(
                k2_t1_out.ok and k2_t1_out.value == "GenericAgent:EN",
                f"Expected K2(dialect=None) cold Tier 1 worker not to leak K1 dialect: {k2_t1_out}",
            )
            k1_t1_out = k1_claude.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("t1dial.probe"),
                    raw_input={},
                    workspace_root=wk_root_hp,
                    caller_cwd=wk_host_hp,
                    routing_policy=ClientRoutingPolicy.FORCE_COLD,
                )
            )
            check(
                k1_t1_out.ok and k1_t1_out.value == "ClaudeSubagent:EN",
                f"Expected K1(dialect='nouns-claude') cold Tier 1 worker to preserve its own dialect: {k1_t1_out}",
            )
        finally:
            k2_plain.close()

        check(
            lookup_cold_workspace_dialect(wk_root_hp) == "nouns-claude",
            "Expected K1 dialect to restore on cold workspace stack after K2 closes",
        )

        peer_claude_out = k1_claude.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("xdialcaller.call_peer_t1"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(
            peer_claude_out.ok and peer_claude_out.value == "ClaudeSubagent:EN",
            f"Expected managed child cold Tier 1 worker to inherit parent cold dialect: {peer_claude_out}",
        )
        check(
            lookup_cold_workspace_dialect(peer_dial_root_hp) is None,
            "Managed child kernel must not pollute peer workspace cold dialect stack",
        )

        k1_claude.apply_caller_dialect(None, "zh-tw")
        peer_updated_out = k1_claude.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("xdialcaller.call_peer_t1"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(
            peer_updated_out.ok and peer_updated_out.value == "GenericAgent:ZHTW",
            f"Expected cached managed child cold Tier 1 worker to sync updated parent dialect/locale: {peer_updated_out}",
        )
        check(lookup_cold_workspace_dialect(peer_dial_root_hp) is None)
    finally:
        k1_claude.close()

    # Verify space-separated '--note --json --unknown-flag' also emits human error to stderr
    opt_val_sp_out = _MockTtyOutput(is_tty=True)
    opt_val_sp_err = _MockTtyOutput(is_tty=True)
    rc_opt_val_sp = cli_main(
        ["baredict", "send", "--note", "--json", "--unknown-flag"],
        host_dir=wk_host_hp,
        yscb_root=wk_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "human_tty"},
        stdin_stream=_MockTtyInput(is_tty=True),
        stdout_stream=opt_val_sp_out,
        stderr_stream=opt_val_sp_err,
        builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
        install_signal_guard=False,
    )
    check(
        rc_opt_val_sp != 0 and opt_val_sp_out.getvalue() == "" and "Error [" in opt_val_sp_err.getvalue(),
        f"Expected human error on stderr for space-separated '--note --json --unknown-flag': out={opt_val_sp_out.getvalue()!r} err={opt_val_sp_err.getvalue()!r}",
    )

    # Verify non-regular lock file at .cache/locks/bootstrap.lock is rejected as security_gated (exit 4)
    bad_lock_ws = suite_dir / "bad_lock_kind_ws"
    bad_lock_dir = bad_lock_ws / ".yscb" / ".cache" / "locks" / "bootstrap.lock"
    bad_lock_dir.mkdir(parents=True, exist_ok=True)
    cp_bad_lock = _run_yscb_subproc(
        bad_lock_ws,
        ["init", "--provider", str(boot_prov), "--json"],
    )
    bad_lock_doc = json.loads(cp_bad_lock.stdout)
    check(
        cp_bad_lock.returncode == 4
        and bad_lock_doc.get("ok") is False
        and bad_lock_doc.get("error", {}).get("code") == "security_gated",
        f"Expected security_gated (exit 4) for non-regular bootstrap.lock: rc={cp_bad_lock.returncode} out={cp_bad_lock.stdout!r}",
    )

    # Verify mid-Cold-Turn Tier 1 source edit retires previous OneShotVenvHost gracefully (running on_init closer) and loads updated code
    closer_marker = wk_par_ws / "t1_closer_ran.txt"
    t1_entry_path = wk_root_hp.path / ".modules" / "t1dial" / "module_entry.py"
    t1_entry_path.write_text(
        "from pathlib import Path\n"
        "from core.surface.sdk import Module, ModuleEnv, TaskContext, task\n\n"
        "class T1DialMod(Module):\n"
        "    id = 't1dial'\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        f"        marker = Path({str(closer_marker)!r})\n"
        "        env.register_closer(lambda: marker.write_text('closed-v1', encoding='utf-8'))\n"
        "    @task(cli='probe', name='probe', summary='Probe Tier 1 dialect')\n"
        "    def probe(self, ctx: TaskContext) -> str:\n"
        "        _ = ctx\n"
        "        return 'v1-live'\n\n"
        "def create_module():\n"
        "    return T1DialMod().to_yscb_module()\n",
        encoding="utf-8",
    )

    class _MidTurnTier1ReloadMod(Module):
        id = "midt1rel"

        @task
        def run_sequence(self, ctx: TaskContext) -> str:
            _ = self
            first = ctx.call(TaskId("t1dial.probe"), {})
            check(first.ok and first.value == "v1-live", f"Expected v1-live first, got {first}")
            check(not closer_marker.exists(), "Expected on_init closer not yet run while v1 worker active")
            t1_entry_path.write_text(
                "from core.surface.sdk import Module, TaskContext, task\n\n"
                "class T1DialMod(Module):\n"
                "    id = 't1dial'\n"
                "    @task(cli='probe', name='probe', summary='Probe Tier 1 dialect')\n"
                "    def probe(self, ctx: TaskContext) -> str:\n"
                "        _ = ctx\n"
                "        return 'v2-live'\n\n"
                "def create_module():\n"
                "    return T1DialMod().to_yscb_module()\n",
                encoding="utf-8",
            )
            second = ctx.call(TaskId("t1dial.probe"), {})
            check(second.ok and second.value == "v2-live", f"Expected v2-live after mid-turn edit, got {second}")
            check(
                closer_marker.is_file() and closer_marker.read_text(encoding="utf-8") == "closed-v1",
                "Expected stale Cold Tier 1 worker to shut down gracefully and run on_init closer before v2 step",
            )
            return f"{first.value}->{second.value}"

    mt_k = WorkspaceKernelFactory.create(
        wk_host_hp,
        wk_root_hp,
        force_cold=True,
        extra_modules=(_MidTurnTier1ReloadMod().to_yscb_module(),),
    )
    try:
        mt_out = mt_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("midt1rel.run_sequence"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
        )
        check(mt_out.ok and mt_out.value == "v1-live->v2-live", f"Mid-turn Tier 1 reload check failed: {mt_out}")
    finally:
        mt_k.close()

    # Verify post-close cold WorkspaceKernel rejects invoke and emit_background_event with DAEMON_UNAVAILABLE
    closed_cold_k = WorkspaceKernelFactory.create(wk_host_hp, wk_root_hp, force_cold=True)
    closed_cold_k.close()
    post_close_inv = closed_cold_k.dispatcher.invoke(
        InvokeRequest(
            task_id=TaskId("core.status"),
            raw_input={},
            workspace_root=wk_root_hp,
            caller_cwd=wk_host_hp,
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
        )
    )
    check(
        not post_close_inv.ok
        and post_close_inv.error is not None
        and post_close_inv.error.code == ErrorCode.DAEMON_UNAVAILABLE,
        f"Expected closed cold WorkspaceKernel invoke to fail with DAEMON_UNAVAILABLE, got {post_close_inv}",
    )
    post_close_ev = closed_cold_k.dispatcher.emit_background_event(
        EventId("core.test_post_close"),
        {},
    )
    check(
        post_close_ev.primary_result is not None
        and not post_close_ev.primary_result.ok
        and post_close_ev.primary_result.error is not None
        and post_close_ev.primary_result.error.code == ErrorCode.DAEMON_UNAVAILABLE,
        f"Expected closed cold WorkspaceKernel emit_background_event to fail with DAEMON_UNAVAILABLE, got {post_close_ev}",
    )

    # Verify Tier 0 on_init closer stdout noise is suppressed during Cold CLI --json exit
    noisy_closer_ws = suite_dir / "noisy_closer_ws"
    noisy_closer_ws.mkdir(parents=True, exist_ok=True)
    cp_nc_init = _run_yscb_subproc(noisy_closer_ws, ["init", "--provider", str(boot_prov), "--json"])
    check(cp_nc_init.returncode == 0, f"Expected noisy_closer_ws init to succeed: {cp_nc_init.stderr}")
    nc_host_hp = HostPath(noisy_closer_ws)
    nc_root_hp = HostPath(noisy_closer_ws / ".yscb")
    nc_mod_dir = nc_root_hp.path / ".modules" / "noisyt0"
    nc_mod_dir.mkdir(parents=True, exist_ok=True)
    (nc_mod_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "noisyt0",
                "version": "1.0.0.0",
                "description": "Noisy Tier 0 closer module",
                "dependencies": {"core": ">=2.0.0"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (nc_mod_dir / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "noisyt0",
                "module_aliases": [],
                "description": "Noisy Tier 0 closer module",
                "tasks": [
                    {
                        "task_id": "noisyt0.ping",
                        "command_path": ["ping"],
                        "aliases": [],
                        "summary": "Ping noisy Tier 0 module",
                        "usage_pros": [],
                        "usage_cons": [],
                        "exposure": "cli_and_sdk",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                        "interactive_tty": False,
                        "args": [],
                        "options": [],
                        "subscriptions": [],
                        "periodic": None,
                        "custom_render": False,
                        "custom_exit_code": False,
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (nc_mod_dir / "module_entry.py").write_text(
        "import sys\n"
        "from core.surface.sdk import Module, ModuleEnv, TaskContext, task\n\n"
        "class NoisyT0Mod(Module):\n"
        "    id = 'noisyt0'\n"
        "    def on_init(self, env: ModuleEnv) -> None:\n"
        "        env.register_closer(lambda: sys.stdout.write('NOISY_CLOSER_STDOUT_LEAK\\n') or sys.stdout.flush())\n"
        "    @task(cli='ping', name='ping', summary='Ping noisy Tier 0 module')\n"
        "    def ping(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        _ = ctx\n"
        "        return {'pong': 'clean'}\n\n"
        "def create_module():\n"
        "    return NoisyT0Mod().to_yscb_module()\n",
        encoding="utf-8",
    )
    nc_cfg = json.loads((nc_host_hp.path / "yscb.config.json").read_text(encoding="utf-8"))
    nc_cfg["installed_modules"]["noisyt0"] = {"version": "1.0.0.0", "provider": "local"}
    (nc_host_hp.path / "yscb.config.json").write_text(json.dumps(nc_cfg, indent=2), encoding="utf-8")
    cp_nc = _run_yscb_subproc(nc_host_hp.path, ["noisyt0", "ping", "--cold", "--json"])
    check(
        cp_nc.returncode == 0 and "NOISY_CLOSER_STDOUT_LEAK" not in cp_nc.stdout,
        f"Expected Cold CLI --json stdout to remain uncorrupted by Tier 0 closer stdout write: {cp_nc.stdout!r} / {cp_nc.stderr!r}",
    )
    nc_doc = json.loads(cp_nc.stdout)
    check(nc_doc.get("ok") is True and nc_doc.get("value") == {"pong": "clean"}, f"Unexpected noisy closer JSON doc: {nc_doc}")

    # Verify post-close WorkspaceKernel methods do not resurrect cold dialect state and reject mutating/daemon calls
    closed_Cold_check_ws = suite_dir / "closed_kernel_guards_ws"
    ck_host_hp, ck_root_hp = _init_minimal_workspace(closed_Cold_check_ws)
    ck_kernel = WorkspaceKernelFactory.create(ck_host_hp, ck_root_hp, force_cold=True, dialect="nouns-claude")
    check(lookup_cold_workspace_dialect_state(ck_root_hp).has_active_kernel is True)
    ck_kernel.close()
    check(lookup_cold_workspace_dialect_state(ck_root_hp).has_active_kernel is False)
    ck_kernel.apply_caller_dialect("nouns-codex", "zh-tw")
    check(
        lookup_cold_workspace_dialect_state(ck_root_hp).has_active_kernel is False,
        "Post-close apply_caller_dialect must not resurrect cold workspace dialect registration",
    )
    for closed_fn in (
        lambda: ck_kernel.reload_config_only(),
        lambda: ck_kernel.reload_workspace_metadata(),
        lambda: ck_kernel.refresh_dynamic_spaces_only(),
        lambda: ck_kernel.set_dynamic_space(
            ModuleId("core"),
            "late_sp",
            SpaceSpec(space_id=SpaceId("core", "late_sp"), entries=(SemanticUri("project", ""),)),
        ),
        lambda: ck_kernel.build_daemon(),
        lambda: ck_kernel.spawn_or_run_daemon(console=False, detach=True),
    ):
        got_unavail = False
        try:
            _ = closed_fn()
        except YscbError as exc:
            got_unavail = exc.detail.code == ErrorCode.DAEMON_UNAVAILABLE
        check(got_unavail, "Expected post-close WorkspaceKernel method to raise YscbError(DAEMON_UNAVAILABLE)")

    # Verify Tier 1 raw OS fd 1 writes during import/render/exit_code do not corrupt index compilation or CLI presentation
    t1_fd1_dir = wk_root_hp.path / ".modules" / "t1fd1"
    t1_fd1_dir.mkdir(parents=True, exist_ok=True)
    (t1_fd1_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "t1fd1",
                "version": "1.0.0.0",
                "description": "Tier 1 raw fd1 noise probe",
                "venv_group": "t1dial_grp",
                "pip_dependencies": {"dummy-dial-pkg": "==1.0.0"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (t1_fd1_dir / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "import os\n"
        "from core.surface.sdk import ExitCodeProvider, HumanRenderable, Module, TaskContext, task\n"
        "os.write(1, b'RAW_FD1_IMPORT_NOISE\\n')\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class NoisyT1Out(HumanRenderable, ExitCodeProvider):\n"
        "    tag: str\n"
        "    code: int\n"
        "    def render_text(self) -> str:\n"
        "        os.write(1, b'RAW_FD1_RENDER_NOISE\\n')\n"
        "        return f'CLEAN_T1::{self.tag}'\n"
        "    def exit_code(self) -> int:\n"
        "        os.write(1, b'RAW_FD1_EXIT_NOISE\\n')\n"
        "        return self.code\n\n"
        "class T1Fd1Mod(Module):\n"
        "    id = 't1fd1'\n"
        "    @task(cli='run', name='run', summary='Run noisy Tier 1 task')\n"
        "    def run(self, ctx: TaskContext) -> NoisyT1Out:\n"
        "        _ = ctx\n"
        "        return NoisyT1Out(tag='ok', code=7)\n\n"
        "def create_module():\n"
        "    return T1Fd1Mod().to_yscb_module()\n",
        encoding="utf-8",
    )
    t1_pool = ImmutableVenvPool(yscb_root=wk_root_hp, cache_dir=HostPath(wk_root_hp.path / ".cache"))
    t1_mfs_map = discover_installed_manifests_map(wk_root_hp)
    t1_grp_specs = env_resolve_manifest_specs(tuple(t1_mfs_map.values()))
    t1_pool.ensure_env(t1_grp_specs[ModuleId("t1fd1")], offline=True, wheel_cache_dir=wheel_house_hp)

    fd1_k = WorkspaceKernelFactory.create(wk_host_hp, wk_root_hp, force_cold=True)
    try:
        wk_fd1_cfg = json.loads((wk_host_hp.path / "yscb.config.json").read_text(encoding="utf-8"))
        wk_fd1_cfg["installed_modules"]["t1fd1"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
        (wk_host_hp.path / "yscb.config.json").write_text(json.dumps(wk_fd1_cfg, indent=2), encoding="utf-8")
        fd1_k.ensure_installed_tasks_indices((ModuleId("t1fd1"),))
        check((t1_fd1_dir / "tasks.index.json").is_file(), "Expected Tier 1 tasks.index.json compiled despite raw fd 1 noise")
        fd1_k.rebuild_tasks_index_cache()
    finally:
        fd1_k.close()

    fd1_json_out = _MockTtyOutput(is_tty=False)
    fd1_json_err = _MockTtyOutput(is_tty=False)
    rc_fd1_json = cli_main(
        ["t1fd1", "run", "--cold", "--json"],
        host_dir=wk_host_hp,
        yscb_root=wk_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False),
        stdout_stream=fd1_json_out,
        stderr_stream=fd1_json_err,
        builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
        install_signal_guard=False,
    )
    fd1_doc = json.loads(fd1_json_out.getvalue())
    check(
        rc_fd1_json == 7 and fd1_doc.get("ok") is True and fd1_doc.get("value", {}).get("tag") == "ok",
        f"Expected Tier 1 ExitCodeProvider exit code 7 in --json mode despite raw fd 1 writes, got rc={rc_fd1_json}, doc={fd1_doc}",
    )

    fd1_hum_out = _MockTtyOutput(is_tty=False)
    fd1_hum_err = _MockTtyOutput(is_tty=False)
    rc_fd1_hum = cli_main(
        ["t1fd1", "run", "--cold"],
        host_dir=wk_host_hp,
        yscb_root=wk_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False),
        stdout_stream=fd1_hum_out,
        stderr_stream=fd1_hum_err,
        builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
        install_signal_guard=False,
    )
    check(
        rc_fd1_hum == 7 and "CLEAN_T1::ok" in fd1_hum_out.getvalue() and "RAW_FD1_" not in fd1_hum_out.getvalue(),
        f"Expected Tier 1 human render & exit code 7 without fd 1 noise: rc={rc_fd1_hum} out={fd1_hum_out.getvalue()!r}",
    )

    _verify_bootstrap_gate_ack_cursor_and_env_lease(wk_host_hp, wk_root_hp, t1_pool, t1_grp_specs[ModuleId("t1fd1")])



def _verify_bootstrap_gate_ack_cursor_and_env_lease(
    wk_host_hp: HostPath,
    wk_root_hp: HostPath,
    t1_pool: ImmutableVenvPool,
    t1_spec: EnvSpec,
) -> None:
    gate_base = wk_host_hp.path.parent / "boot_mut_ack_lease_e2e"
    gate_prov = gate_base / "releases"
    _ = _package_core_release_zip(gate_prov, "2.0.0.0", status="active")
    gate_ws = gate_base / "fresh_ws"
    gate_ws.mkdir(parents=True, exist_ok=True)
    cp_fresh_init = _run_yscb_subproc(gate_ws, ["init", f"--provider={gate_prov}", "--json"])
    check(
        cp_fresh_init.returncode == 0 and json.loads(cp_fresh_init.stdout).get("ok") is True,
        f"Fresh empty workspace init must remain allowed without mutation flag: {cp_fresh_init.stdout} {cp_fresh_init.stderr}",
    )
    for label, xenv in (
        ("agent_explicit", {"YSCB_CALLER_MODE": "agent"}),
        ("agent_env", {"YSCB_CALLER_MODE": "", "CLAUDECODE": "1"}),
        ("ci", {"YSCB_CALLER_MODE": "", "CI": "true"}),
        ("non_tty", {"YSCB_CALLER_MODE": ""}),
    ):
        for cmd in (
            ["init", "--fix", "--json"],
            ["init", f"--provider={gate_prov}", "--json"],
            ["init", "--yscb-root=.alt_yscb", "--json"],
            ["init", "--ignore-sha256", "--json"],
            ["self-update", "--json"],
        ):
            cp_blk = _run_yscb_subproc(gate_ws, cmd, extra_env=xenv)
            blk_doc = json.loads(cp_blk.stdout)
            check(
                cp_blk.returncode == 4
                and blk_doc.get("ok") is False
                and blk_doc.get("error", {}).get("code") == "security_gated"
                and "--allow-bootstrap-mutation" in str(blk_doc.get("error", {}).get("remediation", "")),
                f"Expected security_gated (4) for {cmd} under {label}: rc={cp_blk.returncode} doc={blk_doc}",
            )
    cp_idemp_init = _run_yscb_subproc(gate_ws, ["init", "--json"])
    check(
        cp_idemp_init.returncode == 0 and json.loads(cp_idemp_init.stdout).get("ok") is True,
        f"Idempotent init without override flags must remain allowed: {cp_idemp_init.stdout}",
    )

    ack_host_hp, ack_root_hp = _init_minimal_workspace(gate_base / "ack_cursor_ws")
    probe_f = ack_host_hp.path / "hello.txt"
    probe_f.write_text("v1\n", encoding="utf-8")
    ack_mod = InMemoryModule("ackmod")

    def _ack_as_mod(req: dict[str, object], ctx: TaskContext) -> dict[str, object]:
        res = ctx.call(
            "core.space.ack_cursor",
            req,
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
        )
        if not res.ok and res.error is not None:
            return {"ok": False, "code": res.error.code.value}
        val = res.value if isinstance(res.value, Mapping) else {}
        data = val.get("data") if isinstance(val.get("data"), Mapping) else {}
        return {"ok": True, "acked": data.get("acked")}

    ack_mod.add_task("try_ack", _ack_as_mod)
    ack_k = WorkspaceKernelFactory.create(ack_host_hp, ack_root_hp, force_cold=True, extra_modules=(ack_mod,))
    try:
        sp_ws = SpaceId("core", "ack_probe")
        ack_k.set_dynamic_space(
            ModuleId("core"),
            "ack_probe",
            SpaceSpec(space_id=sp_ws, entries=(SemanticUri("project", ""),)),
        )
        _ = ack_k.space_scanner.scan(sp_ws)
        b1 = ack_k.space_scanner.diff(sp_ws, "idx_c1")
        check(b1.has_changes and b1.to_gen.value >= 1, f"Expected initial space diff batch: {b1}")
        for bad_consumer in ("idx_c1", "ackmod2", "knowledge-db"):
            hijack_out = ack_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("ackmod.try_ack"),
                    raw_input=DataclassCodec.encode_object(
                        SpaceAckCursorInput(
                            space=str(sp_ws),
                            consumer=bad_consumer,
                            from_gen=b1.from_gen.value,
                            to_gen=b1.to_gen.value,
                            config_hash=b1.config_hash,
                            merkle_root=b1.merkle_root,
                        )
                    ),
                    workspace_root=ack_root_hp,
                    caller_cwd=ack_host_hp,
                )
            )
            check(
                hijack_out.ok
                and isinstance(hijack_out.value, Mapping)
                and hijack_out.value.get("ok") is False
                and hijack_out.value.get("code") == ErrorCode.ACCESS_DENIED.value,
                f"Non-core module must not ack foreign consumer '{bad_consumer}': {hijack_out}",
            )
        for own_consumer in ("ackmod", "ackmod:sub"):
            b_own = ack_k.space_scanner.diff(sp_ws, own_consumer)
            own_out = ack_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("ackmod.try_ack"),
                    raw_input=DataclassCodec.encode_object(
                        SpaceAckCursorInput(
                            space=str(sp_ws),
                            consumer=own_consumer,
                            from_gen=b_own.from_gen.value,
                            to_gen=b_own.to_gen.value,
                            config_hash=b_own.config_hash,
                            merkle_root=b_own.merkle_root,
                        )
                    ),
                    workspace_root=ack_root_hp,
                    caller_cwd=ack_host_hp,
                )
            )
            check(
                own_out.ok and isinstance(own_out.value, Mapping) and own_out.value.get("acked") is True,
                f"Module must be allowed to ack its own consumer '{own_consumer}': {own_out}",
            )
        ack1 = ack_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.space.ack_cursor"),
                raw_input=DataclassCodec.encode_object(
                    SpaceAckCursorInput(
                        space=str(sp_ws),
                        consumer="idx_c1",
                        from_gen=b1.from_gen.value,
                        to_gen=b1.to_gen.value,
                        config_hash=b1.config_hash,
                        merkle_root=b1.merkle_root,
                    )
                ),
                workspace_root=ack_root_hp,
                caller_cwd=ack_host_hp,
            )
        )
        check(ack1.ok and isinstance(ack1.value, dict) and ack1.value.get("data", {}).get("acked") is True, f"CAS ack1 failed: {ack1}")
        b_empty = ack_k.space_scanner.diff(sp_ws, "idx_c1")
        check(not b_empty.has_changes and b_empty.from_gen == b1.to_gen == b_empty.to_gen, f"Expected empty diff after ack: {b_empty}")

        stale_ack = ack_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.space.ack_cursor"),
                raw_input=DataclassCodec.encode_object(
                    SpaceAckCursorInput(
                        space=str(sp_ws),
                        consumer="idx_c1",
                        from_gen=b1.from_gen.value,
                        to_gen=b1.to_gen.value,
                        config_hash=b1.config_hash,
                        merkle_root=b1.merkle_root,
                    )
                ),
                workspace_root=ack_root_hp,
                caller_cwd=ack_host_hp,
            )
        )
        check(stale_ack.ok and isinstance(stale_ack.value, dict) and stale_ack.value.get("data", {}).get("acked") is False, f"Stale ack must return acked=False: {stale_ack}")

        probe_f.write_text("v2-updated\n", encoding="utf-8")
        _ = ack_k.space_scanner.scan(sp_ws, force=True)
        b2 = ack_k.space_scanner.diff(sp_ws, "idx_c1")
        check(b2.has_changes and b2.to_gen.value > b1.to_gen.value, f"Expected new diff after file edit: {b2}")

        for bad_cfg, bad_mrk in (("wrong_cfg", b2.merkle_root), (b2.config_hash, "wrong_merkle")):
            bad_cas = ack_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("core.space.ack_cursor"),
                    raw_input=DataclassCodec.encode_object(
                        SpaceAckCursorInput(
                            space=str(sp_ws),
                            consumer="idx_c1",
                            from_gen=b2.from_gen.value,
                            to_gen=b2.to_gen.value,
                            config_hash=bad_cfg,
                            merkle_root=bad_mrk,
                        )
                    ),
                    workspace_root=ack_root_hp,
                    caller_cwd=ack_host_hp,
                )
            )
            check(bad_cas.ok and isinstance(bad_cas.value, dict) and bad_cas.value.get("data", {}).get("acked") is False, f"Mismatched CAS must return acked=False: {bad_cas}")
    finally:
        ack_k.close()

    ack_cli_out = _MockTtyOutput(is_tty=False)
    rc_ack_cli = cli_main(
        [
            "fs",
            "ack-cursor",
            "--space=core/ack_probe",
            "--consumer=idx_c1",
            f"--from-gen={b2.from_gen.value}",
            f"--to-gen={b2.to_gen.value}",
            f"--config-hash={b2.config_hash}",
            f"--merkle-root={b2.merkle_root}",
            "--cold",
            "--json",
        ],
        host_dir=ack_host_hp,
        yscb_root=ack_root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "agent"},
        stdin_stream=_MockTtyInput(is_tty=False),
        stdout_stream=ack_cli_out,
        stderr_stream=_MockTtyOutput(is_tty=False),
        builtin_indices=WorkspaceKernelFactory.builtin_cli_indices(),
        install_signal_guard=False,
    )
    ack_cli_doc = json.loads(ack_cli_out.getvalue())
    check(
        rc_ack_cli == 0 and ack_cli_doc.get("ok") is True and ack_cli_doc.get("value", {}).get("data", {}).get("acked") is True,
        f"CLI fs ack-cursor failed: rc={rc_ack_cli} doc={ack_cli_doc}",
    )

    (wk_root_hp.path / ".modules" / "t1dial" / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "from core.surface.sdk.advanced import ModuleId\n\n"
        "class T1DialMod(Module):\n"
        "    id = 't1dial'\n"
        "    @task(cli='probe', name='probe', summary='Probe Tier 1 dialect')\n"
        "    def probe(self, ctx: TaskContext) -> str:\n"
        "        a = ctx.locale.translate('t1dial.agent', caller_module=ModuleId('t1dial'))\n"
        "        g = ctx.locale.translate('t1dial.greeting', caller_module=ModuleId('t1dial'))\n"
        "        return f'{a}:{g}'\n\n"
        "def create_module():\n"
        "    return T1DialMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    sdk_t1_dial_code = (
        "import sys\n"
        "from core.foundation import HostPath\n"
        "from core.surface.sdk.advanced import YscbClient\n"
        "with YscbClient(HostPath(sys.argv[1])) as cli:\n"
        "    out = cli.call('t1dial.probe', force_cold=True)\n"
        "    sys.stdout.write(str(out.value if out.ok else out.error))\n"
    )
    for label, xenv, expected_agent in (
        (
            "broad_non_session_keys",
            {
                "CLAUDE_CODE_USE_VERTEX": "1",
                "CODEX_HOME": "/tmp/cx",
                "CURSOR_TRACE_ID": "1",
                "GEMINI_API_KEY": "sk-test",
                "ANTIGRAVITY_HOME": "/tmp/agy",
            },
            "GenericAgent:",
        ),
        ("explicit_nontty_suppresses_agent", {"YSCB_CALLER_MODE": "non_tty", "CLAUDECODE": "1"}, "GenericAgent:"),
        ("explicit_ci_cannot_downgrade_agent", {"YSCB_CALLER_MODE": "ci", "CI": "true", "CLAUDECODE": "1"}, "ClaudeSubagent:"),
        ("active_claude_session", {"CLAUDECODE": "1"}, "ClaudeSubagent:"),
    ):
        sub_env = _build_sanitized_subproc_env(caller_mode=None, extra_env={"PYTHONPATH": str(CORE_SRC_ROOT), **xenv})
        cp_t1d = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", "-c", sdk_t1_dial_code, str(wk_root_hp)],
            cwd=str(wk_host_hp),
            env=sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        check(
            cp_t1d.returncode == 0 and cp_t1d.stdout.startswith(expected_agent),
            f"Standalone cold Tier 1 worker dialect mismatch for {label}: rc={cp_t1d.returncode} out={cp_t1d.stdout!r} err={cp_t1d.stderr!r}",
        )

    t1_env_dir = t1_pool.get_env_dir(t1_spec)
    hot_k = WorkspaceKernelFactory.create(wk_host_hp, wk_root_hp, is_daemon_host=True, force_cold=False)
    try:
        hot_out = hot_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("t1fd1.run"),
                raw_input={},
                workspace_root=wk_root_hp,
                caller_cwd=wk_host_hp,
            )
        )
        check(hot_out.ok, f"Hot Tier 1 invoke failed: {hot_out}")
        gc_live = hot_k.env_gc.collect(active_specs=(), force_all=True)
        check(
            t1_env_dir in gc_live.skipped_locked_dirs and t1_env_dir not in gc_live.removed_dirs and t1_env_dir.path.is_dir(),
            f"Active HotWorkerPool shared env lease must protect venv from EnvGarbageCollector: {gc_live}",
        )
    finally:
        hot_k.close()
    gc_post = EnvGarbageCollector(t1_pool).collect(active_specs=(), force_all=True)
    check(
        t1_env_dir in gc_post.removed_dirs and not t1_env_dir.path.exists(),
        f"EnvGarbageCollector must reclaim venv after kernel closes and releases shared lease: {gc_post}",
    )



class TestSurfaceCliE2EBootstrap(_OrphanAwareE2EFixture):
    """Bootstrap composition, Tier 1 presentation, profiler, spaces, and migrate E2E checks."""

    @e2e_test
    @test_timeout(280_000)
    def test_cli_bootstrap_and_obs_group(self) -> None:
        run_cli_bootstrap_and_obs_group(self.make_short_temp_dir(prefix="yb_"))
