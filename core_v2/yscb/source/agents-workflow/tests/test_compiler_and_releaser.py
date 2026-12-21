"""Unit and integration tests for agents-workflow 2.0 macro compiler, 9 gates, releaser, and dev validator."""

from __future__ import annotations

import json

from core.surface.sdk import TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)
from yscb.agents_workflow.sdk import MacroParamSpec, MacroSpec

from agents_workflow.dev_validator import DevCheckValidatorInput, DevCheckValidatorOutput
from agents_workflow.macro_parser import parse_macro_invocations
from agents_workflow.packaging_cli import (
    CompileCliInput,
    CompileCliOutput,
    ReleaseCliInput,
    TargetMutateInput,
)
from agents_workflow.releaser import ReleaseReport


class TestMacroParserLogic(LogicalTestFixture):
    """Pure lexer/parser tests for @{fn}(...), nested spans, standalone swallowing, and error guards."""

    def test_nested_literal_ignore_and_if_branches(self) -> None:
        specs = {
            "ignore": MacroSpec(task=TaskId("agents-workflow.macro_ignore"), kind="span", stage="stage1", parse_inner=False),
            "literal": MacroSpec(task=TaskId("agents-workflow.macro_literal"), kind="span", stage="stage2", parse_inner=False),
            "if": MacroSpec(
                task=TaskId("agents-workflow.macro_if"),
                kind="span",
                stage="stage2",
                parse_inner=True,
                params=(MacroParamSpec("target", "str", False, ""),),
            ),
            "skill": MacroSpec(
                task=TaskId("agents-workflow.macro_skill"),
                kind="call",
                stage="stage2",
                params=(MacroParamSpec("id", "str", True),),
            ),
        }
        src = (
            "# Title\n"
            "@{ignore.begin}()\n"
            "hidden note\n"
            "@{ignore.end}()\n"
            "@{literal.begin}()\n"
            "nested @{literal.begin}()@{skill}(\"auto\")@{literal.end}()\n"
            "@{literal.end}()\n"
            "@{if.begin}(target=\"claude\")\n"
            "A\n"
            "@{if.elif}(target=\"codex\")\n"
            "B\n"
            "@{if.else}()\n"
            "C\n"
            "@{if.end}()\n"
        )
        s1_invs, s1_diags = parse_macro_invocations(src, specs, stage="stage1")
        self.assertEqual(s1_diags, ())
        self.assertEqual([i.macro_name for i in s1_invs], ["ignore"])
        self.assertTrue(s1_invs[0].is_standalone)

        s2_invs, s2_diags = parse_macro_invocations(src, specs, stage="stage2")
        self.assertEqual(s2_diags, ())
        self.assertEqual([i.macro_name for i in s2_invs], ["literal", "if"])
        self.assertIn("@{literal.begin}()@{skill}(\"auto\")@{literal.end}()", s2_invs[0].branches[0].raw_body)
        self.assertEqual([b.clause for b in s2_invs[1].branches], ["begin", "elif", "else"])
        self.assertEqual(s2_invs[1].branches[1].raw_body, "B\n")

    def test_parser_rejects_missing_parens_unclosed_and_type_mismatch(self) -> None:
        specs = {
            "skill": MacroSpec(
                task=TaskId("agents-workflow.macro_skill"),
                kind="call",
                stage="stage2",
                params=(MacroParamSpec("id", "str", True),),
            ),
            "if": MacroSpec(task=TaskId("agents-workflow.macro_if"), kind="span", stage="stage2", parse_inner=True),
        }
        _invs, diags1 = parse_macro_invocations("bad @{skill} bare", specs, stage="stage2")
        self.assertTrue(any("parentheses" in d.message for d in diags1))
        _invs2, diags2 = parse_macro_invocations("@{skill}(123)", specs, stage="stage2")
        self.assertTrue(any("expects str" in d.message for d in diags2))
        _invs3, diags3 = parse_macro_invocations("@{if.begin}()\nbody", specs, stage="stage2")
        self.assertTrue(any("Unclosed span" in d.message for d in diags3))
        _invs4, diags4 = parse_macro_invocations("@{if.else}()", specs, stage="stage2")
        self.assertTrue(any("without a matching" in d.message for d in diags4))


