"""Workspace integration tests for agents-workflow 2.0 releaser short-circuit, auto-locale, autonum, and target projection."""

from __future__ import annotations

import json

from core.surface.sdk import Empty, TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    e2e_test,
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
)


class TestReleaserAndLocaleIntegration(WorkspaceTestFixture):
    """Workspace integration tests for releaser freshness, validation cache, auto-locale, autonum, and projection."""

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_source_fingerprint_short_circuit_and_self_heal(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "fast-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_src = skill_dir / "SKILL.md"
        skill_src.write_text(
            "---\nname: fast-skill\ndescription: Fast fingerprint skill.\n---\n# Fast v1\n"
            "@{if.begin}(config=\"ast:auto_sync_max_dirty_files\", value=25)\nDefaultDirtyLimit\n@{if.else}()\nCustomDirtyLimit\n@{if.end}()\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"fast-skill": {"source": "config://agents-workflow/skills/fast-skill"}}}),
            encoding="utf-8",
        )
        self.set_module_config("ast", {"auto_sync_max_dirty_files": 25}, local=False)
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        manifest_path = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "release_manifest.json"
        out_skill = self.sandbox.project_dir / ".agents" / "skills" / "fast-skill" / "SKILL.md"

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release 1 errors: {r1.errors}")
            self.assertTrue(len(r1.written) > 0)
            self.assertTrue(out_skill.is_file())
            manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertTrue(bool(manifest_doc.get("source_fingerprint")))
            self.assertIn("ast", manifest_doc.get("config_fingerprints", {}))
            m1_stat = manifest_path.stat()

            # 2nd run with unchanged sources & outputs short-circuits with zero writes and no manifest rewrite
            r2 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2.ok)
            self.assertEqual(r2.written, ())
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r2.unchanged)
            self.assertEqual(manifest_path.stat().st_mtime_ns, m1_stat.st_mtime_ns)

            # Cross-module config.local:// override invalidates short-circuit and recompiles
            self.assertIn("DefaultDirtyLimit", out_skill.read_text(encoding="utf-8"))
            self.set_module_config("ast", {"auto_sync_max_dirty_files": 50}, local=True)
            r2b = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2b.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r2b.written)
            self.assertIn("CustomDirtyLimit", out_skill.read_text(encoding="utf-8"))

            # Deleting an output file bypasses short-circuit and self-heals immediately
            out_skill.chmod(0o644)
            out_skill.unlink()
            r3 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r3.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r3.written)
            self.assertTrue(out_skill.is_file())

            # Tampering a Tier-2 output file with same byte length bypasses short-circuit and self-heals
            orig_out = out_skill.read_text(encoding="utf-8")
            tampered_out = orig_out.replace("Fast v1", "HACK XX")
            self.assertEqual(len(tampered_out.encode("utf-8")), len(orig_out.encode("utf-8")))
            out_skill.chmod(0o644)
            out_skill.write_text(tampered_out, encoding="utf-8")
            r4 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r4.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r4.written)
            self.assertIn("# Fast v1", out_skill.read_text(encoding="utf-8"))

            # Modifying source file (same byte length) invalidates source fingerprint and recompiles
            skill_src.write_text(
                "---\nname: fast-skill\ndescription: Fast fingerprint skill.\n---\n# Fast v2\n",
                encoding="utf-8",
            )
            r5 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r5.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r5.written)
            self.assertIn("# Fast v2", out_skill.read_text(encoding="utf-8"))

            # --force always bypasses short-circuit and rewrites all outputs
            r6 = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=True)))
            self.assertTrue(r6.ok)
            self.assertIn("project://.agents/skills/fast-skill/SKILL.md", r6.written)
            self.assertEqual(r6.unchanged, ())

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_diagnostics_only_validation_disk_cache_and_isolation(self) -> None:
        """W12-P1: diagnostics_only disk cache persists and never poisons full compile/release artifacts."""
        from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
        from core.surface.sdk import TaskRef
        from core.surface.sdk.advanced import TaskId
        from dev.testing import assert_outcome_ok

        aw_mod = self.sandbox.yscb_root / ".modules" / "agents-workflow"
        aw_src = self.sandbox.yscb_root / "source" / "agents-workflow"
        if not aw_src.exists():
            import shutil
            shutil.copytree(aw_mod, aw_src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        val_cache = self.sandbox.yscb_root / ".cache" / "agents-workflow" / "compile_validation_cache.json"

        with self.client() as cli:
            v1 = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="agents-workflow",
                        source_root_uri="module.source://agents-workflow",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertEqual([f for f in v1.findings if f.severity == "FAIL"], [])
            self.assertTrue(val_cache.is_file(), "Expected compile_validation_cache.json to be persisted")
            cache_doc = json.loads(val_cache.read_text(encoding="utf-8"))
            self.assertEqual(cache_doc.get("schema_version"), 2)
            self.assertTrue(bool(cache_doc.get("entries")))
            first_entry = next(iter(cache_doc["entries"].values()))
            self.assertGreater(first_entry.get("written_at_ns", 0), 0)
            self.assertIn("file_hashes", first_entry)

            # Subsequent full release in same session must NEVER hit empty-artifacts diagnostics_only entry
            rel = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput(force=True)))
            self.assertTrue(rel.ok, f"Release failed after validation cache write: {rel.errors}")
            self.assertTrue(len(rel.written) > 0, "Full release must emit real artifacts, not empty diagnostics_only bundle")

            # Second validation call hits warm validation cache with identical clean findings
            v2 = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="agents-workflow",
                        source_root_uri="module.source://agents-workflow",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertEqual([f for f in v2.findings if f.severity == "FAIL"], [])

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_auto_sync_freshness_health_check_and_mismatched_markers(self) -> None:
        """Verify AwConfig.auto_sync, check_release_freshness, health_check probe, and _inject_managed_block mismatch."""
        from core.surface.sdk import HealthCheckInput, HealthCheckResult, YscbError
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.releaser import _inject_managed_block

        self.assertTrue(AwConfig().auto_sync)
        with self.assertRaises(YscbError):
            _inject_managed_block("<!-- === YSCB_AGENTS BEGIN === -->\norphan\n", "body", "YSCB_AGENTS")

        hc_ref = TaskRef(TaskId("agents-workflow.health_check"), HealthCheckInput, HealthCheckResult)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        with self.client() as cli:
            # Before first release: health_check is read-only and reports warn (missing)
            hc1 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc1.status, "warn")
            self.assertEqual(len(hc1.items), 1)
            self.assertEqual(hc1.items[0].severity, "warn")
            self.assertIn("missing", hc1.items[0].message)
            self.assertFalse((self.sandbox.project_dir / "AGENTS.md").exists())

            # After release: health_check reports ok (fresh)
            rel_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(rel_out.ok)
            hc2 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc2.status, "ok")

            # After corrupting last_release_status cache: health_check reports error
            status_file = self.sandbox.yscb_root / ".cache" / "agents-workflow" / "last_release_status.json"
            status_file.write_text(json.dumps({"ok": False, "errors": ["synthetic failure"]}), encoding="utf-8")
            hc3 = assert_outcome_ok(self, cli.call(hc_ref, HealthCheckInput()))
            self.assertEqual(hc3.status, "error")
            self.assertIn("synthetic failure", hc3.items[0].message)

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_auto_locale_templates_fallback_agents_lang_and_cache_invalidation(self) -> None:
        """Verify auto->core.locale inheritance, templates/{lang} + en + flat compat, AGENTS.md lang, and cache invalidation."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        tmpl_root = cfg_aw / "templates"
        (tmpl_root / "en").mkdir(parents=True, exist_ok=True)
        (tmpl_root / "zh-TW").mkdir(parents=True, exist_ok=True)
        (tmpl_root / "en" / "dual.tmpl.md").write_text("# Dual EN\n\n## 1. Scope\n\nEN body.\n", encoding="utf-8")
        (tmpl_root / "zh-TW" / "dual.tmpl.md").write_text("# Dual ZH-TW\n\n## 1. 範疇\n\nZH-TW body.\n", encoding="utf-8")
        (tmpl_root / "en" / "en_only.tmpl.md").write_text("# EN Only\n\n## 1. Summary\n\nFallback EN.\n", encoding="utf-8")
        (tmpl_root / "flat_legacy.tmpl.md").write_text("# Flat Legacy\n\n## 1. Body\n\nFlat body.\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "templates": {
                        "dual": {"source": "config://agents-workflow/templates/{lang}/dual.tmpl.md"},
                        "en_only": {"source": "config://agents-workflow/templates/en/en_only.tmpl.md"},
                        "flat_legacy": {"source": "config://agents-workflow/templates/flat_legacy.tmpl.md"},
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        core_cfg_path = self.sandbox.yscb_root / "config" / "core" / "config.project.json"
        core_cfg_doc = json.loads(core_cfg_path.read_text(encoding="utf-8")) if core_cfg_path.is_file() else {}
        core_cfg_doc["locale"] = ["zh-TW", "en"]
        core_cfg_path.write_text(json.dumps(core_cfg_doc, indent=2), encoding="utf-8")
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"], "language": "auto"}, local=False)

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        pub_tmpls = self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "published" / "templates"
        agents_md = self.sandbox.project_dir / "AGENTS.md"

        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release 1 errors: {r1.errors}")
            ag_txt = agents_md.read_text(encoding="utf-8")
            self.assertIn("Traditional Chinese (繁體中文; do not mix Simplified Chinese)", ag_txt)
            self.assertIn("`zh-TW`", ag_txt)
            self.assertIn("ZH-TW body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Fallback EN.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Flat body.", (pub_tmpls / "flat_legacy.tmpl.md").read_text(encoding="utf-8"))

            # Unchanged release short-circuits
            r_noop = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r_noop.ok)
            self.assertEqual(r_noop.written, ())

            # Changing core.locale invalidates short-circuit and switches AGENTS.md + templates to en
            self.set_module_config("core", {"locale": ["en"]}, local=True)
            r2 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r2.ok, f"Release 2 errors: {r2.errors}")
            self.assertIn("project://AGENTS.md", r2.written)
            self.assertIn("**English**", agents_md.read_text(encoding="utf-8"))
            self.assertIn("`en`", agents_md.read_text(encoding="utf-8"))
            self.assertIn("EN body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))

            # Explicit aw.language override takes precedence over core.locale
            self.set_module_config("agents-workflow", {"language": "zh-TW"}, local=True)
            r3 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r3.ok, f"Release 3 errors: {r3.errors}")
            self.assertIn("ZH-TW body.", (pub_tmpls / "dual.tmpl.md").read_text(encoding="utf-8"))
            self.assertIn("Fallback EN.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))

            # Creating higher-priority zh-TW/en_only.tmpl.md invalidates short-circuit and overrides en fallback
            (tmpl_root / "zh-TW" / "en_only.tmpl.md").write_text("# ZH-TW Override\n\n## 1. 摘要\n\nNew ZH-TW.\n", encoding="utf-8")
            r4 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput(force=False)))
            self.assertTrue(r4.ok, f"Release 4 errors: {r4.errors}")
            self.assertIn("New ZH-TW.", (pub_tmpls / "en_only.tmpl.md").read_text(encoding="utf-8"))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_autonum_post_if_pruning_per_target_literal_and_invalid_style(self) -> None:
        """Verify @{num}() runs after @{if} pruning with per-target counters, literal protection, and error diagnostics."""
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "num-demo"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(
            "---\n"
            "name: num-demo\n"
            "description: Auto-numbering verification skill.\n"
            "---\n"
            "# AutoNum Demo\n\n"
            "## @{num}() Intro\n"
            "### @{num}() Sub A\n"
            "@{if.begin}(module=\"nonexistent_mod_xyz\")\n"
            "## @{num}() Pruned Module Section\n"
            "@{if.end}()\n"
            "@{if.begin}(target=\"claude\")\n"
            "## @{num}() Claude Exclusive\n"
            "@{if.end}()\n"
            "## @{num}() Closing\n"
            "- @{num}(group=\"steps\", style=\"circled\") First\n"
            "- @{num}(group=\"steps\", style=\"circled\") Second\n"
            "- @{num}(group=\"rom\", style=\"roman\") One\n"
            "- @{num}(group=\"rom\", style=\"roman\") Two\n"
            "@{literal.begin}()\n"
            "## @{num}() Literal Example\n"
            "@{literal.end}()\n"
            "<!-- ## @{num}() Commented Out -->\n",
            encoding="utf-8",
        )
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"num-demo": {"source": "config://agents-workflow/skills/num-demo"}}}, indent=2),
            encoding="utf-8",
        )
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "claude"]}, local=False)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        cmp_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)

        with self.client() as cli:
            r_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")

            ag_txt = (self.sandbox.project_dir / ".agents" / "skills" / "num-demo" / "SKILL.md").read_text(encoding="utf-8")
            cl_txt = (self.sandbox.project_dir / ".claude" / "skills" / "num-demo" / "SKILL.md").read_text(encoding="utf-8")

            # Antigravity pruned both nonexistent_mod_xyz and target="claude": 1., 1.1, 2. (zero gap)
            self.assertIn("## 1. Intro", ag_txt)
            self.assertIn("### 1.1 Sub A", ag_txt)
            self.assertNotIn("Claude Exclusive", ag_txt)
            self.assertIn("## 2. Closing", ag_txt)
            self.assertIn("- ① First\n- ② Second", ag_txt)
            self.assertIn("- i One\n- ii Two", ag_txt)
            self.assertIn("## @{num}() Literal Example", ag_txt)
            self.assertIn("<!-- ## @{num}() Commented Out -->", ag_txt)

            # Claude kept target="claude" with independent counters: 1., 1.1, 2., 3. (zero gap)
            self.assertIn("## 1. Intro", cl_txt)
            self.assertIn("### 1.1 Sub A", cl_txt)
            self.assertIn("## 2. Claude Exclusive", cl_txt)
            self.assertIn("## 3. Closing", cl_txt)
            self.assertIn("## @{num}() Literal Example", cl_txt)

            # Negative path: unknown style triggers clean compile ERROR diagnostic
            skill_md.write_text(
                "---\nname: num-demo\ndescription: Bad style test.\n---\n## @{num}(style=\"bad_style\") Fail\n",
                encoding="utf-8",
            )
            c_bad = assert_outcome_ok(self, cli.call(cmp_ref, CompileCliInput()))
            self.assertFalse(c_bad.ok)
            self.assertTrue(any("bad_style" in err for err in c_bad.errors), f"Unexpected errors: {c_bad.errors}")

    @test_timeout(90_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_disable_model_invocation_projection_and_shared_dir_guard(self) -> None:
        """Verify target-aware disable-model-invocation injection for B-Strict explicit skills and shared-dir guard."""
        from agents_workflow.frontmatter import parse_frontmatter

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)

        # 1. Disjoint skills dirs: claude (supported) vs codex (unsupported)
        self.set_module_config("agents-workflow", {"release_targets": ["claude", "codex"]}, local=False)
        with self.client() as cli:
            r1 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r1.ok, f"Release errors: {r1.errors}")

            cl_auto = parse_frontmatter(
                (self.sandbox.project_dir / ".claude" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            )
            cx_auto = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            )
            cl_pause = parse_frontmatter(
                (self.sandbox.project_dir / ".claude" / "skills" / "pause" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertIs(cl_auto.fields.get("disable-model-invocation"), True)
            self.assertNotIn("disable-model-invocation", cx_auto.fields)
            self.assertNotIn("disable-model-invocation", cl_pause.fields)

        # 2. Shared skills dir: antigravity (supported) + codex (unsupported) -> conservative omit
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity", "codex"]}, local=False)
        with self.client() as cli:
            r2 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r2.ok, f"Release errors: {r2.errors}")
            shared_audit = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "skill-audit" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertNotIn("disable-model-invocation", shared_audit.fields)

        # 3. Single supported target: antigravity -> injects disable-model-invocation: true on B-Strict only
        self.set_module_config("agents-workflow", {"release_targets": ["antigravity"]}, local=False)
        with self.client() as cli:
            r3 = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(r3.ok, f"Release errors: {r3.errors}")
            ag_audit = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "skill-audit" / "SKILL.md").read_text(encoding="utf-8")
            )
            ag_pause = parse_frontmatter(
                (self.sandbox.project_dir / ".agents" / "skills" / "pause" / "SKILL.md").read_text(encoding="utf-8")
            )
            self.assertIs(ag_audit.fields.get("disable-model-invocation"), True)
            self.assertNotIn("disable-model-invocation", ag_pause.fields)
