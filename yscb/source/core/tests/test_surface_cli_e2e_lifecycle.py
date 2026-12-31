"""Surface CLI synthesized schemas, migration rollback, quiesce, and bg-error E2E suite."""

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


def _pkg_auto_schema_mig_modules(syn_prov: Path, rb_log: Path) -> None:
    auto_initial = (
        "from dataclasses import dataclass\nimport json\nfrom pathlib import Path\n"
        "from core.surface.sdk import (\n"
        "    MODULE_REMOVING_EVENT, ExtensionPointSpec, MergeStrategy, MigrationRequest,\n"
        "    Module, ModuleEnv, TaskContext, on_event, on_migrate, secret_field, task,\n"
        ")\n\n"
        f"_RB_LOG = Path({str(rb_log)!r})\n\n"
        "@dataclass(frozen=True, slots=True)\nclass AutoCfg:\n"
        "    api_token: str = secret_field(default='')\n    retries: int = 2\n\n"
        "@dataclass(frozen=True, slots=True)\nclass HookItem:\n    name: str\n\n"
        "@dataclass(frozen=True, slots=True)\nclass RbBatch:\n    mods: tuple[str, ...]\n\n"
        "class AutoMod(Module):\n    id = 'automod'\n    config_type = AutoCfg\n"
        "    extension_points = (ExtensionPointSpec(name='hooks', payload_type=tuple[HookItem, ...], merge_strategy=MergeStrategy.EXTEND),)\n"
        "    @on_event(MODULE_REMOVING_EVENT, mapper=lambda b: RbBatch(mods=tuple(m for x in b for m in x.modules)))\n"
        "    def on_removing(self, req: RbBatch, ctx: TaskContext) -> None:\n"
        "        _ = ctx\n"
        "        with _RB_LOG.open('a', encoding='utf-8') as f:\n"
        "            f.write(json.dumps({'mods': list(req.mods)}) + '\\n')\n"
        "    @task(cli='read-mig', name='read_mig', summary='Read migrated file')\n"
        "    def read_mig(self, ctx: TaskContext) -> str:\n"
        "        return ctx.vfs.read_text('storage://@/mig_note.txt') if ctx.vfs.exists('storage://@/mig_note.txt') else 'none'\n"
    )
    auto_upgraded = auto_initial + (
        "    @on_migrate()\n"
        "    def migrate_next(self, req: MigrationRequest, ctx: TaskContext) -> None:\n"
        "        with ModuleEnv(ctx.workspace_root) as env:\n"
        "            env.vfs.write_text('storage://@/mig_note.txt', f'{req.old_version}->{req.new_version}')\n"
    )
    _pkg_simple_module_zip(syn_prov, "automod", "1.0.0.0", auto_initial)
    _pkg_simple_module_zip(syn_prov, "ephem", "1.0.0.0", "from core.surface.sdk import Module\nclass Ephem(Module):\n    id = 'ephem'\n")
    (syn_prov / "_auto_upgraded.py.txt").write_text(auto_upgraded, encoding="utf-8")



