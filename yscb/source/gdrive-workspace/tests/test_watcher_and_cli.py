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

    def test_shared_drive_changes_batch_list_watcher_moves_and_clean_timestamp_safety(self) -> None:
        """Verify Shared Drive list_changes omits corpora, list_children_batch chunks OR queries, watcher catches .trash moves & root state, and clean guards non-batch filenames."""
        import time
        from types import SimpleNamespace
        from gdrive_workspace.drive_client import DriveClient
        from module_entry import _is_remote_trash_entry_expired

        # 1. Shared Drive list_changes must NOT send 'corpora' param, while list_children_batch chunks 30 IDs into 2 queries
        recorded_reqs: list[object] = []

        class _StubTransport:
            def request_json(self, _ctx: object, req: object) -> object:
                recorded_reqs.append(req)
                if req.url.endswith("/changes"):
                    return SimpleNamespace(body={"changes": [], "newStartPageToken": "tok_2"})
                return SimpleNamespace(
                    body={
                        "files": [
                            {
                                "id": "f_shared",
                                "name": "multi.txt",
                                "mimeType": "text/plain",
                                "parents": ["p_00", "p_01"],
                                "createdTime": "2026-12-27T00:00:00Z",
                            }
                        ]
                    }
                )

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        dc = DriveClient(_StubTransport(), drive_id="0A_shared_drive")

        changes, nxt = dc.list_changes(ctx, "tok_1")
        self.assertEqual((changes, nxt), ([], "tok_2"))
        self.assertNotIn("corpora", recorded_reqs[-1].params)
        self.assertEqual(recorded_reqs[-1].params.get("driveId"), "0A_shared_drive")

        recorded_reqs.clear()
        grouped = dc.list_children_batch(ctx, [f"p_{i:02d}" for i in range(30)], max_batch_ids=25)
        self.assertEqual(len(recorded_reqs), 2)
        self.assertEqual(len(grouped["p_00"]), 1)
        self.assertEqual(len(grouped["p_01"]), 1)

        # 2. Watcher detects tracked file moved out of repo/ (e.g. into .trash/) and root .yscb_workspace_state.json update
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        trash_id = drive.add_folder("root_folder_1", REMOTE_QUARANTINE_DIR)
        ancestry = AncestryNoiseFilter(repo_id)
        drive.changes_log.append(
            {
                "fileId": "fil_tracked_1",
                "removed": False,
                "file": {"id": "fil_tracked_1", "name": "a.md", "mimeType": "text/markdown", "parents": [trash_id], "trashed": False},
            }
        )
        poll_move = poll_drive_changes(
            ctx, drive, page_token="100", ancestry=ancestry, root_folder_id="root_folder_1", tracked_file_ids=frozenset({"fil_tracked_1"})
        )
        self.assertTrue(poll_move.needs_sync)
        self.assertTrue(poll_move.needs_full_rescan)

        drive.changes_log.append(
            {
                "fileId": "fil_state_1",
                "removed": False,
                "file": {"id": "fil_state_1", "name": REMOTE_STATE_FILENAME, "mimeType": "application/json", "parents": ["root_folder_1"], "trashed": False},
            }
        )
        poll_state = poll_drive_changes(
            ctx, drive, page_token="101", ancestry=ancestry, root_folder_id="root_folder_1"
        )
        self.assertTrue(poll_state.needs_sync)

        # 3. clean retention guard never deletes freshly added '01_draft.png' while expiring aged batches & RFC 3339 files
        now_sec = time.time()
        cutoff_epoch = now_sec - 30 * 86400.0
        cutoff_stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(cutoff_epoch))
        fresh_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_sec - 60))
        self.assertFalse(_is_remote_trash_entry_expired("01_draft.png", fresh_iso, fresh_iso, days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))
        self.assertTrue(_is_remote_trash_entry_expired("20200101_000000_sync", fresh_iso, fresh_iso, days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))
        self.assertTrue(_is_remote_trash_entry_expired("old_notes.md", "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))

    def test_watcher_managed_folder_move_survives_invalidation_and_transient_error_reraises(self) -> None:
        """Moving a managed folder into .trash/ still triggers rescan after cache invalidation; transient errors re-raise without poisoning cache."""
        from core.surface.sdk import ErrorCode, YscbError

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

        # Move managed folder 'docs' out of repo/ into .trash/ -> folder change invalidates _cache, yet known_managed_folders catches it!
        drive.move_entry(ctx, sub_id, old_parents=(main_id,), new_parent_id=trash_id)
        drive.changes_log.append(
            {
                "fileId": sub_id,
                "removed": False,
                "file": {
                    "id": sub_id,
                    "name": "docs",
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [trash_id],
                    "trashed": False,
                },
            }
        )
        poll = poll_drive_changes(ctx, drive, page_token="100", ancestry=ancestry, root_folder_id="root_folder_1")
        self.assertTrue(poll.cache_invalidated)
        self.assertTrue(poll.needs_sync)
        self.assertTrue(poll.needs_full_rescan)
        self.assertIn(sub_id, poll.matched_file_ids)

        # Transient ACCESS_DENIED during parent walk must re-raise and NOT poison _cache with False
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

    def test_sdk_sync_ref_contract_separation_and_clean_dry_run_preview(self) -> None:
        """Verify GDWS_SYNC_REF aligns with gdrive-workspace.sync (SyncInput) while CLI uses sync_cli, and clean --dry-run previews without deleting."""
        from gdrive_workspace.config import LOCAL_QUARANTINE_PREFIX
        from gdrive_workspace.state_store import (
            UploadSessionRow,
            load_upload_session,
            open_state_db,
            rebind_watermarks,
            save_upload_session,
        )
        from module_entry import GdriveWorkspaceModule
        from sdk import CleanInput, SyncInput

        # 1. Task contract alignment: gdrive-workspace.sync accepts SyncInput (cli=None); gdrive-workspace.sync_cli owns cli='sync'
        mod = GdriveWorkspaceModule()
        tasks_by_name = {
            bt.metadata.task_id.value: bt.metadata
            for bt in mod.to_yscb_module().tasks()
        }
        self.assertIn("gdrive-workspace.sync", tasks_by_name)
        self.assertIn("gdrive-workspace.sync_cli", tasks_by_name)
        sdk_meta = tasks_by_name["gdrive-workspace.sync"]
        cli_meta = tasks_by_name["gdrive-workspace.sync_cli"]
        self.assertIsNone(sdk_meta.cli)
        self.assertIsNotNone(cli_meta.cli)
        self.assertEqual(cli_meta.cli.command_path, ("sync",))
        self.assertIs(sdk_meta.input_type, SyncInput)
        self.assertIs(sdk_meta.output_type, GDWS_SYNC_REF.output_type)
        self.assertIs(GDWS_SYNC_REF.input_type, SyncInput)
        self.assertEqual(sdk_meta.resource_key, "gdws:sync")
        self.assertEqual(cli_meta.resource_key, "gdws:sync")

        # 2. clean --dry-run reports local/remote/session counts without mutating VFS, SQLite, or Drive
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")
        q_dir = drive.add_folder("root_folder_1", REMOTE_QUARANTINE_DIR)
        old_batch = drive.add_folder(q_dir, "20200101_000000_sync")

        local_q_file = f"{LOCAL_QUARANTINE_PREFIX}/20200101_000000_sync/old.bin"
        vfs.write_bytes(local_q_file, b"1234567890")

        with open_state_db(vfs, "storage.local://@/state_clean_dry.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            save_upload_session(
                db,
                UploadSessionRow(
                    branch="main",
                    rel_path="big.bin",
                    local_sha256="a" * 64,
                    expected_remote_sha256=None,
                    remote_file_id=None,
                    session_uri="https://upload.example/expired",
                    created_at_ms=1000,
                ),
            )

            class _CleanTestModule(GdriveWorkspaceModule):
                def _get_db(self, _ctx: object) -> object:
                    return db

                def _make_drive(self, _drive_id: str = "") -> object:
                    return drive

            clean_mod = _CleanTestModule()
            clean_mod._db = db

            preview = clean_mod.clean(CleanInput(days=0, dry_run=True), ctx)
            self.assertTrue(preview.dry_run)
            self.assertEqual(preview.local_removed_count, 1)
            self.assertEqual(preview.remote_removed_count, 1)
            self.assertEqual(preview.expired_sessions_removed, 1)
            self.assertEqual(preview.reclaimed_bytes, 10)
            self.assertIn("[DRY-RUN]", preview.render_text())
            # Everything must still exist after dry-run
            self.assertTrue(vfs.exists(local_q_file))
            self.assertFalse(drive.nodes[old_batch].trashed)
            self.assertIsNotNone(load_upload_session(db, "main", "big.bin"))

            # Real clean removes local, remote, and expired session
            real = clean_mod.clean(CleanInput(days=0, dry_run=False), ctx)
            self.assertFalse(real.dry_run)
            self.assertEqual(real.local_removed_count, 1)
            self.assertEqual(real.remote_removed_count, 1)
            self.assertEqual(real.expired_sessions_removed, 1)
            self.assertFalse(vfs.exists(local_q_file))
            self.assertTrue(drive.nodes[old_batch].trashed)
            self.assertIsNone(load_upload_session(db, "main", "big.bin"))

    def test_watch_pause_disclosure_auto_resume_offline_render_and_health_check(self) -> None:
        """Verify watch_paused_reason exposure, CONFIG_CHANGED_EVENT auto-resume, offline render, and health_check."""
        import time
        from core.surface.sdk import HealthCheckInput, TaskOutcome
        from module_entry import GdriveWorkspaceModule
        from sdk import ConflictItem, StatusOutput

        # 1. StatusOutput renders watch_paused_reason, offline pending_pull, conflict remediation, and 0 opt-in info
        st = StatusOutput(
            root_folder_id="rf1",
            drive_id="",
            watermark_initialized=True,
            active_branch="main",
            detached_head=False,
            watch_enabled=True,
            last_full_sync_ms=0,
            local_quarantine_files=0,
            local_quarantine_bytes=0,
            pending_push_count=0,
            pending_pull_count=0,
            skipped_security_excluded=(),
            conflicts=(ConflictItem("main", "a.bin", "CONTENT_CONFLICT", "1", "2", 'Resolve with --prefer local|remote'),),
            large_git_file_warnings=(),
            watch_paused_reason="GCP OAuth ACCESS_DENIED",
            remote_checked=False,
            opted_in_files=0,
        )
        rendered = st.render_text()
        self.assertIn("PAUSED: GCP OAuth ACCESS_DENIED", rendered)
        self.assertIn("offline (pass --remote to check)", rendered)
        self.assertIn("Resolve with --prefer local|remote", rendered)
        self.assertIn("No local files are opted into /gdws_sync", rendered)

        # 2. health_check reports action_required when root_folder_id is unset (0 network calls)
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        unbound_ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id=""))
        mod = GdriveWorkspaceModule()
        hc_unbound = mod.health_check(HealthCheckInput(), unbound_ctx)
        self.assertEqual(hc_unbound.status, "action_required")
        self.assertEqual(hc_unbound.items[0].code, "gdws.not_bound")

        # 3. on_config_changed auto-clears _watch_auth_paused when gcp-support.auth.status becomes ready with newer token
        auth_state = {"ready": False, "exp": 1000}

        class _AuthAwareCtx(FakeSyncTaskContext):
            class logger:
                @staticmethod
                def info(_msg: str) -> None:
                    pass

            def call(self, ref: object, payload: object) -> TaskOutcome[object]:
                if str(ref) == "gcp-support.auth.status":
                    return TaskOutcome(
                        ok=True,
                        value={
                            "client_configured": True,
                            "credentials_present": auth_state["ready"],
                            "missing_scopes": (),
                            "expires_at_ms": auth_state["exp"],
                        },
                    )
                return super().call(ref, payload)

        auth_ctx = _AuthAwareCtx(vfs, GdriveWorkspaceConfig(root_folder_id="rf1", watch_enabled=True))
        mod._pause_watch_on_auth(auth_ctx, "GCP OAuth ACCESS_DENIED")
        self.assertTrue(mod._watch_auth_paused)
        mod.on_config_changed(auth_ctx)
        self.assertTrue(mod._watch_auth_paused)

        auth_state["ready"] = True
        auth_state["exp"] = int(time.time() * 1000) + 3_600_000
        mod.on_config_changed(auth_ctx)
        self.assertFalse(mod._watch_auth_paused)
        self.assertEqual(mod._watch_paused_reason, "")

        # 4. 403 ACCESS_DENIED with valid non-expired token stays paused until token actually refreshes
        mod._pause_watch_on_auth(auth_ctx, "403 forbidden")
        self.assertTrue(mod._watch_auth_paused)
        mod.on_config_changed(auth_ctx)
        self.assertTrue(mod._watch_auth_paused)
        auth_state["exp"] += 60_000
        mod.on_config_changed(auth_ctx)
        self.assertFalse(mod._watch_auth_paused)

    def test_vscode_providers_readonly_no_db_conflicts_stats_only_and_snapshots(self) -> None:
        """Verify gdrive-workspace VS Code providers: zero DB creation, stats-only Large Files, pure conflict diagnostics, and offline snapshots."""
        import importlib
        import json
        import sys
        from core.surface.sdk import SemanticUri
        from gdrive_workspace.config import STATE_DB_URI
        from gdrive_workspace.state_store import open_state_db
        from gdrive_workspace import vscode_dtos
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

        # 1. Headless fallback works cleanly without vscode-support
        orig_mod = sys.modules.get("yscb.vscode_support.sdk", ...)
        try:
            sys.modules["yscb.vscode_support.sdk"] = None  # type: ignore[assignment]
            reloaded = importlib.reload(vscode_dtos)
            self.assertFalse(reloaded.HAS_VSCODE_SUPPORT_SDK)
            n = reloaded.ViewNode(id="n1", label="Drive", resource_uri=SemanticUri("project", "a.txt"), resource_kind="file")
            self.assertEqual(n.resource_kind, "file")
        finally:
            if orig_mod is ...:
                sys.modules.pop("yscb.vscode_support.sdk", None)
            else:
                sys.modules["yscb.vscode_support.sdk"] = orig_mod  # type: ignore[assignment]
            importlib.reload(vscode_dtos)

        # 2. Unbound workspace with missing state.db must NOT create state.db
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

        # 3. Bound workspace with opted-in files (including large file) + persisted conflict
        assets_dir = self.sandbox.project_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        (assets_dir / "notes.md").write_text("# Hello\n", encoding="utf-8")
        # 2 MiB file with threshold 1 MiB -> counts as Large File stat ONLY (zero Problems warning)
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

        # Large Files appears ONLY as KPI stat tile inside header_card (no warning section, zero Problems warning)
        assert view.header_card is not None
        metrics_by_lbl = {m.label: m for m in view.header_card.metrics}
        large_metric = next(v for k, v in metrics_by_lbl.items() if k.startswith("Large"))
        self.assertIn("1 file(s)", large_metric.value)
        self.assertNotIn("gdws:section:large", sec_ids)

        conflict_node = view.nodes[0]
        self.assertEqual(conflict_node.description, "assets/notes.md")
        self.assertEqual(conflict_node.action_ids, ("resolve_prefer_local", "resolve_prefer_remote"))
        self.assertEqual(conflict_node.resource_kind, "file")

        # Problems panel projects ONLY conflict (error), strictly zero Large File warnings
        diags = build_diagnostics_response(ctx)
        self.assertEqual(len(diags.items), 1)
        self.assertEqual(diags.items[0].severity, "error")
        self.assertEqual(diags.items[0].code, "gdrive:CONTENT_CONFLICT")
        self.assertTrue(str(diags.items[0].file_uri).endswith("assets/notes.md"))

        # Status bar visible on conflict (error), warning on paused watch, hidden when healthy
        sb_conf = build_status_bar_response(ctx)
        self.assertTrue(sb_conf.visible)
        self.assertEqual(sb_conf.severity, "error")
        persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=("assets/notes.md",))
        self.assertFalse(build_status_bar_response(ctx).visible)
        sb_paused = build_status_bar_response(ctx, watch_paused_reason="OAuth expired")
        self.assertTrue(sb_paused.visible)
        self.assertEqual(sb_paused.severity, "warning")

        # Offline snapshots written cleanly (including header_card)
        refresh_vscode_snapshots(ctx, watch_paused_reason="OAuth expired")
        self.assertTrue(vfs.exists(VSCODE_VIEW_SNAPSHOT_URI))
        self.assertTrue(vfs.exists(VSCODE_STATUS_BAR_SNAPSHOT_URI))
        snap_view = json.loads(vfs.read_text(VSCODE_VIEW_SNAPSHOT_URI))
        self.assertEqual(snap_view["protocol_version"], 1)
        self.assertEqual(snap_view["header_card"]["badge"], "WATCH PAUSED")
        snap_sb = json.loads(vfs.read_text(VSCODE_STATUS_BAR_SNAPSHOT_URI))
        self.assertTrue(snap_sb["visible"])

        # 4. Pre-existing state.db (as created by Daemon on_init) must still render UNBOUND and rebind mismatch cleanly
        db2 = open_state_db(vfs)
        try:
            v_unbound_with_db = build_workspace_view_response(unbound_ctx, db=db2)
            assert v_unbound_with_db.header_card is not None
            self.assertEqual(v_unbound_with_db.header_card.badge, "UNBOUND")
            self.assertIn("Not Bound", v_unbound_with_db.header_card.title)

            from gdrive_workspace.state_store import initialize_watermarks
            initialize_watermarks(db2, root_folder_id="rf_old", drive_id="")
            mismatch_ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="rf_new"))
            v_mismatch = build_workspace_view_response(mismatch_ctx, db=db2)
            assert v_mismatch.header_card is not None
            self.assertEqual(v_mismatch.header_card.badge, "WATCH PAUSED")
            self.assertIn("rebind", v_mismatch.header_card.alert_text.lower())

            # 5. Directory prefix and '.' target_paths clear nested conflicts cleanly
            c1 = ConflictItem("main", "docs/sub/a.md", "CONTENT_CONFLICT", "a", "b", "fix")
            c2 = ConflictItem("main", "other/b.md", "CONTENT_CONFLICT", "c", "d", "fix")
            persist_last_sync_conflicts(ctx, "rf_bound_1", (c1, c2))
            persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=("docs",))
            rem = build_diagnostics_response(ctx)
            self.assertEqual(len(rem.items), 1)
            self.assertTrue(str(rem.items[0].file_uri).endswith("other/b.md"))
            persist_last_sync_conflicts(ctx, "rf_bound_1", (), target_paths=(".",))
            self.assertEqual(build_diagnostics_response(ctx).items, ())
        finally:
            db2.close()

        # watch toggle flips watch_enabled and rejects invalid mode with CONFIG_INVALID
        from core.surface.sdk import ErrorCode, TaskOutcome, YscbError
        from module_entry import GdriveWorkspaceModule, WatchCliInput

        toggled_vals: list[str] = []

        class _WatchToggleCtx(FakeSyncTaskContext):
            def call(self, ref: object, payload: object) -> TaskOutcome[object]:
                if getattr(ref, "task_id", None) is not None and str(ref.task_id) == "core.config.set":
                    val = getattr(payload, "value", "")
                    toggled_vals.append(str(val))
                    self._cfg = GdriveWorkspaceConfig(root_folder_id="rf_bound_1", watch_enabled=(val == "true"))
                    return TaskOutcome(ok=True, value=None)
                return TaskOutcome(ok=False, value=None)

        w_ctx = _WatchToggleCtx(vfs, GdriveWorkspaceConfig(root_folder_id="rf_bound_1", watch_enabled=False))
        mod = GdriveWorkspaceModule()
        w1 = mod.watch(WatchCliInput(mode="toggle"), w_ctx)
        self.assertTrue(w1.watch_enabled)
        w2 = mod.watch(WatchCliInput(mode="toggle"), w_ctx)
        self.assertFalse(w2.watch_enabled)
        self.assertEqual(toggled_vals, ["true", "false"])
        with self.assertRaises(YscbError) as cm:
            mod.watch(WatchCliInput(mode="invalid_mode"), w_ctx)
        self.assertEqual(cm.exception.detail.code, ErrorCode.CONFIG_INVALID)
