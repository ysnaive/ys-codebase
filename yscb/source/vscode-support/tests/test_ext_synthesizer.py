"""Tests for Route A extension synthesizer, ViewProtocol v1 contracts, and dev check validator."""

from __future__ import annotations

import json
import unittest

from core.surface.sdk import SemanticUri
from core.surface.sdk.advanced import TaskId
from dev.testing import LogicalTestFixture, WorkspaceTestFixture

from sdk import (
    CONTRIB_ID_PATTERN,
    ContributedViewSpec,
    QuickPickItemSpec,
    StatusBarBadgeResponse,
    VSCODE_EXTENSION_POINTS,
    ViewActionSpec,
    ViewNode,
    ViewNodeCommand,
    ViewTreeResponse,
    VscodeSupportConfig,
    WorkspaceDiagnosticItem,
    WorkspaceDiagnosticsResponse,
    validate_contrib_identifier,
)


class TestSdkContractsAndWhitelist(LogicalTestFixture):
    """Verify sdk.py DataclassCodec/compile_extension_points roundtrip and CONTRIB_ID_PATTERN."""

    def test_sdk_extension_points_and_dto_construction(self) -> None:
        point_names = {p.name for p in VSCODE_EXTENSION_POINTS}
        self.assertEqual(point_names, {"views", "status_bar", "json_schemas", "diagnostics"})

        tree = ViewTreeResponse(
            nodes=(
                ViewNode(
                    id="root",
                    label="Active Plan",
                    icon="checklist",
                    icon_color="green",
                    expanded=True,
                    command=ViewNodeCommand(
                        kind="pick_and_run",
                        task_id=TaskId("demo.run"),
                        pick_arg_key="target",
                        pick_items=(QuickPickItemSpec(label="A", value="a"),),
                    ),
                    action_ids=("open_plan",),
                    children=(ViewNode(id="child", label="plan.md"),),
                ),
            ),
        )
        self.assertEqual(tree.protocol_version, 1)
        self.assertEqual(tree.nodes[0].children[0].label, "plan.md")

        badge = StatusBarBadgeResponse(text="YSCB", severity="normal")
        self.assertTrue(badge.visible)
        diags = WorkspaceDiagnosticsResponse(
            items=(WorkspaceDiagnosticItem(file_uri=SemanticUri("project", "a.py"), message="err"),)
        )
        self.assertEqual(len(diags.items), 1)

    def test_contrib_identifier_and_duplicate_action_rejection(self) -> None:
        self.assertEqual(validate_contrib_identifier("valid_id_1", label="test"), "valid_id_1")
        for bad in ("bad-dash", "bad.dot", "bad/slash", "bad||pipe", "bad space", "Upper", "1digit", ""):
            self.assertIsNone(CONTRIB_ID_PATTERN.fullmatch(bad))
            with self.assertRaises(ValueError):
                validate_contrib_identifier(bad, label="id")
            with self.assertRaises(ValueError):
                ViewActionSpec(id=bad, title="Run", task_id=TaskId("demo.run"))

        dup_act = ViewActionSpec(id="run_now", title="Run", task_id=TaskId("demo.run"))
        with self.assertRaises(ValueError):
            ContributedViewSpec(
                title="View",
                provider_task=TaskId("demo.tree"),
                header_actions=(dup_act, dup_act),
            )
        with self.assertRaises(ValueError):
            ContributedViewSpec(
                title="View",
                provider_task=TaskId("demo.tree"),
                item_actions=(dup_act, dup_act),
            )
        with self.assertRaises(ValueError):
            VscodeSupportConfig(status_poll_ms=100)

        cfg_norm = VscodeSupportConfig(hidden_modules=("knowledge-db", "dev", "knowledge-db"))
        self.assertEqual(cfg_norm.hidden_modules, ("dev", "knowledge-db"))
        for bad_mod in ("", "BadUpper", "bad/slash", "1bad", "bad space"):
            with self.assertRaises(ValueError):
                VscodeSupportConfig(hidden_modules=(bad_mod,))
        with self.assertRaises(ValueError):
            VscodeSupportConfig(hidden_modules=["dev"])  # type: ignore[arg-type]


