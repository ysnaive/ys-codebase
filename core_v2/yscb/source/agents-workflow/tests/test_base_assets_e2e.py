"""E2E tests verifying all 18 base skills, 5 standards, 10 templates, 4 hosts, and real-template Plan execution."""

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
    AwListInput,
    AwListOutput,
    CompileCliInput,
    CompileCliOutput,
    ReleaseCliInput,
    TargetMutateInput,
)
from agents_workflow.plan_engine import (
    PlanCheckOutput,
    PlanMutateStepsInput,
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
    def test_all_16_skills_4_hosts_and_compiled_template_plan_e2e(self) -> None:
        compile_ref = TaskRef(TaskId("agents-workflow.compile_cmd"), CompileCliInput, CompileCliOutput)
        list_ref = TaskRef(TaskId("agents-workflow.list_cmd"), AwListInput, AwListOutput)
        set_ref = TaskRef(TaskId("agents-workflow.target_set"), TargetMutateInput, ReleaseReport)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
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
            self.assertEqual(c_out.live_skill_count, 19)

            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            claude_md = (self.sandbox.project_dir / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", agents_md)
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", claude_md)
            self.assertIn(r"/plan \| @plan \| $plan", agents_md)
            self.assertIn(r"/manual-yscb-cli \| @manual-yscb-cli \| $manual-yscb-cli", agents_md)
            self.assertIn("brain/", agents_md)
            self.assertIn("技術／架構調研報告落檔", agents_md)
            self.assertNotIn("standards-docs", agents_md)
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
                "plan.tmpl.md",
                "discuss.tmpl.md",
                "RXX_research_report.tmpl.md",
                "handoff.tmpl.md",
                "revision_log.tmpl.md",
                "roadmap.tmpl.md",
                "todo.tmpl.md",
                "batch_blueprint.tmpl.md",
                "batch_summary.tmpl.md",
                "deferred_issues.tmpl.md",
            ):
                self.assertTrue((pub_tmpl_dir / expected_tmpl).is_file(), f"Missing {expected_tmpl}")

            # Verify aw list skills reports [kind=..., trigger=...] metadata
            sk_list = assert_outcome_ok(self, cli.call(list_ref, AwListInput(category="skills")))
            self.assertTrue(any("plan" in r and "[kind=command, trigger=hybrid]" in r for r in sk_list.items))
            self.assertTrue(any("discuss" in r and "[kind=protocol, trigger=hybrid]" in r for r in sk_list.items))
            self.assertTrue(any("standards-docs" in r and "[kind=standard, trigger=passive]" in r for r in sk_list.items))
            self.assertTrue(any("manual-yscb-cli" in r and "[kind=manual, trigger=passive]" in r for r in sk_list.items))
            self.assertTrue(any("auto" in r and "[kind=command, trigger=explicit]" in r for r in sk_list.items))
            self.assertTrue(any("workflow-research" in r and "[kind=workflow, trigger=hybrid]" in r for r in sk_list.items))
            self.assertTrue(any("workflow-batch" in r and "[kind=workflow, trigger=hybrid]" in r for r in sk_list.items))
            self.assertTrue(any("manual-yscb-dev" in r and "[kind=manual, trigger=passive]" in r for r in sk_list.items))

            for host_dir in (".agents", ".claude", ".opencode"):
                wr_txt = (self.sandbox.project_dir / host_dir / "skills" / "workflow-research" / "SKILL.md").read_text(
                    encoding="utf-8"
                )
                self.assertIn("aw.research", wr_txt)
                self.assertIn("brain/", wr_txt)
                self.assertNotIn("@{slot}", wr_txt)
                self.assertNotIn("@{task}", wr_txt)
                self.assertNotIn("@{skill}", wr_txt)
                wb_txt = (self.sandbox.project_dir / host_dir / "skills" / "workflow-batch" / "SKILL.md").read_text(
                    encoding="utf-8"
                )
                self.assertIn("aw.batch", wb_txt)
                self.assertIn("deferred_issues.md", wb_txt)
                self.assertNotIn("@{task}", wb_txt)
                self.assertNotIn("@{skill}", wb_txt)
                md_txt = (self.sandbox.project_dir / host_dir / "skills" / "manual-yscb-dev" / "SKILL.md").read_text(
                    encoding="utf-8"
                )
                self.assertIn("@build", md_txt)
                self.assertIn("[GATED]", md_txt)
                self.assertNotIn("@{task}", md_txt)
                self.assertNotIn("@{skill}", md_txt)

            ci_txt = (self.sandbox.project_dir / ".agents" / "skills" / "context-init" / "SKILL.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Daemon: offline (on-demand CLI ready)", ci_txt)

            r_noop = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertEqual(r_noop.written, ())

            plan_skill_text = (self.sandbox.project_dir / ".agents" / "skills" / "plan" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("### 標準工作流 (Workflows)", plan_skill_text)
            self.assertIn("`aw.research`", plan_skill_text)
            self.assertIn("`aw.batch`", plan_skill_text)
            self.assertIn("batch_plan.md", plan_skill_text)
            self.assertIn("batch_review.md", plan_skill_text)
            self.assertIn("`aw.sub-plan`", plan_skill_text)
            self.assertIn("`aw.close`", plan_skill_text)

            wf = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.research@sync")))
            wf_batch = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.batch")))
            self.assertEqual([ln.split(" ")[1] for ln in wf_batch.lines], ["aw.batch-plan", "aw.batch-review"])
            auto_skill_text = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("[WAITING_APPROVAL]", auto_skill_text)
            self.assertIn("零偽停靠鐵律", auto_skill_text)
            self.assertIn("aw.batch", auto_skill_text)
            self.assertIn("§4", auto_skill_text)
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf.lines],
                [
                    "aw.research-frame@sync",
                    "aw.research-evidence@sync",
                    "aw.research-analyze@sync",
                    "aw.research-challenge@sync",
                    "aw.research-conclude@sync",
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
                "> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "---\n\n"
                "## 1. 命題拆解與評估判準 (Problem Framing & Criteria)\n\nEvaluate sync latency under 50ms.\n\n"
                "## 2. 現況基線與事實取證 (Baseline Evidence)\n\nMeasured baseline p95 is 18ms.\n\n"
                "## 3. 核心剖析與候選方案權衡 (Options Analysis & Trade-offs)\n\nOption A beats Option B on determinism.\n\n"
                "## 4. 反方壓力測試與風險邊界 (Adversarial Challenge & Risks)\n\nFailure threshold is >10k files.\n\n"
                "## 5. 結論收斂與出口裁決 (Conclusion & Exit Decision)\n\nSelect Option A (Exit 1).\n\n"
                "- [x] 確認開發者對最終調研結論與流轉出口之拍板裁決\n",
                encoding="utf-8",
            )
            c_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertFalse(c_idle.completed, f"Expected IDLE before aw.close, got {c_idle}")
            self.assertEqual(c_idle.plan_state, "IDLE")
            self.assertEqual(len(c_idle.passed_steps), 5)

            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",))))
            c_done = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_done.completed, f"Expected CLOSED after aw.close, got {c_done}")
            self.assertEqual(c_done.plan_state, "CLOSED")
            self.assertEqual(c_done.passed_steps, ("aw.close",))