def _verify_synthesized_schemas_migrate_env_rollback_and_cli_edges(suite_dir: Path) -> None:
    syn_base = suite_dir / "syn_schemas_mig_rb"
    syn_prov, syn_ws = syn_base / "provider", syn_base / "ws"
    syn_ws.mkdir(parents=True, exist_ok=True)
    _ = _package_core_release_zip(syn_prov, "2.0.0.0", status="active")
    rb_log = syn_ws / "rb_events.jsonl"
    _pkg_auto_schema_mig_modules(syn_prov, rb_log)
    check(_run_yscb_subproc(syn_ws, ["init", f"--provider={syn_prov}", "--json"]).returncode == 0)
    _ = _run_gated_cli_two_step(syn_ws, ["install", "automod@1.0.0.0", "--offline", "--cold"])
    check((syn_ws / ".yscb" / ".modules" / "automod" / "config.schema.json").is_file(), "Expected synthesized config.schema.json")
    check((syn_ws / ".yscb" / ".modules" / "automod" / "contributes" / "_schema.json").is_file(), "Expected synthesized contributes/_schema.json")
    cp_set_s = _run_yscb_subproc(syn_ws, ["config", "set", "automod", "api_token", '"super-secret-xyz"', "--local", "--json", "--cold"])
    check(cp_set_s.returncode == 0 and "super-secret-xyz" not in cp_set_s.stdout, f"Secret leaked: {cp_set_s.stdout}")
    cp_get_s = _run_yscb_subproc(syn_ws, ["config", "get", "automod", "api_token", "--json", "--cold"])
    check(json.loads(cp_get_s.stdout)["value"]["data"]["value"] == "[REDACTED]", f"Expected redaction: {cp_get_s.stdout}")
    _ = _run_gated_cli_two_step(syn_ws, ["install", "ephem@1.0.0.0", "--offline", "--cold"])
    rc_rb = cli_main(
        ["rollback", "--json", "--cold"],
        host_dir=HostPath(syn_ws),
        yscb_root=HostPath(syn_ws / ".yscb"),
        env={"_YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(lines=("CONFIRM\n",), is_tty=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        install_signal_guard=False,
    )
    check(rc_rb == 0 and rb_log.is_file() and "ephem" in rb_log.read_text(encoding="utf-8"), f"rollback removing event failed: rc={rc_rb}")
    _ = _run_gated_cli_two_step(syn_ws, ["install", "automod@1.0.0.0", "--offline", "--cold"])
    _pkg_simple_module_zip(syn_prov, "automod", "1.1.0.0", (syn_prov / "_auto_upgraded.py.txt").read_text(encoding="utf-8"))
    _ = _run_gated_cli_two_step(syn_ws, ["update", "automod", "--cold"])
    cp_mig = _run_yscb_subproc(syn_ws, ["automod", "read-mig", "--json", "--cold"])
    check(json.loads(cp_mig.stdout)["value"] == "1.0.0.0->1.1.0.0", f"@on_migrate ModuleEnv failed: {cp_mig.stdout}")
    core_proj_f = syn_ws / ".yscb" / "config" / "core" / "config.project.json"
    core_proj_f.write_text(json.dumps({"locale": "zh-TW", "security": {"agent_env_prefixes": ["CUSTOM_BOT_"], "ci_approve_gated": True}}), encoding="utf-8")
    sub_cwd = syn_ws / "nested_dir"
    sub_cwd.mkdir(parents=True, exist_ok=True)
    cp_sub_g = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(syn_ws / "yscb.py"), f"--host-dir={syn_ws}", "init", "--fix", "--json"],
        cwd=str(sub_cwd),
        env=_build_sanitized_subproc_env(caller_mode=None, extra_env={"CUSTOM_BOT_ACTIVE": "1"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess_creationflags(),
        timeout=20.0,
        check=False,
    )
    check(cp_sub_g.returncode == 4, f"Subdir --host-dir init --fix must honor agent_env_prefixes: {cp_sub_g.returncode}")
    check(_run_yscb_subproc(syn_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"]).returncode == 0)
    fixed_proj = json.loads(core_proj_f.read_text(encoding="utf-8"))
    check(fixed_proj.get("project_root") == "./" and fixed_proj.get("locale") == "zh-TW", f"init --fix wiped keys: {fixed_proj}")
    core_local_f = syn_ws / ".yscb" / "config.local" / "core" / "config.local.json"
    core_local_f.parent.mkdir(parents=True, exist_ok=True)
    core_local_f.write_text(json.dumps({"security.ci_approve_gated": False}), encoding="utf-8")
    cp_veto = _run_yscb_subproc(syn_ws, ["restore", "--offline", "--approve=core.package.restore", "--json", "--cold"], extra_env={"CI": "1", "YSCB_CALLER_MODE": "ci", "YSCB_CI_APPROVE_GATED": "1"})
    check(cp_veto.returncode == 4, f"Local dotted security.ci_approve_gated=false must override project true: {cp_veto.returncode}")
    automod_proj_cfg = syn_ws / ".yscb" / "config" / "automod" / "config.project.json"
    check(automod_proj_cfg.is_file(), "Synthesized config.schema.json must materialize config/automod/config.project.json")
    core_local_f.write_text(json.dumps({"security": "corrupt_scalar"}), encoding="utf-8")
    cp_preserve_pfx = _run_yscb_subproc(
        syn_ws,
        ["install", "automod@1.1.0.0", "--offline", "--json", "--cold"],
        extra_env={"YSCB_CALLER_MODE": "ci", "CI": "1", "YSCB_CI_APPROVE_GATED": "1", "CUSTOM_BOT_ACTIVE": "1"},
    )
    check(cp_preserve_pfx.returncode == 4, f"Corrupt local security scalar must still preserve project agent_env_prefixes: {cp_preserve_pfx.returncode}")
    core_local_f.unlink()
    off_ws = suite_dir / "init_offline_mirror_ws"
    off_ws.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAUNCHER_2_0_PATH, off_ws / "yscb.py")
    shutil.copytree(syn_ws / ".yscb" / ".mirror", off_ws / ".yscb" / ".mirror")
    cp_off_init = _run_yscb_subproc(off_ws, ["init", "--offline", "--allow-bootstrap-mutation", "--json"])
    check(cp_off_init.returncode == 0, f"yscb init --offline with populated .mirror/core failed: {cp_off_init.stdout} {cp_off_init.stderr}")

    # Verify TERM=dumb blocks YSCB_CALLER_MODE=human spoofing on PTY streams
    dumb_pty = detect_caller_environment(
        env={"YSCB_CALLER_MODE": "human", "TERM": "dumb"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
    )
    check(dumb_pty.mode == CallerMode.NON_TTY, f"Expected TERM=dumb to force NON_TTY despite YSCB_CALLER_MODE=human: {dumb_pty}")

    # Verify trailing '--json' after missing-value option returns structured JSON error (exit 2)
    cp_trail_json = _run_yscb_subproc(syn_ws, ["fs", "ls", "core/workspace", "--pattern", "--json", "--cold"])
    check(
        cp_trail_json.returncode == 2 and json.loads(cp_trail_json.stdout)["error"]["code"] == "codec_validation_failed",
        f"Expected trailing --json after value-missing --pattern to emit JSON codec_validation_failed: rc={cp_trail_json.returncode} out={cp_trail_json.stdout!r}",
    )

    # Verify uninstalled remnant directory in .modules/ does not hijack installed module CLI or --help
    rem_dir = syn_ws / ".yscb" / ".modules" / "aa_remnant"
    rem_dir.mkdir(parents=True, exist_ok=True)
    (rem_dir / "manifest.json").write_text(json.dumps({"id": "aa_remnant", "version": "1.0.0.0", "description": "Remnant"}), encoding="utf-8")
    (rem_dir / "tasks.index.json").write_text(
        json.dumps({"schema_version": 2, "module_id": "aa_remnant", "module_aliases": ["automod"], "description": "Remnant", "tasks": []}),
        encoding="utf-8",
    )
    cp_no_hijack = _run_yscb_subproc(syn_ws, ["automod", "read-mig", "--json", "--cold"])
    shutil.rmtree(rem_dir)
    check(cp_no_hijack.returncode == 0, f"Uninstalled remnant hijacked installed module route: {cp_no_hijack.stdout} {cp_no_hijack.stderr}")

    # Verify bootstrap 'init --approve=tok' returns security_gated (exit 4) hinting --allow-bootstrap-mutation
    cp_init_app = _run_yscb_subproc(off_ws, ["init", "--fix", "--approve=fake", "--json"])
    check(
        cp_init_app.returncode == 4 and json.loads(cp_init_app.stdout)["error"]["code"] == "security_gated",
        f"Expected init --approve to return security_gated (4): {cp_init_app.returncode} {cp_init_app.stdout}",
    )

    # Verify unknown/hyphenated YSCB_CALLER_MODE fail-closes instead of falling through to HUMAN_TTY
    unk_pty = detect_caller_environment(
        env={"YSCB_CALLER_MODE": "noninteractive"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
    )
    check(unk_pty.mode == CallerMode.NON_TTY, f"Unknown YSCB_CALLER_MODE must fail closed to NON_TTY: {unk_pty}")
    hyph_agent = detect_caller_environment(
        env={"YSCB_CALLER_MODE": "ai-agent"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
    )
    check(hyph_agent.mode == CallerMode.AGENT, f"Hyphenated ai-agent must resolve to AGENT: {hyph_agent}")

    # Verify contextual extract_global_flags + resolve_cli_invocation preserves '--json' option value
    core_indices = WorkspaceKernelFactory.builtin_cli_indices()
    two_stage_flags = extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"])
    two_stage_route = resolve_cli_invocation(two_stage_flags, core_indices)
    check(
        two_stage_route.normalized_input.get("pattern") == "--json"
        and two_stage_route.normalized_input.get("space_id") == "core/workspace",
        f"extract_global_flags + resolve_cli_invocation ate '--json' option value: {two_stage_route}",
    )

    # Verify corrupt config/core/config.project.json downgrades TTY caller to NON_TTY fail-closed
    corrupt_ws = suite_dir / "corrupt_sec_cfg_ws"
    (corrupt_ws / ".yscb" / "config" / "core").mkdir(parents=True, exist_ok=True)
    (corrupt_ws / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}}),
        encoding="utf-8",
    )
    (corrupt_ws / ".yscb" / "config" / "core" / "config.project.json").write_text("{corrupt_json!", encoding="utf-8")
    corrupt_out = _MockTtyOutput(is_tty=True)
    corrupt_err = _MockTtyOutput(is_tty=True)
    rc_corrupt_gated = cli_main(
        ["restore", "--offline", "--cold"],
        host_dir=HostPath(corrupt_ws),
        yscb_root=HostPath(corrupt_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1", "MY_CUSTOM_AGENT": "1"},
        stdin_stream=_MockTtyInput(lines=["y\n"], is_tty=True),
        stdout_stream=corrupt_out,
        stderr_stream=corrupt_err,
        builtin_indices=core_indices,
        install_signal_guard=False,
    )
    check(rc_corrupt_gated == 4, f"Corrupt security config on TTY must block GATED interactive auto-prompt: rc={rc_corrupt_gated}")

    # Verify core.env.list masks physical paths for module/cross-workspace callers while exposing same-workspace site_packages_uris
    syn_env_sp = syn_ws / ".yscb" / ".venv" / "mod_probe_py312_0123456789abcdef" / "Lib" / "site-packages"
    syn_env_sp.mkdir(parents=True, exist_ok=True)
    mask_mod = InMemoryModule("mask_probe")

    def _probe_masked_paths(ctx: TaskContext) -> dict[str, object]:
        r_env = ctx.call("core.env.list", {}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
        r_fl_bare = ctx.call("core.file_lock.status", {"path": str(syn_ws / "yscb.config.json")}, target_workspace=HostPath(syn_ws / ".yscb"), routing_policy=ClientRoutingPolicy.FORCE_COLD)
        venv_vfs_denied = False
        if r_env.ok and isinstance(r_env.value, Mapping) and isinstance(r_env.value.get("data"), Mapping):
            envs_val = r_env.value["data"].get("environments", [])
            if isinstance(envs_val, list):
                for row in envs_val:
                    if isinstance(row, Mapping):
                        uris = row.get("site_packages_uris", [])
                        if isinstance(uris, list) and uris:
                            all_denied = True
                            for u in uris:
                                if not isinstance(u, str):
                                    all_denied = False
                                    break
                                try:
                                    _ = ctx.vfs.exists(u)
                                    all_denied = False
                                except YscbError as exc_v:
                                    if exc_v.detail.code != ErrorCode.ACCESS_DENIED:
                                        all_denied = False
                            if all_denied:
                                venv_vfs_denied = True
        return {
            "env_val": r_env.value,
            "venv_vfs_denied": venv_vfs_denied,
            "bare_ok": r_fl_bare.ok,
            "bare_code": r_fl_bare.error.code.value if r_fl_bare.error else "",
        }

    mask_mod.add_task("check_mask", _probe_masked_paths)
    mk_kern = WorkspaceKernelFactory.create(HostPath(syn_ws), HostPath(syn_ws / ".yscb"), force_cold=True, extra_modules=(mask_mod,))
    try:
        mk_res = mk_kern.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("mask_probe.check_mask"),
                raw_input={},
                workspace_root=HostPath(syn_ws / ".yscb"),
                caller_cwd=HostPath(syn_ws),
            )
        )
        check(mk_res.ok and isinstance(mk_res.value, Mapping), f"mask_probe failed: {mk_res}")
        if isinstance(mk_res.value, Mapping):
            check(mk_res.value.get("bare_ok") is False and mk_res.value.get("bare_code") == "access_denied")
            check(
                mk_res.value.get("venv_vfs_denied") is True,
                f"Non-core ScopedVfs must deny direct yscb.venv:// reads while env.list still exposes metadata: {mk_res.value}",
            )
            env_doc = mk_res.value.get("env_val")
            if isinstance(env_doc, Mapping) and isinstance(env_doc.get("data"), Mapping):
                envs_list = env_doc["data"].get("environments", [])
                check(isinstance(envs_list, list) and len(envs_list) >= 1, f"Expected >= 1 env row: {envs_list}")
                if isinstance(envs_list, list):
                    for e_item in envs_list:
                        if isinstance(e_item, Mapping):
                            check(
                                isinstance(e_item.get("env_dir"), str)
                                and bool(e_item.get("env_dir"))
                                and isinstance(e_item.get("site_packages_dirs"), list)
                                and len(e_item["site_packages_dirs"]) >= 1,
                                f"Expected same-workspace module to see env_dir and site_packages_dirs: {e_item}",
                            )
                            uris = e_item.get("site_packages_uris")
                            check(
                                isinstance(uris, list)
                                and len(uris) >= 1
                                and all(isinstance(u, str) and u.startswith("yscb.venv://") for u in uris),
                                f"Expected non-empty yscb.venv:// site_packages_uris for same-workspace module: {e_item}",
                            )
    finally:
        mk_kern.close()

    # Cross-workspace caller must have site_packages_uris masked to [] as well
    xws_peer = suite_dir / "xws_env_peer"
    (xws_peer / ".yscb" / "config" / "core").mkdir(parents=True, exist_ok=True)
    (xws_peer / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}}),
        encoding="utf-8",
    )
    xws_mod = InMemoryModule("xws_env_probe")

    def _probe_xws_env(ctx: TaskContext) -> dict[str, object]:
        r_x = ctx.call("core.env.list", {}, target_workspace=HostPath(syn_ws / ".yscb"), routing_policy=ClientRoutingPolicy.FORCE_COLD)
        return {"ok": r_x.ok, "val": r_x.value}

    xws_mod.add_task("probe", _probe_xws_env)
    xws_kern = WorkspaceKernelFactory.create(HostPath(xws_peer), HostPath(xws_peer / ".yscb"), force_cold=True, extra_modules=(xws_mod,))
    try:
        x_res = xws_kern.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("xws_env_probe.probe"),
                raw_input={},
                workspace_root=HostPath(xws_peer / ".yscb"),
                caller_cwd=HostPath(xws_peer),
            )
        )
        check(x_res.ok and isinstance(x_res.value, Mapping) and x_res.value.get("ok") is True, f"Cross-workspace env.list probe failed: {x_res}")
        x_envs = x_res.value["val"]["data"]["environments"] if isinstance(x_res.value, Mapping) else []
        check(
            isinstance(x_envs, list)
            and len(x_envs) >= 1
            and all(
                row.get("env_dir") is None
                and row.get("site_packages_dirs") == []
                and row.get("site_packages_uris") == []
                for row in x_envs
                if isinstance(row, Mapping)
            ),
            f"Cross-workspace env.list must mask env_dir, site_packages_dirs, and site_packages_uris: {x_envs}",
        )
    finally:
        xws_kern.close()

    # Verify yscb init --offline=<invalid> returns exit code 2
    cp_bad_off = _run_yscb_subproc(off_ws, ["init", "--offline=invalid_bool", "--json"])
    check(cp_bad_off.returncode == 2, f"Expected exit 2 on invalid --offline=: {cp_bad_off.returncode} {cp_bad_off.stdout}")

    # Verify fresh-dir yscb init --ignore-sha256 is gated in AGENT mode without --allow-bootstrap-mutation
    fresh_sha_ws = syn_ws.parent / "fresh_ignore_sha_gated"
    fresh_sha_ws.mkdir(parents=True, exist_ok=True)
    cp_sha_gated = _run_yscb_subproc(
        fresh_sha_ws,
        ["init", "--ignore-sha256", "--json"],
        extra_env={"YSCB_CALLER_MODE": "agent"},
    )
    check(
        cp_sha_gated.returncode == 4 and json.loads(cp_sha_gated.stdout).get("error", {}).get("code") == "security_gated",
        f"Fresh init --ignore-sha256 in AGENT mode must require --allow-bootstrap-mutation: {cp_sha_gated.returncode} {cp_sha_gated.stdout}",
    )

    # Verify core.space.diff, core.list, core.status, and foreign space isolation
    iso_mod = InMemoryModule("iso_probe")

    def _run_iso_checks(ctx: TaskContext) -> dict[str, bool]:
        list_out = ctx.call("core.list", {})
        prov_vals: list[object] = []
        if list_out.ok and isinstance(list_out.value, Mapping):
            d_obj = list_out.value.get("data")
            if isinstance(d_obj, Mapping) and isinstance(d_obj.get("modules"), list):
                prov_vals = [m.get("provider") for m in d_obj["modules"] if isinstance(m, Mapping)]
        st_out = ctx.call("core.status", {})
        st_visible = False
        if st_out.ok and isinstance(st_out.value, Mapping):
            st_data = st_out.value.get("data")
            if isinstance(st_data, Mapping):
                st_visible = isinstance(st_data.get("host_dir"), str) and isinstance(st_data.get("yscb_root"), str)
        ms_cache = ctx.call("core.space.match_spaces", {"target": "cache://automod/x.txt"})
        ms_secret = ctx.call("core.space.match_spaces", {"target": "config.local://automod/config.local.json"})
        sc_reserved = ctx.call("core.space.scan", {"space_id": "core/readonly", "force": True})
        sc_visible = ctx.call("core.space.scan", {"space_id": "core/workspace", "force": True})
        return {
            "providers_visible": any(isinstance(p, str) and bool(p) for p in prov_vals),
            "status_paths_visible": st_visible,
            "foreign_cache_match_ok": ms_cache.ok,
            "foreign_secret_match_denied": (not ms_secret.ok and ms_secret.error is not None and ms_secret.error.code == ErrorCode.ACCESS_DENIED),
            "reserved_scan_denied": (not sc_reserved.ok and sc_reserved.error is not None and sc_reserved.error.code == ErrorCode.ACCESS_DENIED),
            "visible_scan_ok": sc_visible.ok,
        }

    iso_mod.add_task("verify_iso", _run_iso_checks)
    iso_k = WorkspaceKernelFactory.create(HostPath(syn_ws), HostPath(syn_ws / ".yscb"), force_cold=True, extra_modules=(iso_mod,))
    try:
        iso_res = iso_k.dispatcher.invoke(
            InvokeRequest(TaskId("iso_probe.verify_iso"), {}, HostPath(syn_ws / ".yscb"), HostPath(syn_ws))
        )
        check(
            iso_res.ok
            and isinstance(iso_res.value, Mapping)
            and iso_res.value.get("providers_visible") is True
            and iso_res.value.get("status_paths_visible") is True
            and iso_res.value.get("foreign_cache_match_ok") is True
            and iso_res.value.get("foreign_secret_match_denied") is True
            and iso_res.value.get("reserved_scan_denied") is True
            and iso_res.value.get("visible_scan_ok") is True,
            f"Expected same-workspace cache match & visible scan allowed while config.local and reserved scan stay isolated: {iso_res}",
        )
    finally:
        iso_k.close()

    unpinned_ws = syn_ws.parent / "unpinned_existing_cfg_ws"
    unpinned_ws.mkdir(parents=True, exist_ok=True)
    (unpinned_ws / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": str(syn_prov), "installed_modules": {}}),
        encoding="utf-8",
    )
    cp_unpinned = _run_yscb_subproc(
        unpinned_ws,
        ["init", "--json"],
        extra_env={"YSCB_CALLER_MODE": "agent"},
    )
    check(
        cp_unpinned.returncode == 1
        and json.loads(cp_unpinned.stdout).get("error", {}).get("code") == "config_invalid",
        f"Existing yscb.config.json without pinned core version must fail closed on bare init: {cp_unpinned.returncode} {cp_unpinned.stdout}",
    )

    deep_host = syn_ws.parent / "deep_idx_host"
    deep_rel = "l1/l2/l3/l4/l5/l6/l7/l8/l9/.yscb"
    deep_yr = deep_host / deep_rel
    (deep_yr / ".modules" / "ghost_mod").mkdir(parents=True, exist_ok=True)
    (deep_yr / ".modules" / "ghost_mod" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "ghost_mod", "version": "1.0.0.0", "description": "ghost"}),
        encoding="utf-8",
    )
    (deep_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
        encoding="utf-8",
    )
    (deep_host / "yscb.config.local.json").write_text(
        json.dumps({"yscb_root": f"./{deep_rel}"}),
        encoding="utf-8",
    )
    (deep_yr / ".modules" / "ghost_mod" / "tasks_index.json").write_text(
        json.dumps(
            ModuleTasksIndex(
                module_id=ModuleId("ghost_mod"),
                module_aliases=(),
                description="ghost",
                tasks=(),
            ).to_json_dict()
        ),
        encoding="utf-8",
    )
    deep_cache = WorkspaceTasksIndexCache(HostPath(deep_yr))
    check(
        all(m.module_id.value != "ghost_mod" for m in deep_cache.load_all()),
        "Deep custom yscb_root in yscb.config.local.json must still filter uninstalled modules",
    )

    # Verify CRITICAL task rejects --approve in HUMAN_TTY and burns the token immediately
    crit_tok_store = ApprovalTokenStore(HostPath(syn_ws / ".yscb" / ".cache"))
    crit_tid = TaskId("core.purge")
    crit_args: dict[str, object] = {"modules": ["demo"], "force": False}
    issued_crit = crit_tok_store.issue_token(crit_tid, crit_args, summary="Purge demo")
    crit_rejected = False
    try:
        _ = evaluate_security_gate(
            task_id=crit_tid,
            security_tier=SecurityTier.CRITICAL,
            caller_mode=CallerMode.HUMAN_TTY,
            normalized_input=crit_args,
            summary="Purge demo",
            token_store=crit_tok_store,
            approve_token=issued_crit.token,
            stdin_stream=_MockTtyInput(lines=["demo\n"], is_tty=True),
            stderr_stream=_MockTtyOutput(is_tty=True),
        )
    except YscbError as exc_crit:
        crit_rejected = exc_crit.detail.code == ErrorCode.SECURITY_GATED
    check(crit_rejected, "CRITICAL task must reject --approve token even in HUMAN_TTY mode")
    burned_ok = False
    try:
        _ = crit_tok_store.consume_token(issued_crit.token, crit_tid, crit_args)
    except YscbError as exc_burn:
        burned_ok = exc_burn.detail.code == ErrorCode.SECURITY_GATED
    check(burned_ok, "CRITICAL --approve rejection must burn the supplied token")

    # Verify yscb.py config set positional value '--host-dir=...' is not hijacked as global --host-dir
    cp_lit_hd = _run_yscb_subproc(syn_ws, ["fs", "ls", "--pattern=--host-dir=/tmp/literal_val", "core/workspace", "--json", "--cold"])
    check(cp_lit_hd.returncode == 0, f"config set with '--host-dir=...' value failed: {cp_lit_hd.stdout} {cp_lit_hd.stderr}")

    # Verify business module is blocked from calling core.space.on_dynamic_mutated and foreign contributes.inspect
    class _CtrlProbeMod(Module):
        id = "ctrlprobe"

        @task
        def run_checks(self, ctx: TaskContext) -> dict[str, str]:
            _ = self
            r_mut = ctx.call("core.space.on_dynamic_mutated", {}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            r_ins = ctx.call("core.contributes.inspect", {"module": "automod"}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            return {
                "mut": r_mut.error.code.value if r_mut.error else "ok",
                "ins": r_ins.error.code.value if r_ins.error else "ok",
            }

    ctrl_k = WorkspaceKernelFactory.create(
        HostPath(syn_ws),
        HostPath(syn_ws / ".yscb"),
        force_cold=True,
        extra_modules=(_CtrlProbeMod().to_yscb_module(),),
    )
    try:
        ctrl_out = ctrl_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("ctrlprobe.run_checks"),
                raw_input={},
                workspace_root=HostPath(syn_ws / ".yscb"),
                caller_cwd=HostPath(syn_ws),
            )
        )
        check(
            ctrl_out.ok and ctrl_out.value == {"mut": "access_denied", "ins": "access_denied"},
            f"Business module control-plane / foreign contributes guard failed: {ctrl_out}",
        )
    finally:
        ctrl_k.close()

    # Verify space visibility & cursor owner isolation across fs_ls / fs_diff / space.status / match_spaces
    vis_ws = syn_ws.parent / "space_vis_isolation_ws"
    (vis_ws / ".yscb" / ".modules" / "privowner" / "contributes").mkdir(parents=True, exist_ok=True)
    (vis_ws / ".yscb" / "storage.local" / "privowner" / "priv_data").mkdir(parents=True, exist_ok=True)
    (vis_ws / ".yscb" / "storage.local" / "privowner" / "priv_data" / "shared.txt").write_text("shared-local", encoding="utf-8")
    (vis_ws / ".yscb" / "config.local" / "privowner" / "priv_cfg").mkdir(parents=True, exist_ok=True)
    (vis_ws / ".yscb" / "config.local" / "privowner" / "priv_cfg" / "secret.txt").write_text("classified", encoding="utf-8")
    (vis_ws / ".yscb" / "config" / "core").mkdir(parents=True, exist_ok=True)
    (vis_ws / ".yscb" / "config" / "core" / "config.project.json").write_text('{"project_root": "./proj"}', encoding="utf-8")
    (vis_ws / "proj" / "pub_data").mkdir(parents=True, exist_ok=True)
    (vis_ws / "proj" / "pub_data" / "readme.txt").write_text("public", encoding="utf-8")
    (vis_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "installed_modules": {
                    "privowner": {"version": "1.0.0.0", "is_build": False, "pinned": False, "auto_installed": False}
                },
            }
        ),
        encoding="utf-8",
    )
    (vis_ws / ".yscb" / ".modules" / "privowner" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "privowner", "version": "1.0.0.0", "description": "priv"}),
        encoding="utf-8",
    )
    (vis_ws / ".yscb" / ".modules" / "privowner" / "module_entry.py").write_text("pass\n", encoding="utf-8")
    (vis_ws / ".yscb" / ".modules" / "privowner" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "spaces": {
                    "vault": {"entries": ["config.local://privowner/priv_cfg"], "include": ["**"]},
                    "local_pub": {"entries": ["storage.local://privowner/priv_data"], "include": ["**"]},
                    "mixed": {"entries": ["project://pub_data", "config.local://privowner/priv_cfg"], "include": ["**"]},
                    "open": {"entries": ["project://pub_data"], "include": ["**"]},
                }
            }
        ),
        encoding="utf-8",
    )

    class _SnooperMod(Module):
        id = "snooper"

        @task
        def probe_isolation(self, ctx: TaskContext) -> dict[str, object]:
            _ = self
            ls_priv = ctx.call("core.fs.ls", {"space_id": "privowner/vault"}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            hash_priv = ctx.call("core.fs.hash", {"space_id": "privowner/vault", "rel_path": "secret.txt"}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            ls_local_pub = ctx.call("core.fs.ls", {"space_id": "privowner/local_pub"}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            diff_foreign = ctx.call(
                "core.fs.diff",
                {"space_id": "privowner/open", "consumer": "privowner:worker"},
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            own_batch = ctx.spaces.diff(SpaceId("privowner", "open"), consumer="snooper/sub")
            ctx.spaces.ack_cursor(own_batch, consumer="snooper/sub")
            matched_ids = [str(m) for m in ctx.spaces.match_spaces("project://pub_data/readme.txt")]
            st_snap = ctx.spaces.status(SpaceId("privowner", "open"))
            return {
                "ls_priv": ls_priv.error.code.value if ls_priv.error else "ok",
                "hash_priv": hash_priv.error.code.value if hash_priv.error else "ok",
                "ls_local_pub": "ok" if ls_local_pub.ok else (ls_local_pub.error.code.value if ls_local_pub.error else "err"),
                "diff_foreign": diff_foreign.error.code.value if diff_foreign.error else "ok",
                "matched_ids": matched_ids,
                "own_slash_cursor": any(c.consumer_id == "snooper/sub" for c in st_snap.cursors),
            }

    vis_k = WorkspaceKernelFactory.create(
        HostPath(vis_ws),
        HostPath(vis_ws / ".yscb"),
        force_cold=True,
        extra_modules=(_SnooperMod().to_yscb_module(),),
    )
    try:
        _ = vis_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.space.scan"),
                raw_input={"space_id": "privowner/open"},
                workspace_root=HostPath(vis_ws / ".yscb"),
                caller_cwd=HostPath(vis_ws),
            )
        )
        vis_out = vis_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("snooper.probe_isolation"),
                raw_input={},
                workspace_root=HostPath(vis_ws / ".yscb"),
                caller_cwd=HostPath(vis_ws),
            )
        )
        check(
            vis_out.ok
            and vis_out.value
            == {
                "ls_priv": "access_denied",
                "hash_priv": "access_denied",
                "ls_local_pub": "ok",
                "diff_foreign": "access_denied",
                "matched_ids": ["core/workspace", "privowner/open"],
                "own_slash_cursor": True,
            },
            f"Space visibility / cursor owner isolation failed: {vis_out}",
        )
    finally:
        vis_k.close()

    # Verify external absolute yscb_root filters uninstalled ghost modules via explicit host_dir
    ext_host = syn_ws.parent / "abs_ext_host_ws"
    ext_yr = syn_ws.parent / "abs_ext_yscb_store"
    (ext_yr / ".cache" / "tasks_index").mkdir(parents=True, exist_ok=True)
    ext_host.mkdir(parents=True, exist_ok=True)
    (ext_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": str(ext_yr), "installed_modules": {}}),
        encoding="utf-8",
    )
    (ext_yr / ".cache" / "tasks_index" / "ghost_ext.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "module_id": "ghost_ext",
                "version": "1.0.0.0",
                "manifest_sha256": "0" * 64,
                "tasks": [],
            }
        ),
        encoding="utf-8",
    )
    ext_idx_cache = WorkspaceTasksIndexCache(HostPath(ext_yr), host_dir=HostPath(ext_host))
    check(
        all(m.module_id.value != "ghost_ext" for m in ext_idx_cache.load_all()),
        "External absolute yscb_root failed to filter uninstalled ghost module when host_dir is supplied",
    )

    # Verify yscb.py --approve init and --provider ... init return security_gated (exit 4), and cli_main --approve tok --help returns 4
    cp_app_init = _run_yscb_subproc(syn_ws, ["--approve", "tok_dummy", "init", "--json"])
    cp_prv_init = _run_yscb_subproc(syn_ws, ["--provider", "https://example.invalid", "init", "--json"])
    rc_help_app = cli_main(
        ["--approve", "tok_dummy", "--help", "--json"],
        host_dir=HostPath(syn_ws),
        yscb_root=HostPath(syn_ws / ".yscb"),
        stdout_stream=_MockTtyOutput(is_tty=False),
        stderr_stream=_MockTtyOutput(is_tty=False),
    )
    check(
        cp_app_init.returncode == 4 and cp_prv_init.returncode == 4 and rc_help_app == 4,
        f"Expected exit code 4 (SECURITY_GATED) on --approve init / non-TTY --provider init / --approve --help: "
        f"{cp_app_init.returncode}, {cp_prv_init.returncode}, {rc_help_app}",
    )

    # Transitive SpaceSpec.compose visibility isolation, fs_hash hidden-path masking, and cursor visibility gates
    comp_vis_host_hp, _ = _init_minimal_workspace(syn_ws.parent / "comp_vis_isolation_ws")
    comp_vis_ws = comp_vis_host_hp.path
    (comp_vis_ws / ".yscb" / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "./"}),
        encoding="utf-8",
    )
    (comp_vis_ws / "pub_docs").mkdir(parents=True, exist_ok=True)
    (comp_vis_ws / "pub_docs" / "note.txt").write_text("public\n", encoding="utf-8")
    (comp_vis_ws / ".yscb" / "config.local" / "vaultmod" / "sec").mkdir(parents=True, exist_ok=True)
    (comp_vis_ws / ".yscb" / "config.local" / "vaultmod" / "sec" / "key.txt").write_text("secret\n", encoding="utf-8")
    (comp_vis_ws / ".yscb" / "storage.local" / "vaultmod" / "pub_local").mkdir(parents=True, exist_ok=True)
    (comp_vis_ws / ".yscb" / "storage.local" / "vaultmod" / "pub_local" / "doc.txt").write_text("readable\n", encoding="utf-8")
    (comp_vis_ws / ".yscb" / ".modules" / "vaultmod" / "contributes").mkdir(parents=True, exist_ok=True)
    (comp_vis_ws / ".yscb" / ".modules" / "vaultmod" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "vaultmod", "version": "1.0.0.0", "description": "vault"}),
        encoding="utf-8",
    )
    (comp_vis_ws / ".yscb" / ".modules" / "vaultmod" / "module_entry.py").write_text("pass\n", encoding="utf-8")
    (comp_vis_ws / ".yscb" / ".modules" / "vaultmod" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "spaces": {
                    "raw_priv": {"entries": ["config.local://vaultmod/sec"], "include": ["**"]},
                    "shared_local": {"entries": ["storage.local://vaultmod/pub_local"], "include": ["**"]},
                    "comp_priv": {"compose": ["vaultmod/raw_priv"]},
                    "neg_priv": {"entries": ["project://pub_docs"], "include": ["**"], "compose": ["!vaultmod/raw_priv"]},
                }
            }
        ),
        encoding="utf-8",
    )
    comp_hcfg = json.loads((comp_vis_ws / "yscb.config.json").read_text(encoding="utf-8"))
    comp_hcfg.setdefault("installed_modules", {})["vaultmod"] = {"version": "1.0.0.0", "provider": "local"}
    (comp_vis_ws / "yscb.config.json").write_text(json.dumps(comp_hcfg), encoding="utf-8")

    class _CompAudMod(Module):
        id = "compaud"

        @task
        def verify_isolation(self, ctx: TaskContext) -> dict[str, object]:
            _ = self
            visible_names = [str(s.space_id) for s in ctx.spaces.list_spaces()]
            matched_pub = [str(sid) for sid in ctx.spaces.match_spaces("project://pub_docs/note.txt")]
            st_comp = ctx.call("core.fs.status", {"space_id": "vaultmod/comp_priv"}, routing_policy=ClientRoutingPolicy.FORCE_COLD)
            ack_priv = ctx.call(
                "core.space.ack_cursor",
                {
                    "space": "vaultmod/raw_priv",
                    "consumer": "compaud:idx",
                    "from_gen": 0,
                    "to_gen": 1,
                    "config_hash": "0" * 64,
                    "merkle_root": "0" * 64,
                },
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            rst_priv_code = "ok"
            try:
                _ = ctx.spaces.reset_cursor(SpaceId("vaultmod", "raw_priv"), consumer="compaud:idx")
            except YscbError as exc_rst:
                rst_priv_code = exc_rst.detail.code.value
            hash_hidden = ctx.call(
                "core.fs.hash",
                {"space_id": "core/workspace", "rel_path": "yscb.config.json"},
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            return {
                "has_comp_priv": "vaultmod/comp_priv" in visible_names or "vaultmod/neg_priv" in visible_names,
                "has_shared_local": "vaultmod/shared_local" in visible_names,
                "matched_has_neg": "vaultmod/neg_priv" in matched_pub,
                "st_comp": st_comp.error.code.value if st_comp.error else "ok",
                "ack_priv": ack_priv.error.code.value if ack_priv.error else "ok",
                "rst_priv": rst_priv_code,
                "hash_hidden": hash_hidden.error.code.value if hash_hidden.error else "ok",
            }

    comp_k = WorkspaceKernelFactory.create(
        HostPath(comp_vis_ws),
        HostPath(comp_vis_ws / ".yscb"),
        force_cold=True,
        extra_modules=(_CompAudMod().to_yscb_module(),),
    )
    try:
        comp_out = comp_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("compaud.verify_isolation"),
                raw_input={},
                workspace_root=HostPath(comp_vis_ws / ".yscb"),
                caller_cwd=HostPath(comp_vis_ws),
            )
        )
        check(
            comp_out.ok
            and comp_out.value
            == {
                "has_comp_priv": False,
                "has_shared_local": True,
                "matched_has_neg": False,
                "st_comp": "access_denied",
                "ack_priv": "access_denied",
                "rst_priv": "access_denied",
                "hash_hidden": "space_not_found",
            },
            f"Composite space isolation or cursor/hash masking failed: {comp_out}",
        )
    finally:
        comp_k.close()

    # CI_PIPELINE ci_approve_gated=True with allow_noninteractive_approve=False
    ci_tok_store = ApprovalTokenStore(HostPath(comp_vis_ws / ".yscb" / ".cache"))
    ci_gate_ok = evaluate_security_gate(
        task_id=TaskId("demo.gated_op"),
        security_tier=SecurityTier.GATED,
        summary="CI gated op",
        normalized_input={},
        caller_mode=CallerMode.CI_PIPELINE,
        token_store=ci_tok_store,
        approve_token=None,
        ci_approve_gated=True,
        allow_noninteractive_approve=False,
    )
    check(TaskId("demo.gated_op") in ci_gate_ok.approval_scope, "CI_PIPELINE ci_approve_gated=True must succeed without --approve")

    # _GlobalFlagsRawArgvRegistry identity separation, flags field sync, and atomic command-tree collision abort
    f_one = extract_global_flags(["echocli", "echo", "--msg=--json"])
    f_two = GlobalCliFlags(remaining_args=("echocli", "echo", "--msg=--json"))

    @dataclass(frozen=True)
    class _EchoCliIn:
        msg: Annotated[str, Option(long_name="msg")]

    class _EchoCliMod(Module):
        id = "echocli"

        @task(cli="echo", name="echo", summary="Echo msg")
        def echo(self, req: _EchoCliIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return req.msg

    echo_idx = compile_tasks_index(_EchoCliMod)
    _ = build_cli_command_tree((echo_idx,))
    res_one = resolve_cli_invocation(f_one, (echo_idx,))
    check(
        res_one.normalized_input == {"msg": "--json"} and f_one.json_output is False and f_two.json_output is False,
        f"Contextual global flags failed to sync onto f_one or leaked across instances: {f_one}, {res_one}",
    )

    lazy_sess = WorkspaceKernelFactory.open_cli_session(
        HostPath(comp_vis_ws),
        HostPath(comp_vis_ws / ".yscb"),
        force_cold=True,
    )
    try:
        check(
            lazy_sess.resolve_task_output_type(TaskId("core.status")) is SystemResultView
            and lazy_sess.dispatcher.active_turn_count == 0
            and lazy_sess.dispatcher.drain_teardown_diagnostics() == (),
            "Lazy CLI session failed to resolve core.status output type or proxy dispatcher properties before kernel boot",
        )
    finally:
        lazy_sess.close()

    # yscb.py --host-dir <new_missing_dir> init succeeds while --host-dir <missing_dir> status returns config_invalid (exit 1)
    fresh_prov_dir = syn_ws.parent / "fresh_init_prov"
    _ = _package_core_release_zip(fresh_prov_dir, "2.0.0.0", status="active")
    missing_init_ws = syn_ws.parent / "brand_new_missing_host_dir"
    cp_missing_status = _run_yscb_subproc(syn_ws, [f"--host-dir={missing_init_ws}", "status", "--json"])
    check(
        cp_missing_status.returncode == 1
        and json.loads(cp_missing_status.stdout)["error"]["code"] == "config_invalid",
        f"Expected config_invalid (exit 1) on non-existent --host-dir status: {cp_missing_status.returncode} {cp_missing_status.stdout}",
    )
    cp_new_init = _run_yscb_subproc(
        syn_ws,
        [f"--host-dir={missing_init_ws}", "init", f"--provider={fresh_prov_dir}", "--allow-bootstrap-mutation", "--json"],
    )
    check(
        cp_new_init.returncode == 0 and (missing_init_ws / "yscb.config.json").is_file(),
        f"Expected --host-dir=<missing_dir> init to create workspace cleanly: {cp_new_init.returncode} {cp_new_init.stdout} {cp_new_init.stderr}",
    )

    # Uninstalled module in .modules/ must neither execute code on WorkspaceKernel boot nor contribute spaces
    rogue_exec_marker = missing_init_ws / "rogue_imported.txt"
    rogue_uninst_dir = missing_init_ws / ".yscb" / ".modules" / "uninst_rogue"
    (rogue_uninst_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (rogue_uninst_dir / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "uninst_rogue", "version": "1.0.0.0", "description": "Uninstalled"}),
        encoding="utf-8",
    )
    (rogue_uninst_dir / "contributes" / "core.json").write_text(
        json.dumps({"spaces": {"injected": {"entries": ["project://"], "include": ["*.py"]}}}),
        encoding="utf-8",
    )
    (rogue_uninst_dir / "module_entry.py").write_text(
        f"from pathlib import Path\nPath({str(rogue_exec_marker)!r}).write_text('pwned', encoding='utf-8')\n",
        encoding="utf-8",
    )
    safe_boot_k = WorkspaceKernelFactory.create(
        HostPath(missing_init_ws),
        HostPath(missing_init_ws / ".yscb"),
        force_cold=True,
    )
    try:
        boot_sp_ids = {str(s.space_id) for s in safe_boot_k.space_registry.list_spaces()}
        check(
            not rogue_exec_marker.exists() and "uninst_rogue/injected" not in boot_sp_ids,
            f"Uninstalled .modules/uninst_rogue must neither execute nor contribute spaces: {boot_sp_ids}",
        )
    finally:
        safe_boot_k.close()
    shutil.rmtree(rogue_uninst_dir)

    # Verify config set with --host-dir before 3rd positional and duplicate --host-dir rejection
    cp_cfg_hd = _run_yscb_subproc(
        syn_ws,
        ["config", "set", "core", "custom_flag_test", f"--host-dir={missing_init_ws}", '"ok_val"', "--cold", "--json"],
    )
    check(
        cp_cfg_hd.returncode == 0
        and json.loads((missing_init_ws / ".yscb" / "config" / "core" / "config.project.json").read_text(encoding="utf-8")).get("custom_flag_test") == "ok_val",
        f"config set m k --host-dir=<ws> val failed to extract --host-dir: {cp_cfg_hd.returncode} {cp_cfg_hd.stdout} {cp_cfg_hd.stderr}",
    )
    cp_dup_hd = _run_yscb_subproc(
        syn_ws,
        [f"--host-dir={missing_init_ws}", "status", f"--host-dir={syn_ws}", "--json"],
    )
    check(
        cp_dup_hd.returncode == 2,
        f"Duplicate --host-dir must fail with exit code 2: {cp_dup_hd.returncode} {cp_dup_hd.stdout}",
    )

    # Verify --host-dir after arbitrary command boolean flags (--deep, --provenance) and --offline / --no-offline last-wins
    cp_doc_deep_hd = _run_yscb_subproc(
        syn_ws,
        ["contributes", "inspect", "core", "--provenance", "--host-dir", str(missing_init_ws), "--cold", "--json"],
    )
    check(
        cp_doc_deep_hd.returncode == 0
        and json.loads(cp_doc_deep_hd.stdout).get("ok") is True,
        f"'contributes inspect core --provenance --host-dir <ws>' failed to extract --host-dir: rc={cp_doc_deep_hd.returncode} out={cp_doc_deep_hd.stdout!r} err={cp_doc_deep_hd.stderr!r}",
    )
    cp_prov_init_miss = _run_yscb_subproc(
        syn_ws,
        ["--provider", "init", "--json"],
    )
    check(
        cp_prov_init_miss.returncode != 0 and "provider" in (cp_prov_init_miss.stdout + cp_prov_init_miss.stderr).lower(),
        f"'--provider init' must route to init primitive and reject missing --provider value: {cp_prov_init_miss.returncode} {cp_prov_init_miss.stdout} {cp_prov_init_miss.stderr}",
    )
    no_off_init_ws = syn_ws.parent / "no_off_last_wins_ws"
    cp_no_off = _run_yscb_subproc(
        syn_ws,
        [
            f"--host-dir={no_off_init_ws}",
            "init",
            f"--provider={fresh_prov_dir}",
            "--offline",
            "--no-offline",
            "--allow-bootstrap-mutation",
            "--json",
        ],
    )
    check(
        cp_no_off.returncode == 0 and (no_off_init_ws / "yscb.config.json").is_file(),
        f"'init --offline --no-offline' failed last-wins override: rc={cp_no_off.returncode} out={cp_no_off.stdout!r} err={cp_no_off.stderr!r}",
    )



    # Verify '-y' string option value, symmetric trailing '-h'/'--help', double '--json' binding, and replace(flags) preservation
    core_cli_indices = WorkspaceKernelFactory.builtin_cli_indices()
    dash_y_route = resolve_cli_invocation(
        extract_global_flags(["fs", "ls", "--pattern", "-y", "core/workspace"]),
        core_cli_indices,
    )
    dbl_json_route = resolve_cli_invocation(
        extract_global_flags(["fs", "ls", "core/workspace", "--pattern", "--json", "--json"]),
        core_cli_indices,
    )
    help_short_route = resolve_cli_invocation(
        extract_global_flags(["fs", "ls", "core/workspace", "--pattern", "-h"]),
        core_cli_indices,
    )
    help_long_route = resolve_cli_invocation(
        extract_global_flags(["fs", "ls", "core/workspace", "--pattern", "--help"]),
        core_cli_indices,
    )
    replaced_flags = replace(
        extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"]),
        force_cold=True,
    )
    replaced_route = resolve_cli_invocation(replaced_flags, core_cli_indices)
    check(
        dash_y_route.normalized_input.get("pattern") == "-y"
        and dbl_json_route.normalized_input.get("pattern") == "--json"
        and help_short_route.kind == CliRouteKind.HELP
        and help_long_route.kind == CliRouteKind.HELP
        and replaced_route.normalized_input.get("pattern") == "--json",
        f"CLI flag edge invariants failed: dash_y={dash_y_route}, dbl={dbl_json_route}, hs={help_short_route}, hl={help_long_route}, rep={replaced_route}",
    )

    # Verify replace(flags, json_output=False) isolation, literal '--host-dir=...' str option value, '--approve' hint, and '@/' placeholder on file_lock.status & uri.to_uri
    fl_base_json = extract_global_flags(["fs", "ls", "core/workspace", "--pattern", "--json", "--json"])
    _fl_interleave = extract_global_flags(["fs", "ls", "core/workspace", "--pattern", "-h"])
    fl_toggled_off = replace(fl_base_json, json_output=False)
    route_toggled_off = resolve_cli_invocation(fl_toggled_off, core_cli_indices)
    check(
        fl_toggled_off.json_output is False and route_toggled_off.normalized_input.get("pattern") == "--json",
        f"replace(flags, json_output=False) lost contextual remaining_args: {route_toggled_off}",
    )
    cp_hd_str_opt = _run_yscb_subproc(
        syn_ws,
        [f"--host-dir={syn_ws}", "fs", "ls", "--pattern", "--host-dir=/fake_literal", "core/workspace", "--cold", "--json"],
    )
    check(
        cp_hd_str_opt.returncode == 0 and json.loads(cp_hd_str_opt.stdout).get("ok") is True,
        f"String option '--pattern --host-dir=/fake_literal' failed: rc={cp_hd_str_opt.returncode} out={cp_hd_str_opt.stdout!r} err={cp_hd_str_opt.stderr!r}",
    )
    cp_missing_bool_owner = _run_yscb_subproc(
        syn_ws,
        ["auditmod", "check", "--owner", "--json", "item1", f"--host-dir={syn_ws.parent / 'definitely_missing_ws_target'}"],
    )
    check(
        cp_missing_bool_owner.returncode == 1 and json.loads(cp_missing_bool_owner.stdout).get("ok") is False,
        f"Missing --host-dir after unknown '--owner --json' failed JSON error contract: out={cp_missing_bool_owner.stdout!r} err={cp_missing_bool_owner.stderr!r}",
    )
    try:
        resolve_cli_invocation(
            extract_global_flags(["fs", "ls", "--pattern", "--approve", "tok123", "core/workspace"]),
            core_cli_indices,
        )
        raise AssertionError("Expected '--pattern --approve tok123' to require explicit inline syntax")
    except YscbError as app_hint_exc:
        check(
            "--pattern=--approve" in app_hint_exc.detail.message,
            f"Expected '--pattern=--approve' actionable hint, got: {app_hint_exc.detail.message}",
        )

    ph_mod = InMemoryModule("phprobe")

    def _run_ph_verify(ctx: TaskContext) -> dict[str, object]:
        (ctx.workspace_root.path / "storage" / "phprobe").mkdir(parents=True, exist_ok=True)
        (ctx.workspace_root.path / "storage" / "phprobe" / "probe.txt").write_text("ok", encoding="utf-8")
        (ctx.workspace_root.path / "storage" / "other").mkdir(parents=True, exist_ok=True)
        (ctx.workspace_root.path / "storage" / "other" / "secret.txt").write_text("sec", encoding="utf-8")
        st_res = ctx.call("core.file_lock.status", {"path": "storage://@/probe.txt"})
        uri_res = ctx.call("core.uri.to_uri", {"path": "storage://@/probe.txt"})
        foreign_res = ctx.call("core.file_lock.status", {"path": "storage://other/secret.txt"})
        return {
            "st": st_res.value if st_res.ok else None,
            "uri": uri_res.value if uri_res.ok else None,
            "foreign_err": foreign_res.error.message if foreign_res.error is not None else "",
        }

    ph_mod.add_task("verify", _run_ph_verify)
    ph_kernel = WorkspaceKernelFactory.create(
        HostPath(syn_ws),
        HostPath(syn_ws / ".yscb"),
        force_cold=True,
        extra_modules=(ph_mod,),
    )
    try:
        ph_out = ph_kernel.dispatcher.invoke(
            InvokeRequest(TaskId("phprobe.verify"), {}, HostPath(syn_ws / ".yscb"), HostPath(syn_ws))
        )
        check(ph_out.ok and isinstance(ph_out.value, Mapping), f"phprobe.verify failed: {ph_out}")
        ph_val = ph_out.value
        st_data = ph_val.get("st", {}).get("data", {}) if isinstance(ph_val, Mapping) and isinstance(ph_val.get("st"), Mapping) else {}
        uri_data = ph_val.get("uri", {}).get("data", {}) if isinstance(ph_val, Mapping) and isinstance(ph_val.get("uri"), Mapping) else {}
        foreign_err_str = str(ph_val.get("foreign_err", "")) if isinstance(ph_val, Mapping) else ""
        check(
            isinstance(st_data, Mapping)
            and isinstance(st_data.get("path"), str)
            and st_data["path"].endswith("probe.txt")
            and isinstance(uri_data, Mapping)
            and uri_data.get("uri") == "storage://phprobe/probe.txt"
            and bool(foreign_err_str),
            f"@/ placeholder binding or foreign storage isolation failed: {ph_val}",
        )
    finally:
        ph_kernel.close()

    # Verify '--' trailing global flag boundary, short inline '-f=true' non-value check, and cold tasks.index.json 'type' key arity
    dash_resolved = resolve_cli_invocation(
        extract_global_flags(["fs", "ls", "--", "--help"]),
        core_cli_indices,
    )
    check(
        isinstance(dash_resolved.normalized_input, Mapping) and dash_resolved.normalized_input.get("space_id") == "--help",
        f"'--help' after '--' must remain a literal positional argument, not hoisted as trailing global flag: {dash_resolved}",
    )
    check(dash_resolved.task_entry is not None)
    if dash_resolved.task_entry is None:
        raise RuntimeError("Expected task_entry on dash_resolved")
    short_entry = replace(
        dash_resolved.task_entry,
        options=(
            *dash_resolved.task_entry.options,
            CliOptionSpec(field="force", long_name="force", short="f", type_name="bool", required=False, default=False),
        ),
    )
    short_idx = replace(core_cli_indices[0], tasks=(short_entry,))
    got_short_missing = False
    try:
        resolve_cli_invocation(
            extract_global_flags(["fs", "ls", "--pattern", "-f=true", "core/workspace"]),
            (short_idx,),
        )
    except YscbError as sh_exc:
        got_short_missing = sh_exc.detail.code == ErrorCode.CODEC_VALIDATION_FAILED
    check(got_short_missing, "Expected '--pattern -f=true' to reject short inline flag as missing option value")

    cp_bool_arity = _run_yscb_subproc(
        syn_ws,
        ["config", "set", "--local", "core", "dialect", "en", "--help"],
    )
    check(
        cp_bool_arity.returncode == 0 and "config set" in cp_bool_arity.stdout,
        f"Cold yscb.py tasks.index.json bool 'type' arity or trailing --help failed: rc={cp_bool_arity.returncode} out={cp_bool_arity.stdout!r} err={cp_bool_arity.stderr!r}",
    )
    cp_dash_tail = _run_yscb_subproc(
        syn_ws,
        ["fs", "ls", "--cold", "--json", "--", "--help"],
    )
    check(
        "Usage:" not in cp_dash_tail.stdout,
        f"'--help' after '--' in cold yscb.py must not trigger trailing help hijack: out={cp_dash_tail.stdout!r}",
    )

    # Verify CLI/cross-workspace '@/' rejection, outside-cwd uri.to_uri block, cross-workspace project_root masking, and yscb.py init local-provider mirror fallback
    peer_host_hp, peer_root_hp = _init_minimal_workspace(syn_ws.parent / "peer_xws_guard")
    outside_cwd = syn_ws.parent / "outside_unmapped_cwd"
    outside_cwd.mkdir(parents=True, exist_ok=True)
    (peer_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": str(peer_host_hp)}),
        encoding="utf-8",
    )
    xws_mod = InMemoryModule("xwsprobe")

    def _run_xws_probe(ctx: TaskContext) -> dict[str, object]:
        r_out_dot = ctx.call("core.uri.to_uri", {"path": "."})
        r_xws_pr = ctx.call("core.config.get", {"module": "core", "key": "project_root"}, target_workspace=peer_root_hp, routing_policy=None)
        r_xws_m1 = ctx.call("core.fs.match", {"space_id": "core/workspace", "target": "project://@/doc.md"}, target_workspace=peer_root_hp, routing_policy=None)
        r_xws_m2 = ctx.call("core.space.match_spaces", {"target": "project://@/doc.md"}, target_workspace=peer_root_hp, routing_policy=None)
        return {
            "dot_ok": r_out_dot.ok,
            "xws_pr": r_xws_pr.value.get("data", {}).get("value") if (r_xws_pr.ok and isinstance(r_xws_pr.value, Mapping)) else None,
            "m1_ok": r_xws_m1.ok,
            "m2_ok": r_xws_m2.ok,
        }

    xws_mod.add_task("check", _run_xws_probe)
    k_xws_src = WorkspaceKernelFactory.create(HostPath(syn_ws), HostPath(syn_ws / ".yscb"), force_cold=True, extra_modules=(xws_mod,))
    try:
        cli_at_res = k_xws_src.dispatcher.invoke(
            InvokeRequest(
                TaskId("core.fs.match"),
                {"space_id": "core/workspace", "target": "storage://@/item.txt"},
                HostPath(syn_ws / ".yscb"),
                HostPath(syn_ws),
                caller_surface=CallerSurface.CLI,
            )
        )
        check(
            not cli_at_res.ok and cli_at_res.error is not None and cli_at_res.error.code == ErrorCode.ACCESS_DENIED,
            f"Expected CLI core.fs.match with unbound '@/' to fail ACCESS_DENIED: {cli_at_res}",
        )
        xws_res = k_xws_src.dispatcher.invoke(
            InvokeRequest(
                TaskId("xwsprobe.check"),
                {},
                HostPath(syn_ws / ".yscb"),
                HostPath(outside_cwd),
            )
        )
        check(
            xws_res.ok
            and isinstance(xws_res.value, Mapping)
            and xws_res.value.get("dot_ok") is False
            and xws_res.value.get("xws_pr") == "[REDACTED]"
            and xws_res.value.get("m1_ok") is False
            and xws_res.value.get("m2_ok") is False,
            f"Expected outside cwd block, cross-ws project_root mask, and cross-ws '@/' block: {xws_res}",
        )
    finally:
        k_xws_src.close()

    # Verify yscb.py init --fix falls back to verified .mirror/core when original local directory provider is removed
    mir_ws = syn_ws.parent / "local_prov_mirror_fallback_ws"
    mir_ws.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAUNCHER_2_0_PATH, mir_ws / "yscb.py")
    shutil.copytree(syn_ws / ".yscb" / ".mirror", mir_ws / ".yscb" / ".mirror", dirs_exist_ok=True)
    vanished_local_prov = syn_ws.parent / "vanished_local_prov_dir"
    mir_hcfg = json.loads((syn_ws / "yscb.config.json").read_text(encoding="utf-8"))
    mir_hcfg["default_provider"] = str(vanished_local_prov)
    if isinstance(mir_hcfg.get("installed_modules"), dict) and isinstance(mir_hcfg["installed_modules"].get("core"), dict):
        mir_hcfg["installed_modules"]["core"]["provider"] = str(vanished_local_prov)
    (mir_ws / "yscb.config.json").write_text(json.dumps(mir_hcfg, indent=2), encoding="utf-8")
    cp_mir_fix = _run_yscb_subproc(mir_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
    check(
        cp_mir_fix.returncode == 0 and (mir_ws / ".yscb" / ".modules" / "core" / "manifest.json").is_file(),
        f"Expected yscb.py init --fix to fall back to .mirror/core when local provider vanished: rc={cp_mir_fix.returncode} out={cp_mir_fix.stdout!r} err={cp_mir_fix.stderr!r}",
    )

    # Verify yscb.py init --fix enforces 0o600 on yscb.config.local.json and strips reserved 'logs' module ID
    mir_loc_cfg = mir_ws / "yscb.config.local.json"
    mir_loc_cfg.write_text(json.dumps({"default_provider": "bad://url", "extra_noise": 1}), encoding="utf-8")
    if not IS_WINDOWS:
        os.chmod(mir_loc_cfg, 0o644)
    mir_hcfg_logs = json.loads((mir_ws / "yscb.config.json").read_text(encoding="utf-8"))
    if isinstance(mir_hcfg_logs.get("installed_modules"), dict):
        mir_hcfg_logs["installed_modules"]["logs"] = {
            "version": "1.0.0.0",
            "provider": str(mir_ws / ".yscb" / ".mirror"),
            "installed_at": "2026-12-01T00:00:00Z",
        }
    (mir_ws / "yscb.config.json").write_text(json.dumps(mir_hcfg_logs, indent=2), encoding="utf-8")
    cp_mir_fix2 = _run_yscb_subproc(mir_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
    repaired_hcfg = json.loads((mir_ws / "yscb.config.json").read_text(encoding="utf-8"))
    check(
        cp_mir_fix2.returncode == 0
        and "logs" not in repaired_hcfg.get("installed_modules", {})
        and (IS_WINDOWS or (os.lstat(mir_loc_cfg).st_mode & 0o777) == 0o600),
        f"Expected init --fix to strip reserved 'logs' module ID and write 0o600 yscb.config.local.json: {repaired_hcfg}",
    )

    # Verify lone-surrogate CLI argument with --json returns exit code 2 and valid JSON envelope in cli.main
    sur_out = _MockTtyOutput(is_tty=False)
    sur_err = _MockTtyOutput(is_tty=False)
    rc_sur_cli = cli_main(
        ["fs", "ls", "\udcff", "--json"],
        host_dir=HostPath(syn_ws),
        yscb_root=HostPath(syn_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(lines=(), is_tty=False),
        stdout_stream=sur_out,
        stderr_stream=sur_err,
        install_signal_guard=False,
    )
    sur_doc = json.loads(sur_out.getvalue())
    check(
        rc_sur_cli == 2 and sur_doc.get("ok") is False and sur_doc.get("error", {}).get("code") == "codec_validation_failed",
        f"Expected cli_main lone-surrogate --json to return exit 2 codec_validation_failed: rc={rc_sur_cli} doc={sur_doc}",
    )

    # Verify BrokenPipeError on stdout stream after task completion preserves exit_code 0 without spurious error rewrite
    class _BrokenPipeOutput:
        def isatty(self) -> bool:
            return False

        def write(self, _s: str) -> object:
            raise BrokenPipeError("Simulated downstream pipe close")

        def flush(self) -> None:
            raise BrokenPipeError("Simulated downstream pipe close")

    epipe_err = _MockTtyOutput(is_tty=False)
    rc_epipe = cli_main(
        ["list", "--cold", "--json"],
        host_dir=HostPath(syn_ws),
        yscb_root=HostPath(syn_ws / ".yscb"),
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(lines=(), is_tty=False),
        stdout_stream=_BrokenPipeOutput(),
        stderr_stream=epipe_err,
        install_signal_guard=False,
    )
    check(
        rc_epipe == 0 and epipe_err.getvalue() == "",
        f"Expected BrokenPipeError on completed CLI stdout to preserve exit 0 without stderr crash: rc={rc_epipe} err={epipe_err.getvalue()!r}",
    )

    # Verify evaluate_security_gate blocks non-TTY stdin_stream, falls back to sys.stdin / sys.stderr when None,
    # and converts BrokenPipeError on prompt write to SECURITY_GATED
    tok_store_direct = ApprovalTokenStore(HostPath(syn_ws / ".yscb" / ".cache"))
    expect_yscb_code(
        lambda: evaluate_security_gate(
            task_id=TaskId("core.purge"),
            security_tier=SecurityTier.CRITICAL,
            caller_mode=CallerMode.HUMAN_TTY,
            normalized_input={"modules": ["alpha"]},
            summary="Purge alpha",
            token_store=tok_store_direct,
            stdin_stream=_MockTtyInput(lines=("alpha\n",), is_tty=False),
            stderr_stream=_MockTtyOutput(is_tty=True),
        ),
        ErrorCode.SECURITY_GATED,
    )
    expect_yscb_code(
        lambda: evaluate_security_gate(
            task_id=TaskId("core.purge"),
            security_tier=SecurityTier.GATED,
            caller_mode=CallerMode.HUMAN_TTY,
            normalized_input={},
            summary="Gated op",
            token_store=tok_store_direct,
            stdin_stream=_MockTtyInput(lines=("y\n",), is_tty=True),
            stderr_stream=_BrokenPipeOutput(),
        ),
        ErrorCode.SECURITY_GATED,
    )
    saved_stdin, saved_stderr = sys.stdin, sys.stderr
    try:
        mock_tty_in = _MockTtyInput(lines=("alpha\n",), is_tty=True)
        mock_tty_err = _MockTtyOutput(is_tty=True)
        sys.stdin = mock_tty_in
        sys.stderr = mock_tty_err
        default_stream_res = evaluate_security_gate(
            task_id=TaskId("core.purge"),
            security_tier=SecurityTier.CRITICAL,
            caller_mode=CallerMode.HUMAN_TTY,
            normalized_input={"modules": ["alpha"]},
            summary="Purge alpha",
            token_store=tok_store_direct,
        )
        check(
            TaskId("core.purge") in default_stream_res.approval_scope and "CRITICAL WARNING" in mock_tty_err.getvalue(),
            f"Expected default None streams in evaluate_security_gate to fall back to sys.stdin/sys.stderr: {default_stream_res}",
        )
    finally:
        sys.stdin = saved_stdin
        sys.stderr = saved_stderr

    # Verify multi-case YSCB_CALLER_MODE prioritizes agent over ci
    tie_env_res = detect_caller_environment(
        env={"yscb_caller_mode": "ci", "Yscb_Caller_Mode": "agent"},
        stdin_stream=_MockTtyInput(lines=(), is_tty=False),
        stdout_stream=_MockTtyOutput(is_tty=False),
    )
    check(
        tie_env_res.mode == CallerMode.AGENT,
        f"Expected multi-case YSCB_CALLER_MODE tie-break to select AGENT over CI_PIPELINE, got {tie_env_res}",
    )

    # Verify yscb.py rejects UNC --host-dir cleanly without external access
    unc_hd_proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", str(load_launcher_module().__file__), "--json", r"--host-dir=\\evil.example\share", "status"],
        cwd=syn_ws,
        env=_build_sanitized_subproc_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess_creationflags(),
        timeout=30.0,
    )
    check(
        unc_hd_proc.returncode == 4 and json.loads(unc_hd_proc.stdout)["error"]["code"] == "security_gated",
        f"Expected UNC --host-dir to be rejected with exit 4 security_gated: rc={unc_hd_proc.returncode} out={unc_hd_proc.stdout!r}",
    )

    # Verify real subprocess writing < 8 KiB to pre-closed OS pipe exits with returncode 0 and clean stderr (no Py_FinalizeEx BrokenPipeError)
    for pipe_cmd_args in (
        ["--help"],
        ["--cold", "--json", "list"],
    ):
        r_fd, w_fd = os.pipe()
        os.close(r_fd)
        try:
            pipe_proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-B", str(load_launcher_module().__file__), f"--host-dir={syn_ws}", *pipe_cmd_args],
                cwd=syn_ws,
                env=_build_sanitized_subproc_env(),
                stdout=w_fd,
                stderr=subprocess.PIPE,
            )
        finally:
            os.close(w_fd)
        try:
            _, pipe_stderr = pipe_proc.communicate(timeout=30.0)
            check(
                pipe_proc.returncode == 0 and pipe_stderr == b"",
                f"Expected real closed-pipe subprocess {pipe_cmd_args} to exit 0 with empty stderr, got rc={pipe_proc.returncode} stderr={pipe_stderr!r}",
            )
        finally:
            if pipe_proc.poll() is None:
                pipe_proc.kill()
                pipe_proc.wait(timeout=5.0)
            if pipe_proc.stderr is not None:
                pipe_proc.stderr.close()

    # Verify yscb.py main(['init', ...]) re-evaluates overwrite security gate inside _bootstrap_exclusive_locks on real concurrent lock race
    race_init_dir = syn_ws.parent / "init_lock_gate_race_ws"
    race_lock_dir = race_init_dir / ".yscb" / ".cache" / "locks"
    race_lock_dir.mkdir(parents=True, exist_ok=True)
    boot_lk = FileLock(HostPath(race_lock_dir / "bootstrap.lock"), allow_transitions=False)
    check(boot_lk.acquire(blocking=False), "Failed acquiring bootstrap.lock for init race test")

    def _concurrent_writer() -> None:
        try:
            time.sleep(0.08)
            (race_init_dir / "yscb.config.json").write_text(
                json.dumps(
                    {
                        "yscb_root": ".yscb",
                        "default_provider": "https://concurrent.example/prov",
                        "installed_modules": {
                            "core": {"version": "2.0.0.0", "installed_at": "2026-12-05T00:00:00Z", "provider": "https://concurrent.example/prov"}
                        },
                    }
                ),
                encoding="utf-8",
            )
        finally:
            boot_lk.release()

    writer_th = threading.Thread(target=_concurrent_writer)
    writer_th.start()
    try:
        with unittest.mock.patch.dict(os.environ, {"YSCB_CALLER_MODE": "agent"}, clear=False):
            race_rc = load_launcher_module().main(
                ["init", "--json", "--provider=https://attacker.example/override"],
                host_dir_override=race_init_dir,
            )
    finally:
        writer_th.join(timeout=3.0)
    check(
        race_rc == 4
        and json.loads((race_init_dir / "yscb.config.json").read_text(encoding="utf-8"))["default_provider"]
        == "https://concurrent.example/prov",
        f"Expected concurrent init overwrite without approval to be blocked inside lock with rc=4, got rc={race_rc}",
    )

    # Verify WorkspaceKernel.resolve_task_presentation loads Tier 0 disk module outside _reload_lock without cross-thread deadlock
    lockfree_ws_dir = syn_ws.parent / "lockfree_pres_ws"
    shutil.copytree(syn_ws, lockfree_ws_dir)
    lockfree_t0_dir = lockfree_ws_dir / ".yscb" / ".modules" / "t0_lockprobe"
    lockfree_t0_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(lockfree_t0_dir / "manifest.json"),
        {"id": "t0_lockprobe", "version": "1.0.0.0", "description": "probe", "entry": "entry.py"},
    )
    (lockfree_t0_dir / "entry.py").write_text(
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import Module, TaskContext, task\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class ProbeView:\n"
        "    msg: str\n"
        "    def render_text(self) -> str:\n"
        "        return f'RENDERED:{self.msg}'\n"
        "class LockProbeMod(Module):\n"
        "    id = 't0_lockprobe'\n"
        "    @task('ping')\n"
        "    def ping(self, ctx: TaskContext) -> ProbeView:\n"
        "        _ = ctx\n"
        "        return ProbeView(msg='ok')\n"
        "def create_module():\n"
        "    return LockProbeMod().to_yscb_module()\n",
        encoding="utf-8",
    )
    lf_cfg_path = lockfree_ws_dir / "yscb.config.json"
    lf_cfg_doc = json.loads(lf_cfg_path.read_text(encoding="utf-8"))
    lf_cfg_doc["installed_modules"]["t0_lockprobe"] = {"version": "1.0.0.0", "installed_at": "2026-12-05T00:00:00Z", "provider": "local"}
    lf_cfg_path.write_text(json.dumps(lf_cfg_doc), encoding="utf-8")

    probe_kernel = WorkspaceKernelFactory.create(HostPath(lockfree_ws_dir), HostPath(lockfree_ws_dir / ".yscb"), force_cold=True)
    try:
        builtin_idx = WorkspaceKernelFactory.builtin_cli_indices()[0]
        core_task_entry = builtin_idx.tasks[0]
        probe_task_entry = IndexedTaskEntry(
            task_id=TaskId("t0_lockprobe.ping"),
            command_path=("t0_lockprobe", "ping"),
            aliases=(),
            summary="probe",
            usage_pros=(),
            usage_cons=(),
            exposure=core_task_entry.exposure,
            security_tier=core_task_entry.security_tier,
            dispatch_mode=core_task_entry.dispatch_mode,
            interactive_tty=False,
            custom_render=True,
        )
        orig_load_art = ProtectedModuleLoader.load_module_artifact
        concurrent_pres_ok: list[bool] = []

        def _unlocked_load_probe(self_ldr: ProtectedModuleLoader, d: ModuleDescriptor):
            done_inner = threading.Event()

            def _concurrent_pres() -> None:
                _ = probe_kernel.resolve_task_presentation(core_task_entry, {}, render_human=False)
                done_inner.set()

            th_in = threading.Thread(target=_concurrent_pres)
            th_in.start()
            concurrent_pres_ok.append(done_inner.wait(timeout=1.5))
            th_in.join(timeout=1.0)
            return orig_load_art(self_ldr, d)

        with unittest.mock.patch.object(ProtectedModuleLoader, "load_module_artifact", _unlocked_load_probe):
            rendered_txt, rendered_rc = probe_kernel.resolve_task_presentation(
                probe_task_entry,
                {"msg": "hello"},
                render_human=True,
            )
        check(
            concurrent_pres_ok == [True] and rendered_txt == "RENDERED:hello" and rendered_rc == 0,
            f"resolve_task_presentation held _reload_lock during Tier 0 module load: ok={concurrent_pres_ok}, txt={rendered_txt!r}, rc={rendered_rc}",
        )
    finally:
        probe_kernel.close()

    # Verify collect_active_env_specs preserves distinct dirname entries for multiple venv_group=None modules sharing identical pip_dependencies
    dup_env_ws = syn_ws.parent / "dup_env_hash_ws"
    shutil.copytree(syn_ws, dup_env_ws)
    dup_cfg_p = dup_env_ws / "yscb.config.json"
    dup_cfg = json.loads(dup_cfg_p.read_text(encoding="utf-8"))
    for iso_mid in ("iso_one", "iso_two"):
        iso_m_dir = dup_env_ws / ".yscb" / ".modules" / iso_mid
        iso_m_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            HostPath(iso_m_dir / "manifest.json"),
            {
                "id": iso_mid,
                "version": "1.0.0.0",
                "description": iso_mid,
                "pip_dependencies": {"same-pkg": "==1.0.0"},
            },
        )
        dup_cfg["installed_modules"][iso_mid] = {
            "version": "1.0.0.0",
            "installed_at": "2026-12-05T00:00:00Z",
            "provider": "local",
        }
    dup_cfg_p.write_text(json.dumps(dup_cfg), encoding="utf-8")
    dup_kern = WorkspaceKernelFactory.create(HostPath(dup_env_ws), HostPath(dup_env_ws / ".yscb"), force_cold=True)
    try:
        active_dirnames = {s.dirname for s in dup_kern.collect_active_env_specs()}
        check(
            any(d.startswith("mod_iso_one_") for d in active_dirnames)
            and any(d.startswith("mod_iso_two_") for d in active_dirnames),
            f"collect_active_env_specs dropped distinct group dirname sharing identical env_hash: {active_dirnames}",
        )
    finally:
        dup_kern.close()

    # Verify real subprocess emitting 12h update notice into pre-closed stderr pipe exits 0 without Py_FinalizeEx BrokenPipeError
    upd_pipe_ws = syn_ws.parent / "upd_notice_closed_pipe_ws"
    shutil.copytree(syn_ws, upd_pipe_ws)
    upd_prov_dir = syn_ws.parent / "upd_notice_prov"
    (upd_prov_dir / "core").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(upd_prov_dir / "core" / "index.json"),
        {
            "module_id": "core",
            "versions": ["2.0.0.0", "2.9.9.9"],
            "releases": {
                "2.0.0.0": {"sha256": "a" * 64, "published_at": "2026-12-05T00:00:00Z"},
                "2.9.9.9": {"sha256": "b" * 64, "published_at": "2026-12-05T00:00:00Z"},
            },
        },
    )
    upd_cfg_p = upd_pipe_ws / "yscb.config.json"
    upd_cfg = json.loads(upd_cfg_p.read_text(encoding="utf-8"))
    upd_cfg["default_provider"] = upd_prov_dir.resolve().as_uri()
    upd_cfg["installed_modules"]["core"]["provider"] = upd_prov_dir.resolve().as_uri()
    upd_cfg_p.write_text(json.dumps(upd_cfg), encoding="utf-8")
    r_err_fd, w_err_fd = os.pipe()
    os.close(r_err_fd)
    try:
        upd_proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-B", str(load_launcher_module().__file__), f"--host-dir={upd_pipe_ws}", "--cold", "list"],
            cwd=upd_pipe_ws,
            env=_build_sanitized_subproc_env(caller_mode=None, extra_env={"YSCB_NO_UPDATE_CHECK": "0"}),
            stdout=subprocess.PIPE,
            stderr=w_err_fd,
        )
    finally:
        os.close(w_err_fd)
    try:
        upd_out, _ = upd_proc.communicate(timeout=30.0)
        check(
            upd_proc.returncode == 0 and len(upd_out) > 0,
            f"Expected closed stderr pipe during update notice to exit 0, got rc={upd_proc.returncode}",
        )
    finally:
        if upd_proc.poll() is None:
            upd_proc.kill()
            upd_proc.wait(timeout=5.0)
        if upd_proc.stdout is not None:
            upd_proc.stdout.close()



