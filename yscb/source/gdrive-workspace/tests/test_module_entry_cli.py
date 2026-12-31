"""Tests for module_entry.py CLI/SDK tasks: init, watch, clean, health_check, remote scaffold, and bounded state."""

from __future__ import annotations

import time
from types import SimpleNamespace

from core.surface.sdk import (
    ErrorCode,
    HealthCheckInput,
    SpaceUpdatedEventPayload,
    TaskOutcome,
    YscbError,
)
from dev.testing import WorkspaceTestFixture
from yscb.gcp_support.sdk import GCP_ENSURE_TOKEN_REF, GcpAccessGrant, GcpTransport

from gdrive_workspace.config import (
    DRIVE_SCOPE,
    LOCAL_QUARANTINE_PREFIX,
    REMOTE_QUARANTINE_DIR,
    REMOTE_README_FILENAME,
    REMOTE_ROOT_MANAGED_BEGIN,
    REMOTE_ROOT_MANAGED_END,
    REMOTE_STATE_FILENAME,
    SYNC_SPACE_ID,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.remote_guide import ensure_remote_repo_scaffold, merge_root_readme
from gdrive_workspace.state_store import (
    BaselineRow,
    UploadSessionRow,
    initialize_watermarks,
    load_baselines_snapshot,
    load_upload_session,
    open_state_db,
    read_watermarks_snapshot,
    rebind_watermarks,
    save_upload_session,
    update_sync_watermarks,
    upsert_baseline,
)
from gdrive_workspace.watcher import AncestryNoiseFilter
from module_entry import (
    GdriveWorkspaceModule,
    InitCliInput,
    WatchCliInput,
    _BoundedWarningCache,
    _is_remote_trash_entry_expired,
    _map_sync_space_updated,
)
from sdk import GDWS_SYNC_REF, CleanInput, ConflictItem, StatusOutput, SyncInput

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestModuleEntryCli(WorkspaceTestFixture):
    """Covers GdriveWorkspaceModule CLI commands, lifecycle guards, and remote scaffold."""

    def test_remote_scaffold_readme_merge_and_idempotent_zero_uploads(self) -> None:
        """init scaffold pre-creates repo/<default_branch> + .trash, preserves README notes, and skips redundant uploads."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", repo_dir="repo", default_branch="core_v2")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        drive.add_file("root_folder_1", REMOTE_README_FILENAME, b"# My Personal Cloud Root\n\nCustom top notes.\n")

        repo_id, base_id, q_id = ensure_remote_repo_scaffold(ctx, drive, root_folder_id="root_folder_1", cfg=cfg)
        self.assertEqual(drive.nodes[repo_id].name, "repo")
        self.assertEqual(drive.nodes[base_id].name, "core_v2")
        self.assertIn(repo_id, drive.nodes[base_id].parents)
        self.assertEqual(drive.nodes[q_id].name, REMOTE_QUARANTINE_DIR)
        self.assertEqual(REMOTE_QUARANTINE_DIR, ".trash")
        self.assertIn("root_folder_1", drive.nodes[q_id].parents)
        self.assertNotIn(repo_id, drive.nodes[q_id].parents)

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

        repo_children = [n.name for n in drive.nodes.values() if repo_id in n.parents and not n.trashed]
        self.assertEqual(repo_children, ["core_v2"])

        merged_again = merge_root_readme(root_txt + "\nBottom note.\n", repo_dir="repo", default_branch="core_v2", base_dir_name="core_v2")
        self.assertIn("Custom top notes.", merged_again)
        self.assertIn("Bottom note.", merged_again)
        self.assertEqual(merged_again.count(REMOTE_ROOT_MANAGED_BEGIN), 1)

        revs_before = len(root_readme.revisions)
        uploads_before = drive.upload_calls
        repo_id2, base_id2, q_id2 = ensure_remote_repo_scaffold(ctx, drive, root_folder_id="root_folder_1", cfg=cfg)
        self.assertEqual((repo_id2, base_id2, q_id2), (repo_id, base_id, q_id))
        self.assertEqual(len(root_readme.revisions), revs_before)
        self.assertEqual(drive.upload_calls, uploads_before)

    def test_space_event_mapper_sdk_contract_separation_and_clean_dry_run(self) -> None:
        """Verify event mapper, GDWS_SYNC_REF separation, clean retention guard, and clean --dry-run vs live."""
        self.assertEqual(SYNC_SPACE_ID, "/gdws_sync")
        self.assertIsNotNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("/gdws_sync",))]))
        self.assertIsNotNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("project/gdws_sync",))]))
        self.assertIsNone(_map_sync_space_updated([SpaceUpdatedEventPayload(spaces=("knowledge-db/docs",))]))

        mod = GdriveWorkspaceModule()
        tasks_by_name = {bt.metadata.task_id.value: bt.metadata for bt in mod.to_yscb_module().tasks()}
        sdk_meta = tasks_by_name["gdrive-workspace.sync"]
        cli_meta = tasks_by_name["gdrive-workspace.sync_cli"]
        self.assertIsNone(sdk_meta.cli)
        self.assertIsNotNone(cli_meta.cli)
        self.assertEqual(cli_meta.cli.command_path, ("sync",))
        self.assertIs(sdk_meta.input_type, SyncInput)
        self.assertIs(sdk_meta.output_type, GDWS_SYNC_REF.output_type)
        self.assertEqual(sdk_meta.resource_key, "gdws:sync")
        self.assertEqual(cli_meta.resource_key, "gdws:sync")

        now_sec = time.time()
        cutoff_epoch = now_sec - 30 * 86400.0
        cutoff_stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(cutoff_epoch))
        fresh_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_sec - 60))
        self.assertFalse(_is_remote_trash_entry_expired("01_draft.png", fresh_iso, fresh_iso, days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))
        self.assertTrue(_is_remote_trash_entry_expired("20200101_000000_sync", fresh_iso, fresh_iso, days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))
        self.assertTrue(_is_remote_trash_entry_expired("old_notes.md", "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", days=30, cutoff_epoch=cutoff_epoch, cutoff_stamp=cutoff_stamp))

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="root_folder_1"))
        drive = FakeDriveClient(root_id="root_folder_1")
        q_dir = drive.add_folder("root_folder_1", REMOTE_QUARANTINE_DIR)
        old_batch = drive.add_folder(q_dir, "20200101_000000_sync")
        local_q_file = f"{LOCAL_QUARANTINE_PREFIX}/20200101_000000_sync/old.bin"
        vfs.write_bytes(local_q_file, b"1234567890")

        with open_state_db(vfs, "storage.local://@/state_clean_dry.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            save_upload_session(db, UploadSessionRow("main", "big.bin", "a" * 64, None, None, "https://upload.example/expired", 1000))

            class _TestModule(GdriveWorkspaceModule):
                def _get_db(self, _ctx: object) -> object:
                    return db

                def _make_drive(self, _drive_id: str = "") -> object:
                    return drive

            clean_mod = _TestModule()
            clean_mod._db = db
            preview = clean_mod.clean(CleanInput(days=0, dry_run=True), ctx)
            self.assertTrue(preview.dry_run)
            self.assertEqual((preview.local_removed_count, preview.remote_removed_count, preview.expired_sessions_removed, preview.reclaimed_bytes), (1, 1, 1, 10))
            self.assertIn("[DRY-RUN]", preview.render_text())
            self.assertTrue(vfs.exists(local_q_file))
            self.assertFalse(drive.nodes[old_batch].trashed)
            self.assertIsNotNone(load_upload_session(db, "main", "big.bin"))

            real = clean_mod.clean(CleanInput(days=0, dry_run=False), ctx)
            self.assertFalse(real.dry_run)
            self.assertEqual((real.local_removed_count, real.remote_removed_count, real.expired_sessions_removed), (1, 1, 1))
            self.assertFalse(vfs.exists(local_q_file))
            self.assertTrue(drive.nodes[old_batch].trashed)
            self.assertIsNone(load_upload_session(db, "main", "big.bin"))


    def test_watch_pause_auto_resume_daemon_data_unpack_and_health_check(self) -> None:
        """Verify watch_paused_reason, CONFIG_CHANGED_EVENT auto-resume, SystemResultView.data unpack, and health_check."""
        st = StatusOutput(
            root_folder_id="rf1", drive_id="", watermark_initialized=True, active_branch="main",
            detached_head=False, watch_enabled=True, last_full_sync_ms=0,
            local_quarantine_files=0, local_quarantine_bytes=0, pending_push_count=0, pending_pull_count=0,
            skipped_security_excluded=(),
            conflicts=(ConflictItem("main", "a.bin", "CONTENT_CONFLICT", "1", "2", "Resolve with --prefer local|remote"),),
            large_git_file_warnings=(), watch_paused_reason="GCP OAuth ACCESS_DENIED",
            remote_checked=False, opted_in_files=0,
        )
        rendered = st.render_text()
        self.assertIn("PAUSED: GCP OAuth ACCESS_DENIED", rendered)
        self.assertIn("offline (pass --remote to check)", rendered)
        self.assertIn("Resolve with --prefer local|remote", rendered)
        self.assertIn("No local files are opted into /gdws_sync", rendered)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        mod = GdriveWorkspaceModule()
        hc_unbound = mod.health_check(HealthCheckInput(), FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="")))
        self.assertEqual(hc_unbound.status, "action_required")
        self.assertEqual(hc_unbound.items[0].code, "gdws.not_bound")

        auth_state = {"ready": False, "exp": 1000}
        daemon_payload: list[object] = [{"summary": "online", "data": {"online": True}, "code": 0}]
        toggled_vals: list[str] = []

        def _call_router(ref: object, payload: object) -> TaskOutcome[object]:
            if str(ref) == "gcp-support.auth.status":
                return TaskOutcome(
                    ok=True,
                    value={"client_configured": True, "credentials_present": auth_state["ready"], "missing_scopes": (), "expires_at_ms": auth_state["exp"]},
                )
            if str(ref) == "core.daemon.status":
                return TaskOutcome(ok=True, value=daemon_payload[0])
            if getattr(ref, "task_id", None) is not None and str(ref.task_id) == "core.config.set":
                val = str(getattr(payload, "value", ""))
                toggled_vals.append(val)
                auth_ctx._cfg = GdriveWorkspaceConfig(root_folder_id="rf1", watch_enabled=(val == "true"))
                return TaskOutcome(ok=True, value=None)
            return TaskOutcome(ok=False, value=None)

        auth_ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="rf1", watch_enabled=False), call_fn=_call_router)
        mod._pause_watch_on_auth(auth_ctx, "GCP OAuth ACCESS_DENIED")
        self.assertTrue(mod._watch_auth_paused)
        mod.on_config_changed(auth_ctx)
        self.assertTrue(mod._watch_auth_paused)

        auth_state["ready"] = True
        auth_state["exp"] = int(time.time() * 1000) + 3_600_000
        mod.on_config_changed(auth_ctx)
        self.assertFalse(mod._watch_auth_paused)
        self.assertEqual(mod._watch_paused_reason, "")

        # 403 with valid non-expired token stays paused until token refreshes
        mod._pause_watch_on_auth(auth_ctx, "403 forbidden")
        mod.on_config_changed(auth_ctx)
        self.assertTrue(mod._watch_auth_paused)
        auth_state["exp"] += 60_000
        mod.on_config_changed(auth_ctx)
        self.assertFalse(mod._watch_auth_paused)

        # watch on unpacks SystemResultView.data dict & object cleanly without false offline warning
        w_online = mod.watch(WatchCliInput(mode="on"), auth_ctx)
        self.assertTrue(w_online.watch_enabled)
        self.assertFalse(any("Daemon is offline" in w for w in w_online.warnings))

        daemon_payload[0] = SimpleNamespace(summary="online", data={"online": True}, code=0)
        w_obj = mod.watch(WatchCliInput(mode="on"), auth_ctx)
        self.assertFalse(any("Daemon is offline" in w for w in w_obj.warnings))

        daemon_payload[0] = {"summary": "offline", "data": {"online": False}, "code": 0}
        w_offline = mod.watch(WatchCliInput(mode="on"), auth_ctx)
        self.assertTrue(any("Daemon is offline" in w for w in w_offline.warnings))

        w_off = mod.watch(WatchCliInput(mode="toggle"), auth_ctx)
        self.assertFalse(w_off.watch_enabled)
        self.assertEqual(toggled_vals[-1], "false")
        with self.assertRaises(YscbError) as cm:
            mod.watch(WatchCliInput(mode="invalid_mode"), auth_ctx)
        self.assertEqual(cm.exception.detail.code, ErrorCode.CONFIG_INVALID)

    def test_init_rebind_config_first_safety_and_bounded_warning_cache(self) -> None:
        """init --rebind must persist config before mutating state.db, clear caches on success, and bound FIFO size."""
        cache = _BoundedWarningCache(max_entries=2)
        self.assertTrue(cache.record_if_new(("a.bin", 10)))
        self.assertFalse(cache.record_if_new(("a.bin", 10)))
        self.assertTrue(cache.record_if_new(("b.bin", 20)))
        self.assertTrue(cache.record_if_new(("c.bin", 30)))
        self.assertEqual(len(cache), 2)
        self.assertNotIn(("a.bin", 10), cache)
        self.assertIn(("b.bin", 20), cache)
        self.assertIn(("c.bin", 30), cache)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        drive = FakeDriveClient(root_id="root_folder_old")
        drive.add_folder("root_folder_old", "placeholder")
        drive.nodes["root_folder_new"] = drive.nodes["root_folder_old"]
        drive.nodes["root_folder_new"] = type(drive.nodes["root_folder_old"])(
            file_id="root_folder_new", name="new_root", mime_type="application/vnd.google-apps.folder", parents=[]
        )

        fail_config = {"fail": True}

        def _cfg_call(ref: object, _payload: object) -> TaskOutcome[object]:
            if getattr(ref, "task_id", None) is not None and str(ref.task_id) == "core.config.set":
                if fail_config["fail"]:
                    raise YscbError(ErrorCode.READONLY_VIOLATION, "simulated config write failure")
                return TaskOutcome(ok=True, value=None)
            return TaskOutcome(ok=False, value=None)

        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="root_folder_old"), call_fn=_cfg_call)
        with open_state_db(vfs, "storage.local://@/state_rebind_safe.db") as db:
            initialize_watermarks(db, root_folder_id="root_folder_old", drive_id="drv_old")
            upsert_baseline(db, BaselineRow("main", "keep.txt", "a" * 64, 1, "f1", False, None))
            save_upload_session(db, UploadSessionRow("main", "big.bin", "b" * 64, None, None, "https://sess", 5000))

            class _InitMod(GdriveWorkspaceModule):
                def _get_db(self, _ctx: object) -> object:
                    return db

                def _make_drive(self, _drive_id: str = "") -> object:
                    return drive

            mod = _InitMod()
            mod._db = db
            mod._ancestry = AncestryNoiseFilter("root_folder_old")
            mod._seen_large_warnings.record_if_new(("big.bin", 99))

            # 1. Config set failure MUST NOT wipe baselines, upload_sessions, or watermarks in state.db
            with self.assertRaises(YscbError) as err:
                mod.init(InitCliInput(folder="root_folder_new", rebind=True), ctx)
            self.assertEqual(err.exception.detail.code, ErrorCode.READONLY_VIOLATION)
            wm_intact = read_watermarks_snapshot(db)
            self.assertEqual(wm_intact.root_folder_id, "root_folder_old")
            self.assertEqual(wm_intact.baseline_count, 1)
            self.assertIn(("main", "keep.txt"), load_baselines_snapshot(db))
            self.assertIsNotNone(load_upload_session(db, "main", "big.bin"))
            self.assertIsNotNone(mod._ancestry)
            self.assertEqual(len(mod._seen_large_warnings), 1)

            # 2. When config set succeeds, rebind resets DB state AND clears _ancestry & _seen_large_warnings
            fail_config["fail"] = False
            out = mod.init(InitCliInput(folder="root_folder_new", rebind=True), ctx)
            self.assertTrue(out.rebound)
            self.assertEqual(read_watermarks_snapshot(db).root_folder_id, "root_folder_new")
            self.assertEqual(read_watermarks_snapshot(db).baseline_count, 0)
            self.assertIsNone(mod._ancestry)
            self.assertEqual(len(mod._seen_large_warnings), 0)

    def test_per_operation_transport_isolates_cached_grant_across_tasks(self) -> None:
        """Default _make_drive() allocates fresh GcpTransport per operation while preserving intra-op caching and custom injection."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cred_state: dict[str, object] = {
            "token": "tok_account_a",
            "quota_project": "proj-a",
            "revoked": False,
        }
        ensure_calls: list[str] = []

        def _token_router(ref: object, _payload: object) -> TaskOutcome[object]:
            if ref is GCP_ENSURE_TOKEN_REF or getattr(ref, "task_id", None) == GCP_ENSURE_TOKEN_REF.task_id:
                if bool(cred_state["revoked"]):
                    ensure_calls.append("<revoked>")
                    return TaskOutcome(ok=False, value=None)
                tok = str(cred_state["token"])
                qp = str(cred_state["quota_project"])
                ensure_calls.append(tok)
                return TaskOutcome(
                    ok=True,
                    value=GcpAccessGrant(
                        access_token=tok,
                        effective_quota_project_id=qp,
                        expires_at_ms=int(time.time() * 1000) + 3_600_000,
                        granted_scopes=(DRIVE_SCOPE,),
                    ),
                )
            return TaskOutcome(ok=False, value=None)

        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="rf1"), call_fn=_token_router)
        mod = GdriveWorkspaceModule()

        # 1. Single operation reuses _cached_grant across multiple API calls without redundant token RPCs
        drive1 = mod._make_drive("drv_1")
        g1_first = drive1._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        g1_second = drive1._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        self.assertEqual(g1_first.access_token, "tok_account_a")
        self.assertEqual(g1_first.effective_quota_project_id, "proj-a")
        self.assertIs(g1_second, g1_first)
        self.assertEqual(ensure_calls, ["tok_account_a"])

        # 2. Credential switch / quota_project_id update between operations on the same warm module yields fresh grant
        cred_state["token"] = "tok_account_b"
        cred_state["quota_project"] = "proj-b"
        drive2 = mod._make_drive("drv_1")
        self.assertIsNot(drive2._transport, drive1._transport)
        g2 = drive2._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        self.assertEqual(g2.access_token, "tok_account_b")
        self.assertEqual(g2.effective_quota_project_id, "proj-b")
        self.assertEqual(ensure_calls, ["tok_account_a", "tok_account_b"])

        # 3. Credential revocation is immediately observed by the next operation instead of reusing a stale token
        cred_state["revoked"] = True
        drive3 = mod._make_drive("drv_1")
        self.assertIsNot(drive3._transport, drive2._transport)
        with self.assertRaises(YscbError) as rev_err:
            drive3._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        self.assertEqual(rev_err.exception.detail.code, ErrorCode.ACCESS_DENIED)
        self.assertEqual(ensure_calls, ["tok_account_a", "tok_account_b", "<revoked>"])

        # 4. Explicitly injected custom transport is preserved across _make_drive() calls
        cred_state["revoked"] = False
        cred_state["token"] = "tok_custom"
        cred_state["quota_project"] = "proj-custom"
        custom_transport = GcpTransport()
        custom_mod = GdriveWorkspaceModule(transport=custom_transport)
        cd1 = custom_mod._make_drive("drv_1")
        cd2 = custom_mod._make_drive("drv_2")
        self.assertIs(cd1._transport, custom_transport)
        self.assertIs(cd2._transport, custom_transport)
        gc1 = cd1._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        gc2 = cd2._transport._ensure_grant(ctx, (DRIVE_SCOPE,))
        self.assertIs(gc2, gc1)
        self.assertEqual(gc1.access_token, "tok_custom")
        self.assertEqual(ensure_calls, ["tok_account_a", "tok_account_b", "<revoked>", "tok_custom"])

    def test_poll_remote_periodic_enforces_rebind_fence_before_drive_calls(self) -> None:
        """poll_remote_periodic must reject mismatched or orphaned watermarks with zero Drive calls and unchanged cursor."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        drive = FakeDriveClient(root_id="root_folder_old", drive_id="drv_old")
        make_drive_calls: list[str] = []
        sync_calls: list[SyncInput] = []

        with open_state_db(vfs, "storage.local://@/state_poll_rebind_fence.db") as db:
            initialize_watermarks(
                db,
                root_folder_id="root_folder_old",
                drive_id="drv_old",
                repo_folder_id="repo_old",
                base_folder_id="base_old",
            )
            update_sync_watermarks(db, changes_page_token="tok_old_100")

            class _PollMod(GdriveWorkspaceModule):
                def _get_db(self, _ctx: object) -> object:
                    return db

                def _make_drive(self, drive_id: str = "") -> object:
                    make_drive_calls.append(drive_id)
                    return drive

                def _run_sync_internal(self, sync_req: SyncInput, _ctx: object) -> object:
                    sync_calls.append(sync_req)
                    return None

            mod = _PollMod()
            mod._db = db

            # 1. Config root_folder_id changed without init --rebind -> 0 Drive calls, cursor unchanged, no sync
            mismatch_ctx = FakeSyncTaskContext(
                vfs,
                GdriveWorkspaceConfig(root_folder_id="root_folder_new", watch_enabled=True),
            )
            mod.poll_remote_periodic(mismatch_ctx)

            self.assertEqual(drive.network_calls, 0)
            self.assertEqual(make_drive_calls, [])
            self.assertEqual(sync_calls, [])
            self.assertIsNone(mod._ancestry)
            self.assertFalse(mod._watch_auth_paused)
            wm_after_mismatch = read_watermarks_snapshot(db)
            self.assertEqual(wm_after_mismatch.root_folder_id, "root_folder_old")
            self.assertEqual(wm_after_mismatch.changes_page_token, "tok_old_100")
            self.assertTrue(
                any(
                    lvl == "warning" and "root_folder_id mismatch" in msg and "--rebind" in msg
                    for lvl, msg in mismatch_ctx.logger.messages
                )
            )

            # 2. Matching config root_folder_id -> polls Drive normally and advances changes_page_token
            matched_ctx = FakeSyncTaskContext(
                vfs,
                GdriveWorkspaceConfig(root_folder_id="root_folder_old", watch_enabled=True),
            )
            mod.poll_remote_periodic(matched_ctx)

            self.assertEqual(drive.network_calls, 1)
            self.assertEqual(make_drive_calls, ["drv_old"])
            self.assertEqual(sync_calls, [])
            self.assertEqual(read_watermarks_snapshot(db).changes_page_token, "101")

        # 3. Orphaned baselines with empty root_folder_id watermark -> 0 Drive calls, cursor unchanged, no sync
        drive_orphan = FakeDriveClient(root_id="root_folder_new")
        orphan_make_calls: list[str] = []
        orphan_sync_calls: list[SyncInput] = []
        with open_state_db(vfs, "storage.local://@/state_poll_orphan_fence.db") as orphan_db:
            upsert_baseline(orphan_db, BaselineRow("main", "keep.txt", "a" * 64, 1, "f1", False, None))
            update_sync_watermarks(orphan_db, changes_page_token="tok_orphan_50")

            class _OrphanPollMod(GdriveWorkspaceModule):
                def _get_db(self, _ctx: object) -> object:
                    return orphan_db

                def _make_drive(self, drive_id: str = "") -> object:
                    orphan_make_calls.append(drive_id)
                    return drive_orphan

                def _run_sync_internal(self, sync_req: SyncInput, _ctx: object) -> object:
                    orphan_sync_calls.append(sync_req)
                    return None

            orphan_mod = _OrphanPollMod()
            orphan_mod._db = orphan_db
            orphan_ctx = FakeSyncTaskContext(
                vfs,
                GdriveWorkspaceConfig(root_folder_id="root_folder_new", watch_enabled=True),
            )
            orphan_mod.poll_remote_periodic(orphan_ctx)

            self.assertEqual(drive_orphan.network_calls, 0)
            self.assertEqual(orphan_make_calls, [])
            self.assertEqual(orphan_sync_calls, [])
            self.assertEqual(read_watermarks_snapshot(orphan_db).changes_page_token, "tok_orphan_50")
            self.assertTrue(
                any(
                    lvl == "warning" and "Orphaned baselines" in msg and "--rebind" in msg
                    for lvl, msg in orphan_ctx.logger.messages
                )
            )
