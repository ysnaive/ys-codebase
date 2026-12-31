"""Unit tests for core.filesystem.storage (ModuleDatabase, WAL MVCC, migrations, BlobVault, error classification)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time

from dev.testing import LogicalTestFixture

from core.filesystem.storage import (
    BlobVault,
    ModuleDatabase,
    SchemaMigration,
    StorageOpenOptions,
    WriteTransaction,
)
from core.filesystem.vfs import (
    MemoryVfsProvider,
    MountRule,
    ReadonlyPolicy,
    UriMountTable,
    VfsCapabilities,
    VfsEchoGuard,
    VfsHub,
    build_standard_mount_rules,
)
from core.foundation import (
    CancellationToken,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    SemanticUri,
    SnapshotGen,
    TaskCancelledException,
    YscbError,
)
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code
from test_vfs import _provision_vfs_hub


def _migrate_v3_backfill(tx: WriteTransaction) -> None:
    tx.execute("UPDATE items SET label = label || '_v3'")


def _verify_storage_gatekeeping_wal_mvcc_migrations_and_vault(suite_root: Path) -> None:
    ws_stg = suite_root / "storage_suite"
    mem_prov = MemoryVfsProvider("mem")
    mem_rule = MountRule(
        scheme="mem",
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE,
    )
    fx_stg = _provision_vfs_hub(
        ws_stg,
        with_project=True,
        extra_rules=(mem_rule,),
        providers={"mem": mem_prov},
    )
    mod_idx_vfs = fx_stg.hub.for_module(ModuleId("kdb"))

    for illegal_uri in (
        "cache://@/illegal.db",
        "storage://@/illegal.db",
        "config.local://@/illegal.db",
        "project://illegal.db",
        "mem://kdb/illegal.db",
        "storage.local://other-mod/illegal.db",
    ):
        expect_yscb_code(lambda u=illegal_uri: ModuleDatabase(mod_idx_vfs, u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=illegal_uri: BlobVault(mod_idx_vfs, u), ErrorCode.ACCESS_DENIED)

    mig_step_one = SchemaMigration(
        version=1,
        description="Create items table",
        sql_statements=("CREATE TABLE items (item_id INTEGER PRIMARY KEY, label TEXT NOT NULL)",),
    )
    mig_step_two = SchemaMigration(
        version=2,
        description="Add score column",
        sql_statements=("ALTER TABLE items ADD COLUMN score INTEGER NOT NULL DEFAULT 0",),
    )
    mig_step_three = SchemaMigration(
        version=3,
        description="Backfill v3 suffix",
        migrate_fn=_migrate_v3_backfill,
    )

    db_uri = "storage.local://@/index.db"
    with ModuleDatabase(
        mod_idx_vfs,
        db_uri,
        migrations=(mig_step_one, mig_step_two),
        options=StorageOpenOptions(busy_timeout_ms=5000, wal_autocheckpoint_pages=500, read_only_pool_size=4),
    ) as db_v2:
        check(db_v2.schema_version == 2 and db_v2.committed_gen() == SnapshotGen(0))
        with db_v2.write_transaction() as tx_seed:
            tx_seed.executemany(
                "INSERT INTO items (item_id, label, score) VALUES (?, ?, ?)",
                [(idx, f"seed_{idx}", idx) for idx in range(1, 101)],
            )
            tx_seed.set_watermark("upstream_space", "gen_1")
            bumped = tx_seed.mark_generation_bumped()
            check(bumped == SnapshotGen(1))
        check(db_v2.committed_gen() == SnapshotGen(1) and db_v2.get_watermark("upstream_space") == "gen_1")

    with ModuleDatabase(
        mod_idx_vfs,
        db_uri,
        migrations=(mig_step_one, mig_step_two, mig_step_three),
        options=StorageOpenOptions(read_only_pool_size=4),
    ) as db_v3:
        check(db_v3.schema_version == 3 and db_v3.verify_integrity())
        with db_v3.read_snapshot() as snap_check:
            sample_row = snap_check.query_one("SELECT label FROM items WHERE item_id = ?", (1,))
            check(sample_row == ("seed_1_v3",), f"Migration v3 callback drift: {sample_row!r}")
            check(snap_check.list_watermarks() == {"upstream_space": "gen_1"})

        writer_entered = threading.Event()
        release_writer = threading.Event()
        reader_start_barrier = threading.Barrier(4)
        writer_errors: list[BaseException] = []
        reader_errors: list[BaseException] = []

        def _bg_long_writer() -> None:
            try:
                with db_v3.write_transaction() as tx_bg:
                    tx_bg.executemany(
                        "INSERT INTO items (item_id, label, score) VALUES (?, ?, ?)",
                        [(100 + idx, f"bulk_{idx}", idx) for idx in range(1, 1001)],
                    )
                    tx_bg.set_watermark("upstream_space", "gen_2")
                    tx_bg.mark_generation_bumped()
                    writer_entered.set()
                    check(release_writer.wait(timeout=10.0), "Timed out waiting for foreground readers")
            except BaseException as exc:
                writer_errors.append(exc)
                writer_entered.set()

        def _fg_snapshot_reader() -> None:
            try:
                reader_start_barrier.wait(timeout=5.0)
                for _ in range(20):
                    with db_v3.read_snapshot() as fg_snap:
                        fg_gen = fg_snap.committed_gen()
                        cnt_row = fg_snap.query_one("SELECT COUNT(*) FROM items")
                        wm_val = fg_snap.get_watermark("upstream_space")
                        check(fg_gen == SnapshotGen(1), f"Dirty generation read during active tx: {fg_gen}")
                        check(cnt_row == (100,), f"Dirty row count read during active tx: {cnt_row}")
                        check(wm_val == "gen_1", f"Dirty watermark read during active tx: {wm_val}")
            except BaseException as exc:
                reader_errors.append(exc)

        writer_thr = threading.Thread(target=_bg_long_writer, name="test-stg-writer")
        writer_thr.start()
        check(writer_entered.wait(timeout=5.0), "Background WriteTransaction failed to start")

        fg_threads = [
            threading.Thread(target=_fg_snapshot_reader, name=f"test-stg-reader-{idx}")
            for idx in range(4)
        ]
        for thr in fg_threads:
            thr.start()
        for thr in fg_threads:
            thr.join(timeout=8.0)
            check(not thr.is_alive(), "Foreground reader thread hung during WAL write")

        release_writer.set()
        writer_thr.join(timeout=8.0)
        check(not writer_thr.is_alive(), "Background writer thread hung on commit")
        check(not writer_errors, lambda: f"Writer error: {writer_errors}")
        check(not reader_errors, lambda: f"Reader error: {reader_errors}")

        with db_v3.read_snapshot() as post_snap:
            check(post_snap.committed_gen() == SnapshotGen(2))
            check(post_snap.query_one("SELECT COUNT(*) FROM items") == (1100,))
            streamed_count = sum(1 for _ in post_snap.iter_rows("SELECT item_id FROM items", batch_size=128))
            check(streamed_count == 1100)

        serial_barrier = threading.Barrier(2)
        serial_errors: list[BaseException] = []

        def _contended_writer(offset_base: int) -> None:
            try:
                serial_barrier.wait(timeout=5.0)
                with db_v3.write_transaction() as tx_c:
                    cur_max_row = tx_c.query_one("SELECT MAX(score) FROM items")
                    cur_max = int(cur_max_row[0] or 0) if cur_max_row is not None else 0
                    tx_c.execute(
                        "INSERT INTO items (item_id, label, score) VALUES (?, ?, ?)",
                        (offset_base, f"contended_{offset_base}", cur_max + 1),
                    )
                    tx_c.mark_generation_bumped()
            except BaseException as exc:
                serial_errors.append(exc)

        contend_a = threading.Thread(target=_contended_writer, args=(5001,))
        contend_b = threading.Thread(target=_contended_writer, args=(5002,))
        contend_a.start()
        contend_b.start()
        contend_a.join(timeout=8.0)
        contend_b.join(timeout=8.0)
        check(not serial_errors, lambda: f"BEGIN IMMEDIATE contention failed: {serial_errors}")
        check(db_v3.committed_gen() == SnapshotGen(4))

        cancel_tok = CancellationToken()
        caught_cancel = False
        try:
            with db_v3.write_transaction(cancel_token=cancel_tok) as tx_abort:
                tx_abort.execute("INSERT INTO items (item_id, label, score) VALUES (?, ?, ?)", (9999, "aborted", 1))
                tx_abort.mark_generation_bumped()
                cancel_tok.cancel(reason="abort_before_commit")
        except TaskCancelledException:
            caught_cancel = True
        check(caught_cancel, "Expected TaskCancelledException when cancel_token triggers before commit")
        check(db_v3.committed_gen() == SnapshotGen(4), "Rolled-back cancelled tx must not bump generation")
        with db_v3.read_snapshot() as after_abort_snap:
            check(after_abort_snap.query_one("SELECT 1 FROM items WHERE item_id = ?", (9999,)) is None)

        _ = db_v3.checkpoint(truncate=True)

    check(db_v3.is_closed)

    expect_yscb_code(
        lambda: ModuleDatabase(mod_idx_vfs, db_uri, migrations=(mig_step_one,)),
        ErrorCode.SCHEMA_MIGRATION_ERROR,
    )

    corrupt_uri = "storage.local://@/corrupt.db"
    mod_idx_vfs.write_bytes(corrupt_uri, b"not_a_valid_sqlite3_header_payload_at_all" * 4)
    expect_yscb_code(
        lambda: ModuleDatabase(mod_idx_vfs, corrupt_uri, migrations=(mig_step_one,)),
        ErrorCode.STORAGE_CORRUPT,
    )
    if os.name != "nt":
        stg_mod_dir = mod_idx_vfs.try_get_physical_path("storage.local://@/")
        if stg_mod_dir is not None:
            fifo_db_path = stg_mod_dir.path / "fifo_trap.db"
            os.mkfifo(fifo_db_path, 0o400)
            try:
                expect_yscb_code(
                    lambda: ModuleDatabase(mod_idx_vfs, "storage.local://@/fifo_trap.db", migrations=(mig_step_one,)),
                    ErrorCode.ACCESS_DENIED,
                )
            finally:
                fifo_db_path.unlink(missing_ok=True)
            wal_victim = ws_stg / "external_wal_victim.bin"
            wal_victim.write_bytes(b"victim")
            wal_sym = stg_mod_dir.path / "index.db-wal"
            os.symlink(wal_victim, wal_sym)
            try:
                expect_yscb_code(
                    lambda: ModuleDatabase(mod_idx_vfs, db_uri, migrations=(mig_step_one, mig_step_two, mig_step_three)),
                    ErrorCode.ACCESS_DENIED,
                )
            finally:
                wal_sym.unlink(missing_ok=True)

    bad_sql_mig = SchemaMigration(
        version=1,
        description="broken_sql",
        sql_statements=("CREATE TABLE broken_syntax (id INT PRIMARY KEY,,);",),
    )
    expect_yscb_code(
        lambda: ModuleDatabase(mod_idx_vfs, "storage.local://@/bad_mig.db", migrations=(bad_sql_mig,)),
        ErrorCode.SCHEMA_MIGRATION_ERROR,
    )

    with ModuleDatabase(mod_idx_vfs, "storage.local://@/drain_close.db", migrations=(mig_step_one,)) as drain_db:
        with drain_db.read_snapshot() as _reentrant_snap:
            expect_yscb_code(drain_db.close, ErrorCode.ILLEGAL_LOCK_REENTRANCY)
            expect_yscb_code(
                lambda: drain_db.write_transaction().__enter__(),
                ErrorCode.ILLEGAL_LOCK_REENTRANCY,
            )
            expect_yscb_code(drain_db.checkpoint, ErrorCode.ILLEGAL_LOCK_REENTRANCY)
        snap_entered = threading.Event()
        allow_snap_exit = threading.Event()
        close_done = threading.Event()

        def _hold_reader() -> None:
            with drain_db.read_snapshot() as held_r:
                _ = held_r.committed_gen()
                snap_entered.set()
                check(allow_snap_exit.wait(timeout=5.0), "Reader release timed out")

        r_thr = threading.Thread(target=_hold_reader, name="test-drain-reader")
        r_thr.start()
        check(snap_entered.wait(timeout=5.0), "Reader did not enter snapshot")

        def _closer() -> None:
            drain_db.close()
            close_done.set()

        c_thr = threading.Thread(target=_closer, name="test-drain-closer")
        c_thr.start()
        check(not close_done.wait(timeout=0.05), "close() returned before active SnapshotReader exited")
        allow_snap_exit.set()
        r_thr.join(timeout=5.0)
        c_thr.join(timeout=5.0)
        check(close_done.is_set() and drain_db.is_closed, "close() failed to finish after reader drained")

    surrogate_uri = "storage.local://@/bad_surrogate.json"
    mod_idx_vfs.write_bytes(surrogate_uri, b'{"bad": "\\ud800"}')
    assert_raises_val_error(lambda: mod_idx_vfs.read_json(surrogate_uri))
    ok_deep_json = "[" * 128 + "1" + "]" * 128
    ok_deep_uri = "storage.local://@/ok_deep_array.json"
    mod_idx_vfs.write_bytes(ok_deep_uri, ok_deep_json.encode("utf-8"))
    check(isinstance(mod_idx_vfs.read_json(ok_deep_uri), list))
    deep_json = "[" * 129 + "1" + "]" * 129
    deep_uri = "storage.local://@/deep_array.json"
    mod_idx_vfs.write_bytes(deep_uri, deep_json.encode("utf-8"))
    assert_raises_val_error(lambda: mod_idx_vfs.read_json(deep_uri))

    vault = BlobVault(mod_idx_vfs, "storage.local://@/blobs")
    check(vault.root_uri == SemanticUri.parse("storage.local://kdb/blobs"))
    blob_payload = b"vector_payload_" * 1024
    ref_primary = vault.put_content_addressed(blob_payload)
    ref_duplicate = vault.put_content_addressed(blob_payload)
    check(ref_primary == ref_duplicate and vault.exists(ref_primary))
    check(vault.get_bytes(ref_primary) == blob_payload)
    fh_opt = vault.open_read(ref_primary)
    check(fh_opt is not None)
    if fh_opt is not None:
        with fh_opt as fh:
            check(fh.read(15) == b"vector_payload_")

    orphan_ref = vault.put_content_addressed(b"orphan_blob_bytes")
    keyed_ref = vault.put_keyed("snapshots/meta.bin", b"keyed_payload")
    vault_phys = mod_idx_vfs.try_get_physical_path("storage.local://@/blobs")
    check(vault_phys is not None)
    if vault_phys is not None:
        staging_probe = vault_phys.path / ".tmp_999_abcdef012345"
        staging_probe.write_bytes(b"in_flight_atomic_write")
        gc_removed = vault.gc_unreferenced(frozenset({ref_primary}))
        check(gc_removed == 2, f"Expected 2 unreferenced blobs collected, got {gc_removed}")
        check(vault.exists(ref_primary) and not vault.exists(orphan_ref) and not vault.exists(keyed_ref))
        check(staging_probe.is_file(), "gc_unreferenced must skip transient .tmp_* staging files")
        staging_probe.unlink()
    check(vault.delete(ref_primary) and not vault.exists(ref_primary))

    storage_local_dir = fx_stg.yscb_root.path / "storage.local"
    shutil.rmtree(storage_local_dir)
    check(not storage_local_dir.exists(), "Closed ModuleDatabase and BlobVault must release all OS file handles")


def _verify_covering_mounts_open_read_and_local_isolation(suite_root: Path) -> None:
    sec_root = suite_root / "covering_isolation_suite"
    sec_host = sec_root / "repo"
    sec_yscb = sec_host / ".yscb"
    sec_host.mkdir(parents=True, exist_ok=True)
    sec_yscb.mkdir(parents=True, exist_ok=True)

    ro_plans_rule = MountRule(
        scheme="ro.plans",
        target_uri=SemanticUri.parse("project://plans"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    ro_masked_rule = MountRule(
        scheme="ro.masked",
        target_uri=SemanticUri.parse("project://masked_ro"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE,
    )
    foreign_cfg_alias = MountRule(
        scheme="foreign.cfg",
        target_uri=SemanticUri.parse("config.local://mod-b"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    foreign_stg_alias = MountRule(
        scheme="foreign.stg",
        target_uri=SemanticUri.parse("storage.local://mod-b"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    mem_rule = MountRule(
        scheme="mem",
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE,
    )
    mt = UriMountTable(
        build_standard_mount_rules(
            HostPath(sec_host),
            HostPath(sec_yscb),
            project_root=HostPath(sec_host),
            extra_rules=(ro_plans_rule, ro_masked_rule, foreign_cfg_alias, foreign_stg_alias, mem_rule),
        ),
        providers={"mem": MemoryVfsProvider("mem")},
    )
    hub = VfsHub(mt)
    kern = hub.for_kernel()
    mod_a = hub.for_module(ModuleId("mod-a"))
    mod_b = hub.for_module(ModuleId("mod-b"))

    yscb_py_covers = {sch for sch, _ in mt.iter_covering_mounts(HostPath(sec_host / "yscb.py"))}
    check({"project", "yscb.host"}.issubset(yscb_py_covers), f"Missing colocated covering mounts: {yscb_py_covers}")
    plan_covers = {sch for sch, _ in mt.iter_covering_mounts(HostPath(sec_host / "plans" / "secret.md"))}
    check({"project", "yscb.host", "ro.plans"}.issubset(plan_covers), f"Missing alias covering mount: {plan_covers}")
    masked_covers = {sch for sch, _ in mt.iter_covering_mounts(HostPath(sec_host / "masked_ro" / "doc.txt"))}
    check({"project", "ro.masked"}.issubset(masked_covers), f"Missing masked alias covering mount: {masked_covers}")

    for ctrl_rel in ("yscb.py", "yscb.config.json", "yscb.config.local.json", ".gitignore", ".git/config"):
        kern.write_text(f"project://{ctrl_rel}", f"kernel_{ctrl_rel}\n")
        check(not mod_a.can_write(f"project://{ctrl_rel}"), f"Control file {ctrl_rel} must not report writable")
        expect_yscb_code(lambda r=ctrl_rel: mod_a.write_text(f"project://{r}", "tamper"), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda r=ctrl_rel: mod_a.delete(f"project://{r}"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.move("project://yscb.py", "project://stolen.py"), ErrorCode.ACCESS_DENIED)
    mod_a.write_text("project://app/main.py", "ok = 1\n")
    check(mod_a.read_text("project://app/main.py") == "ok = 1\n")

    kern.write_text("project://plans/secret.md", "locked_plan\n")
    kern.write_text("project://masked_ro/doc.txt", "locked_masked\n")
    check(not mod_a.can_write("project://plans/secret.md"))
    check(not mod_a.can_write("project://masked_ro/doc.txt"))
    expect_yscb_code(lambda: mod_a.write_text("project://plans/secret.md", "tamper"), ErrorCode.READONLY_VIOLATION)
    expect_yscb_code(lambda: mod_a.delete("project://plans/secret.md"), ErrorCode.READONLY_VIOLATION)
    expect_yscb_code(lambda: mod_a.write_text("project://masked_ro/doc.txt", "tamper"), ErrorCode.READONLY_VIOLATION)

    ro_proj_mt = UriMountTable(
        build_standard_mount_rules(
            HostPath(sec_host),
            HostPath(sec_yscb),
            project_root=HostPath(sec_host),
            extra_rules=(
                MountRule(
                    scheme="ro.proj",
                    target_uri=SemanticUri.parse("project://"),
                    capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
                ),
            ),
        )
    )
    ro_proj_mod = VfsHub(ro_proj_mt).for_module(ModuleId("mod-a"))
    check(not ro_proj_mod.can_write("project://blocked.txt"))
    expect_yscb_code(lambda: ro_proj_mod.write_text("project://blocked.txt", "nope"), ErrorCode.READONLY_VIOLATION)

    with mod_a.open_read("project://app/main.py") as phys_fh:
        check(phys_fh.read() == b"ok = 1\n", "ScopedVfs.open_read physical stream mismatch")
    kern.write_bytes("mem://stream/bin.dat", b"\x00\x01\x02")
    with mod_a.open_read("mem://stream/bin.dat") as mem_fh:
        check(mem_fh.read() == b"\x00\x01\x02", "ScopedVfs.open_read memory stream mismatch")
    missing_caught = False
    try:
        with mod_a.open_read("project://app/missing.py"):
            pass
    except FileNotFoundError:
        missing_caught = True
    check(missing_caught, "ScopedVfs.open_read on missing file must raise FileNotFoundError")
    dir_caught = False
    try:
        with mod_a.open_read("project://app"):
            pass
    except IsADirectoryError:
        dir_caught = True
    check(dir_caught, "ScopedVfs.open_read on directory must raise IsADirectoryError")

    mod_b.write_json("config.local://@/token.json", {"secret": "mod_b_only"})
    mod_b.write_bytes("storage.local://@/state.bin", b"private_b")
    mod_b.write_bytes("cache://@/entry.bin", b"cache_b")
    mod_a.write_json("config.local://@/own.json", {"owner": "mod_a"})
    mod_a.write_bytes("storage.local://@/own.bin", b"private_a")
    kern.write_text("module://mod-b/manifest.json", '{"id":"mod-b"}\n')
    kern.write_bytes("yscb.venv://bin/py", b"venv_bin")
    kern.write_bytes("snapshot://s1/meta.json", b"{}")
    kern.write_bytes("module.mirror://mod-b/pkg.zip", b"PK")
    kern.write_bytes("yscb://.temp/staging.tmp", b"tmp")

    check(mod_a.can_read("config.local://@/own.json") and mod_a.read_json("config.local://@/own.json") == {"owner": "mod_a"})
    with mod_a.open_read("storage.local://@/own.bin") as own_fh:
        check(own_fh.read() == b"private_a")
    check(mod_a.try_get_physical_path(SemanticUri("storage.local", "")) == HostPath(sec_yscb / "storage.local"))
    with ModuleDatabase(mod_a, "storage.local://@/own.db") as own_db:
        check(own_db.verify_integrity())

    for readable_uri, expected_bytes in (
        ("storage.local://mod-b/state.bin", b"private_b"),
        ("project://.yscb/storage.local/mod-b/state.bin", b"private_b"),
        ("foreign.stg://state.bin", b"private_b"),
        ("cache://mod-b/entry.bin", b"cache_b"),
        ("module://mod-b/manifest.json", b'{"id":"mod-b"}\n'),
        ("yscb.host://yscb.py", b"kernel_yscb.py\n"),
        ("yscb.host://yscb.config.json", b"kernel_yscb.config.json\n"),
        ("project://yscb.config.json", b"kernel_yscb.config.json\n"),
    ):
        check(mod_a.can_read(readable_uri), f"Same-workspace read-only URI must be readable: {readable_uri}")
        check(mod_a.read_bytes(readable_uri) == expected_bytes, f"Read mismatch for {readable_uri}")
        check(mod_a.exists(readable_uri) and mod_a.stat(readable_uri).exists, f"Stat/exists failed for {readable_uri}")
    check(any(str(u) == "storage.local://mod-b/state.bin" for u in mod_a.iter_entries("storage.local://", recursive=True)))
    for write_denied_uri in (
        "storage.local://mod-b/tamper.bin",
        "foreign.stg://tamper.bin",
        "yscb.host://yscb.py",
        "module://mod-b/manifest.json",
    ):
        check(not mod_a.can_write(write_denied_uri), f"Foreign/kernel URI must remain non-writable: {write_denied_uri}")
        expect_yscb_code(lambda u=write_denied_uri: mod_a.write_bytes(u, b"tamper"), ErrorCode.ACCESS_DENIED)

    for denied_uri in (
        "config.local://mod-b/token.json",
        "project://.yscb/config.local/mod-b/token.json",
        "foreign.cfg://token.json",
        "yscb.host://yscb.config.local.json",
        "project://yscb.config.local.json",
        "yscb://config.local/mod-b/token.json",
        "yscb://storage.local/mod-b/state.bin",
        "yscb.venv://bin/py",
        "project://.yscb/.venv/bin/py",
        "snapshot://s1/meta.json",
        "project://.yscb/.snapshots/s1/meta.json",
        "module.mirror://mod-b/pkg.zip",
        "project://.yscb/.mirror/mod-b/pkg.zip",
        "project://.yscb/.temp/staging.tmp",
    ):
        check(not mod_a.can_read(denied_uri), f"Protected secret/kernel URI must not report readable: {denied_uri}")
        expect_yscb_code(lambda u=denied_uri: mod_a.read_bytes(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.read_text(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.read_json(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.open_read(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.exists(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.stat(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=denied_uri: mod_a.try_get_physical_path(u), ErrorCode.ACCESS_DENIED)

    for forbidden_root in ("config.local://", "config.local://mod-b", "yscb://", "yscb.venv://", "snapshot://", "module.mirror://"):
        expect_yscb_code(lambda u=forbidden_root: list(mod_a.iter_entries(u, recursive=True)), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.try_get_physical_path("config.local://"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.try_get_physical_path("yscb://storage.local"), ErrorCode.ACCESS_DENIED)

    host_visible = {str(u) for u in mod_a.iter_entries("yscb.host://", recursive=True)}
    check(
        not any(
            s in item
            for item in host_visible
            for s in ("yscb.config.local.json", "config.local/mod-b", ".venv/", ".snapshots/", ".mirror/", ".temp/")
        ),
        f"Recursive yscb.host:// listing leaked denied secrets or kernel dirs: {host_visible}",
    )
    check(kern.read_json("config.local://mod-b/token.json") == {"secret": "mod_b_only"})
    check(kern.read_bytes("storage.local://mod-b/state.bin") == b"private_b")


def _mig_duplicate_pk(tx: WriteTransaction) -> None:
    tx.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("dup", "first"))
    tx.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("dup", "second"))


def _verify_sqlite_error_classification_and_uri_globs(suite_root: Path) -> None:
    cls_root = suite_root / "sqlite_and_uri_glob_suite"
    fx = _provision_vfs_hub(cls_root, with_project=True)
    kern = fx.hub.for_kernel()
    mod_a = fx.hub.for_module(ModuleId("mod-a"))
    proj_hp = fx.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return

    kv_mig = SchemaMigration(
        version=1,
        description="Create kv table",
        sql_statements=("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",),
    )
    with ModuleDatabase(
        mod_a,
        "storage.local://@/err_cls.db",
        migrations=(kv_mig,),
        options=StorageOpenOptions(busy_timeout_ms=0),
    ) as err_db:
        with err_db.write_transaction() as tx_init:
            tx_init.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("k1", "v1"))

        def _dup_pk_write() -> None:
            with err_db.write_transaction() as tx_dup:
                tx_dup.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("k1", "duplicate"))

        expect_yscb_code(_dup_pk_write, ErrorCode.BUSINESS_FAILURE)

        with err_db.read_snapshot() as snap_err:
            expect_yscb_code(
                lambda: snap_err.query_one("SELECT * FROM missing_corrupt_named_table"),
                ErrorCode.BUSINESS_FAILURE,
            )
            expect_yscb_code(
                lambda: snap_err.query_one("SELECT FROM BROKEN SYNTAX"),
                ErrorCode.BUSINESS_FAILURE,
            )
            expect_yscb_code(
                lambda: snap_err.query_one("SELECT v FROM kv WHERE k = ?", ("k1", "extra_arg")),
                ErrorCode.BUSINESS_FAILURE,
            )

        ext_conn = sqlite3.connect(str(err_db.physical_path), isolation_level=None)
        try:
            ext_conn.execute("BEGIN EXCLUSIVE").close()

            def _locked_tx() -> None:
                with err_db.write_transaction() as tx_lk:
                    tx_lk.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("k2", "blocked"))

            expect_yscb_code(_locked_tx, ErrorCode.TASK_TIMEOUT)
        finally:
            if ext_conn.in_transaction:
                ext_conn.execute("ROLLBACK").close()
            ext_conn.close()

    dup_mig = SchemaMigration(version=2, description="Trigger IntegrityError", migrate_fn=_mig_duplicate_pk)
    expect_yscb_code(
        lambda: ModuleDatabase(mod_a, "storage.local://@/mig_integrity.db", migrations=(kv_mig, dup_mig)),
        ErrorCode.SCHEMA_MIGRATION_ERROR,
    )

    bad_hdr_uri = "storage.local://@/bad_hdr.db"
    mod_a.write_bytes(bad_hdr_uri, b"corrupted_binary_not_sqlite_format" * 4)
    expect_yscb_code(
        lambda: ModuleDatabase(mod_a, bad_hdr_uri, migrations=(kv_mig,)),
        ErrorCode.STORAGE_CORRUPT,
    )



def _verify_residual_wal_checkpoint(base_root: Path) -> None:
    fx = _provision_vfs_hub(base_root / "wal_res_case")
    kern = fx.hub.for_kernel()
    mig = (SchemaMigration(version=1, description="init", sql_statements=("CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT)",)),)
    with ModuleDatabase(kern, "storage.local://core/wal_src.db", migrations=mig) as db1:
        with db1.write_transaction() as tx:
            tx.execute("INSERT INTO kv VALUES ('a', '1')")
        src_phys = db1.physical_path.path
        # Snapshot DB + live -wal + live -shm into a separate path to simulate unclean crash / snapshot restore
        dst_phys = src_phys.with_name("wal_res.db")
        shutil.copy2(src_phys, dst_phys)
        for suf in ("-wal", "-shm"):
            side = Path(f"{src_phys}{suf}")
            if side.exists():
                shutil.copy2(side, Path(f"{dst_phys}{suf}"))
    wal_bytes_before = Path(f"{dst_phys}-wal").stat().st_size if Path(f"{dst_phys}-wal").exists() else 0
    # Reopening a snapshot with stale -shm + non-empty -wal on virtiofs/POSIX must NOT SIGBUS and must truncate -wal
    with ModuleDatabase(kern, "storage.local://core/wal_res.db", migrations=mig) as db2:
        with db2.read_snapshot() as snap:
            cnt = snap.query_one("SELECT COUNT(*) FROM kv")
        check(cnt == (1,), f"Expected 1 row after residual WAL reopen, got {cnt}")
        wal_after = Path(f"{dst_phys}-wal").stat().st_size if Path(f"{dst_phys}-wal").exists() else 0
        check(wal_after == 0, f"Expected residual WAL truncated on open (before={wal_bytes_before}), got {wal_after}")
    # Sequential close + reopen cycles on the same ModuleDatabase must remain 100% SIGBUS-free
    for i in range(5):
        with ModuleDatabase(kern, "storage.local://core/wal_res.db", migrations=mig) as db_cyc:
            with db_cyc.write_transaction() as tx:
                tx.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (f"k{i}", str(i)))
            with db_cyc.read_snapshot() as snap:
                c_row = snap.query_one("SELECT COUNT(*) FROM kv")
            check(c_row is not None and c_row[0] >= 2, f"Unexpected row count in cycle {i}: {c_row}")



class TestStorage(LogicalTestFixture):
    """Unit tests for core.filesystem.storage."""

    def test_storage_gatekeeping_wal_mvcc_migrations_and_vault(self) -> None:
        _verify_storage_gatekeeping_wal_mvcc_migrations_and_vault(self.temp_dir)

    def test_covering_mounts_open_read_and_local_isolation(self) -> None:
        _verify_covering_mounts_open_read_and_local_isolation(self.temp_dir)

    def test_sqlite_error_classification(self) -> None:
        _verify_sqlite_error_classification_and_uri_globs(self.temp_dir)

    def test_residual_wal_checkpoint(self) -> None:
        _verify_residual_wal_checkpoint(self.temp_dir)