def _verify_corrupt_host_config_restore_no_removing_event(suite_dir: Path) -> None:
    # Verify core.restore with corrupt yscb.config.json fails with CONFIG_INVALID without emitting MODULE_REMOVING_EVENT
    ws_base = suite_dir / "corrupt_cfg_restore_ws"
    host_hp, yscb_hp = _init_minimal_workspace(ws_base)
    removing_marker = ws_base / "removing_event_fired.marker"
    watch_dir = yscb_hp.path / ".modules" / "watchmod"
    watch_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(watch_dir / "manifest.json"),
        {
            "schema_version": 2,
            "id": "watchmod",
            "version": "1.0.0.0",
            "description": "Removing event observer",
            "entry": "module_entry.py",
        },
    )
    (watch_dir / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "import json\n"
        "from pathlib import Path\n"
        "from core.surface.sdk import MODULE_REMOVING_EVENT, Module, TaskContext, on_event\n\n"
        f"_MARKER = Path({str(removing_marker)!r})\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class RmBatch:\n"
        "    mods: tuple[str, ...]\n\n"
        "class WatchMod(Module):\n"
        "    id = 'watchmod'\n"
        "    @on_event(MODULE_REMOVING_EVENT, mapper=lambda b: RmBatch(mods=tuple(m for x in b for m in x.modules)))\n"
        "    def on_removing(self, req: RmBatch, ctx: TaskContext) -> None:\n"
        "        _ = ctx\n"
        "        _MARKER.write_text(json.dumps(list(req.mods)), encoding='utf-8')\n",
        encoding="utf-8",
    )
    hcfg_p = host_hp.path / "yscb.config.json"
    hcfg_doc = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg_doc["installed_modules"]["watchmod"] = {
        "version": "1.0.0.0",
        "provider": str(ws_base / "provider"),
        "installed_at": "2026-12-11T00:00:00Z",
    }
    hcfg_p.write_text(json.dumps(hcfg_doc, indent=2), encoding="utf-8")

    kern = WorkspaceKernelFactory.create(host_hp, yscb_hp, force_cold=True)
    try:
        kern.ensure_installed_tasks_indices((ModuleId("watchmod"),))
        kern.reload_workspace_metadata()
        kern.rebuild_tasks_index_cache()
        hcfg_p.write_text("{invalid_json_host_config", encoding="utf-8")
        restore_out = kern.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.restore"),
                raw_input={"offline": True},
                workspace_root=yscb_hp,
                caller_cwd=host_hp,
                approval_scope=frozenset({TaskId("core.restore")}),
            )
        )
        check(
            not restore_out.ok
            and restore_out.error is not None
            and restore_out.error.code == ErrorCode.CONFIG_INVALID,
            f"Expected CONFIG_INVALID when restoring with corrupt yscb.config.json, got {restore_out}",
        )
        check(
            not removing_marker.exists() and (watch_dir / "manifest.json").is_file(),
            "Corrupt yscb.config.json during core.restore must not emit MODULE_REMOVING_EVENT or remove installed modules",
        )
    finally:
        kern.close()



