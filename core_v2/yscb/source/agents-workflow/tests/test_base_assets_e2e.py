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
            self.assertGreaterEqual(c_out.live_skill_count, 18)

            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            claude_md = (self.sandbox.project_dir / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", agents_md)
            self.assertIn("<!-- === YSCB_AGENTS BEGIN === -->", claude_md)
            self.assertIn(r"/plan \| @plan \| $plan", agents_md)
            self.assertIn(r"/manual-yscb-cli \| @manual-yscb-cli \| $manual-yscb-cli", agents_md)
            self.assertNotIn("standards-docs", agents_md)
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

            blind_std = pub_std.parent / "BlindSubagentStandards.md"
            self.assertTrue(blind_std.is_file())
            self.assertNotIn("@{slot}", blind_std.read_text(encoding="utf-8"))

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
            self.assertTrue(any("skill-audit" in r and "[kind=meta, trigger=explicit]" in r for r in sk_list.items))
            self.assertTrue(any("manual-yscb-dev" in r and "[kind=manual, trigger=passive]" in r for r in sk_list.items))

            for host_dir in (".agents", ".claude", ".opencode"):
                for sk_name in ("workflow-research", "workflow-batch", "skill-audit", "manual-yscb-dev", "context-init"):
                    sk_txt = (self.sandbox.project_dir / host_dir / "skills" / sk_name / "SKILL.md").read_text(
                        encoding="utf-8"
                    )
                    self.assertNotIn("@{slot}(", sk_txt)
                    self.assertNotIn("@{task}(", sk_txt)
                    self.assertNotIn("@{skill}(", sk_txt)

            r_noop = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertEqual(r_noop.written, ())

            plan_skill_text = (self.sandbox.project_dir / ".agents" / "skills" / "plan" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("workflow-catalog.md", plan_skill_text)
            self.assertIn("aw.close", plan_skill_text)
            self.assertNotIn("@{slot}", plan_skill_text)
            self.assertNotIn("@{task}", plan_skill_text)
            plan_catalog_text = (
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "workflow-catalog.md"
            ).read_text(encoding="utf-8")
            self.assertIn("`aw.research`", plan_catalog_text)
            self.assertIn("`aw.batch`", plan_catalog_text)
            self.assertIn("`aw.sub-plan`", plan_catalog_text)

            wf = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.research@sync")))
            wf_batch = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.batch")))
            self.assertEqual([ln.split(" ")[1] for ln in wf_batch.lines], ["aw.batch-plan", "aw.batch-review"])
            auto_skill_text = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("[WAITING_APPROVAL]", auto_skill_text)
            self.assertIn("aw.batch", auto_skill_text)
            self.assertNotIn("@{slot}", auto_skill_text)
            self.assertNotIn("@{task}", auto_skill_text)
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf.lines],
                [
                    "aw.research-frame@sync",
                    "aw.research-scout@sync",
                    "aw.research-dive@sync",
                    "aw.research-verify@sync",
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
            # 1) Fill §1 -> passes frame, stops at scout (prior_state='pending' checkpoint)
            r_file.write_text(
                "# 專題調研與分析報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-23  \n"
                "> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "---\n\n"
                "## 1. 背景與調研目標 (Background & Objectives)\n\nEvaluate sync latency under 50ms.\n\n"
                "## 2. 核心分析與實證評估 (Core Analysis & Evaluation)\n\n[待填寫]\n\n"
                "## 3. 結論與後續建議 (Conclusion & Next Steps)\n\n[待填寫]\n\n"
                "- [ ] 確認開發者對調研結論與後續方向之拍板\n",
                encoding="utf-8",
            )
            c_scout = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_scout.passed_steps, ("aw.research-frame@sync",))
            self.assertEqual(c_scout.frontier_step, "aw.research-scout@sync")
            self.assertEqual(c_scout.verdict, "NOT_STARTED")
            self.assertTrue(any(i.category == "RESEARCH_CHECKPOINT" for i in c_scout.issues))

            # 2) Finish wide scout -> passes scout, stops at dive checkpoint
            c_dive = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_dive.passed_steps, ("aw.research-scout@sync",))
            self.assertEqual(c_dive.frontier_step, "aw.research-dive@sync")
            self.assertEqual(c_dive.verdict, "NOT_STARTED")

            # 3) Write free-form §2 -> passes dive, stops at verify checkpoint
            r_file.write_text(
                "# 專題調研與分析報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-23  \n"
                "> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "---\n\n"
                "## 1. 背景與調研目標 (Background & Objectives)\n\nEvaluate sync latency under 50ms.\n\n"
                "## 2. 核心分析與實證評估 (Core Analysis & Evaluation)\n\nMeasured baseline p95 is 18ms across 3 mature patterns.\n\n"
                "## 3. 結論與後續建議 (Conclusion & Next Steps)\n\n[待填寫]\n\n"
                "- [ ] 確認開發者對調研結論與後續方向之拍板\n",
                encoding="utf-8",
            )
            c_verify = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_verify.passed_steps, ("aw.research-dive@sync",))
            self.assertEqual(c_verify.frontier_step, "aw.research-verify@sync")
            self.assertEqual(c_verify.verdict, "NOT_STARTED")

            # 4) Complete reverse rebuttal & fill §3 (unchecked) -> passes verify, holds at conclude WAITING_APPROVAL
            r_file.write_text(
                "# 專題調研與分析報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-23  \n"
                "> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "---\n\n"
                "## 1. 背景與調研目標 (Background & Objectives)\n\nEvaluate sync latency under 50ms.\n\n"
                "## 2. 核心分析與實證評估 (Core Analysis & Evaluation)\n\nMeasured baseline p95 is 18ms across 3 mature patterns.\n\n"
                "## 3. 結論與後續建議 (Conclusion & Next Steps)\n\nAdopt deterministic incremental sync.\n\n"
                "- [ ] 確認開發者對調研結論與後續方向之拍板\n",
                encoding="utf-8",
            )
            c_wait = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_wait.passed_steps, ("aw.research-verify@sync",))
            self.assertEqual(c_wait.frontier_step, "aw.research-conclude@sync")
            self.assertEqual(c_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait.status_label, "WAITING_APPROVAL")

            # 5) Check off §3 -> passes conclude -> IDLE -> aw.close -> CLOSED
            r_file.write_text(r_file.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            c_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertFalse(c_idle.completed, f"Expected IDLE before aw.close, got {c_idle}")
            self.assertEqual(c_idle.plan_state, "IDLE")
            self.assertEqual(c_idle.passed_steps, ("aw.research-conclude@sync",))

            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",))))
            c_done = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_done.completed, f"Expected CLOSED after aw.close, got {c_done}")
            self.assertEqual(c_done.plan_state, "CLOSED")
            self.assertEqual(c_done.passed_steps, ("aw.close",))
