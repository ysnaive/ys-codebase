"""Workspace integration tests for agents-workflow 2.0 strict frontmatter, VFS-gen cache, and fast short-circuit."""

from __future__ import annotations

import json

from core.surface.sdk import Empty, TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    requires,
    test_timeout,
)

from agents_workflow._cli_dtos import (
    CompileCliInput,
    CompileCliOutput,
    DevCheckFinding,
    DevCheckValidatorInput,
    DevCheckValidatorOutput,
    ReleaseCliInput,
    ReleaseReport,
    TargetListOutput,
    TargetMutateInput,
)


class TestCompilerStrictFrontmatter(WorkspaceTestFixture):
    """Verify Post-Stage-2 strict YAML scalar, angle-bracket, and length-cap gates in compiler."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_stage2_quoted_description_and_if_guard_pass(self) -> None:
        """File-head @{if} guard + quoted ': ' description with @{skill} passes compile and projects DMI."""
        from agents_workflow.frontmatter import parse_frontmatter

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "strict-ok"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            '@{if.begin}(target="antigravity")\n'
            "---\n"
            "name: strict-ok\n"
            "description: 'Explicit @{skill}(\"strict-ok\") ONLY (NEVER auto-trigger): quoted colon check.'\n"
            "---\n"
            "# Strict OK\n"
            "@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "strict-ok": {
                            "source": "config://agents-workflow/skills/strict-ok",
                            "kind": "command",
                            "trigger": "explicit",
                        }
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        with self.client() as cli:
            r_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")
            out_txt = (self.sandbox.project_dir / ".agents" / "skills" / "strict-ok" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            pfm = parse_frontmatter(out_txt)
            self.assertEqual(
                pfm.fields.get("description"),
                "Explicit /strict-ok ONLY (NEVER auto-trigger): quoted colon check.",
            )
            self.assertIs(pfm.fields.get("disable-model-invocation"), True)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_unquoted_colon_in_description_fails_compile(self) -> None:
        """Unquoted ': ' in Post-Stage-2 description blocks compilation with fm:<sid> diagnostic."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "bad-colon"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: bad-colon\n"
            "description: Unquoted description: fails strict YAML.\n"
            "---\n"
            "# Bad Colon\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {"skills": {"bad-colon": {"source": "config://agents-workflow/skills/bad-colon"}}},
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_out.ok)
            self.assertTrue(
                any("bad-colon" in err and "quote" in err.lower() for err in c_out.errors),
                f"Expected quote diagnostic for bad-colon, got: {c_out.errors}",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_description_angle_brackets_and_length_cap_rejected(self) -> None:
        """Descriptions containing '<', '>', or >1024 chars fail Stage-2 compile; 1024 chars passes."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "desc-guard"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {"skills": {"desc-guard": {"source": "config://agents-workflow/skills/desc-guard"}}},
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)

        with self.client() as cli:
            # 1. Angle bracket '>' rejected
            skill_md.write_text(
                '---\nname: desc-guard\ndescription: "Read large files (>150L)."\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_gt = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_gt.ok)
            self.assertTrue(any("desc-guard" in e and ">" in e for e in c_gt.errors), f"Errors: {c_gt.errors}")

            # 2. Angle bracket '<' rejected
            skill_md.write_text(
                '---\nname: desc-guard\ndescription: "Pass <slug> argument."\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_lt = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_lt.ok)
            self.assertTrue(any("desc-guard" in e and "<" in e for e in c_lt.errors), f"Errors: {c_lt.errors}")

            # 3. Exceeding 1024 chars rejected
            too_long = "a" * 1025
            skill_md.write_text(
                f'---\nname: desc-guard\ndescription: "{too_long}"\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_len = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_len.ok)
            self.assertTrue(any("desc-guard" in e and "1024" in e for e in c_len.errors), f"Errors: {c_len.errors}")

            # 4. Exactly 1024 chars passes
            exact_cap = "b" * 1024
            skill_md.write_text(
                f'---\nname: desc-guard\ndescription: "{exact_cap}"\n---\n# Guard\n',
                encoding="utf-8",
            )
            c_ok = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertTrue(c_ok.ok, f"Expected 1024-char description to pass, got errors: {c_ok.errors}")

    def test_donor_source_hash_cache_racy_clean_and_clear(self) -> None:
        """Donor source hash cache skips reads only when racy-clean, catches same-size racy edits, and clears cleanly."""
        import hashlib
        from types import SimpleNamespace
        from agents_workflow._validation_cache import verify_donor_deps_against_source
        from agents_workflow._vfs_cache import BoundedFifoMap
        from agents_workflow.compiler import CompileBundleCache

        uri_str = "module.source://demo/assets/a.md"
        files: dict[str, bytes] = {uri_str: b"hello"}
        mtimes: dict[str, int] = {uri_str: 10_000_000_000}
        reads = 0
        exists_calls = 0

        class _Vfs:
            def stat(self, u: object) -> object:
                s = str(u)
                if s not in files:
                    return SimpleNamespace(exists=False, is_dir=False, size_bytes=0, mtime_ns=0)
                return SimpleNamespace(exists=True, is_dir=False, size_bytes=len(files[s]), mtime_ns=mtimes[s])

            def read_bytes(self, u: object) -> bytes:
                nonlocal reads
                reads += 1
                return files[str(u)]

            def exists(self, u: object) -> bool:
                nonlocal exists_calls
                exists_calls += 1
                return str(u) in files

        ctx = SimpleNamespace(vfs=_Vfs())
        exp_h = hashlib.blake2b(b"hello", digest_size=16).hexdigest()
        src_cache: BoundedFifoMap[tuple[str, str], tuple[tuple[bool, bool, int, int], str, int]] = BoundedFifoMap(16)

        # First verification reads once and deduplicates exists_items for the same URI
        ok1 = verify_donor_deps_against_source(
            ctx,  # type: ignore[arg-type]
            module_id="demo",
            source_root_uri="module.source://demo",
            has_donor_tasks_index=True,
            text_items=(("demo/assets/a.md", exp_h),),
            bytes_items=(),
            exists_items=(("demo/assets/a.md", True),),
            dir_items=(),
            hash_content=True,
            source_hash_cache=src_cache,
            cache_root_key="/ws/.modules",
        )
        self.assertTrue(ok1)
        self.assertEqual(reads, 1)
        self.assertEqual(exists_calls, 0)

        # Second verification with racy-clean mtime hits cache with zero extra reads
        ok2 = verify_donor_deps_against_source(
            ctx,  # type: ignore[arg-type]
            module_id="demo",
            source_root_uri="module.source://demo",
            has_donor_tasks_index=True,
            text_items=(("demo/assets/a.md", exp_h),),
            bytes_items=(),
            exists_items=(("demo/assets/a.md", True),),
            dir_items=(),
            hash_content=True,
            source_hash_cache=src_cache,
            cache_root_key="/ws/.modules",
        )
        self.assertTrue(ok2)
        self.assertEqual(reads, 1)

        # Racy entry (cached within 2s of mtime) MUST re-read and detect same-size same-mtime mutation
        cur_st = (True, False, 5, 10_000_000_000)
        src_cache.put(("/ws/.modules", uri_str), (cur_st, exp_h, 10_500_000_000))
        files[uri_str] = b"world"
        ok3 = verify_donor_deps_against_source(
            ctx,  # type: ignore[arg-type]
            module_id="demo",
            source_root_uri="module.source://demo",
            has_donor_tasks_index=True,
            text_items=(("demo/assets/a.md", exp_h),),
            bytes_items=(),
            exists_items=(),
            dir_items=(),
            hash_content=True,
            source_hash_cache=src_cache,
            cache_root_key="/ws/.modules",
        )
        self.assertFalse(ok3)
        self.assertEqual(reads, 2)

        # Deleting the source file is caught immediately via stat
        del files[uri_str]
        ok4 = verify_donor_deps_against_source(
            ctx,  # type: ignore[arg-type]
            module_id="demo",
            source_root_uri="module.source://demo",
            has_donor_tasks_index=True,
            text_items=(("demo/assets/a.md", exp_h),),
            bytes_items=(),
            exists_items=(),
            dir_items=(),
            hash_content=True,
            source_hash_cache=src_cache,
            cache_root_key="/ws/.modules",
        )
        self.assertFalse(ok4)

        comp_cache = CompileBundleCache()
        comp_cache._snap.donor_source_hashes.put(("k", "u"), (cur_st, exp_h, 20_000_000_000))
        comp_cache._snap.donor_meta_equiv.put(("bk", "demo"), True)
        comp_cache.clear()
        self.assertEqual(len(comp_cache._snap.donor_source_hashes), 0)
        self.assertEqual(len(comp_cache._snap.donor_meta_equiv), 0)
        self.assertIsNone(comp_cache._vfs_gen)

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_validate_module_contributes_donor_isolation_and_local_config_invalidation(self) -> None:
        """Warm validation cache stays isolated on donor edits/deletes and cross-module config.local mutations."""
        import shutil
        from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
        from core.surface.sdk import TaskRef
        from core.surface.sdk.advanced import TaskId
        from dev.testing import assert_outcome_ok

        aw_mod = self.sandbox.yscb_root / ".modules" / "agents-workflow"
        aw_src = self.sandbox.yscb_root / "source" / "agents-workflow"
        if not aw_src.exists():
            shutil.copytree(aw_mod, aw_src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        cfg_skill_dir = cfg_aw / "skills" / "cfg-watch"
        cfg_skill_dir.mkdir(parents=True, exist_ok=True)
        (cfg_skill_dir / "SKILL.md").write_text(
            "---\nname: cfg-watch\ndescription: Cross-module config watcher.\n---\n"
            "@{if.begin}(config=\"ast:auto_sync_max_dirty_files\", value=25)\nOK\n"
            "@{if.else}()\n@{unknown_macro_triggered_by_local_cfg}()\n@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"cfg-watch": {"source": "config://agents-workflow/skills/cfg-watch"}}}),
            encoding="utf-8",
        )
        self.set_module_config("ast", {"auto_sync_max_dirty_files": 25}, local=False)

        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        val_req = DevCheckValidatorInput(
            module_id="agents-workflow",
            source_root_uri="module.source://agents-workflow",
            contributes_targets=("agents-workflow",),
        )
        donor_skill_md = aw_src / "assets" / "skills" / "plan" / "SKILL.md"
        orig_donor_txt = donor_skill_md.read_text(encoding="utf-8")

        with self.client() as cli:
            v1 = assert_outcome_ok(self, cli.call(val_ref, val_req))
            self.assertEqual([f for f in v1.findings if f.severity == "FAIL"], [])

            # 1. Editing donor skill file breaks validation immediately despite warm cache
            donor_skill_md.write_text(orig_donor_txt + "\n@{no_such_donor_macro}()\n", encoding="utf-8")
            v_edit = assert_outcome_ok(self, cli.call(val_ref, val_req))
            self.assertTrue(
                any(f.severity == "FAIL" and "no_such_donor_macro" in f.message for f in v_edit.findings),
                f"Expected FAIL for edited donor skill, got {v_edit.findings}",
            )

            # 2. Restoring donor skill returns to clean PASS
            donor_skill_md.write_text(orig_donor_txt, encoding="utf-8")
            v_restored = assert_outcome_ok(self, cli.call(val_ref, val_req))
            self.assertEqual([f for f in v_restored.findings if f.severity == "FAIL"], [])

            # 3. Deleting donor skill file fails validation immediately
            donor_skill_md.unlink()
            v_del = assert_outcome_ok(self, cli.call(val_ref, val_req))
            self.assertTrue(
                any(f.severity == "FAIL" for f in v_del.findings),
                f"Expected FAIL when donor SKILL.md is deleted, got {v_del.findings}",
            )
            donor_skill_md.write_text(orig_donor_txt, encoding="utf-8")

            # 4. Direct config.local:// mutation for another module invalidates ScopedVfs generation cache
            self.set_module_config("ast", {"auto_sync_max_dirty_files": 50}, local=True)
            v_cfg = assert_outcome_ok(self, cli.call(val_ref, val_req))
            self.assertTrue(
                any(f.severity == "FAIL" and "unknown_macro_triggered_by_local_cfg" in f.message for f in v_cfg.findings),
                f"Expected FAIL after cross-module config.local mutation, got {v_cfg.findings}",
            )

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_fast_short_circuit_freshness_catches_mutations_deletions_and_new_files(self) -> None:
        """Verify fast-path release freshness detects output/source edits, deletions, racy-clean edits, new files, and config changes."""
        import os
        from core.surface.sdk import HealthCheckInput, HealthCheckResult

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "fast-probe"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: fast-probe\ndescription: Fast freshness anti-regression probe.\n---\n# Fast Probe\n\nBody AAAA.\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"fast-probe": {"source": "config://agents-workflow/skills/fast-probe"}}}),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)

        hc_ref = TaskRef(TaskId("agents-workflow.health_check"), HealthCheckInput, HealthCheckResult)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        manifest_path = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "release_manifest.json"
        out_skill = self.sandbox.project_dir / ".agents" / "skills" / "fast-probe" / "SKILL.md"
        agents_md = self.sandbox.project_dir / "AGENTS.md"

        def _shift_manifest_written_ns(delta_ns: int) -> None:
            doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            doc["written_at_ns"] = int(doc["written_at_ns"]) + delta_ns
            manifest_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release failed: {r1.errors}")
            doc1 = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertTrue(bool(doc1.get("fast_meta_fingerprint")))
            self.assertTrue(isinstance(doc1.get("watched_dirs"), dict) and len(doc1["watched_dirs"]) > 0)

            # 1. Outside 2s racy-clean window: fast-path confirms fresh
            _shift_manifest_written_ns(10_000_000_000)
            hc_ok = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_ok.status, "ok")

            # 2. Same-size, same-mtime edit to entry_inject (AGENTS.md) outside 2s window STILL caught via SHA-256
            ag_st = agents_md.stat()
            ag_txt = agents_md.read_text(encoding="utf-8")
            mutated_ag = ag_txt.replace("Agent Project Standards", "Agent Project StandardX", 1)
            self.assertEqual(len(mutated_ag.encode("utf-8")), len(ag_txt.encode("utf-8")))
            agents_md.write_text(mutated_ag, encoding="utf-8")
            os.utime(agents_md, ns=(ag_st.st_atime_ns, ag_st.st_mtime_ns))
            hc_ag = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_ag.status, "warn")

            # Restore via release
            self.assertTrue(assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput())).ok)

            # 3. Same-size, same-mtime edit to materialized skill inside 2s racy-clean window STILL caught via SHA-256
            sk_st = out_skill.stat()
            sk_txt = out_skill.read_text(encoding="utf-8")
            mutated_sk = sk_txt.replace("Body AAAA.", "Body BBBB.", 1)
            self.assertEqual(len(mutated_sk.encode("utf-8")), len(sk_txt.encode("utf-8")))
            os.chmod(out_skill, 0o644)
            out_skill.write_text(mutated_sk, encoding="utf-8")
            os.chmod(out_skill, sk_st.st_mode)
            os.utime(out_skill, ns=(sk_st.st_atime_ns, sk_st.st_mtime_ns))
            hc_racy = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_racy.status, "warn")

            # Restore via release and shift outside 2s window
            self.assertTrue(assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput())).ok)
            _shift_manifest_written_ns(10_000_000_000)

            # 4. Deleted materialized output file caught immediately
            os.chmod(out_skill, 0o644)
            out_skill.unlink()
            hc_del = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_del.status, "warn")
            self.assertTrue(assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput())).ok)
            _shift_manifest_written_ns(10_000_000_000)

            # 5. Newly added companion script inside watched skill dir outside 2s window caught via watched_dirs
            scripts_dir = skill_dir / "scripts"
            scripts_dir.mkdir(parents=True, exist_ok=True)
            (scripts_dir / "helper.py").write_text("print('hi')\n", encoding="utf-8")
            hc_new = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_new.status, "warn")
            r_new = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_new.ok)
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "fast-probe" / "scripts" / "helper.py").is_file())
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")

            # 6. Legacy v1 manifest without fast_meta_fingerprint/watched_dirs falls back seamlessly and stays fresh
            legacy_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            legacy_doc.pop("fast_meta_fingerprint", None)
            legacy_doc.pop("watched_dirs", None)
            manifest_path.write_text(json.dumps(legacy_doc, indent=2), encoding="utf-8")
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")

            # 7. Config mutation (skill_prefix) invalidates freshness
            self.set_module_config("agents-workflow", {"skill_prefix": "x"}, local=True)
            hc_cfg = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_cfg.status, "warn")

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_target_mutate_invalidates_warm_vfs_gen_cache_after_aging_config(self) -> None:
        """Warm-session target add/remove/set must invalidate per-ScopedVfs cache even outside Core racy window."""
        import os
        import time
        from core.surface.sdk import HealthCheckInput, HealthCheckResult

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "warm-target-probe"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: warm-target-probe\n"
            "description: Warm ScopedVfs target mutation probe.\n"
            "@{if.begin}(target=\"claude\")\n"
            "context: fork\n"
            "@{if.end}()\n"
            "---\n"
            "# Warm Target Probe (`@{skill}(\"warm-target-probe\")`)\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"warm-target-probe": {"source": "config://agents-workflow/skills/warm-target-probe"}}}),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)

        def _age_config_trees(age_sec: float = 10.0) -> None:
            past_ns = time.time_ns() - int(age_sec * 1_000_000_000)
            for root_name in ("config", "config.local"):
                root = self.sandbox.yscb_root / root_name
                if not root.exists():
                    continue
                for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                    for fn in filenames:
                        os.utime(os.path.join(dirpath, fn), ns=(past_ns, past_ns))
                    for dn in dirnames:
                        os.utime(os.path.join(dirpath, dn), ns=(past_ns, past_ns))
                    os.utime(dirpath, ns=(past_ns, past_ns))

        _age_config_trees()

        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        add_ref = TaskRef(TaskId("agents-workflow.target_add"), TargetMutateInput, ReleaseReport)
        rem_ref = TaskRef(TaskId("agents-workflow.target_remove"), TargetMutateInput, ReleaseReport)
        set_ref = TaskRef(TaskId("agents-workflow.target_set"), TargetMutateInput, ReleaseReport)
        hc_ref = TaskRef(TaskId("agents-workflow.health_check"), HealthCheckInput, HealthCheckResult)
        manifest_path = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "release_manifest.json"
        cl_skill = self.sandbox.project_dir / ".claude" / "skills" / "warm-target-probe" / "SKILL.md"
        ag_skill = self.sandbox.project_dir / ".agents" / "skills" / "warm-target-probe" / "SKILL.md"

        with self.client() as cli:
            # Pre-warm compile + release caches while config trees are outside Core's racy window
            c1 = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertTrue(c1.ok, f"Compile errors: {c1.errors}")
            self.assertEqual(c1.active_targets, ("antigravity",))
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release errors: {r1.errors}")
            self.assertEqual(r1.active_targets, ("antigravity",))
            self.assertFalse(cl_skill.exists())

            # 1. target_add must materialize claude and update manifest active_targets immediately
            r_add = assert_outcome_ok(self, cli.call(add_ref, TargetMutateInput(targets=("claude",))))
            self.assertTrue(r_add.ok, f"target_add errors: {r_add.errors}")
            self.assertEqual(r_add.active_targets, ("antigravity", "claude"))
            self.assertTrue(cl_skill.is_file(), "claude target skill was not materialized after target_add")
            self.assertIn("context: fork", cl_skill.read_text(encoding="utf-8"))
            self.assertTrue((self.sandbox.project_dir / "CLAUDE.md").is_file())
            self.assertEqual(
                json.loads(manifest_path.read_text(encoding="utf-8")).get("active_targets"),
                ["antigravity", "claude"],
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")

            # 2. Age config, re-warm compile cache, then target_remove must drop claude immediately
            _age_config_trees()
            self.assertTrue(assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput())).ok)
            r_rem = assert_outcome_ok(self, cli.call(rem_ref, TargetMutateInput(targets=("claude",))))
            self.assertTrue(r_rem.ok, f"target_remove errors: {r_rem.errors}")
            self.assertEqual(r_rem.active_targets, ("antigravity",))
            self.assertFalse(cl_skill.exists(), "claude target skill remained after target_remove")
            self.assertEqual(
                json.loads(manifest_path.read_text(encoding="utf-8")).get("active_targets"),
                ["antigravity"],
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")

            # 3. Age config, re-warm compile cache, then target_set must project opencode immediately
            _age_config_trees()
            self.assertTrue(assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput())).ok)
            r_set = assert_outcome_ok(self, cli.call(set_ref, TargetMutateInput(targets=("antigravity", "opencode"))))
            self.assertTrue(r_set.ok, f"target_set errors: {r_set.errors}")
            self.assertEqual(r_set.active_targets, ("antigravity", "opencode"))
            oc_skill = self.sandbox.project_dir / ".opencode" / "skills" / "warm-target-probe" / "SKILL.md"
            self.assertTrue(oc_skill.is_file(), "opencode target skill was not materialized after target_set")
            self.assertIn("@warm-target-probe", oc_skill.read_text(encoding="utf-8"))
            self.assertTrue(ag_skill.is_file())
            self.assertEqual(
                json.loads(manifest_path.read_text(encoding="utf-8")).get("active_targets"),
                ["antigravity", "opencode"],
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")

    def test_compile_cache_vfs_gen_invalidation_and_aw_cfg_change_guard(self) -> None:
        """Explicit _vfs_gen invalidation clears state and same-ScopedVfs AwConfig drift resets _vfs_gen."""
        from types import SimpleNamespace
        from core.surface.sdk import ScopedVfs
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.compiler import (
            CompileBundleCache,
            _VfsGenState,
            begin_compile_cache_scope,
            invalidate_active_compile_vfs_gen,
        )

        cache = CompileBundleCache()
        fake_vfs = ScopedVfs.__new__(ScopedVfs)
        ctx = SimpleNamespace(vfs=fake_vfs)
        with begin_compile_cache_scope(cache):
            g1 = cache._get_vfs_gen(ctx, "/ws/.modules")  # type: ignore[arg-type]
            self.assertIsNotNone(g1)
            assert g1 is not None
            g1.aw_cfg = AwConfig(release_targets=("antigravity",))
            g1.verified_config_entries.put("m:k1", True)
            self.assertIs(cache._get_vfs_gen(ctx, "/ws/.modules"), g1)  # type: ignore[arg-type]

            invalidate_active_compile_vfs_gen()
            self.assertIsNone(cache._vfs_gen)

            g2 = cache._get_vfs_gen(ctx, "/ws/.modules")  # type: ignore[arg-type]
            self.assertIsNotNone(g2)
            assert g2 is not None
            self.assertIsNot(g2, g1)
            self.assertIsNone(g2.aw_cfg)
            self.assertEqual(len(g2.verified_config_entries), 0)

        # Standalone _VfsGenState replacement clears old verified_config_entries on AwConfig mismatch
        stale = _VfsGenState(vfs_ref=fake_vfs, root_key="/ws/.modules", aw_cfg=AwConfig(release_targets=("antigravity",)))
        stale.verified_config_entries.put("m:k1", True)
        cache._vfs_gen = stale
        self.assertIs(cache._get_vfs_gen(ctx, "/ws/.modules"), stale)  # type: ignore[arg-type]
        self.assertNotEqual(stale.aw_cfg, AwConfig(release_targets=("antigravity", "claude")))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_fast_short_circuit_rejects_mismatched_manifest_active_targets(self) -> None:
        """Manifest with active_targets != aw_cfg.release_targets must reject fast short-circuit and report warn."""
        from types import SimpleNamespace
        from core.surface.sdk import HealthCheckInput, HealthCheckResult, SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.releaser import _compute_fast_meta_fingerprint, _try_fast_short_circuit_release

        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "mismatch-probe"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: mismatch-probe\ndescription: Manifest active_targets mismatch probe.\n---\n# Probe\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"mismatch-probe": {"source": "config://agents-workflow/skills/mismatch-probe"}}}),
            encoding="utf-8",
        )
        self.set_module_config(
            "agents-workflow",
            {"release_targets": ["antigravity", "claude"], "language": "en"},
            local=False,
        )

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        hc_ref = TaskRef(TaskId("agents-workflow.health_check"), HealthCheckInput, HealthCheckResult)
        manifest_path = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "release_manifest.json"

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Initial release failed: {r1.errors}")
            self.assertEqual(r1.active_targets, ("antigravity", "claude"))

            doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            roots_map = {
                "project://": str(self.sandbox.project_dir.resolve()),
                "storage.local://": str((self.sandbox.yscb_root / "storage.local").resolve()),
                "yscb.host://": str(self.sandbox.host_dir.resolve()),
            }

            class _RootsVfs:
                def try_get_physical_path(self, u: SemanticUri) -> object:
                    return roots_map.get(str(u))

            stub_ctx = SimpleNamespace(vfs=_RootsVfs())
            cur_cfg = AwConfig(release_targets=("antigravity", "claude"), language="en")
            # Confirm our fingerprint inputs exactly match the live manifest before poisoning active_targets
            self.assertEqual(
                _compute_fast_meta_fingerprint(stub_ctx, cur_cfg, ("en",), ("antigravity", "claude")),  # type: ignore[arg-type]
                doc["fast_meta_fingerprint"],
            )

            # Poison manifest: active_targets lacks 'claude' while fast_meta_fingerprint matches the poisoned pair
            doc["active_targets"] = ["antigravity"]
            doc["fast_meta_fingerprint"] = _compute_fast_meta_fingerprint(
                stub_ctx, cur_cfg, ("en",), ("antigravity",)  # type: ignore[arg-type]
            )
            doc["written_at_ns"] = int(doc["written_at_ns"]) + 10_000_000_000
            manifest_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

            # Direct fast short-circuit must refuse mismatched active_targets
            self.assertIsNone(
                _try_fast_short_circuit_release(stub_ctx, cur_cfg, doc)  # type: ignore[arg-type]
            )

            # Real health_check must report warn (never false ok/fresh)
            hc_bad = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc_bad.status, "warn")

            # Real release must refuse short-circuit, repair active_targets, and restore fresh ok health
            r_fix = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_fix.ok, f"Repair release failed: {r_fix.errors}")
            self.assertEqual(r_fix.active_targets, ("antigravity", "claude"))
            self.assertEqual(
                json.loads(manifest_path.read_text(encoding="utf-8")).get("active_targets"),
                ["antigravity", "claude"],
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput())).status, "ok")
