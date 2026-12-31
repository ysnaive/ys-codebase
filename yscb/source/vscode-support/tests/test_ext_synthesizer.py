"""Tests for Route A extension synthesizer, ViewProtocol v1 contracts, and dev check validator."""

from __future__ import annotations

import json
import unittest

from core.surface.sdk import ConfigChangedEventPayload, ErrorCode, SemanticUri, YscbError
from core.surface.sdk.advanced import TaskId
from dev.testing import LogicalTestFixture, WorkspaceTestFixture

from sdk import (
    CONTRIB_ID_PATTERN,
    ContributedDiagnosticsSpec,
    ContributedStatusBarSpec,
    ContributedViewSpec,
    QuickPickItemSpec,
    StatusBarBadgeResponse,
    VSCODE_EXTENSION_POINTS,
    ViewActionSpec,
    ViewNode,
    ViewNodeCommand,
    ViewTreeResponse,
    VscodeProjectionReport,
    VscodeSupportConfig,
    WorkspaceDiagnosticItem,
    WorkspaceDiagnosticsResponse,
    validate_contrib_identifier,
)


class _StubOrigin:
    def __init__(self, final_owner: str) -> None:
        self.final_owner = final_owner


class _StubProvenance:
    def __init__(self, owner: str) -> None:
        self._owner = owner

    def origin_for(self, _ptr: str) -> _StubOrigin:
        return _StubOrigin(self._owner)


class _StubAggregatedContributes:
    def __init__(
        self,
        *,
        owner: str = "demo",
        points: dict[str, object] | None = None,
        raise_on_point: dict[str, Exception] | None = None,
    ) -> None:
        self.provenance = _StubProvenance(owner)
        self._points = points or {}
        self._raise_on_point = raise_on_point or {}

    def has_point(self, name: str) -> bool:
        return name in self._points or name in self._raise_on_point

    def decode_point(self, name: str, _tp: object) -> object:
        if name in self._raise_on_point:
            raise self._raise_on_point[name]
        return self._points.get(name, {})


class _StubVfs:
    def __init__(self, text_files: dict[str, str] | None = None) -> None:
        self._text_files = text_files or {}

    def exists(self, uri: SemanticUri) -> bool:
        return str(uri) in self._text_files

    def read_text(self, uri: SemanticUri) -> str:
        return self._text_files[str(uri)]


