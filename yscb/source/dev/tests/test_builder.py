"""Dev 2.0 deterministic contract builder (`dev build`) self-hosted tests."""

from __future__ import annotations

import json
import shutil
import zipfile

from core.metadata.contributes import ContributesSchemaBundle
from core.surface.bootstrap import WorkspaceKernelFactory
from core.surface.sdk import ErrorCode, HostPath, ProgressEvent
from core.surface.sdk.advanced import ModuleId

from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    requires,
)
from yscb.dev.sdk import (
    DEV_BUILD_REF,
    DEV_CREATE_REF,
    BuildModuleInput,
    CreateModuleInput,
)

_CONTRACTS_DEMO_ENTRY: str = (
    "from __future__ import annotations\n"
    "from dataclasses import dataclass\n"
    "from typing import Annotated\n"
    "from core.surface.sdk import (\n"
    "    ContribField,\n"
    "    ExtensionPointSpec,\n"
    "    MergeStrategy,\n"
    "    Module,\n"
    "    SecurityTier,\n"
    "    TaskContext,\n"
    "    task,\n"
    ")\n"
    "\n"
    "@dataclass(frozen=True, slots=True)\n"
    "class SampleConfig:\n"
    "    retries: int = 3\n"
    "\n"
    "@dataclass(frozen=True, slots=True)\n"
    "class HookContribution:\n"
    "    tags: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()\n"
    "\n"
    "class ContractsDemoModule(Module):\n"
    '    id = "contracts_demo"\n'
    '    description = "Demo module with config_type and extension_points"\n'
    "    config_type = SampleConfig\n"
    "    extension_points = (\n"
    "        ExtensionPointSpec(\n"
    '            name="hooks",\n'
    "            payload_type=HookContribution,\n"
    '            description="Demo hook point",\n'
    "        ),\n"
    "    )\n"
    "\n"
    '    @task(cli=("ping",), summary="Ping demo", security=SecurityTier.SAFE)\n'
    "    def ping(self, ctx: TaskContext) -> str:\n"
    "        _ = ctx\n"
    '        return "pong"\n'
)

_TIER1_LAZY_ENTRY: str = (
    "from __future__ import annotations\n"
    "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
    "\n"
    "class Tier1LazyModule(Module):\n"
    '    id = "tier1_lazy"\n'
    '    description = "Tier 1 lazy import module"\n'
    "\n"
    '    @task(cli=("info",), summary="Show info", security=SecurityTier.SAFE)\n'
    "    def info(self, ctx: TaskContext) -> str:\n"
    "        _ = ctx\n"
    '        return "lazy-ok"\n'
)

_TIER1_EAGER_ENTRY: str = (
    "from __future__ import annotations\n"
    "import nonexistent_pkg_xyz_999\n"
    "from core.surface.sdk import Module\n"
    "\n"
    "class Tier1EagerModule(Module):\n"
    '    id = "tier1_eager"\n'
    '    description = "Tier 1 eager import module"\n'
    "    _ref = nonexistent_pkg_xyz_999\n"
)


