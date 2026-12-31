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
from yscb.agents_workflow.sdk import (
    LedgerStepSnapshot,
    PlanGateRequest,
    PlanPrepareRequest,
    StepOutputSpec,
    StepRefsSpec,
    StepSpec,
    WireSpec,
    WorkflowSpec,
)

from agents_workflow._cli_dtos import (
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
    QueueAddInput,
    QueueItemInput,
    QueueRemoveInput,
    QueueStateOutput,
    ReleaseCliInput,
    ReleaseReport,
    RoadmapListOutput,
    RoadmapPromoteInput,
    RoadmapPromoteOutput,
    TodoAddInput,
    TodoAddOutput,
    TodoListInput,
    TodoListOutput,
    TodoPromoteInput,
    TodoPromoteOutput,
    WorkflowInspectOutput,
    WorkflowShowInput,
)
from agents_workflow.plan_ledger import (
    AuditLogEntry,
    ParsedPlanLedger,
    classify_plan_state,
    normalize_single_frontier,
    parse_plan_ledger,
    render_plan_ledger,
)
from agents_workflow.workflow_dag import (
    flatten_workflow_node,
    format_step_instance_id,
    parse_step_instance_id,
    validate_workflow_registries,
)


class TestWorkflowDagAndLedgerLogic(LogicalTestFixture):
    """Pure unit tests for workflow_dag flattening/wiring/cycles and changelog CST normalization."""

    def test_workflow_broadcast_wiring_cycle_kebab_and_dup_guard(self) -> None:
        steps = {
            "a.one": StepSpec(title="One"),
            "a.two": StepSpec(title="Two"),
            "a.mid": StepSpec(title="Mid"),
            "kdb.docs": StepSpec(title="Docs Sync"),
            "kdb.pre": StepSpec(title="Pre Docs"),
        }
        workflows = {
            "c.base": WorkflowSpec(chain=("a.one", "a.two")),
            "c.ext": WorkflowSpec(chain=("c.base",)),
            "c.cyc": WorkflowSpec(chain=("a.one", "a.two")),
            "c.dup": WorkflowSpec(chain=("a.one", "a.one")),
        }
        wires = (
            WireSpec(step="a.mid", after=("a.one",), before=("a.two",), scope=("c.ext",)),
            WireSpec(step="kdb.docs", before=("a.two",), scope=("*",)),
            WireSpec(step="kdb.pre", before=("kdb.docs",), scope=("*",)),
            WireSpec(step="a.one", after=("a.two",), scope=("c.cyc",)),
            WireSpec(step="kdb.docs", after=("missing.anchor",), scope=("nonexistent.flow",)),
        )
        flat_ext = flatten_workflow_node("c.ext@topic", steps, workflows, wires)
        self.assertEqual(
            [(s.step_id, s.raw_param, s.param_locked) for s in flat_ext],
            [
                ("a.one", "topic", True),
                ("a.mid", "topic", True),
                ("kdb.pre", "topic", True),
                ("kdb.docs", "topic", True),
                ("a.two", "topic", True),
            ],
        )
        flat_base = flatten_workflow_node("c.base", steps, workflows, wires)
        self.assertEqual([s.step_id for s in flat_base], ["a.one", "kdb.pre", "kdb.docs", "a.two"])
        flat_single = flatten_workflow_node("a.two", steps, workflows, wires)
        self.assertEqual([s.step_id for s in flat_single], ["kdb.pre", "kdb.docs", "a.two"])
        flat_one = flatten_workflow_node("a.one", steps, workflows, wires)
        self.assertEqual([s.step_id for s in flat_one], ["a.one"])
        with self.assertRaises(YscbError) as ctx_cyc:
            flatten_workflow_node("c.cyc", steps, workflows, wires)
        self.assertEqual(ctx_cyc.exception.detail.code, ErrorCode.CONFIG_INVALID)
        with self.assertRaises(YscbError) as ctx_dup:
            flatten_workflow_node("c.dup", steps, workflows, wires)
        self.assertIn("Duplicate", ctx_dup.exception.detail.message)

        # Strict lowercase kebab-case rejection (uppercase / underscore / #)
        bad_errs = validate_workflow_registries(
            {"Bad.Step": StepSpec(), "a.bad_name": StepSpec()},
            {"WF.Upper": WorkflowSpec(), "w.under_score": WorkflowSpec()},
        )
        self.assertEqual(len(bad_errs), 4)
        with self.assertRaises(YscbError):
            flatten_workflow_node("a.one#01", steps, workflows, wires)
        self.assertEqual(format_step_instance_id("aw.revision", "poc-lru", "01"), "aw.revision@poc-lru#01")
        self.assertEqual(parse_step_instance_id("aw.revision@poc-lru#01"), ("aw.revision", "poc-lru", "01"))
        self.assertEqual(parse_step_instance_id("aw.todo#TODO-01"), ("aw.todo", None, "TODO-01"))

    def test_plan_ledger_round_trip_links_states_and_single_frontier(self) -> None:
        steps = (
            LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", None, "passed", "", ("discuss_init.md",)),
            LedgerStepSnapshot("aw.sub-plan@engine#01", "aw.sub-plan", "engine", "01", "pending", "", ("sub_01_engine/plan.md",)),
            LedgerStepSnapshot("aw.research-analyze@x", "aw.research-analyze", "x", None, "skipped", "", ()),
            LedgerStepSnapshot("aw.close", "aw.close", None, None, "passed", "", ()),
        )
        norm = normalize_single_frontier(steps)
        self.assertEqual([s.state for s in norm], ["passed", "active", "skipped", "pending"])
        self.assertEqual(classify_plan_state(norm), "ACTIVE")
        self.assertEqual(classify_plan_state(norm, paused=True), "PAUSED")
        self.assertEqual(classify_plan_state((norm[0],)), "IDLE")
        self.assertEqual(classify_plan_state((norm[0], LedgerStepSnapshot("aw.close", "aw.close", None, None, "passed", "", ()))), "CLOSED")

        ledger = ParsedPlanLedger(
            plan_name="2026_12_21_demo",
            created_at="2026-12-21 10:00",
            parent_plan=None,
            steps=norm,
            audit_log=(
                AuditLogEntry("2026-12-21 10:00", "PLAN_NEW", "Unknown", "init | pipe\nmultiline"),
            ),
        )
        rendered = render_plan_ledger(ledger)
        self.assertIn("## 1. Timeline", rendered)
        self.assertIn("## 2. Changelog", rendered)
        self.assertIn("- [x] `aw.discuss@init` — [discuss_init.md](./discuss_init.md)", rendered)
        self.assertIn("- [/] `aw.sub-plan@engine#01` — [sub_01_engine/](./sub_01_engine/plan.md)", rendered)
        self.assertIn("- [ ] `aw.close`\n", rendered)
        self.assertIn(r"init \| pipe multiline", rendered)
        reparsed = parse_plan_ledger(rendered)
        self.assertEqual(reparsed.plan_name, "2026_12_21_demo")
        self.assertEqual(reparsed.steps, norm)
        self.assertEqual(reparsed.audit_log[0].action, "PLAN_NEW")
        self.assertEqual(reparsed.audit_log[0].summary, "init | pipe multiline")

        rb_steps = (
            LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", None, "pending", ""),
            LedgerStepSnapshot("aw.handoff#01", "aw.handoff", None, "01", "passed", "", ()),
            LedgerStepSnapshot("aw.research-frame@x", "aw.research-frame", "x", None, "passed", "", ("R01_x.md",)),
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
            frontier_step="code.p05",
            issues=(),
            message="Frontier stopped at 'code.p05' with verdict IN_PROGRESS.",
        )
        self.assertTrue(out_unlabeled.render_text().startswith("[IN_PROGRESS]"))
        out_fail = PlanCheckOutput(
            plan_rel="2026_12_21_demo",
            verdict="FAIL",
            paused=False,
            completed=False,
            passed_steps=(),
            frontier_step="code.p06",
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
            frontier_step="code.p05",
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
        from yscb.agents_workflow.sdk import LedgerStepSnapshot, StepSpec

        spec_multi = StepSpec(
            title="Multi",
            gates=(TaskId("m.g1"), TaskId("m.g2")),
        )
        step_snap = LedgerStepSnapshot("demo.multi", "demo.multi", None, None, "active", "Multi")
        with patch(
            "agents_workflow.plan_queries.invoke_gate",
            side_effect=[
                PlanGateResult(status="IN_PROGRESS", status_label="WAITING_APPROVAL"),
                PlanGateResult(status="IN_PROGRESS"),
            ],
        ):
            v1, _s1, _f1, _i1, lbl1 = _evaluate_step_gates(None, SemanticUri("aw.plans", "p"), step_snap, spec_multi, (step_snap,))  # type: ignore[arg-type]
        self.assertEqual((v1, lbl1), ("IN_PROGRESS", None))
        with patch(
            "agents_workflow.plan_queries.invoke_gate",
            side_effect=[
                PlanGateResult(status="IN_PROGRESS", status_label="WAITING_APPROVAL"),
                PlanGateResult(status="FAIL"),
            ],
        ):
            v2, _s2, _f2, _i2, lbl2 = _evaluate_step_gates(None, SemanticUri("aw.plans", "p"), step_snap, spec_multi, (step_snap,))  # type: ignore[arg-type]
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

    def test_archive_ym_bucket_and_atomic_rollback_on_source_delete_failure(self) -> None:
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri, YscbError
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.plan_engine import (
            _resolve_archive_ym,
            _run_plan_archive_scoped,
        )

        self.assertEqual(_resolve_archive_ym("2026_12_25_1619_demo"), ("2026", "12"))
        y_fb, m_fb = _resolve_archive_ym("custom_non_date_plan")
        self.assertTrue(len(y_fb) == 4 and y_fb.isdigit() and len(m_fb) == 2 and m_fb.isdigit())

        top_rel = "2026_12_25_1619_demo"
        top_u = SemanticUri.parse(f"project://plans/{top_rel}")
        dst_u = SemanticUri.parse(f"project://plans/archived/2026/12/{top_rel}")
        orig_ld = object()
        archived_ld = object()
        written_ledgers: list[object] = []
        deleted_readonly: list[str] = []
        existing: set[str] = {str(top_u)}

        class _FakeVfs:
            def exists(self, u: SemanticUri) -> bool:
                return str(u) in existing

            def mkdir(self, u: SemanticUri, parents: bool = False) -> None:
                _ = parents
                existing.add(str(u))

            def iter_entries(self, _u: SemanticUri, recursive: bool = False) -> tuple[SemanticUri, ...]:
                _ = recursive
                return ()

            def delete(self, u: SemanticUri, recursive: bool = False) -> None:
                _ = (u, recursive)
                raise YscbError(ErrorCode.READONLY_VIOLATION, "readonly file in source")

            def delete_through_readonly(self, u: SemanticUri, recursive: bool = False) -> None:
                _ = recursive
                deleted_readonly.append(str(u))
                existing.discard(str(u))

        class _FakeCtx:
            vfs = _FakeVfs()
            caller_env: dict[str, str] = {}

            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

        def _fake_copy(_ctx: object, _src: SemanticUri, dst: SemanticUri, **_kw: object) -> None:
            existing.add(str(dst))
            existing.add(str(dst.join("plan.md")))

        with (
            patch("agents_workflow.plan_engine._load_workflow_registries", return_value=({}, {}, ())),
            patch("agents_workflow.plan_engine.resolve_plan_selector", return_value=(top_rel, top_u)),
            patch("agents_workflow.plan_engine._verify_plan_ready_for_archive", return_value=None),
            patch("agents_workflow.plan_engine._read_plan_ledger", return_value=orig_ld),
            patch("agents_workflow.plan_engine._prepend_audit", return_value=archived_ld),
            patch("agents_workflow.plan_engine._write_plan_ledger", side_effect=lambda _c, _u, ld: written_ledgers.append(ld)),
            patch("agents_workflow.plan_engine._archive_copy_through_readonly", side_effect=_fake_copy),
        ):
            with self.assertRaises(YscbError) as cm:
                _run_plan_archive_scoped(_FakeCtx(), PlanArchiveInput(selector=top_rel))  # type: ignore[arg-type]
        self.assertEqual(cm.exception.detail.code, ErrorCode.READONLY_VIOLATION)
        self.assertEqual(deleted_readonly, [str(dst_u)])
        self.assertEqual(len(written_ledgers), 2)
        self.assertEqual(written_ledgers[-1], orig_ld)

    def test_archive_partial_source_delete_restores_missing_files_or_preserves_backup(self) -> None:
        """Partial source delete restores missing files before cleaning dst, or preserves dst if restore fails."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri, YscbError
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.plan_engine import _run_plan_archive_scoped

        top_rel = "2026_12_27_0320_partial_del"
        top_u = SemanticUri.parse(f"project://plans/{top_rel}")
        dst_u = SemanticUri.parse(f"project://plans/archived/2026/12/{top_rel}")
        orig_ld = object()
        archived_ld = object()

        def _run_case(*, fail_restore_write: bool) -> tuple[dict[str, bytes], set[str], list[str], list[object]]:
            files: dict[str, bytes] = {
                str(top_u.join("plan.md")): b"# Plan\n",
                str(top_u.join("P01.md")): b"# P01\n",
                str(top_u.join("sub_01/plan.md")): b"# sub\n",
                str(top_u.join("P07.md")): b"# locked\n",
            }
            dirs: set[str] = {str(top_u), str(top_u.join("sub_01"))}
            deleted_ro: list[str] = []
            written_lds: list[object] = []

            class _MemVfs:
                def exists(self, u: SemanticUri) -> bool:
                    s = str(u)
                    return s in dirs or s in files

                def stat(self, u: SemanticUri) -> object:
                    s = str(u)
                    return SimpleNamespace(exists=(s in dirs or s in files), is_dir=(s in dirs))

                def mkdir(self, u: SemanticUri, parents: bool = False) -> None:
                    _ = parents
                    dirs.add(str(u))

                def iter_entries(self, u: SemanticUri, recursive: bool = False) -> tuple[SemanticUri, ...]:
                    _ = recursive
                    prefix = str(u).rstrip("/") + "/"
                    names: set[str] = set()
                    for k in (*dirs, *files.keys()):
                        if k.startswith(prefix):
                            rest = k[len(prefix) :]
                            if rest:
                                names.add(rest.split("/", 1)[0])
                    return tuple(u.join(n) for n in sorted(names))

                def read_bytes(self, u: SemanticUri) -> bytes:
                    return files[str(u)]

                def write_bytes(self, u: SemanticUri, data: bytes) -> None:
                    if fail_restore_write:
                        raise OSError("disk read-only during restore")
                    files[str(u)] = data

                def write_bytes_through_readonly(self, u: SemanticUri, data: bytes) -> None:
                    parent = str(u).rsplit("/", 1)[0]
                    dirs.add(parent)
                    dirs.add(str(dst_u))
                    files[str(u)] = data

                def delete(self, u: SemanticUri, recursive: bool = False) -> None:
                    if u == top_u and recursive:
                        files.pop(str(top_u.join("P01.md")), None)
                        files.pop(str(top_u.join("sub_01/plan.md")), None)
                        dirs.discard(str(top_u.join("sub_01")))
                        raise YscbError(ErrorCode.READONLY_VIOLATION, "P07.md locked on Windows")
                    files.pop(str(u), None)

                def delete_through_readonly(self, u: SemanticUri, recursive: bool = False) -> None:
                    _ = recursive
                    deleted_ro.append(str(u))
                    prefix = str(u).rstrip("/") + "/"
                    for k in [k for k in files if k == str(u) or k.startswith(prefix)]:
                        files.pop(k, None)
                    for d in [d for d in dirs if d == str(u) or d.startswith(prefix)]:
                        dirs.discard(d)

            class _Ctx:
                vfs = _MemVfs()
                caller_env: dict[str, str] = {}

                def load_config(self, _cls: object) -> AwConfig:
                    return AwConfig()

            with (
                patch("agents_workflow.plan_engine._load_workflow_registries", return_value=({}, {}, ())),
                patch("agents_workflow.plan_engine.resolve_plan_selector", return_value=(top_rel, top_u)),
                patch("agents_workflow.plan_engine._verify_plan_ready_for_archive", return_value=None),
                patch("agents_workflow.plan_engine._read_plan_ledger", return_value=orig_ld),
                patch("agents_workflow.plan_engine._prepend_audit", return_value=archived_ld),
                patch("agents_workflow.plan_engine._write_plan_ledger", side_effect=lambda _c, _u, ld: written_lds.append(ld)),
            ):
                with self.assertRaises(YscbError) as cm:
                    _run_plan_archive_scoped(_Ctx(), PlanArchiveInput(selector=top_rel))  # type: ignore[arg-type]
                self.assertEqual(cm.exception.detail.code, ErrorCode.READONLY_VIOLATION)
            return (files, dirs, deleted_ro, written_lds)

        files_ok, _dirs_ok, del_ok, lds_ok = _run_case(fail_restore_write=False)
        self.assertEqual(files_ok.get(str(top_u.join("P01.md"))), b"# P01\n")
        self.assertEqual(files_ok.get(str(top_u.join("sub_01/plan.md"))), b"# sub\n")
        self.assertEqual(files_ok.get(str(top_u.join("P07.md"))), b"# locked\n")
        self.assertEqual(del_ok, [str(dst_u)])
        self.assertEqual(lds_ok[-1], orig_ld)

        files_fail, _dirs_fail, del_fail, _lds_fail = _run_case(fail_restore_write=True)
        self.assertEqual(del_fail, [])
        self.assertEqual(files_fail.get(str(dst_u.join("P01.md"))), b"# P01\n")
        self.assertEqual(files_fail.get(str(dst_u.join("sub_01/plan.md"))), b"# sub\n")

    def test_vscode_dtos_headless_fallback_and_safe_plan_file_uri(self) -> None:
        """Headless fallback DTOs match ViewProtocol v1 contract without reload and _safe_plan_file_uri rejects unsafe paths."""
        from core.surface.sdk import SemanticUri
        from agents_workflow import vscode_dtos
        from agents_workflow.vscode_providers import _safe_plan_file_uri

        plan_u = SemanticUri("aw.plans", "2026_12_26_demo/sub_01_ui")
        self.assertEqual(str(_safe_plan_file_uri(plan_u, "./P01_requirements_spec.md")), "aw.plans://2026_12_26_demo/sub_01_ui/P01_requirements_spec.md")
        self.assertEqual(str(_safe_plan_file_uri(plan_u, "aw.plans://2026_12_26_demo/plan.md")), "aw.plans://2026_12_26_demo/plan.md")
        for bad in ("", "  ", "../secret.md", "/etc/passwd", "sub\\evil.md", "bad:colon.md"):
            self.assertEqual(str(_safe_plan_file_uri(plan_u, bad)), "aw.plans://2026_12_26_demo/sub_01_ui/plan.md")

        resp = vscode_dtos._FallbackViewTreeResponse(
            nodes=(
                vscode_dtos._FallbackViewNode(
                    id="n1",
                    label="Plan",
                    command=vscode_dtos._FallbackViewNodeCommand(kind="open_file", target_uri=plan_u),
                ),
            ),
            empty_message="",
        )
        diag = vscode_dtos._FallbackWorkspaceDiagnosticsResponse(
            items=(
                vscode_dtos._FallbackWorkspaceDiagnosticItem(
                    file_uri=plan_u.join("plan.md"),
                    message="missing",
                    line=3,
                    severity="warning",
                    code="aw.discuss:EMPTY",
                ),
            )
        )
        self.assertEqual(resp.protocol_version, 1)
        self.assertEqual(diag.items[0].line, 3)

    def test_vscode_plan_dir_context_actions_and_encoding(self) -> None:
        """Verify _plan_dir_actions gates set_active/archive by plan state & hierarchy and _encode_node serializes resource fields."""
        from core.surface.sdk import SemanticUri
        from agents_workflow.vscode_dtos import ViewHeaderCard, ViewNode
        from agents_workflow.vscode_providers import _encode_header_card, _encode_node, _format_plan_title, _plan_dir_actions

        self.assertEqual(_format_plan_title("2026_12_26_1335_vscode_support_v2_migration"), "VS Code Support v2 Migration")
        self.assertEqual(
            _format_plan_title("sub_04_context_menu_live_refresh_and_gdrive_ui"),
            "#04 Context Menu Live Refresh and GDrive UI",
        )
        hc_enc = _encode_header_card(
            ViewHeaderCard(
                title="#04 Context Menu",
                badge="ACTIVE",
                badge_tone="blue",
                breadcrumb_label="VS Code Support v2 Migration",
                progress_done=6,
                progress_total=8,
                progress_label="code.p06",
            )
        )
        self.assertIsNotNone(hc_enc)
        self.assertEqual(hc_enc["breadcrumb_label"], "VS Code Support v2 Migration")  # type: ignore[index]
        self.assertEqual(hc_enc["progress_done"], 6)  # type: ignore[index]

        top_u = SemanticUri("aw.plans", "2026_12_27_demo")
        sub_u = SemanticUri("aw.plans", "2026_12_27_demo/sub_01_ui")

        # Active top-level ACTIVE plan: open_plan_* only (no set_active, no archive)
        ids_a, args_a = _plan_dir_actions("2026_12_27_demo", top_u, "ACTIVE", is_active=True, is_top_level=True)
        self.assertEqual(ids_a, ("open_plan_editor", "open_plan_preview"))
        self.assertEqual(args_a["open_plan_editor"]["target_uri"], "aw.plans://2026_12_27_demo/plan.md")

        # Non-active top-level CLOSED plan: open_plan_* + set_active_plan + archive_plan
        ids_c, args_c = _plan_dir_actions("2026_12_27_demo", top_u, "CLOSED", is_active=False, is_top_level=True)
        self.assertEqual(ids_c, ("open_plan_editor", "open_plan_preview", "set_active_plan", "archive_plan"))
        self.assertEqual(args_c["set_active_plan"]["selector"], "2026_12_27_demo")
        self.assertEqual(args_c["archive_plan"]["selector"], "2026_12_27_demo")

        # Sub-plan even when CLOSED must never offer archive_plan
        ids_s, args_s = _plan_dir_actions("2026_12_27_demo/sub_01_ui", sub_u, "CLOSED", is_active=False, is_top_level=False)
        self.assertEqual(ids_s, ("open_plan_editor", "open_plan_preview", "set_active_plan"))
        self.assertNotIn("archive_plan", args_s)

        encoded = _encode_node(
            ViewNode(
                id="aw:plan:2026_12_27_demo",
                label="demo",
                action_ids=ids_c,
                action_args=args_c,
                resource_uri=top_u,
                resource_kind="dir",
            )
        )
        self.assertEqual(encoded["resource_uri"], "aw.plans://2026_12_27_demo")
        self.assertEqual(encoded["resource_kind"], "dir")
        self.assertEqual(encoded["action_ids"], list(ids_c))

    def test_plan_check_output_renders_passed_notes_and_omits_when_empty(self) -> None:
        out_with_notes = PlanCheckOutput(
            plan_rel="2026_12_23_demo",
            verdict="NOT_STARTED",
            paused=False,
            completed=False,
            passed_steps=("code.p06", "kdb.sync-docs"),
            frontier_step="code.p07",
            issues=(),
            message="Advanced 2 step(s); next frontier 'code.p07' is ready to start.",
            passed_notes=("[kdb.sync-docs] 已通過 172 篇託管文檔連結與錨點有效性檢核; 受波及託管文檔候選(1): docs/README.md",),
        )
        rendered = out_with_notes.render_text()
        self.assertIn("Passed: code.p06, kdb.sync-docs", rendered)
        self.assertIn("Note: [kdb.sync-docs] 已通過 172 篇託管文檔連結與錨點有效性檢核; 受波及託管文檔候選(1): docs/README.md", rendered)
        self.assertLess(rendered.index("Passed:"), rendered.index("Note:"))
        self.assertLess(rendered.index("Note:"), rendered.index("Frontier: code.p07"))

        out_plain = PlanCheckOutput(
            plan_rel="2026_12_23_demo",
            verdict="PASS",
            paused=False,
            completed=False,
            passed_steps=("code.p01",),
            frontier_step=None,
            issues=(),
            message="All queued steps passed (IDLE).",
        )
        self.assertNotIn("Note:", out_plain.render_text())

    def test_plan_status_subplan_tree_format_omits_parent_prefix(self) -> None:
        """Sub-plan rows render tree connectors with short sub_XX name while Active plan keeps full path."""
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.plan_engine import run_plan_status

        top_rel = "2026_12_26_0900_umbrella"
        sub1_rel = f"{top_rel}/sub_01_alpha"
        sub2_rel = f"{top_rel}/sub_02_beta"
        top_u = SemanticUri("aw.plans", top_rel)
        s1_u = SemanticUri("aw.plans", sub1_rel)
        s2_u = SemanticUri("aw.plans", sub2_rel)

        ld_top = ParsedPlanLedger(top_rel, "2026-12-26", None, (LedgerStepSnapshot("aw.sub-plan@alpha#01", "aw.sub-plan", "alpha", "01", "passed", ""), LedgerStepSnapshot("aw.sub-plan@beta#02", "aw.sub-plan", "beta", "02", "active", "")), ())
        ld_s1 = ParsedPlanLedger(sub1_rel, "2026-12-26", None, (LedgerStepSnapshot("aw.close", "aw.close", None, None, "passed", ""),), ())
        ld_s2 = ParsedPlanLedger(sub2_rel, "2026-12-26", None, (LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", None, "active", ""),), ())
        ledgers = {top_rel: ld_top, sub1_rel: ld_s1, sub2_rel: ld_s2}

        class _Ctx:
            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

        with (
            patch("agents_workflow.plan_engine._load_workflow_registries", return_value=({}, {}, ())),
            patch("agents_workflow.plan_engine.read_active_plan_rel", return_value=sub2_rel),
            patch("agents_workflow.plan_engine.list_active_plan_dirs", return_value=((top_rel, top_u, ((sub1_rel, s1_u), (sub2_rel, s2_u))),)),
            patch("agents_workflow.plan_engine._read_plan_ledger", side_effect=lambda _c, _u, rel: ledgers[rel]),
        ):
            st = run_plan_status(_Ctx())  # type: ignore[arg-type]

        self.assertEqual(st.active_plan, sub2_rel)
        self.assertEqual(len(st.rows), 3)
        self.assertTrue(st.rows[0].startswith(f"  {top_rel} "))
        self.assertTrue(st.rows[1].startswith("    ├─ sub_01_alpha "))
        self.assertTrue(st.rows[2].startswith("*   └─ sub_02_beta "))
        self.assertNotIn(top_rel, st.rows[1])
        self.assertNotIn(top_rel, st.rows[2])
        self.assertIn(f"Active plan: {sub2_rel}", st.render_text())

    def test_anti_tamper_and_archive_skip_consumed_on_resume_step(self) -> None:
        """Plan check and archive anti-tamper loops skip consumed on_resume steps."""
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.plan_engine import _run_plan_check_scoped, _verify_plan_ready_for_archive

        plan_uri = SemanticUri("aw.plans", "2026_12_26_0000_resume_demo")
        transient_spec = StepSpec(
            title="Transient Handoff",
            outputs=(StepOutputSpec(path="transient.md"),),
            gates=(TaskId("agents-workflow.check_outputs"),),
            on_resume=TaskId("demo.consume_transient"),
        )
        close_spec = StepSpec(title="Close", gates=(TaskId("agents-workflow.check_close"),))
        step_specs = {"demo.transient": transient_spec, "aw.close": close_spec}
        consumed_step = LedgerStepSnapshot("demo.transient", "demo.transient", None, None, "passed", "consumed", files=())
        active_close = LedgerStepSnapshot("aw.close", "aw.close", None, None, "active", "close", files=())
        passed_close = LedgerStepSnapshot("aw.close", "aw.close", None, None, "passed", "closed", files=())
        seen_gate_steps: list[str] = []

        class _FakeCtx:
            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

            def emit(self, *_args: object, **_kw: object) -> None:
                return None

        def _fake_eval(_ctx: object, _pu: object, st: LedgerStepSnapshot, *_args: object, **_kw: object) -> tuple[object, ...]:
            seen_gate_steps.append(st.step_id)
            return ("NOT_STARTED", "", (), (), None) if st.step_id == "demo.transient" else ("PASS", "ok", (), (), None)

        check_ledger = ParsedPlanLedger("resume_demo", "2026-12-26", None, (consumed_step, active_close), ())
        with (
            patch("agents_workflow.plan_engine._load_workflow_registries", return_value=(step_specs, {}, ())),
            patch("agents_workflow.plan_engine.resolve_plan_selector", return_value=("2026_12_26_0000_resume_demo", plan_uri)),
            patch("agents_workflow.plan_engine._read_plan_ledger", return_value=check_ledger),
            patch("agents_workflow.plan_engine._resolve_model_label", return_value="test-model"),
            patch("agents_workflow.plan_engine._ensure_frontier_scaffolded", side_effect=lambda _c, _u, _r, steps, _m, **_kw: tuple(steps)),
            patch("agents_workflow.plan_engine._write_plan_ledger"),
            patch("agents_workflow.plan_engine._evaluate_step_gates", side_effect=_fake_eval),
        ):
            out = _run_plan_check_scoped(_FakeCtx(), PlanSelectorInput(selector="2026_12_26_0000_resume_demo"))  # type: ignore[arg-type]
        self.assertEqual(out.verdict, "PASS")
        self.assertNotIn("demo.transient", seen_gate_steps)

        seen_gate_steps.clear()
        closed_ledger = ParsedPlanLedger("resume_demo", "2026-12-26", None, (consumed_step, passed_close), ())
        with (
            patch("agents_workflow.plan_engine._read_plan_ledger", return_value=closed_ledger),
            patch("agents_workflow.plan_engine._evaluate_step_gates", side_effect=_fake_eval),
        ):
            _verify_plan_ready_for_archive(_FakeCtx(), plan_uri, "2026_12_26_0000_resume_demo", step_specs)  # type: ignore[arg-type]
        self.assertNotIn("demo.transient", seen_gate_steps)

    def test_archive_preserves_handoff_on_copy_error_and_roadmap_promote_rollback(self) -> None:
        """Archive keeps source handoff.md if copy fails; roadmap promote cleans new plan dir if move fails."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.backlog import run_roadmap_promote
        from agents_workflow.plan_engine import _run_plan_archive_scoped

        top_rel = "2026_12_30_1000_keep_handoff"
        top_u = SemanticUri.parse(f"project://plans/{top_rel}")
        files: dict[str, bytes] = {
            str(top_u.join("plan.md")): b"# Plan\n",
            str(top_u.join("handoff.md")): b"# Crucial handoff\n",
        }
        orig_ld = object()
        written_lds: list[object] = []

        class _FailCopyVfs:
            def exists(self, u: SemanticUri) -> bool:
                s = str(u)
                return s in files or s == str(top_u) or s == "project://plans/archived"

            def stat(self, u: SemanticUri) -> object:
                s = str(u)
                if s in files:
                    return SimpleNamespace(exists=True, is_dir=False)
                return SimpleNamespace(exists=(s == str(top_u)), is_dir=(s == str(top_u)))

            def mkdir(self, _u: SemanticUri, parents: bool = False) -> None:
                _ = parents

            def iter_entries(self, u: SemanticUri, recursive: bool = False) -> tuple[SemanticUri, ...]:
                _ = recursive
                if u == top_u:
                    return (top_u.join("handoff.md"), top_u.join("plan.md"))
                return ()

            def read_bytes(self, u: SemanticUri) -> bytes:
                return files[str(u)]

            def write_bytes_through_readonly(self, _u: SemanticUri, _data: bytes) -> None:
                raise OSError("simulated disk full during archive copy")

            def delete(self, u: SemanticUri, recursive: bool = False) -> None:
                _ = recursive
                files.pop(str(u), None)

            def delete_through_readonly(self, _u: SemanticUri, recursive: bool = False) -> None:
                _ = recursive
                raise OSError("cleanup failure must not hide original copy error")

        class _ArchiveCtx:
            vfs = _FailCopyVfs()
            caller_env: dict[str, str] = {}

            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

        with (
            patch("agents_workflow.plan_engine._load_workflow_registries", return_value=({}, {}, ())),
            patch("agents_workflow.plan_engine.resolve_plan_selector", return_value=(top_rel, top_u)),
            patch("agents_workflow.plan_engine._verify_plan_ready_for_archive", return_value=None),
            patch("agents_workflow.plan_engine._read_plan_ledger", return_value=orig_ld),
            patch("agents_workflow.plan_engine._prepend_audit", return_value=object()),
            patch("agents_workflow.plan_engine._write_plan_ledger", side_effect=lambda _c, _u, ld: written_lds.append(ld)),
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                _run_plan_archive_scoped(_ArchiveCtx(), PlanArchiveInput(selector=top_rel))  # type: ignore[arg-type]
        self.assertIn(str(top_u.join("handoff.md")), files)
        self.assertEqual(written_lds[-1], orig_ld)

        # Roadmap promote cleans newly created plan directory and restores active_plan if move fails
        rm_dir = AwConfig().paths.roadmap
        rm_u = rm_dir.join("feat_x.md")
        created_rel = "2026_12_30_1001_feat_x"
        created_u = AwConfig().paths.plans.join(created_rel)
        deleted_dirs: list[str] = []
        active_writes: list[object] = []

        class _MoveFailVfs:
            def exists(self, u: SemanticUri) -> bool:
                return u in (rm_dir, rm_u, created_u)

            def stat(self, u: SemanticUri) -> object:
                return SimpleNamespace(exists=(u == rm_u), is_dir=False)

            def iter_entries(self, u: SemanticUri, recursive: bool = False) -> tuple[SemanticUri, ...]:
                _ = recursive
                return (rm_u,) if u == rm_dir else ()

            def move(self, _src: SemanticUri, _dst: SemanticUri) -> None:
                raise OSError("move failed")

            def delete(self, u: SemanticUri, recursive: bool = False) -> None:
                if recursive:
                    deleted_dirs.append(str(u))

        class _RmCtx:
            vfs = _MoveFailVfs()

            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

        with (
            patch("agents_workflow.backlog.read_active_plan_rel", return_value="prev_plan"),
            patch("agents_workflow.backlog.write_active_plan_rel", side_effect=lambda _c, v: active_writes.append(v)),
            patch(
                "agents_workflow.backlog.run_plan_new",
                return_value=PlanMutationOutput(created_rel, "aw.discuss@init", ("aw.discuss@init",), "ok"),
            ),
            patch("agents_workflow.backlog.refresh_vscode_plans_snapshot") as m_snap,
        ):
            with self.assertRaisesRegex(OSError, "move failed"):
                run_roadmap_promote(_RmCtx(), RoadmapPromoteInput(topic="feat_x.md"))  # type: ignore[arg-type]
        self.assertEqual(deleted_dirs, [str(created_u)])
        self.assertEqual(active_writes, ["prev_plan"])
        self.assertEqual(m_snap.call_count, 0)

    def test_plan_override_negatives_and_queue_pop_remove_boundaries(self) -> None:
        """Verify plan_override rejects invalid flag combos/missing frontier and queue handles empty/OOB safely."""
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from yscb.agents_workflow.sdk import AwConfig
        from agents_workflow.backlog import run_queue_pop, run_queue_remove
        from agents_workflow.plan_engine import run_plan_override

        class _EmptyQueueVfs:
            def exists(self, _u: SemanticUri) -> bool:
                return False

        class _Ctx:
            vfs = _EmptyQueueVfs()
            caller_env: dict[str, str] = {}

            def load_config(self, _cls: object) -> AwConfig:
                return AwConfig()

        with self.assertRaises(YscbError) as cm_neither:
            run_plan_override(_Ctx(), PlanOverrideInput(message="reason", skip=False, truncate=False))  # type: ignore[arg-type]
        self.assertEqual(cm_neither.exception.detail.code, ErrorCode.CONFIG_INVALID)

        with self.assertRaises(YscbError) as cm_both:
            run_plan_override(_Ctx(), PlanOverrideInput(message="reason", skip=True, truncate=True))  # type: ignore[arg-type]
        self.assertEqual(cm_both.exception.detail.code, ErrorCode.CONFIG_INVALID)

        with self.assertRaises(YscbError) as cm_empty_msg:
            run_plan_override(_Ctx(), PlanOverrideInput(message="   ", skip=True))  # type: ignore[arg-type]
        self.assertEqual(cm_empty_msg.exception.detail.code, ErrorCode.CONFIG_INVALID)

        idle_ld = ParsedPlanLedger("idle", "2026-12-30", None, (LedgerStepSnapshot("aw.discuss@init", "aw.discuss", "init", None, "passed", ""),), ())
        with (
            patch("agents_workflow.plan_engine._load_workflow_registries", return_value=({}, {}, ())),
            patch("agents_workflow.plan_engine.resolve_plan_selector", return_value=("idle", SemanticUri("aw.plans", "idle"))),
            patch("agents_workflow.plan_engine._read_plan_ledger", return_value=idle_ld),
        ):
            with self.assertRaises(YscbError) as cm_no_front:
                run_plan_override(_Ctx(), PlanOverrideInput(message="nothing active", skip=True))  # type: ignore[arg-type]
        self.assertEqual(cm_no_front.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        pop_empty = run_queue_pop(_Ctx())  # type: ignore[arg-type]
        self.assertIsNone(pop_empty.popped)
        self.assertEqual(pop_empty.items, ())

        for bad_idx in (0, 1, 5):
            with self.assertRaises(YscbError) as cm_oob:
                run_queue_remove(_Ctx(), QueueRemoveInput(index=bad_idx))  # type: ignore[arg-type]
            self.assertEqual(cm_oob.exception.detail.code, ErrorCode.CONFIG_INVALID)


class TestPlanEngineAndBacklogE2E(WorkspaceTestFixture):
    """End-to-end sandbox tests for Plan DAG state machine, anti-tamper, handoff, override, archive, and backlog."""

    def setUp(self) -> None:
        super().setUp()
        self.set_module_config("agents-workflow", {"language": "zh-TW"})

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_plan_lifecycle_anti_tamper_override_handoff_and_archive(self) -> None:
        cur_ref = TaskRef(TaskId("agents-workflow.plan_current"), Empty, PlanCurrentOutput)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
        ins_ref = TaskRef(TaskId("agents-workflow.plan_insert"), PlanMutateStepsInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        ovr_ref = TaskRef(TaskId("agents-workflow.plan_override"), PlanOverrideInput, PlanMutationOutput)
        res_ref = TaskRef(TaskId("agents-workflow.plan_resume"), PlanSelectorInput, PlanResumeOutput)
        arc_ref = TaskRef(TaskId("agents-workflow.plan_archive"), PlanArchiveInput, PlanArchiveOutput)
        sch_ref = TaskRef(TaskId("agents-workflow.plan_search"), PlanSearchInput, PlanSearchOutput)
        act_ref = TaskRef(TaskId("agents-workflow.plan_set_active"), PlanSetActiveInput, PlanMutationOutput)
        wfs_ref = TaskRef(TaskId("agents-workflow.workflow_show"), WorkflowShowInput, WorkflowInspectOutput)
        gated_scope = frozenset({TaskId("agents-workflow.plan_override")})

        with self.client() as cli:
            self.assertEqual(assert_outcome_ok(self, cli.call(cur_ref, Empty())).active_plan, "none")
            assert_outcome_error(self, cli.call(chk_ref, PlanSelectorInput()), ErrorCode.BUSINESS_FAILURE)

            wf_out = assert_outcome_ok(self, cli.call(wfs_ref, WorkflowShowInput(node_ref="aw.research@cache")))
            self.assertEqual(len(wf_out.lines), 3)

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
            self.assertEqual(c_pause.plan_state, "PAUSED")
            self.assertEqual(c_pause.frontier_step, "aw.handoff#01")
            r_burn = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertEqual(r_burn.consumed_step, "aw.handoff#01")
            self.assertIn("Finish cache research", r_burn.output_text)
            self.assertFalse((plan_dir / "handoff.md").exists())

            # Second aw.handoff#02 MUST NOT roll back already-consumed aw.handoff#01 even while new handoff.md exists!
            assert_outcome_ok(self, cli.call(ins_ref, PlanMutateStepsInput(nodes=("aw.handoff",))))
            (plan_dir / "handoff.md").write_text(
                "# 交接快照 2\n\n## 1. 進度\nCode example `[YYYY-MM-DD]` ok.\n\n## 2. 下一步\nContinue.\n",
                encoding="utf-8",
            )
            c_pause2 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_pause2.paused)
            self.assertEqual(c_pause2.frontier_step, "aw.handoff#02")
            r_burn2 = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertEqual(r_burn2.consumed_step, "aw.handoff#02")

            # Anti-tamper rollback across consumed aw.handoff#01/#02 must NOT strand the plan!
            (plan_dir / "discuss_init.md").write_text("# 討論紀錄\n\n## 1. 背景\n[待填寫]\n", encoding="utf-8")
            c_rb = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_rb.frontier_step, "aw.discuss@init")
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題定義\nRestored context.\n\n## 2. 決策紀錄與確認清單\n- **DR-01**：Keep DAG pure.\n- [x] Done.\n",
                encoding="utf-8",
            )
            c_re = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_re.passed_steps, ("aw.discuss@init",))
            self.assertEqual(c_re.frontier_step, "aw.research-frame@cache")

            # Recovery capsule when no handoff is active includes DR-01, impacted files, and resolved doc path
            r_cap = assert_outcome_ok(self, cli.call(res_ref, PlanSelectorInput()))
            self.assertIsNone(r_cap.consumed_step)
            self.assertIn("aw.research-frame@cache", r_cap.output_text)
            self.assertIn("DR-01", r_cap.output_text)
            self.assertIn("Impacted files:", r_cap.output_text)
            self.assertNotIn("skill://", r_cap.output_text)

            # Override --skip and --truncate -> plan reaches IDLE (archive MUST be blocked until aw.close!)
            assert_outcome_ok(
                self,
                cli.call(ovr_ref, PlanOverrideInput(message="skip research-frame", skip=True), approval_scope=gated_scope),
            )
            assert_outcome_ok(
                self,
                cli.call(ovr_ref, PlanOverrideInput(message="truncate remaining research", truncate=True), approval_scope=gated_scope),
            )
            c_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertFalse(c_idle.completed)
            self.assertEqual(c_idle.plan_state, "IDLE")
            assert_outcome_error(
                self, cli.call(arc_ref, PlanArchiveInput(selector="alpha")), ErrorCode.BUSINESS_FAILURE
            )

            # Sub-plan 2-level nesting OK (auto-linked in parent), 3-level forbidden, archive rejects sub-plan
            sub = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="part1", parent="alpha")))
            assert_outcome_error(
                self, cli.call(new_ref, PlanNewInput(slug="too_deep", parent=sub.plan_rel)), ErrorCode.BUSINESS_FAILURE
            )
            assert_outcome_error(
                self, cli.call(arc_ref, PlanArchiveInput(selector="sub_01")), ErrorCode.BUSINESS_FAILURE
            )
            assert_outcome_ok(
                self, cli.call(ovr_ref, PlanOverrideInput(message="skip sub discuss", skip=True, plan=sub.plan_rel), approval_scope=gated_scope)
            )
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",), plan=sub.plan_rel)))
            c_sub_closed = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=sub.plan_rel)))
            self.assertEqual(c_sub_closed.plan_state, "CLOSED")

            # Close parent plan (parent's auto-linked aw.sub-plan@part1#01 passes, then aw.close passes)
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",), plan=plan_rel)))
            c_parent_closed = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=plan_rel)))
            self.assertTrue(c_parent_closed.completed)
            self.assertEqual(c_parent_closed.plan_state, "CLOSED")

            st_ref = TaskRef(TaskId("agents-workflow.plan_status"), Empty, PlanStatusOutput)
            st_closed = assert_outcome_ok(self, cli.call(st_ref, Empty()))
            self.assertIsNotNone(st_closed.recent_closed)
            self.assertIn(plan_rel, st_closed.recent_closed or "")
            self.assertIn("Recent closed:", st_closed.render_text())

            rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
            rel_out = assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            self.assertTrue(rel_out.ok)
            self.assertEqual(rel_out.exit_code(), 0)
            self.assertEqual(
                ReleaseReport(False, False, (), (), (), (), (), (), ("err",)).exit_code(),
                1,
            )

            assert_outcome_error(
                self,
                cli.call(ovr_ref, PlanOverrideInput(message="no token", skip=True, plan=plan_rel)),
                ErrorCode.SECURITY_GATED,
            )
            arc = assert_outcome_ok(self, cli.call(arc_ref, PlanArchiveInput(selector="alpha", model="TestModel")))
            self.assertTrue(arc.cleared_active)
            self.assertIsNone(assert_outcome_ok(self, cli.call(st_ref, Empty())).recent_closed)
            self.assertEqual(assert_outcome_ok(self, cli.call(cur_ref, Empty())).active_plan, "none")
            arch_yyyy, arch_mm = plan_rel.split("_", 2)[:2]
            self.assertIn(f"/{arch_yyyy}/{arch_mm}/{plan_rel}", arc.archived_uri)
            arch_dir = self.sandbox.project_dir / "plans" / "archived" / arch_yyyy / arch_mm / plan_rel
            self.assertTrue((arch_dir / "plan.md").is_file())
            self.assertFalse((arch_dir / "handoff.md").exists())
            self.assertIn("ARCHIVE", (arch_dir / "plan.md").read_text(encoding="utf-8"))

            # Legacy archived/YYYY/MM/<plan> layout + --dr + --limit search
            leg_dir = self.sandbox.project_dir / "plans" / "archived" / "2025" / "11" / "2025_11_01_legacy"
            leg_dir.mkdir(parents=True, exist_ok=True)
            (leg_dir / "plan.md").write_text("# Plan Ledger\n", encoding="utf-8")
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
        q_add = TaskRef(TaskId("agents-workflow.queue_add"), QueueAddInput, QueueStateOutput)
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

            # Normalize "1" / "[TODO-01]" -> "TODO-01" and deduplicate repeated IDs -> aw.todo#TODO-01
            tp_new = assert_outcome_ok(
                self, cli.call(td_prom, TodoPromoteInput(todo_ids=("1", "[TODO-01]"), slug="fix_typo"))
            )
            self.assertTrue(tp_new.created_new)
            self.assertEqual(tp_new.added_steps.count("aw.todo#TODO-01"), 1)
            tp_app = assert_outcome_ok(self, cli.call(td_prom, TodoPromoteInput(todo_ids=("TODO-2",))))
            self.assertFalse(tp_app.created_new)
            self.assertEqual(tp_app.added_steps, ("aw.todo#TODO-02",))

            # Complete discuss_init.md, then aw.todo#TODO-01 should report IN_PROGRESS until checked [x]
            pdir = self.sandbox.project_dir / "plans" / tp_new.plan_rel
            (pdir / "discuss_init.md").write_text(
                "# Discuss\n\n## 1. 背景與問題定義\nFix.\n\n## 2. 決策紀錄與確認清單\n- [x] Go.\n",
                encoding="utf-8",
            )
            c_inprog = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_inprog.verdict, "IN_PROGRESS")
            self.assertEqual(c_inprog.frontier_step, "aw.todo#TODO-01")
            todo_md = rm_dir / "TODO.md"
            todo_md.write_text(todo_md.read_text(encoding="utf-8").replace("- [ ] **TODO-01**", "- [x] **TODO-01**"), encoding="utf-8")
            # Completed [x] TODO item cannot be promoted again
            assert_outcome_error(
                self, cli.call(td_prom, TodoPromoteInput(todo_ids=("1",), slug="dup_done")), ErrorCode.BUSINESS_FAILURE
            )
            c_pass1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_pass1.passed_steps, ("aw.todo#TODO-01",))
            self.assertEqual(c_pass1.frontier_step, "aw.todo#TODO-02")

            # Zero-footprint optional queue: empty leaves no QUEUE.md; pop/remove deletes QUEUE.md when empty
            q_file = rm_dir / "QUEUE.md"
            self.assertEqual(assert_outcome_ok(self, cli.call(q_list, Empty())).items, ())
            self.assertFalse(q_file.exists())
            assert_outcome_ok(self, cli.call(q_add, QueueAddInput(entry="task-B")))
            assert_outcome_error(self, cli.call(q_ins, QueueItemInput(entry="task-bad", index=0)), ErrorCode.CONFIG_INVALID)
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
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        st_ref = TaskRef(TaskId("agents-workflow.plan_status"), Empty, PlanStatusOutput)
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)

        with self.client() as cli:
            assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))

            # 1) Parameterless aw.research: single-turn complete §1-§3 advances frame+analyze -> conclude WAITING_APPROVAL -> IDLE -> CLOSED
            res_p = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="bare_aw_res", steps=("aw.research",))))
            rdir = self.sandbox.project_dir / "plans" / res_p.plan_rel
            r_body = (
                "# 專題調研與分析報告 (Research Report)\n\n"
                "> **建立日期**：2026-12-23  \n> **狀態帳本**：[plan.md](./plan.md)  \n\n"
                "## 1. 背景與調研目標\n\nProblem framing.\n\n"
                "## 2. 核心分析與實證評估\n\nFree-form baseline and deep-dive evidence.\n\n"
                "## 3. 結論與後續建議\n\nAdopt proven baseline approach.\n\n"
                "- [ ] 確認開發者對調研結論與後續方向之拍板\n"
            )
            r_unfilled = r_body.replace(
                "Problem framing.\n",
                "- 目標：[待於 aw.research-frame 展開目標與邊界]\n",
            )
            (rdir / "R01_topic.md").write_text(r_unfilled, encoding="utf-8")
            c_ph = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=res_p.plan_rel)))
            self.assertEqual(c_ph.verdict, "FAIL")
            self.assertEqual(c_ph.frontier_step, "aw.research-frame")
            self.assertTrue(any(i.category == "PLACEHOLDER" for i in c_ph.issues))

            (rdir / "R01_topic.md").write_text(r_body, encoding="utf-8")
            c_wait = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=res_p.plan_rel)))
            self.assertEqual(c_wait.passed_steps, ("aw.research-frame", "aw.research-analyze"))
            self.assertEqual(c_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait.status_label, "WAITING_APPROVAL")
            self.assertIn("[WAITING_APPROVAL]", c_wait.render_text())
            self.assertTrue(any(i.severity == "INFO" for i in c_wait.issues))
            self.assertEqual(c_wait.frontier_step, "aw.research-conclude")

            assert_outcome_error(
                self,
                cli.call(chk_ref, PlanSelectorInput(selector="a", plan="b")),
                ErrorCode.BUSINESS_FAILURE,
            )

            (rdir / "R01_topic.md").write_text(r_body.replace("- [ ]", "- [x]"), encoding="utf-8")
            c_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertFalse(c_idle.completed)
            self.assertEqual(c_idle.plan_state, "IDLE")
            self.assertEqual(c_idle.passed_steps, ("aw.research-conclude",))

            st_idle = assert_outcome_ok(self, cli.call(st_ref, Empty()))
            self.assertTrue(any("[IDLE: 3/3 - ready for plan add or aw.close]" in r for r in st_idle.rows))

            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",))))
            c_closed = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertTrue(c_closed.completed)
            self.assertEqual(c_closed.plan_state, "CLOSED")
            st_closed = assert_outcome_ok(self, cli.call(st_ref, Empty()))
            self.assertTrue(any("[CLOSED: 4/4 - ready to archive]" in r for r in st_closed.rows))

            # 2) aw.revision@poc-lru#01 + aw.revision#02 monotonic #key & empty-field rejection
            rev_p = assert_outcome_ok(
                self, cli.call(new_ref, PlanNewInput(slug="rev_hard", steps=("aw.revision@poc-lru", "aw.revision")))
            )
            self.assertEqual(rev_p.added_or_changed, ("aw.revision@poc-lru#01", "aw.revision#02"))
            rev_dir = self.sandbox.project_dir / "plans" / rev_p.plan_rel
            c_blank = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_blank.verdict, "FAIL")
            self.assertTrue(any(i.category == "EMPTY_FIELD" for i in c_blank.issues))

            (rev_dir / "revision_log.md").write_text(
                "# 快速迭代紀錄書\n\n> **建立日期**：2026-12-21\n> **狀態帳本**：[plan.md](./plan.md)\n\n"
                "## 1. 迭代紀錄清單\n\n"
                "### [REV-01] poc-lru\n"
                "- **異動檔案**：`foo.py`\n"
                "- **變更摘要**：Built LRU prototype.\n"
                "- **驗證結果**：Passed 3/3.\n"
                "- [ ] 完成變更與回歸驗證\n\n"
                "### [REV-02] 快速迭代推進\n"
                "- **異動檔案**：`bar.py`\n"
                "- **變更摘要**：Cleaned up edge cases.\n"
                "- **驗證結果**：Passed 5/5.\n"
                "- [x] 完成變更與回歸驗證\n",
                encoding="utf-8",
            )
            self.assertEqual(assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput())).verdict, "IN_PROGRESS")
            (rev_dir / "revision_log.md").write_text(
                (rev_dir / "revision_log.md").read_text(encoding="utf-8").replace("- [ ]", "- [x]"),
                encoding="utf-8",
            )
            c_rev_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_rev_idle.plan_state, "IDLE")
            self.assertEqual(c_rev_idle.passed_steps, ("aw.revision@poc-lru#01", "aw.revision#02"))

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_sub_plan_jit_scaffolding_parent_link_and_close_lifecycle(self) -> None:
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        arc_ref = TaskRef(TaskId("agents-workflow.plan_archive"), PlanArchiveInput, PlanArchiveOutput)
        wfl_ref = TaskRef(TaskId("agents-workflow.workflow_list"), Empty, WorkflowInspectOutput)

        with self.client() as cli:
            wfl = assert_outcome_ok(self, cli.call(wfl_ref, Empty()))
            wfl_txt = wfl.render_text()
            self.assertIn("[Workflows]", wfl_txt)
            self.assertIn("[Standalone Steps]", wfl_txt)
            self.assertIn("[Member Steps]", wfl_txt)

            # 1) Create parent with 2 pre-planned sub-plans: engine (#01) JIT-scaffolded immediately, ui (#02) deferred!
            parent = assert_outcome_ok(
                self,
                cli.call(new_ref, PlanNewInput(slug="umbrella", steps=("aw.sub-plan@engine", "aw.sub-plan@ui"))),
            )
            self.assertEqual(parent.added_or_changed, ("aw.sub-plan@engine#01", "aw.sub-plan@ui#02"))
            pdir = self.sandbox.project_dir / "plans" / parent.plan_rel
            sub1_dir = pdir / "sub_01_engine"
            sub2_dir = pdir / "sub_02_ui"
            self.assertTrue((sub1_dir / "plan.md").is_file())
            self.assertFalse(sub2_dir.exists())
            parent_md = (pdir / "plan.md").read_text(encoding="utf-8")
            self.assertIn("[sub_01_engine/](./sub_01_engine/plan.md)", parent_md)

            # Reject 3rd-level nesting via aw.sub-plan inside child
            assert_outcome_error(
                self,
                cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.sub-plan@too_deep",), plan=f"{parent.plan_rel}/sub_01_engine")),
                ErrorCode.BUSINESS_FAILURE,
            )

            # Parent check holds at WAITING_SUB_PLAN while sub_01_engine is IDLE/ACTIVE
            c_wait1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=parent.plan_rel)))
            self.assertEqual(c_wait1.verdict, "IN_PROGRESS")
            self.assertEqual(c_wait1.status_label, "WAITING_SUB_PLAN")
            self.assertEqual(c_wait1.frontier_step, "aw.sub-plan@engine#01")

            # Add work + close to sub_01_engine, verify parent advances and JIT-scaffolds sub_02_ui!
            sub1_rel = f"{parent.plan_rel}/sub_01_engine"
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.discuss", "aw.close"), plan=sub1_rel)))
            (sub1_dir / "discuss_init.md").write_text(
                "# 討論\n\n## 1. 背景與問題定義\nEngine scope.\n\n## 2. 決策紀錄與確認清單\n- [x] Approved.\n",
                encoding="utf-8",
            )
            c_sub1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=sub1_rel)))
            self.assertEqual(c_sub1.plan_state, "CLOSED")

            # Pre-create sub_02_ui via --parent BEFORE parent check (bidirectional bind to existing aw.sub-plan@ui#02!)
            sub2_created = assert_outcome_ok(
                self,
                cli.call(new_ref, PlanNewInput(slug="ui", parent=parent.plan_rel, steps=("aw.discuss", "aw.close"))),
            )
            self.assertEqual(sub2_created.plan_rel, f"{parent.plan_rel}/sub_02_ui")
            (sub2_dir / "discuss_init.md").write_text(
                "# 討論\n\n## 1. 背景與問題定義\nUI scope.\n\n## 2. 決策紀錄與確認清單\n- [x] Approved.\n",
                encoding="utf-8",
            )
            c_sub2 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=sub2_created.plan_rel)))
            self.assertEqual(c_sub2.plan_state, "CLOSED")

            # Parent check passes both sub-plans -> reaches IDLE and surfaces dynamic passed_notes in stdout!
            c_p_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=parent.plan_rel)))
            self.assertEqual(c_p_idle.plan_state, "IDLE")
            self.assertEqual(c_p_idle.passed_steps, ("aw.sub-plan@engine#01", "aw.sub-plan@ui#02"))
            self.assertTrue(any("[aw.sub-plan@engine#01]" in n for n in c_p_idle.passed_notes))
            self.assertIn("Note: [aw.sub-plan@engine#01]", c_p_idle.render_text())
            assert_outcome_error(
                self,
                cli.call(arc_ref, PlanArchiveInput(selector=parent.plan_rel)),
                ErrorCode.BUSINESS_FAILURE,
            )

            # Close parent -> CLOSED, then reopen with aw.discuss@followup + aw.close#02!
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",), plan=parent.plan_rel)))
            c_p_close1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=parent.plan_rel)))
            self.assertEqual(c_p_close1.plan_state, "CLOSED")
            self.assertEqual(c_p_close1.passed_steps, ("aw.close",))

            reopen = assert_outcome_ok(
                self,
                cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.discuss@followup", "aw.close"), plan=parent.plan_rel)),
            )
            self.assertEqual(reopen.added_or_changed, ("aw.discuss@followup", "aw.close#02"))
            (pdir / "discuss_followup.md").write_text(
                "# 討論\n\n## 1. 背景與問題定義\nFollow-up.\n\n## 2. 決策紀錄與確認清單\n- [x] Done.\n",
                encoding="utf-8",
            )
            # Dangling handoff.md must block aw.close#02
            (pdir / "handoff.md").write_text("# stale\n", encoding="utf-8")
            c_blocked = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=parent.plan_rel)))
            self.assertEqual(c_blocked.verdict, "FAIL")
            self.assertEqual(c_blocked.frontier_step, "aw.close#02")
            (pdir / "handoff.md").unlink()

            c_p_close2 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=parent.plan_rel)))
            self.assertTrue(c_p_close2.completed)
            self.assertEqual(c_p_close2.plan_state, "CLOSED")
            self.assertEqual(c_p_close2.passed_steps, ("aw.close#02",))

            arc = assert_outcome_ok(
                self,
                cli.call(arc_ref, PlanArchiveInput(selector=parent.plan_rel)),
            )
            self.assertIn(parent.plan_rel, arc.archived_uri)

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_aw_batch_workflow_gates_deferred_issues_and_full_lifecycle(self) -> None:
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
        ins_ref = TaskRef(TaskId("agents-workflow.plan_insert"), PlanMutateStepsInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)

        with self.client() as cli:
            assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            batch = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="mega_batch", steps=("aw.batch",))))
            self.assertEqual(batch.added_or_changed, ("aw.batch-plan", "aw.batch-review"))
            pdir = self.sandbox.project_dir / "plans" / batch.plan_rel
            bp_file = pdir / "batch_blueprint.md"
            self.assertTrue(bp_file.is_file())

            # 1) gate_batch_plan rejects residual template placeholders
            c_ph = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_ph.verdict, "FAIL")
            self.assertTrue(any(i.category == "PLACEHOLDER" for i in c_ph.issues))

            # 2) gate_batch_plan rejects empty §2 sub-plan table
            bp_no_rows = (
                "# 批次子計畫藍圖與授權契約 (Batch Blueprint)\n\n"
                "> **建立日期**：2026-12-23\n> **狀態帳本**：[plan.md](./plan.md)\n\n"
                "## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)\n\n- 完成多子計畫批次交付。\n\n"
                "## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)\n\n"
                "| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |\n"
                "| :---: | :--- | :--- | :--- | :--- |\n\n"
                "## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)\n\n"
                "- Blocking 立即停手轉 discuss；Non-Blocking 記 deferred_issues.md。\n\n"
                "## 4. 批次藍圖簽核 (Blueprint Approval)\n\n"
                "- [ ] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議\n"
            )
            bp_file.write_text(bp_no_rows, encoding="utf-8")
            c_no_rows = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_no_rows.verdict, "FAIL")
            self.assertTrue(any(i.category == "SUB_PLAN_TABLE" for i in c_no_rows.issues))

            # 2b) English-renamed empty §2 table must still fail (no false-positive header count)
            bp_en_empty = bp_no_rows.replace(
                "| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |",
                "| # | Sub-Plan | Workflow | Summary | Dep |",
            )
            bp_file.write_text(bp_en_empty, encoding="utf-8")
            c_en_empty = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_en_empty.verdict, "FAIL")
            self.assertTrue(any(i.category == "SUB_PLAN_TABLE" for i in c_en_empty.issues))

            # 3) gate_batch_plan valid blueprint unchecked -> WAITING_APPROVAL; checked -> PASS & ADVANCE
            bp_valid = bp_no_rows.replace(
                "| :---: | :--- | :--- | :--- | :--- |\n",
                "| :---: | :--- | :--- | :--- | :--- |\n| 01 | s1 | aw.discuss | 完成第一子計畫 | 無 |\n",
            )
            bp_file.write_text(bp_valid, encoding="utf-8")
            c_bp_wait = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_bp_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_bp_wait.status_label, "WAITING_APPROVAL")
            self.assertEqual(c_bp_wait.frontier_step, "aw.batch-plan")

            bp_file.write_text(bp_valid.replace("- [ ]", "- [x]"), encoding="utf-8")
            c_bp_pass = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_bp_pass.passed_steps, ("aw.batch-plan",))
            self.assertEqual(c_bp_pass.frontier_step, "aw.batch-review")
            self.assertEqual(c_bp_pass.exit_code(), 0)

            # 4) gate_batch_review rejects 0 sub-plans in plan.md
            sum_file = pdir / "batch_summary.md"
            sum_base = (
                "# 批次總驗收與延後項裁決報告 (Batch Summary)\n\n"
                "> **建立日期**：2026-12-23\n> **狀態帳本**：[plan.md](./plan.md)\n\n"
                "## 1. 子計畫交付總覽 (Sub-Plan Deliverables Summary)\n\n"
                "| 子計畫 | 採用工作流 | 最終狀態 | 交付摘要與驗證證據 |\n"
                "| :--- | :--- | :---: | :--- |\n"
                "| sub_01_s1 | aw.discuss | CLOSED | 完成需求對齊與驗證 |\n\n"
                "## 2. 延後議題裁決清單 (Deferred Issues Disposition)\n\n"
                "- **非阻斷延後項處置摘要**：無延後議題\n\n"
                "## 3. 整體總結與後續建議 (Overall Summary & Follow-Up)\n\n"
                "- 全部子計畫均已收斂。\n\n"
                "## 4. 批次總驗收簽核 (Batch Acceptance Sign-Off)\n\n"
                "- [ ] 確認全體子計畫交付成果與延後議題處置建議，准予完成批次總驗收\n"
            )
            sum_file.write_text(sum_base, encoding="utf-8")
            c_no_sub = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_no_sub.verdict, "FAIL")
            self.assertTrue(any(i.category == "MISSING_SUB_PLANS" for i in c_no_sub.issues))

            # 5) Insert aw.sub-plan@s1 ahead of aw.batch-review, complete sub_01_s1, and log DI-01 in deferred_issues.md
            ins_out = assert_outcome_ok(
                self, cli.call(ins_ref, PlanMutateStepsInput(nodes=("aw.sub-plan@s1",), plan=batch.plan_rel))
            )
            self.assertEqual(ins_out.added_or_changed, ("aw.sub-plan@s1#01",))
            sub1_rel = f"{batch.plan_rel}/sub_01_s1"
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.discuss", "aw.close"), plan=sub1_rel)))
            (pdir / "sub_01_s1" / "discuss_init.md").write_text(
                "# 討論\n\n## 1. 背景與問題定義\nSub1 scope.\n\n## 2. 決策紀錄與確認清單\n- [x] Done.\n",
                encoding="utf-8",
            )
            c_sub1 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=sub1_rel)))
            self.assertEqual(c_sub1.plan_state, "CLOSED")

            # 5b) Empty deferred_issues.md with English headers does not block "無延後議題"; empty §3 must fail
            (pdir / "deferred_issues.md").write_text(
                "# Deferred Issues\n\n## 1. List\n\n| ID | Sub | Summary | Basis | Action |\n| :---: | :--- | :--- | :--- | :--- |\n",
                encoding="utf-8",
            )
            sum_file.write_text(sum_base.replace("- 全部子計畫均已收斂。", ""), encoding="utf-8")
            c_empty_s3 = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_empty_s3.passed_steps, ("aw.sub-plan@s1#01",))
            self.assertEqual(c_empty_s3.verdict, "FAIL")
            self.assertTrue(any(i.category == "EMPTY" for i in c_empty_s3.issues))

            sum_file.write_text(sum_base, encoding="utf-8")
            c_empty_di_ok = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_empty_di_ok.verdict, "IN_PROGRESS")
            self.assertEqual(c_empty_di_ok.status_label, "WAITING_APPROVAL")

            # 5c) Partial placeholder in deferred_issues.md must fail instead of being silently dropped
            (pdir / "deferred_issues.md").write_text(
                "# 非阻斷延後議題清單 (Deferred Issues)\n\n"
                "## 1. 非阻斷延後項總覽表\n\n"
                "| 編號 | 來源子計畫 | 異常摘要 | 非阻斷判定依據 | 建議處置 |\n"
                "| :---: | :--- | :--- | :--- | :--- |\n"
                "| DI-01 | sub_01_s1 | 次要提示文字可微調 | [待填寫] | 記入 TODO |\n",
                encoding="utf-8",
            )
            c_partial_ph = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_partial_ph.verdict, "FAIL")
            self.assertTrue(any(i.category == "PLACEHOLDER" for i in c_partial_ph.issues))

            (pdir / "deferred_issues.md").write_text(
                "# 非阻斷延後議題清單 (Deferred Issues)\n\n"
                "## 1. 非阻斷延後項總覽表\n\n"
                "| 編號 | 來源子計畫 | 異常摘要 | 非阻斷判定依據 | 建議處置 |\n"
                "| :---: | :--- | :--- | :--- | :--- |\n"
                "| DI-01 | sub_01_s1 | 次要提示文字可微調 | 不影響後續子計畫 | 記入 TODO |\n",
                encoding="utf-8",
            )

            # 6) gate_batch_review rejects batch_summary.md claiming none or only matching DI-010 substring
            c_miss_di = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_miss_di.verdict, "FAIL")
            self.assertEqual(c_miss_di.frontier_step, "aw.batch-review")
            self.assertTrue(any(i.category == "DEFERRED_DISPOSITION" for i in c_miss_di.issues))

            sum_file.write_text(
                sum_base.replace("- **非阻斷延後項處置摘要**：無延後議題", "- **DI-010**：無關編號不應誤匹配目標延後項。"),
                encoding="utf-8",
            )
            c_miss_id = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_miss_id.verdict, "FAIL")
            self.assertTrue(any(i.category == "DEFERRED_DISPOSITION" and "DI-01" in i.message for i in c_miss_id.issues))

            # 7) Cover DI-01 -> WAITING_APPROVAL -> check [x] -> IDLE -> aw.close -> CLOSED
            sum_with_di = sum_base.replace(
                "- **非阻斷延後項處置摘要**：無延後議題",
                "- **DI-01**：來源 `sub_01_s1`，建議記入 TODO 延後微調。",
            )
            sum_file.write_text(sum_with_di, encoding="utf-8")
            c_rev_wait = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_rev_wait.verdict, "IN_PROGRESS")
            self.assertEqual(c_rev_wait.status_label, "WAITING_APPROVAL")

            sum_file.write_text(sum_with_di.replace("- [ ]", "- [x]"), encoding="utf-8")
            c_rev_idle = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertEqual(c_rev_idle.plan_state, "IDLE")
            self.assertEqual(c_rev_idle.passed_steps, ("aw.batch-review",))

            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.close",), plan=batch.plan_rel)))
            c_closed = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput(selector=batch.plan_rel)))
            self.assertTrue(c_closed.completed)
            self.assertEqual(c_closed.plan_state, "CLOSED")

    @e2e_test
    @test_timeout(60000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_plan_mutation_emits_frontier_guidance_and_skill_paths(self) -> None:
        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
        ins_ref = TaskRef(TaskId("agents-workflow.plan_insert"), PlanMutateStepsInput, PlanMutationOutput)

        with self.client() as cli:
            assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            created = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="guide_check", steps=("aw.discuss",))))
            self.assertEqual(created.active_step, "aw.discuss@init")
            self.assertTrue(any("discuss_init.md" in o for o in created.frontier_outputs))
            self.assertTrue(any("discuss.md" in g for g in created.frontier_guides))
            self.assertTrue(any("discuss (" in s and "SKILL.md)" in s for s in created.frontier_skills))
            rendered_new = created.render_text()
            self.assertIn("Output: discuss_init.md", rendered_new)
            self.assertIn("Guide:", rendered_new)
            self.assertIn("SKILL.md)", rendered_new)

            ins_out = assert_outcome_ok(
                self, cli.call(ins_ref, PlanMutateStepsInput(nodes=("aw.research@demo",), plan=created.plan_rel))
            )
            self.assertEqual(ins_out.active_step, "aw.research-frame@demo")
            self.assertTrue(any("research.md" in g for g in ins_out.frontier_guides))
            self.assertTrue(
                any("plan (" in s and "SKILL.md)" in s for s in ins_out.frontier_skills),
                f"Expected materialized SKILL.md path in frontier_skills: {ins_out.frontier_skills}",
            )
            self.assertIn("SKILL.md)", ins_out.render_text())

            add_out = assert_outcome_ok(
                self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.revision",), plan=created.plan_rel))
            )
            self.assertEqual(add_out.active_step, "aw.research-frame@demo")
            self.assertTrue(bool(add_out.frontier_guides))

    @e2e_test
    @test_timeout(60000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_plan_auto_flag_passthrough_and_fallback(self) -> None:
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri
        from agents_workflow.plan_engine import (
            _evaluate_step_gates,
            _prepare_steps_for_plan,
            _resolve_frontier_guidance,
        )
        from yscb.agents_workflow.sdk import AwConfig, PlanGateResult, PlanPrepareResult

        rel_ref = TaskRef(TaskId("agents-workflow.release_cmd"), ReleaseCliInput, ReleaseReport)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        plan_uri = SemanticUri("aw.plans", "demo_auto")

        spec_with_auto = StepSpec(
            title="Demo",
            refs=StepRefsSpec(skills=("plan",), docs=("skill://plan/references/discuss.md",)),
            outputs=(StepOutputSpec(path="normal.md", template="aw.template://discuss.tmpl.md"),),
            auto_refs=StepRefsSpec(skills=("auto",), docs=("skill://plan/references/revision.md",)),
            auto_outputs=(StepOutputSpec(path="auto_merged.md", template="aw.template://revision_log.tmpl.md"),),
            prepare=TaskId("demo.prep"),
            gates=(TaskId("demo.gate"),),
        )
        spec_without_auto = StepSpec(
            title="Fallback",
            refs=StepRefsSpec(skills=("plan",), docs=("skill://plan/references/discuss.md",)),
            outputs=(StepOutputSpec(path="plain.md"),),
        )

        # 1) Verify _prepare_steps_for_plan & _evaluate_step_gates pass auto=False/True & switched outputs to hooks
        prep_seen: list[PlanPrepareRequest] = []
        gate_seen: list[PlanGateRequest] = []

        def _cap_prep(_ctx: object, _tid: object, req: PlanPrepareRequest) -> PlanPrepareResult:
            prep_seen.append(req)
            return PlanPrepareResult()

        def _cap_gate(_ctx: object, _tid: object, req: PlanGateRequest) -> PlanGateResult:
            gate_seen.append(req)
            return PlanGateResult(status="PASS")

        snap = LedgerStepSnapshot("demo.step", "demo.step", None, None, "active", "Demo")
        with patch("agents_workflow.plan_engine._invoke_prepare", side_effect=_cap_prep):
            _prepare_steps_for_plan(None, plan_uri, ("demo.step",), (), {"demo.step": spec_with_auto}, {}, auto=False)  # type: ignore[arg-type]
            _prepare_steps_for_plan(None, plan_uri, ("demo.step",), (), {"demo.step": spec_with_auto}, {}, auto=True)  # type: ignore[arg-type]
        self.assertEqual([r.auto for r in prep_seen], [False, True])
        self.assertEqual(prep_seen[0].outputs[0].path, "normal.md")
        self.assertEqual(prep_seen[1].outputs[0].path, "auto_merged.md")

        with patch("agents_workflow.plan_queries.invoke_gate", side_effect=_cap_gate):
            _evaluate_step_gates(None, plan_uri, snap, spec_with_auto, (snap,), auto=False)  # type: ignore[arg-type]
            _evaluate_step_gates(None, plan_uri, snap, spec_with_auto, (snap,), auto=True)  # type: ignore[arg-type]
        self.assertEqual([r.auto for r in gate_seen], [False, True])
        self.assertEqual(gate_seen[0].outputs[0].path, "normal.md")
        self.assertEqual(gate_seen[1].outputs[0].path, "auto_merged.md")

        # 2) Verify _resolve_frontier_guidance switches to auto_refs/auto_outputs and falls back gracefully
        with patch("agents_workflow.plan_engine._resolve_doc_ref_display", side_effect=lambda _c, _cfg, ref: ref), patch(
            "agents_workflow.plan_engine._filter_live_skill_hints", side_effect=lambda _c, _cfg, sk: tuple(sk)
        ):
            aw_cfg = AwConfig()
            n_out, n_guide, n_skills = _resolve_frontier_guidance(None, aw_cfg, spec_with_auto, auto=False)  # type: ignore[arg-type]
            a_out, a_guide, a_skills = _resolve_frontier_guidance(None, aw_cfg, spec_with_auto, auto=True)  # type: ignore[arg-type]
            fb_out, fb_guide, fb_skills = _resolve_frontier_guidance(None, aw_cfg, spec_without_auto, auto=True)  # type: ignore[arg-type]
        self.assertTrue(any("normal.md" in x for x in n_out))
        self.assertEqual(n_guide, ("skill://plan/references/discuss.md",))
        self.assertEqual(n_skills, ("plan",))
        self.assertTrue(any("auto_merged.md" in x for x in a_out))
        self.assertEqual(a_guide, ("skill://plan/references/revision.md",))
        self.assertEqual(a_skills, ("auto",))
        self.assertEqual(fb_out, ("plain.md",))
        self.assertEqual(fb_guide, ("skill://plan/references/discuss.md",))
        self.assertEqual(fb_skills, ("plan",))

        # 3) E2E: CLI plan new/check accepts --auto and falls back cleanly on steps without auto overrides
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(rel_ref, ReleaseCliInput()))
            created = assert_outcome_ok(
                self, cli.call(new_ref, PlanNewInput(slug="auto_fallback", steps=("aw.discuss",), auto=True))
            )
            self.assertEqual(created.active_step, "aw.discuss@init")
            self.assertTrue(any("discuss_init.md" in o for o in created.frontier_outputs))
            chk_out = assert_outcome_ok(
                self, cli.call(chk_ref, PlanSelectorInput(selector=created.plan_rel, auto=True))
            )
            self.assertEqual(chk_out.frontier_step, "aw.discuss@init")

    @e2e_test
    @test_timeout(90000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_vscode_plans_view_diagnostics_readonly_and_offline_snapshot(self) -> None:
        """VS Code providers render 3-section tree without archived, diagnose read-only, and sync offline snapshot."""
        import json
        from agents_workflow.vscode_dtos import ViewTreeResponse, WorkspaceDiagnosticsResponse

        view_ref = TaskRef(TaskId("agents-workflow.vscode_plans_view"), Empty, ViewTreeResponse)
        diag_ref = TaskRef(TaskId("agents-workflow.vscode_plan_diagnostics"), Empty, WorkspaceDiagnosticsResponse)
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        act_ref = TaskRef(TaskId("agents-workflow.plan_set_active"), PlanSetActiveInput, PlanMutationOutput)
        todo_add_ref = TaskRef(TaskId("agents-workflow.todo_add"), TodoAddInput, TodoAddOutput)
        queue_add_ref = TaskRef(TaskId("agents-workflow.queue_add"), QueueAddInput, QueueStateOutput)

        with self.client() as cli:
            # 1. Empty workspace returns friendly empty_message & O(1) empty diagnostics
            empty_view = assert_outcome_ok(self, cli.call(view_ref, Empty()))
            self.assertEqual(empty_view.nodes, ())
            self.assertTrue(bool(empty_view.empty_message))
            empty_diag = assert_outcome_ok(self, cli.call(diag_ref, Empty()))
            self.assertEqual(empty_diag.items, ())

            # 2. Populate active umbrella + sub-plan (starts IDLE) + pending 2nd sub-plan, other open plan, archived noise, and backlog
            p_other = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="other_open", steps=("aw.discuss@init",))))
            p_main = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="umbrella_main", steps=("aw.sub-plan@ui", "aw.sub-plan@next"))))
            sub_rel = f"{p_main.plan_rel}/sub_01_ui"
            assert_outcome_ok(self, cli.call(act_ref, PlanSetActiveInput(selector=sub_rel)))
            # IDLE sub-plan returns O(1) empty diagnostics before any steps are added
            self.assertEqual(assert_outcome_ok(self, cli.call(diag_ref, Empty())).items, ())
            add_ref = TaskRef(TaskId("agents-workflow.plan_add"), PlanMutateStepsInput, PlanMutationOutput)
            assert_outcome_ok(self, cli.call(add_ref, PlanMutateStepsInput(nodes=("aw.discuss@init",), plan=sub_rel)))

            archived_dir = self.sandbox.project_dir / "plans" / "archived" / "2026_01" / "2026_01_01_old"
            archived_dir.mkdir(parents=True, exist_ok=True)
            (archived_dir / "plan.md").write_text("# Old\n", encoding="utf-8")

            rm_dir = self.sandbox.project_dir / "plans" / "roadmap"
            rm_dir.mkdir(parents=True, exist_ok=True)
            (rm_dir / "future_idea.md").write_text("# Future Idea\n", encoding="utf-8")
            assert_outcome_ok(self, cli.call(todo_add_ref, TodoAddInput(text="Clean dead helper", tag="tech-debt")))
            assert_outcome_ok(self, cli.call(queue_add_ref, QueueAddInput(entry="Run nightly perf audit")))

            # Also scaffold a sibling sub-plan dir to verify umbrella focus-swap ordering
            sub2_dir = self.sandbox.project_dir / "plans" / p_main.plan_rel / "sub_02_next"
            sub2_dir.mkdir(parents=True, exist_ok=True)
            (sub2_dir / "plan.md").write_text("# Sub 02\n\n## 1. 時間軸\n", encoding="utf-8")

            # 3. Verify dashboard header_card (↑ Parent breadcrumb, #XX Title Case), flat active files, focus-swap umbrella directory, and zero archived
            tree = assert_outcome_ok(self, cli.call(view_ref, Empty()))
            self.assertIsNotNone(tree.header_card)
            hc = tree.header_card
            assert hc is not None
            self.assertEqual(hc.breadcrumb_label, "Umbrella Main")
            self.assertEqual(hc.title, "#01 UI")
            self.assertEqual(hc.progress_label, "aw.discuss@init")
            self.assertEqual(hc.resource_kind, "dir")
            self.assertEqual(hc.action_ids, ("open_plan_editor", "open_plan_preview"))

            umbrella_ids = [n.id for n in tree.nodes if n.id.startswith("aw:plan:")]
            self.assertEqual(
                umbrella_ids,
                [f"aw:plan:{p_main.plan_rel}", f"aw:plan:{p_main.plan_rel}/sub_02_next"],
            )
            parent_foldout = next(n for n in tree.nodes if n.id == f"aw:plan:{p_main.plan_rel}")
            self.assertEqual(parent_foldout.icon, "arrow-up")
            self.assertEqual(parent_foldout.label, "Umbrella Main")
            self.assertIn("set_active_plan", parent_foldout.action_ids)
            other_sec = next(n for n in tree.nodes if n.id == "aw:section:other")
            self.assertEqual([c.label for c in other_sec.children], ["Other Open"])
            backlog_sec = next(n for n in tree.nodes if n.id == "aw:backlog")
            active_file_nodes = [n for n in tree.nodes if n.id.startswith("aw:file:")]
            self.assertFalse(other_sec.expanded)
            self.assertFalse(backlog_sec.expanded)
            # Title Case formatting & dir resource_uri / context actions
            self.assertEqual(other_sec.children[0].label, "Other Open")
            self.assertIsNone(other_sec.children[0].command)
            self.assertEqual(other_sec.children[0].resource_kind, "dir")
            self.assertIsNotNone(other_sec.children[0].resource_uri)
            self.assertEqual(
                other_sec.children[0].action_ids,
                ("open_plan_editor", "open_plan_preview", "set_active_plan"),
            )
            self.assertEqual(other_sec.children[0].action_args["set_active_plan"]["selector"], p_other.plan_rel)
            active_file_labels = [c.label for c in active_file_nodes]
            self.assertNotIn("plan.md", active_file_labels)
            self.assertIn("discuss_init.md", active_file_labels)
            self.assertIsNotNone(hc.command)
            assert hc.command is not None
            self.assertTrue(str(hc.command.target_uri).endswith("/plan.md"))
            self.assertTrue(all(c.command is not None and c.command.preview for c in active_file_nodes))
            serialized_tree = json.dumps(str(tree))
            self.assertNotIn("2026_01_01_old", serialized_tree)
            backlog_by_id = {c.id: c for c in backlog_sec.children}
            self.assertEqual(set(backlog_by_id.keys()), {"aw:backlog:queue", "aw:backlog:todo", "aw:backlog:roadmap"})
            self.assertEqual(backlog_by_id["aw:backlog:queue"].children[0].action_ids, ("remove_queue_item",))
            self.assertEqual(
                backlog_by_id["aw:backlog:todo"].children[0].action_ids,
                ("promote_todo_new", "promote_todo_active"),
            )
            self.assertEqual(backlog_by_id["aw:backlog:roadmap"].children[0].action_ids, ("promote_roadmap",))
            self.assertFalse(backlog_by_id["aw:backlog:queue"].children[0].command.preview)  # type: ignore[union-attr]
            self.assertFalse(backlog_by_id["aw:backlog:todo"].children[0].command.preview)  # type: ignore[union-attr]
            self.assertTrue(backlog_by_id["aw:backlog:roadmap"].children[0].command.preview)  # type: ignore[union-attr]

            # 4. Verify offline snapshot was written automatically to cache://agents-workflow/vscode_plans_view.json
            snap_path = self.sandbox.yscb_root / ".cache" / "agents-workflow" / "vscode_plans_view.json"
            self.assertTrue(snap_path.is_file())
            snap_doc = json.loads(snap_path.read_text(encoding="utf-8"))
            self.assertEqual(snap_doc["protocol_version"], 1)
            self.assertEqual(snap_doc["header_card"]["title"], "#01 UI")

            # 5. Verify diagnostics are strictly read-only and point to aw.plans://<sub_rel>/discuss_init.md
            sub_dir = self.sandbox.project_dir / "plans" / sub_rel
            before_plan_md = (sub_dir / "plan.md").read_text(encoding="utf-8")
            before_discuss_md = (sub_dir / "discuss_init.md").read_text(encoding="utf-8")
            diag_out = assert_outcome_ok(self, cli.call(diag_ref, Empty()))
            self.assertGreater(len(diag_out.items), 0)
            self.assertTrue(any(str(it.file_uri).endswith(f"{sub_rel}/discuss_init.md") for it in diag_out.items))
            self.assertEqual((sub_dir / "plan.md").read_text(encoding="utf-8"), before_plan_md)
            self.assertEqual((sub_dir / "discuss_init.md").read_text(encoding="utf-8"), before_discuss_md)

            # 5b. Verify aw.todo frontier diagnostics resolve TODO.md to aw.roadmap://TODO.md (not plan dir)
            p_todo = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="todo_diag", steps=("aw.todo@TODO-01",))))
            todo_diags = assert_outcome_ok(self, cli.call(diag_ref, Empty()))
            self.assertTrue(any(str(it.file_uri).endswith("TODO.md") and p_todo.plan_rel not in str(it.file_uri) for it in todo_diags.items))

            # 6. Verify cleared active plan returns O(1) empty diagnostics
            assert_outcome_ok(self, cli.call(act_ref, PlanSetActiveInput(selector="none")))
            self.assertEqual(assert_outcome_ok(self, cli.call(diag_ref, Empty())).items, ())

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_sole_open_plan_auto_resolve_and_anti_tamper_guidance(self) -> None:
        """Verify resolve_plan_selector auto-resolves sole open plan and ANTI_TAMPER populates guidance."""
        new_ref = TaskRef(TaskId("agents-workflow.plan_new"), PlanNewInput, PlanMutationOutput)
        act_ref = TaskRef(TaskId("agents-workflow.plan_set_active"), PlanSetActiveInput, PlanMutationOutput)
        chk_ref = TaskRef(TaskId("agents-workflow.plan_check"), PlanSelectorInput, PlanCheckOutput)
        with self.client() as cli:
            p1 = assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="sole_plan", steps=("aw.discuss", "aw.research@r1"))))
            # Clear active_plan -> sole open plan without sub-plans still auto-resolves cleanly
            assert_outcome_ok(self, cli.call(act_ref, PlanSetActiveInput(selector="none")))
            c_auto = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_auto.plan_rel, p1.plan_rel)

            # Pass discuss, then tamper with discuss_init.md -> ANTI_TAMPER includes frontier guidance
            plan_dir = self.sandbox.project_dir / "plans" / p1.plan_rel
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題\nValid content.\n\n## 2. 決策結論\n- [x] Locked.\n",
                encoding="utf-8",
            )
            c_pass = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_pass.passed_steps, ("aw.discuss@init",))
            (plan_dir / "discuss_init.md").write_text(
                "# 討論紀錄\n\n## 1. 背景與問題\nTampered.\n\n## 2. 決策結論\n- [ ] Unchecked.\n",
                encoding="utf-8",
            )
            c_tamper = assert_outcome_ok(self, cli.call(chk_ref, PlanSelectorInput()))
            self.assertEqual(c_tamper.verdict, "FAIL")
            self.assertEqual(c_tamper.frontier_step, "aw.discuss@init")
            self.assertTrue(bool(c_tamper.frontier_outputs) or bool(c_tamper.frontier_skills))

            # Second open plan -> unset active_plan must fail without guessing
            assert_outcome_ok(self, cli.call(new_ref, PlanNewInput(slug="second_plan", steps=("aw.discuss",))))
            assert_outcome_ok(self, cli.call(act_ref, PlanSetActiveInput(selector="none")))
            assert_outcome_error(self, cli.call(chk_ref, PlanSelectorInput()), ErrorCode.BUSINESS_FAILURE)
