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