class TestDevBuilder(WorkspaceTestFixture):
    """Verify deterministic `.build.zip`, contract compilation, Tier 1 behavior, and pre-build checks."""

    def test_build_deterministic_zip_and_clean_vs_no_clean(self) -> None:
        src_dir = self.create_mock_source_module(
            "contracts_demo",
            version="1.2.3.4",
            entry_source=_CONTRACTS_DEMO_ENTRY,
        )
        (src_dir / "tests").mkdir(parents=True, exist_ok=True)
        (src_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
        with self.client() as cli:
            first = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="contracts_demo")))
            second = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="contracts_demo")))
            self.assertTrue(first.all_ok and second.all_ok)
            self.assertEqual(first.results[0].sha256, second.results[0].sha256)
            self.assertEqual(
                set(first.results[0].contracts),
                {"tasks.index.json", "config.schema.json", "contributes/_schema.json"},
            )

            src_dir = self.sandbox.yscb_root / "source" / "contracts_demo"
            self.assertFalse((src_dir / "tasks.index.json").exists(), "Build must not pollute source/")
            zip_path = self.sandbox.yscb_root / ".build" / "contracts_demo" / "1.2.3.4.build.zip"
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path, "r") as zf:
                infos = zf.infolist()
                names = {zi.filename for zi in infos}
                self.assertIn("tasks.index.json", names)
                self.assertIn("config.schema.json", names)
                self.assertIn("contributes/_schema.json", names)
                self.assertIn("tests/__init__.py", names)
                self.assertNotIn(".yscbignore", names)
                self.assertTrue(all(zi.create_system == 3 for zi in infos))
                self.assertTrue(all(zi.date_time == (2020, 1, 1, 0, 0, 0) for zi in infos))
                schema_doc = json.loads(zf.read("contributes/_schema.json").decode("utf-8"))
                self.assertEqual(schema_doc.get("target_module"), "contracts_demo")

            stale_marker = self.sandbox.yscb_root / ".build" / "contracts_demo" / "stale.zip"
            stale_marker.write_bytes(b"stale")
            assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="contracts_demo", no_clean=True)))
            self.assertTrue(stale_marker.is_file(), "--no-clean must preserve stale files")
            assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="contracts_demo")))
            self.assertFalse(stale_marker.exists(), "Default build must clean stale files")

    def test_build_tier1_lazy_vs_eager_without_implicit_venv(self) -> None:
        self.create_mock_source_module(
            "tier1_lazy",
            entry_source=_TIER1_LAZY_ENTRY,
            manifest_extra={"pip_dependencies": {"nonexistent-pkg-xyz": ">=1.0.0"}},
        )
        self.create_mock_source_module(
            "tier1_eager",
            entry_source=_TIER1_EAGER_ENTRY,
            manifest_extra={"pip_dependencies": {"nonexistent-pkg-xyz-999": ">=1.0.0"}},
        )
        with self.client() as cli:
            lazy_out = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="tier1_lazy")))
            self.assertTrue(lazy_out.all_ok)
            self.assertEqual(lazy_out.results[0].tier, 1)
            self.assertEqual(lazy_out.results[0].compiled_with, "core_subprocess")
            self.assertFalse((self.sandbox.yscb_root / ".venv").exists())

            eager_outcome = cli.call(DEV_BUILD_REF, BuildModuleInput(name="tier1_eager"))
            err = assert_outcome_error(self, eager_outcome, ErrorCode.ENV_BUILD_FAILED)
            self.assertTrue(bool(err.remediation), "Missing .venv error must carry remediation")
            self.assertFalse((self.sandbox.yscb_root / ".venv").exists())

    def test_build_precheck_blocks_and_all_partial_failure_preserves_prev(self) -> None:
        io_dir = self.create_mock_source_module("io_mod")
        (io_dir / "bad_io.py").write_text(
            "from __future__ import annotations\n"
            "def read_raw() -> object:\n"
            "    return open('a.txt')\n",
            encoding="utf-8",
        )
        self.create_mock_source_module("clean_mod")
        prev_zip = self.sandbox.yscb_root / ".build" / "io_mod" / "prev.build.zip"
        prev_zip.parent.mkdir(parents=True, exist_ok=True)
        prev_zip.write_bytes(b"keep-prev")

        with self.client() as cli:
            blocked = cli.call(DEV_BUILD_REF, BuildModuleInput(name="io_mod"))
            assert_outcome_error(self, blocked, ErrorCode.BUSINESS_FAILURE)
            self.assertTrue(prev_zip.is_file(), "Pre-build failure must preserve previous .build/<mod>/")

            partial = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(all=True)))
            self.assertFalse(partial.all_ok)
            self.assertEqual(partial.exit_code(), 1)
            self.assertTrue(prev_zip.is_file())
            self.assertTrue((self.sandbox.yscb_root / ".build" / "clean_mod" / "0.1.0.0.build.zip").is_file())

            bypassed = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="io_mod", no_check=True)))
            self.assertTrue(bypassed.all_ok)
            self.assertEqual(bypassed.exit_code(), 0)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_build_and_install_at_build_dogfood(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(DEV_CREATE_REF, CreateModuleInput(name="dog_mod", desc="Dogfood test")))
            built = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="dog_mod")))
            self.assertTrue(built.all_ok)

        res = self.run_cli(["install", "dog_mod@build", "--force"])
        self.assertEqual(res.returncode, 0, f"install dog_mod@build failed: {res.stderr}\n{res.stdout}")
        installed_dir = self.sandbox.yscb_root / ".modules" / "dog_mod"
        self.assertTrue((installed_dir / "tasks.index.json").is_file())
        self.assertFalse((installed_dir / "configurable").exists(), "Installed module must strip configurable/")

        st_res = self.run_cli(["dog_mod", "status"])
        self.assertEqual(st_res.returncode, 0, f"dog_mod status failed: {st_res.stderr}")
        self.assertIn("[dog_mod] ok=True", st_res.stdout)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_core_builtin_compile_and_fallback_probe_schema_round_trip(self) -> None:
        core_src = self.sandbox.yscb_root / "source" / "core"
        (core_src / "core").mkdir(parents=True, exist_ok=True)
        core_mf_obj = json.loads((self.sandbox.yscb_root / ".modules" / "core" / "manifest.json").read_text(encoding="utf-8"))
        core_mf_obj["version"] = "2.0.0.0"
        (core_src / "manifest.json").write_text(json.dumps(core_mf_obj, indent=2) + "\n", encoding="utf-8")
        (core_src / "README.md").write_text("# `core`\n\nCore stub for contract compilation test.\n", encoding="utf-8")
        (core_src / "core" / "__init__.py").write_text('"""Core package entry stub."""\n', encoding="utf-8")

        demo_src = self.create_mock_source_module(
            "probe_demo",
            version="1.2.3.4",
            entry_source=_CONTRACTS_DEMO_ENTRY.replace('id = "contracts_demo"', 'id = "probe_demo"'),
        )
        installed_demo = self.sandbox.yscb_root / ".modules" / "probe_demo"
        shutil.copytree(demo_src, installed_demo)
        host_cfg_path = self.sandbox.host_dir / "yscb.config.json"
        host_cfg = json.loads(host_cfg_path.read_text(encoding="utf-8"))
        host_cfg["installed_modules"]["probe_demo"] = {
            "version": "1.2.3.4",
            "installed_at": "2026-12-19T00:00:00Z",
            "provider": str(self.sandbox.provider_dir),
        }
        host_cfg_path.write_text(json.dumps(host_cfg, indent=2) + "\n", encoding="utf-8")

        with self.client() as cli:
            core_bld = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="core")))
            self.assertTrue(core_bld.all_ok)
            self.assertEqual(core_bld.results[0].compiled_with, "core_builtin")
            core_zip = self.sandbox.yscb_root / ".build" / "core" / "2.0.0.0.build.zip"
            with zipfile.ZipFile(core_zip, "r") as zf:
                self.assertIn("tasks.index.json", zf.namelist())
                self.assertIn("contributes/_schema.json", zf.namelist())
                core_bundle = ContributesSchemaBundle.from_json(
                    json.loads(zf.read("contributes/_schema.json").decode("utf-8"))
                )
                self.assertEqual(core_bundle.target_module, ModuleId("core"))

        kernel = WorkspaceKernelFactory.create(
            host_dir=HostPath(str(self.sandbox.host_dir)),
            yscb_root=HostPath(str(self.sandbox.yscb_root)),
            force_cold=True,
        )
        try:
            kernel.ensure_installed_tasks_indices((ModuleId("probe_demo"),))
            probed_schema = installed_demo / "contributes" / "_schema.json"
            self.assertTrue(probed_schema.is_file(), "Fallback probe must materialize contributes/_schema.json")
            probed_bundle = ContributesSchemaBundle.from_json(json.loads(probed_schema.read_text(encoding="utf-8")))
            self.assertEqual(probed_bundle.target_module, ModuleId("probe_demo"))
        finally:
            kernel.close()

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_build_release_deterministic_no_side_effects_preserves_existing_release_files(self) -> None:
        from yscb.dev.sdk import ChangeAddInput, DEV_BUMP_REF, DEV_CHANGE_ADD_REF, ReleaseModuleInput

        mod_dir = self.create_mock_source_module("rel_build_mod", version="0.1.0.0")
        (mod_dir / "tests").mkdir(parents=True, exist_ok=True)
        (mod_dir / "tests" / "test_dummy.py").write_text("x = 1\n", encoding="utf-8")
        changes_dir = mod_dir / ".changes"
        changes_dir.mkdir(parents=True, exist_ok=True)
        pending_frag = changes_dir / "pending.json"
        pending_frag.write_text('{"bump":"patch","urgency":"optional","summary":"keep me"}\n', encoding="utf-8")

        rel_dir = self.sandbox.yscb_root / "release" / "rel_build_mod"
        rel_dir.mkdir(parents=True, exist_ok=True)
        sentinel_index = rel_dir / "index.json"
        sentinel_index.write_text('{"versions":["0.0.1.0"]}\n', encoding="utf-8")
        sentinel_old_zip = rel_dir / "0.0.1.0.zip"
        sentinel_old_zip.write_bytes(b"historic-zip-bytes")
        orig_manifest = (mod_dir / "manifest.json").read_text(encoding="utf-8")

        with self.client() as cli:
            out1 = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="rel_build_mod", release=True)))
            self.assertTrue(out1.all_ok)
            rec1 = out1.results[0]
            self.assertEqual(rec1.archive_uri, "module.release://rel_build_mod/0.1.0.0.zip")
            self.assertIn("rel_build_mod@0.1.0.0 ", out1.render_text())
            self.assertNotIn(".build", out1.render_text())

            built_zip = rel_dir / "0.1.0.0.zip"
            self.assertTrue(built_zip.is_file())
            with zipfile.ZipFile(built_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("tasks.index.json", names)
                self.assertFalse(any(n.startswith("tests/") for n in names))
                self.assertFalse(any(n.startswith(".changes/") for n in names))

            # Zero state mutation: index.json, old zip, manifest.json, and .changes/ untouched
            self.assertEqual(sentinel_index.read_text(encoding="utf-8"), '{"versions":["0.0.1.0"]}\n')
            self.assertEqual(sentinel_old_zip.read_bytes(), b"historic-zip-bytes")
            self.assertEqual((mod_dir / "manifest.json").read_text(encoding="utf-8"), orig_manifest)
            self.assertTrue(pending_frag.is_file())

            # Deterministic repeat build and exact sha256 parity with dev bump
            out2 = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(name="rel_build_mod", release=True)))
            self.assertEqual(out1.results[0].sha256, out2.results[0].sha256)

            pending_frag.unlink()
            sentinel_index.unlink()
            assert_outcome_ok(
                self,
                cli.call(DEV_CHANGE_ADD_REF, ChangeAddInput(name="rel_build_mod", patch=True, summary="Bump parity")),
            )
            bumped = assert_outcome_ok(
                self,
                cli.call(
                    DEV_BUMP_REF,
                    ReleaseModuleInput(name="rel_build_mod"),
                    approval_scope=frozenset({DEV_BUMP_REF.task_id}),
                ),
            )
            self.assertTrue(bumped.all_ok)
            bump_rec = bumped.results[0]
            rebuilt = assert_outcome_ok(
                self,
                cli.call(DEV_BUILD_REF, BuildModuleInput(name="rel_build_mod", release=True)),
            )
            self.assertEqual(rebuilt.results[0].version, bump_rec.new_version)
            self.assertEqual(rebuilt.results[0].sha256, bump_rec.sha256)

            # Pre-check failure must not overwrite existing release zip
            bad_mod = self.create_mock_source_module("bad_rel_mod", version="0.1.0.0")
            (bad_mod / "bad.py").write_text('def f():\n    return open("x.txt")\n', encoding="utf-8")
            bad_out = assert_outcome_ok(self, cli.call(DEV_BUILD_REF, BuildModuleInput(all=True, release=True)))
            bad_rec = next(r for r in bad_out.results if r.module_id == "bad_rel_mod")
            self.assertFalse(bad_rec.ok)
            self.assertFalse((self.sandbox.yscb_root / "release" / "bad_rel_mod" / "0.1.0.0.zip").exists())

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_build_emits_structured_progress(self) -> None:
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