class TestCompilerReleaserAndValidator(WorkspaceTestFixture):
    """End-to-end sandbox tests for 2-stage compilation, multi-host release, soft-unmerge, and gates."""

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_multi_target_release_affix_soft_unmerge_and_gitignore(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "demo-skill"
        (skill_dir / "references").mkdir(parents=True, exist_ok=True)
        (skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: demo-skill\n"
            "description: Demo workflow skill.\n"
            "@{if.begin}(target=\"claude\")\n"
            "context: fork\n"
            "@{if.end}()\n"
            "---\n"
            "# Demo (`@{skill}(\"demo-skill\")`)\n"
            "Read [guide](./references/guide.md) using `@{locale}(\"agent_tool.view_file\")`.\n"
            "Run `python @{path}(\"skill://demo-skill/scripts/check.py\")`.\n"
            "Spec: `@{path}(\"standard://AgentsStandards.md\")`.\n",
            encoding="utf-8",
        )
        (skill_dir / "references" / "guide.md").write_text("# Guide\nHello.\n", encoding="utf-8")
        (skill_dir / "references" / "pruned.md").write_text(
            "@{if.begin}(config=\"agents-workflow:enable_entry_projection\", value=false)\n"
            "Never materialized\n"
            "@{if.end}()\n",
            encoding="utf-8",
        )
        (skill_dir / "scripts" / "check.py").write_text("@dataclass\nclass X: pass\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps(
                {
                    "skills": {"demo-skill": {"source": "config://agents-workflow/skills/demo-skill"}},
                    "inserts": [
                        {
                            "token": "AGENTS_SKILL_ROUTING",
                            "mode": "below",
                            "const": "| **Demo** | `@{skill}(\"demo-skill\")` |",
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.set_module_config(
            "agents-workflow",
            {"release_targets": ["antigravity"], "skill_prefix": "yscb"},
            local=False,
        )

        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        release_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        add_ref = TaskRef(TaskId("agents-workflow.target_add"), TargetMutateInput, ReleaseReport)
        rem_ref = TaskRef(TaskId("agents-workflow.target_remove"), TargetMutateInput, ReleaseReport)
        set_ref = TaskRef(TaskId("agents-workflow.target_set"), TargetMutateInput, ReleaseReport)

        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertTrue(c_out.ok, f"Compile errors: {c_out.errors}")

            r_out = assert_outcome_ok(self, cli.call(release_ref, ReleaseCliInput()))
            self.assertTrue(r_out.ok, f"Release errors: {r_out.errors}")

            ag_skill = self.sandbox.project_dir / ".agents" / "skills" / "yscb-demo-skill" / "SKILL.md"
            self.assertTrue(ag_skill.is_file())
            ag_txt = ag_skill.read_text(encoding="utf-8")
            self.assertIn("name: yscb-demo-skill\n", ag_txt)
            self.assertNotIn("context: fork", ag_txt)
            self.assertIn("`/yscb-demo-skill`", ag_txt)
            self.assertFalse((ag_skill.parent / "references" / "pruned.md").exists())
            self.assertIn("@dataclass", (ag_skill.parent / "scripts" / "check.py").read_text(encoding="utf-8"))

            gi_txt = (self.sandbox.project_dir / ".gitignore").read_text(encoding="utf-8")
            self.assertIn("/.agents/skills/yscb-demo-skill/", gi_txt)
            self.assertNotIn("\n/.agents/skills/\n", gi_txt)

            assert_outcome_ok(self, cli.call(add_ref, TargetMutateInput(targets=("claude",))))
            cl_skill = self.sandbox.project_dir / ".claude" / "skills" / "yscb-demo-skill" / "SKILL.md"
            self.assertIn("context: fork", cl_skill.read_text(encoding="utf-8"))
            cl_entry = self.sandbox.project_dir / "CLAUDE.md"
            cl_entry.write_text(cl_entry.read_text(encoding="utf-8") + "\n## Local Hand Notes\nKeep me.\n", encoding="utf-8")

            assert_outcome_ok(self, cli.call(rem_ref, TargetMutateInput(targets=("claude",))))
            self.assertFalse(cl_skill.exists())
            rem_cl = cl_entry.read_text(encoding="utf-8")
            self.assertNotIn("YSCB_AGENTS BEGIN", rem_cl)
            self.assertIn("## Local Hand Notes", rem_cl)

            assert_outcome_ok(self, cli.call(set_ref, TargetMutateInput(targets=("antigravity", "opencode", "codex"))))
            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(r"/yscb-demo-skill \| @yscb-demo-skill \| $yscb-demo-skill", agents_md)
            shared_skill = (self.sandbox.project_dir / ".agents" / "skills" / "yscb-demo-skill" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("/yscb-demo-skill | $yscb-demo-skill", shared_skill)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_compile_gates_reject_bad_config_and_warn_orphan_ref(self) -> None:
        cfg_aw = self.sandbox.yscb_root / "config" / "agents-workflow"
        skill_dir = cfg_aw / "skills" / "bad-skill"
        (skill_dir / "references").mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: bad-skill\ndescription: Bad config test.\n---\n"
            "@{if.begin}(config=\"missing_prefix\")\nX\n@{if.end}()\n",
            encoding="utf-8",
        )
        (skill_dir / "references" / "orphan.md").write_text("# Orphan\n", encoding="utf-8")
        (cfg_aw / "contribute.json").write_text(
            json.dumps({"skills": {"bad-skill": {"source": "config://agents-workflow/skills/bad-skill"}}}),
            encoding="utf-8",
        )
        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        with self.client() as cli:
            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertFalse(c_out.ok)
            self.assertTrue(any("<module>:<dotted.key>" in e for e in c_out.errors))
            self.assertTrue(any("orphan.md" in w for w in c_out.warnings))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_validator_reports_warn_orphan_and_fail_unknown_task(self) -> None:
        mod_dir = self.create_mock_source_module("donor_mod")
        sk_dir = mod_dir / "assets" / "skills" / "donor-skill"
        (sk_dir / "references").mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: donor-skill\ndescription: Donor skill.\n---\n# Donor\n",
            encoding="utf-8",
        )
        (sk_dir / "references" / "unused_note.md").write_text("# Unused\n", encoding="utf-8")
        (mod_dir / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_dir / "contributes" / "agents-workflow.json").write_text(
            json.dumps(
                {
                    "skills": {"donor-skill": {"source": "module.source://donor_mod/assets/skills/donor-skill"}},
                    "actions": {
                        "donor.step": {
                            "gates": ["donor_mod.nonexistent_gate"],
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        val_ref = TaskRef(
            TaskId("agents-workflow.validate_module_contributes"),
            DevCheckValidatorInput,
            DevCheckValidatorOutput,
        )
        with self.client() as cli:
            v_out = assert_outcome_ok(
                self,
                cli.call(
                    val_ref,
                    DevCheckValidatorInput(
                        module_id="donor_mod",
                        source_root_uri="module.source://donor_mod",
                        contributes_targets=("agents-workflow",),
                    ),
                ),
            )
            self.assertTrue(
                any(f.rule_id == "AW_ORPHAN_REFERENCE" and f.severity == "WARN" for f in v_out.findings),
                f"Expected WARN AW_ORPHAN_REFERENCE, got {v_out.findings}",
            )
            self.assertTrue(
                any(f.rule_id == "AW_UNKNOWN_TASK" and f.severity == "FAIL" for f in v_out.findings),
                f"Expected FAIL AW_UNKNOWN_TASK, got {v_out.findings}",
            )