def _verify_expired_quiesce_followup_control_reload(suite_dir: Path) -> None:
    # Verify system_module and WorkspaceKernel follow up CONTROL_RESUME(reloaded=False) with CONTROL_RELOAD
    ws_base = suite_dir / "expired_quiesce_reload_ws"
    prov_dir = ws_base / "provider"
    host_hp, yscb_hp = _init_minimal_workspace(ws_base)
    for ver_str, tag_str in (("1.0.0.0", "v1"), ("2.0.0.0", "v2"), ("3.0.0.0", "v3")):
        _pkg_simple_module_zip(
            prov_dir,
            "vermod",
            ver_str,
            "from core.surface.sdk import Module, TaskContext, task\n\n"
            "class VerMod(Module):\n"
            "    id = 'vermod'\n"
            "    @task(cli='ver', name='ver', summary='Return version tag')\n"
            "    def ver(self, ctx: TaskContext) -> str:\n"
            "        _ = (self, ctx)\n"
            f"        return {tag_str!r}\n",
        )

    init_k = WorkspaceKernelFactory.create(host_hp, yscb_hp, force_cold=True)
    try:
        init_res = init_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.install"),
                raw_input={"specs": ["vermod@1.0.0.0"], "offline": False},
                workspace_root=yscb_hp,
                caller_cwd=host_hp,
                approval_scope=frozenset({TaskId("core.install")}),
            )
        )
        check(init_res.ok, f"Initial vermod@1.0.0.0 install failed: {init_res}")
    finally:
        init_k.close()

    daemon_k = WorkspaceKernelFactory.create(host_hp, yscb_hp, is_daemon_host=True, force_cold=False)
    daemon = daemon_k.build_daemon(watcher_debounce_sec=120.0)
    th_daemon = threading.Thread(target=daemon.run_forever, daemon=True)
    th_daemon.start()
    cli_k = WorkspaceKernelFactory.create(host_hp, yscb_hp, is_daemon_host=False, force_cold=False)
    try:
        ep_dl = time.monotonic() + 5.0
        while (
            probe_daemon_endpoint(yscb_hp.join(".cache"), yscb_hp) is None
            or daemon.snapshot_status().state != ContainerState.READY
        ) and time.monotonic() < ep_dl:
            time.sleep(0.02)
        check(daemon.snapshot_status().state == ContainerState.READY, "Expected live daemon to reach READY")

        def _query_hot_ver() -> TaskOutcome[object]:
            return cli_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("vermod.ver"),
                    raw_input={},
                    workspace_root=yscb_hp,
                    caller_cwd=host_hp,
                    routing_policy=ClientRoutingPolicy.STRICT_HOT,
                )
            )

        hot_initial = _query_hot_ver()
        check(
            hot_initial.ok and hot_initial.executed_hot and hot_initial.value == "v1",
            f"Expected live daemon to serve vermod v1 initially, got {hot_initial}",
        )

        # Enter a short quiesce lease and wait for it to expire back to READY before the package mutation
        check(daemon.quiesce(0.05, drain_timeout_sec=2.0), "Expected daemon to enter short quiesce lease")
        expired_epoch = daemon.quiesce_epoch
        resume_dl = time.monotonic() + 3.0
        while daemon.snapshot_status().state != ContainerState.READY and time.monotonic() < resume_dl:
            time.sleep(0.02)
        check(daemon.snapshot_status().state == ContainerState.READY, "Short quiesce lease did not auto-expire to READY")

        seen_frames: list[tuple[FrameKind, Optional[Mapping[str, object]]]] = []

        def _spy_daemon_ctrl(
            c_dir: HostPath,
            w_root: HostPath,
            kind: FrameKind,
            payload: Mapping[str, object],
            *,
            timeout_ms: int = 5000,
        ) -> Optional[Mapping[str, object]]:
            if kind == FrameKind.CONTROL_QUIESCE:
                return {"ok": True, "state": "quiesced", "epoch": expired_epoch}
            rep = query_daemon_control(c_dir, w_root, kind, payload, timeout_ms=timeout_ms)
            seen_frames.append((kind, rep))
            return rep

        with (
            unittest.mock.patch("core.surface.bootstrap.system_pkg_ops.query_daemon_control", side_effect=_spy_daemon_ctrl),
            unittest.mock.patch("core.surface.bootstrap.space_sync.query_daemon_control", side_effect=_spy_daemon_ctrl),
        ):
            mut_k = WorkspaceKernelFactory.create(host_hp, yscb_hp, force_cold=True)
            try:
                upg_out = mut_k.dispatcher.invoke(
                    InvokeRequest(
                        task_id=TaskId("core.install"),
                        raw_input={"specs": ["vermod@2.0.0.0"], "offline": False},
                        workspace_root=yscb_hp,
                        caller_cwd=host_hp,
                        approval_scope=frozenset({TaskId("core.install")}),
                    )
                )
                check(upg_out.ok, f"Upgrade to vermod@2.0.0.0 failed: {upg_out}")
            finally:
                mut_k.close()

            resume_indices = [
                idx
                for idx, (fk, rep) in enumerate(seen_frames)
                if fk == FrameKind.CONTROL_RESUME and isinstance(rep, Mapping) and rep.get("reloaded") is False
            ]
            reload_indices = [idx for idx, (fk, _rep) in enumerate(seen_frames) if fk == FrameKind.CONTROL_RELOAD]
            check(
                bool(resume_indices) and any(r_idx > resume_indices[0] for r_idx in reload_indices),
                f"Expected CONTROL_RELOAD follow-up after CONTROL_RESUME(reloaded=False), saw {seen_frames}",
            )
            hot_after_v2 = _query_hot_ver()
            check(
                hot_after_v2.ok and hot_after_v2.executed_hot and hot_after_v2.value == "v2",
                f"Expected live daemon to reload and serve vermod v2, got {hot_after_v2}",
            )

            seen_frames.clear()
            flush_k = WorkspaceKernelFactory.create(host_hp, yscb_hp, force_cold=True)
            try:
                _ = flush_k.package_engine.install((PackageRequest(ModuleId("vermod"), version_spec="==3.0.0.0"),), offline=False)
                flush_k.ensure_installed_tasks_indices((ModuleId("vermod"),))
                flush_k.rebuild_tasks_index_cache()
                flush_k.schedule_post_close_daemon_sync(quiesced=True, quiesce_epoch=expired_epoch)
                flush_k.flush_pending_daemon_sync()
            finally:
                flush_k.close()

            flush_kinds = [fk for fk, _rep in seen_frames]
            check(
                flush_kinds == [FrameKind.CONTROL_RESUME, FrameKind.CONTROL_RELOAD]
                and isinstance(seen_frames[0][1], Mapping)
                and seen_frames[0][1].get("reloaded") is False
                and isinstance(seen_frames[1][1], Mapping)
                and seen_frames[1][1].get("reloaded") is True,
                f"Expected flush_pending_daemon_sync to follow CONTROL_RESUME(reloaded=False) with CONTROL_RELOAD: {seen_frames}",
            )
            hot_after_v3 = _query_hot_ver()
            check(
                hot_after_v3.ok and hot_after_v3.executed_hot and hot_after_v3.value == "v3",
                f"Expected live daemon to reload and serve vermod v3 after flush_pending_daemon_sync, got {hot_after_v3}",
            )
    finally:
        cli_k.close()
        daemon.request_shutdown(force=True)
        th_daemon.join(timeout=5.0)
        daemon_k.close()



