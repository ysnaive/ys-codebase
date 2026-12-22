"""Unit and E2E tests for Plan DAG engine, changelog ledger, built-in hooks, and roadmap/todo/queue."""

from __future__ import annotations

from core.surface.sdk import Empty, ErrorCode, TaskRef, YscbError
from core.surface.sdk.advanced import TaskId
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
from yscb.agents_workflow.sdk import ActionNodeSpec, CompositeNodeSpec, LedgerStepSnapshot, WireSpec

from agents_workflow.backlog import (
    QueueItemInput,
    QueueRemoveInput,
    QueueStateOutput,
    RoadmapListOutput,
    RoadmapPromoteInput,
    RoadmapPromoteOutput,
    TodoAddInput,
    TodoAddOutput,
    TodoListInput,
    TodoListOutput,
    TodoPromoteInput,
    TodoPromoteOutput,
)
from agents_workflow.packaging_cli import ReleaseCliInput
from agents_workflow.releaser import ReleaseReport
from agents_workflow.plan_engine import (
    PlanArchiveInput,
    PlanArchiveOutput,
    PlanCheckOutput,
    PlanCurrentOutput,
    PlanMutateStepsInput,
    PlanMutationOutput,
    PlanNewInput,
    PlanOverrideInput,
    PlanResumeOutput,
    PlanSearchInput,
    PlanSearchOutput,
    PlanSelectorInput,
    PlanSetActiveInput,
    PlanStatusOutput,
    WorkflowInspectOutput,
    WorkflowShowInput,
)
from agents_workflow.plan_ledger import (
    AuditLogEntry,
    ParsedChangelog,
    normalize_single_frontier,
    parse_changelog_ledger,
    render_changelog_ledger,
)
from agents_workflow.workflow_dag import flatten_workflow_node


