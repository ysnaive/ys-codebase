"""Dev 2.0 `dev test` 4-stage engine, track firewall, provisioner, and CleanRoom E2E tests."""

from __future__ import annotations

import zipfile

from core.surface.sdk import ErrorCode, ProgressEvent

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

    @test_timeout(180_000)
    def test_boolean_filter_expression_selection_and_fast_fail(self) -> None:
        flt_dir = self.create_mock_source_module("flt_mod")
        (flt_dir / "tests").mkdir(parents=True, exist_ok=True)
        (flt_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (flt_dir / "tests" / "test_flt.py").write_text(
            "from dev.testing import LogicalTestFixture\n"
            "class FilterCases(LogicalTestFixture):\n"
            "    def test_case_a(self) -> None: self.assertTrue(True)\n"
            "    def test_case_b(self) -> None: self.assertTrue(True)\n"
            "    def test_case_c(self) -> None: self.assertTrue(True)\n"
            "    def test_order_item(self) -> None: self.assertTrue(True)\n",
            encoding="utf-8",
        )

        with self.client() as cli:
            bad_out = cli.call(
                DEV_TEST_REF,
                TestModuleInput(name="flt_mod", no_build=True, filter="(foo and"),
            )
            assert_outcome_error(
                self,
                bad_out,
                ErrorCode.CODEC_VALIDATION_FAILED,
                contains="Invalid -k filter expression",
            )

            or_listed = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(name="flt_mod", list_only=True, no_contract=True, filter="case_a or case_b"),
                ),
            )
            self.assertTrue(or_listed.all_ok)
            self.assertEqual(
                {c.node_id for c in or_listed.reports[0].cases},
                {
                    "test_flt.py::FilterCases.test_case_a",
                    "test_flt.py::FilterCases.test_case_b",
                },
            )

            compound_run = assert_outcome_ok(
                self,
                cli.call(
                    DEV_TEST_REF,
                    TestModuleInput(
                        name="flt_mod",
                        no_build=True,
                        no_contract=True,
                        filter="(case_a or case_b or order) and not case_b",
                    ),
                ),
            )
            self.assertTrue(compound_run.all_ok, f"Compound -k run failed: {compound_run.render_text()}")
            self.assertEqual(compound_run.reports[0].passed, 2)
            self.assertEqual(
                {c.node_id for c in compound_run.reports[0].cases},
                {
                    "test_flt.py::FilterCases.test_case_a",
                    "test_flt.py::FilterCases.test_order_item",
                },
            )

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

    def test_provision_deploys_configurable_tmpl_and_strips_configurable_dir(self) -> None:
        mod_dir = self.create_mock_source_module("cfg_tmpl_mod")
        cfg_src = mod_dir / "configurable"
        cfg_src.mkdir(parents=True, exist_ok=True)
        (cfg_src / "config.project.json.tmpl").write_text('{"mode": "sandbox"}\n', encoding="utf-8")
        (cfg_src / "config.extra.json.tmpl").write_text('{"strict": true}\n', encoding="utf-8")
        (mod_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mod_dir / "tests" / "test_cfg_deploy.py").write_text(
            "import json\n"
            "from dev.testing import WorkspaceTestFixture\n"
            "class TestCfgDeploy(WorkspaceTestFixture):\n"
            "    def test_tmpl_deployed_and_stripped(self) -> None:\n"
            "        cfg_root = self.sandbox.yscb_root / 'config' / 'cfg_tmpl_mod'\n"
            "        self.assertEqual(json.loads((cfg_root / 'config.project.json').read_text(encoding='utf-8')), {'mode': 'sandbox'})\n"
            "        self.assertEqual(json.loads((cfg_root / 'config.extra.json').read_text(encoding='utf-8')), {'strict': True})\n"
            "        self.assertFalse((self.sandbox.yscb_root / '.modules' / 'cfg_tmpl_mod' / 'configurable').exists())\n"
            "        self.assertTrue(bool(self._worker_ctx.host_python))\n"
            "        self.assertFalse(self._worker_ctx.tier1_env_ready)\n",
            encoding="utf-8",
        )
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(DEV_TEST_REF, TestModuleInput(name="cfg_tmpl_mod", no_contract=True)),
            )
            self.assertTrue(out.all_ok, f"Expected configurable/*.tmpl deployment to pass: {out.render_text()}")

    @test_timeout(180_000)
    def test_dev_test_emits_sandbox_discover_test_and_finalize_progress(self) -> None:
        par_test_a = (
            "from __future__ import annotations\n"
            "from dev.testing import LogicalTestFixture\n\n"
            "class ParCasesA(LogicalTestFixture):\n"
            "    def test_alpha(self) -> None:\n"
            "        self.assertEqual(1 + 1, 2)\n"
        )
        par_test_b = (
            "from __future__ import annotations\n"
            "from dev.testing import LogicalTestFixture, non_parallelizable\n\n"
            "class ParCasesB(LogicalTestFixture):\n"
            "    def test_beta(self) -> None:\n"
            "        self.assertTrue(True)\n\n"
            "    @non_parallelizable\n"
            "    def test_serial_gamma(self) -> None:\n"
            "        self.assertTrue(True)\n"
        )
        mod_dir = self.create_mock_source_module("prog_test_mod")
        (mod_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mod_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (mod_dir / "tests" / "test_par_a.py").write_text(par_test_a, encoding="utf-8")
        (mod_dir / "tests" / "test_par_b.py").write_text(par_test_b, encoding="utf-8")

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

    def test_discover_tier1_venv_shared_group_multi_site_and_missing_error(self) -> None:
        import platform
        import sys

        from core.surface.sdk import HostPath, TaskOutcome
        from dev.sandbox_provisioner import (
            _CoreEnvListReply,
            compute_tier1_env_identities,
            discover_tier1_venv_specs,
            materialize_shadow_venvs,
        )

        mf_target = {
            "id": "target_ai",
            "venv_group": "shared_ai",
            "pip_dependencies": {"numpy": ">=1.26.0"},
        }
        identities = compute_tier1_env_identities([mf_target])
        exp_dirname, exp_digest16, exp_specs, _ = identities["shared_ai"]
        py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
        platform_tag = f"{sys.platform}_{platform.machine().lower()}"
        sp1 = str((self.temp_dir / "host_venv" / "lib" / "site-packages").resolve())
        sp2 = str((self.temp_dir / "host_venv" / "lib64" / "site-packages").resolve())
        env_dir = str((self.temp_dir / "host_venv").resolve())

        class _StubVfs:
            def __init__(self, base_hp: HostPath) -> None:
                self._base_hp = base_hp
                self.written_texts: dict[str, str] = {}
                self.written_jsons: dict[str, object] = {}

            def mkdir(self, _uri: str, *, parents: bool = False) -> None:
                _ = parents

            def try_get_physical_path(self, _uri: str) -> HostPath:
                return self._base_hp

            def write_json(self, uri: str, payload: object) -> None:
                self.written_jsons[uri] = payload

            def write_text(self, uri: str, text: str) -> None:
                self.written_texts[uri] = text

        class _StubProc:
            timed_out = False
            returncode = 0
            stdout = ""
            stderr = ""

        class _StubCtx:
            def __init__(self, envs: list[dict[str, object]], base_hp: HostPath) -> None:
                self._envs = envs
                self.vfs = _StubVfs(base_hp)
                self.last_argv: tuple[str, ...] = ()

            def call(self, _ref: object, _req: object) -> TaskOutcome[_CoreEnvListReply]:
                return TaskOutcome(ok=True, value=_CoreEnvListReply(data={"environments": self._envs}))

            def run_process(self, argv: tuple[str, ...], *, cwd: str, timeout_sec: float) -> _StubProc:
                _ = (cwd, timeout_sec)
                self.last_argv = argv
                return _StubProc()

        shared_env_rec: dict[str, object] = {
            "env_dir": env_dir,
            "bound_modules": ["other_mod", "target_ai"],
            "site_packages_dirs": [sp1, sp2],
            "metadata": {
                "group": "shared_ai",
                "env_hash": "deadbeef12345678",
                "py_tag": py_tag,
                "platform_tag": platform_tag,
                "pip_specs": ["numpy>=1.26.0", "scipy>=1.12.0"],
                "created_at_utc": "2026-12-21T00:00:00Z",
                "last_used_epoch_sec": 1.0,
                "complete": True,
            },
        }
        base_hp = HostPath(str((self.temp_dir / "sandbox_venv").resolve()))
        ok_ctx = _StubCtx([shared_env_rec], base_hp)
        specs = discover_tier1_venv_specs(ok_ctx, "target_ai", [mf_target])
        self.assertEqual(len(specs), 1)
        spec = specs[0]
        self.assertTrue(spec.is_target_group)
        self.assertEqual(spec.env_dirname, exp_dirname)
        self.assertEqual(spec.metadata["env_hash"], exp_digest16)
        self.assertEqual(spec.metadata["pip_specs"], exp_specs)
        self.assertEqual(tuple(str(p) for p in spec.host_site_packages_dirs), (str(HostPath(sp1)), str(HostPath(sp2))))

        materialize_shadow_venvs(ok_ctx, "cache://dev/sandboxes/r1/host/.yscb", specs)
        if sys.platform != "win32":
            # Fast zero-subprocess path on POSIX materializes pyvenv.cfg, meta, and .pth directly on disk
            self.assertEqual(ok_ctx.last_argv, ())
            env_out_dir = base_hp.path / spec.env_dirname
            self.assertTrue((env_out_dir / "pyvenv.cfg").is_file())
            self.assertTrue((env_out_dir / ".yscb_env_meta.json").is_file())
            site_rel = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
            pth_txt = (env_out_dir / site_rel / "_yscb_host_venv.pth").read_text(encoding="utf-8")
            self.assertIn(repr(str(HostPath(sp1))), pth_txt)
            self.assertIn(repr(str(HostPath(sp2))), pth_txt)

            # Fallback path when fast zero-copy projection raises OSError invokes _NoSymlinkEnvBuilder
            from unittest.mock import patch

            fb_ctx = _StubCtx([shared_env_rec], HostPath(str((self.temp_dir / "sandbox_venv_fb").resolve())))
            with patch("dev.sandbox_provisioner.fast_materialize_shadow_venv", side_effect=OSError("no symlink")):
                materialize_shadow_venvs(fb_ctx, "cache://dev/sandboxes/r1/host/.yscb", specs)
            self.assertIn("_NoSymlinkEnvBuilder", fb_ctx.last_argv[2])
            pth_entries = [v for k, v in fb_ctx.vfs.written_texts.items() if k.endswith("_yscb_host_venv.pth")]
            self.assertEqual(len(pth_entries), 1)
            self.assertIn(repr(str(HostPath(sp1))), pth_entries[0])
            self.assertIn(repr(str(HostPath(sp2))), pth_entries[0])
        else:
            self.assertIn("_NoSymlinkEnvBuilder", ok_ctx.last_argv[2])
            pth_entries = [v for k, v in ok_ctx.vfs.written_texts.items() if k.endswith("_yscb_host_venv.pth")]
            self.assertEqual(len(pth_entries), 1)
            self.assertIn(repr(str(HostPath(sp1))), pth_entries[0])
            self.assertIn(repr(str(HostPath(sp2))), pth_entries[0])

        missing_ctx = _StubCtx([], base_hp)
        err = self.assert_yscb_error(
            lambda: discover_tier1_venv_specs(missing_ctx, "target_ai", [mf_target]),
            ErrorCode.ENV_BUILD_FAILED,
            contains="yscb env repair target_ai",
        )
        self.assertIn("shared_ai", err.detail.message)

    def test_worker_env_clears_inherited_host_locale(self) -> None:
        from dev.tester import _build_worker_env

        env_offline = _build_worker_env(None, network_enabled=False)
        self.assertEqual(env_offline.get("YSCB_TEST_SANDBOX"), "1")
        self.assertEqual(env_offline.get("YSCB_OFFLINE"), "1")
        self.assertEqual(env_offline.get("YSCB_LOCALE"), "")

        env_online = _build_worker_env(None, network_enabled=True)
        self.assertEqual(env_online.get("YSCB_TEST_SANDBOX"), "1")
        self.assertNotIn("YSCB_OFFLINE", env_online)
        self.assertEqual(env_online.get("YSCB_LOCALE"), "")

    def test_execute_unit_handles_timeout_crash_bad_json_and_nonzero_exit(self) -> None:
        from dataclasses import dataclass
        from core.surface.sdk import HostPath
        from dev.tester import _PreparedUnit, _execute_prepared_unit

        @dataclass(frozen=True)
        class _FakeProc:
            returncode: int
            stdout: str
            stderr: str
            duration_ms: float
            timed_out: bool

        class _FakeVfs:
            def __init__(self, files: dict[str, str]) -> None:
                self._files = files

            def exists(self, uri: str) -> bool:
                return uri in self._files

            def read_text(self, uri: str) -> str:
                return self._files[uri]

        class _FakeCtx:
            def __init__(self, proc: _FakeProc, files: dict[str, str]) -> None:
                self._proc = proc
                self.vfs = _FakeVfs(files)

            def run_process(
                self,
                argv: tuple[str, ...],
                *,
                cwd: str,
                env: dict[str, str],
                timeout_sec: float,
            ) -> _FakeProc:
                _ = (argv, cwd, env, timeout_sec)
                return self._proc

        dummy_hp = HostPath(str((self.temp_dir / "dummy").resolve()))
        out_uri = "cache://dev/sandboxes/r1/_meta/unit_0_out.json"
        unit = _PreparedUnit(
            index=0,
            unit_id="test_demo.py::Case",
            phase="parallel",
            worker_sandbox_uri=None,
            unit_cfg_hp=dummy_hp,
            unit_out_uri=out_uri,
            unit_out_hp=dummy_hp,
            worker_ctx_hp=dummy_hp,
            cwd_uri="cache://dev/sandboxes/r1/_tmp",
        )

        # 1) Worker timeout
        out_to = _execute_prepared_unit(
            _FakeCtx(_FakeProc(-9, "", "killed", 5000.0, True), {}),  # type: ignore[arg-type]
            dummy_hp,
            unit,
            timeout_sec=5.0,
            network_enabled=False,
        )
        self.assertFalse(out_to.ok)
        self.assertEqual(out_to.cases[0].status, "error")
        self.assertIn("timed out", out_to.cases[0].message)

        # 2) Worker crash without result JSON
        out_crash = _execute_prepared_unit(
            _FakeCtx(_FakeProc(-11, "", "segfault stderr", 12.0, False), {}),  # type: ignore[arg-type]
            dummy_hp,
            unit,
            timeout_sec=5.0,
            network_enabled=False,
        )
        self.assertFalse(out_crash.ok)
        self.assertEqual(out_crash.cases[0].status, "error")
        self.assertIn("without writing result JSON", out_crash.cases[0].message)
        self.assertIn("segfault stderr", out_crash.cases[0].traceback)

        # 3) Worker produced malformed JSON
        out_bad_json = _execute_prepared_unit(
            _FakeCtx(_FakeProc(0, "", "", 10.0, False), {out_uri: "{broken json"}),  # type: ignore[arg-type]
            dummy_hp,
            unit,
            timeout_sec=5.0,
            network_enabled=False,
        )
        self.assertFalse(out_bad_json.ok)
        self.assertIn("unreadable result JSON", out_bad_json.cases[0].message)

        # 4) Worker produced non-object JSON root
        out_non_obj = _execute_prepared_unit(
            _FakeCtx(_FakeProc(0, "", "", 10.0, False), {out_uri: "[1, 2, 3]"}),  # type: ignore[arg-type]
            dummy_hp,
            unit,
            timeout_sec=5.0,
            network_enabled=False,
        )
        self.assertFalse(out_non_obj.ok)
        self.assertIn("not a JSON object", out_non_obj.cases[0].message)

        # 5) Worker exited non-zero after writing ok=True JSON
        out_nz = _execute_prepared_unit(
            _FakeCtx(
                _FakeProc(2, "", "late exit error", 15.0, False),
                {out_uri: '{"ok": true, "unit_error": "", "cases": []}'},
            ),  # type: ignore[arg-type]
            dummy_hp,
            unit,
            timeout_sec=5.0,
            network_enabled=False,
        )
        self.assertFalse(out_nz.ok)
        self.assertTrue(any(c.status == "error" and "non-zero rc=2" in c.message for c in out_nz.cases))

