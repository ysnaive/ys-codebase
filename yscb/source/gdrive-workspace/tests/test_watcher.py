"""Tests for watcher.py: AncestryNoiseFilter invalidation, tracked moves, HTTP 410 vs TRANSPORT_LOST, and canTrash fallback."""

from __future__ import annotations

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace.config import (
    REMOTE_QUARANTINE_DIR,
    REMOTE_STATE_FILENAME,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.quarantine import quarantine_or_delete_remote_entry
from gdrive_workspace.watcher import AncestryNoiseFilter, poll_drive_changes
from sdk import GDWS_CLEAN_REF, GDWS_STATUS_REF, GDWS_SYNC_REF

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestWatcher(WorkspaceTestFixture):
    """Covers incremental changes.list polling, ancestry noise filtering, and error classification."""

    def test_ancestry_cache_dynamic_invalidation_and_cantrash_fallback(self) -> None:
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

        self.assertFalse(ancestry.is_under_root(ctx, drive, ext_folder))
        self.assertGreaterEqual(ancestry.cache_size, 3)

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
        self.assertTrue(ancestry.is_under_root(ctx, drive, ext_folder))

        entry = drive.get_file(ctx, ext_file)
        was_deleted, fell_back = quarantine_or_delete_remote_entry(
            ctx, drive, root_folder_id="root_folder_1", entry=entry,
            rel_path="art_pack/hero.png", batch_stamp="20261227_140000_sync", delete=True,
        )
        self.assertFalse(was_deleted)
        self.assertTrue(fell_back)
        self.assertFalse(drive.nodes[ext_file].trashed)
        self.assertNotIn(ext_folder, drive.nodes[ext_file].parents)
        self.assertEqual(GDWS_SYNC_REF.task_id.value, "gdrive-workspace.sync")
        self.assertEqual(GDWS_STATUS_REF.task_id.value, "gdrive-workspace.status")
        self.assertEqual(GDWS_CLEAN_REF.task_id.value, "gdrive-workspace.clean")

    def test_tracked_moves_root_state_and_managed_folder_move_survives_invalidation(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        sub_id = drive.add_folder(main_id, "docs")
        trash_id = drive.add_folder("root_folder_1", REMOTE_QUARANTINE_DIR)
        ancestry = AncestryNoiseFilter(repo_id)
        ancestry.seed_managed_folders([repo_id, main_id, sub_id])

        # Tracked file moved into .trash/ triggers rescan
        drive.changes_log.append(
            {
                "fileId": "fil_tracked_1",
                "removed": False,
                "file": {"id": "fil_tracked_1", "name": "a.md", "mimeType": "text/markdown", "parents": [trash_id], "trashed": False},
            }
        )
        poll_move = poll_drive_changes(
            ctx, drive, page_token="100", ancestry=ancestry, root_folder_id="root_folder_1",
            tracked_file_ids=frozenset({"fil_tracked_1"}),
        )
        self.assertTrue(poll_move.needs_sync)
        self.assertTrue(poll_move.needs_full_rescan)

        # Root .yscb_workspace_state.json update triggers sync
        drive.changes_log.append(
            {
                "fileId": "fil_state_1",
                "removed": False,
                "file": {"id": "fil_state_1", "name": REMOTE_STATE_FILENAME, "mimeType": "application/json", "parents": ["root_folder_1"], "trashed": False},
            }
        )
        self.assertTrue(poll_drive_changes(ctx, drive, page_token="101", ancestry=ancestry, root_folder_id="root_folder_1").needs_sync)

        # Managed folder moved into .trash/ triggers rescan even after cache invalidation
        drive.move_entry(ctx, sub_id, old_parents=(main_id,), new_parent_id=trash_id)
        drive.changes_log.append(
            {
                "fileId": sub_id,
                "removed": False,
                "file": {"id": sub_id, "name": "docs", "mimeType": "application/vnd.google-apps.folder", "parents": [trash_id], "trashed": False},
            }
        )
        poll_fld = poll_drive_changes(ctx, drive, page_token="102", ancestry=ancestry, root_folder_id="root_folder_1")
        self.assertTrue(poll_fld.cache_invalidated)
        self.assertTrue(poll_fld.needs_sync)
        self.assertTrue(poll_fld.needs_full_rescan)
        self.assertIn(sub_id, poll_fld.matched_file_ids)

        # Transient ACCESS_DENIED during parent walk re-raises without poisoning _cache
        class _TransientFailDrive:
            def __init__(self) -> None:
                self.fail = True

            def get_file(self, _ctx: object, file_id: str, *, fields: str = "") -> object:
                _ = fields
                if self.fail:
                    raise YscbError(ErrorCode.ACCESS_DENIED, "token expired")
                return drive.get_file(_ctx, file_id)

        flaky = _TransientFailDrive()
        with self.assertRaises(YscbError) as err_ctx:
            ancestry.is_under_root(ctx, flaky, main_id)
        self.assertEqual(err_ctx.exception.detail.code, ErrorCode.ACCESS_DENIED)
        flaky.fail = False
        self.assertTrue(ancestry.is_under_root(ctx, flaky, main_id))


    def test_poll_drive_changes_distinguishes_transport_lost_vs_true_http_410(self) -> None:
        """Transient TRANSPORT_LOST or loose '410' substring must re-raise without wiping AncestryNoiseFilter; true HTTP 410 resets."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="root_folder_1"))

        ancestry = AncestryNoiseFilter("root_folder_1")
        ancestry.seed_managed_folders(["fld_a", "fld_b"])
        initial_cache_size = ancestry.cache_size
        self.assertGreaterEqual(initial_cache_size, 3)

        class _ErrChangesDrive:
            def __init__(self, exc: YscbError) -> None:
                self._exc = exc

            def list_changes(self, _ctx: object, _page_token: str) -> tuple[list[dict[str, object]], str]:
                raise self._exc

        # 1. Transient TRANSPORT_LOST (offline/DNS/429/503, even with '410' in req id) must re-raise & keep cache intact
        for transient_exc in (
            YscbError(ErrorCode.TRANSPORT_LOST, "Google API HTTP 503 for /changes: unavailable"),
            YscbError(ErrorCode.TRANSPORT_LOST, "Google API HTTP 429 for /changes: rate limit req_41099"),
            YscbError(ErrorCode.TRANSPORT_LOST, "Network error: HTTP 410 proxy transient"),
            YscbError(ErrorCode.BUSINESS_FAILURE, "Google API HTTP 404 for /changes: item id_4102 not found"),
        ):
            with self.assertRaises(YscbError) as err_ctx:
                poll_drive_changes(ctx, _ErrChangesDrive(transient_exc), page_token="100", ancestry=ancestry)
            self.assertEqual(err_ctx.exception.detail.code, transient_exc.detail.code)
            self.assertEqual(ancestry.cache_size, initial_cache_size)

        # 2. True HTTP 410 or expired pageToken (BUSINESS_FAILURE) invalidates cache and requests full rescan
        for expired_exc in (
            YscbError(ErrorCode.BUSINESS_FAILURE, "Google API HTTP 410 for https://www.googleapis.com/drive/v3/changes: Gone"),
            YscbError(ErrorCode.BUSINESS_FAILURE, "Google API HTTP 400 for /changes: Invalid Value for pageToken"),
        ):
            ancestry.seed_managed_folders(["fld_a", "fld_b"])
            res = poll_drive_changes(ctx, _ErrChangesDrive(expired_exc), page_token="100", ancestry=ancestry)
            self.assertTrue(res.needs_sync)
            self.assertTrue(res.needs_full_rescan)
            self.assertTrue(res.cache_invalidated)
            self.assertEqual(res.new_page_token, "")
            self.assertEqual(ancestry.cache_size, 1)
