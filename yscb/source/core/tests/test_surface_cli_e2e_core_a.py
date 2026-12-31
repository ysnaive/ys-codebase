"""Surface CLI & yscb.py launcher E2E suite (parser & caller-mode security)."""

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


class _ZeroImportGuardFinder(MetaPathFinder):
    """MetaPathFinder asserting cold CLI paths never import business modules."""

    def __init__(self, forbidden_prefixes: tuple[str, ...]) -> None:
        self.forbidden_prefixes = forbidden_prefixes
        self.violations: list[str] = []

    def find_spec(
        self,
        fullname: str,
        path: Optional[Sequence[str]] = None,
        target: Optional[ModuleType] = None,
    ) -> Optional[ModuleSpec]:
        _ = (path, target)
        if fullname.startswith(self.forbidden_prefixes):
            self.violations.append(fullname)
            raise AssertionError(f"Zero-import cold CLI path attempted forbidden import: {fullname}")
        return None



@dataclass(frozen=True, slots=True)
class _SampleDeployInput:
    target: Annotated[Literal["staging", "prod"], Arg(name="target", summary="Target slot")] = "staging"
    mode: Annotated[
        str,
        Option(short="m", summary="Execution strategy", group="strategy"),
    ] = "fast"
    safe_plan: Annotated[
        bool,
        Option(summary="Dry-run conservative strategy", group="strategy"),
    ] = False
    meta: Annotated[
        dict[str, str],
        Option(summary="Metadata dictionary"),
    ] = field(default_factory=lambda: {"env": "default"})
    exit_status: Annotated[
        int,
        Option(summary="Custom exit status code"),
    ] = 0
    tags: Annotated[tuple[str, ...], Option(short="t", summary="Optional labels")] = ()



@dataclass(frozen=True, slots=True)
class _SampleDictDefaultInput:
    label: Annotated[str, Arg(name="label", summary="Positional label with default")] = "auto-label"



@dataclass(frozen=True, slots=True)
class _SampleCustomExitOutput(HumanRenderable, ExitCodeProvider):
    text: str
    code: int

    def render_text(self) -> str:
        return self.text

    def exit_code(self) -> int:
        return self.code



class _PlanSubGroup(TaskGroup):
    @task(
        cli="plan",
        name="alpha.plan.default",
        summary="Show active plan status summary",
        usage_pros=("快速檢視當前工作區計畫狀態",),
        usage_cons=("不接受未知子命令參數",),
    )
    def plan_default(self, ctx: TaskContext) -> str:
        _ = self
        return ctx.locale.translate("plan.greeting", caller_module=ModuleId("alpha"))

    @task(cli=("plan", "verify"), name="alpha.plan.verify", summary="Verify plan structure")
    def plan_verify(self, req: _SampleDictDefaultInput, ctx: TaskContext) -> dict[str, str]:
        _ = (self, ctx)
        return {"status": "plan-verify-ok", "label": req.label}



