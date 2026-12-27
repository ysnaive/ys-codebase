"""Constitutional audit, D1-D4 doc governance, output folding, lexicon, and AW 2.0 E2E tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

from core.surface.sdk import ErrorCode, ExitCodeProvider, ProgressEvent, SemanticUri, TaskRef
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
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocIssueSeverity,
    DocsCheckInput,
    DocsCheckOutput,
    DocsListInput,
    DocValidationIssue,
    KDB_DOCS_CHECK_REF,
    KDB_DOCS_LIST_REF,
    KDB_MEANS_REF,
    KDB_STATUS_REF,
    KdbStatusInput,
    MeansInput,
)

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


class TestKdbConstitutionalAudit(LogicalTestFixture):
    """Static verification of pure stdlib zero-dep isolation, Axiom-0, and compiled contracts."""

    def test_pure_stdlib_zero_default_business_spaces_and_contributes(self) -> None:
        kdb_root = Path(__file__).resolve().parent.parent
        manifest = json.loads((kdb_root / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("pip_dependencies"), {})
        self.assertNotIn("venv_group", manifest)

        contrib_kdb = json.loads((kdb_root / "contributes" / "knowledge-db.json").read_text(encoding="utf-8"))
        self.assertEqual(contrib_kdb.get("spaces"), ["/docs"])
        self.assertEqual(contrib_kdb.get("doc_types"), [])
        self.assertNotIn("space_weights", contrib_kdb)
        self.assertNotIn("ScopedVfs", contrib_kdb.get("lexicon", {}))

        contrib_core = json.loads((kdb_root / "contributes" / "core.json").read_text(encoding="utf-8"))
        self.assertIn("kdb.docs", contrib_core.get("uri_schemes", {}))
        self.assertIn("docs", contrib_core.get("spaces", {}))
        contrib_ast = json.loads((kdb_root / "contributes" / "ast.json").read_text(encoding="utf-8"))
        self.assertEqual(contrib_ast.get("spaces"), ["/docs"])

        contrib_aw = json.loads((kdb_root / "contributes" / "agents-workflow.json").read_text(encoding="utf-8"))
        self.assertNotIn("knowledge-db", contrib_aw.get("skills", {}))
        self.assertNotIn("macros", contrib_aw)
        self.assertIn("standards-docs", contrib_aw.get("skills", {}))
        self.assertIn("STANDARDS_DOCS_DOMAIN_GUIDES", contrib_aw.get("tokens", {}))
        kdb_skill = contrib_aw.get("skills", {}).get("manual-kdb", {})
        self.assertEqual(kdb_skill.get("source"), "module://knowledge-db/assets/skills/manual-kdb")
        self.assertEqual(kdb_skill.get("kind"), "manual")
        self.assertEqual(kdb_skill.get("trigger"), "passive")
        sync_step = contrib_aw.get("steps", {}).get("kdb.sync-docs", {})
        self.assertTrue(sync_step.get("standalone"))
        self.assertEqual(sync_step.get("refs", {}).get("skills"), ["standards-docs"])
        self.assertEqual(
            sync_step.get("refs", {}).get("docs"),
            ["skill://manual-kdb/references/doc-governance-guide.md"],
        )
        wires = contrib_aw.get("wires", [])
        self.assertTrue(
            any(
                w.get("step") == "kdb.sync-docs"
                and w.get("after") == ["code.p06"]
                and w.get("before") == ["code.p07"]
                and w.get("scope") == ["code.full", "code.iterate"]
                for w in wires
            )
        )
        for ins in contrib_aw.get("inserts", []):
            const_val = str(ins.get("const", ""))
            self.assertNotIn("yscb kdb ", const_val)
            self.assertNotIn('@{task}("knowledge-db.search")', const_val)
            self.assertNotIn('@{skill}("knowledge-db")', const_val)
        skill_md = (kdb_root / "assets" / "skills" / "manual-kdb" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: manual-kdb", skill_md)

        forbidden_re = re.compile(
            r"\b(?:SPACE_UPDATED_EVENT|pickle|os\.environ|pathlib\.Path|threading\.Lock)\b|#\s*type\s*:\s*ignore\b"
        )
        for py_file in sorted((kdb_root / "knowledge_db").rglob("*.py")) + [kdb_root / "module_entry.py", kdb_root / "sdk.py"]:
            txt = py_file.read_text(encoding="utf-8")
            self.assertIsNone(forbidden_re.search(txt), f"Forbidden symbol in {py_file.name}")

    def test_optional_agents_workflow_fallback_loadable(self) -> None:
        import importlib.util
        from types import ModuleType

        kdb_root = Path(__file__).resolve().parent.parent
        saved_aw = sys.modules.get("yscb.agents_workflow")
        saved_aw_sdk = sys.modules.get("yscb.agents_workflow.sdk")
        pkg_name = "_kdb_no_aw_test"
        try:
            sys.modules.__setitem__("yscb.agents_workflow", None)
            sys.modules.__setitem__("yscb.agents_workflow.sdk", None)
            root_pkg = ModuleType(pkg_name)
            root_pkg.__path__ = [str(kdb_root)]
            sub_pkg = ModuleType(f"{pkg_name}.knowledge_db")
            sub_pkg.__path__ = [str(kdb_root / "knowledge_db")]
            sys.modules[pkg_name] = root_pkg
            sys.modules[f"{pkg_name}.knowledge_db"] = sub_pkg
            spec_sdk = importlib.util.spec_from_file_location(f"{pkg_name}.sdk", kdb_root / "sdk.py")
            assert spec_sdk and spec_sdk.loader
            mod_sdk = importlib.util.module_from_spec(spec_sdk)
            sys.modules[f"{pkg_name}.sdk"] = mod_sdk
            spec_sdk.loader.exec_module(mod_sdk)
            spec_dtos = importlib.util.spec_from_file_location(
                f"{pkg_name}.knowledge_db.entry_dtos",
                kdb_root / "knowledge_db" / "entry_dtos.py",
            )
            assert spec_dtos and spec_dtos.loader
            mod_dtos = importlib.util.module_from_spec(spec_dtos)
            sys.modules[f"{pkg_name}.knowledge_db.entry_dtos"] = mod_dtos
            spec_dtos.loader.exec_module(mod_dtos)
            req = mod_dtos.AwPlanGateRequest(plan_dir="project://plans/demo", instance_id="kdb.sync-docs", step_id="kdb.sync-docs")
            self.assertEqual(req.step_id, "kdb.sync-docs")
            self.assertEqual(mod_dtos.AwPlanGateResult(status="PASS", summary="ok").status, "PASS")
        finally:
            for k in list(sys.modules.keys()):
                if k == pkg_name or k.startswith(f"{pkg_name}."):
                    sys.modules.pop(k, None)
            if saved_aw is None:
                sys.modules.pop("yscb.agents_workflow", None)
            else:
                sys.modules["yscb.agents_workflow"] = saved_aw
            if saved_aw_sdk is None:
                sys.modules.pop("yscb.agents_workflow.sdk", None)
            else:
                sys.modules["yscb.agents_workflow.sdk"] = saved_aw_sdk


class TestGovernanceUnit(LogicalTestFixture):
    """Unit verification of governance/checker.py batched AST RPCs, folding, and gate_sync_docs."""

    def test_docs_check_batches_ast_queries_traversals_and_folds_excess_warnings(self) -> None:
        import importlib
        from types import ModuleType
        from core.surface.sdk import TaskOutcome
        from yscb.ast.sdk import (
            AST_QUERY_NODES_REF,
            AST_TRAVERSE_EDGES_REF,
            EdgeKind,
            QueryNodesOutput,
            ReachedNodeLayer,
            RelationEdge,
            ResolutionStatus,
            Span,
            SymbolNode,
            TraverseEdgesOutput,
        )

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")

        sp = Span(0, 10, 1, 0, 1, 10)
        base_type = SymbolNode("src/base.py::BaseCls", "BaseCls", (), "BaseCls", "class", "python", sp)
        base_method = SymbolNode(
            "src/base.py::BaseCls.inherited_ok", "inherited_ok", ("BaseCls",), "BaseCls.inherited_ok", "method", "python", sp
        )
        nodes_by_file: dict[str, tuple[SymbolNode, ...]] = {"src/base.py": (base_type, base_method)}
        managed_rows = []
        existing_uris: set[str] = {"project://src/base.py"}
        for i in range(12):
            fp = f"src/mod_{i}.py"
            existing_uris.add(f"project://{fp}")
            cls_name = f"Service{i}"
            cls_node = SymbolNode(f"{fp}::{cls_name}", cls_name, (), cls_name, "class", "python", sp)
            own_method = SymbolNode(f"{fp}::{cls_name}.run", "run", (cls_name,), f"{cls_name}.run", "method", "python", sp)
            nodes_by_file[fp] = (cls_node, own_method)
            refs = [
                {"target_expr": f"{cls_name}.inherited_ok", "line": 5, "snippet": f"`{cls_name}.inherited_ok`"},
                {"target_expr": f"{cls_name}.stale_fn", "line": 8, "snippet": f"`{cls_name}.stale_fn`"},
                {"target_expr": "DagSolver.cs", "line": 9, "snippet": "`DagSolver.cs`"},
            ]
            managed_rows.append(
                models_mod.ManagedDocRow(
                    file_path=f"docs/doc_{i:02d}.md",
                    doc_type="topic",
                    status="active",
                    source_paths_json=json.dumps([fp]),
                    related_docs_json="[]",
                    last_updated="2026-12-25",
                    header_issues_json="[]",
                    doc_refs_json=json.dumps(refs),
                    content_hash=f"h{i}",
                )
            )

        query_batches: list[tuple[str, ...]] = []
        traverse_batches: list[tuple[str, ...]] = []

        class _FakeStat:
            is_dir = False

        class _FakeVfs:
            def exists(self, uri: str) -> bool:
                return uri in existing_uris

            def stat(self, _uri: str) -> _FakeStat:
                return _FakeStat()

        class _FakeCtx:
            vfs = _FakeVfs()

            def report_progress(self, _progress: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    query_batches.append(files)
                    out_nodes = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(
                        ok=True,
                        value=QueryNodesOutput(7, False, 0, len(out_nodes), out_nodes),
                    )
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    traverse_batches.append(seeds)
                    edges = tuple(
                        RelationEdge(s, "BaseCls", EdgeKind.INHERITS, sp, status=ResolutionStatus.RESOLVED, resolved_target_ids=(base_type.id,))
                        for s in seeds
                    )
                    return TaskOutcome(
                        ok=True,
                        value=TraverseEdgesOutput(7, False, 0, ResolutionStatus.RESOLVED, (), layers=(ReachedNodeLayer(1, (base_type,)),), edges=edges),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _FakeRepo:
            def load_managed_doc_rows(self, path_prefix: object = None) -> tuple[tuple[object, ...], int]:
                _ = path_prefix
                return (tuple(managed_rows), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "7"}

            def stamp_docs_check_gen(self, _gen: int) -> None:
                return

        out = checker_mod.run_docs_check(_FakeCtx(), _FakeRepo(), strict=False, stamp_watermark=False, max_rendered_issues=4)
        self.assertEqual(len(query_batches), 2)
        self.assertEqual(len(traverse_batches), 1)
        self.assertEqual(out.error_count, 0)
        self.assertEqual(out.warn_count, 12)

        # Verify error-first adaptive folding: an ERROR at z_last.md still renders even when max_rendered_issues=4
        err_iss = DocValidationIssue(
            file_path="docs/z_last.md",
            line=99,
            category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
            severity=DocIssueSeverity.ERROR,
            message="相對連結目標不存在: './missing.md'",
            fix_hint="fix it",
        )
        folded_dto = DocsCheckOutput(
            ast_generation=7,
            checked_managed_count=13,
            unmanaged_count=0,
            error_count=1,
            warn_count=len(out.issues),
            watermark_stamped=False,
            issues=tuple(DocValidationIssue(i.file_path, i.line, DocCheckCategory(i.category.value), DocIssueSeverity(i.severity.value), i.message, i.fix_hint) for i in out.issues) + (err_iss,),
            max_rendered_issues=4,
        )
        txt = folded_dto.render_text()
        self.assertIn("[ERROR] docs/z_last.md:L99", txt)
        self.assertIn("[folded 9 issue(s) across 9 file(s):", txt)

    def test_frontmatter_retires_target_and_gate_sync_docs_fast_pass(self) -> None:
        import importlib
        from types import ModuleType
        from unittest.mock import patch
        from core.surface.sdk import SpaceDiffBatch, SpaceId, SpaceSpec, SpaceStatusSnapshot
        from core.surface.sdk.advanced import SnapshotGen

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        fm_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.frontmatter")
        entry_mod = importlib.import_module(f"{pkg_name}.module_entry")
        schema_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.schema")
        cfg_mod = importlib.import_module(f"{pkg_name}.knowledge_db.config")
        dto_mod = importlib.import_module(f"{pkg_name}.knowledge_db.entry_dtos")
        sync_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.coordinator")
        sdk_mod = importlib.import_module(f"{pkg_name}.sdk")

        ns_doc = '---\nnamespace: "YsLib.UITK"\ndoc_type: "custom.unregistered"\nstatus: "active"\n---\n# UITK Spec\n'
        res_ns = fm_mod.classify_markdown_document("docs/uitk.md", ns_doc, ())
        self.assertIsNotNone(res_ns.managed)
        self.assertEqual(res_ns.managed.doc_type, "custom.unregistered")  # type: ignore[union-attr]
        self.assertEqual(json.loads(res_ns.managed.header_issues_json), [])  # type: ignore[union-attr]

        target_only = '---\ntarget: "LegacyOnly"\n---\n# Legacy\n'
        res_leg = fm_mod.classify_markdown_document("docs/leg.md", target_only, ())
        self.assertIsNone(res_leg.managed)
        self.assertEqual(res_leg.unmanaged.frontmatter_kind, "other")  # type: ignore[union-attr]

        docs_gen, docs_merkle, plans_gen = 1, "m-docs-1", 1
        wms: dict[str, str] = {
            schema_mod.WM_ACKED_AST_GEN: "10",
            schema_mod.WM_LAST_DOCS_CHECK_GEN: "0",
            schema_mod.WM_LAST_DOCS_CHECK_SIG: "",
            schema_mod.space_gen_watermark_key("/docs"): "1",
            schema_mod.space_gen_watermark_key("/plans"): "1",
        }
        sync_calls = docs_check_calls = 0

        class _FakeRepo:
            def read_watermarks(self) -> dict[str, str]:
                return dict(wms)

            def list_managed_doc_spaces(self) -> frozenset[str]:
                return frozenset({"/docs"})

            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)

            def stamp_docs_check_gen(self, ast_gen: int, *, spaces_sig: str = "") -> None:
                wms[schema_mod.WM_LAST_DOCS_CHECK_GEN] = str(ast_gen)
                wms[schema_mod.WM_LAST_DOCS_CHECK_SIG] = "" if ast_gen <= 0 else spaces_sig

        class _FakeSpaces:
            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return (
                    SpaceSpec(space_id=SpaceId.parse("agents-workflow/docs"), entries=(SemanticUri.parse("project://docs"),)),
                    SpaceSpec(space_id=SpaceId.parse("agents-workflow/plans"), entries=(SemanticUri.parse("project://plans"),)),
                )

            def status(self, space_id: str) -> SpaceStatusSnapshot:
                g = docs_gen if space_id == "/docs" else plans_gen
                mr = docs_merkle if space_id == "/docs" else "m-plans"
                return SpaceStatusSnapshot(SpaceId.parse(space_id), SnapshotGen(g), "cfg", mr, 1)

            def scan(self, space_id: str) -> tuple[SpaceDiffBatch, ...]:
                g = docs_gen if space_id == "/docs" else plans_gen
                mr = docs_merkle if space_id == "/docs" else "m-plans"
                return (SpaceDiffBatch(SpaceId.parse(space_id), SnapshotGen(g), SnapshotGen(g), "cfg", mr, (), (), ()),)

        class _FakeAgg:
            def has_point(self, name: str) -> bool:
                return name in ("spaces", "doc_types")

            def decode_point(self, name: str, _tp: object) -> object:
                return ("/docs", "/plans") if name == "spaces" else ("readme", "topic")

        class _FakeCtx:
            spaces = _FakeSpaces()
            vfs = None

            def load_config(self, _cls: object) -> object:
                return cfg_mod.KnowledgeDBConfig()

            def load_contributes(self) -> object:
                return _FakeAgg()

        mod = entry_mod.KnowledgeDbModule()
        mod._repo = _FakeRepo()  # type: ignore[assignment]
        docs_check_errors: list[object] = []

        def _fake_sync(*_a: object, **_kw: object) -> object:
            nonlocal sync_calls
            sync_calls += 1
            wms[schema_mod.space_gen_watermark_key("/docs")] = str(docs_gen)
            wms[schema_mod.space_gen_watermark_key("/plans")] = str(plans_gen)
            return sync_mod.SyncResult(10, 0, 0, 1, 0, 1.0, {"/docs": docs_merkle})

        def _fake_docs_check(*_a: object, **_kw: object) -> object:
            nonlocal docs_check_calls
            docs_check_calls += 1
            if docs_check_errors:
                return sdk_mod.DocsCheckOutput(10, 5, 0, len(docs_check_errors), 0, False, tuple(docs_check_errors))
            wms[schema_mod.WM_LAST_DOCS_CHECK_GEN] = "10"
            return sdk_mod.DocsCheckOutput(10, 5, 0, 0, 0, True, ())

        from yscb.agents_workflow.sdk import LedgerStepSnapshot

        def _make_req(state: str, prior_state: str, summary: str = "") -> object:
            return dto_mod.AwPlanGateRequest(
                plan_dir="project://plans/demo",
                instance_id="kdb.sync-docs",
                step_id="kdb.sync-docs",
                param=None,
                outputs=(),
                ledger_steps=(LedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state=state, summary=summary),),
                prior_state=prior_state,
            )

        with (
            patch.object(entry_mod, "sync_docs_workspace", side_effect=_fake_sync),
            patch.object(entry_mod, "run_docs_check", side_effect=_fake_docs_check),
            patch.object(entry_mod, "_find_plan_affected_managed_docs", return_value=("docs/README.md",)),
        ):
            r0 = mod.gate_sync_docs(_make_req("active", "pending"), _FakeCtx())
            self.assertEqual(r0.status, "NOT_STARTED")
            self.assertEqual((sync_calls, docs_check_calls), (1, 0))
            r1 = mod.gate_sync_docs(_make_req("active", "active"), _FakeCtx())
            self.assertEqual(r1.status, "PASS")
            plans_gen = 99
            r2 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r2.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (2, 1))
            docs_merkle = "m-docs-edited"
            r3 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r3.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (3, 2))

    def test_w16_docs_check_probe_cache_revalidation_and_invalidation(self) -> None:
        """W16-P1: verify docs_check probe cache hits cleanly and invalidates on racy-clean md edit, missing file creation, gen/total drift, or AST RPC failure."""
        import importlib
        import time
        from types import ModuleType
        from core.surface.sdk import ProgressEvent, TaskOutcome, TaskRef
        from core.surface.sdk.advanced import VfsStat
        from yscb.ast.sdk import AST_QUERY_NODES_REF, QueryNodesOutput, Span, SymbolNode

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")

        now_ns = time.time_ns()
        files: dict[str, tuple[bytes, int]] = {
            "project://src/a.py": (b"class Foo:\n    pass\n", now_ns - 10_000_000_000),
            "project://docs/other.md": (b"# Heading\n\nBody text.\n", now_ns),  # racy-clean (< 2s)
        }

        class _MemVfs:
            def exists(self, uri: object) -> bool:
                return str(uri) in files

            def stat(self, uri: object) -> VfsStat:
                rec = files.get(str(uri))
                if rec is None:
                    return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)
                return VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=len(rec[0]), mtime_ns=rec[1], ino=1)

            def read_bytes(self, uri: object) -> bytes:
                return files[str(uri)][0]

            def iter_entries(self, _uri: object, *, recursive: bool = False) -> object:
                _ = recursive
                return iter(())

        rpc_should_fail = False
        sp = Span(0, 10, 1, 0, 1, 10)
        sym_foo = SymbolNode("src/a.py::Foo", "Foo", (), "Foo", "class", "python", sp)

        class _FakeCtx:
            vfs = _MemVfs()

            def report_progress(self, _p: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if rpc_should_fail:
                    return TaskOutcome(ok=False, value=None)
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    return TaskOutcome(ok=True, value=QueryNodesOutput(5, False, 0, 1, (sym_foo,)))
                return TaskOutcome(ok=True, value=None)

        doc_row = models_mod.ManagedDocRow(
            file_path="docs/guide.md",
            doc_type="topic",
            status="active",
            source_paths_json=json.dumps(["src/a.py#Foo", "src/missing.py"]),
            related_docs_json=json.dumps(["./other.md"]),
            last_updated="2026-12-26",
            header_issues_json="[]",
            doc_refs_json=json.dumps([{"target_expr": "./other.md#heading", "snippet": "", "line": 3}]),
            content_hash="h1",
        )

        class _FakeRepo:
            def load_managed_doc_rows(self, **_kw: object) -> tuple[tuple[object, ...], int]:
                return ((doc_row,), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "5"}

        common_kw = dict(
            ast_gen=5, kdb_db_gen=2, ast_sync_ok=True, ast_relink_mode="noop",
            ast_total_symbols=10, ast_total_edges=20,
            space_ids=("/docs",), space_merkles=(("/docs", "m1"),),
        )
        rep, entry = checker_mod.run_docs_check_with_probes(
            _FakeCtx(), _FakeRepo(),
            strict=False, stamp_watermark=False, trust_indexed_paths=False,
            kdb_db_gen=2, ast_sync_ok=True, ast_total_symbols=10, ast_total_edges=20,
            space_ids=("/docs",), space_merkles=(("/docs", "m1"),),
        )
        self.assertIsNotNone(entry)
        self.assertEqual(rep.error_count, 1)  # src/missing.py
        # 1. Exact unchanged state (including racy-clean other.md) validates True
        self.assertTrue(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
        # 2. Non-noop relink or drifted totals/gen/merkles invalidate immediately
        self.assertFalse(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "ast_relink_mode": "body_only"}))
        self.assertFalse(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "ast_total_symbols": 11}))
        self.assertFalse(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "kdb_db_gen": 3}))
        # 3. Same-mtime, same-size racy-clean edit to docs/other.md invalidates via blake2b16 hash
        files["project://docs/other.md"] = (b"# Changed\n\nBody text.\n", now_ns)
        self.assertFalse(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
        files["project://docs/other.md"] = (b"# Heading\n\nBody text.\n", now_ns)
        self.assertTrue(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
        # 4. Creating previously missing file (negative exists=False probe) invalidates
        files["project://src/missing.py"] = (b"x = 1\n", now_ns - 5_000_000_000)
        self.assertFalse(checker_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
        del files["project://src/missing.py"]
        # 5. Any failed AST RPC prevents caching
        rpc_should_fail = True
        _rep_fail, entry_fail = checker_mod.run_docs_check_with_probes(
            _FakeCtx(), _FakeRepo(),
            strict=False, stamp_watermark=False, trust_indexed_paths=False,
            kdb_db_gen=2, ast_sync_ok=True, ast_total_symbols=10, ast_total_edges=20,
            space_ids=("/docs",), space_merkles=(("/docs", "m1"),),
        )
        self.assertIsNone(entry_fail)

    def test_phase1_names_pushdown_and_scanned_spaces_dedup(self) -> None:
        """Verify Phase-1 passes QueryNodesInput.names and sync_docs_workspace skips only safely covered spaces."""
        import importlib
        from types import ModuleType
        from core.surface.sdk import SpaceId, SpaceStatusSnapshot, TaskOutcome, TaskRef
        from core.surface.sdk.advanced import SnapshotGen
        from yscb.ast.sdk import AST_CATCH_UP_SYNC_REF, AST_QUERY_NODES_REF, QueryNodesOutput, SyncOutput

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        sync_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.coordinator")
        spaces_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.spaces")
        fm_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.frontmatter")

        # 1. Phase-1 _batch_query_file_type_map forwards deduplicated type_names into QueryNodesInput.names
        seen_names: list[tuple[str, ...]] = []

        class _NamesCtx:
            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    seen_names.append(tuple(payload.names))  # type: ignore[attr-defined]
                    return TaskOutcome(ok=True, value=QueryNodesOutput(1, False, 0, 0, ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        checker_mod._batch_query_file_type_map(_NamesCtx(), ("src/a.py",), type_names=("Foo", "Bar", "Foo", ""))
        self.assertEqual(seen_names, [("Foo", "Bar")])

        # 2. sync_docs_workspace skips scan ONLY for exact target_key matches (never union<->owned cross-skip)
        scanned_by_kdb: list[str] = []

        class _DedupCtx:
            class _Sp:
                def scan(self, sid: str) -> tuple[object, ...]:
                    scanned_by_kdb.append(sid)
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(1), "cfg", "mk", 0)

                def list_files(self, _sid: str) -> tuple[object, ...]:
                    return ()

            spaces = _Sp()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_CATCH_UP_SYNC_REF.task_id:
                    return TaskOutcome(
                        ok=True,
                        value=SyncOutput(
                            ast_generation=4, relink_mode="noop", parsed_files=0, deleted_files=0,
                            rewritten_edge_files=0, total_symbols=0, total_edges=0, elapsed_ms=1.0,
                            scanned_spaces=("project/docs", "/shared"),
                        ),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _NoopRepo:
            def read_watermarks(self) -> dict[str, str]:
                return {
                    sync_mod.WM_CONFIG_HASH: sync_mod.compute_config_hash(pre_sps),
                    sync_mod.space_gen_watermark_key("project/docs"): "1",
                    sync_mod.space_gen_watermark_key("mod/shared"): "1",
                    sync_mod.space_gen_watermark_key("/docs"): "1",
                    sync_mod.space_gen_watermark_key("project/kdb_only"): "1",
                    sync_mod.WM_ACKED_AST_GEN: "4",
                }

            def read_summary(self) -> object:
                class _S:
                    managed_doc_count = 0
                    unmanaged_doc_count = 0
                return _S()

        pre_sps = (
            spaces_mod.ResolvedDocSpace("project/docs", ()),
            spaces_mod.ResolvedDocSpace("mod/shared", ()),
            spaces_mod.ResolvedDocSpace("/docs", ()),
            spaces_mod.ResolvedDocSpace("project/kdb_only", ()),
        )
        sync_mod.sync_docs_workspace(
            _DedupCtx(),
            _NoopRepo(),
            raw_spaces=("/docs",),
            doc_classifier=fm_mod.make_doc_classifier(),
            sync_ast=True,
            pre_resolved_spaces=pre_sps,
        )
        # Only exact match 'project/docs' is skipped; 'mod/shared' (not '/shared'), '/docs', and 'project/kdb_only' MUST scan
        self.assertEqual(scanned_by_kdb, ["mod/shared", "/docs", "project/kdb_only"])

    def test_w2_frontmatter_comment_sync_parse_abort_and_phase1_resolve(self) -> None:
        import importlib
        from types import ModuleType
        from core.surface.sdk import ErrorCode, ProgressEvent, SpaceId, SpaceStatusSnapshot, TaskOutcome, TaskRef, YscbError
        from core.surface.sdk.advanced import ErrorDetail, SnapshotGen
        from yscb.ast.sdk import (
            AST_CATCH_UP_SYNC_REF,
            AST_PARSE_FILES_REF,
            AST_QUERY_NODES_REF,
            AST_RESOLVE_REF,
            AST_STATUS_REF,
            AST_TRAVERSE_EDGES_REF,
            EdgeKind,
            QueryNodesOutput,
            ReachedNodeLayer,
            RelationEdge,
            ResolutionStatus,
            ResolvedSelectorItem,
            ResolveOutput,
            Span,
            SymbolNode,
            SyncOutput,
            TraverseEdgesOutput,
        )

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        fm_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.frontmatter")
        sync_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.coordinator")
        spaces_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.spaces")
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")

        # 1. W2-BUG-07: YAML list header with inline '# comment' parses cleanly & keeps #anchor intact
        md_cmt = (
            "---\n"
            "doc_type: topic # doc type\n"
            "status: active\n"
            "source_paths: # core files\n"
            "  - src/a.py#MyClass\n"
            "related_docs: [] # empty inline\n"
            "---\n# Title\n"
        )
        cls_res = fm_mod.classify_markdown_document("docs/a.md", md_cmt, ())
        self.assertIsNotNone(cls_res.managed)
        assert cls_res.managed is not None
        self.assertEqual(json.loads(cls_res.managed.header_issues_json), [])
        self.assertEqual(json.loads(cls_res.managed.source_paths_json), ["src/a.py#MyClass"])
        self.assertEqual(json.loads(cls_res.managed.related_docs_json), [])

        # 2. W2-BUG-04: failed AST_PARSE_FILES_REF aborts sync before apply_doc_delta; sync_ast skips AST_STATUS_REF
        applied = False
        status_called = False

        class _FailParseCtx:
            class _Sp:
                def scan(self, _sid: str) -> tuple[object, ...]:
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(3), "cfg", "mk", 1)

                def list_files(self, _sid: str) -> tuple[object, ...]:
                    class _Ent:
                        rel_path = "docs/a.md"
                    return (_Ent(),)

                def resolve_uri(self, _sid: str, rel: str) -> str:
                    return f"project://{rel}"

            class _Vfs:
                def read_bytes(self, _u: str) -> bytes:
                    return md_cmt.encode("utf-8")

            spaces = _Sp()
            vfs = _Vfs()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                nonlocal status_called
                if ref.task_id == AST_CATCH_UP_SYNC_REF.task_id:
                    return TaskOutcome(ok=True, value=SyncOutput(ast_generation=9, relink_mode="noop", parsed_files=0, deleted_files=0, rewritten_edge_files=0, total_symbols=1, total_edges=0, elapsed_ms=1.0))
                if ref.task_id == AST_STATUS_REF.task_id:
                    status_called = True
                    return TaskOutcome(ok=True, value=None)
                if ref.task_id == AST_PARSE_FILES_REF.task_id:
                    return TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.BUSINESS_FAILURE, message="boom"))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _StubRepo:
            class _Db:
                def read_snapshot(self) -> object:
                    class _R:
                        def __enter__(self) -> _R:
                            return self
                        def __exit__(self, *_a: object) -> None:
                            return None
                        def query_all(self, _sql: str) -> list[object]:
                            return []
                    return _R()
            db = _Db()
            def read_watermarks(self) -> dict[str, str]:
                return {}
            def list_indexed_files_by_space(self) -> dict[str, list[str]]:
                return {}
            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)
            def apply_doc_delta(self, **_kw: object) -> tuple[int, int]:
                nonlocal applied
                applied = True
                return (0, 0)

        with self.assertRaises(YscbError):
            sync_mod.sync_docs_workspace(
                _FailParseCtx(),
                _StubRepo(),
                raw_spaces=("/docs",),
                doc_classifier=fm_mod.make_doc_classifier(),
                sync_ast=True,
                pre_resolved_spaces=(spaces_mod.ResolvedDocSpace("/docs", ()),),
            )
        self.assertFalse(applied)
        self.assertFalse(status_called)

        # 3. W2-P2 + W2-BUG-05: >16 candidates uses AST_RESOLVE_REF (incl. OVERLOAD_GROUP), filters out-of-batch nodes
        sp = Span(0, 10, 1, 0, 1, 10)
        base_type = SymbolNode("src/base.py::Base", "Base", (), "Base", "class", "python", sp)
        base_mem = SymbolNode("src/base.py::Base.inh", "inh", ("Base",), "Base.inh", "method", "python", sp)
        stray_node = SymbolNode("src/other.py::Cls00", "Cls00", (), "Cls00", "class", "python", sp)
        rows_18: list[object] = []
        existing: set[str] = {"project://src/base.py"}
        types_by_fp: dict[str, SymbolNode] = {}
        full_by_fp: dict[str, tuple[SymbolNode, ...]] = {"src/base.py": (base_type, base_mem)}
        for i in range(18):
            fp = f"src/m{i:02d}.py"
            cname = f"Cls{i:02d}"
            existing.add(f"project://{fp}")
            t_nd = SymbolNode(f"{fp}::{cname}", cname, (), cname, "class", "python", sp)
            m_nd = SymbolNode(f"{fp}::{cname}.ok", "ok", (cname,), f"{cname}.ok", "method", "python", sp)
            types_by_fp[fp] = t_nd
            full_by_fp[fp] = (t_nd, m_nd)
            refs = [{"target_expr": f"{cname}.ok", "line": 3, "snippet": f"`{cname}.ok`"}]
            if i == 0:
                refs.append({"target_expr": f"{cname}.inh", "line": 4, "snippet": f"`{cname}.inh`"})
            rows_18.append(
                models_mod.ManagedDocRow(
                    f"docs/d{i:02d}.md", "topic", "active", json.dumps([fp]), "[]", "2026-12-25", "[]", json.dumps(refs), f"h{i}"
                )
            )
        resolve_calls = 0
        full_query_files: list[str] = []

        class _P2Ctx:
            class _V:
                def exists(self, u: str) -> bool:
                    return u in existing
                def stat(self, _u: str) -> object:
                    class _S:
                        is_dir = False
                    return _S()
            vfs = _V()
            def report_progress(self, _p: ProgressEvent) -> None:
                return
            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                nonlocal resolve_calls
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    kinds = tuple(payload.kinds)  # type: ignore[attr-defined]
                    if kinds:
                        out_n = tuple(types_by_fp[f] for f in files if f in types_by_fp) + (stray_node,)
                    else:
                        full_query_files.extend(files)
                        out_n = tuple(n for f in files for n in full_by_fp.get(f, ()))
                    return TaskOutcome(ok=True, value=QueryNodesOutput(5, False, 0, len(out_n), out_n))
                if ref.task_id == AST_RESOLVE_REF.task_id:
                    resolve_calls += 1
                    items = []
                    for sel in payload.selectors:  # type: ignore[attr-defined]
                        if sel.endswith(".ok"):
                            fp_p, _, _ = sel.partition("::")
                            t_p = full_by_fp[fp_p][1]
                            items.append(ResolvedSelectorItem(sel, ResolutionStatus.OVERLOAD_GROUP, targets=(t_p,)))
                        else:
                            items.append(ResolvedSelectorItem(sel, ResolutionStatus.NOT_FOUND))
                    return TaskOutcome(ok=True, value=ResolveOutput(5, False, 0, tuple(items)))
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    edges = tuple(RelationEdge(s, "Base", EdgeKind.INHERITS, sp, status=ResolutionStatus.RESOLVED, resolved_target_ids=(base_type.id,)) for s in seeds)
                    return TaskOutcome(ok=True, value=TraverseEdgesOutput(5, False, 0, ResolutionStatus.RESOLVED, (), layers=(ReachedNodeLayer(1, (base_type,)),), edges=edges))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _P2Repo:
            def load_managed_doc_rows(self, path_prefix: object = None) -> tuple[tuple[object, ...], int]:
                return (tuple(rows_18), 0)
            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "5"}
            def stamp_docs_check_gen(self, _g: int) -> None:
                return

        p2_out = checker_mod.run_docs_check(_P2Ctx(), _P2Repo(), strict=True, stamp_watermark=False)
        self.assertEqual(resolve_calls, 1)
        self.assertEqual(p2_out.error_count, 0)
        self.assertEqual(p2_out.warn_count, 0)
        self.assertEqual(set(full_query_files), {"src/m00.py", "src/base.py"})

        # 4. W3-BUG-04: _batch_resolve_direct_members must reject Tier-2 suffix match (Outer.Foo.m != Foo.m)
        nested_m = SymbolNode("src/a.py::Outer.Foo.stale", "stale", ("Outer", "Foo"), "Outer.Foo.stale", "method", "python", sp)

        class _SuffixCtx:
            def call(self, _ref: object, payload: object) -> TaskOutcome[object]:
                sels = payload.selectors  # type: ignore[attr-defined]
                return TaskOutcome(
                    ok=True,
                    value=ResolveOutput(
                        5, False, 0,
                        tuple(ResolvedSelectorItem(s, ResolutionStatus.RESOLVED, targets=(nested_m,)) for s in sels),
                    ),
                )

        hits, ok_flag = checker_mod._batch_resolve_direct_members(_SuffixCtx(), [("src/a.py", "Foo", ".", "stale")])
        self.assertTrue(ok_flag)
        self.assertEqual(hits, frozenset())

    def test_checkers_dispatch_fail_closed_override_warn_summary_and_reverify(self) -> None:
        """Verify checkers extension point: full corpus on path_prefixes, enabled=False skip, Fail-Closed, strict promotion, and gate_sync_docs WARN summary & reverify recompute."""
        import importlib
        from types import ModuleType
        from unittest.mock import patch
        from core.surface.sdk import SpaceDiffBatch, SpaceId, SpaceSpec, SpaceStatusSnapshot, TaskOutcome
        from core.surface.sdk.advanced import ErrorDetail, SnapshotGen

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        entry_mod = importlib.import_module(f"{pkg_name}.module_entry")
        cfg_mod = importlib.import_module(f"{pkg_name}.knowledge_db.config")
        dto_mod = importlib.import_module(f"{pkg_name}.knowledge_db.entry_dtos")
        schema_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.schema")
        sync_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.coordinator")
        sdk_mod = importlib.import_module(f"{pkg_name}.sdk")

        doc_a = sdk_mod.ManagedDocRecord("custom/docs/core/README.md", ("/docs",), "coding.overview", "active", ("src/a.py",))
        doc_b = sdk_mod.ManagedDocRecord("custom/docs/core/spec.md", ("/docs",), "coding.spec", "active", ("src/a.py",))
        seen_reqs: list[object] = []

        class _HookRepo:
            def list_docs(self, *, scope: str = "all", path_prefixes: tuple[str, ...] = ()) -> tuple[tuple[object, ...], tuple[object, ...]]:
                assert scope == "all" and path_prefixes == ()
                return ((doc_a, doc_b), ())

        warn_iss = sdk_mod.DocValidationIssue(
            file_path="custom/docs/core/README.md",
            line=1,
            category=sdk_mod.DocCheckCategory.CUSTOM_RULE,
            severity=sdk_mod.DocIssueSeverity.WARN,
            message="missing companion spec",
            fix_hint="add spec.md",
            rule_id="coding.missing_spec",
        )

        class _HookCtx:
            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                seen_reqs.append((ref.task_id.value, payload))
                if ref.task_id.value == "mod.ok_warn":
                    return TaskOutcome(ok=True, value=sdk_mod.DocCheckHookResult(issues=(warn_iss,)))
                return TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.BUSINESS_FAILURE, message="crashed"))

        base_rep = sdk_mod.DocsCheckOutput(10, 1, 0, 0, 0, False, ())
        cfg_custom = cfg_mod.KnowledgeDBConfig(paths=cfg_mod.KdbPathsConfig(docs=SemanticUri.parse("project://custom/docs")))
        checkers_map = {
            "disabled_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.never"), enabled=False),
            "warn_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.ok_warn"), enabled=True),
            "missing_task": cfg_mod.DocCheckerSpec(task=None, enabled=True),
            "broken_task": cfg_mod.DocCheckerSpec(task=TaskId("mod.broken"), enabled=True),
        }
        merged = entry_mod._run_enabled_checkers_and_merge(
            _HookCtx(),
            _HookRepo(),
            cfg_custom,
            base_rep,
            checkers=checkers_map,
            doc_types=("coding.overview", "coding.spec"),
            path_prefixes=("custom/docs/core/README.md",),
            strict=False,
        )
        self.assertEqual([t for t, _ in seen_reqs], ["mod.broken", "mod.ok_warn"])
        req_payload = seen_reqs[1][1]
        self.assertEqual(len(req_payload.managed_docs), 2)
        self.assertEqual(req_payload.path_prefixes, ("custom/docs/core/README.md",))
        self.assertEqual(req_payload.docs_root, "custom/docs")
        self.assertEqual((merged.error_count, merged.warn_count), (2, 1))
        rule_ids = {i.rule_id for i in merged.issues}
        self.assertEqual(rule_ids, {"coding.missing_spec", "checker_error:missing_task", "checker_error:broken_task"})
        self.assertIn("CUSTOM_RULE:coding.missing_spec", merged.render_text())
        self.assertIn("CUSTOM_RULE:checker_error:missing_task", merged.render_text())

        # Strict mode promotes checker WARN -> ERROR and empty docs_root normalizes to ""
        cfg_root = cfg_mod.KnowledgeDBConfig(paths=cfg_mod.KdbPathsConfig(docs=SemanticUri.parse("project://")))
        seen_reqs.clear()
        merged_strict = entry_mod._run_enabled_checkers_and_merge(
            _HookCtx(),
            _HookRepo(),
            cfg_root,
            base_rep,
            checkers={"warn_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.ok_warn"), enabled=True)},
            doc_types=(),
            path_prefixes=(),
            strict=True,
        )
        self.assertEqual(seen_reqs[0][1].docs_root, "")
        self.assertEqual((merged_strict.error_count, merged_strict.warn_count), (1, 0))

        # gate_sync_docs surfaces WARN in summary + issues, and recomputes fresh summary on non-fast-pass reverify
        wms: dict[str, str] = {schema_mod.WM_ACKED_AST_GEN: "10", schema_mod.space_gen_watermark_key("/docs"): "1"}
        docs_merkle = "mk-1"
        emit_warn = True

        class _GateRepo(_HookRepo):
            def read_watermarks(self) -> dict[str, str]:
                return dict(wms)
            def list_managed_doc_spaces(self) -> frozenset[str]:
                return frozenset({"/docs"})
            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)
            def stamp_docs_check_gen(self, ast_gen: int, *, spaces_sig: str = "") -> None:
                wms[schema_mod.WM_LAST_DOCS_CHECK_GEN] = str(ast_gen)
                wms[schema_mod.WM_LAST_DOCS_CHECK_SIG] = "" if ast_gen <= 0 else spaces_sig

        class _GateSpaces:
            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return (SpaceSpec(space_id=SpaceId.parse("knowledge-db/docs"), entries=(SemanticUri.parse("project://docs"),)),)
            def status(self, sid: str) -> SpaceStatusSnapshot:
                return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(1), "cfg", docs_merkle, 1)
            def scan(self, sid: str) -> tuple[SpaceDiffBatch, ...]:
                return (SpaceDiffBatch(SpaceId.parse(sid), SnapshotGen(1), SnapshotGen(1), "cfg", docs_merkle, (), (), ()),)

        class _GateAgg:
            def has_point(self, name: str) -> bool:
                return name in ("spaces", "doc_types", "checkers")
            def decode_point(self, name: str, _tp: object) -> object:
                if name == "spaces":
                    return ("/docs",)
                if name == "doc_types":
                    return ("coding.overview", "coding.spec")
                return {"warn_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.ok_warn"), enabled=True)}

        class _GateCtx:
            spaces = _GateSpaces()
            vfs = None
            def load_config(self, _cls: object) -> object:
                return cfg_mod.KnowledgeDBConfig()
            def load_contributes(self) -> object:
                return _GateAgg()
            def call(self, _ref: object, _payload: object) -> TaskOutcome[object]:
                return TaskOutcome(ok=True, value=sdk_mod.DocCheckHookResult(issues=(warn_iss,) if emit_warn else ()))

        from yscb.agents_workflow.sdk import LedgerStepSnapshot
        mod = entry_mod.KnowledgeDbModule()
        mod._repo = _GateRepo()  # type: ignore[assignment]
        with (
            patch.object(entry_mod, "sync_docs_workspace", side_effect=lambda *_a, **_kw: sync_mod.SyncResult(10, 0, 0, 1, 0, 1.0, {"/docs": docs_merkle})),
            patch.object(entry_mod, "run_docs_check", side_effect=lambda *_a, **_kw: sdk_mod.DocsCheckOutput(10, 2, 0, 0, 0, False, ())),
            patch.object(entry_mod, "_find_plan_affected_managed_docs", return_value=()),
        ):
            req_act = dto_mod.AwPlanGateRequest("project://plans/d", "kdb.sync-docs", "kdb.sync-docs", None, (), (LedgerStepSnapshot("kdb.sync-docs", "kdb.sync-docs", "active"),), "active")
            r_warn = mod.gate_sync_docs(req_act, _GateCtx())
            self.assertEqual(r_warn.status, "PASS")
            self.assertIn("coding.missing_spec", r_warn.summary)
            self.assertEqual(len(r_warn.issues), 1)
            self.assertEqual(r_warn.issues[0].severity, "WARN")
            # Edit docs and clear warn -> non-fast-pass reverify MUST recompute summary (no stale WARN echo)
            docs_merkle = "mk-2"
            emit_warn = False
            req_re = dto_mod.AwPlanGateRequest("project://plans/d", "kdb.sync-docs", "kdb.sync-docs", None, (), (LedgerStepSnapshot("kdb.sync-docs", "kdb.sync-docs", "passed", r_warn.summary),), "passed")
            r_clean = mod.gate_sync_docs(req_re, _GateCtx())
            self.assertEqual(r_clean.status, "PASS")
            self.assertNotIn("WARN", r_clean.summary)
            self.assertEqual(r_clean.issues, ())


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
                'last_updated: "2026-12-25"\n'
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

            from yscb.knowledge_db.sdk import DocsListOutput, ManagedDocRecord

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

        import shutil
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
                    'last_updated: "2026-12-25"\n'
                    "---\n"
                    "# Knowledge-DB Overview\n\n"
                    "Inline regex `^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$` and [`GuideLink`](./guide.md#valid-heading) and `KnowledgeEngine.inherited_ok`.\n"
                ),
            )
            rebuilt_chk = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput()))
            self.assertEqual(rebuilt_chk.error_count, 0)
            self.assertTrue(rebuilt_chk.watermark_stamped)
            self.assertIn("[stamped last_docs_check_gen]", rebuilt_chk.render_text())

            from yscb.agents_workflow.sdk import LedgerStepSnapshot, PlanGateRequest, PlanGateResult

            plan_uri = SemanticUri.parse("project://plans/demo")
            _write_text(proj_root / "plans" / "demo" / "P04_implementation_plan.md", "# Plan\nModify `src/engine.py`.\n")
            gate_ref = TaskRef(TaskId("knowledge-db.gate_sync_docs"), PlanGateRequest, PlanGateResult)
            g1 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    PlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(LedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="active"),),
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
                    PlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(LedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="active"),),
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
                    PlanGateRequest(
                        plan_dir=SemanticUri.parse("project://plans/unmanaged_probe"),
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(LedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="pending"),),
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
                    PlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(LedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state="passed", summary="synced"),),
                    ),
                ),
            )
            self.assertEqual(g4.status, "FAIL")
            self.assertTrue(any(iss.category == "D2_SOURCE_PATH_MISSING" for iss in g4.issues))
            self.assertTrue(any(iss.category == "DOCS_CHECK_FOLDED" for iss in g4.issues))
            self.assertEqual(len(g4.issues), 26)
            st_out = assert_outcome_ok(self, cli.call(KDB_STATUS_REF, KdbStatusInput()))
            self.assertTrue(st_out.db_exists)

    def test_url_encoded_doc_link_fallback_and_fallback_gate_dto_parity(self) -> None:
        import dataclasses
        import importlib
        import importlib.util
        from types import ModuleType
        from unittest.mock import patch

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_url_parity_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")

        existing = {"project://docs/my guide.md"}

        class _Vfs:
            def exists(self, u: str) -> bool:
                return u in existing

        class _Ctx:
            vfs = _Vfs()

        row = models_mod.ManagedDocRow(
            file_path="docs/index.md",
            doc_type="topic",
            status="active",
            source_paths_json="[]",
            related_docs_json="[]",
            last_updated="2026-12-26",
            header_issues_json="[]",
            doc_refs_json=json.dumps(
                [
                    {"target_expr": "./my%20guide.md", "line": 3, "snippet": "[g](./my%20guide.md)"},
                    {"target_expr": "%2Fetc%2Fpasswd", "line": 4, "snippet": "[bad](%2Fetc%2Fpasswd)"},
                    {"target_expr": "..%2F..%2Foutside.md", "line": 5, "snippet": "[esc](..%2F..%2Foutside.md)"},
                ]
            ),
            content_hash="h1",
        )
        issues = checker_mod._validate_doc_links_and_members(
            _Ctx(),
            row,
            strict=False,
            slug_cache={},
            file_sym_cache={},
            ancestor_cache={},
            vfs_exists_cache={},
            dir_files_cache={},
        )
        self.assertEqual([i.line for i in issues], [4, 5])
        self.assertTrue(all(i.category.value == "D3_BROKEN_LINK_OR_ANCHOR" for i in issues))

        # Verify fallback PlanGateRequest field parity with real agents-workflow PlanGateRequest
        from yscb.agents_workflow.sdk import PlanGateRequest as RealPlanGateRequest

        saved = sys.modules.get("yscb.agents_workflow.sdk")
        fb_mod_name = f"{pkg_name}.knowledge_db.entry_dtos_fb_check"
        sys.modules.pop(fb_mod_name, None)
        with patch.dict(sys.modules, {"yscb.agents_workflow.sdk": None}):
            spec = importlib.util.spec_from_file_location(
                fb_mod_name, str(kdb_root / "knowledge_db" / "entry_dtos.py")
            )
            assert spec is not None and spec.loader is not None
            fb_mod = importlib.util.module_from_spec(spec)
            fb_mod.__package__ = f"{pkg_name}.knowledge_db"
            sys.modules[fb_mod_name] = fb_mod
            try:
                spec.loader.exec_module(fb_mod)
            finally:
                sys.modules.pop(fb_mod_name, None)
        if saved is not None:
            sys.modules["yscb.agents_workflow.sdk"] = saved
        real_fields = [f.name for f in dataclasses.fields(RealPlanGateRequest)]
        fb_fields = [f.name for f in dataclasses.fields(fb_mod.AwPlanGateRequest)]
        self.assertEqual(fb_fields, real_fields)

    def test_status_unwatched_hints_docs_check_ast_warning_and_health_check(self) -> None:
        """Verify DocsCheckOutput.warnings, KdbStatusOutput unwatched/stale hints, and read-only health_check."""
        import importlib
        from types import ModuleType
        from core.surface.sdk import HealthCheckInput, TaskOutcome
        from core.surface.sdk.advanced import ErrorDetail
        from yscb.ast.sdk import AST_CATCH_UP_SYNC_REF, AST_STATUS_REF, StatusOutput

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        sdk_mod = importlib.import_module(f"{pkg_name}.sdk")
        sync_mod = importlib.import_module(f"{pkg_name}.knowledge_db.sync.coordinator")
        entry_mod = importlib.import_module(f"{pkg_name}.module_entry")

        # 1. DocsCheckOutput renders explicit AST catch-up sync warnings
        out = sdk_mod.DocsCheckOutput(
            ast_generation=2,
            checked_managed_count=1,
            unmanaged_count=0,
            error_count=0,
            warn_count=0,
            watermark_stamped=False,
            warnings=("AST catch-up sync failed (busy); checked against existing AST gen=2.",),
        )
        self.assertIn("[WARN] AST catch-up sync failed", out.render_text())

        # 2. KdbStatusOutput renders unwatched spaces & stale fix hint
        st_out = sdk_mod.KdbStatusOutput(
            db_exists=True,
            ast_generation=3,
            acked_ast_generation=2,
            last_docs_check_gen=2,
            lexicon_term_count=1,
            managed_doc_count=2,
            unmanaged_doc_count=0,
            spaces=(sdk_mod.SpaceCorpusStats("custom/docs", 3, 2, False, 2, 2, 0),),
            unwatched_spaces=("custom/docs",),
        )
        rendered_st = st_out.render_text()
        self.assertIn("[STALE]", rendered_st)
        self.assertIn("not indexed by ast", rendered_st)
        self.assertIn("python yscb.py kdb docs check", rendered_st)

        # 3. sync_docs_workspace populates ast_sync_warning when AST_CATCH_UP_SYNC_REF fails
        class _FailAstCtx:
            def call(self, ref: object, _payload: object) -> TaskOutcome[object]:
                if ref == AST_CATCH_UP_SYNC_REF:
                    return TaskOutcome(ok=False, error=ErrorDetail(ErrorCode.TASK_PREEMPTED, "preempted"))
                if ref == AST_STATUS_REF:
                    return TaskOutcome(ok=True, value=StatusOutput(7, "h", True, False, 1, 1, 0, (), ()))
                raise AssertionError(f"Unexpected call: {ref}")

            class profiler:
                @staticmethod
                def scope_relative(_name: str) -> object:
                    from contextlib import nullcontext

                    return nullcontext()

        class _EmptyRepo:
            def read_summary(self) -> object:
                class _S:
                    managed_doc_count = 0
                    unmanaged_doc_count = 0

                return _S()

        sr = sync_mod.sync_docs_workspace(
            _FailAstCtx(), _EmptyRepo(), raw_spaces=(), doc_classifier=lambda *_: (None, None), sync_ast=True, pre_resolved_spaces=()
        )
        self.assertFalse(sr.ast_sync_ok)
        self.assertIn("preempted", sr.ast_sync_warning)
        self.assertEqual(sr.acked_ast_generation, 7)

        # 4. health_check is pure read-only when DB is missing (never calls _require_repo)
        class _MissingDbVfs:
            def exists(self, _u: str) -> bool:
                return False

        class _MissingDbCtx:
            vfs = _MissingDbVfs()

        mod = entry_mod.KnowledgeDbModule()
        hc = mod.health_check(HealthCheckInput(), _MissingDbCtx())
        self.assertEqual(hc.status, "warn")
        self.assertEqual(hc.items[0].code, "kdb.db_missing")
