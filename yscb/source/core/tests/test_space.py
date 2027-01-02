"""Unit tests for core.filesystem.space (SpaceRegistry, SpaceScanner, algebra, gitignore, cursors, perf)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Optional
from unittest import mock

from dev.testing import LogicalTestFixture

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
    build_stateless_readonly_matcher,
    build_stateless_readonly_owner_matcher,
)
from core.filesystem.storage import ModuleDatabase, SchemaMigration
from core.filesystem.vfs import (
    AccessPolicy,
    MemoryVfsProvider,
    MountRule,
    PhysicalDirectoryProvider,
    ReadonlyPolicy,
    UriMountTable,
    VfsCapabilities,
    VfsEchoGuard,
    VfsHub,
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
from _unit_helpers import (
    assert_raises_val_error,
    check,
    expect_yscb_code,
    provision_vfs_hub as _provision_vfs_hub,
)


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


def _verify_space_uri_globs(suite_root: Path) -> None:
    cls_root = suite_root / "uri_glob_suite"
    fx = _provision_vfs_hub(cls_root, with_project=True)
    kern = fx.hub.for_kernel()
    proj_hp = fx.project_root
    check(proj_hp is not None)
    if proj_hp is None:
        return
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
            build_stateless_readonly_matcher(kvfs, static_specs=static_specs, dynamic_db_path=sp_db.physical_path),
            owner_matcher=build_stateless_readonly_owner_matcher(kvfs, static_specs=static_specs, dynamic_db_path=sp_db.physical_path),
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


def _verify_space_caret_rules(base_root: Path) -> None:
    fx_root = base_root / "space_caret_rules"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    (proj_hp.path / "[.txt").write_text("bracket", encoding="utf-8")
    (proj_hp.path / "^.txt").write_text("caret", encoding="utf-8")
    (proj_hp.path / "a.txt").write_text("alpha", encoding="utf-8")
    (proj_hp.path / "b.txt").write_text("plain", encoding="utf-8")

    with ModuleDatabase(fx.hub.for_kernel(), "storage.local://core/space/caret_state.db") as sp_db:
        reg = SpaceRegistry(
            fx.hub.for_kernel(),
            sp_db,
            static_specs=(
                SpaceSpec(space_id=SpaceId("core", "caret"), entries=(SemanticUri.parse("project://"),), include=("[[^a].txt",)),
                SpaceSpec(space_id=SpaceId("core", "neg_caret"), entries=(SemanticUri.parse("project://"),), include=("[^a].txt",)),
            ),
        )
        check({str(e.rel_path) for e in reg.iter_files(SpaceId("core", "caret"))} == {"[.txt", "^.txt", "a.txt"})
        neg_rels = {str(e.rel_path) for e in reg.iter_files(SpaceId("core", "neg_caret"))}
        check("b.txt" in neg_rels and "a.txt" not in neg_rels)


def _verify_ignored_watch_subroots(base_root: Path) -> None:
    fx = _provision_vfs_hub(base_root / "watch_subroots")
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    (proj_hp.path / "src").mkdir(parents=True, exist_ok=True)
    dist_sub = proj_hp.path / "build" / "kept_assets"
    dist_sub.mkdir(parents=True, exist_ok=True)
    kvfs = fx.hub.for_kernel()
    with ModuleDatabase(kvfs, "storage.local://core/space/subroot_state.db") as sp_db:
        reg = SpaceRegistry(
            kvfs,
            sp_db,
            static_specs=(
                SpaceSpec(
                    space_id=SpaceId("writer", "assets"),
                    entries=(SemanticUri.parse("project://src"), SemanticUri.parse("project://build/kept_assets")),
                ),
            ),
        )
        watch_roots = {p.path for p in reg.collect_watch_roots()}
        check(dist_sub.resolve() in watch_roots, f"Expected sub-root under ignored 'build' in watch_roots: {watch_roots}")



def _verify_gitignore_rules_and_colocated_control_guards(base_root: Path) -> None:
    fx = base_root / "gitignore_and_colocated_fx"
    proj = fx / "proj"
    yscb = proj / ".yscb"
    yscb.mkdir(parents=True, exist_ok=True)
    hub = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(proj), HostPath(yscb), project_root=HostPath(proj))))
    kvfs = hub.for_kernel()

    assert_raises_val_error(
        lambda: SpaceSpec(
            space_id=SpaceId("rogue", "bad_nl"),
            entries=(SemanticUri.parse("project://src"),),
            include=("*.py\n!secret.key",),
        )
    )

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
        gi_out = GitignoreMaterializer(reg, kvfs).sync()
        proj_group = gi_out.groups.get("project", ())
        check("dist_ok/" in proj_group, f"Expected dist_ok/ in compiled gitignore: {proj_group}")
        check("!*/*.local.json" not in proj_group, f"Nested local.json exemption must be blocked: {proj_group}")
        check(
            not any("YS-Codebase Managed Ignore" in pat for pat in proj_group),
            f"Embedded managed block marker must be stripped: {proj_group}",
        )

    flat_ws = fx / "flat_colocated_ws"
    (flat_ws / "src").mkdir(parents=True, exist_ok=True)
    (flat_ws / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (flat_ws / "storage.local" / "alpha_owner").mkdir(parents=True, exist_ok=True)
    (flat_ws / "storage.local" / "alpha_owner" / "priv.txt").write_text("priv_data", encoding="utf-8")
    flat_hp = HostPath(flat_ws)
    flat_hub = VfsHub(UriMountTable(build_standard_mount_rules(flat_hp, flat_hp, project_root=flat_hp)))
    flat_kvfs = flat_hub.for_kernel()
    with ModuleDatabase(flat_kvfs, "storage.local://core/space/flat_space_state.db") as flat_db:
        flat_reg = SpaceRegistry(
            flat_kvfs,
            flat_db,
            static_specs=(
                SpaceSpec(space_id=SpaceId("project", "flat_sources"), entries=(SemanticUri.parse("project://"),), include=("src/*.py",)),
                SpaceSpec(space_id=SpaceId("alpha_owner", "priv_box"), entries=(SemanticUri.parse("storage.local://@/"),), include=("*.txt",)),
                SpaceSpec(space_id=SpaceId("beta_reader", "composed_box"), compose=("alpha_owner/priv_box", "project/flat_sources")),
            ),
        )
        check([str(e.rel_path) for e in flat_reg.iter_files("project/flat_sources")] == ["src/app.py"])
        check([str(e.rel_path) for e in flat_reg.iter_files("beta_reader/composed_box")] == ["src/app.py"])
        priv_hp = HostPath(flat_ws / "storage.local" / "alpha_owner" / "priv.txt")
        check(not flat_reg.match_path("beta_reader/composed_box", priv_hp).matched)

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

    coloc_dir = proj.parent / "colocated_temp_gi_guard"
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
        coloc_ro_matcher = build_stateless_readonly_matcher(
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


def _verify_space_temp_guard_config_hash_and_canon_patch(base_root: Path) -> None:
    guard_fx = _provision_vfs_hub(base_root / "space_temp_guard", with_project=True)
    guard_kvfs = guard_fx.hub.for_kernel()
    guard_kvfs.write_text("yscb://.temp/secret_scratch.txt", "scratch_payload")
    with ModuleDatabase(guard_kvfs, "storage.local://core/space/temp_guard_state.db") as tg_db:
        tg_reg = SpaceRegistry(
            guard_kvfs,
            tg_db,
            static_specs=(SpaceSpec(space_id=SpaceId("alpha", "temp_static"), entries=(SemanticUri.parse("yscb://.temp"),)),),
        )
        expect_yscb_code(
            lambda: tg_reg.set_dynamic_space(
                ModuleId("alpha"),
                "temp_leak",
                SpaceSpec(space_id=SpaceId("alpha", "temp_leak"), entries=(SemanticUri.parse("yscb://.temp"),)),
            ),
            ErrorCode.ACCESS_DENIED,
        )
        check(tg_reg.match_path(SpaceId("alpha", "temp_static"), SemanticUri.parse("yscb://.temp/secret_scratch.txt")).matched is False)
        check(tg_reg.match_path(SpaceId("core", "workspace"), SemanticUri.parse("yscb://.temp/secret_scratch.txt")).matched is False)

    sep_root = base_root / "sep_cfg_hash_and_patch"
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
            mock.patch("core.filesystem.space.walker.os.scandir", side_effect=_counting_scandir),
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


def _verify_readonly_owner_tunnel_faults_and_iter_pattern(base_root: Path) -> None:
    fx_root = base_root / "ro_owner_tunnel_and_iter_pat"
    fx = _provision_vfs_hub(fx_root)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    proj_dir = proj_hp.path
    kvfs = fx.hub.for_kernel()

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
    solo_owner_matcher = build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(alpha_ro_spec,),
    )
    check(
        solo_owner_matcher(alpha_secret_hp, "alpha") is True and solo_owner_matcher(alpha_secret_hp, "beta") is False,
        "Positive control: exclusive alpha readonly owner tunnel must allow alpha and deny beta",
    )
    dual_owner_matcher = build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(alpha_ro_spec, beta_ro_spec),
    )
    proj_raw_str = str(proj_hp)

    def _fault_on_beta_bundle(raw_p: str) -> bool:
        if raw_p == proj_raw_str:
            raise YscbError(ErrorCode.ACCESS_DENIED, "simulated readonly bundle evaluation error")
        return False

    with mock.patch("core.filesystem.space.walker.is_symlink_or_reparse", side_effect=_fault_on_beta_bundle):
        check(
            dual_owner_matcher(alpha_secret_hp, "alpha") is False,
            "Owner-tunnel matcher must fail closed when evaluating any peer readonly bundle raises YscbError",
        )

    def _fault_always(_raw_p: str) -> bool:
        raise YscbError(ErrorCode.ACCESS_DENIED, "simulated caller readonly bundle evaluation error")

    with mock.patch("core.filesystem.space.walker.is_symlink_or_reparse", side_effect=_fault_always):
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


def _verify_incremental_patch_paths(base_root: Path) -> None:
    ws = base_root / "incremental_patch_paths"
    fx = _provision_vfs_hub(ws)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    kern = fx.hub.for_kernel()

    # True O(k) incremental patch_paths for new files, multi-entry, composed/union, and skipping unscanned spaces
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

        with mock.patch("core.filesystem.space.walker.os.scandir", side_effect=_counting_scandir):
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
        with mock.patch("core.filesystem.space.walker.os.scandir", side_effect=_counting_scandir):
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
        with mock.patch("core.filesystem.space.walker.os.scandir", side_effect=_counting_scandir):
            _ = c4_scanner.patch_paths(frozenset({HostPath(gi_file)}))
        check(scandir_calls[0] > 0, "Expected .gitignore mutation to trigger fallback scan")


def _verify_space_performance_invariants(base_root: Path) -> None:
    import core.filesystem.space.scanner as scanner_mod

    ws = base_root / "perf_space_only"
    fx = _provision_vfs_hub(ws)
    proj_hp = fx.project_root
    if proj_hp is None:
        raise RuntimeError("Expected project_root")
    kern = fx.hub.for_kernel()

    # 1. SpaceScanner 0-change Merkle reuse, _patch_paths_locked non-matching fast exit, and SpaceRegistry.iter_files(include_hashes=False)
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
        # iter_files(include_hashes=False) must NOT invoke spc_compute_file_hash
        with mock.patch("core.filesystem.space.registry.spc_compute_file_hash", side_effect=AssertionError("unexpected hash")):
            raw_entries = list(sp_reg.iter_files("project/only_a", include_hashes=False))
        check(
            len(raw_entries) == 1 and str(raw_entries[0].rel_path) == "src_a/m1.py" and raw_entries[0].content_hash == "",
            f"iter_files(include_hashes=False) returned unexpected entries: {raw_entries}",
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

    # 2. SpaceRegistry neg_compose directory-level pruning (with re-inclusion preservation) & zero spc_compute_rel_str in hot walk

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

        import core.filesystem.space.walker as walker_mod

        with (
            mock.patch.object(walker_mod.os, "scandir", side_effect=_spy_scandir),
            mock.patch.object(walker_mod, "spc_compute_rel_str", side_effect=AssertionError("unexpected spc_compute_rel_str in hot walk")),
        ):
            pruned_rels = tuple(str(e.rel_path) for e in prune_reg.iter_files("project/pruned_code", include_hashes=False))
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




class TestSpace(LogicalTestFixture):
    """Unit tests for core.filesystem.space."""

    def test_space_algebra_pruning_and_dynamic_gitignore(self) -> None:
        _verify_space_algebra_pruning_and_dynamic_gitignore(self.temp_dir)

    def test_space_scanner_policies_racy_clean_and_cursors(self) -> None:
        _verify_space_scanner_policies_racy_clean_and_cursors(self.temp_dir)

    def test_cross_mount_boundaries_and_space_algebra_invariants(self) -> None:
        _verify_cross_mount_boundaries_and_space_algebra_invariants(self.temp_dir)

    def test_space_uri_globs(self) -> None:
        _verify_space_uri_globs(self.temp_dir)

    def test_storage_and_space_profiler_hooks(self) -> None:
        _verify_storage_and_space_profiler_hooks(self.temp_dir)

    def test_space_alias_isolation_gitignore_and_posix_reserved_delete(self) -> None:
        _verify_space_alias_isolation_gitignore_and_posix_reserved_delete(self.temp_dir)

    def test_owner_readonly_tunnel_and_compose_guard(self) -> None:
        _verify_owner_readonly_tunnel_and_symlink_import(self.temp_dir)

    def test_space_caret_rules(self) -> None:
        _verify_space_caret_rules(self.temp_dir)

    def test_ignored_watch_subroots(self) -> None:
        _verify_ignored_watch_subroots(self.temp_dir)

    def test_gitignore_rules_and_colocated_control_guards(self) -> None:
        _verify_gitignore_rules_and_colocated_control_guards(self.temp_dir)

    def test_space_temp_guard_config_hash_and_canon_patch(self) -> None:
        _verify_space_temp_guard_config_hash_and_canon_patch(self.temp_dir)

    def test_readonly_owner_tunnel_faults_and_iter_pattern(self) -> None:
        _verify_readonly_owner_tunnel_faults_and_iter_pattern(self.temp_dir)

    def test_space_registry_dag_parallel_edges_and_errors(self) -> None:
        _verify_space_registry_dag_parallel_edges_and_errors(self.temp_dir)

    def test_incremental_patch_paths(self) -> None:
        _verify_incremental_patch_paths(self.temp_dir)

    def test_space_performance_invariants(self) -> None:
        _verify_space_performance_invariants(self.temp_dir)

    def test_module_source_space_includes_source_core_while_gitignore_and_readonly_block(self) -> None:
        _verify_module_source_space_includes_source_core(self.temp_dir)

    def test_workspace_contribute_anchored_env_and_gitignore_sync(self) -> None:
        from core.foundation import SemVer4
        from core.metadata.config import ModuleManifest
        from core.metadata.contributes import (
            ContributesAggregator,
            core_builtin_extension_points,
            extract_parsed_space_contributions,
        )

        tmp_proj = self.temp_dir / "ctb_anchored_env"
        tmp_ws = tmp_proj / "ys_codebase"
        (tmp_ws / ".modules" / "core").mkdir(parents=True, exist_ok=True)
        (tmp_ws / ".modules" / "core" / "manifest.json").write_text(
            json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}), encoding="utf-8"
        )
        (tmp_ws / "config" / "core").mkdir(parents=True, exist_ok=True)
        (tmp_ws / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": ".."}), encoding="utf-8")
        fixture_ctb = {
            "spaces": {
                "workspace": {"exclude": ["project://env", "ys_codebase/.cache"], "watch": True},
                "gitignore": {
                    "entries": ["project://"],
                    "include": ["ys_codebase/release/**/*.zip", "ys_codebase/release/yscb.py"],
                    "watch": False,
                },
                "cloud": {"entries": ["project://"], "presets": ["workspace", "!gitignore"], "include": ["*"], "watch": True},
            }
        }
        (tmp_ws / "config" / "core" / "contribute.json").write_text(json.dumps(fixture_ctb, indent=2), encoding="utf-8")
        nested_env_init = tmp_proj / "core_v2" / "source" / "core" / "core" / "packaging" / "env" / "__init__.py"
        nested_env_init.parent.mkdir(parents=True, exist_ok=True)
        nested_env_init.write_text('"""env"""\n', encoding="utf-8")
        top_env_file = tmp_proj / "env" / "scratch.py"
        top_env_file.parent.mkdir(parents=True, exist_ok=True)
        top_env_file.write_text("x = 1\n", encoding="utf-8")

        ws_hp, proj_hp = HostPath(tmp_ws), HostPath(tmp_proj)
        core_mf = ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="Core")
        agg = ContributesAggregator(
            yscb_root=ws_hp,
            manifests=(core_mf,),
            live_specs={ModuleId("core"): core_builtin_extension_points()},
        )
        check(all(r.ok for r in agg.validate_all(strict=True)))
        parsed_spaces = extract_parsed_space_contributions(agg.aggregate(ModuleId("core"), strict=True))
        specs = tuple(
            SpaceSpec(
                space_id=sp.space_id,
                description=sp.description,
                entries=sp.entries,
                presets=sp.presets,
                compose=sp.compose,
                include=sp.include,
                exclude=sp.exclude,
                hash_policy=HashPolicy(sp.hash_policy_name),
                watch=sp.watch,
            )
            for sp in parsed_spaces
        )
        kvfs = VfsHub(UriMountTable(build_standard_mount_rules(proj_hp, ws_hp, project_root=proj_hp))).for_kernel()
        with ModuleDatabase(kvfs, "storage.local://core/space/ctb_state.db") as db:
            reg = SpaceRegistry(kvfs, db, static_specs=specs)
            _, groups = GitignoreMaterializer(reg, kvfs).render_managed_block()
            check("ys_codebase/release/yscb.py" in set(groups.get("project", ())))
            check(reg.match_path("project/cloud", HostPath(nested_env_init)).matched is True)
            check(reg.match_path("project/cloud", HostPath(top_env_file)).matched is False)
            cloud_rels = {str(e.rel_path) for e in reg.iter_files("project/cloud")}
            check("core_v2/source/core/core/packaging/env/__init__.py" in cloud_rels and "env/scratch.py" not in cloud_rels)

    def test_space_watch_pruner_captured_view_symlink_degraded_ro_and_clean(self) -> None:
        from core.filesystem.space.registry import spc_capture_registry_view

        fx = _provision_vfs_hub(self.temp_dir / "et_spc_01")
        proj_hp = fx.project_root
        check(proj_hp is not None)
        if proj_hp is None:
            return
        kvfs = fx.hub.for_kernel()
        (proj_hp.path / "src" / "kept").mkdir(parents=True, exist_ok=True)
        (proj_hp.path / "src" / "kept" / "a.py").write_text("a = 1\n", encoding="utf-8")
        (proj_hp.path / "src" / "ignored_sub").mkdir(parents=True, exist_ok=True)
        (proj_hp.path / "src" / "ignored_sub" / "b.py").write_text("b = 2\n", encoding="utf-8")
        (proj_hp.path / "nested_parent" / "child_entry").mkdir(parents=True, exist_ok=True)
        (proj_hp.path / "nested_parent" / "child_entry" / "c.py").write_text("c = 3\n", encoding="utf-8")

        with ModuleDatabase(kvfs, "storage.local://core/space/et_spc.db") as db:
            specs = (
                SpaceSpec(
                    space_id=SpaceId("project", "src"),
                    entries=(SemanticUri.parse("project://src"),),
                    include=("*.py",),
                    exclude=("ignored_sub",),
                    watch=True,
                ),
                SpaceSpec(
                    space_id=SpaceId("project", "deep"),
                    entries=(SemanticUri.parse("project://nested_parent/child_entry"),),
                    include=("*.py",),
                    watch=True,
                ),
            )
            reg = SpaceRegistry(kvfs, db, static_specs=specs)

            # 1. is_watch_dir_pruned: control-plane reserved subtree pruned, multi-space ancestor NOT pruned, excluded dir pruned
            check(reg.is_watch_dir_pruned(str(fx.yscb_root.path / ".venv")) is True)
            check(reg.is_watch_dir_pruned(str(proj_hp.path / "src" / "ignored_sub")) is True)
            check(reg.is_watch_dir_pruned(str(proj_hp.path / "nested_parent")) is False)
            check(reg.is_watch_dir_pruned(str(proj_hp.path / "src" / "kept")) is False)

            # 2. SpcCapturedRegistryView.match_path symlink zero-penetration (lstat guard)
            ext_dir = self.temp_dir / "ext_sym_target"
            ext_dir.mkdir(parents=True, exist_ok=True)
            sym_dir = proj_hp.path / "src" / "kept" / "link_out"
            sym_ok = True
            try:
                os.symlink(str(ext_dir), str(sym_dir), target_is_directory=True)
            except (OSError, NotImplementedError):
                sym_ok = False
            view = spc_capture_registry_view(reg)
            if sym_ok:
                exp_sym = view.match_path("project/src", HostPath(sym_dir))
                check(exp_sym.matched is False, f"Symlink dir must not penetrate SpcCapturedRegistryView.match_path: {exp_sym}")

            # 3. SpaceScanner.clean() global reset and unregistered residual space cleanup
            scanner = SpaceScanner(reg, db)
            _ = scanner.scan("project/src")
            _ = scanner.scan("project/deep")
            check(scanner.status("project/src").generation == SnapshotGen(1))
            with db.write_transaction() as tx:
                tx.execute(
                    "INSERT INTO space_snapshots (target_key, generation, config_hash, merkle_root, file_count, updated_at_ns) "
                    "VALUES (?, 1, 'orphan', 'm', 0, 1)",
                    ("ghost/orphan",),
                )
            check(scanner.clean("ghost/orphan") == 1)
            check(scanner.clean() >= 2)
            check(scanner.status("project/src").generation == SnapshotGen(0))

        # 4. readonly_factory degraded minimal closure protects healthy peer module when one dynamic space is corrupt/cyclic
        (proj_hp.path / "peer_locked").mkdir(parents=True, exist_ok=True)
        peer_file = HostPath(proj_hp.path / "peer_locked" / "safe.txt")
        peer_file.path.write_text("safe", encoding="utf-8")
        with ModuleDatabase(kvfs, "storage.local://core/space/degraded_ro.db") as ro_db:
            with ro_db.write_transaction() as tx:
                tx.execute(
                    "CREATE TABLE IF NOT EXISTS dynamic_spaces "
                    "(owner TEXT NOT NULL, name TEXT NOT NULL, spec_json TEXT NOT NULL, updated_at_ns INTEGER NOT NULL, PRIMARY KEY (owner, name))"
                )
                tx.execute(
                    "INSERT INTO dynamic_spaces VALUES (?, ?, ?, ?)",
                    ("broken", "readonly", '{"space_id":"broken/readonly","compose":["broken/readonly"]}', 1),
                )
            peer_ro = SpaceSpec(space_id=SpaceId("healthy", "readonly"), entries=(SemanticUri.parse("project://peer_locked"),), include=("*",))
            ro_matcher = build_stateless_readonly_matcher(kvfs, static_specs=(peer_ro,), dynamic_db_path=ro_db.physical_path)
            check(ro_matcher(peer_file) is True, "Degraded readonly closure must still protect healthy peer readonly space")
