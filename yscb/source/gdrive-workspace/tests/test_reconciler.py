"""Tests for reconciler.py & scanner.py: 5-rule sync, overlays, tombstones, duplicates, pruning, and status parity."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
from types import SimpleNamespace
from typing import Any, Optional, Sequence
from unittest.mock import patch
import warnings

from core.surface.sdk import ErrorCode, ProcessResult, SemanticUri, SpaceId, SpaceSpec, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace import _space_matcher
from gdrive_workspace._prof import prof_scope
from gdrive_workspace._space_matcher import build_sync_space_fast_matcher
from gdrive_workspace.classifier import encode_branch_slug
from gdrive_workspace.config import (
    PENDING_DELETED_SENTINEL,
    REMOTE_STATE_FILENAME,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.drive_client import DriveClient
from gdrive_workspace.reconciler import run_reconcile
from gdrive_workspace.remote_state import SeqEntry, parse_workspace_state
from gdrive_workspace.scanner import load_cached_remote_folders, scan_remote_tree
from gdrive_workspace.state_store import (
    BaselineRow,
    UploadSessionRow,
    load_baselines_snapshot,
    load_upload_session,
    open_state_db,
    read_watermarks_snapshot,
    rebind_watermarks,
    save_upload_session,
    upsert_baseline,
    upsert_hash_cache_entries,
)
from gdrive_workspace.status_projector import compute_status_with_details
from sdk import StatusInput, SyncInput

from tests._fake_drive import (
    FakeDriveClient,
    FakeSyncTaskContext,
    clear_project_files,
    make_sandbox_vfs,
)


class TestReconciler(WorkspaceTestFixture):
    """Covers 5-rule reconciliation, overlays, tombstones, duplicate convergence, and status parity."""

    def test_scenario_a_and_b_rollback_conflict_vs_multi_local_git_pull_fast_forward(self) -> None:
        vfs_a = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs_a)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx_a = FakeSyncTaskContext(vfs_a, cfg)

        with open_state_db(vfs_a, "storage.local://@/state_a.db") as db_a, open_state_db(vfs_a, "storage.local://@/state_b.db") as db_b:
            rebind_watermarks(db_a, new_root_folder_id="root_folder_1", new_drive_id="")
            rebind_watermarks(db_b, new_root_folder_id="root_folder_1", new_drive_id="")

            vfs_a.write_bytes("project://doc.txt", b"H1")
            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            run_reconcile(ctx_a, db_b, drive, cfg, SyncInput())

            vfs_a.write_bytes("project://doc.txt", b"H2")
            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            doc_node = next(n for n in drive.nodes.values() if n.name == "doc.txt" and not n.trashed)
            drive.update_file_bytes(doc_node.file_id, b"H3")

            vfs_a.write_bytes("project://doc.txt", b"H2")
            out_b, _ = run_reconcile(ctx_a, db_b, drive, cfg, SyncInput())
            self.assertEqual(out_b.exit_code(), 0)
            self.assertEqual(out_b.pulled_count, 1)
            self.assertEqual(out_b.quarantined_count, 0)
            self.assertEqual(vfs_a.read_bytes("project://doc.txt"), b"H3")

            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            vfs_a.write_bytes("project://doc.txt", b"H2")
            drive.update_file_bytes(doc_node.file_id, b"H4")
            out_a, _ = run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            self.assertEqual(out_a.exit_code(), 1)
            self.assertEqual(len(out_a.conflicts), 1)
            self.assertEqual(out_a.conflicts[0].kind, "CONTENT_CONFLICT")
            self.assertEqual(vfs_a.read_bytes("project://doc.txt"), b"H2")

    def test_scenario_d_branch_delete_overlay_override_and_pull_pending_delete_protection(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/feat/ui\n", encoding="utf-8")

        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        main_sha = hashlib.sha256(b"LEGACY_MAIN").hexdigest()
        drive.add_file(main_id, "legacy.py", b"LEGACY_MAIN")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", branch_mode="auto")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_d.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            upsert_baseline(
                db,
                BaselineRow("feat/ui", "legacy.py", main_sha, 1, None, False, PENDING_DELETED_SENTINEL),
            )
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 0)
            self.assertFalse(vfs.exists("project://legacy.py"))
            rows_after_pull = load_baselines_snapshot(db, "feat/ui")
            self.assertEqual(rows_after_pull[("feat/ui", "legacy.py")].pending_pushed_sha, PENDING_DELETED_SENTINEL)

            out_sync, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_sync.exit_code(), 0)
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
            self.assertEqual(parse_workspace_state(state_node.content).get_tombstone("feat/ui", "legacy.py").s, main_sha)

            ov_dir = drive.ensure_folder(ctx, repo_id, encode_branch_slug("feat/ui"))
            drive.add_file(ov_dir, "legacy.py", b"RECREATED_IN_OVERLAY")
            out_reborn, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_reborn.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://legacy.py"), b"RECREATED_IN_OVERLAY")
            self.assertFalse(any(n.name == "branches" and not n.trashed for n in drive.nodes.values()))


    def test_scenario_h_and_j_unidirectional_isolation_partial_cursor_and_resumable_410(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_hj.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://a.txt", b"A1")
            vfs.write_bytes("project://b.txt", b"B1")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            cursor_before = read_watermarks_snapshot(db).changes_page_token
            self.assertTrue(bool(cursor_before))

            vfs.write_bytes("project://a.txt", b"A2_LOCAL")
            b_node = next(n for n in drive.nodes.values() if n.name == "b.txt" and not n.trashed)
            drive.update_file_bytes(b_node.file_id, b"B2_REMOTE")

            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual((out_pull.pushed_count, out_pull.pulled_count, out_pull.skipped_direction_count), (0, 1, 1))
            self.assertEqual(vfs.read_bytes("project://a.txt"), b"A2_LOCAL")
            self.assertEqual(vfs.read_bytes("project://b.txt"), b"B2_REMOTE")
            self.assertEqual(read_watermarks_snapshot(db).changes_page_token, cursor_before)

            out_part, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("a.txt",)))
            self.assertEqual(out_part.pushed_count, 1)
            self.assertEqual(read_watermarks_snapshot(db).changes_page_token, cursor_before)

            drive.update_file_bytes(b_node.file_id, b"B3_REMOTE")
            out_push, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="push"))
            self.assertEqual(out_push.pulled_count, 0)
            self.assertEqual(vfs.read_bytes("project://b.txt"), b"B2_REMOTE")

            big_bytes = b"Z" * (5 * 1024 * 1024 + 1024)
            big_sha = hashlib.sha256(big_bytes).hexdigest()
            vfs.write_bytes("project://big.bin", big_bytes)
            save_upload_session(db, UploadSessionRow("main", "big.bin", big_sha, None, None, "https://example.invalid/expired", 1000))
            drive.fail_next_resumable_410 = True
            out_big, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("big.bin",)))
            self.assertEqual(out_big.pushed_count, 1)
            self.assertGreaterEqual(drive.resumable_resumes_used, 1)
            self.assertGreaterEqual(drive.resumable_sessions_started, 1)
            self.assertIsNone(load_upload_session(db, "main", "big.bin"))
            big_node = next(n for n in drive.nodes.values() if n.name == "big.bin" and not n.trashed)
            self.assertEqual(big_node.sha256, big_sha)

    def test_repo_layer_custom_default_branch_and_free_zone_isolation(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/core_v2\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", repo_dir="ws_repo", default_branch="core_v2")
        drive = FakeDriveClient(root_id="root_folder_1")
        free_dir = drive.add_folder("root_folder_1", "free_notes")
        drive.add_file(free_dir, "draft.md", b"CLOUD_ONLY_DRAFT")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_custom.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://base.txt", b"BASE_V1")
            out_base, managed = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual((out_base.pushed_count, out_base.pulled_count), (1, 0))
            self.assertFalse(vfs.exists("project://draft.md"))
            self.assertNotIn("root_folder_1", managed)
            self.assertNotIn(free_dir, managed)

            repo_node = next(n for n in drive.nodes.values() if n.name == "ws_repo" and "root_folder_1" in n.parents)
            base_node = next(n for n in drive.nodes.values() if n.name == "core_v2" and repo_node.file_id in n.parents)
            file_node = next(n for n in drive.nodes.values() if n.name == "base.txt" and base_node.file_id in n.parents)
            self.assertEqual(file_node.content, b"BASE_V1")
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and "root_folder_1" in n.parents)
            self.assertEqual(parse_workspace_state(state_node.content).get_pushed("core_v2", "base.txt").s, file_node.sha256)
            self.assertFalse(any(n.name == REMOTE_STATE_FILENAME and repo_node.file_id in n.parents for n in drive.nodes.values()))

            (git_dir / "HEAD").write_text("ref: refs/heads/feat/ui\n", encoding="utf-8")
            vfs.write_bytes("project://feat.txt", b"FEAT_ONLY")
            out_feat, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual((out_feat.pushed_count, out_feat.evaporated_count), (1, 0))
            slug = encode_branch_slug("feat/ui")
            ov_node = next(n for n in drive.nodes.values() if n.name == slug and repo_node.file_id in n.parents)
            feat_file = next(n for n in drive.nodes.values() if n.name == "feat.txt" and ov_node.file_id in n.parents)
            self.assertEqual(feat_file.content, b"FEAT_ONLY")
            self.assertFalse(ov_node.trashed)
            self.assertFalse(any(n.name == "branches" and not n.trashed for n in drive.nodes.values()))
            self.assertIn(("core_v2", "base.txt"), load_baselines_snapshot(db))


    def test_overlay_tombstone_lifecycle_and_gitignore_symmetric_protection(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        gi_path = self.sandbox.project_dir / ".gitignore"
        try:
            with open_state_db(vfs, "storage.local://@/state_overlay_tomb.db") as db:
                rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
                vfs.write_bytes("project://app.py", b"M1")
                gi_path.write_bytes(b"*.tmp\n")
                run_reconcile(ctx, db, drive, cfg, SyncInput())
                main_sha = hashlib.sha256(b"M1").hexdigest()

                (git_dir / "HEAD").write_text("ref: refs/heads/feat/x\n", encoding="utf-8")
                run_reconcile(ctx, db, drive, cfg, SyncInput())
                vfs.write_bytes("project://app.py", b"O1")
                out_ov, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual((out_ov.pushed_count, out_ov.evaporated_count), (1, 0))

                vfs.delete("project://app.py")
                out_del, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertGreaterEqual(out_del.quarantined_count, 1)
                state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
                tomb = parse_workspace_state(state_node.content).get_tombstone("feat/x", "app.py")
                self.assertIsNotNone(tomb)
                self.assertEqual(tomb.s, main_sha)

                out_next, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_next.pulled_count, 0)
                self.assertFalse(vfs.exists("project://app.py"))

                slug = encode_branch_slug("feat/x")
                repo_node = next(n for n in drive.nodes.values() if n.name == "repo" and not n.trashed)
                ov_dirs = [n for n in drive.nodes.values() if n.name == slug and repo_node.file_id in n.parents and not n.trashed]
                ov_id = ov_dirs[0].file_id if ov_dirs else drive.add_folder(repo_node.file_id, slug)
                drive.add_file(ov_id, "app.py", b"M1")
                out_recreate, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_recreate.pulled_count, 1)
                self.assertEqual(vfs.read_bytes("project://app.py"), b"M1")

                out_evap, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertGreaterEqual(out_evap.evaporated_count, 1)
                state_after = parse_workspace_state(
                    next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed).content
                )
                self.assertIsNone(state_after.get_tombstone("feat/x", "app.py").s)
                out_stable, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_stable.quarantined_count, 0)
                self.assertTrue(vfs.exists("project://app.py"))

                (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
                gi_node = next(n for n in drive.nodes.values() if n.name == ".gitignore" and not n.trashed)
                gi_node.trashed = True
                out_gi, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertIn(".gitignore", out_gi.skipped_protected)
                self.assertEqual(vfs.read_bytes("project://.gitignore"), b"*.tmp\n")
        finally:
            if gi_path.exists():
                gi_path.unlink()

    def test_noop_short_circuit_prefer_remote_tombstone_cancel_and_step0_stale_delete(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_noop_step0.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://app.py", b"M1")
            run_reconcile(ctx, db, drive, cfg, SyncInput())

            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
            revs_before = len(state_node.revisions)
            out_noop, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_noop.pushed_count, 0)
            self.assertEqual(len(state_node.revisions), revs_before)

            # --pull preserves pending_pushed_sha on equal rule
            a_row = load_baselines_snapshot(db)[("main", "app.py")]
            upsert_baseline(
                db,
                BaselineRow("main", "app.py", a_row.baseline_sha256, a_row.seen_seq, a_row.remote_file_id, False, a_row.baseline_sha256),
            )
            run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(load_baselines_snapshot(db)[("main", "app.py")].pending_pushed_sha, a_row.baseline_sha256)
            run_reconcile(ctx, db, drive, cfg, SyncInput())

            # --dry-run --prefer local reports preview counts
            vfs.write_bytes("project://app.py", b"LOCAL_V2")
            app_node = next(n for n in drive.nodes.values() if n.name == "app.py" and not n.trashed)
            drive.update_file_bytes(app_node.file_id, b"REMOTE_V2")
            out_dry_pref, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(prefer="local", dry_run=True))
            self.assertEqual((out_dry_pref.pushed_count, out_dry_pref.quarantined_count), (1, 1))
            vfs.write_bytes("project://app.py", b"M1")
            drive.update_file_bytes(app_node.file_id, b"M1")

            # --prefer remote cancels tombstone conflict cleanly
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/tomb\n", encoding="utf-8")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            vfs.delete("project://app.py")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            drive.update_file_bytes(app_node.file_id, b"M2")
            out_pref, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(prefer="remote"))
            self.assertEqual(out_pref.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://app.py"), b"M2")
            st_after = parse_workspace_state(state_node.content)
            self.assertIsNone(st_after.get_tombstone("feat/tomb", "app.py").s)
            self.assertEqual(run_reconcile(ctx, db, drive, cfg, SyncInput())[0].conflicts, ())

            # Step 0 stale is_pending_delete on main: newer remote q > seen_seq pulls cleanly
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            drive.update_file_bytes(app_node.file_id, b"M3")
            st_cur = parse_workspace_state(state_node.content)
            st_cur.pushed.setdefault("main", {})["app.py"] = SeqEntry(s=hashlib.sha256(b"M3").hexdigest(), q=st_cur.next_seq)
            st_cur.next_seq += 1
            drive.update_file_bytes(state_node.file_id, st_cur.to_json_bytes())
            upsert_baseline(
                db,
                BaselineRow("main", "app.py", hashlib.sha256(b"M2").hexdigest(), 0, app_node.file_id, False, PENDING_DELETED_SENTINEL),
            )
            vfs.delete("project://app.py")
            out_step0, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_step0.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://app.py"), b"M3")
            self.assertIsNone(load_baselines_snapshot(db)[("main", "app.py")].pending_pushed_sha)


    def test_duplicate_folder_descendant_block_illegal_names_and_status_parity(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        dup_a = drive.add_folder(main_id, "dupdir")
        dup_b = drive.add_folder(main_id, "dupdir")
        drive.add_file(dup_a, "inside.txt", b"FROM_A")
        drive.add_file(dup_b, "inside.txt", b"FROM_B")
        drive.add_file(main_id, "bad/slash.txt", b"BAD1")
        drive.add_file(main_id, "..", b"BAD2")
        drive.add_file(main_id, "colon:name.txt", b"COLON")
        drive.add_file(main_id, "good.txt", b"GOOD")

        with open_state_db(vfs, "storage.local://@/state_dup_desc.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertTrue(vfs.exists("project://good.txt"))
            self.assertFalse(vfs.exists("project://dupdir/inside.txt"))
            self.assertIn("bad/slash.txt", out_pull.skipped_security_excluded)
            self.assertIn("..", out_pull.skipped_security_excluded)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "dupdir" for c in out_pull.conflicts))

            st, _ = compute_status_with_details(ctx, db, cfg, StatusInput(remote=True), drive=drive, case_sensitive_fs=False)
            self.assertEqual(st.pending_pull_count, 0)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "dupdir" for c in st.conflicts))

            drive.nodes[dup_b].trashed = True
            vfs.write_bytes("project://new.txt", b"NEW")
            out_dot, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=(".",)))
            self.assertEqual((out_dot.pushed_count, out_dot.pulled_count), (1, 1))
            self.assertTrue(vfs.exists("project://dupdir/inside.txt"))

    def test_sibling_collision_offline_status_git_short_circuit_and_folder_cache(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        data_dir = drive.add_folder(main_id, "data")
        drive.add_file(data_dir, "inside.txt", b"INSIDE")
        drive.add_file(main_id, "data", b"COLLIDING_FILE")
        drive.add_file(main_id, "ok.txt", b"OK")

        ctx = FakeSyncTaskContext(vfs, cfg)
        with open_state_db(vfs, "storage.local://@/state_sib.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="", new_repo_folder_id=repo_id, new_base_folder_id=main_id)
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertTrue(vfs.exists("project://ok.txt"))
            self.assertFalse(vfs.exists("project://data/inside.txt"))
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "data" for c in out_pull.conflicts))

            out_scoped, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("data/inside.txt",), direction="pull"))
            self.assertEqual(out_scoped.pulled_count, 0)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "data" for c in out_scoped.conflicts))

            (git_dir / "HEAD").write_text("ref: refs/heads/feat/dry\n", encoding="utf-8")
            coll_file = next(n for n in drive.nodes.values() if n.name == "data" and n.mime_type != "application/vnd.google-apps.folder")
            coll_file.trashed = True
            run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("ok.txt",)))
            vfs.delete("project://ok.txt")
            out_dry_del, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("ok.txt",), dry_run=True))
            self.assertEqual((out_dry_del.quarantined_count, out_dry_del.deleted_count), (0, 0))

            # Offline status skips git check-ignore when dirty_base == dirty_active (2-arg run_process_fn!)
            git_calls: list[tuple[str, ...]] = []

            def _counting_git(argv: Sequence[str], _stdin_bytes: Optional[bytes]) -> ProcessResult:
                git_calls.append(tuple(argv))
                return ProcessResult(0, "", "", 1, False, False, b"", b"")

            ctx_git = FakeSyncTaskContext(vfs, cfg, run_process_fn=_counting_git)
            vfs.write_bytes("project://brand_new.txt", b"BRAND_NEW")
            vfs.write_bytes("project://ok.txt", b"OK")
            st_off, _ = compute_status_with_details(ctx_git, db, cfg, StatusInput(remote=False))
            self.assertEqual(st_off.pending_push_count, 1)
            self.assertEqual(len(git_calls), 0)

            # Folder topology cache + flat batch prefetch
            batch_queries: list[str] = []

            class _FlatBatchTransport:
                def request_json(self, _ctx: object, req: object) -> object:
                    q = req.params.get("q", "")
                    batch_queries.append(q)
                    files = []
                    for pid in ("root_folder_1", repo_id, main_id, data_dir):
                        if f"'{pid}' in parents" in q:
                            for e in drive.list_children(ctx, pid):
                                files.append({
                                    "id": e.file_id, "name": e.name, "mimeType": e.mime_type,
                                    "sha256Checksum": e.sha256, "size": str(e.size_bytes),
                                    "parents": list(e.parents), "trashed": e.trashed,
                                    "createdTime": e.created_time, "modifiedTime": e.modified_time,
                                    "headRevisionId": e.head_revision_id, "driveId": e.drive_id,
                                    "capabilities": {"canTrash": e.can_trash},
                                })
                    return SimpleNamespace(body={"files": files})

            dc = DriveClient(_FlatBatchTransport())
            scan_remote_tree(
                ctx, dc, cfg, root_folder_id="root_folder_1", active_branch="main",
                allow_dedupe_write=False, batch_stamp="t1",
                cached_repo_folder_id=repo_id, cached_base_folder_id=main_id, allow_cache_write=True,
            )
            self.assertEqual(
                load_cached_remote_folders(ctx, root_folder_id="root_folder_1", repo_folder_id=repo_id, base_folder_id=main_id),
                {"data": data_dir},
            )
            batch_queries.clear()
            snap_flat = scan_remote_tree(
                ctx, dc, cfg, root_folder_id="root_folder_1", active_branch="main",
                allow_dedupe_write=False, batch_stamp="t2",
                cached_repo_folder_id=repo_id, cached_base_folder_id=main_id, allow_cache_write=False,
            )
            self.assertEqual(len(batch_queries), 1)
            self.assertIn("data/inside.txt", snap_flat.main_files)


    def test_zero_default_space_boundary_and_readonly_module_source_protection(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace", colocated=True)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        drive.add_file(main_id, "remote_only.txt", b"REMOTE_PAYLOAD")

        vfs.write_bytes("project://local_only.txt", b"LOCAL_PAYLOAD")
        ctx_empty = FakeSyncTaskContext(vfs, cfg, sync_schemes=())
        with open_state_db(vfs, "storage.local://@/state_zero.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out_empty, _ = run_reconcile(ctx_empty, db, drive, cfg, SyncInput())
            self.assertEqual((out_empty.pushed_count, out_empty.pulled_count), (0, 0))
            self.assertFalse(vfs.exists("project://remote_only.txt"))

        src_mod_dir = self.sandbox.yscb_root / "source" / "demo_mod"
        src_mod_dir.mkdir(parents=True, exist_ok=True)
        (src_mod_dir / "hello.py").write_bytes(b"VALUE = 1\n")
        rel_hello = f"{self.sandbox.yscb_root.name}/source/demo_mod/hello.py"
        ctx_src = FakeSyncTaskContext(vfs, cfg, sync_schemes=("module.source",))
        with open_state_db(vfs, "storage.local://@/state_src.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out_push, _ = run_reconcile(ctx_src, db, drive, cfg, SyncInput())
            self.assertGreaterEqual(out_push.pushed_count, 1)
            self.assertEqual(out_push.pulled_count, 0)
            hello_node = next(n for n in drive.nodes.values() if n.name == "hello.py" and not n.trashed)
            drive.update_file_bytes(hello_node.file_id, b"VALUE = 2\n")
            out_pull, _ = run_reconcile(ctx_src, db, drive, cfg, SyncInput())
            self.assertIn(rel_hello, out_pull.skipped_protected)
            self.assertEqual((src_mod_dir / "hello.py").read_bytes(), b"VALUE = 1\n")

    def test_path_scoped_remote_scan_pruning_batch_listing_and_prof_scope(self) -> None:
        """Path-scoped sync prunes unrelated subtrees, exercises list_children_batch, emits ProgressEvent, and invokes profiler spans."""
        from contextlib import contextmanager
        from collections.abc import Iterator

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")

        sibling_ids: dict[int, str] = {}
        for i in range(12):
            top = drive.add_folder(main_id, f"dir_{i:02d}")
            sibling_ids[i] = top
            sub = drive.add_folder(top, "nested")
            drive.add_file(sub, f"item_{i:02d}.txt", f"payload-{i}".encode("utf-8"))

        recorded_spans: list[str] = []

        class _StubProfiler:
            @contextmanager
            def scope_relative(self, name: str) -> Iterator[None]:
                recorded_spans.append(name)
                yield

        progress_log: list[object] = []
        ctx_no_prof = FakeSyncTaskContext(vfs, cfg, progress_log=progress_log, profiler=None)
        with prof_scope(ctx_no_prof, "Gdws/NoProf") as val:
            self.assertIsNone(val)
        self.assertEqual(recorded_spans, [])

        ctx = FakeSyncTaskContext(vfs, cfg, progress_log=progress_log, profiler=_StubProfiler())
        with prof_scope(ctx, "Gdws/ActiveSpan"):
            pass
        self.assertEqual(recorded_spans, ["Gdws/ActiveSpan"])

        with open_state_db(vfs, "storage.local://@/state_prune.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="", new_repo_folder_id=repo_id)

            drive.listed_parent_ids.clear()
            drive.batch_calls = 0
            run_reconcile(ctx, db, drive, cfg, SyncInput(dry_run=True))
            full_parents = len(drive.listed_parent_ids)
            self.assertGreaterEqual(drive.batch_calls, 2)

            drive.listed_parent_ids.clear()
            progress_log.clear()
            out_single, _ = run_reconcile(
                ctx, db, drive, cfg, SyncInput(paths=("dir_03/nested/item_03.txt",), dry_run=True)
            )
            pruned_parents = len(drive.listed_parent_ids)
            self.assertEqual(out_single.pulled_count, 1)
            self.assertLess(pruned_parents, full_parents // 2)
            for idx, fid in sibling_ids.items():
                if idx != 3:
                    self.assertNotIn(fid, drive.listed_parent_ids)
            self.assertGreaterEqual(len(progress_log), 1)

            progress_log.clear()
            out_pull, _ = run_reconcile(
                ctx, db, drive, cfg, SyncInput(paths=("dir_03/nested/item_03.txt",), direction="pull")
            )
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://dir_03/nested/item_03.txt"), b"payload-3")
            phases = {ev.phase for ev in progress_log}
            self.assertIn("scan", phases)
            self.assertIn("sync", phases)


    def test_nested_sparse_overlay_evaporation_prunes_empty_subfolders_and_preserves_non_empty(self) -> None:
        """Evaporating nested branch overlay files prunes empty nested subfolders & overlay root, while keeping non-empty siblings."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_nested_evap.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://src/nested/deep/app.py", b"MAIN_V1")
            run_reconcile(ctx, db, drive, cfg, SyncInput())

            # Switch to feat/deep, push modified nested file -> creates <slug>/src/nested/deep/app.py
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/deep\n", encoding="utf-8")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            vfs.write_bytes("project://src/nested/deep/app.py", b"FEAT_V1")
            out_push, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_push.pushed_count, 1)

            slug = encode_branch_slug("feat/deep")
            repo_node = next(n for n in drive.nodes.values() if n.name == "repo" and not n.trashed)
            ov_root = next(n for n in drive.nodes.values() if n.name == slug and repo_node.file_id in n.parents and not n.trashed)
            ov_src = next(n for n in drive.nodes.values() if n.name == "src" and ov_root.file_id in n.parents and not n.trashed)

            # Revert local & remote overlay back to MAIN_V1 -> file + deep/ + nested/ + src/ + <slug>/ ALL evaporate!
            ov_file = next(n for n in drive.nodes.values() if n.name == "app.py" and n.content == b"FEAT_V1" and not n.trashed)
            vfs.write_bytes("project://src/nested/deep/app.py", b"MAIN_V1")
            drive.update_file_bytes(ov_file.file_id, b"MAIN_V1")
            out_evap, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_evap.evaporated_count, 2)
            self.assertTrue(drive.nodes[ov_file.file_id].trashed)
            self.assertTrue(drive.nodes[ov_src.file_id].trashed)
            self.assertTrue(drive.nodes[ov_root.file_id].trashed)

            # Now recreate overlay with nested file + a native Google Doc sibling in src/keep/ -> empty branch prunes, root stays!
            ov_root2 = drive.add_folder(repo_node.file_id, slug)
            ov_src2 = drive.add_folder(ov_root2, "src")
            ov_nested2 = drive.add_folder(ov_src2, "nested")
            ov_deep2 = drive.add_folder(ov_nested2, "deep")
            ov_file2 = drive.add_file(ov_deep2, "app.py", b"MAIN_V1")
            ov_keep = drive.add_folder(ov_src2, "keep")
            gdoc_id = drive.add_file(ov_keep, "DesignNotes", b"", mime_type="application/vnd.google-apps.document")

            out_partial, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_partial.evaporated_count, 1)
            self.assertTrue(drive.nodes[ov_file2].trashed)
            self.assertTrue(drive.nodes[ov_deep2].trashed)
            self.assertTrue(drive.nodes[ov_nested2].trashed)
            self.assertFalse(drive.nodes[ov_keep].trashed)
            self.assertFalse(drive.nodes[gdoc_id].trashed)
            self.assertFalse(drive.nodes[ov_root2].trashed)

    def test_duplicate_top_level_folders_merge_without_dropping_files_readonly_and_writable(self) -> None:
        """Duplicate repo/, main/, and <slug>/ folders must never drop files in read-only or writable scans."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/feat/dup\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        slug = encode_branch_slug("feat/dup")

        # Duplicate repo/ + duplicate main/ + duplicate <slug>/ with distinct files and one conflicting file
        repo_1 = drive.add_folder("root_folder_1", "repo", created_time="2026-12-27T00:01:00Z")
        repo_2 = drive.add_folder("root_folder_1", "repo", created_time="2026-12-27T00:02:00Z")
        main_1 = drive.add_folder(repo_1, "main", created_time="2026-12-27T00:03:00Z")
        main_2 = drive.add_folder(repo_2, "main", created_time="2026-12-27T00:04:00Z")
        drive.add_file(main_1, "from_m1.txt", b"M1_DATA")
        drive.add_file(main_2, "from_m2.txt", b"M2_DATA")
        drive.add_file(main_1, "conflict.txt", b"VER_A")
        drive.add_file(main_2, "conflict.txt", b"VER_B")
        ov_1 = drive.add_folder(repo_1, slug, created_time="2026-12-27T00:05:00Z")
        ov_2 = drive.add_folder(repo_2, slug, created_time="2026-12-27T00:06:00Z")
        drive.add_file(ov_1, "ov1.txt", b"OV1")
        drive.add_file(ov_2, "ov2.txt", b"OV2")

        with open_state_db(vfs, "storage.local://@/state_dup_top.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")

            # 1. Read-only status --remote sees ALL 4 unique files across both repo/main/slug copies + flags conflict.txt
            st_ro, _ = compute_status_with_details(ctx, db, cfg, StatusInput(remote=True), drive=drive)
            self.assertEqual(st_ro.pending_pull_count, 4)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "conflict.txt" for c in st_ro.conflicts))
            # Read-only must NOT mutate Drive
            self.assertIn("root_folder_1", drive.nodes[repo_2].parents)

            # 2. Writable sync converges unique files into canonical folders & flags conflicting copy without losing anything
            out_wr, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_wr.pulled_count, 4)
            self.assertEqual(vfs.read_bytes("project://from_m1.txt"), b"M1_DATA")
            self.assertEqual(vfs.read_bytes("project://from_m2.txt"), b"M2_DATA")
            self.assertEqual(vfs.read_bytes("project://ov1.txt"), b"OV1")
            self.assertEqual(vfs.read_bytes("project://ov2.txt"), b"OV2")
            self.assertFalse(vfs.exists("project://conflict.txt"))
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "conflict.txt" for c in out_wr.conflicts))
            # Conflict-free duplicate overlay folder ov_2 was quarantined cleanly
            self.assertNotIn(repo_2, drive.nodes[ov_2].parents)

    def test_offline_status_hash_skip_equivalence_and_mtime_touch_safety(self) -> None:
        """Offline status skips hashing only when provably dirty; mtime-only touches and reverts still hash."""

        class _CountingVfsProxy:
            def __init__(self, inner: Any) -> None:
                self._inner = inner
                self.open_read_uris: list[str] = []

            def open_read(self, uri: Any) -> Any:
                self.open_read_uris.append(str(uri))
                return self._inner.open_read(uri)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._inner, name)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        vfs.write_bytes("project://new_file.txt", b"brand-new-content")
        vfs.write_bytes("project://size_changed.txt", b"longer-edited-content")
        vfs.write_bytes("project://mtime_only.txt", b"same-bytes")
        vfs.write_bytes("project://same_size_edit.txt", b"BBBBBBBBBB")
        vfs.write_bytes("project://reverted.txt", b"orig")

        sha_old_sz = hashlib.sha256(b"short").hexdigest()
        sha_mtime = hashlib.sha256(b"same-bytes").hexdigest()
        sha_same_sz_orig = hashlib.sha256(b"AAAAAAAAAA").hexdigest()
        sha_reverted_orig = hashlib.sha256(b"orig").hexdigest()
        sha_reverted_tmp = hashlib.sha256(b"temporary-longer-edit").hexdigest()

        cfg = GdriveWorkspaceConfig(root_folder_id="root_1")
        with open_state_db(vfs, "storage.local://@/state_offline_hash_skip.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_1", new_drive_id="")
            upsert_baseline(db, BaselineRow("main", "size_changed.txt", sha_old_sz, 1, "f1", False, None))
            upsert_baseline(db, BaselineRow("main", "mtime_only.txt", sha_mtime, 1, "f2", False, None))
            upsert_baseline(db, BaselineRow("main", "same_size_edit.txt", sha_same_sz_orig, 1, "f3", False, None))
            upsert_baseline(db, BaselineRow("main", "reverted.txt", sha_reverted_orig, 1, "f4", False, None))
            upsert_hash_cache_entries(
                db,
                [
                    ("size_changed.txt", len(b"short"), 1, "", sha_old_sz),
                    ("mtime_only.txt", len(b"same-bytes"), 1, "", sha_mtime),
                    ("same_size_edit.txt", len(b"AAAAAAAAAA"), 1, "", sha_same_sz_orig),
                    ("reverted.txt", len(b"temporary-longer-edit"), 1, "", sha_reverted_tmp),
                ],
            )

            proxy_vfs = _CountingVfsProxy(vfs)
            ctx = FakeSyncTaskContext(proxy_vfs, cfg)
            st, pending = compute_status_with_details(ctx, db, cfg, StatusInput(remote=False))

            self.assertEqual(st.opted_in_files, 5)
            self.assertEqual(st.pending_push_count, 3)
            self.assertEqual(pending, ("new_file.txt", "same_size_edit.txt", "size_changed.txt"))
            hashed_basenames = sorted(u.rsplit("/", 1)[-1] for u in proxy_vfs.open_read_uris)
            self.assertEqual(hashed_basenames, ["mtime_only.txt", "reverted.txt", "same_size_edit.txt"])

    def test_fast_sync_space_matcher_parity_and_conservative_fallbacks(self) -> None:
        """Fast /gdws_sync matcher avoids per-path match_spaces yet falls back on single-file entries & missing dirs."""

        class _SpacesWithSpecs:
            def __init__(self, inner: Any, specs: tuple[SpaceSpec, ...]) -> None:
                self._inner = inner
                self._specs = specs
                self.list_spaces_calls = 0
                self.match_spaces_calls = 0

            def list_files(self, space_id: str) -> tuple[object, ...]:
                return self._inner.list_files(space_id)

            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                self.list_spaces_calls += 1
                return self._specs

            def match_spaces(self, target: Any) -> tuple[object, ...]:
                self.match_spaces_calls += 1
                return self._inner.match_spaces(target)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        vfs.write_bytes("project://pkg/live.py", b"x = 1\n")
        vfs.write_bytes("project://docs/live.md", b"# hi\n")
        sha_live_py = hashlib.sha256(b"x = 1\n").hexdigest()
        sha_live_md = hashlib.sha256(b"# hi\n").hexdigest()
        sha_del = hashlib.sha256(b"deleted").hexdigest()

        cfg = GdriveWorkspaceConfig(root_folder_id="root_1")
        specs = (
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(
                    SemanticUri.parse("project://pkg"),
                    SemanticUri.parse("project://docs/single_entry.md"),
                ),
                include=("*",),
                exclude=("*.bak",),
            ),
        )
        with open_state_db(vfs, "storage.local://@/state_fast_space_matcher.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_1", new_drive_id="")
            upsert_baseline(db, BaselineRow("main", "pkg/live.py", sha_live_py, 1, "f1", False, None))
            upsert_baseline(db, BaselineRow("main", "docs/live.md", sha_live_md, 1, "f2", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_a.py", sha_del, 1, "f3", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_b.py", sha_del, 1, "f4", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/ignored.bak", sha_del, 1, "f5", False, None))

            ctx_fast = FakeSyncTaskContext(vfs, cfg)
            wrapped_spaces = _SpacesWithSpecs(ctx_fast.spaces, specs)
            ctx_fast.spaces = wrapped_spaces
            st_fast, pend_fast = compute_status_with_details(ctx_fast, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_spaces.list_spaces_calls, 1)
            self.assertEqual(wrapped_spaces.match_spaces_calls, 0)
            self.assertEqual(st_fast.pending_push_count, 2)
            self.assertEqual(pend_fast, ("pkg/del_a.py", "pkg/del_b.py"))

            # Deleted single-file entry (rp == ent.ws_prefix) MUST fall back to match_spaces, never misclassify out_of_space
            upsert_baseline(db, BaselineRow("main", "docs/single_entry.md", sha_del, 1, "f6", False, None))
            st_single, pend_single = compute_status_with_details(ctx_fast, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_spaces.match_spaces_calls, 1)
            self.assertEqual(st_single.pending_push_count, 3)
            self.assertIn("docs/single_entry.md", pend_single)

            # Deleted file whose parent dir has no live local files ALSO falls back cleanly to match_spaces
            upsert_baseline(db, BaselineRow("main", "vanished_dir/orphan.py", sha_del, 1, "f7", False, None))
            st_fb_dir, pend_fb_dir = compute_status_with_details(ctx_fast, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_spaces.match_spaces_calls, 3)
            self.assertEqual(st_fb_dir.pending_push_count, 4)
            self.assertIn("vanished_dir/orphan.py", pend_fb_dir)

    def test_fast_sync_space_matcher_default_empty_include_and_star_glob_fallback(self) -> None:
        """Non-gitignore empty include defaults to '*', while '*/**' conservatively falls back to match_spaces."""

        class _SpacesWithSpecs:
            def __init__(self, inner: Any, specs: tuple[SpaceSpec, ...]) -> None:
                self._inner = inner
                self._specs = specs
                self.list_spaces_calls = 0
                self.match_spaces_calls = 0

            def list_files(self, space_id: str) -> tuple[object, ...]:
                return self._inner.list_files(space_id)

            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                self.list_spaces_calls += 1
                return self._specs

            def match_spaces(self, target: Any) -> tuple[object, ...]:
                self.match_spaces_calls += 1
                return self._inner.match_spaces(target)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        vfs.write_bytes("project://pkg/live.py", b"x = 1\n")
        sha_live = hashlib.sha256(b"x = 1\n").hexdigest()
        sha_del = hashlib.sha256(b"deleted").hexdigest()
        cfg = GdriveWorkspaceConfig(root_folder_id="root_1")

        # Empty include=() on gdws_sync MUST default to ("*",), while empty include=() on gitignore MUST stay empty
        specs_empty_inc = (
            SpaceSpec(
                space_id=SpaceId(owner="core", name="gitignore"),
                entries=(SemanticUri.parse("project://pkg"),),
                include=(),
            ),
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(SemanticUri.parse("project://pkg"),),
                include=(),
                exclude=("*.bak",),
                compose=("!core/gitignore",),
            ),
        )
        with open_state_db(vfs, "storage.local://@/state_fast_empty_inc.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_1", new_drive_id="")
            upsert_baseline(db, BaselineRow("main", "pkg/live.py", sha_live, 1, "f1", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_a.py", sha_del, 1, "f2", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_b.py", sha_del, 1, "f3", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/ignored.bak", sha_del, 1, "f4", False, None))

            ctx = FakeSyncTaskContext(vfs, cfg)
            wrapped_empty = _SpacesWithSpecs(ctx.spaces, specs_empty_inc)
            ctx.spaces = wrapped_empty
            st_empty, pend_empty = compute_status_with_details(ctx, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_empty.list_spaces_calls, 1)
            self.assertEqual(wrapped_empty.match_spaces_calls, 0)
            self.assertEqual(st_empty.pending_push_count, 2)
            self.assertEqual(pend_empty, ("pkg/del_a.py", "pkg/del_b.py"))

            # "*/**" is NOT universal (requires a subdir); matcher MUST return None and delegate to match_spaces
            specs_star_glob = (
                SpaceSpec(
                    space_id=SpaceId(owner="project", name="gdws_sync"),
                    entries=(SemanticUri.parse("project://pkg"),),
                    include=("*/**",),
                ),
            )
            wrapped_star = _SpacesWithSpecs(FakeSyncTaskContext(vfs, cfg).spaces, specs_star_glob)
            ctx.spaces = wrapped_star
            proj_root = str(vfs.try_get_physical_path("project://") or "")
            self.assertIsNone(
                build_sync_space_fast_matcher(
                    ctx,
                    workspace_roots=(proj_root, proj_root, "yscb/"),
                    known_local_paths=frozenset({"pkg/live.py"}),
                )
            )
            st_star, pend_star = compute_status_with_details(ctx, db, cfg, StatusInput(remote=False))
            self.assertGreaterEqual(wrapped_star.match_spaces_calls, 3)
            self.assertEqual(st_star.pending_push_count, 3)
            self.assertEqual(pend_star, ("pkg/del_a.py", "pkg/del_b.py", "pkg/ignored.bak"))

    def test_fast_sync_space_matcher_physical_path_errors_and_yscb_control_plane_fallback(self) -> None:
        """try_get_physical_path errors/None and any yscb/ control-plane path conservatively fall back to match_spaces."""

        class _SpacesWithSpecs:
            def __init__(self, inner: Any, specs: tuple[SpaceSpec, ...]) -> None:
                self._inner = inner
                self._specs = specs
                self.match_spaces_calls = 0

            def list_files(self, space_id: str) -> tuple[object, ...]:
                return self._inner.list_files(space_id)

            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return self._specs

            def match_spaces(self, target: Any) -> tuple[object, ...]:
                self.match_spaces_calls += 1
                return self._inner.match_spaces(target)

        class _VfsPhysProxy:
            def __init__(self, inner: Any, *, raise_uri: str = "", none_uri: str = "") -> None:
                self._inner = inner
                self._raise_uri = raise_uri
                self._none_uri = none_uri

            def try_get_physical_path(self, uri: Any) -> Any:
                s = str(uri)
                if self._raise_uri and s == self._raise_uri:
                    raise YscbError(ErrorCode.ACCESS_DENIED, "simulated access denied")
                if self._none_uri and s == self._none_uri:
                    return None
                return self._inner.try_get_physical_path(uri)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._inner, name)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        vfs.write_bytes("project://pkg/live.py", b"x = 1\n")
        sha_live = hashlib.sha256(b"x = 1\n").hexdigest()
        sha_del = hashlib.sha256(b"deleted").hexdigest()
        cfg = GdriveWorkspaceConfig(root_folder_id="root_1")
        proj_root = str(vfs.try_get_physical_path("project://") or "")

        with open_state_db(vfs, "storage.local://@/state_fast_phys_err.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_1", new_drive_id="")
            upsert_baseline(db, BaselineRow("main", "pkg/live.py", sha_live, 1, "f1", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_a.py", sha_del, 1, "f2", False, None))
            upsert_baseline(db, BaselineRow("main", "pkg/del_b.py", sha_del, 1, "f3", False, None))

            # 1) try_get_physical_path raising YscbError(ACCESS_DENIED) must return None and fall back safely
            proxy_err = _VfsPhysProxy(vfs, raise_uri="storage.local://other/secret")
            ctx_err = FakeSyncTaskContext(proxy_err, cfg)
            specs_err = (
                SpaceSpec(
                    space_id=SpaceId(owner="project", name="gdws_sync"),
                    entries=(
                        SemanticUri.parse("project://pkg"),
                        SemanticUri.parse("storage.local://other/secret"),
                    ),
                    include=("*",),
                ),
            )
            wrapped_err = _SpacesWithSpecs(ctx_err.spaces, specs_err)
            ctx_err.spaces = wrapped_err
            self.assertIsNone(
                build_sync_space_fast_matcher(
                    ctx_err,
                    workspace_roots=(proj_root, proj_root, "yscb/"),
                    known_local_paths=frozenset({"pkg/live.py"}),
                )
            )
            st_err, pend_err = compute_status_with_details(ctx_err, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_err.match_spaces_calls, 2)
            self.assertEqual(st_err.pending_push_count, 2)
            self.assertEqual(pend_err, ("pkg/del_a.py", "pkg/del_b.py"))

            # 2) try_get_physical_path returning None must also fall back (never silently drop the entry)
            proxy_none = _VfsPhysProxy(vfs, none_uri="project://unmounted")
            ctx_none = FakeSyncTaskContext(proxy_none, cfg)
            specs_none = (
                SpaceSpec(
                    space_id=SpaceId(owner="project", name="gdws_sync"),
                    entries=(
                        SemanticUri.parse("project://pkg"),
                        SemanticUri.parse("project://unmounted"),
                    ),
                    include=("*",),
                ),
            )
            wrapped_none = _SpacesWithSpecs(ctx_none.spaces, specs_none)
            ctx_none.spaces = wrapped_none
            self.assertIsNone(
                build_sync_space_fast_matcher(
                    ctx_none,
                    workspace_roots=(proj_root, proj_root, "yscb/"),
                    known_local_paths=frozenset({"pkg/live.py"}),
                )
            )
            st_none, pend_none = compute_status_with_details(ctx_none, db, cfg, StatusInput(remote=False))
            self.assertEqual(wrapped_none.match_spaces_calls, 2)
            self.assertEqual(st_none.pending_push_count, 2)
            self.assertEqual(pend_none, ("pkg/del_a.py", "pkg/del_b.py"))

        # 3) Protected yscb/ control-plane subtrees MUST fall back, while explicit under_yscb_root non-core source hits fast path
        ctx_yscb = FakeSyncTaskContext(vfs, cfg)
        ctx_yscb.workspace_root = f"{proj_root}/yscb"
        specs_yscb_explicit = (
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(
                    SemanticUri.parse("project://"),
                    SemanticUri.parse("project://yscb/source"),
                ),
                include=("*",),
            ),
        )
        ctx_yscb.spaces = _SpacesWithSpecs(ctx_yscb.spaces, specs_yscb_explicit)
        known_yscb = frozenset(
            {
                "pkg/live.py",
                "yscb/live_top.txt",
                "yscb/config/core/live.json",
                "yscb/source/core/live.py",
                "yscb/source/demo_mod/live.py",
                "yscb/.modules/mod/live.py",
                "yscb/.staging_x/live.py",
                "yscb/config.local/gdws/live.json",
            }
        )
        matcher = build_sync_space_fast_matcher(
            ctx_yscb,
            workspace_roots=(proj_root, proj_root, "yscb/"),
            known_local_paths=known_yscb,
        )
        self.assertIsNotNone(matcher)
        assert matcher is not None
        self.assertIsNone(matcher.try_match("yscb/yscb.config.json", allow_out_of_space=True))
        self.assertIsNone(matcher.try_match("yscb/config/core/deleted.json", allow_out_of_space=True))
        self.assertIsNone(matcher.try_match("yscb/source/core/deleted.py", allow_out_of_space=True))
        self.assertIsNone(matcher.try_match("yscb/.modules/mod/deleted.py", allow_out_of_space=True))
        self.assertIsNone(matcher.try_match("yscb/.staging_x/deleted.py", allow_out_of_space=True))
        self.assertIsNone(matcher.try_match("yscb/config.local/gdws/deleted.json", allow_out_of_space=True))
        self.assertEqual(matcher.try_match("yscb/source/demo_mod/deleted.py", allow_out_of_space=True), "in_space")
        self.assertEqual(matcher.try_match("pkg/del_a.py", allow_out_of_space=True), "in_space")

        # Without an explicit under_yscb_root entry, project:// alone must NOT match yscb/source/demo_mod/...
        specs_proj_only = (
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(SemanticUri.parse("project://"),),
                include=("*",),
            ),
        )
        ctx_yscb.spaces = _SpacesWithSpecs(ctx_yscb.spaces, specs_proj_only)
        matcher_proj_only = build_sync_space_fast_matcher(
            ctx_yscb,
            workspace_roots=(proj_root, proj_root, "yscb/"),
            known_local_paths=known_yscb,
        )
        self.assertIsNotNone(matcher_proj_only)
        assert matcher_proj_only is not None
        self.assertEqual(
            matcher_proj_only.try_match("yscb/source/demo_mod/deleted.py", allow_out_of_space=True),
            "out_of_space",
        )

        # With explicit module.source:// entry (colocated), <yscb>/source/core/... aligns with Core allow_source_core_read
        vfs_coloc = make_sandbox_vfs(self.sandbox, "gdrive-workspace", colocated=True)
        coloc_root = str(vfs_coloc.try_get_physical_path("project://") or "").replace("\\", "/").rstrip("/")
        yscb_dir_name = self.sandbox.yscb_root.name
        ctx_coloc = FakeSyncTaskContext(vfs_coloc, cfg)
        ctx_coloc.workspace_root = self.sandbox.yscb_root
        specs_mod_src = (
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(SemanticUri.parse("module.source://"),),
                include=("*",),
            ),
        )
        ctx_coloc.spaces = _SpacesWithSpecs(ctx_coloc.spaces, specs_mod_src)
        matcher_mod_src = build_sync_space_fast_matcher(
            ctx_coloc,
            workspace_roots=(coloc_root, coloc_root, f"{yscb_dir_name}/"),
            known_local_paths=frozenset(
                {f"{yscb_dir_name}/source/core/live.py", f"{yscb_dir_name}/config/core/live.json"}
            ),
        )
        self.assertIsNotNone(matcher_mod_src)
        assert matcher_mod_src is not None
        self.assertEqual(
            matcher_mod_src.try_match(f"{yscb_dir_name}/source/core/deleted.py", allow_out_of_space=True),
            "in_space",
        )
        self.assertIsNone(
            matcher_mod_src.try_match(f"{yscb_dir_name}/config/core/deleted.json", allow_out_of_space=True)
        )

    def test_fast_sync_space_matcher_win32_case_insensitive_matching(self) -> None:
        """Under simulated Win32 (_IS_WIN=True), _normcase aligns root, entry, dir, and yscb prefix case."""

        class _SpacesStub:
            def __init__(self, specs: tuple[SpaceSpec, ...]) -> None:
                self._specs = specs

            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return self._specs

        class _WinCaseVfsProxy:
            def __init__(self, inner: Any, orig_root: str, upper_root: str) -> None:
                self._inner = inner
                self._orig_root = orig_root
                self._upper_root = upper_root

            def try_get_physical_path(self, uri: Any) -> Any:
                hp = self._inner.try_get_physical_path(uri)
                if hp is None:
                    return None
                s = str(hp).replace("\\", "/")
                if s.startswith(self._orig_root):
                    return self._upper_root + s[len(self._orig_root) :]
                return hp

            def __getattr__(self, name: str) -> Any:
                return getattr(self._inner, name)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        vfs.write_bytes("project://Pkg/live.py", b"x = 1\n")
        proj_str = str(vfs.try_get_physical_path("project://") or "").replace("\\", "/").rstrip("/")
        proxy_vfs = _WinCaseVfsProxy(vfs, proj_str, proj_str.upper())

        cfg = GdriveWorkspaceConfig(root_folder_id="root_1")
        ctx = FakeSyncTaskContext(proxy_vfs, cfg)
        ctx.workspace_root = f"{proj_str.upper()}/Yscb"
        specs = (
            SpaceSpec(
                space_id=SpaceId(owner="project", name="gdws_sync"),
                entries=(
                    SemanticUri.parse("project://Pkg"),
                    SemanticUri.parse("project://pkg/single.md"),
                ),
                include=(),
                exclude=("*.bak",),
            ),
        )
        ctx.spaces = _SpacesStub(specs)
        ws_roots = (proj_str.lower(), proj_str.lower(), "YSCB/")
        known = frozenset({"PKG/live.py", "YSCB/config/core/live.json"})

        with patch.object(_space_matcher, "_IS_WIN", True):
            matcher = build_sync_space_fast_matcher(ctx, workspace_roots=ws_roots, known_local_paths=known)
            self.assertIsNotNone(matcher)
            assert matcher is not None
            self.assertEqual(matcher.try_match("pkg/del_a.py", allow_out_of_space=True), "in_space")
            self.assertIsNone(matcher.try_match("PKG/live.py", allow_out_of_space=True))
            self.assertEqual(matcher.try_match("pkg/ignored.BAK", allow_out_of_space=True), "out_of_space")
            self.assertIsNone(matcher.try_match("PKG/single.md", allow_out_of_space=True))
            self.assertIsNone(matcher.try_match("yscb/config/core/del.json", allow_out_of_space=True))

        with patch.object(_space_matcher, "_IS_WIN", False):
            self.assertIsNone(build_sync_space_fast_matcher(ctx, workspace_roots=ws_roots, known_local_paths=known))

    def test_clear_project_files_removes_readonly_git_and_dispatches_rmtree_by_python_version(self) -> None:
        """clear_project_files removes readonly .git trees and selects onerror (3.11) vs onexc (3.12+)."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        clear_project_files(self.sandbox.project_dir, vfs)
        git_dir = self.sandbox.project_dir / ".git"
        real_rmtree = shutil.rmtree
        real_version_info = sys.version_info

        def _populate_readonly_git() -> None:
            obj_dir = git_dir / "objects" / "ab"
            obj_dir.mkdir(parents=True, exist_ok=True)
            obj_file = obj_dir / "readonly_pack"
            obj_file.write_bytes(b"git-object-bytes")
            os.chmod(obj_file, stat.S_IREAD)
            os.chmod(obj_dir, stat.S_IREAD | stat.S_IEXEC)

        def _restore_git_permissions() -> None:
            if not git_dir.exists() or git_dir.is_symlink():
                return
            for root, dirs, files in os.walk(git_dir):
                os.chmod(root, stat.S_IRWXU)
                for name in dirs:
                    p = os.path.join(root, name)
                    if not os.path.islink(p):
                        os.chmod(p, stat.S_IRWXU)
                for name in files:
                    p = os.path.join(root, name)
                    if not os.path.islink(p):
                        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)

        self.addCleanup(_restore_git_permissions)

        # 1. Real cleanup of readonly .git subtree + project file with zero DeprecationWarning.
        _populate_readonly_git()
        vfs.write_bytes("project://transient.txt", b"temp\n")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            clear_project_files(self.sandbox.project_dir, vfs)
        self.assertFalse(git_dir.exists())
        self.assertFalse((self.sandbox.project_dir / "transient.txt").exists())
        self.assertEqual([str(w.message) for w in caught], [])

        # 2. Simulated Python 3.11 signature: accepts onerror only and rejects onexc.
        _populate_readonly_git()
        py311_calls: list[dict[str, Any]] = []

        def _py311_rmtree(path: Any, ignore_errors: bool = False, onerror: Any = None) -> None:
            py311_calls.append({"path": path, "ignore_errors": ignore_errors, "onerror": onerror})
            self.assertTrue(callable(onerror))
            if real_version_info >= (3, 12):
                real_rmtree(path, onexc=lambda fn, p, exc: onerror(fn, p, (type(exc), exc, exc.__traceback__)))
            else:
                real_rmtree(path, onerror=onerror)

        with patch.object(sys, "version_info", (3, 11, 18, "final", 0)), patch.object(shutil, "rmtree", _py311_rmtree):
            clear_project_files(self.sandbox.project_dir, vfs)
        self.assertEqual(len(py311_calls), 1)
        self.assertEqual(py311_calls[0]["path"], git_dir)
        self.assertTrue(callable(py311_calls[0]["onerror"]))
        self.assertFalse(git_dir.exists())

        # 3. Simulated Python 3.12+ dispatch: passes onexc and leaves onerror as None.
        _populate_readonly_git()
        py312_calls: list[dict[str, Any]] = []

        def _py312_rmtree(
            path: Any,
            ignore_errors: bool = False,
            onerror: Any = None,
            *,
            onexc: Any = None,
        ) -> None:
            py312_calls.append({"path": path, "ignore_errors": ignore_errors, "onerror": onerror, "onexc": onexc})
            self.assertIsNone(onerror)
            self.assertTrue(callable(onexc))
            if real_version_info >= (3, 12):
                real_rmtree(path, onexc=onexc)
            else:
                real_rmtree(path, onerror=lambda fn, p, exc_info: onexc(fn, p, exc_info[1]))

        with patch.object(sys, "version_info", (3, 12, 0, "final", 0)), patch.object(shutil, "rmtree", _py312_rmtree):
            clear_project_files(self.sandbox.project_dir, vfs)
        self.assertEqual(len(py312_calls), 1)
        self.assertEqual(py312_calls[0]["path"], git_dir)
        self.assertIsNone(py312_calls[0]["onerror"])
        self.assertTrue(callable(py312_calls[0]["onexc"]))
        self.assertFalse(git_dir.exists())
