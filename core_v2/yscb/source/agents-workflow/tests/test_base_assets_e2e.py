"""E2E tests verifying all 18 base skills, 5 standards, 7 templates, 4 hosts, and real-template Plan execution."""

from __future__ import annotations

from core.surface.sdk import TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)

from agents_workflow.packaging_cli import (
    CompileCliInput,
    CompileCliOutput,
    ReleaseCliInput,
    TargetMutateInput,
)
from agents_workflow.plan_engine import (
    PlanCheckOutput,
    PlanMutationOutput,
    PlanNewInput,
    PlanSelectorInput,
    WorkflowInspectOutput,
    WorkflowShowInput,
)
from agents_workflow.releaser import ReleaseReport


class TestBaseAssetsAndMultiHostE2E(WorkspaceTestFixture):
    """Verify full base asset compilation across 4 hosts and Plan execution against compiled templates."""

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_all_18_skills_4_hosts_and_compiled_template_plan_e2e(self) -> None:
        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        set_ref = TaskRef(TaskId("agents-workflow.target_set"), TargetMutateInput, ReleaseReport)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        wfs_ref = TaskRef(TaskId("agents-workflow.workflow_show"), WorkflowShowInput, WorkflowInspectOutput)

        with self.client() as cli:
            r_all = assert_outcome_ok(
                self,
                cli.call(set_ref, TargetMutateInput(targets=("antigravity", "claude", "opencode", "codex"))),
            )
            self.assertTrue(r_all.ok, f"Release errors: {r_all.errors}")
            self.assertEqual(r_all.warnings, (), f"Unexpected orphan/compile warnings: {r_all.warnings}")

            c_out = assert_outcome_ok(self, cli.call(compile_ref, CompileCliInput()))
            self.assertTrue(c_out.ok, f"Compile errors: {c_out.errors}")
            self.assertEqual(c_out.warnings, (), f"Unexpected compile warnings: {c_out.warnings}")
            self.assertEqual(c_out.live_skill_count, 18)

            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            claude_md = (self.sandbox.project_dir / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", agents_md)
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", claude_md)
            self.assertIn(r"/workflow-sop \| @workflow-sop \| $workflow-sop", agents_md)
            self.assertNotIn("CHANGELOG.md", agents_md)
            for legacy in ("__@{", "__${", "__#{", "__%{"):
                self.assertNotIn(legacy, agents_md)
                self.assertNotIn(legacy, claude_md)

            pub_std = (
                self.sandbox.yscb_root
                / "storage.local"
                / "agents-workflow"
                / "published"
                / "standards"
                / "YscbSkillDesignToolStandards.md"
            )
            std_txt = pub_std.read_text(encoding="utf-8")
            self.assertIn("@{fn}(args...)", std_txt)
            self.assertNotIn("Maintainer Note", std_txt)

            blind_txt = (pub_std.parent / "BlindSubagentStandards.md").read_text(encoding="utf-8")
            self.assertIn("派發契約", blind_txt)
            self.assertIn("盲眼隔離紀律", blind_txt)

            pub_tmpl_dir = pub_std.parent.parent / "templates"
            for expected_tmpl in (
                "changelog.tmpl.md",
                "discuss.tmpl.md",
                "RXX_research_report.tmpl.md",
                "handoff.tmpl.md",
                "revision_log.tmpl.md",
                "roadmap.tmpl.md",
                "todo.tmpl.md",
            ):
                self.assertTrue((pub_tmpl_dir / expected_tmpl).is_file(), f"Missing {expected_tmpl}")

            r_noop = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertEqual(r_noop.written, ())

            wf = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.research@sync")))
            auto_skill_text = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("[WAITING_APPROVAL]", auto_skill_text)
            self.assertIn("嚴禁於測試／建置仍有錯誤或未執行 `plan check` 時自創", auto_skill_text)
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf.lines],
                [
                    "aw.research_frame@sync",
                    "aw.research_evidence@sync",
                    "aw.research_analyze@sync",
                    "aw.research_challenge@sync",
                    "aw.research_conclude@sync",
                ],
            )

            created = assert_outcome_ok(
                self,
                cli.call(new_ref, PlanNewInput(slug="sync_eval", steps=("aw.research@sync",))),
            )
            pdir = self.sandbox.project_dir / "plans" / created.plan_rel
            r_file = pdir / "R01_sync.md"
            self.assertTrue(r_file.is_file())
            r_file.write_text(
                "# 深度技術與方案調研報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-21  \n"
                "> **狀態帳本**：[changelog.md](./changelog.md)  \n\n"
                "---\n\n"
                "## 1. 命題拆解與評估判準 (Problem Framing & Criteria)\n\nEvaluate sync latency under 50ms.\n\n"
                "## 2. 現況基線與事實取證 (Baseline Evidence)\n\nMeasured baseline p95 is 18ms.\n\n"
                "## 3. 核心剖析與候選方案權衡 (Options Analysis & Trade-offs)\n\nOption A beats Option B on determinism.\n\n"
                "## 4. 反方壓力測試與風險邊界 (Adversarial Challenge & Risks)\n\nFailure threshold is >10k files.\n\n"
                "## 5. 結論收斂與出口裁決 (Conclusion & Exit Decision)\n\nSelect Option A (Exit 1).\n\n"
                "- [x] 確認開發者對最終調研結論與流轉出口之拍板裁決\n",
                encoding="utf-8",
            )
            c_done = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_done.completed, f"Expected completed, got {c_done}")
            self.assertEqual(len(c_done.passed_steps), 5)
