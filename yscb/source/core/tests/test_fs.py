"""Unit tests for core.filesystem.fs (atomic writes, FileLock, containment, watcher, robust rmtree)."""

from __future__ import annotations

import os
from pathlib import Path
import stat as _stat
import subprocess
import sys
import threading
import time
import unittest.mock

from dev.testing import LogicalTestFixture

from core.filesystem.fs import (
    FileLock,
    IGNORED_FS_PREFIXES,
    PollingDirectoryWatcher,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_stream,
    ensure_private_dir,
    hash_nofollow_regular_sha256,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_child_dir,
    resolve_contained_subpath,
    robust_rmtree_nofollow,
    sync_tree_from_manifest,
    try_acquire_contained_lock,
    try_resolve_contained_subpath,
)
from core.foundation import (
    CancellationToken,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    TaskCancelledException,
    YscbError,
    is_path_symlink_or_reparse,
)
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code, wait_until


def _try_create_symlink_or_junction(link_path: Path, target_path: Path, *, is_dir: bool) -> bool:
    try:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
        return True
    except OSError:
        if not IS_WINDOWS or not is_dir:
            return False
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            check=False,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return res.returncode == 0


def _verify_filesystem_fs(tmp_root: Path) -> None:
    fs_root = HostPath(tmp_root / "ws_fs_root")
    outside_root = HostPath(tmp_root / "outside_fs_root")
    fs_root.path.mkdir(parents=True, exist_ok=True)
    outside_root.path.mkdir(parents=True, exist_ok=True)

    json_target = resolve_contained_subpath(fs_root, "cfg", "settings.json")
    atomic_write_json(json_target, {"version": 2, "items": ["a", "b"]})
    loaded_json = read_json_dict(fs_root, "cfg", "settings.json")
    check(loaded_json == {"version": 2, "items": ["a", "b"]}, f"Atomic JSON mismatch: {loaded_json}")

    bin_target = resolve_contained_subpath(fs_root, "cfg", "blob.bin")
    atomic_write_bytes(bin_target, b"hello-sha256")
    digest = hash_nofollow_regular_sha256(str(bin_target))
    check(len(digest) == 64, f"Unexpected sha256 digest: {digest}")

    corrupt_target = resolve_contained_subpath(fs_root, "cfg", "corrupt.json")
    atomic_write_bytes(corrupt_target, b"{not_valid_json")
    check(read_json_dict(corrupt_target) is None, "Corrupt JSON must return None")

    assert_raises_val_error(lambda: resolve_contained_subpath(fs_root, "..", "outside"))
    check(try_resolve_contained_subpath(fs_root, "..", "outside") is None, "Escape subpath must return None")
    check(is_contained_nonsymlink_path(fs_root, bin_target), "Normal file containment check failed")
    check(not is_contained_nonsymlink_path(fs_root, outside_root), "Outside path passed containment")

    secret_file = outside_root.path / "secret.txt"
    secret_file.write_text("secret", encoding="utf-8")
    link_dir = fs_root.path / "escape_dir"
    if _try_create_symlink_or_junction(link_dir, outside_root.path, is_dir=True):
        try:
            check(is_symlink_or_reparse(str(link_dir)), "Reparse/symlink not detected")
            check(not is_contained_nonsymlink_path(fs_root, link_dir, is_dir=True), "Symlink dir passed containment")
            check(
                not is_contained_nonsymlink_path(fs_root, link_dir / "secret.txt"),
                "Symlink intermediate passed containment",
            )
        finally:
            if IS_WINDOWS:
                os.rmdir(link_dir)
            else:
                link_dir.unlink(missing_ok=True)

    locks_dir = resolve_contained_subpath(fs_root, "locks")
    lock_file_path = resolve_contained_subpath(locks_dir, "domain_res.lock")
    lk_main = FileLock(lock_file_path)
    lk_peer = FileLock(lock_file_path)
    check(lk_main.acquire(shared=False, blocking=False), "Initial exclusive lock failed")
    try:
        try:
            lk_main.acquire(shared=False, blocking=False)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Same-instance double acquire must raise RuntimeError")
        check(not lk_peer.acquire(shared=False, blocking=False), "Non-blocking lock succeeded while held")
        expect_yscb_code(lambda: lk_peer.acquire(shared=False, blocking=True, timeout_sec=0.0), ErrorCode.TASK_TIMEOUT)
        lk_main.downgrade_to_shared()
        check(lk_main.is_shared, "Lock should be shared after downgrade")
        check(lk_peer.acquire(shared=True, blocking=False), "Peer shared lock failed while downgraded")
        lk_peer.release()
        lk_main.upgrade_to_exclusive()
        check(not lk_main.is_shared, "Lock should be exclusive after upgrade")
    finally:
        if lk_peer.is_acquired:
            lk_peer.release()
        if lk_main.is_acquired:
            lk_main.release()
    child_lock_script = (
        "import sys, time\n"
        "from core.filesystem.fs import FileLock\n"
        "from core.foundation import HostPath\n"
        "lk = FileLock(HostPath(sys.argv[1]))\n"
        "if not lk.acquire(shared=False, blocking=False):\n"
        "    raise SystemExit(2)\n"
        "try:\n"
        "    with open(sys.argv[2], 'w', encoding='utf-8') as f: f.write('held')\n"
        "    while not open_ok(sys.argv[3]): time.sleep(0.02)\n"
        "finally:\n"
        "    lk.release()\n"
    ).replace(
        "while not open_ok(sys.argv[3])",
        "import os\n    while not os.path.exists(sys.argv[3])",
    )
    held_marker = fs_root.path / "child_held.flag"
    release_marker = fs_root.path / "child_release.flag"
    env_cp = os.environ.copy()
    env_cp["PYTHONPATH"] = os.pathsep.join(sys.path)
    lock_proc = subprocess.Popen(
        [sys.executable, "-B", "-W", "error::ResourceWarning", "-c", child_lock_script, str(lock_file_path), str(held_marker), str(release_marker)],
        env=env_cp,
        creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
    )
    try:
        wait_until(lambda: held_marker.exists(), timeout_sec=5.0)
        check(not lk_peer.acquire(shared=False, blocking=False), "Cross-process lock must fail while child holds it")
        release_marker.write_text("go", encoding="utf-8")
        check(lock_proc.wait(timeout=5.0) == 0, "Lock holder child failed")
        check(lk_peer.acquire(shared=False, blocking=True, timeout_sec=2.0), "Lock acquire failed after child exited")
    finally:
        if lk_peer.is_acquired:
            lk_peer.release()
        if lock_proc.poll() is None:
            lock_proc.kill()
            lock_proc.wait(timeout=3.0)

    watch_dir = fs_root.join("watch_root")
    watch_dir.path.mkdir(parents=True, exist_ok=True)
    ignored_sub = watch_dir.path / (IGNORED_FS_PREFIXES[0] + "scratch")
    ignored_sub.mkdir(parents=True, exist_ok=True)
    suppressed_file = watch_dir.join("echo_skip.txt")
    normal_file = watch_dir.join("tracked.txt")
    batches: list[frozenset[HostPath]] = []
    batch_evt = threading.Event()
    suppressed_flag = [True]

    def _on_watch(paths: frozenset[HostPath]) -> None:
        batches.append(paths)
        batch_evt.set()

    def _is_suppressed(p: HostPath, _m: int, _s: int, _i: int) -> bool:
        return suppressed_flag[0] and p == suppressed_file

    explicit_ignored = frozenset({"build", ".cache", "node_modules"})
    watcher = PollingDirectoryWatcher(
        (watch_dir,),
        _on_watch,
        debounce_sec=0.04,
        poll_interval_sec=0.02,
        is_suppressed=_is_suppressed,
        ignored_dir_names=explicit_ignored,
    )
    watcher.start()
    try:
        (ignored_sub / "temp.txt").write_text("ignored", encoding="utf-8")
        atomic_write_bytes(suppressed_file, b"suppressed_v1")
        time.sleep(0.15)
        check(not batches, f"Ignored/suppressed writes triggered watcher: {batches}")

        suppressed_flag[0] = False
        resynced = watcher.resync_paths((watch_dir,))
        check(not resynced or suppressed_file not in resynced, f"Spurious resync leakage: {resynced}")
        batches.clear()
        batch_evt.clear()

        atomic_write_bytes(normal_file, b"real_change")
        check(batch_evt.wait(timeout=2.5), "Watcher did not emit debounced batch")
        seen_paths = {p for batch in batches for p in batch}
        check(normal_file in seen_paths, f"Normal file missing in watcher batches: {seen_paths}")
        check(normal_file in watcher.tracked_paths, "Normal file missing from tracked_paths")

        batches.clear()
        batch_evt.clear()
        pruned_targets: list[HostPath] = []
        for pruned_name in sorted(explicit_ignored):
            pruned_dir = watch_dir.path / pruned_name / "nested"
            pruned_dir.mkdir(parents=True, exist_ok=True)
            pruned_file = HostPath(pruned_dir / "ignored_artifact.txt")
            atomic_write_bytes(pruned_file, b"derived_noise")
            pruned_targets.append(pruned_file)
        time.sleep(0.15)
        check(not batches, f"Pruned directories triggered watcher: {batches}")
        resynced_pruned = watcher.resync_paths((watch_dir,))
        for p_target in pruned_targets:
            check(p_target not in watcher.tracked_paths, f"Pruned file leaked into tracked_paths: {p_target}")
            check(p_target not in resynced_pruned, f"Pruned file leaked into resync_paths: {p_target}")
    finally:
        watcher.stop()

    anc_watch_dir = fs_root.join("build", "watched_app")
    anc_watch_dir.path.mkdir(parents=True, exist_ok=True)
    anc_tracked_file = anc_watch_dir.join("main.py")
    anc_nested_build_file = anc_watch_dir.join("build", "out.bin")
    check(
        is_contained_nonsymlink_path(
            anc_watch_dir,
            anc_tracked_file,
            ignored_dir_names=explicit_ignored,
        ),
        "Ancestor directory named 'build' above watch root must not be pruned",
    )
    check(
        not is_contained_nonsymlink_path(
            anc_watch_dir,
            anc_nested_build_file,
            ignored_dir_names=explicit_ignored,
        ),
        "Relative child directory named 'build' under watch root must be pruned",
    )
    anc_batches: list[frozenset[HostPath]] = []
    anc_evt = threading.Event()

    def _on_anc_watch(paths: frozenset[HostPath]) -> None:
        anc_batches.append(paths)
        anc_evt.set()

    anc_watcher = PollingDirectoryWatcher(
        (anc_watch_dir,),
        _on_anc_watch,
        debounce_sec=0.04,
        poll_interval_sec=0.02,
        ignored_dir_names=explicit_ignored,
    )
    anc_watcher.start()
    try:
        atomic_write_bytes(anc_tracked_file, b"print_free = 1\n")
        check(anc_evt.wait(timeout=2.5), "Watcher under ancestor 'build/' failed to emit event")
        anc_seen = {p for batch in anc_batches for p in batch}
        check(anc_tracked_file in anc_seen, f"Expected main.py under ancestor 'build/': {anc_seen}")
        check(anc_tracked_file in anc_watcher.tracked_paths, "main.py missing from ancestor-build watcher tracked_paths")
    finally:
        anc_watcher.stop()


