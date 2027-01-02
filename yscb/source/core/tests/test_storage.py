"""Unit tests for core.filesystem.storage (ModuleDatabase, WAL MVCC, migrations, BlobVault, error classification)."""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from unittest import mock

from dev.testing import LogicalTestFixture

from core.filesystem.storage import (
    BlobVault,
    ModuleDatabase,
    SchemaMigration,
    StorageOpenOptions,
    WriteTransaction,
    stg_open_readonly_connection,
)
from core.filesystem.vfs import MemoryVfsProvider, MountRule, VfsCapabilities
from core.foundation import (
    CancellationToken,
    ErrorCode,
    HostPath,
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    ModuleId,
    Profiler,
    ProfilerSession,
    SemanticUri,
    SnapshotGen,
    TaskCancelledException,
    YscbError,
)
from _unit_helpers import (
    assert_raises_val_error,
    check,
    expect_yscb_code,
    provision_vfs_hub as _provision_vfs_hub,
)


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


def _mig_duplicate_pk(tx: WriteTransaction) -> None:
    tx.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("dup", "first"))
    tx.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("dup", "second"))


def _verify_sqlite_error_classification(suite_root: Path) -> None:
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



def _verify_authorizer_fts5_unc_and_vtab_cache(suite_root: Path) -> None:
    import core.filesystem.storage.database as db_mod

    fx = _provision_vfs_hub(suite_root / "auth_fts5_unc")
    auth_db_vfs = fx.hub.for_module(ModuleId("alpha_db"))
    with ModuleDatabase(
        auth_db_vfs,
        "storage.local://@/guarded.db",
        migrations=(
            SchemaMigration(
                version=1,
                description="init items and fts5",
                sql_statements=(
                    "CREATE TABLE items (id INTEGER PRIMARY KEY, v TEXT)",
                    "CREATE VIRTUAL TABLE docs_fts USING fts5(title, body)",
                ),
            ),
        ),
    ) as guarded_db:
        with guarded_db.write_transaction() as gtx:
            _ = gtx.execute("INSERT INTO items (id, v) VALUES (1, 'ok')")
            _ = gtx.execute("CREATE TABLE myscb_items (id INT)")
            _ = gtx.execute("ALTER TABLE myscb_items ADD COLUMN tag TEXT")
            gtx.set_watermark("wm_k", "wm_v")
            _ = gtx.mark_generation_bumped()
            expect_yscb_code(lambda: gtx.execute("CREATE TABLE _yscb_rogue (x INT)"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx.execute("UPDATE _yscb_generation SET committed_gen = 999"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx.execute("DELETE FROM _yscb_watermarks"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx.execute("SAVEPOINT sp_user_bypass"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx.execute("ALTER TABLE items RENAME TO _yscb_sneak"), ErrorCode.ACCESS_DENIED)
            _ = gtx.execute("INSERT INTO docs_fts(title, body) VALUES (?, ?)", ("Beta Notes", "sqlite fts5 bm25"))
            _ = gtx.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize')")
            ver_row = gtx.query_one("PRAGMA data_version")
            check(ver_row is not None and isinstance(ver_row[0], int))
            expect_yscb_code(lambda: gtx.execute("PRAGMA data_version = 1"), ErrorCode.ACCESS_DENIED)
        check(guarded_db.get_watermark("wm_k") == "wm_v" and guarded_db.committed_gen().value == 1)

        with guarded_db.write_transaction() as gtx2:
            expect_yscb_code(lambda: gtx2.execute("PRAGMA user_version = 999"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx2.execute("PRAGMA foreign_keys = OFF"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx2.execute("COMMIT"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx2.execute("/*_yscb_int*/ COMMIT"), ErrorCode.ACCESS_DENIED)
            _ = gtx2.execute(
                "CREATE TRIGGER tr_attack AFTER INSERT ON items BEGIN "
                "UPDATE _yscb_generation SET committed_gen = 777; END"
            )
            expect_yscb_code(lambda: gtx2.execute("INSERT INTO items (id, v) VALUES (2, 'boom')"), ErrorCode.ACCESS_DENIED)

        with guarded_db.read_snapshot() as greader:
            expect_yscb_code(lambda: greader.query_all("PRAGMA query_only = OFF"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: greader.query_all("ROLLBACK"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: greader.query_all("/*_yscb_int*/ SELECT 1"), ErrorCode.ACCESS_DENIED)
            rows = greader.query_all("SELECT title, bm25(docs_fts) FROM docs_fts WHERE docs_fts MATCH ?", ("fts5",))
            check(len(rows) == 1 and rows[0][0] == "Beta Notes" and isinstance(rows[0][1], float))
            expect_yscb_code(lambda: greader.query_one("PRAGMA cache_size"), ErrorCode.ACCESS_DENIED)

        # Verify DDL-only internal-object audit and schema_version-cached vtab discovery
        audit_calls = [0]
        orig_audit = db_mod._stg_assert_no_unauthorized_internal_objects

        def _spy_audit(conn, uri_text):
            audit_calls[0] += 1
            return orig_audit(conn, uri_text)

        with mock.patch.object(db_mod, "_stg_assert_no_unauthorized_internal_objects", side_effect=_spy_audit):
            with guarded_db.write_transaction() as tx_dml:
                tx_dml.execute("INSERT INTO docs_fts (title, body) VALUES (?, ?)", ("T2", "hello perf world"))
            check(audit_calls[0] == 0, f"Pure DML ran internal-object audit: {audit_calls[0]}")
            with guarded_db.write_transaction() as tx_ddl:
                tx_ddl.execute("CREATE TABLE extra_tbl (k TEXT)")
            check(audit_calls[0] == 1, f"DDL must run internal-object audit: {audit_calls[0]}")

        with guarded_db.read_snapshot() as _warm:
            _ = _warm.query_one("SELECT 1")

        master_scans = [0]
        orig_qall = db_mod._stg_query_all_sql

        def _spy_qall(conn, sql, params, uri_text):
            if "CREATE VIRTUAL TABLE%" in sql:
                master_scans[0] += 1
            return orig_qall(conn, sql, params, uri_text)

        with mock.patch.object(db_mod, "_stg_query_all_sql", side_effect=_spy_qall):
            for _ in range(3):
                with guarded_db.read_snapshot() as snap:
                    check(snap.query_all("SELECT title FROM docs_fts WHERE docs_fts MATCH ?", ("perf",)) == [("T2",)])
            check(master_scans[0] == 0, f"Pooled reader re-scanned sqlite_master: {master_scans[0]}")
            with guarded_db.write_transaction() as tx_v2:
                tx_v2.execute("CREATE VIRTUAL TABLE docs_fts2 USING fts5(title)")
                tx_v2.execute("INSERT INTO docs_fts2 (title) VALUES (?)", ("second",))
            with guarded_db.read_snapshot() as snap:
                check(snap.query_all("SELECT title FROM docs_fts2 WHERE docs_fts2 MATCH ?", ("second",)) == [("second",)])
            check(master_scans[0] == 1, f"Expected 1 sqlite_master refresh after schema_version bump: {master_scans[0]}")

    # Windows UNC 4-slash empty-authority SQLite read-only URI normalization
    captured_ro_uris: list[str] = []
    real_sqlite_connect = sqlite3.connect
    with ModuleDatabase(auth_db_vfs, "storage.local://@/unc_ro_probe.db") as unc_db:
        real_ro_uri = f"{unc_db.physical_path.path.as_uri()}?mode=rw"

        def _spy_connect(target: str, *args: object, **kwargs: object) -> sqlite3.Connection:
            if kwargs.get("uri") is True:
                captured_ro_uris.append(str(target))
                return real_sqlite_connect(real_ro_uri, *args, **kwargs)
            return real_sqlite_connect(target, *args, **kwargs)

        with (
            mock.patch.object(type(unc_db.physical_path.path), "as_uri", return_value="file://nas01/team/repo/unc_ro_probe.db"),
            mock.patch("sqlite3.connect", side_effect=_spy_connect),
        ):
            with unc_db.read_snapshot() as ro_snap:
                _ = ro_snap.query_one("SELECT 1")
    check(captured_ro_uris == ["file:////nas01/team/repo/unc_ro_probe.db?mode=rw"], f"Unexpected UNC URI: {captured_ro_uris}")


class TestStorage(LogicalTestFixture):
    """Unit tests for core.filesystem.storage."""

    def test_storage_gatekeeping_wal_mvcc_migrations_and_vault(self) -> None:
        _verify_storage_gatekeeping_wal_mvcc_migrations_and_vault(self.temp_dir)

    def test_sqlite_error_classification(self) -> None:
        _verify_sqlite_error_classification(self.temp_dir)

    def test_residual_wal_checkpoint(self) -> None:
        _verify_residual_wal_checkpoint(self.temp_dir)

    def test_authorizer_fts5_unc_and_vtab_cache(self) -> None:
        _verify_authorizer_fts5_unc_and_vtab_cache(self.temp_dir)

    def test_storage_leases_params_and_blob_vault_boundaries(self) -> None:
        fx = _provision_vfs_hub(self.temp_dir / "stg_et")
        kern = fx.hub.for_kernel()
        prof = ProfilerSession(root_name="StorageTest")
        with ModuleDatabase(
            kern,
            "storage.local://core/et.db",
            migrations=(SchemaMigration(version=1, description="kv", sql_statements=("CREATE TABLE kv (k TEXT, n REAL)",)),),
            profiler=prof,
        ) as db:
            # 1. WriteTransaction.delete_watermark idempotency & post-exit lease TEARDOWN_ERROR
            with db.write_transaction() as tx:
                tx.set_watermark("k1", "v1")
                check(tx.get_watermark("k1") == "v1")
                tx.delete_watermark("k1")
                tx.delete_watermark("k1")
                check(tx.get_watermark("k1") is None)
                # SQL parameter int64 overflow & NaN/Inf rejection
                assert_raises_val_error(lambda: tx.execute("INSERT INTO kv VALUES (?, ?)", ("hi", INT64_MAX + 1)))
                assert_raises_val_error(lambda: tx.execute("INSERT INTO kv VALUES (?, ?)", ("lo", INT64_MIN - 1)))
                assert_raises_val_error(lambda: tx.execute("INSERT INTO kv VALUES (?, ?)", ("nan", math.nan)))
                assert_raises_val_error(lambda: tx.execute("INSERT INTO kv VALUES (?, ?)", ("inf", math.inf)))
                leaked_tx = tx
            expect_yscb_code(lambda: leaked_tx.execute("SELECT 1"), ErrorCode.TEARDOWN_ERROR)
            expect_yscb_code(lambda: leaked_tx.set_watermark("k2", "v2"), ErrorCode.TEARDOWN_ERROR)

            with db.read_snapshot() as snap:
                check(snap.query_one("SELECT 1") == (1,))
                leaked_snap = snap
            expect_yscb_code(lambda: leaked_snap.query_one("SELECT 1"), ErrorCode.TEARDOWN_ERROR)

            # 2. stg_open_readonly_connection opens DB read-only and blocks writes
            ro_conn = stg_open_readonly_connection(db.physical_path, "storage.local://core/et.db")
            try:
                check(ro_conn.execute("SELECT 1").fetchone() == (1,))
                with self.assertRaises(sqlite3.OperationalError):
                    ro_conn.execute("CREATE TABLE nope (x INT)")
            finally:
                ro_conn.close()
        snap_tree = prof.snapshot()
        check(snap_tree.total_ms >= 0.0 and bool(snap_tree.children), "Expected storage profiler hooks recorded")

        # 3. BlobVault CAS collision, self-heal, bare 64-hex lookup, and regular-file root collision STORAGE_CORRUPT
        bv = BlobVault(kern, "storage.local://core/blobs")
        expect_yscb_code(lambda: bv.put_keyed("ab/collide.bin", b"bad"), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda: bv.put_keyed("a" * 64, b"bad"), ErrorCode.ACCESS_DENIED)
        cas_payload = b"verified_cas_bytes"
        cas_ref = bv.put_content_addressed(cas_payload)
        bare_hex = Path(cas_ref).stem
        check(len(bare_hex) == 64 and bv.get_bytes(bare_hex) == cas_payload and bv.exists(bare_hex))
        corrupt_cas_file = fx.yscb_root.path / "storage.local" / "core" / "blobs" / cas_ref
        corrupt_cas_file.write_bytes(b"tampered_cas_bytes")
        _ = bv.put_content_addressed(cas_payload)
        check(bv.get_bytes(cas_ref) == cas_payload, "put_content_addressed must heal same-size corrupted CAS file")

        blocker_file = fx.yscb_root.path / "storage.local" / "core" / "blob_blocker"
        blocker_file.parent.mkdir(parents=True, exist_ok=True)
        blocker_file.write_bytes(b"not-a-directory")
        expect_yscb_code(lambda: BlobVault(kern, "storage.local://core/blob_blocker"), ErrorCode.STORAGE_CORRUPT)