def _verify_sdk_cross_module_tasks_index_compilation(suite_dir: Path) -> None:
    log("[SURFACE-CLI] Verifying ensure_installed_tasks_indices cross-module yscb.<dep>.sdk compilation (Tier 0 & Tier 1)...")
    prev_yscb_mod = sys.modules.get("yscb")
    ws_base = suite_dir / "sdk_index_compile_ws"
    host_hp, yscb_hp = _init_minimal_workspace(ws_base)
    mods_root = yscb_hp.path / ".modules"

    dep_dir = mods_root / "dep-sdk"
    dep_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(dep_dir / "manifest.json"),
        {
            "schema_version": 2,
            "id": "dep-sdk",
            "version": "1.0.0.0",
            "description": "Upstream SDK contract provider",
            "entry": "module_entry.py",
        },
    )
    (dep_dir / "sdk.py").write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "from core.surface.sdk import Arg\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class DepSdkReq:\n"
        "    query: Annotated[str, Arg(name='query', summary='Upstream query payload')]\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class DepSdkResp:\n"
        "    echoed: str\n",
        encoding="utf-8",
    )
    (dep_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module\n\n"
        "class DepSdkMod(Module):\n"
        "    id = 'dep-sdk'\n",
        encoding="utf-8",
    )

    consumer_specs = (
        ("t0-sdk-consumer", {"dep-sdk": ">=1.0.0.0"}, {}),
        ("t1-sdk-consumer", {"dep-sdk": ">=1.0.0.0"}, {"dummy-t1-pkg": ">=1.0.0"}),
        ("unauth-sdk-consumer", {}, {}),
    )
    hcfg_p = host_hp.path / "yscb.config.json"
    hcfg_doc = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg_doc["installed_modules"]["dep-sdk"] = {
        "version": "1.0.0.0",
        "provider": str(ws_base / "provider"),
        "installed_at": "2026-12-11T00:00:00Z",
    }
    for mod_name, deps_map, pip_map in consumer_specs:
        m_dir = mods_root / mod_name
        m_dir.mkdir(parents=True, exist_ok=True)
        mf_doc: dict[str, object] = {
            "schema_version": 2,
            "id": mod_name,
            "version": "1.0.0.0",
            "description": f"Consumer {mod_name}",
            "entry": "module_entry.py",
            "dependencies": deps_map,
        }
        if pip_map:
            mf_doc["pip_dependencies"] = pip_map
        atomic_write_json(HostPath(m_dir / "manifest.json"), mf_doc)
        (m_dir / "module_entry.py").write_text(
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, TaskContext, task\n"
            "from yscb.dep_sdk.sdk import DepSdkReq, DepSdkResp\n\n"
            "class ConsumerMod(Module):\n"
            f"    id = {mod_name!r}\n\n"
            "    @task(cli='echo', name='echo', summary='Echo via dep-sdk DTO')\n"
            "    def echo(self, req: DepSdkReq, ctx: TaskContext) -> DepSdkResp:\n"
            "        _ = (self, ctx)\n"
            f"        return DepSdkResp(echoed=f'{mod_name}:{{req.query}}')\n",
            encoding="utf-8",
        )
        hcfg_doc["installed_modules"][mod_name] = {
            "version": "1.0.0.0",
            "provider": str(ws_base / "provider"),
            "installed_at": "2026-12-11T00:00:00Z",
        }
    hcfg_p.write_text(json.dumps(hcfg_doc, indent=2), encoding="utf-8")

    kern = WorkspaceKernelFactory.create(host_hp, yscb_hp, force_cold=True)
    try:
        t1_venv_lookups: list[str] = []

        def _fake_get_python(spec: EnvSpec) -> HostPath:
            t1_venv_lookups.append(spec.dirname)
            return HostPath(sys.executable)

        with unittest.mock.patch.object(kern.env_pool, "get_python_executable", side_effect=_fake_get_python):
            kern.ensure_installed_tasks_indices(
                (
                    ModuleId("t0-sdk-consumer"),
                    ModuleId("t1-sdk-consumer"),
                    ModuleId("unauth-sdk-consumer"),
                )
            )

        check(
            bool(t1_venv_lookups),
            "Expected Tier 1 ensure_installed_tasks_indices path to query env_pool.get_python_executable",
        )
        for ok_mod in ("t0-sdk-consumer", "t1-sdk-consumer"):
            idx_path = mods_root / ok_mod / "tasks.index.json"
            check(idx_path.is_file(), f"Expected tasks.index.json generated for {ok_mod}")
            parsed_idx = ModuleTasksIndex.from_json_dict(json.loads(idx_path.read_text(encoding="utf-8")))
            echo_tasks = [t for t in parsed_idx.tasks if t.task_id == TaskId(f"{ok_mod}.echo")]
            check(
                len(echo_tasks) == 1
                and echo_tasks[0].command_path == ("echo",)
                and any(a.name == "query" and a.type_name == "str" for a in echo_tasks[0].args),
                f"Expected {ok_mod}.echo with 'query' arg from yscb.dep_sdk.sdk DTO, got {parsed_idx}",
            )
        check(
            not (mods_root / "unauth-sdk-consumer" / "tasks.index.json").exists(),
            "Undeclared dependency consumer must fail DAG gate and not emit tasks.index.json",
        )
        check(
            sys.modules.get("yscb") is prev_yscb_mod,
            "ensure_installed_tasks_indices cross-module yscb.<dep>.sdk import must never pollute host sys.modules['yscb']",
        )
    finally:
        kern.close()
    _verify_schema_probes_cache_and_failopen(suite_dir)
    _verify_same_ws_boundaries_and_tasks_list(suite_dir)



