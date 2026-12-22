"""Dev 2.0 `dev.testing` toolkit (3-axis declarations, gates, fixtures, assertions) self-hosted tests."""

from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import sys
import time
import unittest

from core.surface.sdk import ErrorCode, TaskOutcome, YscbError
from core.surface.sdk.advanced import ErrorDetail

from dev.testing import (
    DEFAULT_STRESS_TIMEOUT_MS,
    DEFAULT_TEST_TIMEOUT_MS,
    CliRunResult,
    LogicalTestFixture,
    PerformanceAssert,
    SandboxSecurityError,
    StressTestGuard,
    TestKind,
    TestRequirement,
    TestRequirementGate,
    WORKER_CONTEXT_ENV_KEY,
    WorkspaceTestFixture,
    assert_cli_fail,
    assert_cli_ok,
    assert_dataclass_equal,
    assert_outcome_error,
    assert_outcome_ok,
    assert_raises_yscb_error,
    assert_yscb_error,
    contract_test,
    e2e_test,
    logical_test,
    manual_test,
    non_parallelizable,
    parametrize,
    perf_test,
    requires,
    resolve_test_metadata,
    stress_test,
    test_timeout,
)


@dataclass(frozen=True, slots=True)
class _SampleDto:
    name: str
    count: int


class TestTestingKitDeclarationsAndAssertions(LogicalTestFixture):
    """Verify 3-axis metadata resolution, MRO/wrapper inheritance, gates, guards, and assertions."""

    def test_three_axis_metadata_mro_precedence_and_auto_serial(self) -> None:
        @requires(TestRequirement.WORKSPACE)
        @test_timeout(12000)
        class _BaseCase(LogicalTestFixture):
            pass

        class _SubCase(_BaseCase):
            @logical_test
            def test_default_inherits_class_timeout(self) -> None:
                pass

            @stress_test(timeout_ms=45000)
            def test_stress_overrides_class_timeout(self) -> None:
                pass

            @test_timeout(5000)
            @stress_test(timeout_ms=45000)
            def test_method_timeout_wins_over_stress(self) -> None:
                pass

            @test_timeout(0)
            def test_zero_disables_timeout(self) -> None:
                pass

            @e2e_test
            @requires(TestRequirement.CLEAN_ROOM)
            def test_clean_room_auto_serial(self) -> None:
                pass

            @non_parallelizable
            @contract_test
            def test_explicit_non_parallel(self) -> None:
                pass

            @perf_test
            def test_perf_auto_serial(self) -> None:
                pass

            @manual_test
            def test_manual_auto_serial(self) -> None:
                pass

        m_def = resolve_test_metadata(_SubCase, "test_default_inherits_class_timeout")
        self.assertEqual(m_def.kind, TestKind.LOGICAL)
        self.assertEqual(m_def.timeout_ms, 12000)
        self.assertIn(TestRequirement.WORKSPACE, m_def.requirements)
        self.assertFalse(m_def.non_parallelizable)

        m_st = resolve_test_metadata(_SubCase, "test_stress_overrides_class_timeout")
        self.assertEqual(m_st.kind, TestKind.STRESS)
        self.assertEqual(m_st.timeout_ms, 45000)
        self.assertTrue(m_st.non_parallelizable)

        m_mt = resolve_test_metadata(_SubCase, "test_method_timeout_wins_over_stress")
        self.assertEqual(m_mt.timeout_ms, 5000)

        m_zero = resolve_test_metadata(_SubCase, "test_zero_disables_timeout")
        self.assertEqual(m_zero.timeout_ms, 0)

        m_cr = resolve_test_metadata(_SubCase, "test_clean_room_auto_serial")
        self.assertTrue(m_cr.non_parallelizable)
        self.assertIn(TestRequirement.CLEAN_ROOM, m_cr.requirements)

        self.assertTrue(resolve_test_metadata(_SubCase, "test_explicit_non_parallel").non_parallelizable)
        self.assertTrue(resolve_test_metadata(_SubCase, "test_perf_auto_serial").non_parallelizable)
        self.assertTrue(resolve_test_metadata(_SubCase, "test_manual_auto_serial").non_parallelizable)
        self.assertEqual(DEFAULT_TEST_TIMEOUT_MS, 30_000)
        self.assertEqual(DEFAULT_STRESS_TIMEOUT_MS, 60_000)

    def test_requirement_gate_conflict_fail_vs_missing_capability_skip(self) -> None:
        @logical_test
        @requires(TestRequirement.NETWORK)
        class _BadLogical(LogicalTestFixture):
            def test_x(self) -> None:
                pass

        bad_meta = resolve_test_metadata(_BadLogical, "test_x")
        bad_status, bad_reason = TestRequirementGate.evaluate(bad_meta, network_enabled=False)
        self.assertEqual(bad_status, "FAIL")
        self.assertIn("NETWORK", bad_reason)

        @e2e_test
        @requires(TestRequirement.NETWORK)
        class _NetE2E(LogicalTestFixture):
            def test_net(self) -> None:
                pass

        net_meta = resolve_test_metadata(_NetE2E, "test_net")
        skip_status, skip_reason = TestRequirementGate.evaluate(net_meta, network_enabled=False)
        self.assertEqual(skip_status, "SKIP")
        self.assertIn("--network", skip_reason)
        ok_status, _ = TestRequirementGate.evaluate(net_meta, network_enabled=True)
        self.assertEqual(ok_status, "OK")

    def test_requirement_gate_venv_active_pass_vs_missing_skip(self) -> None:
        @logical_test
        @requires(TestRequirement.VENV)
        class _BadLogicalVenv(LogicalTestFixture):
            def test_bad(self) -> None:
                pass

        bad_meta = resolve_test_metadata(_BadLogicalVenv, "test_bad")
        bad_status, bad_reason = TestRequirementGate.evaluate(bad_meta, venv_ready=True)
        self.assertEqual(bad_status, "FAIL")
        self.assertIn("VENV", bad_reason)

        @e2e_test
        @requires(TestRequirement.VENV)
        class _VenvE2E(LogicalTestFixture):
            def test_venv(self) -> None:
                pass

        venv_meta = resolve_test_metadata(_VenvE2E, "test_venv")
        ok_status, ok_reason = TestRequirementGate.evaluate(venv_meta, venv_ready=True)
        self.assertEqual(ok_status, "OK")
        self.assertEqual(ok_reason, "")

        skip_status, skip_reason = TestRequirementGate.evaluate(venv_meta, venv_ready=False)
        self.assertEqual(skip_status, "SKIP")
        self.assertIn("No Tier 1 venv provisioned", skip_reason)

    def test_worker_context_host_python_passed_to_build_python_cli_argv(self) -> None:
        import json
        from pathlib import Path

        from dev.testing.sandbox import (
            WORKER_CONTEXT_ENV_KEY,
            build_python_cli_argv,
            require_worker_context,
        )

        ctx_file = self.temp_dir / "worker_ctx.json"
        ctx_file.write_text(
            json.dumps(
                {
                    "token": "tok123",
                    "target_module": "ast",
                    "run_id": "run1",
                    "temp_root": str(self.temp_dir),
                    "clean_room_root": str(self.temp_dir),
                    "dev_root": str(self.temp_dir),
                    "host_python": "/opt/bare/python3",
                    "tier1_env_ready": True,
                }
            ),
            encoding="utf-8",
        )
        prev_val = os.environ.get(WORKER_CONTEXT_ENV_KEY)
        os.environ[WORKER_CONTEXT_ENV_KEY] = str(ctx_file)
        try:
            loaded = require_worker_context()
        finally:
            if prev_val is None:
                os.environ.pop(WORKER_CONTEXT_ENV_KEY, None)
            else:
                os.environ[WORKER_CONTEXT_ENV_KEY] = prev_val

        self.assertEqual(loaded.host_python, "/opt/bare/python3")
        self.assertTrue(loaded.tier1_env_ready)

        script = Path("yscb.py")
        custom_argv = build_python_cli_argv(script, ("--cold", "status"), python_exe=loaded.host_python)
        self.assertEqual(custom_argv[0], "/opt/bare/python3")
        self.assertEqual(custom_argv[-2:], ("--cold", "status"))

        fallback_argv = build_python_cli_argv(script, ("status",), python_exe="")
        self.assertEqual(fallback_argv[0], sys.executable)

    def test_assertions_and_guards(self) -> None:
        self.assertIsNone(assert_outcome_ok(self, TaskOutcome(ok=True, value=None)))
        self.assertEqual(assert_outcome_ok(self, TaskOutcome(ok=True, value=42)), 42)
        with self.assertRaises(AssertionError):
            assert_outcome_ok(
                self,
                TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.BUSINESS_FAILURE, message="boom")),
            )

        err_detail = assert_outcome_error(
            self,
            TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.CONFIG_INVALID, message="bad cfg")),
            ErrorCode.CONFIG_INVALID,
            contains="bad",
        )
        self.assertEqual(err_detail.code, ErrorCode.CONFIG_INVALID)

        y_err = YscbError(ErrorCode.ACCESS_DENIED, "denied path")
        caught_fn = assert_yscb_error(
            self,
            lambda: (_ for _ in ()).throw(y_err),
            ErrorCode.ACCESS_DENIED,
            contains="denied",
        )
        self.assertIs(caught_fn, y_err)
        with assert_raises_yscb_error(self, ErrorCode.ACCESS_DENIED, contains="denied") as captured:
            raise y_err
        self.assertIs(captured[0], y_err)

        ok_cli = CliRunResult(argv=("yscb",), returncode=0, stdout="hello world", stderr="", duration_ms=1.0, timed_out=False)
        fail_cli = CliRunResult(argv=("yscb",), returncode=2, stdout="", stderr="invalid flag", duration_ms=1.0, timed_out=False)
        assert_cli_ok(self, ok_cli, stdout_contains="hello")
        assert_cli_fail(self, fail_cli, expected_exit=2, stderr_contains="invalid")
        assert_dataclass_equal(self, _SampleDto("a", 1), _SampleDto("a", 1))
        with self.assertRaises(AssertionError):
            assert_dataclass_equal(self, _SampleDto("a", 1), _SampleDto("a", 2))

        StressTestGuard().run_concurrent(lambda w, i: self.assertGreaterEqual(w + i, 0), workers=2, iterations=3)
        with self.assertRaises(AssertionError):
            StressTestGuard().run_concurrent(
                lambda _w, _i: (_ for _ in ()).throw(RuntimeError("worker boom")),
                workers=2,
                iterations=1,
            )

        samples = PerformanceAssert.measure_ms(lambda: sum(range(100)), warmup=1, iterations=3)
        self.assertEqual(len(samples), 3)
        PerformanceAssert.assert_p95_under(samples, 5000.0, label="fast_sum")
        with self.assertRaises(AssertionError):
            PerformanceAssert.assert_faster_than(25.0, 1.0, label="slow_op")

    @parametrize("val,doubled", [(1, 2), (3, 6)], ids=["one", "three"])
    def test_parametrize_expansion_executes_cases(self, val: int, doubled: int) -> None:
        self.assertEqual(val * 2, doubled)

    def test_bare_execution_without_worker_context_raises_sandbox_security_error(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k != WORKER_CONTEXT_ENV_KEY}
        clean_env["PYTHONPATH"] = os.pathsep.join(sys.path)
        code = (
            "from dev.testing import LogicalTestFixture, SandboxSecurityError\n"
            "class _Bare(LogicalTestFixture):\n"
            "    def test_x(self): pass\n"
            "case = _Bare('test_x')\n"
            "try:\n"
            "    case.setUp()\n"
            "except SandboxSecurityError:\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(1)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Expected SandboxSecurityError on bare run: {proc.stderr}")

    @stress_test(timeout_ms=30000)
    def test_stress_parallel_workers_guard_smoke(self) -> None:
        StressTestGuard().run_concurrent(
            lambda w, i: self.assertEqual((w + i) * 2, (w + i) + (w + i)),
            workers=4,
            iterations=10,
        )

    @perf_test
    def test_perf_metadata_resolution_budget(self) -> None:
        samples = PerformanceAssert.measure_ms(
            lambda: resolve_test_metadata(TestTestingKitDeclarationsAndAssertions, "test_assertions_and_guards"),
            warmup=2,
            iterations=50,
        )
        PerformanceAssert.assert_p95_under(samples, 50.0, label="resolve_test_metadata")


