"""ProgressEvent reporting tests for dev.test, dev.build, dev.check, dev.release_check, and dev.release."""

from __future__ import annotations

from core.surface.sdk import ProgressEvent

from dev.testing import (
    WorkspaceTestFixture,
    assert_outcome_ok,
    test_timeout,
)
from yscb.dev.sdk import (
    DEV_BUILD_REF,
    DEV_CHANGE_ADD_REF,
    DEV_CHECK_REF,
    DEV_RELEASE_CHECK_REF,
    DEV_RELEASE_REF,
    DEV_TEST_REF,
    BuildModuleInput,
    ChangeAddInput,
    CheckModuleInput,
    ReleaseCheckInput,
    ReleaseModuleInput,
    TestModuleInput,
)

_PAR_TEST_A: str = (
    "from __future__ import annotations\n"
    "from dev.testing import LogicalTestFixture\n"
    "\n"
    "class ParCasesA(LogicalTestFixture):\n"
    "    def test_alpha(self) -> None:\n"
    "        self.assertEqual(1 + 1, 2)\n"
)

_PAR_TEST_B: str = (
    "from __future__ import annotations\n"
    "from dev.testing import LogicalTestFixture, non_parallelizable\n"
    "\n"
    "class ParCasesB(LogicalTestFixture):\n"
    "    def test_beta(self) -> None:\n"
    "        self.assertTrue(True)\n"
    "\n"
    "    @non_parallelizable\n"
    "    def test_serial_gamma(self) -> None:\n"
    "        self.assertTrue(True)\n"
)