class TestExtensionSynthesizerAndValidator(WorkspaceTestFixture):
    """Verify Route A package.json synthesis, extensionKind, reverse cleanup, and dev validator."""

    def test_synthesized_extension_manifest_and_reverse_cleanup(self) -> None:
        project_root = self.sandbox.project_dir
        yscb_root = self.sandbox.yscb_root
        c = self.client()

        rep = self.assert_outcome_ok(c.call("vscode-support.sync", {"dry_run": False}))
        self.assertTrue(rep["extension_synced"] if isinstance(rep, dict) else rep.extension_synced)

        # Verify CLI alias 'vscode status --json' works end-to-end
        cli_st = self.assert_cli_ok(self.run_cli(["--cold", "--json", "vscode", "status"]))
        self.assertIn('"extension_synced": true', cli_st.stdout.lower())

        # Verify Core compiled all 4 extension points and config schema for vscode-support
        sc_out = self.assert_outcome_ok(c.call("core.schema.inspect", {"module": "vscode-support"}))
        sc_data = sc_out["data"]
        ctb_props = sc_data["contributes_schema"]["properties"]
        self.assertEqual(set(ctb_props.keys()), {"views", "status_bar", "json_schemas", "diagnostics"})
        self.assertIn("status_poll_ms", sc_data["config_schema"]["properties"])

        ext_dir = project_root / ".vscode" / "extensions" / "yscb-vscode"
        pkg = json.loads((ext_dir / "package.json").read_text(encoding="utf-8"))
        ws_doc = json.loads((ext_dir / "yscb-workspace.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg.get("extensionKind"), ["workspace"])
        self.assertEqual(pkg.get("main"), "./dist/extension.js")
        self.assertEqual(pkg.get("icon"), "resources/yscb-icon.png")
        containers = pkg["contributes"]["viewsContainers"]["activitybar"]
        self.assertEqual(containers[0]["id"], "yscb-explorer")
        view_ids = [v["id"] for v in pkg["contributes"]["views"]["yscb-explorer"]]
        self.assertEqual(view_ids[:2], ["yscb.daemonRuntime", "yscb.modulesConfig"])
        self.assertNotIn("yscb.tasksAndSpaces", view_ids)
        self.assertEqual(ws_doc.get("protocol_version"), 1)
        self.assertEqual(ws_doc.get("hidden_modules"), [])
        self.assertIn("project", ws_doc.get("uri_mounts", {}))
        self.assertNotIn("config.local", ws_doc.get("uri_mounts", {}))
        self.assertTrue((ext_dir / "resources" / "yscb-activity.svg").is_file())
        self.assertTrue((ext_dir / "resources" / "yscb-icon.png").is_file())
        self.assertTrue((ext_dir / "dist" / "extension.js").is_file())
        cmd_ids = {cmd["command"] for cmd in pkg["contributes"]["commands"]}
        self.assertTrue(
            {"yscb.daemonStatusBarMenu", "yscb.openLatestDaemonLog", "yscb.hideModule", "yscb.unhideModule"}
            <= cmd_ids
        )
        item_menus = pkg["contributes"]["menus"]["view/item/context"]
        when_by_cmd = {m["command"]: m["when"] for m in item_menus}
        self.assertIn("act:hide_module", when_by_cmd["yscb.hideModule"])
        self.assertIn("act:unhide_module", when_by_cmd["yscb.unhideModule"])

        # Disabling sync_local_extension & sync_pylance_stubs actively deletes managed directories
        try:
            self.set_module_config(
                "vscode-support",
                {"auto_sync": True, "sync_local_extension": False, "sync_pylance_stubs": False, "status_poll_ms": 2000},
            )
            c2 = self.client()
            rep_off = self.assert_outcome_ok(c2.call("vscode-support.sync", {"dry_run": False}))
            self.assertFalse(rep_off["extension_synced"] if isinstance(rep_off, dict) else rep_off.extension_synced)
            self.assertFalse(ext_dir.exists())
            self.assertFalse((yscb_root / ".cache" / "vscode-support" / "typings").exists())
        finally:
            self.set_module_config(
                "vscode-support",
                {
                    "auto_sync": True,
                    "sync_local_extension": True,
                    "sync_pylance_stubs": True,
                    "status_poll_ms": 2000,
                    "hidden_modules": [],
                },
            )

    def test_hidden_modules_export_and_stub_preservation(self) -> None:
        project_root = self.sandbox.project_dir
        yscb_root = self.sandbox.yscb_root
        ext_dir = project_root / ".vscode" / "extensions" / "yscb-vscode"
        c = self.client()
        self.assert_outcome_ok(c.call("vscode-support.sync", {"dry_run": False}))
        ws_before = json.loads((ext_dir / "yscb-workspace.json").read_text(encoding="utf-8"))
        pkg_sha_before = ws_before.get("package_json_sha256")

        # Setting hidden_modules exports to yscb-workspace.json without changing package.json or removing Pylance stubs
        try:
            self.set_module_config(
                "vscode-support",
                {
                    "auto_sync": True,
                    "sync_local_extension": True,
                    "sync_pylance_stubs": True,
                    "status_poll_ms": 2000,
                    "hidden_modules": ["vscode-support", "dev"],
                },
            )
            c_hid = self.client()
            self.assert_outcome_ok(c_hid.call("vscode-support.sync", {"dry_run": False}))
            ws_hid = json.loads((ext_dir / "yscb-workspace.json").read_text(encoding="utf-8"))
            self.assertEqual(ws_hid.get("hidden_modules"), ["dev", "vscode-support"])
            self.assertEqual(ws_hid.get("package_json_sha256"), pkg_sha_before)
            self.assertTrue(
                (yscb_root / ".cache" / "vscode-support" / "typings" / "yscb" / "vscode_support" / "sdk.py").is_file()
            )
        finally:
            self.set_module_config(
                "vscode-support",
                {
                    "auto_sync": True,
                    "sync_local_extension": True,
                    "sync_pylance_stubs": True,
                    "status_poll_ms": 2000,
                    "hidden_modules": [],
                },
            )

    def test_validator_rejects_bad_contrib_ids_and_skips_missing_extension_src(self) -> None:
        bad_mod = self.create_mock_source_module("bad-contrib", version="1.0.0.0")
        (bad_mod / "contributes").mkdir(parents=True, exist_ok=True)
        (bad_mod / "contributes" / "vscode-support.json").write_text(
            json.dumps(
                {
                    "views": {
                        "bad-view-id": {
                            "title": "Bad",
                            "provider_task": "bad-contrib.tree",
                            "item_actions": [
                                {"id": "ok_id", "title": "A", "task_id": "bad-contrib.run"},
                                {"id": "ok_id", "title": "B", "task_id": "bad-contrib.run"},
                                {"id": "bad||act", "title": "C", "task_id": "bad-contrib.run"},
                            ],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        c = self.client()
        out = self.assert_outcome_ok(
            c.call(
                "vscode-support.validate_contributes_and_bundle",
                {
                    "module_id": "bad-contrib",
                    "source_root_uri": "module.source://bad-contrib",
                    "contributes_targets": ["vscode-support"],
                },
            )
        )
        findings = out["findings"] if isinstance(out, dict) else out.findings
        rule_ids = {f["rule_id"] if isinstance(f, dict) else f.rule_id for f in findings}
        self.assertIn("VSCODE_CONTRIB_ID_INVALID", rule_ids)
        self.assertIn("VSCODE_ACTION_ID_DUPLICATE", rule_ids)
        self.assertIn("VSCODE_ACTION_ID_INVALID", rule_ids)

        # Installed release package without extension_src/ must NOT fail bundle drift check
        rel_out = self.assert_outcome_ok(
            c.call(
                "vscode-support.validate_contributes_and_bundle",
                {
                    "module_id": "vscode-support",
                    "source_root_uri": "module://vscode-support",
                    "contributes_targets": ["vscode-support"],
                },
            )
        )
        rel_findings = rel_out["findings"] if isinstance(rel_out, dict) else rel_out.findings
        self.assertEqual(tuple(rel_findings), ())


if __name__ == "__main__":
    unittest.main()
