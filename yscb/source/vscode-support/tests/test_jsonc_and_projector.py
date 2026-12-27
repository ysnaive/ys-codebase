"""Unit and integration tests for JSONC patching, SDK stub bridge, schema projection, and sync/revert."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from core.surface.sdk import (
    Empty,
    ErrorCode,
    ModuleLifecycleEventPayload,
    SemanticUri,
    YscbError,
)
from dev.testing import LogicalTestFixture, WorkspaceTestFixture

from module_entry import _map_self_removing
from sdk import VSCODE_REVERT_REF, VSCODE_STATUS_REF, VSCODE_SYNC_REF, VscodeSyncInput
from vscode_support._paths import rel_posix_path, zero_touch_write_bytes
from vscode_support.jsonc import (
    MANAGED_SETTINGS_KEYS,
    parse_jsonc_object,
    patch_jsonc_top_level,
)


class _FlakyPermissionVfs:
    """Minimal ScopedVfs double that raises PermissionError N times before writing."""

    def __init__(self, fail_times: int) -> None:
        self._fail_times = fail_times
        self.attempts = 0
        self.stored: bytes | None = None

    def exists(self, _uri: SemanticUri) -> bool:
        return self.stored is not None

    def read_bytes(self, _uri: SemanticUri) -> bytes:
        assert self.stored is not None
        return self.stored

    def write_bytes(self, _uri: SemanticUri, data: bytes) -> None:
        self.attempts += 1
        if self.attempts <= self._fail_times:
            raise PermissionError("simulated Windows lock")
        self.stored = data


class TestJsoncAndHelpers(LogicalTestFixture):
    """Verify token-preserving JSONC patching, comma/comment invariants, and PermissionError backoff."""

    def test_jsonc_preserves_comments_unmanaged_trailing_commas_and_strips_tail_comma_on_revert(self) -> None:
        raw = (
            "{\n"
            "  /* Block header comment */\n"
            "  \"editor.rulers\": [80, 120,], // unmanaged trailing comma preserved\n"
            "  \"editor.tabSize\": 2 // tail property without comma\n"
            "}\n"
        )
        patched = patch_jsonc_top_level(
            raw,
            updates={
                "python.analysis.stubPath": "./yscb/.cache/vscode-support/typings",
                "_yscb_managed": {"schema_version": 2, "stubPath": "./yscb/.cache/vscode-support/typings"},
            },
            managed_keys=MANAGED_SETTINGS_KEYS,
        )
        self.assertIn("/* Block header comment */", patched)
        self.assertIn("[80, 120,]", patched)
        self.assertIn('"editor.tabSize": 2, // tail property without comma', patched)
        parsed = parse_jsonc_object(patched)
        self.assertEqual(parsed["editor.tabSize"], 2)
        self.assertEqual(parsed["python.analysis.stubPath"], "./yscb/.cache/vscode-support/typings")

        # Revert removes managed keys and strips dangling comma on editor.tabSize while keeping its inline comment
        reverted = patch_jsonc_top_level(
            patched,
            updates={},
            removals=frozenset({"python.analysis.stubPath", "_yscb_managed"}),
            managed_keys=MANAGED_SETTINGS_KEYS,
        )
        self.assertIn('"editor.tabSize": 2 // tail property without comma', reverted)
        self.assertNotIn("_yscb_managed", reverted)
        self.assertNotIn("python.analysis.stubPath", reverted)
        reparsed = parse_jsonc_object(reverted)
        self.assertEqual(reparsed, {"editor.rulers": [80, 120], "editor.tabSize": 2})

    def test_jsonc_rejects_corrupt_or_non_object_inputs(self) -> None:
        for bad in ("[1, 2, 3]", '{"a": 1', '{"a": "unterminated}', '{"a": NaN}'):
            with self.assertRaises(YscbError) as ctx_err:
                patch_jsonc_top_level(bad, updates={"_yscb_managed": {"schema_version": 2}})
            self.assertEqual(ctx_err.exception.detail.code, ErrorCode.CONFIG_INVALID)

    def test_permission_retry_and_self_removing_mapper(self) -> None:
        vfs = _FlakyPermissionVfs(fail_times=2)
        changed = zero_touch_write_bytes(vfs, SemanticUri("project", ".vscode/settings.json"), b"{}\n", retry_permission=True)
        self.assertTrue(changed)
        self.assertEqual(vfs.attempts, 3)
        # Zero-touch skips write when identical
        changed2 = zero_touch_write_bytes(vfs, SemanticUri("project", ".vscode/settings.json"), b"{}\n", retry_permission=True)
        self.assertFalse(changed2)
        self.assertEqual(vfs.attempts, 3)

        # Self-removing event mapper only fires for vscode-support
        self.assertIsNone(_map_self_removing([ModuleLifecycleEventPayload(modules=("ast", "dev"))]))
        self.assertEqual(_map_self_removing([ModuleLifecycleEventPayload(modules=("ast", "vscode-support"))]), Empty())

        # Pure-string Windows drive/case relative path
        self.assertEqual(rel_posix_path("C:\\Work\\Proj", "c:\\work\\yscb\\config"), "../yscb/config")
        self.assertIsNone(rel_posix_path("C:\\Work\\Proj", "D:\\Other"))


class TestWorkspaceProjectorAndBridge(WorkspaceTestFixture):
    """End-to-end sandbox tests for sync, Zero-Touch idempotency, SDK Regular Package bridge, and revert."""

    def test_sync_idempotency_sdk_bridge_and_revert(self) -> None:
        project_root = self.sandbox.project_dir
        yscb_root = self.sandbox.yscb_root
        settings_path = project_root / ".vscode" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        # Include unmanaged trailing comma + tail property without comma + inline comment + root yscb.py
        settings_path.write_text(
            "{\n"
            "  /* User comment */\n"
            "  \"editor.rulers\": [80, 120,],\n"
            "  \"editor.tabSize\": 4 // keep inline comment\n"
            "}\n",
            encoding="utf-8",
        )
        # Create two mock source modules: one single-file sdk.py, one package sdk/__init__.py
        mod_a = self.create_mock_source_module("demo-alpha", version="1.0.0.0")
        (mod_a / "sdk.py").write_text("ALPHA_VAL = 1\n", encoding="utf-8")
        mod_b = self.create_mock_source_module("demo-beta", version="1.0.0.0")
        (mod_b / "sdk").mkdir(parents=True, exist_ok=True)
        (mod_b / "sdk" / "__init__.py").write_text("BETA_VAL = 2\n", encoding="utf-8")
        (mod_b / "sdk" / "sub.py").write_text("SUB_VAL = 3\n", encoding="utf-8")

        c = self.client()
        rep1 = self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
        self.assertTrue(rep1.ok)
        self.assertTrue(rep1.settings_updated)
        self.assertTrue(rep1.extension_synced)
        self.assertIn("demo-alpha", rep1.bridged_sdk_modules)
        self.assertIn("demo-beta", rep1.bridged_sdk_modules)
        self.assertGreater(rep1.projected_schemas, 0)

        # Verify Regular Package __init__.py files and mirrored SDKs under cache/vscode-support/typings/yscb/
        typings_yscb = yscb_root / ".cache" / "vscode-support" / "typings" / "yscb"
        self.assertTrue((typings_yscb / "__init__.py").is_file())
        self.assertTrue((typings_yscb / "demo_alpha" / "__init__.py").is_file())
        self.assertTrue((typings_yscb / "demo_alpha" / "sdk.py").is_file())
        self.assertTrue((typings_yscb / "demo_beta" / "__init__.py").is_file())
        self.assertTrue((typings_yscb / "demo_beta" / "sdk" / "__init__.py").is_file())
        self.assertTrue((typings_yscb / "demo_beta" / "sdk" / "sub.py").is_file())

        # Verify stubPath set and comments preserved
        s_text = settings_path.read_text(encoding="utf-8")
        self.assertIn("/* User comment */", s_text)
        self.assertIn("[80, 120,]", s_text)
        self.assertIn('"editor.tabSize": 4, // keep inline comment', s_text)
        parsed = parse_jsonc_object(s_text)
        self.assertTrue(str(parsed.get("python.analysis.stubPath", "")).endswith("/typings"))

        # Second sync must be Zero-Touch (mtime_ns unchanged, settings_updated=False)
        mtime_before = settings_path.stat().st_mtime_ns
        rep2 = self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
        self.assertFalse(rep2.settings_updated)
        self.assertEqual(settings_path.stat().st_mtime_ns, mtime_before)

        # Switch demo-alpha from single-file sdk.py to package sdk/__init__.py -> old sdk.py pruned
        (mod_a / "sdk.py").unlink()
        (mod_a / "sdk").mkdir(parents=True, exist_ok=True)
        (mod_a / "sdk" / "__init__.py").write_text("ALPHA_PKG = True\n", encoding="utf-8")
        _ = self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
        self.assertFalse((typings_yscb / "demo_alpha" / "sdk.py").exists())
        self.assertTrue((typings_yscb / "demo_alpha" / "sdk" / "__init__.py").is_file())

        # Status read-only inspection
        st = self.assert_outcome_ok(c.call(VSCODE_STATUS_REF, Empty()))
        self.assertTrue(st.ok and st.status_mode and (not st.dry_run) and st.extension_synced)
        self.assertIn("[STATUS]", st.render_text())
        self.assertTrue(any("Install Workspace Extension" in n for n in rep1.notes))
        self.assertEqual(rep2.notes, ())

        # Revert strips all 2.0 managed settings & removes schemas, extension, and typings
        rev = self.assert_outcome_ok(c.call(VSCODE_REVERT_REF, Empty()))
        self.assertTrue(rev.ok and rev.settings_updated and not rev.extension_synced)
        self.assertFalse((project_root / ".vscode" / "schemas").exists())
        self.assertFalse((project_root / ".vscode" / "extensions" / "yscb-vscode").exists())
        self.assertFalse((yscb_root / ".cache" / "vscode-support" / "typings").exists())
        rev_text = settings_path.read_text(encoding="utf-8")
        self.assertIn("/* User comment */", rev_text)
        self.assertIn('"editor.tabSize": 4 // keep inline comment', rev_text)
        self.assertEqual(parse_jsonc_object(rev_text), {"editor.rulers": [80, 120], "editor.tabSize": 4})

    def test_custom_stub_path_and_pyrightconfig_conflict_respected(self) -> None:
        project_root = self.sandbox.project_dir
        (project_root / "pyrightconfig.json").write_text(json.dumps({"stubPath": "./custom_stubs"}), encoding="utf-8")
        settings_path = project_root / ".vscode" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text('{"python.analysis.stubPath": "./my_stubs"}\n', encoding="utf-8")
        try:
            c = self.client()
            rep = self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
            self.assertTrue(any("pyrightconfig.json" in w for w in rep.warnings))
            self.assertTrue(any(".vscode/settings.json" in w for w in rep.warnings))
            parsed = parse_jsonc_object(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["python.analysis.stubPath"], "./my_stubs")
        finally:
            (project_root / "pyrightconfig.json").unlink(missing_ok=True)

    def test_managed_final_key_trailing_comma_and_later_pyright_conflict_revert(self) -> None:
        # 1. Final managed key with trailing comma must strip cleanly on removal/update without CONFIG_INVALID
        src = '{\n  "python.analysis.stubPath": "./old",\n  "json.schemas": [{"url": "./u.json"}],\n}\n'
        patched = patch_jsonc_top_level(
            src,
            updates={"json.schemas": [{"url": "./u.json"}]},
            removals=frozenset({"python.analysis.stubPath"}),
            managed_keys=MANAGED_SETTINGS_KEYS,
        )
        self.assertEqual(parse_jsonc_object(patched), {"json.schemas": [{"url": "./u.json"}]})
        self.assertNotIn("],\n}", patched)

        # 2. If sync writes managed stubPath and pyrightconfig.json is added later, revert still cleans up stubPath
        project_root = self.sandbox.project_dir
        settings_path = project_root / ".vscode" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text('{"editor.tabSize": 2}\n', encoding="utf-8")
        c = self.client()
        self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
        self.assertIn("python.analysis.stubPath", parse_jsonc_object(settings_path.read_text(encoding="utf-8")))
        try:
            (project_root / "pyrightconfig.json").write_text(json.dumps({"stubPath": "./ext_stubs"}), encoding="utf-8")
            rep2 = self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
            self.assertTrue(any("pyrightconfig.json" in w for w in rep2.warnings))
            self.assert_outcome_ok(c.call(VSCODE_REVERT_REF, Empty()))
            self.assertNotIn("python.analysis.stubPath", parse_jsonc_object(settings_path.read_text(encoding="utf-8")))
        finally:
            (project_root / "pyrightconfig.json").unlink(missing_ok=True)

    def test_utf8_bom_jsonc_and_status_bundle_hash_check(self) -> None:
        # 1. UTF-8 BOM at start of JSONC parses and patches cleanly
        bom_src = '\ufeff{\n  // user comment\n  "editor.tabSize": 4\n}\n'
        self.assertEqual(parse_jsonc_object(bom_src), {"editor.tabSize": 4})
        patched = patch_jsonc_top_level(
            bom_src,
            updates={"python.analysis.stubPath": "./yscb/.cache/vscode-support/typings"},
            managed_keys=MANAGED_SETTINGS_KEYS,
        )
        self.assertEqual(
            parse_jsonc_object(patched),
            {"editor.tabSize": 4, "python.analysis.stubPath": "./yscb/.cache/vscode-support/typings"},
        )

        # 2. run_status detects dist/extension.js hash drift against yscb-workspace.json
        project_root = self.sandbox.project_dir
        c = self.client()
        self.assert_outcome_ok(c.call(VSCODE_SYNC_REF, VscodeSyncInput(dry_run=False)))
        dist_path = project_root / ".vscode" / "extensions" / "yscb-vscode" / "dist" / "extension.js"
        orig = dist_path.read_bytes()
        try:
            dist_path.write_bytes(orig + b"\n// drifted\n")
            st = self.assert_outcome_ok(c.call(VSCODE_STATUS_REF, Empty()))
            self.assertTrue(any("dist/extension.js" in w for w in st.warnings))
        finally:
            dist_path.write_bytes(orig)

        # 3. health_check returns ok when synced, warn when local extension is removed
        from core.surface.sdk import HealthCheckInput, HealthCheckResult, TaskRef
        from core.surface.sdk.advanced import TaskId

        hc_ref = TaskRef(TaskId("vscode-support.health_check"), HealthCheckInput, HealthCheckResult)
        hc_ok = self.assert_outcome_ok(c.call(hc_ref, HealthCheckInput()))
        self.assertEqual(hc_ok.status, "ok")
        self.assert_outcome_ok(c.call(VSCODE_REVERT_REF, Empty()))
        hc_warn = self.assert_outcome_ok(c.call(hc_ref, HealthCheckInput()))
        self.assertEqual(hc_warn.status, "warn")
        self.assertIn("vscode sync", hc_warn.items[0].remediation_cmd or "")


if __name__ == "__main__":
    unittest.main()
