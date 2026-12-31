"""Dev 2.0 public SDK (`yscb.dev.sdk`) pure-contract and cross-module call tests."""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path
import sys

from core.surface.sdk import ErrorCode
from core.surface.sdk.advanced import JsonValue as CoreJsonValue
import types as _types
from typing import get_type_hints

import dev.models as dev_models
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    requires,
    test_timeout,
)
import yscb.dev.sdk as dev_sdk


class TestDevSdkPureContract(LogicalTestFixture):
    """Verify `yscb.dev.sdk` single-source identity, pure-contract AST, and worker shim behavior."""

    def test_sdk_identity_and_task_refs_alignment(self) -> None:
        self.assertIs(dev_models.CheckModuleInput, dev_sdk.CheckModuleInput)
        self.assertIs(dev_models.BuildModuleOutput, dev_sdk.BuildModuleOutput)
        self.assertIs(dev_models.DevConfig, dev_sdk.DevConfig)
        self.assertIs(dev_models.CheckFinding, dev_sdk.CheckFinding)
        self.assertIs(dev_models.CheckValidatorContribution, dev_sdk.CheckValidatorContribution)
        self.assertIs(dev_models.CheckValidatorInput, dev_sdk.CheckValidatorInput)
        self.assertIs(dev_models.CheckValidatorOutput, dev_sdk.CheckValidatorOutput)
        self.assertIs(dev_models.DEV_EXTENSION_POINTS, dev_sdk.DEV_EXTENSION_POINTS)
        self.assertEqual([ep.name for ep in dev_sdk.DEV_EXTENSION_POINTS], ["check_validators"])
        self.assertEqual(dev_sdk.DEV_EXTENSION_POINTS[0].merge_strategy.value, "extend")
        self.assertEqual(str(dev_sdk.DEV_CREATE_REF.task_id), "dev.create")
        self.assertEqual(str(dev_sdk.DEV_CHECK_REF.task_id), "dev.check")
        self.assertEqual(str(dev_sdk.DEV_BUILD_REF.task_id), "dev.build")
        self.assertEqual(str(dev_sdk.DEV_BUMP_REF.task_id), "dev.bump")
        self.assertEqual(str(dev_sdk.DEV_TEST_REF.task_id), "dev.test")
        for sym_name in dev_sdk.__all__:
            self.assertTrue(hasattr(dev_sdk, sym_name), f"Missing exported SDK symbol: {sym_name}")
        from core.surface.sdk import DispatchMode
        import module_entry as dev_entry

        dev_mod = dev_entry.DevModule()
        dev_tasks = {str(bt.metadata.task_id): bt.metadata for bt in dev_mod.to_yscb_module().tasks()}
        cold_only_expected = {
            "dev.create", "dev.check", "dev.build", "dev.test",
            "dev.change.add", "dev.change.list", "dev.change.clear",
            "dev.manifest.show", "dev.manifest.set", "dev.manifest.dep", "dev.manifest.pip",
            "dev.release_check", "dev.bump", "dev.index_patch",
        }
        for tid in cold_only_expected:
            self.assertIn(tid, dev_tasks, f"Missing dev task {tid}")
            self.assertEqual(dev_tasks[tid].dispatch_mode, DispatchMode.COLD_ONLY, f"Expected {tid} to be COLD_ONLY")
        self.assertEqual(dev_tasks["dev.health_check"].dispatch_mode, DispatchMode.HYBRID)
        self.assertIs(dev_sdk.JsonValue, CoreJsonValue)
        hints = get_type_hints(dev_sdk.CheckValidatorInput, include_extras=True)
        self.assertIn("tasks_index", hints)
        # Cross-module consumer importing only CheckValidatorInput (without JsonValue)
        cmod_name = "_yscb_test_dev_sdk_consumer"
        cmod = _types.ModuleType(cmod_name)
        sys.modules[cmod_name] = cmod
        try:
            exec(
                "from __future__ import annotations\n"
                "from yscb.dev.sdk import CheckValidatorInput\n"
                "class Wrapper:\n"
                "    req: CheckValidatorInput\n",
                cmod.__dict__,
            )
            self.assertNotIn("JsonValue", cmod.__dict__)
            w_hints = get_type_hints(cmod.Wrapper, include_extras=True)
            self.assertIs(w_hints["req"], dev_sdk.CheckValidatorInput)
        finally:
            sys.modules.pop(cmod_name, None)

    def test_sdk_source_has_zero_private_imports(self) -> None:
        sdk_path = Path(inspect.getfile(dev_sdk))
        tree = ast.parse(sdk_path.read_text(encoding="utf-8"), filename=str(sdk_path))
        allowed_roots = {"__future__", "dataclasses", "enum", "typing", "core"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    top = al.name.split(".", 1)[0]
                    self.assertIn(top, allowed_roots, f"Unexpected import in sdk.py: {al.name}")
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "sdk.py must not use relative imports")
                mod_name = node.module or ""
                top = mod_name.split(".", 1)[0]
                self.assertIn(top, allowed_roots, f"Unexpected from-import in sdk.py: {mod_name}")
                if top == "core":
                    self.assertIn(
                        mod_name,
                        {"core.surface.sdk", "core.surface.sdk.advanced"},
                        f"sdk.py must only import core.surface.sdk(.advanced), got {mod_name}",
                    )

    def test_worker_sdk_shim_rejects_missing_module_cleanly(self) -> None:
        missing_mod = "yscb.nonexistent_mod_xyz_404.sdk"
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module(missing_mod)
        self.assertNotIn("yscb.nonexistent_mod_xyz_404", sys.modules)
        self.assertNotIn(missing_mod, sys.modules)
        for bad_pkg in ("../escape", "a/b", "C:evil", "a\\b"):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(f"yscb.{bad_pkg}.sdk")
        for bad_sub in ("1bad", "a\\b", "bad\x00sub"):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(f"yscb.dev.sdk.{bad_sub}")


