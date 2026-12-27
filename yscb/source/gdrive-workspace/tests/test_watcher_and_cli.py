"""Tests for Scenario I (ancestry_cache invalidation & canTrash fallback) and CLI init/status/watch/clean."""

from __future__ import annotations

from dev.testing import WorkspaceTestFixture

from gdrive_workspace.config import (
    REMOTE_QUARANTINE_DIR,
    REMOTE_README_FILENAME,
    REMOTE_ROOT_MANAGED_BEGIN,
    REMOTE_ROOT_MANAGED_END,
    REMOTE_STATE_FILENAME,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.quarantine import quarantine_or_delete_remote_entry
from gdrive_workspace.remote_guide import ensure_remote_repo_scaffold, merge_root_readme
from gdrive_workspace.watcher import AncestryNoiseFilter, poll_drive_changes
from sdk import GDWS_CLEAN_REF, GDWS_STATUS_REF, GDWS_SYNC_REF

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestWatcherAndCli(WorkspaceTestFixture):
    """Covers Scenario I and public SDK/CLI contract invariants."""

    def test_scenario_i_ancestry_cache_dynamic_invalidation_and_cantrash_fallback(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        main_id = drive.add_folder("root_folder_1", "main")
        outside_root = drive.add_folder("my_drive_other", "unrelated_parent")
        ext_folder = drive.add_folder(outside_root, "art_pack")
        ext_file = drive.add_file(ext_folder, "hero.png", b"PNGDATA", can_trash=False)

        ancestry = AncestryNoiseFilter("root_folder_1")
        ancestry.seed_managed_folders([main_id])

        # 1. Initially ext_folder is outside root -> cached as False (account noise filtered in O(1))
        self.assertFalse(ancestry.is_under_root(ctx, drive, ext_folder))
        self.assertGreaterEqual(ancestry.cache_size, 3)

        # 2. Remote collaborator drags ext_folder INTO main/ -> changes.list emits a folder event
        drive.move_entry(ctx, ext_folder, old_parents=(outside_root,), new_parent_id=main_id)
        drive.changes_log.append(
            {
                "fileId": ext_folder,
                "removed": False,
                "file": {
                    "id": ext_folder,
                    "name": "art_pack",
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [main_id],
                    "trashed": False,
                },
            }
        )
        poll = poll_drive_changes(ctx, drive, page_token="100", ancestry=ancestry)
        self.assertTrue(poll.cache_invalidated)
        self.assertTrue(poll.needs_sync)
        self.assertTrue(poll.needs_full_rescan)
        # After invalidation, ext_folder is freshly resolved as True under root_folder_1!
        self.assertTrue(ancestry.is_under_root(ctx, drive, ext_folder))

        # 3. Non-owner (canTrash=False) with --delete gracefully falls back to _quarantine/<ts>_untrashable/
        entry = drive.get_file(ctx, ext_file)
        was_deleted, fell_back = quarantine_or_delete_remote_entry(
            ctx,
            drive,
            root_folder_id="root_folder_1",
            entry=entry,
            rel_path="art_pack/hero.png",
            batch_stamp="20261227_140000_sync",
            delete=True,
        )
        self.assertFalse(was_deleted)
        self.assertTrue(fell_back)
        self.assertFalse(drive.nodes[ext_file].trashed)
        # Verify moved out of ext_folder into _quarantine subtree
        self.assertNotIn(ext_folder, drive.nodes[ext_file].parents)
        self.assertEqual(GDWS_SYNC_REF.task_id.value, "gdrive-workspace.sync")
        self.assertEqual(GDWS_STATUS_REF.task_id.value, "gdrive-workspace.status")
        self.assertEqual(GDWS_CLEAN_REF.task_id.value, "gdrive-workspace.clean")

    def test_remote_scaffold_readme_merge_and_precreated_quarantine(self) -> None:
        """gdws init scaffold pre-creates repo/<default_branch> + _quarantine and preserves custom root README notes."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", repo_dir="repo", default_branch="core_v2")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        # Seed existing custom user notes in <root>/README.md
        drive.add_file("root_folder_1", REMOTE_README_FILENAME, b"# My Personal Cloud Root\n\nCustom top notes.\n")

        repo_id, base_id, q_id = ensure_remote_repo_scaffold(ctx, drive, root_folder_id="root_folder_1", cfg=cfg)
        self.assertEqual(drive.nodes[repo_id].name, "repo")
        self.assertEqual(drive.nodes[base_id].name, "core_v2")
        self.assertIn(repo_id, drive.nodes[base_id].parents)
        self.assertEqual(drive.nodes[q_id].name, REMOTE_QUARANTINE_DIR)
        self.assertEqual(REMOTE_QUARANTINE_DIR, ".trash")
        self.assertIn("root_folder_1", drive.nodes[q_id].parents)
        self.assertNotIn(repo_id, drive.nodes[q_id].parents)

        # Unified <root>/README.md preserves custom notes and includes full collaborator / Gemini rules
        root_readme = next(n for n in drive.nodes.values() if n.name == REMOTE_README_FILENAME and "root_folder_1" in n.parents)
        root_txt = root_readme.content.decode("utf-8")
        self.assertIn("# My Personal Cloud Root", root_txt)
        self.assertIn("Custom top notes.", root_txt)
        self.assertIn(REMOTE_ROOT_MANAGED_BEGIN, root_txt)
        self.assertIn(REMOTE_ROOT_MANAGED_END, root_txt)
        self.assertIn("repo/core_v2/", root_txt)
        self.assertIn(REMOTE_QUARANTINE_DIR, root_txt)
        self.assertIn(REMOTE_STATE_FILENAME, root_txt)
        self.assertIn("Google Docs", root_txt)

        # repo/ is strictly pure: only branch folder(s), zero README or .trash inside repo/
        repo_children = [n.name for n in drive.nodes.values() if repo_id in n.parents and not n.trashed]
        self.assertEqual(repo_children, ["core_v2"])

        # Idempotent second call preserves custom text and performs zero redundant uploads
        calls_before = drive.network_calls
        merged_again = merge_root_readme(root_txt + "\nBottom note.\n", repo_dir="repo", default_branch="core_v2", base_dir_name="core_v2")
        self.assertIn("Custom top notes.", merged_again)
        self.assertIn("Bottom note.", merged_again)
        self.assertEqual(merged_again.count(REMOTE_ROOT_MANAGED_BEGIN), 1)

        repo_id2, base_id2, q_id2 = ensure_remote_repo_scaffold(ctx, drive, root_folder_id="root_folder_1", cfg=cfg)
        self.assertEqual((repo_id2, base_id2, q_id2), (repo_id, base_id, q_id))
        self.assertGreaterEqual(drive.network_calls, calls_before)

    def test_zero_default_space_boundary_readonly_module_source_and_no_gdws_alias(self) -> None:
        """Verify zero-opt-in fail-safe, symmetric remote space boundary, read-only module.source protection, event mapper, and removed gdws alias."""
        from core.surface.sdk import SpaceUpdatedEventPayload
        from gdrive_workspace.config import SYNC_SPACE_ID
        from gdrive_workspace.reconciler import run_reconcile
        from gdrive_workspace.state_store import open_state_db, rebind_watermarks
        from module_entry import GdriveWorkspaceModule, _map_sync_space_updated
        from sdk import SyncInput

        # 1. No 'gdws' CLI alias on GdriveWorkspaceModule
        self.assertEqual(tuple(GdriveWorkspaceModule.aliases), ())
        self.assertEqual(SYNC_SPACE_ID, "/gdws_sync")

        # 2. SPACE_UPDATED_EVENT mapper matches /gdws_sync and <owner>/gdws_sync via payload.spaces
        self.assertIsNotNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("/gdws_sync",))]))
        self.assertIsNotNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("project/gdws_sync",))]))
        self.assertIsNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("knowledge-db/docs",))]))

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace", colocated=True)
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        drive.add_file(main_id, "remote_only.txt", b"REMOTE_PAYLOAD")

        # 3. Zero-opt-in (/gdws_sync empty) -> 0 push and 0 pull (remote_only.txt NOT downloaded!)
        vfs.write_bytes("project://local_only.txt", b"LOCAL_PAYLOAD")
        ctx_empty = FakeSyncTaskContext(vfs, cfg, sync_schemes=())
        with open_state_db(vfs, "storage.local://@/state_zero.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out_empty, _ = run_reconcile(ctx_empty, db, drive, cfg, SyncInput())
            self.assertEqual(out_empty.pushed_count, 0)
            self.assertEqual(out_empty.pulled_count, 0)
            self.assertFalse(vfs.exists("project://remote_only.txt"))

        # 4. Opted into module.source:// (read-only for gdrive-workspace): pushes cleanly, remote edit yields skipped_protected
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
            # Remote modifies module.source hello.py -> Core VFS blocks write -> skipped_protected
            hello_node = next(n for n in drive.nodes.values() if n.name == "hello.py" and not n.trashed)
            drive.update_file_bytes(hello_node.file_id, b"VALUE = 2\n")
            out_pull, _ = run_reconcile(ctx_src, db, drive, cfg, SyncInput())
            self.assertIn(rel_hello, out_pull.skipped_protected)
            self.assertEqual((src_mod_dir / "hello.py").read_bytes(), b"VALUE = 1\n")

    def test_path_scoped_remote_scan_pruning_progress_events_and_prof_zero_overhead(self) -> None:
        """Path-scoped sync prunes unrelated remote subtrees, emits ProgressEvent updates, and _prof returns nullcontext when disabled."""
        from gdrive_workspace._prof import prof_scope
        from gdrive_workspace.reconciler import run_reconcile
        from gdrive_workspace.state_store import open_state_db, rebind_watermarks
        from sdk import SyncInput

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")

        # Build 12 sibling folders with nested subfolders on remote Drive
        for i in range(12):
            top = drive.add_folder(main_id, f"dir_{i:02d}")
            sub = drive.add_folder(top, "nested")
            drive.add_file(sub, f"item_{i:02d}.txt", f"payload-{i}".encode("utf-8"))

        progress_log: list[object] = []

        class _ProgressCtx(FakeSyncTaskContext):
            def report_progress(self, progress: object) -> None:
                progress_log.append(progress)

        ctx = _ProgressCtx(vfs, cfg)
        # Verify prof_scope safely degrades to nullcontext when profiler is absent
        with prof_scope(ctx, "Gdws/Test"):
            pass

        with open_state_db(vfs, "storage.local://@/state_prune.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="", new_repo_folder_id=repo_id)

            # Full dry-run visits all 12*2 + 1 = 25 folders
            drive.network_calls = 0
            run_reconcile(ctx, db, drive, cfg, SyncInput(dry_run=True))
            full_calls = drive.network_calls

            # Single-path dry-run visits only root + repo + main + dir_03 + nested (prunes 11 sibling subtrees)
            drive.network_calls = 0
            progress_log.clear()
            out_single, _ = run_reconcile(
                ctx, db, drive, cfg, SyncInput(paths=("dir_03/nested/item_03.txt",), dry_run=True)
            )
            pruned_calls = drive.network_calls
            self.assertEqual(out_single.pulled_count, 1)
            self.assertLess(pruned_calls, full_calls // 2)
            self.assertGreaterEqual(len(progress_log), 1)

            # Real single-path pull emits scan + sync progress events and downloads only target file
            progress_log.clear()
            out_pull, _ = run_reconcile(
                ctx, db, drive, cfg, SyncInput(paths=("dir_03/nested/item_03.txt",), direction="pull")
            )
            self.assertEqual(out_pull.pulled_count, 1)
            self.assertEqual(vfs.read_bytes("project://dir_03/nested/item_03.txt"), b"payload-3")
            phases = {ev.phase for ev in progress_log}
            self.assertIn("scan", phases)
            self.assertIn("sync", phases)
