"""Tests for Scenarios A, B, C, D, H, J: 5-rule reconciliation, concurrent state write, tombstones, unidirectional isolation, and resumable."""

from __future__ import annotations

import hashlib
import json
import shutil

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace.classifier import encode_branch_slug
from gdrive_workspace.config import (
    PENDING_DELETED_SENTINEL,
    REMOTE_STATE_FILENAME,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.reconciler import run_reconcile
from gdrive_workspace.remote_state import (
    RemoteWorkspaceState,
    SeqEntry,
    StateMutation,
    commit_state_mutations_with_verify,
    parse_workspace_state,
)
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
)
from sdk import SyncInput

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestRemoteStateAndReconciler(WorkspaceTestFixture):
    """Covers Scenarios A, B, C, D, H, J from R02 Verification Gate."""

    def _clear_project_files(self, vfs: object) -> None:
        git_dir = self.sandbox.project_dir / ".git"
        if git_dir.exists():
            shutil.rmtree(git_dir)
        for uri in list(vfs.iter_entries("project://", recursive=False)):
            if uri.rel_path and not uri.rel_path.startswith("."):
                vfs.delete(uri, recursive=True)

    def test_scenario_a_and_b_rollback_conflict_vs_multi_local_git_pull_fast_forward(self) -> None:
        vfs_a = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs_a)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx_a = FakeSyncTaskContext(vfs_a, cfg)

        with open_state_db(vfs_a, "storage.local://@/state_a.db") as db_a, open_state_db(vfs_a, "storage.local://@/state_b.db") as db_b:
            rebind_watermarks(db_a, new_root_folder_id="root_folder_1", new_drive_id="")
            rebind_watermarks(db_b, new_root_folder_id="root_folder_1", new_drive_id="")

            # Machine A pushes H1, then Machine B syncs H1 (B=H1, seen_seq=q1)
            vfs_a.write_bytes("project://doc.txt", b"H1")
            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            run_reconcile(ctx_a, db_b, drive, cfg, SyncInput())

            # Machine A pushes H2 (q=2)
            vfs_a.write_bytes("project://doc.txt", b"H2")
            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            # Remote edits doc.txt -> H3
            doc_node = next(n for n in drive.nodes.values() if n.name == "doc.txt" and not n.trashed)
            drive.update_file_bytes(doc_node.file_id, b"H3")

            # Scenario B: Machine B runs `git pull` (so local is now H2 while B=H1, seen_seq < M.q) -> fast-forwards cleanly to H3!
            vfs_a.write_bytes("project://doc.txt", b"H2")
            out_b, _ = run_reconcile(ctx_a, db_b, drive, cfg, SyncInput())
            self.assertEqual(out_b.exit_code(), 0)
            self.assertEqual(out_b.pulled_count, 1)
            self.assertEqual(out_b.quarantined_count, 0)
            self.assertEqual(vfs_a.read_bytes("project://doc.txt"), b"H3")

            # Scenario A: Machine A pulls H3 (seen_seq >= M.q), then deliberately rolls back locally to H2 while remote moves to H4 -> MUST be Rule 5 conflict!
            run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            vfs_a.write_bytes("project://doc.txt", b"H2")
            drive.update_file_bytes(doc_node.file_id, b"H4")
            out_a, _ = run_reconcile(ctx_a, db_a, drive, cfg, SyncInput())
            self.assertEqual(out_a.exit_code(), 1)
            self.assertEqual(len(out_a.conflicts), 1)
            self.assertEqual(out_a.conflicts[0].kind, "CONTENT_CONFLICT")
            self.assertEqual(vfs_a.read_bytes("project://doc.txt"), b"H2")

    def test_scenario_c_concurrent_state_no_if_match_403_revisions_and_no_zombie_tombstone(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")
        drive.fail_revisions_403 = True

        # Simulate initial dual files.create race producing 2 duplicate _workspace_state.json files
        st1 = RemoteWorkspaceState(
            v=1, next_seq=5, branches={"feat__x--11111111": "feat/x"},
            pushed={"main": {"a.txt": SeqEntry("aaa", 3)}},
            tombstones={"feat/x": {"old.txt": SeqEntry("oldsha", 4)}},
        )
        st2 = RemoteWorkspaceState(
            v=1, next_seq=7, branches={},
            pushed={"main": {"b.txt": SeqEntry("bbb", 6)}},
            tombstones={"feat/x": {"old.txt": SeqEntry(None, 6)}},  # monotonic tombstone cancellation!
        )
        f1 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st1.to_json_bytes(), created_time="2026-12-27T00:00:01Z")
        f2 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st2.to_json_bytes(), created_time="2026-12-27T00:00:02Z")

        # Also simulate concurrent writer overwriting canonical file right before our upload
        def _peer_overwrite(d: FakeDriveClient) -> None:
            peer_st = RemoteWorkspaceState(
                v=1, next_seq=9, branches={},
                pushed={"main": {"peer.txt": SeqEntry("ppp", 8)}},
                tombstones={},
            )
            d.update_file_bytes(f1, peer_st.to_json_bytes())

        drive.on_before_state_upload = _peer_overwrite
        final_st, assigned = commit_state_mutations_with_verify(
            ctx, drive,
            root_folder_id="root_folder_1",
            mutations=[StateMutation("pushed", "main", "mine.txt", "mmm")],
            active_branch="main",
            settle_sec=0.0,
        )
        # Canonical f1 kept in root, duplicate f2 moved to _quarantine/, old tombstone stays cancelled (s=None), mine.txt persisted
        self.assertIn("root_folder_1", drive.nodes[f1].parents)
        self.assertNotIn("root_folder_1", drive.nodes[f2].parents)
        self.assertIn(("pushed", "main", "mine.txt"), assigned)
        self.assertEqual(final_st.get_pushed("main", "mine.txt").s, "mmm")
        self.assertEqual(final_st.get_pushed("main", "a.txt").s, "aaa")
        self.assertEqual(final_st.get_pushed("main", "b.txt").s, "bbb")
        self.assertIsNone(final_st.get_tombstone("feat/x", "old.txt").s)


    def test_scenario_d_branch_delete_overlay_override_and_pull_pending_delete_protection(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        # Put repo on branch 'feat/ui'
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
            # Simulate crash right after local delete of inherited main/legacy.py before flushing tombstone
            upsert_baseline(
                db,
                BaselineRow(
                    branch="feat/ui",
                    rel_path="legacy.py",
                    baseline_sha256=main_sha,
                    seen_seq=1,
                    remote_file_id=None,
                    remote_is_overlay=False,
                    pending_pushed_sha=PENDING_DELETED_SENTINEL,
                ),
            )

            # Running --pull MUST NOT delete the pending '__DELETED__' row and MUST NOT resurrect legacy.py from main/
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 0)
            self.assertFalse(vfs.exists("project://legacy.py"))
            rows_after_pull = load_baselines_snapshot(db, "feat/ui")
            self.assertIn(("feat/ui", "legacy.py"), rows_after_pull)
            self.assertEqual(rows_after_pull[("feat/ui", "legacy.py")].pending_pushed_sha, PENDING_DELETED_SENTINEL)

            # Subsequent normal sync flushes tombstone to _workspace_state.json and clears pending row
            out_sync, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_sync.exit_code(), 0)
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
            st = parse_workspace_state(state_node.content)
            self.assertEqual(st.get_tombstone("feat/ui", "legacy.py").s, main_sha)

            # Now remote recreates entity overlay directly under repo/<slug>/legacy.py (no intermediate branches/ folder)
            ov_dir = drive.ensure_folder(ctx, repo_id, encode_branch_slug("feat/ui"))
            drive.add_file(ov_dir, "legacy.py", b"RECREATED_IN_OVERLAY")
            out_reborn, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_reborn.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://legacy.py"), b"RECREATED_IN_OVERLAY")
            self.assertFalse(any(n.name == "branches" and not n.trashed for n in drive.nodes.values()))

    def test_scenario_h_and_j_unidirectional_isolation_partial_cursor_and_resumable_410(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        git_dir = self.sandbox.project_dir / ".git"
        if git_dir.exists():
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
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

            # Local edits a.txt; remote edits b.txt
            vfs.write_bytes("project://a.txt", b"A2_LOCAL")
            b_node = next(n for n in drive.nodes.values() if n.name == "b.txt" and not n.trashed)
            drive.update_file_bytes(b_node.file_id, b"B2_REMOTE")

            # --pull must NOT push a.txt or overwrite local a.txt, and pulls b.txt
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pushed_count, 0)
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertEqual(out_pull.skipped_direction_count, 1)
            self.assertEqual(vfs.read_bytes("project://a.txt"), b"A2_LOCAL")
            self.assertEqual(vfs.read_bytes("project://b.txt"), b"B2_REMOTE")
            self.assertEqual(read_watermarks_snapshot(db).changes_page_token, cursor_before)

            # Partial sync of a.txt must NOT advance changes_page_token
            out_part, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("a.txt",)))
            self.assertEqual(out_part.pushed_count, 1)
            self.assertEqual(read_watermarks_snapshot(db).changes_page_token, cursor_before)

            # --push skips remote update without touching local file
            drive.update_file_bytes(b_node.file_id, b"B3_REMOTE")
            out_push, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="push"))
            self.assertEqual(out_push.pulled_count, 0)
            self.assertEqual(vfs.read_bytes("project://b.txt"), b"B2_REMOTE")

            # Scenario J: Resumable large file (>5 MiB) -> 410 expired session clears upload_sessions & retries cleanly
            big_bytes = b"Z" * (5 * 1024 * 1024 + 1024)
            big_sha = hashlib.sha256(big_bytes).hexdigest()
            vfs.write_bytes("project://big.bin", big_bytes)
            save_upload_session(
                db,
                UploadSessionRow("main", "big.bin", big_sha, None, None, "https://example.invalid/expired", 1000),
            )
            drive.fail_next_resumable_410 = True
            out_big, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("big.bin",)))
            self.assertEqual(out_big.pushed_count, 1)
            self.assertGreaterEqual(drive.resumable_resumes_used, 1)
            self.assertGreaterEqual(drive.resumable_sessions_started, 1)
            self.assertIsNone(load_upload_session(db, "main", "big.bin"))
            big_node = next(n for n in drive.nodes.values() if n.name == "big.bin" and not n.trashed)
            self.assertEqual(big_node.sha256, big_sha)

    def test_repo_layer_custom_default_branch_and_free_zone_isolation(self) -> None:
        """Verify custom repo_dir + default_branch layout, flat branch siblings under repo_dir, and free-zone isolation."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/core_v2\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", repo_dir="ws_repo", default_branch="core_v2")
        drive = FakeDriveClient(root_id="root_folder_1")
        # External free-zone file outside ws_repo/ must NEVER be synced or enter managed_folder_ids
        free_dir = drive.add_folder("root_folder_1", "free_notes")
        drive.add_file(free_dir, "draft.md", b"CLOUD_ONLY_DRAFT")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_custom.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://base.txt", b"BASE_V1")
            out_base, managed = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_base.pushed_count, 1)
            self.assertEqual(out_base.pulled_count, 0)
            self.assertFalse(vfs.exists("project://draft.md"))
            self.assertNotIn("root_folder_1", managed)
            self.assertNotIn(free_dir, managed)

            # Verify ws_repo/core_v2/base.txt and root/.yscb_workspace_state.json exist in pure-branch layout
            repo_node = next(n for n in drive.nodes.values() if n.name == "ws_repo" and "root_folder_1" in n.parents)
            base_node = next(n for n in drive.nodes.values() if n.name == "core_v2" and repo_node.file_id in n.parents)
            file_node = next(n for n in drive.nodes.values() if n.name == "base.txt" and base_node.file_id in n.parents)
            self.assertEqual(file_node.content, b"BASE_V1")
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and "root_folder_1" in n.parents)
            self.assertEqual(parse_workspace_state(state_node.content).get_pushed("core_v2", "base.txt").s, file_node.sha256)
            # ws_repo/ contains strictly branch folders (no state JSON or README)
            self.assertFalse(any(n.name == REMOTE_STATE_FILENAME and repo_node.file_id in n.parents for n in drive.nodes.values()))

            # Switch to non-default branch 'feat/ui' and push diff -> lands directly under ws_repo/feat__ui--<sha8>/ (no branches/)
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/ui\n", encoding="utf-8")
            vfs.write_bytes("project://feat.txt", b"FEAT_ONLY")
            out_feat, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_feat.pushed_count, 1)
            slug = encode_branch_slug("feat/ui")
            ov_node = next(n for n in drive.nodes.values() if n.name == slug and repo_node.file_id in n.parents)
            feat_file = next(n for n in drive.nodes.values() if n.name == "feat.txt" and ov_node.file_id in n.parents)
            self.assertEqual(feat_file.content, b"FEAT_ONLY")
            self.assertFalse(ov_node.trashed)
            self.assertEqual(out_feat.evaporated_count, 0)
            self.assertFalse(any(n.name == "branches" and not n.trashed for n in drive.nodes.values()))
            # Feature branch sync must preserve base branch baselines
            self.assertIn(("core_v2", "base.txt"), load_baselines_snapshot(db))

    def test_overlay_tombstone_lifecycle_and_gitignore_symmetric_protection(self) -> None:
        """Verify branch delete of main+overlay file writes main tombstone, equal evaporation cancels tombstone, and .gitignore stays protected."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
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

                # Push app.py (M1) and .gitignore on main (seed .gitignore via host disk since VFS guards .gitignore)
                vfs.write_bytes("project://app.py", b"M1")
                gi_path.write_bytes(b"*.tmp\n")
                run_reconcile(ctx, db, drive, cfg, SyncInput())
                main_sha = hashlib.sha256(b"M1").hexdigest()

                # Switch to feat/x, establish feat/x baseline at M1, modify app.py -> O1 (creates overlay), then delete -> must tombstone main_sha!
                (git_dir / "HEAD").write_text("ref: refs/heads/feat/x\n", encoding="utf-8")
                run_reconcile(ctx, db, drive, cfg, SyncInput())
                vfs.write_bytes("project://app.py", b"O1")
                out_ov, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_ov.pushed_count, 1)
                self.assertEqual(out_ov.evaporated_count, 0)

                vfs.delete("project://app.py")
                out_del, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertGreaterEqual(out_del.quarantined_count, 1)
                state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
                tomb = parse_workspace_state(state_node.content).get_tombstone("feat/x", "app.py")
                self.assertIsNotNone(tomb)
                self.assertEqual(tomb.s, main_sha)

                # Next sync must NOT resurrect app.py from main/
                out_next, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_next.pulled_count, 0)
                self.assertFalse(vfs.exists("project://app.py"))

                # Remote collaborator recreates overlay with exact main content M1 while tombstone still exists -> pull then equal-evaporate cancels tombstone!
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
                # Third sync keeps app.py intact (no deletion from stale tombstone)
                out_stable, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertEqual(out_stable.quarantined_count, 0)
                self.assertTrue(vfs.exists("project://app.py"))

                # Remote deletes .gitignore on main -> local .gitignore must stay protected
                (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
                gi_node = next(n for n in drive.nodes.values() if n.name == ".gitignore" and not n.trashed)
                gi_node.trashed = True
                out_gi, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
                self.assertIn(".gitignore", out_gi.skipped_protected)
                self.assertEqual(vfs.read_bytes("project://.gitignore"), b"*.tmp\n")
        finally:
            if gi_path.exists():
                gi_path.unlink()

    def test_noop_state_short_circuit_dry_run_prefer_and_pull_preserves_pending(self) -> None:
        """Verify no-op full sync skips redundant state upload, --dry-run --prefer reports counts, and --pull preserves pending_pushed_sha."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_noop_perf.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://a.txt", b"V1")
            run_reconcile(ctx, db, drive, cfg, SyncInput())

            # Second steady-state full sync: state file SHA already matches -> 0 state uploads (no-op short-circuit)
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
            revs_before = len(state_node.revisions)
            out_noop, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_noop.pushed_count, 0)
            self.assertEqual(len(state_node.revisions), revs_before)

            # Simulate crash-leftover pending_pushed_sha and verify --pull preserves it on rule==equal
            a_row = load_baselines_snapshot(db)[("main", "a.txt")]
            upsert_baseline(
                db,
                BaselineRow(
                    branch="main", rel_path="a.txt", baseline_sha256=a_row.baseline_sha256,
                    seen_seq=a_row.seen_seq, remote_file_id=a_row.remote_file_id,
                    remote_is_overlay=False, pending_pushed_sha=a_row.baseline_sha256,
                ),
            )
            run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(load_baselines_snapshot(db)[("main", "a.txt")].pending_pushed_sha, a_row.baseline_sha256)

            # Create conflict and verify --dry-run --prefer local reports non-zero preview counts
            vfs.write_bytes("project://a.txt", b"LOCAL_V2")
            a_node = next(n for n in drive.nodes.values() if n.name == "a.txt" and not n.trashed)
            drive.update_file_bytes(a_node.file_id, b"REMOTE_V2")
            out_dry_pref, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(prefer="local", dry_run=True))
            self.assertEqual(out_dry_pref.pushed_count, 1)
            self.assertEqual(out_dry_pref.quarantined_count, 1)

    def test_state_sha_cache_prefer_remote_tombstone_cancel_and_step0_pending_delete(self) -> None:
        """Verify state raw-bytes SHA cache, --prefer remote tombstone cancellation, and Step 0 stale pending_delete cleanup."""
        from gdrive_workspace.config import PENDING_DELETED_SENTINEL
        from gdrive_workspace.remote_state import load_canonical_remote_state_with_dups

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        with open_state_db(vfs, "storage.local://@/state_w3_a.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            vfs.write_bytes("project://app.py", b"M1")
            run_reconcile(ctx, db, drive, cfg, SyncInput())

            # 1. State raw-bytes cache: allow_cache_write=False never populates cache; allow_cache_write=True hits cache with 0 network calls
            state_node = next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed)
            cache_uri = "storage.local://@/cache/remote_state.cache"
            if vfs.exists(cache_uri):
                vfs.delete(cache_uri)
            drive.network_calls = 0
            load_canonical_remote_state_with_dups(
                ctx, drive, "root_folder_1", prelisted_entries=(state_node.to_entry(),), allow_cache_write=False
            )
            self.assertFalse(vfs.exists(cache_uri))
            self.assertEqual(drive.network_calls, 1)

            drive.network_calls = 0
            load_canonical_remote_state_with_dups(
                ctx, drive, "root_folder_1", prelisted_entries=(state_node.to_entry(),), allow_cache_write=True
            )
            self.assertTrue(vfs.exists(cache_uri))
            self.assertEqual(drive.network_calls, 1)

            drive.network_calls = 0
            load_canonical_remote_state_with_dups(
                ctx, drive, "root_folder_1", prelisted_entries=(state_node.to_entry(),), allow_cache_write=False
            )
            self.assertEqual(drive.network_calls, 0)

            # 2. Switch to feat/tomb, delete app.py (writes tombstone M1), remote updates main/app.py -> M2 (tombstone conflict)
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/tomb\n", encoding="utf-8")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            vfs.delete("project://app.py")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            app_node = next(n for n in drive.nodes.values() if n.name == "app.py" and not n.trashed)
            drive.update_file_bytes(app_node.file_id, b"M2")

            # --prefer remote on bidirectional sync pulls M2 AND cancels tombstone so next sync has 0 conflicts!
            out_pref, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(prefer="remote"))
            self.assertEqual(out_pref.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://app.py"), b"M2")
            st_after = parse_workspace_state(
                next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed).content
            )
            self.assertIsNone(st_after.get_tombstone("feat/tomb", "app.py").s)
            out_next, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(out_next.conflicts, ())

            # 3. Step 0 stale is_pending_delete on main: remote has newer q > seen_seq & non-None r_sha -> delete stale row completely
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            run_reconcile(ctx, db, drive, cfg, SyncInput())
            drive.update_file_bytes(app_node.file_id, b"M3")
            st_cur = parse_workspace_state(
                next(n for n in drive.nodes.values() if n.name == REMOTE_STATE_FILENAME and not n.trashed).content
            )
            m3_sha = hashlib.sha256(b"M3").hexdigest()
            st_cur.pushed.setdefault("main", {})["app.py"] = SeqEntry(s=m3_sha, q=st_cur.next_seq)
            st_cur.next_seq += 1
            drive.update_file_bytes(state_node.file_id, st_cur.to_json_bytes())
            # Seed crash-leftover pending delete with stale seen_seq=0
            upsert_baseline(
                db,
                BaselineRow(
                    branch="main", rel_path="app.py", baseline_sha256=hashlib.sha256(b"M2").hexdigest(),
                    seen_seq=0, remote_file_id=app_node.file_id,
                    remote_is_overlay=False, pending_pushed_sha=PENDING_DELETED_SENTINEL,
                ),
            )
            vfs.delete("project://app.py")
            out_step0, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            # Stale pending delete cleared instead of overwriting remote M3; remote M3 pulled cleanly!
            self.assertEqual(out_step0.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://app.py"), b"M3")
            self.assertIsNone(load_baselines_snapshot(db)[("main", "app.py")].pending_pushed_sha)

    def test_duplicate_folder_descendant_block_illegal_names_dot_filter_and_status_parity(self) -> None:
        """Verify duplicate folder descendant blocking, illegal Drive names & colons, sync '.', and status --remote parity."""
        from gdrive_workspace.reconciler import compute_status
        from sdk import StatusInput

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)

        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        dup_a = drive.add_folder(main_id, "dupdir")
        dup_b = drive.add_folder(main_id, "dupdir")
        drive.add_file(dup_a, "inside.txt", b"FROM_A")
        drive.add_file(dup_b, "inside.txt", b"FROM_B")
        # Illegal Drive entry names & colon filename must not crash scan
        drive.add_file(main_id, "bad/slash.txt", b"BAD1")
        drive.add_file(main_id, "..", b"BAD2")
        drive.add_file(main_id, "colon:name.txt", b"COLON")
        drive.add_file(main_id, "good.txt", b"GOOD")

        with open_state_db(vfs, "storage.local://@/state_w3_b.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            # Read-only pull blocks dupdir/inside.txt descendant and skips illegal names without crashing
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertTrue(vfs.exists("project://good.txt"))
            self.assertFalse(vfs.exists("project://dupdir/inside.txt"))
            self.assertIn("bad/slash.txt", out_pull.skipped_security_excluded)
            self.assertIn("..", out_pull.skipped_security_excluded)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "dupdir" for c in out_pull.conflicts))

            # status --remote blocks dupdir/inside.txt identically (0 pending_pull for blocked descendant!)
            st = compute_status(ctx, db, cfg, StatusInput(remote=True), drive=drive, case_sensitive_fs=False)
            self.assertEqual(st.pending_pull_count, 0)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "dupdir" for c in st.conflicts))

            # sync '.' normalizes to full sync (matches good.txt and local new.txt)
            drive.nodes[dup_b].trashed = True
            vfs.write_bytes("project://new.txt", b"NEW")
            out_dot, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=(".",)))
            self.assertEqual(out_dot.pushed_count, 1)
            self.assertEqual(out_dot.pulled_count, 1)
            self.assertTrue(vfs.exists("project://dupdir/inside.txt"))

    def test_sibling_file_folder_collision_dry_run_tombstone_offline_status_and_folder_cache(self) -> None:
        """Verify file+folder sibling collision blocking, dry-run tombstone counts, offline status git short-circuit, folder cache, and dup-only state commit."""
        from types import SimpleNamespace
        from core.surface.sdk import ProcessResult
        from gdrive_workspace.drive_client import DriveClient
        from gdrive_workspace.reconciler import compute_status, load_cached_remote_folders, scan_remote_tree
        from gdrive_workspace.remote_state import commit_state_mutations_with_verify
        from sdk import StatusInput

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        self._clear_project_files(vfs)
        git_dir = self.sandbox.project_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", default_branch="main")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        # Same-name Drive folder 'data/' AND file 'data'
        data_dir = drive.add_folder(main_id, "data")
        drive.add_file(data_dir, "inside.txt", b"INSIDE")
        drive.add_file(main_id, "data", b"COLLIDING_FILE")
        drive.add_file(main_id, "ok.txt", b"OK")

        ctx = FakeSyncTaskContext(vfs, cfg)
        with open_state_db(vfs, "storage.local://@/state_w4.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="", new_repo_folder_id=repo_id, new_base_folder_id=main_id)

            # 1. Full pull + path-scoped pull both flag REMOTE_DUPLICATE for 'data' and block 'data/inside.txt' without crashing
            out_pull, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(direction="pull"))
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertTrue(vfs.exists("project://ok.txt"))
            self.assertFalse(vfs.exists("project://data"))
            self.assertFalse(vfs.exists("project://data/inside.txt"))
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "data" for c in out_pull.conflicts))

            out_scoped, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("data/inside.txt",), direction="pull"))
            self.assertEqual(out_scoped.pulled_count, 0)
            self.assertTrue(any(c.kind == "REMOTE_DUPLICATE" and c.rel_path == "data" for c in out_scoped.conflicts))

            # 2. Dry-run tombstone-only delete on feature branch reports 0 quarantined/deleted (no remote file moved)
            (git_dir / "HEAD").write_text("ref: refs/heads/feat/dry\n", encoding="utf-8")
            # Trash colliding file 'data' so workspace is clean
            coll_file = next(n for n in drive.nodes.values() if n.name == "data" and n.mime_type != "application/vnd.google-apps.folder")
            coll_file.trashed = True
            run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("ok.txt",)))
            vfs.delete("project://ok.txt")
            out_dry_del, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(paths=("ok.txt",), dry_run=True))
            self.assertEqual(out_dry_del.quarantined_count, 0)
            self.assertEqual(out_dry_del.deleted_count, 0)

            # 3. Offline compute_status skips git check-ignore when dirty_base == dirty_active
            git_calls: list[tuple[str, ...]] = []

            def _counting_git(argv: tuple[str, ...], _cwd: object, _inp: object) -> ProcessResult:
                git_calls.append(tuple(argv))
                return ProcessResult(0, "", "", 1, False, False, b"", b"")

            ctx_git = FakeSyncTaskContext(vfs, cfg, run_process_fn=_counting_git)
            vfs.write_bytes("project://brand_new.txt", b"BRAND_NEW")
            vfs.write_bytes("project://ok.txt", b"OK")
            # Make both main and feat/dry have identical baseline for ok.txt -> dirty_base==False==dirty_active; brand_new.txt -> dirty_base==True==dirty_active
            st_off = compute_status(ctx_git, db, cfg, StatusInput(remote=False))
            self.assertEqual(st_off.pending_push_count, 1)
            self.assertEqual(len(git_calls), 0)

            # 4. Dup-only state commit (mutations=[], prune_live_slugs=None) merges and quarantines duplicate state files
            st_a = RemoteWorkspaceState.empty()
            st_a.pushed.setdefault("main", {})["a.txt"] = SeqEntry(s="sha_a", q=1)
            st_b = RemoteWorkspaceState.empty()
            st_b.pushed.setdefault("main", {})["b.txt"] = SeqEntry(s="sha_b", q=2)
            for n in list(drive.nodes.values()):
                if n.name == REMOTE_STATE_FILENAME:
                    n.trashed = True
            s1 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st_a.to_json_bytes(), created_time="2026-12-27T00:01:00Z")
            s2 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st_b.to_json_bytes(), created_time="2026-12-27T00:02:00Z")
            merged_st, _ = commit_state_mutations_with_verify(
                ctx, drive, root_folder_id="root_folder_1", mutations=[], active_branch="main", default_branch="main", prune_live_slugs=None, settle_sec=0.0
            )
            self.assertIsNotNone(merged_st.get_pushed("main", "b.txt"))
            self.assertNotIn("root_folder_1", drive.nodes[s2].parents)
            self.assertIn("root_folder_1", drive.nodes[s1].parents)

            # 5. Folder topology cache: allow_cache_write=True populates, DriveClient flat batch prefetches all in 1 HTTP call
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
            cached_map = load_cached_remote_folders(
                ctx, root_folder_id="root_folder_1", repo_folder_id=repo_id, base_folder_id=main_id
            )
            self.assertEqual(cached_map, {"data": data_dir})
            batch_queries.clear()
            snap_flat = scan_remote_tree(
                ctx, dc, cfg, root_folder_id="root_folder_1", active_branch="main",
                allow_dedupe_write=False, batch_stamp="t2",
                cached_repo_folder_id=repo_id, cached_base_folder_id=main_id, allow_cache_write=False,
            )
            self.assertEqual(len(batch_queries), 1)
            self.assertIn("data/inside.txt", snap_flat.main_files)