class TestDevSdkCrossModuleCall(WorkspaceTestFixture):
    """Verify downstream module imports `yscb.dev.sdk` and invokes `dev` tasks via `ctx.call`."""

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_downstream_module_calls_dev_via_public_sdk(self) -> None:
        consumer_entry = (
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
            "from yscb.dev.sdk import (\n"
            "    DEV_CHECK_REF,\n"
            "    DEV_CREATE_REF,\n"
            "    CheckModuleInput,\n"
            "    CreateModuleInput,\n"
            ")\n"
            "\n"
            "class ConsumerModule(Module):\n"
            '    id = "consumer_mod"\n'
            '    description = "Downstream consumer calling dev via yscb.dev.sdk"\n'
            "\n"
            '    @task(cli=("scaffold-and-check",), summary="Create and check a module", security=SecurityTier.SAFE)\n'
            "    def scaffold_and_check(self, ctx: TaskContext) -> str:\n"
            '        c_out = ctx.call(DEV_CREATE_REF, CreateModuleInput(name="sdk_spawned", desc="Spawned via SDK"))\n'
            "        if not c_out.ok or c_out.value is None:\n"
            '            return f"create_err:{c_out.error}"\n'
            '        k_out = ctx.call(DEV_CHECK_REF, CheckModuleInput(name="sdk_spawned"))\n'
            "        if not k_out.ok or k_out.value is None:\n"
            '            return f"check_err:{k_out.error}"\n'
            '        return f"ok:{c_out.value.module_id}:{k_out.value.all_ok}"\n'
        )
        self.create_mock_source_module(
            "consumer_mod",
            entry_source=consumer_entry,
            manifest_extra={"dependencies": {"core": ">=2.0.0.0", "dev": ">=2.0.0.0"}},
        )
        build_res = self.run_cli(["dev", "build", "consumer_mod"])
        self.assertEqual(build_res.returncode, 0, f"Build consumer_mod failed: {build_res.stderr}\n{build_res.stdout}")
        inst_res = self.run_cli(["install", "consumer_mod@build", "--force"])
        self.assertEqual(inst_res.returncode, 0, f"Install consumer_mod failed: {inst_res.stderr}\n{inst_res.stdout}")

        run_res = self.run_cli(["consumer_mod", "scaffold-and-check"])
        self.assertEqual(run_res.returncode, 0, f"consumer_mod call failed: {run_res.stderr}\n{run_res.stdout}")
        self.assertIn("ok:sdk_spawned:True", run_res.stdout)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_undeclared_downstream_cannot_import_dev_sdk(self) -> None:
        rogue_entry = (
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
            "from yscb.dev.sdk import DEV_CHECK_REF\n"
            "\n"
            "class RogueModule(Module):\n"
            '    id = "rogue_mod"\n'
            '    description = "Missing dev dependency"\n'
            "\n"
            '    @task(cli=("probe",), summary="Probe", security=SecurityTier.SAFE)\n'
            "    def probe(self, ctx: TaskContext) -> str:\n"
            "        _ = ctx\n"
            "        return DEV_CHECK_REF.task_id\n"
        )
        self.create_mock_source_module("rogue_mod", entry_source=rogue_entry)
        with self.client() as cli:
            chk = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_CHECK_REF, dev_sdk.CheckModuleInput(name="rogue_mod", static_only=True)),
            )
            self.assertFalse(chk.all_ok)
            self.assertIn("INVALID_YSCB_SDK_IMPORT", {it.rule_id for it in chk.reports[0].issues})

            bld = cli.call(dev_sdk.DEV_BUILD_REF, dev_sdk.BuildModuleInput(name="rogue_mod", no_check=True))
            assert_outcome_error(self, bld, ErrorCode.BUSINESS_FAILURE, contains="Direct dependency gate denied")
