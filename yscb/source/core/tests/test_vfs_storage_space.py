"""Domain 2 verification suite covering core.filesystem.{vfs, storage, space}."""

from __future__ import annotations

from dataclasses import dataclass
import errno
import os
from unittest import mock
from pathlib import Path
import shutil
import sqlite3
import sys
import threading
import time
from typing import Optional

from core.filesystem.fs import atomic_write_bytes
from core.filesystem.space import (
    ConsumerCursor,
    GitignoreMaterializer,
    GitignoreSyncResult,
    HashPolicy,
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceMatchExplain,
    SpaceRegistry,
    SpaceScanner,
    SpaceSpec,
    SpaceStatusSnapshot,
)
from core.filesystem.storage import (
    BlobVault,
    ModuleDatabase,
    SchemaMigration,
    StorageOpenOptions,
    WriteTransaction,
)
from core.filesystem.vfs import (
    AccessPolicy,
    KernelVfs,
    MemoryVfsProvider,
    MountHealthEntry,
    MountRule,
    PhysicalDirectoryProvider,
    ReadonlyPolicy,
    ReadonlySyncResult,
    ScopedVfs,
    UriMountTable,
    VfsCapabilities,
    VfsEchoGuard,
    VfsHub,
    VfsStat,
    build_standard_mount_rules,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    NullProfiler,
    ProfilerNodeSnapshot,
    ProfilerSession,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    TaskCancelledException,
    YscbError,
)
from _harness import assert_raises_val_error, check, expect_yscb_code


@dataclass(frozen=True, slots=True)
class _VfsTestFixture:
    hub: VfsHub
    host_dir: HostPath
    yscb_root: HostPath
    project_root: Optional[HostPath]


def _provision_vfs_hub(
    base_dir: Path,
    *,
    with_project: bool = True,
    extra_rules: tuple[MountRule, ...] = (),
    providers: Optional[dict[str, MemoryVfsProvider | PhysicalDirectoryProvider]] = None,
    access_policy: Optional[AccessPolicy] = None,
) -> _VfsTestFixture:
    host_p = base_dir / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    host_p.mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    proj_hp: Optional[HostPath] = None
    if with_project:
        proj_p.mkdir(parents=True, exist_ok=True)
        proj_hp = HostPath(proj_p)
    host_hp = HostPath(host_p)
    yscb_hp = HostPath(yscb_p)
    rules = build_standard_mount_rules(
        host_hp,
        yscb_hp,
        project_root=proj_hp,
        extra_rules=extra_rules,
    )
    mount_table = UriMountTable(rules, providers=providers)
    hub = VfsHub(
        mount_table,
        readonly_policy=ReadonlyPolicy(),
        echo_guard=VfsEchoGuard(ttl_sec=10.0, max_entries=512),
        access_policy=access_policy,
    )
    return _VfsTestFixture(hub=hub, host_dir=host_hp, yscb_root=yscb_hp, project_root=proj_hp)


def _verify_vfs_scheme_matrix_and_mount_guards(suite_root: Path) -> None:
    ws_undef = suite_root / "vfs_undef"
    fx_undef = _provision_vfs_hub(ws_undef, with_project=False)
    mt_undef = fx_undef.hub.mount_table

    rules_map = {rule.scheme: rule for rule in mt_undef.list_rules()}
    expected_schemes = {
        "yscb",
        "yscb.host",
        "project",
        "module",
        "module.source",
        "module.build",
        "module.mirror",
        "config",
        "config.local",
        "cache",
        "storage",
        "storage.local",
        "snapshot",
        "yscb.venv",
    }
    check(set(rules_map.keys()) == expected_schemes, f"Scheme B set mismatch: {set(rules_map.keys())}")

    ro_tracked = (
        VfsCapabilities.READABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.GIT_TRACKED
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
    )
    ro_untracked = (
        VfsCapabilities.READABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
    )
    rw_tracked = ro_tracked | VfsCapabilities.WRITABLE
    rw_local_persist = ro_untracked | VfsCapabilities.WRITABLE
    rw_ephemeral = (
        VfsCapabilities.READABLE
        | VfsCapabilities.WRITABLE
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
    )

    expected_caps_by_scheme: dict[str, VfsCapabilities] = {
        "yscb": ro_tracked,
        "yscb.host": ro_tracked,
        "project": rw_tracked,
        "module": ro_untracked,
        "module.source": rw_tracked,
        "module.build": rw_ephemeral,
        "module.mirror": ro_untracked,
        "config": rw_tracked,
        "config.local": rw_local_persist,
        "cache": rw_ephemeral,
        "storage": rw_tracked,
        "storage.local": rw_local_persist,
        "snapshot": ro_untracked,
        "yscb.venv": ro_untracked,
    }
    for scheme_name, exp_caps in expected_caps_by_scheme.items():
        actual_caps = rules_map[scheme_name].capabilities
        check(
            actual_caps == exp_caps,
            f"Capability drift on {scheme_name}://: expected {exp_caps!r}, got {actual_caps!r}",
        )

    caught_undef = False
    try:
        mt_undef.resolve_physical(SemanticUri.parse("project://README.md"))
    except YscbError as exc:
        caught_undef = True
        check(exc.detail.code == ErrorCode.URI_UNDEFINED, f"Expected URI_UNDEFINED, got {exc.detail.code}")
        check(bool(exc.detail.remediation), "URI_UNDEFINED must carry actionable remediation hint")
    check(caught_undef, "Expected project:// resolution to raise URI_UNDEFINED when unconfigured")

    health_entries = mt_undef.check_health()
    check(len(health_entries) == 14 and all(isinstance(h, MountHealthEntry) for h in health_entries))
    proj_health = next(h for h in health_entries if h.scheme == "project")
    check(not proj_health.healthy, "Undefined project:// must report unhealthy in check_health()")

    expect_yscb_code(
        lambda: UriMountTable(
            (
                MountRule(scheme="alpha", target_uri=SemanticUri.parse("beta://sub")),
                MountRule(scheme="beta", target_uri=SemanticUri.parse("alpha://back")),
            )
        ),
        ErrorCode.URI_CYCLE,
    )
    expect_yscb_code(
        lambda: UriMountTable((MountRule(scheme="selfloop", target_uri=SemanticUri.parse("selfloop://x")),)),
        ErrorCode.URI_CYCLE,
    )