class TestWorkflowDagAndLedgerLogic(LogicalTestFixture):
    """Pure unit tests for workflow_dag flattening/wiring/cycles and changelog CST normalization."""

    def test_composite_broadcast_wiring_cycle_and_dup_guard(self) -> None:
        actions = {
            "a.one": ActionNodeSpec(title="One"),
            "a.two": ActionNodeSpec(title="Two"),
            "a.mid": ActionNodeSpec(title="Mid"),
            "kdb.docs": ActionNodeSpec(title="Docs Sync"),
            "kdb.pre": ActionNodeSpec(title="Pre Docs"),
        }
        composites = {
            "c.base": CompositeNodeSpec(chain=("a.one", "a.two")),
            "c.ext": CompositeNodeSpec(chain=("c.base",)),
            "c.cyc": CompositeNodeSpec(chain=("a.one", "a.two")),
            "c.dup": CompositeNodeSpec(chain=("a.one", "a.one")),
        }
        wires = (
            WireSpec(node="a.mid", after=("a.one",), before=("a.two",), scope=("c.ext",)),
            WireSpec(node="kdb.docs", before=("a.two",), scope=("*",)),
            WireSpec(node="kdb.pre", before=("kdb.docs",), scope=("*",)),
            WireSpec(node="a.one", after=("a.two",), scope=("c.cyc",)),
            WireSpec(node="kdb.docs", after=("missing.anchor",), scope=("nonexistent.flow",)),
        )
        # Scoped wire activates on c.ext (NOT c.base), global wires attach transitively before a.two
        flat_ext = flatten_workflow_node("c.ext@topic", actions, composites, wires)
        self.assertEqual(
            [(s.action_id, s.raw_param, s.param_locked) for s in flat_ext],
            [
                ("a.one", "topic", True),
                ("a.mid", "topic", True),
                ("kdb.pre", "topic", True),
                ("kdb.docs", "topic", True),
                ("a.two", "topic", True),
            ],
        )
        # Pure c.base excludes c.ext-scoped a.mid, while honoring global kdb.pre -> kdb.docs before a.two
        flat_base = flatten_workflow_node("c.base", actions, composites, wires)
        self.assertEqual([s.action_id for s in flat_base], ["a.one", "kdb.pre", "kdb.docs", "a.two"])
        # Single-action invocation automatically flattens global wires (kdb.pre -> kdb.docs -> a.two)
        flat_single = flatten_workflow_node("a.two", actions, composites, wires)
        self.assertEqual([s.action_id for s in flat_single], ["kdb.pre", "kdb.docs", "a.two"])
        # Single-action without matching anchor stays untouched
        flat_one = flatten_workflow_node("a.one", actions, composites, wires)
        self.assertEqual([s.action_id for s in flat_one], ["a.one"])
        with self.assertRaises(YscbError) as ctx_cyc:
            flatten_workflow_node("c.cyc", actions, composites, wires)
        self.assertEqual(ctx_cyc.exception.detail.code, ErrorCode.CONFIG_INVALID)
        with self.assertRaises(YscbError) as ctx_dup:
            flatten_workflow_node("c.dup", actions, composites, wires)
        self.assertIn("Duplicate", ctx_dup.exception.detail.message)

    def test_changelog_round_trip_and_single_frontier_normalization(self) -> None:
        steps = (
            LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", "passed", "討論完成", ("discuss.md",)),
            LedgerStepSnapshot("aw.research_frame@x", "aw.research_frame", "x", "pending", "手改退回", ("R01_x.md",)),
            LedgerStepSnapshot("aw.research_evidence@x", "aw.research_evidence", "x", "skipped", "略過"),
            LedgerStepSnapshot("aw.research_analyze@x", "aw.research_analyze", "x", "passed", "舊通過"),
        )
        norm = normalize_single_frontier(steps)
        self.assertEqual([s.state for s in norm], ["passed", "active", "skipped", "pending"])
        ledger = ParsedChangelog(
            plan_name="2026_12_21_demo",
            created_at="2026-12-21 10:00",
            parent_plan=None,
            steps=norm,
            audit_log=(
                AuditLogEntry("2026-12-21 10:00", "PLAN_NEW", "Unknown", "init | pipe\nmultiline"),
            ),
        )
        rendered = render_changelog_ledger(ledger)
        self.assertIn(r"init \| pipe multiline", rendered)
        reparsed = parse_changelog_ledger(rendered)
        self.assertEqual(reparsed.plan_name, "2026_12_21_demo")
        self.assertEqual(reparsed.steps, norm)
        self.assertEqual(reparsed.audit_log[0].action, "PLAN_NEW")
        self.assertEqual(reparsed.audit_log[0].summary, "init | pipe multiline")

        # Consumed aw.handoff (passed + files=()) is preserved across earlier rollback
        rb_steps = (
            LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", "pending", "退回"),
            LedgerStepSnapshot("aw.handoff@01", "aw.handoff", "01", "passed", "已消費", ()),
            LedgerStepSnapshot("aw.research_frame@x", "aw.research_frame", "x", "passed", "舊通過", ("R01_x.md",)),
        )
        rb_norm = normalize_single_frontier(rb_steps)
        self.assertEqual([s.state for s in rb_norm], ["active", "passed", "pending"])

    def test_gate_status_label_and_prior_progress_rendering(self) -> None:
        from agents_workflow.plan_engine import PlanCheckOutput
        from yscb.agents_workflow.sdk import PlanGateIssue, PlanGateResult

        # Custom downstream status_label renders as top-level badge with exit_code == 0
        out_custom = PlanCheckOutput(
            plan_rel="2026_12_21_demo",
            verdict="IN_PROGRESS",
            paused=False,
            completed=False,
            passed_steps=(),
            frontier_step="sec.audit",
            issues=(PlanGateIssue("audit.md", "SIGN_OFF", "Waiting for CI", "Wait", severity="INFO"),),
            message="Frontier 'sec.audit' held at AWAITING_CI.",
            status_label="AWAITING_CI",
        )
        self.assertEqual(out_custom.exit_code(), 0)
        rendered_custom = out_custom.render_text()
        self.assertTrue(rendered_custom.startswith("[AWAITING_CI]"))
        self.assertIn("- [INFO] (audit.md) [SIGN_OFF]", rendered_custom)

        # Unlabeled IN_PROGRESS renders [IN_PROGRESS]; FAIL ignores status_label
        out_unlabeled = PlanCheckOutput(
            plan_rel="2026_12_21_demo",
            verdict="IN_PROGRESS",
            paused=False,
            completed=False,
            passed_steps=(),
            frontier_step="code.P05",
            issues=(),
            message="Frontier stopped at 'code.P05' with verdict IN_PROGRESS.",
        )
        self.assertTrue(out_unlabeled.render_text().startswith("[IN_PROGRESS]"))
        out_fail = PlanCheckOutput(
            plan_rel="2026_12_21_demo",
            verdict="FAIL",
            paused=False,
            completed=False,
            passed_steps=(),
            frontier_step="code.P06",
            issues=(),
            message="Failed.",
            status_label="WAITING_APPROVAL",
        )
        self.assertEqual(out_fail.exit_code(), 1)
        self.assertTrue(out_fail.render_text().startswith("[FAIL]"))
        self.assertEqual(PlanGateResult(status="IN_PROGRESS", status_label="CUSTOM_HOLD").status_label, "CUSTOM_HOLD")

        # Whitespace-only status_label falls back to [IN_PROGRESS]
        out_blank_lbl = PlanCheckOutput(
            plan_rel="2026_12_21_demo",
            verdict="IN_PROGRESS",
            paused=False,
            completed=False,
            passed_steps=(),
            frontier_step="code.P05",
            issues=(),
            message="Still working.",
            status_label="   ",
        )
        self.assertTrue(out_blank_lbl.render_text().startswith("[IN_PROGRESS]"))

        # Multi-gate merge: unlabeled IN_PROGRESS suppresses sibling status_label; FAIL suppresses status_label
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from core.surface.sdk.advanced import TaskId
        from agents_workflow.plan_engine import _evaluate_step_gates
        from yscb.agents_workflow.sdk import ActionNodeSpec, LedgerStepSnapshot

        spec_multi = ActionNodeSpec(
            title="Multi",
            gates=(TaskId("m.g1"), TaskId("m.g2")),
        )
        step_snap = LedgerStepSnapshot("demo.multi", "demo.multi", None, "active", "Multi")
        with patch(
            "agents_workflow.plan_engine._invoke_gate",
            side_effect=[
                PlanGateResult(status="IN_PROGRESS", status_label="WAITING_APPROVAL"),
                PlanGateResult(status="IN_PROGRESS"),
            ],
        ):
            v1, _s1, _f1, _i1, lbl1 = _evaluate_step_gates(None, SemanticUri("workflow.plans", "p"), step_snap, spec_multi, (step_snap,))  # type: ignore[arg-type]
        self.assertEqual((v1, lbl1), ("IN_PROGRESS", None))
        with patch(
            "agents_workflow.plan_engine._invoke_gate",
            side_effect=[
                PlanGateResult(status="IN_PROGRESS", status_label="WAITING_APPROVAL"),
                PlanGateResult(status="FAIL"),
            ],
        ):
            v2, _s2, _f2, _i2, lbl2 = _evaluate_step_gates(None, SemanticUri("workflow.plans", "p"), step_snap, spec_multi, (step_snap,))  # type: ignore[arg-type]
        self.assertEqual((v2, lbl2), ("FAIL", None))

    def test_region_cache_scope_deduplicates_ast_queries(self) -> None:
        from core.surface.sdk import TaskOutcome
        from yscb.ast.sdk import FileRegionsResult, QueryRegionsInput, QueryRegionsOutput, Span, SyntaxRegion
        from agents_workflow.ast_adapter import (
            MarkdownRegionItem,
            begin_region_cache_scope,
            query_markdown_regions_chunked,
        )

        calls: list[QueryRegionsInput] = []

        class _FakeCtx:
            def call(self, _ref: object, req: QueryRegionsInput) -> TaskOutcome[QueryRegionsOutput]:
                calls.append(req)
                results = tuple(
                    FileRegionsResult(
                        target=it.target,
                        language="markdown",
                        content_hash=f"h:{len(it.inline_content or '')}",
                        regions=(
                            SyntaxRegion(
                                kind="fenced_code_block",
                                span=Span(start_byte=0, end_byte=4, start_line=1, start_col=1, end_line=1, end_col=5),
                            ),
                        ),
                    )
                    for it in req.items
                )
                return TaskOutcome(ok=True, value=QueryRegionsOutput(results=results))

        fake_ctx = _FakeCtx()
        md_a = "# Title\n\n## 1. Spec\nBody A\n"
        md_b = "# Title\n\n## 2. Arch\nBody B\n"

        with begin_region_cache_scope():
            # Batch with duplicate content only sends 1 item to AST
            r1 = query_markdown_regions_chunked(
                fake_ctx,  # type: ignore[arg-type]
                (MarkdownRegionItem("doc1.md", md_a), MarkdownRegionItem("doc1_copy.md", md_a)),
            )
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(calls[0].items), 1)
            self.assertEqual(set(r1.keys()), {"doc1.md", "doc1_copy.md"})
            self.assertEqual(r1["doc1_copy.md"].target, "doc1_copy.md")

            # Nested scope & repeated call with identical content hits cache (0 new AST calls)
            with begin_region_cache_scope():
                r2 = query_markdown_regions_chunked(
                    fake_ctx,  # type: ignore[arg-type]
                    (MarkdownRegionItem("__doc__.md", md_a),),
                )
                self.assertEqual(len(calls), 1)
                self.assertEqual(len(r2["__doc__.md"].regions), 1)

            # Distinct content triggers a single new AST call for only the uncached item
            r3 = query_markdown_regions_chunked(
                fake_ctx,  # type: ignore[arg-type]
                (MarkdownRegionItem("doc1.md", md_a), MarkdownRegionItem("doc2.md", md_b)),
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(calls[1].items), 1)
            self.assertEqual(calls[1].items[0].target, "doc2.md")
            self.assertEqual(set(r3.keys()), {"doc1.md", "doc2.md"})

        # Outside scope, cache is cleared and fresh AST call runs
        query_markdown_regions_chunked(fake_ctx, (MarkdownRegionItem("doc1.md", md_a),))  # type: ignore[arg-type]
        self.assertEqual(len(calls), 3)


