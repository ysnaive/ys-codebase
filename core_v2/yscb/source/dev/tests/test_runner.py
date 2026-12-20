"""Dev 2.0 `dev test` 4-stage engine, track firewall, provisioner, and CleanRoom E2E tests."""

from __future__ import annotations

import zipfile

from core.surface.sdk import ErrorCode

from dev.testing import (
    CleanRoomTestFixture,
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_cli_ok,
    assert_outcome_error,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)
from yscb.dev.sdk import (
    DEV_TEST_REF,
    TestModuleInput,
)

_SAMPLE_TESTS_PY: str = (
    "from __future__ import annotations\n"
    "import unittest\n"
    "from dev.testing import (\n"
    "    LogicalTestFixture,\n"
    "    PerformanceAssert,\n"
    "    StressTestGuard,\n"
    "    e2e_test,\n"
    "    manual_test,\n"
    "    perf_test,\n"
    "    stress_test,\n"
    ")\n"
    "\n"
    "class SampleMiniTests(LogicalTestFixture):\n"
    "    events: list[str] = []\n"
    "\n"
    "    @classmethod\n"
    "    def setUpClass(cls) -> None:\n"
    "        cls.events.append('setup_cls')\n"
    "\n"
    "    @classmethod\n"
    "    def tearDownClass(cls) -> None:\n"
    "        cls.events.append('teardown_cls')\n"
    "\n"
    "    def test_logical_and_subtest(self) -> None:\n"
    "        self.assertIn('setup_cls', self.events)\n"
    "        for val in (1, 2):\n"
    "            with self.subTest(val=val):\n"
    "                self.assertGreater(val, 0)\n"
    "\n"
    "    @stress_test(timeout_ms=10000)\n"
    "    def test_sample_stress(self) -> None:\n"
    "        StressTestGuard().run_concurrent(lambda w, i: self.assertGreaterEqual(w + i, 0), workers=2, iterations=2)\n"
    "\n"
    "    @perf_test\n"
    "    def test_sample_perf(self) -> None:\n"
    "        samples = PerformanceAssert.measure_ms(lambda: sum(range(10)), warmup=1, iterations=3)\n"
    "        PerformanceAssert.assert_p95_under(samples, 2000.0, label='mini_sum')\n"
    "\n"
    "    @e2e_test\n"
    "    def test_sample_e2e(self) -> None:\n"
    "        self.assertTrue(True)\n"
    "\n"
    "    @manual_test\n"
    "    def test_sample_manual(self) -> None:\n"
    "        self.assertTrue(True)\n"
)

_EDGE_GUARD_TESTS_PY: str = (
    "from __future__ import annotations\n"
    "import unittest\n"
    "from dev.testing import LogicalTestFixture, perf_test\n"
    "\n"
    "class _Leaky:\n"
    "    def __del__(self) -> None:\n"
    "        raise RuntimeError('finalizer boom')\n"
    "\n"
    "class EdgeGuardTests(LogicalTestFixture):\n"
    "    def test_triggers_unraisable(self) -> None:\n"
    "        obj = _Leaky()\n"
    "        del obj\n"
    "\n"
    "    @perf_test\n"
    "    @unittest.skip('forced skip to test 0-skip guard')\n"
    "    def test_perf_skipped(self) -> None:\n"
    "        pass\n"
)