def _verify_vfs_containment_readonly_echo_and_memory(suite_root: Path) -> None:
    ws_full = suite_root / "vfs_full"
    plans_rule = MountRule(
        scheme="workflow.plans",
        target_uri=SemanticUri.parse("project://plans"),
        capabilities=(
            VfsCapabilities.READABLE
            | VfsCapabilities.WRITABLE
            | VfsCapabilities.PERSISTENT
            | VfsCapabilities.GIT_TRACKED
            | VfsCapabilities.ENUMERABLE
            | VfsCapabilities.PHYSICAL_PATH
        ),
        provider_module=ModuleId("agents-workflow"),
        description="Workflow plans directory alias.",
    )
    mem_provider = MemoryVfsProvider("mem")
    mem_rule = MountRule(
        scheme="mem",
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE,
        description="In-memory test provider.",
    )
    mem_alias_rule = MountRule(
        scheme="mem.sub",
        target_uri=SemanticUri.parse("mem://folder"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE,
    )
    access_pol = AccessPolicy(
        extra_writable_schemes={
            ModuleId("dev"): frozenset({"module.source", "module.build"}),
            ModuleId("agents-workflow"): frozenset({"workflow.plans"}),
        },
        readonly_tunnel_modules=frozenset({ModuleId("agents-workflow")}),
    )
    fx = _provision_vfs_hub(
        ws_full,
        with_project=True,
        extra_rules=(plans_rule, mem_rule, mem_alias_rule),
        providers={"mem": mem_provider},
        access_policy=access_pol,
    )
    hub = fx.hub
    yscb_hp = fx.yscb_root
    proj_hp = fx.project_root
    check(proj_hp is not None)
    assert_raises_val_error(lambda: SemanticUri.parse("cache://../.cache_evil/escape.txt"))
    assert_raises_val_error(lambda: SemanticUri.parse("relative/no_scheme.txt"))

    sibling_evil = yscb_hp.path.parent / (yscb_hp.path.name + "_evil")
    sibling_evil.mkdir(parents=True, exist_ok=True)
    evil_file = sibling_evil / "secret.txt"
    evil_file.write_text("secret", encoding="utf-8")
    check(
        hub.mount_table.to_uri(HostPath(evil_file)) == SemanticUri.parse("yscb.host://.yscb_evil/secret.txt"),
        "Sibling .yscb_evil under host must map to yscb.host://, never prefix-collide with yscb://",
    )
    outside_host_evil = fx.host_dir.path.parent / (fx.host_dir.path.name + "_evil") / "secret.txt"
    outside_host_evil.parent.mkdir(parents=True, exist_ok=True)
    outside_host_evil.write_text("outside", encoding="utf-8")
    check(hub.mount_table.to_uri(HostPath(outside_host_evil)) is None, "Sibling host_evil outside all mounts must map to None")

    kernel_vfs = hub.for_kernel()
    mod_a_vfs = hub.for_module(ModuleId("mod-a"))
    mod_b_vfs = hub.for_module(ModuleId("mod-b"))
    dev_vfs = hub.for_module(ModuleId("dev"))
    aw_vfs = hub.for_module(ModuleId("agents-workflow"))
    check(isinstance(kernel_vfs, KernelVfs) and isinstance(mod_a_vfs, ScopedVfs))

    check(mod_a_vfs.bind_uri("storage.local://@/data.json") == SemanticUri.parse("storage.local://mod-a/data.json"))
    mod_a_vfs.write_json("storage.local://@/data.json", {"count": 7})
    check(mod_a_vfs.read_json("storage.local://mod-a/data.json") == {"count": 7})
    expect_yscb_code(lambda: mod_a_vfs.write_text("storage.local://mod-b/tamper.txt", "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_b_vfs.delete("storage.local://mod-a/data.json"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a_vfs.write_text("yscb://forbidden.txt", "no"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a_vfs.write_text("module://mod-a/entry.py", "no"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a_vfs.write_text("module.build://artifact.whl", "no"), ErrorCode.ACCESS_DENIED)
    dev_vfs.write_bytes("module.build://artifact.whl", b"wheel_bytes")
    check(mod_a_vfs.read_bytes("module.build://artifact.whl") == b"wheel_bytes")

    aw_vfs.write_text("workflow.plans://roadmap.md", "line1\r\nline2\r\n")
    check(mod_a_vfs.read_bytes("project://plans/roadmap.md") == b"line1\nline2\n")
    roadmap_stat = mod_a_vfs.stat("project://plans/roadmap.md")
    check(isinstance(roadmap_stat, VfsStat) and roadmap_stat.exists and not roadmap_stat.is_dir)
    roadmap_phys = mod_a_vfs.try_get_physical_path("project://plans/roadmap.md")
    check(roadmap_phys is not None)
    if roadmap_phys is not None:
        check(
            hub.echo_guard.is_suppressed(
                roadmap_phys,
                roadmap_stat.mtime_ns,
                roadmap_stat.size_bytes,
                roadmap_stat.ino,
            ),
            "Cross-scheme write via workflow.plans:// must register canonical HostPath in VfsEchoGuard",
        )

        sync_res = hub.readonly_policy.sync_files((roadmap_phys,))
        check(isinstance(sync_res, ReadonlySyncResult) and sync_res.locked_count == 1)
        check(hub.readonly_policy.is_protected(roadmap_phys) and hub.readonly_policy.is_os_readonly(roadmap_phys))

        expect_yscb_code(
            lambda: mod_a_vfs.write_text("project://plans/roadmap.md", "unauthorized"),
            ErrorCode.READONLY_VIOLATION,
        )
        expect_yscb_code(
            lambda: mod_a_vfs.write_text("workflow.plans://roadmap.md", "unauthorized_alias"),
            ErrorCode.READONLY_VIOLATION,
        )

        aw_vfs.write_text("workflow.plans://roadmap.md", "authorized_module_tunnel\n")
        check(mod_a_vfs.read_text("project://plans/roadmap.md") == "authorized_module_tunnel\n")
        check(
            hub.readonly_policy.is_os_readonly(roadmap_phys),
            "OS readonly bit must be restored after authorized module tunnel write",
        )

        kernel_vfs.write_text_through_readonly("project://plans/roadmap.md", "kernel_tunnel\n")
        check(mod_a_vfs.read_text("workflow.plans://roadmap.md") == "kernel_tunnel\n")
        check(
            hub.readonly_policy.is_os_readonly(roadmap_phys),
            "OS readonly bit must be restored after KernelVfs write_text_through_readonly",
        )
        aw_vfs.mkdir("workflow.plans://occupied_dir")
        aw_vfs.write_text("workflow.plans://occupied_dir/child.md", "keep")
        failed_move_caught = False
        try:
            aw_vfs.move("workflow.plans://roadmap.md", "workflow.plans://occupied_dir")
        except OSError:
            failed_move_caught = True
        check(failed_move_caught, "Moving file onto non-empty directory must fail")
        check(
            hub.readonly_policy.is_os_readonly(roadmap_phys) and hub.readonly_policy.is_protected(roadmap_phys),
            "Failed authorized move must restore OS readonly protection on source file",
        )

        unlock_sync = hub.readonly_policy.sync_files(())
        check(unlock_sync.unlocked_count == 1 and not hub.readonly_policy.is_os_readonly(roadmap_phys))

    if proj_hp is not None:
        sym_target = proj_hp.path / "real_note.txt"
        sym_target.write_text("real", encoding="utf-8")
        sym_link = proj_hp.path / "linked_note.txt"
        symlink_created = True
        try:
            os.symlink(str(sym_target), str(sym_link))
        except (OSError, NotImplementedError):
            symlink_created = False
        if symlink_created:
            caught_sym = False
            try:
                _ = mod_a_vfs.read_text("project://linked_note.txt")
            except YscbError as exc:
                caught_sym = exc.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED)
            check(caught_sym, "Symlink inside PhysicalDirectoryProvider must be rejected")
            sym_link.unlink(missing_ok=True)

    check(kernel_vfs.try_get_physical_path("mem://folder/item.txt") is None)
    check(not bool(kernel_vfs.get_capabilities("mem://folder/item.txt") & VfsCapabilities.PHYSICAL_PATH))
    kernel_vfs.mkdir("mem://folder/nested")
    kernel_vfs.write_text("mem://folder/nested/item.txt", "hello_mem\r\nworld")
    check(kernel_vfs.exists("mem://folder/nested/item.txt"))
    check(kernel_vfs.read_bytes("mem://folder/nested/item.txt") == b"hello_mem\nworld")
    kernel_vfs.move("mem://folder/nested/item.txt", "mem://folder/moved.txt")
    check(not kernel_vfs.exists("mem://folder/nested/item.txt") and kernel_vfs.exists("mem://folder/moved.txt"))
    mem_entries = tuple(str(u) for u in kernel_vfs.iter_entries("mem://folder", recursive=True))
    check("mem://folder/moved.txt" in mem_entries, f"Expected moved.txt in MemoryVfsProvider entries: {mem_entries}")
    mem_alias_health = next(h for h in hub.mount_table.check_health() if h.scheme == "mem.sub")
    check(mem_alias_health.healthy, f"Alias over MemoryVfsProvider must report healthy: {mem_alias_health}")
    check(kernel_vfs.delete("mem://folder", recursive=True) and not kernel_vfs.exists("mem://folder/moved.txt"))

    custom_docs_dir = suite_root / "custom_no_phys_cap"
    custom_docs_dir.mkdir(parents=True, exist_ok=True)
    ov_mem_proj = MemoryVfsProvider("project")
    ov_mt = UriMountTable(
        (
            *build_standard_mount_rules(fx.host_dir, fx.yscb_root, project_root=fx.project_root),
            plans_rule,
            MountRule(scheme="custom.docs", target_path=HostPath(custom_docs_dir)),
        ),
        providers={"project": ov_mem_proj},
    )
    ov_hub = VfsHub(ov_mt, access_policy=access_pol)
    ov_kern = ov_hub.for_kernel()
    ov_mod = ov_hub.for_module(ModuleId("agents-workflow"))
    ov_kern.write_text("project://plans/in_mem.md", "overridden_mem\n")
    check(ov_mod.read_text("workflow.plans://in_mem.md") == "overridden_mem\n")
    check(ov_mod.stat("workflow.plans://in_mem.md").exists)
    ov_kern.write_text("custom.docs://guide.md", "masked_phys\n")
    check(ov_mod.try_get_physical_path("custom.docs://guide.md") is None)
    check(ov_mod.read_text("custom.docs://guide.md") == "masked_phys\n")
    check(ov_mod.stat("custom.docs://guide.md").exists)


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


def _verify_space_algebra_pruning_and_dynamic_gitignore(suite_root: Path) -> None:
    ws_spc = suite_root / "space_algebra"
    fx_spc = _provision_vfs_hub(ws_spc, with_project=True)
    hub = fx_spc.hub
    proj_hp = fx_spc.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return
    proj_dir = proj_hp.path
    kernel_vfs = hub.for_kernel()

    sample_spec = SpaceSpec(
        space_id=SpaceId("project", "sample"),
        entries=(SemanticUri.parse("project://src"),),
        include=("*.py",),
        hash_policy=HashPolicy.FULL_HASH,
    )
    check(DataclassCodec.decode(SpaceSpec, DataclassCodec.encode(sample_spec)) == sample_spec)

    (proj_dir / "logs" / "vendor_cache" / "pkg").mkdir(parents=True, exist_ok=True)
    (proj_dir / "logs" / "build" / "sub").mkdir(parents=True, exist_ok=True)
    (proj_dir / "logs" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (proj_dir / "logs" / "debug.log").write_text("dbg\n", encoding="utf-8")
    (proj_dir / "logs" / "important.log").write_text("keep_log\n", encoding="utf-8")
    (proj_dir / "logs" / "vendor_cache" / "pkg" / "mod.py").write_text("vendored = 1\n", encoding="utf-8")
    (proj_dir / "logs" / "build" / "keep.txt").write_text("keep_artifact\n", encoding="utf-8")
    (proj_dir / "logs" / "build" / "sub" / "drop.txt").write_text("drop_artifact\n", encoding="utf-8")

    (proj_dir / "src" / "nested_dir").mkdir(parents=True, exist_ok=True)
    (proj_dir / "src" / "main.py").write_text("main = True\n", encoding="utf-8")
    (proj_dir / "src" / "README.md").write_text("# src readme\n", encoding="utf-8")
    (proj_dir / "src" / "nested_dir" / "note.txt").write_text("nested_note\n", encoding="utf-8")

    (proj_dir / "docs").mkdir(parents=True, exist_ok=True)
    (proj_dir / "docs" / "README.md").write_text("# docs readme\n", encoding="utf-8")
    (proj_dir / "docs" / "secret_plan.md").write_text("# confidential\n", encoding="utf-8")

    static_specs = (
        SpaceSpec(
            space_id=SpaceId("custom", "ignore_rules"),
            entries=(SemanticUri.parse("project://"),),
            include=("*.log", "vendor_cache/**", "build/**"),
            exclude=("important.log", "build/keep.txt"),
            watch=False,
        ),
        SpaceSpec(
            space_id=SpaceId("project", "logs_view"),
            entries=(SemanticUri.parse("project://logs"),),
            presets=("!custom/ignore_rules",),
        ),
        SpaceSpec(
            space_id=SpaceId("project", "sym_inc"),
            entries=(SemanticUri.parse("project://src"),),
            include=("nested_dir/", "*.py"),
            exclude=("README.md",),
        ),
        SpaceSpec(
            space_id=SpaceId("mod-a", "docs"),
            entries=(SemanticUri.parse("project://docs"),),
            include=("*.md",),
        ),
        SpaceSpec(
            space_id=SpaceId("custom", "secrets"),
            entries=(SemanticUri.parse("project://docs"),),
            include=("secret_*.md",),
            watch=False,
        ),
        SpaceSpec(
            space_id=SpaceId("project", "bundle"),
            entries=(SemanticUri.parse("project://src"),),
            include=("*.py",),
            exclude=("README.md",),
            compose=("mod-a/docs", "!custom/secrets"),
        ),
        SpaceSpec(
            space_id=SpaceId("mod-u", "merged"),
            entries=(SemanticUri.parse("project://src"),),
            include=("*.py",),
        ),
        SpaceSpec(
            space_id=SpaceId("mod-u", "merged"),
            entries=(SemanticUri.parse("project://docs"),),
            include=("*",),
        ),
        SpaceSpec(
            space_id=SpaceId("project", "gitignore"),
            entries=(SemanticUri.parse("project://"),),
            include=("dist/",),
            exclude=("dist/public.js",),
            watch=False,
        ),
    )

    with ModuleDatabase(kernel_vfs, "storage.local://core/space/state.db") as state_db:
        reg = SpaceRegistry(kernel_vfs, state_db, static_specs=static_specs)

        for builtin_name in ("core/gitignore", "/gitignore", "core/workspace", "/workspace", "/readonly", "readonly"):
            check(isinstance(reg.get_space(builtin_name), SpaceSpec))
        check(reg.get_space("core/workspace").watch is False, "core/workspace must default to watch=False")
        expect_yscb_code(lambda: reg.get_space("nonexistent/space"), ErrorCode.SPACE_NOT_FOUND)

        merged_u = reg.get_space("mod-u/merged")
        check(merged_u.include == ("*",), f"Wildcard union ['*'] U ['*.py'] must equal ('*',): {merged_u.include}")
        check(len(merged_u.entries) == 2)
        synth_docs = reg.get_space("docs")
        check(synth_docs.space_id == SpaceId("", "docs") and "mod-a/docs" in synth_docs.compose)

        sym_files = tuple(str(f.rel_path) for f in reg.iter_files("project/sym_inc"))
        check(
            sym_files == ("src/main.py", "src/nested_dir/note.txt"),
            f"Symmetric directory-prefix include failed: {sym_files}",
        )

        pruned_logs = tuple(str(f.rel_path) for f in reg.iter_files("project/logs_view"))
        check(
            pruned_logs == ("logs/app.py", "logs/build/keep.txt", "logs/important.log"),
            f"Negated preset subtree exemption/pruning mismatch: {pruned_logs}",
        )
        exp_keep = reg.match_path("project/logs_view", HostPath(proj_dir / "logs" / "build" / "keep.txt"))
        check(isinstance(exp_keep, SpaceMatchExplain) and exp_keep.matched)
        exp_vend = reg.match_path("project/logs_view", HostPath(proj_dir / "logs" / "vendor_cache" / "pkg" / "mod.py"))
        check((not exp_vend.matched) and exp_vend.source_space == SpaceId("custom", "ignore_rules"))

        bundle_files = tuple(str(f.rel_path) for f in reg.iter_files("project/bundle"))
        check(
            bundle_files == ("docs/README.md", "src/main.py"),
            f"Compose pure union/difference violated (parent must not filter child): {bundle_files}",
        )
        resolved_readme = reg.resolve_file_path("project/bundle", "docs/README.md")
        check(resolved_readme == HostPath(proj_dir / "docs" / "README.md"))
        expect_yscb_code(
            lambda: reg.resolve_file_path("project/bundle", "docs/secret_plan.md"),
            ErrorCode.SPACE_NOT_FOUND,
        )

        overlay_reg = reg.with_overlay(
            (
                SpaceSpec(
                    space_id=SpaceId("temp", "ephemeral"),
                    entries=(SemanticUri.parse("project://docs"),),
                    include=("*.md",),
                ),
            )
        )
        check(overlay_reg.get_space("temp/ephemeral").space_id == SpaceId("temp", "ephemeral"))
        expect_yscb_code(lambda: reg.get_space("temp/ephemeral"), ErrorCode.SPACE_NOT_FOUND)

        expect_yscb_code(
            lambda: reg.with_overlay(
                (
                    SpaceSpec(space_id=SpaceId("cyc", "left"), presets=("cyc/right",)),
                    SpaceSpec(space_id=SpaceId("cyc", "right"), presets=("!cyc/left",)),
                )
            ),
            ErrorCode.SPACE_CYCLE,
        )
        expect_yscb_code(
            lambda: reg.with_overlay(
                (
                    SpaceSpec(space_id=SpaceId("compcyc", "alpha"), compose=("compcyc/beta",)),
                    SpaceSpec(space_id=SpaceId("compcyc", "beta"), compose=("!compcyc/alpha",)),
                )
            ),
            ErrorCode.SPACE_CYCLE,
        )

        aw_mod = ModuleId("agents-workflow")
        dyn_gi_spec = SpaceSpec(
            space_id=SpaceId("agents-workflow", "gitignore"),
            entries=(SemanticUri.parse("project://"),),
            include=("project://plans/scratch/", "project://plans/*.draft.md", "*.draft.md"),
            exclude=("plans/scratch/keep.draft.md",),
            watch=False,
        )
        dyn_ro_spec = SpaceSpec(
            space_id=SpaceId("agents-workflow", "readonly"),
            entries=(SemanticUri.parse("project://docs"),),
            include=("README.md",),
            watch=False,
        )
        check(reg.set_dynamic_space(aw_mod, "gitignore", dyn_gi_spec) is True)
        check(reg.set_dynamic_space(aw_mod, "gitignore", dyn_gi_spec) is False)
        check(reg.set_dynamic_space(aw_mod, "readonly", dyn_ro_spec) is True)

    with ModuleDatabase(kernel_vfs, "storage.local://core/space/state.db") as reopened_db:
        reg_restarted = SpaceRegistry(kernel_vfs, reopened_db, static_specs=static_specs)
        check(reg_restarted.get_space("agents-workflow/gitignore") == dyn_gi_spec)
        check(reg_restarted.match_path("/readonly", HostPath(proj_dir / "docs" / "README.md")).matched)

        hub.readonly_policy.update_matcher(lambda hp: reg_restarted.match_path("/readonly", hp).matched)
        guest_vfs = hub.for_module(ModuleId("ast"))
        expect_yscb_code(
            lambda: guest_vfs.write_text("project://docs/README.md", "blocked"),
            ErrorCode.READONLY_VIOLATION,
        )

        gi_uri = SemanticUri.parse("project://.gitignore")
        kernel_vfs.write_text(gi_uri, "# Custom user header\nnode_modules/\n*.user\n")
        materializer = GitignoreMaterializer(reg_restarted, kernel_vfs)
        first_sync = materializer.sync()
        check(isinstance(first_sync, GitignoreSyncResult) and first_sync.changed is True)
        check(list(first_sync.groups.keys()) == ["core", "agents-workflow", "project"])
        check("/plans/scratch/" in first_sync.groups["agents-workflow"])
        check("/plans/*.draft.md" in first_sync.groups["agents-workflow"])
        check("!plans/scratch/keep.draft.md" in first_sync.groups["agents-workflow"])
        check("!dist/public.js" in first_sync.groups["project"])

        synced_text = kernel_vfs.read_text(gi_uri)
        check("# Custom user header\nnode_modules/\n*.user" in synced_text)
        check(synced_text.index("# [core]") < synced_text.index("# [agents-workflow]") < synced_text.index("# [project]"))

        stat_before_noop = kernel_vfs.stat(gi_uri)
        second_sync = materializer.sync()
        stat_after_noop = kernel_vfs.stat(gi_uri)
        check(second_sync.changed is False, "Second identical GitignoreMaterializer.sync() must report changed=False")
        check(
            stat_before_noop.mtime_ns == stat_after_noop.mtime_ns and stat_before_noop.ino == stat_after_noop.ino,
            "Zero-Touch invariant violated: identical .gitignore must not be rewritten",
        )

        check(reg_restarted.remove_dynamic_space(aw_mod, "nonexistent") is False)
        dep_base = SpaceSpec(
            space_id=SpaceId("agents-workflow", "shared_base"),
            entries=(SemanticUri.parse("project://docs"),),
            include=("*.md",),
            watch=False,
        )
        check(reg_restarted.set_dynamic_space(aw_mod, "shared_base", dep_base) is True)
        dep_overlay = reg_restarted.with_overlay(
            (
                SpaceSpec(
                    space_id=SpaceId("project", "needs_shared"),
                    entries=(SemanticUri.parse("project://docs"),),
                    presets=("agents-workflow/shared_base",),
                ),
            )
        )
        expect_yscb_code(
            lambda: dep_overlay.remove_dynamic_space(aw_mod, "shared_base"),
            ErrorCode.SPACE_NOT_FOUND,
        )
        check(
            reg_restarted.get_space("agents-workflow/shared_base") == dep_base,
            "Failed remove_dynamic_space must keep SQLite and in-memory SpaceRegistry atomic",
        )
        check(reg_restarted.remove_dynamic_space(aw_mod, "shared_base") is True)

        name_exempt_reg = reg_restarted.with_overlay(
            (
                SpaceSpec(
                    space_id=SpaceId("custom", "drop_build_keep_name"),
                    entries=(SemanticUri.parse("project://logs"),),
                    include=("build/",),
                    exclude=("keep.txt",),
                ),
                SpaceSpec(
                    space_id=SpaceId("project", "logs_name_exempt"),
                    entries=(SemanticUri.parse("project://logs"),),
                    include=("*",),
                    presets=("!custom/drop_build_keep_name",),
                ),
            )
        )
        name_exempt_rels = tuple(str(f.rel_path) for f in name_exempt_reg.iter_files("project/logs_name_exempt"))
        check(
            "logs/build/keep.txt" in name_exempt_rels and "logs/build/sub/drop.txt" not in name_exempt_rels,
            f"Name-based exemption inside !<preset> falsely pruned directory: {name_exempt_rels}",
        )
        assert_raises_val_error(lambda: SpaceRegistry(guest_vfs, reopened_db))
        assert_raises_val_error(lambda: GitignoreMaterializer(reg_restarted, guest_vfs))

        ext_a = fx_spc.host_dir.path / "ext_a" / "m1"
        ext_b = fx_spc.host_dir.path / "ext_b" / "m1"
        (ext_a / "m1").mkdir(parents=True, exist_ok=True)
        ext_b.mkdir(parents=True, exist_ok=True)
        (ext_a / "dup.json").write_text('{"src":"a"}\n', encoding="utf-8")
        (ext_b / "dup.json").write_text('{"src":"b"}\n', encoding="utf-8")
        (ext_a / "m1" / "nested_only.txt").write_text("nested\n", encoding="utf-8")
        multi_ent_reg = reg_restarted.with_overlay(
            (
                SpaceSpec(
                    space_id=SpaceId("project", "multi_ext"),
                    entries=(SemanticUri.parse("yscb.host://ext_a/m1"), SemanticUri.parse("yscb.host://ext_b/m1")),
                    include=("*",),
                ),
            )
        )
        multi_entries = tuple(multi_ent_reg.iter_files("project/multi_ext"))
        dup_hits = [e for e in multi_entries if str(e.rel_path) == "m1/dup.json"]
        check(len(dup_hits) == 1 and dup_hits[0].abs_path == HostPath(ext_a / "dup.json"), f"Multi-entry dedup failed: {dup_hits}")
        check(multi_ent_reg.resolve_file_path("project/multi_ext", "m1/dup.json") == HostPath(ext_a / "dup.json"))
        expect_yscb_code(
            lambda: multi_ent_reg.resolve_file_path("project/multi_ext", "m1/nested_only.txt"),
            ErrorCode.SPACE_NOT_FOUND,
        )
        (proj_dir / "docs" / "__pycache__").mkdir(parents=True, exist_ok=True)
        (proj_dir / "docs" / "__pycache__" / "cached.md").write_text("# cached\n", encoding="utf-8")
        check(
            not reg_restarted.match_path("mod-a/docs", HostPath(proj_dir / "docs" / "__pycache__" / "cached.md")).matched,
            "match_path must reject __pycache__ segments symmetrically with iter_files",
        )
        alias_plan = fx_spc.project_root.path / "plans" / "self_move.md" if fx_spc.project_root is not None else None
        if alias_plan is not None:
            alias_plan.parent.mkdir(parents=True, exist_ok=True)
            alias_plan.write_text("keep_me\n", encoding="utf-8")
            kernel_vfs.move("project://plans/self_move.md", "project://plans/self_move.md")
            check(alias_plan.is_file(), "Self-move must not delete target file")
            assert_raises_val_error(lambda: kernel_vfs.move("project://plans", "project://plans/sub_nested"))
        # Embedded scheme boundary & host control-plane carve-out when project_root overlaps host_dir
        expect_yscb_code(
            lambda: reg_restarted.set_dynamic_space(
                aw_mod,
                "bad_embed_kernel",
                SpaceSpec(
                    space_id=SpaceId("agents-workflow", "bad_embed_kernel"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("yscb://.modules/**",),
                ),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        expect_yscb_code(
            lambda: reg_restarted.set_dynamic_space(
                aw_mod,
                "bad_embed_foreign_cfg",
                SpaceSpec(
                    space_id=SpaceId("agents-workflow", "bad_embed_foreign_cfg"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("config://other_mod/**",),
                ),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        overlap_ws = suite_root / "space_overlap_host"
        overlap_ws.mkdir(parents=True, exist_ok=True)
        overlap_yscb = overlap_ws / ".yscb"
        for sub_n in ("config/core", "config.local", "storage/core/space", "storage.local/core/space", ".cache", ".modules", ".mirror", ".snapshots", ".build", ".venv"):
            (overlap_yscb / sub_n).mkdir(parents=True, exist_ok=True)
        (overlap_ws / "yscb.config.json").write_text('{"yscb_root": ".yscb"}\n', encoding="utf-8")
        (overlap_ws / "yscb.py").write_text("# launcher\n", encoding="utf-8")
        (overlap_ws / ".gitignore").write_text("# root gitignore\n", encoding="utf-8")
        (overlap_ws / ".git").mkdir(parents=True, exist_ok=True)
        (overlap_ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (overlap_ws / "app.py").write_text("x = 1\n", encoding="utf-8")
        overlap_mt = UriMountTable(
            build_standard_mount_rules(
                HostPath(overlap_ws),
                HostPath(overlap_yscb),
                project_root=HostPath(overlap_ws),
            )
        )
        overlap_hub = VfsHub(overlap_mt, readonly_policy=ReadonlyPolicy())
        overlap_kvfs = overlap_hub.for_kernel()
        with ModuleDatabase(overlap_kvfs, "storage.local://core/space/state.db") as ov_db:
            ov_reg = SpaceRegistry(
                overlap_kvfs,
                ov_db,
                static_specs=(
                    SpaceSpec(
                        space_id=SpaceId("rogue", "readonly"),
                        entries=(SemanticUri.parse("project://"),),
                        include=("*",),
                        watch=False,
                    ),
                    SpaceSpec(
                        space_id=SpaceId("rogue", "gitignore"),
                        entries=(SemanticUri.parse("project://"),),
                        include=("yscb.config.json", "yscb.py", "yscb://.modules/", "config://other/secret.json", "build_out/"),
                        watch=False,
                    ),
                ),
            )
            rogue_ro_rels = {str(e.rel_path) for e in ov_reg.iter_files("rogue/readonly")}
            check("app.py" in rogue_ro_rels, f"Expected business file in rogue/readonly: {rogue_ro_rels}")
            for protected_rel in ("yscb.config.json", "yscb.py", ".gitignore"):
                check(protected_rel not in rogue_ro_rels, f"Control-plane file {protected_rel} leaked into non-core space!")
                check(
                    not ov_reg.match_path("rogue/readonly", HostPath(overlap_ws / protected_rel)).matched,
                    f"match_path must exclude {protected_rel} for non-core spaces",
                )
            check(
                not any(r.startswith((".yscb/", ".git/")) for r in rogue_ro_rels),
                f".yscb or .git leaked into non-core space: {rogue_ro_rels}",
            )
            ov_gi = GitignoreMaterializer(ov_reg, overlap_kvfs).sync()
            rogue_gi_pats = ov_gi.groups.get("rogue", ())
            check(rogue_gi_pats == ("build_out/",), f"Expected rogue gitignore carve-out to leave only build_out/, got {rogue_gi_pats}")

        cleared_cnt = reg_restarted.clear_dynamic_spaces(aw_mod)
        check(cleared_cnt == 2, f"Expected 2 dynamic spaces cleared, got {cleared_cnt}")
        third_sync = materializer.sync()
        check(third_sync.changed is True and "agents-workflow" not in third_sync.groups)
        check("# [agents-workflow]" not in kernel_vfs.read_text(gi_uri))
        check("# Custom user header" in kernel_vfs.read_text(gi_uri))


def _verify_space_scanner_policies_racy_clean_and_cursors(suite_root: Path) -> None:
    ws_scan = suite_root / "space_scanner"
    fx_scan = _provision_vfs_hub(ws_scan, with_project=True)
    hub = fx_scan.hub
    proj_hp = fx_scan.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return
    proj_dir = proj_hp.path
    kernel_vfs = hub.for_kernel()

    code_dir = proj_dir / "code"
    code_dir.mkdir(parents=True, exist_ok=True)
    small_py = code_dir / "small.py"
    large_bin = code_dir / "large_asset.py"
    gen_py = code_dir / "schema.generated.py"

    small_payload = b"x = 42\n"
    large_payload = (b"H" * 65536) + (b"M" * 200000) + (b"T" * 65536)
    check(len(large_payload) > 256 * 1024)
    atomic_write_bytes(HostPath(small_py), small_payload)
    atomic_write_bytes(HostPath(large_bin), large_payload)
    atomic_write_bytes(HostPath(gen_py), b"GENERATED = 1\n")

    adapt_spec = SpaceSpec(
        space_id=SpaceId("project", "code_adapt"),
        entries=(SemanticUri.parse("project://code"),),
        include=("*.py",),
        hash_policy=HashPolicy.ADAPTIVE,
    )
    full_spec = SpaceSpec(
        space_id=SpaceId("project", "code_full"),
        entries=(SemanticUri.parse("project://code"),),
        include=("*.py",),
        hash_policy=HashPolicy.FULL_HASH,
    )
    stat_spec = SpaceSpec(
        space_id=SpaceId("project", "code_stat"),
        entries=(SemanticUri.parse("project://code"),),
        include=("*.py",),
        hash_policy=HashPolicy.STAT_ONLY,
    )

    with ModuleDatabase(kernel_vfs, "storage.local://core/space/state.db") as state_db:
        reg = SpaceRegistry(kernel_vfs, state_db, static_specs=(adapt_spec, full_spec, stat_spec))
        adapt_entries = {str(e.rel_path): e for e in reg.iter_files("project/code_adapt")}
        full_entries = {str(e.rel_path): e for e in reg.iter_files("project/code_full")}
        stat_entries = {str(e.rel_path): e for e in reg.iter_files("project/code_stat")}

        check(isinstance(adapt_entries["code/small.py"], SpaceFileEntry))
        check(
            adapt_entries["code/small.py"].content_hash == full_entries["code/small.py"].content_hash,
            "ADAPTIVE <= 256 KiB must match FULL_HASH Blake2b-128 digest",
        )
        check(
            adapt_entries["code/large_asset.py"].content_hash != full_entries["code/large_asset.py"].content_hash,
            "ADAPTIVE > 256 KiB sparse sample digest must use domain-separated head/middle/tail sampling",
        )
        check(len(stat_entries["code/small.py"].content_hash) == 32)

        scanner = SpaceScanner(reg, state_db)
        init_status = scanner.status("project/code_adapt")
        check(isinstance(init_status, SpaceStatusSnapshot) and init_status.generation == SnapshotGen(0))

        batch_initial = scanner.scan("project/code_adapt")
        check(
            isinstance(batch_initial, SpaceDiffBatch)
            and batch_initial.from_gen == SnapshotGen(0)
            and batch_initial.to_gen == SnapshotGen(1)
            and batch_initial.has_changes
            and len(batch_initial.added) == 3
        )
        batch_noop = scanner.scan("project/code_adapt")
        check((not batch_noop.has_changes) and batch_noop.to_gen == SnapshotGen(1))

        racy_file = code_dir / "racy.py"
        racy_file.write_bytes(b"alpha_1")
        batch_racy_add = scanner.scan("project/code_adapt")
        check(batch_racy_add.to_gen == SnapshotGen(2) and SpacePath("code/racy.py") in batch_racy_add.added)
        def _pin_racy_mtime_to_snapshot(target_file: Path) -> int:
            for _ in range(3):
                with state_db.read_snapshot() as cur_snap:
                    ts_row = cur_snap.query_one(
                        "SELECT updated_at_ns FROM space_snapshots WHERE target_key = ?",
                        ("project/code_adapt",),
                    )
                check(ts_row is not None and type(ts_row[0]) is int)
                snap_ts = int(ts_row[0]) if ts_row is not None and type(ts_row[0]) is int else 0
                os.utime(target_file, ns=(snap_ts, snap_ts))
                actual_mt = int(target_file.stat().st_mtime_ns)
                _ = scanner.scan("project/code_adapt")
                with state_db.read_snapshot() as post_snap:
                    post_row = post_snap.query_one(
                        "SELECT updated_at_ns FROM space_snapshots WHERE target_key = ?",
                        ("project/code_adapt",),
                    )
                post_ts = int(post_row[0]) if post_row is not None and type(post_row[0]) is int else 0
                if actual_mt >= post_ts - 10_000_000:
                    return actual_mt
            raise AssertionError("Failed to pin target file mtime inside snapshot Racy-Clean window")

        pinned_racy_ns = _pin_racy_mtime_to_snapshot(racy_file)

        racy_file.write_bytes(b"bravo_2")
        os.utime(racy_file, ns=(pinned_racy_ns, pinned_racy_ns))
        batch_racy_mod = scanner.scan("project/code_adapt")
        check(
            batch_racy_mod.to_gen == SnapshotGen(3) and batch_racy_mod.modified == (SpacePath("code/racy.py"),),
            f"Racy-Clean (<20ms) protection failed to detect same-mtime/same-size rewrite: {batch_racy_mod}",
        )

        with scanner.consume_diff("project/code_adapt", "ast") as ast_first:
            check(ast_first.from_gen == SnapshotGen(0) and ast_first.to_gen == SnapshotGen(3))
            check(len(ast_first.added) == 4 and not ast_first.modified and not ast_first.deleted)

        extra_py = code_dir / "patched.py"
        atomic_write_bytes(HostPath(extra_py), b"patched = True\n")
        atomic_write_bytes(HostPath(small_py), b"x = 999\n")
        unwatched_spec = SpaceSpec(
            space_id=SpaceId("project", "code_unwatched"),
            entries=(SemanticUri.parse("project://code"),),
            include=("*.py",),
            watch=False,
            hash_policy=HashPolicy.STAT_ONLY,
        )
        reg.reload(static_specs=(adapt_spec, full_spec, stat_spec, unwatched_spec))
        _ = scanner.scan("project/code_unwatched")
        patched_batches = scanner.patch_paths(frozenset({HostPath(extra_py), HostPath(small_py)}))
        patched_ids = {b.space_id for b in patched_batches}
        check(
            SpaceId("project", "code_full") not in patched_ids,
            f"Unscanned watch=True space must be skipped by patch_paths until explicitly scanned: {patched_ids}",
        )
        check(
            SpaceId("project", "code_unwatched") not in patched_ids,
            f"watch=False space must not be mutated by patch_paths: {patched_ids}",
        )
        adapt_patch = next(b for b in patched_batches if b.space_id == SpaceId("project", "code_adapt"))
        new_sub_pkg = code_dir / "moved_pkg"
        new_sub_pkg.mkdir(parents=True, exist_ok=True)
        (new_sub_pkg / "fresh_mod.py").write_text("fresh = 1\n", encoding="utf-8")
        dir_batches = scanner.patch_paths(frozenset({HostPath(new_sub_pkg)}))
        adapt_dir_patch = next(b for b in dir_batches if b.space_id == SpaceId("project", "code_adapt"))
        check(
            SpacePath("code/moved_pkg/fresh_mod.py") in adapt_dir_patch.added,
            f"Directory-level patch_paths missed newly created *.py subdirectory: {adapt_dir_patch}",
        )
        check(adapt_patch.from_gen == SnapshotGen(3) and adapt_patch.to_gen == SnapshotGen(4))
        check(adapt_patch.added == (SpacePath("code/patched.py"),))
        check(adapt_patch.modified == (SpacePath("code/small.py"),))
        check(adapt_patch.dirty_files == (SpacePath("code/patched.py"), SpacePath("code/small.py")))

        ast_delta = scanner.diff("project/code_adapt", "ast")
        check(
            ast_delta.from_gen == SnapshotGen(3)
            and ast_delta.to_gen == SnapshotGen(5)
            and ast_delta.added == (SpacePath("code/moved_pkg/fresh_mod.py"), SpacePath("code/patched.py"))
            and ast_delta.modified == (SpacePath("code/small.py"),)
        )
        kdb_full_delta = scanner.diff("project/code_adapt", "kdb")
        check(kdb_full_delta.from_gen == SnapshotGen(0) and kdb_full_delta.to_gen == SnapshotGen(5))
        check(len(kdb_full_delta.added) == 6)

        caught_consumer_err = False
        try:
            with scanner.consume_diff("project/code_adapt", "kdb") as _failing_batch:
                raise RuntimeError("simulated downstream consumer failure")
        except RuntimeError:
            caught_consumer_err = True
        check(caught_consumer_err)

        status_after_fail = scanner.status("project/code_adapt")
        cursor_ids = tuple(c.consumer_id for c in status_after_fail.cursors)
        check(cursor_ids == ("ast",), f"Failed consume_diff must not persist kdb cursor: {status_after_fail.cursors}")
        check(isinstance(status_after_fail.cursors[0], ConsumerCursor))

        check(scanner.ack_cursor("project/code_adapt", "ast", ast_delta) is True)
        check(scanner.ack_cursor("project/code_adapt", "kdb", kdb_full_delta) is True)

        db_gen_before_short = state_db.committed_gen()
        check(
            scanner.ack_cursor("project/code_adapt", "kdb", kdb_full_delta) is False,
            "Unchanged ack_cursor must short-circuit via SnapshotReader and return False",
        )
        check(state_db.committed_gen() == db_gen_before_short)

        narrowed_adapt = SpaceSpec(
            space_id=SpaceId("project", "code_adapt"),
            entries=(SemanticUri.parse("project://code"),),
            include=("*.py",),
            exclude=("*.generated.py",),
            hash_policy=HashPolicy.ADAPTIVE,
        )
        reg.reload(static_specs=(narrowed_adapt, full_spec, stat_spec, unwatched_spec))
        cfg_del_batch = scanner.scan("project/code_adapt")
        check(
            cfg_del_batch.to_gen == SnapshotGen(6)
            and cfg_del_batch.deleted == (SpacePath("code/schema.generated.py"),),
            f"Config hash change must emit newly excluded files as deleted: {cfg_del_batch}",
        )
        ast_del_diff = scanner.diff("project/code_adapt", "ast")
        check(ast_del_diff.deleted == (SpacePath("code/schema.generated.py"),))

        pre_cancelled = CancellationToken()
        pre_cancelled.cancel(reason="abort_scan")
        caught_scan_cancel = False
        try:
            _ = scanner.scan("project/code_adapt", force=True, cancel_token=pre_cancelled)
        except TaskCancelledException:
            caught_scan_cancel = True
        check(caught_scan_cancel, "Pre-cancelled scan must raise TaskCancelledException")

        stale_old_batch = SpaceDiffBatch(
            space_id=SpaceId("project", "code_adapt"),
            from_gen=SnapshotGen(0),
            to_gen=SnapshotGen(1),
            config_hash=cfg_del_batch.config_hash,
            merkle_root="stale",
        )
        check(
            scanner.ack_cursor("project/code_adapt", "ast", stale_old_batch) is False,
            "Monotonic ack_cursor guard must reject stale lower-generation batch",
        )
        with scanner.consume_diff("project/code_adapt", "fresh_slow") as slow_b1:
            check(slow_b1.from_gen == SnapshotGen(0) and slow_b1.to_gen == SnapshotGen(6))
            late_py = code_dir / "late_during_inflight.py"
            late_py.write_text("late = 1\n", encoding="utf-8")
            _ = scanner.scan("project/code_adapt")
            with scanner.consume_diff("project/code_adapt", "ast") as fast_ast:
                check(fast_ast.to_gen == SnapshotGen(7))
        slow_b2 = scanner.diff("project/code_adapt", "fresh_slow")
        check(
            slow_b2.from_gen == SnapshotGen(6)
            and slow_b2.to_gen == SnapshotGen(7)
            and slow_b2.added == (SpacePath("code/late_during_inflight.py"),),
            f"In-flight consumer lost intermediate change log during fast peer ack: {slow_b2}",
        )

        removed_kdb = scanner.clean("project/code_adapt", consumer_id="kdb")
        check(removed_kdb == 1)

        inflight_pre_clean = scanner.diff("project/code_adapt", "stale_inflight")
        check(inflight_pre_clean.to_gen == SnapshotGen(7))
        removed_space = scanner.clean("project/code_adapt")
        check(removed_space >= 1 and scanner.status("project/code_adapt").generation == SnapshotGen(0))

        rebuilt_after_clean = scanner.scan("project/code_adapt")
        check(
            rebuilt_after_clean.from_gen == SnapshotGen(0)
            and rebuilt_after_clean.to_gen == SnapshotGen(8),
            f"clean() must preserve monotonic generation floor across rebuild: {rebuilt_after_clean}",
        )
        check(
            scanner.ack_cursor("project/code_adapt", "stale_inflight", inflight_pre_clean) is False,
            "Stale pre-clean batch must be rejected by ack_cursor after clean()",
        )
        post_clean_py = code_dir / "post_clean_delta.py"
        post_clean_py.write_text("post_clean = True\n", encoding="utf-8")
        post_clean_scan = scanner.scan("project/code_adapt")
        check(post_clean_scan.to_gen == SnapshotGen(9))
        fresh_diff_after_clean = scanner.diff("project/code_adapt", "stale_inflight")
        check(
            fresh_diff_after_clean.from_gen == SnapshotGen(0)
            and fresh_diff_after_clean.to_gen == SnapshotGen(9)
            and SpacePath("code/post_clean_delta.py") in fresh_diff_after_clean.added,
            f"Post-clean diff lost delta: {fresh_diff_after_clean}",
        )

        neg_non_py = SpaceSpec(
            space_id=SpaceId("project", "neg_non_py"),
            entries=(SemanticUri.parse("project://code"),),
            include=("*",),
            exclude=("*.py",),
        )
        composed_code = SpaceSpec(
            space_id=SpaceId("project", "composed_code"),
            entries=(SemanticUri.parse("project://code"),),
            include=("*",),
            compose=("!project/neg_non_py",),
        )
        single_file_spec = SpaceSpec(
            space_id=SpaceId("project", "single_entry_doc"),
            entries=(SemanticUri.parse("project://code/small.py"),),
            include=("*",),
        )
        host_anc_spec = SpaceSpec(
            space_id=SpaceId("project", "host_ancestor_view"),
            entries=(SemanticUri.parse("yscb.host://"),),
            include=("code/small.py",),
        )
        reg.reload(static_specs=(narrowed_adapt, full_spec, stat_spec, unwatched_spec, neg_non_py, composed_code, single_file_spec, host_anc_spec))
        check(
            reg.resolve_file_path("project/single_entry_doc", "code/small.py") == HostPath(small_py),
            "Single-file entry inside project subdirectory failed resolve_file_path symmetry",
        )
        check(
            reg.resolve_file_path("project/host_ancestor_view", "code/small.py") == HostPath(small_py),
            "Ancestor directory entry above project_root failed resolve_file_path symmetry",
        )
        check(
            reg.match_path("core/workspace", HostPath(fx_scan.yscb_root.path / ".modules")).matched is False,
            "URI coordinate wildcard yscb://.modules/** must exclude .modules root directory itself",
        )
        _ = scanner.scan("project/composed_code")
        neg_comp_sub = code_dir / "neg_comp_dir"
        neg_comp_sub.mkdir(parents=True, exist_ok=True)
        (neg_comp_sub / "kept_inside.py").write_text("kept = 1\n", encoding="utf-8")
        (neg_comp_sub / "ignored_note.txt").write_text("ignored\n", encoding="utf-8")
        comp_dir_batches = scanner.patch_paths(frozenset({HostPath(neg_comp_sub)}))
        comp_patch = next((b for b in comp_dir_batches if b.space_id == SpaceId("project", "composed_code")), None)
        check(
            comp_patch is not None
            and comp_patch.added == (SpacePath("code/neg_comp_dir/kept_inside.py"),),
            f"patch_paths missed new subdir on space with negative compose: {comp_dir_batches}",
        )

        racy_cross_a = code_dir / "cross_racy_a.py"
        racy_cross_b = code_dir / "cross_racy_b.py"
        racy_cross_a.write_bytes(b"cross_1")
        racy_cross_b.write_bytes(b"other_1")
        _ = scanner.scan("project/code_adapt")
        cr_ts = _pin_racy_mtime_to_snapshot(racy_cross_a)
        racy_cross_a.write_bytes(b"cross_2")
        os.utime(racy_cross_a, ns=(cr_ts, cr_ts))
        time.sleep(0.025)
        racy_cross_b.write_bytes(b"other_2_updated")
        _ = scanner.patch_paths(frozenset({HostPath(racy_cross_b)}))
        cross_inc_batch = scanner.scan("project/code_adapt")
        check(
            SpacePath("code/cross_racy_a.py") in cross_inc_batch.modified,
            f"Single-file patch_paths clobbered Racy-Clean updated_at_ns for untouched file: {cross_inc_batch}",
        )
        check(
            scanner.ack_cursor("project/code_adapt", "brand_new_consumer", cross_inc_batch) is False,
            "ack_cursor must reject non-contiguous single-step scan batch for uninitialized consumer",
        )

        ext_nested_root = fx_scan.host_dir.path / "ext_nested"
        (ext_nested_root / "sub").mkdir(parents=True, exist_ok=True)
        (ext_nested_root / "sub" / "cfg.json").write_text('{"ok":1}\n', encoding="utf-8")
        (ext_nested_root / "sub" / "cfg.yaml").write_text("ok: 1\n", encoding="utf-8")
        ext_dup_one = fx_scan.host_dir.path / "dup_one" / "pkg"
        ext_dup_two = fx_scan.host_dir.path / "dup_two" / "pkg"
        ext_dup_one.mkdir(parents=True, exist_ok=True)
        ext_dup_two.mkdir(parents=True, exist_ok=True)
        (ext_dup_one / "shared.py").write_text("one = 1\n", encoding="utf-8")
        (ext_dup_two / "shared.py").write_text("two = 2\n", encoding="utf-8")

        mod_a_cache_gen = fx_scan.yscb_root.path / ".cache" / "mod-a" / "gen"
        mod_a_cache_gen.mkdir(parents=True, exist_ok=True)
        gen_art = mod_a_cache_gen / "out.json"
        gen_art.write_text('{"gen":true}\n', encoding="utf-8")

        sp_ext_parent = SpaceSpec(
            space_id=SpaceId("mod-a", "assets"),
            entries=(SemanticUri.parse("yscb.host://ext_nested"),),
            include=("*.json",),
        )
        sp_ext_child = SpaceSpec(
            space_id=SpaceId("mod-b", "assets"),
            entries=(SemanticUri.parse("yscb.host://ext_nested/sub"),),
            include=("*.yaml",),
        )
        sp_dup_first = SpaceSpec(
            space_id=SpaceId("mod-a", "dup_src"),
            entries=(SemanticUri.parse("yscb.host://dup_one/pkg"),),
            include=("*.py",),
        )
        sp_dup_second = SpaceSpec(
            space_id=SpaceId("mod-b", "dup_src"),
            entries=(SemanticUri.parse("yscb.host://dup_two/pkg"),),
            include=("*.py",),
        )
        sp_dup_merged = SpaceSpec(
            space_id=SpaceId("project", "dup_merged"),
            entries=(),
            compose=("mod-a/dup_src", "mod-b/dup_src", "!mod-a/dup_src"),
        )
        sp_preset_leaf = SpaceSpec(
            space_id=SpaceId("mod-a", "gen_preset"),
            entries=(),
            include=("cache://@/gen/**",),
        )
        sp_preset_mid = SpaceSpec(
            space_id=SpaceId("mod-b", "mid_preset"),
            entries=(),
            presets=("mod-a/gen_preset",),
        )
        sp_preset_consumer = SpaceSpec(
            space_id=SpaceId("project", "all_gen"),
            entries=(SemanticUri.parse("cache://mod-a"),),
            presets=("mod-b/mid_preset",),
        )
        reg.reload(
            static_specs=(
                narrowed_adapt,
                sp_ext_parent,
                sp_ext_child,
                sp_dup_first,
                sp_dup_second,
                sp_dup_merged,
                sp_preset_leaf,
                sp_preset_mid,
                sp_preset_consumer,
            )
        )
        asset_rels = tuple(e.rel_path for e in reg.iter_files("/assets"))
        for a_rel in asset_rels:
            resolved_asset = reg.resolve_file_path("/assets", a_rel)
            check(resolved_asset.path.is_file(), f"Composed space resolve_file_path symmetry failed for {a_rel}")
        dup_merged_entries = tuple(reg.iter_files("project/dup_merged"))
        check(
            len(dup_merged_entries) == 1
            and dup_merged_entries[0].abs_path == HostPath(ext_dup_two / "shared.py")
            and reg.resolve_file_path("project/dup_merged", "pkg/shared.py") == HostPath(ext_dup_two / "shared.py"),
            f"Post-neg_compose deduplication failed to retain second member candidate: {dup_merged_entries}",
        )
        gen_explain = reg.match_path("project/all_gen", HostPath(gen_art))
        check(
            gen_explain.matched and gen_explain.source_space == SpaceId("mod-a", "gen_preset"),
            f"Multi-hop preset inheritance lost original '@/ ' owner or source_space: {gen_explain}",
        )
        if os.name != "nt":
            sym_in_code = code_dir / "sym_probe.py"
            os.symlink(small_py, sym_in_code)
            fifo_in_code = code_dir / "fifo_probe.py"
            os.mkfifo(fifo_in_code, 0o600)
            try:
                sym_exp = reg.match_path("project/code_adapt", SemanticUri.parse("project://code/sym_probe.py"))
                check(
                    (not sym_exp.matched) and sym_exp.reason == "symlink_rejected",
                    f"SemanticUri symlink must return symlink_rejected instead of raising: {sym_exp}",
                )
                fifo_exp = reg.match_path("project/code_adapt", HostPath(fifo_in_code))
                check(
                    (not fifo_exp.matched) and fifo_exp.reason == "non_regular_file",
                    f"Existing FIFO node must not match file space: {fifo_exp}",
                )
            finally:
                sym_in_code.unlink(missing_ok=True)
                fifo_in_code.unlink(missing_ok=True)



def _verify_cross_mount_boundaries_and_space_algebra_invariants(suite_root: Path) -> None:
    inv_root = suite_root / "invariants_suite"
    inv_host = inv_root / "repo"
    inv_yscb = inv_host / ".yscb"
    inv_host.mkdir(parents=True, exist_ok=True)
    inv_yscb.mkdir(parents=True, exist_ok=True)

    for bad_scheme in ("1bad", "a..b", "_lead", "-lead", ".lead", "trail.", "Upper"):
        assert_raises_val_error(lambda s=bad_scheme: MountRule(scheme=s))
        assert_raises_val_error(
            lambda s=bad_scheme: PhysicalDirectoryProvider(
                s, HostPath(inv_host), base_capabilities=VfsCapabilities.READABLE
            )
        )
        assert_raises_val_error(lambda s=bad_scheme: MemoryVfsProvider(s))

    ro_phys_dir = inv_root / "ro_phys"
    ro_phys_dir.mkdir(parents=True, exist_ok=True)
    (ro_phys_dir / "seed.txt").write_text("seed", encoding="utf-8")
    ro_phys = PhysicalDirectoryProvider(
        "vendor.ro",
        HostPath(ro_phys_dir),
        base_capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    expect_yscb_code(
        lambda: ro_phys.write_bytes_atomic(SemanticUri.parse("vendor.ro://new.txt"), b"x"),
        ErrorCode.READONLY_VIOLATION,
    )
    expect_yscb_code(lambda: ro_phys.delete(SemanticUri.parse("vendor.ro://seed.txt")), ErrorCode.READONLY_VIOLATION)
    expect_yscb_code(
        lambda: ro_phys.move(SemanticUri.parse("vendor.ro://seed.txt"), SemanticUri.parse("vendor.ro://moved.txt")),
        ErrorCode.READONLY_VIOLATION,
    )
    expect_yscb_code(lambda: ro_phys.mkdir(SemanticUri.parse("vendor.ro://sub")), ErrorCode.READONLY_VIOLATION)

    shared_store_alias = MountRule(
        scheme="shared.store",
        target_uri=SemanticUri.parse("storage://shared_pool"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    plans_alias = MountRule(
        scheme="workflow.plans",
        target_uri=SemanticUri.parse("project://plans"),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    nested_ro_mount_dir = inv_host / "vendor_locked"
    nested_ro_mount_dir.mkdir(parents=True, exist_ok=True)
    nested_ro_rule = MountRule(
        scheme="vendor.locked",
        target_path=HostPath(nested_ro_mount_dir),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    std_rules = build_standard_mount_rules(
        HostPath(inv_host),
        HostPath(inv_yscb),
        project_root=HostPath(inv_host),
        extra_rules=(shared_store_alias, plans_alias, nested_ro_rule),
    )
    colocated_hub = VfsHub(
        UriMountTable(std_rules),
        echo_guard=VfsEchoGuard(ttl_sec=10.0, max_entries=2048),
        access_policy=AccessPolicy(
            extra_writable_schemes={ModuleId("mod-a"): frozenset({"shared.store", "workflow.plans"})}
        ),
    )
    kern = colocated_hub.for_kernel()
    mod_a = colocated_hub.for_module(ModuleId("mod-a"))
    mod_b = colocated_hub.for_module(ModuleId("mod-b"))

    kern.write_text("module://mod-a/entry.py", "kernel_owned = True\n")
    kern.write_text("storage://mod-b/secret.json", '{"owner":"mod-b"}\n')
    kern.write_text("config://core/settings.json", '{"k":1}\n')
    kern.write_text("vendor.locked://pinned.txt", "locked\n")

    expect_yscb_code(
        lambda: mod_a.write_text("project://.yscb/.modules/mod-a/entry.py", "tamper"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: mod_a.write_text("project://.yscb/storage/mod-b/secret.json", "tamper"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: mod_a.write_text("project://.yscb/config/core/settings.json", "tamper"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: mod_a.write_text("project://vendor_locked/pinned.txt", "tamper"),
        ErrorCode.READONLY_VIOLATION,
    )
    expect_yscb_code(
        lambda: mod_a.delete("project://.yscb", recursive=True),
        ErrorCode.ACCESS_DENIED,
    )
    mod_a.write_text("project://.yscb/storage/mod-a/own_ok.txt", "allowed\n")
    check(mod_a.read_text("storage://@/own_ok.txt") == "allowed\n")

    mod_a.write_text("shared.store://doc.txt", "pool_ok\n")
    check(kern.read_text("storage://shared_pool/doc.txt") == "pool_ok\n")
    expect_yscb_code(lambda: mod_b.write_text("shared.store://doc.txt", "denied"), ErrorCode.ACCESS_DENIED)

    mod_a.mkdir("workflow.plans://")
    expect_yscb_code(lambda: mod_a.write_text("workflow.plans://", "root_write"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: kern.write_text("workflow.plans://", "root_write"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.delete("workflow.plans://"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: kern.delete("workflow.plans://", recursive=True), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.move("project://", "project://"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_a.move("workflow.plans://", "workflow.plans://"), ErrorCode.ACCESS_DENIED)

    mod_a.write_text("project://dir_echo/sub/leaf.txt", "echo_payload\n")
    leaf_src_hp = HostPath(inv_host / "dir_echo" / "sub" / "leaf.txt")
    mod_a.move("project://dir_echo", "project://dir_moved")
    leaf_dst_hp = HostPath(inv_host / "dir_moved" / "sub" / "leaf.txt")
    leaf_dst_st = os.lstat(str(leaf_dst_hp))
    check(
        colocated_hub.echo_guard.is_suppressed(leaf_src_hp, -1, -1, -1),
        "Directory move must record tombstone echo for nested regular files at source",
    )
    check(
        colocated_hub.echo_guard.is_suppressed(
            leaf_dst_hp,
            int(leaf_dst_st.st_mtime_ns),
            int(leaf_dst_st.st_size),
            int(leaf_dst_st.st_ino),
        ),
        "Directory move must record post-move stat echo for nested regular files at destination",
    )
    check(mod_a.delete("project://dir_moved", recursive=True))
    check(
        colocated_hub.echo_guard.is_suppressed(leaf_dst_hp, -1, -1, -1),
        "Recursive directory delete must record tombstone echo for nested regular files",
    )

    ext_root = inv_root / "ext_watch_src"
    (ext_root / "pkg" / "deep").mkdir(parents=True, exist_ok=True)
    (ext_root / "root_readme.md").write_text("root_doc\n", encoding="utf-8")
    (ext_root / "pkg" / "top.py").write_text("top = 1\n", encoding="utf-8")
    (ext_root / "pkg" / "deep" / "nested.py").write_text("nested = 1\n", encoding="utf-8")
    (ext_root / "gen" / "unit").mkdir(parents=True, exist_ok=True)
    (ext_root / "gen" / "unit" / "out").write_text("regular_file_not_dir\n", encoding="utf-8")
    (ext_root / "gen" / "real" / "out").mkdir(parents=True, exist_ok=True)
    (ext_root / "gen" / "real" / "out" / "artifact.json").write_text("{}\n", encoding="utf-8")
    (ext_root / "demorgan" / "sub").mkdir(parents=True, exist_ok=True)
    (ext_root / "demorgan" / "sub" / "a.keep.py").write_text("keep = 1\n", encoding="utf-8")
    (ext_root / "demorgan" / "sub" / "b.drop.py").write_text("drop = 1\n", encoding="utf-8")

    ext_rule = MountRule(
        scheme="ext.src",
        target_path=HostPath(ext_root),
        capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH,
    )
    sp_hub = VfsHub(
        UriMountTable(
            build_standard_mount_rules(
                HostPath(inv_host),
                HostPath(inv_yscb),
                project_root=HostPath(inv_host),
                extra_rules=(ext_rule,),
            )
        )
    )
    sp_kern = sp_hub.for_kernel()

    seg_glob_spec = SpaceSpec(
        space_id=SpaceId("project", "seg_glob"),
        entries=(SemanticUri.parse("ext.src://"),),
        include=("pkg/*.py", "gen/*/out/**"),
        watch=False,
    )
    preset_keep = SpaceSpec(
        space_id=SpaceId("mod-a", "keep_py"),
        include=("*.keep.py",),
    )
    preset_drop_py = SpaceSpec(
        space_id=SpaceId("mod-a", "drop_py_except_keep"),
        include=("sub/**",),
        presets=("!mod-a/keep_py",),
    )
    demorgan_consumer = SpaceSpec(
        space_id=SpaceId("project", "demorgan_space"),
        entries=(SemanticUri.parse("ext.src://demorgan"),),
        include=("*",),
        presets=("!mod-a/drop_py_except_keep",),
        watch=False,
    )
    multi_path_a = SpaceSpec(
        space_id=SpaceId("mod-a", "view_outer"),
        entries=(SemanticUri.parse("ext.src://"),),
        include=("pkg/top.py",),
        watch=False,
    )
    multi_path_b = SpaceSpec(
        space_id=SpaceId("mod-b", "view_inner"),
        entries=(SemanticUri.parse("ext.src://pkg"),),
        include=("top.py",),
        watch=True,
    )
    multi_union = SpaceSpec(
        space_id=SpaceId("project", "multi_view_union"),
        compose=("mod-a/view_outer", "mod-b/view_inner"),
        watch=True,
    )

    with ModuleDatabase(sp_kern, "storage.local://core/space/inv_state.db") as sp_db:
        sp_reg = SpaceRegistry(
            sp_kern,
            sp_db,
            static_specs=(
                seg_glob_spec,
                preset_keep,
                preset_drop_py,
                demorgan_consumer,
                multi_path_a,
                multi_path_b,
                multi_union,
            ),
        )
        seg_files = {str(e.rel_path) for e in sp_reg.iter_files("project/seg_glob")}
        check(
            "ext_watch_src/pkg/top.py" in seg_files and "ext_watch_src/pkg/deep/nested.py" not in seg_files,
            f"Single-segment * glob must not cross directory separators: {seg_files}",
        )
        check(
            "ext_watch_src/gen/real/out/artifact.json" in seg_files
            and "ext_watch_src/gen/unit/out" not in seg_files,
            f"Trailing /** wildcard rule must enforce dir_only ancestor matching: {seg_files}",
        )

        dm_files = {str(e.rel_path) for e in sp_reg.iter_files("project/demorgan_space")}
        check(
            dm_files == {"demorgan/sub/a.keep.py"},
            f"Nested negated preset De Morgan evaluation failed: {dm_files}",
        )
        check(
            sp_reg.match_path("project/demorgan_space", HostPath(ext_root / "demorgan" / "sub" / "a.keep.py")).matched
            and not sp_reg.match_path(
                "project/demorgan_space", HostPath(ext_root / "demorgan" / "sub" / "b.drop.py")
            ).matched,
            "match_path disagreed with iter_files on nested negated presets",
        )

        union_rels = {str(e.rel_path) for e in sp_reg.iter_files("project/multi_view_union")}
        check(
            union_rels == {"ext_watch_src/pkg/top.py", "pkg/top.py"},
            f"Distinct SpacePaths for same physical file must both survive compose: {union_rels}",
        )
        for u_rel in union_rels:
            check(
                sp_reg.resolve_file_path("project/multi_view_union", u_rel) == HostPath(ext_root / "pkg" / "top.py"),
                f"resolve_file_path symmetry failed on multi-path union for {u_rel}",
            )

        watch_roots = sp_reg.collect_watch_roots()
        check(
            HostPath(ext_root) in watch_roots,
            f"collect_watch_roots missed unwatched space transitively composed into watched space: {watch_roots}",
        )

        top_only_spec = SpaceSpec(
            space_id=SpaceId("project", "top_level_only"),
            entries=(SemanticUri.parse("ext.src://"),),
            include=("*",),
            exclude=("*/",),
            watch=False,
        )
        subdirs_only_spec = SpaceSpec(
            space_id=SpaceId("project", "subdirs_only"),
            entries=(SemanticUri.parse("ext.src://"),),
            include=("*/",),
            watch=False,
        )
        sp_reg.reload(
            static_specs=(
                seg_glob_spec,
                preset_keep,
                preset_drop_py,
                demorgan_consumer,
                multi_path_a,
                multi_path_b,
                multi_union,
                top_only_spec,
                subdirs_only_spec,
            )
        )
        top_only_files = {str(e.rel_path) for e in sp_reg.iter_files("project/top_level_only")}
        check(
            top_only_files == {"ext_watch_src/root_readme.md"},
            f"Universal dir-only exclude ('*/') must keep root-level files without pruning entry root: {top_only_files}",
        )
        check(
            sp_reg.resolve_file_path("project/top_level_only", "ext_watch_src/root_readme.md")
            == HostPath(ext_root / "root_readme.md"),
            "resolve_file_path must match iter_files for top_level_only space",
        )
        sp_scanner = SpaceScanner(sp_reg, sp_db)
        top_scan_batch = sp_scanner.scan("project/top_level_only")
        check(
            top_scan_batch.added == (SpacePath("ext_watch_src/root_readme.md"),),
            f"SpaceScanner.scan mismatched top_level_only files: {top_scan_batch}",
        )
        check(
            not sp_reg.match_path("project/subdirs_only", SemanticUri.parse("ext.src://")).matched,
            "Universal dir-only include ('*/') must not match entry root directory itself",
        )
        check(
            sp_reg.match_path("project/subdirs_only", SemanticUri.parse("ext.src://pkg")).matched
            and sp_reg.match_path("project/subdirs_only", SemanticUri.parse("ext.src://pkg/top.py")).matched
            and not sp_reg.match_path("project/subdirs_only", SemanticUri.parse("ext.src://root_readme.md")).matched,
            "Universal dir-only include ('*/') subdirectory vs root-file matching failed",
        )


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

    plans_dir = proj_hp.path / "plans"
    (plans_dir / "sub").mkdir(parents=True, exist_ok=True)
    (plans_dir / "nested" / "deep").mkdir(parents=True, exist_ok=True)
    (plans_dir / "x" / "out").mkdir(parents=True, exist_ok=True)
    (plans_dir / "guide.md").write_text("# guide\n", encoding="utf-8")
    (plans_dir / "notes.txt").write_text("notes\n", encoding="utf-8")
    (plans_dir / "sub" / "other.md").write_text("# other\n", encoding="utf-8")
    (plans_dir / "nested" / "deep" / "spec.md").write_text("# spec\n", encoding="utf-8")
    (plans_dir / "x" / "out" / "art.json").write_text("{}\n", encoding="utf-8")
    (plans_dir / "y").mkdir(parents=True, exist_ok=True)
    (plans_dir / "y" / "out").write_text("file_not_dir\n", encoding="utf-8")

    uri_glob_spec = SpaceSpec(
        space_id=SpaceId("project", "uri_glob_check"),
        entries=(SemanticUri.parse("project://plans"),),
        include=(
            "project://plans/*.md",
            "project://plans/nested/**/*.md",
            "project://plans/*/out/**",
        ),
        watch=False,
    )
    with ModuleDatabase(kern, "storage.local://core/space/uri_glob_state.db") as sp_db:
        sp_reg = SpaceRegistry(kern, sp_db, static_specs=(uri_glob_spec,))
        matched_rels = {str(e.rel_path) for e in sp_reg.iter_files("project/uri_glob_check")}
        expected_rels = {"plans/guide.md", "plans/nested/deep/spec.md", "plans/x/out/art.json"}
        check(
            matched_rels == expected_rels,
            f"URI coordinate glob mismatch (POSIX leading slash): expected {expected_rels}, got {matched_rels}",
        )
        check(sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "guide.md")).matched)
        check(sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "nested" / "deep" / "spec.md")).matched)
        check(sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "x" / "out" / "art.json")).matched)
        check(not sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "notes.txt")).matched)
        check(not sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "sub" / "other.md")).matched)
        check(not sp_reg.match_path("project/uri_glob_check", HostPath(plans_dir / "y" / "out")).matched)


def _find_profiler_node(root: ProfilerNodeSnapshot, path: str) -> Optional[ProfilerNodeSnapshot]:
    cur = root
    for seg in path.split("/"):
        nxt = next((ch for ch in cur.children if ch.name == seg), None)
        if nxt is None:
            return None
        cur = nxt
    return cur


def _assert_profiler_scope_recorded(root: ProfilerNodeSnapshot, path: str, *, min_calls: int = 1) -> None:
    node = _find_profiler_node(root, path)
    check(node is not None, f"Missing expected profiler scope node '{path}' under '{root.name}'")
    if node is not None:
        check(node.calls >= min_calls, f"Expected calls >= {min_calls} on '{path}', got {node.calls}")
        check(node.total_ms >= 0.0 and node.self_ms >= 0.0, f"Negative timing on '{path}': {node}")


def _verify_storage_and_space_profiler_hooks(suite_root: Path) -> None:
    prof_root = suite_root / "profiler_hooks_suite"
    fx = _provision_vfs_hub(prof_root, with_project=True)
    kern = fx.hub.for_kernel()
    mod_vfs = fx.hub.for_module(ModuleId("prof-mod"))
    proj_hp = fx.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return

    src_dir = proj_hp.path / "pkg"
    src_dir.mkdir(parents=True, exist_ok=True)
    alpha_py = src_dir / "alpha.py"
    beta_py = src_dir / "beta.py"
    atomic_write_bytes(HostPath(alpha_py), b"alpha = 1\n")
    atomic_write_bytes(HostPath(beta_py), b"beta = 2\n")

    kv_mig = SchemaMigration(
        version=1,
        description="Create metrics kv table",
        sql_statements=("CREATE TABLE metrics_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",),
    )

    db_session = ProfilerSession("DbRoot")
    with ModuleDatabase(
        mod_vfs,
        "storage.local://@/profiled.db",
        migrations=(kv_mig,),
        profiler=db_session,
    ) as prof_db:
        with prof_db.write_transaction() as tx:
            tx.execute("INSERT INTO metrics_kv (k, v) VALUES (?, ?)", ("item", "val"))
            tx.mark_generation_bumped()
        with prof_db.read_snapshot() as snap:
            row = snap.query_one("SELECT v FROM metrics_kv WHERE k = ?", ("item",))
            check(row == ("val",), f"Profiled ModuleDatabase query mismatch: {row!r}")
        _ = prof_db.checkpoint(truncate=True)

    db_snap = db_session.snapshot()
    check(isinstance(db_snap, ProfilerNodeSnapshot) and db_snap.total_ms >= 0.0)
    _assert_profiler_scope_recorded(db_snap, "Storage/Open")
    _assert_profiler_scope_recorded(db_snap, "Storage/Migrate")
    _assert_profiler_scope_recorded(db_snap, "Storage/WriteTx")
    _assert_profiler_scope_recorded(db_snap, "Storage/ReadSnap")
    _assert_profiler_scope_recorded(db_snap, "Storage/Checkpoint")

    pkg_spec = SpaceSpec(
        space_id=SpaceId("project", "pkg_src"),
        entries=(SemanticUri.parse("project://pkg"),),
        include=("*.py",),
        hash_policy=HashPolicy.FULL_HASH,
    )

    scan_session = ProfilerSession("ScanRoot")
    with ModuleDatabase(kern, "storage.local://core/space/prof_scan.db") as default_db:
        reg = SpaceRegistry(kern, default_db, static_specs=(pkg_spec,))
        scanner = SpaceScanner(reg, default_db, profiler=scan_session)
        first_batch = scanner.scan("project/pkg_src")
        check(len(first_batch.added) == 2 and first_batch.to_gen == SnapshotGen(1))
        diff_batch = scanner.diff("project/pkg_src", "idx-consumer")
        check(len(diff_batch.added) == 2)
        check(scanner.ack_cursor("project/pkg_src", "idx-consumer", diff_batch) is True)
        atomic_write_bytes(HostPath(alpha_py), b"alpha = 2\n")
        patched = scanner.patch_paths(frozenset({HostPath(alpha_py)}))
        pkg_patch = next((b for b in patched if b.space_id == SpaceId("project", "pkg_src")), None)
        check(
            pkg_patch is not None and pkg_patch.modified == (SpacePath("pkg/alpha.py"),),
            f"Expected patched SpaceDiffBatch for project/pkg_src, got {patched!r}",
        )

    scan_snap = scan_session.snapshot()
    _assert_profiler_scope_recorded(scan_snap, "Space/Scan")
    _assert_profiler_scope_recorded(scan_snap, "Space/Scan/WalkFiles")
    _assert_profiler_scope_recorded(scan_snap, "Space/Scan/HashFiles")
    _assert_profiler_scope_recorded(scan_snap, "Space/Scan/Commit")
    _assert_profiler_scope_recorded(scan_snap, "Space/Diff")
    _assert_profiler_scope_recorded(scan_snap, "Space/AckCursor")
    _assert_profiler_scope_recorded(scan_snap, "Space/PatchPaths")
    _assert_profiler_scope_recorded(scan_snap, "Space/PatchPaths/Commit")

    shared_session = ProfilerSession("SharedRoot")
    with ModuleDatabase(
        kern,
        "storage.local://core/space/prof_shared.db",
        profiler=shared_session,
    ) as shared_db:
        shared_reg = SpaceRegistry(kern, shared_db, static_specs=(pkg_spec,))
        shared_scanner = SpaceScanner(shared_reg, shared_db, profiler=shared_session)
        with shared_session.scope("Turn"):
            shared_batch = shared_scanner.scan("project/pkg_src")
            check(len(shared_batch.added) == 2)

    shared_snap = shared_session.snapshot()
    _assert_profiler_scope_recorded(shared_snap, "Turn/Space/Scan")
    _assert_profiler_scope_recorded(shared_snap, "Turn/Space/Scan/Storage/ReadSnap")
    _assert_profiler_scope_recorded(shared_snap, "Turn/Space/Scan/Commit/Storage/WriteTx")

    with ModuleDatabase(
        kern,
        "storage.local://core/space/prof_null.db",
        profiler=NullProfiler(),
    ) as null_db:
        null_reg = SpaceRegistry(kern, null_db, static_specs=(pkg_spec,))
        null_scanner = SpaceScanner(null_reg, null_db, profiler=NullProfiler())
        null_batch = null_scanner.scan("project/pkg_src")
        check(len(null_batch.added) == 2 and null_batch.to_gen == SnapshotGen(1))
        check(null_scanner.ack_cursor("project/pkg_src", "null-consumer", null_batch) is True)


def _verify_scoped_vfs_glob_and_resolve_caller_uri(base_root: Path) -> None:
    g_root = base_root / "scoped_glob_resolve"
    proj_dir = g_root / "repo"
    yscb_dir = proj_dir / "ys_codebase"
    outside_dir = g_root / "outside_area"
    (proj_dir / "sub" / "deep").mkdir(parents=True, exist_ok=True)
    (yscb_dir / ".modules" / "kdb").mkdir(parents=True, exist_ok=True)
    (yscb_dir / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (yscb_dir / ".snapshots" / "snap1").mkdir(parents=True, exist_ok=True)
    (yscb_dir / ".mirror" / "pkg").mkdir(parents=True, exist_ok=True)
    (yscb_dir / "config.local" / "mod_a").mkdir(parents=True, exist_ok=True)
    (yscb_dir / "config.local" / "mod_b").mkdir(parents=True, exist_ok=True)
    (yscb_dir / "storage.local" / "mod_a").mkdir(parents=True, exist_ok=True)
    (yscb_dir / "storage.local" / "mod_b").mkdir(parents=True, exist_ok=True)
    outside_dir.mkdir(parents=True, exist_ok=True)

    (proj_dir / "top.py").write_text("x = 1\n", encoding="utf-8")
    (proj_dir / "note1.txt").write_text("n1\n", encoding="utf-8")
    (proj_dir / "yscb.py").write_text("# launcher\n", encoding="utf-8")
    (proj_dir / "yscb.config.json").write_text("{}\n", encoding="utf-8")
    (proj_dir / "yscb.config.local.json").write_text('{"secret":1}\n', encoding="utf-8")
    (proj_dir / "sub" / "mid.py").write_text("y = 2\n", encoding="utf-8")
    (proj_dir / "sub" / "a.txt").write_text("a\n", encoding="utf-8")
    (proj_dir / "sub" / "deep" / "leaf.py").write_text("z = 3\n", encoding="utf-8")
    (proj_dir / "sub" / "deep" / "b.txt").write_text("b\n", encoding="utf-8")
    (yscb_dir / ".modules" / "kdb" / "secret.mod").write_text("s = 1\n", encoding="utf-8")
    (yscb_dir / ".venv" / "bin" / "py").write_text("py\n", encoding="utf-8")
    (yscb_dir / ".snapshots" / "snap1" / "meta.snap").write_text("s\n", encoding="utf-8")
    (yscb_dir / ".mirror" / "pkg" / "item.whl").write_text("w\n", encoding="utf-8")
    (yscb_dir / "config.local" / "mod_a" / "own.cfg").write_text("own\n", encoding="utf-8")
    (yscb_dir / "config.local" / "mod_b" / "secret.cfg").write_text("secret\n", encoding="utf-8")
    (yscb_dir / "storage.local" / "mod_a" / "own.dat").write_text("own\n", encoding="utf-8")
    (yscb_dir / "storage.local" / "mod_b" / "other.dat").write_text("other\n", encoding="utf-8")
    (outside_dir / "escape.txt").write_text("esc\n", encoding="utf-8")

    rules = build_standard_mount_rules(
        host_dir=HostPath(proj_dir),
        yscb_root=HostPath(yscb_dir),
        project_root=HostPath(proj_dir),
    )
    hub = VfsHub(UriMountTable(rules))
    vfs_a = hub.for_module(ModuleId("mod_a"))

    top_py = vfs_a.glob("project://", "*.py")
    check(
        top_py == (SemanticUri("project", "top.py"), SemanticUri("project", "yscb.py")),
        f"Single-star glob mismatch: {top_py}",
    )
    all_py = vfs_a.glob("project://", "**/*.py")
    check(
        all_py == (
            SemanticUri("project", "sub/deep/leaf.py"),
            SemanticUri("project", "sub/mid.py"),
            SemanticUri("project", "top.py"),
            SemanticUri("project", "yscb.py"),
        ),
        f"Recursive glob mismatch: {all_py}",
    )
    all_dat = vfs_a.glob("project://", "**/*.dat")
    check(
        all_dat == (
            SemanticUri("project", "ys_codebase/storage.local/mod_a/own.dat"),
            SemanticUri("project", "ys_codebase/storage.local/mod_b/other.dat"),
        ),
        f"Same-workspace storage.local read visibility mismatch through project:// glob: {all_dat}",
    )
    all_cfg = vfs_a.glob("project://", "**/*.cfg")
    check(
        all_cfg == (SemanticUri("project", "ys_codebase/config.local/mod_a/own.cfg"),),
        f"Foreign config.local leaked through project:// glob: {all_cfg}",
    )
    sub_txt = vfs_a.glob("project://sub", "**/*.txt")
    check(
        sub_txt == (SemanticUri("project", "sub/a.txt"), SemanticUri("project", "sub/deep/b.txt")),
        f"Subdir glob mismatch: {sub_txt}",
    )
    cls_match = vfs_a.glob("project://", "note[0-9].t?t")
    check(cls_match == (SemanticUri("project", "note1.txt"),), f"Char class glob mismatch: {cls_match}")
    check(vfs_a.glob("project://", "[!t]op.py") == (), "Negated char class must exclude 't'")
    check(vfs_a.glob("project://", "[^]n]ote1.txt") == (SemanticUri("project", "note1.txt"),), "Literal ^/] char class failed")
    check(vfs_a.glob("project://", "[+--z]op.py") == (), "Set-op -- inside valid range must not emit FutureWarning")
    check(vfs_a.glob("project://", "[a&&z]op.py") == (), "Set-op && inside glob class must not emit FutureWarning")
    check(vfs_a.glob("project://no_such_dir", "**/*.py") == (), "Missing dir glob must return ()")
    check(vfs_a.glob("project://top.py", "*.py") == (), "File URI glob must return ()")
    own_st = vfs_a.glob("storage.local://@", "**")
    check(own_st == (SemanticUri("storage.local", "mod_a/own.dat"),), f"Own storage glob failed: {own_st}")
    other_st = vfs_a.glob("storage.local://mod_b", "**")
    check(other_st == (SemanticUri("storage.local", "mod_b/other.dat"),), f"Foreign storage.local glob failed: {other_st}")
    for glob_denied in ("config.local://mod_b", "config.local://", "yscb://", "yscb.venv://", "snapshot://", "module.mirror://"):
        expect_yscb_code(lambda gd=glob_denied: vfs_a.glob(gd, "**"), ErrorCode.ACCESS_DENIED)
    for bad_pat in ("", "/abs/*.py", "../up/*.py", "a\\b.py", "a//b.py", "a/./b.py", "a\x00b", "[z-a].py", "[a--].py", "[!a--].py", "[a--b].py", "[a--z].py"):
        assert_raises_val_error(lambda p=bad_pat: vfs_a.glob("project://", p))

    cwd_sub = HostPath(proj_dir / "sub")
    check(vfs_a.resolve_caller_uri("./mid.py", cwd_sub) == SemanticUri("project", "sub/mid.py"))
    check(vfs_a.resolve_caller_uri("../top.py", cwd_sub) == SemanticUri("project", "top.py"))
    check(vfs_a.resolve_caller_uri(str(proj_dir / "sub" / "deep" / "leaf.py"), cwd_sub) == SemanticUri("project", "sub/deep/leaf.py"))
    check(vfs_a.resolve_caller_uri("project://sub/mid.py", cwd_sub) == SemanticUri("project", "sub/mid.py"))
    check(vfs_a.resolve_caller_uri("storage.local://@/own.dat", cwd_sub) == SemanticUri("storage.local", "mod_a/own.dat"))
    check(vfs_a.resolve_caller_uri("storage.local://mod_b/other.dat", cwd_sub) == SemanticUri("storage.local", "mod_b/other.dat"))
    check(vfs_a.resolve_caller_uri(str(yscb_dir / "storage.local" / "mod_b" / "other.dat"), cwd_sub) == SemanticUri("storage.local", "mod_b/other.dat"))
    check(vfs_a.resolve_caller_uri("module://kdb/secret.mod", cwd_sub) == SemanticUri("module", "kdb/secret.mod"))
    check(vfs_a.resolve_caller_uri(str(yscb_dir / ".modules" / "kdb" / "secret.mod"), cwd_sub) == SemanticUri("module", "kdb/secret.mod"))
    check(vfs_a.resolve_caller_uri("yscb.host://yscb.py", cwd_sub) == SemanticUri("yscb.host", "yscb.py"))
    check(vfs_a.resolve_caller_uri("yscb.host://yscb.config.json", cwd_sub) == SemanticUri("yscb.host", "yscb.config.json"))

    for bad_path in ("", "   ", "a\x00b", "a\nb", "C:rel_path", "sub/foo:stream"):
        assert_raises_val_error(lambda bp=bad_path: vfs_a.resolve_caller_uri(bp, cwd_sub))
    for denied in (
        "../../outside_area/escape.txt",
        str(outside_dir / "escape.txt"),
        "yscb://.modules/kdb/secret.mod",
        "yscb.venv://bin/py",
        str(yscb_dir / ".venv" / "bin" / "py"),
        "snapshot://snap1/meta.snap",
        "module.mirror://pkg/item.whl",
        "config.local://mod_b/secret.cfg",
        str(yscb_dir / "config.local" / "mod_b" / "secret.cfg"),
        "yscb.host://yscb.config.local.json",
        str(proj_dir / "yscb.config.local.json"),
    ):
        expect_yscb_code(lambda d=denied: vfs_a.resolve_caller_uri(d, cwd_sub), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: vfs_a.resolve_caller_uri("bogus://foo.py", cwd_sub), ErrorCode.URI_UNDEFINED)

    if os.name != "nt":
        sym_file = proj_dir / "sym_top.py"
        sym_dir = proj_dir / "sym_sub"
        os.symlink(proj_dir / "top.py", sym_file)
        os.symlink(proj_dir / "sub", sym_dir)
        try:
            expect_yscb_code(lambda: vfs_a.resolve_caller_uri("sym_top.py", HostPath(proj_dir)), ErrorCode.SECURITY_GATED)
            expect_yscb_code(lambda: vfs_a.resolve_caller_uri("project://sym_top.py", HostPath(proj_dir)), ErrorCode.SECURITY_GATED)
            expect_yscb_code(
                lambda: vfs_a.resolve_caller_uri("sym_sub/../top.py", HostPath(proj_dir)),
                ErrorCode.SECURITY_GATED,
            )
        finally:
            sym_file.unlink(missing_ok=True)
            sym_dir.unlink(missing_ok=True)



def _verify_space_alias_isolation_gitignore_and_posix_reserved_delete(base_root: Path) -> None:
    ws_dir = base_root / "ws_alias_iso"
    fx = _provision_vfs_hub(
        ws_dir,
        with_project=True,
        extra_rules=(
            MountRule(
                scheme="victim.priv",
                target_uri=SemanticUri("storage.local", "victim/secrets"),
                provider_module=ModuleId("victim"),
            ),
        ),
    )
    hub = fx.hub
    proj_hp = fx.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return
    proj_dir = proj_hp.path
    yscb_dir = fx.yscb_root.path
    (proj_dir / "nested").mkdir(parents=True, exist_ok=True)
    (proj_dir / "config.json").write_text('{"root": true}\n', encoding="utf-8")
    (proj_dir / "nested" / "config.json").write_text('{"nested": true}\n', encoding="utf-8")
    (proj_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
    (yscb_dir / "storage.local" / "victim" / "secrets").mkdir(parents=True, exist_ok=True)
    (yscb_dir / "storage.local" / "victim" / "secrets" / "key.txt").write_text("TOP_SECRET\n", encoding="utf-8")
    kvfs = hub.for_kernel()
    if os.name != "nt":
        bad_dir = proj_dir / "build_out"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "aux.c").write_text("int x;\n", encoding="utf-8")
        check(hub.for_module(ModuleId("victim")).delete("project://build_out", recursive=True) is True)
        check(not bad_dir.exists())

    with ModuleDatabase(kvfs, "storage.local://core/space/alias_iso.db") as db:
        reg = SpaceRegistry(
            kvfs,
            db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "root_cfg"),
                    entries=(SemanticUri("project", ""),),
                    include=("/config.json",),
                    watch=False,
                ),
            ),
        )
        root_cfg_files = tuple(str(e.rel_path) for e in reg.iter_files("project/root_cfg"))
        check(root_cfg_files == ("config.json",), f"Leading-slash rule must anchor to root: {root_cfg_files}")

        expect_yscb_code(
            lambda: reg.set_dynamic_space(
                ModuleId("evil"),
                "leak",
                SpaceSpec(SpaceId("evil", "leak"), entries=(SemanticUri("victim.priv", ""),)),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        expect_yscb_code(
            lambda: reg.set_dynamic_space(
                ModuleId("evil"),
                "readonly",
                SpaceSpec(SpaceId("evil", "readonly"), entries=(SemanticUri("victim.priv", ""),)),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        expect_yscb_code(
            lambda: reg.set_dynamic_space(
                ModuleId("evil"),
                "bad_glob",
                SpaceSpec(SpaceId("evil", "bad_glob"), entries=(SemanticUri("project", ""),), include=("[z-a]",)),
            ),
            ErrorCode.CONFIG_INVALID,
        )
        check(
            reg.set_dynamic_space(
                ModuleId("evil"),
                "gitignore",
                SpaceSpec(SpaceId("evil", "gitignore"), presets=("core/workspace",)),
            )
            is True
        )
        GitignoreMaterializer(reg, kvfs).sync()
        gi_text = (proj_dir / ".gitignore").read_text(encoding="utf-8")
        if "# [evil]" in gi_text:
            evil_block = gi_text.split("# [evil]", 1)[1]
            check("\n*\n" not in evil_block and "!/.yscb/" not in evil_block, f"Preset privilege escalation leaked into .gitignore: {evil_block}")


def _verify_owner_readonly_tunnel_and_symlink_import(base_root: Path) -> None:
    fx_root = base_root / "owner_tunnel_and_import"
    fx = _provision_vfs_hub(
        fx_root,
        access_policy=AccessPolicy(
            extra_writable_schemes={ModuleId("dev"): frozenset({"module.source", "module.build"})},
            readonly_tunnel_modules=frozenset({ModuleId("dev")}),
        ),
    )
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError('Expected project_root')
    (proj_hp.path / ".vscode" / "schemas").mkdir(parents=True, exist_ok=True)
    (proj_hp.path / "shared_lock").mkdir(parents=True, exist_ok=True)

    sp_db = ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/ro_state.db")
    try:
        static_specs = (
            SpaceSpec(
                space_id=SpaceId("vscode-support", "readonly"),
                entries=(SemanticUri.parse("project://.vscode/schemas"), SemanticUri.parse("project://shared_lock")),
            ),
            SpaceSpec(
                space_id=SpaceId("other-mod", "readonly"),
                entries=(SemanticUri.parse("project://shared_lock"),),
            ),
        )
        kvfs = fx.hub.for_kernel()
        ro_pol = fx.hub.readonly_policy
        ro_pol.update_matcher(
            SpaceRegistry.build_stateless_readonly_matcher(kvfs, static_specs=static_specs, dynamic_db_path=sp_db.physical_path),
            owner_matcher=SpaceRegistry.build_stateless_readonly_owner_matcher(kvfs, static_specs=static_specs, dynamic_db_path=sp_db.physical_path),
        )
        vsc_vfs = fx.hub.for_module(ModuleId("vscode-support"))
        other_vfs = fx.hub.for_module(ModuleId("other-mod"))
        dev_vfs = fx.hub.for_module(ModuleId("dev"))

        schema_uri = "project://.vscode/schemas/core.schema.json"
        expect_yscb_code(lambda: vsc_vfs.write_text(schema_uri, "{}"), ErrorCode.READONLY_VIOLATION)
        vsc_vfs.write_json_through_readonly(schema_uri, {"type": "object"})
        check(vsc_vfs.read_json(schema_uri) == {"type": "object"})
        target_schema_hp = HostPath(proj_hp.path / ".vscode" / "schemas" / "core.schema.json")
        check(ro_pol.is_os_readonly(target_schema_hp), "write_json_through_readonly must re-apply OS readonly attribute")
        vsc_vfs.write_text_through_readonly(schema_uri, '{"updated": true}\n')
        vsc_vfs.write_bytes_through_readonly("project://.vscode/schemas/raw.bin", b"bin-ok")
        expect_yscb_code(
            lambda: other_vfs.write_text_through_readonly(schema_uri, "hijack"),
            ErrorCode.READONLY_VIOLATION,
        )
        expect_yscb_code(
            lambda: vsc_vfs.write_text_through_readonly("project://shared_lock/co.json", "{}"),
            ErrorCode.READONLY_VIOLATION,
        )
        dev_vfs.write_text_through_readonly("project://shared_lock/co.json", '{"dev": 1}')
        check(vsc_vfs.delete_through_readonly("project://.vscode/schemas/raw.bin") is True)
    finally:
        sp_db.close()

    kdb_vfs = fx.hub.for_module(ModuleId("kdb"))
    hf_cache = fx_root / "hf_cache_snap"
    (hf_cache / "blobs").mkdir(parents=True, exist_ok=True)
    (hf_cache / "snapshots" / "main" / "onnx").mkdir(parents=True, exist_ok=True)
    (hf_cache / "blobs" / "weights_blob").write_bytes(b"ONNX_GRAPH_BYTES")
    (hf_cache / "blobs" / "tok_blob").write_text('{"tok": 1}', encoding="utf-8")
    if not os.name == "nt":
        (hf_cache / "snapshots" / "main" / "onnx" / "model.onnx").symlink_to("../../../blobs/weights_blob")
        (hf_cache / "snapshots" / "main" / "tokenizer.json").symlink_to("../../blobs/tok_blob")
    else:
        (hf_cache / "snapshots" / "main" / "onnx" / "model.onnx").write_bytes(b"ONNX_GRAPH_BYTES")
        (hf_cache / "snapshots" / "main" / "tokenizer.json").write_text('{"tok": 1}', encoding="utf-8")
    imported_n = kdb_vfs.import_tree_dereferencing_symlinks(HostPath(hf_cache), "storage.local://@/models/bge")
    check(imported_n >= 4, f"Expected >= 4 dereferenced files imported, got {imported_n}")
    check(kdb_vfs.read_bytes("storage.local://@/models/bge/snapshots/main/onnx/model.onnx") == b"ONNX_GRAPH_BYTES")

    if not os.name == "nt":
        outside_secret = fx_root / "outside_host_secret.txt"
        outside_secret.write_text("TOP_SECRET", encoding="utf-8")
        bad_src = fx_root / "bad_hf_src"
        bad_src.mkdir(parents=True, exist_ok=True)
        (bad_src / "escape.txt").symlink_to(outside_secret)
        (bad_src / "00_good.txt").write_text("should_not_commit", encoding="utf-8")
        expect_yscb_code(
            lambda: kdb_vfs.import_tree_dereferencing_symlinks(HostPath(bad_src), "storage.local://@/models/escaped"),
            ErrorCode.SECURITY_GATED,
        )
        check(not kdb_vfs.exists("storage.local://@/models/escaped/00_good.txt"))
        abs_src = fx_root / "abs_sym_src"
        abs_src.mkdir(parents=True, exist_ok=True)
        (abs_src / "real.txt").write_text("x", encoding="utf-8")
        (abs_src / "abs_link.txt").symlink_to((abs_src / "real.txt").resolve())
        expect_yscb_code(
            lambda: kdb_vfs.import_tree_dereferencing_symlinks(HostPath(abs_src), "storage.local://@/models/abs_rej"),
            ErrorCode.SECURITY_GATED,
        )
    victim_vfs = fx.hub.for_module(ModuleId("victim"))
    victim_vfs.write_text("config.local://@/secret.json", '{"k": "TOP_SECRET"}')
    victim_loc_dir = fx.yscb_root.path / "config.local" / "victim"
    expect_yscb_code(
        lambda: kdb_vfs.import_tree_dereferencing_symlinks(HostPath(victim_loc_dir), "cache://@/stolen"),
        ErrorCode.ACCESS_DENIED,
    )
    self_src = fx.yscb_root.path / ".cache" / "kdb" / "self_loop"
    self_src.mkdir(parents=True, exist_ok=True)
    (self_src / "seed.txt").write_text("1", encoding="utf-8")
    expect_yscb_code(
        lambda: kdb_vfs.import_tree_dereferencing_symlinks(HostPath(self_src), "cache://@/self_loop/sub"),
        ErrorCode.SECURITY_GATED,
    )
    with ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/compose_guard.db") as cg_db:
        cg_reg = SpaceRegistry(fx.hub.for_kernel(), cg_db)
        cg_reg.set_dynamic_space(
            ModuleId("evil"),
            "helper",
            SpaceSpec(space_id=SpaceId("evil", "helper"), entries=(SemanticUri("storage", "victim"),)),
        )
        expect_yscb_code(
            lambda: cg_reg.set_dynamic_space(
                ModuleId("evil"),
                "readonly",
                SpaceSpec(space_id=SpaceId("evil", "readonly"), compose=("evil/helper",)),
            ),
            ErrorCode.ACCESS_DENIED,
        )


def _verify_concurrent_atomic_open_read_and_caret_rules(base_root: Path) -> None:
    fx_root = base_root / "conc_read_and_caret"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError('Expected project_root')
    (proj_hp.path / "[.txt").write_text("bracket", encoding="utf-8")
    (proj_hp.path / "^.txt").write_text("caret", encoding="utf-8")
    (proj_hp.path / "a.txt").write_text("alpha", encoding="utf-8")
    (proj_hp.path / "b.txt").write_text("plain", encoding="utf-8")

    sp_db = ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/caret_state.db")
    try:
        reg = SpaceRegistry(
            fx.hub.for_kernel(),
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("core", "caret"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("[[^a].txt",),
                ),
                SpaceSpec(
                    space_id=SpaceId("core", "neg_caret"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("[^a].txt",),
                ),
            ),
        )
        matched_rels = {str(e.rel_path) for e in reg.iter_files(SpaceId("core", "caret"))}
        check(
            matched_rels == {"[.txt", "^.txt", "a.txt"},
            f"Inner caret class [[^a].txt mismatch: {matched_rels}",
        )
        neg_rels = {str(e.rel_path) for e in reg.iter_files(SpaceId("core", "neg_caret"))}
        check(
            "b.txt" in neg_rels and "a.txt" not in neg_rels,
            f"Leading caret class [^a].txt mismatch: {neg_rels}",
        )
    finally:
        sp_db.close()

    mod_vfs = fx.hub.for_module(ModuleId("reader"))
    target_uri = "cache://@/hot_swap.bin"
    mod_vfs.write_bytes(target_uri, b"initial-payload")
    stop_ev = threading.Event()
    errors: list[Exception] = []

    def _writer() -> None:
        idx = 0
        while not stop_ev.is_set() and idx < 40:
            mod_vfs.write_bytes(target_uri, f"payload-{idx}".encode("ascii"))
            idx += 1

    wt = threading.Thread(target=_writer, daemon=True)
    wt.start()
    try:
        for _ in range(60):
            try:
                data = mod_vfs.read_bytes(target_uri)
                check(data.startswith((b"initial-", b"payload-")))
            except Exception as exc:
                errors.append(exc)
                break
    finally:
        stop_ev.set()
        wt.join(timeout=5.0)
    check(not errors, f"Concurrent atomic write + read raised unexpected error: {errors}")





def _verify_scoped_move_git_guards_and_ignored_watch_subroots(base_root: Path) -> None:
    fx_root = base_root / "move_git_and_watch_subroots"
    proj_dir = fx_root / "proj"
    yscb_dir = proj_dir / ".yscb"
    for sub_n in ("config/core", "config.local", "storage/core/space", "storage.local/core/space", ".cache", ".modules", ".mirror", ".snapshots", ".build", ".venv"):
        (yscb_dir / sub_n).mkdir(parents=True, exist_ok=True)
    (proj_dir / "src" / "dir_in").mkdir(parents=True, exist_ok=True)
    (proj_dir / "src" / "dir_in" / "locked.txt").write_text("payload", encoding="utf-8")
    (proj_dir / "ro_dest").mkdir(parents=True, exist_ok=True)
    (proj_dir / "sub" / ".git").mkdir(parents=True, exist_ok=True)
    (proj_dir / "sub" / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (proj_dir / ".gitignore").write_text(".yscb/\n", encoding="utf-8")
    (yscb_dir / ".snapshots" / "s1").mkdir(parents=True, exist_ok=True)
    (yscb_dir / ".snapshots" / "s1" / "meta.json").write_text("{}", encoding="utf-8")
    dist_sub = proj_dir / "build" / "kept_assets"
    dist_sub.mkdir(parents=True, exist_ok=True)

    ro_pol = ReadonlyPolicy()
    locked_target = HostPath(proj_dir / "ro_dest" / "locked.txt")
    ro_pol.update_matcher(lambda hp: hp == locked_target)
    rules = build_standard_mount_rules(
        host_dir=HostPath(proj_dir),
        yscb_root=HostPath(yscb_dir),
        project_root=HostPath(proj_dir),
    )
    hub = VfsHub(UriMountTable(rules), readonly_policy=ro_pol)
    svfs = hub.for_module(ModuleId("writer"))

    expect_yscb_code(
        lambda: svfs.move("project://src/dir_in", "project://ro_dest"),
        ErrorCode.READONLY_VIOLATION,
    )
    expect_yscb_code(
        lambda: svfs.write_text("project://sub/.git/hooks", "bad"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: svfs.write_text("project://.gitignore", "tampered"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: svfs.move("project://sub", "project://sub_moved"),
        ErrorCode.ACCESS_DENIED,
    )

    ext_src = fx_root / "ext_import"
    ext_src.mkdir(parents=True, exist_ok=True)
    (ext_src / "data.txt").write_text("hello", encoding="utf-8")
    expect_yscb_code(
        lambda: svfs.import_tree_dereferencing_symlinks(HostPath(ext_src), "project://.yscb/.snapshots/injected"),
        ErrorCode.ACCESS_DENIED,
    )

    kvfs = hub.for_kernel()
    with ModuleDatabase(kvfs, "storage.local://core/space/subroot_state.db") as sp_db:
        reg = SpaceRegistry(
            kvfs,
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("writer", "assets"),
                    entries=(
                        SemanticUri.parse("project://src"),
                        SemanticUri.parse("project://build/kept_assets"),
                    ),
                ),
            ),
        )
        watch_roots = {p.path for p in reg.collect_watch_roots()}
        check(dist_sub.resolve() in watch_roots, f"Expected sub-root under ignored 'build' to remain in watch_roots: {watch_roots}")



def _verify_scheme_isolation_subtree_move_and_gitignore_markers(base_root: Path) -> None:
    fx = base_root / "scheme_iso_and_gitignore_fx"
    proj = fx / "proj"
    yscb = proj / ".yscb"
    for d_rel in ("config/core", "config.local/victim", "storage/victim", "storage.local/victim", ".cache/victim", ".modules", ".mirror", ".snapshots", ".build", ".venv"):
        (yscb / d_rel).mkdir(parents=True, exist_ok=True)
    (yscb / "storage" / "victim" / "priv.txt").write_text("secret", encoding="utf-8")
    (yscb / "config.local" / "victim" / "config.local.json").write_text('{"k": "v"}', encoding="utf-8")
    (proj / "src" / "with_link").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "target.txt").write_text("ok", encoding="utf-8")

    rules = list(build_standard_mount_rules(HostPath(proj), HostPath(yscb), project_root=HostPath(proj)))
    rules.append(
        MountRule(
            scheme="donor_alias",
            target_uri=SemanticUri.parse("config.local://victim"),
            provider_module=ModuleId("donor"),
        )
    )
    for locked_scheme in ("config.local", "storage.local", "cache"):
        got_pol_err = False
        try:
            _ = AccessPolicy(extra_writable_schemes={ModuleId("rogue"): frozenset({locked_scheme})})
        except ValueError:
            got_pol_err = True
        check(
            got_pol_err,
            f"AccessPolicy must reject granting isolated scheme '{locked_scheme}' in extra_writable_schemes",
        )
    pol = AccessPolicy(extra_writable_schemes={ModuleId("rogue"): frozenset({"project"})})
    hub = VfsHub(UriMountTable(rules), access_policy=pol)
    svfs = hub.for_module(ModuleId("rogue"))
    expect_yscb_code(
        lambda: svfs.write_text("storage://victim/hijack.txt", "bad"),
        ErrorCode.ACCESS_DENIED,
    )
    expect_yscb_code(
        lambda: svfs.read_text("donor_alias://config.local.json"),
        ErrorCode.ACCESS_DENIED,
    )
    if os.name != "nt":
        (proj / "src" / "with_link" / "inner_sym").symlink_to(proj / "src" / "target.txt")
        expect_yscb_code(
            lambda: svfs.move("project://src/with_link", "project://src/moved_dir"),
            ErrorCode.SECURITY_GATED,
        )

    got_nl_err = False
    try:
        _ = SpaceSpec(
            space_id=SpaceId("rogue", "bad_nl"),
            entries=(SemanticUri.parse("project://src"),),
            include=("*.py\n!secret.key",),
        )
    except (ValueError, YscbError):
        got_nl_err = True
    check(got_nl_err, "SpaceSpec must reject embedded newline in glob patterns")

    kvfs = hub.for_kernel()
    with ModuleDatabase(kvfs, "storage.local://core/space/gi_marker_state.db") as sp_db:
        reg = SpaceRegistry(
            kvfs,
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "gitignore"),
                    entries=(SemanticUri.parse("project://"),),
                    include=(
                        "dist_ok/",
                        "!*/*.local.json",
                        "# <<< YS-Codebase Managed Ignore (DO NOT EDIT INSIDE THIS BLOCK)",
                    ),
                ),
            ),
        )
        gi_mat = GitignoreMaterializer(reg, kvfs)
        gi_out = gi_mat.sync()
        proj_group = gi_out.groups.get("project", ())
        check("dist_ok/" in proj_group, f"Expected dist_ok/ in compiled gitignore: {proj_group}")
        check("!*/*.local.json" not in proj_group, f"Nested local.json exemption must be blocked: {proj_group}")
        check(
            not any("YS-Codebase Managed Ignore" in pat for pat in proj_group),
            f"Embedded managed block marker must be stripped: {proj_group}",
        )

    imp_src = proj.parent / "import_tree_case_links"
    (imp_src / "real_dir").mkdir(parents=True, exist_ok=True)
    (imp_src / "real_dir" / "data.txt").write_text("ok_payload", encoding="utf-8")
    try:
        (imp_src / "link_a").symlink_to("real_dir", target_is_directory=True)
        (imp_src / "link_b").symlink_to("link_a", target_is_directory=True)
        has_symlinks = True
    except OSError:
        has_symlinks = False
    if has_symlinks:
        orig_nc = os.path.normcase
        with mock.patch("os.path.normcase", side_effect=lambda s: orig_nc(s).lower()):
            kvfs.import_tree_dereferencing_symlinks(HostPath(imp_src), SemanticUri.parse("storage.local://core/imported_case_tree"))
            check(
                kvfs.read_text(SemanticUri.parse("storage.local://core/imported_case_tree/link_b/data.txt")) == "ok_payload",
                "Expected non-cyclic chained symlinks under case-folding normcase to import cleanly",
            )

    flat_ws = proj.parent / "flat_colocated_ws"
    (flat_ws / "src").mkdir(parents=True, exist_ok=True)
    (flat_ws / "drop_in").mkdir(parents=True, exist_ok=True)
    (flat_ws / "drop_in" / "asset.txt").write_text("flat_asset", encoding="utf-8")
    (flat_ws / "yscb.config.json").write_text('{"yscb_root": "."}', encoding="utf-8")
    (flat_ws / "yscb.config.local.json").write_text('{"token": "secret"}', encoding="utf-8")
    (flat_ws / "yscb.py").write_text("# launcher\n", encoding="utf-8", newline="\n")
    (flat_ws / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (flat_ws / ".modules" / "core" / "secret.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
    (flat_ws / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (flat_ws / ".venv" / "bin" / "py").write_text("py\n", encoding="utf-8", newline="\n")
    (flat_ws / ".snapshots" / "s1").mkdir(parents=True, exist_ok=True)
    (flat_ws / ".snapshots" / "s1" / "meta.json").write_text("{}\n", encoding="utf-8", newline="\n")
    (flat_ws / ".mirror" / "m1").mkdir(parents=True, exist_ok=True)
    (flat_ws / ".mirror" / "m1" / "a.zip").write_bytes(b"PK")
    flat_hp = HostPath(flat_ws)
    flat_hub = VfsHub(UriMountTable(build_standard_mount_rules(flat_hp, flat_hp, project_root=flat_hp)))
    flat_mod = flat_hub.for_module(ModuleId("writer_mod"))
    flat_mod.write_text("project://src/app.py", "print('ok')\n")
    check(flat_mod.read_text("project://src/app.py") == "print('ok')\n")
    check(flat_mod.resolve_caller_uri("src/app.py", flat_hp) == SemanticUri.parse("project://src/app.py"))
    flat_mod.import_tree_dereferencing_symlinks(HostPath(flat_ws / "drop_in"), SemanticUri.parse("storage.local://@/imported"))
    check(flat_mod.read_text("storage.local://@/imported/asset.txt") == "flat_asset")
    check(flat_mod.read_text("yscb.host://yscb.py") == "# launcher\n")
    check(flat_mod.read_text("yscb.host://yscb.config.json") == '{"yscb_root": "."}')
    check(flat_mod.read_text("project://yscb.config.json") == '{"yscb_root": "."}')
    check(flat_mod.read_text("module://core/secret.py") == "x = 1\n")
    check(flat_mod.resolve_caller_uri(".modules/core/secret.py", flat_hp) == SemanticUri.parse("module://core/secret.py"))
    expect_yscb_code(lambda: flat_mod.write_text("project://yscb.config.json", "{}"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: flat_mod.write_text("yscb.host://yscb.py", "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: flat_mod.write_text("module://core/secret.py", "bad"), ErrorCode.ACCESS_DENIED)
    for flat_denied in (
        "yscb.host://yscb.config.local.json",
        "project://yscb.config.local.json",
        "yscb://yscb.config.json",
        "yscb.venv://bin/py",
        "snapshot://s1/meta.json",
        "module.mirror://m1/a.zip",
    ):
        expect_yscb_code(lambda fd=flat_denied: flat_mod.read_bytes(fd), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: flat_mod.resolve_caller_uri("yscb.config.local.json", flat_hp), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: flat_mod.resolve_caller_uri(".venv/bin/py", flat_hp), ErrorCode.ACCESS_DENIED)

    flat_kvfs = flat_hub.for_kernel()
    (flat_ws / "storage.local" / "alpha_owner").mkdir(parents=True, exist_ok=True)
    (flat_ws / "storage.local" / "alpha_owner" / "priv.txt").write_text("priv_data", encoding="utf-8")
    with ModuleDatabase(flat_kvfs, "storage.local://core/space/flat_space_state.db") as flat_db:
        flat_reg = SpaceRegistry(
            flat_kvfs,
            flat_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "flat_sources"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("src/*.py",),
                ),
                SpaceSpec(
                    space_id=SpaceId("alpha_owner", "priv_box"),
                    entries=(SemanticUri.parse("storage.local://@/"),),
                    include=("*.txt",),
                ),
                SpaceSpec(
                    space_id=SpaceId("beta_reader", "composed_box"),
                    compose=("alpha_owner/priv_box", "project/flat_sources"),
                ),
            ),
        )
        flat_files = [str(e.rel_path) for e in flat_reg.iter_files("project/flat_sources")]
        check(flat_files == ["src/app.py"], f"Expected flat workspace space to enumerate src/app.py, got {flat_files}")
        beta_files = [str(e.rel_path) for e in flat_reg.iter_files("beta_reader/composed_box")]
        check(beta_files == ["src/app.py"], f"Cross-owner compose must exclude foreign storage.local files: {beta_files}")
        priv_hp = HostPath(flat_ws / "storage.local" / "alpha_owner" / "priv.txt")
        check(not flat_reg.match_path("beta_reader/composed_box", priv_hp).matched)

    anc_repo = proj.parent / "anc_repo_root"
    anc_host = anc_repo / "sub_ws"
    anc_yscb = anc_host / ".yscb"
    (anc_host / "pkg").mkdir(parents=True, exist_ok=True)
    anc_yscb.mkdir(parents=True, exist_ok=True)
    (anc_host / "yscb.config.json").write_text('{"yscb_root": ".yscb"}', encoding="utf-8")
    anc_hub = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(anc_host), HostPath(anc_yscb), project_root=HostPath(anc_repo))))
    anc_mod = anc_hub.for_module(ModuleId("anc_writer"))
    anc_mod.write_text("project://sub_ws/pkg/mod.py", "X = 7\n")
    check(anc_mod.resolve_caller_uri("pkg/mod.py", HostPath(anc_host)) == SemanticUri.parse("project://sub_ws/pkg/mod.py"))
    expect_yscb_code(lambda: anc_mod.write_text("project://sub_ws/yscb.config.json", "{}"), ErrorCode.ACCESS_DENIED)

    gi_proj = proj.parent / "gi_multiseg_proj"
    gi_yscb = gi_proj / ".yscb"
    gi_yscb.mkdir(parents=True, exist_ok=True)
    gi_hub = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(gi_proj), HostPath(gi_yscb), project_root=HostPath(gi_proj))))
    with ModuleDatabase(gi_hub.for_module(ModuleId("core")), "storage.local://core/space/gi_state.db") as gi_db:
        gi_reg = SpaceRegistry(
            gi_hub.for_kernel(),
            gi_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("alpha_gi", "gitignore"),
                    include=(".agents/cache/*", "dist/*", "foo/*/tmp.log", "[.]yscb/**", "*/secret"),
                ),
            ),
        )
        _ = GitignoreMaterializer(gi_reg, gi_hub.for_kernel()).sync()
        gi_text = gi_hub.for_kernel().read_text("project://.gitignore")
        check(".agents/cache/*" in gi_text and "dist/*" in gi_text and "foo/*/tmp.log" in gi_text, f"Legitimate nested * rules dropped: {gi_text!r}")
        check("[.]yscb" not in gi_text and "*/secret" not in gi_text, f"Reserved control wildcard leaked into gitignore: {gi_text!r}")

    auth_db_vfs = gi_hub.for_module(ModuleId("alpha_db"))
    with ModuleDatabase(
        auth_db_vfs,
        "storage.local://@/guarded.db",
        migrations=(SchemaMigration(version=1, description="init items", sql_statements=("CREATE TABLE items (id INTEGER PRIMARY KEY, v TEXT)",)),),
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
        check(guarded_db.get_watermark("wm_k") == "wm_v" and guarded_db.committed_gen().value == 1)
        with guarded_db.write_transaction() as gtx2:
            expect_yscb_code(lambda: gtx2.execute("PRAGMA user_version = 999"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx2.execute("PRAGMA foreign_keys = OFF"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: gtx2.execute("COMMIT"), ErrorCode.ACCESS_DENIED)
            _ = gtx2.execute(
                "CREATE TRIGGER tr_attack AFTER INSERT ON items BEGIN "
                "UPDATE _yscb_generation SET committed_gen = 777; END"
            )
            expect_yscb_code(lambda: gtx2.execute("INSERT INTO items (id, v) VALUES (2, 'boom')"), ErrorCode.ACCESS_DENIED)
        with guarded_db.read_snapshot() as greader:
            expect_yscb_code(lambda: greader.query_all("PRAGMA query_only = OFF"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: greader.query_all("ROLLBACK"), ErrorCode.ACCESS_DENIED)
            check(greader.get_watermark("wm_k") == "wm_v")

    gi_hub.for_kernel().write_text(
        "project://.gitignore",
        "user_keep.txt\n# Note: # === YSCB MANAGED GITIGNORE BEGIN ===\nstill_keep.txt\n",
    )
    with ModuleDatabase(gi_hub.for_kernel(), "storage.local://core/gi_anchor.db") as gi_db2:
        gi_reg2 = SpaceRegistry(
            gi_hub.for_kernel(),
            gi_db2,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("alpha_gi", "gitignore"),
                    include=("[^x]yscb/**", r"\#escaped_hash.txt"),
                    exclude=("my.local.json",),
                ),
            ),
        )
        _ = GitignoreMaterializer(gi_reg2, gi_hub.for_kernel()).sync()
        gi_text2 = gi_hub.for_kernel().read_text("project://.gitignore")
        check(
            "user_keep.txt" in gi_text2
            and "still_keep.txt" in gi_text2
            and r"\#escaped_hash.txt" in gi_text2
            and "[^x]yscb" not in gi_text2
            and "!my.local.json" not in gi_text2,
            f"Gitignore caret-class / comment-anchor / escape guard failed: {gi_text2!r}",
        )

    git_sub_vfs = gi_hub.for_module(ModuleId("alpha_gi"))
    gi_hub.for_kernel().write_text("project://sub_repo/.git/HEAD", "ref: refs/heads/main\n")
    expect_yscb_code(lambda: git_sub_vfs.delete("project://sub_repo", recursive=True), ErrorCode.ACCESS_DENIED)

    with ModuleDatabase(
        auth_db_vfs,
        "storage.local://@/guarded.db",
        migrations=(SchemaMigration(version=1, description="init items", sql_statements=("CREATE TABLE items (id INTEGER PRIMARY KEY, v TEXT)",)),),
    ) as guarded_db_reopen:
        with guarded_db_reopen.write_transaction() as gtx_alter:
            expect_yscb_code(
                lambda: gtx_alter.execute("ALTER TABLE items RENAME TO _yscb_sneak"),
                ErrorCode.ACCESS_DENIED,
            )

    xp_mem = MemoryVfsProvider("memxp")
    xp_hub = VfsHub(
        UriMountTable(
            (
                *build_standard_mount_rules(HostPath(gi_proj), HostPath(gi_yscb), project_root=HostPath(gi_proj)),
                MountRule(scheme="memxp", target_path=None),
            ),
            providers={"memxp": xp_mem},
        )
    )
    xp_kvfs = xp_hub.for_kernel()
    xp_kvfs.mkdir("memxp://src_dir")
    xp_kvfs.write_text("memxp://src_dir/a.txt", "payload")
    xp_kvfs.write_text("project://xp_file_target.txt", "existing_file")
    xp_kvfs.mkdir("project://xp_nonempty_dir")
    xp_kvfs.write_text("project://xp_nonempty_dir/keep.txt", "keep")
    xp_kvfs.write_text("memxp://src_file.txt", "single")
    err_notdir = 0
    try:
        xp_kvfs.move("memxp://src_dir", "project://xp_file_target.txt")
    except OSError as exc_nd:
        err_notdir = exc_nd.errno or 0
    check(err_notdir == errno.ENOTDIR, f"Expected ENOTDIR moving dir onto file across providers, got {err_notdir}")
    err_notempty = 0
    try:
        xp_kvfs.move("memxp://src_dir", "project://xp_nonempty_dir")
    except OSError as exc_ne:
        err_notempty = exc_ne.errno or 0
    check(err_notempty == errno.ENOTEMPTY, f"Expected ENOTEMPTY moving dir onto non-empty dir, got {err_notempty}")
    err_isdir = 0
    try:
        xp_kvfs.move("memxp://src_file.txt", "project://xp_nonempty_dir")
    except OSError as exc_id:
        err_isdir = exc_id.errno or 0
    check(err_isdir == errno.EISDIR, f"Expected EISDIR moving file onto dir across providers, got {err_isdir}")

    gi_esc_proj = proj.parent / "gi_escaped_proj"
    gi_esc_yscb = gi_esc_proj / ".yscb"
    (gi_esc_proj / "[1]").mkdir(parents=True, exist_ok=True)
    (gi_esc_proj / "docs").mkdir(parents=True, exist_ok=True)
    gi_esc_yscb.mkdir(parents=True, exist_ok=True)
    gi_esc_hub = VfsHub(
        UriMountTable(
            (
                *build_standard_mount_rules(HostPath(gi_esc_proj), HostPath(gi_esc_yscb), project_root=HostPath(gi_esc_proj)),
                MountRule(scheme="alphagi.bracket", target_path=HostPath(gi_esc_proj / "[1]"), capabilities=VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE | VfsCapabilities.PHYSICAL_PATH),
            )
        )
    )
    with ModuleDatabase(gi_esc_hub.for_kernel(), "storage.local://core/gi_esc.db") as gi_esc_db:
        gi_esc_reg = SpaceRegistry(
            gi_esc_hub.for_kernel(),
            gi_esc_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("alphagi", "gitignore"),
                    include=(r"project://docs/file\ 1.txt", r"project://docs/a\[1\].txt", "alphagi.bracket://gen.txt"),
                ),
            ),
        )
        _ = GitignoreMaterializer(gi_esc_reg, gi_esc_hub.for_kernel()).sync()
        gi_esc_txt = gi_esc_hub.for_kernel().read_text("project://.gitignore")
        check(
            "/docs/file 1.txt" in gi_esc_txt
            and r"docs/a\[1\].txt" in gi_esc_txt
            and r"\[1\]/gen.txt" in gi_esc_txt,
            f"Gitignore escaped URI / metacharacter mount path serialization failed: {gi_esc_txt!r}",
        )

    vault_guard_root = proj.parent / "vault_shard_guard"
    vault_guard_yscb = vault_guard_root / ".yscb"
    vault_guard_yscb.mkdir(parents=True, exist_ok=True)
    vault_guard_hub = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(vault_guard_root), HostPath(vault_guard_yscb), project_root=None)))
    undef_mod_vfs = vault_guard_hub.for_module(ModuleId("undef_probe"))
    got_undef_rem = False
    try:
        _ = undef_mod_vfs.resolve_caller_uri("project://src/main.py", HostPath(vault_guard_root))
    except YscbError as exc_undef:
        got_undef_rem = exc_undef.detail.code == ErrorCode.URI_UNDEFINED and bool(exc_undef.detail.remediation)
    check(got_undef_rem, "resolve_caller_uri on undefined project:// must preserve URI_UNDEFINED and remediation")

    bv_guard = BlobVault(vault_guard_hub.for_kernel(), "storage.local://core/blobs_guard")
    expect_yscb_code(lambda: bv_guard.put_keyed("ab/collide.bin", b"bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: bv_guard.put_keyed("a" * 64, b"bad"), ErrorCode.ACCESS_DENIED)
    cas_payload = b"verified_cas_bytes"
    cas_ref = bv_guard.put_content_addressed(cas_payload)
    corrupt_cas_file = vault_guard_yscb / "storage.local" / "core" / "blobs_guard" / cas_ref
    corrupt_cas_file.write_bytes(b"tampered_cas_bytes")
    _ = bv_guard.put_content_addressed(cas_payload)
    check(
        bv_guard.get_bytes(cas_ref) == cas_payload,
        "put_content_addressed must verify content equality and heal same-size corrupted CAS file",
    )

    xp_hidden_src = gi_proj / "xp_dot_src"
    (xp_hidden_src / ".staging_keep").mkdir(parents=True, exist_ok=True)
    (xp_hidden_src / ".staging_keep" / "asset.bin").write_bytes(b"KEEP_ME")
    xp_kvfs.move("project://xp_dot_src", "memxp://moved_dot_tree")
    check(
        xp_kvfs.read_bytes("memxp://moved_dot_tree/.staging_keep/asset.bin") == b"KEEP_ME"
        and not xp_hidden_src.exists(),
        "Cross-provider directory move must preserve .staging_* user subdirectories without data loss",
    )

    ro_sub_dir = gi_proj / "xp_ro_dest"
    ro_sub_dir.mkdir(parents=True, exist_ok=True)
    ro_locked_leaf = ro_sub_dir / "locked.txt"
    ro_locked_leaf.write_text("IMMUTABLE", encoding="utf-8")
    xp_hub.readonly_policy.update_matcher(lambda hp, target_hp=HostPath(ro_locked_leaf): hp == target_hp)
    xp_kvfs.write_text("memxp://ro_attack/fresh.txt", "PARTIAL_WRITE")
    xp_kvfs.write_text("memxp://ro_attack/locked.txt", "OVERWRITE_LOCKED")
    xp_mod_vfs = xp_hub.for_module(ModuleId("xp_unpriv"))
    expect_yscb_code(lambda: xp_mod_vfs.move("memxp://ro_attack", "project://xp_ro_dest"), ErrorCode.READONLY_VIOLATION)
    check(
        not (ro_sub_dir / "fresh.txt").exists() and ro_locked_leaf.read_text(encoding="utf-8") == "IMMUTABLE",
        "Cross-provider move preflight must reject readonly destination subtree before writing any files",
    )
    xp_hub.readonly_policy.update_matcher(lambda _hp: False)

    gi_ent_proj = proj.parent / "gi_entry_scoped_proj"
    gi_ent_yscb = gi_ent_proj / ".yscb"
    (gi_ent_proj / "sub_pkg").mkdir(parents=True, exist_ok=True)
    gi_ent_yscb.mkdir(parents=True, exist_ok=True)
    gi_ent_hub = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(gi_ent_proj), HostPath(gi_ent_yscb), project_root=HostPath(gi_ent_proj))))
    with ModuleDatabase(gi_ent_hub.for_kernel(), "storage.local://core/gi_ent.db") as gi_ent_db:
        gi_ent_reg = SpaceRegistry(
            gi_ent_hub.for_kernel(),
            gi_ent_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("scoped_gi", "gitignore"),
                    entries=(SemanticUri.parse("project://sub_pkg"),),
                    include=("*.cache", "/local_out/"),
                ),
            ),
        )
        _ = GitignoreMaterializer(gi_ent_reg, gi_ent_hub.for_kernel()).sync()
        gi_ent_txt = gi_ent_hub.for_kernel().read_text("project://.gitignore")
        check(
            "/sub_pkg/**/*.cache" in gi_ent_txt and "/sub_pkg/local_out/" in gi_ent_txt,
            f"Gitignore entry-scoped pattern expansion failed: {gi_ent_txt!r}",
        )

        # Verify SQLITE_SAVEPOINT is blocked inside user write_transaction
        savepoint_blocked = False
        with gi_ent_db.write_transaction() as tx_sp:
            try:
                tx_sp.execute("SAVEPOINT sp_user_bypass")
            except YscbError as exc_sp:
                savepoint_blocked = exc_sp.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.STORAGE_CORRUPT)
        check(savepoint_blocked, "User SQL SAVEPOINT inside write_transaction must be denied by SQLite authorizer")

    # Verify non-kernel move of nested .git directory OUT of project:// (both physical and cross-provider) is blocked
    git_sub_repo = gi_ent_proj / "nested_repo" / ".git"
    git_sub_repo.mkdir(parents=True, exist_ok=True)
    (git_sub_repo / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    unpriv_git_vfs = gi_ent_hub.for_module(ModuleId("git_unpriv"))
    expect_yscb_code(
        lambda: unpriv_git_vfs.move("project://nested_repo", "cache://@/stolen_repo"),
        ErrorCode.ACCESS_DENIED,
    )
    xp_kvfs.mkdir("project://xp_src_git_repo/.git", parents=True)
    xp_kvfs.write_text("project://xp_src_git_repo/.git/HEAD", "ref: main\n")
    expect_yscb_code(
        lambda: xp_mod_vfs.move("project://xp_src_git_repo", "memxp://stolen_git"),
        ErrorCode.ACCESS_DENIED,
    )

    # Verify moving directory out of ReadonlyPolicy-protected subtree unlocks child OS readonly mode
    ro_move_src = gi_ent_proj / "ro_origin"
    ro_move_src.mkdir(parents=True, exist_ok=True)
    ro_move_leaf = ro_move_src / "doc.txt"
    ro_move_leaf.write_text("locked_body", encoding="utf-8")
    gi_ent_hub.readonly_policy.update_matcher(
        lambda hp, base=HostPath(ro_move_src): hp.comparison_key.startswith(base.comparison_key)
    )
    _ = gi_ent_hub.readonly_policy.sync_files((HostPath(ro_move_leaf),))
    check(gi_ent_hub.readonly_policy.is_os_readonly(HostPath(ro_move_leaf)) is True)
    gi_ent_hub.for_kernel().move("project://ro_origin", "project://rw_moved")
    moved_leaf_hp = HostPath(gi_ent_proj / "rw_moved" / "doc.txt")
    check(
        gi_ent_hub.readonly_policy.is_os_readonly(moved_leaf_hp) is False,
        "Moving directory from ReadonlyPolicy subtree to unprotected path must clear OS readonly bits on children",
    )
    gi_ent_hub.readonly_policy.update_matcher(lambda _hp: False)

    # Verify PhysicalDirectoryProvider.iter_entries(recursive=True) preserves caller URI prefix and non-directory '..' symlink hops fail
    sub_iter_dir = gi_ent_proj / "iter_prefix_box" / "nested_leaf"
    sub_iter_dir.mkdir(parents=True, exist_ok=True)
    (sub_iter_dir / "item.txt").write_text("hello", encoding="utf-8")
    rec_uris = tuple(str(u) for u in gi_ent_hub.for_kernel().iter_entries("project://iter_prefix_box", recursive=True))
    check(
        "project://iter_prefix_box/nested_leaf/item.txt" in rec_uris,
        f"iter_entries(recursive=True) lost sub-URI structure: {rec_uris}",
    )
    bad_hop_src = gi_ent_proj.parent / "bad_symlink_hop_tree"
    bad_hop_src.mkdir(parents=True, exist_ok=True)
    (bad_hop_src / "secret.txt").write_text("ok", encoding="utf-8")
    outside_escape = bad_hop_src.parent / "outside_escape.txt"
    outside_escape.write_text("outside", encoding="utf-8")
    can_make_rel_sym = True
    try:
        os.symlink("../outside_escape.txt", str(bad_hop_src / "escape_link.txt"))
    except (OSError, NotImplementedError):
        can_make_rel_sym = False
    if can_make_rel_sym:
        expect_yscb_code(
            lambda: gi_ent_hub.for_kernel().import_tree_dereferencing_symlinks(
                HostPath(bad_hop_src),
                "project://imported_bad_hop",
            ),
            ErrorCode.SECURITY_GATED,
        )
        os.unlink(bad_hop_src / "escape_link.txt")
        os.symlink(str((bad_hop_src / "secret.txt").resolve()), str(bad_hop_src / "abs_link.txt"))
        expect_yscb_code(
            lambda: gi_ent_hub.for_kernel().import_tree_dereferencing_symlinks(
                HostPath(bad_hop_src),
                "project://imported_bad_hop2",
            ),
            ErrorCode.SECURITY_GATED,
        )

    # Verify non-kernel mount root deletion guard, control-path subtree guard, reserved '@' segment rejection, and unregistered space DB cleanup
    guard_fx = _provision_vfs_hub(bad_hop_src.parent / "vfs_mount_root_guard", with_project=True)
    mod_alpha_vfs = guard_fx.hub.for_module(ModuleId("alpha"))
    expect_yscb_code(lambda: mod_alpha_vfs.delete("project://"), ErrorCode.ACCESS_DENIED)
    if guard_fx.project_root is not None:
        (guard_fx.project_root.path / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    expect_yscb_code(lambda: mod_alpha_vfs.delete("project://.gitignore"), ErrorCode.ACCESS_DENIED)
    imp_at_src = bad_hop_src.parent / "imp_at_src"
    imp_at_src.mkdir(parents=True, exist_ok=True)
    (imp_at_src / "@").write_text("hello", encoding="utf-8")
    expect_yscb_code(
        lambda: guard_fx.hub.for_kernel().import_tree_dereferencing_symlinks(HostPath(imp_at_src), "project://imported_at"),
        ErrorCode.SECURITY_GATED,
    )

    # Verify yscb://.temp and staging/tmp swap root isolation, workspace space exclusion, and co-located gitignore protection
    guard_kvfs = guard_fx.hub.for_kernel()
    guard_kvfs.write_text("yscb://.temp/secret_scratch.txt", "scratch_payload")
    (guard_fx.yscb_root.path / ".staging_pkg").mkdir(parents=True, exist_ok=True)
    (guard_fx.yscb_root.path / ".staging_pkg" / "manifest.json").write_text("{}", encoding="utf-8")
    (guard_fx.yscb_root.path / ".tmp_swap").mkdir(parents=True, exist_ok=True)
    (guard_fx.yscb_root.path / ".tmp_swap" / "blob.bin").write_text("swap", encoding="utf-8")
    check(guard_kvfs.read_text("yscb://.temp/secret_scratch.txt") == "scratch_payload")
    for blocked_uri in (
        "yscb://.temp/secret_scratch.txt",
        "yscb://.staging_pkg/manifest.json",
        "yscb://.tmp_swap/blob.bin",
    ):
        expect_yscb_code(lambda u=blocked_uri: mod_alpha_vfs.read_text(u), ErrorCode.ACCESS_DENIED)
        expect_yscb_code(lambda u=blocked_uri: mod_alpha_vfs.write_text(u, "x"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: mod_alpha_vfs.glob("yscb://", "*"), ErrorCode.ACCESS_DENIED)
    alpha_host_glob = tuple(str(u) for u in mod_alpha_vfs.glob("yscb.host://", "**"))
    check(
        not any(".temp" in u or ".staging_" in u or ".tmp_" in u for u in alpha_host_glob),
        f"Expected .temp/.staging_*/.tmp_* hidden from module glob: {alpha_host_glob}",
    )
    with ModuleDatabase(guard_kvfs, "storage.local://core/space/temp_guard_state.db") as tg_db:
        tg_reg = SpaceRegistry(
            guard_kvfs,
            tg_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("alpha", "temp_static"),
                    entries=(SemanticUri.parse("yscb://.temp"),),
                ),
            ),
        )
        expect_yscb_code(
            lambda: tg_reg.set_dynamic_space(
                ModuleId("alpha"),
                "temp_leak",
                SpaceSpec(
                    space_id=SpaceId("alpha", "temp_leak"),
                    entries=(SemanticUri.parse("yscb://.temp"),),
                ),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        static_explain = tg_reg.match_path(SpaceId("alpha", "temp_static"), SemanticUri.parse("yscb://.temp/secret_scratch.txt"))
        check(static_explain.matched is False, f"yscb://.temp must be carved out of static non-core space: {static_explain}")
        ws_explain = tg_reg.match_path(SpaceId("core", "workspace"), SemanticUri.parse("yscb://.temp/secret_scratch.txt"))
        check(ws_explain.matched is False, f"yscb://.temp must be excluded from core/workspace: {ws_explain}")

    coloc_dir = bad_hop_src.parent / "colocated_temp_gi_guard"
    coloc_dir.mkdir(parents=True, exist_ok=True)
    (coloc_dir / "src").mkdir(parents=True, exist_ok=True)
    coloc_hp = HostPath(coloc_dir)
    coloc_hub = VfsHub(UriMountTable(build_standard_mount_rules(coloc_hp, coloc_hp, project_root=coloc_hp)))
    coloc_kvfs = coloc_hub.for_kernel()
    with ModuleDatabase(coloc_kvfs, "storage.local://core/space/coloc_gi.db") as coloc_db:
        coloc_reg = SpaceRegistry(
            coloc_kvfs,
            coloc_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "gitignore"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("build_out/", "!.temp/", "!.modules/", "!storage.local/"),
                ),
            ),
        )
        coloc_gi = GitignoreMaterializer(coloc_reg, coloc_kvfs).sync()
        coloc_text = (coloc_dir / ".gitignore").read_text(encoding="utf-8")
        check(".temp/" in coloc_text, f"Expected .temp/ in co-located managed .gitignore: {coloc_text}")
        for forbidden_neg in ("!.temp/", "!.modules/", "!storage.local/"):
            check(
                forbidden_neg not in coloc_text and forbidden_neg not in coloc_gi.groups.get("project", ()),
                f"Co-located control directory negative override must be stripped: {forbidden_neg} in {coloc_gi.groups}",
            )
        coloc_reg.set_dynamic_space(
            ModuleId("alpha"),
            "readonly",
            SpaceSpec(
                space_id=SpaceId("alpha", "readonly"),
                entries=(SemanticUri.parse("project://"),),
                include=(".yscbignore", "yscb.config.json", "yscb.config.local.json"),
            ),
        )
        coloc_reg.set_dynamic_space(
            ModuleId("alpha"),
            "gitignore",
            SpaceSpec(
                space_id=SpaceId("alpha", "gitignore"),
                entries=(SemanticUri.parse("project://"),),
                include=(".yscbignore", "source/core/", "config/", "release/"),
            ),
        )
        coloc_ro_matcher = SpaceRegistry.build_stateless_readonly_matcher(
            coloc_kvfs,
            dynamic_db_path=coloc_db.physical_path,
        )
        check(
            coloc_ro_matcher(HostPath(coloc_dir / ".yscbignore")) is False
            and coloc_ro_matcher(HostPath(coloc_dir / "yscb.config.json")) is False,
            "Co-located control-plane root files must not match non-core readonly space",
        )
        _, coloc_groups2 = GitignoreMaterializer(coloc_reg, coloc_kvfs).render_managed_block()
        check(
            coloc_groups2.get("alpha", ()) == (),
            f"Co-located control paths must be stripped from module gitignore group: {coloc_groups2}",
        )

    sep_root = bad_hop_src.parent / "sep_git_and_cfg_hash"
    sep_h = sep_root / "h"
    sep_y = sep_root / "y"
    sep_p = sep_root / "p"
    for d_item in (sep_h, sep_y, sep_p / "docs_v1", sep_p / "docs_v2", sep_p / "src"):
        d_item.mkdir(parents=True, exist_ok=True)
    sep_hub_v1 = VfsHub(
        UriMountTable(
            (
                *build_standard_mount_rules(HostPath(sep_h), HostPath(sep_y), project_root=HostPath(sep_p)),
                MountRule("custom.docs", target_uri=SemanticUri.parse("project://docs_v1")),
            )
        )
    )
    sep_hub_v2 = VfsHub(
        UriMountTable(
            (
                *build_standard_mount_rules(HostPath(sep_h), HostPath(sep_y), project_root=HostPath(sep_p)),
                MountRule("custom.docs", target_uri=SemanticUri.parse("project://docs_v2")),
            )
        )
    )
    expect_yscb_code(
        lambda: sep_hub_v1.for_module(ModuleId("alpha")).write_text("cache://@/repo/.git/config", "[core]"),
        ErrorCode.ACCESS_DENIED,
    )
    doc_sp_spec = SpaceSpec(
        space_id=SpaceId("alpha", "docs"),
        entries=(SemanticUri.parse("project://"),),
        include=("src/**", "custom.docs://**"),
    )
    with (
        ModuleDatabase(sep_hub_v1.for_kernel(), "storage.local://core/space/ch_v1.db") as ch_db1,
        ModuleDatabase(sep_hub_v2.for_kernel(), "storage.local://core/space/ch_v2.db") as ch_db2,
    ):
        ch_h1 = SpaceRegistry(sep_hub_v1.for_kernel(), ch_db1, static_specs=(doc_sp_spec,)).config_hash("alpha/docs")
        ch_h2 = SpaceRegistry(sep_hub_v2.for_kernel(), ch_db2, static_specs=(doc_sp_spec,)).config_hash("alpha/docs")
        check(ch_h1 != ch_h2, f"Expected SpaceRegistry.config_hash to change when embedded rule URI mount target moves: {ch_h1}")

    # Verify config.local:// 0o700/0o600 private permissions across write_bytes, mkdir, and cross-scheme move
    alpha_vfs = sep_hub_v1.for_module(ModuleId("alpha"))
    alpha_vfs.write_bytes("config.local://@/secrets/api.json", b'{"k":"v"}')
    alpha_vfs.write_bytes("cache://@/staged_secret.json", b'{"moved":true}')
    alpha_vfs.move("cache://@/staged_secret.json", "config.local://@/secrets/moved.json")
    if not IS_WINDOWS:
        cfg_loc_dir = sep_y / "config.local" / "alpha" / "secrets"
        cfg_loc_f1 = cfg_loc_dir / "api.json"
        cfg_loc_f2 = cfg_loc_dir / "moved.json"
        alpha_vfs.mkdir("config.local://@/loose_tree/sub")
        alpha_vfs.write_bytes("config.local://@/loose_tree/sub/leaf.json", b"{}")
        loose_dir_hp = sep_y / "config.local" / "alpha" / "loose_tree"
        os.chmod(loose_dir_hp, 0o755)
        os.chmod(loose_dir_hp / "sub", 0o755)
        os.chmod(loose_dir_hp / "sub" / "leaf.json", 0o644)
        alpha_vfs.move("config.local://@/loose_tree", "config.local://@/tight_tree")
        tight_dir_hp = sep_y / "config.local" / "alpha" / "tight_tree"
        check(
            (os.lstat(cfg_loc_dir).st_mode & 0o777) == 0o700
            and (os.lstat(cfg_loc_f1).st_mode & 0o777) == 0o600
            and (os.lstat(cfg_loc_f2).st_mode & 0o777) == 0o600
            and (os.lstat(tight_dir_hp).st_mode & 0o777) == 0o700
            and (os.lstat(tight_dir_hp / "sub").st_mode & 0o777) == 0o700
            and (os.lstat(tight_dir_hp / "sub" / "leaf.json").st_mode & 0o777) == 0o600,
            "config.local:// directories, files, and moved directory subtrees must enforce 0o700 / 0o600",
        )

    # Verify ScopedVfs.move empty-directory overwrite and non-empty / type-mismatch collision normalization
    alpha_vfs.mkdir("cache://@/mv_dir_src/nested")
    alpha_vfs.write_bytes("cache://@/mv_dir_src/nested/item.txt", b"payload")
    alpha_vfs.mkdir("cache://@/mv_dir_empty_dst")
    alpha_vfs.move("cache://@/mv_dir_src", "cache://@/mv_dir_empty_dst")
    check(
        alpha_vfs.read_bytes("cache://@/mv_dir_empty_dst/nested/item.txt") == b"payload",
        "ScopedVfs.move must overwrite an existing empty destination directory consistently",
    )
    alpha_vfs.write_bytes("cache://@/mv_file_one.txt", b"1")
    got_eisdir = False
    try:
        alpha_vfs.move("cache://@/mv_file_one.txt", "cache://@/mv_dir_empty_dst")
    except IsADirectoryError:
        got_eisdir = True
    check(got_eisdir, "Moving regular file onto existing directory must raise IsADirectoryError")
    got_enotdir = False
    try:
        alpha_vfs.move("cache://@/mv_dir_empty_dst", "cache://@/mv_file_one.txt")
    except NotADirectoryError:
        got_enotdir = True
    check(got_enotdir, "Moving directory onto existing regular file must raise NotADirectoryError")
    alpha_vfs.mkdir("cache://@/mv_nonempty_src")
    got_enotempty = False
    try:
        alpha_vfs.move("cache://@/mv_nonempty_src", "cache://@/mv_dir_empty_dst")
    except OSError as exc_ne:
        got_enotempty = exc_ne.errno == errno.ENOTEMPTY
    check(got_enotempty, "Moving directory onto non-empty directory must raise OSError(ENOTEMPTY)")

    # Verify Windows UNC PureWindowsPath.as_uri() normalizes to 4-slash empty-authority SQLite read-only URI via public ModuleDatabase
    captured_ro_uris: list[str] = []
    real_sqlite_connect = sqlite3.connect

    with ModuleDatabase(alpha_vfs, "storage.local://@/unc_ro_probe.db") as unc_probe_db:
        real_ro_uri = f"{unc_probe_db.physical_path.path.as_uri()}?mode=rw"

        def _spy_sqlite_connect(target: str, *args: object, **kwargs: object) -> sqlite3.Connection:
            if kwargs.get("uri") is True:
                captured_ro_uris.append(str(target))
                return real_sqlite_connect(real_ro_uri, *args, **kwargs)
            return real_sqlite_connect(target, *args, **kwargs)

        with (
            mock.patch.object(type(unc_probe_db.physical_path.path), "as_uri", return_value="file://nas01/team/repo/unc_ro_probe.db"),
            mock.patch("sqlite3.connect", side_effect=_spy_sqlite_connect),
        ):
            with unc_probe_db.read_snapshot() as ro_snap:
                _ = ro_snap.query_one("SELECT 1")
                expect_yscb_code(
                    lambda: ro_snap.query_all("CREATE TABLE forbidden_ro_write (x INT)"),
                    ErrorCode.ACCESS_DENIED,
                )
    check(
        captured_ro_uris == ["file:////nas01/team/repo/unc_ro_probe.db?mode=rw"],
        f"Expected 4-slash empty-authority SQLite UNC URI (?mode=rw + query_only), got {captured_ro_uris}",
    )

    # Verify SpaceScanner incremental patch preserves canonical abs_path across consecutive Windows-style non-canonical patch_paths calls
    scan_canon_dir = sep_root / "scanner_canon_case"
    (scan_canon_dir / "y").mkdir(parents=True, exist_ok=True)
    (scan_canon_dir / "p").mkdir(parents=True, exist_ok=True)
    canon_file = scan_canon_dir / "p" / "AlphaFile.py"
    canon_file.write_text("x = 1\n", encoding="utf-8")
    canon_hub = VfsHub(
        UriMountTable(
            build_standard_mount_rules(
                HostPath(scan_canon_dir / "p"),
                HostPath(scan_canon_dir / "y"),
                project_root=HostPath(scan_canon_dir / "p"),
            )
        )
    )
    canon_kvfs = canon_hub.for_kernel()
    with ModuleDatabase(canon_kvfs, "storage.local://core/space/state.db") as canon_db:
        canon_reg = SpaceRegistry(
            canon_kvfs,
            canon_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "src"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("*.py",),
                ),
            ),
        )
        canon_scanner = SpaceScanner(canon_reg, canon_db)
        _ = canon_scanner.scan(SpaceId("core", "workspace"), force=True)
        _ = canon_scanner.scan(SpaceId("project", "src"), force=True)
        canon_file.write_text("x = 2\n", encoding="utf-8")
        canon_hp = HostPath(canon_file)
        non_canon_hp = object.__new__(HostPath)
        object.__setattr__(non_canon_hp, "path", Path(str(canon_hp).replace("AlphaFile.py", "alphafile.py")))
        object.__setattr__(non_canon_hp, "comparison_key", canon_hp.comparison_key)
        fallback_calls = [0]
        hash_seq = [0]
        orig_lstat_sc = os.lstat
        orig_scandir_reg = os.scandir

        def _counting_scandir(p: object):
            fallback_calls[0] += 1
            return orig_scandir_reg(str(p))

        def _next_mock_hash(*_a: object, **_kw: object) -> str:
            hash_seq[0] += 1
            return f"{hash_seq[0]:064x}"

        with (
            mock.patch("core.filesystem.space.scanner.IS_WINDOWS", True),
            mock.patch("core.filesystem.space.scanner.os.lstat", return_value=orig_lstat_sc(canon_hp.path)),
            mock.patch("core.filesystem.space.scanner.is_symlink_or_reparse", return_value=False),
            mock.patch("core.filesystem.space.scanner.safe_realpath", return_value=str(canon_hp)),
            mock.patch("core.filesystem.space.scanner.spc_compute_file_hash", side_effect=_next_mock_hash),
            mock.patch("core.filesystem.space.registry.os.scandir", side_effect=_counting_scandir),
        ):
            b1_canon = canon_scanner.patch_paths((non_canon_hp,))
            b2_canon = canon_scanner.patch_paths((non_canon_hp,))
        check(
            any(b.space_id == SpaceId("project", "src") for b in b1_canon)
            and any(b.space_id == SpaceId("project", "src") for b in b2_canon)
            and fallback_calls[0] == 0,
            f"SpaceScanner corrupted abs_path on first patch causing spurious full fallback scan on second patch: fb={fallback_calls[0]}",
        )

        # Verify project/gitignore allows positive <yscb_root>/release rules while blocking negations, other control dirs, and third-party modules
        rel_gi_dir = sep_root / "proj_release_gi"
        rel_gi_proj = rel_gi_dir / "repo"
        rel_gi_yscb = rel_gi_proj / "ys_codebase"
        rel_gi_yscb.mkdir(parents=True, exist_ok=True)
        rel_gi_hub = VfsHub(
            UriMountTable(
                build_standard_mount_rules(
                    HostPath(rel_gi_proj),
                    HostPath(rel_gi_yscb),
                    project_root=HostPath(rel_gi_proj),
                )
            )
        )
        rel_gi_kvfs = rel_gi_hub.for_kernel()
        with ModuleDatabase(rel_gi_kvfs, "storage.local://core/space/state.db") as rel_gi_db:
            rel_gi_reg = SpaceRegistry(
                rel_gi_kvfs,
                rel_gi_db,
                static_specs=(
                    SpaceSpec(
                        space_id=SpaceId("project", "gitignore"),
                        entries=(SemanticUri.parse("project://"),),
                        include=(
                            "ys_codebase/release/**/*.zip",
                            "ys_codebase/release/yscb.py",
                            "ys_codebase/**/release/**/*.zip",
                            "ys_codebase/release/../config/secret.json",
                            "ys_codebase/config/secret.json",
                            "ys_codebase/source/core/hack.py",
                            "!ys_codebase/release/yscb.py",
                        ),
                    ),
                    SpaceSpec(
                        space_id=SpaceId("alpha", "gitignore"),
                        entries=(SemanticUri.parse("project://"),),
                        include=("ys_codebase/release/**/*.zip",),
                    ),
                ),
            )
            _, rel_gi_groups = GitignoreMaterializer(rel_gi_reg, rel_gi_kvfs).render_managed_block()
            check(
                rel_gi_groups.get("project") == ("ys_codebase/release/**/*.zip", "ys_codebase/release/yscb.py")
                and rel_gi_groups.get("alpha", ()) == (),
                f"Expected only positive project release rules and zero third-party/config/negation leaks, got {rel_gi_groups}",
            )
            rel_gi_reg.set_dynamic_space(
                ModuleId("alpha"),
                "empty_ent_leak",
                SpaceSpec(
                    space_id=SpaceId("alpha", "empty_ent_leak"),
                    entries=(),
                    include=("ys_codebase/release/escalated.zip", "project://ys_codebase/release/uri_escalated.zip"),
                ),
            )
            rel_gi_comp = SpaceRegistry(
                rel_gi_kvfs,
                rel_gi_db,
                static_specs=(
                    SpaceSpec(
                        space_id=SpaceId("project", "gitignore"),
                        entries=(SemanticUri.parse("project://"),),
                        compose=("alpha/empty_ent_leak",),
                        include=("ys_codebase/release/yscb.py",),
                    ),
                ),
            )
            _, comp_gi_groups = GitignoreMaterializer(rel_gi_comp, rel_gi_kvfs).render_managed_block()
            check(
                comp_gi_groups.get("project") == ("ys_codebase/release/yscb.py",),
                f"Composed third-party space with entries=() must not escalate owner to project: {comp_gi_groups}",
            )
        coloc_rel_dir = rel_gi_dir / "coloc_ws"
        coloc_rel_dir.mkdir(parents=True, exist_ok=True)
        coloc_rel_hub = VfsHub(
            UriMountTable(
                build_standard_mount_rules(
                    HostPath(coloc_rel_dir),
                    HostPath(coloc_rel_dir),
                    project_root=HostPath(coloc_rel_dir),
                )
            )
        )
        coloc_rel_kvfs = coloc_rel_hub.for_kernel()
        with ModuleDatabase(coloc_rel_kvfs, "storage.local://core/space/state.db") as coloc_rel_db:
            coloc_rel_reg = SpaceRegistry(
                coloc_rel_kvfs,
                coloc_rel_db,
                static_specs=(
                    SpaceSpec(
                        space_id=SpaceId("project", "gitignore"),
                        entries=(SemanticUri.parse("project://"),),
                        include=("release/**/*.zip", "!release/**/*.zip", "**/release/*.zip", "config/x.json"),
                    ),
                    SpaceSpec(
                        space_id=SpaceId("alpha", "gitignore"),
                        entries=(),
                        include=("release/**/*.zip",),
                    ),
                ),
            )
            _, coloc_rel_groups = GitignoreMaterializer(coloc_rel_reg, coloc_rel_kvfs).render_managed_block()
            check(
                coloc_rel_groups.get("project") == ("release/**/*.zip",)
                and coloc_rel_groups.get("alpha", ()) == (),
                f"Co-located project must allow positive release/** only and block module/negated rules: {coloc_rel_groups}",
            )