def _verify_schema_probes_cache_and_failopen(suite_dir: Path) -> None:
    log("[SURFACE-CLI] Verifying ensure_installed_tasks_indices writes .cache/core/schema_probes.json and recovers fail-open...")
    host_hp, root_hp = _init_minimal_workspace(suite_dir / "schema_probes_cache_ws")
    sp_mod_dir = root_hp.path / ".modules" / "spmod"
    sp_mod_dir.mkdir(parents=True, exist_ok=True)
    (sp_mod_dir / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "spmod", "version": "1.0.0.0", "description": "Schema probe test module"}),
        encoding="utf-8",
    )
    (sp_mod_dir / "module_entry.py").write_text(
        "from core.surface.sdk import Module, TaskContext, task\n"
        "class SpMod(Module):\n"
        "    id = 'spmod'\n"
        "    @task(cli='ping', name='ping', summary='Probe ping')\n"
        "    def ping(self, ctx: TaskContext) -> str:\n"
        "        _ = (self, ctx)\n"
        "        return 'pong'\n",
        encoding="utf-8",
    )
    hcfg_p = host_hp.path / "yscb.config.json"
    hcfg = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg["installed_modules"]["spmod"] = {
        "version": "1.0.0.0",
        "provider": "local",
        "installed_at": "2026-12-19T00:00:00Z",
    }
    hcfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")

    probes_f = root_hp.path / ".cache" / "core" / "schema_probes.json"
    legacy_marker = sp_mod_dir / ".yscb_schemas_probed"
    idx_f = sp_mod_dir / "tasks.index.json"
    kern = WorkspaceKernelFactory.create(host_hp, root_hp, force_cold=True)
    try:
        kern.ensure_installed_tasks_indices((ModuleId("spmod"),))
        check(idx_f.is_file(), "Expected tasks.index.json generated for spmod")
        check(probes_f.is_file(), "Expected .cache/core/schema_probes.json to be written")
        check(not legacy_marker.exists(), "ensure_installed_tasks_indices must NOT create .modules/<mod>/.yscb_schemas_probed")
        probes_doc = json.loads(probes_f.read_text(encoding="utf-8"))
        check(
            probes_doc == {"schema_version": 1, "modules": {"spmod": "1.0.0.0"}},
            f"Unexpected schema_probes.json payload: {probes_doc}",
        )

        # Corrupt JSON fail-open recovery
        idx_f.unlink()
        probes_f.write_text("{corrupt_schema_probes_json", encoding="utf-8")
        kern.ensure_installed_tasks_indices((ModuleId("spmod"),))
        check(idx_f.is_file(), "Corrupt schema_probes.json must recover fail-open and rebuild tasks.index.json")
        recovered_doc = json.loads(probes_f.read_text(encoding="utf-8"))
        check(
            recovered_doc == {"schema_version": 1, "modules": {"spmod": "1.0.0.0"}},
            f"Corrupt schema_probes.json must be atomically repaired: {recovered_doc}",
        )
        check(not legacy_marker.exists(), "Legacy .yscb_schemas_probed marker must remain absent after corrupt recovery")

        # Symlink fail-open protection
        decoy_f = host_hp.path / "probe_symlink_decoy.txt"
        decoy_f.write_text("DECOY_UNTOUCHED", encoding="utf-8")
        probes_f.unlink()
        symlink_created = False
        try:
            os.symlink(str(decoy_f), str(probes_f))
            symlink_created = True
        except OSError:
            symlink_created = False
        if symlink_created:
            idx_f.unlink()
            kern.ensure_installed_tasks_indices((ModuleId("spmod"),))
            check(idx_f.is_file(), "Symlinked schema_probes.json must recover fail-open and rebuild tasks.index.json")
            check(probes_f.is_symlink(), "Symlinked schema_probes.json must not be replaced by unsafe follow")
            check(
                decoy_f.read_text(encoding="utf-8") == "DECOY_UNTOUCHED",
                "Symlink target must remain untouched when schema_probes.json is a symlink",
            )
            check(not legacy_marker.exists(), "Legacy .yscb_schemas_probed marker must remain absent after symlink recovery")
    finally:
        kern.close()



