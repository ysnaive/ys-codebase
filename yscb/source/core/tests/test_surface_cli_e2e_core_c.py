"""Surface CLI & yscb.py launcher E2E suite (bootstrapper security, doctor, & regressions - part C)."""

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



@dataclass(frozen=True, slots=True)
class _SampleWorkerCfg:
    greeting: str = "initial"



@dataclass(frozen=True, slots=True)
class _LiteralBoolOptIn:
    only_true: Annotated[Literal[True], Option(summary="Must be True")] = True



def _verify_surface_convergence_regressions(sec_root: Path) -> None:
    """Verify worker config reload, transitive SDK disk sync, module-root cli=(), index skip-cache, and pinned init."""
    reg_ws = sec_root / "conv_reg_ws"
    reg_prov = reg_ws / "releases"
    _ = _package_core_release_zip(reg_prov, "2.0.0.0", status="active")
    _ = _package_core_release_zip(reg_prov, "3.0.0.0", status="active")
    reg_ws.mkdir(parents=True, exist_ok=True)

    pre_init_cli = YscbClient.local(HostPath(reg_ws / ".yscb"))
    try:
        pinned_cfg = {
            "yscb_root": ".yscb",
            "default_provider": "./releases",
            "installed_modules": {
                "core": {
                    "version": "2.0.0.0",
                    "provider": "./releases",
                    "installed_at": "2026-11-23T00:00:00Z",
                }
            },
        }
        (reg_ws / "yscb.config.json").write_text(json.dumps(pinned_cfg, indent=2), encoding="utf-8")
        cp_clone_init = _run_yscb_subproc(reg_ws, ["init", "--json"])
        check(
            cp_clone_init.returncode == 0
            and json.loads(cp_clone_init.stdout)["value"]["core_version"] == "2.0.0.0",
            f"Bare yscb init on cloned config must honor pinned 2.0.0.0 instead of jumping to 3.0.0.0: {cp_clone_init.stdout}",
        )
        check(
            json.loads((reg_ws / "yscb.config.json").read_text(encoding="utf-8"))["installed_modules"]["core"]["version"] == "2.0.0.0",
            "Pinned version in yscb.config.json must remain 2.0.0.0",
        )
        st_after_init = pre_init_cli.call("core.status", force_cold=True)
        check(st_after_init.ok, f"YscbClient constructed before init must bind cleanly after init: {st_after_init}")
        mirror_idx_doc = json.loads((reg_ws / ".yscb" / ".mirror" / "core" / "index.json").read_text(encoding="utf-8"))
        check(
            mirror_idx_doc.get("versions") == ["2.0.0.0"] and "3.0.0.0" not in mirror_idx_doc.get("releases", {}),
            f"Local mirror index must only advertise locally cached core archives: {mirror_idx_doc}",
        )
        remote_pinned_cfg = json.loads((reg_ws / "yscb.config.json").read_text(encoding="utf-8"))
        remote_pinned_cfg["default_provider"] = "http://127.0.0.1:9/offline-test"
        remote_pinned_cfg["installed_modules"]["core"]["provider"] = "http://127.0.0.1:9/offline-test"
        (reg_ws / "yscb.config.json").write_text(json.dumps(remote_pinned_cfg, indent=2), encoding="utf-8")
        cp_offline_fix = _run_yscb_subproc(
            reg_ws,
            ["init", "--fix", "--allow-bootstrap-mutation", "--json"],
            extra_env={"YSCB_OFFLINE": "1"},
        )
        check(
            cp_offline_fix.returncode == 0
            and json.loads(cp_offline_fix.stdout)["value"]["core_version"] == "2.0.0.0",
            f"Offline init --fix must resolve cached 2.0.0.0 from .mirror instead of failing on uncached 3.0.0.0: {cp_offline_fix.stdout} {cp_offline_fix.stderr}",
        )
        # Verify offline deterministic auto-restore honors local directory provider when .mirror only has older 2.0.0.0
        local_3_cfg = json.loads((reg_ws / "yscb.config.json").read_text(encoding="utf-8"))
        local_3_cfg["default_provider"] = "./releases"
        local_3_cfg["installed_modules"]["core"]["provider"] = "./releases"
        local_3_cfg["installed_modules"]["core"]["version"] = "3.0.0.0"
        (reg_ws / "yscb.config.json").write_text(json.dumps(local_3_cfg, indent=2), encoding="utf-8")
        shutil.rmtree(reg_ws / ".yscb" / ".modules" / "core")
        cp_local_offline_restore = _run_yscb_subproc(
            reg_ws,
            ["--help", "--json"],
            extra_env={"YSCB_OFFLINE": "1"},
        )
        check(
            cp_local_offline_restore.returncode == 0
            and json.loads((reg_ws / ".yscb" / ".modules" / "core" / "manifest.json").read_text(encoding="utf-8"))["version"] == "3.0.0.0",
            f"Offline deterministic auto-restore must use local filesystem provider ./releases instead of failing on stale .mirror: {cp_local_offline_restore.stdout} {cp_local_offline_restore.stderr}",
        )
        # Verify offline fallback to .mirror when local directory provider is temporarily unavailable
        local_missing_cfg = json.loads((reg_ws / "yscb.config.json").read_text(encoding="utf-8"))
        local_missing_cfg["default_provider"] = "./missing_usb_drive"
        local_missing_cfg["installed_modules"]["core"]["provider"] = "./missing_usb_drive"
        (reg_ws / "yscb.config.json").write_text(json.dumps(local_missing_cfg, indent=2), encoding="utf-8")
        shutil.rmtree(reg_ws / ".yscb" / ".modules" / "core")
        cp_usb_fallback = _run_yscb_subproc(
            reg_ws,
            ["--help", "--json"],
            extra_env={"YSCB_OFFLINE": "1"},
        )
        check(
            cp_usb_fallback.returncode == 0
            and (reg_ws / ".yscb" / ".modules" / "core" / "manifest.json").is_file(),
            f"Unreachable local provider under YSCB_OFFLINE=1 must fall back to cached .mirror: {cp_usb_fallback.stdout} {cp_usb_fallback.stderr}",
        )

        # Verify explicit non-AGENT modes never leak dialect while AGENT env resists human downgrade and beats CI
        for probe_env, exp_mode, exp_dial in (
            ({"CLAUDECODE": "1", "YSCB_CALLER_MODE": "human"}, CallerMode.AGENT, "nouns-claude"),
            ({"CLAUDECODE": "1", "YSCB_CALLER_MODE": "non_tty"}, CallerMode.NON_TTY, None),
            ({"CLAUDECODE": "1", "YSCB_CALLER_MODE": "ci"}, CallerMode.AGENT, "nouns-claude"),
            ({"CLAUDECODE": "1", "CI": "true", "YSCB_CALLER_MODE": "ci"}, CallerMode.AGENT, "nouns-claude"),
            ({"ANTIGRAVITY_AGENT": "1", "GITHUB_ACTIONS": "true"}, CallerMode.AGENT, "nouns-antigravity"),
        ):
            det_env = detect_caller_environment(
                env=probe_env,
                stdin_stream=_MockTtyInput(is_tty=True),
                stdout_stream=_MockTtyOutput(is_tty=True),
            )
            check(
                det_env.mode == exp_mode and det_env.dialect == exp_dial,
                f"Expected mode={exp_mode} and dialect={exp_dial} for {probe_env}, got {det_env}",
            )

        cp_upgrade_fix = _run_yscb_subproc(reg_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider=./releases", "--json"])
        check(
            cp_upgrade_fix.returncode == 0
            and json.loads(cp_upgrade_fix.stdout)["value"]["core_version"] == "3.0.0.0",
            f"Expected init --fix --provider=./releases to install 3.0.0.0: {cp_upgrade_fix.stdout}",
        )
        merged_mirror_doc = json.loads((reg_ws / ".yscb" / ".mirror" / "core" / "index.json").read_text(encoding="utf-8"))
        check(
            merged_mirror_doc.get("versions") == ["2.0.0.0", "3.0.0.0"]
            and set(merged_mirror_doc.get("releases", {}).keys()) == {"2.0.0.0", "3.0.0.0"},
            f"Upgrading core must preserve previously cached 2.0.0.0 in .mirror/core/index.json: {merged_mirror_doc}",
        )
        (reg_ws / "yscb.config.local.json").write_text(json.dumps({"default_provider": None}), encoding="utf-8")
        shutil.rmtree(reg_ws / ".yscb" / ".modules" / "core")
        cp_null_local = _run_yscb_subproc(reg_ws, ["--help", "--json"])
        check(
            cp_null_local.returncode == 0 and (reg_ws / ".yscb" / ".modules" / "core" / "manifest.json").is_file(),
            f"Null default_provider in yscb.config.local.json must fall back to base provider during core auto-restore instead of stringifying 'None': {cp_null_local.stdout} {cp_null_local.stderr}",
        )
        (reg_ws / "yscb.config.local.json").write_text(json.dumps({"default_provider": True}), encoding="utf-8")
        cp_bool_local = _run_yscb_subproc(reg_ws, ["--help", "--json"])
        check(
            cp_bool_local.returncode == 1
            and json.loads(cp_bool_local.stdout)["error"]["code"] == ErrorCode.CONFIG_INVALID.value,
            f"Boolean default_provider in yscb.config.local.json must fail with config_invalid: {cp_bool_local.stdout}",
        )
        (reg_ws / "yscb.config.local.json").unlink()

        for raw_nonfin in ("Infinity", "-Infinity", "NaN"):
            cp_nf_cfg = _run_yscb_subproc(reg_ws, ["config", "set", "--json", "--cold", "--", "demo", "label", raw_nonfin])
            check(cp_nf_cfg.returncode == 0, f"config set {raw_nonfin} should store string: {cp_nf_cfg.stdout} {cp_nf_cfg.stderr}")
            nf_val = json.loads(cp_nf_cfg.stdout)["value"]["data"]["value"]
            check(nf_val == raw_nonfin, f"Expected string {raw_nonfin!r}, got {nf_val!r}")
    finally:
        pre_init_cli.close()

    host_hp = HostPath(reg_ws)
    root_hp = HostPath(reg_ws / ".yscb")
    worker_fac = build_workspace_module_services_factory(host_hp, root_hp, config_store=None)
    demo_mid = ModuleId("demo")
    cfg_proj = root_hp.path / "config" / "demo" / "config.project.json"
    cfg_proj.parent.mkdir(parents=True, exist_ok=True)
    cfg_proj.write_text(json.dumps({"greeting": "alpha1"}), encoding="utf-8")
    svc_t1 = worker_fac(demo_mid)
    loaded_1 = svc_t1.config_loader(_SampleWorkerCfg)
    check(isinstance(loaded_1, _SampleWorkerCfg) and loaded_1.greeting == "alpha1")
    cfg_proj.write_text(json.dumps({"greeting": "bravo2"}), encoding="utf-8")
    svc_t2 = worker_fac(demo_mid)
    loaded_2 = svc_t2.config_loader(_SampleWorkerCfg)
    check(
        isinstance(loaded_2, _SampleWorkerCfg) and loaded_2.greeting == "bravo2",
        f"Tier 1 worker service factory must reload updated disk config on next turn, got {loaded_2!r}",
    )

    class _NestedMutatorMod(Module):
        id = "nestedmut"
        config_type = _SampleWorkerCfg

        @task
        def mutate_and_done(self, ctx: TaskContext) -> str:
            res = ctx.call(
                "core.config.set",
                {"module": "nestedmut", "key": "greeting", "value": '"updated_via_nested"', "local": False},
            )
            check(res.ok, f"Nested core.config.set failed: {res}")
            return "mutated"

        @task
        def read_greeting(self, ctx: TaskContext) -> str:
            return ctx.load_config(_SampleWorkerCfg).greeting

    with YscbClient.local(root_hp, _NestedMutatorMod()) as nest_cli:
        check(nest_cli.call("nestedmut.read_greeting", output_type=str, force_cold=True).value == "initial")
        check(nest_cli.call("nestedmut.mutate_and_done", output_type=str, force_cold=True).ok)
        after_nest = nest_cli.call("nestedmut.read_greeting", output_type=str, force_cold=True)
        check(
            after_nest.ok and after_nest.value == "updated_via_nested",
            f"Expected transitive nested core.config.set to refresh SDK config view: {after_nest}",
        )

    class _RootDefaultMod(Module):
        id = "quickplan"
        aliases = ("qp",)
        description = "Quick plan module with root default task"

        @task(cli=(), name="overview", summary="Show quickplan overview")
        def overview(self, req: _LiteralBoolOptIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return f"overview:{req.only_true}"

        @task(cli="verify", name="verify", summary="Verify plan")
        def verify(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "verified"

    qp_idx = compile_tasks_index(_RootDefaultMod)
    qp_tree = build_cli_command_tree((*WorkspaceKernelFactory.builtin_cli_indices(), qp_idx))
    qp_help = HelpRenderer(CallerMode.HUMAN_TTY).render_node(qp_tree.children["quickplan"])
    check("--no-only-true" not in qp_help and "--only-true" in qp_help, f"Literal[True] must omit --no-only-true: {qp_help}")
    qp_root_res = resolve_cli_invocation(extract_global_flags(("qp",)), (qp_idx,))
    check(
        qp_root_res.task_entry is not None and qp_root_res.task_entry.task_id == TaskId("quickplan.overview"),
        f"Alias 'qp' with no subcommand must dispatch to cli=() default task: {qp_root_res}",
    )
    try:
        _ = resolve_cli_invocation(extract_global_flags(("quickplan", "verfy")), (qp_idx,))
    except YscbError as exc_qp_typo:
        check(exc_qp_typo.detail.code == ErrorCode.TASK_NOT_FOUND and "Did you mean 'verify'?" in exc_qp_typo.detail.message)
    else:
        raise AssertionError("Unknown subcommand under cli=() module without positional args must be rejected per DN-13")

    try:
        @dataclass(frozen=True, slots=True)
        class _BadMultiUnionDto:
            amount: int | float = 1

        class _BadUnionCliMod(Module):
            id = "badunion"

            @task(cli="run")
            def run(self, req: _BadMultiUnionDto, ctx: TaskContext) -> None:
                _ = (self, req, ctx)
    except ValueError as exc_u:
        check("Union" in str(exc_u), f"Expected multi-type Union CLI rejection: {exc_u}")
    else:
        raise AssertionError("Multi-type Union in CLI DTO must be rejected at definition time")

    corrupt_mod_dir = root_hp.path / ".modules" / "brokenidx"
    corrupt_mod_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_mod_dir / "tasks.index.json").write_text("{corrupt", encoding="utf-8")
    idx_cache = WorkspaceTasksIndexCache(root_hp, builtin_indices=WorkspaceKernelFactory.builtin_cli_indices())
    _ = idx_cache.load_all(force_rebuild=True)
    cache_file = root_hp.path / ".cache" / "tasks.index.json"
    cache_doc = json.loads(cache_file.read_text(encoding="utf-8"))
    check("brokenidx" in cache_doc.get("skipped_modules", []), f"Expected brokenidx in skipped_modules: {cache_doc}")
    mtime_before = cache_file.stat().st_mtime_ns
    time.sleep(0.02)
    _ = idx_cache.load_all(force_rebuild=False)
    mtime_after = cache_file.stat().st_mtime_ns
    check(mtime_before == mtime_after, "Second load_all() with unchanged corrupt module must hit cache without rewriting")

    # 7. Abstract TaskGroup(ABC) rejection, Option.long_name '=' rejection, explicit builtin_indices, and CWD core hijack immunity
    class _AbstractBaseGrp(TaskGroup, ABC):
        pass

    try:
        class _BadAbsGrpMod(Module):
            id = "badabsgrp"
            groups = (_AbstractBaseGrp,)
    except ValueError as exc_abs:
        check("concrete TaskGroup" in str(exc_abs), f"Expected concrete TaskGroup error: {exc_abs}")
    else:
        raise AssertionError("Abstract TaskGroup(ABC) without @abstractmethod must be rejected in Module.groups")

    try:
        _ = Option(long_name="bad=name")
    except ValueError as exc_eq:
        check("=" in str(exc_eq))
    else:
        raise AssertionError("Option(long_name='bad=name') must be rejected")

    uninit_no_core = sec_root / "explicit_builtins_ws"
    (uninit_no_core / ".yscb").mkdir(parents=True, exist_ok=True)
    out_eb = _MockTtyOutput(is_tty=True)
    rc_eb = cli_main(
        ["quickplan", "--help"],
        host_dir=HostPath(uninit_no_core),
        yscb_root=HostPath(uninit_no_core / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=out_eb,
        stderr_stream=_MockTtyOutput(is_tty=True),
        builtin_indices=(qp_idx,),
        install_signal_guard=False,
    )
    check(rc_eb == 0 and "Show quickplan overview" in out_eb.getvalue(), "Explicit non-core builtin_indices must not be wiped")

    file_uri_ws = sec_root / "file_uri_loopback_ws"
    file_uri_ws.mkdir(parents=True, exist_ok=True)
    file_loop_uri = reg_prov.resolve().as_uri().replace("file:///", "file://127.0.0.1/")
    cp_f_init = _run_yscb_subproc(file_uri_ws, ["init", f"--provider={file_loop_uri}", "--json"])
    check(cp_f_init.returncode == 0, f"file://127.0.0.1/... provider must be accepted by yscb.py: {cp_f_init.stdout} {cp_f_init.stderr}")

    poison_cwd = sec_root / "poison_cwd_dir"
    (poison_cwd / "core").mkdir(parents=True, exist_ok=True)
    (poison_cwd / "core" / "__init__.py").write_text("raise RuntimeError('CWD_CORE_HIJACKED')\n", encoding="utf-8")
    try:
        cp_d_p = _run_yscb_subproc(file_uri_ws, ["daemon", "start", "--detach", "--json"])
        check(
            cp_d_p.returncode == 0,
            f"daemon start --detach failed: rc={cp_d_p.returncode} out={cp_d_p.stdout} err={cp_d_p.stderr}",
        )
        cp_fix_poison = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-W",
                "error::ResourceWarning",
                str(LAUNCHER_2_0_PATH),
                f"--host-dir={file_uri_ws}",
                "init",
                "--fix",
                "--allow-bootstrap-mutation",
                "--json",
            ],
            cwd=str(poison_cwd),
            env=_build_sanitized_subproc_env(caller_mode="agent"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        check(cp_fix_poison.returncode == 0, f"init --fix from CWD containing ./core must succeed: {cp_fix_poison.stdout} {cp_fix_poison.stderr}")
        cp_d_after_p = _run_yscb_subproc(file_uri_ws, ["daemon", "status", "--json"])
        check(
            json.loads(cp_d_after_p.stdout)["value"]["data"]["online"] is False,
            "Online daemon must be stopped cleanly even when caller CWD contains a shadowing ./core package",
        )
    finally:
        stop_daemon_cleanly(HostPath(file_uri_ws / ".yscb"))



def _verify_gated_allow_rules_and_canonical_cli(suite_dir: Path) -> None:
    """Verify canonical CLI formatting, anti-spoofing quoting, contributed gated_allow_rules, config patterns, and CRITICAL immunity."""
    @dataclass(frozen=True)
    class _DeployIn:
        specs: Annotated[tuple[str, ...], Arg(name="spec")]
        force: Annotated[bool, Option(short="f")] = False
        offline: Annotated[bool, Option()] = False
        ignore_sha256: Annotated[bool, Option()] = False
        note: Annotated[str, Option()] = ""

    class _AllowDemoMod(Module):
        id = "allowdemo"
        description = "Demo gated allowlist module"

        @task(cli="deploy", name="deploy", summary="Deploy specs", security=SecurityTier.GATED)
        def deploy(self, req: _DeployIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return f"DEPLOYED:{','.join(req.specs)}:force={req.force}"

        @task(cli="wipe", name="wipe", summary="Critical wipe", security=SecurityTier.CRITICAL)
        def wipe(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "WIPED"

    ws = suite_dir / "gated_allow_ws"
    host_p = ws / "host"
    root_p = ws / "yscb"
    (root_p / ".modules" / "allowdemo" / "contributes").mkdir(parents=True, exist_ok=True)
    (root_p / ".cache").mkdir(parents=True, exist_ok=True)
    host_p.mkdir(parents=True, exist_ok=True)
    idx = compile_tasks_index(_AllowDemoMod)
    (root_p / ".modules" / "allowdemo" / "manifest.json").write_text(
        json.dumps({"id": "allowdemo", "version": "1.0.0.0", "description": "Demo"}), encoding="utf-8"
    )
    (root_p / ".modules" / "allowdemo" / "tasks.index.json").write_text(
        json.dumps(idx.to_json_dict()), encoding="utf-8"
    )
    (root_p / ".modules" / "allowdemo" / "contributes" / "core.json").write_text(
        json.dumps({
            "gated_allow_rules": {
                "allowdemo.local_build": {
                    "pattern": r"^allowdemo deploy(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$",
                    "description": "Allow local @build deploy",
                }
            }
        }),
        encoding="utf-8",
    )

    indices = (idx,)
    r1 = resolve_cli_invocation(extract_global_flags(["--cold", "--json", "allowdemo", "deploy", "-f", "ast@build", "kdb@build"], indices), indices)
    assert r1.task_entry is not None
    c1 = format_canonical_cli_command(r1.node.canonical_path, r1.task_entry, r1.normalized_input)
    check(c1 == "allowdemo deploy ast@build kdb@build --force", f"Unexpected canonical CLI: {c1!r}")
    r_spoof = resolve_cli_invocation(
        extract_global_flags(["allowdemo", "deploy", "ast@build", "--note=--force --offline", "--", "--offline"], indices),
        indices,
    )
    assert r_spoof.task_entry is not None
    c_spoof = format_canonical_cli_command(r_spoof.node.canonical_path, r_spoof.task_entry, r_spoof.normalized_input)
    check(
        c_spoof == 'allowdemo deploy ast@build "--offline" --note="--force --offline"',
        f"Expected anti-spoof quoting in canonical CLI: {c_spoof!r}",
    )

    host_hp, root_hp = HostPath(host_p), HostPath(root_p)
    agent_env = {"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"}
    real_kf = lambda h, r, _c: WorkspaceKernelFactory.create(h, r, force_cold=True, extra_modules=(_AllowDemoMod(),))

    # 1) Contributed gated_allow_rules passes matching @build in 1 turn through real RuntimeDispatcher Stage 1!
    out_ok = _MockTtyOutput(is_tty=False)
    rc_ok = cli_main(
        ["allowdemo", "deploy", "-f", "ast@build", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=out_ok,
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    ok_doc = json.loads(out_ok.getvalue())
    check(
        rc_ok == 0 and ok_doc.get("ok") is True and ok_doc.get("value") == "DEPLOYED:ast@build:force=True",
        f"Expected contributed allow rule to pass real Stage 1 gate: rc={rc_ok} out={out_ok.getvalue()!r}",
    )

    # 2) Non-matching args (--ignore-sha256 or non-@build spec) still blocked with exit 4 & shows Command:
    out_blk = _MockTtyOutput(is_tty=False)
    rc_blk = cli_main(
        ["allowdemo", "deploy", "ast@build", "--ignore-sha256", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=out_blk,
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    blk_msg = str(json.loads(out_blk.getvalue()).get("error", {}).get("message", ""))
    check(rc_blk == 4 and "Command: allowdemo deploy ast@build --ignore-sha256" in blk_msg, f"Expected block with canonical Command: {blk_msg!r}")

    # 3) Project contribute.json disabling rule -> blocked; config.local gated_allow_patterns -> allowed; CRITICAL never bypassed!
    (root_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    (root_p / "config" / "core" / "contribute.json").write_text(
        json.dumps({"gated_allow_rules": {"allowdemo.local_build": {"enabled": False}}}), encoding="utf-8"
    )
    rc_dis = cli_main(
        ["allowdemo", "deploy", "-f", "ast@build", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=_MockTtyOutput(is_tty=False),
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    check(rc_dis == 4, f"Expected project enabled=False override to re-gate command: rc={rc_dis}")

    (root_p / "config.local" / "core").mkdir(parents=True, exist_ok=True)
    (root_p / "config.local" / "core" / "config.local.json").write_text(
        json.dumps({"security": {"gated_allow_patterns": [r"^allowdemo (?:deploy ast@build --force|wipe)$"]}}),
        encoding="utf-8",
    )
    rc_loc = cli_main(
        ["allowdemo", "deploy", "-f", "ast@build", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=_MockTtyOutput(is_tty=False),
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    rc_crit = cli_main(
        ["allowdemo", "wipe", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=_MockTtyOutput(is_tty=False),
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    check(rc_loc == 0 and rc_crit == 4, f"Expected local pattern allow on GATED (rc={rc_loc}) and CRITICAL immunity (rc={rc_crit})")

    # 4) Corrupt regex in config fails closed; invalid regex in contributes caught by ContributesAggregator.validate_all
    (root_p / "config.local" / "core" / "config.local.json").write_text(
        json.dumps({"security": {"gated_allow_patterns": ["[unclosed"]}}), encoding="utf-8"
    )
    rc_bad_re = cli_main(
        ["allowdemo", "deploy", "-f", "ast@build", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env=agent_env,
        stdout_stream=_MockTtyOutput(is_tty=False),
        stderr_stream=_MockTtyOutput(is_tty=False),
        kernel_factory=real_kf,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    check(rc_bad_re == 4, f"Corrupt regex in security.gated_allow_patterns must fail closed: rc={rc_bad_re}")
    from core.metadata.contributes import ContributesAggregator, core_builtin_extension_points, discover_installed_manifests_map
    agg_chk = ContributesAggregator(
        yscb_root=root_hp,
        manifests=tuple(discover_installed_manifests_map(root_hp).values()),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    bad_rep = agg_chk.validate_donor_file("project", ModuleId("core"), {"gated_allow_rules": {"bad": {"pattern": "[unclosed"}}}, strict=True)
    check(not bad_rep.ok, "Expected ContributesAggregator to reject invalid regex in gated_allow_rules")



class TestSurfaceCliE2ECoreC(_OrphanAwareE2EFixture):
    @e2e_test
    @test_timeout(240_000)
    def test_surface_convergence_regressions(self) -> None:
        _verify_surface_convergence_regressions(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_gated_allow_rules_and_canonical_cli(self) -> None:
        _verify_gated_allow_rules_and_canonical_cli(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_core_doctor_real_e2e(self) -> None:
        ws_dir = self.temp_dir / "doctor_e2e_ws"
        yscb_root = ws_dir / ".yscb"
        (yscb_root / ".modules" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        shutil.copytree(CORE_SRC_ROOT / "core", yscb_root / ".modules" / "core" / "core")
        shutil.copy2(CORE_SRC_ROOT / "manifest.json", yscb_root / ".modules" / "core" / "manifest.json")
        if (CORE_SRC_ROOT / "contributes").is_dir():
            shutil.copytree(CORE_SRC_ROOT / "contributes", yscb_root / ".modules" / "core" / "contributes")

        probe_mod_dir = yscb_root / ".modules" / "hcprobe"
        (probe_mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (probe_mod_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "id": "hcprobe",
                    "version": "1.0.0.0",
                    "description": "Doctor E2E health probe module",
                    "entry": "module_entry.py",
                }
            ),
            encoding="utf-8",
        )
        (probe_mod_dir / "contributes" / "core.json").write_text(
            json.dumps(
                {
                    "health_checks": {
                        "state": {
                            "task_id": "hcprobe.health_check",
                            "label": "HC Probe State",
                            "supports_remote": False,
                            "timeout_sec": 5.0,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        (probe_mod_dir / "module_entry.py").write_text(
            "from core.surface.sdk import HealthCheckInput, HealthCheckItem, HealthCheckResult, Module, SecurityTier, TaskContext, task\n\n"
            "class HcProbeModule(Module):\n"
            "    id = 'hcprobe'\n"
            "    description = 'Health probe'\n\n"
            "    @task(name='health_check', security=SecurityTier.SAFE)\n"
            "    def health_check(self, inp: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:\n"
            "        _ = inp\n"
            "        flag = ctx.vfs.exists('project://make_warn.flag')\n"
            "        if flag:\n"
            "            return HealthCheckResult(\n"
            "                status='warn',\n"
            "                summary='Probe flag triggered warning',\n"
            "                items=(\n"
            "                    HealthCheckItem(\n"
            "                        code='PROBE_WARN',\n"
            "                        severity='warn',\n"
            "                        message='flag file present',\n"
            "                        remediation_cmd='python yscb.py hcprobe fix',\n"
            "                    ),\n"
            "                ),\n"
            "            )\n"
            "        return HealthCheckResult(status='ok', summary='All probe checks healthy')\n",
            encoding="utf-8",
        )
        core_mf_doc = json.loads((CORE_SRC_ROOT / "manifest.json").read_text(encoding="utf-8"))
        core_ver_str = str(core_mf_doc["version"])
        (ws_dir / "yscb.config.json").write_text(
            json.dumps(
                {
                    "yscb_root": ".yscb",
                    "default_provider": str(ws_dir / "provider"),
                    "installed_modules": {
                        "core": {"version": core_ver_str, "provider": "local", "installed_at": "2026-12-30T00:00:00Z"},
                        "hcprobe": {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-12-30T00:00:00Z"},
                    },
                }
            ),
            encoding="utf-8",
        )
        (yscb_root / "config" / "core" / "config.project.json").write_text(
            json.dumps({"project_root": "./", "daemon": {"enabled": False}}),
            encoding="utf-8",
        )
        idx_k = WorkspaceKernelFactory.create(HostPath(ws_dir), HostPath(yscb_root), force_cold=True)
        try:
            idx_k.ensure_installed_tasks_indices((ModuleId("hcprobe"),))
            idx_k.rebuild_tasks_index_cache()
        finally:
            idx_k.close()

        # 1. Healthy doctor run (--json)
        cp_ok = _run_yscb_subproc(ws_dir, ["doctor", "--json"])
        check(cp_ok.returncode == 0, f"doctor --json healthy failed: rc={cp_ok.returncode} out={cp_ok.stdout!r} err={cp_ok.stderr!r}")
        doc_ok = json.loads(cp_ok.stdout)
        data_ok = doc_ok.get("value", {}).get("data", {})
        check(
            doc_ok.get("ok") is True and data_ok.get("overall_status") == "ok",
            f"Expected healthy doctor overall_status='ok', got: {doc_ok}",
        )
        mod_checks_ok = data_ok.get("module_checks", [])
        check(
            any(mc.get("module") == "hcprobe" and mc.get("status") == "ok" for mc in mod_checks_ok),
            f"Expected hcprobe ok check in doctor output: {mod_checks_ok}",
        )

        # 2. Warning doctor run (--json + human output)
        (ws_dir / "make_warn.flag").write_text("warn\n", encoding="utf-8")
        cp_warn = _run_yscb_subproc(ws_dir, ["doctor", "--json"])
        check(cp_warn.returncode == 0, f"doctor --json warn failed: rc={cp_warn.returncode} out={cp_warn.stdout!r} err={cp_warn.stderr!r}")
        doc_warn = json.loads(cp_warn.stdout)
        data_warn = doc_warn.get("value", {}).get("data", {})
        check(
            doc_warn.get("ok") is True
            and data_warn.get("overall_status") == "warn"
            and "python yscb.py hcprobe fix" in data_warn.get("recommended_fixes", []),
            f"Expected doctor warn with remediation fix, got: {doc_warn}",
        )
        cp_human = _run_yscb_subproc(ws_dir, ["doctor"])
        check(
            cp_human.returncode == 0
            and "Workspace doctor report:" in cp_human.stdout
            and "[WARN]" in cp_human.stdout
            and "HC Probe State" in cp_human.stdout
            and "python yscb.py hcprobe fix" in cp_human.stdout,
            f"Unexpected doctor human output: rc={cp_human.returncode} out={cp_human.stdout!r} err={cp_human.stderr!r}",
        )
