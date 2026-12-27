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

    def test_action_spec_serializes_tasks_index_cli_metadata(self) -> None:
        from vscode_support.ext_synthesizer import _serialize_action_spec

        idx_json = json.dumps(
            {
                "tasks": [
                    {
                        "task_id": "agents-workflow.plan_set_active",
                        "command_path": ["plan", "set-active"],
                        "args": [{"field": "selector", "name": "plan", "required": True}],
                        "security_tier": "safe",
                    }
                ]
            }
        )

        class _FakeVfs:
            def exists(self, uri: SemanticUri) -> bool:
                return str(uri) == "module://agents-workflow/tasks.index.json"

            def read_text(self, _uri: SemanticUri) -> str:
                return idx_json

        class _FakeCtx:
            vfs = _FakeVfs()

        act = ViewActionSpec(
            id="set_active",
            title="Set as Active Plan",
            task_id=TaskId("agents-workflow.plan_set_active"),
            icon="pin",
            inline=True,
        )
        serialized = _serialize_action_spec(act, _FakeCtx(), {})  # type: ignore[arg-type]
        self.assertEqual(serialized["cli_command_path"], ["agents-workflow", "plan", "set-active"])
        self.assertEqual(serialized["cli_positional_fields"], ["selector"])
        self.assertEqual(serialized["security_tier"], "safe")
        self.assertEqual(serialized["interactive_tty"], False)

    def test_synthesized_views_place_modules_config_last_and_attach_hidden_when(self) -> None:
        from vscode_support.ext_synthesizer import _build_package_json_and_manifest

        spec = ContributedViewSpec(
            title="Workflow & Plans",
            provider_task=TaskId("agents-workflow.vscode_plans_view"),
            order=10,
        )

        class _FakeOrigin:
            final_owner = "module:agents-workflow"

        class _FakeProv:
            def origin_for(self, _ptr: str) -> _FakeOrigin:
                return _FakeOrigin()

        class _FakeAgg:
            provenance = _FakeProv()

            def has_point(self, name: str) -> bool:
                return name == "views"

            def decode_point(self, name: str, _tp: object) -> dict[str, ContributedViewSpec]:
                return {"plans": spec} if name == "views" else {}

        class _FakeVfs:
            def exists(self, _uri: SemanticUri) -> bool:
                return False

        class _FakeCtx:
            vfs = _FakeVfs()

            def load_contributes(self) -> _FakeAgg:
                return _FakeAgg()

        pkg_doc, _rt, view_ids, _warns = _build_package_json_and_manifest(_FakeCtx())  # type: ignore[arg-type]
        self.assertEqual(view_ids, ("yscb.contrib.agents-workflow.plans",))
        explorer_views = pkg_doc["contributes"]["views"]["yscb-explorer"]  # type: ignore[index]
        self.assertEqual(
            [v["id"] for v in explorer_views],
            ["yscb.daemonRuntime", "yscb.contrib.agents-workflow.plans", "yscb.daemonProfiling", "yscb.modulesConfig"],
        )
        self.assertEqual(explorer_views[1]["when"], "!yscb.hidden.agents-workflow")

    def test_config_changed_mapper_fail_open_filter(self) -> None:
        from core.surface.sdk import ConfigChangedEventPayload
        from module_entry import _map_relevant_config_changed

        # Unrelated module config files / keys are skipped
        self.assertIsNone(_map_relevant_config_changed([ConfigChangedEventPayload(("gdrive-workspace:watch_enabled",))]))
        self.assertIsNone(
            _map_relevant_config_changed([ConfigChangedEventPayload(("yscb/config.local/gdrive-workspace/config.local.json",))])
        )
        # Core, vscode-support, root config, contributes, directories, and empty batches fail-open
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(("vscode-support:hidden_modules",))]))
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(("core:agent_env_prefixes",))]))
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(("yscb/config/gdrive-workspace/contribute.json",))]))
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(("yscb.config.json",))]))
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(("yscb/config",))]))
        self.assertIsNotNone(_map_relevant_config_changed([ConfigChangedEventPayload(())]))