class _StubContext:
    def __init__(
        self,
        *,
        agg: _StubAggregatedContributes | None = None,
        text_files: dict[str, str] | None = None,
    ) -> None:
        self.vfs = _StubVfs(text_files)
        self._agg = agg or _StubAggregatedContributes()

    def load_contributes(self) -> _StubAggregatedContributes:
        return self._agg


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
        ctx = _StubContext(text_files={"module://agents-workflow/tasks.index.json": idx_json})
        act = ViewActionSpec(
            id="set_active",
            title="Set as Active Plan",
            task_id=TaskId("agents-workflow.plan_set_active"),
            icon="pin",
            inline=True,
        )
        serialized = _serialize_action_spec(act, ctx, {})  # type: ignore[arg-type]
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
        ctx = _StubContext(
            agg=_StubAggregatedContributes(owner="module:agents-workflow", points={"views": {"plans": spec}})
        )
        pkg_doc, _rt, view_ids = _build_package_json_and_manifest(ctx)  # type: ignore[arg-type]
        self.assertEqual(view_ids, ("yscb.contrib.agents-workflow.plans",))
        explorer_views = pkg_doc["contributes"]["views"]["yscb-explorer"]  # type: ignore[index]
        self.assertEqual(
            [v["id"] for v in explorer_views],
            ["yscb.daemonRuntime", "yscb.contrib.agents-workflow.plans", "yscb.daemonProfiling", "yscb.modulesConfig"],
        )
        self.assertEqual(explorer_views[1]["when"], "!yscb.hidden.agents-workflow")

    def test_status_bar_diagnostics_synthesis_and_value_error_degradation(self) -> None:
        from vscode_support.ext_synthesizer import _build_package_json_and_manifest

        sb_spec = ContributedStatusBarSpec(
            provider_task=TaskId("demo.status_badge"),
            watch_globs=("plans/**/*.md",),
            offline_snapshot_uri=SemanticUri("project", "plans/snapshot.json"),
            alignment="right",
            priority=75,
        )
        diag_spec = ContributedDiagnosticsSpec(
            title="Demo Diagnostics",
            provider_task=TaskId("demo.run_diags"),
            watch_globs=("docs/**/*.md",),
        )
        bad_view = ContributedViewSpec(title="Bad View", provider_task=TaskId("demo.view"))
        agg = _StubAggregatedContributes(
            owner="module:demo",
            points={
                "views": {"bad-view-id": bad_view},
                "status_bar": {"sync_badge": sb_spec, "bad-sb": sb_spec},
                "diagnostics": {"doc_checks": diag_spec, "bad-diag": diag_spec},
            },
        )
        warns: list[str] = []
        _pkg, catalog, view_ids = _build_package_json_and_manifest(_StubContext(agg=agg), warnings=warns)  # type: ignore[arg-type]
        self.assertEqual(view_ids, ())
        self.assertEqual(len(warns), 3)
        self.assertTrue(any("bad-view-id" in w for w in warns))
        self.assertTrue(any("bad-sb" in w for w in warns))
        self.assertTrue(any("bad-diag" in w for w in warns))

        self.assertEqual(len(catalog["status_bar"]), 1)  # type: ignore[arg-type]
        sb_rt = catalog["status_bar"][0]  # type: ignore[index]
        self.assertEqual(sb_rt["id"], "demo.sync_badge")
        self.assertEqual(sb_rt["owner"], "demo")
        self.assertEqual(sb_rt["provider_task"], "demo.status_badge")
        self.assertEqual(sb_rt["offline_snapshot_uri"], "project://plans/snapshot.json")
        self.assertEqual(sb_rt["alignment"], "right")
        self.assertEqual(sb_rt["priority"], 75)

        self.assertEqual(len(catalog["diagnostics"]), 1)  # type: ignore[arg-type]
        diag_rt = catalog["diagnostics"][0]  # type: ignore[index]
        self.assertEqual(diag_rt["id"], "demo.doc_checks")
        self.assertEqual(diag_rt["title"], "Demo Diagnostics")
        self.assertEqual(diag_rt["provider_task"], "demo.run_diags")
        self.assertEqual(diag_rt["watch_globs"], ["docs/**/*.md"])

        # Decode failure degrades into warning without crashing synthesis
        bad_agg = _StubAggregatedContributes(
            owner="demo",
            raise_on_point={"views": ValueError("corrupt view payload")},
        )
        decode_warns: list[str] = []
        _pkg2, catalog2, view_ids2 = _build_package_json_and_manifest(
            _StubContext(agg=bad_agg), warnings=decode_warns  # type: ignore[arg-type]
        )
        self.assertEqual(view_ids2, ())
        self.assertEqual(catalog2["views"], [])
        self.assertTrue(any("corrupt view payload" in w for w in decode_warns))

    def test_config_changed_mapper_fail_open_filter(self) -> None:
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

        tree_ctx = _StubContext(
            agg=_StubAggregatedContributes(
                owner="demo",
                points={
                    "views": {
                        "main": ContributedViewSpec(
                            title="Demo",
                            provider_task=TaskId("demo.view"),
                            header_actions=(term_act,),
                            item_actions=(local_act,),
                        )
                    }
                },
            )
        )
        pkg, catalog, _ = _build_package_json_and_manifest(tree_ctx)  # type: ignore[arg-type]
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

        view_rt = catalog["views"][0]  # type: ignore[index]
        self.assertTrue(view_rt["header_actions"][0]["run_in_terminal"])
        self.assertEqual(view_rt["item_actions"][0]["local_command"], "open_file")
        self.assertNotIn("task_id", view_rt["item_actions"][0])

        # Dashboard render_mode synthesizes type="webview", webview/context menus, and git change config
        dash_ctx = _StubContext(
            agg=_StubAggregatedContributes(
                owner="demo",
                points={
                    "views": {
                        "dash": ContributedViewSpec(
                            title="Dashboard",
                            provider_task=TaskId("demo.view"),
                            render_mode="dashboard",
                            include_git_changes=True,
                            git_changes_exclude_uris=(SemanticUri("project", "plans"),),
                            item_actions=(local_act,),
                        )
                    }
                },
            )
        )
        d_pkg, d_cat, _ = _build_package_json_and_manifest(dash_ctx)  # type: ignore[arg-type]
        d_views = {v["id"]: v for v in d_pkg["contributes"]["views"]["yscb-explorer"]}  # type: ignore[index]
        self.assertEqual(d_views["yscb.daemonRuntime"].get("type"), "webview")
        self.assertEqual(d_views["yscb.daemonProfiling"].get("type"), "webview")
        self.assertEqual(d_views["yscb.contrib.demo.dash"].get("type"), "webview")
        wv_menus = {m["command"]: m for m in d_pkg["contributes"]["menus"]["webview/context"]}  # type: ignore[index]
        self.assertIn("yscb.node.openInEditor", wv_menus)
        self.assertIn("yscb.action.demo.dash.item.open_plan_editor", wv_menus)
        self.assertIn("yscbAct_open_plan_editor", wv_menus["yscb.action.demo.dash.item.open_plan_editor"]["when"])
        self.assertIn("yscbViewId == yscb.contrib.demo.dash", wv_menus["yscb.action.demo.dash.item.open_plan_editor"]["when"])
        d_rt = d_cat["views"][0]  # type: ignore[index]
        self.assertEqual(d_rt["render_mode"], "dashboard")
        self.assertTrue(d_rt["include_git_changes"])
        self.assertEqual(d_rt["git_changes_exclude_uris"], ["project://plans"])

    def test_run_auto_sync_and_event_dispatch(self) -> None:
        from unittest.mock import patch
        import module_entry

        logged: list[str] = []

        class _Logger:
            def error(self, msg: str) -> None:
                logged.append(msg)

        class _AutoSyncCtx:
            def __init__(self, cfg: VscodeSupportConfig) -> None:
                self._cfg = cfg
                self.logger = _Logger()

            def load_config(self, _tp: object) -> VscodeSupportConfig:
                return self._cfg

        mod = module_entry.VscodeSupportModule()
        # auto_sync=False short-circuits without calling run_sync
        with patch.object(module_entry, "run_sync") as mock_sync:
            rep_skip = mod.on_reloaded(_AutoSyncCtx(VscodeSupportConfig(auto_sync=False)))  # type: ignore[arg-type]
            self.assertTrue(rep_skip.ok)
            mock_sync.assert_not_called()

        # auto_sync=True dispatches run_sync via on_reloaded and on_config_changed
        ok_rep = VscodeProjectionReport(ok=True, settings_updated=True, extension_synced=True)
        with patch.object(module_entry, "run_sync", return_value=ok_rep) as mock_sync:
            rep_cfg = mod.on_config_changed(_AutoSyncCtx(VscodeSupportConfig(auto_sync=True)))  # type: ignore[arg-type]
            self.assertEqual(rep_cfg, ok_rep)
            mock_sync.assert_called_once()

        # Failed run_sync logs error and raises BUSINESS_FAILURE
        fail_rep = VscodeProjectionReport(ok=False, warnings=("settings write blocked",))
        with patch.object(module_entry, "run_sync", return_value=fail_rep):
            with self.assertRaises(YscbError) as err:
                mod.on_reloaded(_AutoSyncCtx(VscodeSupportConfig(auto_sync=True)))  # type: ignore[arg-type]
            self.assertEqual(err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)
            self.assertTrue(any("settings write blocked" in msg for msg in logged))

        # on_self_removing delegates to run_revert
        rev_rep = VscodeProjectionReport(ok=True, settings_updated=True, extension_synced=False)
        with patch.object(module_entry, "run_revert", return_value=rev_rep) as mock_rev:
            self.assertEqual(mod.on_self_removing(_AutoSyncCtx(VscodeSupportConfig())), rev_rep)  # type: ignore[arg-type]
            mock_rev.assert_called_once()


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

    def test_validator_all_five_failure_rules(self) -> None:
        from vscode_support._paths import sha256_hex

        c = self.client()

        def _validate(mod_id: str, source_root_uri: str) -> set[str]:
            out = self.assert_outcome_ok(
                c.call(
                    "vscode-support.validate_contributes_and_bundle",
                    {
                        "module_id": mod_id,
                        "source_root_uri": source_root_uri,
                        "contributes_targets": ["vscode-support"],
                    },
                )
            )
            findings = out["findings"] if isinstance(out, dict) else out.findings
            return {f["rule_id"] if isinstance(f, dict) else f.rule_id for f in findings}

        # 1. VSCODE_CONTRIB_JSON_INVALID on malformed JSON
        bad_json_mod = self.create_mock_source_module("bad-contrib-json", version="1.0.0.0")
        (bad_json_mod / "contributes").mkdir(parents=True, exist_ok=True)
        (bad_json_mod / "contributes" / "vscode-support.json").write_text("{corrupt", encoding="utf-8")
        self.assertIn("VSCODE_CONTRIB_JSON_INVALID", _validate("bad-contrib-json", "module.source://bad-contrib-json"))

        # 2. VSCODE_BUNDLE_MISSING when extension_src/src exists but bundle assets are absent
        bundle_mod = self.create_mock_source_module("mock-bundle-check", version="1.0.0.0")
        src_dir = bundle_mod / "extension_src" / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        ts_bytes = b"export const v = 1;\n"
        (src_dir / "extension.ts").write_bytes(ts_bytes)
        self.assertIn("VSCODE_BUNDLE_MISSING", _validate("vscode-support", "module.source://mock-bundle-check"))

        # 3. VSCODE_BUNDLE_TOO_LARGE + VSCODE_BUNDLE_DRIFT + VSCODE_BUNDLE_SRC_DRIFT
        ext_assets = bundle_mod / "assets" / "extension"
        (ext_assets / "dist").mkdir(parents=True, exist_ok=True)
        oversized_dist = b"x" * (200 * 1024)
        (ext_assets / "dist" / "extension.js").write_bytes(oversized_dist)
        (ext_assets / "bundle_manifest.json").write_text(
            json.dumps({"dist_sha256": "0" * 64, "sources": {"extension.ts": "f" * 64}}),
            encoding="utf-8",
        )
        rules_all = _validate("vscode-support", "module.source://mock-bundle-check")
        self.assertIn("VSCODE_BUNDLE_TOO_LARGE", rules_all)
        self.assertIn("VSCODE_BUNDLE_DRIFT", rules_all)
        self.assertIn("VSCODE_BUNDLE_SRC_DRIFT", rules_all)

        # 4. Clean bundle under 200 KiB with matching dist + src SHA-256 passes with 0 findings
        clean_dist = b"console.log('ok');\n"
        (ext_assets / "dist" / "extension.js").write_bytes(clean_dist)
        (ext_assets / "bundle_manifest.json").write_text(
            json.dumps(
                {
                    "dist_sha256": sha256_hex(clean_dist),
                    "sources": {"extension.ts": sha256_hex(ts_bytes)},
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(_validate("vscode-support", "module.source://mock-bundle-check"), set())


if __name__ == "__main__":
    unittest.main()
