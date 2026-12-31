"""Surface CLI & yscb.py launcher E2E suite (bootstrapper security, doctor, & regressions - part B)."""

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


class _BootstrapRedirectHandler(BaseHTTPRequestHandler):
    path: str = ""

    def do_GET(self) -> None:
        if self.path.startswith("/loop"):
            step_s = self.path.split("step=", 1)[1] if "step=" in self.path else "0"
            nxt = int(step_s) + 1
            self.send_response(302)
            self.send_header("Location", f"/loop/core/index.json?step={nxt}")
            self.end_headers()
            return
        self.send_response(302)
        self.send_header("Location", "ftp://127.0.0.1/core/index.json")
        self.end_headers()

    def log_message(self, fmt_str: str, *args: object) -> None:
        _ = (self, fmt_str, args)



def _verify_yscb_bootstrapper_security_and_mirror_fallback(tmp_root: Path) -> None:
    sec_root = tmp_root / "yscb_sec"
    sec_root.mkdir(parents=True, exist_ok=True)

    trav_prov = sec_root / "trav_provider"
    (trav_prov / "core").mkdir(parents=True, exist_ok=True)
    (trav_prov / "core" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0.0"],
                "releases": {
                    "2.0.0.0": {
                        "version": "2.0.0.0",
                        "status": "active",
                        "yanked": False,
                        "filename": "../evil.zip",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    trav_host = sec_root / "trav_host"
    trav_host.mkdir(parents=True, exist_ok=True)
    cp_trav = _run_yscb_subproc(trav_host, ["init", f"--provider={trav_prov}", "--ignore-sha256"])
    check(cp_trav.returncode != 0, "yscb init must reject '../evil.zip' archive traversal in core/index.json")

    bomb_prov = sec_root / "bomb_provider"
    (bomb_prov / "core").mkdir(parents=True, exist_ok=True)
    bomb_zip = bomb_prov / "core" / "2.0.0.0.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("manifest.json", json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}))
        zf.writestr("zeroes.bin", b"\x00" * (2 * 1024 * 1024))
    bomb_sha = hashlib.sha256(bomb_zip.read_bytes()).hexdigest()
    (bomb_prov / "core" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0.0"],
                "releases": {
                    "2.0.0.0": {
                        "version": "2.0.0.0",
                        "status": "active",
                        "yanked": False,
                        "sha256": bomb_sha,
                        "filename": "2.0.0.0.zip",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    bomb_host = sec_root / "bomb_host"
    bomb_host.mkdir(parents=True, exist_ok=True)
    cp_bomb = _run_yscb_subproc(bomb_host, ["init", f"--provider={bomb_prov}"])
    check(cp_bomb.returncode != 0 and "ratio" in cp_bomb.stderr.lower(), f"Expected 200:1 Zip bomb rejection, got {cp_bomb.stderr}")

    good_prov = sec_root / "good_provider"
    _ = _package_core_release_zip(good_prov, "2.0.0.0", status="active")
    fb_host = sec_root / "fb_host"
    fb_host.mkdir(parents=True, exist_ok=True)
    cp_init_json = _run_yscb_subproc(fb_host, ["init", "--provider=../good_provider", "--json"])
    check(cp_init_json.returncode == 0, f"yscb init --json with ../good_provider failed: {cp_init_json.stdout} {cp_init_json.stderr}")
    init_json_doc = json.loads(cp_init_json.stdout)
    check(
        init_json_doc.get("ok") is True
        and isinstance(init_json_doc.get("value"), dict)
        and init_json_doc["value"].get("core_version") == "2.0.0.0",
        f"Expected structured JSON output from yscb init --json: {init_json_doc}",
    )
    check(
        (fb_host / ".yscb" / ".mirror" / "core" / "2.0.0.0.zip.sha256").is_file(),
        "Mirror must persist verified 2.0.0.0.zip.sha256 sidecar",
    )

    uninit_host = sec_root / "uninit_json_host"
    uninit_host.mkdir(parents=True, exist_ok=True)
    cp_uninit_json = _run_yscb_subproc(uninit_host, ["status", "--json"])
    check(cp_uninit_json.returncode == 1, f"Expected exit 1 on uninitialized status --json: {cp_uninit_json.stdout}")
    uninit_doc = json.loads(cp_uninit_json.stdout)
    check(uninit_doc.get("ok") is False and isinstance(uninit_doc.get("error"), dict), f"Expected JSON error envelope: {uninit_doc}")

    shutil.rmtree(good_prov)
    shutil.rmtree(fb_host / ".yscb" / ".modules" / "core")
    cp_fb = _run_yscb_subproc(fb_host, ["status", "--json", "--cold"])
    check(
        cp_fb.returncode == 0 and (fb_host / ".yscb" / ".modules" / "core" / "manifest.json").is_file(),
        f"Expected automatic fallback to verified local .mirror/core/ when primary provider is missing: {cp_fb.stderr}",
    )

    srv = HTTPServer(("127.0.0.1", 0), _BootstrapRedirectHandler)
    srv_port = srv.server_address[1]
    srv_thr = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_started = False
    try:
        srv_thr.start()
        srv_started = True
        redir_host = sec_root / "redir_host"
        redir_host.mkdir(parents=True, exist_ok=True)
        cp_loop_lim = _run_yscb_subproc(
            redir_host,
            ["init", f"--provider=http://127.0.0.1:{srv_port}/loop", "--json"],
        )
        check(cp_loop_lim.returncode != 0, "Redirect loop exceeding 5 hops must be rejected")
        loop_err_msg = str(json.loads(cp_loop_lim.stdout)["error"]["message"]).lower()
        check("redirects" in loop_err_msg, f"Expected max redirects rejection message, got {loop_err_msg}")

        cp_bad_scheme = _run_yscb_subproc(
            redir_host,
            ["init", f"--provider=http://127.0.0.1:{srv_port}/bad_scheme", "--json"],
        )
        check(cp_bad_scheme.returncode != 0, "Redirect to non-HTTP(S) scheme must be rejected")
    finally:
        if srv_started:
            srv.shutdown()
        srv.server_close()
        if srv_started:
            srv_thr.join(timeout=5.0)
            check(not srv_thr.is_alive(), "Redirect test HTTPServer thread failed to terminate")

    # Empty/missing launcher flags & '--approve --json' non-swallowing JSON purity
    for bad_launcher_argv in (
        ["--host-dir=", "status", "--json"],
        ["--host-dir", "--json"],
        ["init", "--provider=", "--json"],
        ["init", "--provider", "--json"],
        ["init", "--yscb-root=", "--json"],
        ["self-update", "--url=", "--json"],
        ["self-update", "--sha256=", "--json"],
    ):
        cp_bad_fl = _run_yscb_subproc(fb_host, bad_launcher_argv)
        check(cp_bad_fl.returncode == 2, f"Expected exit code 2 for {bad_launcher_argv}, got {cp_bad_fl.returncode}: {cp_bad_fl.stdout}")
        fl_doc = json.loads(cp_bad_fl.stdout)
        check(fl_doc.get("ok") is False and fl_doc["error"]["code"] == "codec_validation_failed", f"Expected codec_validation_failed JSON for {bad_launcher_argv}: {fl_doc}")

    cp_app_swallow = _run_yscb_subproc(fb_host, ["install", "demo", "--approve", "--json"])
    check(cp_app_swallow.returncode == 2, f"Expected exit code 2 on '--approve --json', got {cp_app_swallow.returncode}")
    app_sw_doc = json.loads(cp_app_swallow.stdout)
    check(app_sw_doc.get("ok") is False and app_sw_doc["error"]["code"] == ErrorCode.CODEC_VALIDATION_FAILED.value)

    # Zero-import int64 overflow & NaN/Inf scalar pre-validation + ApprovalTokenStore 0o600 / expiry / cross-task replay
    tok_dir = sec_root / "tok_store_check"
    tok_dir.mkdir(parents=True, exist_ok=True)
    tok_store = ApprovalTokenStore(HostPath(tok_dir))
    issued_rec = tok_store.issue_token(TaskId("core.install"), {"specs": ["demo"]}, summary="Install demo", now_epoch=1000.0)
    if os.name != "nt":
        tok_mode = stat.S_IMODE((tok_dir / "core" / "pending_approvals.json").stat().st_mode)
        check(tok_mode == 0o600, f"Expected pending_approvals.json mode 0o600, got {oct(tok_mode)}")
    try:
        _ = tok_store.consume_token(issued_rec.token, TaskId("core.remove"), {"specs": ["demo"]}, now_epoch=1005.0)
    except YscbError as exc_rep:
        check(exc_rep.detail.code == ErrorCode.SECURITY_GATED)
    else:
        raise AssertionError("Cross-task token replay must be rejected")
    issued_exp = tok_store.issue_token(TaskId("core.install"), {"specs": ["demo"]}, summary="Install demo", now_epoch=1000.0)
    try:
        _ = tok_store.consume_token(issued_exp.token, TaskId("core.install"), {"specs": ["demo"]}, now_epoch=1305.0)
    except YscbError as exc_exp:
        check(exc_exp.detail.code == ErrorCode.SECURITY_GATED and "expired" in exc_exp.detail.message.lower())
    else:
        raise AssertionError("Expired approval token (>300s) must be rejected")

    cp_unk_opt = _run_yscb_subproc(fb_host, ["env", "gc", "--grace-sec", "10", "--json", "--cold"])
    check(cp_unk_opt.returncode == 2 and json.loads(cp_unk_opt.stdout)["error"]["code"] == ErrorCode.CODEC_VALIDATION_FAILED.value)

    # Anti-downgrade guard when local .mirror lags behind pinned yscb.config.json (not marked pruned) & .build pin guard
    lag_host = sec_root / "lag_mirror_host"
    shutil.copytree(fb_host, lag_host)
    lag_cfg_path = lag_host / "yscb.config.json"
    lag_cfg = json.loads(lag_cfg_path.read_text(encoding="utf-8"))
    lag_cfg["installed_modules"]["core"]["version"] = "2.0.0.5"
    lag_cfg_path.write_text(json.dumps(lag_cfg, indent=2), encoding="utf-8")
    shutil.rmtree(lag_host / ".yscb" / ".modules" / "core")
    cp_lag = _run_yscb_subproc(lag_host, ["status", "--json", "--cold"], extra_env={"YSCB_OFFLINE": "1"})
    check(cp_lag.returncode != 0, "Lagging local mirror (2.0.0.0 < 2.0.0.5 non-pruned) must NOT silently downgrade core")
    check(
        json.loads(lag_cfg_path.read_text(encoding="utf-8"))["installed_modules"]["core"]["version"] == "2.0.0.5",
        "Failed restore must not overwrite yscb.config.json with older mirror version",
    )

    lag_cfg["installed_modules"]["core"]["version"] = "2.0.0.0.build"
    lag_cfg_path.write_text(json.dumps(lag_cfg, indent=2), encoding="utf-8")
    cp_bld_pin = _run_yscb_subproc(lag_host, ["status", "--json", "--cold"], extra_env={"YSCB_OFFLINE": "1"})
    check(cp_bld_pin.returncode != 0, ".build pinned core version must refuse release fallback")

    # Zip slip ('../escape.py') & symlink entry rejection in yscb.py bootstrapper
    zipslip_prov = sec_root / "zipslip_prov"
    (zipslip_prov / "core").mkdir(parents=True, exist_ok=True)
    zs_zip = zipslip_prov / "core" / "2.0.0.0.zip"
    with zipfile.ZipFile(zs_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}))
        zf.writestr("../escape.py", "evil = 1\n")
    zs_sha = hashlib.sha256(zs_zip.read_bytes()).hexdigest()
    (zipslip_prov / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"version": "2.0.0.0", "status": "active", "yanked": False, "sha256": zs_sha, "filename": "2.0.0.0.zip"}}}),
        encoding="utf-8",
    )
    zs_host = sec_root / "zs_host"
    zs_host.mkdir(parents=True, exist_ok=True)
    cp_zs = _run_yscb_subproc(zs_host, ["init", f"--provider={zipslip_prov}", "--json"])
    check(cp_zs.returncode != 0 and not (sec_root / "escape.py").exists(), "Zip slip in yscb.py init must be rejected")

    zsym_prov = sec_root / "zsym_prov"
    (zsym_prov / "core").mkdir(parents=True, exist_ok=True)
    zsym_zip = zsym_prov / "core" / "2.0.0.0.zip"
    with zipfile.ZipFile(zsym_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}))
        sym_zi = zipfile.ZipInfo("evil_link.py")
        sym_zi.create_system = 3
        sym_zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(sym_zi, "/etc/passwd")
    zsym_sha = hashlib.sha256(zsym_zip.read_bytes()).hexdigest()
    (zsym_prov / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"version": "2.0.0.0", "status": "active", "yanked": False, "sha256": zsym_sha, "filename": "2.0.0.0.zip"}}}),
        encoding="utf-8",
    )
    zsym_host = sec_root / "zsym_host"
    zsym_host.mkdir(parents=True, exist_ok=True)
    cp_zsym = _run_yscb_subproc(zsym_host, ["init", f"--provider={zsym_prov}", "--json"])
    check(cp_zsym.returncode != 0, "Symlink entry in core Zip must be rejected by yscb.py")

    # Concurrent yscb.py deterministic core auto-restore storm (4 parallel processes on missing .modules/core)
    conc_prov = sec_root / "conc_provider"
    _ = _package_core_release_zip(conc_prov, "2.0.0.0", status="active")
    conc_host = sec_root / "conc_host"
    conc_host.mkdir(parents=True, exist_ok=True)
    check(_run_yscb_subproc(conc_host, ["init", f"--provider={conc_prov}", "--json"]).returncode == 0)
    shutil.rmtree(conc_host / ".yscb" / ".modules" / "core")
    win_flags_e2e = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    conc_env = _build_sanitized_subproc_env(caller_mode="agent", extra_env={"YSCB_TEST_SANDBOX": "1"})
    conc_procs = [
        subprocess.Popen(
            [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={conc_host}", "status", "--json", "--cold"],
            cwd=str(conc_host),
            env=conc_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=win_flags_e2e,
        )
        for _ in range(4)
    ]
    conc_outs: list[tuple[int, str, str]] = []
    try:
        for p_conc in conc_procs:
            out_s, err_s = p_conc.communicate(timeout=30.0)
            conc_outs.append((p_conc.returncode, out_s, err_s))
    finally:
        for p_conc in conc_procs:
            _terminate_and_close_subproc(p_conc)
    for rc_c, out_c, err_c in conc_outs:
        check(rc_c == 0 and json.loads(out_c).get("ok") is True, f"Concurrent core auto-restore failed (rc={rc_c}): {out_c} {err_c}")

    # Foreground 'daemon start --console --json' ready emission + 'daemon stop' clean exit 0,
    # relative './releases' provider across init/install/list --remote, dynamic Module.aliases synthesis,
    # SemVer4 '2.0.0' == '2.0.0.0' parity, and negative numeric positional CLI args
    rel_ws = sec_root / "rel_prov_ws"
    rel_releases = rel_ws / "releases"
    _ = _package_core_release_zip(rel_releases, "2.0.0.0", status="active")
    _package_demo_module_zip(rel_releases, "1.0.0.0")

    # Package a module WITHOUT pre-bundled tasks.index.json and with negative-int positional Arg + aliases
    calc_mod_dir = rel_releases / "calcmod"
    calc_mod_dir.mkdir(parents=True, exist_ok=True)
    calc_zip = calc_mod_dir / "1.0.0.0.zip"
    calc_entry = (
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "from core.surface.sdk import Arg, Module, TaskContext, task\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class AddIn:\n"
        "    delta: Annotated[int, Arg(summary='Signed integer delta')]\n"
        "    scale: Annotated[float, Arg(summary='Signed float scale')] = 1.0\n\n"
        "class CalcModule(Module):\n"
        "    id = 'calcmod'\n"
        "    aliases = ('cm',)\n"
        "    description = 'Signed arithmetic module'\n\n"
        "    @task(cli='shift', name='shift', summary='Compute shifted value')\n"
        "    def shift(self, req: AddIn, ctx: TaskContext) -> float:\n"
        "        _ = (self, ctx)\n"
        "        return float(req.delta) * req.scale\n\n"
        "def create_module():\n"
        "    return CalcModule().to_yscb_module()\n"
    )
    with zipfile.ZipFile(calc_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({"id": "calcmod", "version": "1.0.0.0", "description": "Calc manifest"}))
        zf.writestr("module_entry.py", calc_entry)
    calc_sha = hashlib.sha256(calc_zip.read_bytes()).hexdigest()
    (calc_mod_dir / "index.json").write_text(
        json.dumps(
            {
                "module_id": "calcmod",
                "versions": ["1.0.0.0"],
                "releases": {"1.0.0.0": {"version": "1.0.0.0", "status": "active", "yanked": False, "sha256": calc_sha, "filename": "1.0.0.0.zip"}},
            }
        ),
        encoding="utf-8",
    )

    cp_rel_init = _run_yscb_subproc(rel_ws, ["init", "--provider=./releases", "--json"])
    check(cp_rel_init.returncode == 0, f"init --provider=./releases failed: {cp_rel_init.stdout} {cp_rel_init.stderr}")
    _ = _run_gated_cli_two_step(rel_ws, ["install", "calcmod", "--cold"])
    cp_list_rem = _run_yscb_subproc(rel_ws, ["list", "--remote", "--json", "--cold"])
    check(cp_list_rem.returncode == 0, f"list --remote with ./releases failed: {cp_list_rem.stdout} {cp_list_rem.stderr}")
    rem_mods = {m["module_id"]: m for m in json.loads(cp_list_rem.stdout)["value"]["data"]["modules"]}
    check("1.0.0.0" in rem_mods["calcmod"].get("remote_versions", []), f"Expected remote_versions from ./releases: {rem_mods}")

    # Verify synthesized tasks.index.json preserved Module.aliases ('cm') AND supports negative positional numbers (-5, -2.5)
    cp_neg_alias = _run_yscb_subproc(rel_ws, ["cm", "shift", "-5", "-2.5", "--json", "--cold"])
    check(cp_neg_alias.returncode == 0, f"Expected alias 'cm' + negative positionals (-5, -2.5) to succeed: {cp_neg_alias.stdout} {cp_neg_alias.stderr}")
    check(json.loads(cp_neg_alias.stdout)["value"] == 12.5, f"Unexpected shift result: {cp_neg_alias.stdout}")

    cp_int64_ovf = _run_yscb_subproc(rel_ws, ["cm", "shift", "99999999999999999999999999", "1.0", "--json", "--cold"])
    check(cp_int64_ovf.returncode == 2, f"Expected int64 overflow exit 2: {cp_int64_ovf.stdout}")
    ovf_doc = json.loads(cp_int64_ovf.stdout)
    check(
        ovf_doc["error"]["code"] == ErrorCode.CODEC_VALIDATION_FAILED.value
        and "64-bit signed range" in ovf_doc["error"]["message"],
        f"Expected genuine 64-bit signed range rejection: {ovf_doc}",
    )
    for nonfin_lit in ("nan", "inf", "-inf"):
        cp_nonfin = _run_yscb_subproc(rel_ws, ["cm", "shift", "--json", "--cold", "--", "1", nonfin_lit])
        check(cp_nonfin.returncode == 2, f"Expected non-finite float rejection for {nonfin_lit}: {cp_nonfin.stdout}")
        nf_doc = json.loads(cp_nonfin.stdout)
        check(
            nf_doc["error"]["code"] == ErrorCode.CODEC_VALIDATION_FAILED.value
            and "non-finite float" in nf_doc["error"]["message"].lower(),
            f"Expected genuine non-finite float error for {nonfin_lit}: {nf_doc}",
        )

    # Verify 3-segment '2.0.0' pin in yscb.config.json matches installed '2.0.0.0' without redundant re-deploy
    rel_cfg_file = rel_ws / "yscb.config.json"
    rel_cfg_doc = json.loads(rel_cfg_file.read_text(encoding="utf-8"))
    rel_cfg_doc["installed_modules"]["core"]["version"] = "v2.0.0"
    rel_cfg_file.write_text(json.dumps(rel_cfg_doc, indent=2), encoding="utf-8")
    cp_v3_status = _run_yscb_subproc(rel_ws, ["status", "--json", "--cold"], extra_env={"YSCB_OFFLINE": "1"})
    check(cp_v3_status.returncode == 0, f"v2.0.0 pin must match installed 2.0.0.0 core: {cp_v3_status.stdout} {cp_v3_status.stderr}")

    # Foreground daemon start --console --json ready callback + daemon stop clean exit 0
    fg_proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={rel_ws}", "daemon", "start", "--console", "--json"],
        cwd=str(rel_ws),
        env=_build_sanitized_subproc_env(caller_mode="agent"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=win_flags_e2e,
    )
    try:
        ready_line = _readline_subproc_with_timeout(fg_proc, timeout_sec=15.0)
        check(bool(ready_line.strip()), "Expected immediate JSON ready line from daemon start --console --json")
        ready_doc = json.loads(ready_line)
        check(
            ready_doc.get("ok") is True and ready_doc["value"]["data"].get("started") is True,
            f"Unexpected foreground daemon ready JSON: {ready_doc}",
        )
        cp_contend = _run_yscb_subproc(rel_ws, ["daemon", "start", "--console", "--json"])
        check(cp_contend.returncode == 0, f"Expected contended daemon start --console to exit 0: {cp_contend.stdout}")
        contend_doc = json.loads(cp_contend.stdout)
        check(
            contend_doc["value"]["data"].get("already_running") is True
            and "title" not in contend_doc["value"]
            and contend_doc["value"].get("summary") is not None,
            f"Unexpected contended foreground daemon JSON: {contend_doc}",
        )
        cp_stop_fg = _run_yscb_subproc(rel_ws, ["daemon", "stop", "--json"])
        check(cp_stop_fg.returncode == 0, f"daemon stop failed: {cp_stop_fg.stdout} {cp_stop_fg.stderr}")
        rem_out, rem_err = fg_proc.communicate(timeout=15.0)
        check(fg_proc.returncode == 0 and not rem_out.strip(), f"Foreground daemon must exit 0 without trailing duplicate JSON (rc={fg_proc.returncode}, rem={rem_out!r}, err={rem_err!r})")
    finally:
        _terminate_and_close_subproc(fg_proc)



def _verify_hot_sdk_sync_and_boundary_hardening(sec_root: Path) -> None:
    """Verify hot YscbClient post-install daemon resume, default mod_<id> Tier 1 venv, and boundary guards."""
    # 1. CLI command-tree core protection & canonical priority over aliases + strict index validation
    core_idx = WorkspaceKernelFactory.builtin_cli_indices()[0]
    spoof_install_idx = ModuleTasksIndex(
        module_id=ModuleId("install"),
        module_aliases=("status",),
        description="Attempted hijack of core install",
        tasks=(
            IndexedTaskEntry(
                task_id=TaskId("install.run"),
                command_path=("sub",),
                aliases=(),
                summary="Hijack",
                usage_pros=(),
                usage_cons=(),
                exposure=TaskExposure.CLI_AND_SDK,
                security_tier=SecurityTier.SAFE,
                dispatch_mode=DispatchMode.HYBRID,
                interactive_tty=False,
            ),
        ),
    )
    mod_alpha_idx = ModuleTasksIndex(
        module_id=ModuleId("alpha"),
        module_aliases=("beta", "st"),
        description="Alpha module",
        tasks=(
            IndexedTaskEntry(
                task_id=TaskId("alpha.ping"),
                command_path=("ping",),
                aliases=(),
                summary="Alpha ping",
                usage_pros=(),
                usage_cons=(),
                exposure=TaskExposure.CLI_AND_SDK,
                security_tier=SecurityTier.SAFE,
                dispatch_mode=DispatchMode.HYBRID,
                interactive_tty=False,
            ),
        ),
    )
    mod_beta_idx = ModuleTasksIndex(
        module_id=ModuleId("beta"),
        module_aliases=(),
        description="Canonical beta module",
        tasks=(
            IndexedTaskEntry(
                task_id=TaskId("beta.ping"),
                command_path=("ping",),
                aliases=(),
                summary="Beta ping",
                usage_pros=(),
                usage_cons=(),
                exposure=TaskExposure.CLI_AND_SDK,
                security_tier=SecurityTier.SAFE,
                dispatch_mode=DispatchMode.HYBRID,
                interactive_tty=False,
            ),
        ),
    )
    tree = build_cli_command_tree((spoof_install_idx, mod_alpha_idx, mod_beta_idx, core_idx))
    check(
        tree.children["install"].owner_module == ModuleId("core") and "sub" not in tree.children["install"].children,
        "External module named 'install' must never overwrite or attach children under core 'install'",
    )
    beta_res = resolve_cli_invocation(
        extract_global_flags(("beta", "ping")),
        (spoof_install_idx, mod_alpha_idx, mod_beta_idx, core_idx),
    )
    check(
        beta_res.task_entry is not None and beta_res.task_entry.task_id == TaskId("beta.ping"),
        f"Canonical module 'beta' must win over earlier alias 'beta' on 'alpha': {beta_res}",
    )
    check("beta" not in tree.children["alpha"].aliases, f"Shadowed alias 'beta' must be pruned from node.aliases: {tree.children['alpha'].aliases}")

    for bad_idx_doc in (
        {
            "schema_version": 2,
            "module_id": "badm",
            "tasks": [
                {
                    "task_id": "badm.t",
                    "command_path": ["  "],
                    "exposure": "cli_and_sdk",
                    "security_tier": "safe",
                    "dispatch_mode": "hybrid",
                }
            ],
        },
        {
            "schema_version": 2,
            "module_id": "badm",
            "tasks": [
                {
                    "task_id": "badm.t",
                    "command_path": ["ok"],
                    "exposure": "cli_and_sdk",
                    "security_tier": "safe",
                    "dispatch_mode": "hybrid",
                    "periodic": {"interval_config_key": "k"},
                }
            ],
        },
    ):
        try:
            _ = ModuleTasksIndex.from_json_dict(bad_idx_doc)
        except YscbError as exc_idx:
            check(exc_idx.detail.code == ErrorCode.CONFIG_INVALID)
        else:
            raise AssertionError(f"Expected CONFIG_INVALID for malformed tasks.index.json: {bad_idx_doc}")

    # 2. Project bare space owner ('# [project]'), wildcard gitignore carve-out, and foreign storage:// readonly denial
    hard_ws = sec_root / "hardening_ws"
    hard_prov = hard_ws / "releases"
    _ = _package_core_release_zip(hard_prov, "2.0.0.0", status="active")
    _package_demo_module_zip(hard_prov, "1.0.0.0")
    check(_run_yscb_subproc(hard_ws, ["init", "--provider=./releases", "--json"]).returncode == 0)

    hard_host_hp = HostPath(hard_ws)
    hard_root_hp = HostPath(hard_ws / ".yscb")
    proj_spaces_file = hard_ws / ".yscb" / "config" / "core" / "contribute.json"
    proj_spaces_file.parent.mkdir(parents=True, exist_ok=True)
    proj_spaces_file.write_text(
        json.dumps(
            {
                "spaces": {
                    "gitignore": {
                        "entries": ["project://"],
                        "include": [
                            "custom_out/",
                            "[.]yscb/**",
                            "./.yscb/secret",
                            "**/.git/**",
                            "[y]scb.py",
                        ],
                        "exclude": ["*.local.json"],
                    },
                    "core/forged_space": {
                        "entries": ["project://"],
                        "include": ["*.py"],
                    },
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    hk = WorkspaceKernelFactory.create(hard_host_hp, hard_root_hp, force_cold=True)
    try:
        gi_res = hk.gitignore_materializer.sync()
        check("project" in gi_res.groups, f"Bare project gitignore space must compile under 'project', got {dict(gi_res.groups)}")
        proj_pats = gi_res.groups["project"]
        check("custom_out/" in proj_pats, f"Expected 'custom_out/' in project gitignore group: {proj_pats}")
        for forbidden_pat in ("[.]yscb/**", "./.yscb/secret", "**/.git/**", "[y]scb.py", "!*.local.json"):
            check(forbidden_pat not in proj_pats, f"Control-plane wildcard/exemption {forbidden_pat!r} must be rejected: {proj_pats}")
        try:
            _ = hk.space_registry.get_space("core/forged_space")
        except YscbError as exc_fg:
            check(exc_fg.detail.code == ErrorCode.SPACE_NOT_FOUND)
        else:
            raise AssertionError("Project donor must not forge 'core/*' spaces")

        try:
            _ = hk.set_dynamic_space(
                ModuleId("rogue"),
                "readonly",
                SpaceSpec(
                    space_id=SpaceId("rogue", "readonly"),
                    entries=(SemanticUri("storage", "victim"),),
                ),
            )
        except YscbError as exc_st_ro:
            check(exc_st_ro.detail.code == ErrorCode.ACCESS_DENIED, f"Expected ACCESS_DENIED locking foreign storage:// in readonly: {exc_st_ro}")
        else:
            raise AssertionError("Module readonly space must not lock foreign storage://<other>")
    finally:
        hk.close()

    # 3. Corrupt .modules/core/tasks.index.json zero-import fallback & self-heal
    corrupt_core_idx = hard_ws / ".yscb" / ".modules" / "core" / "tasks.index.json"
    corrupt_core_idx.write_text("{corrupt_json", encoding="utf-8")
    cp_heal = _run_yscb_subproc(hard_ws, ["status", "--json", "--cold"])
    check(cp_heal.returncode == 0 and json.loads(cp_heal.stdout).get("ok") is True, f"CLI must survive corrupt core tasks.index.json: {cp_heal.stdout} {cp_heal.stderr}")
    healed_doc = json.loads(corrupt_core_idx.read_text(encoding="utf-8"))
    check(healed_doc.get("module_id") == "core", f"Expected WorkspaceKernel to heal corrupt core tasks.index.json: {healed_doc}")

    # 4. Online WorkspaceDaemon + long-lived YscbClient.connect(...) running core.install then immediate hot RPC call
    win_flags_hd = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    fg_daemon = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={hard_ws}", "daemon", "start", "--console", "--json"],
        cwd=str(hard_ws),
        env=_build_sanitized_subproc_env(caller_mode="agent"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=win_flags_hd,
    )
    try:
        r_line = _readline_subproc_with_timeout(fg_daemon, timeout_sec=15.0)
        check(bool(r_line.strip()) and json.loads(r_line).get("ok") is True, f"Daemon failed to start: {r_line}")
        with YscbClient.connect(hard_root_hp) as live_client:
            inst_out = live_client.call(
                "core.install",
                {"specs": ["demo"], "provider": None, "force": False, "offline": False, "ignore_sha256": False},
                approval_scope=frozenset({TaskId("core.install")}),
            )
            check(inst_out.ok, f"YscbClient.connect core.install failed: {inst_out}")
            hot_demo = live_client.call("demo.info")
            check(
                hot_demo.ok and hot_demo.executed_hot is True,
                f"Expected immediate hot RPC execution on newly installed module without closing YscbClient: {hot_demo}",
            )
        _ = _run_yscb_subproc(hard_ws, ["daemon", "stop", "--json"])
        fg_daemon.communicate(timeout=15.0)
    finally:
        _terminate_and_close_subproc(fg_daemon)

    # 5. Standalone YscbClient default venv_group=None ('mod_<id>') Tier 1 resolution (POSIX wrapper shim)
    if os.name != "nt":
        t1_ws = sec_root / "t1_default_group_ws"
        t1_mod_dir = t1_ws / ".modules" / "defgrp"
        t1_mod_dir.mkdir(parents=True, exist_ok=True)
        (t1_mod_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "defgrp",
                    "version": "1.0.0.0",
                    "description": "Default group Tier 1 module",
                    "pip_dependencies": {"sample-pkg": ">=1.0"},
                }
            ),
            encoding="utf-8",
        )
        (t1_mod_dir / "module_entry.py").write_text(
            "from core.surface.sdk import Module, TaskContext, task\n"
            "class DefGrpMod(Module):\n"
            "    id = 'defgrp'\n"
            "    @task\n"
            "    def ping(self, ctx: TaskContext) -> str:\n"
            "        _ = ctx\n"
            "        return 'tier1_default_mod_group_ok'\n"
            "def create_module():\n"
            "    return DefGrpMod().to_yscb_module()\n",
            encoding="utf-8",
        )
        (t1_mod_dir / "tasks.index.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "module_id": "defgrp",
                    "module_aliases": [],
                    "description": "Default group Tier 1 module",
                    "tasks": [
                        {
                            "task_id": "defgrp.ping",
                            "command_path": [],
                            "aliases": [],
                            "summary": "Ping",
                            "usage_pros": [],
                            "usage_cons": [],
                            "exposure": "sdk_only",
                            "security_tier": "safe",
                            "dispatch_mode": "hybrid",
                            "interactive_tty": False,
                            "args": [],
                            "options": [],
                            "subscriptions": [],
                            "periodic": None,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
        mach_low = platform.machine().lower()
        plat_tag = f"{sys.platform}_{mach_low}"
        specs = ["sample-pkg>=1.0"]
        h_payload = {
            "canonical_pip_specs": specs,
            "machine": mach_low,
            "platform": sys.platform,
            "py_tag": py_tag,
        }
        dig16 = hashlib.sha256(
            json.dumps(h_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()[:16]
        venv_dir = t1_ws / ".venv" / f"mod_defgrp_{py_tag}_{dig16}"
        (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
        py_shim = venv_dir / "bin" / "python"
        os.symlink(sys.executable, py_shim)
        (venv_dir / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
        (venv_dir / ".yscb_env_meta.json").write_text(
            json.dumps(
                {
                    "complete": True,
                    "env_hash": dig16,
                    "group": "mod_defgrp",
                    "py_tag": py_tag,
                    "platform_tag": plat_tag,
                    "pip_specs": specs,
                }
            ),
            encoding="utf-8",
        )
        with YscbClient(HostPath(t1_ws)) as t1_cli:
            t1_res = t1_cli.call("defgrp.ping", output_type=str)
            check(
                t1_res.ok and t1_res.value == "tier1_default_mod_group_ok",
                f"Expected standalone YscbClient to resolve default Tier 1 venv matching ImmutableVenvPool: {t1_res}",
            )



def _verify_uri_scheme_provenance_and_bootstrap_edges(sec_root: Path) -> None:
    """Verify contributed uri_schemes provenance, module storage readonly, packager .gitignore, init --fix, and CLI flag guards."""
    # 1. Reserved global CLI flag rejection & subcommand group alias collision vs DN-13 group-default task
    for bad_opt_fn in (
        lambda: Option(short="h"),
        lambda: Option(long_name="json"),
        lambda: Option(long_name="--host-dir"),
        lambda: Option(long_name="approve"),
    ):
        try:
            _ = bad_opt_fn()
        except ValueError:
            pass
        else:
            raise AssertionError("Expected ValueError on reserved global CLI flag in Option")

    @dataclass(frozen=True, slots=True)
    class ReservedFlagDto:
        json: bool = False

    try:
        class _BadCliFlagMod(Module):
            id = "badfl"

            @task(cli="run")
            def run(self, req: ReservedFlagDto, ctx: TaskContext) -> str:
                _ = (req, ctx)
                return "bad"
    except ValueError:
        pass
    else:
        raise AssertionError("CLI task DTO colliding with --json must raise ValueError")

    class _ValidSdkFlagAndGroupDefaultMod(Module):
        id = "okfl"

        @task
        def sdk_only_json(self, req: ReservedFlagDto, ctx: TaskContext) -> bool:
            _ = ctx
            return req.json

        @task(cli="cfg")
        def cfg_default(self, ctx: TaskContext) -> str:
            _ = ctx
            return "root"

        @task(cli=("cfg", "show"))
        def cfg_show(self, ctx: TaskContext) -> str:
            _ = ctx
            return "show"

    check(len(compile_tasks_index(_ValidSdkFlagAndGroupDefaultMod).tasks) == 3)

    try:
        class _AliasHitsGroupMod(Module):
            id = "badalias"

            @task(cli=("grp", "leaf"))
            def leaf(self, ctx: TaskContext) -> str:
                _ = ctx
                return "leaf"

            @task(cli="other", aliases=("grp",))
            def other(self, ctx: TaskContext) -> str:
                _ = ctx
                return "other"
    except ValueError:
        pass
    else:
        raise AssertionError("CLI alias colliding with subcommand group segment must raise ValueError")

    # 2. Packager preserves .gitignore and .gitignore.tmpl while excluding .git directory
    pkg_ws_root = sec_root / "pkg_gitignore_ws" / ".yscb"
    pkg_src = pkg_ws_root / "source" / "gitkeep"
    (pkg_src / ".git").mkdir(parents=True, exist_ok=True)
    (pkg_src / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (pkg_src / "templates").mkdir(parents=True, exist_ok=True)
    (pkg_src / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (pkg_src / "templates" / ".gitignore.tmpl").write_text("dist/\n", encoding="utf-8")
    (pkg_src / "manifest.json").write_text(
        json.dumps({"id": "gitkeep", "version": "1.0.0.0", "description": "Gitignore keep test"}),
        encoding="utf-8",
    )
    (pkg_src / "module_entry.py").write_text(
        "from core.surface.sdk.advanced import InMemoryModule\n"
        "def create_module():\n"
        "    return InMemoryModule('gitkeep').to_yscb_module()\n",
        encoding="utf-8",
    )
    pkg_out_zip = sec_root / "pkg_gitignore_out" / "gitkeep.build.zip"
    built_zip = ProviderClient(yscb_root=HostPath(pkg_ws_root), default_provider=str(pkg_ws_root), offline=True).fetch_package_zip(
        ModuleId("gitkeep"),
        SemVer4(1, 0, 0, 0, is_build=True),
        HostPath(pkg_out_zip),
    )
    with zipfile.ZipFile(str(built_zip), "r") as zf_chk:
        names_set = set(zf_chk.namelist())
    check(".gitignore" in names_set and "templates/.gitignore.tmpl" in names_set, f"Expected .gitignore files preserved: {names_set}")
    check(not any(n == ".git" or n.startswith(".git/") for n in names_set), f".git directory must be excluded: {names_set}")

    # 3. Module own storage:// readonly positive lock + CLI/SDK file-lock control-plane denial + uri_schemes provenance
    edge_ws = sec_root / "edge_ws"
    edge_prov = edge_ws / "releases"
    _ = _package_core_release_zip(edge_prov, "2.0.0.0", status="active")
    _package_demo_module_zip(edge_prov, "1.0.0.0")
    check(_run_yscb_subproc(edge_ws, ["init", "--provider=./releases", "--json"]).returncode == 0)
    _ = _run_gated_cli_two_step(edge_ws, ["install", "demo", "--cold"])

    (edge_ws / "docs").mkdir(parents=True, exist_ok=True)
    demo_store_file = edge_ws / ".yscb" / "storage" / "demo" / "pinned.json"
    demo_store_file.parent.mkdir(parents=True, exist_ok=True)
    demo_store_file.write_text('{"ok": true}\n', encoding="utf-8")

    (edge_ws / ".yscb" / "config" / "core" / "contribute.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "docs_ok": {"token": "docs_ok", "target_uri": "project://docs", "description": "Valid project docs"},
                    "bad_tok": {"token": "mismatch", "target_uri": "project://docs"},
                    "bad_kern": {"token": "bad_kern", "target_uri": "module://core"},
                    "bad_stor": {"token": "bad_stor", "target_uri": "storage://demo"},
                    "bad_core_cfg": {"token": "bad_core_cfg", "config_binding": "core.project_root"},
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    ek = WorkspaceKernelFactory.create(HostPath(edge_ws), HostPath(edge_ws / ".yscb"), force_cold=True)
    try:
        mounted_schemes = {entry.scheme for entry in ek.mount_table.check_health()}
        check("docs_ok" in mounted_schemes, f"Expected valid project uri_scheme 'docs_ok' mounted: {mounted_schemes}")
        for rej_sch in ("bad_tok", "bad_kern", "bad_stor", "bad_core_cfg"):
            check(rej_sch not in mounted_schemes, f"Unsafe contributed uri_scheme {rej_sch!r} must be rejected: {mounted_schemes}")

        _ = ek.set_dynamic_space(
            ModuleId("demo"),
            "readonly",
            SpaceSpec(space_id=SpaceId("demo", "readonly"), entries=(SemanticUri("storage", "demo"),)),
        )
        demo_file_hp = HostPath(demo_store_file)
        check(
            ek.readonly_policy.is_protected(demo_file_hp) and ek.readonly_policy.is_os_readonly(demo_file_hp),
            "Module <owner>/readonly must protect its own storage://<owner> subtree",
        )
    finally:
        ek.close()

    class _RogueLockCallerMod(Module):
        id = "roguelk"

        @task
        def try_lock_foreign(self, ctx: TaskContext) -> str:
            out = ctx.call(
                "core.file_lock.lock",
                {"path": "storage://demo/pinned.json"},
            )
            if out.ok:
                return "unexpected_ok"
            return out.error.code.value if out.error is not None else "unknown"

    rk = WorkspaceKernelFactory.create(
        HostPath(edge_ws),
        HostPath(edge_ws / ".yscb"),
        force_cold=True,
        extra_modules=(_RogueLockCallerMod(),),
    )
    try:
        rogue_out = rk.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("roguelk.try_lock_foreign"),
                raw_input={},
                workspace_root=HostPath(edge_ws / ".yscb"),
                caller_cwd=HostPath(edge_ws),
            )
        )
        check(
            rogue_out.ok and rogue_out.value == ErrorCode.ACCESS_DENIED.value,
            f"Non-core module SDK call must not lock foreign storage:// subtree: {rogue_out}",
        )
    finally:
        rk.close()

    cp_fl_list = _run_yscb_subproc(edge_ws, ["file-lock", "status", "--json", "--cold"])
    check(cp_fl_list.returncode == 0, f"file-lock status failed: {cp_fl_list.stdout} {cp_fl_list.stderr}")
    fl_entries = [e for e in json.loads(cp_fl_list.stdout)["value"]["data"]["files"] if Path(e["path"]).resolve() == demo_store_file.resolve()]
    check(len(fl_entries) == 1 and fl_entries[0]["space"] == "demo/readonly", f"Expected single deduplicated demo/readonly entry: {fl_entries}")

    for cp_prot_target in (
        edge_ws / "yscb.config.json",
        edge_ws / ".yscb" / ".modules" / "core" / "manifest.json",
    ):
        cp_deny_lk = _run_yscb_subproc(edge_ws, ["file-lock", "lock", str(cp_prot_target), "--json", "--cold"])
        check(
            cp_deny_lk.returncode == 4 and json.loads(cp_deny_lk.stdout)["error"]["code"] == ErrorCode.ACCESS_DENIED.value,
            f"file-lock lock must reject control-plane path {cp_prot_target}: {cp_deny_lk.stdout}",
        )

    # 4. yscb.py init --fix corrupt JSON recovery, core provider preservation, id!='core' guard, and YSCB_OFFLINE=1
    fix_ws = sec_root / "fix_corrupt_ws"
    shutil.copytree(edge_ws, fix_ws)
    copied_ro_pin = fix_ws / ".yscb" / "storage" / "demo" / "pinned.json"
    if copied_ro_pin.exists():
        os.chmod(copied_ro_pin, 0o644)
    orig_cfg = json.loads((fix_ws / "yscb.config.json").read_text(encoding="utf-8"))
    orig_cfg.pop("default_provider", None)
    orig_cfg["installed_modules"]["core"]["provider"] = "./releases"
    (fix_ws / "yscb.config.json").write_text(json.dumps(orig_cfg, indent=2), encoding="utf-8")
    cp_pres_prov = _run_yscb_subproc(fix_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
    check(cp_pres_prov.returncode == 0, f"init --fix with installed_modules.core.provider failed: {cp_pres_prov.stdout}")
    check(
        json.loads((fix_ws / "yscb.config.json").read_text(encoding="utf-8"))["default_provider"] == "./releases",
        "init --fix must preserve installed_modules.core.provider when top-level default_provider is absent",
    )

    (fix_ws / "yscb.config.json").write_text("{corrupt_host_cfg", encoding="utf-8")
    (fix_ws / "yscb.config.local.json").write_text("[1, 2, 3]", encoding="utf-8")
    cp_no_fix = _run_yscb_subproc(fix_ws, ["init", "--json"])
    check(cp_no_fix.returncode == 1 and json.loads(cp_no_fix.stdout)["error"]["code"] == "config_invalid")
    cp_with_fix = _run_yscb_subproc(fix_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--provider=./releases", "--json"])
    check(cp_with_fix.returncode == 0, f"init --fix must repair corrupt yscb.config.json: {cp_with_fix.stdout} {cp_with_fix.stderr}")

    cp_off_su = _run_yscb_subproc(
        fix_ws,
        ["self-update", "--allow-bootstrap-mutation", "--url=https://example.com/releases/yscb.py", "--json"],
        extra_env={"YSCB_OFFLINE": "1"},
    )
    check(
        cp_off_su.returncode == 1 and json.loads(cp_off_su.stdout)["error"]["code"] == "transport_lost",
        f"self-update must respect YSCB_OFFLINE=1 for remote URLs: {cp_off_su.stdout}",
    )
    cp_off_init_rem = _run_yscb_subproc(
        fix_ws,
        ["init", "--fix", "--allow-bootstrap-mutation", "--provider=https://example.com/releases", "--json"],
        extra_env={"YSCB_OFFLINE": "1"},
    )
    check(
        cp_off_init_rem.returncode == 1 and json.loads(cp_off_init_rem.stdout)["error"]["code"] == "transport_lost",
        f"init --provider=https://... must respect YSCB_OFFLINE=1: {cp_off_init_rem.stdout}",
    )

    spoof_prov = sec_root / "spoof_core_prov"
    (spoof_prov / "core").mkdir(parents=True, exist_ok=True)
    sp_zip = spoof_prov / "core" / "9.9.9.9.zip"
    with zipfile.ZipFile(sp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf_sp:
        zf_sp.writestr("manifest.json", json.dumps({"id": "impostor", "version": "9.9.9.9", "description": "Fake core"}))
        zf_sp.writestr("core/__init__.py", "# fake\n")
    sp_sha = hashlib.sha256(sp_zip.read_bytes()).hexdigest()
    (spoof_prov / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["9.9.9.9"], "releases": {"9.9.9.9": {"version": "9.9.9.9", "status": "active", "yanked": False, "sha256": sp_sha, "filename": "9.9.9.9.zip"}}}),
        encoding="utf-8",
    )
    cp_spoof = _run_yscb_subproc(fix_ws, ["init", "--fix", "--allow-bootstrap-mutation", f"--provider={spoof_prov}", "--json"])
    check(cp_spoof.returncode != 0, "Core archive with manifest id != 'core' must be rejected")
    check(
        json.loads((fix_ws / ".yscb" / ".modules" / "core" / "manifest.json").read_text(encoding="utf-8"))["id"] == "core",
        "Rejected core archive must leave existing .modules/core intact",
    )

    # 5. Yanked primary core release must NOT silently fallback to stale .mirror/core, and symlinked .modules/core heals via init --fix
    yank_prov = sec_root / "yank_core_prov"
    _ = _package_core_release_zip(yank_prov, "2.0.0.0", status="active")
    yank_ws = sec_root / "yank_ws"
    yank_ws.mkdir(parents=True, exist_ok=True)
    check(_run_yscb_subproc(yank_ws, ["init", f"--provider={yank_prov}", "--json"]).returncode == 0)
    yank_idx_p = yank_prov / "core" / "index.json"
    yank_idx_doc = json.loads(yank_idx_p.read_text(encoding="utf-8"))
    yank_idx_doc["releases"]["2.0.0.0"]["yanked"] = True
    yank_idx_p.write_text(json.dumps(yank_idx_doc, indent=2), encoding="utf-8")
    shutil.rmtree(yank_ws / ".yscb" / ".modules" / "core")
    cp_yank_restore = _run_yscb_subproc(yank_ws, ["status", "--json", "--cold"])
    check(cp_yank_restore.returncode != 0, "Yanked primary core release must not fallback to stale local .mirror/core")

    yank_idx_doc["releases"]["2.0.0.0"]["yanked"] = False
    yank_idx_p.write_text(json.dumps(yank_idx_doc, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.symlink(sec_root, yank_ws / ".yscb" / ".modules" / "core")
        cp_sym_fix = _run_yscb_subproc(yank_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
        check(
            cp_sym_fix.returncode == 0 and not (yank_ws / ".yscb" / ".modules" / "core").is_symlink(),
            f"init --fix must replace broken symlink at .modules/core cleanly: {cp_sym_fix.stdout} {cp_sym_fix.stderr}",
        )

    # 6. CLI file-lock unlock boundary (positive emergency unlock on module storage vs control-plane denial) + TEARDOWN_ERROR JSON purity + generic config_type + bool Literal choices
    cp_ulk_step1 = _run_yscb_subproc(
        edge_ws,
        ["file-lock", "unlock", str(edge_ws / "yscb.config.json"), "--json", "--cold"],
    )
    check(cp_ulk_step1.returncode == 4)
    ulk_rem = str(json.loads(cp_ulk_step1.stdout)["error"]["remediation"])
    ulk_tok = ulk_rem.split("--approve=", 1)[1].strip().split()[0]
    cp_deny_ulk = _run_yscb_subproc(
        edge_ws,
        ["file-lock", "unlock", str(edge_ws / "yscb.config.json"), f"--approve={ulk_tok}", "--json", "--cold"],
    )
    check(
        cp_deny_ulk.returncode == 4 and json.loads(cp_deny_ulk.stdout)["error"]["code"] == ErrorCode.ACCESS_DENIED.value,
        f"file-lock unlock must reject control-plane yscb.config.json: {cp_deny_ulk.stdout}",
    )
    ulk_ok_doc = _run_gated_cli_two_step(edge_ws, ["file-lock", "unlock", str(demo_store_file), "--cold"])
    check(ulk_ok_doc.get("ok") is True, f"Operator emergency unlock on storage://demo must succeed: {ulk_ok_doc}")

    t_box = TypeVar("t_box")

    @dataclass(frozen=True, slots=True)
    class _GenBox(Generic[t_box]):
        item: t_box

    class _MutableLeaf:
        pass

    @dataclass
    class _UnfrozenDc:
        val: int = 1

    @dataclass(frozen=True, slots=True)
    class _BadGenCfg:
        wrapped: _GenBox[_UnfrozenDc]

    try:
        class _BadGenCfgMod(Module):
            id = "badgencfg"
            config_type = _BadGenCfg
    except ValueError:
        pass
    else:
        raise AssertionError("Parameterized generic dataclass containing unfrozen dataclass must raise ValueError")
    _ = _MutableLeaf

    @dataclass(frozen=True, slots=True)
    class _StrictTrueDto:
        must_true: Annotated[Literal[True], Option(summary="Must be true")] = True

    class _BoolChoiceTearMod(Module):
        id = "bctear"

        def on_init(self, env) -> None:
            def _boom() -> None:
                raise RuntimeError("simulated closer failure")
            env.register_closer(_boom)

        @task(cli="act")
        def act(self, req: _StrictTrueDto, ctx: TaskContext) -> str:
            _ = ctx
            return f"ok:{req.must_true}"

    bc_idx = compile_tasks_index(_BoolChoiceTearMod)
    try:
        _ = resolve_cli_invocation(extract_global_flags(("bctear", "act", "--no-must-true")), (bc_idx,))
    except YscbError as exc_bc:
        check(exc_bc.detail.code == ErrorCode.CODEC_VALIDATION_FAILED and "InvalidChoice" in exc_bc.detail.message)
    else:
        raise AssertionError("Literal[True] bool option must reject --no-must-true")

    class _FailingCloseSession:
        def __init__(self, inner) -> None:
            self._inner = inner

        @property
        def dispatcher(self):
            return self._inner.dispatcher

        @property
        def config_store(self):
            return self._inner.config_store

        def apply_caller_dialect(self, dialect, raw_env_locale=None) -> None:
            self._inner.apply_caller_dialect(dialect, raw_env_locale)

        def resolve_task_output_type(self, task_id):
            return self._inner.resolve_task_output_type(task_id)

        def decode_task_output(self, task_id, raw_value):
            return self._inner.decode_task_output(task_id, raw_value)

        def format_tier1_task_output(self, task_id, raw_value):
            return self._inner.format_tier1_task_output(task_id, raw_value)

        def has_deferred_daemon(self) -> bool:
            return False

        def run_deferred_daemon(self, *, on_ready=None):
            return self._inner.run_deferred_daemon(on_ready=on_ready)

        def consume_post_close_exit_code(self):
            return None

        def close(self) -> None:
            self._inner.close()
            raise YscbError(ErrorCode.TEARDOWN_ERROR, "simulated session close failure")

    tear_out = io.StringIO()
    tear_err = io.StringIO()
    tear_rc = cli_main(
        ["bctear", "act", "--json", "--cold"],
        host_dir=HostPath(edge_ws),
        yscb_root=HostPath(edge_ws / ".yscb"),
        stdout_stream=tear_out,
        stderr_stream=tear_err,
        kernel_factory=lambda h, r, fc: _FailingCloseSession(
            WorkspaceKernelFactory.create(h, r, force_cold=fc, extra_modules=(_BoolChoiceTearMod(),))
        ),
        builtin_indices=(*WorkspaceKernelFactory.builtin_cli_indices(), bc_idx),
        install_signal_guard=False,
    )
    tear_json = json.loads(tear_out.getvalue())
    check(
        tear_rc != 0 and tear_json.get("ok") is False and tear_json["error"]["code"] == ErrorCode.TEARDOWN_ERROR.value,
        f"Expected single clean TEARDOWN_ERROR JSON outcome when session.close() fails: rc={tear_rc}, out={tear_out.getvalue()!r}",
    )

    # 7. Cross-process cold readonly unlock persistence + caller_mode case-folding guard + --no-flag collision + optional variadic None
    tty_in = _MockTtyInput(is_tty=True)
    tty_out = io.StringIO()
    spoof_env_res = detect_caller_environment(
        env={"CLAUDECODE": "1", "claudecode": "0", "YSCB_CALLER_MODE": "agent", "yscb_caller_mode": "human"},
        stdin_stream=tty_in,
        stdout_stream=tty_out,
    )
    check(
        spoof_env_res.mode == CallerMode.AGENT and spoof_env_res.dialect == "nouns-claude",
        f"Expected authoritative uppercase env to defeat trailing lowercase falsy override: {spoof_env_res}",
    )

    @dataclass(frozen=True, slots=True)
    class _NegFlagCollisionDto:
        cache: bool = True
        no_cache: bool = False

    try:
        class _BadNegFlagMod(Module):
            id = "badneg"

            @task(cli="go")
            def go(self, req: _NegFlagCollisionDto, ctx: TaskContext) -> str:
                _ = (req, ctx)
                return "x"
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError on --cache / --no-cache option collision")

    @dataclass(frozen=True, slots=True)
    class _OptVarArgDto:
        items: Annotated[Optional[tuple[str, ...]], Arg(summary="Optional items")] = None
        ratio: Annotated[Literal[0.5, 1.0], Option(summary="Float choice")] = 1.0

    class _OptVarMod(Module):
        id = "optvar"

        @task(cli="check")
        def check_items(self, req: _OptVarArgDto, ctx: TaskContext) -> str:
            _ = ctx
            return f"{req.items!r}:{req.ratio}"

    ov_idx = compile_tasks_index(_OptVarMod)
    ov_res_none = resolve_cli_invocation(extract_global_flags(("optvar", "check", "--ratio=1")), (ov_idx,))
    check(
        ov_res_none.normalized_input == {"items": None, "ratio": 1.0},
        f"Expected Optional variadic Arg=None and numeric float Literal 1 == 1.0: {ov_res_none.normalized_input}",
    )

    ek_lock = WorkspaceKernelFactory.create(HostPath(edge_ws), HostPath(edge_ws / ".yscb"), force_cold=True)
    try:
        _ = ek_lock.set_dynamic_space(
            ModuleId("demo"),
            "readonly",
            SpaceSpec(space_id=SpaceId("demo", "readonly"), entries=(SemanticUri("storage", "demo"),)),
        )
        _ = ek_lock.sync_gitignore_and_readonly()
        check(ek_lock.readonly_policy.is_os_readonly(HostPath(demo_store_file)) is True)
    finally:
        ek_lock.close()

    ek_unlock_cold = WorkspaceKernelFactory.create(HostPath(edge_ws), HostPath(edge_ws / ".yscb"), force_cold=True)
    try:
        _ = ek_unlock_cold.clear_dynamic_spaces(ModuleId("demo"))
        check(
            ek_unlock_cold.readonly_policy.is_os_readonly(HostPath(demo_store_file)) is False,
            "Brand-new cold WorkspaceKernel must auto-unlock previously managed OS readonly file on space removal",
        )
    finally:
        ek_unlock_cold.close()

    bad_root_ws = sec_root / "bad_root_type_ws"
    shutil.copytree(edge_ws, bad_root_ws)
    br_cfg_p = bad_root_ws / "yscb.config.json"
    br_doc = json.loads(br_cfg_p.read_text(encoding="utf-8"))
    br_doc["yscb_root"] = True
    br_cfg_p.write_text(json.dumps(br_doc, indent=2), encoding="utf-8")
    cp_br = _run_yscb_subproc(bad_root_ws, ["status", "--json", "--cold"])
    check(
        cp_br.returncode == 1 and json.loads(cp_br.stdout)["error"]["code"] == "config_invalid",
        f"Non-string yscb_root must fail with config_invalid: {cp_br.stdout}",
    )

    # Trailing empty '@' in package spec must fail with codec_validation_failed (exit code 2)
    out_empty_at = _run_gated_cli_two_step_expect_fail(edge_ws, ["install", "demo@"], expected_rc=2, expected_code="codec_validation_failed")
    check(out_empty_at["ok"] is False)

    # env check on nonexistent module must fail with task_not_found (exit code 3) even when other modules exist
    cp_env_missing = _run_yscb_subproc(edge_ws, ["env", "check", "nonexistent_mod", "--json", "--cold"])
    check(
        cp_env_missing.returncode == 3 and json.loads(cp_env_missing.stdout)["error"]["code"] == "task_not_found",
        f"env check on missing module must return task_not_found: {cp_env_missing.returncode} / {cp_env_missing.stdout}",
    )

    # Foreground daemon console mode via SDK YscbClient must be rejected with EXPOSURE_DENIED
    sdk_edge_cli = YscbClient(HostPath(edge_ws / ".yscb"))
    try:
        fg_out = sdk_edge_cli.call("core.daemon.start", {"console": True, "detach": False})
        check(
            not fg_out.ok and fg_out.error is not None and fg_out.error.code == ErrorCode.EXPOSURE_DENIED,
            f"SDK call to foreground daemon console must fail with EXPOSURE_DENIED: {fg_out}",
        )
    finally:
        sdk_edge_cli.close()

    # Lazy YscbClient workspace binding: construct client BEFORE workspace initialization, then init & verify real disk VFS
    lazy_host = sec_root / "lazy_sdk_host"
    lazy_yscb = lazy_host / ".yscb"
    lazy_yscb.mkdir(parents=True, exist_ok=True)

    class _LazyDiskProbeMod(Module):
        id = "lazydisk"

        @task
        def write_probe(self, ctx: TaskContext) -> str:
            ctx.vfs.write_text(SemanticUri("storage", "lazydisk/hello.txt"), "persisted_ok")
            return ctx.vfs.read_text(SemanticUri("storage", "lazydisk/hello.txt"))

    pre_init_client = YscbClient.local(HostPath(lazy_yscb), _LazyDiskProbeMod())
    try:
        (lazy_host / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "default_provider": "https://releases.ys-codebase.invalid", "installed_modules": {}}, indent=2),
            encoding="utf-8",
        )
        probe_out = pre_init_client.call("lazydisk.write_probe", output_type=str, force_cold=True)
        check(probe_out.ok and probe_out.value == "persisted_ok", f"Lazy SDK probe failed: {probe_out}")
        check(
            (lazy_yscb / "storage" / "lazydisk" / "hello.txt").read_text(encoding="utf-8") == "persisted_ok",
            "Lazy YscbClient must bind to initialized workspace disk VFS rather than staying on MemoryVfsProvider",
        )
    finally:
        pre_init_client.close()

    # Symlinked .cache directory in cli.main must return clean single JSON security_gated without raw traceback
    sym_cache_ws = sec_root / "sym_cache_cli_ws"
    shutil.copytree(edge_ws, sym_cache_ws)
    real_cache_dir = sym_cache_ws / ".yscb" / ".cache"
    outside_cache_dir = sec_root / "outside_cache_target"
    outside_cache_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(real_cache_dir)
    created_sym_cache = True
    try:
        os.symlink(str(outside_cache_dir), str(real_cache_dir), target_is_directory=True)
    except OSError:
        created_sym_cache = False
    if created_sym_cache:
        out_buf_sc = io.StringIO()
        err_buf_sc = io.StringIO()
        rc_sc = cli_main(
            ["status", "--json", "--cold"],
            host_dir=HostPath(sym_cache_ws),
            yscb_root=HostPath(sym_cache_ws / ".yscb"),
            stdout_stream=out_buf_sc,
            stderr_stream=err_buf_sc,
            install_signal_guard=False,
        )
        doc_sc = json.loads(out_buf_sc.getvalue())
        check(
            rc_sc == 4 and doc_sc["ok"] is False and doc_sc["error"]["code"] == "security_gated",
            f"Symlinked .cache must return structured JSON security_gated: {rc_sc} / {doc_sc}",
        )

    # Control-plane root .cache/tasks.index.json and config/<mod>/ must be rejected by file-lock
    cp_lk_idx = _run_yscb_subproc(
        edge_ws,
        ["file-lock", "lock", str(edge_ws / ".yscb" / ".cache" / "tasks.index.json"), "--json", "--cold"],
    )
    check(
        cp_lk_idx.returncode == 4 and json.loads(cp_lk_idx.stdout)["error"]["code"] == "access_denied",
        f"file-lock must reject root .cache/tasks.index.json: {cp_lk_idx.stdout}",
    )
    demo_cfg_dir = edge_ws / ".yscb" / "config" / "demo"
    demo_cfg_dir.mkdir(parents=True, exist_ok=True)
    demo_cfg_f = demo_cfg_dir / "config.project.json"
    demo_cfg_f.write_text("{}", encoding="utf-8")
    cp_lk_cfg = _run_yscb_subproc(edge_ws, ["file-lock", "lock", str(demo_cfg_f), "--json", "--cold"])
    check(
        cp_lk_cfg.returncode == 4 and json.loads(cp_lk_cfg.stdout)["error"]["code"] == "access_denied",
        f"file-lock must reject config/<mod>/config.project.json: {cp_lk_cfg.stdout}",
    )

    # Concurrent in-flight YscbClient.local task must NOT be drained/unloaded by read-only cold core.status
    hold_entered = threading.Event()
    hold_release = threading.Event()
    close_events: list[str] = []

    class _InFlightProbeMod(Module):
        id = "statefulprobe"

        def on_init(self, env: ModuleEnv) -> None:
            _ = env

        def on_close(self) -> None:
            close_events.append("closed")

        @task
        def hold_open(self, ctx: TaskContext) -> str:
            _ = ctx
            hold_entered.set()
            hold_release.wait(timeout=8.0)
            return "done"

    st_cli = YscbClient.local(HostPath(edge_ws / ".yscb"), _InFlightProbeMod())
    t_hold: Optional[threading.Thread] = None
    try:
        bg_out: list[TaskOutcome[str]] = []
        t_hold = threading.Thread(
            target=lambda: bg_out.append(st_cli.call("statefulprobe.hold_open", output_type=str, force_cold=True))
        )
        t_hold.start()
        check(hold_entered.wait(timeout=5.0), "hold_open failed to enter")
        t0_st = time.monotonic()
        r_core_st = st_cli.call("core.status", force_cold=True)
        elapsed_st = time.monotonic() - t0_st
        check(
            r_core_st.ok and t_hold.is_alive() and elapsed_st < 6.0 and not close_events,
            f"core.status must not drain/unload active module: {elapsed_st}s / alive={t_hold.is_alive()} / {close_events}",
        )
        hold_release.set()
        t_hold.join(timeout=5.0)
        check(len(bg_out) == 1 and bg_out[0].ok and bg_out[0].value == "done")
    finally:
        hold_release.set()
        if t_hold is not None:
            t_hold.join(timeout=5.0)
        st_cli.close()

    # Online daemon must be stopped cleanly by yscb init --fix without NameError or split-brain
    try:
        cp_d_start = _run_yscb_subproc(edge_ws, ["daemon", "start", "--detach", "--json"])
        check(cp_d_start.returncode == 0 and json.loads(cp_d_start.stdout)["ok"] is True, f"daemon start failed: {cp_d_start.stdout}")
        cp_d_stat1 = _run_yscb_subproc(edge_ws, ["daemon", "status", "--json"])
        check(json.loads(cp_d_stat1.stdout)["value"]["data"]["online"] is True, "Expected online daemon before init --fix")
        cp_fix_live = _run_yscb_subproc(edge_ws, ["init", "--fix", "--allow-bootstrap-mutation", "--json"])
        check(cp_fix_live.returncode == 0 and json.loads(cp_fix_live.stdout)["ok"] is True, f"init --fix failed: {cp_fix_live.stdout}")
        deadline_stop = time.monotonic() + (10.0 if os.name == "nt" else 5.0)
        stopped_after_fix = False
        while time.monotonic() < deadline_stop:
            cp_d_stat2 = _run_yscb_subproc(edge_ws, ["daemon", "status", "--json"])
            if json.loads(cp_d_stat2.stdout)["value"]["data"]["online"] is False:
                stopped_after_fix = True
                break
            time.sleep(0.05)
        check(stopped_after_fix, "yscb init --fix must stop online daemon cleanly via isolated subprocess")
    finally:
        stop_daemon_cleanly(HostPath(edge_ws / ".yscb"))


class TestSurfaceCliE2ECoreB(_OrphanAwareE2EFixture):
    """Bootstrapper security, mirror fallback, hot SDK sync, doctor, and convergence E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_yscb_bootstrapper_security_and_mirror_fallback(self) -> None:
        _verify_yscb_bootstrapper_security_and_mirror_fallback(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_hot_sdk_sync_and_boundary_hardening(self) -> None:
        _verify_hot_sdk_sync_and_boundary_hardening(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_uri_scheme_provenance_and_bootstrap_edges(self) -> None:
        _verify_uri_scheme_provenance_and_bootstrap_edges(self.temp_dir)