class TestDevProgressReporting(WorkspaceTestFixture):
    """Verify structured ProgressEvent emission across long-running dev tasks without altering DTOs."""

    def test_dev_build_and_check_emit_structured_progress(self) -> None:
        self.create_mock_source_module("prog_a")
        self.create_mock_source_module("prog_b")

        with self.client() as cli:
            single_events: list[ProgressEvent] = []
            single_out = assert_outcome_ok(
                self,
                cli.call(DEV_BUILD_REF, BuildModuleInput(name="prog_a"), on_progress=single_events.append),
            )
            self.assertTrue(single_out.all_ok)
            self.assertEqual(len(single_out.results), 1)
            self.assertEqual(single_out.results[0].module_id, "prog_a")
            single_phases = [ev.phase for ev in single_events]
            for expected_phase in ("build", "check", "contracts", "pack"):
                self.assertIn(expected_phase, single_phases)
            self.assertTrue(all(0 <= ev.completed <= ev.total for ev in single_events))
            self.assertEqual(single_events[-1].phase, "build")
            self.assertEqual((single_events[-1].completed, single_events[-1].total), (1, 1))

            all_build_events: list[ProgressEvent] = []
            all_build_out = assert_outcome_ok(
                self,
                cli.call(DEV_BUILD_REF, BuildModuleInput(all=True), on_progress=all_build_events.append),
            )
            self.assertTrue(all_build_out.all_ok)
            self.assertEqual(len(all_build_out.results), 2)
            build_evs = [ev for ev in all_build_events if ev.phase == "build"]
            self.assertGreaterEqual(len(build_evs), 3)
            self.assertTrue(all(0 <= ev.completed <= ev.total == 2 for ev in build_evs))
            self.assertEqual(build_evs[-1].completed, 2)

            check_events: list[ProgressEvent] = []
            check_out = assert_outcome_ok(
                self,
                cli.call(
                    DEV_CHECK_REF,
                    CheckModuleInput(all=True, static_only=True),
                    on_progress=check_events.append,
                ),
            )
            self.assertTrue(check_out.all_ok)
            self.assertEqual(
                {rep.module_id for rep in check_out.reports},
                {"prog_a", "prog_b", "workspace-launcher"},
            )
            check_evs = [ev for ev in check_events if ev.phase == "check"]
            self.assertGreaterEqual(len(check_evs), 4)
            self.assertTrue(all(0 <= ev.completed <= ev.total == 3 for ev in check_evs))
            self.assertEqual(check_evs[-1].completed, 3)

    @test_timeout(180_000)
    def test_dev_test_emits_sandbox_discover_test_and_finalize_progress(self) -> None:
        mod_dir = self.create_mock_source_module("prog_test_mod")
        (mod_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mod_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (mod_dir / "tests" / "test_par_a.py").write_text(_PAR_TEST_A, encoding="utf-8")
        (mod_dir / "tests" / "test_par_b.py").write_text(_PAR_TEST_B, encoding="utf-8")

        events: list[ProgressEvent] = []
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(name="prog_test_mod", no_contract=True, jobs=2),
                    on_progress=events.append,
                ),
            )
            self.assertTrue(out.all_ok, f"dev test failed: {out.render_text()}")
            self.assertEqual(out.reports[0].passed, 3)

        phases = [ev.phase for ev in events]
        for expected in ("sandbox", "discover", "test", "finalize"):
            self.assertIn(expected, phases)
        self.assertLess(phases.index("sandbox"), phases.index("discover"))
        self.assertLess(phases.index("discover"), phases.index("test"))
        self.assertLess(phases.index("test"), phases.index("finalize"))

        test_evs = [ev for ev in events if ev.phase == "test"]
        self.assertTrue(test_evs)
        expected_total = test_evs[0].total
        self.assertEqual(expected_total, 3)
        self.assertTrue(all(0 <= ev.completed <= ev.total == expected_total for ev in test_evs))
        self.assertEqual(test_evs[-1].completed, expected_total)
        self.assertIn("passed=3", test_evs[-1].message)
        self.assertIn("failed=0", test_evs[-1].message)

        fin_ev = [ev for ev in events if ev.phase == "finalize"][-1]
        self.assertEqual((fin_ev.completed, fin_ev.total), (expected_total, expected_total))

    @test_timeout(120_000)
    def test_dev_release_check_and_release_emit_stage_progress(self) -> None:
        self.create_mock_source_module("prog_rel_mod")
        with self.client() as cli:
            assert_outcome_ok(
                self,
                cli.call(
                    DEV_CHANGE_ADD_REF,
                    ChangeAddInput(name="prog_rel_mod", patch=True, summary="Add progress test release"),
                ),
            )

            rc_events: list[ProgressEvent] = []
            rc_out = assert_outcome_ok(
                self,
                cli.call(DEV_RELEASE_CHECK_REF, ReleaseCheckInput(name="prog_rel_mod"), on_progress=rc_events.append),
            )
            self.assertTrue(rc_out.all_ok)
            rc_phases = [ev.phase for ev in rc_events]
            self.assertIn("validate", rc_phases)
            self.assertIn("finalize", rc_phases)
            self.assertLess(rc_phases.index("validate"), rc_phases.index("finalize"))
            self.assertEqual((rc_events[-1].completed, rc_events[-1].total), (1, 1))

            rel_events: list[ProgressEvent] = []
            rel_out = assert_outcome_ok(
                self,
                cli.call(
                    DEV_RELEASE_REF,
                    ReleaseModuleInput(name="prog_rel_mod"),
                    approval_scope=frozenset({DEV_RELEASE_REF.task_id}),
                    on_progress=rel_events.append,
                ),
            )
            self.assertTrue(rel_out.all_ok)
            rel_phases = [ev.phase for ev in rel_events]
            for expected in ("validate", "build", "write_index", "finalize"):
                self.assertIn(expected, rel_phases)
            self.assertLess(rel_phases.index("validate"), rel_phases.index("build"))
            self.assertLess(rel_phases.index("build"), rel_phases.index("write_index"))
            self.assertLess(rel_phases.index("write_index"), rel_phases.index("finalize"))
            self.assertTrue(all(0 <= ev.completed <= ev.total for ev in rel_events))
            self.assertEqual((rel_events[-1].completed, rel_events[-1].total), (1, 1))