class TestDevTestRunner(WorkspaceTestFixture):
    """Verify `dev test` discovery, track firewall, anti-false-green, perf 0-skip, unraisable, and Zip Slip."""

    @test_timeout(180_000)
    def test_daily_discovery_execution_and_anti_false_green(self) -> None:
        mini_dir = self.create_mock_source_module("mini_mod")
        (mini_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mini_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (mini_dir / "tests" / "test_mini.py").write_text(_SAMPLE_TESTS_PY, encoding="utf-8")

        with self.client() as cli:
            listed = assert_outcome_ok(self, cli.call(DEV_TEST_REF, TestModuleInput(name="mini_mod", list_only=True)))
            self.assertTrue(listed.all_ok)
            listed_ids = {c.node_id for c in listed.reports[0].cases}
            self.assertIn("test_mini.py::SampleMiniTests.test_logical_and_subtest", listed_ids)
            for excluded in ("test_sample_stress", "test_sample_perf", "test_sample_e2e", "test_sample_manual"):
                self.assertFalse(any(excluded in cid for cid in listed_ids))

            daily = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(name="mini_mod", no_build=True, keep_sandbox=True, sequential=True),
                ),
            )
            self.assertTrue(daily.all_ok, f"Daily track failed: {daily.render_text()}")
            self.assertGreaterEqual(daily.reports[0].passed, 2)
            self.assertTrue(bool(daily.reports[0].log_uri))
            self.assertTrue(bool(daily.reports[0].kept_sandboxes))

            empty_fail = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="mini_mod", no_build=True, filter="__never_matches__")),
            )
            self.assertFalse(empty_fail.all_ok, "Zero matched cases must fail without --allow-empty")
            empty_ok = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(name="mini_mod", no_build=True, filter="__never_matches__", allow_empty=True),
                ),
            )
            self.assertTrue(empty_ok.all_ok)

    @e2e_test
    @test_timeout(180_000)
    def test_nested_explicit_tracks_all_scopes_and_manual_e2e(self) -> None:
        mini_dir = self.create_mock_source_module("mini_e2e_mod")
        (mini_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mini_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (mini_dir / "tests" / "test_mini.py").write_text(_SAMPLE_TESTS_PY, encoding="utf-8")

        with self.client() as cli:
            manual_listed = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="mini_e2e_mod", manual=True, list_only=True)),
            )
            self.assertEqual(
                {c.node_id for c in manual_listed.reports[0].cases},
                {"test_mini.py::SampleMiniTests.test_sample_manual"},
            )
            all_sc = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(name="mini_e2e_mod", no_build=True, all_scopes=True, no_contract=True),
                ),
            )
            self.assertTrue(all_sc.all_ok, f"All-scopes track failed: {all_sc.render_text()}")
            self.assertEqual(all_sc.reports[0].passed, 4)

    @test_timeout(120_000)
    def test_perf_zero_skip_guard_and_unraisable_capture(self) -> None:
        edge_dir = self.create_mock_source_module("edge_guard_mod")
        (edge_dir / "tests").mkdir(parents=True, exist_ok=True)
        (edge_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (edge_dir / "tests" / "test_edge.py").write_text(_EDGE_GUARD_TESTS_PY, encoding="utf-8")

        with self.client() as cli:
            leak_out = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="edge_guard_mod", no_contract=True)),
            )
            self.assertFalse(leak_out.all_ok, "Unraisable exception inside __del__ must fail test")
            self.assertGreaterEqual(leak_out.reports[0].errors, 1)

            ps_out = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="edge_guard_mod", no_build=True, perf=True, no_contract=True)),
            )
            self.assertFalse(ps_out.all_ok, "Skipped perf test must fail --perf 0-skip guard")
            self.assertIn("skip", ps_out.reports[0].error.lower())

    def test_zip_slip_archive_and_missing_module_rejected(self) -> None:
        slip_dir = self.create_mock_source_module("slip_mod")
        bad_zip = self.sandbox.yscb_root / ".build" / "slip_mod" / "0.1.0.0.build.zip"
        bad_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("manifest.json", (slip_dir / "manifest.json").read_text(encoding="utf-8"))
            zf.writestr("../escaped.txt", "evil")
        with self.client() as cli:
            slip_outcome = cli.call(DEV_TEST_REF, TestModuleInput(name="slip_mod", no_build=True))
            assert_outcome_error(self, slip_outcome, ErrorCode.SECURITY_GATED)

            missing_outcome = cli.call(DEV_TEST_REF, TestModuleInput(name="no_such_target_mod", no_build=True))
            assert_outcome_error(self, missing_outcome, ErrorCode.BUSINESS_FAILURE)

    def test_provision_dependency_skips_tests_dir(self) -> None:
        core_tests = self.sandbox.yscb_root / ".modules" / "core" / "tests"
        core_tests.mkdir(parents=True, exist_ok=True)
        (core_tests / "test_huge_ignored.py").write_text("x = 1\n", encoding="utf-8")
        mod_dir = self.create_mock_source_module("skip_dep_mod")
        (mod_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mod_dir / "tests" / "test_check_dep.py").write_text(
            "from dev.testing import WorkspaceTestFixture\n"
            "class TestDepSkip(WorkspaceTestFixture):\n"
            "    def test_dep_core_has_no_tests_dir(self) -> None:\n"
            "        self.assertFalse((self.sandbox.yscb_root / '.modules' / 'core' / 'tests').exists())\n",
            encoding="utf-8",
        )
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="skip_dep_mod", no_contract=True)),
            )
            self.assertTrue(out.all_ok, f"Expected dep core/tests to be skipped: {out.render_text()}")


class TestDevCleanRoomE2E(CleanRoomTestFixture):
    """Level-2 CleanRoom E2E verification ensuring isolated launcher execution."""

    @e2e_test
    @requires(TestRequirement.CLEAN_ROOM | TestRequirement.SUBPROCESS)
    def test_clean_room_launcher_help_runs_isolated(self) -> None:
        self.assertIsNotNone(
            self.clean_room.launcher_script,
            "Launcher script path must be provided in clean room context",
        )
        res = self.run_yscb(["--help"])
        assert_cli_ok(self, res, stdout_contains="yscb")


class TestTier1VenvIdentity(LogicalTestFixture):
    """Verify deterministic Tier 1 env identity hash calculation in sandbox_provisioner."""

    def test_tier1_env_identity_canonical_hash_and_grouping(self) -> None:
        from dev.sandbox_provisioner import compute_tier1_env_identities

        mf_ast = {
            "id": "ast",
            "venv_group": "ast",
            "pip_dependencies": {
                "tree_sitter": ">= 0.23.0",
                "Tree-Sitter-Python": ">=0.23.0",
            },
        }
        mf_tier0 = {"id": "core", "pip_dependencies": {}}
        identities = compute_tier1_env_identities([mf_ast, mf_tier0])
        self.assertEqual(list(identities.keys()), ["ast"])
        dirname, digest16, specs, mids = identities["ast"]
        self.assertEqual(mids, ("ast",))
        self.assertEqual(specs, ["tree-sitter>=0.23.0", "tree-sitter-python>=0.23.0"])
        self.assertEqual(len(digest16), 16)
        self.assertTrue(dirname.startswith("ast_py"))
        self.assertTrue(dirname.endswith(f"_{digest16}"))

