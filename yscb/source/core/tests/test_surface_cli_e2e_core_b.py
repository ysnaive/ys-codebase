"""Surface CLI & yscb.py launcher E2E suite (bootstrapper security & regressions - part B)."""

from __future__ import annotations

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import (
    _verify_gated_allow_rules_and_canonical_cli,
    _verify_hot_sdk_sync_and_boundary_hardening,
    _verify_surface_convergence_regressions,
    _verify_uri_scheme_provenance_and_bootstrap_edges,
    _verify_yscb_bootstrapper_security_and_mirror_fallback,
)


class TestSurfaceCliE2ECoreB(LogicalTestFixture):
    """Bootstrapper security, mirror fallback, hot SDK sync, and convergence E2E checks."""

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

    @e2e_test
    @test_timeout(240_000)
    def test_surface_convergence_regressions(self) -> None:
        _verify_surface_convergence_regressions(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_gated_allow_rules_and_canonical_cli(self) -> None:
        _verify_gated_allow_rules_and_canonical_cli(self.temp_dir)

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

    def test_health_checks_extension_and_doctor_two_phase(self) -> None:
        from core.foundation import HealthCheckInput, HealthCheckItem, HealthCheckResult, HostPath, ModuleId, SemVer4
        from core.metadata.contributes import ContributesAggregator, core_builtin_extension_points
        from core.metadata.config import ModuleManifest
        from core.surface.bootstrap.system_render import format_system_result_text
        from core.surface.sdk import (
            HealthCheckInput as SdkHcIn,
            HealthCheckItem as SdkHcItem,
            HealthCheckResult as SdkHcOut,
        )
        import core.surface.sdk as sdk_main
        import core.surface.sdk.advanced as sdk_adv
        import json

        # SDK disjointness & pure Domain 1 identity
        self.assertIs(HealthCheckInput, SdkHcIn)
        self.assertIs(HealthCheckItem, SdkHcItem)
        self.assertIs(HealthCheckResult, SdkHcOut)
        self.assertEqual(set(sdk_main.__all__) & set(sdk_adv.__all__), set())

        # Validation of HealthCheck* DTOs
        item = HealthCheckItem(code="STALE", severity="warn", message="index stale", remediation_cmd="python yscb.py ast sync")
        res = HealthCheckResult(status="warn", summary="1 warning", items=(item,))
        self.assertEqual(res.items[0].remediation_cmd, "python yscb.py ast sync")
        with self.assertRaises(ValueError):
            HealthCheckItem(code="BAD", severity="fatal", message="nope")

        # 5th builtin extension point validates donor ownership & timeout bounds
        ws_dir = self.temp_dir / "hc_ws"
        yscb_dir = ws_dir / "yscb"
        mod_a = yscb_dir / ".modules" / "alpha"
        (mod_a / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_a / "contributes" / "core.json").write_text(
            json.dumps(
                {
                    "health_checks": {
                        "good": {"task_id": "alpha.hc", "label": "Alpha Health", "supports_remote": False, "timeout_sec": 3.0},
                        "cross_mod": {"task_id": "beta.hc", "label": "Illegal Cross"},
                        "bad_timeout": {"task_id": "alpha.hc2", "timeout_sec": 999.0},
                    }
                }
            ),
            encoding="utf-8",
        )
        mf_core = ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="c", entry="m.py")
        mf_alpha = ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("1.0.0.0"), description="a", entry="m.py")
        agg = ContributesAggregator(
            yscb_root=HostPath(yscb_dir),
            manifests=(mf_core, mf_alpha),
            live_specs={ModuleId("core"): core_builtin_extension_points()},
        )
        core_agg = agg.aggregate(ModuleId("core"), strict=False)
        hc_bucket = core_agg.raw_merged["health_checks"]["alpha"]
        self.assertIn("good", hc_bucket)
        self.assertNotIn("cross_mod", hc_bucket)
        self.assertNotIn("bad_timeout", hc_bucket)
        self.assertTrue(any("must belong to donor module" in iss.message for iss in core_agg.warnings))
        self.assertTrue(any("timeout_sec" in iss.message for iss in core_agg.warnings))

        # Doctor renderer output
        rendered = format_system_result_text(
            "Workspace doctor report:",
            {
                "overall_status": "warn",
                "core_checks": [{"code": "DAEMON_SPAWN_PAUSED", "severity": "warn", "message": "paused"}],
                "module_checks": [
                    {
                        "module": "alpha",
                        "check": "good",
                        "label": "Alpha Health",
                        "status": "warn",
                        "summary": "needs sync",
                        "items": [{"code": "STALE", "severity": "warn", "message": "stale"}],
                    }
                ],
                "recommended_fixes": ["python yscb.py daemon start", "python yscb.py alpha sync"],
            },
        )
        self.assertIn("[WARN]", rendered)
        self.assertIn("Alpha Health", rendered)
        self.assertIn("$ python yscb.py alpha sync", rendered)
