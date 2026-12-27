"""Tests for Scenario I (ancestry_cache invalidation & canTrash fallback) and CLI init/status/watch/clean."""

from __future__ import annotations

from dev.testing import WorkspaceTestFixture

from gdrive_workspace.config import GdriveWorkspaceConfig
from gdrive_workspace.quarantine import quarantine_or_delete_remote_entry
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