def _verify_sync_tree_pycache_and_private_dir_edges(tmp_root: Path) -> None:
    rb_dir = tmp_root / "sync_manifest_pycache_case"
    (rb_dir / "pkg" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (rb_dir / "pkg" / "__pycache__" / "mod.cpython-311.pyc").write_bytes(b"pyc")
    (rb_dir / "pkg" / ".tmp_stale").write_bytes(b"tmp")
    sync_tree_from_manifest(HostPath(rb_dir), {}, exists=False)
    check(not rb_dir.exists(), "sync_tree_from_manifest(exists=False) must remove __pycache__ and root")
    _verify_private_dir_and_manifest_sync_edges(tmp_root)


def _verify_private_dir_and_manifest_sync_edges(tmp_root: Path) -> None:
    priv_dir = tmp_root / "priv_acl_check"
    ensure_private_dir(HostPath(priv_dir))
    if not IS_WINDOWS:
        check((priv_dir.stat().st_mode & 0o777) == 0o700)
        sym_priv = tmp_root / "priv_symlink_escape"
        sym_hp = HostPath(sym_priv)
        sym_priv.symlink_to(priv_dir)
        expect_yscb_code(lambda: ensure_private_dir(sym_hp), ErrorCode.SECURITY_GATED)
        chmod_fail_dir = tmp_root / "priv_chmod_denied"
        with unittest.mock.patch("os.chmod", side_effect=PermissionError("simulated chmod denied")):
            expect_yscb_code(lambda: ensure_private_dir(HostPath(chmod_fail_dir)), ErrorCode.ACCESS_DENIED)
    file_collision = tmp_root / "priv_file_collision"
    file_collision.write_bytes(b"not-a-dir")
    expect_yscb_code(lambda: ensure_private_dir(HostPath(file_collision)), ErrorCode.ACCESS_DENIED)

    file_target = tmp_root / "sync_file_as_target"
    file_target.write_bytes(b"stale-file")
    sync_tree_from_manifest(HostPath(file_target), {}, exists=False)
    check(not file_target.exists(), "exists=False must unlink non-directory target collision")

    assert_raises_val_error(
        lambda: sync_tree_from_manifest(
            HostPath(tmp_root / "sync_conflict_dir"),
            {"a": b"manifest-payload", "a/b": b"manifest-payload"},
            exists=True,
        )
    )

    live_sync = tmp_root / "sync_live_exists"
    (live_sync / "stale_sub").mkdir(parents=True, exist_ok=True)
    (live_sync / "stale_sub" / "old.txt").write_bytes(b"old")
    (live_sync / "stale_sub" / ".stale.tmp_4242_0123456789ab").write_bytes(b"orphan_in_stale")
    inflight_name = ".config.project.json.tmp_4242_0123456789ab"
    (live_sync / inflight_name).write_bytes(b"inflight")
    (live_sync / ".tmp_stray_orphan").write_bytes(b"orphan")
    if not IS_WINDOWS:
        os.mkfifo(str(live_sync / "stale_pipe.fifo"))
    sync_tree_from_manifest(HostPath(live_sync), {"kept/data.bin": b"manifest-payload"}, exists=True, private_mode=False)
    check((live_sync / "kept" / "data.bin").read_bytes() == b"manifest-payload")
    check(not (live_sync / "stale_sub").exists() and not (live_sync / ".tmp_stray_orphan").exists())
    check((live_sync / inflight_name).is_file())
    if not IS_WINDOWS:
        check(not (live_sync / "stale_pipe.fifo").exists())

    priv_sync = tmp_root / "sync_priv_exists"
    priv_sync.mkdir(parents=True, exist_ok=True)
    (priv_sync / inflight_name).write_bytes(b"secret")
    sync_tree_from_manifest(HostPath(priv_sync), {"sec.bin": b"manifest-payload"}, exists=True, private_mode=True)
    check(not (priv_sync / inflight_name).exists() and (priv_sync / "sec.bin").read_bytes() == b"manifest-payload")


def _verify_filelock_displaced_inode_and_nested_watch_roots(tmp_root: Path) -> None:
    # Verify FileLock displaced unlinked lock inode reopen on POSIX and downgrade_to_shared transition
    lk_tmp_dir = tmp_root / "yscb_lock_inode"
    lk_tmp_dir.mkdir(parents=True, exist_ok=True)
    lk_root = HostPath(lk_tmp_dir)
    lk_file = lk_root.join("displaced.lock")
    lock_a = FileLock(lk_file, allow_transitions=True)
    lock_b = FileLock(lk_file, allow_transitions=True)
    lock_c = FileLock(lk_file, allow_transitions=True)
    lock_a.acquire(shared=False, timeout_sec=2.0)
    try:
        lock_a.downgrade_to_shared()
        check(lock_a.is_shared, "FileLock.downgrade_to_shared must transition to shared mode")
        lock_b.acquire(shared=True, timeout_sec=2.0)
        lock_b.release()
    finally:
        lock_a.release()
    if not IS_WINDOWS:
        holder_a = FileLock(lk_file, allow_transitions=False)
        holder_a.acquire(timeout_sec=2.0)
        unlinked_while_held = threading.Event()
        b_acquired_evt = threading.Event()
        b_errors: list[BaseException] = []

        def _contend_after_unlink() -> None:
            try:
                unlinked_while_held.wait(timeout=5.0)
                lock_c.acquire(timeout_sec=3.0)
                b_acquired_evt.set()
            except BaseException as exc_b:
                b_errors.append(exc_b)

        t_contend = threading.Thread(target=_contend_after_unlink)
        t_contend.start()
        os.unlink(str(lk_file))
        unlinked_while_held.set()
        time.sleep(0.05)
        holder_a.release()
        t_contend.join(timeout=5.0)
        try:
            check(not b_errors and b_acquired_evt.is_set(), f"Waiter failed after lock unlink: {b_errors}")
            lock_d = FileLock(lk_file, allow_transitions=False)
            contended_timeout = False
            try:
                lock_d.acquire(timeout_sec=0.05)
            except YscbError:
                contended_timeout = True
            finally:
                lock_d.release()
            check(contended_timeout, "Displaced lock waiter must lock freshly recreated path inode rather than orphan inode")
        finally:
            lock_c.release()

    # Verify PollingDirectoryWatcher re-entrant stop() + resync_paths() inside on_changed without deadlock
    w_dir = lk_tmp_dir / "watch_reentrant"
    w_dir.mkdir(parents=True, exist_ok=True)
    (w_dir / "seed.txt").write_text("v0", encoding="utf-8")
    cb_done_evt = threading.Event()
    watcher_holder: list[PollingDirectoryWatcher] = []

    def _reentrant_cb(_changed: tuple[HostPath, ...]) -> None:
        w_inst = watcher_holder[0]
        w_inst.resync_paths((HostPath(w_dir / "seed.txt"),))
        w_inst.stop()
        cb_done_evt.set()

    w_obj = PollingDirectoryWatcher(
        (HostPath(w_dir),),
        _reentrant_cb,
        poll_interval_sec=0.05,
        debounce_sec=0.02,
    )
    watcher_holder.append(w_obj)
    w_obj.start()
    try:
        time.sleep(0.06)
        (w_dir / "seed.txt").write_text("v1", encoding="utf-8")
        check(cb_done_evt.wait(timeout=3.0), "PollingDirectoryWatcher deadlocked on stop()+resync_paths() inside callback")
    finally:
        w_obj.stop()
    _verify_case_only_watch_rename(lk_tmp_dir)


def _verify_case_only_watch_rename(lk_tmp_dir: Path) -> None:
    case_watch_dir = lk_tmp_dir / "case_watch_root"
    case_watch_dir.mkdir(parents=True, exist_ok=True)
    upper_file = case_watch_dir / "Readme.MD"
    upper_file.write_text("same_body", encoding="utf-8")
    orig_st_case = os.lstat(upper_file)
    case_events: list[tuple[str, ...]] = []
    case_evt_done = threading.Event()

    def _on_case_changed(batch: frozenset[HostPath]) -> None:
        case_events.append(tuple(sorted(str(p) for p in batch)))
        case_evt_done.set()

    orig_normcase = os.path.normcase
    with unittest.mock.patch("os.path.normcase", side_effect=lambda p: orig_normcase(p).lower()):
        cw = PollingDirectoryWatcher(
            [HostPath(case_watch_dir)],
            _on_case_changed,
            poll_interval_sec=0.03,
            debounce_sec=0.02,
        )
        cw.start()
        try:
            lower_file = case_watch_dir / "readme.md"
            os.rename(upper_file, lower_file)
            os.utime(lower_file, ns=(orig_st_case.st_atime_ns, orig_st_case.st_mtime_ns))
            check(
                case_evt_done.wait(timeout=3.0)
                and any(any(p.endswith("readme.md") for p in b) for b in case_events)
                and [p.path.name for p in cw.tracked_paths] == ["readme.md"],
                f"PollingDirectoryWatcher missed case-only rename with equal comparison_key: events={case_events}, tracked={cw.tracked_paths}",
            )
        finally:
            cw.stop()

        single_dir = case_watch_dir / "single_root_case"
        single_dir.mkdir(parents=True, exist_ok=True)
        single_upper = single_dir / "HostCfg.JSON"
        single_lower = single_dir / "hostcfg.json"
        single_upper.write_text("{}", encoding="utf-8")
        single_events: list[tuple[str, ...]] = []
        single_evt_done = threading.Event()

        def _on_single_case(batch_s: frozenset[HostPath]) -> None:
            single_events.append(tuple(sorted(str(p) for p in batch_s)))
            single_evt_done.set()

        if single_lower.exists():
            orig_st_single = os.lstat(single_upper)
            cw_single = PollingDirectoryWatcher(
                [HostPath(single_upper)],
                _on_single_case,
                poll_interval_sec=0.03,
                debounce_sec=0.02,
            )
            cw_single.start()
            try:
                os.rename(single_upper, single_lower)
                os.utime(single_lower, ns=(orig_st_single.st_atime_ns, orig_st_single.st_mtime_ns))
                check(
                    single_evt_done.wait(timeout=3.0)
                    and any(any(p.endswith("hostcfg.json") for p in b) for b in single_events)
                    and [p.path.name for p in cw_single.tracked_paths] == ["hostcfg.json"],
                    f"Single-file watch root missed case-only rename: events={single_events}, tracked={cw_single.tracked_paths}",
                )
            finally:
                cw_single.stop()
        else:
            os.link(single_upper, single_lower)
            renamed_active = [False]
            orig_hp_init_s = HostPath.__init__

            def _sim_win_single_init(self_hp: HostPath, raw_s: object) -> None:
                if renamed_active[0] and str(raw_s).endswith("HostCfg.JSON"):
                    orig_hp_init_s(self_hp, single_lower)
                    return
                orig_hp_init_s(self_hp, str(raw_s) if not isinstance(raw_s, (Path, HostPath)) else raw_s)

            with unittest.mock.patch.object(HostPath, "__init__", _sim_win_single_init):
                cw_single = PollingDirectoryWatcher(
                    [HostPath(single_upper)],
                    _on_single_case,
                    poll_interval_sec=0.03,
                    debounce_sec=0.02,
                )
                cw_single.start()
                try:
                    renamed_active[0] = True
                    check(
                        single_evt_done.wait(timeout=3.0)
                        and any(any(p.endswith("hostcfg.json") for p in b) for b in single_events)
                        and [p.path.name for p in cw_single.tracked_paths] == ["hostcfg.json"],
                        f"Single-file watch root missed case-only rename: events={single_events}, tracked={cw_single.tracked_paths}",
                    )
                finally:
                    cw_single.stop()


def _verify_watcher_dir_pruner(base_root: Path) -> None:

    # 1. PollingDirectoryWatcher has zero hardcoded default ignored dirs; pruning is 100% caller/space dir_pruner driven
    w_root = base_root / "watcher_pruner_test"
    (w_root / "packages").mkdir(parents=True, exist_ok=True)
    (w_root / "bin").mkdir(parents=True, exist_ok=True)
    (w_root / "obj").mkdir(parents=True, exist_ok=True)
    (w_root / "src").mkdir(parents=True, exist_ok=True)
    pkg_file = HostPath(w_root / "packages" / "mod.ts")
    bin_file = HostPath(w_root / "bin" / "app.dll")
    obj_file = HostPath(w_root / "obj" / "tmp.o")
    src_file = HostPath(w_root / "src" / "app.cs")
    atomic_write_bytes(pkg_file, b"export const x = 1;")
    atomic_write_bytes(bin_file, b"dll")
    atomic_write_bytes(obj_file, b"obj")
    atomic_write_bytes(src_file, b"class A {}")

    raw_watcher = PollingDirectoryWatcher(
        (HostPath(w_root),),
        lambda _paths: None,
        debounce_sec=0.05,
        poll_interval_sec=0.05,
    )
    raw_watcher.start()
    try:
        raw_tracked = raw_watcher.tracked_paths
        check(pkg_file in raw_tracked, f"packages/ must not be hidden-pruned by default: {raw_tracked}")
        check(bin_file in raw_tracked, f"bin/ must not be hidden-pruned by default: {raw_tracked}")
    finally:
        raw_watcher.stop()

    pruned_dirs_norm = {
        os.path.normcase(str(w_root / "bin")).rstrip("/\\"),
        os.path.normcase(str(w_root / "obj")).rstrip("/\\"),
    }
    scanned_dirs: list[str] = []
    orig_scandir = os.scandir

    def _spy_scandir(path: object):
        scanned_dirs.append(os.path.normcase(str(path)).rstrip("/\\"))
        return orig_scandir(str(path))

    watcher = PollingDirectoryWatcher(
        (HostPath(w_root),),
        lambda _paths: None,
        debounce_sec=0.05,
        poll_interval_sec=0.05,
        dir_pruner=lambda raw_d: os.path.normcase(raw_d).rstrip("/\\") in pruned_dirs_norm,
    )
    with unittest.mock.patch("core.filesystem.fs.atomic.os.scandir", side_effect=_spy_scandir):
        watcher.start()
        try:
            tracked = watcher.tracked_paths
            check(src_file in tracked, f"Expected src/app.cs tracked: {tracked}")
            check(pkg_file in tracked, f"Expected packages/mod.ts tracked: {tracked}")
            check(bin_file not in tracked, f"Pruned bin/ leaked into tracked: {tracked}")
            check(obj_file not in tracked, f"Pruned obj/ leaked into tracked: {tracked}")
            for pd in pruned_dirs_norm:
                check(pd not in scanned_dirs, f"os.scandir descended into pruned dir {pd}: {scanned_dirs}")
        finally:
            watcher.stop()



def _verify_robust_rmtree_nofollow(base_root: Path) -> None:
    # 2. robust_rmtree_nofollow: missing, readonly tree, and symlink no-follow guarantees
    missing_p = base_root / "rmtree_missing_dir"
    robust_rmtree_nofollow(missing_p, ignore_missing=True)
    missing_raised = False
    try:
        robust_rmtree_nofollow(missing_p, ignore_missing=False)
    except FileNotFoundError:
        missing_raised = True
    check(missing_raised, "robust_rmtree_nofollow(ignore_missing=False) must raise FileNotFoundError")
    assert_raises_val_error(lambda: robust_rmtree_nofollow(missing_p, max_retries=0))
    assert_raises_val_error(lambda: robust_rmtree_nofollow(missing_p, ignore_missing="yes"))  # type: ignore[arg-type]

    ro_tree = base_root / "rmtree_ro_tree"
    ro_sub = ro_tree / "nested" / "deep"
    ro_sub.mkdir(parents=True, exist_ok=True)
    ro_file = ro_sub / "locked.txt"
    ro_file.write_text("readonly-content", encoding="utf-8")
    os.chmod(ro_file, _stat.S_IREAD)
    if not IS_WINDOWS:
        os.chmod(ro_sub, _stat.S_IRUSR | _stat.S_IXUSR)
    robust_rmtree_nofollow(ro_tree)
    check(not ro_tree.exists(), "robust_rmtree_nofollow must remove read-only nested directory tree")

    ext_victim = base_root / "rmtree_external_victim"
    ext_victim.mkdir(parents=True, exist_ok=True)
    victim_file = ext_victim / "precious.txt"
    victim_file.write_text("keep-me", encoding="utf-8")
    sym_tree = base_root / "rmtree_sym_tree"
    sym_tree.mkdir(parents=True, exist_ok=True)
    nested_link = sym_tree / "link_to_victim"
    top_link = base_root / "rmtree_top_link"
    sym_created = _try_create_symlink_or_junction(nested_link, ext_victim, is_dir=True) and _try_create_symlink_or_junction(
        top_link, ext_victim, is_dir=True
    )
    if sym_created:
        check(is_path_symlink_or_reparse(nested_link) is True, "Real symlink path must return True")
        robust_rmtree_nofollow(sym_tree)
        check(not os.path.lexists(str(sym_tree)), "sym_tree must be removed")
        check(victim_file.read_text(encoding="utf-8") == "keep-me", "Nested symlink target must remain intact")
        robust_rmtree_nofollow(top_link)
        check(not os.path.lexists(str(top_link)), "Top-level symlink must be unlinked")
        check(victim_file.read_text(encoding="utf-8") == "keep-me", "Top-level symlink target must remain intact")



class TestFs(LogicalTestFixture):
    """Unit tests for core.filesystem.fs."""

    def test_filesystem_fs(self) -> None:
        _verify_filesystem_fs(self.temp_dir)

    def test_sync_tree_pycache_and_private_dir_edges(self) -> None:
        _verify_sync_tree_pycache_and_private_dir_edges(self.temp_dir)

    def test_filelock_displaced_inode_and_nested_watch_roots(self) -> None:
        _verify_filelock_displaced_inode_and_nested_watch_roots(self.temp_dir)

    def test_watcher_dir_pruner(self) -> None:
        _verify_watcher_dir_pruner(self.temp_dir)

    def test_robust_rmtree_nofollow(self) -> None:
        _verify_robust_rmtree_nofollow(self.temp_dir)

    def test_nested_ignored_subroot_watch_and_zero_debounce(self) -> None:
        w_base = self.temp_dir / "nested_ignored_subroot_watch"
        sub_kept = w_base / "build" / "special"
        sub_kept.mkdir(parents=True, exist_ok=True)
        kept_f = sub_kept / "asset.txt"
        kept_f.write_text("v1", encoding="utf-8")
        changes: list[frozenset[HostPath]] = []
        watcher = PollingDirectoryWatcher(
            (HostPath(w_base), HostPath(sub_kept)),
            changes.append,
            debounce_sec=0.02,
            poll_interval_sec=0.02,
        )
        watcher.start()
        try:
            resync_diff = watcher.resync_paths((HostPath(w_base),))
            check(
                HostPath(kept_f) not in resync_diff and HostPath(kept_f) in watcher.tracked_paths,
                f"Nested watched root under ignored 'build/' must not be falsely evicted on resync: {resync_diff}",
            )
        finally:
            watcher.stop()

        w_file_sub = w_base / "dist" / "bundle.js"
        w_dir_sub = w_base / "dist" / "assets"
        w_dir_sub.mkdir(parents=True, exist_ok=True)
        w_file_sub.write_text("console.log(1);", encoding="utf-8")
        (w_dir_sub / "logo.svg").write_text("<svg/>", encoding="utf-8")
        watcher2 = PollingDirectoryWatcher(
            (HostPath(w_base), HostPath(w_dir_sub), HostPath(w_file_sub)),
            changes.append,
            debounce_sec=0.02,
            poll_interval_sec=0.02,
        )
        watcher2.start()
        try:
            diff_root = watcher2.resync_paths((HostPath(w_base),))
            check(
                HostPath(w_file_sub) not in diff_root and HostPath(w_file_sub) in watcher2.tracked_paths,
                f"Regular-file watched sub-root under ignored dir must remain tracked: {diff_root}",
            )
            added_asset = w_dir_sub / "icon.svg"
            added_asset.write_text("<svg/>", encoding="utf-8")
            diff_inter = watcher2.resync_paths((HostPath(w_base / "dist"),))
            check(
                HostPath(added_asset) in diff_inter
                and HostPath(w_file_sub) in watcher2.tracked_paths
                and HostPath(w_dir_sub / "logo.svg") in watcher2.tracked_paths,
                f"Resyncing intermediate ignored dir must discover nested sub-roots without false eviction: {diff_inter}",
            )
        finally:
            watcher2.stop()

        zero_deb_root = self.temp_dir / "watcher_zero_debounce"
        zero_deb_root.mkdir(parents=True, exist_ok=True)
        zero_deb_hits: list[frozenset[HostPath]] = []
        zero_watcher = PollingDirectoryWatcher(
            (HostPath(zero_deb_root),),
            zero_deb_hits.append,
            debounce_sec=0.0,
            poll_interval_sec=0.01,
        )
        zero_watcher.start()
        try:
            zf = zero_deb_root / "instant.txt"
            zf.write_text("ok", encoding="utf-8")
            deadline_zw = time.monotonic() + 1.5
            while not zero_deb_hits and time.monotonic() < deadline_zw:
                time.sleep(0.01)
            check(bool(zero_deb_hits), "PollingDirectoryWatcher with debounce_sec=0.0 failed to emit change")
        finally:
            zero_watcher.stop()

    def test_filelock_upgrade_cancel_and_atomic_stream_boundaries(self) -> None:
        base_hp = HostPath(self.temp_dir / "et_fs_01")
        base_hp.path.mkdir(parents=True, exist_ok=True)
        lk_path = base_hp.join("upgrade.lock")

        # 1. Dual shared holders attempting concurrent upgrade_to_exclusive trigger .upg gate ILLEGAL_LOCK_REENTRANCY
        lk1 = FileLock(lk_path, allow_transitions=True)
        lk2 = FileLock(lk_path, allow_transitions=True)
        lk1.acquire(shared=True, timeout_sec=2.0)
        lk2.acquire(shared=True, timeout_sec=2.0)
        t1_err: list[BaseException] = []
        t1_started = threading.Event()

        def _upgrade_one() -> None:
            t1_started.set()
            try:
                lk1.upgrade_to_exclusive(timeout_sec=1.5)
            except BaseException as exc:
                t1_err.append(exc)

        thr_up = threading.Thread(target=_upgrade_one)
        thr_up.start()
        t1_started.wait(timeout=2.0)
        time.sleep(0.06)
        try:
            expect_yscb_code(lambda: lk2.upgrade_to_exclusive(timeout_sec=1.0), ErrorCode.ILLEGAL_LOCK_REENTRANCY)
        finally:
            lk2.release()
            thr_up.join(timeout=3.0)
            lk1.release()
        check(not t1_err, f"First upgrader should succeed once peer shared holder releases: {t1_err}")

        # 2. acquire() wait cancellation raises TaskCancelledException & cross-thread release() clears held state
        cancel_lk_path = base_hp.join("cancel.lock")
        holder = FileLock(cancel_lk_path)
        waiter = FileLock(cancel_lk_path)
        holder.acquire(shared=False, timeout_sec=2.0)
        tok = CancellationToken()
        cancel_timer = threading.Timer(0.05, lambda: tok.cancel(reason="abort_wait"))
        cancel_timer.start()
        try:
            with self.assertRaises(TaskCancelledException):
                waiter.acquire(shared=False, blocking=True, timeout_sec=3.0, cancel_token=tok)
        finally:
            cancel_timer.cancel()
            waiter.release()
        rel_thr = threading.Thread(target=holder.release)
        rel_thr.start()
        rel_thr.join(timeout=2.0)
        check(not holder.is_acquired, "Cross-thread release() must unlock FileLock cleanly")

        # 3. atomic_write_stream, read_nofollow_regular_bytes(max_bytes), resolve_contained_child_dir, try_acquire_contained_lock
        stream_target = base_hp.join("stream_out.bin")
        written = atomic_write_stream(stream_target, (b"ab", b"cde"))
        check(written == 5 and read_nofollow_regular_bytes(str(stream_target), max_bytes=16) == b"abcde")
        check(read_nofollow_regular_bytes(str(stream_target), max_bytes=4) is None, "Exceeding max_bytes must return None")
        assert_raises_val_error(lambda: atomic_write_stream(stream_target, ("bad-str",)))  # type: ignore[arg-type]

        (base_hp.path / "nested_sub").mkdir(parents=True, exist_ok=True)
        child_dir = resolve_contained_child_dir(base_hp, expected_name="nested_sub")
        check(child_dir == base_hp.join("nested_sub"))
        check(resolve_contained_child_dir(base_hp, expected_name="../escape") is None)
        held_lk = try_acquire_contained_lock(base_hp, "locks", "a.lock", shared=False)
        check(held_lk is not None and held_lk.is_acquired)
        if held_lk is not None:
            try:
                check(try_acquire_contained_lock(base_hp, "locks", "a.lock", shared=False) is None)
            finally:
                held_lk.release()
        check(try_acquire_contained_lock(base_hp, "..", "escape.lock", shared=False) is None)