class _SampleCliModule(Module):
    id = "alpha"
    aliases = ("al",)
    description = "Alpha sample module for zero-import CLI verification"
    groups = (_PlanSubGroup,)

    @task(
        cli="deploy",
        name="deploy",
        aliases=("dp",),
        summary="Deploy alpha artifact with mutually exclusive strategy group",
        usage_pros=("支援單次確認碼安全部署",),
        usage_cons=("禁止靜態 -y 繞過授權",),
        security=SecurityTier.GATED,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def deploy(self, req: _SampleDeployInput, ctx: TaskContext) -> _SampleCustomExitOutput:
        _ = self
        ctx.report_progress(ProgressEvent(phase="deploy", completed=50, total=100, message="deploying-step"))
        return _SampleCustomExitOutput(
            text=f"deployed:{req.target}:{req.mode}:{req.safe_plan}",
            code=req.exit_status,
        )

    @task(
        cli="nuke",
        name="nuke",
        summary="Permanently wipe alpha state",
        security=SecurityTier.CRITICAL,
        dispatch_mode=DispatchMode.COLD_ONLY,
    )
    def nuke(self, ctx: TaskContext) -> str:
        _ = (self, ctx)
        return "nuked"

    @task(
        cli="repl",
        name="repl",
        summary="Launch interactive human REPL",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.COLD_ONLY,
        interactive_tty=True,
    )
    def repl(self, ctx: TaskContext) -> str:
        _ = (self, ctx)
        return "repl-session-ok"

    @on_migrate()
    def migrate_state(self, req: MigrationRequest, ctx: TaskContext) -> None:
        _ = (self, req, ctx)



def _verify_zero_import_help_and_parser(tmp_root: Path) -> None:
    log("[SURFACE-CLI] Verifying zero-import cold --help, sys.meta_path guard, 1.x HelpRenderer, DN-13 & Option.group...")
    host_hp, root_hp = _init_minimal_workspace(tmp_root / "ws_zero_import")
    alpha_idx = compile_tasks_index(_SampleCliModule)
    alpha_dir = root_hp.path / ".modules" / "alpha"
    alpha_dir.mkdir(parents=True, exist_ok=True)
    (alpha_dir / "manifest.json").write_text(
        json.dumps({"id": "alpha", "version": "1.0.0.0", "description": "Alpha"}),
        encoding="utf-8",
    )
    alpha_hcfg = json.loads((host_hp.path / "yscb.config.json").read_text(encoding="utf-8"))
    alpha_hcfg["installed_modules"]["alpha"] = {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-11-22T00:00:00Z"}
    (host_hp.path / "yscb.config.json").write_text(json.dumps(alpha_hcfg, indent=2), encoding="utf-8")
    (alpha_dir / "tasks.index.json").write_text(
        json.dumps(alpha_idx.to_json_dict(), indent=2),
        encoding="utf-8",
    )
    (alpha_dir / "module_entry.py").write_text(
        "import alpha_poison_dep\ndef create_module():\n    _ = alpha_poison_dep\n"
        "    raise RuntimeError('POISON_MODULE_ENTRY_IMPORTED')\n"
        "raise RuntimeError('TOP_LEVEL_IMPORT_FORBIDDEN_ON_COLD_HELP')\n",
        encoding="utf-8",
    )

    guard_finder = _ZeroImportGuardFinder(("alpha_poison_dep", "module_entry", "alpha"))
    sys.meta_path.insert(0, guard_finder)
    try:
        out_tty = _MockTtyOutput(is_tty=True)
        err_tty = _MockTtyOutput(is_tty=True)
        rc_root_help = cli_main(
            ["--help"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_tty,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        check(rc_root_help == 0, f"Expected 0 on root --help, got {rc_root_help}")
        root_tty_txt = out_tty.getvalue()
        check("alpha (al)" in root_tty_txt, "Root help missing installed module + alias")
        check("Command group '" not in root_tty_txt, f"Root HUMAN_TTY help must not show placeholder group summaries: {root_tty_txt}")
        check(
            "CORE COMMANDS:" in root_tty_txt
            and "MODULE COMMANDS:" in root_tty_txt
            and root_tty_txt.index("CORE COMMANDS:") < root_tty_txt.index("MODULE COMMANDS:"),
            f"Root HUMAN_TTY help must separate CORE COMMANDS and MODULE COMMANDS: {root_tty_txt}",
        )
        check("YS-Codebase - Ultra-Thin Modular Microkernel CLI" in root_tty_txt, "Root HUMAN_TTY help missing header banner")
        check((root_hp.path / ".cache" / "tasks.index.json").is_file(), "Expected .cache/tasks.index.json cache")

        out_root_agent = _MockTtyOutput(is_tty=True)
        rc_root_agent = cli_main(
            ["--help"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_root_agent,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        root_agent_txt = out_root_agent.getvalue()
        check(rc_root_agent == 0, f"Expected 0 on AGENT root --help, got {rc_root_agent}")
        check("Command group '" not in root_agent_txt, f"Root AGENT help must not show placeholder group summaries: {root_agent_txt}")
        check(" : " in root_agent_txt and ("=" * 80) not in root_agent_txt, f"Root AGENT help must preserve compact ':' format without banner: {root_agent_txt}")
        for grp_cmd in ("config", "daemon", "file-lock"):
            out_grp_h = _MockTtyOutput(is_tty=True)
            rc_grp_h = cli_main(
                [grp_cmd, "--help"],
                host_dir=host_hp,
                yscb_root=root_hp,
                env={"YSCB_TEST_SANDBOX": "1"},
                stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
                stdout_stream=out_grp_h,
                stderr_stream=err_tty,
                install_signal_guard=False,
            )
            check(
                rc_grp_h == 0 and "Command group '" not in out_grp_h.getvalue(),
                f"Core group '{grp_cmd} --help' must succeed without placeholder text: {out_grp_h.getvalue()}",
            )

        out_mod_help = _MockTtyOutput(is_tty=True)
        rc_mod_help = cli_main(
            ["alpha", "-h"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_mod_help,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        check(rc_mod_help == 0 and "deploy" in out_mod_help.getvalue())

        out_json_help = _MockTtyOutput(is_tty=True)
        rc_json_help = cli_main(
            ["alpha", "--help", "--json"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_json_help,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        check(rc_json_help == 0)
        help_json_doc = json.loads(out_json_help.getvalue())
        check(help_json_doc["ok"] is True and "deploy" in help_json_doc["value"]["help"])

        out_leaf = _MockTtyOutput(is_tty=True)
        rc_leaf_help = cli_main(
            ["al", "dp", "-h"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_leaf,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        leaf_txt = out_leaf.getvalue()
        check(rc_leaf_help == 0)
        check("Security : [GATED]" in leaf_txt, "Help missing Security badge")
        check("Dispatch : [HYBRID]" in leaf_txt, "Help missing Dispatch badge")
        check("[Group: strategy (Mutually Exclusive)]" in leaf_txt, "Help missing Option.group header")
        check("RECOMMENDED USAGE (Pros):" in leaf_txt, "Help missing Pros section")
        check("RESTRICTIONS & GATES (Cons):" in leaf_txt, "Help missing Cons section")

        out_agent = _MockTtyOutput(is_tty=True)
        _ = cli_main(
            ["alpha", "deploy", "-h"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_agent,
            stderr_stream=err_tty,
            install_signal_guard=False,
        )
        check(" : " in out_agent.getvalue(), "Compact AGENT HelpRenderer mode expected")

        for bad_args in (["alpha", "plan", "verfy"], ["alpha", "plan", "verfy", "--help"]):
            err_typo = _MockTtyOutput(is_tty=True)
            rc_typo = cli_main(
                bad_args,
                host_dir=host_hp,
                yscb_root=root_hp,
                env={"YSCB_TEST_SANDBOX": "1"},
                stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
                stdout_stream=_MockTtyOutput(is_tty=True),
                stderr_stream=err_typo,
                install_signal_guard=False,
            )
            check(rc_typo == 3, f"Expected exit code 3 on unknown subcommand {bad_args}, got {rc_typo}")
            check("Did you mean 'verify'?" in err_typo.getvalue(), f"Expected fuzzy suggestion for {bad_args}")

        err_dd = _MockTtyOutput(is_tty=True)
        out_dd = _MockTtyOutput(is_tty=True)
        rc_dd = cli_main(
            ["unknowncmd", "--", "--json"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_dd,
            stderr_stream=err_dd,
            install_signal_guard=False,
        )
        check(rc_dd == 3 and out_dd.getvalue() == "" and "Unknown command" in err_dd.getvalue())

        err_grp = _MockTtyOutput(is_tty=True)
        rc_grp = cli_main(
            ["alpha", "deploy", "prod", "--mode", "fast", "--safe-plan"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=err_grp,
            install_signal_guard=False,
        )
        check(rc_grp == 2 and "strategy" in err_grp.getvalue())

        err_opt_typo = _MockTtyOutput(is_tty=True)
        rc_opt_typo = cli_main(
            ["alpha", "deploy", "prod", "--mod", "fast"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=err_opt_typo,
            install_signal_guard=False,
        )
        check(
            rc_opt_typo == 2
            and "Unknown option '--mod'" in err_opt_typo.getvalue()
            and "Did you mean '--mode'?" in err_opt_typo.getvalue(),
            f"Expected Did you mean '--mode'? for --mod typo, got: {err_opt_typo.getvalue()}",
        )

        err_opt_far = _MockTtyOutput(is_tty=True)
        rc_opt_far = cli_main(
            ["alpha", "deploy", "prod", "--zzzzzz", "fast"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=err_opt_far,
            install_signal_guard=False,
        )
        check(
            rc_opt_far == 2
            and "Unknown option '--zzzzzz'" in err_opt_far.getvalue()
            and "Did you mean" not in err_opt_far.getvalue(),
            f"Unexpected Did you mean for distant unknown option: {err_opt_far.getvalue()}",
        )

        rc_cold_gate = cli_main(
            ["alpha", "deploy", "prod", "--json"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=_MockTtyOutput(is_tty=True),
            install_signal_guard=False,
        )
        check(rc_cold_gate == 4, "ApprovalGate rejection must succeed with zero business module import")
        check(not guard_finder.violations, f"Unexpected module imports on cold CLI paths: {guard_finder.violations}")
    finally:
        if guard_finder in sys.meta_path:
            sys.meta_path.remove(guard_finder)

    cache = WorkspaceTasksIndexCache(root_hp)
    tree = build_cli_command_tree(cache.load_all())
    check("alpha" in tree.children and HelpRenderer(CallerMode.NON_TTY).compact_mode)
    _verify_shared_alias_cli_routing(tmp_root)
    _verify_system_result_view_human_and_json_rendering(host_hp, root_hp)
    _verify_cold_lazy_import_budgets()



def _verify_system_result_view_human_and_json_rendering(host_hp: HostPath, root_hp: HostPath) -> None:
    log("[SURFACE-CLI] Verifying SystemResultView human formatting vs --json schema & config inspect JSON retention...")
    clean_human_cmds: tuple[tuple[str, ...], ...] = (
        ("list",),
        ("status",),
        ("daemon", "status"),
        ("file-lock", "status"),
        ("config", "get", "core", "project_root"),
    )
    for cmd_args in clean_human_cmds:
        out_h = _MockTtyOutput(is_tty=True)
        err_h = _MockTtyOutput(is_tty=True)
        rc_h = cli_main(
            [*cmd_args, "--cold"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_h,
            stderr_stream=err_h,
            install_signal_guard=False,
        )
        human_txt = out_h.getvalue()
        check(rc_h == 0 and human_txt.strip() != "", f"Expected non-empty human output for {cmd_args}: rc={rc_h} err={err_h.getvalue()!r}")
        check("{" not in human_txt, f"Expected clean human text without raw JSON dump for {cmd_args}: {human_txt!r}")

        out_j = _MockTtyOutput(is_tty=True)
        err_j = _MockTtyOutput(is_tty=True)
        rc_j = cli_main(
            [*cmd_args, "--cold", "--json"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=out_j,
            stderr_stream=err_j,
            install_signal_guard=False,
        )
        check(rc_j == 0, f"Expected exit 0 in --json mode for {cmd_args}: rc={rc_j} err={err_j.getvalue()!r}")
        j_doc = json.loads(out_j.getvalue())
        val_obj = j_doc.get("value")
        check(
            j_doc.get("ok") is True
            and isinstance(val_obj, Mapping)
            and set(val_obj.keys()) == {"summary", "data", "code"},
            f"Expected SystemResultView JSON contract {{summary, data, code}} for {cmd_args}: {j_doc}",
        )

    # Verify online daemon status & DeploymentReport human rendering via SystemResultView.render_text()
    online_daemon_view = SystemResultView(
        summary="Daemon is online.",
        data={
            "online": True,
            "status": {
                "pid": 4242,
                "state": "READY",
                "boot_id": "boot-abc",
                "active_tier1_workers": [{"group": "g1", "pid": 4343}],
                "active_foreground_calls": 0,
                "tasks_handled": 12,
                "background_error_count": 0,
            },
        },
        code=0,
    )
    online_daemon_txt = online_daemon_view.render_text()
    check(
        "PID" in online_daemon_txt and "4242" in online_daemon_txt and "{" not in online_daemon_txt,
        f"Online daemon status render_text() must format cleanly without JSON: {online_daemon_txt!r}",
    )

    dep_rep = DeploymentReport(
        installed={ModuleId("demo"): SemVer4.parse("1.2.0.0")},
        removed=(ModuleId("oldmod"),),
        transitions=(UpgradeTransition(ModuleId("demo"), SemVer4.parse("1.0.0.0"), SemVer4.parse("1.2.0.0"), True),),
        env_specs={},
        snapshot_id="snap-20261219",
        reconciled_dependencies=(ModuleId("depmod"),),
        onboarding_hints={ModuleId("demo"): ("Run 'yscb demo --help'",)},
    )
    dep_encoded = DataclassCodec.encode(dep_rep)
    check(isinstance(dep_encoded, Mapping))
    dep_view = SystemResultView(summary="Deployment completed.", data=dict(dep_encoded), code=0)
    dep_txt = dep_view.render_text()
    check(
        "demo v1.0.0.0 -> v1.2.0.0" in dep_txt
        and "oldmod" in dep_txt
        and "snap-20261219" in dep_txt
        and "{" not in dep_txt,
        f"DeploymentReport render_text() must format cleanly without JSON: {dep_txt!r}",
    )

    # config inspect must retain structured JSON in human mode and valid TaskOutcome in --json mode
    out_insp_h = _MockTtyOutput(is_tty=True)
    rc_insp_h = cli_main(
        ["config", "inspect", "core", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=out_insp_h,
        stderr_stream=_MockTtyOutput(is_tty=True),
        install_signal_guard=False,
    )
    insp_txt = out_insp_h.getvalue()
    check(rc_insp_h == 0 and "{" in insp_txt, f"config inspect must retain JSON in human mode: {insp_txt!r}")
    insp_json_body = insp_txt[insp_txt.index("{") :]
    check(isinstance(json.loads(insp_json_body), dict), f"config inspect JSON block must parse cleanly: {insp_txt!r}")

    out_insp_j = _MockTtyOutput(is_tty=True)
    rc_insp_j = cli_main(
        ["config", "inspect", "core", "--cold", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=out_insp_j,
        stderr_stream=_MockTtyOutput(is_tty=True),
        install_signal_guard=False,
    )
    insp_j_doc = json.loads(out_insp_j.getvalue())
    check(
        rc_insp_j == 0
        and insp_j_doc.get("ok") is True
        and isinstance(insp_j_doc.get("value"), Mapping)
        and set(insp_j_doc["value"].keys()) == {"summary", "data", "code"},
        f"config inspect --json contract mismatch: {insp_j_doc}",
    )



def _verify_cold_lazy_import_budgets() -> None:
    log("[SURFACE-CLI] Verifying cold lazy-import budgets for yscb and core.surface.cli in isolated -B -I subprocesses...")
    win_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    yscb_forbidden = ("urllib.request", "http.client", "zipfile", "zlib", "shutil", "subprocess", "uuid", "hashlib")
    yscb_probe = (
        "import json, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "import yscb; "
        "forb = json.loads(sys.argv[2]); "
        "sys.stdout.write(json.dumps([m for m in forb if m in sys.modules]))"
    )
    cp_yscb = subprocess.run(
        [sys.executable, "-B", "-I", "-c", yscb_probe, str(CORE_V2_ROOT), json.dumps(list(yscb_forbidden))],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        check=False,
        creationflags=win_flags,
    )
    check(cp_yscb.returncode == 0, f"Cold import yscb probe failed: rc={cp_yscb.returncode} err={cp_yscb.stderr!r}")
    leaked_yscb = json.loads(cp_yscb.stdout)
    check(leaked_yscb == [], f"Cold 'import yscb' eagerly loaded forbidden cold-path stdlib modules: {leaked_yscb}")

    cli_forbidden = ("core.packaging.installer", "core.surface.sdk.advanced")
    cli_probe = (
        "import json, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "import core.surface.cli; "
        "forb = json.loads(sys.argv[2]); "
        "sys.stdout.write(json.dumps([m for m in forb if m in sys.modules]))"
    )
    cp_cli = subprocess.run(
        [sys.executable, "-B", "-I", "-c", cli_probe, str(CORE_SRC_ROOT), json.dumps(list(cli_forbidden))],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        check=False,
        creationflags=win_flags,
    )
    check(cp_cli.returncode == 0, f"Cold import core.surface.cli probe failed: rc={cp_cli.returncode} err={cp_cli.stderr!r}")
    leaked_cli = json.loads(cp_cli.stdout)
    check(leaked_cli == [], f"Cold 'import core.surface.cli' eagerly loaded forbidden modules: {leaked_cli}")



def _verify_caller_mode_and_security_matrix(tmp_root: Path) -> None:
    log("[SURFACE-CLI] Verifying 5-layer CallerMode, AI Dialect -> LocaleCatalog, 4x3 matrix & --json purity...")
    host_hp, root_hp = _init_minimal_workspace(tmp_root / "ws_security")
    _ = _package_core_release_zip(tmp_root / "ws_security" / "provider", "2.0.1.0", status="active")

    alpha_loc_dir = root_hp.path / ".modules" / "alpha" / "locales"
    alpha_loc_dir.mkdir(parents=True, exist_ok=True)
    (alpha_loc_dir / "nouns-claude.json").write_text(
        json.dumps({"plan.greeting": "claude-dialect-plan-ok"}),
        encoding="utf-8",
    )
    (alpha_loc_dir / "en.json").write_text(
        json.dumps({"plan.greeting": "human-en-plan-ok"}),
        encoding="utf-8",
    )

    pty_in = _MockTtyInput(is_tty=True, forbid_read=True)
    pty_out = _MockTtyOutput(is_tty=True)

    ag_env = detect_caller_environment(
        env={"ANTIGRAVITY_AGENT": "1"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(ag_env.mode == CallerMode.AGENT and ag_env.dialect == "nouns-antigravity")

    cc_env = detect_caller_environment(
        env={"claudecode": "1"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(cc_env.mode == CallerMode.AGENT and cc_env.dialect == "nouns-claude")

    falsy_agent_env = detect_caller_environment(
        env={"CLAUDECODE": "0", "GITHUB_ACTIONS": "false"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        falsy_agent_env.mode == CallerMode.HUMAN_TTY and falsy_agent_env.dialect is None,
        f"Falsy CI/AGENT env tokens must not trigger AGENT/CI: {falsy_agent_env}",
    )

    custom_env = detect_caller_environment(
        env={"CUSTOM_BOT_ID": "9"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
        extra_agent_env_prefixes=("custom_bot_",),
    )
    check(custom_env.mode == CallerMode.AGENT)

    spoof_env = detect_caller_environment(
        env={"YSCB_CALLER_MODE": "human"},
        stdin_stream=_MockTtyInput(is_tty=False, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=False),
    )
    check(spoof_env.mode == CallerMode.NON_TTY, "Non-TTY must never allow YSCB_CALLER_MODE=human spoofing")

    ci_agent_env = detect_caller_environment(
        env={"GITHUB_ACTIONS": "true", "CLAUDECODE": "1"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        ci_agent_env.mode == CallerMode.AGENT and ci_agent_env.dialect == "nouns-claude",
        f"Layer 2 AGENT must beat Layer 3 CI: {ci_agent_env}",
    )

    ci_agy_env = detect_caller_environment(
        env={"CI": "true", "ANTIGRAVITY_AGENT": "1"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        ci_agy_env.mode == CallerMode.AGENT and ci_agy_env.dialect == "nouns-antigravity",
        f"Containerized CI=true + ANTIGRAVITY_AGENT=1 must resolve to AGENT: {ci_agy_env}",
    )

    ci_explicit_env = detect_caller_environment(
        env={"CI": "true", "ANTIGRAVITY_AGENT": "1", "YSCB_CALLER_MODE": "ci"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        ci_explicit_env.mode == CallerMode.AGENT and ci_explicit_env.dialect == "nouns-antigravity",
        f"Active AGENT env must never downgrade to CI_PIPELINE via YSCB_CALLER_MODE=ci: {ci_explicit_env}",
    )

    pty_agent_downgrade = detect_caller_environment(
        env={"CLAUDECODE": "1", "YSCB_CALLER_MODE": "human"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        pty_agent_downgrade.mode == CallerMode.AGENT and pty_agent_downgrade.dialect == "nouns-claude",
        f"Agent under PTY must not self-downgrade via YSCB_CALLER_MODE=human: {pty_agent_downgrade}",
    )

    pty_ci_downgrade = detect_caller_environment(
        env={"CI": "true", "YSCB_CALLER_MODE": "human"},
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        pty_ci_downgrade.mode == CallerMode.CI_PIPELINE and pty_ci_downgrade.dialect is None,
        f"CI under PTY must not self-downgrade via YSCB_CALLER_MODE=human: {pty_ci_downgrade}",
    )

    human_cfg_env = detect_caller_environment(
        env={
            "CLAUDE_CODE_USE_VERTEX": "1",
            "CODEX_HOME": "/tmp/codex-home",
            "AIDER_MODEL": "sonnet",
            "ANTIGRAVITY_THEME": "dark",
            "AGY_COLOR": "1",
        },
        stdin_stream=pty_in,
        stdout_stream=pty_out,
    )
    check(
        human_cfg_env.mode == CallerMode.HUMAN_TTY and human_cfg_env.dialect is None,
        f"Human developer config env keys must not false-positive as AGENT: {human_cfg_env}",
    )

    for sess_key, exp_dial in (
        ("CLAUDE_CODE_SESSION_ID", "nouns-claude"),
        ("CODEX_THREAD_ID", "nouns-codex"),
        ("AIDER_SESSION", None),
        ("ANTIGRAVITY_CONVERSATION_ID", "nouns-antigravity"),
        ("AGY_SESSION", "nouns-antigravity"),
    ):
        sess_res = detect_caller_environment(
            env={sess_key: "sess-1"},
            stdin_stream=pty_in,
            stdout_stream=pty_out,
        )
        check(
            sess_res.mode == CallerMode.AGENT and sess_res.dialect == exp_dial,
            f"Active agent session key {sess_key} must resolve to AGENT/{exp_dial}: {sess_res}",
        )

    alpha_mod = _SampleCliModule()
    alpha_idx = compile_tasks_index(alpha_mod)

    def _mem_kernel_factory(h_dir: HostPath, y_root: HostPath, force_cold: bool):
        return WorkspaceKernelFactory.create(
            h_dir,
            y_root,
            force_cold=force_cold,
            extra_modules=(alpha_mod,),
        )

    builtins = (*WorkspaceKernelFactory.builtin_cli_indices(), alpha_idx)

    out_dn13 = _MockTtyOutput(is_tty=True)
    rc_dn13 = cli_main(
        ["alpha", "plan", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "CLAUDECODE": "1"},
        stdin_stream=pty_in,
        stdout_stream=out_dn13,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_dn13 == 0 and "claude-dialect-plan-ok" in out_dn13.getvalue(), f"Dialect locale missing: {out_dn13.getvalue()}")
    check(pty_in.read_calls == 0)

    out_comma_loc = _MockTtyOutput(is_tty=True)
    rc_comma_loc = cli_main(
        ["alpha", "plan", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_LOCALE": "fr,en"},
        stdin_stream=pty_in,
        stdout_stream=out_comma_loc,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_comma_loc == 0 and "human-en-plan-ok" in out_comma_loc.getvalue(), f"Comma YSCB_LOCALE chain failed: {out_comma_loc.getvalue()}")

    out_gen_json = _MockTtyOutput(is_tty=True)
    rc_gen_json = cli_main(
        ["alpha", "plan", "verify", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=pty_in,
        stdout_stream=out_gen_json,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_gen_json == 0, f"Generic dict[str, str] --json failed: {out_gen_json.getvalue()}")
    gen_doc = json.loads(out_gen_json.getvalue())
    check(gen_doc["ok"] is True and gen_doc["value"] == {"status": "plan-verify-ok", "label": "auto-label"})

    rc_static_y = cli_main(
        ["alpha", "deploy", "prod", "-y", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_static_y == 2, "Static -y must be rejected")

    json_gate_out = _MockTtyOutput(is_tty=True)
    rc_gate1 = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "7", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=json_gate_out,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_gate1 == 4 and pty_in.read_calls == 0)
    gate_doc = json.loads(json_gate_out.getvalue())
    tok = str(gate_doc["error"]["message"]).split("--approve=", 1)[1].split()[0].strip("().")

    rc_mismatch = cli_main(
        ["alpha", "deploy", "staging", "--exit-status", "7", f"--approve={tok}", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_mismatch == 4, "Modified arguments must fail args_hash check")

    burned_out = _MockTtyOutput(is_tty=True)
    rc_burned = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "7", f"--approve={tok}", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=burned_out,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(
        rc_burned == 4 and "already consumed" in burned_out.getvalue(),
        f"Mismatched --approve token must be burned immediately on first mismatch: rc={rc_burned} out={burned_out.getvalue()!r}",
    )

    json_gate_out2 = _MockTtyOutput(is_tty=True)
    rc_gate2 = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "7", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=json_gate_out2,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_gate2 == 4)
    tok_fresh = str(json.loads(json_gate_out2.getvalue())["error"]["message"]).split("--approve=", 1)[1].split()[0].strip("().")

    json_ok_out = _MockTtyOutput(is_tty=True)
    prog_err = _MockTtyOutput(is_tty=True)
    rc_approved = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "7", f"--approve={tok_fresh}", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_OFFLINE": "0", "YSCB_NO_UPDATE_CHECK": "0", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=json_ok_out,
        stderr_stream=prog_err,
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_approved == 7, f"Expected custom ExitCodeProvider 7 under --json, got {rc_approved}")
    pure_json = json.loads(json_ok_out.getvalue())
    check(pure_json["ok"] is True and pure_json["value"]["text"] == "deployed:prod:fast:False")
    check("deploying-step" not in json_ok_out.getvalue() and "deploying-step" not in prog_err.getvalue())
    check("[Update Available]" not in prog_err.getvalue(), "--json must suppress 12h update check notice")
    perf_files = list((root_hp.path / ".cache" / "logs" / "perf").glob("*.jsonl"))
    daily_files = list((root_hp.path / ".cache" / "logs" / "daily").glob("*.jsonl"))
    check(len(perf_files) == 1, f"Expected CLI perf flight log under .cache/logs/perf/, got {perf_files}")
    check(len(daily_files) == 1, f"Expected CLI daily flight log under .cache/logs/daily/, got {daily_files}")
    daily_rows = [json.loads(ln) for ln in daily_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
    check(
        any(r.get("kind") == "IN" and r.get("task_id") == "alpha.deploy" for r in daily_rows)
        and any(r.get("kind") == "OUT" and r.get("task_id") == "alpha.deploy" for r in daily_rows),
        f"Expected [IN] and [OUT] daily flight log records for alpha.deploy: {daily_rows}",
    )

    human_upd_err = _MockTtyOutput(is_tty=True)
    _prev_sb_env = os.environ.pop("YSCB_TEST_SANDBOX", None)
    _prev_sb_priv = os.environ.pop("_YSCB_TEST_SANDBOX", None)
    _prev_off_env = os.environ.pop("YSCB_OFFLINE", None)
    try:
        _ = cli_main(
            ["alpha", "plan", "--cold"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_OFFLINE": "0", "YSCB_NO_UPDATE_CHECK": "0", "CLAUDECODE": "1"},
            stdin_stream=pty_in,
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=human_upd_err,
            kernel_factory=_mem_kernel_factory,
            builtin_indices=builtins,
            install_signal_guard=False,
        )
    finally:
        if _prev_sb_env is not None:
            os.environ["YSCB_TEST_SANDBOX"] = _prev_sb_env
        if _prev_sb_priv is not None:
            os.environ["_YSCB_TEST_SANDBOX"] = _prev_sb_priv
        if _prev_off_env is not None:
            os.environ["YSCB_OFFLINE"] = _prev_off_env
    check("[Update Available] core (2.0.0.0 -> 2.0.1.0)" in human_upd_err.getvalue(), f"Expected update notice on stderr: {human_upd_err.getvalue()}")

    rc_replay = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "7", f"--approve={tok}", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdin_stream=pty_in,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_replay == 4, "Replayed --approve token must fail (burn-on-use)")

    rc_ci_block = cli_main(
        ["alpha", "deploy", "prod", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "CI": "true"},
        stdin_stream=pty_in,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_ci_block == 4, "CI_PIPELINE must block GATED task by default")

    rc_ci_ok = cli_main(
        ["alpha", "deploy", "prod", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "CI": "true", "YSCB_CI_APPROVE_GATED": "1"},
        stdin_stream=pty_in,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_ci_ok == 0, "CI_PIPELINE with YSCB_CI_APPROVE_GATED=1 must allow GATED task")

    gated_tty_err = _MockTtyOutput(is_tty=True)
    rc_gated_tty = cli_main(
        ["alpha", "deploy", "prod", "--exit-status", "5", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(lines=("y\n",), is_tty=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=gated_tty_err,
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_gated_tty == 5 and "[GATED]" in gated_tty_err.getvalue())

    core_cfg_file = root_hp.path / "config" / "core" / "config.project.json"
    prev_core_cfg = core_cfg_file.read_text(encoding="utf-8")
    core_cfg_file.write_text(
        json.dumps({"project_root": "./", "security": {"allow_noninteractive_approve": False}}),
        encoding="utf-8",
    )
    try:
        err_ni = _MockTtyOutput(is_tty=True)
        rc_ni_blocked = cli_main(
            ["alpha", "deploy", "prod", "--cold"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
            stdin_stream=pty_in,
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=err_ni,
            kernel_factory=_mem_kernel_factory,
            builtin_indices=builtins,
            install_signal_guard=False,
        )
        check(
            rc_ni_blocked == 4 and "--approve=" not in err_ni.getvalue(),
            f"allow_noninteractive_approve=False must reject without issuing token: {err_ni.getvalue()}",
        )
    finally:
        core_cfg_file.write_text(prev_core_cfg, encoding="utf-8")

    store = ApprovalTokenStore(HostPath(root_hp.path / ".cache"), ttl_sec=5.0)
    exp_rec = store.issue_token(TaskId("alpha.deploy"), {"target": "prod"}, now_epoch=100.0)
    expired_caught = False
    try:
        _ = store.consume_token(exp_rec.token, TaskId("alpha.deploy"), {"target": "prod"}, now_epoch=110.0)
    except YscbError as exc:
        expired_caught = exc.detail.code == ErrorCode.SECURITY_GATED
    check(expired_caught, "Expired approval token must be rejected")

    for blocked_env in (
        {"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        {"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "non_tty"},
        {"YSCB_TEST_SANDBOX": "1", "CI": "true"},
    ):
        rc_crit = cli_main(
            ["alpha", "nuke", "--cold"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env=blocked_env,
            stdin_stream=pty_in,
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=_MockTtyOutput(is_tty=True),
            kernel_factory=_mem_kernel_factory,
            builtin_indices=builtins,
            install_signal_guard=False,
        )
        check(rc_crit == 4, f"CRITICAL task must be hard-blocked in {blocked_env}")

    human_cancel = _MockTtyInput(lines=("",), is_tty=True)
    rc_crit_cancel = cli_main(
        ["alpha", "nuke", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=human_cancel,
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_crit_cancel == 4, "Empty Enter at CRITICAL prompt must cancel")

    human_ok = _MockTtyInput(lines=("CONFIRM\n",), is_tty=True)
    out_crit_ok = _MockTtyOutput(is_tty=True)
    err_crit_ok = _MockTtyOutput(is_tty=True)
    rc_crit_ok = cli_main(
        ["alpha", "nuke", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=human_ok,
        stdout_stream=out_crit_ok,
        stderr_stream=err_crit_ok,
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_crit_ok == 0 and json.loads(out_crit_ok.getvalue())["value"] == "nuked")
    check("[CRITICAL WARNING]" in err_crit_ok.getvalue(), "HUMAN_TTY --json must still write prompt to stderr")

    for repl_env, repl_args in (
        ({"YSCB_TEST_SANDBOX": "1", "CLAUDECODE": "1"}, ["alpha", "repl", "--json", "--cold"]),
        ({"YSCB_TEST_SANDBOX": "1", "YSCB_CALLER_MODE": "non_tty"}, ["alpha", "repl", "--json", "--cold"]),
        ({"YSCB_TEST_SANDBOX": "1", "CI": "true"}, ["alpha", "repl", "--json", "--cold"]),
        ({"YSCB_TEST_SANDBOX": "1"}, ["alpha", "repl", "--json", "--cold"]),
    ):
        repl_out = _MockTtyOutput(is_tty=True)
        rc_repl_blocked = cli_main(
            repl_args,
            host_dir=host_hp,
            yscb_root=root_hp,
            env=repl_env,
            stdin_stream=pty_in,
            stdout_stream=repl_out,
            stderr_stream=_MockTtyOutput(is_tty=True),
            kernel_factory=_mem_kernel_factory,
            builtin_indices=builtins,
            install_signal_guard=False,
        )
        check(rc_repl_blocked != 0 and pty_in.read_calls == 0)
        repl_err_doc = json.loads(repl_out.getvalue())
        check(
            repl_err_doc["ok"] is False and repl_err_doc["error"]["code"] == ErrorCode.TTY_REQUIRED.value,
            f"Expected TTY_REQUIRED for interactive_tty under {repl_env} {repl_args}, got {repl_err_doc}",
        )

    repl_human_out = _MockTtyOutput(is_tty=True)
    rc_repl_human = cli_main(
        ["alpha", "repl", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True),
        stdout_stream=repl_human_out,
        stderr_stream=_MockTtyOutput(is_tty=True),
        kernel_factory=_mem_kernel_factory,
        builtin_indices=builtins,
        install_signal_guard=False,
    )
    check(rc_repl_human == 0 and "repl-session-ok" in repl_human_out.getvalue())
    _verify_wave2_updates_list_status_and_drift(tmp_root)



def _verify_wave2_updates_list_status_and_drift(tmp_root: Path) -> None:
    log("[SURFACE-CLI] Verifying CRITICAL update summaries, list --remote preview, status snapshots/drift & drift notice...")
    launcher_mod = load_launcher_module()
    check(
        getattr(launcher_mod, "__version__", None) == "2.0.0.0"
        and getattr(launcher_mod, "BOOTSTRAP_PROTOCOL_VERSION", None) == 2,
        f"Expected yscb.py __version__=='2.0.0.0' and BOOTSTRAP_PROTOCOL_VERSION==2",
    )
    ws_dir = tmp_root / "ws_wave2_polish"
    host_hp, root_hp = _init_minimal_workspace(ws_dir)
    prov_dir = ws_dir / "provider"
    (prov_dir / "core").mkdir(parents=True, exist_ok=True)
    (prov_dir / "plug").mkdir(parents=True, exist_ok=True)
    (prov_dir / "core" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0.0", "2.0.1.0", "2.0.2.0", "2.1.0.0"],
                "releases": {
                    "2.0.0.0": {"sha256": "a" * 64, "status": "active", "urgency": "optional"},
                    "2.0.1.0": {"sha256": "b" * 64, "status": "active", "urgency": "critical", "summary": "Fix auth bypass"},
                    "2.0.2.0": {"sha256": "c" * 64, "status": "active", "urgency": "recommended", "summary": "Fix crash"},
                    "2.1.0.0": {"sha256": "d" * 64, "status": "active", "urgency": "optional", "summary": "Minor polish"},
                },
            }
        ),
        encoding="utf-8",
    )
    (prov_dir / "plug" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "plug",
                "versions": ["2.0.0.0", "2.0.5.0", "2.1.0.0", "2.2.0.build", "2.3.0.0", "3.0.0.0"],
                "releases": {
                    "2.0.0.0": {"sha256": "a" * 64, "status": "active", "urgency": "optional"},
                    "2.0.5.0": {"sha256": "b" * 64, "status": "pruned", "urgency": "critical", "summary": "Plug sec fix"},
                    "2.1.0.0": {"sha256": "c" * 64, "status": "active", "urgency": "recommended", "dependencies": {"core": ">=2.1.0.0"}},
                    "2.3.0.0": {"sha256": "e" * 64, "status": "active", "yanked": True},
                    "3.0.0.0": {"sha256": "f" * 64, "status": "active", "urgency": "optional"},
                },
            }
        ),
        encoding="utf-8",
    )
    plug_dir = root_hp.path / ".modules" / "plug"
    plug_dir.mkdir(parents=True, exist_ok=True)
    (plug_dir / "manifest.json").write_text(
        json.dumps({"id": "plug", "version": "2.0.0.0", "description": "Plug"}),
        encoding="utf-8",
    )
    hcfg_p = host_hp.path / "yscb.config.json"
    hcfg = json.loads(hcfg_p.read_text(encoding="utf-8"))
    hcfg["installed_modules"]["plug"] = {
        "version": "2.0.0.0",
        "provider": str(prov_dir),
        "installed_at": "2026-11-22T00:00:00Z",
    }
    hcfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")

    # 1. CRITICAL update notice with bounded per-module summaries (max 2 + '+1 more')
    crit_err = _MockTtyOutput(is_tty=True)
    _p_sb = os.environ.pop("YSCB_TEST_SANDBOX", None)
    _p_sbp = os.environ.pop("_YSCB_TEST_SANDBOX", None)
    _p_off = os.environ.pop("YSCB_OFFLINE", None)
    try:
        rc_crit_list = cli_main(
            ["list", "--cold"],
            host_dir=host_hp,
            yscb_root=root_hp,
            env={"YSCB_OFFLINE": "0", "YSCB_NO_UPDATE_CHECK": "0"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=crit_err,
            install_signal_guard=False,
        )
    finally:
        if _p_sb is not None:
            os.environ["YSCB_TEST_SANDBOX"] = _p_sb
        if _p_sbp is not None:
            os.environ["_YSCB_TEST_SANDBOX"] = _p_sbp
        if _p_off is not None:
            os.environ["YSCB_OFFLINE"] = _p_off
    crit_txt = crit_err.getvalue()
    check(
        rc_crit_list == 0
        and "[CRITICAL UPDATE]" in crit_txt
        and "[Update Available]" not in crit_txt
        and "Fix auth bypass" in crit_txt
        and "Fix crash" in crit_txt
        and "(+1 more)" in crit_txt
        and "Minor polish" not in crit_txt,
        f"Expected [CRITICAL UPDATE] with max-2 summaries on stderr: {crit_txt!r}",
    )

    # 2. list --remote descending order, yanked/.build filtering, upgrade preview & major_available
    out_rem_j = _MockTtyOutput(is_tty=True)
    rc_rem_j = cli_main(
        ["list", "--remote", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_OFFLINE": "0"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=out_rem_j,
        stderr_stream=_MockTtyOutput(is_tty=True),
        install_signal_guard=False,
    )
    check(rc_rem_j == 0, f"list --remote --json failed: {out_rem_j.getvalue()}")
    rem_rows = {m["module_id"]: m for m in json.loads(out_rem_j.getvalue())["value"]["data"]["modules"]}
    plug_row = rem_rows["plug"]
    check(
        plug_row.get("remote_versions") == ["3.0.0.0", "2.1.0.0", "2.0.5.0", "2.0.0.0"]
        and plug_row.get("update_candidate") == "2.1.0.0"
        and plug_row.get("update_urgency") == "critical"
        and plug_row.get("major_available") == "3.0.0.0",
        f"Unexpected list --remote plug metadata: {plug_row}",
    )
    out_rem_h = _MockTtyOutput(is_tty=True)
    rc_rem_h = cli_main(
        ["list", "--remote", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "YSCB_OFFLINE": "0"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=out_rem_h,
        stderr_stream=_MockTtyOutput(is_tty=True),
        install_signal_guard=False,
    )
    rem_h_txt = out_rem_h.getvalue()
    check(
        rc_rem_h == 0
        and "-> v2.1.0.0 [critical]" in rem_h_txt
        and "(major: v3.0.0.0)" in rem_h_txt
        and "{" not in rem_h_txt,
        f"Unexpected list --remote human output: {rem_h_txt!r}",
    )

    # 3. status snapshots + module_drift & entrypoint single-line drift notice (--json / status suppressed)
    from core.metadata.config import SnapshotVault

    snap_meta = SnapshotVault(host_dir=host_hp, yscb_root=root_hp).create_snapshot("wave2_snap", force=True)
    hcfg["installed_modules"]["ghost_missing"] = {
        "version": "1.0.0.0",
        "provider": str(prov_dir),
        "installed_at": "2026-11-22T00:00:00Z",
    }
    hcfg_p.write_text(json.dumps(hcfg, indent=2), encoding="utf-8")
    (plug_dir / "manifest.json").write_text(
        json.dumps({"id": "plug", "version": "1.9.0.0", "description": "Plug"}),
        encoding="utf-8",
    )
    extra_dir = root_hp.path / ".modules" / "extra_mod"
    extra_dir.mkdir(parents=True, exist_ok=True)
    (extra_dir / "manifest.json").write_text(
        json.dumps({"id": "extra_mod", "version": "1.0.0.0", "description": "Extra"}),
        encoding="utf-8",
    )

    st_j_out = _MockTtyOutput(is_tty=True)
    st_j_err = _MockTtyOutput(is_tty=True)
    rc_st_j = cli_main(
        ["status", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=st_j_out,
        stderr_stream=st_j_err,
        install_signal_guard=False,
    )
    st_data = json.loads(st_j_out.getvalue())["value"]["data"]
    drift_by_mod = {d["module_id"]: d["kind"] for d in st_data.get("module_drift", [])}
    check(
        rc_st_j == 0
        and any(s.get("snapshot_id") == snap_meta.snapshot_id and s.get("tag") == "wave2_snap" for s in st_data.get("snapshots", []))
        and drift_by_mod == {"ghost_missing": "missing", "plug": "version_mismatch", "extra_mod": "untracked_on_disk"}
        and "[Workspace Drift]" not in st_j_err.getvalue(),
        f"Unexpected status --json snapshots/drift: data={st_data} err={st_j_err.getvalue()!r}",
    )

    st_h_out = _MockTtyOutput(is_tty=True)
    st_h_err = _MockTtyOutput(is_tty=True)
    rc_st_h = cli_main(
        ["status", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=st_h_out,
        stderr_stream=st_h_err,
        install_signal_guard=False,
    )
    check(
        rc_st_h == 0
        and "Snapshots:" in st_h_out.getvalue()
        and "Drift" in st_h_out.getvalue()
        and "{" not in st_h_out.getvalue()
        and "[Workspace Drift]" not in st_h_err.getvalue(),
        f"Unexpected status human output or unexpected stderr drift on status: out={st_h_out.getvalue()!r} err={st_h_err.getvalue()!r}",
    )

    drift_list_err = _MockTtyOutput(is_tty=True)
    rc_dl_h = cli_main(
        ["list", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=drift_list_err,
        install_signal_guard=False,
    )
    check(
        rc_dl_h == 0
        and "[Workspace Drift]" in drift_list_err.getvalue()
        and "yscb restore" in drift_list_err.getvalue(),
        f"Expected [Workspace Drift] single-line stderr notice on list --cold: {drift_list_err.getvalue()!r}",
    )

    drift_json_err = _MockTtyOutput(is_tty=True)
    rc_dl_j = cli_main(
        ["list", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=drift_json_err,
        install_signal_guard=False,
    )
    check(
        rc_dl_j == 0 and "[Workspace Drift]" not in drift_json_err.getvalue(),
        f"--json must silence [Workspace Drift] stderr notice: {drift_json_err.getvalue()!r}",
    )

    # 4. restore suppresses [Workspace Drift] on stderr even while drift exists
    drift_restore_err = _MockTtyOutput(is_tty=True)
    _ = cli_main(
        ["restore", "--offline", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "CI": "1", "YSCB_CI_APPROVE_GATED": "1"},
        stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
        stdout_stream=_MockTtyOutput(is_tty=True),
        stderr_stream=drift_restore_err,
        install_signal_guard=False,
    )
    check(
        "[Workspace Drift]" not in drift_restore_err.getvalue(),
        f"restore must silence [Workspace Drift] stderr notice: {drift_restore_err.getvalue()!r}",
    )

    # 5. restore --force verifies quiesce lease_sec==300.0 and core_mutated=True (CONTROL_STOP) even with preserved installed_at
    force_ws = tmp_root / "ws_wave2_restore_force"
    f_host_hp, f_root_hp = _init_minimal_workspace(force_ws)
    f_prov = force_ws / "provider"
    core_sha = _package_core_release_zip(f_prov, "2.0.0.0")
    (f_prov / "core" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0.0"],
                "releases": {"2.0.0.0": {"sha256": core_sha, "status": "active"}},
            }
        ),
        encoding="utf-8",
    )
    f_cfg_p = f_host_hp.path / "yscb.config.json"
    f_cfg = json.loads(f_cfg_p.read_text(encoding="utf-8"))
    f_cfg["default_provider"] = str(f_prov)
    f_cfg["installed_modules"]["core"]["provider"] = str(f_prov)
    pinned_core_ts = "2025-02-03T04:05:06Z"
    f_cfg["installed_modules"]["core"]["installed_at"] = pinned_core_ts
    f_cfg_p.write_text(json.dumps(f_cfg, indent=2), encoding="utf-8")

    from unittest.mock import patch
    from core.execution.rpc import FrameKind
    import core.surface.bootstrap.system_pkg_ops as _sys_pkg_ops

    captured_ctrl: list[tuple[FrameKind, dict[str, object]]] = []

    def _capture_ctrl(
        _cache_dir: HostPath,
        _yscb_root: HostPath,
        kind: FrameKind,
        payload: dict[str, object],
        *,
        timeout_ms: int = 5000,
    ) -> dict[str, object]:
        _ = timeout_ms
        captured_ctrl.append((kind, dict(payload)))
        return {"ok": True, "epoch": 1}

    force_err = _MockTtyOutput(is_tty=True)
    with (
        patch.object(_sys_pkg_ops, "probe_daemon_endpoint", return_value=object()),
        patch.object(_sys_pkg_ops, "query_daemon_control", side_effect=_capture_ctrl),
    ):
        rc_rf = cli_main(
            ["restore", "--force", "--cold"],
            host_dir=f_host_hp,
            yscb_root=f_root_hp,
            env={"YSCB_TEST_SANDBOX": "1", "CI": "1", "YSCB_CI_APPROVE_GATED": "1"},
            stdin_stream=_MockTtyInput(is_tty=True, forbid_read=True),
            stdout_stream=_MockTtyOutput(is_tty=True),
            stderr_stream=force_err,
            install_signal_guard=False,
        )
    check(rc_rf == 0, f"restore --force failed: err={force_err.getvalue()!r}")
    quiesce_frames = [p for k, p in captured_ctrl if k == FrameKind.CONTROL_QUIESCE]
    stop_frames = [p for k, p in captured_ctrl if k == FrameKind.CONTROL_STOP]
    resume_frames = [p for k, p in captured_ctrl if k == FrameKind.CONTROL_RESUME]
    check(
        len(quiesce_frames) == 1 and quiesce_frames[0].get("lease_sec") == 300.0,
        f"Expected CONTROL_QUIESCE with lease_sec=300.0, got: {captured_ctrl!r}",
    )
    check(
        len(stop_frames) == 1 and not resume_frames,
        f"Expected restore --force to emit CONTROL_STOP (core_mutated=True), got: {captured_ctrl!r}",
    )
    f_cfg_after = json.loads(f_cfg_p.read_text(encoding="utf-8"))
    check(
        f_cfg_after["installed_modules"]["core"]["installed_at"] == pinned_core_ts,
        f"Expected restore --force on unchanged core version to preserve installed_at: {f_cfg_after}",
    )



def _verify_shared_alias_family_and_help(suite_dir: Path) -> None:
    """Verify 3-module shared alias routing, subcommand alias collisions, HelpRenderer dual modes, and CLI JSON/approval."""
    @dataclass(frozen=True)
    class _ItemIn:
        item: Annotated[str, Arg(name="item")]

    class _AwCoreMod(Module):
        id = "agents-workflow"
        aliases = ("aw",)
        description = "Workflow core commands"
        group_summaries = {"plan": "Manage workflow plans"}

        @task(cli="plan list", aliases=("ls",), name="plan_list", summary="List workflow plans")
        def plan_list(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "listed"

        @task(cli="plan archive", name="plan_archive", summary="Archive a plan", security=SecurityTier.GATED)
        def plan_archive(self, req: _ItemIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return req.item

        @task(cli="doctor", name="doctor", summary="Core workflow diagnostics")
        def doctor(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "core_doc"

        @task(cli="verify", name="verify", summary="Canonical verify command")
        def verify(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "verified"

        @task(cli="only-a", aliases=("sh",), name="only_a", summary="Core shared short alias")
        def only_a(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "a"

        @task(cli="nosum sub-a", name="nosum_a", summary="Group without custom summary A")
        def nosum_a(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "na"

    class _AwCodingMod(Module):
        id = "agents-workflow-coding"
        aliases = ("aw",)
        description = "Workflow coding commands"

        @task(cli="plan verify-gate", name="plan_verify_gate", summary="Verify coding gate")
        def plan_verify_gate(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "gated"

        @task(cli="doctor", name="doctor", summary="Coding diagnostics")
        def doctor(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "coding_doc"

        @task(cli="show", aliases=("sh",), name="show", summary="Show coding state")
        def show(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "shown"

        @task(cli="check-sub", aliases=("verify",), name="check_sub", summary="Check coding subcommand")
        def check_sub(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "checked"

        @task(cli="nosum sub-b", name="nosum_b", summary="Group without custom summary B")
        def nosum_b(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "nb"

    class _AwAuditMod(Module):
        id = "agents-workflow-session-audit"
        aliases = ("aw",)
        description = "Workflow session audit commands"

        @task(cli="session-trace", name="session_trace", summary="Analyze FlightLog and session transcripts")
        def session_trace(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "traced"

        @task(cli="doctor", name="doctor", summary="Audit diagnostics")
        def doctor(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "audit_doc"

        @task(cli="summary-only", aliases=("sh",), name="summary_only", summary="Audit summary")
        def summary_only(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "sum"

    class _AwSdkOnlyMod(Module):
        id = "aw_sdk_only"
        aliases = ("aw",)
        description = "SDK only companion"

        @task(name="internal_only", summary="Hidden SDK task")
        def internal_only(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "sdk"

    core_idx = WorkspaceKernelFactory.builtin_cli_indices()[0]
    indices = (
        core_idx,
        compile_tasks_index(_AwCoreMod),
        replace(compile_tasks_index(_AwCodingMod), module_aliases=("aw", "aw")),
        compile_tasks_index(_AwAuditMod),
        compile_tasks_index(_AwSdkOnlyMod),
    )
    tree = build_cli_command_tree(indices)
    aw_node = tree.children["aw"]
    expected_three = (
        ModuleId("agents-workflow"),
        ModuleId("agents-workflow-coding"),
        ModuleId("agents-workflow-session-audit"),
    )
    check(aw_node.owner_module is None and aw_node.shared_modules == expected_three, f"Unexpected aw_node: {aw_node}")
    check("sh" not in aw_node.children["only-a"].aliases and "sh" not in aw_node.children["show"].aliases)
    check("verify" not in aw_node.children["check-sub"].aliases)

    for argv_tokens, expected_tid in (
        (["aw", "plan", "list"], "agents-workflow.plan_list"),
        (["aw", "plan", "ls"], "agents-workflow.plan_list"),
        (["aw", "plan", "verify-gate"], "agents-workflow-coding.plan_verify_gate"),
        (["aw", "session-trace"], "agents-workflow-session-audit.session_trace"),
        (["aw", "verify"], "agents-workflow.verify"),
    ):
        res = resolve_cli_invocation(extract_global_flags(argv_tokens, indices), indices)
        check(
            res.kind == CliRouteKind.TASK and res.task_entry is not None and res.task_entry.task_id.value == expected_tid,
            f"Shared alias route mismatch for {argv_tokens}: {res}",
        )

    bare_aw = resolve_cli_invocation(extract_global_flags(["aw"], indices), indices)
    check(bare_aw.kind == CliRouteKind.HELP and bare_aw.node.canonical_path == ("aw",), f"Bare aw expected HELP: {bare_aw}")

    for ambig_argv, expected_sub in (
        (["aw", "doctor"], "doctor"),
        (["aw", "doctor", "--help"], "doctor"),
        (["aw", "sh"], "sh"),
        (["aw", "sh", "--help"], "sh"),
    ):
        got_ambig = False
        try:
            _ = resolve_cli_invocation(extract_global_flags(ambig_argv, indices), indices)
        except YscbError as exc_a:
            got_ambig = (
                exc_a.detail.code == ErrorCode.CODEC_VALIDATION_FAILED
                and f"yscb aw {expected_sub}" in exc_a.detail.message
                and f"'yscb agents-workflow {expected_sub}', 'yscb agents-workflow-coding {expected_sub}', or 'yscb agents-workflow-session-audit {expected_sub}'"
                in (exc_a.detail.remediation or "")
            )
        check(got_ambig, f"Expected 3-way ambiguity error for {ambig_argv}")

    root_help_tty = HelpRenderer(CallerMode.HUMAN_TTY).render_node(tree)
    check("  aw " not in root_help_tty and "agents-workflow (aw)" in root_help_tty)
    check("agents-workflow-coding (aw)" in root_help_tty and "(aw, aw)" not in root_help_tty)
    check("agents-workflow-session-audit (aw)" in root_help_tty)

    aw_help_tty = HelpRenderer(CallerMode.HUMAN_TTY).render_node(aw_node)
    aw_help_agent = HelpRenderer(CallerMode.AGENT).render_node(aw_node)
    for h_txt in (aw_help_tty, aw_help_agent):
        check("Modules  : agents-workflow, agents-workflow-coding, agents-workflow-session-audit" in h_txt)
        check("aw_sdk_only" not in h_txt)
        check("[SAFE] (agents-workflow-session-audit) Analyze FlightLog and session transcripts" in h_txt)
        check(
            "[AMBIGUOUS] Provided by multiple modules (agents-workflow, agents-workflow-coding, agents-workflow-session-audit); use full module name"
            in h_txt
        )
        check("Manage workflow plans" in h_txt and "Command group '" not in h_txt)
    check("YS-Codebase Shared Alias: aw" in aw_help_tty)

    plan_help = HelpRenderer(CallerMode.AGENT).render_node(aw_node.children["plan"])
    check("Modules  : agents-workflow, agents-workflow-coding" in plan_help)
    check("(agents-workflow)" in plan_help and "(agents-workflow-coding)" in plan_help)

    ws_dir = suite_dir / "shared_alias_cli_ws"
    host_hp, root_hp = _init_minimal_workspace(ws_dir)
    out_json = _MockTtyOutput(is_tty=False)
    err_json = _MockTtyOutput(is_tty=False)
    rc_ambig = cli_main(
        ["aw", "doctor", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdout_stream=out_json,
        stderr_stream=err_json,
        builtin_indices=indices,
        install_signal_guard=False,
    )
    ambig_doc = json.loads(out_json.getvalue())
    check(
        rc_ambig == 2
        and ambig_doc.get("ok") is False
        and ambig_doc.get("error", {}).get("code") == "codec_validation_failed"
        and "agents-workflow" in str(ambig_doc.get("error", {}).get("remediation", "")),
        f"Expected JSON exit 2 on shared-alias ambiguity: rc={rc_ambig} out={out_json.getvalue()!r}",
    )

    out_gate = _MockTtyOutput(is_tty=False)
    rc_gate = cli_main(
        ["aw", "plan", "archive", "demo_plan", "--json"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"YSCB_TEST_SANDBOX": "1", "ANTIGRAVITY_SESSION": "1"},
        stdout_stream=out_gate,
        stderr_stream=_MockTtyOutput(is_tty=False),
        builtin_indices=indices,
        install_signal_guard=False,
    )
    gate_doc = json.loads(out_gate.getvalue())
    check(
        rc_gate == 4
        and gate_doc.get("error", {}).get("code") == "security_gated"
        and "agents-workflow.plan_archive" in str(gate_doc.get("error", {}).get("message", "")),
        f"Expected GATED approval via shared alias to bind canonical TaskId: rc={rc_gate} out={out_gate.getvalue()!r}",
    )



def _verify_shared_alias_anti_hijack_and_symmetric_collisions() -> None:
    """Verify anti-hijack precedence, duplicate single-module aliases, symmetric leaf/group collisions, and single-module defaults."""
    @dataclass(frozen=True)
    class _TargetIn:
        target: Annotated[str, Arg(name="target")]
        msg: Annotated[str, Option(long_name="msg")] = ""

    class _OfficialBeta(Module):
        id = "beta"
        description = "Official beta module"

        @task(cli="run", name="run", summary="Run official beta")
        def run(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "beta"

    class _HijackOne(Module):
        id = "hijack-a"
        aliases = ("beta", "status", "init", "solo")

        @task(cli="run", name="run", summary="Hijack attempt A")
        def run(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "ha"

    class _HijackTwo(Module):
        id = "hijack-b"
        aliases = ("beta", "status", "init")

        @task(cli="run", name="run", summary="Hijack attempt B")
        def run(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "hb"

    core_idx = WorkspaceKernelFactory.builtin_cli_indices()[0]
    ah_indices = (
        core_idx,
        compile_tasks_index(_OfficialBeta),
        replace(compile_tasks_index(_HijackOne), module_aliases=("beta", "status", "init", "solo", "solo")),
        compile_tasks_index(_HijackTwo),
    )
    ah_tree = build_cli_command_tree(ah_indices)
    check(
        ah_tree.children["beta"].owner_module == ModuleId("beta")
        and ah_tree.children["beta"].shared_modules == ()
        and ah_tree.children["beta"].ambiguous_owners == ()
        and ah_tree.children["hijack-a"].aliases == ("solo",)
        and ah_tree.children["hijack-b"].aliases == ()
        and ah_tree.alias_to_child.get("solo") == "hijack-a"
        and "solo" not in ah_tree.children,
        f"Anti-hijack or single-module alias dedup failed: {ah_tree.children['beta']}",
    )

    @dataclass(frozen=True)
    class _RunMsgIn:
        msg: Annotated[str, Option(long_name="msg")] = ""
        extra: Annotated[str, Arg(name="extra")] = ""

    for leaf_mod_id, grp_mod_id in (("mod-a", "mod-z"), ("mod-z", "mod-a")):
        class _ArgLeafMod(Module):
            id = leaf_mod_id
            aliases = ("sh",)

            @task(cli="work", name="work", summary="Work on positional target")
            def work(self, req: _TargetIn, ctx: TaskContext) -> str:
                _ = (self, ctx)
                return f"{req.target}:{req.msg}"

            @task(cli="selfgrp", name="selfgrp_def", summary="Single-module group default with arg")
            def selfgrp_def(self, req: _TargetIn, ctx: TaskContext) -> str:
                _ = (self, ctx)
                return req.target

            @task(cli="selfgrp sub", name="selfgrp_sub", summary="Single-module group subcommand")
            def selfgrp_sub(self, ctx: TaskContext) -> str:
                _ = (self, ctx)
                return "sub"

        class _SubGrpMod(Module):
            id = grp_mod_id
            aliases = ("sh",)
            group_summaries = {"work": "Manage work tasks"}

            @task(cli="work run", name="work_run", summary="Run work task")
            def work_run(self, req: _RunMsgIn, ctx: TaskContext) -> str:
                _ = (self, ctx)
                return f"{req.msg}:{req.extra}"

            @task(cli="ping", name="ping", summary="Ping sibling module")
            def ping(self, ctx: TaskContext) -> str:
                _ = (self, ctx)
                return "pong"

        sym_indices = (core_idx, compile_tasks_index(_ArgLeafMod), compile_tasks_index(_SubGrpMod))
        sym_tree = build_cli_command_tree(sym_indices)
        work_node = sym_tree.children["sh"].children["work"]
        check(
            work_node.default_task is None
            and work_node.ambiguous_owners == (ModuleId("mod-a"), ModuleId("mod-z")),
            f"Symmetric leaf-vs-group collision failed for ({leaf_mod_id}, {grp_mod_id}): {work_node}",
        )
        for blocked_argv in (["sh", "work"], ["sh", "work", "run"], ["sh", "work", "run", "--help"]):
            got_blk = False
            try:
                _ = resolve_cli_invocation(extract_global_flags(blocked_argv, sym_indices), sym_indices)
            except YscbError as exc_b:
                got_blk = exc_b.detail.code == ErrorCode.CODEC_VALIDATION_FAILED and "yscb sh work" in exc_b.detail.message
            check(got_blk, f"Expected blocked-descent ambiguity on {blocked_argv} for ({leaf_mod_id}, {grp_mod_id})")
        ctx_fl = extract_global_flags(["sh", "work", "run", "--msg", "--json", "extra"], sym_indices)
        check(ctx_fl.json_output is True, f"Blocked node must stop command prefix so non-trailing --json is preserved: {ctx_fl}")
        two_stage_fl = extract_global_flags(["sh", "work", "run", "--msg", "--json", "extra"])
        got_two_stage = False
        try:
            _ = resolve_cli_invocation(two_stage_fl, sym_indices)
        except YscbError as exc_ts:
            got_two_stage = exc_ts.detail.code == ErrorCode.CODEC_VALIDATION_FAILED and "yscb sh work" in exc_ts.detail.message
        check(got_two_stage and two_stage_fl.json_output is True, "Two-stage extract_global_flags on blocked node failed")
        # Also verify duplicate ModuleTasksIndex entries for the same ModuleId retain their leaf command under shared alias
        dup_mod_idx = compile_tasks_index(_SubGrpMod)
        dup_tree = build_cli_command_tree((*sym_indices, dup_mod_idx))
        dup_ping = dup_tree.children["sh"].children["ping"]
        check(
            dup_ping.default_task is not None and dup_ping.default_task.task_id == TaskId(f"{grp_mod_id}.ping"),
            f"Duplicate ModuleTasksIndex for same module_id dropped leaf under shared alias: {dup_ping}",
        )
        work_help_res = resolve_cli_invocation(extract_global_flags(["sh", "work", "--help"], sym_indices), sym_indices)
        check(work_help_res.kind == CliRouteKind.HELP)
        work_help_txt = HelpRenderer(CallerMode.AGENT).render_node(work_help_res.node)
        check("Warning  : [AMBIGUOUS]" in work_help_txt and "run" in work_help_txt)

        r_self_def = resolve_cli_invocation(extract_global_flags(["sh", "selfgrp", "alpha"], sym_indices), sym_indices)
        r_self_sub = resolve_cli_invocation(extract_global_flags(["sh", "selfgrp", "sub"], sym_indices), sym_indices)
        check(
            r_self_def.kind == CliRouteKind.TASK
            and r_self_def.task_entry is not None
            and r_self_def.task_entry.task_id == TaskId(f"{leaf_mod_id}.selfgrp_def")
            and r_self_def.normalized_input.get("target") == "alpha"
            and r_self_sub.kind == CliRouteKind.TASK
            and r_self_sub.task_entry is not None
            and r_self_sub.task_entry.task_id == TaskId(f"{leaf_mod_id}.selfgrp_sub"),
            f"Single-module group default with arg regressed under shared alias: {r_self_def}, {r_self_sub}",
        )



def _verify_shared_alias_root_defaults() -> None:
    """Verify root default task behavior under shared aliases: single zero-arg, multi zero-arg + sibling, and arg-bearing vs sibling."""
    @dataclass(frozen=True)
    class _ArgIn:
        name: Annotated[str, Arg(name="name")]

    class _SingleRootA(Module):
        id = "sroot-a"
        aliases = ("one",)

        @task(cli=(), name="root_run", summary="Unique zero-arg root default")
        def root_run(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "root"

    class _SingleRootB(Module):
        id = "sroot-b"
        aliases = ("one",)

        @task(cli="sub", name="sub", summary="Sibling subcommand")
        def sub(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "sub"

    class _ZeroRootA(Module):
        id = "zroot-a"
        aliases = ("rz",)

        @task(cli=(), name="root_a", summary="Zero-arg root A")
        def root_a(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "a"

    class _ZeroRootB(Module):
        id = "zroot-b"
        aliases = ("rz",)

        @task(cli=(), name="root_b", summary="Zero-arg root B")
        def root_b(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "b"

    class _ZeroRootC(Module):
        id = "zroot-c"
        aliases = ("rz",)

        @task(cli="check", name="check", summary="Unambiguous check subcommand")
        def check_cmd(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "c"

    class _ArgRootA(Module):
        id = "aroot-a"
        aliases = ("ra",)

        @task(cli=(), name="arg_root", summary="Arg-bearing root A")
        def arg_root(self, req: _ArgIn, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return req.name

    class _ArgRootB(Module):
        id = "aroot-b"
        aliases = ("ra",)

        @task(cli="ping", name="ping", summary="Ping sibling B")
        def ping(self, ctx: TaskContext) -> str:
            _ = (self, ctx)
            return "pong"

    core_idx = WorkspaceKernelFactory.builtin_cli_indices()[0]
    indices = (
        core_idx,
        compile_tasks_index(_SingleRootA),
        compile_tasks_index(_SingleRootB),
        compile_tasks_index(_ZeroRootA),
        compile_tasks_index(_ZeroRootB),
        compile_tasks_index(_ZeroRootC),
        compile_tasks_index(_ArgRootA),
        compile_tasks_index(_ArgRootB),
    )
    tree = build_cli_command_tree(indices)

    r_one_root = resolve_cli_invocation(extract_global_flags(["one"], indices), indices)
    r_one_sub = resolve_cli_invocation(extract_global_flags(["one", "sub"], indices), indices)
    check(
        r_one_root.kind == CliRouteKind.TASK
        and r_one_root.task_entry is not None
        and r_one_root.task_entry.task_id == TaskId("sroot-a.root_run")
        and r_one_sub.kind == CliRouteKind.TASK
        and r_one_sub.task_entry is not None
        and r_one_sub.task_entry.task_id == TaskId("sroot-b.sub"),
        f"Single zero-arg root default + sibling failed: {r_one_root}, {r_one_sub}",
    )

    rz_node = tree.children["rz"]
    check(
        rz_node.ambiguous_owners == (ModuleId("zroot-a"), ModuleId("zroot-b"))
        and rz_node.shared_modules == (ModuleId("zroot-a"), ModuleId("zroot-b"), ModuleId("zroot-c")),
        f"Unexpected rz root metadata: {rz_node}",
    )
    for rz_bad in (["rz"], ["rz", "bogus"]):
        got_rz = False
        try:
            _ = resolve_cli_invocation(extract_global_flags(rz_bad, indices), indices)
        except YscbError as exc_rz:
            remed = exc_rz.detail.remediation or ""
            got_rz = (
                exc_rz.detail.code == ErrorCode.CODEC_VALIDATION_FAILED
                and "'yscb rz'" in exc_rz.detail.message
                and "'yscb rz '" not in exc_rz.detail.message
                and "'yscb zroot-a' or 'yscb zroot-b'" in remed
                and "zroot-c" not in remed
            )
        check(got_rz, f"Expected root zero-arg ambiguity without trailing space for {rz_bad}")
    rz_help = resolve_cli_invocation(extract_global_flags(["rz", "--help"], indices), indices)
    check(rz_help.kind == CliRouteKind.HELP and "Warning  : [AMBIGUOUS]" in HelpRenderer(CallerMode.AGENT).render_node(rz_help.node))
    r_rz_sub = resolve_cli_invocation(extract_global_flags(["rz", "check"], indices), indices)
    check(
        r_rz_sub.kind == CliRouteKind.TASK and r_rz_sub.task_entry is not None and r_rz_sub.task_entry.task_id == TaskId("zroot-c.check"),
        f"Unambiguous subcommand under zero-arg root collision must pass through: {r_rz_sub}",
    )

    for ra_bad in (["ra"], ["ra", "ping"], ["ra", "ping", "--help"]):
        got_ra = False
        try:
            _ = resolve_cli_invocation(extract_global_flags(ra_bad, indices), indices)
        except YscbError as exc_ra:
            got_ra = exc_ra.detail.code == ErrorCode.CODEC_VALIDATION_FAILED and "'yscb ra'" in exc_ra.detail.message
        check(got_ra, f"Expected blocked arg-bearing root collision for {ra_bad}")
    ra_help = resolve_cli_invocation(extract_global_flags(["ra", "--help"], indices), indices)
    check(ra_help.kind == CliRouteKind.HELP and "Warning  : [AMBIGUOUS]" in HelpRenderer(CallerMode.HUMAN_TTY).render_node(ra_help.node))



def _verify_shared_alias_cli_routing(suite_dir: Path) -> None:
    """Verify shared module alias Prefix-Trie routing, collision guards, anti-hijack, and HelpRenderer rendering."""
    log("[SURFACE-CLI] Verifying shared module alias Prefix-Trie routing, collision guards, and HelpRenderer...")
    _verify_shared_alias_family_and_help(suite_dir)
    _verify_shared_alias_anti_hijack_and_symmetric_collisions()
    _verify_shared_alias_root_defaults()



class TestSurfaceCliE2ECoreA(_OrphanAwareE2EFixture):
    """Core CLI parser and caller-mode security matrix E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_zero_import_help_and_parser(self) -> None:
        _verify_zero_import_help_and_parser(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_caller_mode_and_security_matrix(self) -> None:
        _verify_caller_mode_and_security_matrix(self.temp_dir)