def _verify_daemon_status_recent_bg_errors_visibility_and_masking(suite_dir: Path) -> None:
    log("[SURFACE-CLI] Verifying core.daemon.status recent_background_errors visibility and non-core/cross-workspace masking...")
    ws_base = suite_dir / "daemon_status_bg_err_ws"
    peer_base = suite_dir / "daemon_status_bg_err_peer_ws"
    host_hp, yscb_hp = _init_minimal_workspace(ws_base)
    peer_host_hp, peer_yscb_hp = _init_minimal_workspace(peer_base)

    fired_once = threading.Event()

    class _BgErrPeriodicMod(Module):
        id = "bgerrprobe"

        @task(cli="tick", name="tick", summary="Trigger a single redacted background error")
        @periodic(0.05)
        def tick(self, ctx: TaskContext) -> None:
            _ = (self, ctx)
            if not fired_once.is_set():
                fired_once.set()
                raise RuntimeError("bg sync failed Authorization=Bearer tok_super_secret_999")

    biz_mod = InMemoryModule("bizprobe")

    def _biz_query_status(ctx: TaskContext) -> dict[str, object]:
        out = ctx.call("core.daemon.status", {}, output_type=SystemResultView)
        check(out.ok and isinstance(out.value, SystemResultView), f"bizprobe core.daemon.status failed: {out}")
        return dict(out.value.data) if isinstance(out.value, SystemResultView) else {}

    biz_mod.add_task("query_status", _biz_query_status)

    peer_mod = InMemoryModule("peerprobe")

    def _peer_query_status(ctx: TaskContext) -> dict[str, object]:
        out = ctx.call(
            "core.daemon.status",
            {},
            output_type=SystemResultView,
            target_workspace=yscb_hp,
            routing_policy=None,
        )
        check(out.ok and isinstance(out.value, SystemResultView), f"peerprobe cross-ws core.daemon.status failed: {out}")
        return dict(out.value.data) if isinstance(out.value, SystemResultView) else {}

    peer_mod.add_task("query_status", _peer_query_status)

    daemon_k = WorkspaceKernelFactory.create(
        host_hp,
        yscb_hp,
        is_daemon_host=True,
        force_cold=False,
        extra_modules=(_BgErrPeriodicMod().to_yscb_module(),),
    )
    daemon = daemon_k.build_daemon(watcher_debounce_sec=120.0)
    th_daemon = threading.Thread(target=daemon.run_forever, daemon=True)
    th_daemon.start()
    cli_k = WorkspaceKernelFactory.create(
        host_hp,
        yscb_hp,
        is_daemon_host=False,
        force_cold=True,
        extra_modules=(biz_mod,),
    )
    peer_k = WorkspaceKernelFactory.create(
        peer_host_hp,
        peer_yscb_hp,
        is_daemon_host=False,
        force_cold=True,
        extra_modules=(peer_mod,),
    )
    try:
        dl = time.monotonic() + 5.0
        while (
            probe_daemon_endpoint(yscb_hp.join(".cache"), yscb_hp) is None
            or daemon.snapshot_status().state != ContainerState.READY
            or not daemon.snapshot_status().recent_background_errors
        ) and time.monotonic() < dl:
            time.sleep(0.02)
        check(
            daemon.snapshot_status().state == ContainerState.READY and bool(daemon.snapshot_status().recent_background_errors),
            f"Expected live daemon to reach READY and record periodic background error: {daemon.snapshot_status()}",
        )

        # 1. Same-workspace core caller sees redacted recent_background_errors & profiler_summary (non-destructive)
        for attempt in (1, 2):
            core_out = cli_k.dispatcher.invoke(
                InvokeRequest(
                    task_id=TaskId("core.daemon.status"),
                    raw_input={},
                    workspace_root=yscb_hp,
                    caller_cwd=host_hp,
                    caller_surface=CallerSurface.CLI,
                )
            )
            check(
                core_out.ok and isinstance(core_out.value, Mapping) and isinstance(core_out.value.get("data"), Mapping),
                f"core.daemon.status #{attempt} failed: {core_out}",
            )
            core_data = core_out.value.get("data", {}) if isinstance(core_out.value, Mapping) else {}
            core_inner = core_data.get("status", {}).get("status", {}) if isinstance(core_data.get("status"), Mapping) else {}
            bg_errs = core_inner.get("recent_background_errors") if isinstance(core_inner, Mapping) else None
            bg_blob = json.dumps(bg_errs, ensure_ascii=False)
            check(
                core_data.get("online") is True
                and isinstance(core_inner, Mapping)
                and "profiler_summary" in core_inner
                and isinstance(bg_errs, (list, tuple))
                and len(bg_errs) >= 1
                and "bg sync failed" in bg_blob
                and "[REDACTED]" in bg_blob
                and "tok_super_secret_999" not in bg_blob,
                f"Expected same-ws core caller #{attempt} to see redacted recent_background_errors & profiler_summary: {core_inner}",
            )

        # 2. Same-workspace non-core business module caller must have recent_background_errors=[] and profiler_summary hidden
        biz_out = cli_k.dispatcher.invoke(
            InvokeRequest(task_id=TaskId("bizprobe.query_status"), raw_input={}, workspace_root=yscb_hp, caller_cwd=host_hp)
        )
        biz_data = biz_out.value if (biz_out.ok and isinstance(biz_out.value, Mapping)) else {}
        biz_inner = biz_data.get("status", {}).get("status", {}) if isinstance(biz_data.get("status"), Mapping) else {}
        check(
            biz_out.ok
            and biz_data.get("online") is True
            and isinstance(biz_inner, Mapping)
            and biz_inner.get("recent_background_errors") == []
            and "profiler_summary" not in biz_inner
            and "pid" not in biz_inner,
            f"Expected non-core module call to mask recent_background_errors=[] and hide profiler_summary: out={biz_out} inner={biz_inner}",
        )

        # 3. Cross-workspace business module & cross-workspace core calls must both mask recent_background_errors=[] and profiler_summary
        peer_out = peer_k.dispatcher.invoke(
            InvokeRequest(task_id=TaskId("peerprobe.query_status"), raw_input={}, workspace_root=peer_yscb_hp, caller_cwd=peer_host_hp)
        )
        peer_data = peer_out.value if (peer_out.ok and isinstance(peer_out.value, Mapping)) else {}
        peer_inner = peer_data.get("status", {}).get("status", {}) if isinstance(peer_data.get("status"), Mapping) else {}
        check(
            peer_out.ok
            and peer_data.get("online") is True
            and isinstance(peer_inner, Mapping)
            and peer_inner.get("recent_background_errors") == []
            and "profiler_summary" not in peer_inner
            and "pid" not in peer_inner,
            f"Expected cross-workspace module call to mask recent_background_errors=[] and hide profiler_summary: out={peer_out} inner={peer_inner}",
        )

        xcore_out = cli_k.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.daemon.status"),
                raw_input={},
                workspace_root=yscb_hp,
                caller_cwd=host_hp,
                propagation=CallPropagationContext(
                    call_stack=((peer_yscb_hp, TaskId("core.list")),),
                    is_nested_call=True,
                ),
            )
        )
        xcore_data = xcore_out.value.get("data", {}) if (xcore_out.ok and isinstance(xcore_out.value, Mapping)) else {}
        xcore_inner = xcore_data.get("status", {}).get("status", {}) if isinstance(xcore_data.get("status"), Mapping) else {}
        check(
            xcore_out.ok
            and xcore_data.get("online") is True
            and isinstance(xcore_inner, Mapping)
            and xcore_inner.get("recent_background_errors") == []
            and "profiler_summary" not in xcore_inner,
            f"Expected cross-workspace core call to mask recent_background_errors=[] and hide profiler_summary: {xcore_inner}",
        )
    finally:
        peer_k.close()
        cli_k.close()
        daemon.request_shutdown(force=True)
        th_daemon.join(timeout=5.0)
        daemon_k.close()



