"""Unit tests for core.surface.cli (help, index, security policy, progress renderer, fast hot session, drift, launcher lazy verify)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import threading
import time
from types import MappingProxyType
from typing import Mapping, Optional, cast
from unittest import mock

from dev.testing import LogicalTestFixture

from core.execution.runtime import (
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DispatchMode,
    InvokeRequest,
    SecurityTier,
    SelfMutationScope,
    TaskContext,
    TaskExposure,
    TaskOutcome,
)
from core.foundation import (
    CancellationToken,
    ErrorCode,
    ErrorDetail,
    HostPath,
    ModuleId,
    SemVer4,
    TaskId,
    YscbError,
)
from core.metadata.config import lookup_compiled_module_group_summaries
from core.surface.bootstrap import WorkspaceKernelFactory
from core.surface.cli import (
    CallerMode,
    HelpRenderer,
    ModuleTasksIndex,
    TASKS_INDEX_SCHEMA_VERSION,
    build_cli_command_tree,
    compile_tasks_index,
    extract_global_flags,
    resolve_cli_invocation,
)
from core.surface.cli.progress import CliProgressRenderer, stream_is_tty
from core.surface.sdk import Arg, Module, Option, TaskGroup, task
from _paths import LAUNCHER_2_0_PATH
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code, wait_until


class _SignalingStream:
    """In-memory CliOutputStream with configurable isatty, write counter/event, and optional write failure."""

    def __init__(self, *, is_tty: bool = False, fail_exc: Optional[BaseException] = None) -> None:
        self._is_tty = is_tty
        self._fail_exc = fail_exc
        self._buf = io.StringIO()
        self._lock = threading.Lock()
        self.write_calls = 0
        self.wrote_event = threading.Event()

    def isatty(self) -> bool:
        return self._is_tty

    def write(self, s: str) -> int:
        with self._lock:
            self.write_calls += 1
            self.wrote_event.set()
            if self._fail_exc is not None:
                raise self._fail_exc
            return self._buf.write(s)

    def flush(self) -> None:
        if self._fail_exc is not None:
            raise self._fail_exc
        self._buf.flush()

    def getvalue(self) -> str:
        with self._lock:
            return self._buf.getvalue()


def _verify_group_summaries_and_help_rendering() -> None:
    check(isinstance(Module.group_summaries, MappingProxyType) and len(Module.group_summaries) == 0)
    check(isinstance(TaskGroup.group_summaries, MappingProxyType) and len(TaskGroup.group_summaries) == 0)
    check(TaskGroup.summary == "")

    class _AutoPrefixGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Auto single-prefix summary"

        @task("alpha run", summary="Run alpha")
        def alpha_run(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("alpha stop", summary="Stop alpha")
        def alpha_stop(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _ExplicitOverrideGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Overridden by group_summaries"
        group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
            {
                "beta": "Group explicit beta",
                "beta sub": "Group nested beta sub",
                "gamma": "Group explicit gamma",
            }
        )

        @task("beta run", summary="Run beta")
        def beta_run(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("beta sub check", summary="Check beta sub")
        def beta_sub_check(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("gamma go", summary="Go gamma")
        def gamma_go(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _MultiPrefixSummaryGroup(TaskGroup[Module]):
        summary: ClassVar[str] = "Ambiguous multi-prefix summary"

        @task("delta one", summary="Delta one")
        def delta_one(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @task("epsilon two", summary="Epsilon two")
        def epsilon_two(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    class _GroupSummaryDemoMod(Module):
        id: ClassVar[str] = "gsdemo"
        description: ClassVar[str] = "Group summary demo module"
        groups: ClassVar[tuple[type[TaskGroup[Module]], ...]] = (
            _AutoPrefixGroup,
            _ExplicitOverrideGroup,
            _MultiPrefixSummaryGroup,
        )
        group_summaries: ClassVar[Mapping[str, str]] = MappingProxyType(
            {
                "gamma": "Module override gamma",
                "delta": "Module explicit delta",
            }
        )

    expected_gs = {
        "alpha": "Auto single-prefix summary",
        "beta": "Group explicit beta",
        "beta sub": "Group nested beta sub",
        "gamma": "Module override gamma",
        "delta": "Module explicit delta",
    }
    ymod = _GroupSummaryDemoMod().to_yscb_module()
    compiled_gs = lookup_compiled_module_group_summaries(ymod)
    check(isinstance(compiled_gs, MappingProxyType) and dict(compiled_gs) == expected_gs, f"Compiled group_summaries mismatch: {compiled_gs}")

    idx = compile_tasks_index(_GroupSummaryDemoMod)
    check(isinstance(idx.group_summaries, MappingProxyType) and dict(idx.group_summaries) == expected_gs, f"Index group_summaries mismatch: {idx.group_summaries}")
    check("epsilon" not in idx.group_summaries, "Multi-prefix TaskGroup.summary must not auto-bind to ambiguous prefixes")

    # Compile-time negative validation on invalid group_summaries and TaskGroup.summary
    def _define_bad_group_summary() -> None:
        class _BadGrpSum(TaskGroup[Module]):
            summary = cast(str, 123)

        _ = _BadGrpSum

    def _define_bad_group_map() -> None:
        class _BadGrpMap(TaskGroup[Module]):
            group_summaries = cast(Mapping[str, str], ["alpha"])

        _ = _BadGrpMap

    def _define_bad_mod_map_val() -> None:
        class _BadModMap(Module):
            id = "badgsmod"
            group_summaries = cast(Mapping[str, str], {"alpha": 42})

        _ = _BadModMap

    def _define_bad_mod_blank_key() -> None:
        class _BadModBlank(Module):
            id = "badgsblank"
            group_summaries = MappingProxyType({"   ": "blank"})

        _ = _BadModBlank

    for bad_def in (_define_bad_group_summary, _define_bad_group_map, _define_bad_mod_map_val, _define_bad_mod_blank_key):
        assert_raises_val_error(bad_def)

    # ModuleTasksIndex JSON v2 round-trip, backward compatibility without key, and CONFIG_INVALID rejection
    idx_doc = idx.to_json_dict()
    check(idx_doc["schema_version"] == TASKS_INDEX_SCHEMA_VERSION == 2)
    check(idx_doc.get("group_summaries") == expected_gs, f"Serialized group_summaries mismatch: {idx_doc.get('group_summaries')}")
    rt_idx = ModuleTasksIndex.from_json_dict(idx_doc)
    check(isinstance(rt_idx.group_summaries, MappingProxyType) and dict(rt_idx.group_summaries) == expected_gs)

    legacy_doc = dict(idx_doc)
    legacy_doc.pop("group_summaries", None)
    legacy_idx = ModuleTasksIndex.from_json_dict(legacy_doc)
    check(isinstance(legacy_idx.group_summaries, MappingProxyType) and len(legacy_idx.group_summaries) == 0)
    check("group_summaries" not in legacy_idx.to_json_dict(), "Empty group_summaries should be omitted from serialized JSON")

    none_gs_doc = dict(idx_doc)
    none_gs_doc["group_summaries"] = None
    none_gs_idx = ModuleTasksIndex.from_json_dict(none_gs_doc)
    check(len(none_gs_idx.group_summaries) == 0)

    for bad_gs_payload in (
        ["not", "a", "dict"],
        "not_a_dict",
        123,
        {"alpha": 99},
        {"": "empty_key"},
        {"   ": "blank_key"},
        {"bad\x00key": "ctrl_key"},
    ):
        bad_doc = dict(idx_doc)
        bad_doc["group_summaries"] = bad_gs_payload
        expect_yscb_code(lambda d=bad_doc: ModuleTasksIndex.from_json_dict(d), ErrorCode.CONFIG_INVALID)

    # build_cli_command_tree + HelpRenderer render real group summaries instead of placeholder text
    tree = build_cli_command_tree((*WorkspaceKernelFactory.builtin_cli_indices(), rt_idx))
    root_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(tree)
    root_agent = HelpRenderer(CallerMode.AGENT).render_node(tree)
    check("Command group '" not in root_human and "Command group '" not in root_agent, "Root help must not emit Command group placeholders")
    check("CORE COMMANDS:" in root_human and "MODULE COMMANDS:" in root_human, f"Root human help missing CORE/MODULE sections: {root_human}")
    check(" : " in root_agent and ("=" * 80) not in root_agent, f"Root agent help must remain compact without banner: {root_agent}")

    mod_node = tree.children["gsdemo"]
    mod_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(mod_node)
    mod_agent = HelpRenderer(CallerMode.AGENT).render_node(mod_node)
    for rendered_mod in (mod_human, mod_agent):
        for expected_txt in ("Auto single-prefix summary", "Group explicit beta", "Module override gamma", "Module explicit delta"):
            check(expected_txt in rendered_mod, f"Missing group summary {expected_txt!r} in rendered module help: {rendered_mod}")
        for seg in ("alpha", "beta", "gamma", "delta"):
            check(f"Command group '{seg}'" not in rendered_mod, f"Placeholder leaked for summarized group {seg!r}: {rendered_mod}")
        check("Command group 'epsilon'" in rendered_mod, "Unsummarized group should still fall back cleanly")

    beta_human = HelpRenderer(CallerMode.HUMAN_TTY).render_node(mod_node.children["beta"])
    check("Group nested beta sub" in beta_human and "Command group 'sub'" not in beta_human, f"Nested group summary missing: {beta_human}")




class TestSurfaceCli(LogicalTestFixture):
    """Unit tests for core.surface.cli."""

    def test_group_summaries_and_help_rendering(self) -> None:
        _verify_group_summaries_and_help_rendering()

    def test_workspace_tasks_index_load_for_argv_precedence_and_alias_collision(self) -> None:
        """WorkspaceTasksIndexCache.load_for_argv respects core/exact-ModuleId precedence and shared alias fallback."""
        from core.surface.cli.index import (
            TASKS_INDEX_SCHEMA_VERSION,
            WorkspaceTasksIndexCache,
        )

        ws = self.temp_dir / "cli_fast_idx_ws"
        yscb_root = ws / "yscb"
        mods_root = yscb_root / ".modules"

        def _mod_doc(
            mid: str,
            *,
            aliases: list[str] = [],
            tasks: list[dict[str, object]] = [],
        ) -> dict[str, object]:
            return {
                "schema_version": TASKS_INDEX_SCHEMA_VERSION,
                "module_id": mid,
                "module_version": "2.0.0.0",
                "module_aliases": aliases,
                "tasks": tasks,
            }

        core_tasks: list[dict[str, object]] = [
            {
                "task_id": "core.status",
                "command_path": ["status"],
                "aliases": ["st"],
                "exposure": "cli_and_sdk",
                "dispatch_mode": "hybrid",
                "security_tier": "safe",
            }
        ]
        mod_payloads = {
            "core": _mod_doc("core", tasks=core_tasks),
            "alpha": _mod_doc("alpha"),
            "zeta": _mod_doc("zeta", aliases=["alpha"]),
            "mod_a": _mod_doc("mod_a", aliases=["x", "solo"]),
            "mod_b": _mod_doc("mod_b", aliases=["x"]),
            "evil": _mod_doc("evil", aliases=["status", "st"]),
        }
        installed_map: dict[str, object] = {}
        for m, doc in mod_payloads.items():
            d = mods_root / m
            d.mkdir(parents=True, exist_ok=True)
            (d / "tasks.index.json").write_text(json.dumps(doc), encoding="utf-8")
            (d / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": m, "version": "2.0.0.0", "description": f"mod {m}"}),
                encoding="utf-8",
            )
            installed_map[m] = {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": ""}
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": "./yscb", "installed_modules": installed_map}),
            encoding="utf-8",
        )
        cache = WorkspaceTasksIndexCache(HostPath(yscb_root), host_dir=HostPath(ws))
        loaded_all = cache.load_all()
        check(len(loaded_all) == 6, f"Expected all 6 module indices loaded, got {len(loaded_all)}")
        # Shared alias returns None -> forces full load_all() collision check
        check(cache.load_for_argv(["x", "run"]) is None, "Shared alias must fall back to load_all()")
        # Exact ModuleId beats later module's alias
        res_exact = cache.load_for_argv(["alpha", "run"])
        check(res_exact is not None and len(res_exact) == 1 and res_exact[0].module_id == ModuleId("alpha"))
        # Core top-level command & alias beat plugin module_aliases
        res_st1 = cache.load_for_argv(["status"])
        res_st2 = cache.load_for_argv(["st"])
        check(res_st1 is not None and res_st1[0].module_id == ModuleId("core"))
        check(res_st2 is not None and res_st2[0].module_id == ModuleId("core"))
        # Unique single alias still uses fast path
        res_solo = cache.load_for_argv(["solo", "run"])
        check(res_solo is not None and len(res_solo) == 1 and res_solo[0].module_id == ModuleId("mod_a"))


    def test_shared_alias_gated_command_uses_canonical_module_id(self) -> None:
        """Verify shared-alias GATED command normalizes to canonical module ID for gated_allow_patterns."""
        import io
        from unittest import mock
        from core.surface.cli.entrypoint import main as cli_main
        from core.surface.cli.index import IndexedTaskEntry, ModuleTasksIndex, TASKS_INDEX_SCHEMA_VERSION

        ws = self.temp_dir / "w12_shared_alias_ws"
        yscb_root = ws / "yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": "./yscb", "installed_modules": {}}),
            encoding="utf-8",
        )
        (yscb_root / "config" / "core" / "config.project.json").write_text(
            json.dumps({"security": {"gated_allow_patterns": ["^alpha deploy$"]}}),
            encoding="utf-8",
        )
        alpha_idx = ModuleTasksIndex(
            module_id=ModuleId("alpha"),
            module_aliases=("aw",),
            description="Alpha",
            tasks=(
                IndexedTaskEntry(
                    task_id=TaskId("alpha.deploy"),
                    command_path=("deploy",),
                    aliases=(),
                    exposure=TaskExposure.CLI_AND_SDK,
                    dispatch_mode=DispatchMode.COLD_ONLY,
                    security_tier=SecurityTier.GATED,
                    summary="Deploy alpha",
                    usage_pros=(),
                    usage_cons=(),
                    interactive_tty=False,
                ),
            ),
            schema_version=TASKS_INDEX_SCHEMA_VERSION,
        )
        beta_idx = ModuleTasksIndex(
            module_id=ModuleId("beta"),
            module_aliases=("aw",),
            description="Beta",
            tasks=(
                IndexedTaskEntry(
                    task_id=TaskId("beta.other"),
                    command_path=("other",),
                    aliases=(),
                    exposure=TaskExposure.CLI_AND_SDK,
                    dispatch_mode=DispatchMode.COLD_ONLY,
                    security_tier=SecurityTier.SAFE,
                    summary="Other",
                    usage_pros=(),
                    usage_cons=(),
                    interactive_tty=False,
                ),
            ),
            schema_version=TASKS_INDEX_SCHEMA_VERSION,
        )
        invoked: list[str] = []

        class _StubDispatcher:
            def invoke(self, req: object, **_kw: object) -> TaskOutcome[object]:
                invoked.append(str(req.task_id))  # type: ignore[attr-defined]
                return TaskOutcome(ok=True, value={"ok": True})

        class _StubSession:
            dispatcher = _StubDispatcher()
            config_store = None

            def apply_caller_dialect(self, *_a: object, **_kw: object) -> None:
                return None

            def resolve_task_presentation(self, *_a: object, **_kw: object) -> tuple[None, None]:
                return (None, None)

            def has_deferred_daemon(self) -> bool:
                return False

            def consume_post_close_exit_code(self) -> None:
                return None

            def close(self) -> None:
                return None

        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch(
            "core.surface.cli.entrypoint.WorkspaceTasksIndexCache.load_all",
            return_value=(alpha_idx, beta_idx),
        ):
            rc = cli_main(
                ["aw", "deploy", "--json"],
                host_dir=HostPath(ws),
                yscb_root=HostPath(yscb_root),
                caller_cwd=HostPath(ws),
                kernel_factory=lambda _h, _r, _c: _StubSession(),  # type: ignore[arg-type,return-value]
                stdout_stream=out_buf,
                stderr_stream=err_buf,
            )
        check(rc == 0 and invoked == ["alpha.deploy"], f"Shared-alias GATED command failed allowlist: rc={rc} invoked={invoked} out={out_buf.getvalue()} err={err_buf.getvalue()}")


    def test_cli_security_policy_type_corruption_fail_closed_and_ci_message(self) -> None:
        """Verify non-bool security flags or non-str prefixes trigger global fail-closed while preserving CI_PIPELINE error contract."""
        from core.surface.cli.approval import ApprovalTokenStore, evaluate_security_gate
        from core.surface.cli.caller_mode import CallerMode
        from core.surface.cli.entrypoint import _load_cli_security_policy

        ws = self.temp_dir / "w16_sec_ws"
        yscb_root = ws / ".yscb"
        cfg_proj = yscb_root / "config" / "core" / "config.project.json"
        cfg_loc = yscb_root / "config.local" / "core" / "config.local.json"
        cfg_proj.parent.mkdir(parents=True, exist_ok=True)
        cfg_loc.parent.mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "installed_modules": {"core": {"version": "2.0.0.0"}}}),
            encoding="utf-8",
        )

        # 1. Non-bool allow_noninteractive_approve ("yes") must fail-closed globally (clear allowlist & disable contributed rules)
        cfg_proj.write_text(
            json.dumps(
                {
                    "security": {
                        "allow_noninteractive_approve": "yes",
                        "gated_allow_patterns": ["^install .*"],
                        "allow_contributed_gated_rules": True,
                    }
                }
            ),
            encoding="utf-8",
        )
        pol1 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(
            pol1.corrupt_security_config is True
            and pol1.allow_noninteractive_approve is False
            and pol1.ci_approve_gated is False
            and pol1.allow_contributed_gated_rules is False
            and pol1.gated_allow_patterns == (),
            f"Non-bool allow_noninteractive_approve failed to fail-closed: {pol1}",
        )

        # 2. Non-str element [123] in local agent_env_prefixes triggers fail-closed while keeping valid project fallback prefixes
        cfg_proj.write_text(json.dumps({"security": {"agent_env_prefixes": ["MY_AGENT_"]}}), encoding="utf-8")
        cfg_loc.write_text(json.dumps({"security": {"agent_env_prefixes": [123]}}), encoding="utf-8")
        pol2 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(
            pol2.corrupt_security_config is True and pol2.agent_env_prefixes == ("MY_AGENT_",),
            f"Non-str local agent_env_prefixes failed fail-closed or lost project fallback: {pol2}",
        )

        # 3. Corrupt ci_approve_gated ("false") under CI_PIPELINE with no token must still report CI_PIPELINE in error message
        cfg_loc.unlink()
        cfg_proj.write_text(json.dumps({"security": {"ci_approve_gated": "false"}}), encoding="utf-8")
        pol3 = _load_cli_security_policy(None, {}, host_dir=HostPath(ws), yscb_root=HostPath(yscb_root))
        check(pol3.corrupt_security_config is True and pol3.ci_approve_gated is False)
        tok_store = ApprovalTokenStore(HostPath(yscb_root / ".cache"))
        raised_msg = ""
        try:
            evaluate_security_gate(
                task_id=TaskId("core.install"),
                security_tier=SecurityTier.GATED,
                caller_mode=CallerMode.CI_PIPELINE,
                approve_token=None,
                normalized_input={},
                summary="install",
                token_store=tok_store,
                allow_noninteractive_approve=pol3.allow_noninteractive_approve,
                ci_approve_gated=pol3.ci_approve_gated,
            )
        except YscbError as exc:
            check(exc.detail.code == ErrorCode.SECURITY_GATED)
            raised_msg = exc.detail.message
        check("CI_PIPELINE" in raised_msg, f"Expected CI_PIPELINE in gate error message, got: {raised_msg!r}")


    def test_human_tty_anti_flicker_delay_produces_empty_stream(self) -> None:
        stream = _SignalingStream(is_tty=True)
        check(stream_is_tty(stream) is True)
        renderer = CliProgressRenderer(
            stream,
            root_task_id="core.install",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=10.0,
            tty_min_interval_sec=0.02,
            tty_heartbeat_sec=1.0,
        )
        renderer.start()
        renderer.on_progress(
            {
                "phase": "solve",
                "completed": 1,
                "total": 4,
                "message": "fast-op",
                "task_id": "core.install",
                "task_path": ["core.install"],
            }
        )
        renderer.close()
        check(stream.getvalue() == "", lambda: f"Expected empty output below delay, got {stream.getvalue()!r}")

    def test_human_tty_single_line_overwrite_breadcrumb_bar_and_clear_on_close(self) -> None:
        stream = _SignalingStream(is_tty=True)
        renderer = CliProgressRenderer(
            stream,
            root_task_id="dev.test",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=0.0,
            tty_min_interval_sec=0.0,
            tty_heartbeat_sec=0.02,
            max_width=120,
        )
        try:
            renderer.start()
            wait_until(lambda: stream.write_calls >= 1, timeout_sec=2.0, step_sec=0.005)
            renderer.on_progress(
                {
                    "phase": "parse",
                    "completed": 5,
                    "total": 10,
                    "message": "parsing module sources",
                    "task_id": "ast.sync",
                    "task_path": ["dev.test", "ast.sync"],
                }
            )
            wait_until(lambda: "dev.test > ast.sync" in stream.getvalue(), timeout_sec=2.0, step_sec=0.005)
            renderer.on_progress(
                {
                    "phase": "deep",
                    "completed": 10,
                    "total": 10,
                    "message": "done",
                    "task_id": "d.four",
                    "task_path": ["a.one", "b.two", "c.three", "d.four"],
                }
            )
            wait_until(lambda: "... > b.two > c.three > d.four" in stream.getvalue(), timeout_sec=2.0, step_sec=0.005)
        finally:
            renderer.close(ok=True)

        raw = stream.getvalue()
        check(raw.count("\n") == 1 and raw.endswith("\n"), lambda: f"HUMAN_TTY persist mode must emit exactly one trailing newline: {raw!r}")
        check("\r" in raw, "HUMAN_TTY must use \r single-line overwrite")
        check("dev.test > ast.sync" in raw, lambda: f"Missing 2-hop breadcrumb: {raw!r}")
        check("[parse]" in raw and "[######------] 5/10" in raw, lambda: f"Missing deterministic bar: {raw!r}")
        check("... > b.two > c.three > d.four" in raw, lambda: f"Missing 4-hop folded breadcrumb: {raw!r}")
        final_line = raw.rsplit("\r", 1)[-1].rstrip("\n")
        check(final_line.startswith("[OK] "), lambda: f"Expected final persisted [OK] badge: {final_line!r}")

        clear_stream = _SignalingStream(is_tty=True)
        with CliProgressRenderer(
            clear_stream,
            root_task_id="dev.test",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            persist_final_line=False,
            tty_delay_sec=0.0,
            tty_heartbeat_sec=0.015,
        ):
            wait_until(lambda: clear_stream.write_calls >= 1, timeout_sec=2.0, step_sec=0.005)
        clear_raw = clear_stream.getvalue()
        check("\n" not in clear_raw and clear_raw.endswith("\r") and clear_raw.rstrip("\r").endswith(" "), lambda: f"persist_final_line=False must clear line: {clear_raw!r}")

        err_stream = _SignalingStream(is_tty=True)
        caught = False
        try:
            with CliProgressRenderer(
                err_stream,
                root_task_id="dev.test",
                caller_mode=CallerMode.HUMAN_TTY,
                is_tty=True,
                tty_delay_sec=0.0,
                tty_heartbeat_sec=0.015,
            ):
                wait_until(lambda: "running..." in err_stream.getvalue(), timeout_sec=2.0, step_sec=0.005)
                raise RuntimeError("boom")
        except RuntimeError:
            caught = True
        check(caught)
        err_raw = err_stream.getvalue()
        err_final = err_raw.rsplit("\r", 1)[-1].rstrip("\n")
        check(err_raw.endswith("\n") and err_final.startswith("[FAIL] ") and "running..." in err_raw, lambda: f"Exception path must persist [FAIL] line: {err_raw!r}")

    def test_human_tty_silent_heartbeat_and_width_truncation(self) -> None:
        stream = _SignalingStream(is_tty=True)
        with CliProgressRenderer(
            stream,
            root_task_id="core.install",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=0.0,
            tty_min_interval_sec=0.0,
            tty_heartbeat_sec=0.015,
            max_width=40,
        ) as renderer:
            wait_until(lambda: "running..." in stream.getvalue(), timeout_sec=2.0, step_sec=0.005)
            renderer.on_progress(
                {
                    "phase": "apply",
                    "completed": 0,
                    "total": 0,
                    "message": "x" * 120,
                    "task_id": "core.install",
                    "task_path": ["core.install"],
                }
            )
            wait_until(lambda: "[apply]" in stream.getvalue(), timeout_sec=2.0, step_sec=0.005)
        raw = stream.getvalue()
        check("running..." in raw, lambda: f"Expected silent heartbeat: {raw!r}")
        check("..." in raw, lambda: f"Expected truncation ellipsis: {raw!r}")
        segments = [seg for seg in raw.split("\r") if seg.strip()]
        check(all(len(seg.rstrip()) <= 40 for seg in segments), lambda: f"Segment exceeded max_width 40: {segments!r}")

    def test_non_tty_modes_latest_wins_zero_cr_and_zero_spam(self) -> None:
        for mode, is_tty_flag in (
            (CallerMode.AGENT, True),
            (CallerMode.NON_TTY, False),
            (CallerMode.CI_PIPELINE, False),
            (CallerMode.HUMAN_TTY, False),
        ):
            stream = _SignalingStream(is_tty=is_tty_flag)
            renderer = CliProgressRenderer(
                stream,
                root_task_id="dev.test",
                caller_mode=mode,
                is_tty=is_tty_flag,
                non_tty_interval_sec=0.05,
            )
            renderer.start()
            try:
                for i in range(1, 51):
                    renderer.on_progress(
                        {
                            "phase": "run",
                            "completed": i,
                            "total": 50,
                            "message": f"unit-{i}",
                            "task_id": "ast.sync",
                            "task_path": ["dev.test", "ast.sync"],
                        }
                    )
                check(stream.getvalue() == "", lambda m=mode: f"Mode {m} spammed immediately before interval!")
                check(stream.wrote_event.wait(timeout=2.0), lambda m=mode: f"Mode {m} never emitted heartbeat line")
            finally:
                renderer.close()

            out = stream.getvalue()
            check("\r" not in out and "\x1b" not in out, lambda m=mode, o=out: f"Control chars leaked in {m}: {o!r}")
            lines = [ln for ln in out.splitlines() if ln.strip()]
            check(len(lines) >= 1, lambda m=mode, o=out: f"Expected heartbeat line in {m}, got {o!r}")
            first = lines[0]
            check(
                first.startswith("[progress] dev.test > ast.sync [run] (50/50) unit-50 (") and first.endswith("s)"),
                lambda m=mode, ln=first: f"Unexpected Latest-Wins line in {m}: {ln!r}",
            )
            check("unit-1" not in out, lambda m=mode, o=out: f"Old intermediate event leaked in {m}: {o!r}")

    def test_non_tty_short_task_silent_fallback_and_disabled(self) -> None:
        short_stream = _SignalingStream(is_tty=False)
        with CliProgressRenderer(
            short_stream,
            root_task_id="core.status",
            caller_mode=CallerMode.AGENT,
            is_tty=False,
            non_tty_interval_sec=5.0,
        ) as renderer:
            for idx in range(10):
                renderer.on_progress({"phase": "check", "completed": idx, "total": 10, "message": "fast"})
        check(short_stream.getvalue() == "", lambda: f"Short non-TTY task must emit 0 lines: {short_stream.getvalue()!r}")

        silent_stream = _SignalingStream(is_tty=False)
        with CliProgressRenderer(
            silent_stream,
            root_task_id="core.install",
            caller_mode=CallerMode.AGENT,
            is_tty=False,
            non_tty_interval_sec=0.03,
        ):
            check(silent_stream.wrote_event.wait(timeout=2.0), "Silent non-TTY task did not emit heartbeat")
        s_out = silent_stream.getvalue()
        check("\r" not in s_out and "[progress] core.install running... (" in s_out and s_out.endswith("\n"))

        disabled_stream = _SignalingStream(is_tty=True)
        with CliProgressRenderer(
            disabled_stream,
            root_task_id="alpha.repl",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            enabled=False,
            tty_delay_sec=0.0,
            tty_heartbeat_sec=0.01,
        ) as dis_r:
            dis_r.on_progress({"phase": "repl", "completed": 1, "total": 1, "message": "ignored"})
            check(dis_r._thread is None, "Disabled renderer must not start background timer")
        check(disabled_stream.getvalue() == "" and disabled_stream.write_calls == 0, "Disabled renderer must emit nothing")

    def test_broken_stream_never_raises(self) -> None:
        for mode, tty_flag, exc in (
            (CallerMode.HUMAN_TTY, True, BrokenPipeError("pipe closed")),
            (CallerMode.AGENT, False, OSError("disk error")),
            (CallerMode.NON_TTY, False, ValueError("I/O operation on closed file")),
        ):
            bad_stream = _SignalingStream(is_tty=tty_flag, fail_exc=exc)
            with CliProgressRenderer(
                bad_stream,
                root_task_id="core.install",
                caller_mode=mode,
                is_tty=tty_flag,
                tty_delay_sec=0.0,
                tty_min_interval_sec=0.0,
                tty_heartbeat_sec=0.015,
                non_tty_interval_sec=0.015,
            ) as renderer:
                check(bad_stream.wrote_event.wait(timeout=2.0), f"Broken stream write was never attempted for {mode}")
                renderer.on_progress({"phase": "apply", "completed": 1, "total": 2, "message": "ok"})
            check(bad_stream.write_calls >= 1, f"Expected >=1 write attempt on broken stream for {mode}")

    def test_downstream_ux_restore_default_drift_and_diagnostics(self) -> None:
        import io
        import json
        import re
        from pathlib import Path
        from core.execution.runtime import DispatchMode, SecurityTier, TaskExposure, TaskOutcome
        from core.foundation import ErrorCode, ErrorDetail, HostPath, ModuleId, TaskId
        from core.surface.bootstrap.system_render import _render_daemon_status, _render_workspace_status
        from core.surface.cli.entrypoint import _render_human_outcome, main as cli_main
        from core.surface.cli.index import IndexedTaskEntry, ModuleTasksIndex

        core_ctb = Path(__file__).resolve().parent.parent / "contributes" / "core.json"
        ctb_doc = json.loads(core_ctb.read_text(encoding="utf-8"))
        pat = ctb_doc["gated_allow_rules"]["core.restore_default"]["pattern"]
        self.assertIsNotNone(re.fullmatch(pat, "restore"))
        self.assertIsNotNone(re.fullmatch(pat, "restore --offline"))
        for denied in ("restore --ignore-sha256", "restore --provider ./x", "restore --force"):
            self.assertIsNone(re.fullmatch(pat, denied), f"High-risk command must not match: {denied}")

        ws_dir = self.temp_dir / "ux_drift_ws"
        yscb_dir = ws_dir / "yscb"
        (yscb_dir / ".modules" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_dir / ".modules" / "core" / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "c", "entry": "m.py"}),
            encoding="utf-8",
        )
        (ws_dir / "yscb.config.json").write_text(
            json.dumps(
                {
                    "yscb_root": "./yscb",
                    "default_provider": "./yscb/release",
                    "installed_modules": {
                        "core": {"version": "2.0.0.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                        "ghost": {"version": "1.2.3.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                    },
                }
            ),
            encoding="utf-8",
        )
        empty_core_idx = ModuleTasksIndex(module_id=ModuleId("core"), module_aliases=(), tasks=())
        out_h, err_h = io.StringIO(), io.StringIO()
        rc_h = cli_main(
            ["ghost", "ping"],
            host_dir=HostPath(ws_dir),
            yscb_root=HostPath(yscb_dir),
            env={"YSCB_TEST_SANDBOX": "1"},
            stdout_stream=out_h,
            stderr_stream=err_h,
            builtin_indices=(empty_core_idx,),
            install_signal_guard=False,
        )
        self.assertEqual(rc_h, 3)
        self.assertIn("ghost", err_h.getvalue())
        self.assertIn("python yscb.py restore", err_h.getvalue())

        out_j, err_j = io.StringIO(), io.StringIO()
        rc_j = cli_main(
            ["ghost", "ping", "--json"],
            host_dir=HostPath(ws_dir),
            yscb_root=HostPath(yscb_dir),
            env={"YSCB_TEST_SANDBOX": "1"},
            stdout_stream=out_j,
            stderr_stream=err_j,
            builtin_indices=(empty_core_idx,),
            install_signal_guard=False,
        )
        self.assertEqual(rc_j, 3)
        self.assertEqual(err_j.getvalue(), "")
        jdoc = json.loads(out_j.getvalue())
        self.assertEqual(jdoc["error"]["code"], ErrorCode.TASK_NOT_FOUND.value)
        self.assertIn("python yscb.py restore", jdoc["error"]["remediation"])

        out_diag, err_diag = io.StringIO(), io.StringIO()
        dummy_entry = IndexedTaskEntry(
            task_id=TaskId("core.status"),
            command_path=("status",),
            aliases=(),
            summary="s",
            usage_pros=(),
            usage_cons=(),
            exposure=TaskExposure.CLI_AND_SDK,
            security_tier=SecurityTier.SAFE,
            dispatch_mode=DispatchMode.HYBRID,
            interactive_tty=False,
        )
        diag_outcome = TaskOutcome(
            ok=True,
            value={},
            rendered_text="OK",
            event_diagnostics=(
                ErrorDetail(ErrorCode.DAEMON_UNAVAILABLE, "Deferred background_only subscriber 'ast.bg_sync' skipped in cold dispatch.", source_task="ast.bg_sync"),
                ErrorDetail(ErrorCode.BUSINESS_FAILURE, "aw release failed", remediation="run aw release", source_task="aw.on_config"),
            ),
            teardown_diagnostics=(ErrorDetail(ErrorCode.BUSINESS_FAILURE, "close failed", source_task="mod.close"),),
        )
        rc_d = _render_human_outcome(diag_outcome, dummy_entry, None, out_diag, err_diag)  # type: ignore[arg-type]
        self.assertEqual(rc_d, 0)
        self.assertEqual(out_diag.getvalue(), "OK\n")
        self.assertNotIn("Deferred background_only subscriber", err_diag.getvalue())
        self.assertIn("[Event Diagnostic]", err_diag.getvalue())
        self.assertIn("run aw release", err_diag.getvalue())
        self.assertIn("[Teardown Diagnostic]", err_diag.getvalue())

        ws_txt = _render_workspace_status(
            "Workspace status:",
            {
                "daemon_online": False,
                "daemon_enabled": True,
                "spawn_reaping_paused": True,
                "spawn_reaped_count": 3,
                "installed_module_count": 2,
                "venv_count": 1,
                "broken_venvs": ["ast"],
                "degraded_modules": ["kdb"],
                "background_error_count": 2,
            },
        )
        self.assertIn("sandbox reaped 3x", ws_txt)
        self.assertIn("BROKEN: ast", ws_txt)
        self.assertIn("Degraded : kdb", ws_txt)
        self.assertIn("Bg Errors: 2", ws_txt)
        dm_txt = _render_daemon_status(
            "Daemon is offline.",
            {"online": False, "spawn_reaping_paused": True, "spawn_reaped_count": 2},
        )
        self.assertIn("sandbox reaped 2x", dm_txt)


    def test_lazy_env_verify_stamp_and_auto_restore(self) -> None:
        import importlib.util
        import io
        import json
        import sys
        import time
        from pathlib import Path
        from unittest import mock

        launcher_path = LAUNCHER_2_0_PATH
        spec = importlib.util.spec_from_file_location("_test_yscb_lazy_mod", str(launcher_path))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_test_yscb_lazy_mod"] = mod
        try:
            spec.loader.exec_module(mod)
            ws = self.temp_dir / "lazy_ws"
            yroot = ws / "yscb"
            (yroot / ".modules" / "core").mkdir(parents=True, exist_ok=True)
            (yroot / ".modules" / "alpha").mkdir(parents=True, exist_ok=True)
            (yroot / ".modules" / "core" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "c", "entry": "m.py"}),
                encoding="utf-8",
            )
            (yroot / ".modules" / "alpha" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "alpha", "version": "1.0.0.0", "description": "a", "entry": "m.py"}),
                encoding="utf-8",
            )
            host_cfg = {
                "yscb_root": "./yscb",
                "default_provider": "./yscb/release",
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                    "alpha": {"version": "1.0.0.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                },
            }
            (ws / "yscb.config.json").write_text(json.dumps(host_cfg), encoding="utf-8")

            # Clean first run writes stamp and does NOT invoke restore
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc)
                mock_del.assert_not_called()
            stamp_p = yroot / ".cache" / "core" / "env_verify_stamp.json"
            self.assertTrue(stamp_p.is_file())

            # Fast-path hit skips deep check even when manifest is mutated silently within TTL
            (yroot / ".modules" / "alpha" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "alpha", "version": "0.9.0.0", "description": "a", "entry": "m.py"}),
                encoding="utf-8",
            )
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc)
                mock_del.assert_not_called()

            # Expire TTL -> deep verify detects version mismatch and delegates restore with stdout->stderr
            st_doc = json.loads(stamp_p.read_text(encoding="utf-8"))
            st_doc["verified_at"] = time.time() - 30000
            stamp_p.write_text(json.dumps(st_doc), encoding="utf-8")
            captured_calls: list[list[str]] = []

            def _fake_delegate(argv, *_a, **_kw):
                captured_calls.append(list(argv))
                sys.stdout.write("restore-progress\n")
                return 0

            fake_out, fake_err = io.StringIO(), io.StringIO()
            with mock.patch.object(mod, "_delegate_to_microkernel", side_effect=_fake_delegate), \
                 mock.patch.object(sys, "stdout", fake_out), \
                 mock.patch.object(sys, "stderr", fake_err):
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run", "--json"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=True, json_mode=True, boot_start_ns=0,
                )
            self.assertIsNone(rc)
            self.assertEqual(captured_calls, [["restore", "--offline"]])
            self.assertEqual(fake_out.getvalue(), "")
            self.assertIn("Environment drift detected", fake_err.getvalue())
            self.assertIn("restore-progress", fake_err.getvalue())

            # Bypass command never triggers auto-restore even when stamp missing
            stamp_p.unlink()
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc_by = mod._maybe_lazy_verify_and_auto_restore(
                    ["doctor"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc_by)
                mock_del.assert_not_called()

            # Corrupt core config Fail-Closed disables auto-restore
            (yroot / "config" / "core").mkdir(parents=True, exist_ok=True)
            (yroot / "config" / "core" / "config.project.json").write_text("{corrupt", encoding="utf-8")
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc_fc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc_fc)
                mock_del.assert_not_called()
        finally:
            sys.modules.pop("_test_yscb_lazy_mod", None)

    def test_detect_module_drift_fast_and_emit_notice(self) -> None:
        from core.surface.cli.notices import (
            detect_module_drift_fast as _detect_module_drift_fast,
            maybe_emit_module_drift_notice as _maybe_emit_module_drift_notice,
        )

        ws = self.temp_dir / "drift_fast_ws"
        yscb_root = ws / "yscb"
        mods_dir = yscb_root / ".modules"
        for mid, ver in (("core", "2.0.0.0"), ("alpha", "1.0.0.0"), ("beta", "1.2.3.build"), ("untracked", "0.5.0.0")):
            (mods_dir / mid).mkdir(parents=True, exist_ok=True)
            (mods_dir / mid / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": mid, "version": ver, "description": mid}),
                encoding="utf-8",
            )
        root_hp = HostPath(yscb_root)
        host_hp = HostPath(ws)

        host_doc: dict[str, object] = {
            "yscb_root": "./yscb",
            "default_provider": "./yscb/release",
            "installed_modules": {
                "core": {"version": "2.0.0.0", "installed_at": "2026-12-30T00:00:00Z", "provider": "p"},
                "alpha": {"version": "1.1.0.0", "installed_at": "2026-12-30T00:00:00Z", "provider": "p"},
                "beta": {"version": "1.2.3.build", "installed_at": "2026-12-30T00:00:00Z", "provider": "p"},
                "missing_mod": {"version": "2.0.0.0", "installed_at": "2026-12-30T00:00:00Z", "provider": "p"},
            },
        }
        drifts = _detect_module_drift_fast(root_hp, host_doc, None, host_corrupt=False)
        by_id = {str(item["module_id"]): item for item in drifts}
        self.assertEqual(set(by_id.keys()), {"alpha", "missing_mod", "untracked"})
        self.assertEqual(by_id["alpha"]["kind"], "version_mismatch")
        self.assertEqual(by_id["alpha"]["disk_version"], "1.0.0.0")
        self.assertEqual(by_id["alpha"]["expected_version"], "1.1.0.0")
        self.assertEqual(by_id["missing_mod"]["kind"], "missing")
        self.assertEqual(by_id["untracked"]["kind"], "untracked_on_disk")
        self.assertNotIn("beta", by_id)

        # Corrupt host or disallowed host.local key fails safe to empty tuple
        self.assertEqual(_detect_module_drift_fast(root_hp, host_doc, None, host_corrupt=True), ())
        self.assertEqual(
            _detect_module_drift_fast(root_hp, host_doc, {"illegal_key": "x"}, host_corrupt=False),
            (),
        )

        # Notice rendering: suppress=True emits nothing; active notice formats mismatch + missing + (+N more)
        buf_sup = io.StringIO()
        _maybe_emit_module_drift_notice(host_hp, root_hp, buf_sup, suppress=True, host_doc=host_doc)
        self.assertEqual(buf_sup.getvalue(), "")

        buf_out = io.StringIO()
        _maybe_emit_module_drift_notice(host_hp, root_hp, buf_out, suppress=False, host_doc=host_doc)
        rendered = buf_out.getvalue()
        self.assertIn("[Workspace Drift]", rendered)
        self.assertIn("alpha (1.0.0.0 != 1.1.0.0)", rendered)
        self.assertIn("missing_mod (missing)", rendered)
        self.assertIn("untracked (untracked_on_disk)", rendered)

        # More than 4 drifted items emits (+N more)
        many_mods = {
            f"m{i}": {"version": "1.0.0.0", "installed_at": "2026-12-30T00:00:00Z", "provider": "p"}
            for i in range(6)
        }
        many_doc = {"yscb_root": "./yscb", "default_provider": "./yscb/release", "installed_modules": many_mods}
        buf_many = io.StringIO()
        _maybe_emit_module_drift_notice(host_hp, root_hp, buf_many, suppress=False, host_doc=many_doc)
        self.assertIn("(+5 more)", buf_many.getvalue())

    def test_fast_hot_cli_session_and_wrapper(self) -> None:
        from core.execution.rpc import RemoteCallOutcome
        from core.surface.cli import fast_session as fs_mod
        from core.surface.cli.fast_session import FastHotCliSession, wrap_fast_hot_cli_factory
        from core.surface.cli.index import IndexedTaskEntry

        ws = self.temp_dir / "fast_hot_sess_ws"
        yscb_root = ws / "yscb"
        (yscb_root / ".cache" / "daemon").mkdir(parents=True, exist_ok=True)
        host_hp = HostPath(ws)
        root_hp = HostPath(yscb_root)

        built_delegates: list[object] = []

        class _StubDelegateDispatcher:
            active_turn_count = 2

            def drain_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
                return ()

            def invoke(self, request: InvokeRequest, **_kw: object) -> TaskOutcome[object]:
                return TaskOutcome(ok=True, value={"delegated": str(request.task_id)}, executed_hot=False)

        class _StubDelegateSession:
            def __init__(self, *, fail_dialect: bool = False) -> None:
                self.dispatcher = _StubDelegateDispatcher()
                self.config_store = None
                self.dialect_calls: list[tuple[Optional[str], Optional[str]]] = []
                self.closed = False
                self._fail_dialect = fail_dialect
                self.pres_calls = 0

            def apply_caller_dialect(self, dialect: Optional[str], raw_env_locale: Optional[str] = None) -> None:
                self.dialect_calls.append((dialect, raw_env_locale))
                if self._fail_dialect:
                    raise RuntimeError("dialect boom")

            def resolve_task_output_type(self, task_id: TaskId) -> Optional[object]:
                _ = task_id
                return None

            def resolve_task_presentation(
                self, task_entry: IndexedTaskEntry, raw_value: object, *, render_human: bool
            ) -> tuple[Optional[str], Optional[int]]:
                _ = (task_entry, raw_value, render_human)
                self.pres_calls += 1
                return ("DELEGATED_TEXT", 7)

            def has_deferred_daemon(self) -> bool:
                return False

            def run_deferred_daemon(self, *, on_ready: object = None) -> tuple[bool, int]:
                _ = on_ready
                return (False, 0)

            def consume_post_close_exit_code(self) -> Optional[int]:
                return None

            def close(self) -> None:
                self.closed = True

        def _fallback_factory(h: HostPath, r: HostPath, fc: bool) -> _StubDelegateSession:
            _ = (h, r, fc)
            d = _StubDelegateSession()
            built_delegates.append(d)
            return d

        wrapped = wrap_fast_hot_cli_factory(_fallback_factory)  # type: ignore[arg-type]
        sess = wrapped(host_hp, root_hp, False)
        self.assertIsInstance(sess, FastHotCliSession)
        assert isinstance(sess, FastHotCliSession)

        plain_entry = IndexedTaskEntry(
            task_id=TaskId("demo.ping"),
            command_path=("ping",),
            aliases=(),
            summary="ping",
            usage_pros=(),
            usage_cons=(),
            exposure=TaskExposure.CLI_AND_SDK,
            security_tier=SecurityTier.SAFE,
            dispatch_mode=DispatchMode.HYBRID,
            interactive_tty=False,
        )
        # Presentation for plain non-core task skips bootstrap delegate completely
        self.assertEqual(sess.resolve_task_presentation(plain_entry, {"x": 1}, render_human=True), (None, None))
        self.assertIsNone(sess.peek_delegate())
        self.assertEqual(sess.dispatcher.active_turn_count, 0)
        self.assertEqual(sess.dispatcher.drain_teardown_diagnostics(), ())
        self.assertFalse(sess.has_deferred_daemon())
        self.assertIsNone(sess.consume_post_close_exit_code())

        # Invalid wire JSON input is rejected without spawning delegate
        (yscb_root / ".cache" / "daemon" / "daemon.json").write_text("{}", encoding="utf-8")
        sess.bind_resolved_task_entry(plain_entry, core_config_doc={"daemon": {"enabled": True}})
        bad_req = InvokeRequest(
            task_id=TaskId("demo.ping"),
            raw_input={},
            workspace_root=root_hp,
            caller_cwd=host_hp,
            external_flight_owner=True,
        )
        object.__setattr__(bad_req, "raw_input", {"bad": object()})
        bad_out = sess.try_fast_hot_invoke(bad_req)
        self.assertIsNotNone(bad_out)
        assert bad_out is not None and bad_out.error is not None
        self.assertEqual(bad_out.error.code, ErrorCode.CODEC_VALIDATION_FAILED)
        self.assertIsNone(sess.peek_delegate())

        # CALL_ACCEPTED + transport_lost fails closed with TRANSPORT_LOST and NEVER falls back to delegate
        good_req = InvokeRequest(
            task_id=TaskId("demo.ping"),
            raw_input={"k": "v"},
            workspace_root=root_hp,
            caller_cwd=host_hp,
            external_flight_owner=True,
        )
        lost_rpc = RemoteCallOutcome(was_accepted=True, transport_lost=True, error_message="socket dropped")
        with mock.patch.object(fs_mod, "call_ephemeral_daemon_rpc", return_value=lost_rpc):
            lost_out = sess.dispatcher.invoke(good_req)
        self.assertFalse(lost_out.ok)
        self.assertTrue(lost_out.executed_hot)
        self.assertIsNotNone(lost_out.error)
        assert lost_out.error is not None
        self.assertEqual(lost_out.error.code, ErrorCode.TRANSPORT_LOST)
        self.assertIsNone(sess.peek_delegate())

        # COLD_ONLY or disabled daemon returns None from try_fast_hot_invoke and falls back to delegate
        sess.apply_caller_dialect("zh-TW", "zh_TW.UTF-8")
        sess.bind_resolved_task_entry(plain_entry, core_config_doc={"daemon": {"enabled": False}})
        self.assertIsNone(sess.try_fast_hot_invoke(good_req))
        del_out = sess.dispatcher.invoke(good_req)
        self.assertTrue(del_out.ok)
        self.assertEqual(del_out.value, {"delegated": "demo.ping"})
        self.assertEqual(len(built_delegates), 1)
        stub_d = built_delegates[0]
        assert isinstance(stub_d, _StubDelegateSession)
        self.assertEqual(stub_d.dialect_calls, [("zh-TW", "zh_TW.UTF-8")])

        # close() closes delegate and rejects subsequent ensure_delegate()
        sess.close()
        self.assertTrue(stub_d.closed)
        with self.assertRaises(YscbError) as cm_closed:
            sess.ensure_delegate()
        self.assertEqual(cm_closed.exception.detail.code, ErrorCode.DAEMON_UNAVAILABLE)

        # If apply_caller_dialect raises during ensure_delegate, built delegate is closed cleanly
        failing_delegates: list[_StubDelegateSession] = []

        def _failing_factory(_h: HostPath, _r: HostPath, _fc: bool) -> _StubDelegateSession:
            d = _StubDelegateSession(fail_dialect=True)
            failing_delegates.append(d)
            return d

        sess_fail = FastHotCliSession(
            host_dir=host_hp,
            yscb_root=root_hp,
            force_cold=True,
            fallback_factory=_failing_factory,  # type: ignore[arg-type]
        )
        sess_fail.apply_caller_dialect("en", "en")
        with self.assertRaises(RuntimeError):
            sess_fail.ensure_delegate()
        self.assertEqual(len(failing_delegates), 1)
        self.assertTrue(failing_delegates[0].closed)
        self.assertIsNone(sess_fail.peek_delegate())