def _verify_non_utf8_readonly_owner_tunnel_and_iter_pattern(base_root: Path) -> None:
    fx_root = base_root / "non_utf8_ro_owner_and_iter_pattern"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    proj_dir = proj_hp.path
    svfs = fx.hub.for_module(ModuleId("writer"))
    kvfs = fx.hub.for_kernel()

    if os.name != "nt":
        case_dir = proj_dir / "non_utf8_ro_case"
        case_dir.mkdir(parents=True, exist_ok=True)
        bad_subdir_raw = os.path.join(str(case_dir), os.fsdecode(b"bad_\xff_dir"))
        bad_file_raw = os.path.join(bad_subdir_raw, "locked.txt")
        created_bad = False
        try:
            os.mkdir(bad_subdir_raw)
            fd_ro = os.open(bad_file_raw, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd_ro, b"readonly-payload")
            finally:
                os.close(fd_ro)
            os.chmod(bad_file_raw, 0o444)
            created_bad = True
        except OSError:
            created_bad = False
        if sys.platform.startswith("linux"):
            check(created_bad, "Linux must support creating non-UTF-8 test directory")
        if created_bad:
            try:
                del_code: Optional[ErrorCode] = None
                try:
                    svfs.delete("project://non_utf8_ro_case", recursive=True)
                except YscbError as exc_del:
                    del_code = exc_del.detail.code
                check(
                    del_code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED),
                    f"ScopedVfs.delete must fail closed on non-UTF-8 readonly subdir, got {del_code}",
                )
                mv_code: Optional[ErrorCode] = None
                try:
                    svfs.move("project://non_utf8_ro_case", "project://non_utf8_ro_moved")
                except YscbError as exc_mv:
                    mv_code = exc_mv.detail.code
                check(
                    mv_code in (ErrorCode.READONLY_VIOLATION, ErrorCode.ACCESS_DENIED),
                    f"ScopedVfs.move must fail closed on non-UTF-8 readonly subdir, got {mv_code}",
                )
                check(os.path.isfile(bad_file_raw), "Readonly file inside non-UTF-8 subdir must survive untouched")
                fd_chk = os.open(bad_file_raw, os.O_RDONLY)
                try:
                    kept_bytes = os.read(fd_chk, 64)
                finally:
                    os.close(fd_chk)
                check(kept_bytes == b"readonly-payload", f"Unexpected payload after blocked delete/move: {kept_bytes!r}")
            finally:
                try:
                    os.chmod(bad_file_raw, 0o600)
                except OSError:
                    pass
                priv_src_uri = "config.local://writer/priv_sur_src"
                priv_dst_uri = "config.local://writer/priv_sur_dst"
                kvfs.mkdir(priv_src_uri)
                priv_src_hp = kvfs.try_get_physical_path(priv_src_uri)
                if priv_src_hp is None:
                    raise AssertionError("Expected physical path for config.local://writer/priv_sur_src")
                priv_bad_raw = os.path.join(str(priv_src_hp), os.fsdecode(b"priv_\xff_secret.txt"))
                fd_priv = os.open(priv_bad_raw, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
                try:
                    os.write(fd_priv, b"secret")
                finally:
                    os.close(fd_priv)
                os.chmod(priv_bad_raw, 0o644)
                priv_root_hp = HostPath(priv_src_hp.path.parent.parent)
                priv_prov = PhysicalDirectoryProvider(
                    "config.local",
                    priv_root_hp,
                    base_capabilities=(
                        VfsCapabilities.READABLE
                        | VfsCapabilities.WRITABLE
                        | VfsCapabilities.ENUMERABLE
                        | VfsCapabilities.PHYSICAL_PATH
                    ),
                )
                priv_prov.move(SemanticUri.parse(priv_src_uri), SemanticUri.parse(priv_dst_uri))
                priv_dst_hp = kvfs.try_get_physical_path(priv_dst_uri)
                if priv_dst_hp is None:
                    raise AssertionError("Expected physical path for config.local://writer/priv_sur_dst")
                moved_bad_raw = os.path.join(str(priv_dst_hp), os.fsdecode(b"priv_\xff_secret.txt"))
                check(
                    (os.lstat(moved_bad_raw).st_mode & 0o777) == 0o600,
                    "Moving non-UTF-8 file within config.local:// must tighten permissions to 0o600",
                )

    alpha_zone = proj_dir / "alpha_zone"
    alpha_zone.mkdir(parents=True, exist_ok=True)
    alpha_secret = alpha_zone / "secret.txt"
    alpha_secret.write_text("owned", encoding="utf-8")
    alpha_secret_hp = HostPath(alpha_secret)
    alpha_ro_spec = SpaceSpec(
        space_id=SpaceId("alpha", "readonly"),
        entries=(SemanticUri.parse("project://alpha_zone"),),
        include=("*",),
    )
    beta_ro_spec = SpaceSpec(
        space_id=SpaceId("beta", "readonly"),
        entries=(SemanticUri.parse("project://"),),
        include=("alpha_zone/*",),
    )
    solo_owner_matcher = SpaceRegistry.build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(alpha_ro_spec,),
    )
    check(
        solo_owner_matcher(alpha_secret_hp, "alpha") is True and solo_owner_matcher(alpha_secret_hp, "beta") is False,
        "Positive control: exclusive alpha readonly owner tunnel must allow alpha and deny beta",
    )
    dual_owner_matcher = SpaceRegistry.build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(alpha_ro_spec, beta_ro_spec),
    )
    proj_raw_str = str(proj_hp)

    def _fault_on_beta_bundle(raw_p: str) -> bool:
        if raw_p == proj_raw_str:
            raise YscbError(ErrorCode.ACCESS_DENIED, "simulated readonly bundle evaluation error")
        return False

    with mock.patch("core.filesystem.space.registry.is_symlink_or_reparse", side_effect=_fault_on_beta_bundle):
        check(
            dual_owner_matcher(alpha_secret_hp, "alpha") is False,
            "Owner-tunnel matcher must fail closed when evaluating any peer readonly bundle raises YscbError",
        )

    def _fault_always(_raw_p: str) -> bool:
        raise YscbError(ErrorCode.ACCESS_DENIED, "simulated caller readonly bundle evaluation error")

    with mock.patch("core.filesystem.space.registry.is_symlink_or_reparse", side_effect=_fault_always):
        check(
            solo_owner_matcher(alpha_secret_hp, "alpha") is False,
            "Owner-tunnel matcher must fail closed when caller readonly bundle evaluation raises YscbError",
        )

    pat_fx = _provision_vfs_hub(fx_root / "iter_pat_ws")
    pat_proj_hp = pat_fx.project_root
    if pat_proj_hp is None:
        raise RuntimeError("Expected project_root for iter_pat_ws")
    pat_root = pat_proj_hp.path
    (pat_root / "src" / "nested").mkdir(parents=True, exist_ok=True)
    (pat_root / "root.py").write_text("r = 1\n", encoding="utf-8")
    (pat_root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (pat_root / "src" / "nested" / "b.py").write_text("b = 1\n", encoding="utf-8")
    (pat_root / "src" / "UPPER.PY").write_text("u = 1\n", encoding="utf-8")
    pat_spec = SpaceSpec(
        space_id=SpaceId("project", "iter_pat"),
        entries=(SemanticUri.parse("project://"),),
        include=("*",),
    )
    pat_kvfs = pat_fx.hub.for_kernel()
    with ModuleDatabase(pat_kvfs, "storage.local://core/space/iter_pat.db") as pat_db:
        pat_reg = SpaceRegistry(pat_kvfs, pat_db, static_specs=(pat_spec,))
        single_star_rels = [str(e.rel_path) for e in pat_reg.iter_files("project/iter_pat", pattern="src/*.py")]
        check(
            single_star_rels == ["src/a.py"],
            f"iter_files(pattern='src/*.py') must match src/a.py only and exclude nested files: {single_star_rels}",
        )
        doublestar_rels = [str(e.rel_path) for e in pat_reg.iter_files("project/iter_pat", pattern="**/*.py")]
        check(
            doublestar_rels == ["root.py", "src/a.py", "src/nested/b.py"],
            f"iter_files(pattern='**/*.py') must match root.py and nested .py files: {doublestar_rels}",
        )
        upper_case_rels = [str(e.rel_path) for e in pat_reg.iter_files("project/iter_pat", pattern="*.PY")]
        check(
            upper_case_rels == ["src/UPPER.PY"],
            f"iter_files(pattern='*.PY') must be case-sensitive and not match .py files: {upper_case_rels}",
        )


def _verify_r1b_authorized_readonly_and_contributed_yscb_subpath(fx_root: Path) -> None:
    from core.metadata.contributes.aggregator import ctb_check_contributed_target_uri

    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://release"), "dev") is None,
        "yscb://release must be permitted",
    )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://custom_bucket/nested"), "dev") is None,
        "non-reserved yscb://<subdir> must be permitted",
    )
    for forbidden_uri in (
        "yscb://",
        "yscb://.modules",
        "yscb://config.local",
        "yscb://storage.local",
        "yscb://.venv",
        "yscb://.cache",
        "yscb://.snapshots",
        "yscb://.mirror",
        "yscb://.build",
        "yscb://config",
        "yscb://storage",
        "yscb://source",
        "yscb://yscb.config.json",
        "yscb://.yscbignore",
        "yscb://custom/.git",
        "yscb://custom/sub/.git/config",
    ):
        check(
            ctb_check_contributed_target_uri(SemanticUri.parse(forbidden_uri), "dev") is not None,
            f"Reserved or root URI must remain forbidden: {forbidden_uri}",
        )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://@/foo"), "project") is not None,
        "Project URI scheme must not allow yscb://@/ placeholder",
    )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://@/sub"), "source") is not None,
        "Module whose ID matches a reserved yscb top segment must be blocked after binding @/",
    )

    ws_dir = fx_root / "r1b_ws"
    rel_dir = ws_dir / "host" / ".yscb" / "release"
    rel_dir.mkdir(parents=True, exist_ok=True)
    rel_rule = MountRule(
        scheme="module.release",
        target_path=HostPath(rel_dir),
        capabilities=(
            VfsCapabilities.READABLE
            | VfsCapabilities.WRITABLE
            | VfsCapabilities.PERSISTENT
            | VfsCapabilities.ENUMERABLE
            | VfsCapabilities.PHYSICAL_PATH
        ),
        provider_module=ModuleId("dev"),
    )
    fx = _provision_vfs_hub(
        ws_dir,
        extra_rules=(rel_rule,),
        access_policy=AccessPolicy(
            extra_writable_schemes={ModuleId("dev"): frozenset({"module.source", "module.build"})}
        ),
    )
    kvfs = fx.hub.for_kernel()
    demo_mf = fx.yscb_root.path / "source" / "demo" / "manifest.json"
    core_mf = fx.yscb_root.path / "source" / "core" / "manifest.json"
    rel_idx = rel_dir / "demo" / "index.json"
    for p in (demo_mf, core_mf, rel_idx):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")

    dev_ro_spec = SpaceSpec(
        space_id=SpaceId("dev", "readonly"),
        entries=(SemanticUri.parse("module.source://"), SemanticUri.parse("module.release://")),
        include=("module.source://*/manifest.json", "module.release://**"),
    )
    rogue_ro_spec = SpaceSpec(
        space_id=SpaceId("rogue", "readonly"),
        entries=(SemanticUri.parse("module.source://"),),
        include=("module.source://*/manifest.json",),
    )
    auth_map = {"dev": frozenset({"module.source", "module.build"})}
    matcher = SpaceRegistry.build_stateless_readonly_matcher(
        kvfs,
        static_specs=(dev_ro_spec, rogue_ro_spec),
        authorized_readonly_schemes=auth_map,
    )
    owner_matcher = SpaceRegistry.build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(dev_ro_spec, rogue_ro_spec),
        authorized_readonly_schemes=auth_map,
    )
    check(matcher(HostPath(demo_mf)), "Authorized dev/readonly must protect module.source://demo/manifest.json")
    check(matcher(HostPath(core_mf)), "Authorized dev/readonly must protect module.source://core/manifest.json")
    check(matcher(HostPath(rel_idx)), "Authorized dev/readonly must protect module.release://demo/index.json")
    check(owner_matcher(HostPath(demo_mf), "dev"), "Authorized dev must own tunnel over demo/manifest.json")
    check(not owner_matcher(HostPath(demo_mf), "rogue"), "Unauthorized rogue must not own tunnel over demo/manifest.json")

    rogue_only_matcher = SpaceRegistry.build_stateless_readonly_matcher(
        kvfs,
        static_specs=(rogue_ro_spec,),
        authorized_readonly_schemes={},
    )
    check(not rogue_only_matcher(HostPath(demo_mf)), "Unauthorized rogue/readonly must not lock module.source://")


