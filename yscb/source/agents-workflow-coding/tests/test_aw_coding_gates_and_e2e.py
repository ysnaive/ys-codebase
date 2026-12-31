"""End-to-end tests for agents-workflow-coding 2.0 (11 pure-SDK gates, aw.research cognitive checkpoints, code.iterate, code.perf-loop, and subagents prune)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Mapping, Optional

from core.surface.sdk import ErrorCode, TaskRef
from core.surface.sdk.advanced import JsonValue, TaskId
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)
from yscb.agents_workflow.sdk import PlanGateIssue


@dataclass(frozen=True, slots=True)
class _ReleaseIn:
    force: bool = False
    dry_run: bool = False


@dataclass(frozen=True, slots=True)
class _ReleaseOut:
    ok: bool
    dry_run: bool
    active_targets: tuple[str, ...]
    written: tuple[str, ...]
    unchanged: tuple[str, ...]
    removed: tuple[str, ...]
    soft_unmerged: tuple[str, ...]
    warnings: tuple[str, ...]
    errors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _TargetSetIn:
    targets: tuple[str, ...]
    project: bool = False


@dataclass(frozen=True, slots=True)
class _PlanNewIn:
    slug: str
    steps: tuple[str, ...] = ()
    parent: Optional[str] = None
    no_active: bool = False
    model: Optional[str] = None
    auto: bool = False


@dataclass(frozen=True, slots=True)
class _PlanMutOut:
    plan_rel: str
    active_step: Optional[str]
    added_or_changed: tuple[str, ...]
    message: str
    frontier_outputs: tuple[str, ...] = ()
    frontier_guides: tuple[str, ...] = ()
    frontier_skills: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _PlanSelIn:
    plan: Optional[str] = None
    model: Optional[str] = None
    auto: bool = False


@dataclass(frozen=True, slots=True)
class _PlanCheckOut:
    plan_rel: str
    verdict: str
    paused: bool
    completed: bool
    passed_steps: tuple[str, ...]
    frontier_step: Optional[str]
    issues: tuple[PlanGateIssue, ...]
    message: str
    frontier_outputs: tuple[str, ...] = ()
    frontier_guides: tuple[str, ...] = ()
    frontier_skills: tuple[str, ...] = ()
    status_label: Optional[str] = None
    plan_state: str = "ACTIVE"
    passed_notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _WfShowIn:
    node_ref: str


@dataclass(frozen=True, slots=True)
class _WfShowOut:
    title: str
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _AwListIn:
    category: Optional[str] = None


@dataclass(frozen=True, slots=True)
class _AwListOut:
    category: str
    items: tuple[str, ...]
    data: Mapping[str, JsonValue]


_REL_REF = TaskRef(TaskId("agents-workflow.release_cmd"), _ReleaseIn, _ReleaseOut)
_TSET_REF = TaskRef(TaskId("agents-workflow.target_set"), _TargetSetIn, _ReleaseOut)
_NEW_REF = TaskRef(TaskId("agents-workflow.plan_new"), _PlanNewIn, _PlanMutOut)
_CHK_REF = TaskRef(TaskId("agents-workflow.plan_check"), _PlanSelIn, _PlanCheckOut)
_WFS_REF = TaskRef(TaskId("agents-workflow.workflow_show"), _WfShowIn, _WfShowOut)
_LIST_REF = TaskRef(TaskId("agents-workflow.list_cmd"), _AwListIn, _AwListOut)


class TestAwCodingPackagingAndGatesE2E(WorkspaceTestFixture):
    """Full-chain E2E verification for agents-workflow-coding 2.0 packaging and 11 pure-SDK gates."""

    def setUp(self) -> None:
        super().setUp()
        self.set_module_config("agents-workflow", {"language": "zh-TW"})

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_subagents_modes_prune_delegation_keep_blind_subagent_and_4_hosts_zero_warnings(self) -> None:
        with self.client() as cli:
            r_auto = assert_outcome_ok(
                self,
                cli.call(_TSET_REF, _TargetSetIn(targets=("antigravity", "claude", "opencode", "codex"))),
            )
            self.assertTrue(r_auto.ok, f"Release errors: {r_auto.errors}")
            self.assertEqual(r_auto.warnings, (), f"Unexpected warnings: {r_auto.warnings}")

            del_ref = self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "exploration-and-delegation.md"
            self.assertTrue(del_ref.is_file())
            for expected_sk in ("manual-ast", "standards-testing", "code-audit", "test-audit", "blind-subagent"):
                self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / expected_sk / "SKILL.md").is_file())

            # Verify all 4 kind='workflow' skills materialize across hosts with zero unexpanded macros
            sk_list = assert_outcome_ok(self, cli.call(_LIST_REF, _AwListIn(category="skills")))
            for wf_skill, expected_trigger in (
                ("workflow-research", "passive"),
                ("workflow-code-full", "passive"),
                ("workflow-code-iterate", "hybrid"),
                ("workflow-code-perf-loop", "passive"),
            ):
                self.assertTrue(
                    any(
                        wf_skill in row and f"[kind=workflow, trigger={expected_trigger}]" in row
                        for row in sk_list.items
                    ),
                    f"Missing kind=workflow trigger={expected_trigger} entry for {wf_skill} in {sk_list.items}",
                )
                for host_dir in (".agents", ".claude", ".opencode"):
                    wf_path = self.sandbox.project_dir / host_dir / "skills" / wf_skill / "SKILL.md"
                    self.assertTrue(wf_path.is_file(), f"Missing {wf_path}")
                    wf_txt = wf_path.read_text(encoding="utf-8")
                    for unexp in ("@{slot}", "@{task}", "@{skill}", "@{path}"):
                        self.assertNotIn(unexp, wf_txt)

            research_ref = (self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "research.md").read_text(encoding="utf-8")
            self.assertIn("ast outline", research_ref)
            self.assertIn("ast refs", research_ref)

            # Verify compiled companion guides, templates, and skills have zero unexpanded macros
            p07_tmpl = (
                self.sandbox.yscb_root
                / "storage.local"
                / "agents-workflow"
                / "published"
                / "templates"
                / "P07_walkthrough.tmpl.md"
            ).read_text(encoding="utf-8")
            self.assertIn("aw.close", p07_tmpl)
            self.assertNotIn("kdb.sync-docs", p07_tmpl)

            for compiled_path in (
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_p07_walkthrough.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_iterate_dev.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_perf_preflight.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_perf_run.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_perf_review.md",
                self.sandbox.project_dir / ".agents" / "skills" / "standards-docs" / "references" / "coding-docs.md",
                self.sandbox.project_dir / ".agents" / "skills" / "auto" / "references" / "code_auto_fastpath.md",
                self.sandbox.project_dir / ".agents" / "skills" / "test-audit" / "SKILL.md",
                self.sandbox.project_dir / ".agents" / "skills" / "code-audit" / "SKILL.md",
                self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md",
                self.sandbox.project_dir / ".agents" / "skills" / "how-to-yscb" / "SKILL.md",
            ):
                self.assertTrue(compiled_path.is_file(), f"Missing {compiled_path}")
                ctext = compiled_path.read_text(encoding="utf-8")
                for unexp in ("@{if.begin}", "@{slot}", "@{task}", "@{skill}"):
                    self.assertNotIn(unexp, ctext, f"Unexpanded {unexp} in {compiled_path}")

            ast_text = (self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("ast outline", ast_text)
            self.assertIn("ast slice", ast_text)
            self.assertIn("ast impact", ast_text)
            self.assertIn("ast refs", ast_text)
            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("manual-ast", agents_md)
            self.assertNotIn("standards-testing", agents_md)
            auto_skill = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("code_auto_fastpath.md", auto_skill)
            self.assertIn("standards-testing", auto_skill)

            # Verify subagents='auto' (default) perf-loop projection includes wave-subagent & new strategy axes
            perf_files_auto = (
                self.sandbox.project_dir / ".agents" / "skills" / "workflow-code-perf-loop" / "SKILL.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_perf_preflight.md",
                self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_perf_run.md",
                self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "published" / "templates" / "perf_charter.tmpl.md",
                self.sandbox.yscb_root / "storage.local" / "agents-workflow" / "published" / "templates" / "perf_experiment_log.tmpl.md",
            )
            auto_run_txt = perf_files_auto[2].read_text(encoding="utf-8")
            self.assertIn("wave-subagent", auto_run_txt)
            self.assertIn("BlindSubagentStandards.md", auto_run_txt)
            self.assertIn("no-ast-kdb", auto_run_txt)
            self.assertIn("Profiling instrumentation", auto_run_txt)
            self.assertIn("YSCB_TEMP_LOOP_GOAL", auto_run_txt)

            # Switch agents-workflow-coding:subagents = "manual" -> inline default, explicit blind-subagent delegation
            self.set_module_config("agents-workflow-coding", {"subagents": "manual"}, local=False)
            r_man = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r_man.ok, f"Manual-mode release errors: {r_man.errors}")
            self.assertEqual(r_man.warnings, (), f"Manual-mode warnings: {r_man.warnings}")
            man_run_txt = perf_files_auto[2].read_text(encoding="utf-8")
            man_charter_txt = perf_files_auto[3].read_text(encoding="utf-8")
            for p_man in perf_files_auto:
                self.assertNotIn("@{if.", p_man.read_text(encoding="utf-8"))
            self.assertIn("defaults to main-agent sequential inline", man_run_txt)
            self.assertIn("blind-subagent", man_run_txt)
            self.assertIn("no-ast-kdb", man_run_txt)
            self.assertIn("Profiling instrumentation", man_run_txt)
            self.assertIn("wave-inline", man_charter_txt)

            # Switch agents-workflow-coding:subagents = "off" -> exploration-and-delegation.md auto-pruned,
            # perf-loop assets cleanly strip all subagent/wave-subagent/BlindSubagentStandards wording!
            self.set_module_config("agents-workflow-coding", {"subagents": "off"}, local=False)
            r_off = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r_off.ok, f"Off-mode release errors: {r_off.errors}")
            self.assertEqual(r_off.warnings, (), f"Off-mode warnings: {r_off.warnings}")
            self.assertFalse(del_ref.exists())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "blind-subagent" / "SKILL.md").is_file())
            p04_ref = (self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_p04_plan.md").read_text(encoding="utf-8")
            self.assertNotIn("@{if.begin}", p04_ref)
            self.assertNotIn("BlindSubagentStandards.md", p04_ref)
            for p_off in perf_files_auto:
                off_txt = p_off.read_text(encoding="utf-8")
                for forbidden in ("@{if.", "wave-subagent", "BlindSubagentStandards.md", "子代理", "subagent"):
                    self.assertNotIn(forbidden, off_txt, f"Unexpected {forbidden!r} in off-mode {p_off.name}")
            off_run_txt = perf_files_auto[2].read_text(encoding="utf-8")
            off_charter_txt = perf_files_auto[3].read_text(encoding="utf-8")
            self.assertIn("wave-inline", off_run_txt)
            self.assertIn("no-ast-kdb", off_run_txt)
            self.assertIn("Profiling instrumentation", off_run_txt)
            self.assertIn("YSCB_TEMP_LOOP_GOAL", off_run_txt)
            self.assertIn("wave-inline", off_charter_txt)

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_code_full_merged_split_conflict_backprop_p06_and_research(self) -> None:
        with self.client() as cli:
            r0 = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r0.ok, f"Init release errors: {r0.errors}")

            # 1) aw.research@ipc 3-step substantive section sequence (with software RESEARCH_DOMAIN_GUIDES)
            wf_r = assert_outcome_ok(self, cli.call(_WFS_REF, _WfShowIn(node_ref="aw.research@ipc")))
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf_r.lines],
                [
                    "aw.research-frame@ipc",
                    "aw.research-analyze@ipc",
                    "aw.research-conclude@ipc",
                ],
            )
            res_plan = assert_outcome_ok(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="ipc_res", steps=("aw.research@ipc", "aw.close"))),
            )
            r_dir = self.sandbox.project_dir / "plans" / res_plan.plan_rel
            self.assertTrue((r_dir / "plan.md").is_file())
            (r_dir / "R01_ipc.md").write_text(
                "# 專題調研與分析報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-23  \n> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 背景與調研目標 (Background & Objectives)\n\nBound IPC framing latency.\n\n"
                "## 2. 核心分析與實證評估 (Core Analysis & Evaluation)\n\nBaseline 2.1ms; verified socketpair signature with zero breaking callers.\n\n"
                "## 3. 結論與後續建議 (Conclusion & Next Steps)\n\nAdopt framed socketpair.\n\n"
                "- [x] 確認開發者對調研結論與後續方向之拍板\n",
                encoding="utf-8",
            )
            c_res = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertTrue(c_res.completed, f"Expected aw.research completed, got {c_res}")
            self.assertEqual(
                c_res.passed_steps,
                ("aw.research-frame@ipc", "aw.research-analyze@ipc", "aw.research-conclude@ipc", "aw.close"),
            )

            # 2) code.full p01 -> p02 frontier_skills check (manual-ast wired) + hybrid merged P01-04_auto.md
            full_plan = assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="feat_x", steps=("code.full",))))
            pdir = self.sandbox.project_dir / "plans" / full_plan.plan_rel
            p01_probe = pdir / "P01_requirements_spec.md"
            p01_probe.write_text(
                "# 需求規格書 (Requirements Specification)\n\n"
                "> **建立日期**：2026-12-21  \n> **上游討論**：無  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 功能需求清單 (Functional Requirements)\n\n"
                "| 需求編號 | 需求名稱 | 詳細規格與驗收條件 | 優先級 | 對應決策 |\n| :--- | :--- | :--- | :---: | :--- |\n"
                "| **FR-01** | Core feature | Works end to end | P0 | 無 |\n\n"
                "## 2. 邊界與異常情況 (Edge Cases & Failure Modes)\n\n"
                "| 邊界編號 | 情境說明 | 預期防禦與處理行為 |\n| :--- | :--- | :--- |\n"
                "| **EC-01** | Empty input | Reject cleanly |\n\n"
                "## 3. 非功能需求 (Non-Functional Requirements)\n\n"
                "| 需求編號 | 類別 | 指標與量化約束 |\n| :--- | :--- | :--- |\n"
                "| **NFR-01** | 依賴 | Zero extra deps |\n",
                encoding="utf-8",
            )
            c_p1_probe = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p1_probe.frontier_step, "code.p02", f"Unexpected P01 probe: {c_p1_probe}")
            self.assertIn("manual-ast (.agents/skills/manual-ast/SKILL.md)", c_p1_probe.frontier_skills)
            p01_probe.unlink()

            full_plan = assert_outcome_ok(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="feat_x2", steps=("code.full", "aw.close"))),
            )
            pdir = self.sandbox.project_dir / "plans" / full_plan.plan_rel
            auto_14 = (
                "# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)\n\n"
                "> **建立日期**：2026-12-21  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 需求規格與邊界契約 (P01)\n\n"
                "| 需求編號 | 需求名稱 | 詳細規格與驗收條件 | 優先級 |\n| :--- | :--- | :--- | :---: |\n"
                "| **FR-01** | Core feature | Works end to end | P0 |\n"
                "| **EC-01** | Empty guard | Rejects empty input | P0 |\n\n"
                "## 2. 架構設計與異動檔案清單 (P02)\n\n"
                "| 檔案路徑 | 變更類型 | 職責與變更說明 |\n| :--- | :---: | :--- |\n"
                "| `src/x.py` | New | Implementation |\n\n"
                "## 3. 介面與例外契約規格 (P03)\n\n`def run(x: str) -> bool: ...`\n\n"
                "## 4. 實作步驟與雙層文檔衝擊規劃 (P04)\n\n"
                "- [ ] 確認需求與排除邊界對齊，雙層文檔衝擊已盤點完成\n"
            )
            (pdir / "P01-04_auto.md").write_text(auto_14, encoding="utf-8")

            # P04 stops at IN_PROGRESS when checklist is unchecked, then advances to P05 once checked
            c_p4_wait = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p4_wait.passed_steps, ("code.p01", "code.p02", "code.p03"))
            self.assertEqual(c_p4_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_p4_wait.frontier_step, "code.p04")
            (pdir / "P01-04_auto.md").write_text(auto_14.replace("- [ ]", "- [x]"), encoding="utf-8")

            c_14 = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_14.passed_steps, ("code.p04",))
            self.assertEqual(c_14.verdict, "NOT_STARTED")
            self.assertEqual(c_14.frontier_step, "code.p05")

            # Split-brain conflict guard: adding overlapping P02_arch.md causes FAIL [CONFLICT] on anti-tamper
            (pdir / "P02_arch.md").write_text("# Duplicate\n", encoding="utf-8")
            c_conf = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_conf.verdict, "FAIL")
            self.assertTrue(any(i.category == "CONFLICT" for i in c_conf.issues))
            (pdir / "P02_arch.md").unlink()
            assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))

            # P05: unchecked -> IN_PROGRESS; Major without 已回寫 -> FAIL [BACKPROP]; with 已回寫 -> PASS
            p05 = pdir / "P05_task.md"
            p05.write_text(
                "# 實作任務清單與偏差紀錄 (Implementation Tasks & Deviations)\n\n"
                "> **建立日期**：2026-12-21  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 實作任務清單 (Task Breakdown)\n\n- [ ] **TASK-01**：Implement feature\n\n"
                "## 2. 實作偏差紀錄表 (Implementation Deviations)\n\n"
                "| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |\n| :--- | :---: | :--- | :--- |\n"
                "| TASK-01 | Major | Adjusted signature | 待補 |\n",
                encoding="utf-8",
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn())).verdict, "IN_PROGRESS")
            p05.write_text(p05.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            c_bp_fail = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_bp_fail.verdict, "FAIL")
            self.assertTrue(any(i.category == "BACKPROP" for i in c_bp_fail.issues))
            p05.write_text(p05.read_text(encoding="utf-8").replace("待補", "已回寫 §3"), encoding="utf-8")
            c_p5_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p5_ok.passed_steps, ("code.p05",))

            # P06: missing EC-01 -> FAIL [TRACEABILITY]; mapped + §3 unchecked -> IN_PROGRESS; §3 [測試通過] -> PASS
            p06 = pdir / "P06_test_plan.md"
            p06_base = (
                "# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)\n\n"
                "> **建立日期**：2026-12-21  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)\n\n"
                "| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |\n| :--- | :--- | :--- | :--- | :--- |\n"
                "| **FT-01** | 單元測試 | Verify core | FR-01{extra_id} | pytest |\n\n"
                "## 2. 自動化測試實測紀錄 (Test Execution Log)\n\n"
                "| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |\n| :--- | :---: | :--- | :---: |\n"
                "| **FT-01** | Passed | 1/1 passed | 2026-12-21 12:00 |\n\n"
                "## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)\n\n"
                "{ux_line}\n"
            )
            p06.write_text(p06_base.format(extra_id="", ux_line="- [ ] **UX-01**：待驗收"), encoding="utf-8")
            c_tr = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_tr.verdict, "FAIL")
            self.assertTrue(any(i.category == "TRACEABILITY" for i in c_tr.issues))

            p06.write_text(p06_base.format(extra_id=", EC-01", ux_line="- [ ] **UX-01**：待驗收"), encoding="utf-8")
            c_p6_wait = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p6_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_p6_wait.status_label, "WAITING_APPROVAL")
            self.assertIn("WAITING_APPROVAL", c_p6_wait.message)
            self.assertTrue(any(i.severity == "INFO" for i in c_p6_wait.issues))

            p06.write_text(p06_base.format(extra_id=", EC-01", ux_line="- [x] **UX-01**：已看過"), encoding="utf-8")
            c_ux = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_ux.verdict, "FAIL")
            self.assertTrue(any(i.category == "UX_VERDICT" for i in c_ux.issues))

            # P06: §2 Pending row -> FAIL; Passed row mentioning "Verified FAIL exit code 1" -> NOT false-FAIL!
            p06_pending = p06_base.replace("| Passed | 1/1 passed |", "| Pending | Waiting |").format(
                extra_id=", EC-01", ux_line="- [x] **UX-01**：[測試通過] ok"
            )
            p06.write_text(p06_pending, encoding="utf-8")
            c_p6_pend = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p6_pend.verdict, "FAIL")
            self.assertTrue(any(i.category == "TEST_EXECUTION" for i in c_p6_pend.issues))

            p06_pass_failword = p06_base.replace(
                "| Passed | 1/1 passed |", "| Passed | Verified FAIL exit code 1 |"
            ).format(extra_id=", EC-01", ux_line="- [x] **UX-01**：[測試通過] 實機確認無誤")
            p06.write_text(p06_pass_failword, encoding="utf-8")
            c_p6_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p6_ok.passed_steps, ("code.p06",))
            self.assertEqual(c_p6_ok.frontier_step, "kdb.sync-docs")

            # kdb.sync-docs wired between code.p06 and code.p07: second check passes kdb.sync-docs
            c_kdb_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_kdb_ok.passed_steps, ("kdb.sync-docs",))
            self.assertEqual(c_kdb_ok.frontier_step, "code.p07")

            # P07: 2-tier docs pass cleanly with zero CHANGELOG.md requirement + aw.close closes plan
            (pdir / "P07_walkthrough.md").write_text(
                "# 完工總結與雙層文檔對齊結案報告 (Walkthrough)\n\n"
                "> **建立日期**：2026-12-21  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 變更概述 (Executive Summary)\n\n- **核心交付**：Completed feat_x.\n\n"
                "## 2. 變更檔案清單 (Changed Files Inventory)\n\n"
                "| 檔案路徑 | 變更類型 | 變更說明 |\n| :--- | :---: | :--- |\n| `src/x.py` | New | Feature |\n\n"
                "## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)\n\n"
                "- [x] **代碼清理**：零死代碼與工單編號註解。\n"
                "- [x] **雙層文檔完成**：`docs/` 與 Docstrings 已對齊。\n\n"
                "## 4. 推薦 Commit 訊息 (Conventional Commit Format)\n\n```text\nfeat(x): add feature x\n```\n",
                encoding="utf-8",
            )
            c_final = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertTrue(c_final.completed, f"Expected full plan completion, got {c_final}")
            self.assertEqual(c_final.passed_steps, ("code.p07", "aw.close"))

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_code_iterate_workflow_e2e_and_duplicate_guard(self) -> None:
        with self.client() as cli:
            r0 = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r0.ok, f"Init release errors: {r0.errors}")

            # 1) Flattening code.iterate -> code.iterate-dev, code.p06, kdb.sync-docs, code.p07
            wf_it = assert_outcome_ok(self, cli.call(_WFS_REF, _WfShowIn(node_ref="code.iterate")))
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf_it.lines],
                ["code.iterate-dev", "code.p06", "kdb.sync-docs", "code.p07"],
            )

            # 2) Duplicate code.iterate in same plan rejected (BUSINESS_FAILURE)
            assert_outcome_error(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="dup_iter", steps=("code.iterate", "code.iterate"))),
                ErrorCode.BUSINESS_FAILURE,
            )

            # 3) Create code.iterate plan -> prepare_iterate_dev scaffolds revision_log.md (FAIL on placeholders),
            #    and removing revision_log.md yields NOT_STARTED on code.iterate-dev
            it_plan = assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="fast_iter", steps=("code.iterate",))))
            idir = self.sandbox.project_dir / "plans" / it_plan.plan_rel
            self.assertTrue((idir / "plan.md").is_file())
            self.assertTrue((idir / "revision_log.md").is_file())
            c_scaffold = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_scaffold.verdict, "FAIL")
            self.assertEqual(c_scaffold.frontier_step, "code.iterate-dev")
            (idir / "revision_log.md").unlink()
            c_init = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_init.verdict, "NOT_STARTED")
            self.assertEqual(c_init.frontier_step, "code.iterate-dev")

            # 4) Empty field guard inside REV-02 -> FAIL [EMPTY_FIELD]
            rev_log = idir / "revision_log.md"
            rev_base = (
                "# 特別授權高頻迭代紀錄書 (Iterate Revision Log)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 0. 特別授權聲明 (Special Authorization Scope)\n\n"
                "開發者顯式授權高頻短循環開發，豁免 P01~P05 與百行上限，維持零敷衍與實機測試紀律。\n"
                "- **授權範圍與目標**：高頻調整狀態機與互動參數。\n\n"
                "## 1. 短循環迭代紀錄 (Short-Cycle Iterations)\n\n"
                "### [REV-01] 調整狀態轉換曲線\n\n"
                "- **異動檔案**：`src/state.py`\n"
                "- **變更摘要**：調整狀態切換節拍\n"
                "- **實機驗證結果**：`pytest tests/test_state.py` 5/5 passed\n\n"
                "### [REV-02] 修正邊界重入邏輯\n\n"
                "- **異動檔案**：`src/state.py`\n"
                "- **變更摘要**：{rev02_summary}\n"
                "- **實機驗證結果**：`pytest tests/test_state.py` 6/6 passed\n\n"
                "## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)\n\n"
                "- [{handoff_box}] 開發者確認高頻迭代結束，進入 code.p06 驗收\n"
            )
            rev_log.write_text(rev_base.format(rev02_summary="", handoff_box=" "), encoding="utf-8")
            c_empty = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_empty.verdict, "FAIL")
            self.assertTrue(any(i.category == "EMPTY_FIELD" for i in c_empty.issues))

            # 5) Multi-cycle REV-01 + REV-02 parked at WAITING_APPROVAL while §2 unchecked
            rev_log.write_text(rev_base.format(rev02_summary="補上重入防護", handoff_box=" "), encoding="utf-8")
            c_wait = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait.status_label, "WAITING_APPROVAL")
            self.assertEqual(c_wait.frontier_step, "code.iterate-dev")

            # 6) Checking §2 advances code.iterate-dev -> code.p06
            rev_log.write_text(rev_base.format(rev02_summary="補上重入防護", handoff_box="x"), encoding="utf-8")
            c_dev_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_dev_ok.passed_steps, ("code.iterate-dev",))
            self.assertEqual(c_dev_ok.frontier_step, "code.p06")

            # 7) gate_p06 enforces REV-01/REV-02 traceability (missing REV-02 -> FAIL, both + §3 -> PASS)
            p06 = idir / "P06_test_plan.md"
            p06_tpl = (
                "# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)\n\n"
                "| 測試編號 | 測試類型 | 驗證目標與斷言 | 對應需求 | 執行指令 / 測試方法 |\n| :--- | :--- | :--- | :--- | :--- |\n"
                "| **FT-01** | 單元測試 | Verify iterate changes | {rev_ids} | pytest |\n\n"
                "## 2. 自動化測試實測紀錄 (Test Execution Log)\n\n"
                "| 測試編號 | 執行狀態 | 實機測試日誌摘要 / 根因紀錄 | 驗證時間 |\n| :--- | :---: | :--- | :---: |\n"
                "| **FT-01** | Passed | 6/6 passed | 2026-12-22 10:00 |\n\n"
                "## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)\n\n"
                "- [x] **UX-01**：[測試通過] 實機確認短循環成果無誤\n"
            )
            p06.write_text(p06_tpl.format(rev_ids="REV-01"), encoding="utf-8")
            c_miss = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_miss.verdict, "FAIL")
            self.assertTrue(any(i.category == "TRACEABILITY" and "REV-02" in i.fix_hint for i in c_miss.issues))

            p06.write_text(p06_tpl.format(rev_ids="REV-01, REV-02"), encoding="utf-8")
            c_p6 = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p6.passed_steps, ("code.p06",))
            self.assertEqual(c_p6.frontier_step, "kdb.sync-docs")

            c_kdb_it = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_kdb_it.passed_steps, ("kdb.sync-docs",))
            self.assertEqual(c_kdb_it.frontier_step, "code.p07")

            # 8) Advances to code.p07 -> PASS
            (idir / "P07_walkthrough.md").write_text(
                "# 完工總結與雙層文檔對齊結案報告 (Walkthrough)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 變更概述 (Executive Summary)\n\n- **核心交付**：Completed fast_iter.\n\n"
                "## 2. 變更檔案清單 (Changed Files Inventory)\n\n"
                "| 檔案路徑 | 變更類型 | 變更說明 |\n| :--- | :---: | :--- |\n| `src/state.py` | Modify | Iterate refinements |\n\n"
                "## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)\n\n"
                "- [x] **代碼清理**：零死代碼與工單編號註解。\n"
                "- [x] **雙層文檔完成**：`docs/` 與 Docstrings 已對齊。\n\n"
                "## 4. 推薦 Commit 訊息 (Conventional Commit Format)\n\n```text\nfeat(state): iterate state transitions\n```\n",
                encoding="utf-8",
            )
            c_p7 = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p7.verdict, "PASS")
            self.assertEqual(c_p7.passed_steps, ("code.p07",))
            self.assertIsNone(c_p7.frontier_step)

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_code_perf_loop_workflow_and_gates_e2e(self) -> None:
        with self.client() as cli:
            r0 = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r0.ok, f"Init release errors: {r0.errors}")
            self.assertEqual(r0.warnings, (), f"Unexpected warnings: {r0.warnings}")

            # 1) code.perf-loop expands cleanly to 3 steps (zero kdb.sync-docs wire)
            wf_perf = assert_outcome_ok(self, cli.call(_WFS_REF, _WfShowIn(node_ref="code.perf-loop")))
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf_perf.lines],
                ["code.perf-preflight", "code.perf-run", "code.perf-review"],
            )

            perf_plan = assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="hotpath_opt", steps=("code.perf-loop",))))
            pdir = self.sandbox.project_dir / "plans" / perf_plan.plan_rel
            c_init = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_init.verdict, "NOT_STARTED")
            self.assertEqual(c_init.frontier_step, "code.perf-preflight")

            # 2) gate_perf_preflight: insufficient readiness checks (<3 + launch -> FAIL), missing stop -> FAIL,
            #    valid awaiting -> WAITING_APPROVAL, abort -> FAIL, both -> FAIL, launch -> PASS
            charter = pdir / "perf_charter.md"
            charter_tpl = (
                "# 不變性效能優化閉環契約書 (Performance Loop Charter)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 專案前置自檢 (Pre-Flight Readiness Audit)\n\n"
                "- [x] **測試防護網完備**：full suite 48/48 passed\n"
                "- [x] **可重現效能分析與量測能力**：bench runner 5-run median P50=24.2ms\n"
                "- [{chk3}] **Git 隔離與乾淨工作樹**：clean main -> branch perf/hotpath\n\n"
                "## 2. 優化範圍與雙出口不變性紅線 (Scope & Invariant Boundaries)\n\n"
                "- **In-Scope**：`src/engine.py` parser hot loop\n"
                "- **Out-of-Scope**：`tests/` read-only, Public API frozen\n\n"
                "## 3. 停止條件與 KEEP/REVERT 保留門檻 (Stop Conditions & Keep Thresholds)\n\n"
                "- [{stop1}] **時間上限**：60 分鐘\n"
                "- [ ] **輪次上限**：不啟用\n"
                "- [ ] **連續收斂停機**：不啟用\n"
                "- [ ] **目標達標停機**：不啟用\n"
                "- **KEEP / REVERT 保留門檻**：中位數加速 >= 5% 且回歸 100% 通過\n\n"
                "## 4. 開發者啟動簽核 (Developer Launch Sign-Off)\n\n"
                "- [{launch}] `[授權啟動]`：授權啟動 `code.perf-run`\n"
                "- [{abort}] `[自檢未過／中止]`：中止閉環\n"
            )
            # Checked launch with only 2/3 preflight items -> FAIL
            charter.write_text(charter_tpl.format(chk3=" ", stop1="x", launch="x", abort=" "), encoding="utf-8")
            c_incomplete = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_incomplete.verdict, "FAIL")
            self.assertTrue(any(i.category == "PREFLIGHT_READINESS" for i in c_incomplete.issues))

            # Missing stop condition -> FAIL
            charter.write_text(charter_tpl.format(chk3="x", stop1=" ", launch="x", abort=" "), encoding="utf-8")
            c_nostop = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_nostop.verdict, "FAIL")
            self.assertTrue(any(i.category == "STOP_CONDITION" for i in c_nostop.issues))

            # Valid charter awaiting sign-off -> WAITING_APPROVAL
            charter.write_text(charter_tpl.format(chk3="x", stop1="x", launch=" ", abort=" "), encoding="utf-8")
            c_wait_pre = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_wait_pre.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait_pre.status_label, "WAITING_APPROVAL")

            # Abort checked -> FAIL
            charter.write_text(charter_tpl.format(chk3="x", stop1="x", launch=" ", abort="x"), encoding="utf-8")
            c_abort = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_abort.verdict, "FAIL")
            self.assertTrue(any(i.category == "PREFLIGHT_ABORTED" for i in c_abort.issues))

            # Both launch and abort checked -> FAIL
            charter.write_text(charter_tpl.format(chk3="x", stop1="x", launch="x", abort="x"), encoding="utf-8")
            c_both_pre = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_both_pre.verdict, "FAIL")
            self.assertTrue(any(i.category == "SIGN_OFF" for i in c_both_pre.issues))

            # Valid + launch checked -> PASS -> advances to code.perf-run
            charter.write_text(charter_tpl.format(chk3="x", stop1="x", launch="x", abort=" "), encoding="utf-8")
            c_pre_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_pre_ok.passed_steps, ("code.perf-preflight",))
            self.assertEqual(c_pre_ok.frontier_step, "code.perf-run")

            # 3) gate_perf_run: missing deferred_audit -> FAIL, active §3 -> IN_PROGRESS, complete -> PASS
            exp_log = pdir / "experiment_log.md"
            def_audit = pdir / "deferred_audit.md"
            exp_tpl = (
                "# 效能優化閉環實驗日誌 (Performance Experiment Log)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 0. Step 0 基線盤點與熱點表 (Baseline & Hotspot Inventory)\n\n"
                "- **實驗隔離分支**：`perf/hotpath` @ `a1b2c3d`\n"
                "- **基線數據**：P50 = 24.2ms；Top1 熱點 `parse_frame` (62%)\n\n"
                "## 1. 迭代紀錄總表 (Iteration Summary Table)\n\n"
                "| 輪次 | UTC 時間 | 類型 | 目標模組 / 符號 | 假設摘要 | 關鍵指標 (Before -> After) | 回歸守門 | 裁決 | Commit |\n"
                "| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |\n"
                "| R01 | 10:15 | Exit A | `src/engine.py::parse_frame` | 預編譯狀態查表 | 24.2ms -> 18.9ms (-21.9%) | Passed (48/48) | KEEP | `d4e5f6a` |\n"
                "| R02 | 10:28 | Exit A | `src/engine.py::emit` | 批次緩衝寫入 | 18.9ms -> 18.7ms (-1.0%) | Passed (48/48) | REVERT | — |\n\n"
                "## 2. 逐輪詳細紀錄 (Per-Round Detailed Notes)\n\n"
                "R01 預編譯查表顯著減少熱迴圈分支並保留；R02 增益低於 5% 門檻已還原代碼。\n\n"
                "## 3. 停機原因與收官宣告 (Stop Reason & Loop Closure)\n\n"
                "{sec3}\n"
            )
            exp_log.write_text(exp_tpl.format(sec3=""), encoding="utf-8")
            c_no_audit = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_no_audit.verdict, "FAIL")
            self.assertTrue(any(i.category == "COMPANION" for i in c_no_audit.issues))

            def_audit.write_text(
                "# 延後審計清單 (Deferred Audit — Exit B)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 待審計總覽表 (Deferred Audit Summary)\n\n"
                "| 編號 | 類別 | 目標模組 / 符號 | 實測熱點摘要 | 觸及不變性原因 | 預估效益 |\n"
                "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
                "| 無待審計項目 | — | — | — | — | — |\n\n"
                "## 2. 詳細條目 (Detailed Entries)\n\n無待審計項目。\n",
                encoding="utf-8",
            )
            # Blank §3 or Pending/placeholder §3 -> IN_PROGRESS
            c_sec3_blank = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_sec3_blank.verdict, "IN_PROGRESS")
            self.assertEqual(c_sec3_blank.frontier_step, "code.perf-run")

            exp_log.write_text(exp_tpl.format(sec3="[待填寫：實驗收官時填寫]"), encoding="utf-8")
            c_sec3_ph = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_sec3_ph.verdict, "IN_PROGRESS")

            # Unfinished row with prose 'keep' in hypothesis must NOT pass as KEEP verdict
            exp_bad_row = exp_tpl.replace(
                "| R01 | 10:15 | Exit A | `src/engine.py::parse_frame` | 預編譯狀態查表 | 24.2ms -> 18.9ms (-21.9%) | Passed (48/48) | KEEP | `d4e5f6a` |\n"
                "| R02 | 10:28 | Exit A | `src/engine.py::emit` | 批次緩衝寫入 | 18.9ms -> 18.7ms (-1.0%) | Passed (48/48) | REVERT | — |",
                "| R01 | 10:15 | Exit A | `src/engine.py::parse_frame` | keep buffer warm | 24.2ms -> TBD | Pending | Pending | — |",
            )
            exp_log.write_text(
                exp_bad_row.format(sec3="觸發「時間上限 (60 分鐘)」停止條件，正式收官。"),
                encoding="utf-8",
            )
            c_bad_verdict = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_bad_verdict.verdict, "FAIL")
            self.assertTrue(any(i.category == "EXPERIMENT_LOG" for i in c_bad_verdict.issues))

            # Concrete stop reason -> PASS -> advances to code.perf-review
            exp_log.write_text(
                exp_tpl.format(sec3="觸發「時間上限 (60 分鐘)」停止條件，累計 2 輪（1 KEEP / 1 REVERT），正式收官移交 code.perf-review。"),
                encoding="utf-8",
            )
            c_run_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_run_ok.passed_steps, ("code.perf-run",))
            self.assertEqual(c_run_ok.frontier_step, "code.perf-review")

            # 4) gate_perf_review: unresolved Failed -> FAIL, awaiting -> WAITING_APPROVAL,
            #    reject -> FAIL, both -> FAIL, approved -> PASS
            summary = pdir / "perf_summary.md"
            summary_tpl = (
                "# 效能優化閉環總驗收報告 (Performance Loop Summary)\n\n"
                "> **建立日期**：2026-12-22  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 最終全量回歸驗收證據 (Final Regression Verification)\n\n"
                "- **全量回歸結果**：{reg_status}\n"
                "- **`tests/` 唯讀不變確認**：`git diff --name-only a1b2c3d..HEAD` 確認 `tests/` 0 異動\n"
                "- **分支與差異**：`perf/hotpath` (`1 file changed, 18 insertions(+), 12 deletions(-)`)\n\n"
                "## 2. 累計量化成果總覽 (Cumulative Quantitative Results)\n\n"
                "- **迭代統計**：共 2 輪（1 KEEP / 1 REVERT / 0 Exit B）\n"
                "- **核心指標**：P50 24.2ms -> 18.9ms (-21.9%)\n"
                "- **KEEP Commit**：`d4e5f6a` 預編譯狀態查表\n\n"
                "## 3. Deferred Audit (Exit B) 審計處置清單 (Exit B Disposition)\n\n"
                "- 無待審計項目。\n\n"
                "## 4. 開發者驗收簽核 (Developer Acceptance Sign-Off)\n\n"
                "- [{approve}] `[驗收通過]`：確認全量回歸全綠與量化成果達標\n"
                "- [{reject}] `[退回重修]`：退回重修\n"
            )
            # Unresolved Failed status in §1 (exact & prose count) -> FAIL
            summary.write_text(summary_tpl.format(reg_status="Failed", approve=" ", reject=" "), encoding="utf-8")
            c_reg_fail = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_reg_fail.verdict, "FAIL")
            self.assertTrue(any(i.category == "REGRESSION_EVIDENCE" for i in c_reg_fail.issues), f"issues={c_reg_fail.issues}")

            summary.write_text(
                summary_tpl.format(reg_status="`pytest` -> 120 passed, 3 failed", approve=" ", reject=" "),
                encoding="utf-8",
            )
            c_reg_fail_cnt = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_reg_fail_cnt.verdict, "FAIL")
            self.assertTrue(any(i.category == "REGRESSION_EVIDENCE" for i in c_reg_fail_cnt.issues))

            # Awaiting sign-off -> WAITING_APPROVAL
            summary.write_text(
                summary_tpl.format(reg_status="48/48 passed, 0 failed", approve=" ", reject=" "),
                encoding="utf-8",
            )
            c_rev_wait = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_rev_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_rev_wait.status_label, "WAITING_APPROVAL")

            # Rejected -> FAIL
            summary.write_text(
                summary_tpl.format(reg_status="48/48 passed, 0 failed", approve=" ", reject="x"),
                encoding="utf-8",
            )
            c_rev_rej = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_rev_rej.verdict, "FAIL")
            self.assertTrue(any(i.category == "REVIEW_REJECTED" for i in c_rev_rej.issues))

            # Both checked -> FAIL
            summary.write_text(
                summary_tpl.format(reg_status="48/48 passed, 0 failed", approve="x", reject="x"),
                encoding="utf-8",
            )
            c_rev_both = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_rev_both.verdict, "FAIL")
            self.assertTrue(any(i.category == "SIGN_OFF" for i in c_rev_both.issues))

            # Residual YSCB_TEMP_LOOP_GOAL in AGENTS.md -> FAIL (TEMP_GOAL_RESIDUAL) even when approved
            summary.write_text(
                summary_tpl.format(reg_status="48/48 passed, 0 failed", approve="x", reject=" "),
                encoding="utf-8",
            )
            agents_entry = self.sandbox.project_dir / "AGENTS.md"
            orig_agents = agents_entry.read_text(encoding="utf-8") if agents_entry.is_file() else ""
            agents_entry.write_text(
                orig_agents
                + "\n<!-- === YSCB_TEMP_LOOP_GOAL BEGIN === -->\n"
                + "## [TEMP] Active loop goal\n"
                + "<!-- === YSCB_TEMP_LOOP_GOAL END === -->\n",
                encoding="utf-8",
            )
            c_temp_res = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_temp_res.verdict, "FAIL")
            self.assertTrue(any(i.category == "TEMP_GOAL_RESIDUAL" for i in c_temp_res.issues))

            # Remove temporary goal anchor (prose mentioning the marker name alone must NOT false-trigger) -> Approved PASS
            agents_entry.write_text(orig_agents + "\n| Note about `YSCB_TEMP_LOOP_GOAL` guard |\n", encoding="utf-8")
            c_rev_ok = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_rev_ok.verdict, "PASS")
            self.assertEqual(c_rev_ok.passed_steps, ("code.perf-review",))
            self.assertIsNone(c_rev_ok.frontier_step)
            agents_entry.write_text(orig_agents, encoding="utf-8")

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_testing_off_prunes_skills_across_4_hosts_and_relaxes_p06_blocks_perf_loop(self) -> None:
        self.set_module_config(
            "agents-workflow",
            {"release_targets": ["antigravity", "claude", "opencode", "codex"], "language": "zh-TW"},
            local=False,
        )
        self.set_module_config("agents-workflow-coding", {"testing": "off"}, local=False)
        with self.client() as cli:
            rep = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(rep.ok, f"testing=off release errors: {rep.errors}")
            self.assertEqual(rep.warnings, (), f"testing=off warnings: {rep.warnings}")

            # 1) standards-testing, test-audit, and workflow-code-perf-loop are 100% pruned across all hosts
            for host_dir in (".agents", ".claude", ".opencode"):
                for pruned in ("standards-testing", "test-audit", "workflow-code-perf-loop"):
                    self.assertFalse(
                        (self.sandbox.project_dir / host_dir / "skills" / pruned).exists(),
                        f"Pruned skill {pruned} unexpectedly materialized under {host_dir}",
                    )
                self.assertTrue((self.sandbox.project_dir / host_dir / "skills" / "code-audit" / "SKILL.md").is_file())
                self.assertTrue((self.sandbox.project_dir / host_dir / "skills" / "workflow-code-full" / "SKILL.md").is_file())

            # 2) code.perf-preflight is blocked by TESTING_DISABLED when testing='off'
            assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="perf_off", steps=("code.perf-loop",))))
            c_perf = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_perf.verdict, "FAIL")
            self.assertTrue(any(i.category == "TESTING_DISABLED" for i in c_perf.issues))

            # 3) code.p06 passes with manual verification (no FT/ET/RT & no §2 Passed) and omits pruned standards-testing from frontier_skills
            full_p = assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="manual_only", steps=("code.full",))))
            pdir = self.sandbox.project_dir / "plans" / full_p.plan_rel
            (pdir / "P01-05_auto.md").write_text(
                "# 連續推進綜合規格與實作紀錄 (Auto-Merged Plan)\n\n"
                "> **建立日期**：2026-12-23  \n> **上游討論**：無  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 需求規格與邊界契約 (P01)\n\n| **FR-01** | Prototype UI | Renders cleanly | P0 |\n\n"
                "## 2. 架構設計與異動檔案清單 (P02)\n\n- **測試策略歸類**：純手測原型\n\n"
                "## 3. 介面與例外契約規格 (P03)\n\n```python\ndef run() -> None: ...\n```\n\n"
                "## 4. 實作步驟與雙層文檔衝擊規劃 (P04)\n\n- [x] Done\n\n"
                "## 5. 實作任務清單與偏差紀錄 (P05)\n\n- [x] **TASK-01**：Done\n",
                encoding="utf-8",
            )
            c_p06_not_started = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_p06_not_started.frontier_step, "code.p06")
            self.assertFalse(any("standards-testing" in s for s in c_p06_not_started.frontier_skills))

            p06_f = pdir / "P06_test_plan.md"
            p06_f.write_text(
                "# 測試驗證計畫與實機驗收報告 (Test Plan & Verification)\n\n"
                "> **建立日期**：2026-12-23  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 自動化測試案例與需求追溯表 (Automated Test Cases)\n\n"
                "| **VR-01** | 建置／手測 | 編譯零錯誤並實機啟動 | FR-01 | `build` |\n\n"
                "## 2. 自動化測試實測紀錄 (Test Execution Log)\n\n"
                "| **VR-01** | 已完成 | Build OK (0 errors) | 2026-12-23 14:00 |\n\n"
                "## 3. 人工 / UX 驗證簽核 (Developer Acceptance Sign-Off)\n\n"
                "- [ ] **UX-01**：實機確認畫面正常\n",
                encoding="utf-8",
            )
            c_wait = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait.status_label, "WAITING_APPROVAL")

            p06_f.write_text(p06_f.read_text(encoding="utf-8").replace("- [ ] **UX-01**：實機確認畫面正常", "- [x] **UX-01**：實機確認畫面正常（[測試通過]）"), encoding="utf-8")
            c_pass = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertEqual(c_pass.passed_steps, ("code.p06",))
            self.assertEqual(c_pass.frontier_step, "kdb.sync-docs")

            # Verify testing="off" keeps kdb.sync-docs and coding.spec_companion checker active
            from yscb.knowledge_db.sdk import DocCheckCategory, DocsCheckInput, DocIssueSeverity, KDB_DOCS_CHECK_REF

            (self.sandbox.project_dir / "src").mkdir(parents=True, exist_ok=True)
            (self.sandbox.project_dir / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            (self.sandbox.project_dir / "docs" / "app").mkdir(parents=True, exist_ok=True)
            (self.sandbox.project_dir / "docs" / "app" / "README.md").write_text(
                '---\ndoc_type: "coding.overview"\nstatus: "active"\nsource_paths:\n  - "src/app.py"\n---\n# App\n',
                encoding="utf-8",
            )
            chk_off = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput()))
            self.assertTrue(
                any(
                    i.category == DocCheckCategory.CUSTOM_RULE
                    and i.rule_id == "coding.missing_spec"
                    and i.severity == DocIssueSeverity.WARN
                    for i in chk_off.issues
                ),
                chk_off.issues,
            )

    @e2e_test
    @test_timeout(60000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_code_full_auto_flag_switches_frontier_to_fastpath(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            normal_p = assert_outcome_ok(
                self, cli.call(_NEW_REF, _PlanNewIn(slug="normal_mode", steps=("code.full",), auto=False))
            )
            self.assertEqual(normal_p.active_step, "code.p01")
            self.assertTrue(any("P01_requirements_spec.md" in x for x in normal_p.frontier_outputs))
            self.assertTrue(any("code_p01_requirements.md" in x for x in normal_p.frontier_guides))
            self.assertTrue(any("workflow-code-full (" in x for x in normal_p.frontier_skills))

            auto_p = assert_outcome_ok(
                self, cli.call(_NEW_REF, _PlanNewIn(slug="auto_mode", steps=("code.full",), auto=True))
            )
            self.assertEqual(auto_p.active_step, "code.p01")
            self.assertTrue(any("P01-05_auto.md" in x and "PXX-YY_auto.tmpl.md" in x for x in auto_p.frontier_outputs))
            self.assertTrue(any("code_auto_fastpath.md" in x for x in auto_p.frontier_guides))
            self.assertTrue(any("auto (" in x for x in auto_p.frontier_skills))
            self.assertTrue(any("standards-testing (" in x for x in auto_p.frontier_skills))

            chk_auto = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn(plan=auto_p.plan_rel, auto=True)))
            self.assertEqual(chk_auto.frontier_step, "code.p01")
            self.assertTrue(any("P01-05_auto.md" in x for x in chk_auto.frontier_outputs))
            self.assertTrue(any("code_auto_fastpath.md" in x for x in chk_auto.frontier_guides))


class _MemoryStat:
    """Minimal stat record returned by _MemoryVfs."""

    def __init__(self, *, exists: bool, is_dir: bool = False) -> None:
        self.exists = exists
        self.is_dir = is_dir


class _MemoryVfs:
    """Reusable in-memory VFS stub for fast pure-SDK gate unit tests."""

    def __init__(
        self,
        files: Optional[dict[str, str]] = None,
        *,
        physical_paths: Optional[dict[str, str]] = None,
    ) -> None:
        self.files: dict[str, str] = files if files is not None else {}
        self._physical_paths = physical_paths or {}

    def exists(self, uri: object) -> bool:
        s = str(uri)
        if s in self.files:
            return True
        prefix = s.rstrip("/") + "/"
        return any(k.startswith(prefix) for k in self.files)

    def stat(self, uri: object) -> _MemoryStat:
        s = str(uri)
        if s in self.files:
            return _MemoryStat(exists=True, is_dir=False)
        prefix = s.rstrip("/") + "/"
        if any(k.startswith(prefix) for k in self.files):
            return _MemoryStat(exists=True, is_dir=True)
        return _MemoryStat(exists=False, is_dir=False)

    def iter_entries(self, uri: object, *, recursive: bool = False) -> list[object]:
        from core.surface.sdk import SemanticUri

        prefix = str(uri).rstrip("/") + "/"
        entries: list[object] = []
        seen: set[str] = set()
        for key in sorted(self.files):
            if not key.startswith(prefix):
                continue
            rest = key[len(prefix) :]
            if not recursive and "/" in rest:
                continue
            if key not in seen:
                seen.add(key)
                entries.append(SemanticUri.parse(key))
        return entries

    def read_text(self, uri: object) -> str:
        return self.files[str(uri)]

    def write_text(self, uri: object, text: str) -> None:
        self.files[str(uri)] = text

    def try_get_physical_path(self, uri: object) -> Optional[str]:
        s = str(uri)
        if s in self._physical_paths:
            return self._physical_paths[s]
        scheme = getattr(uri, "scheme", "")
        if scheme in self._physical_paths:
            return self._physical_paths[scheme]
        return None


class _UnitGateCtx:
    """Reusable TaskContext stub for pure-SDK coding gate unit tests."""

    def __init__(
        self,
        vfs: _MemoryVfs,
        *,
        testing: str = "on",
        verify_issues_by_uri: Optional[dict[str, tuple[PlanGateIssue, ...]]] = None,
    ) -> None:
        from core.surface.sdk.advanced import NullProfiler

        self.vfs = vfs
        self.profiler = NullProfiler()
        self._testing = testing
        self._verify_issues_by_uri = verify_issues_by_uri or {}
        self.seen_ignore_extra: list[bool] = []

    def load_config(self, _cls: object) -> object:
        from yscb.agents_workflow_coding.sdk import AwCodingConfig

        return AwCodingConfig(testing=self._testing)  # type: ignore[arg-type]

    def call(self, _ref: object, req: object) -> object:
        from agents_workflow_coding import gates
        from core.surface.sdk import TaskOutcome
        from yscb.agents_workflow.sdk import VerifyMarkdownOutput

        self.seen_ignore_extra.append(bool(getattr(req, "ignore_extra_sections", False)))
        file_uri = str(getattr(req, "file_uri"))
        text = self.vfs.files[file_uri]
        sec_bodies: dict[str, str] = {}
        unchecked_by_sec: dict[str, int] = {}
        for sec_num, h2_re in (
            ("0", gates._H2_SEC0_RE),
            ("1", gates._H2_SEC1_RE),
            ("2", gates._H2_SEC2_RE),
            ("3", gates._PERF_SEC3_H2_RE),
            ("4", re.compile(r"^##\s+4(?:\.|\s|$)")),
        ):
            sp = gates._find_h2_section_span(text, h2_re)
            if sp is not None:
                lines = text.splitlines()
                body = "\n".join(lines[sp[0] : (sp[1] - 1 if sp[1] is not None else len(lines))])
                sec_bodies[sec_num] = body
                unchecked_by_sec[sec_num] = sum(
                    1
                    for ln in gates._strip_fences_and_comments(body).splitlines()
                    if ln.strip().startswith("- [ ]")
                )
        issues = self._verify_issues_by_uri.get(file_uri, ())
        return TaskOutcome(
            ok=True,
            value=VerifyMarkdownOutput(
                issues=issues,
                unchecked_count=sum(unchecked_by_sec.values()),
                unchecked_by_section=unchecked_by_sec,
                section_bodies=sec_bodies,
            ),
        )


class TestAwCodingGateUnit(LogicalTestFixture):
    """Fast unit tests for coding gate validators, fence handling, and doc checkers."""

    def test_commonmark_nested_fences_and_perf_review_notes_not_false_positive(self) -> None:
        from agents_workflow_coding import gates

        # 1. Nested ``` inside ```` or ~~~ must stay inside fence
        nested_md = (
            "````markdown\n"
            "### [REV-99] Fake inside 4-backtick fence\n"
            "```python\n"
            "x = 1\n"
            "```\n"
            "## 3. Fake H2 still inside 4-backtick fence\n"
            "````\n"
            "### [REV-01] Real revision\n"
            "- **異動檔案**：a.py\n"
            "## 3. Real Stop Reason\n"
        )
        self.assertEqual(gates._extract_active_rev_ids(nested_md), frozenset({"REV-01"}))
        span = gates._find_h2_section_span(nested_md, gates._PERF_SEC3_H2_RE)
        self.assertEqual(span, (10, None))

        # 2. P06 §2 nested fence containing a fake Failed table row is ignored
        sec2 = (
            "~~~markdown\n"
            "```\n"
            "| FT-99 | Failed | ignored inside tilde fence |\n"
            "```\n"
            "~~~\n"
            "| FT-01 | PASS | All fail-closed checks passed |\n"
        )
        self.assertIsNone(gates._verify_p06_sec2_execution_log(sec2))

        # 3. _verify_perf_review_sec1 allows passing notes mentioning fail-closed / error handling
        ok_table = (
            "| Module | Status | Notes |\n"
            "| :--- | :--- | :--- |\n"
            "| core | PASS | 97/97 passed (fail-closed & error handling verified) |\n"
        )
        self.assertIsNone(gates._verify_perf_review_sec1(ok_table))

        # 4. Real failure in status column or nonzero fail count in notes still fails
        bad_status = (
            "| Module | Status | Notes |\n"
            "| :--- | :--- | :--- |\n"
            "| core | Failed | needs fix |\n"
        )
        self.assertIsNotNone(gates._verify_perf_review_sec1(bad_status))

        bad_count = (
            "| Module | Status | Notes |\n"
            "| :--- | :--- | :--- |\n"
            "| core | PASS | 95 passed, 2 failed |\n"
        )
        self.assertIsNotNone(gates._verify_perf_review_sec1(bad_count))

        # 5. Data row containing '狀態' must NOT be misclassified as header or pass FAILED
        data_row_with_status_word = (
            "| Suite | 說明 | 狀態 |\n"
            "| :--- | :--- | :--- |\n"
            "| core | 狀態機回歸 | FAILED |\n"
            "| dev | 全量檢查 | FAILED |\n"
        )
        self.assertIsNotNone(gates._verify_perf_review_sec1(data_row_with_status_word))

    def test_check_coding_docs_companion_spec_rules_and_boundaries(self) -> None:
        """Verify coding.spec_companion checker: normal/nested categories, related_docs#anchor, exclusions, custom/empty docs_root, partial path_prefixes, and strict promotion."""
        from agents_workflow_coding import doc_checkers as checkers
        from yscb.knowledge_db.sdk import (
            DocCheckCategory,
            DocCheckHookRequest,
            DocIssueSeverity,
            ManagedDocRecord,
        )

        docs = (
            # Excluded: root README, _project subtree, empty source_paths, non-overview
            ManagedDocRecord("docs/README.md", ("/docs",), "coding.overview", "active", ("src/a.py",)),
            ManagedDocRecord("docs/_project/README.md", ("/docs",), "coding.overview", "active", ("src/a.py",)),
            ManagedDocRecord("docs/empty_src/README.md", ("/docs",), "coding.overview", "active", ()),
            ManagedDocRecord("docs/topic_only/README.md", ("/docs",), "coding.design", "active", ("src/a.py",)),
            # Satisfied via same-dir active coding.spec
            ManagedDocRecord("docs/core/README.md", ("/docs",), "coding.overview", "active", ("src/core",)),
            ManagedDocRecord("docs/core/spec.md", ("/docs",), "coding.spec", "active", ("src/core",)),
            # Satisfied via nested <Category> + draft coding.spec
            ManagedDocRecord("docs/sub/mod/README.md", ("/docs",), "coding.overview", "active", ("src/sub/mod",)),
            ManagedDocRecord("docs/sub/mod/behavior_spec.md", ("/docs",), "coding.spec", "draft", ("src/sub/mod",)),
            # Satisfied via related_docs with #anchor
            ManagedDocRecord(
                "docs/linked/README.md",
                ("/docs",),
                "coding.overview",
                "active",
                ("src/linked",),
                related_docs=("../core/spec.md#cli-contract",),
            ),
            # Missing companion (archived spec does NOT count)
            ManagedDocRecord("docs/missing/README.md", ("/docs",), "coding.overview", "active", ("src/missing",)),
            ManagedDocRecord("docs/missing/old_spec.md", ("/docs",), "coding.spec", "archived", ("src/missing",)),
            # Prefix boundary test target
            ManagedDocRecord("docs/core_v2/README.md", ("/docs",), "coding.overview", "active", ("src/core_v2",)),
        )

        # Full check (non-strict) -> only docs/missing/README.md and docs/core_v2/README.md emit WARN
        res_full = checkers.run_check_coding_docs(None, DocCheckHookRequest(docs, (), (), False, (), "docs"))  # type: ignore[arg-type]
        self.assertEqual([i.file_path for i in res_full.issues], ["docs/missing/README.md", "docs/core_v2/README.md"])
        self.assertTrue(
            all(
                i.category == DocCheckCategory.CUSTOM_RULE
                and i.rule_id == "coding.missing_spec"
                and i.severity == DocIssueSeverity.WARN
                for i in res_full.issues
            )
        )

        # Strict check promotes WARN -> ERROR
        res_strict = checkers.run_check_coding_docs(None, DocCheckHookRequest(docs, (), (), True, (), "docs"))  # type: ignore[arg-type]
        self.assertTrue(all(i.severity == DocIssueSeverity.ERROR for i in res_strict.issues))

        # Partial path_prefixes=("docs/core/README.md",) sees full corpus spec -> 0 issues; ("docs/core",) does NOT match docs/core_v2
        res_single = checkers.run_check_coding_docs(
            None, DocCheckHookRequest(docs, (), ("docs/core/README.md",), False, (), "docs")  # type: ignore[arg-type]
        )
        self.assertEqual(res_single.issues, ())
        res_dir = checkers.run_check_coding_docs(
            None, DocCheckHookRequest(docs, (), ("docs/core",), False, (), "docs")  # type: ignore[arg-type]
        )
        self.assertEqual(res_dir.issues, ())

        # Custom nested docs_root and empty docs_root == "" (project://)
        custom_docs = (
            ManagedDocRecord("documentation/dev/auth/README.md", ("/docs",), "coding.overview", "active", ("src/auth",)),
        )
        res_custom = checkers.run_check_coding_docs(
            None, DocCheckHookRequest(custom_docs, (), (), False, (), "documentation/dev")  # type: ignore[arg-type]
        )
        self.assertEqual([i.file_path for i in res_custom.issues], ["documentation/dev/auth/README.md"])

        root_docs = (
            ManagedDocRecord("README.md", ("/docs",), "coding.overview", "active", ("src/root",)),
            ManagedDocRecord("billing/README.md", ("/docs",), "coding.overview", "active", ("src/billing",)),
        )
        res_empty_root = checkers.run_check_coding_docs(
            None, DocCheckHookRequest(root_docs, (), (), False, (), "")  # type: ignore[arg-type]
        )
        self.assertEqual([i.file_path for i in res_empty_root.issues], ["billing/README.md"])

        # Reject workspace-escaping '..' & absolute/external related_docs; normalize empty prefixes ('./') to full check
        escape_docs = (
            ManagedDocRecord("docs/core/spec.md", ("/docs",), "coding.spec", "active", ("src/core",)),
            ManagedDocRecord(
                "docs/esc/README.md",
                ("/docs",),
                "coding.overview",
                "active",
                ("src/esc",),
                related_docs=("../../../docs/core/spec.md", "/docs/core/spec.md", "https://example.com/spec.md"),
            ),
        )
        res_esc = checkers.run_check_coding_docs(
            None, DocCheckHookRequest(escape_docs, (), ("./", "/"), False, (), "docs")  # type: ignore[arg-type]
        )
        self.assertEqual([i.file_path for i in res_esc.issues], ["docs/esc/README.md"])

    def test_perf_review_w_flag_scrub_and_fenced_backprop_ignore(self) -> None:
        from agents_workflow_coding import gates

        # -W error::ResourceWarning in perf_summary §2 must not trigger false-positive FAIL/ERROR detection
        sec2_clean = "| `dev test dev -j 2` (`-W error::ResourceWarning`) | 74/74 Passed |\n"
        scrubbed = gates._PYTHON_W_FLAG_RE.sub("", sec2_clean)
        self.assertIsNone(gates._SEC2_BAD_STATUS_RE.search(scrubbed))
        self.assertIsNotNone(gates._SEC2_BAD_STATUS_RE.search("| `dev test` | FAIL (1 failed) |\n"))
        self.assertIsNotNone(gates._SEC2_BAD_STATUS_RE.search("| `dev test` | ERROR |\n"))

        # Fenced Major deviation example must be ignored; real unfenced Major without 已回寫 must fail
        fenced_only = (
            "## 2. 實作偏差紀錄表\n\n"
            "```markdown\n"
            "| TASK-01 | Major | Example only | 待補 |\n"
            "```\n"
        )
        self.assertEqual(gates._check_backprop_deviations("P05_task.md", fenced_only), ())
        real_major = (
            "## 2. 實作偏差紀錄表\n\n"
            "| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |\n"
            "| :--- | :---: | :--- | :--- |\n"
            "| TASK-01 | Major | Changed signature | 待補 |\n"
        )
        issues = gates._check_backprop_deviations("P05_task.md", real_major)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].category, "BACKPROP")

        # _format_template_ref resolves aw.template:// to project-relative display path when available
        fake_ctx = _UnitGateCtx(
            _MemoryVfs(
                physical_paths={
                    "project": "/ws/proj",
                    "aw.template://P06_test_plan.tmpl.md": (
                        "/ws/proj/yscb/storage.local/agents-workflow/published/templates/P06_test_plan.tmpl.md"
                    ),
                }
            )
        )
        self.assertEqual(
            gates._format_template_ref(fake_ctx, "P06_test_plan.tmpl.md"),  # type: ignore[arg-type]
            "yscb/storage.local/agents-workflow/published/templates/P06_test_plan.tmpl.md",
        )

    def test_iterate_dev_painless_upgrade_and_nway_single_rev_exclusion(self) -> None:
        from agents_workflow_coding import gates
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import (
            LedgerStepSnapshot,
            PlanGateRequest,
            PlanPrepareRequest,
        )

        plan_dir = SemanticUri.parse("aw.plans://coexist_plan")
        rev_uri = plan_dir.join("revision_log.md")
        p06_uri = plan_dir.join("P06_test_plan.md")
        tpl_uri = SemanticUri("aw.template", "iterate_revision_log.tmpl.md")

        files: dict[str, str] = {
            str(tpl_uri): (
                "# 特別授權高頻迭代紀錄書\n\n"
                "## 0. 特別授權聲明 (Special Authorization Scope)\n\n"
                "- **授權範圍與目標**：[待填寫：範疇]\n\n"
                "---\n\n"
                "## 1. 迭代紀錄清單 (Short-Cycle Iterations)\n\n"
                "[待填寫：紀錄]\n\n"
                "---\n\n"
                "## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)\n\n"
                "- [ ] 開發者確認高頻迭代結束，進入 code.p06 驗收\n"
            ),
            str(rev_uri): (
                "# 快速迭代紀錄書 (Revision Log)\n\n"
                "> 建立日期：2026-12-28\n"
                "> 狀態帳本：[plan.md](./plan.md)\n\n"
                "## 1. 迭代紀錄清單\n\n"
                "### [REV-01] Initial aw.revision fix\n"
                "- **異動檔案**：a.py\n"
                "- **變更摘要**：small tweak\n"
                "- **驗證結果**：pass\n"
                "- [x] 完成變更與回歸驗證\n"
            ),
        }
        ctx = _UnitGateCtx(_MemoryVfs(files))

        # 1. Painless in-place upgrade preserves REV-01 and inserts §0 and §2 without injecting placeholders in §1
        prep = gates.run_prepare_iterate_dev(
            ctx,  # type: ignore[arg-type]
            PlanPrepareRequest(plan_dir=plan_dir, step_id="code.iterate-dev", raw_param=None, outputs=(), ledger_steps=()),
        )
        self.assertEqual(prep.files, ("revision_log.md",))
        upgraded = files[str(rev_uri)]
        self.assertIn("### [REV-01] Initial aw.revision fix", upgraded)
        self.assertLess(upgraded.index("## 0. 特別授權聲明"), upgraded.index("## 1. 迭代紀錄清單"))
        self.assertLess(upgraded.index("### [REV-01]"), upgraded.index("## 2. 迭代結束與進入驗收確認"))
        sec1_sp = gates._find_h2_section_span(upgraded, gates._H2_SEC1_RE)
        self.assertIsNotNone(sec1_sp)
        sec1_lines = upgraded.splitlines()[sec1_sp[0] : (sec1_sp[1] - 1 if sec1_sp[1] is not None else None)]  # type: ignore[index]
        self.assertNotIn("[待填寫", "\n".join(sec1_lines))

        # 2. Cannot piggyback on aw.revision#01: iterate-dev requires at least one iterate-owned REV-XX
        ledger = (
            LedgerStepSnapshot("aw.revision#01", "aw.revision", None, "01", "passed", "", ("revision_log.md",)),
            LedgerStepSnapshot("code.iterate-dev", "code.iterate-dev", None, None, "active", "", ("revision_log.md",)),
            LedgerStepSnapshot("code.p06", "code.p06", None, None, "pending", "", ()),
            LedgerStepSnapshot("aw.revision#03", "aw.revision", None, "03", "pending", "", ("revision_log.md",)),
            LedgerStepSnapshot("docs.rev#04", "docs.rev", None, "04", "pending", "", ("revision_log.md",)),
        )
        res_empty = gates.run_gate_iterate_dev(
            ctx,  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.iterate-dev", "code.iterate-dev", None, (), ledger),
        )
        self.assertEqual(res_empty.status, "FAIL")
        self.assertTrue(any("REV-02" in i.fix_hint for i in res_empty.issues))
        self.assertTrue(ctx.seen_ignore_extra[-1])

        # 3. Add iterate-owned REV-02 + unfilled single-step REV-03 (aw.revision) & REV-04 (3rd-party docs.rev) + extra §3
        files[str(rev_uri)] = (
            "# 特別授權高頻迭代紀錄書\n\n"
            "## 0. 特別授權聲明\n\n"
            "- **授權範圍**：scoped\n\n"
            "## 1. 迭代紀錄清單 (Short-Cycle Iterations)\n\n"
            "### [REV-01] Initial aw.revision fix\n"
            "- **異動檔案**：a.py\n"
            "- **變更摘要**：small tweak\n"
            "- **驗證結果**：pass\n"
            "- [x] 完成變更與回歸驗證\n\n"
            "### [REV-02] Iterate round\n"
            "- **異動檔案**：b.py\n"
            "- **變更摘要**：iterate change\n"
            "- **實機驗證結果**：passed\n\n"
            "### [REV-03] Unfilled post-iterate aw.revision\n"
            "- **異動檔案**：\n"
            "- [ ] 完成變更與回歸驗證\n\n"
            "### [REV-04] Unfilled 3rd-party single-rev\n"
            "- **異動檔案**：\n\n"
            "## 2. 迭代結束與進入驗收確認\n\n"
            "- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收\n\n"
            "## 3. Third-Party Extension\n\n"
            "- [待填寫：other module]\n"
        )
        res_ok = gates.run_gate_iterate_dev(
            ctx,  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.iterate-dev", "code.iterate-dev", None, (), ledger),
        )
        self.assertEqual(res_ok.status, "PASS", f"Unexpected issues: {res_ok.issues}")

        # 4. code.p06 traces ONLY iterate-owned REV-02 (excludes REV-01, REV-03, and 3rd-party REV-04)
        files[str(p06_uri)] = (
            "# P06\n\n"
            "## 1. 測試矩陣\n\n"
            "| FT-01 | REV-02 | test_ok |\n\n"
            "## 2. 實測日誌\n\n"
            "| `dev test` | 1/1 Passed |\n\n"
            "## 3. 驗收簽核\n\n"
            "- [x] 開發者確認 [測試通過]\n"
        )
        res_p06 = gates.run_gate_p06(
            ctx,  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p06", "code.p06", None, (), ledger),
        )
        self.assertEqual(res_p06.status, "PASS", f"Unexpected P06 issues: {res_p06.issues}")

    def test_bilingual_en_templates_gates_and_prepare_iterate_dev(self) -> None:
        """Verify English templates pass P05 BACKPROP, P06 UX verdicts, iterate prepare/gate, and perf-loop gates."""
        from agents_workflow_coding import gates
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import PlanPrepareRequest

        # 1. English P05 BACKPROP (Severity header + Synced / Back-propagated)
        en_p05_fail = (
            "## 2. Implementation Deviations\n\n"
            "| Task ID | Severity | Deviation Description & Rationale | Resolution & Sync Status |\n"
            "| :--- | :---: | :--- | :--- |\n"
            "| TASK-01 | Major | Changed signature | Pending update |\n"
        )
        self.assertEqual(len(gates._check_backprop_deviations("P05_task.md", en_p05_fail)), 1)
        self.assertEqual(
            gates._check_backprop_deviations("P05_task.md", en_p05_fail.replace("Pending update", "Synced to P03")),
            (),
        )
        self.assertEqual(
            gates._check_backprop_deviations("P05_task.md", en_p05_fail.replace("Pending update", "Back-propagated §3")),
            (),
        )

        # 2. English P06 §2 header & §3 [PASSED] / [SKIPPED/WAIVED] verdicts
        en_sec2 = (
            "| Test ID | Execution Status | Real Execution Log Summary | Verified At |\n"
            "| :--- | :---: | :--- | :---: |\n"
            "| **FT-01** | Passed | 12/12 passed | 2026-12-28 08:00 |\n"
        )
        self.assertIsNone(gates._verify_p06_sec2_execution_log(en_sec2))
        self.assertIsNotNone(gates._CHECKED_UX_VERDICT_RE.search("- [x] **UX-01**: Verified [PASSED]"))
        self.assertIsNotNone(gates._CHECKED_UX_VERDICT_RE.search("- [x] **UX-01**: Batch waived [SKIPPED/WAIVED]"))
        self.assertIsNone(gates._CHECKED_UX_VERDICT_RE.search("- [x] **UX-01**: Looks good"))

        # 3. English iterate_revision_log prepare & empty-field check
        plan_dir = SemanticUri.parse("aw.plans://en_iter")
        rev_uri = plan_dir.join("revision_log.md")
        tpl_uri = SemanticUri("aw.template", "iterate_revision_log.tmpl.md")
        en_tpl_path = (
            Path(__file__).resolve().parent.parent
            / "assets"
            / "templates"
            / "en"
            / "iterate_revision_log.tmpl.md"
        )
        files: dict[str, str] = {
            str(tpl_uri): en_tpl_path.read_text(encoding="utf-8"),
            str(rev_uri): (
                "# Revision Log\n\n"
                "## 1. Short-Cycle Iterations\n\n"
                "### [REV-01] Initial change\n"
                "- **Modified Files**: `src/a.py`\n"
                "- **Change Summary**: Updated parser\n"
                "- **Verification Results**: 10/10 passed\n"
            ),
        }

        en_ctx = _UnitGateCtx(_MemoryVfs(files))
        gates.run_prepare_iterate_dev(
            en_ctx,  # type: ignore[arg-type]
            PlanPrepareRequest(plan_dir=plan_dir, step_id="code.iterate-dev", raw_param=None, outputs=(), ledger_steps=()),
        )
        upgraded = files[str(rev_uri)]
        self.assertIn("## 0. Special Authorization Scope", upgraded)
        self.assertIn("## 2. Iteration Handoff Gate", upgraded)
        self.assertLess(upgraded.index("## 0. Special Authorization Scope"), upgraded.index("## 1. Short-Cycle Iterations"))

        en_empty_rev = "### [REV-02] Incomplete\n- **Modified Files**: \n- **Change Summary**: ok\n"
        self.assertTrue(any(i.category == "EMPTY_FIELD" for i in gates._verify_iterate_rev_sections(en_empty_rev)))
        en_ok_rev = "### [REV-02] Complete\n- **Modified Files**: `a.py`\n- **Change Summary**: ok\n- **Verification Results**: pass\n"
        self.assertEqual(gates._verify_iterate_rev_sections(en_ok_rev), ())

        # 4. English perf-loop sign-off & experiment table regexes
        self.assertIsNotNone(gates._PERF_LAUNCH_CHECKED_RE.search("- [x] `[LAUNCH AUTHORIZED]`: Go"))
        self.assertIsNotNone(gates._PERF_ABORT_CHECKED_RE.search("- [x] `[PREFLIGHT FAILED/ABORTED]`: Stop"))
        self.assertIsNotNone(gates._PERF_REVIEW_PASS_RE.search("- [x] `[ACCEPTED]`: Ship"))
        self.assertIsNotNone(gates._PERF_REVIEW_REJECT_RE.search("- [x] `[REWORK REQUIRED]`: Fix"))
        en_exp_tbl = (
            "| Round | UTC Time | Type | Target | Hypothesis | Metric | Regression | Verdict | Commit |\n"
            "| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |\n"
            "| R01 | 08:15 | Exit A | `a.py::fn` | cache | 10ms -> 6ms | Passed | KEEP | `abc1234` |\n"
        )
        self.assertTrue(gates._has_perf_experiment_row(en_exp_tbl))
        self.assertFalse(
            gates._has_perf_experiment_row(
                "| Round | Verdict |\n| :--- | :---: |\n"
            )
        )
        self.assertTrue(gates._has_perf_experiment_row("All deferred to Exit B; zero keep."))
        self.assertIsNotNone(gates._PERF_PENDING_STOP_RE.search("Still in progress"))

    def test_fenced_signoff_bypass_blocked_in_p06_and_iterate_dev(self) -> None:
        """Fenced code examples or HTML comments containing checked sign-off boxes must never bypass gates."""
        from agents_workflow_coding import gates
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import PlanGateRequest

        plan_dir = SemanticUri.parse("aw.plans://fence_bypass_guard")
        p06_uri = plan_dir.join("P06_test_plan.md")
        rev_uri = plan_dir.join("revision_log.md")

        p06_head = (
            "# P06\n\n"
            "## 1. 測試矩陣\n\n"
            "| **FT-01** | Unit | Verify guard | FR-01 | unit |\n\n"
            "## 2. 實測紀錄\n\n"
            "| **FT-01** | Passed | 5/5 passed | 2026-12-30 |\n\n"
            "## 3. 驗收簽核\n\n"
        )
        for fake_sec3 in (
            "```markdown\n- [x] **UX-01**: [PASSED]\n```\n",
            "~~~markdown\n- [x] **UX-01**：[測試通過]\n~~~\n",
            "````markdown\n```\n- [x] **UX-01**: [PASSED]\n```\n````\n",
            "<!-- - [x] **UX-01**: [PASSED] -->\n",
        ):
            files = {str(p06_uri): p06_head + fake_sec3}
            res = gates.run_gate_p06(
                _UnitGateCtx(_MemoryVfs(files)),  # type: ignore[arg-type]
                PlanGateRequest(plan_dir, "code.p06", "code.p06", None, (), ()),
            )
            self.assertEqual(res.status, "FAIL", f"Expected FAIL for fenced P06 §3: {fake_sec3!r}")
            self.assertTrue(any(i.category == "UX_VERDICT" for i in res.issues), res.issues)

        # Real unfenced sign-off alongside fenced example passes
        files_ok = {
            str(p06_uri): p06_head
            + "```markdown\n- [x] **UX-01**: [PASSED]\n```\n- [x] **UX-01**: [PASSED] confirmed\n"
        }
        res_p06_ok = gates.run_gate_p06(
            _UnitGateCtx(_MemoryVfs(files_ok)),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p06", "code.p06", None, (), ()),
        )
        self.assertEqual(res_p06_ok.status, "PASS", res_p06_ok.issues)

        rev_head = (
            "# Iterate Log\n\n"
            "## 0. Scope\n\n- Scoped work\n\n"
            "## 1. Short-Cycle Iterations\n\n"
            "### [REV-01] Fix fence bypass\n"
            "- **Modified Files**: `gates.py`\n"
            "- **Change Summary**: Strip fences before sign-off check\n"
            "- **Verification Results**: 5/5 passed\n\n"
            "## 2. Iteration Handoff Gate\n\n"
        )
        for fake_sec2 in (
            "```markdown\n- [x] [PASSED]\n```\n",
            "~~~markdown\n- [x] 開發者確認高頻迭代結束\n~~~\n",
            "<!-- - [x] [PASSED] -->\n",
        ):
            files = {str(rev_uri): rev_head + fake_sec2}
            res = gates.run_gate_iterate_dev(
                _UnitGateCtx(_MemoryVfs(files)),  # type: ignore[arg-type]
                PlanGateRequest(plan_dir, "code.iterate-dev", "code.iterate-dev", None, (), ()),
            )
            self.assertEqual(res.status, "FAIL", f"Expected FAIL for fenced iterate-dev §2: {fake_sec2!r}")
            self.assertTrue(any(i.category == "SIGN_OFF" for i in res.issues), res.issues)

        files_rev_ok = {
            str(rev_uri): rev_head
            + "```markdown\n- [x] [PASSED]\n```\n- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收\n"
        }
        res_rev_ok = gates.run_gate_iterate_dev(
            _UnitGateCtx(_MemoryVfs(files_rev_ok)),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.iterate-dev", "code.iterate-dev", None, (), ()),
        )
        self.assertEqual(res_rev_ok.status, "PASS", res_rev_ok.issues)

    def test_zh_tw_failure_terms_and_p06_sec2_all_rows_must_pass(self) -> None:
        """Traditional Chinese failure/pending words and mixed pass + fail/blank rows in P06 §2 must fail."""
        from agents_workflow_coding import gates
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import PlanGateRequest

        tbl_hdr = (
            "| 測試編號 | 執行狀態 | 摘要 | 時間 |\n"
            "| :--- | :---: | :--- | :---: |\n"
        )
        # Every Traditional Chinese failure/pending word fails both standalone and behind a passing row
        for bad_term in ("失敗", "未通過", "不通過", "待執行", "進行中", "錯誤", "2 項失敗"):
            single = tbl_hdr + f"| **FT-01** | {bad_term} | detail | 2026-12-30 |\n"
            self.assertIsNotNone(gates._verify_p06_sec2_execution_log(single), f"Should reject {bad_term!r}")
            mixed = tbl_hdr + "| **FT-01** | Passed | 5/5 passed | 2026-12-30 |\n" + f"| **FT-02** | {bad_term} | detail | 2026-12-30 |\n"
            self.assertIsNotNone(gates._verify_p06_sec2_execution_log(mixed), f"Mixed table should reject {bad_term!r}")

        # Passing row must never hide blank, placeholder-dash, or unrecognized status rows
        for incomplete_row in (
            "| **FT-02** | | | |\n",
            "| **FT-02** | — | skipped | 2026-12-30 |\n",
            "| **FT-02** | TBD | waiting | 2026-12-30 |\n",
            "| | | | |\n",
        ):
            mixed = tbl_hdr + "| **FT-01** | Passed | 5/5 passed | 2026-12-30 |\n" + incomplete_row
            self.assertIsNotNone(gates._verify_p06_sec2_execution_log(mixed), f"Should reject row {incomplete_row!r}")

        # End-to-end gate check surfaces FAIL [TEST_EXECUTION] on mixed pass + blank row
        plan_dir = SemanticUri.parse("aw.plans://p06_mixed_rows")
        p06_uri = plan_dir.join("P06_test_plan.md")
        files = {
            str(p06_uri): (
                "# P06\n\n## 1. 測試矩陣\n\n| **FT-01** | Unit | ok | FR-01 | unit |\n\n"
                "## 2. 實測紀錄\n\n"
                + tbl_hdr
                + "| **FT-01** | Passed | 5/5 passed | 2026-12-30 |\n"
                + "| **FT-02** | | | |\n\n"
                + "## 3. 驗收簽核\n\n- [x] **UX-01**：[測試通過]\n"
            )
        }
        res_mixed = gates.run_gate_p06(
            _UnitGateCtx(_MemoryVfs(files)),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p06", "code.p06", None, (), ()),
        )
        self.assertEqual(res_mixed.status, "FAIL")
        self.assertTrue(any(i.category == "TEST_EXECUTION" for i in res_mixed.issues), res_mixed.issues)

        # Positive Chinese passing rows + zero-failure notes + template blockquote prose pass cleanly
        all_ok = (
            tbl_hdr
            + "| **FT-01** | 通過 | 10/10 通過（0 失敗、0 錯誤） | 2026-12-30 |\n"
            + "| **FT-02** | Passed | All green | 2026-12-30 |\n"
        )
        self.assertIsNone(gates._verify_p06_sec2_execution_log(all_ok))
        prose_with_quote = "> 若失敗須記錄根因並原地修復重跑\n\n全量回歸 12/12 通過（0 失敗、0 錯誤）。\n"
        self.assertIsNone(gates._verify_p06_sec2_execution_log(prose_with_quote))

        # perf-review §1 rejects Traditional Chinese failure/pending status and nonzero Chinese fail counts
        for bad_perf in (
            "| 模組 | 狀態 | 備註 |\n| :--- | :--- | :--- |\n| core | 未通過 | 需修復 |\n",
            "| 模組 | 狀態 | 備註 |\n| :--- | :--- | :--- |\n| core | 待執行 | 尚未跑 |\n",
            "| 模組 | 狀態 | 備註 |\n| :--- | :--- | :--- |\n| core | PASS | 10 通過，2 項失敗 |\n",
            "| 模組 | 狀態 | 備註 |\n| :--- | :--- | :--- |\n| core | 進行中 | 執行中 |\n",
        ):
            self.assertIsNotNone(gates._verify_perf_review_sec1(bad_perf), f"Should reject {bad_perf!r}")

    def test_carrier_invalid_range_p04_split_traceability_and_perf_boundaries(self) -> None:
        """Cover invalid auto carrier ranges, split P04 traceability/exemption, perf-run missing/placeholder, and host entry residue."""
        from agents_workflow_coding import gates
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import PlanGateRequest

        plan_dir = SemanticUri.parse("aw.plans://boundary_suite")

        # 1. _resolve_phase_carrier rejects invalid auto-merged phase ranges with FAIL [INVALID_CARRIER]
        for bad_name in ("P05-01_auto.md", "P02-02_auto.md", "P01-06_auto.md", "P00-03_auto.md"):
            vfs = _MemoryVfs({str(plan_dir.join(bad_name)): "# Invalid\n"})
            ctx = _UnitGateCtx(vfs)
            res_car = gates._resolve_phase_carrier(ctx, plan_dir, 1)  # type: ignore[arg-type]
            self.assertEqual(res_car.status, "FAIL", bad_name)
            self.assertTrue(any(i.category == "INVALID_CARRIER" for i in res_car.issues), res_car.issues)
            gate_res = gates.run_gate_p01(
                ctx,  # type: ignore[arg-type]
                PlanGateRequest(plan_dir, "code.p01", "code.p01", None, (), ()),
            )
            self.assertEqual(gate_res.status, "FAIL")
            self.assertTrue(any(i.category == "INVALID_CARRIER" for i in gate_res.issues), gate_res.issues)

        # 2. Split run_gate_p04: missing P06 -> COMPANION; missing ID -> TRACEABILITY; testing="off" -> PASS; mapped -> PASS
        p01_uri = plan_dir.join("P01_requirements_spec.md")
        p04_uri = plan_dir.join("P04_implementation_plan.md")
        p06_uri = plan_dir.join("P06_test_plan.md")
        base_split = {
            str(p01_uri): "# P01\n\n## 1. Functional\n\n| **FR-01** | Alpha |\n| **FR-02** | Beta |\n",
            str(p04_uri): "# P04\n\n## 1. Steps\n\n- [x] Ready\n",
        }
        res_comp = gates.run_gate_p04(
            _UnitGateCtx(_MemoryVfs(dict(base_split))),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p04", "code.p04", None, (), ()),
        )
        self.assertEqual(res_comp.status, "FAIL")
        self.assertTrue(any(i.category == "COMPANION" for i in res_comp.issues), res_comp.issues)

        partial_p06 = dict(base_split)
        partial_p06[str(p06_uri)] = "# P06\n\n## 1. Cases\n\n| **FT-01** | FR-01 |\n"
        res_trace = gates.run_gate_p04(
            _UnitGateCtx(_MemoryVfs(partial_p06), testing="on"),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p04", "code.p04", None, (), ()),
        )
        self.assertEqual(res_trace.status, "FAIL")
        self.assertTrue(
            any(i.category == "TRACEABILITY" and "FR-02" in i.message for i in res_trace.issues),
            res_trace.issues,
        )

        res_off = gates.run_gate_p04(
            _UnitGateCtx(_MemoryVfs(partial_p06), testing="off"),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p04", "code.p04", None, (), ()),
        )
        self.assertEqual(res_off.status, "PASS", res_off.issues)

        full_p06 = dict(base_split)
        full_p06[str(p06_uri)] = "# P06\n\n## 1. Cases\n\n| **FT-01** | FR-01, FR-02 |\n"
        res_p04_ok = gates.run_gate_p04(
            _UnitGateCtx(_MemoryVfs(full_p06), testing="on"),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.p04", "code.p04", None, (), ()),
        )
        self.assertEqual(res_p04_ok.status, "PASS", res_p04_ok.issues)

        # 3. run_gate_perf_run: missing experiment_log -> COMPANION; placeholder outside §3 -> FAIL; placeholder in §3 -> IN_PROGRESS
        log_uri = plan_dir.join("experiment_log.md")
        audit_uri = plan_dir.join("deferred_audit.md")
        audit_doc = "# Deferred Audit\n\n## 1. Summary\n\n無待審計項目\n"
        log_doc = (
            "# Experiment Log\n\n"
            "## 0. Baseline\n\n- P50 = 20ms\n\n"
            "## 1. Iterations\n\n"
            "| Round | Verdict |\n| :--- | :---: |\n| R01 | KEEP |\n\n"
            "## 2. Notes\n\nDone.\n\n"
            "## 3. Stop Reason\n\nReached round cap.\n"
        )
        res_no_log = gates.run_gate_perf_run(
            _UnitGateCtx(_MemoryVfs({str(audit_uri): audit_doc})),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.perf-run", "code.perf-run", None, (), ()),
        )
        self.assertEqual(res_no_log.status, "FAIL")
        self.assertTrue(
            any(i.category == "COMPANION" and i.file == "experiment_log.md" for i in res_no_log.issues),
            res_no_log.issues,
        )

        ph_sec1 = PlanGateIssue("experiment_log.md", "PLACEHOLDER", "Unfilled placeholder in §1", "Fill §1", line=7)
        res_ph_hard = gates.run_gate_perf_run(
            _UnitGateCtx(_MemoryVfs({str(audit_uri): audit_doc, str(log_uri): log_doc}), verify_issues_by_uri={str(log_uri): (ph_sec1,)}),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.perf-run", "code.perf-run", None, (), ()),
        )
        self.assertEqual(res_ph_hard.status, "FAIL")
        self.assertTrue(any(i.category == "PLACEHOLDER" for i in res_ph_hard.issues), res_ph_hard.issues)

        sec3_line = gates._find_h2_section_span(log_doc, gates._PERF_SEC3_H2_RE)
        self.assertIsNotNone(sec3_line)
        ph_sec3 = PlanGateIssue("experiment_log.md", "PLACEHOLDER", "Unfilled stop reason", "Fill §3", line=sec3_line[0] + 1)  # type: ignore[index]
        res_ph_sec3 = gates.run_gate_perf_run(
            _UnitGateCtx(_MemoryVfs({str(audit_uri): audit_doc, str(log_uri): log_doc}), verify_issues_by_uri={str(log_uri): (ph_sec3,)}),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.perf-run", "code.perf-run", None, (), ()),
        )
        self.assertEqual(res_ph_sec3.status, "IN_PROGRESS")
        self.assertTrue(any(i.category == "LOOP_ACTIVE" for i in res_ph_sec3.issues), res_ph_sec3.issues)

        # 4. run_gate_perf_review: residual YSCB_TEMP_LOOP_GOAL in CLAUDE.md and GEMINI.md -> FAIL [TEMP_GOAL_RESIDUAL]
        summary_uri = plan_dir.join("perf_summary.md")
        summary_doc = (
            "# Summary\n\n"
            "## 1. Final Regression\n\n- 48/48 passed, 0 failed\n\n"
            "## 2. Quantitative Results\n\n- 1 KEEP, -20% latency\n\n"
            "## 3. Exit B\n\n- None\n\n"
            "## 4. Sign-Off\n\n- [x] `[ACCEPTED]`: Ship\n"
        )
        for host_file in ("CLAUDE.md", "GEMINI.md"):
            vfs = _MemoryVfs(
                {
                    str(summary_uri): summary_doc,
                    f"project://{host_file}": "<!-- === YSCB_TEMP_LOOP_GOAL BEGIN === -->\nTemp\n",
                }
            )
            res_res = gates.run_gate_perf_review(
                _UnitGateCtx(vfs),  # type: ignore[arg-type]
                PlanGateRequest(plan_dir, "code.perf-review", "code.perf-review", None, (), ()),
            )
            self.assertEqual(res_res.status, "FAIL", host_file)
            self.assertTrue(
                any(i.category == "TEMP_GOAL_RESIDUAL" and i.file == host_file for i in res_res.issues),
                res_res.issues,
            )

        res_clean = gates.run_gate_perf_review(
            _UnitGateCtx(_MemoryVfs({str(summary_uri): summary_doc, "project://CLAUDE.md": "# Clean\n", "project://GEMINI.md": "# Clean\n"})),  # type: ignore[arg-type]
            PlanGateRequest(plan_dir, "code.perf-review", "code.perf-review", None, (), ()),
        )
        self.assertEqual(res_clean.status, "PASS", res_clean.issues)