class TestExtensionSynthesizerAndValidator(WorkspaceTestFixture):
    """Verify Route A package.json synthesis, extensionKind, reverse cleanup, and dev validator."""

    def test_synthesized_extension_manifest_and_reverse_cleanup(self) -> None:
        project_root = self.sandbox.project_dir
        yscb_root = self.sandbox.yscb_root
        c = self.client()

        rep = self.assert_outcome_ok(c.call("vscode-support.sync", {"dry_run": False}))
        self.assertTrue(rep["extension_synced"] if isinstance(rep, dict) else rep.extension_synced)
        rep_warns = rep.get("warnings", ()) if isinstance(rep, dict) else rep.warnings
        self.assertFalse(any("not synced yet" in str(w) for w in rep_warns))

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
        self.assertEqual(view_ids[0], "yscb.daemonRuntime")
        self.assertEqual(view_ids[-1], "yscb.modulesConfig")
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
            {
                "yscb.daemonStatusBarMenu",
                "yscb.openLatestDaemonLog",
                "yscb.openConsole",
                "yscb.hideModule",
                "yscb.unhideModule",
            }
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

    def test_generic_resource_context_menus_and_local_action_spec(self) -> None:
        from vscode_support.ext_synthesizer import _build_package_json_and_manifest

        # ViewActionSpec requires exactly one of task_id or local_command
        with self.assertRaises(ValueError):
            ViewActionSpec(id="missing_target", title="Bad")
        with self.assertRaises(ValueError):
            ViewActionSpec(id="both_targets", title="Bad", task_id=TaskId("demo.run"), local_command="open_file")

        local_act = ViewActionSpec(id="open_plan_editor", title="Open plan.md", local_command="open_file", inline=False)
        term_act = ViewActionSpec(
            id="check_remote", title="Check Remote", task_id=TaskId("demo.status"), run_in_terminal=True
        )
        node = ViewNode(
            id="p1",
            label="plan",
            resource_uri=SemanticUri("project", "plans/demo"),
            resource_kind="dir",
        )
        self.assertEqual(node.resource_kind, "dir")

        class _Origin:
            final_owner = "demo"

        class _Prov:
            def origin_for(self, _ptr: str) -> _Origin:
                return _Origin()

        class _Agg:
            provenance = _Prov()

            def has_point(self, name: str) -> bool:
                return name == "views"

            def decode_point(self, name: str, _tp: object) -> dict[str, ContributedViewSpec]:
                return {
                    "main": ContributedViewSpec(
                        title="Demo",
                        provider_task=TaskId("demo.view"),
                        header_actions=(term_act,),
                        item_actions=(local_act,),
                    )
                }

        class _Vfs:
            def exists(self, _uri: SemanticUri) -> bool:
                return False

        class _Ctx:
            vfs = _Vfs()

            def load_contributes(self) -> _Agg:
                return _Agg()

        pkg, catalog, _, _ = _build_package_json_and_manifest(_Ctx())  # type: ignore[arg-type]
        contributes = pkg["contributes"]
        assert isinstance(contributes, dict)
        item_menus = contributes["menus"]["view/item/context"]
        menu_cmds = {m["command"]: m for m in item_menus}
        for cmd in (
            "yscb.node.openInEditor",
            "yscb.node.openPreview",
            "yscb.node.openPreviewSide",
            "yscb.node.revealInExplorer",
            "yscb.node.copyRelativePath",
            "yscb.node.copyPath",
        ):
            self.assertIn(cmd, menu_cmds)
        self.assertIn("res:file", menu_cmds["yscb.node.openInEditor"]["when"])
        self.assertIn("res:md", menu_cmds["yscb.node.openPreview"]["when"])
        self.assertIn("res:any", menu_cmds["yscb.node.revealInExplorer"]["when"])
        self.assertEqual(menu_cmds["yscb.action.demo.main.item.open_plan_editor"]["group"], "1_actions@1")

        cp_cmds = {m["command"] for m in contributes["menus"]["commandPalette"] if m.get("when") == "false"}
        self.assertIn("yscb.node.openInEditor", cp_cmds)
        self.assertIn("yscb.node.copyPath", cp_cmds)

        view_rt = catalog["views"][0]
        self.assertTrue(view_rt["header_actions"][0]["run_in_terminal"])
        self.assertEqual(view_rt["item_actions"][0]["local_command"], "open_file")
        self.assertNotIn("task_id", view_rt["item_actions"][0])

        # Dashboard render_mode synthesizes type="webview", webview/context menus, and git change config
        class _DashAgg:
            provenance = _Prov()

            def has_point(self, name: str) -> bool:
                return name == "views"

            def decode_point(self, name: str, _tp: object) -> dict[str, ContributedViewSpec]:
                return {
                    "dash": ContributedViewSpec(
                        title="Dashboard",
                        provider_task=TaskId("demo.view"),
                        render_mode="dashboard",
                        include_git_changes=True,
                        git_changes_exclude_uris=(SemanticUri("project", "plans"),),
                        item_actions=(local_act,),
                    )
                }

        class _DashCtx:
            vfs = _Vfs()

            def load_contributes(self) -> _DashAgg:
                return _DashAgg()

        d_pkg, d_cat, _, _ = _build_package_json_and_manifest(_DashCtx())  # type: ignore[arg-type]
        d_views = {v["id"]: v for v in d_pkg["contributes"]["views"]["yscb-explorer"]}
        self.assertEqual(d_views["yscb.daemonRuntime"].get("type"), "webview")
        self.assertEqual(d_views["yscb.daemonProfiling"].get("type"), "webview")
        self.assertEqual(d_views["yscb.contrib.demo.dash"].get("type"), "webview")
        wv_menus = {m["command"]: m for m in d_pkg["contributes"]["menus"]["webview/context"]}
        self.assertIn("yscb.node.openInEditor", wv_menus)
        self.assertIn("yscb.action.demo.dash.item.open_plan_editor", wv_menus)
        self.assertIn("yscbAct_open_plan_editor", wv_menus["yscb.action.demo.dash.item.open_plan_editor"]["when"])
        self.assertIn("yscbViewId == yscb.contrib.demo.dash", wv_menus["yscb.action.demo.dash.item.open_plan_editor"]["when"])
        d_rt = d_cat["views"][0]
        self.assertEqual(d_rt["render_mode"], "dashboard")
        self.assertTrue(d_rt["include_git_changes"])
        self.assertEqual(d_rt["git_changes_exclude_uris"], ["project://plans"])


if __name__ == "__main__":
    unittest.main()