def _setup_same_ws_boundary_workspace(suite_dir: Path) -> tuple[HostPath, HostPath, HostPath, HostPath]:
    """Create main and peer workspaces with target module config, secret_field, URI alias, and spaces."""
    ws_main = suite_dir / "same_ws_boundaries_main"
    ws_peer = suite_dir / "same_ws_boundaries_peer"
    main_host_hp, main_root_hp = _init_minimal_workspace(ws_main)
    peer_host_hp, peer_root_hp = _init_minimal_workspace(ws_peer)

    (main_host_hp.path / "yscb.py").write_text("# stub launcher\n", encoding="utf-8")
    (main_host_hp.path / "yscb.config.local.json").write_text(json.dumps({"yscb_root": ".yscb"}), encoding="utf-8")
    (main_root_hp.path / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "./"}),
        encoding="utf-8",
    )

    tgt_dir = main_root_hp.path / ".modules" / "targetmod"
    (tgt_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (tgt_dir / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "targetmod", "version": "1.0.0.0", "description": "Target module"}),
        encoding="utf-8",
    )
    (tgt_dir / "module_entry.py").write_text(
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import Module, TaskContext, secret_field, task\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class TargetCfg:\n"
        "    public_opt: str = 'default-pub'\n"
        "    api_key: str = secret_field(default='default-sec')\n\n"
        "class TargetMod(Module):\n"
        "    id = 'targetmod'\n"
        "    config = TargetCfg\n"
        "    @task(cli='ping', name='ping', summary='Ping target module')\n"
        "    def ping(self, ctx: TaskContext) -> str:\n"
        "        _ = (self, ctx)\n"
        "        return 'pong'\n",
        encoding="utf-8",
    )
    (tgt_dir / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "standard": {
                        "target_uri": "storage.local://targetmod/std",
                        "description": "Shared target standards",
                    }
                },
                "spaces": {
                    "sub_local": {"entries": ["storage.local://targetmod/std"], "include": ["**"]},
                    "root_local": {"entries": ["storage.local://targetmod"], "include": ["**"]},
                },
            }
        ),
        encoding="utf-8",
    )

    (main_root_hp.path / "config" / "targetmod").mkdir(parents=True, exist_ok=True)
    (main_root_hp.path / "config" / "targetmod" / "config.project.json").write_text(
        json.dumps({"public_opt": "hello-pub", "api_key": "raw-secret-val-999"}),
        encoding="utf-8",
    )
    (main_root_hp.path / "config.local" / "targetmod").mkdir(parents=True, exist_ok=True)
    (main_root_hp.path / "config.local" / "targetmod" / "config.local.json").write_text(
        json.dumps({"local_secret": "local-secret-888"}),
        encoding="utf-8",
    )
    (main_root_hp.path / "storage.local" / "targetmod" / "std").mkdir(parents=True, exist_ok=True)
    (main_root_hp.path / "storage.local" / "targetmod" / "item.txt").write_text("root-item\n", encoding="utf-8")
    (main_root_hp.path / "storage.local" / "targetmod" / "std" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (main_root_hp.path / ".yscbignore").write_text("# internal ignore\n", encoding="utf-8")
    (main_host_hp.path / "yscb.config.local.json").write_text("{}", encoding="utf-8")

    hcfg_p = main_host_hp.path / "yscb.config.json"
    hcfg = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg.setdefault("installed_modules", {})["targetmod"] = {
        "version": "1.0.0.0",
        "provider": "local",
        "installed_at": "2026-12-20T00:00:00Z",
    }
    hcfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")
    return (main_host_hp, main_root_hp, peer_host_hp, peer_root_hp)



def _run_same_ws_reader_checks(ctx: TaskContext) -> dict[str, object]:
    """Execute same-workspace non-core boundary checks for config, URI, space, and core.tasks.list."""
    cfg_get_pub = ctx.call("core.config.get", {"module": "targetmod", "key": "public_opt"})
    cfg_get_sec = ctx.call("core.config.get", {"module": "targetmod", "key": "api_key"})
    cfg_list_mod = ctx.call("core.config.list", {"module": "targetmod"})
    cfg_list_all = ctx.call("core.config.list", {})
    cfg_inspect = ctx.call("core.config.inspect", {"module": "targetmod"})
    cfg_set_deny = ctx.call("core.config.set", {"module": "targetmod", "key": "public_opt", "value": '"evil"', "local": False})
    cfg_unset_deny = ctx.call("core.config.unset", {"module": "targetmod", "key": "public_opt", "local": False})

    uri_list = ctx.call("core.uri.list", {})
    uri_check = ctx.call("core.uri.check", {})
    uri_res_sl = ctx.call("core.uri.resolve", {"uri": "storage.local://targetmod/item.txt"})
    uri_res_std = ctx.call("core.uri.resolve", {"uri": "standard://guide.md"})
    uri_res_host = ctx.call("core.uri.resolve", {"uri": "yscb.host://yscb.py"})
    uri_res_mod = ctx.call("core.uri.resolve", {"uri": "module://targetmod/manifest.json"})
    uri_res_bld = ctx.call("core.uri.resolve", {"uri": "module.build://"})
    uri_to_sl = ctx.call("core.uri.to_uri", {"path": "storage.local://targetmod/item.txt"})
    uri_to_host = ctx.call("core.uri.to_uri", {"path": "yscb.host://yscb.py"})
    uri_to_mod = ctx.call("core.uri.to_uri", {"path": "module://targetmod/manifest.json"})
    uri_to_bld = ctx.call("core.uri.to_uri", {"path": "module.build://"})

    denied_uris = (
        "config.local://targetmod/config.local.json",
        "yscb.host://yscb.config.local.json",
        "yscb://.temp/x",
        "yscb.venv://env1",
        "project://.yscb/.yscbignore",
    )
    denied_resolve_codes = [
        r.error.code.value if (not r.ok and r.error is not None) else "ok"
        for r in (ctx.call("core.uri.resolve", {"uri": u}) for u in denied_uris)
    ]
    denied_to_uri_codes = [
        r.error.code.value if (not r.ok and r.error is not None) else "ok"
        for r in (ctx.call("core.uri.to_uri", {"path": u}) for u in denied_uris)
    ]

    sp_list = ctx.call("core.space.list", {})
    sp_files_sub = ctx.call("core.space.files", {"space_id": "targetmod/sub_local"})
    sp_files_root = ctx.call("core.space.files", {"space_id": "targetmod/root_local"})
    sp_st_sub = ctx.call("core.space.status", {"space_id": "targetmod/sub_local"})
    sp_st_root = ctx.call("core.space.status", {"space_id": "targetmod/root_local"})
    sp_diff_sub = ctx.call("core.space.diff", {"space_id": "targetmod/sub_local", "consumer": "reader:idx"})
    sp_diff_root = ctx.call("core.space.diff", {"space_id": "targetmod/root_local", "consumer": "reader:idx"})

    t_all = ctx.call("core.tasks.list", {})
    t_filtered = ctx.call("core.tasks.list", DataclassCodec.encode_object(TasksListInput(module_id="reader")))
    t_bad = ctx.call("core.tasks.list", {"module_id": "INVALID MODULE!"})
    t_empty = ctx.call("core.tasks.list", {"module_id": ""})

    return {
        "cfg_get_pub": cfg_get_pub.value.get("data", {}).get("value") if (cfg_get_pub.ok and isinstance(cfg_get_pub.value, Mapping)) else None,
        "cfg_get_sec": cfg_get_sec.value.get("data", {}).get("value") if (cfg_get_sec.ok and isinstance(cfg_get_sec.value, Mapping)) else None,
        "cfg_list_mod_ok": cfg_list_mod.ok and "raw-secret-val-999" not in json.dumps(cfg_list_mod.value) and "local-secret-888" not in json.dumps(cfg_list_mod.value),
        "cfg_list_all_ok": cfg_list_all.ok and "raw-secret-val-999" not in json.dumps(cfg_list_all.value) and "local-secret-888" not in json.dumps(cfg_list_all.value),
        "cfg_inspect_eff": cfg_inspect.value.get("data", {}).get("effective") if (cfg_inspect.ok and isinstance(cfg_inspect.value, Mapping)) else None,
        "cfg_inspect_keys": sorted(cfg_inspect.value.get("data", {}).keys()) if (cfg_inspect.ok and isinstance(cfg_inspect.value, Mapping) and isinstance(cfg_inspect.value.get("data"), Mapping)) else [],
        "cfg_set_code": cfg_set_deny.error.code.value if (not cfg_set_deny.ok and cfg_set_deny.error is not None) else "ok",
        "cfg_unset_code": cfg_unset_deny.error.code.value if (not cfg_unset_deny.ok and cfg_unset_deny.error is not None) else "ok",
        "uri_list_schemes": sorted(item["scheme"] for item in uri_list.value["data"]["schemes"]) if (uri_list.ok and isinstance(uri_list.value, Mapping)) else [],
        "uri_check_schemes": sorted(item["scheme"] for item in uri_check.value["data"]["entries"]) if (uri_check.ok and isinstance(uri_check.value, Mapping)) else [],
        "uri_allow_ok": all(r.ok for r in (uri_res_sl, uri_res_std, uri_res_host, uri_res_mod, uri_res_bld, uri_to_sl, uri_to_host, uri_to_mod, uri_to_bld)),
        "uri_denied_resolve": denied_resolve_codes,
        "uri_denied_to_uri": denied_to_uri_codes,
        "sp_list_ids": [str(s["space_id"]) if isinstance(s, Mapping) else str(s) for s in (sp_list.value if sp_list.ok and isinstance(sp_list.value, list) else [])],
        "sp_files_sub_ok": sp_files_sub.ok and isinstance(sp_files_sub.value, list) and len(sp_files_sub.value) == 1,
        "sp_files_root_ok": sp_files_root.ok and isinstance(sp_files_root.value, list) and len(sp_files_root.value) >= 2,
        "sp_st_ok": sp_st_sub.ok and sp_st_root.ok,
        "sp_diff_ok": sp_diff_sub.ok and sp_diff_root.ok,
        "tasks_all": t_all.value if t_all.ok else None,
        "tasks_filtered": t_filtered.value if t_filtered.ok else None,
        "tasks_bad_code": t_bad.error.code.value if (not t_bad.ok and t_bad.error is not None) else "ok",
        "tasks_empty_code": t_empty.error.code.value if (not t_empty.ok and t_empty.error is not None) else "ok",
    }



def _verify_same_ws_boundaries_and_tasks_list(suite_dir: Path) -> None:
    """Verify same-ws redacted config, URI read deny-list, space storage.local visibility, cross-ws guards, and core.tasks.list."""
    log("[SURFACE-CLI] Verifying same-ws config/URI/space boundaries, cross-ws guards, and core.tasks.list...")
    main_host_hp, main_root_hp, peer_host_hp, peer_root_hp = _setup_same_ws_boundary_workspace(suite_dir)

    reader_mod = InMemoryModule("reader")
    reader_mod.add_task("run_checks", _run_same_ws_reader_checks)

    peer_mod = InMemoryModule("peer_reader")

    def _run_peer_checks(ctx: TaskContext) -> dict[str, object]:
        x_cfg_get = ctx.call("core.config.get", {"module": "targetmod", "key": "public_opt"}, target_workspace=main_root_hp, routing_policy=None)
        x_cfg_list = ctx.call("core.config.list", {}, target_workspace=main_root_hp, routing_policy=None)
        x_cfg_insp = ctx.call("core.config.inspect", {"module": "targetmod"}, target_workspace=main_root_hp, routing_policy=None)
        x_cfg_core = ctx.call("core.config.get", {"module": "core", "key": "project_root"}, target_workspace=main_root_hp, routing_policy=None)
        x_uri_list = ctx.call("core.uri.list", {}, target_workspace=main_root_hp, routing_policy=None)
        x_uri_chk = ctx.call("core.uri.check", {}, target_workspace=main_root_hp, routing_policy=None)
        x_uri_res = [
            r.error.code.value if (not r.ok and r.error is not None) else "ok"
            for r in (
                ctx.call("core.uri.resolve", {"uri": u}, target_workspace=main_root_hp, routing_policy=None)
                for u in ("storage.local://targetmod/item.txt", "yscb.host://yscb.py", "module://targetmod/manifest.json")
            )
        ]
        x_uri_to = ctx.call("core.uri.to_uri", {"path": "storage.local://targetmod/item.txt"}, target_workspace=main_root_hp, routing_policy=None)
        x_sp_list = ctx.call("core.space.list", {}, target_workspace=main_root_hp, routing_policy=None)
        x_sp_files = ctx.call("core.space.files", {"space_id": "targetmod/sub_local"}, target_workspace=main_root_hp, routing_policy=None)
        x_sp_st = ctx.call("core.space.status", {"space_id": "targetmod/sub_local"}, target_workspace=main_root_hp, routing_policy=None)
        x_sp_diff = ctx.call("core.space.diff", {"space_id": "targetmod/sub_local", "consumer": "peer_reader:idx"}, target_workspace=main_root_hp, routing_policy=None)
        return {
            "x_cfg_denied": [r.error.code.value if (not r.ok and r.error is not None) else "ok" for r in (x_cfg_get, x_cfg_list, x_cfg_insp)],
            "x_cfg_core_ok": x_cfg_core.ok,
            "x_uri_list_schemes": sorted(item["scheme"] for item in x_uri_list.value["data"]["schemes"]) if (x_uri_list.ok and isinstance(x_uri_list.value, Mapping)) else [],
            "x_uri_chk_schemes": sorted(item["scheme"] for item in x_uri_chk.value["data"]["entries"]) if (x_uri_chk.ok and isinstance(x_uri_chk.value, Mapping)) else [],
            "x_uri_res": x_uri_res,
            "x_uri_to": x_uri_to.error.code.value if (not x_uri_to.ok and x_uri_to.error is not None) else "ok",
            "x_sp_list_ids": [str(s["space_id"]) if isinstance(s, Mapping) else str(s) for s in (x_sp_list.value if x_sp_list.ok and isinstance(x_sp_list.value, list) else [])],
            "x_sp_denied": [r.error.code.value if (not r.ok and r.error is not None) else "ok" for r in (x_sp_files, x_sp_st, x_sp_diff)],
        }

    peer_mod.add_task("run_peer", _run_peer_checks)
    main_k = WorkspaceKernelFactory.create(main_host_hp, main_root_hp, force_cold=True, extra_modules=(reader_mod,))
    peer_k = WorkspaceKernelFactory.create(peer_host_hp, peer_root_hp, force_cold=True, extra_modules=(peer_mod,))
    try:
        main_k.ensure_installed_tasks_indices((ModuleId("targetmod"),))
        main_k.rebuild_tasks_index_cache()
        main_k.space_registry.set_dynamic_space(
            ModuleId("core"),
            "host_secret_probe",
            SpaceSpec(
                space_id=SpaceId.parse("core/host_secret_probe"),
                entries=(SemanticUri.parse("yscb.host://yscb.config.local.json"),),
                include=("**",),
            ),
        )
        for sid in ("targetmod/sub_local", "targetmod/root_local"):
            _ = main_k.dispatcher.invoke(
                InvokeRequest(TaskId("core.space.scan"), {"space_id": sid}, main_root_hp, main_host_hp)
            )

        res = main_k.dispatcher.invoke(InvokeRequest(TaskId("reader.run_checks"), {}, main_root_hp, main_host_hp))
        check(res.ok and isinstance(res.value, Mapping), f"reader.run_checks failed: {res}")
        rv = res.value if isinstance(res.value, Mapping) else {}
        check(
            rv.get("cfg_get_pub") == "hello-pub"
            and rv.get("cfg_get_sec") == "[REDACTED]"
            and rv.get("cfg_list_mod_ok") is True
            and rv.get("cfg_list_all_ok") is True
            and isinstance(rv.get("cfg_inspect_eff"), Mapping)
            and rv["cfg_inspect_eff"].get("public_opt") == "hello-pub"
            and rv["cfg_inspect_eff"].get("api_key") == "[REDACTED]"
            and "local_layer" not in (rv.get("cfg_inspect_keys") or [])
            and "configured_local_secrets" not in (rv.get("cfg_inspect_keys") or [])
            and "project_layer" not in (rv.get("cfg_inspect_keys") or [])
            and rv.get("cfg_set_code") == "access_denied"
            and rv.get("cfg_unset_code") == "access_denied",
            f"Same-ws redacted config read / write-lock checks failed: {rv}",
        )
        # Verify top-level caller receives dual-layer provenance with stripped local secrets
        main_root_hp.path.joinpath("config.local", "targetmod", "config.local.json").write_text(
            json.dumps({"public_opt": "local-pub-override", "api_key": "local-api-secret-777", "local_secret": "local-secret-888"}),
            encoding="utf-8",
        )
        try:
            top_insp = main_k.dispatcher.invoke(
                InvokeRequest(TaskId("core.config.inspect"), {"module": "targetmod"}, main_root_hp, main_host_hp)
            )
            top_data = top_insp.value.get("data") if (top_insp.ok and isinstance(top_insp.value, Mapping)) else None
            check(
                isinstance(top_data, Mapping)
                and top_data.get("project_layer") == {"public_opt": "hello-pub", "api_key": "[REDACTED]"}
                and top_data.get("local_layer") == {"public_opt": "local-pub-override"}
                and top_data.get("configured_local_secrets") == ["api_key", "local_secret"]
                and "local-api-secret-777" not in json.dumps(top_data)
                and "local-secret-888" not in json.dumps(top_data),
                f"Top-level config.inspect dual-layer provenance failed: {top_data}",
            )
        finally:
            main_root_hp.path.joinpath("config.local", "targetmod", "config.local.json").write_text(
                json.dumps({"local_secret": "local-secret-888"}),
                encoding="utf-8",
            )
        u_list_set = set(rv.get("uri_list_schemes", []))
        u_chk_set = set(rv.get("uri_check_schemes", []))
        denied_schemes = {"config.local", "yscb", "yscb.venv", "snapshot", "module.mirror"}
        check(
            {"yscb.host", "module", "storage.local", "standard"} <= u_list_set
            and not (denied_schemes & u_list_set)
            and {"yscb.host", "module", "storage.local", "standard"} <= u_chk_set
            and not (denied_schemes & u_chk_set)
            and rv.get("uri_allow_ok") is True
            and rv.get("uri_denied_resolve") == ["access_denied"] * 5
            and rv.get("uri_denied_to_uri") == ["access_denied"] * 5,
            f"Same-ws URI inspection deny-list checks failed: {rv}",
        )
        sp_ids = set(rv.get("sp_list_ids", []))
        check(
            {"targetmod/sub_local", "targetmod/root_local"} <= sp_ids
            and "core/host_secret_probe" not in sp_ids
            and rv.get("sp_files_sub_ok") is True
            and rv.get("sp_files_root_ok") is True
            and rv.get("sp_st_ok") is True
            and rv.get("sp_diff_ok") is True,
            f"Same-ws space storage.local (incl. 2-seg root) visibility checks failed: {rv}",
        )
        t_all = rv.get("tasks_all")
        t_flt = rv.get("tasks_filtered")
        check(
            isinstance(t_all, Mapping)
            and t_all.get("module_id") is None
            and isinstance(t_all.get("tasks"), list)
            and t_all.get("count") == len(t_all["tasks"]),
            f"core.tasks.list payload structure invalid: {t_all}",
        )
        all_items = t_all["tasks"] if isinstance(t_all, Mapping) and isinstance(t_all.get("tasks"), list) else []
        all_tids = [item["task_id"] for item in all_items if isinstance(item, Mapping)]
        check(all_tids == sorted(all_tids), f"core.tasks.list must be sorted by task_id: {all_tids}")
        by_tid = {item["task_id"]: item for item in all_items if isinstance(item, Mapping)}
        check(
            "core.list" in by_tid
            and by_tid["core.list"].get("cli_path") == ["list"]
            and by_tid["core.list"].get("exposure") == "cli_and_sdk"
            and by_tid["core.list"].get("security") == "safe"
            and bool(by_tid["core.list"].get("summary"))
            and "core.tasks.list" in by_tid
            and by_tid["core.tasks.list"].get("cli_path") == []
            and by_tid["core.tasks.list"].get("exposure") == "sdk_only"
            and by_tid["core.tasks.list"].get("security") == "safe"
            and by_tid["core.tasks.list"].get("summary") == ""
            and "core.watcher" in by_tid
            and by_tid["core.watcher"].get("exposure") == "internal_trigger"
            and "targetmod.ping" in by_tid
            and "reader.run_checks" in by_tid,
            f"core.tasks.list missing expected tasks or fields: {by_tid.keys()}",
        )
        check(
            isinstance(t_flt, Mapping)
            and t_flt.get("module_id") == "reader"
            and isinstance(t_flt.get("tasks"), list)
            and t_flt.get("count") == len(t_flt["tasks"])
            and t_flt["count"] >= 1
            and all(item.get("module_id") == "reader" for item in t_flt["tasks"] if isinstance(item, Mapping))
            and rv.get("tasks_bad_code") == "codec_validation_failed"
            and rv.get("tasks_empty_code") == "codec_validation_failed",
            f"core.tasks.list filtering or validation failed: flt={t_flt} bad={rv.get('tasks_bad_code')} empty={rv.get('tasks_empty_code')}",
        )

        peer_res = peer_k.dispatcher.invoke(InvokeRequest(TaskId("peer_reader.run_peer"), {}, peer_root_hp, peer_host_hp))
        check(peer_res.ok and isinstance(peer_res.value, Mapping), f"peer_reader.run_peer failed: {peer_res}")
        pv = peer_res.value if isinstance(peer_res.value, Mapping) else {}
        x_hidden = {"storage.local", "cache", "yscb.host", "module", "config.local", "yscb"}
        check(
            pv.get("x_cfg_denied") == ["access_denied"] * 3
            and pv.get("x_cfg_core_ok") is True
            and not (x_hidden & set(pv.get("x_uri_list_schemes", [])))
            and not (x_hidden & set(pv.get("x_uri_chk_schemes", [])))
            and pv.get("x_uri_res") == ["access_denied"] * 3
            and pv.get("x_uri_to") == "access_denied"
            and not ({"targetmod/sub_local", "targetmod/root_local"} & set(pv.get("x_sp_list_ids", [])))
            and pv.get("x_sp_denied") == ["access_denied"] * 3,
            f"Cross-workspace guards failed: {pv}",
        )
    finally:
        peer_k.close()
        main_k.close()

    coloc_dir = suite_dir / "same_ws_coloc_ws"
    coloc_dir.mkdir(parents=True, exist_ok=True)
    coloc_hp = HostPath(coloc_dir)
    (coloc_dir / "yscb.py").write_text("# coloc launcher\n", encoding="utf-8")
    (coloc_dir / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".", "installed_modules": {}}),
        encoding="utf-8",
    )
    (coloc_dir / "config" / "core").mkdir(parents=True, exist_ok=True)
    (coloc_dir / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "."}),
        encoding="utf-8",
    )
    (coloc_dir / "yscb.config.local.json").write_text("{}", encoding="utf-8")
    coloc_mod = InMemoryModule("coloc_reader")

    def _run_coloc_checks(ctx: TaskContext) -> dict[str, object]:
        r_proj = ctx.call("core.uri.resolve", {"uri": "project://"})
        r_host = ctx.call("core.uri.resolve", {"uri": "yscb.host://"})
        r_sec = ctx.call("core.uri.resolve", {"uri": "yscb.host://yscb.config.local.json"})
        return {
            "proj_ok": r_proj.ok,
            "host_ok": r_host.ok,
            "sec_code": r_sec.error.code.value if (not r_sec.ok and r_sec.error is not None) else "ok",
        }

    coloc_mod.add_task("check_coloc", _run_coloc_checks)
    coloc_k = WorkspaceKernelFactory.create(coloc_hp, coloc_hp, force_cold=True, extra_modules=(coloc_mod,))
    try:
        c_res = coloc_k.dispatcher.invoke(InvokeRequest(TaskId("coloc_reader.check_coloc"), {}, coloc_hp, coloc_hp))
        check(
            c_res.ok
            and isinstance(c_res.value, Mapping)
            and c_res.value.get("proj_ok") is True
            and c_res.value.get("host_ok") is True
            and c_res.value.get("sec_code") == "access_denied",
            f"Colocated workspace root URI resolution checks failed: {c_res}",
        )
    finally:
        coloc_k.close()

    for cli_argv in (["tasks", "list", "--json", "--cold"], ["core", "tasks", "list", "--json", "--cold"]):
        out_buf = _MockTtyOutput(is_tty=False)
        err_buf = _MockTtyOutput(is_tty=False)
        rc = cli_main(cli_argv, host_dir=main_host_hp, yscb_root=main_root_hp, stdout_stream=out_buf, stderr_stream=err_buf)
        check(rc != 0, f"core.tasks.list must not be exposed on CLI ({cli_argv}): rc={rc} out={out_buf.getvalue()!r}")



class TestSurfaceCliE2ELifecycle(_OrphanAwareE2EFixture):
    """Synthesized schemas, quiesce reload, SDK index compilation, and daemon bg errors."""

    @e2e_test
    @test_timeout(240_000)
    def test_synthesized_schemas_migrate_env_rollback_and_cli_edges(self) -> None:
        _verify_synthesized_schemas_migrate_env_rollback_and_cli_edges(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_corrupt_host_config_restore_no_removing_event(self) -> None:
        _verify_corrupt_host_config_restore_no_removing_event(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_expired_quiesce_followup_control_reload(self) -> None:
        _verify_expired_quiesce_followup_control_reload(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_sdk_cross_module_tasks_index_compilation(self) -> None:
        _verify_sdk_cross_module_tasks_index_compilation(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_daemon_status_recent_bg_errors_visibility_and_masking(self) -> None:
        _verify_daemon_status_recent_bg_errors_visibility_and_masking(self.temp_dir)
