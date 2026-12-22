"""End-to-end tests for agents-workflow-coding 2.0 (10 pure-SDK gates, code.research wiring, code.iterate, and subagents prune)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.surface.sdk import ErrorCode, TaskRef
from core.surface.sdk.advanced import TaskId
from dev.testing import (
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


@dataclass(frozen=True, slots=True)
class _PlanMutOut:
    plan_rel: str
    active_step: Optional[str]
    added_or_changed: tuple[str, ...]
    message: str


@dataclass(frozen=True, slots=True)
class _PlanSelIn:
    plan: Optional[str] = None
    model: Optional[str] = None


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


@dataclass(frozen=True, slots=True)
class _WfShowIn:
    node_ref: str


@dataclass(frozen=True, slots=True)
class _WfShowOut:
    title: str
    lines: tuple[str, ...]


_REL_REF = TaskRef(TaskId("agents-workflow.release_cmd"), _ReleaseIn, _ReleaseOut)
_TSET_REF = TaskRef(TaskId("agents-workflow.target_set"), _TargetSetIn, _ReleaseOut)
_NEW_REF = TaskRef(TaskId("agents-workflow.plan_new"), _PlanNewIn, _PlanMutOut)
_CHK_REF = TaskRef(TaskId("agents-workflow.plan_check"), _PlanSelIn, _PlanCheckOut)
_WFS_REF = TaskRef(TaskId("agents-workflow.workflow_show"), _WfShowIn, _WfShowOut)


class TestAwCodingPackagingAndGatesE2E(WorkspaceTestFixture):
    """Full-chain E2E verification for agents-workflow-coding 2.0 packaging and 10 pure-SDK gates."""

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_p03_subagents_off_prunes_delegation_keeps_blind_subagent_and_4_hosts_zero_warnings(self) -> None:
        with self.client() as cli:
            r_auto = assert_outcome_ok(
                self,
                cli.call(_TSET_REF, _TargetSetIn(targets=("antigravity", "claude", "opencode", "codex"))),
            )
            self.assertTrue(r_auto.ok, f"Release errors: {r_auto.errors}")
            self.assertEqual(r_auto.warnings, (), f"Unexpected warnings: {r_auto.warnings}")

            del_ref = self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "exploration-and-delegation.md"
            self.assertTrue(del_ref.is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "standards-testing" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "code-optimizer" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "test-optimizer" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "blind-subagent" / "SKILL.md").is_file())
            self.assertFalse((self.sandbox.project_dir / ".agents" / "skills" / "code-exploration").exists())
            self.assertFalse((self.sandbox.project_dir / ".agents" / "skills" / "testing-sop").exists())

            coding_docs_ref = self.sandbox.project_dir / ".agents" / "skills" / "standards-docs" / "references" / "coding-docs.md"
            iterate_ref = self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_iterate_dev.md"
            self.assertTrue(coding_docs_ref.is_file())
            self.assertTrue(iterate_ref.is_file())
            coding_docs_text = coding_docs_ref.read_text(encoding="utf-8")
            self.assertIn("領域概念模型", coding_docs_text)
            self.assertIn("DESIGN_NOTES.md", coding_docs_text)
            iterate_text = iterate_ref.read_text(encoding="utf-8")
            self.assertIn("code.iterate-dev", iterate_text)
            self.assertIn("REV-01", iterate_text)

            # Verify manual-ast skill, minimal AGENTS.md routing, and ast usage_guide @{task} expansion
            ast_text = (self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("ast outline", ast_text)
            self.assertIn("ast slice", ast_text)
            self.assertIn("ast impact", ast_text)
            self.assertIn("ast refs", ast_text)
            self.assertNotIn("@{task}", ast_text)
            self.assertNotIn("@{slot}", ast_text)
            agents_md = (self.sandbox.project_dir / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("manual-ast", agents_md)
            self.assertNotIn("standards-testing", agents_md)
            self.assertNotIn("code-exploration", agents_md)
            self.assertNotIn("testing-sop", agents_md)
            how_to = (self.sandbox.project_dir / ".agents" / "skills" / "how-to-yscb" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("ast outline", how_to)
            self.assertNotIn("`yscb ast ", how_to)
            self.assertNotIn("@{task}", how_to)
            auto_fp = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "references" / "code_auto_fastpath.md").read_text(encoding="utf-8")
            self.assertIn("測試期（強制先讀）", auto_fp)
            self.assertIn("standards-testing", auto_fp)
            self.assertIn("空跑 0 測試", auto_fp)
            auto_skill = (self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("standards-testing", auto_skill)
            self.assertIn("code_auto_fastpath.md", auto_skill)
            self.assertNotIn("testing-sop", auto_skill)

            # Switch agents-workflow-coding:subagents = "off" -> exploration-and-delegation.md auto-pruned, blind-subagent & manual-ast stay live!
            self.set_module_config("agents-workflow-coding", {"subagents": "off"}, local=False)
            r_off = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r_off.ok, f"Off-mode release errors: {r_off.errors}")
            self.assertEqual(r_off.warnings, (), f"Off-mode warnings: {r_off.warnings}")
            self.assertFalse(del_ref.exists())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "manual-ast" / "SKILL.md").is_file())
            self.assertTrue((self.sandbox.project_dir / ".agents" / "skills" / "blind-subagent" / "SKILL.md").is_file())
            p04_ref = (self.sandbox.project_dir / ".agents" / "skills" / "plan" / "references" / "code_p04_plan.md").read_text(encoding="utf-8")
            self.assertIn("純內聯自檢", p04_ref)
            self.assertNotIn("盲審委派", p04_ref)

    @e2e_test
    @test_timeout(120000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_s01_to_s08_code_full_merged_split_conflict_backprop_p06_and_code_research(self) -> None:
        with self.client() as cli:
            r0 = assert_outcome_ok(self, cli.call(_REL_REF, _ReleaseIn()))
            self.assertTrue(r0.ok, f"Init release errors: {r0.errors}")

            # 1) code.research@ipc 7-step topological wiring order
            wf_r = assert_outcome_ok(self, cli.call(_WFS_REF, _WfShowIn(node_ref="code.research@ipc")))
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf_r.lines],
                [
                    "aw.research-frame@ipc",
                    "aw.research-evidence@ipc",
                    "code.r-verify-api@ipc",
                    "aw.research-analyze@ipc",
                    "aw.research-challenge@ipc",
                    "code.r-impact@ipc",
                    "aw.research-conclude@ipc",
                ],
            )
            res_plan = assert_outcome_ok(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="ipc_res", steps=("code.research@ipc", "aw.close"))),
            )
            r_dir = self.sandbox.project_dir / "plans" / res_plan.plan_rel
            self.assertTrue((r_dir / "plan.md").is_file())
            (r_dir / "R01_ipc.md").write_text(
                "# 深度技術與方案調研報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-21  \n> **計畫帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 命題拆解與評估判準 (Problem Framing & Criteria)\n\nBound IPC framing latency.\n\n"
                "## 2. 現況基線與事實取證 (Baseline Evidence)\n\nBaseline 2.1ms.\n\n"
                "### 2.2 內外部實際 API 與源碼基線核實\n\nVerified socketpair API signature.\n\n"
                "## 3. 核心剖析與候選方案權衡 (Options Analysis & Trade-offs)\n\nOption A wins.\n\n"
                "## 4. 反方壓力測試與風險邊界 (Adversarial Challenge & Risks)\n\nBurst threshold 5MB.\n\n"
                "### 4.2 架構相容性與呼叫端衝擊預檢\n\nZero breaking callers across modules.\n\n"
                "## 5. 結論收斂與出口裁決 (Conclusion & Exit Decision)\n\nSelect Option A.\n\n"
                "- [x] 確認開發者對最終調研結論與流轉出口之拍板裁決\n",
                encoding="utf-8",
            )
            c_res = assert_outcome_ok(self, cli.call(_CHK_REF, _PlanSelIn()))
            self.assertTrue(c_res.completed, f"Expected code.research completed, got {c_res}")
            self.assertEqual(len(c_res.passed_steps), 8)

            # 1b) Parameterless code.research (without @topic) is rejected (param: required)
            assert_outcome_error(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="bare_res", steps=("code.research",))),
                ErrorCode.BUSINESS_FAILURE,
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
            self.assertIn("manual-ast", c_p1_probe.frontier_skills)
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

            # 1) Flattening code.iterate -> code.iterate-dev, code.p06, code.p07
            wf_it = assert_outcome_ok(self, cli.call(_WFS_REF, _WfShowIn(node_ref="code.iterate")))
            self.assertEqual(
                [ln.split(" ")[1] for ln in wf_it.lines],
                ["code.iterate-dev", "code.p06", "code.p07"],
            )

            # 2) Duplicate code.iterate in same plan rejected (BUSINESS_FAILURE)
            assert_outcome_error(
                self,
                cli.call(_NEW_REF, _PlanNewIn(slug="dup_iter", steps=("code.iterate", "code.iterate"))),
                ErrorCode.BUSINESS_FAILURE,
            )

            # 3) Create code.iterate plan -> NOT_STARTED before revision_log.md exists
            it_plan = assert_outcome_ok(self, cli.call(_NEW_REF, _PlanNewIn(slug="fast_iter", steps=("code.iterate",))))
            idir = self.sandbox.project_dir / "plans" / it_plan.plan_rel
            self.assertTrue((idir / "plan.md").is_file())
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
            self.assertEqual(c_p6.frontier_step, "code.p07")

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