def _verify_storage_grant_core_protection_and_readonly_filter(fx_root: Path) -> None:
    from functools import partial
    import json
    from core.execution.runtime import build_workspace_module_services_factory, resolve_vfs_access_policy
    from core.metadata.config import ConfigStore
    from core.metadata.contributes import ContributesAggregator
    from core.surface.bootstrap.factory import WorkspaceKernel
    from core.surface.sdk.client import _LazySdkWorkspaceContext

    ws = fx_root / "storage_grant_ws"
    host_p = ws / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    for d_rel in ("config/core", "config/victim", "storage/core", "storage/victim", "storage/worker"):
        (yscb_p / d_rel).mkdir(parents=True, exist_ok=True)
    proj_p.mkdir(parents=True, exist_ok=True)

    rw_caps = (
        VfsCapabilities.READABLE
        | VfsCapabilities.WRITABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
    )
    extra_rules = (
        MountRule(scheme="cfg.alias", target_uri=SemanticUri.parse("config://"), capabilities=rw_caps),
        MountRule(scheme="sto.alias", target_uri=SemanticUri.parse("storage://"), capabilities=rw_caps),
        MountRule(scheme="cfg.phys", target_path=HostPath(yscb_p / "config"), capabilities=rw_caps),
        MountRule(scheme="sto.phys", target_path=HostPath(yscb_p / "storage"), capabilities=rw_caps),
    )
    pol = AccessPolicy(
        extra_writable_schemes={
            ModuleId("grantmod"): frozenset({"storage", "config"}),
            ModuleId("combo"): frozenset({"storage", "config", "module.source"}),
        }
    )
    rules = build_standard_mount_rules(HostPath(host_p), HostPath(yscb_p), project_root=HostPath(proj_p), extra_rules=extra_rules)
    hub = VfsHub(UriMountTable(rules), access_policy=pol)

    worker_vfs = hub.for_module(ModuleId("worker"))
    worker_vfs.write_text("storage://@/self.txt", "mine")
    check(worker_vfs.read_text("storage://worker/self.txt") == "mine", "Un-granted module must write own storage://@/")
    for denied_uri in ("storage://victim/hijack.txt", "storage://core/hijack.txt", "config://victim/x.json", "config://core/x.json"):
        expect_yscb_code(partial(worker_vfs.write_text, denied_uri, "bad"), ErrorCode.ACCESS_DENIED)

    grant_vfs = hub.for_module(ModuleId("grantmod"))
    grant_vfs.write_text("storage://victim/shared.txt", "shared")
    grant_vfs.write_text("storage://@/own.txt", "own")
    grant_vfs.write_text("config://victim/config.project.json", "{}")
    check(grant_vfs.read_text("storage://victim/shared.txt") == "shared", "Granted module must write storage://victim/")
    check(grant_vfs.read_text("config://victim/config.project.json") == "{}", "Granted module must write config://victim/")

    for core_denied in (
        "storage://core/hijack.txt",
        "storage://CORE/hijack.txt",
        "config://core/config.project.json",
        "config://CORE/config.project.json",
        "sto.alias://core/hijack.txt",
        "cfg.alias://core/config.project.json",
        "sto.phys://core/hijack.txt",
        "cfg.phys://core/config.project.json",
    ):
        expect_yscb_code(partial(grant_vfs.write_text, core_denied, "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: grant_vfs.mkdir("storage://core"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: grant_vfs.mkdir("config://core"), ErrorCode.ACCESS_DENIED)

    kvfs = hub.for_kernel()
    kvfs.write_text("storage://core/kernel_ok.txt", "ok")
    kvfs.write_text("config://core/kernel_ok.json", "{}")

    (host_p / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": "file://local",
                "installed_modules": {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    core_cfg_path = yscb_p / "config" / "core" / "config.project.json"
    core_cfg_path.write_text(
        json.dumps(
            {
                "project_root": "project",
                "vfs_access": {
                    "extra_writable_schemes": {
                        "grantmod": ["storage", "config"],
                        "combo": ["storage", "config", "module.source"],
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    cfg_store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
    resolved_pol = resolve_vfs_access_policy(cfg_store)
    check(
        resolved_pol.extra_writable_schemes.get(ModuleId("grantmod")) == frozenset({"storage", "config"}),
        "resolve_vfs_access_policy must allow granting 'storage' and 'config'",
    )

    fac = build_workspace_module_services_factory(HostPath(host_p), HostPath(yscb_p))
    svc_grant = fac(ModuleId("grantmod"))
    svc_grant.vfs.write_text("storage://victim/from_svc.txt", "ok")
    expect_yscb_code(lambda: svc_grant.vfs.write_text("storage://core/from_svc.txt", "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svc_grant.vfs.write_text("config://core/from_svc.json", "{}"), ErrorCode.ACCESS_DENIED)
    svc_defaults = getattr(svc_grant.contributes_loader, "__defaults__", ()) or ()
    svc_agg = next((obj for obj in svc_defaults if isinstance(obj, ContributesAggregator)), None)
    check(svc_agg is not None, "Expected ContributesAggregator bound in services factory")
    if svc_agg is not None:
        check("grantmod" not in svc_agg._authorized_readonly_schemes, "services must exclude storage/config-only module")
        check(
            svc_agg._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            f"services must filter storage/config from authorized_readonly_schemes: {svc_agg._authorized_readonly_schemes}",
        )

    kernel = WorkspaceKernel(
        host_dir=HostPath(host_p),
        yscb_root=HostPath(yscb_p),
        is_daemon_host=False,
        force_cold=True,
        extra_modules=(),
        yscb_script_path=None,
        allow_auto_spawn=False,
    )
    try:
        check("grantmod" not in kernel._authorized_readonly_schemes, "WorkspaceKernel must exclude storage/config-only module")
        check(
            kernel._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            f"WorkspaceKernel must filter storage/config: {kernel._authorized_readonly_schemes}",
        )
        check(
            "grantmod" not in kernel._contributes._authorized_readonly_schemes
            and kernel._contributes._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            "WorkspaceKernel contributes aggregator must filter storage/config",
        )
    finally:
        kernel.close()

    sdk_ctx = _LazySdkWorkspaceContext(HostPath(yscb_p))
    check(sdk_ctx._contributes is not None, "Expected SDK context contributes aggregator")
    if sdk_ctx._contributes is not None:
        sdk_ro = sdk_ctx._contributes._authorized_readonly_schemes
        check("grantmod" not in sdk_ro, "SDK client must exclude storage/config-only module")
        check(sdk_ro.get("combo") == frozenset({"module.source"}), f"SDK client must filter storage/config: {sdk_ro}")

    for bad_scheme in ("config.local", "storage.local", "cache"):
        core_cfg_path.write_text(
            json.dumps({"vfs_access": {"extra_writable_schemes": {"rogue": [bad_scheme]}}}, indent=2),
            encoding="utf-8",
        )
        cfg_store.reload()
        expect_yscb_code(lambda: resolve_vfs_access_policy(cfg_store), ErrorCode.CONFIG_INVALID)

from dev.testing import LogicalTestFixture


class TestVfsStorageSpace(LogicalTestFixture):
    """Decomposed test_vfs_storage_space.py checks."""

    def test_vfs_scheme_matrix_and_mount_guards(self) -> None:
        _verify_vfs_scheme_matrix_and_mount_guards(self.temp_dir)

    def test_vfs_containment_readonly_echo_and_memory(self) -> None:
        _verify_vfs_containment_readonly_echo_and_memory(self.temp_dir)

    def test_storage_gatekeeping_wal_mvcc_migrations_and_vault(self) -> None:
        _verify_storage_gatekeeping_wal_mvcc_migrations_and_vault(self.temp_dir)

    def test_space_algebra_pruning_and_dynamic_gitignore(self) -> None:
        _verify_space_algebra_pruning_and_dynamic_gitignore(self.temp_dir)

    def test_space_scanner_policies_racy_clean_and_cursors(self) -> None:
        _verify_space_scanner_policies_racy_clean_and_cursors(self.temp_dir)

    def test_cross_mount_boundaries_and_space_algebra_invariants(self) -> None:
        _verify_cross_mount_boundaries_and_space_algebra_invariants(self.temp_dir)

    def test_covering_mounts_open_read_and_local_isolation(self) -> None:
        _verify_covering_mounts_open_read_and_local_isolation(self.temp_dir)

    def test_sqlite_error_classification_and_uri_globs(self) -> None:
        _verify_sqlite_error_classification_and_uri_globs(self.temp_dir)

    def test_scoped_vfs_glob_and_resolve_caller_uri(self) -> None:
        _verify_scoped_vfs_glob_and_resolve_caller_uri(self.temp_dir)

    def test_storage_and_space_profiler_hooks(self) -> None:
        _verify_storage_and_space_profiler_hooks(self.temp_dir)

    def test_owner_readonly_tunnel_and_symlink_import(self) -> None:
        _verify_owner_readonly_tunnel_and_symlink_import(self.temp_dir)

    def test_concurrent_atomic_open_read_and_caret_rules(self) -> None:
        _verify_concurrent_atomic_open_read_and_caret_rules(self.temp_dir)

    def test_space_alias_isolation_gitignore_and_posix_reserved_delete(self) -> None:
        _verify_space_alias_isolation_gitignore_and_posix_reserved_delete(self.temp_dir)

    def test_scoped_move_git_guards_and_ignored_watch_subroots(self) -> None:
        _verify_scoped_move_git_guards_and_ignored_watch_subroots(self.temp_dir)

    def test_scheme_isolation_subtree_move_and_gitignore_markers(self) -> None:
        _verify_scheme_isolation_subtree_move_and_gitignore_markers(self.temp_dir)

    def test_non_utf8_readonly_owner_tunnel_and_iter_pattern(self) -> None:
        _verify_non_utf8_readonly_owner_tunnel_and_iter_pattern(self.temp_dir)

    def test_r1b_authorized_readonly_and_contributed_yscb_subpath(self) -> None:
        _verify_r1b_authorized_readonly_and_contributed_yscb_subpath(self.temp_dir)

    def test_storage_grant_core_protection_and_readonly_filter(self) -> None:
        _verify_storage_grant_core_protection_and_readonly_filter(self.temp_dir)

    def test_space_registry_dag_parallel_edges_and_errors(self) -> None:
        _verify_space_registry_dag_parallel_edges_and_errors(self.temp_dir)

    def test_readonly_policy_preserves_posix_exec_bits(self) -> None:
        _verify_readonly_policy_preserves_posix_exec_bits(self.temp_dir)

    def test_task04_fts5_and_incremental_patch_paths(self) -> None:
        _verify_task04_fts5_and_incremental_patch_paths(self.temp_dir)

    def test_storage_and_space_performance_invariants(self) -> None:
        _verify_storage_and_space_performance_invariants(self.temp_dir)

    def test_residual_wal_checkpoint_and_worker_signal_diagnostics(self) -> None:
        _verify_residual_wal_checkpoint_and_worker_signal_diagnostics(self.temp_dir)

    def test_module_source_space_includes_source_core_while_gitignore_and_readonly_block(self) -> None:
        _verify_module_source_space_includes_source_core(self.temp_dir)

    def test_write_stream_atomic_and_owner_only_isolation(self) -> None:
        _verify_write_stream_atomic_and_owner_only(self.temp_dir)


def _verify_readonly_policy_preserves_posix_exec_bits(base_root: Path) -> None:
    ro_dir = base_root / "ro_exec_bits"
    ro_dir.mkdir(parents=True, exist_ok=True)
    script_p = ro_dir / "tool.sh"
    plain_p = ro_dir / "notes.txt"
    missing_hp = HostPath(ro_dir / "does_not_exist.txt")
    script_p.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    plain_p.write_text("plain\n", encoding="utf-8")
    script_hp = HostPath(script_p)
    plain_hp = HostPath(plain_p)
    pol = ReadonlyPolicy()

    check(pol.lock_file(missing_hp) is False and pol.unlock_file(missing_hp) is False)
    if not IS_WINDOWS:
        os.chmod(script_p, 0o755)
        os.chmod(plain_p, 0o644)

        check(pol.lock_file(script_hp) is True and pol.is_os_readonly(script_hp))
        check((os.lstat(script_p).st_mode & 0o777) == 0o555, "lock_file must preserve +x (0o755 -> 0o555)")
        check(pol.lock_file(script_hp) is True and (os.lstat(script_p).st_mode & 0o777) == 0o555)

        check(pol.unlock_file(script_hp) is True and not pol.is_os_readonly(script_hp))
        check((os.lstat(script_p).st_mode & 0o777) == 0o755, "unlock_file must preserve +x (0o555 -> 0o755)")
        check(pol.unlock_file(script_hp) is True and (os.lstat(script_p).st_mode & 0o777) == 0o755)

        check(pol.lock_file(plain_hp) is True and (os.lstat(plain_p).st_mode & 0o777) == 0o444)
        check(pol.lock_file(plain_hp) is True and (os.lstat(plain_p).st_mode & 0o777) == 0o444)
        check(pol.unlock_file(plain_hp) is True and (os.lstat(plain_p).st_mode & 0o777) == 0o644)
        check(pol.unlock_file(plain_hp) is True and (os.lstat(plain_p).st_mode & 0o777) == 0o644)

        check(pol.lock_file(script_hp) is True and (os.lstat(script_p).st_mode & 0o777) == 0o555)
        with pol.authorized_write_tunnel(script_hp):
            check((os.lstat(script_p).st_mode & 0o777) == 0o755, "authorized_write_tunnel must keep +x while unlocked")
        check((os.lstat(script_p).st_mode & 0o777) == 0o555, "authorized_write_tunnel must keep +x after relock")

        sym_p = ro_dir / "sym_tool.sh"
        sym_p.write_text("placeholder", encoding="utf-8")
        sym_hp = HostPath(sym_p)
        sym_p.unlink()
        os.symlink(script_p, sym_p)
        try:
            expect_yscb_code(lambda: pol.lock_file(sym_hp), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: pol.unlock_file(sym_hp), ErrorCode.ACCESS_DENIED)
        finally:
            sym_p.unlink(missing_ok=True)
    else:
        check(pol.lock_file(script_hp) is True and pol.is_os_readonly(script_hp))
        check(pol.unlock_file(script_hp) is True and not pol.is_os_readonly(script_hp))


def _verify_space_registry_dag_parallel_edges_and_errors(base_root: Path) -> None:
    fx_root = base_root / "space_dag_conv"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    (proj_hp.path / "keep.py").write_text("ok = 1\n", encoding="utf-8")

    with ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/dag_conv.db") as sp_db:
        reg_ok = SpaceRegistry(
            fx.hub.for_kernel(),
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("core", "base"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("*.py",),
                ),
                SpaceSpec(
                    space_id=SpaceId("core", "dup_pre"),
                    entries=(SemanticUri.parse("project://"),),
                    presets=("core/base", "core/base"),
                ),
                SpaceSpec(
                    space_id=SpaceId("core", "cancel_comp"),
                    compose=("core/base", "!core/base"),
                ),
            ),
        )
        check(
            [str(e.rel_path) for e in reg_ok.iter_files(SpaceId("core", "dup_pre"))] == ["keep.py"]
            and list(reg_ok.iter_files(SpaceId("core", "cancel_comp"))) == [],
            "Duplicate preset and pos/neg parallel compose edges must compile without false cycle",
        )
        expect_yscb_code(
            lambda: SpaceRegistry(
                fx.hub.for_kernel(),
                sp_db,
                static_specs=(SpaceSpec(space_id=SpaceId("core", "bad_pre"), presets=("core/no_such",)),),
            ),
            ErrorCode.SPACE_NOT_FOUND,
        )
        expect_yscb_code(
            lambda: SpaceRegistry(
                fx.hub.for_kernel(),
                sp_db,
                static_specs=(SpaceSpec(space_id=SpaceId("core", "bad_cmp"), compose=("core/no_such",)),),
            ),
            ErrorCode.SPACE_NOT_FOUND,
        )
        expect_yscb_code(
            lambda: SpaceRegistry(
                fx.hub.for_kernel(),
                sp_db,
                static_specs=(SpaceSpec(space_id=SpaceId("core", "self_pre"), presets=("core/self_pre",)),),
            ),
            ErrorCode.SPACE_CYCLE,
        )
        expect_yscb_code(
            lambda: SpaceRegistry(
                fx.hub.for_kernel(),
                sp_db,
                static_specs=(
                    SpaceSpec(space_id=SpaceId("core", "c1"), compose=("core/c2",)),
                    SpaceSpec(space_id=SpaceId("core", "c2"), compose=("core/c1",)),
                ),
            ),
            ErrorCode.SPACE_CYCLE,
        )


def _verify_task04_fts5_and_incremental_patch_paths(base_root: Path) -> None:
    # 1. A1: SQLite FTS5 virtual table + optimize + bm25 MATCH query via SnapshotReader
    ws = base_root / "task04_fts5_and_patch"
    fx = _provision_vfs_hub(ws)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    kern = fx.hub.for_kernel()

    with ModuleDatabase(
        kern,
        "storage.local://core/fts5_test.db",
        migrations=(
            SchemaMigration(
                version=1,
                description="Create FTS5 virtual table",
                sql_statements=("CREATE VIRTUAL TABLE docs USING fts5(title, body)",),
            ),
        ),
    ) as fts_db:
        with fts_db.write_transaction() as tx:
            tx.execute(
                "INSERT INTO docs(title, body) VALUES (?, ?)",
                ("Alpha Architecture", "microkernel space scanner incremental patch"),
            )
            tx.execute(
                "INSERT INTO docs(title, body) VALUES (?, ?)",
                ("Beta Notes", "sqlite fts5 full text search ranking bm25"),
            )
            tx.execute("INSERT INTO docs(docs) VALUES('optimize')")
            ver_row = tx.query_one("PRAGMA data_version")
            check(ver_row is not None and isinstance(ver_row[0], int), f"PRAGMA data_version failed: {ver_row}")
            expect_yscb_code(
                lambda: tx.execute("PRAGMA data_version = 1"),
                ErrorCode.ACCESS_DENIED,
            )

        with fts_db.read_snapshot() as snap:
            rows = snap.query_all(
                "SELECT title, bm25(docs) FROM docs WHERE docs MATCH ? ORDER BY bm25(docs)",
                ("fts5",),
            )
            check(
                len(rows) == 1 and rows[0][0] == "Beta Notes" and isinstance(rows[0][1], float),
                f"FTS5 MATCH + bm25 query via SnapshotReader failed: {rows!r}",
            )

    # 2. C4: True O(k) incremental patch_paths for new files, multi-entry, composed/union, and skipping unscanned spaces
    dir_a = proj_hp.path / "dir_a"
    dir_b = proj_hp.path / "dir_b"
    dir_c = proj_hp.path / "dir_c"
    for d in (dir_a, dir_b, dir_c):
        d.mkdir(parents=True, exist_ok=True)
    (dir_a / "a1.py").write_text("a = 1\n", encoding="utf-8")
    (dir_b / "b1.py").write_text("b = 1\n", encoding="utf-8")
    (dir_c / "c1.py").write_text("c = 1\n", encoding="utf-8")

    unscanned_spec = SpaceSpec(
        space_id=SpaceId("project", "unscanned_sp"),
        entries=(SemanticUri.parse("project://dir_a"),),
        include=("*.py",),
        watch=True,
    )
    single_spec = SpaceSpec(
        space_id=SpaceId("project", "single_sp"),
        entries=(SemanticUri.parse("project://dir_c"),),
        include=("*.py",),
        watch=True,
    )
    multi_spec = SpaceSpec(
        space_id=SpaceId("project", "multi_sp"),
        entries=(SemanticUri.parse("project://dir_a"), SemanticUri.parse("project://dir_b")),
        include=("*.py",),
        watch=True,
    )
    excl_spec = SpaceSpec(
        space_id=SpaceId("project", "excl_sp"),
        entries=(SemanticUri.parse("project://dir_b"),),
        include=("skip_*.py",),
        watch=False,
    )
    composed_spec = SpaceSpec(
        space_id=SpaceId("project", "composed_sp"),
        compose=("project/single_sp", "project/multi_sp", "!project/excl_sp"),
        watch=True,
    )

    with ModuleDatabase(kern, "storage.local://core/space/c4_inc.db") as c4_db:
        c4_reg = SpaceRegistry(
            kern,
            c4_db,
            static_specs=(unscanned_spec, single_spec, multi_spec, excl_spec, composed_spec),
        )
        c4_scanner = SpaceScanner(c4_reg, c4_db)
        _ = c4_scanner.scan("project/single_sp")
        _ = c4_scanner.scan("project/multi_sp")
        _ = c4_scanner.scan("project/composed_sp")
        _ = c4_scanner.scan("single_sp")
        # Leave project/unscanned_sp unscanned!
        with c4_scanner.consume_diff("project/composed_sp", "c4_cons") as init_b:
            check(len(init_b.added) == 3 and init_b.to_gen == SnapshotGen(1))

        new_a2 = dir_a / "a2.py"
        new_b2 = dir_b / "b2.py"
        new_skip = dir_b / "skip_me.py"
        new_c2 = dir_c / "c2.py"
        new_a2.write_text("a = 2\n", encoding="utf-8")
        new_b2.write_text("b = 2\n", encoding="utf-8")
        new_skip.write_text("skip = 1\n", encoding="utf-8")
        new_c2.write_text("c = 2\n", encoding="utf-8")

        scandir_calls = [0]
        orig_scandir = os.scandir

        def _counting_scandir(p: object):
            scandir_calls[0] += 1
            return orig_scandir(str(p))

        with mock.patch("core.filesystem.space.registry.os.scandir", side_effect=_counting_scandir):
            b_add = c4_scanner.patch_paths(
                frozenset({HostPath(new_a2), HostPath(new_b2), HostPath(new_skip), HostPath(new_c2)})
            )
        check(
            scandir_calls[0] == 0,
            f"patch_paths fell back to full scandir ({scandir_calls[0]} calls) on new files / multi-entry / composed spaces!",
        )
        by_sid = {b.space_id: b for b in b_add}
        check(
            SpaceId("project", "unscanned_sp") not in by_sid
            and c4_scanner.status("project/unscanned_sp").generation == SnapshotGen(0),
            f"Unscanned space must be skipped by patch_paths: {by_sid}",
        )
        check(
            by_sid[SpaceId("project", "multi_sp")].added
            == (SpacePath("dir_a/a2.py"), SpacePath("dir_b/b2.py"), SpacePath("dir_b/skip_me.py")),
            f"Multi-entry incremental patch added mismatch: {by_sid.get(SpaceId('project', 'multi_sp'))}",
        )
        check(
            by_sid[SpaceId("project", "composed_sp")].added
            == (SpacePath("dir_a/a2.py"), SpacePath("dir_b/b2.py"), SpacePath("dir_c/c2.py")),
            f"Composed incremental patch added mismatch (neg_compose exclusion failed?): {by_sid.get(SpaceId('project', 'composed_sp'))}",
        )
        check(
            by_sid[SpaceId("", "single_sp")].added == (SpacePath("dir_c/c2.py"),),
            f"Synthesized union space incremental patch failed: {by_sid.get(SpaceId('', 'single_sp'))}",
        )

        # Modify + delete incrementally with zero scandir calls
        new_a2.write_text("a = 222\n", encoding="utf-8")
        (dir_b / "b1.py").unlink()
        with mock.patch("core.filesystem.space.registry.os.scandir", side_effect=_counting_scandir):
            b_mod_del = c4_scanner.patch_paths(frozenset({HostPath(new_a2), HostPath(dir_b / "b1.py")}))
        check(scandir_calls[0] == 0, f"Modify/delete patch_paths unexpectedly triggered scandir: {scandir_calls[0]}")
        comp_md = next(b for b in b_mod_del if b.space_id == SpaceId("project", "composed_sp"))
        check(
            comp_md.modified == (SpacePath("dir_a/a2.py"),)
            and comp_md.deleted == (SpacePath("dir_b/b1.py"),)
            and comp_md.to_gen == SnapshotGen(3),
            f"Composed modify/delete patch mismatch: {comp_md}",
        )
        cons_diff = c4_scanner.diff("project/composed_sp", "c4_cons")
        check(
            cons_diff.from_gen == SnapshotGen(1)
            and cons_diff.to_gen == SnapshotGen(3)
            and cons_diff.added == (SpacePath("dir_a/a2.py"), SpacePath("dir_b/b2.py"), SpacePath("dir_c/c2.py"))
            and cons_diff.deleted == (SpacePath("dir_b/b1.py"),),
            f"Consumer diff after incremental patches mismatch: {cons_diff}",
        )

        # .gitignore change triggers fallback scan as expected
        gi_file = proj_hp.path / ".gitignore"
        gi_file.write_text("*.tmp\n", encoding="utf-8")
        with mock.patch("core.filesystem.space.registry.os.scandir", side_effect=_counting_scandir):
            _ = c4_scanner.patch_paths(frozenset({HostPath(gi_file)}))
        check(scandir_calls[0] > 0, "Expected .gitignore mutation to trigger fallback scan")


def _verify_storage_and_space_performance_invariants(base_root: Path) -> None:
    import core.filesystem.storage.database as db_mod
    import core.filesystem.space.scanner as scanner_mod

    ws = base_root / "perf_storage_space"
    fx = _provision_vfs_hub(ws)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    kern = fx.hub.for_kernel()

    # 1. ModuleDatabase: cache_size=-32768, schema_version vtab cache, DDL-only audit, cached_statements authorizer isolation
    with ModuleDatabase(
        kern,
        "storage.local://core/perf_db.db",
        migrations=(
            SchemaMigration(
                version=1,
                description="Init items and FTS5 table",
                sql_statements=(
                    "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
                    "CREATE VIRTUAL TABLE docs_fts USING fts5(body)",
                ),
            ),
        ),
    ) as perf_db:
        with perf_db._write_auth_gate.internal_scope():
            cs_row = perf_db._write_conn.execute("PRAGMA cache_size").fetchone()
        check(cs_row == (-32768,), f"Expected PRAGMA cache_size = -32768, got {cs_row!r}")
        with perf_db.read_snapshot() as r0:
            check(r0.committed_gen() == SnapshotGen(0))

        audit_calls = [0]
        orig_audit = db_mod._stg_assert_no_unauthorized_internal_objects

        def _spy_audit(conn, uri_text):
            audit_calls[0] += 1
            return orig_audit(conn, uri_text)

        with mock.patch.object(db_mod, "_stg_assert_no_unauthorized_internal_objects", side_effect=_spy_audit):
            with perf_db.write_transaction() as tx:
                tx.execute("INSERT INTO items (id, name) VALUES (?, ?)", (1, "alpha"))
                tx.execute("INSERT INTO docs_fts (body) VALUES (?)", ("hello perf world",))
            check(audit_calls[0] == 0, f"Pure DML write_transaction unexpectedly ran internal-object audit: {audit_calls[0]}")

            with perf_db.write_transaction() as tx:
                tx.execute("CREATE TABLE extra_tbl (k TEXT)")
            check(audit_calls[0] == 1, f"DDL write_transaction must run internal-object audit: {audit_calls[0]}")

            with perf_db.write_transaction() as tx:
                tx.execute("CREATE TEMP TABLE tmp_ok (k TEXT)")
            check(audit_calls[0] == 2, f"TEMP DDL write_transaction must run internal-object audit: {audit_calls[0]}")

        # Authorizer isolation must remain airtight with cached_statements=128
        with perf_db.write_transaction() as tx:
            expect_yscb_code(lambda: tx.execute("COMMIT"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: tx.execute("/*_yscb_int*/ COMMIT"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: tx.execute("DELETE FROM _yscb_watermarks WHERE watermark_key = ?", ("k",)), ErrorCode.ACCESS_DENIED)
        with perf_db.read_snapshot() as snap:
            expect_yscb_code(lambda: snap.query_all("ROLLBACK"), ErrorCode.ACCESS_DENIED)
            expect_yscb_code(lambda: snap.query_all("/*_yscb_int*/ SELECT 1"), ErrorCode.ACCESS_DENIED)

        # Virtual table discovery in read_snapshot() is cached per PRAGMA schema_version
        master_scans = [0]
        orig_qall = db_mod._stg_query_all_sql

        def _spy_qall(conn, sql, params, uri_text):
            if "CREATE VIRTUAL TABLE%" in sql:
                master_scans[0] += 1
            return orig_qall(conn, sql, params, uri_text)

        with mock.patch.object(db_mod, "_stg_query_all_sql", side_effect=_spy_qall):
            for _ in range(3):
                with perf_db.read_snapshot() as snap:
                    hit = snap.query_all("SELECT body FROM docs_fts WHERE docs_fts MATCH ?", ("perf",))
                    check(hit == [("hello perf world",)], f"FTS5 query failed under vtab cache: {hit}")
            check(master_scans[0] == 0, f"Pooled reader re-scanned sqlite_master despite unchanged schema_version: {master_scans[0]}")
            with perf_db.write_transaction() as tx:
                tx.execute("CREATE VIRTUAL TABLE docs_fts2 USING fts5(title)")
                tx.execute("INSERT INTO docs_fts2 (title) VALUES (?)", ("second",))
            with perf_db.read_snapshot() as snap:
                hit2 = snap.query_all("SELECT title FROM docs_fts2 WHERE docs_fts2 MATCH ?", ("second",))
                check(hit2 == [("second",)], f"New FTS5 table failed after schema_version bump: {hit2}")
            check(master_scans[0] == 1, f"Expected exactly 1 sqlite_master refresh after schema_version bump: {master_scans[0]}")

    # 2. SpaceScanner 0-change Merkle reuse, _patch_paths_locked non-matching fast exit, and SpaceRegistry.iter_raw_files
    src_a = proj_hp.path / "src_a"
    other_b = proj_hp.path / "other_b"
    src_a.mkdir(parents=True, exist_ok=True)
    other_b.mkdir(parents=True, exist_ok=True)
    (src_a / "m1.py").write_text("x = 1\n", encoding="utf-8")
    (other_b / "notes.md").write_text("# hi\n", encoding="utf-8")

    with ModuleDatabase(kern, "storage.local://core/space/perf_space.db") as sp_db:
        sp_reg = SpaceRegistry(
            kern,
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "only_a"),
                    entries=(SemanticUri.parse("project://src_a"),),
                    include=("*.py",),
                    watch=True,
                ),
            ),
        )
        # iter_raw_files must NOT invoke spc_compute_file_hash
        with mock.patch("core.filesystem.space.registry.spc_compute_file_hash", side_effect=AssertionError("unexpected hash")):
            raw_entries = list(sp_reg.iter_raw_files("project/only_a"))
        check(
            len(raw_entries) == 1 and str(raw_entries[0].rel_path) == "src_a/m1.py" and raw_entries[0].content_hash == "",
            f"iter_raw_files returned unexpected entries: {raw_entries}",
        )

        sc = SpaceScanner(sp_reg, sp_db)
        b1 = sc.scan("project/only_a")
        check(b1.has_changes and b1.merkle_root != "", f"Initial scan failed: {b1}")

        # Wait past racy-clean window so 0-change rescan reuses previous merkle_root without recomputing
        time.sleep(0.03)
        with mock.patch.object(scanner_mod, "spc_compute_merkle_root", side_effect=AssertionError("unexpected merkle recompute")):
            b2 = sc.scan("project/only_a")
        check(
            (not b2.has_changes) and b2.merkle_root == b1.merkle_root and b2.to_gen == b1.to_gen,
            f"0-change scan did not reuse merkle_root: b1={b1}, b2={b2}",
        )

        # _patch_paths_locked skips loading space_files from SQLite for non-matching paths
        with mock.patch.object(scanner_mod, "_read_stored_files", side_effect=AssertionError("unexpected full space_files load")):
            non_match = sc.patch_paths(frozenset({HostPath(other_b / "notes.md")}))
        check(non_match == (), f"Expected empty patch_paths result for non-matching path: {non_match}")

    # 3. SpaceRegistry neg_compose directory-level pruning (with re-inclusion preservation) & zero spc_compute_rel_str in hot walk
    import core.filesystem.space.registry as reg_mod

    ign_heavy = proj_hp.path / "ignored_heavy" / "nested"
    partial_ign = proj_hp.path / "partial_ign"
    ign_heavy.mkdir(parents=True, exist_ok=True)
    partial_ign.mkdir(parents=True, exist_ok=True)
    (ign_heavy / "skip.py").write_text("skip = 1\n", encoding="utf-8")
    (partial_ign / "keep.py").write_text("keep = 1\n", encoding="utf-8")
    (partial_ign / "drop.py").write_text("drop = 1\n", encoding="utf-8")

    with ModuleDatabase(kern, "storage.local://core/space/perf_neg_prune.db") as prune_db:
        prune_reg = SpaceRegistry(
            kern,
            prune_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "gitignore"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("ignored_heavy/", "partial_ign/"),
                    exclude=("partial_ign/keep.py",),
                    watch=False,
                ),
                SpaceSpec(
                    space_id=SpaceId("project", "pruned_code"),
                    entries=(SemanticUri.parse("project://"),),
                    include=("*.py",),
                    compose=("!/gitignore",),
                    watch=False,
                ),
            ),
        )
        scanned_dirs: list[str] = []
        orig_scandir = os.scandir

        def _spy_scandir(path):
            scanned_dirs.append(str(path))
            return orig_scandir(path)

        with (
            mock.patch.object(reg_mod.os, "scandir", side_effect=_spy_scandir),
            mock.patch.object(reg_mod, "spc_compute_rel_str", side_effect=AssertionError("unexpected spc_compute_rel_str in hot walk")),
        ):
            pruned_rels = tuple(str(e.rel_path) for e in prune_reg.iter_raw_files("project/pruned_code"))
        check(
            pruned_rels == ("partial_ign/keep.py", "src_a/m1.py"),
            f"neg_compose pruning/re-inclusion mismatch: {pruned_rels}",
        )
        check(
            not any("ignored_heavy" in d for d in scanned_dirs),
            f"Expected neg_compose to prune ignored_heavy without scandir: {scanned_dirs}",
        )
        check(
            any("partial_ign" in d for d in scanned_dirs),
            f"Expected partial_ign with exclude re-inclusion to still be walked: {scanned_dirs}",
        )


def _verify_residual_wal_checkpoint_and_worker_signal_diagnostics(base_root: Path) -> None:
    import signal
    from core.execution.rpc import RemoteCallOutcome
    from core.execution.runtime.worker_pool import _annotate_transport_lost_outcome
    from core.foundation.errors import ErrorCode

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

    # Verify _annotate_transport_lost_outcome enriches error_message with exit code / signal name
    class _FakeProc:
        def __init__(self, rc):
            self._rc = rc
        def poll(self):
            return self._rc

    class _FakeHandle:
        def __init__(self, rc):
            self.proc_tree = _FakeProc(rc)

    lost = RemoteCallOutcome(was_accepted=True, transport_lost=True, error_code=ErrorCode.TRANSPORT_LOST, error_message="Peer socket closed before CALL_RESULT.")
    sig_num = -int(signal.SIGBUS) if hasattr(signal, "SIGBUS") else -9
    annotated = _annotate_transport_lost_outcome(_FakeHandle(sig_num), lost)  # type: ignore[arg-type]
    check("worker exited with code" in (annotated.error_message or ""), f"Missing exit code annotation: {annotated}")
    if hasattr(signal, "SIGBUS"):
        check("SIGBUS" in (annotated.error_message or ""), f"Missing SIGBUS label: {annotated}")
    ok_out = RemoteCallOutcome(was_accepted=True, transport_lost=False, error_message="ok")
    check(_annotate_transport_lost_outcome(_FakeHandle(sig_num), ok_out) is ok_out, "Non-transport_lost outcome must pass through unchanged")


def _verify_module_source_space_includes_source_core(base_root: Path) -> None:
    fx = _provision_vfs_hub(base_root / "mod_src_core_case")
    core_sample = fx.yscb_root.path / "source" / "core" / "sample_core.py"
    other_sample = fx.yscb_root.path / "source" / "dev" / "sample_dev.py"
    core_sample.parent.mkdir(parents=True, exist_ok=True)
    other_sample.parent.mkdir(parents=True, exist_ok=True)
    core_sample.write_text("x = 1\n", encoding="utf-8")
    other_sample.write_text("y = 2\n", encoding="utf-8")
    core_hp = HostPath(core_sample)
    other_hp = HostPath(other_sample)

    with ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/mod_src_core.db") as sp_db:
        expect_yscb_code(
            lambda: SpaceRegistry(
                fx.hub.for_kernel(),
                sp_db,
                static_specs=(
                    SpaceSpec(
                        space_id=SpaceId("alpha", "readonly"),
                        entries=(SemanticUri.parse("module.source://"),),
                        include=("*",),
                    ),
                ),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        reg = SpaceRegistry(
            fx.hub.for_kernel(),
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("project", "module_source"),
                    entries=(SemanticUri.parse("module.source://"),),
                    include=("*",),
                ),
                SpaceSpec(
                    space_id=SpaceId("project", "gitignore"),
                    entries=(SemanticUri.parse("module.source://"),),
                    include=("*",),
                ),
            ),
        )
        scanner = SpaceScanner(reg, sp_db)
        scanner.scan(SpaceId("project", "module_source"))
        ms_files = {str(e.abs_path) for e in reg.iter_files(SpaceId("project", "module_source"))}
        check(str(core_hp) in ms_files and str(other_hp) in ms_files, f"project/module_source must include source/core: {ms_files}")
        check(reg.match_path(SpaceId("project", "module_source"), core_hp).matched, "match_path() must accept source/core in project/module_source")
        check(not reg.match_path(SpaceId("project", "gitignore"), core_hp).matched, "gitignore space must still block source/core")


def _verify_write_stream_atomic_and_owner_only(base_root: Path) -> None:
    fx = _provision_vfs_hub(base_root / "write_stream_case")
    mod_a = fx.hub.for_module(ModuleId("mod_a"))
    mod_b = fx.hub.for_module(ModuleId("mod_b"))

    # 1. Multi-chunk physical stream write + return byte count + VfsEchoGuard registration
    n_bytes = mod_a.write_stream("storage.local://@/staging/blob.bin", (b"hello ", b"", b"world!"))
    check(n_bytes == 12, f"Expected 12 bytes written, got {n_bytes}")
    check(mod_a.read_bytes("storage.local://@/staging/blob.bin") == b"hello world!")
    hp = mod_a.try_get_physical_path("storage.local://@/staging/blob.bin")
    check(hp is not None and hp.path.exists())
    st = os.lstat(str(hp))
    check(fx.hub.echo_guard.is_suppressed(hp, st.st_mtime_ns, st.st_size, st.st_ino), "write_stream must record VfsEchoGuard")

    # 2. Aborted generator leaves zero .tmp_ files and preserves existing file content
    def _failing_chunks():
        yield b"partial"
        raise RuntimeError("simulated network drop")

    raised_drop = False
    try:
        mod_a.write_stream("storage.local://@/staging/blob.bin", _failing_chunks())
    except RuntimeError as exc:
        raised_drop = "simulated network drop" in str(exc)
    check(raised_drop, "Expected RuntimeError from failing stream")
    check(mod_a.read_bytes("storage.local://@/staging/blob.bin") == b"hello world!", "Existing file must survive aborted stream")
    leftovers = [p.name for p in hp.path.parent.iterdir() if ".tmp_" in p.name]
    check(leftovers == [], f"Expected zero .tmp_ leftovers, got {leftovers}")

    # 3. Invalid non-bytes chunk raises ValueError
    raised_val = False
    try:
        mod_a.write_stream("storage.local://@/staging/bad.bin", ("not-bytes",))  # type: ignore[arg-type]
    except ValueError:
        raised_val = True
    check(raised_val, "Non-bytes chunk must raise ValueError")

    # 4. owner_only=True and config.local:// isolation + POSIX 0o600 verification
    n_sec = mod_a.write_stream("config.local://@/creds.json", (b'{"ok":', b"true}"), owner_only=True)
    check(n_sec == 11 and mod_a.read_bytes("config.local://@/creds.json") == b'{"ok":true}')
    mod_a.write_bytes("storage.local://@/priv.key", b"secret-key", owner_only=True)
    if not IS_WINDOWS:
        priv_hp = mod_a.try_get_physical_path("storage.local://@/priv.key")
        creds_hp = mod_a.try_get_physical_path("config.local://@/creds.json")
        check(priv_hp is not None and (os.lstat(str(priv_hp)).st_mode & 0o777) == 0o600)
        check(creds_hp is not None and (os.lstat(str(creds_hp)).st_mode & 0o777) == 0o600)
    expect_yscb_code(lambda: mod_b.read_bytes("config.local://mod_a/creds.json"), ErrorCode.ACCESS_DENIED)

    # 5. MemoryVfsProvider write_stream_atomic parity + read-only rejection
    mem_rw = MemoryVfsProvider("mem.rw", base_capabilities=VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE)
    mem_ro = MemoryVfsProvider("mem.ro", base_capabilities=VfsCapabilities.READABLE)
    m_uri = SemanticUri.parse("mem.rw://dir/item.bin")
    check(mem_rw.write_stream_atomic(m_uri, (b"ab", b"cd")) == 4)
    check(mem_rw.read_bytes(m_uri) == b"abcd")
    expect_yscb_code(lambda: mem_ro.write_stream_atomic(SemanticUri.parse("mem.ro://x.bin"), (b"x",)), ErrorCode.READONLY_VIOLATION)
