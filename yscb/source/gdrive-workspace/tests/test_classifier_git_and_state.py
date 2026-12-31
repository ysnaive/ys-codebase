"""Tests for Scenarios E, F, G, K: rebind fence, offline status, bilateral mask, Model B+ git batching, NFC & case collision."""

from __future__ import annotations

import hashlib
from typing import Sequence

from core.surface.sdk import ErrorCode, ProcessResult, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace.classifier import (
    CompiledEligibilityClassifier,
    detect_case_collisions,
    encode_base_branch_dir,
    encode_branch_slug,
    is_illegal_windows_rel_path,
    normalize_rel_path,
)
from gdrive_workspace.config import (
    GIT_BATCH_MAX_PATHS,
    GIT_BATCH_MAX_STDIN_BYTES,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.git_probe import (
    GitBranchState,
    detect_large_git_file_warnings,
    iter_nul_path_batches,
    resolve_branch_keys,
)
from gdrive_workspace.quarantine import clean_local_quarantine
from gdrive_workspace.reconciler import run_reconcile
from gdrive_workspace.status_projector import compute_status_with_details
from gdrive_workspace.state_store import (
    BaselineRow,
    initialize_watermarks,
    open_state_db,
    read_watermarks_snapshot,
    rebind_watermarks,
    upsert_baseline,
)
from sdk import CleanInput, StatusInput, SyncInput

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestClassifierGitAndState(WorkspaceTestFixture):
    """Covers Scenarios E, F, G, K from R02 Verification Gate."""

    def test_scenario_e_rebind_fence_and_fresh_clone_offline_status(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        vfs.write_bytes("project://app.py", b"print('hi')\n")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        drive = FakeDriveClient(root_id="root_folder_1")

        with open_state_db(vfs) as db:
            # Fresh clone (empty watermark, 0 baselines): status makes ZERO network calls & ZERO DB writes
            ctx = FakeSyncTaskContext(vfs, cfg)
            st, _ = compute_status_with_details(ctx, db, cfg, StatusInput(remote=False), drive=drive)
            self.assertFalse(st.watermark_initialized)
            self.assertEqual(drive.network_calls, 0)
            self.assertEqual(read_watermarks_snapshot(db).root_folder_id, "")
            self.assertEqual(st.pending_push_count, 1)

            # Bind to root_folder_1 and record a baseline
            initialize_watermarks(db, root_folder_id="root_folder_1", drive_id="")
            upsert_baseline(db, BaselineRow("main", "app.py", hashlib.sha256(b"print('hi')\n").hexdigest(), 1, "f1", False, None))

            # Hand-editing root_folder_id without --rebind must fail-closed on both status & sync
            cfg_wrong = GdriveWorkspaceConfig(root_folder_id="root_folder_NEW")
            with self.assertRaises(YscbError) as st_err:
                compute_status_with_details(ctx, db, cfg_wrong, StatusInput(remote=False))
            self.assertEqual(st_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)
            self.assertIn("--rebind", st_err.exception.detail.message)

            with self.assertRaises(YscbError) as sync_err:
                run_reconcile(ctx, db, drive, cfg_wrong, SyncInput())
            self.assertEqual(sync_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

            # Explicit rebind_watermarks resets baselines safely
            rebind_watermarks(db, new_root_folder_id="root_folder_NEW", new_drive_id="drv_2")
            wm_after = read_watermarks_snapshot(db)
            self.assertEqual(wm_after.root_folder_id, "root_folder_NEW")
            self.assertEqual(wm_after.drive_id, "drv_2")
            self.assertEqual(wm_after.baseline_count, 0)

    def test_scenario_f_symmetric_mask_blocks_env_and_exclude_preserves_remote(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        vfs.write_bytes("project://.env", b"REAL_LOCAL_SECRET=1\n")
        vfs.write_bytes("project://keep.txt", b"hello\n")
        vfs.write_bytes("project://temp_cache/a.dat", b"cache-data\n")

        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        drive.add_file(main_id, ".env", b"REMOTE_POISON_ENV=999\n")
        cfg_initial = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg_initial)

        with open_state_db(vfs) as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out1, _ = run_reconcile(ctx, db, drive, cfg_initial, SyncInput())
            # Local .env must NEVER be overwritten by remote .env, and remote .env reported as skipped_security_excluded
            self.assertEqual(vfs.read_bytes("project://.env"), b"REAL_LOCAL_SECRET=1\n")
            self.assertIn(".env", out1.skipped_security_excluded)
            # temp_cache/a.dat was uploaded to remote
            remote_names_before = {n.name for n in drive.nodes.values() if not n.trashed}
            self.assertIn("a.dat", remote_names_before)

            # Now user adds 'temp_cache/**' to exclude: local baseline dropped, remote a.dat MUST NOT be deleted
            cfg_excl = GdriveWorkspaceConfig(root_folder_id="root_folder_1", exclude=("temp_cache/**",))
            out2, _ = run_reconcile(ctx, db, drive, cfg_excl, SyncInput())
            self.assertEqual(out2.deleted_count, 0)
            self.assertEqual(out2.quarantined_count, 0)
            remote_a = [n for n in drive.nodes.values() if n.name == "a.dat" and not n.trashed]
            self.assertEqual(len(remote_a), 1)
            env_clf = CompiledEligibilityClassifier(GdriveWorkspaceConfig(include=(".env", ".ENV", "SERVER.PEM")))
            self.assertEqual(env_clf.classify(".env"), "hard_security")
            self.assertEqual(env_clf.classify(".ENV"), "hard_security")
            self.assertEqual(env_clf.classify("SERVER.PEM"), "hard_security")

    def test_scenario_g_batched_git_routing_and_large_file_warnings(self) -> None:
        # 1. Verify > 2 MiB path list splits into bounded batches <= GIT_BATCH_MAX_PATHS & <= GIT_BATCH_MAX_STDIN_BYTES
        huge_paths = [f"assets/textures/level_{i // 100:03d}/sprite_texture_asset_name_{i:05d}.png" for i in range(40000)]
        batches = iter_nul_path_batches(huge_paths)
        self.assertGreaterEqual(len(batches), 40000 // GIT_BATCH_MAX_PATHS)
        for batch_paths, stdin_bytes in batches:
            self.assertLessEqual(len(batch_paths), GIT_BATCH_MAX_PATHS)
            self.assertLessEqual(len(stdin_bytes), GIT_BATCH_MAX_STDIN_BYTES)

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1", git_large_file_warn_mb=50)
        git_calls: list[tuple[str, ...]] = []

        def _fake_git(argv: Sequence[str], stdin_bytes: Optional[bytes]) -> ProcessResult:
            git_calls.append(tuple(argv))
            paths = [p.decode("utf-8") for p in (stdin_bytes or b"").split(b"\x00") if p]
            if argv[1] == "check-ignore":
                matched = [p for p in paths if p.endswith(".psd")]
                out_b = b"".join(p.encode("utf-8") + b"\x00" for p in matched)
                return ProcessResult(0 if matched else 1, "", "", 1, False, False, out_b, b"")
            if argv[1] == "ls-files":
                matched = [p for p in paths if p in ("tracked_big.bin", "lfs_big.bin")]
                out_b = b"".join(p.encode("utf-8") + b"\x00" for p in matched)
                return ProcessResult(0, "", "", 1, False, False, out_b, b"")
            if argv[1] == "check-attr":
                out_b = b"lfs_big.bin\x00filter\x00lfs\x00tracked_big.bin\x00filter\x00unspecified\x00"
                return ProcessResult(0, "", "", 1, False, False, out_b, b"")
            return ProcessResult(0, "", "", 1, False, False, b"", b"")

        ctx = FakeSyncTaskContext(vfs, cfg, run_process_fn=_fake_git)
        br_feat = GitBranchState(has_git=True, active_branch="feat/ui", detached_head=False)

        # Zero-cost early exit: no oversized files -> 0 git subprocess calls
        w_none = detect_large_git_file_warnings(ctx, br_feat, {"small.py": 100}, warn_threshold_mb=50)
        self.assertEqual(w_none, ())
        self.assertEqual(len(git_calls), 0)

        # Oversized files: .psd ignored (silent), lfs_big.bin LFS (exempt), tracked_big.bin -> GIT_TRACKED, raw.mp4 -> UNTRACKED_UNIGNORED
        big_sz = 60 * 1024 * 1024
        warns = detect_large_git_file_warnings(
            ctx, br_feat,
            {"art.psd": big_sz, "lfs_big.bin": big_sz, "tracked_big.bin": big_sz, "raw.mp4": big_sz},
            warn_threshold_mb=50,
        )
        by_path = {w.rel_path: w.git_state for w in warns}
        self.assertEqual(by_path, {"tracked_big.bin": "GIT_TRACKED", "raw.mp4": "UNTRACKED_UNIGNORED"})

        # Model B+ routing: ignored .psd -> 'main', code -> 'feat/ui'
        routes, ignored = resolve_branch_keys(ctx, br_feat, ["art.psd", "src/app.py"])
        self.assertEqual(routes["art.psd"], "main")
        self.assertEqual(routes["src/app.py"], "feat/ui")
        self.assertIn("art.psd", ignored)

    def test_scenario_k_nfc_normalization_case_collision_and_windows_reserved(self) -> None:
        # NFD 'cafe\u0301.txt' normalizes identically to NFC 'caf\u00e9.txt'
        self.assertEqual(normalize_rel_path("dir/cafe\u0301.txt"), normalize_rel_path("dir/caf\u00e9.txt"))
        self.assertEqual(encode_branch_slug("feat/cafe\u0301"), encode_branch_slug("feat/caf\u00e9"))
        self.assertTrue(is_illegal_windows_rel_path("dir/CON.txt"))
        self.assertTrue(is_illegal_windows_rel_path("dir/trailing. "))
        self.assertFalse(is_illegal_windows_rel_path("dir/normal_file.png"))

        cols = detect_case_collisions("main", ["Icon.png", "icon.png", "ok.txt"], case_sensitive_fs=False)
        self.assertEqual(len(cols), 1)
        self.assertEqual(next(iter(cols.values())), ("Icon.png", "icon.png"))

        # End-to-end reconcile flags CASE_COLLISION on case-insensitive disk
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        drive.add_file(main_id, "Icon.png", b"IMG1")
        drive.add_file(main_id, "icon.png", b"IMG2")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        with open_state_db(vfs) as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out, _ = run_reconcile(ctx, db, drive, cfg, SyncInput(), case_sensitive_fs=False)
            self.assertEqual(out.exit_code(), 1)
            kinds = {c.kind for c in out.conflicts}
            self.assertIn("CASE_COLLISION", kinds)

        # Config validation for repo_dir & default_branch + encode_base_branch_dir behavior
        self.assertEqual(encode_base_branch_dir("main"), "main")
        self.assertEqual(encode_base_branch_dir("core_v2"), "core_v2")
        self.assertIn("--", encode_base_branch_dir("release/v2"))
        for bad_repo in ("", "a/b", "..", ".trash", "README.md"):
            with self.assertRaises(YscbError) as err:
                GdriveWorkspaceConfig(repo_dir=bad_repo)
            self.assertEqual(err.exception.detail.code, ErrorCode.CONFIG_INVALID)
        for bad_branch in ("", "HEAD", "..", ".trash", ".yscb_workspace_state.json"):
            with self.assertRaises(YscbError) as err:
                GdriveWorkspaceConfig(default_branch=bad_branch)
            self.assertEqual(err.exception.detail.code, ErrorCode.CONFIG_INVALID)

    def test_classifier_wildcard_glob_fallback_and_suffix_fast_path(self) -> None:
        """Verify wildcard prefix/subpath globs and suffix fast-paths match identically without regex escaping bugs."""
        clf = CompiledEligibilityClassifier(GdriveWorkspaceConfig(exclude=("foo/*/bar/**", "**/build*/**", "*.bak", "**/*.log")))
        self.assertEqual(clf.classify("foo/x/bar/a.txt"), "soft_excluded")
        self.assertEqual(clf.classify("foo/x/bar"), "soft_excluded")
        self.assertEqual(clf.classify("foo/x/baz/a.txt"), "eligible")
        self.assertEqual(clf.classify("pkg/build_win/out.bin"), "soft_excluded")
        self.assertEqual(clf.classify("build_linux/out.bin"), "soft_excluded")
        self.assertEqual(clf.classify("notes.bak"), "soft_excluded")
        self.assertEqual(clf.classify("deep/dir/app.log"), "soft_excluded")
        self.assertEqual(clf.classify("deep/dir/app.py"), "eligible")

    def test_hard_security_excludes_case_insensitive_and_negative_clean_days_rejected(self) -> None:
        """Verify case-insensitive hard security masking on Windows/macOS and negative CleanInput/quarantine days rejection."""
        clf = CompiledEligibilityClassifier(
            GdriveWorkspaceConfig(include=(".ENV", "SERVER.PEM", "Client_Secret.json", "Credentials.JSON", ".GIT/config"))
        )
        for sensitive in (
            ".ENV",
            ".ENV.LOCAL",
            "sub/.ENV",
            "SERVER.PEM",
            "certs/TLS.KEY",
            "auth/Client_Secret.json",
            "Credentials.JSON",
            ".GIT",
            ".GIT/config",
            "THUMBS.DB",
            "sub/.ds_store",
        ):
            self.assertEqual(clf.classify(sensitive), "hard_security", msg=f"expected hard_security for {sensitive}")

        # End-to-end reconcile must skip uppercase remote .ENV & SERVER.PEM and never overwrite local files
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        vfs.write_bytes("project://.ENV", b"LOCAL_SECRET=1\n")
        drive = FakeDriveClient(root_id="root_folder_1")
        repo_id = drive.add_folder("root_folder_1", "repo")
        main_id = drive.add_folder(repo_id, "main")
        drive.add_file(main_id, ".ENV", b"POISON=1\n")
        drive.add_file(main_id, "SERVER.PEM", b"FAKE_CERT\n")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        with open_state_db(vfs, "storage.local://@/state_case_sec.db") as db:
            rebind_watermarks(db, new_root_folder_id="root_folder_1", new_drive_id="")
            out, _ = run_reconcile(ctx, db, drive, cfg, SyncInput())
            self.assertEqual(vfs.read_bytes("project://.ENV"), b"LOCAL_SECRET=1\n")
            self.assertFalse(vfs.exists("project://SERVER.PEM"))
            self.assertIn(".ENV", out.skipped_security_excluded)
            self.assertIn("SERVER.PEM", out.skipped_security_excluded)

        # Negative / bool CleanInput.days & clean_local_quarantine older_than_days must raise CONFIG_INVALID
        for bad_days in (-1, -30, True):
            with self.assertRaises(YscbError) as err_in:
                CleanInput(days=bad_days)
            self.assertEqual(err_in.exception.detail.code, ErrorCode.CONFIG_INVALID)
            with self.assertRaises(YscbError) as err_q:
                clean_local_quarantine(ctx, older_than_days=bad_days)
            self.assertEqual(err_q.exception.detail.code, ErrorCode.CONFIG_INVALID)
