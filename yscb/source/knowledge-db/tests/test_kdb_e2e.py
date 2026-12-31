"""End-to-end workspace verification of compiled CLI contracts, lexicon, D1-D4 governance, and gate_sync_docs."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from core.surface.sdk import ErrorCode, ExitCodeProvider, SemanticUri, TaskRef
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
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocIssueSeverity,
    DocsCheckInput,
    DocsCheckOutput,
    DocsListInput,
    DocsListOutput,
    DocValidationIssue,
    KDB_DOCS_CHECK_REF,
    KDB_DOCS_LIST_REF,
    KDB_MEANS_REF,
    KDB_STATUS_REF,
    KdbStatusInput,
    ManagedDocRecord,
    MeansInput,
)

from knowledge_db.entry_dtos import AwLedgerStepSnapshot, AwPlanGateRequest, AwPlanGateResult

_EXPECTED_CLI_SUBCOMMANDS: tuple[tuple[str, ...], ...] = (
    ("status",),
    ("clean",),
    ("means",),
    ("lexicon", "list"),
    ("lexicon", "add"),
    ("lexicon", "set"),
    ("lexicon", "remove"),
    ("docs", "list"),
    ("docs", "check"),
)


class TestKdbCompiledContractsAndScenariosE2E(WorkspaceTestFixture):
    """End-to-end verification of 9 compiled CLI tasks, lexicon, D1-D4 inline-code immunity, and gate_sync_docs."""

    @e2e_test
    @test_timeout(120_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_compiled_tasks_lexicon_d1_d4_and_sync_docs_e2e(self) -> None:
        idx_path = self.sandbox.yscb_root / ".modules" / "knowledge-db" / "tasks.index.json"
        self.assertTrue(idx_path.is_file(), f"Missing tasks.index.json: {idx_path}")
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        cmd_paths: set[tuple[str, ...]] = set()
        bg_ok = bg_exec_ok = False
        for t in idx_data.get("tasks", []):
            cp = t.get("command_path")
            if isinstance(cp, list) and cp:
                cmd_paths.add(tuple(str(x) for x in cp))
            if t.get("task_id") == "knowledge-db.bg_sync":
                bg_ok = any(s.get("background_only") is True for s in t.get("subscriptions", []))
            if t.get("task_id") == "knowledge-db.bg_sync_exec":
                bg_exec_ok = True
        self.assertEqual(cmd_paths, set(_EXPECTED_CLI_SUBCOMMANDS))
        self.assertTrue(bg_ok and bg_exec_ok)

        def _write_json(path: Path, data: object) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        def _write_text(path: Path, text: str) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

        proj_root = self.sandbox.project_dir
        yscb_root = self.sandbox.yscb_root
        _write_json(
            yscb_root / "config" / "core" / "contribute.json",
            {
                "spaces": {
                    "code": {"entries": ["project://src"], "include": ["*.py"], "exclude": [], "watch": True},
                    "docs": {"entries": ["project://docs"], "include": ["*.md"], "exclude": [], "watch": True},
                }
            },
        )
        _write_json(yscb_root / "config" / "ast" / "contribute.json", {"spaces": ["project/code", "project/docs"]})
        _write_json(yscb_root / "config" / "knowledge-db" / "contribute.json", {"spaces": ["project/docs"]})

        _write_text(proj_root / "src" / "base.py", "class BaseEngine:\n    def inherited_ok(self) -> int:\n        return 1\n")
        _write_text(
            proj_root / "src" / "engine.py",
            "from .base import BaseEngine\n\nclass KnowledgeEngine(BaseEngine):\n    def check_docs(self) -> int:\n        return 1\n",
        )
        _write_text(proj_root / "src" / "pkg" / "a.py", "class UniqueDirType:\n    def ok_method(self) -> None:\n        pass\n\nclass DupBox:\n    pass\n")
        _write_text(proj_root / "src" / "pkg" / "b.py", "class DupBox:\n    pass\n")
        _write_text(proj_root / "docs" / "SKILL.md", "---\nname: sample-skill\ndescription: demo\n---\n# Sample Skill\n")
        _write_text(proj_root / "docs" / "TODO.md", "# Backlog\n- item 1\n")
        (proj_root / "docs" / "broken_draft.md").write_bytes('\ufeff---\r\nsource_paths:\r\n  - "src/engine.py"\r\n---\r\n# Broken\r\n'.encode("utf-8"))
        _write_text(proj_root / "docs" / "guide.md", "# Governance Guide\n\n## Valid Heading\nDetails.\n")
        _write_text(
            proj_root / "docs" / "deprecated_old.md",
            '---\ndoc_type: "topic"\nstatus: "deprecated"\nsource_paths:\n  - "src/gone.py"\n---\n# Deprecated\n',
        )
        _write_text(
            proj_root / "docs" / "README.md",
            (
                "---\n"
                'doc_type: "readme"\n'
                'status: "active"\n'
                "source_paths:\n"
                '  - "src/engine.py"\n'
                '  - "src/engine.py#MissingAnchorSym"\n'
                '  - "src/pkg"\n'
                '  - "src/deleted_legacy.py"\n'
                "related_docs:\n"
                '  - "./guide.md#valid-heading"\n'
                'last_updated: "2026-12-30"\n'
                "---\n"
                "# Knowledge-DB Overview\n\n"
                "Inline regex `^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$` must NOT emit false D3!\n"
                "External `PIDController.step`, ambiguous `DupBox.ghost`, valid `UniqueDirType.ok_method` and `KnowledgeEngine.inherited_ok` pass.\n"
                "Removed `KnowledgeEngine.callers` and `UniqueDirType.removed_fn` must emit D4_STALE_MEMBER_REF.\n"
                "Broken anchor [bad](./guide.md#missing-anchor) and [abs](file:///tmp/x.md) must emit D3.\n"
            ),
        )

        with self.client() as cli:
            dn_res = cli.call(TaskRef(TaskId("knowledge-db.lexicon_add"), dict, dict), {"term": "DN-12", "definition": "forbidden"})
            assert_outcome_error(self, dn_res, ErrorCode.BUSINESS_FAILURE)

            assert_outcome_ok(
                self,
                cli.call(
                    TaskRef(TaskId("knowledge-db.lexicon_add"), dict, dict),
                    {"term": "DFSQueueSwap", "definition": "Double buffer queue swap", "synonyms": "雙緩衝凍結交換"},
                ),
            )
            m_out = assert_outcome_ok(self, cli.call(KDB_MEANS_REF, MeansInput(terms=("雙緩衝凍結交換",))))
            self.assertEqual(m_out.exact_matches[0].term, "DFSQueueSwap")
            m_batch = assert_outcome_ok(
                self,
                cli.call(KDB_MEANS_REF, MeansInput(terms=("雙緩衝凍結交換", "ManagedDoc", "UnregisteredTermXYZ"))),
            )
            self.assertEqual({e.term for e in m_batch.exact_matches}, {"DFSQueueSwap", "ManagedDoc"})
            self.assertEqual(m_batch.unmatched_terms, ("UnregisteredTermXYZ",))
            self.assertIn("'UnregisteredTermXYZ'", m_batch.render_text())
            m_miss = assert_outcome_ok(self, cli.call(KDB_MEANS_REF, MeansInput(terms=("NoSuchTerm1", "NoSuchTerm2"))))
            self.assertEqual(m_miss.exact_matches, ())
            self.assertEqual(m_miss.unmatched_terms, ("NoSuchTerm1", "NoSuchTerm2"))
            self.assertFalse(isinstance(m_miss, ExitCodeProvider))
            assert_outcome_error(self, cli.call(KDB_MEANS_REF, MeansInput(terms=())), ErrorCode.CODEC_VALIDATION_FAILED)

            rm_contrib = cli.call(TaskRef(TaskId("knowledge-db.lexicon_remove"), dict, dict), {"term": "ManagedDoc"})
            assert_outcome_error(self, rm_contrib, ErrorCode.BUSINESS_FAILURE)

            dlist = assert_outcome_ok(self, cli.call(KDB_DOCS_LIST_REF, DocsListInput()))
            self.assertEqual({d.file_path for d in dlist.managed}, {"docs/README.md", "docs/broken_draft.md", "docs/deprecated_old.md"})
            self.assertEqual({d.file_path for d in dlist.unmanaged}, {"docs/SKILL.md", "docs/TODO.md", "docs/guide.md"})
            dlist_pref = assert_outcome_ok(
                self,
                cli.call(KDB_DOCS_LIST_REF, DocsListInput(path_prefixes=("docs/README.md", "docs/guide.md"))),
            )
            self.assertEqual([d.file_path for d in dlist_pref.managed], ["docs/README.md"])
            self.assertEqual([u.file_path for u in dlist_pref.unmanaged], ["docs/guide.md"])

            many_docs = tuple(
                ManagedDocRecord(
                    file_path=f"docs/mod_{i // 10}/doc_{i:02d}.md",
                    spaces=("/docs",),
                    doc_type="topic",
                    status="active",
                    has_header_error=(i == 0),
                )
                for i in range(35)
            )
            folded_list_txt = DocsListOutput(ast_generation=1, managed=many_docs, unmanaged=()).render_text()
            self.assertIn("Directory Summary (35 files)", folded_list_txt)
            self.assertIn("[HEADER_ERROR] docs/mod_0/doc_00.md", folded_list_txt)
            self.assertIn("docs/mod_1/ (10 managed)", folded_list_txt)
            self.assertNotIn("docs/mod_1/doc_15.md", folded_list_txt)
            full_list_txt = DocsListOutput(ast_generation=1, managed=many_docs, unmanaged=(), full=True).render_text()
            self.assertIn("docs/mod_1/doc_15.md", full_list_txt)

            dchk_multi = assert_outcome_ok(
                self,
                cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput(path_prefixes=("docs/README.md", "docs/deprecated_old.md"))),
            )
            self.assertEqual(dchk_multi.checked_managed_count, 2)
            self.assertFalse(dchk_multi.watermark_stamped)

            strict_60 = DocsCheckOutput(
                ast_generation=1,
                checked_managed_count=60,
                unmanaged_count=0,
                error_count=60,
                warn_count=0,
                watermark_stamped=False,
                issues=tuple(
                    DocValidationIssue(
                        file_path=f"docs/f_{i:02d}.md",
                        line=i + 1,
                        category=DocCheckCategory.D4_STALE_MEMBER_REF,
                        severity=DocIssueSeverity.ERROR,
                        message=f"stale member ref {i}",
                        fix_hint="update member ref",
                    )
                    for i in range(60)
                ),
            ).render_text()
            self.assertLessEqual(len(strict_60), 5000)
            self.assertIn("... [folded 35 issue(s)", strict_60)

            dchk = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput()))
            cats = {(iss.file_path, iss.category, iss.severity) for iss in dchk.issues}
            self.assertIn(("docs/broken_draft.md", DocCheckCategory.D1_HEADER_SCHEMA, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D2_SOURCE_PATH_MISSING, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D4_BROKEN_SYMBOL_ANCHOR, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D4_STALE_MEMBER_REF, DocIssueSeverity.WARN), cats)
            msgs = " ".join(iss.message for iss in dchk.issues)
            self.assertNotIn("?:[a-z0-9._-]*[a-z0-9]", msgs)
            self.assertNotIn("PIDController", msgs)
            self.assertNotIn("DupBox", msgs)
            self.assertNotIn("inherited_ok", msgs)
            self.assertIn("removed_fn", msgs)

            dchk_strict = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput(strict=True)))
            strict_d4 = [i for i in dchk_strict.issues if i.category == DocCheckCategory.D4_STALE_MEMBER_REF]
            self.assertTrue(strict_d4 and all(i.severity == DocIssueSeverity.ERROR for i in strict_d4))

        kdb_local_dir = yscb_root / "storage.local" / "knowledge-db"
        self.assertTrue((kdb_local_dir / "index.db").is_file())
        shutil.rmtree(kdb_local_dir)

        with self.client() as cli:
            (proj_root / "docs" / "broken_draft.md").unlink()
            _write_text(
                proj_root / "docs" / "README.md",
                (
                    "---\n"
                    'doc_type: "readme"\n'
                    'status: "active"\n'
                    "source_paths:\n"
                    '  - "src/engine.py"\n'
                    "related_docs:\n"
                    '  - "./guide.md#valid-heading"\n'
                    'last_updated: "2026-12-30"\n'
                    "---\n"
                    "# Knowledge-DB Overview\n\n"
                    "Inline regex `^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$` and [`GuideLink`](./guide.md#valid-heading) and `KnowledgeEngine.inherited_ok`.\n"
                ),
            )
            rebuilt_chk = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput()))
            self.assertEqual(rebuilt_chk.error_count, 0)
            self.assertTrue(rebuilt_chk.watermark_stamped)
            self.assertIn("[stamped last_docs_check_gen]", rebuilt_chk.render_text())

            plan_uri = SemanticUri.parse("project://plans/demo")
            _write_text(proj_root / "plans" / "demo" / "P04_implementation_plan.md", "# Plan\nModify `src/engine.py`.\n")
            gate_ref = TaskRef(TaskId("knowledge-db.gate_sync_docs"), AwPlanGateRequest, AwPlanGateResult)
            g1 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    AwPlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(AwLedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="active"),),
                        prior_state="pending",
                    ),
                ),
            )
            self.assertEqual(g1.status, "NOT_STARTED")
            self.assertTrue(any("docs/README.md" in iss.message for iss in g1.issues))

            g2 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    AwPlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(AwLedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="active"),),
                        prior_state="active",
                    ),
                ),
            )
            self.assertEqual(g2.status, "PASS")

            _write_text(proj_root / "docs" / "network_guide.md", "# Network Guide\nNotes on network module.\n")
            _write_text(proj_root / "src" / "network_core.py", "def connect_network() -> int:\n    return 1\n")
            _write_text(proj_root / "plans" / "unmanaged_probe" / "P01-05_auto.md", "# Plan\nTouched `src/network_core.py`.\n")
            gu1 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    AwPlanGateRequest(
                        plan_dir=SemanticUri.parse("project://plans/unmanaged_probe"),
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(AwLedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="pending"),),
                        prior_state="pending",
                    ),
                ),
            )
            self.assertEqual(gu1.status, "NOT_STARTED")
            self.assertTrue(any("docs/network_guide.md" in iss.message for iss in gu1.issues))

            missing_lines = "\n".join(f'  - "src/missing_{idx:02d}.py"' for idx in range(27))
            _write_text(
                proj_root / "docs" / "README.md",
                f'---\ndoc_type: "readme"\nstatus: "active"\nsource_paths:\n{missing_lines}\n---\n# Broken\n',
            )
            g4 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    AwPlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(AwLedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="passed", summary="synced"),),
                    ),
                ),
            )
            self.assertEqual(g4.status, "FAIL")
            self.assertTrue(any(iss.category == "D2_SOURCE_PATH_MISSING" for iss in g4.issues))
            self.assertTrue(any(iss.category == "DOCS_CHECK_FOLDED" for iss in g4.issues))
            self.assertEqual(len(g4.issues), 26)
            st_out = assert_outcome_ok(self, cli.call(KDB_STATUS_REF, KdbStatusInput()))
            self.assertTrue(st_out.db_exists)
