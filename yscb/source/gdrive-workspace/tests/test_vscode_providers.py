"""Tests for vscode_providers.py & vscode_dtos.py: fallback DTO parity, zero DB creation, stats-only KPI, and snapshots."""

from __future__ import annotations

from dataclasses import fields
import json

from core.surface.sdk import SemanticUri
from dev.testing import WorkspaceTestFixture

from gdrive_workspace import vscode_dtos
from gdrive_workspace.config import STATE_DB_URI, GdriveWorkspaceConfig
from gdrive_workspace.state_store import initialize_watermarks, open_state_db
from gdrive_workspace.vscode_providers import (
    VSCODE_STATUS_BAR_SNAPSHOT_URI,
    VSCODE_VIEW_SNAPSHOT_URI,
    build_diagnostics_response,
    build_status_bar_response,
    build_workspace_view_response,
    persist_last_sync_conflicts,
    refresh_vscode_snapshots,
)
from sdk import ConflictItem

from tests._fake_drive import FakeSyncTaskContext, make_sandbox_vfs


class TestVscodeProviders(WorkspaceTestFixture):
    """Covers read-only VS Code ViewProtocol v1 providers and fallback DTO parity without sys.modules mutation."""

    def test_fallback_dtos_field_parity_without_module_reload(self) -> None:
        """Verify _Fallback* dataclasses match exported DTO field names cleanly without polluting sys.modules."""
        pairs = (
            (vscode_dtos._FallbackViewNodeCommand, vscode_dtos.ViewNodeCommand),
            (vscode_dtos._FallbackViewNode, vscode_dtos.ViewNode),
            (vscode_dtos._FallbackViewMetricItem, vscode_dtos.ViewMetricItem),
            (vscode_dtos._FallbackViewHeaderCard, vscode_dtos.ViewHeaderCard),
            (vscode_dtos._FallbackViewTreeResponse, vscode_dtos.ViewTreeResponse),
            (vscode_dtos._FallbackStatusBarBadgeResponse, vscode_dtos.StatusBarBadgeResponse),
            (vscode_dtos._FallbackWorkspaceDiagnosticItem, vscode_dtos.WorkspaceDiagnosticItem),
            (vscode_dtos._FallbackWorkspaceDiagnosticsResponse, vscode_dtos.WorkspaceDiagnosticsResponse),
        )
        for fb_cls, active_cls in pairs:
            fb_names = [f.name for f in fields(fb_cls)]
            active_names = [f.name for f in fields(active_cls)]
            self.assertEqual(fb_names, active_names, msg=f"field drift on {fb_cls.__name__}")

        fb_node = vscode_dtos._FallbackViewNode(
            id="n1", label="Drive", resource_uri=SemanticUri("project", "a.txt"), resource_kind="file"
        )
        self.assertEqual(fb_node.resource_kind, "file")
        fb_tree = vscode_dtos._FallbackViewTreeResponse(nodes=(fb_node,))
        self.assertEqual(fb_tree.protocol_version, 1)
        self.assertEqual(len(fb_tree.nodes), 1)

    def test_readonly_no_db_conflicts_stats_only_and_snapshots(self) -> None:
        """Verify zero DB creation, stats-only Large Files KPI, pure conflict diagnostics, and offline snapshots."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        db_uri = SemanticUri.parse(STATE_DB_URI)
        self.assertFalse(vfs.exists(db_uri))
        unbound_ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id=""))
        v_unbound = build_workspace_view_response(unbound_ctx)
        sb_unbound = build_status_bar_response(unbound_ctx)
        d_unbound = build_diagnostics_response(unbound_ctx)
        self.assertFalse(vfs.exists(db_uri))
        self.assertIsNotNone(v_unbound.header_card)
        assert v_unbound.header_card is not None
        self.assertIn("Not Bound", v_unbound.header_card.title)
        self.assertEqual(v_unbound.header_card.badge, "UNBOUND")
        self.assertFalse(sb_unbound.visible)
        self.assertEqual(d_unbound.items, ())

        assets_dir = self.sandbox.project_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        (assets_dir / "notes.md").write_text("# Hello\n", encoding="utf-8")
        (assets_dir / "big.bin").write_bytes(b"X" * (2 * 1024 * 1024))
        cfg = GdriveWorkspaceConfig(root_folder_id="rf_bound_1", git_large_file_warn_mb=1)
        ctx = FakeSyncTaskContext(vfs, cfg)
        db = open_state_db(vfs)
        db.close()

        conflict = ConflictItem("main", "assets/notes.md", "CONTENT_CONFLICT", "aaa", "bbb", "Resolve via --prefer")
        persist_last_sync_conflicts(ctx, "rf_bound_1", (conflict,))
        view = build_workspace_view_response(ctx)
        sec_ids = [n.id for n in view.nodes]
        self.assertEqual(sec_ids, ["gdws:conflicts:strip"])

        assert view.header_card is not None
        metrics_by_lbl = {m.label: m for m in view.header_card.metrics}
        large_metric = next(v for k, v in metrics_by_lbl.items() if k.startswith("Large"))
        self.assertIn("1 file(s)", large_metric.value)
        self.assertNotIn("gdws:section:large", sec_ids)

        conflict_node = view.nodes[0]
        self.assertEqual(conflict_node.description, "assets/notes.md")
        self.assertEqual(conflict_node.action_ids, ("resolve_prefer_local", "resolve_prefer_remote"))
        self.assertEqual(conflict_node.resource_kind, "file")

        diags = build_diagnostics_response(ctx)
        self.assertEqual(len(diags.items), 1)
        self.assertEqual(diags.items[0].severity, "error")
        self.assertEqual(diags.items[0].code, "gdrive:CONTENT_CONFLICT")
        self.assertTrue(str(diags.items[0].file_uri).endswith("assets/notes.md"))

        sb_conf = build_status_bar_response(ctx)
        self.assertTrue(sb_conf.visible)
        self.assertEqual(sb_conf.severity, "error")
        persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=("assets/notes.md",))
        self.assertFalse(build_status_bar_response(ctx).visible)
        sb_paused = build_status_bar_response(ctx, watch_paused_reason="OAuth expired")
        self.assertTrue(sb_paused.visible)
        self.assertEqual(sb_paused.severity, "warning")

        refresh_vscode_snapshots(ctx, watch_paused_reason="OAuth expired")
        self.assertTrue(vfs.exists(VSCODE_VIEW_SNAPSHOT_URI))
        self.assertTrue(vfs.exists(VSCODE_STATUS_BAR_SNAPSHOT_URI))
        snap_view = json.loads(vfs.read_text(VSCODE_VIEW_SNAPSHOT_URI))
        self.assertEqual(snap_view["protocol_version"], 1)
        self.assertEqual(snap_view["header_card"]["badge"], "WATCH PAUSED")
        self.assertTrue(json.loads(vfs.read_text(VSCODE_STATUS_BAR_SNAPSHOT_URI))["visible"])

        with open_state_db(vfs) as db2:
            v_unbound_with_db = build_workspace_view_response(unbound_ctx, db=db2)
            assert v_unbound_with_db.header_card is not None
            self.assertEqual(v_unbound_with_db.header_card.badge, "UNBOUND")
            self.assertIn("Not Bound", v_unbound_with_db.header_card.title)

            initialize_watermarks(db2, root_folder_id="rf_old", drive_id="")
            mismatch_ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="rf_new"))
            v_mismatch = build_workspace_view_response(mismatch_ctx, db=db2)
            assert v_mismatch.header_card is not None
            self.assertEqual(v_mismatch.header_card.badge, "WATCH PAUSED")
            self.assertIn("rebind", v_mismatch.header_card.alert_text.lower())

            c1 = ConflictItem("main", "docs/sub/a.md", "CONTENT_CONFLICT", "a", "b", "fix")
            c2 = ConflictItem("main", "other/b.md", "CONTENT_CONFLICT", "c", "d", "fix")
            persist_last_sync_conflicts(ctx, "rf_bound_1", (c1, c2))
            persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=("docs",))
            rem = build_diagnostics_response(ctx)
            self.assertEqual(len(rem.items), 1)
            self.assertTrue(str(rem.items[0].file_uri).endswith("other/b.md"))
            persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=(".",))
            self.assertEqual(build_diagnostics_response(ctx).items, ())