class TestPlanEngineAndBacklogE2E(WorkspaceTestFixture):
    """End-to-end sandbox tests for Plan DAG state machine, anti-tamper, handoff, override, archive, and backlog."""

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_plan_lifecycle_anti_tamper_override_handoff_and_archive(self) -> None:
        cur_ref = TaskRef(TaskId("agents-workflow.plan_current"), Empty, PlanCurrentOutput)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        ins_ref = TaskRef(TaskId("agents-workflow.plan_insert"), PlanMutateStepsInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        ovr_ref = TaskRef(TaskId("agents-workflow.plan_override"), PlanOverrideInput, PlanMutationOutput)
        res_ref = TaskRef(TaskId("agents-workflow.plan_resume"), PlanSelectorInput, PlanResumeOutput)
        arc_ref = TaskRef(TaskId("agents-workflow.plan_archive"), PlanArchiveInput, PlanArchiveOutput)
        sch_ref = TaskRef(TaskId("agents-workflow.plan_search"), PlanSearchInput, PlanSearchOutput)
        act_ref = TaskRef(TaskId("agents-workflow.plan_set_active"), PlanSetActiveInput, PlanMutationOutput)
        wfs_ref = TaskRef(TaskId("agents-workflow.workflow_show"), WorkflowShowInput, WorkflowInspectOutput)
        gated_scope = frozenset({TaskId("agents-workflow.plan_override"), TaskId("agents-workflow.plan_archive")})

        with self.client() as cli:
            self.assertEqual(assert_outcome_ok(self, cli.call(cur_ref, Empty())).active_plan, "none")
            assert_outcome_error(self, cli.call(chk_ref, PlanSelectorInput()), ErrorCode.BUSINESS_FAILURE)

            wf_out = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.research@cache")))
            self.assertEqual(len(wf_out.lines), 5)

            created = assert_outcome_ok(
                self,
                cli.call(new_ref, PlanNewInput(slug="alpha", steps=("aw.discuss", "aw.research@cache"))),
            )
            plan_rel = created.plan_rel
            self.assertEqual(assert_outcome_ok(self, cli.call(cur_ref, Empty())).active_plan, plan_rel)
            plan_dir = self.sandbox.project_dir / "plans" / plan_rel
            self.assertTrue((plan_dir / "discuss_init.md").is_file())
            self.assertTrue((plan_dir / "R01_cache.md").is_file())

            # Complete discuss_init.md -> check advances discuss [x], stops at research_frame (FAIL, exit_code=1)
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題\nReal background.\n\n## 2. 決策結論\n- [x] Decision locked.\n",
                encoding="utf-8",
            )
            c1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c1.passed_steps, ("aw.discuss@init",))
            self.assertEqual(c1.verdict, "FAIL")
            self.assertEqual(c1.exit_code(), 1)

            # Anti-tamper: re-introduce placeholder in discuss_init.md -> check rolls frontier back!
            (plan_dir / "discuss_init.md").write_text("# 討論紀錄\n\n## 1. 背景\n[待填寫]\n", encoding="utf-8")
            c_tamper = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_tamper.verdict, "FAIL")
            self.assertEqual(c_tamper.frontier_step, "aw.discuss@init")

            # Restore discuss_init.md, insert aw.handoff ahead, fill handoff.md -> check pauses, resume burns file!
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題定義\nRestored context.\n\n## 2. 決策紀錄與確認清單\n- [x] Done.\n",
                encoding="utf-8",
            )
            assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            assert_outcome_ok(self, cli.call(ins_ref, PlanMutateStepsInput(nodes=("aw.handoff",))))
            (plan_dir / "handoff.md").write_text(
                "# 交接快照\n\n## 1. 當前進度\nDone discuss.\n\n## 2. 下一步\nFinish cache research.\n",
                encoding="utf-8",
            )
            c_pause = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_pause.paused)
            self.assertEqual(c_pause.frontier_step, "aw.handoff@01")
            r_burn = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertEqual(r_burn.consumed_step, "aw.handoff@01")
            self.assertIn("Finish cache research", r_burn.output_text)
            self.assertFalse((plan_dir / "handoff.md").exists())

            # Second aw.handoff@02 MUST NOT roll back already-consumed aw.handoff@01 even while new handoff.md exists!
            assert_outcome_ok(self, cli.call(ins_ref, PlanMutateStepsInput(nodes=("aw.handoff",))))
            (plan_dir / "handoff.md").write_text(
                "# 交接快照 2\n\n## 1. 進度\nCode example `[YYYY-MM-DD]` ok.\n\n## 2. 下一步\nContinue.\n",
                encoding="utf-8",
            )
            c_pause2 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_pause2.paused)
            self.assertEqual(c_pause2.frontier_step, "aw.handoff@02")
            r_burn2 = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertEqual(r_burn2.consumed_step, "aw.handoff@02")

            # Anti-tamper rollback across consumed aw.handoff@01/@02 must NOT strand the plan!
            (plan_dir / "discuss_init.md").write_text("# 討論紀錄\n\n## 1. 背景\n[待填寫]\n", encoding="utf-8")
            c_rb = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_rb.frontier_step, "aw.discuss@init")
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題定義\nRestored context.\n\n## 2. 決策紀錄與確認清單\n- **DR-01**：Keep DAG pure.\n- [x] Done.\n",
                encoding="utf-8",
            )
            c_re = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_re.passed_steps, ("aw.discuss@init",))
            self.assertEqual(c_re.frontier_step, "aw.research_frame@cache")

            # Recovery capsule when no handoff is active includes DR-01, impacted files, and resolved doc path
            r_cap = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertIsNone(r_cap.consumed_step)
            self.assertIn("aw.research_frame@cache", r_cap.output_text)
            self.assertIn("DR-01", r_cap.output_text)
            self.assertIn("Impacted files:", r_cap.output_text)
            self.assertNotIn("skill://", r_cap.output_text)

            # Override --skip and --truncate (with mandatory -m)
            assert_outcome_ok(
                self,
                cli.call(ovr_ref, PlanOverrideInput(message="skip research_frame", skip=True), approval_scope=gated_scope),
            )
            assert_outcome_ok(
                self,
                cli.call(ovr_ref, PlanOverrideInput(message="truncate remaining research", truncate=True), approval_scope=gated_scope),
            )
            c_done = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_done.completed)

            # Sub-plan 2-level nesting OK, 3-level forbidden, archive rejects sub-plan and accepts top substring
            sub = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="part1", parent="alpha")))
            assert_outcome_error(
                self, cli.call(new_ref, PlanNewInput(slug="too_deep", parent=sub.plan_rel)), ErrorCode.BUSINESS_FAILURE
            )
            assert_outcome_error(
                self, cli.call(arc_ref, PlanArchiveInput(selector="sub_01"), approval_scope=gated_scope), ErrorCode.BUSINESS_FAILURE
            )
            assert_outcome_ok(
                self, cli.call(ovr_ref, PlanOverrideInput(message="skip sub discuss", skip=True, plan=sub.plan_rel), approval_scope=gated_scope)
            )
            # Regression: aw release enables dynamic readonly on workflow.archived://**; archive must succeed via readonly tunnel
            rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
            rel_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(rel_out.ok)
            self.assertEqual(rel_out.exit_code(), 0)
            self.assertEqual(
                ReleaseReport(False, False, (), (), (), (), (), (), ("err",)).exit_code(),
                1,
            )

            # Dangling handoff.md is cleaned and ARCHIVE audit row is recorded on archive
            (plan_dir / "handoff.md").write_text("# stale handoff\n", encoding="utf-8")
            arc = assert_outcome_ok(self, cli.call(arc_ref, PlanArchiveInput(selector="alpha", model="TestModel"), approval_scope=gated_scope))
            self.assertTrue(arc.cleared_active)
            self.assertEqual(assert_outcome_ok(self, cli.call(cur_ref, Empty())).active_plan, "none")
            arch_dir = self.sandbox.project_dir / "plans" / "archived" / plan_rel
            self.assertTrue((arch_dir / "changelog.md").is_file())
            self.assertFalse((arch_dir / "handoff.md").exists())
            self.assertIn("ARCHIVE", (arch_dir / "changelog.md").read_text(encoding="utf-8"))

            # Legacy archived/YYYY/MM/<plan> layout + --dr + --limit search
            leg_dir = self.sandbox.project_dir / "plans" / "archived" / "2025" / "11" / "2025_11_01_legacy"
            leg_dir.mkdir(parents=True, exist_ok=True)
            (leg_dir / "changelog.md").write_text("# Changelog\n", encoding="utf-8")
            (leg_dir / "discuss_init.md").write_text("# Discuss\n- DR-99: Restored context legacy\n", encoding="utf-8")
            sch = assert_outcome_ok(self, cli.call(sch_ref, PlanSearchInput(query="Restored context")))
            self.assertTrue(any("[archived]" in m and "alpha" in m and ":" in m for m in sch.matches))
            self.assertTrue(any("2025/11/2025_11_01_legacy" in m for m in sch.matches))
            sch_dr = assert_outcome_ok(self, cli.call(sch_ref, PlanSearchInput(query="Restored context", dr_only=True, limit=1)))
            self.assertEqual(len(sch_dr.matches), 1)
            self.assertIn("DR-99", sch_dr.matches[0])
            sch_filt = assert_outcome_ok(self, cli.call(sch_ref, PlanSearchInput(query="Restored context", plan_filter="alpha")))
            self.assertTrue(len(sch_filt.matches) > 0)
            self.assertTrue(all("alpha" in m for m in sch_filt.matches))
            sch_no_arc = assert_outcome_ok(self, cli.call(sch_ref, PlanSearchInput(query="Restored context", include_archived=False)))
            self.assertEqual(sch_no_arc.matches, ())
            assert_outcome_ok(self, cli.call(act_ref, PlanSetActiveInput(selector="none")))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_roadmap_todo_and_zero_footprint_queue(self) -> None:
        rm_list = TaskRef(TaskId("agents-workflow.roadmap_list"), Empty, RoadmapListOutput)
        rm_prom = TaskRef(TaskId("agents-workflow.roadmap_promote"), RoadmapPromoteInput, RoadmapPromoteOutput)
        td_add = TaskRef(TaskId("agents-workflow.todo_add"), TodoAddInput, TodoAddOutput)
        td_list = TaskRef(TaskId("agents-workflow.todo_list"), TodoListInput, TodoListOutput)
        td_prom = TaskRef(TaskId("agents-workflow.todo_promote"), TodoPromoteInput, TodoPromoteOutput)
        q_list = TaskRef(TaskId("agents-workflow.queue_list"), Empty, QueueStateOutput)
        q_add = TaskRef(TaskId("agents-workflow.queue_add"), QueueItemInput, QueueStateOutput)
        q_ins = TaskRef(TaskId("agents-workflow.queue_insert"), QueueItemInput, QueueStateOutput)
        q_pop = TaskRef(TaskId("agents-workflow.queue_pop"), Empty, QueueStateOutput)
        q_rem = TaskRef(TaskId("agents-workflow.queue_remove"), QueueRemoveInput, QueueStateOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)

        rm_dir = self.sandbox.project_dir / "plans" / "roadmap"
        rm_dir.mkdir(parents=True, exist_ok=True)
        (rm_dir / "multi_cloud.md").write_text("# Multi Cloud Proposal\n", encoding="utf-8")

        with self.client() as cli:
            self.assertEqual(
                assert_outcome_ok(self, cli.call(rm_list, Empty())).items,
                ("multi_cloud.md — Multi Cloud Proposal",),
            )
            assert_outcome_error(self, cli.call(rm_prom, RoadmapPromoteInput(topic="TODO")), ErrorCode.BUSINESS_FAILURE)
            assert_outcome_error(self, cli.call(rm_prom, RoadmapPromoteInput(topic="QUEUE.md")), ErrorCode.BUSINESS_FAILURE)
            rp = assert_outcome_ok(self, cli.call(rm_prom, RoadmapPromoteInput(topic="multi_cloud")))
            self.assertTrue((self.sandbox.project_dir / "plans" / rp.plan_rel / "roadmap.md").is_file())
            self.assertFalse((rm_dir / "multi_cloud.md").exists())

            t1 = assert_outcome_ok(self, cli.call(td_add, TodoAddInput(text="Fix typo", tag="docs")))
            t2 = assert_outcome_ok(self, cli.call(td_add, TodoAddInput(text="Tune cache")))
            self.assertEqual((t1.todo_id, t2.todo_id), ("TODO-01", "TODO-02"))
            self.assertEqual(len(assert_outcome_ok(self, cli.call(td_list, TodoListInput())).items), 2)
            self.assertEqual(len(assert_outcome_ok(self, cli.call(td_list, TodoListInput(tag="docs"))).items), 1)

            # Normalize "1" / "[TODO-01]" -> "TODO-01" and deduplicate repeated IDs
            tp_new = assert_outcome_ok(
                self, cli.call(td_prom, TodoPromoteInput(todo_ids=("1", "[TODO-01]"), slug="fix_typo"))
            )
            self.assertTrue(tp_new.created_new)
            self.assertEqual(tp_new.added_steps.count("aw.todo@TODO-01"), 1)
            tp_app = assert_outcome_ok(self, cli.call(td_prom, TodoPromoteInput(todo_ids=("TODO-2",))))
            self.assertFalse(tp_app.created_new)

            # Complete discuss_init.md, then aw.todo@TODO-01 should report IN_PROGRESS until checked [x]
            pdir = self.sandbox.project_dir / "plans" / tp_new.plan_rel
            (pdir / "discuss_init.md").write_text(
                "# Discuss\n\n## 1. 背景與問題定義\nFix.\n\n## 2. 決策紀錄與確認清單\n- [x] Go.\n",
                encoding="utf-8",
            )
            c_inprog = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_inprog.verdict, "IN_PROGRESS")
            self.assertEqual(c_inprog.frontier_step, "aw.todo@TODO-01")
            todo_md = rm_dir / "TODO.md"
            todo_md.write_text(todo_md.read_text(encoding="utf-8").replace("- [ ] **TODO-01**", "- [x] **TODO-01**"), encoding="utf-8")
            # Completed [x] TODO item cannot be promoted again
            assert_outcome_error(
                self, cli.call(td_prom, TodoPromoteInput(todo_ids=("1",), slug="dup_done")), ErrorCode.BUSINESS_FAILURE
            )
            c_pass1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_pass1.passed_steps, ("aw.todo@TODO-01",))
            self.assertEqual(c_pass1.frontier_step, "aw.todo@TODO-02")

            # Zero-footprint optional queue: empty leaves no QUEUE.md; pop/remove deletes QUEUE.md when empty
            q_file = rm_dir / "QUEUE.md"
            self.assertEqual(assert_outcome_ok(self, cli.call(q_list, Empty())).items, ())
            self.assertFalse(q_file.exists())
            assert_outcome_ok(self, cli.call(q_add, QueueItemInput(entry="task-B")))
            assert_outcome_ok(self, cli.call(q_ins, QueueItemInput(entry="task-A", index=1)))
            self.assertTrue(q_file.is_file())
            p1 = assert_outcome_ok(self, cli.call(q_pop, Empty()))
            self.assertEqual(p1.popped, "task-A")
            p2 = assert_outcome_ok(self, cli.call(q_rem, QueueRemoveInput(index=1)))
            self.assertEqual(p2.popped, "task-B")
            self.assertFalse(q_file.exists())

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_parameterless_research_revision_gate_and_status_diagnostics(self) -> None:
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        st_ref = TaskRef(TaskId("agents-workflow.plan_status"), Empty, PlanStatusOutput)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)

        with self.client() as cli:
            assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))

            # 1) Parameterless aw.research: frame..challenge pass, conclude stops WAITING_APPROVAL when §5 unchecked, then PASS
            res_p = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="bare_aw_res", steps=("aw.research",))))
            rdir = self.sandbox.project_dir / "plans" / res_p.plan_rel
            r_body = (
                "# 深度技術與方案調研報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-21  \n> **狀態帳本**：[changelog.md](./changelog.md)  \n\n"
                "## 1. 命題拆解與評估判準\n\nProblem framing.\n\n"
                "## 2. 現況基線與事實取證\n\nBaseline data.\n\n"
                "## 3. 核心剖析與候選方案權衡\n\nOption comparison.\n\n"
                "## 4. 反方壓力測試與風險邊界\n\nRisk bounds.\n\n"
                "## 5. 結論收斂與出口裁決\n\nExit 1.\n\n"
                "- [ ] 確認開發者對最終調研結論與流轉出口之拍板裁決\n"
            )
            # Custom '[待於 ...]' placeholder variants must be rejected by research gates (no false PASS)
            r_unfilled = r_body.replace(
                "Problem framing.\n",
                "- 目標：[待於 aw.research_frame 展開量化判準]\n",
            )
            (rdir / "R01_topic.md").write_text(r_unfilled, encoding="utf-8")
            c_ph = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=res_p.plan_rel)))
            self.assertEqual(c_ph.verdict, "FAIL")
            self.assertEqual(c_ph.frontier_step, "aw.research_frame")
            self.assertTrue(any(i.category == "PLACEHOLDER" for i in c_ph.issues))

            (rdir / "R01_topic.md").write_text(r_body, encoding="utf-8")
            c_wait = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=res_p.plan_rel)))
            self.assertEqual(len(c_wait.passed_steps), 4)
            self.assertEqual(c_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait.status_label, "WAITING_APPROVAL")
            self.assertIn("[WAITING_APPROVAL]", c_wait.render_text())
            self.assertTrue(any(i.severity == "INFO" for i in c_wait.issues))
            self.assertEqual(c_wait.frontier_step, "aw.research_conclude")

            # Conflicting positional selector vs --plan option must fail cleanly
            assert_outcome_error(
                self,
                cli.call(chk_ref, PlanSelectorInput(selector="a", plan="b")),
                ErrorCode.BUSINESS_FAILURE,
            )

            (rdir / "R01_topic.md").write_text(r_body.replace("- [ ]", "- [x]"), encoding="utf-8")
            c_all = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_all.completed)
            self.assertEqual(c_all.passed_steps, ("aw.research_conclude",))

            st_done = assert_outcome_ok(self, cli.call(st_ref, Empty()))
            self.assertTrue(any("[COMPLETED | 5/5] [HINT: ready to archive]" in r for r in st_done.rows))

            # 2) aw.revision rejects blank fields / placeholders, IN_PROGRESS when unchecked, PASS when filled
            rev_p = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="rev_hard", steps=("aw.revision",))))
            rev_dir = self.sandbox.project_dir / "plans" / rev_p.plan_rel
            c_blank = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_blank.verdict, "FAIL")
            self.assertTrue(any(i.category == "EMPTY_FIELD" for i in c_blank.issues))

            (rev_dir / "revision_log.md").write_text(
                "# 快速迭代紀錄書\n\n> **建立日期**：2026-12-21\n\n"
                "### [REV-01] 修補邊界\n"
                "- **異動檔案**：`foo.py`\n"
                "- **變更摘要**：Fixed edge case.\n"
                "- **驗證結果**：Passed 3/3.\n"
                "- [ ] 完成變更與回歸驗證\n",
                encoding="utf-8",
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput())).verdict, "IN_PROGRESS")
            (rev_dir / "revision_log.md").write_text(
                (rev_dir / "revision_log.md").read_text(encoding="utf-8").replace("- [ ]", "- [x]"),
                encoding="utf-8",
            )
            self.assertTrue(assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput())).completed)
