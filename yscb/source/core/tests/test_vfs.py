"""Unit tests for core.filesystem.vfs (scheme matrix, mount guards, containment, readonly, echo, streams)."""

from __future__ import annotations

import errno
import math
import os
from pathlib import Path
import sys
import threading
import time
from unittest import mock

from dev.testing import LogicalTestFixture

from core.filesystem.fs import atomic_write_bytes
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
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    SemanticUri,
    YscbError,
)
from _unit_helpers import (
    assert_raises_val_error,
    check,
    expect_yscb_code,
    provision_vfs_hub as _provision_vfs_hub,
)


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


def _verify_vfs_executable_flag(base_root: Path) -> None:
    # 3. atomic_write_bytes & ScopedVfs/KernelVfs executable flag
    ws = base_root / "vfs_exec_flag"
    host_p = ws / "repo"
    yscb_p = host_p / ".yscb"
    host_p.mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    ro_target_p = host_p / "locked_run.sh"
    ro_policy = ReadonlyPolicy(
        matcher=lambda hp: hp.path.name == "locked_run.sh",
        owner_matcher=lambda hp, owner: owner == "mod_exec" and hp.path.name == "locked_run.sh",
    )
    rules = build_standard_mount_rules(HostPath(host_p), HostPath(yscb_p), project_root=HostPath(host_p))
    hub = VfsHub(UriMountTable(rules), readonly_policy=ro_policy)
    mod_vfs = hub.for_module(ModuleId("mod_exec"))
    kern_vfs = hub.for_kernel()

    raw_script = HostPath(host_p / "raw_exec.sh")
    atomic_write_bytes(raw_script, b"#!/bin/sh\necho hi\n", executable=True)
    mod_vfs.write_text("project://scoped_run.sh", "#!/bin/sh\necho scoped\n", executable=True)
    mod_vfs.write_text_through_readonly("project://locked_run.sh", "#!/bin/sh\necho locked\n", executable=True)
    kern_vfs.write_bytes_through_readonly("project://locked_run.sh", b"#!/bin/sh\necho kern\n", executable=True)

    if not IS_WINDOWS:
        check((os.lstat(str(raw_script)).st_mode & 0o777) == 0o755, "atomic_write_bytes(executable=True) must yield 0o755")
        scoped_p = host_p / "scoped_run.sh"
        check((os.lstat(scoped_p).st_mode & 0o777) == 0o755, "ScopedVfs.write_text(executable=True) must yield 0o755")
        # executable=None preserves existing +x
        mod_vfs.write_bytes("project://scoped_run.sh", b"#!/bin/sh\necho kept\n")
        check((os.lstat(scoped_p).st_mode & 0o777) == 0o755, "executable=None must preserve existing +x")
        # executable=False clears +x
        mod_vfs.write_bytes("project://scoped_run.sh", b"#!/bin/sh\necho noexec\n", executable=False)
        check((os.lstat(scoped_p).st_mode & 0o111) == 0, "executable=False must clear execute bits")
        # write_text_through_readonly with executable=True under readonly lock yields 0o555
        check(
            (os.lstat(ro_target_p).st_mode & 0o777) == 0o555,
            f"write_bytes/text_through_readonly(executable=True) under readonly lock must yield 0o555, got {oct(os.lstat(ro_target_p).st_mode & 0o777)}",
        )
    assert_raises_val_error(lambda: mod_vfs.write_bytes("project://bad.sh", b"x", executable=1))  # type: ignore[arg-type]


def _verify_covering_mounts_and_open_read(suite_root: Path) -> tuple[VfsHub, Path, Path]:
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
    return (hub, sec_host, sec_yscb)


def _verify_covering_mounts_local_isolation_and_read_json(suite_root: Path) -> None:
    hub, _sec_host, sec_yscb = _verify_covering_mounts_and_open_read(suite_root)
    kern = hub.for_kernel()
    mod_a = hub.for_module(ModuleId("mod-a"))
    mod_b = hub.for_module(ModuleId("mod-b"))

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

    surrogate_uri = "storage.local://@/bad_surrogate.json"
    mod_a.write_bytes(surrogate_uri, b'{"bad": "\\ud800"}')
    assert_raises_val_error(lambda: mod_a.read_json(surrogate_uri))
    ok_deep_uri = "storage.local://@/ok_deep_array.json"
    mod_a.write_bytes(ok_deep_uri, ("[" * 128 + "1" + "]" * 128).encode("utf-8"))
    check(isinstance(mod_a.read_json(ok_deep_uri), list))
    deep_uri = "storage.local://@/deep_array.json"
    mod_a.write_bytes(deep_uri, ("[" * 129 + "1" + "]" * 129).encode("utf-8"))
    assert_raises_val_error(lambda: mod_a.read_json(deep_uri))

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