class TestWorkspaceIsolatedSandbox(WorkspaceTestFixture):
    """Verify `ISOLATED_SANDBOX` isolates destructive mutations per test method."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_isolated_sandbox_mutation_does_not_leak(self) -> None:
        marker = self.sandbox.yscb_root / "isolated_marker.txt"
        marker.write_text("ephemeral", encoding="utf-8")
        self.assertTrue(marker.is_file())

    def test_sibling_shared_sandbox_has_no_isolated_marker(self) -> None:
        marker = self.sandbox.yscb_root / "isolated_marker.txt"
        self.assertFalse(marker.exists(), "ISOLATED_SANDBOX mutation leaked into shared sandbox")

    def test_fast_shadow_venv_and_safe_rmtree_preserve_host_target(self) -> None:
        from dev.testing.sandbox import (
            fast_copy_host_tree,
            fast_materialize_shadow_venv,
            safe_rmtree_sandbox,
        )

        host_venv = self.temp_dir / "real_host_venv"
        host_sp = host_venv / "site_packages"
        host_sp.mkdir(parents=True)
        sentinel = host_sp / "sentinel_pkg.py"
        sentinel.write_text("SENTINEL = 'untouched'\n", encoding="utf-8")

        sb_root = self.temp_dir / "ephemeral_sandbox"
        shadow_env = sb_root / "host" / ".yscb" / ".venv" / "mod_demo_py312_0000000000000000"
        ok = fast_materialize_shadow_venv(
            shadow_env,
            metadata={"group": "mod_demo", "complete": True},
            host_site_packages_dirs=(host_sp,),
            host_python_path=shadow_env / "missing_win_exe",
        )
        if sys.platform != "win32":
            self.assertTrue(ok)
            py_bin = shadow_env / "bin" / "python"
            self.assertTrue(py_bin.exists())
            proc = subprocess.run(
                [str(py_bin), "-c", "import sentinel_pkg; print(sentinel_pkg.SENTINEL)"],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            self.assertEqual(proc.stdout.strip(), "untouched")

        # Also plant a symlink pointing to the real host_venv directory inside sb_root
        linked_dir = sb_root / "linked_host_venv"
        try:
            os.symlink(str(host_venv), str(linked_dir), target_is_directory=True)
        except OSError:
            pass

        # Verify fast_copy_host_tree copies regular files and skips __pycache__ and symlinks
        copied_dst = self.temp_dir / "copied_tree"
        (sb_root / "src_dir" / "__pycache__").mkdir(parents=True)
        (sb_root / "src_dir" / "__pycache__" / "skip.pyc").write_bytes(b"pyc")
        (sb_root / "src_dir" / "keep.py").write_text("x = 1\n", encoding="utf-8")
        copied_n = fast_copy_host_tree(sb_root / "src_dir", copied_dst)
        self.assertEqual(copied_n, 1)
        self.assertTrue((copied_dst / "keep.py").is_file())
        self.assertFalse((copied_dst / "__pycache__").exists())

        # Deleting the ephemeral sandbox MUST NEVER delete or touch the real host_venv!
        safe_rmtree_sandbox(sb_root)
        self.assertFalse(sb_root.exists())
        self.assertTrue(host_venv.is_dir())
        self.assertTrue(sentinel.is_file())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "SENTINEL = 'untouched'\n")