def _verify_vfs_move_git_and_cross_provider(base_root: Path) -> None:
    fx_root = base_root / "vfs_move_xprov"
    proj = fx_root / "proj"
    yscb = proj / ".yscb"
    for d_rel in ("config/core", "config.local/victim", "storage/victim", "storage.local/victim", ".cache/victim", ".modules", ".mirror", ".snapshots", ".build", ".venv"):
        (yscb / d_rel).mkdir(parents=True, exist_ok=True)
    (yscb / "storage" / "victim" / "priv.txt").write_text("secret", encoding="utf-8")
    (yscb / "config.local" / "victim" / "config.local.json").write_text('{"k": "v"}', encoding="utf-8")
    (proj / "src" / "with_link").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "target.txt").write_text("ok", encoding="utf-8")
    (proj / "sub_repo" / ".git").mkdir(parents=True, exist_ok=True)
    (proj / "sub_repo" / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    for locked_scheme in ("config.local", "storage.local", "cache"):
        assert_raises_val_error(lambda s=locked_scheme: AccessPolicy(extra_writable_schemes={ModuleId("rogue"): frozenset({s})}))
    xp_mem = MemoryVfsProvider("memxp")
    rules = (
        *build_standard_mount_rules(HostPath(proj), HostPath(yscb), project_root=HostPath(proj)),
        MountRule(scheme="donor_alias", target_uri=SemanticUri.parse("config.local://victim"), provider_module=ModuleId("donor")),
        MountRule(scheme="memxp", target_path=None),
    )
    hub = VfsHub(UriMountTable(rules, providers={"memxp": xp_mem}), access_policy=AccessPolicy(extra_writable_schemes={ModuleId("rogue"): frozenset({"project"})}))
    kvfs = hub.for_kernel()
    svfs = hub.for_module(ModuleId("rogue"))
    expect_yscb_code(lambda: svfs.write_text("storage://victim/hijack.txt", "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svfs.read_text("donor_alias://config.local.json"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svfs.delete("project://sub_repo", recursive=True), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svfs.move("project://sub_repo", "cache://@/stolen_repo"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svfs.move("project://sub_repo", "memxp://stolen_git"), ErrorCode.ACCESS_DENIED)
    if os.name != "nt":
        (proj / "src" / "with_link" / "inner_sym").symlink_to(proj / "src" / "target.txt")
        expect_yscb_code(lambda: svfs.move("project://src/with_link", "project://src/moved_dir"), ErrorCode.SECURITY_GATED)

    kvfs.mkdir("memxp://src_dir")
    kvfs.write_text("memxp://src_dir/a.txt", "payload")
    kvfs.write_text("project://xp_file_target.txt", "existing_file")
    kvfs.mkdir("project://xp_nonempty_dir")
    kvfs.write_text("project://xp_nonempty_dir/keep.txt", "keep")
    kvfs.write_text("memxp://src_file.txt", "single")
    for src_u, dst_u, exp_err in (
        ("memxp://src_dir", "project://xp_file_target.txt", errno.ENOTDIR),
        ("memxp://src_dir", "project://xp_nonempty_dir", errno.ENOTEMPTY),
        ("memxp://src_file.txt", "project://xp_nonempty_dir", errno.EISDIR),
    ):
        got_err = 0
        try:
            kvfs.move(src_u, dst_u)
        except OSError as exc_os:
            got_err = exc_os.errno or 0
        check(got_err == exp_err, f"Expected errno {exp_err} for {src_u}->{dst_u}, got {got_err}")

    xp_hidden_src = proj / "xp_dot_src"
    (xp_hidden_src / ".staging_keep").mkdir(parents=True, exist_ok=True)
    (xp_hidden_src / ".staging_keep" / "asset.bin").write_bytes(b"KEEP_ME")
    kvfs.move("project://xp_dot_src", "memxp://moved_dot_tree")
    check(kvfs.read_bytes("memxp://moved_dot_tree/.staging_keep/asset.bin") == b"KEEP_ME" and not xp_hidden_src.exists())

    ro_sub_dir = proj / "xp_ro_dest"
    ro_sub_dir.mkdir(parents=True, exist_ok=True)
    ro_locked_leaf = ro_sub_dir / "locked.txt"
    ro_locked_leaf.write_text("IMMUTABLE", encoding="utf-8")
    hub.readonly_policy.update_matcher(lambda hp, t=HostPath(ro_locked_leaf): hp == t)
    kvfs.write_text("memxp://ro_attack/fresh.txt", "PARTIAL_WRITE")
    kvfs.write_text("memxp://ro_attack/locked.txt", "OVERWRITE_LOCKED")
    expect_yscb_code(lambda: svfs.move("memxp://ro_attack", "project://xp_ro_dest"), ErrorCode.READONLY_VIOLATION)
    check(not (ro_sub_dir / "fresh.txt").exists() and ro_locked_leaf.read_text(encoding="utf-8") == "IMMUTABLE")

    ro_move_src = proj / "ro_origin"
    ro_move_src.mkdir(parents=True, exist_ok=True)
    ro_move_leaf = ro_move_src / "doc.txt"
    ro_move_leaf.write_text("locked_body", encoding="utf-8")
    hub.readonly_policy.update_matcher(lambda hp, base=HostPath(ro_move_src): hp.comparison_key.startswith(base.comparison_key))
    _ = hub.readonly_policy.sync_files((HostPath(ro_move_leaf),))
    check(hub.readonly_policy.is_os_readonly(HostPath(ro_move_leaf)) is True)
    kvfs.move("project://ro_origin", "project://rw_moved")
    check(hub.readonly_policy.is_os_readonly(HostPath(proj / "rw_moved" / "doc.txt")) is False)
    hub.readonly_policy.update_matcher(lambda _hp: False)

    svfs.mkdir("cache://@/mv_dir_src/nested")
    svfs.write_bytes("cache://@/mv_dir_src/nested/item.txt", b"payload")
    svfs.mkdir("cache://@/mv_dir_empty_dst")
    svfs.move("cache://@/mv_dir_src", "cache://@/mv_dir_empty_dst")
    check(svfs.read_bytes("cache://@/mv_dir_empty_dst/nested/item.txt") == b"payload")
    svfs.write_bytes("cache://@/mv_file_one.txt", b"1")
    with mock.patch("core.filesystem.vfs.provider.os.lstat", wraps=os.lstat):
        for fn, exc_cls in (
            (lambda: svfs.move("cache://@/mv_file_one.txt", "cache://@/mv_dir_empty_dst"), IsADirectoryError),
            (lambda: svfs.move("cache://@/mv_dir_empty_dst", "cache://@/mv_file_one.txt"), NotADirectoryError),
        ):
            caught_e = False
            try:
                fn()
            except exc_cls:
                caught_e = True
            check(caught_e, f"Expected {exc_cls.__name__}")


def _verify_vfs_import_concurrent_and_non_utf8(base_root: Path) -> None:
    fx_root = base_root / "vfs_import_and_non_utf8"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return
    svfs = fx.hub.for_module(ModuleId("writer"))
    kvfs = fx.hub.for_kernel()

    # 1. import_tree_dereferencing_symlinks & '@' / escape guards
    hf_cache = fx_root / "hf_cache_snap"
    (hf_cache / "blobs").mkdir(parents=True, exist_ok=True)
    (hf_cache / "snapshots" / "main" / "onnx").mkdir(parents=True, exist_ok=True)
    (hf_cache / "blobs" / "weights_blob").write_bytes(b"ONNX_GRAPH_BYTES")
    if not IS_WINDOWS:
        (hf_cache / "snapshots" / "main" / "onnx" / "model.onnx").symlink_to("../../../blobs/weights_blob")
    else:
        (hf_cache / "snapshots" / "main" / "onnx" / "model.onnx").write_bytes(b"ONNX_GRAPH_BYTES")
    check(svfs.import_tree_dereferencing_symlinks(HostPath(hf_cache), "storage.local://@/models/bge") >= 2)
    check(svfs.read_bytes("storage.local://@/models/bge/snapshots/main/onnx/model.onnx") == b"ONNX_GRAPH_BYTES")

    imp_at = fx_root / "imp_at_src"
    imp_at.mkdir(parents=True, exist_ok=True)
    (imp_at / "@").write_text("bad", encoding="utf-8")
    expect_yscb_code(lambda: kvfs.import_tree_dereferencing_symlinks(HostPath(imp_at), "project://imp_at"), ErrorCode.SECURITY_GATED)

    # 2. Concurrent atomic write + read on cache://
    target_uri = "cache://@/hot_swap.bin"
    svfs.write_bytes(target_uri, b"initial-payload")
    stop_ev = threading.Event()
    errors: list[Exception] = []

    def _writer() -> None:
        for idx in range(30):
            if stop_ev.is_set():
                break
            svfs.write_bytes(target_uri, f"payload-{idx}".encode("ascii"))

    wt = threading.Thread(target=_writer, daemon=True)
    wt.start()
    try:
        for _ in range(45):
            data = svfs.read_bytes(target_uri)
            check(data.startswith((b"initial-", b"payload-")))
    except Exception as exc:
        errors.append(exc)
    finally:
        stop_ev.set()
        wt.join(timeout=5.0)
    check(not errors, f"Concurrent atomic write+read failed: {errors}")

    # 3. config.local:// 0o700/0o600 permissions + non-UTF-8 readonly delete/move on POSIX
    svfs.write_bytes("config.local://@/secrets/api.json", b'{"k":"v"}')
    svfs.write_bytes("cache://@/staged.json", b'{"moved":true}')
    svfs.move("cache://@/staged.json", "config.local://@/secrets/moved.json")
    if not IS_WINDOWS:
        sec_dir = fx.yscb_root.path / "config.local" / "writer" / "secrets"
        check((os.lstat(sec_dir).st_mode & 0o777) == 0o700 and (os.lstat(sec_dir / "moved.json").st_mode & 0o777) == 0o600)
        case_dir = proj_hp.path / "non_utf8_ro_case"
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
            check(created_bad, "Linux must support non-UTF-8 test dir")
        if created_bad:
            try:
                expect_yscb_code(lambda: svfs.delete("project://non_utf8_ro_case", recursive=True), ErrorCode.READONLY_VIOLATION)
                expect_yscb_code(lambda: svfs.move("project://non_utf8_ro_case", "project://non_utf8_ro_moved"), ErrorCode.READONLY_VIOLATION)
            finally:
                os.chmod(bad_file_raw, 0o600)


class TestVfs(LogicalTestFixture):
    """Unit tests for core.filesystem.vfs."""

    def test_vfs_scheme_matrix_and_mount_guards(self) -> None:
        _verify_vfs_scheme_matrix_and_mount_guards(self.temp_dir)

    def test_vfs_containment_readonly_echo_and_memory(self) -> None:
        _verify_vfs_containment_readonly_echo_and_memory(self.temp_dir)

    def test_scoped_vfs_glob_and_resolve_caller_uri(self) -> None:
        _verify_scoped_vfs_glob_and_resolve_caller_uri(self.temp_dir)

    def test_readonly_policy_preserves_posix_exec_bits(self) -> None:
        _verify_readonly_policy_preserves_posix_exec_bits(self.temp_dir)

    def test_write_stream_atomic_and_owner_only_isolation(self) -> None:
        _verify_write_stream_atomic_and_owner_only(self.temp_dir)

    def test_vfs_executable_flag(self) -> None:
        _verify_vfs_executable_flag(self.temp_dir)

    def test_covering_mounts_local_isolation_and_read_json(self) -> None:
        _verify_covering_mounts_local_isolation_and_read_json(self.temp_dir)

    def test_vfs_move_git_and_cross_provider(self) -> None:
        _verify_vfs_move_git_and_cross_provider(self.temp_dir)

    def test_vfs_import_concurrent_and_non_utf8(self) -> None:
        _verify_vfs_import_concurrent_and_non_utf8(self.temp_dir)

    def test_vfs_echo_guard_dto_and_posix_fast_path_boundaries(self) -> None:
        from core.filesystem.vfs import provider as prov_mod

        # 1. VfsEchoGuard invalid TTL, TTL expiry cleanup, and max_entries LRU eviction
        for bad_ttl in (0.0, -1.0, math.nan, math.inf, -math.inf):
            assert_raises_val_error(lambda t=bad_ttl: VfsEchoGuard(ttl_sec=t))
        assert_raises_val_error(lambda: VfsEchoGuard(max_entries=0))
        eg_exp = VfsEchoGuard(ttl_sec=0.04, max_entries=8)
        p1 = HostPath(self.temp_dir / "eg_1.txt")
        eg_exp.record_write(p1, 100, 10, 1)
        check(eg_exp.is_suppressed(p1, 100, 10, 1) is True)
        time.sleep(0.06)
        check(eg_exp.is_suppressed(p1, 100, 10, 1) is False, "Expired VfsEchoGuard entry must be cleared")

        eg_lru = VfsEchoGuard(ttl_sec=60.0, max_entries=2)
        pa = HostPath(self.temp_dir / "lru_a.txt")
        pb = HostPath(self.temp_dir / "lru_b.txt")
        pc = HostPath(self.temp_dir / "lru_c.txt")
        eg_lru.record_write(pa, 1, 1, 1)
        eg_lru.record_write(pb, 2, 2, 2)
        eg_lru.record_write(pc, 3, 3, 3)
        check(
            not eg_lru.is_suppressed(pa, 1, 1, 1)
            and eg_lru.is_suppressed(pb, 2, 2, 2)
            and eg_lru.is_suppressed(pc, 3, 3, 3),
            "VfsEchoGuard must evict oldest LRU entry when max_entries overflows",
        )

        # 2. Direct ScopedVfs() construction raises RuntimeError; read_json > 4MiB raises PAYLOAD_TOO_LARGE
        fx = _provision_vfs_hub(self.temp_dir / "et_vfs_01")
        with self.assertRaises(RuntimeError):
            _ = ScopedVfs().module_id
        mod_a = fx.hub.for_module(ModuleId("mod-a"))
        oversized_json = b'{"pad":"' + (b"x" * (4 * 1024 * 1024 + 64)) + b'"}'
        mod_a.write_bytes("storage.local://@/oversized.json", oversized_json)
        expect_yscb_code(lambda: mod_a.read_json("storage.local://@/oversized.json"), ErrorCode.PAYLOAD_TOO_LARGE)

        # 3. VfsStat & ReadonlySyncResult reject bool masquerading as int
        assert_raises_val_error(lambda: VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=True, mtime_ns=0, ino=0))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=False, ino=0))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: ReadonlySyncResult(locked_count=True, already_locked_count=0, unlocked_count=0))  # type: ignore[arg-type]
        assert_raises_val_error(lambda: ReadonlySyncResult(locked_count=0, already_locked_count=0, unlocked_count=False))  # type: ignore[arg-type]

        # 4. POSIX fast path calls os.set_blocking(fd, True) and os.set_inheritable(fd, False) before fdopen
        sample_f = self.temp_dir / "posix_fast_probe.bin"
        sample_f.write_bytes(b"fast-bytes")
        phys_prov = PhysicalDirectoryProvider(
            "project",
            HostPath(self.temp_dir),
            base_capabilities=VfsCapabilities.READABLE | VfsCapabilities.PHYSICAL_PATH,
        )
        blocking_calls: list[tuple[int, bool]] = []
        inheritable_calls: list[tuple[int, bool]] = []
        real_fd = os.open(str(sample_f), os.O_RDONLY | (getattr(os, "O_BINARY", 0)))
        fake_st = os.fstat(real_fd)
        with (
            mock.patch.object(prov_mod, "IS_WINDOWS", False),
            mock.patch.object(prov_mod.os, "open", return_value=real_fd),
            mock.patch.object(prov_mod.os, "fstat", return_value=fake_st),
            mock.patch.object(prov_mod.os, "set_blocking", create=True, side_effect=lambda fd, b: blocking_calls.append((fd, b))),
            mock.patch.object(prov_mod.os, "set_inheritable", side_effect=lambda fd, b: inheritable_calls.append((fd, b))),
        ):
            data = prov_mod.vfs_read_bytes_posix_fast_path(
                phys_prov,
                phys_prov,
                SemanticUri.parse("project://posix_fast_probe.bin"),
                str(sample_f),
            )
        check(data == b"fast-bytes" and blocking_calls == [(real_fd, True)] and inheritable_calls == [(real_fd, False)])
