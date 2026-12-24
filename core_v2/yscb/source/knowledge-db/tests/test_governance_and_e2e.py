"""Constitutional audit, S01-S06 E2E scenarios, D1-D4 doc governance, and AW 2.0 integration tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

from core.surface.sdk import ErrorCode, ProgressEvent, SemanticUri, TaskRef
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
    DocsListInput,
    KDB_DOCS_CHECK_REF,
    KDB_DOCS_LIST_REF,
    KDB_INDEX_REF,
    KDB_MEANS_REF,
    KDB_SEARCH_REF,
    KDB_STATUS_REF,
    KdbIndexInput,
    KdbStatusInput,
    MeansInput,
    SearchInput,
)

_EXPECTED_CLI_SUBCOMMANDS: tuple[tuple[str, ...], ...] = (
    ("search",),
    ("index",),
    ("status",),
    ("clean",),
    ("model", "status"),
    ("model", "download"),
    ("means",),
    ("lexicon", "list"),
    ("lexicon", "add"),
    ("lexicon", "set"),
    ("lexicon", "remove"),
    ("docs", "list"),
    ("docs", "check"),
)


class TestKdbConstitutionalAudit(LogicalTestFixture):
    """Static verification of Axiom-0, pure AST downstream isolation, and compiled contracts."""

    def test_pure_ast_downstream_zero_pickle_and_zero_default_business_spaces(self) -> None:
        kdb_root = Path(__file__).resolve().parent.parent
        contrib_kdb = json.loads((kdb_root / "contributes" / "knowledge-db.json").read_text(encoding="utf-8"))
        self.assertEqual(contrib_kdb.get("space_weights"), {})
        self.assertNotIn("ScopedVfs", contrib_kdb.get("lexicon", {}))

        contrib_aw = json.loads((kdb_root / "contributes" / "agents-workflow.json").read_text(encoding="utf-8"))
        self.assertNotIn("knowledge-db", contrib_aw.get("skills", {}))
        kdb_skill = contrib_aw.get("skills", {}).get("manual-kdb", {})
        self.assertEqual(kdb_skill.get("source"), "module://knowledge-db/assets/skills/manual-kdb")
        self.assertEqual(kdb_skill.get("kind"), "manual")
        self.assertEqual(kdb_skill.get("trigger"), "passive")
        self.assertNotIn("workflows", contrib_aw)
        self.assertNotIn("actions", contrib_aw)
        self.assertNotIn("composites", contrib_aw)
        sync_step = contrib_aw.get("steps", {}).get("kdb.sync-docs", {})
        self.assertTrue(sync_step.get("standalone"))
        self.assertTrue(bool(sync_step.get("summary")))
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
        tokens = {ins.get("token") for ins in contrib_aw.get("inserts", [])}
        self.assertIn("MANUAL_AST_TOOLS", tokens)
        self.assertIn("STANDARDS_DOCS_DOMAIN_GUIDES", tokens)
        self.assertIn("PLAN_PREFLIGHT_CHECKS", tokens)
        self.assertIn("WORKFLOW_DISCUSS_GUIDES", tokens)
        self.assertIn("CODE_P04_GUIDES", tokens)
        self.assertIn("CODE_P06_GUIDES", tokens)
        self.assertIn("CODE_P07_GUIDES", tokens)
        self.assertIn("CODE_ITERATE_GUIDES", tokens)
        self.assertIn("RESEARCH_DOMAIN_GUIDES", tokens)
        self.assertIn("AGENTS_SKILL_ROUTING", tokens)
        self.assertNotIn("CODE_EXPLORATION_TOOLS", tokens)
        self.assertNotIn("NEW_PLAN_PREFLIGHT_CHECKS", tokens)
        self.assertNotIn("DOCUMENTATION_DOMAIN_GUIDES", tokens)
        routing_consts = [
            str(ins.get("const", ""))
            for ins in contrib_aw.get("inserts", [])
            if ins.get("token") == "AGENTS_SKILL_ROUTING"
        ]
        self.assertEqual(len(routing_consts), 1)
        self.assertIn('@{skill}("manual-kdb")', routing_consts[0])
        ast_tools_consts = [
            str(ins.get("const", ""))
            for ins in contrib_aw.get("inserts", [])
            if ins.get("token") == "MANUAL_AST_TOOLS"
        ]
        self.assertEqual(len(ast_tools_consts), 1)
        self.assertIn('@{task}("knowledge-db.search")', ast_tools_consts[0])
        for ins in contrib_aw.get("inserts", []):
            const_val = str(ins.get("const", ""))
            self.assertNotIn("yscb kdb ", const_val)
            self.assertNotIn('@{skill}("knowledge-db")', const_val)
        skill_md = (kdb_root / "assets" / "skills" / "manual-kdb" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: manual-kdb", skill_md)
        self.assertTrue((kdb_root / "assets" / "skills" / "manual-kdb" / "references" / "registered-spaces.md").is_file())

        # Verify source_paths normalization handles leading './' and 'project://' for both D2 and D4
        import importlib
        from types import ModuleType

        pkg_name = "_kdb_audit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        self.assertEqual(checker_mod._normalize_source_path_entry("./src/a.py#Foo"), ("project://src/a.py", "src/a.py", "Foo"))
        self.assertEqual(checker_mod._normalize_source_path_entry("project://src/a.py#Foo"), ("project://src/a.py", "src/a.py", "Foo"))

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
            snap = mod_dtos.AwLedgerStepSnapshot(
                instance_id="kdb.sync-docs",
                step_id="kdb.sync-docs",
                instance_key=None,
                state="active",
            )
            req = mod_dtos.AwPlanGateRequest(
                plan_dir="project://plans/demo",
                instance_id="kdb.sync-docs",
                step_id="kdb.sync-docs",
                instance_key=None,
                ledger_steps=(snap,),
            )
            self.assertEqual(req.step_id, "kdb.sync-docs")
            res = mod_dtos.AwPlanGateResult(status="PASS", summary="ok")
            self.assertEqual(res.status, "PASS")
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
    """Unit verification of governance/checker.py batched AST RPCs and VFS exists caching."""

    def test_docs_check_batches_ast_queries_and_traversals(self) -> None:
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
        base_type = SymbolNode(
            id="src/base.py::BaseCls", name="BaseCls", scope_path=(), fqn="BaseCls",
            kind="class", language="python", span=sp,
        )
        base_method = SymbolNode(
            id="src/base.py::BaseCls.inherited_ok", name="inherited_ok", scope_path=("BaseCls",),
            fqn="BaseCls.inherited_ok", kind="method", language="python", span=sp,
        )

        nodes_by_file: dict[str, tuple[SymbolNode, ...]] = {"src/base.py": (base_type, base_method)}
        managed_rows = []
        existing_uris: set[str] = {"project://src/base.py"}
        for i in range(12):
            fp = f"src/mod_{i}.py"
            existing_uris.add(f"project://{fp}")
            cls_name = f"Service{i}"
            cls_node = SymbolNode(
                id=f"{fp}::{cls_name}", name=cls_name, scope_path=(), fqn=cls_name,
                kind="class", language="python", span=sp,
            )
            own_method = SymbolNode(
                id=f"{fp}::{cls_name}.run", name="run", scope_path=(cls_name,),
                fqn=f"{cls_name}.run", kind="method", language="python", span=sp,
            )
            nodes_by_file[fp] = (cls_node, own_method)
            refs = [
                {"target_expr": f"{cls_name}.inherited_ok", "line": 5, "snippet": f"`{cls_name}.inherited_ok`"},
                {"target_expr": f"{cls_name}.stale_fn", "line": 8, "snippet": f"`{cls_name}.stale_fn`"},
            ]
            managed_rows.append(
                models_mod.ManagedDocRow(
                    file_path=f"docs/doc_{i}.md",
                    doc_type="topic",
                    status="active",
                    source_paths_json=json.dumps([fp]),
                    related_docs_json="[]",
                    last_updated="2026-12-22",
                    header_issues_json="[]",
                    doc_refs_json=json.dumps(refs),
                    content_hash=f"h{i}",
                )
            )

        exists_calls: list[str] = []
        query_batches: list[tuple[str, ...]] = []
        traverse_batches: list[tuple[str, ...]] = []
        progress_events: list[ProgressEvent] = []

        class _FakeStat:
            is_dir = False

        class _FakeVfs:
            def exists(self, uri: str) -> bool:
                exists_calls.append(uri)
                return uri in existing_uris

            def stat(self, _uri: str) -> _FakeStat:
                return _FakeStat()

        class _FakeCtx:
            vfs = _FakeVfs()

            def report_progress(self, progress: ProgressEvent) -> None:
                progress_events.append(progress)

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    query_batches.append(files)
                    out_nodes = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(
                        ok=True,
                        value=QueryNodesOutput(
                            ast_generation=7, is_stale=False, pending_dirty_files=0,
                            total_matched=len(out_nodes), nodes=out_nodes,
                        ),
                    )
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    traverse_batches.append(seeds)
                    edges = tuple(
                        RelationEdge(
                            source_id=s, target_expr="BaseCls", kind=EdgeKind.INHERITS,
                            span=sp, status=ResolutionStatus.RESOLVED,
                            resolved_target_ids=(base_type.id,),
                        )
                        for s in seeds
                    )
                    return TaskOutcome(
                        ok=True,
                        value=TraverseEdgesOutput(
                            ast_generation=7, is_stale=False, pending_dirty_files=0,
                            resolution_status=ResolutionStatus.RESOLVED,
                            seed_nodes=(),
                            layers=(ReachedNodeLayer(depth=1, nodes=(base_type,)),),
                            edges=edges,
                        ),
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

        out = checker_mod.run_docs_check(_FakeCtx(), _FakeRepo(), strict=False, stamp_watermark=False)
        # 12 docs / 12 files -> 1 batched query for source files + 1 batched query for ancestor base.py = 2 calls (NOT 13+)
        self.assertEqual(len(query_batches), 2)
        self.assertEqual(len(query_batches[0]), 12)
        self.assertEqual(query_batches[1], ("src/base.py",))
        # 12 types -> 1 batched traverse call (NOT 12!)
        self.assertEqual(len(traverse_batches), 1)
        self.assertEqual(len(traverse_batches[0]), 12)
        # VFS exists cached per unique URI (12 unique URIs checked once each)
        self.assertEqual(len(exists_calls), 12)
        # Exact D4 results: inherited_ok passes, stale_fn warns 12 times
        self.assertEqual(out.error_count, 0)
        self.assertEqual(out.warn_count, 12)
        self.assertTrue(all(i.category.value == DocCheckCategory.D4_STALE_MEMBER_REF.value for i in out.issues))
        self.assertEqual(
            progress_events,
            [
                ProgressEvent(phase="docs_check", completed=0, total=12, message="Checked 0/12 managed docs"),
                ProgressEvent(phase="docs_check", completed=12, total=12, message="Checked 12/12 managed docs"),
            ],
        )

    def test_docs_check_batch_throttles_progress_every_32_docs(self) -> None:
        import importlib
        from types import ModuleType

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        checker_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.checker")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")

        rows = tuple(
            models_mod.ManagedDocRow(
                file_path=f"docs/d_{i:02d}.md",
                doc_type="topic",
                status="active",
                source_paths_json="[]",
                related_docs_json="[]",
                last_updated="2026-12-22",
                header_issues_json="[]",
                doc_refs_json="[]",
                content_hash=f"h{i}",
            )
            for i in range(70)
        )
        events: list[ProgressEvent] = []

        class _EmptyCtx:
            vfs = None

            def report_progress(self, progress: ProgressEvent) -> None:
                events.append(progress)

        class _Repo70:
            def load_managed_doc_rows(self, path_prefix: object = None) -> tuple[tuple[object, ...], int]:
                _ = path_prefix
                return (rows, 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "3"}

            def stamp_docs_check_gen(self, _gen: int) -> None:
                return

        out = checker_mod.run_docs_check(_EmptyCtx(), _Repo70(), strict=False, stamp_watermark=False)
        self.assertEqual(out.checked_managed_count, 70)
        self.assertEqual(out.error_count, 0)
        self.assertEqual(
            [(ev.phase, ev.completed, ev.total, ev.message) for ev in events],
            [
                ("docs_check", 0, 70, "Checked 0/70 managed docs"),
                ("docs_check", 32, 70, "Checked 32/70 managed docs"),
                ("docs_check", 64, 70, "Checked 64/70 managed docs"),
                ("docs_check", 70, 70, "Checked 70/70 managed docs"),
            ],
        )

    def test_frontmatter_retires_target_and_accepts_extra_project_keys(self) -> None:
        import importlib
        from types import ModuleType

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        fm_mod = importlib.import_module(f"{pkg_name}.knowledge_db.governance.frontmatter")

        # Extra project key (namespace) without retired target passes D1 with 0 errors
        ns_doc = (
            "---\n"
            'namespace: "YsLib.UITK"\n'
            'doc_type: "spec"\n'
            'status: "active"\n'
            'owner: "ui-team"\n'
            "---\n# UITK Spec\n"
        )
        res_ns = fm_mod.classify_markdown_document(
            "docs/uitk_spec.md", ns_doc, (), allowed_doc_types=frozenset({"spec", "readme"})
        )
        self.assertIsNotNone(res_ns.managed)
        self.assertIsNone(res_ns.unmanaged)
        self.assertEqual(json.loads(res_ns.managed.header_issues_json), [])  # type: ignore[union-attr]

        # Retired 'target' alone is no longer a managed signature key -> unmanaged ('other')
        target_only = '---\ntarget: "LegacyOnly"\n---\n# Legacy Note\n'
        res_legacy = fm_mod.classify_markdown_document(
            "docs/legacy.md", target_only, (), allowed_doc_types=frozenset({"readme"})
        )
        self.assertIsNone(res_legacy.managed)
        self.assertIsNotNone(res_legacy.unmanaged)
        self.assertEqual(res_legacy.unmanaged.frontmatter_kind, "other")  # type: ignore[union-attr]

        # Missing doc_type & status with source_paths triggers D1 without mentioning target
        partial_doc = '---\nsource_paths:\n  - "src/a.py"\n---\n# Draft\n'
        res_partial = fm_mod.classify_markdown_document(
            "docs/draft.md", partial_doc, (), allowed_doc_types=frozenset({"readme"})
        )
        self.assertIsNotNone(res_partial.managed)
        issues = json.loads(res_partial.managed.header_issues_json)  # type: ignore[union-attr]
        self.assertEqual(len(issues), 1)
        self.assertIn("doc_type, status", issues[0])
        self.assertNotIn("target", issues[0])

    def test_d4_skips_filenames_and_catches_real_stale_member(self) -> None:
        import importlib
        from types import ModuleType
        from core.surface.sdk import TaskOutcome
        from yscb.ast.sdk import (
            AST_QUERY_NODES_REF,
            AST_TRAVERSE_EDGES_REF,
            QueryNodesOutput,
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
        nodes_by_file: dict[str, tuple[SymbolNode, ...]] = {
            "src/DagSolver.cs": (
                SymbolNode("src/DagSolver.cs::DagSolver", "DagSolver", (), "DagSolver", "class", "csharp", sp),
            ),
            "src/AssetManagerModule.cs": (
                SymbolNode(
                    "src/AssetManagerModule.cs::AssetManagerModule",
                    "AssetManagerModule", (), "AssetManagerModule", "class", "csharp", sp,
                ),
            ),
            "src/engine.py": (
                SymbolNode("src/engine.py::KnowledgeEngine", "KnowledgeEngine", (), "KnowledgeEngine", "class", "python", sp),
                SymbolNode(
                    "src/engine.py::KnowledgeEngine.search_hybrid",
                    "search_hybrid", ("KnowledgeEngine",), "KnowledgeEngine.search_hybrid", "method", "python", sp,
                ),
            ),
        }
        refs = [
            {"target_expr": "DagSolver.cs", "line": 10, "snippet": "`DagSolver.cs`"},
            {"target_expr": "AssetManagerModule.DirtySave.cs", "line": 11, "snippet": "`AssetManagerModule.DirtySave.cs`"},
            {"target_expr": "README.md", "line": 12, "snippet": "`README.md`"},
            {"target_expr": "src/DagSolver.cs", "line": 13, "snippet": "`src/DagSolver.cs`"},
            {"target_expr": "KnowledgeEngine.search_hybrid", "line": 14, "snippet": "`KnowledgeEngine.search_hybrid`"},
            {"target_expr": "KnowledgeEngine.nonexistent_method", "line": 15, "snippet": "`KnowledgeEngine.nonexistent_method`"},
            {"target_expr": "KnowledgeEngine.Log", "line": 16, "snippet": "`KnowledgeEngine.Log`"},
        ]
        row = models_mod.ManagedDocRow(
            file_path="docs/architecture.md",
            doc_type="topic",
            status="active",
            source_paths_json=json.dumps(["src/DagSolver.cs", "src/AssetManagerModule.cs", "src/engine.py"]),
            related_docs_json="[]",
            last_updated="2026-12-22",
            header_issues_json="[]",
            doc_refs_json=json.dumps(refs),
            content_hash="h_d4",
        )
        traversed_seeds: list[tuple[str, ...]] = []

        class _FakeStat:
            is_dir = False

        class _FakeVfs:
            def exists(self, uri: str) -> bool:
                return uri in {"project://src/DagSolver.cs", "project://src/AssetManagerModule.cs", "project://src/engine.py"}

            def stat(self, _uri: str) -> _FakeStat:
                return _FakeStat()

        class _FakeCtx:
            vfs = _FakeVfs()

            def report_progress(self, _progress: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    out_nodes = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(
                        ok=True,
                        value=QueryNodesOutput(
                            ast_generation=9, is_stale=False, pending_dirty_files=0,
                            total_matched=len(out_nodes), nodes=out_nodes,
                        ),
                    )
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    traversed_seeds.append(seeds)
                    return TaskOutcome(
                        ok=True,
                        value=TraverseEdgesOutput(
                            ast_generation=9, is_stale=False, pending_dirty_files=0,
                            resolution_status=ResolutionStatus.RESOLVED,
                            seed_nodes=(), layers=(), edges=(),
                        ),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _FakeRepo:
            def load_managed_doc_rows(self, path_prefix: object = None) -> tuple[tuple[object, ...], int]:
                _ = path_prefix
                return ((row,), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "9"}

            def stamp_docs_check_gen(self, _gen: int) -> None:
                return

        out = checker_mod.run_docs_check(_FakeCtx(), _FakeRepo(), strict=False, stamp_watermark=False)
        self.assertEqual(out.error_count, 0)
        self.assertEqual(out.warn_count, 2)
        warn_msgs = [i.message for i in out.issues]
        self.assertTrue(any("nonexistent_method" in m for m in warn_msgs))
        self.assertTrue(any("'Log'" in m for m in warn_msgs))
        self.assertEqual(out.issues[0].category.value, DocCheckCategory.D4_STALE_MEMBER_REF.value)
        self.assertIn("nonexistent_method", out.issues[0].message)
        # Prewarm must NOT waste traverse RPCs on DagSolver / AssetManagerModule filenames
        self.assertEqual(traversed_seeds, [("src/engine.py::KnowledgeEngine",)])

    def test_demand_driven_prewarm_skips_unreferenced_dir_siblings_and_catches_d4(self) -> None:
        import importlib
        from types import ModuleType
        from core.surface.sdk import TaskOutcome
        from yscb.ast.sdk import (
            AST_QUERY_NODES_REF,
            AST_TRAVERSE_EDGES_REF,
            QueryNodesOutput,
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
        used_fp = "src/uitk/Button.cs"
        stale_fp = "src/uitk/Panel.cs"
        unused_fps = tuple(f"src/uitk/Unused{i}.cs" for i in range(40))
        nodes_by_file: dict[str, tuple[SymbolNode, ...]] = {
            used_fp: (
                SymbolNode(f"{used_fp}::Button", "Button", (), "YsLib.Button", "class", "csharp", sp),
                SymbolNode(f"{used_fp}::Button.Click", "Click", ("Button",), "YsLib.Button.Click", "method", "csharp", sp),
            ),
            stale_fp: (
                SymbolNode(f"{stale_fp}::Panel", "Panel", (), "YsLib.Panel", "class", "csharp", sp),
            ),
        }
        sql_index: dict[str, tuple[tuple[str, str, str, str], ...]] = {
            used_fp: (
                (f"{used_fp}::Button", "Button", "YsLib.Button", "class"),
                (f"{used_fp}::Button.Click", "Click", "YsLib.Button.Click", "method"),
            ),
            stale_fp: ((f"{stale_fp}::Panel", "Panel", "YsLib.Panel", "class"),),
            **{fp: ((f"{fp}::Unused{i}", f"Unused{i}", f"YsLib.Unused{i}", "class"),) for i, fp in enumerate(unused_fps)},
        }
        row = models_mod.ManagedDocRow(
            file_path="docs/uitk/README.md",
            doc_type="readme",
            status="active",
            source_paths_json=json.dumps(["src/uitk"]),
            related_docs_json="[]",
            last_updated="2026-12-23",
            header_issues_json="[]",
            doc_refs_json=json.dumps(
                [
                    {"target_expr": "Button.Click", "line": 4, "snippet": "`Button.Click`"},
                    {"target_expr": "Panel.RemovedMethod", "line": 9, "snippet": "`Panel.RemovedMethod`"},
                ]
            ),
            content_hash="h_uitk",
        )
        queried_files: list[str] = []
        traversed_seeds: list[str] = []

        class _DirStat:
            is_dir = True

        class _FakeVfs:
            def exists(self, uri: str) -> bool:
                return uri == "project://src/uitk"

            def stat(self, _uri: str) -> _DirStat:
                return _DirStat()

            def iter_entries(self, _uri: str, recursive: bool = True) -> tuple[object, ...]:
                raise AssertionError("Demand-driven SQLite path must not walk directory entries")

        class _FakeCtx:
            vfs = _FakeVfs()

            def report_progress(self, _progress: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    queried_files.extend(files)
                    out_nodes = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(
                        ok=True,
                        value=QueryNodesOutput(
                            ast_generation=11, is_stale=False, pending_dirty_files=0,
                            total_matched=len(out_nodes), nodes=out_nodes,
                        ),
                    )
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    traversed_seeds.extend(seeds)
                    return TaskOutcome(
                        ok=True,
                        value=TraverseEdgesOutput(
                            ast_generation=11, is_stale=False, pending_dirty_files=0,
                            resolution_status=ResolutionStatus.RESOLVED,
                            seed_nodes=(), layers=(), edges=(),
                        ),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _SqlFakeRepo:
            def load_managed_doc_rows(self, path_prefix: object = None) -> tuple[tuple[object, ...], int]:
                _ = path_prefix
                return ((row,), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "11"}

            def stamp_docs_check_gen(self, _gen: int) -> None:
                return

            def list_indexed_files(self) -> frozenset[str]:
                return frozenset(sql_index.keys())

            def find_type_files_by_names(self, names: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
                mapping = {"Button": (used_fp,), "Panel": (stale_fp,)}
                return {n: mapping[n] for n in names if n in mapping}

            def load_file_symbol_index(
                self, file_paths: tuple[str, ...] | list[str]
            ) -> dict[str, tuple[tuple[str, str, str, str], ...]]:
                return {fp: sql_index.get(fp, ()) for fp in file_paths}

        out = checker_mod.run_docs_check(_FakeCtx(), _SqlFakeRepo(), strict=False, stamp_watermark=False)
        # Direct SQLite hit Button.Click skips both AST query & traverse; 40 Unused*.cs are never queried!
        self.assertEqual(queried_files, [stale_fp])
        self.assertEqual(traversed_seeds, [f"{stale_fp}::Panel"])
        self.assertEqual(out.error_count, 0)
        self.assertEqual(out.warn_count, 1)
        self.assertEqual(out.issues[0].category.value, DocCheckCategory.D4_STALE_MEMBER_REF.value)
        self.assertIn("RemovedMethod", out.issues[0].message)

    def test_float16_vector_codec_and_schema_v2_to_v3_migration(self) -> None:
        from collections.abc import Iterator, Sequence
        from contextlib import contextmanager
        import importlib
        import sqlite3
        from types import ModuleType
        from core.surface.sdk.advanced import SnapshotGen

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        schema_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.schema")
        models_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.models")
        repo_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.repository")
        emb_mod = importlib.import_module(f"{pkg_name}.knowledge_db.embedding.service")

        # 1. float16 packing via EmbeddingService.embed_texts + mixed float16/float32 decoding & cosine parity
        class _TwoVecEmbedder:
            def embed(self, docs: Sequence[str]) -> list[list[float]]:
                return [[0.6, 0.8, 0.0, 0.0] if i % 2 == 0 else [0.0, 0.0, 0.8, 0.6] for i, _ in enumerate(docs)]

        svc = emb_mod.EmbeddingService(None, model_name="m_f16", custom_embedder=_TwoVecEmbedder())  # type: ignore[arg-type]
        packed = svc.embed_texts(("alpha", "beta"))
        self.assertEqual(len(packed), 2)
        self.assertEqual(packed[0][0], 4)
        self.assertEqual(len(packed[0][1]), 4 * 2)  # float16 = 2 bytes/elem

        legacy_f32_blob = models_mod.encode_float32_blob((0.6, 0.8, 0.0, 0.0))
        self.assertEqual(len(legacy_f32_blob), 4 * 4)
        self.assertEqual(len(models_mod.decode_vector_blob(packed[0][1], 4)), 4)
        self.assertEqual(len(models_mod.decode_vector_blob(legacy_f32_blob, 4)), 4)

        q = (0.6, 0.8, 0.0, 0.0)
        mat_mixed = emb_mod.build_normalized_matrix((packed[0][1], legacy_f32_blob, packed[1][1]), 4)
        ranked = emb_mod.rank_normalized_matrix(q, ("s_f16", "s_f32", "s_ortho"), mat_mixed, top_k=3)
        score_map = dict(ranked)
        self.assertAlmostEqual(score_map["s_f16"], 1.0, delta=1e-3)
        self.assertAlmostEqual(score_map["s_f32"], 1.0, delta=1e-5)
        self.assertAlmostEqual(score_map["s_ortho"], 0.0, delta=1e-3)
        batch_cos = dict(
            emb_mod.cosine_similarity_batch(
                q, (("s_f16", 4, packed[0][1]), ("s_f32", 4, legacy_f32_blob), ("s_ortho", 4, packed[1][1]))
            )
        )
        self.assertAlmostEqual(batch_cos["s_f16"], batch_cos["s_f32"], delta=1e-3)

        # 2. Schema v2 -> v3 migration preserves postings via integer sym_rowid & drops managed_docs.target
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE _yscb_watermarks (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for mig in schema_mod.KDB_SCHEMA_MIGRATIONS[:2]:
            for stmt in mig.sql_statements:
                conn.execute(stmt)
        conn.execute(
            "INSERT INTO symbols (symbol_id, file_path, name, fqn, kind, language, start_line, end_line, "
            "signature, members_text, docstring, len_name, len_sig, len_members, len_doc, text_hash, file_ext) "
            "VALUES ('src/a.py::Foo', 'src/a.py', 'Foo', 'Foo', 'class', 'python', 1, 5, 'class Foo', '', '', 1, 2, 0, 0, 'h1', 'py')"
        )
        conn.execute(
            "INSERT INTO symbols (symbol_id, file_path, name, fqn, kind, language, start_line, end_line, "
            "signature, members_text, docstring, len_name, len_sig, len_members, len_doc, text_hash, file_ext) "
            "VALUES ('src/b.py::Bar', 'src/b.py', 'Bar', 'Bar', 'class', 'python', 1, 5, 'class Bar', '', '', 1, 2, 0, 0, 'h2', 'py')"
        )
        conn.execute("INSERT INTO file_spaces (file_path, space_id) VALUES ('src/a.py', 'project/code')")
        conn.execute("INSERT INTO file_spaces (file_path, space_id) VALUES ('src/b.py', 'project/code')")
        conn.execute(
            "INSERT INTO postings (term, symbol_id, f_name, f_sig, f_members, f_doc) "
            "VALUES ('foo', 'src/a.py::Foo', 1, 1, 0, 0)"
        )
        conn.execute(
            "INSERT INTO postings (term, symbol_id, f_name, f_sig, f_members, f_doc) "
            "VALUES ('bar', 'src/b.py::Bar', 1, 1, 0, 0)"
        )
        conn.execute(
            "INSERT INTO managed_docs (file_path, target, doc_type, status, source_paths_json, related_docs_json, "
            "last_updated, header_issues_json, doc_refs_json, content_hash) "
            "VALUES ('docs/a.md', 'LegacyTarget', 'topic', 'active', '[]', '[]', '2026-12-22', '[]', '[]', 'hm1')"
        )
        conn.execute("INSERT INTO file_spaces (file_path, space_id) VALUES ('docs/a.md', 'project/docs')")
        conn.commit()

        # Apply v3 migration
        for stmt in schema_mod.KDB_SCHEMA_MIGRATIONS[2].sql_statements:
            conn.execute(stmt)
        conn.commit()

        post_cols = [r[1] for r in conn.execute("PRAGMA table_info(postings)").fetchall()]
        self.assertIn("sym_rowid", post_cols)
        self.assertNotIn("symbol_id", post_cols)
        mdoc_cols = [r[1] for r in conn.execute("PRAGMA table_info(managed_docs)").fetchall()]
        self.assertNotIn("target", mdoc_cols)

        class _MemTx:
            def execute(self, sql: str, params: Sequence[object] = ()) -> int:
                return conn.execute(sql, tuple(params)).rowcount

            def executemany(self, sql: str, param_seq: Sequence[Sequence[object]]) -> int:
                return conn.executemany(sql, [tuple(p) for p in param_seq]).rowcount

            def query_one(self, sql: str, params: Sequence[object] = ()) -> object:
                return conn.execute(sql, tuple(params)).fetchone()

            def query_all(self, sql: str, params: Sequence[object] = ()) -> list[object]:
                return conn.execute(sql, tuple(params)).fetchall()

            def set_watermark(self, key: str, value: str) -> None:
                conn.execute("INSERT OR REPLACE INTO _yscb_watermarks(key, value) VALUES (?, ?)", (key, value))

            def delete_watermark(self, key: str) -> None:
                conn.execute("DELETE FROM _yscb_watermarks WHERE key = ?", (key,))

            def get_watermark(self, key: str) -> str | None:
                row_w = conn.execute("SELECT value FROM _yscb_watermarks WHERE key = ?", (key,)).fetchone()
                return str(row_w[0]) if row_w is not None else None

            def list_watermarks(self) -> dict[str, str]:
                return {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM _yscb_watermarks").fetchall()}

            def mark_generation_bumped(self) -> SnapshotGen:
                return SnapshotGen(1)

        class _MemDb:
            def committed_gen(self) -> SnapshotGen:
                return SnapshotGen(1)

            @contextmanager
            def read_snapshot(self) -> Iterator[_MemTx]:
                yield _MemTx()

            @contextmanager
            def write_transaction(self) -> Iterator[_MemTx]:
                yield _MemTx()
                conn.commit()

        repo = repo_mod.KdbRepository(_MemDb())  # type: ignore[arg-type]
        cands, dfs, _ = repo.query_bm25_inputs(terms=("foo",))
        self.assertEqual(tuple(c.symbol_id for c in cands), ("src/a.py::Foo",))
        self.assertEqual(dfs["foo"], 1)
        managed_recs, _ = repo.list_docs(scope="managed")
        self.assertEqual(len(managed_recs), 1)
        self.assertEqual((managed_recs[0].file_path, managed_recs[0].doc_type, managed_recs[0].status), ("docs/a.md", "topic", "active"))
        # Incremental file delete purges postings cleanly via sym_rowid, and VACUUM preserves surviving sym_rowid mapping
        repo.apply_stage1_delta(deltas=(), deleted_files=("src/a.py",), active_model="m_f16", watermarks={})
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0], 1)
        conn.execute("VACUUM")
        bar_cands, bar_dfs, _ = repo.query_bm25_inputs(terms=("bar",))
        self.assertEqual(tuple(c.symbol_id for c in bar_cands), ("src/b.py::Bar",))
        self.assertEqual(bar_dfs["bar"], 1)

    def test_gate_sync_docs_passed_reverify_fast_pass_on_plans_only_and_rechecks_on_doc_edit(self) -> None:
        import importlib
        from types import ModuleType
        from unittest.mock import patch
        from core.surface.sdk import SemanticUri, SpaceDiffBatch, SpaceId, SpaceSpec, SpaceStatusSnapshot
        from core.surface.sdk.advanced import SnapshotGen

        kdb_root = Path(__file__).resolve().parent.parent
        pkg_name = "_kdb_gov_unit_pkg"
        if pkg_name not in sys.modules:
            pkg = ModuleType(pkg_name)
            pkg.__path__ = [str(kdb_root)]
            sys.modules[pkg_name] = pkg
        entry_mod = importlib.import_module(f"{pkg_name}.module_entry")
        schema_mod = importlib.import_module(f"{pkg_name}.knowledge_db.store.schema")
        cfg_mod = importlib.import_module(f"{pkg_name}.knowledge_db.config")
        dto_mod = importlib.import_module(f"{pkg_name}.knowledge_db.entry_dtos")
        sdk_mod = importlib.import_module(f"{pkg_name}.sdk")

        docs_gen = 1
        docs_merkle = "m-docs-1"
        src_gen = 2
        src_merkle = "m-src-2"
        plans_gen = 1
        wms: dict[str, str] = {
            schema_mod.WM_ACKED_AST_GEN: "10",
            schema_mod.WM_LAST_DOCS_CHECK_GEN: "0",
            schema_mod.WM_LAST_DOCS_CHECK_SIG: "",
            schema_mod.space_gen_watermark_key("/docs"): "1",
            schema_mod.space_gen_watermark_key("project/src"): "2",
            schema_mod.space_gen_watermark_key("/plans"): "1",
        }
        sync_calls = 0
        docs_check_calls = 0

        class _FakeRepo:
            def read_watermarks(self) -> dict[str, str]:
                return dict(wms)

            def list_managed_doc_spaces(self) -> frozenset[str]:
                return frozenset({"/docs"})

            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)

            def stamp_docs_check_gen(self, ast_gen: int, *, spaces_sig: str | None = None) -> None:
                wms[schema_mod.WM_LAST_DOCS_CHECK_GEN] = str(ast_gen)
                if ast_gen <= 0:
                    wms[schema_mod.WM_LAST_DOCS_CHECK_SIG] = ""
                elif spaces_sig is not None:
                    wms[schema_mod.WM_LAST_DOCS_CHECK_SIG] = spaces_sig

        class _FakeSpaces:
            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return (
                    SpaceSpec(space_id=SpaceId.parse("agents-workflow/docs"), entries=(SemanticUri.parse("project://docs"),)),
                    SpaceSpec(space_id=SpaceId.parse("agents-workflow/plans"), entries=(SemanticUri.parse("project://plans"),)),
                    SpaceSpec(space_id=SpaceId.parse("project/src"), entries=(SemanticUri.parse("project://src"),)),
                )

            def status(self, space_id: str) -> SpaceStatusSnapshot:
                g = docs_gen if space_id == "/docs" else (src_gen if space_id == "project/src" else plans_gen)
                mr = docs_merkle if space_id == "/docs" else (src_merkle if space_id == "project/src" else "m-plans")
                return SpaceStatusSnapshot(
                    space_id=SpaceId.parse(space_id),
                    generation=SnapshotGen(g),
                    config_hash="cfg",
                    merkle_root=mr,
                    file_count=1,
                )

            def scan(self, space_id: str) -> tuple[SpaceDiffBatch, ...]:
                g = docs_gen if space_id == "/docs" else (src_gen if space_id == "project/src" else plans_gen)
                mr = docs_merkle if space_id == "/docs" else (src_merkle if space_id == "project/src" else "m-plans")
                return (
                    SpaceDiffBatch(
                        space_id=SpaceId.parse(space_id),
                        from_gen=SnapshotGen(g),
                        to_gen=SnapshotGen(g),
                        config_hash="cfg",
                        merkle_root=mr,
                        added=(),
                        modified=(),
                        deleted=(),
                    ),
                )

        class _FakeAgg:
            def has_point(self, name: str) -> bool:
                return name in ("space_weights", "doc_types")

            def decode_point(self, name: str, _tp: object) -> object:
                if name == "space_weights":
                    return {"/docs": 1.2, "project/src": 1.0, "/plans": 0.4}
                return ("readme", "topic")

        class _FakeCtx:
            spaces = _FakeSpaces()
            vfs = None

            def load_config(self, _cls: object) -> object:
                return cfg_mod.KnowledgeDBConfig(enable_vector_search=False)

            def load_contributes(self) -> object:
                return _FakeAgg()

        mod = entry_mod.KnowledgeDbModule()
        mod._repo = _FakeRepo()  # type: ignore[assignment]

        def _fake_sync(*_a: object, **_kw: object) -> None:
            nonlocal sync_calls
            sync_calls += 1
            wms[schema_mod.space_gen_watermark_key("/docs")] = str(docs_gen)
            wms[schema_mod.space_gen_watermark_key("project/src")] = str(src_gen)
            wms[schema_mod.space_gen_watermark_key("/plans")] = str(plans_gen)

        docs_check_errors: list[object] = []

        def _fake_docs_check(*_a: object, **_kw: object) -> object:
            nonlocal docs_check_calls
            docs_check_calls += 1
            if docs_check_errors:
                return sdk_mod.DocsCheckOutput(
                    ast_generation=10,
                    checked_managed_count=172,
                    unmanaged_count=0,
                    error_count=len(docs_check_errors),
                    warn_count=0,
                    watermark_stamped=False,
                    issues=tuple(docs_check_errors),
                )
            wms[schema_mod.WM_LAST_DOCS_CHECK_GEN] = "10"
            return sdk_mod.DocsCheckOutput(
                ast_generation=10,
                checked_managed_count=172,
                unmanaged_count=0,
                error_count=0,
                warn_count=0,
                watermark_stamped=True,
                issues=(),
            )

        def _make_req(state: str, prior_state: str, summary: str = "") -> object:
            return dto_mod.AwPlanGateRequest(
                plan_dir="project://plans/demo",
                instance_id="kdb.sync-docs",
                step_id="kdb.sync-docs",
                param=None,
                outputs=(),
                ledger_steps=(dto_mod.AwLedgerStepSnapshot(instance_id="kdb.sync-docs", step_id="kdb.sync-docs", state=state, summary=summary),),
                prior_state=prior_state,
            )

        with (
            patch.object(entry_mod, "sync_workspace", side_effect=_fake_sync),
            patch.object(entry_mod, "run_docs_check", side_effect=_fake_docs_check),
            patch.object(entry_mod, "_find_plan_affected_managed_docs", return_value=("docs/README.md",)),
        ):
            # 1) Fresh entry (prior_state='pending'): breakpoint briefing (NOT_STARTED), skips heavy docs_check, lists affected docs
            r0 = mod.gate_sync_docs(_make_req("active", "pending"), _FakeCtx())
            self.assertEqual(r0.status, "NOT_STARTED")
            self.assertEqual((sync_calls, docs_check_calls), (1, 0))
            self.assertEqual(len(r0.issues), 1)
            self.assertEqual(r0.issues[0].category, "DOCS_SYNC_CHECKPOINT")
            self.assertEqual(r0.issues[0].severity, "INFO")
            self.assertIn("docs/README.md", r0.issues[0].message)

            # 2) Active check (prior_state='active') with broken link -> FAIL
            docs_check_errors.append(
                sdk_mod.DocValidationIssue(
                    file_path="docs/README.md",
                    line=3,
                    category=sdk_mod.DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                    severity=sdk_mod.DocIssueSeverity.ERROR,
                    message="broken link",
                    fix_hint="fix link",
                )
            )
            r_err = mod.gate_sync_docs(_make_req("active", "active"), _FakeCtx())
            self.assertEqual(r_err.status, "FAIL")
            self.assertEqual((sync_calls, docs_check_calls), (2, 1))

            # 3) Active check after fixing link -> PASS directly (without re-emitting entry affected_docs hint) & stamps non-plan sig
            docs_check_errors.clear()
            r1 = mod.gate_sync_docs(_make_req("active", "active"), _FakeCtx())
            self.assertEqual(r1.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (3, 2))
            self.assertNotIn("受波及託管文檔候選", r1.summary or "")
            self.assertTrue(wms[schema_mod.WM_LAST_DOCS_CHECK_SIG])

            # 4) Anti-tamper re-verify (passed) after ONLY /plans changed -> fast-pass with 0 sync / 0 docs_check!
            plans_gen = 99
            r2 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r2.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (3, 2))
            self.assertEqual(r2.summary, r1.summary)

            # 5) Anti-tamper re-verify (passed) after /docs changed -> rechecks links directly (no NOT_STARTED!)
            docs_merkle = "m-docs-edited-gen1"
            r3 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r3.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (4, 3))

            # 6) Anti-tamper re-verify (passed) after /docs gen bumps -> triggers real re-check!
            docs_gen = 2
            docs_merkle = "m-docs-2"
            r4 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r4.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (5, 4))


class TestKdbCompiledContractsAndScenariosE2E(WorkspaceTestFixture):
    """End-to-end verification of compiled 13 CLI tasks, S01-S06 scenarios, and zero-deadlock sync_docs."""

    @e2e_test
    @test_timeout(120_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_compiled_tasks_index_and_s01_s04_s05_e2e(self) -> None:
        idx_path = self.sandbox.yscb_root / ".modules" / "knowledge-db" / "tasks.index.json"
        self.assertTrue(idx_path.is_file(), f"Missing tasks.index.json: {idx_path}")
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        cmd_paths: set[tuple[str, ...]] = set()
        bg_ok = False
        bg_exec_ok = False
        for t in idx_data.get("tasks", []):
            cp = t.get("command_path")
            if isinstance(cp, list) and cp:
                cmd_paths.add(tuple(str(x) for x in cp))
            if t.get("task_id") == "knowledge-db.bg_sync":
                subs = t.get("subscriptions", [])
                bg_ok = any(s.get("background_only") is True for s in subs)
                self.assertIsNone(t.get("resource_key"))
                self.assertEqual(t.get("concurrency_mode"), "parallel")
            if t.get("task_id") == "knowledge-db.bg_sync_exec":
                bg_exec_ok = True
                self.assertEqual(t.get("resource_key"), "kdb:db")
                self.assertEqual(t.get("concurrency_mode"), "serialize")
        for expected_cp in _EXPECTED_CLI_SUBCOMMANDS:
            self.assertIn(expected_cp, cmd_paths, f"Missing CLI command path {expected_cp}")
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
        _write_json(
            yscb_root / "config" / "ast" / "contribute.json",
            {"spaces": ["project/code", "project/docs"]},
        )
        _write_json(
            yscb_root / "config" / "knowledge-db" / "contribute.json",
            {"space_weights": {"project/code": 1.0, "project/docs": 1.2}},
        )

        _write_text(
            proj_root / "src" / "base.py",
            "class BaseEngine:\n    def inherited_ok(self) -> int:\n        return 1\n",
        )
        _write_text(
            proj_root / "src" / "engine.py",
            (
                "from .base import BaseEngine\n\n"
                "class KnowledgeEngine(BaseEngine):\n"
                '    """Core hybrid search and scheme isolation engine."""\n'
                "    def search_hybrid(self, query: str) -> list[str]:\n"
                "        return [query]\n"
            ),
        )
        _write_text(
            proj_root / "src" / "ephemeral.py",
            "def vanish_later() -> int:\n    return 42\n",
        )
        _write_text(
            proj_root / "docs" / "SKILL.md",
            "---\nname: sample-skill\ndescription: demo\n---\n# Sample Skill\nBody\n",
        )
        _write_text(proj_root / "docs" / "TODO.md", "# Backlog\n- item 1\n")
        bom_crlf = '\ufeff---\r\nsource_paths:\r\n  - "src/engine.py"\r\n---\r\n# Broken Header\r\n'
        (proj_root / "docs" / "broken_draft.md").write_bytes(bom_crlf.encode("utf-8"))
        _write_text(
            proj_root / "docs" / "guide.md",
            "# Retrieval Guide\n\n## Valid Heading\nDetails here.\n",
        )
        _write_text(
            proj_root / "src" / "pkg" / "a.py",
            "class UniqueDirType:\n    def ok_method(self) -> None:\n        pass\n\nclass DupBox:\n    pass\n",
        )
        _write_text(
            proj_root / "src" / "pkg" / "b.py",
            "class DupBox:\n    pass\n",
        )
        _write_text(
            proj_root / "docs" / "deprecated_old.md",
            (
                "---\n"
                'doc_type: "topic" # inline comment allowed\n'
                'status: "deprecated" # skips D2-D4\n'
                "source_paths:\n"
                '  - "src/does_not_exist_anymore.py"\n'
                "---\n# Deprecated Doc\n"
            ),
        )
        _write_text(
            proj_root / "docs" / "README.md",
            (
                "---\n"
                'doc_type: "readme" # template inline comment\n'
                'status: "active"\n'
                "source_paths:\n"
                '  - "src/engine.py"\n'
                '  - "src/engine.py#MissingAnchorSym"\n'
                '  - "src/pkg"\n'
                '  - "src/deleted_legacy.py"\n'
                "related_docs:\n"
                '  - "./guide.md#valid-heading"\n'
                'last_updated: "2026-12-22"\n'
                "---\n"
                "# Knowledge-DB Overview\n\n"
                "External example `PIDController.step`, ambiguous `DupBox.ghost`, and stdlib `os.cpu_count()` must not warn.\n"
                "Valid dir type `UniqueDirType.ok_method` and inherited `KnowledgeEngine.inherited_ok` must not warn.\n"
                "Removed `KnowledgeEngine.callers` and `UniqueDirType.removed_fn` must emit D4_STALE_MEMBER_REF.\n"
                "Broken anchor [bad](./guide.md#missing-anchor) and [abs](file:///tmp/x.md) must emit D3.\n"
            ),
        )

        with self.client() as cli:
            idx_progress: list[ProgressEvent] = []
            idx_out = assert_outcome_ok(
                self,
                cli.call(KDB_INDEX_REF, KdbIndexInput(), on_progress=idx_progress.append),
            )
            self.assertGreaterEqual(idx_out.total_symbols, 4)
            self.assertEqual(idx_out.managed_docs, 3)
            self.assertEqual(idx_out.unmanaged_docs, 3)
            self.assertIn(
                ProgressEvent(phase="sync_stage1", completed=0, total=0, message="Preparing Stage 1 lexical & symbol sync..."),
                idx_progress,
            )
            s1_file_events = [ev for ev in idx_progress if ev.phase == "sync_stage1" and ev.total > 0]
            self.assertTrue(s1_file_events, "Expected Stage 1 file sync ProgressEvents")
            self.assertEqual(s1_file_events[-1].completed, s1_file_events[-1].total)
            self.assertIn("Stage 1 synced", s1_file_events[-1].message)

            # S02: enable_vector_search=True without downloaded model -> [GUARD] in SearchOutput + degraded BM25
            s_out = assert_outcome_ok(
                self,
                cli.call(KDB_SEARCH_REF, SearchInput(query=("search_hybrid",), preview=True, max_snippet_lines=8)),
            )
            self.assertEqual(s_out.retrieval_mode, "lexical_bm25_degraded")
            self.assertIn("[GUARD]", s_out.guard_notice)
            self.assertTrue(s_out.render_text().startswith("[GUARD]"))
            self.assertGreaterEqual(s_out.total, 1)
            self.assertEqual(s_out.results[0].file_path, "src/engine.py")

            # S04: Lexicon add/means/bidirectional 0ms search & DN-12 rejection
            dn_res = cli.call(
                TaskRef(TaskId("knowledge-db.lexicon_add"), dict, dict),
                {"term": "DN-12", "definition": "forbidden"},
            )
            assert_outcome_error(self, dn_res, ErrorCode.BUSINESS_FAILURE)

            assert_outcome_ok(
                self,
                cli.call(
                    TaskRef(TaskId("knowledge-db.lexicon_add"), dict, dict),
                    {
                        "term": "DFSQueueSwap",
                        "definition": "Double buffer queue swap",
                        "synonyms": "雙緩衝凍結交換,double_buffer_swap",
                        "related": "search_hybrid",
                    },
                ),
            )
            m_out = assert_outcome_ok(self, cli.call(KDB_MEANS_REF, MeansInput(term="雙緩衝凍結交換")))
            self.assertEqual(m_out.exact_matches[0].term, "DFSQueueSwap")

            exp_search = assert_outcome_ok(
                self,
                cli.call(KDB_SEARCH_REF, SearchInput(query=("雙緩衝凍結交換",), lexical_only=True)),
            )
            self.assertGreaterEqual(exp_search.total, 1)
            self.assertEqual(exp_search.results[0].file_path, "src/engine.py")

            # S05: Dual-table list & D1-D4 zero-false-positive check (incl. dir source_paths, --strict & deprecated)
            dlist = assert_outcome_ok(self, cli.call(KDB_DOCS_LIST_REF, DocsListInput()))
            managed_fps = {d.file_path for d in dlist.managed}
            unmanaged_fps = {d.file_path for d in dlist.unmanaged}
            self.assertEqual(managed_fps, {"docs/README.md", "docs/broken_draft.md", "docs/deprecated_old.md"})
            self.assertEqual(unmanaged_fps, {"docs/SKILL.md", "docs/TODO.md", "docs/guide.md"})

            docs_progress: list[ProgressEvent] = []
            dchk = assert_outcome_ok(
                self,
                cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput(), on_progress=docs_progress.append),
            )
            self.assertIn(
                ProgressEvent(phase="docs_check", completed=0, total=3, message="Checked 0/3 managed docs"),
                docs_progress,
            )
            self.assertIn(
                ProgressEvent(phase="docs_check", completed=3, total=3, message="Checked 3/3 managed docs"),
                docs_progress,
            )
            cats = {(iss.file_path, iss.category, iss.severity) for iss in dchk.issues}
            self.assertIn(("docs/broken_draft.md", DocCheckCategory.D1_HEADER_SCHEMA, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D2_SOURCE_PATH_MISSING, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D4_BROKEN_SYMBOL_ANCHOR, DocIssueSeverity.ERROR), cats)
            self.assertIn(("docs/README.md", DocCheckCategory.D4_STALE_MEMBER_REF, DocIssueSeverity.WARN), cats)
            self.assertFalse(any(iss.file_path == "docs/deprecated_old.md" for iss in dchk.issues))
            msgs = " ".join(iss.message for iss in dchk.issues)
            self.assertNotIn("PIDController", msgs)
            self.assertNotIn("DupBox", msgs)
            self.assertNotIn("inherited_ok", msgs)
            self.assertIn("removed_fn", msgs)
            self.assertFalse(dchk.watermark_stamped)

            dchk_strict = assert_outcome_ok(self, cli.call(KDB_DOCS_CHECK_REF, DocsCheckInput(strict=True)))
            strict_d4 = [i for i in dchk_strict.issues if i.category == DocCheckCategory.D4_STALE_MEMBER_REF]
            self.assertTrue(strict_d4 and all(i.severity == DocIssueSeverity.ERROR for i in strict_d4))

            # Lexicon remove on contributes-only term 'RRF' must fail
            rm_contrib = cli.call(TaskRef(TaskId("knowledge-db.lexicon_remove"), dict, dict), {"term": "RRF"})
            assert_outcome_error(self, rm_contrib, ErrorCode.BUSINESS_FAILURE)

            # Empty-symbol file ghost purge: clear src/ephemeral.py to comments only
            _write_text(proj_root / "src" / "ephemeral.py", "# all symbols deleted\n")
            assert_outcome_ok(self, cli.call(KDB_INDEX_REF, KdbIndexInput()))
            ghost_search = assert_outcome_ok(
                self,
                cli.call(KDB_SEARCH_REF, SearchInput(query=("vanish_later",), lexical_only=True)),
            )
            self.assertEqual(ghost_search.total, 0)

        # Axiom-0: close client cleanly (WinError 32 safe!), delete storage.local/knowledge-db/, and rebuild in fresh client
        import shutil
        kdb_local_dir = yscb_root / "storage.local" / "knowledge-db"
        self.assertTrue((kdb_local_dir / "index.db").is_file(), f"Expected SQLite index.db at {kdb_local_dir}")
        shutil.rmtree(kdb_local_dir)
        self.assertFalse(kdb_local_dir.exists())

        with self.client() as cli:
            rebuilt = assert_outcome_ok(
                self,
                cli.call(KDB_SEARCH_REF, SearchInput(query=("search_hybrid",), lexical_only=True)),
            )
            self.assertGreaterEqual(rebuilt.total, 1)

            # Fix broken docs -> full docs check stamps last_docs_check_gen -> S06 gate_sync_docs lifecycle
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
                    'last_updated: "2026-12-22"\n'
                    "---\n"
                    "# Knowledge-DB Overview\n\n"
                    "Valid inherited `KnowledgeEngine.inherited_ok` and [guide](./guide.md#valid-heading).\n"
                ),
            )
            assert_outcome_ok(self, cli.call(KDB_INDEX_REF, KdbIndexInput()))

            # S06: macro_spaces_table Stage 2 expansion
            from yscb.agents_workflow.sdk import (
                LedgerStepSnapshot,
                MacroCallItem,
                MacroEvalRequest,
                MacroEvalResult,
                PlanGateRequest,
                PlanGateResult,
            )

            macro_out = assert_outcome_ok(
                self,
                cli.call(
                    TaskRef(TaskId("knowledge-db.macro_spaces_table"), MacroEvalRequest, MacroEvalResult),
                    MacroEvalRequest(
                        macro_name="kdb.spaces_table",
                        stage="stage2",
                        items=(
                            MacroCallItem(
                                call_id="c1",
                                source_uri=SemanticUri.parse("project://docs/README.md"),
                                output_uri=None,
                                line=1,
                                enclosing_region="prose",
                                active_targets=("antigravity",),
                            ),
                        ),
                    ),
                ),
            )
            table_md = macro_out.values["c1"]
            self.assertIn("`project/docs`", table_md)
            self.assertIn("`1.20`", table_md)
            self.assertIn("`project/code`", table_md)

            # S06: 2-phase gate_sync_docs (1st active = NOT_STARTED checkpoint briefing; 2nd+ = D1-D4 check; passed = O(1) fast-pass)
            plan_uri = SemanticUri.parse("project://plans/demo")
            _write_text(
                proj_root / "plans" / "demo" / "P04_implementation_plan.md",
                "# Implementation Plan\n\nModify `src/engine.py` and `src/pkg/a.py`.\n",
            )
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
                        ledger_steps=(
                            LedgerStepSnapshot(
                                instance_id="kdb.sync-docs",
                                step_id="kdb.sync-docs",
                                param=None,
                                state="active",
                            ),
                        ),
                        prior_state="pending",
                    ),
                ),
            )
            # 1st entry call (prior_state='pending') pauses cleanly at kdb.sync-docs (NOT_STARTED) listing affected managed docs
            self.assertEqual(g1.status, "NOT_STARTED")
            self.assertIsNone(g1.status_label)
            self.assertTrue(any(iss.category == "DOCS_SYNC_CHECKPOINT" and "docs/README.md" in iss.message for iss in g1.issues))

            # 2nd active call (prior_state='active') executes full D1-D4 link/anchor validity check and passes with affected docs summary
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
                        ledger_steps=(
                            LedgerStepSnapshot(
                                instance_id="kdb.sync-docs",
                                step_id="kdb.sync-docs",
                                param=None,
                                state="active",
                            ),
                        ),
                        prior_state="active",
                    ),
                ),
            )
            self.assertEqual(g2.status, "PASS")
            self.assertNotIn("受波及託管文檔候選", g2.summary or "")

            # Verify unmanaged_docs keyword relevance hint + total count when no managed docs match
            _write_text(proj_root / "docs" / "network_guide.md", "# Network Guide\nNotes on network module.\n")
            _write_text(proj_root / "src" / "network_core.py", "def connect_network() -> int:\n    return 1\n")
            plan_u_dir = proj_root / "plans" / "unmanaged_probe"
            _write_text(plan_u_dir / "P01-05_auto.md", "# Plan\nTouched `src/network_core.py`.\n")
            assert_outcome_ok(self, cli.call(KDB_INDEX_REF, KdbIndexInput()))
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
                        ledger_steps=(
                            LedgerStepSnapshot(
                                instance_id="kdb.sync-docs",
                                step_id="kdb.sync-docs",
                                param=None,
                                state="pending",
                            ),
                        ),
                        prior_state="pending",
                    ),
                ),
            )
            self.assertEqual(gu1.status, "NOT_STARTED")
            self.assertTrue(
                any(
                    iss.category == "DOCS_SYNC_CHECKPOINT"
                    and "篇未託管文檔" in iss.message
                    and "docs/network_guide.md" in iss.message
                    for iss in gu1.issues
                ),
                f"Expected unmanaged doc candidate hint in {gu1.issues}",
            )

            # Writing P07_walkthrough.md / sibling work -> passed re-verify still PASS (zero self-poisoning & no re-brief!)
            _write_text(proj_root / "plans" / "demo" / "P07_walkthrough.md", "# Walkthrough\nDone.\n")
            _write_text(proj_root / "src" / "extra.py", "def sub02_work() -> int:\n    return 2\n")
            assert_outcome_ok(self, cli.call(KDB_INDEX_REF, KdbIndexInput()))
            g3 = assert_outcome_ok(
                self,
                cli.call(
                    gate_ref,
                    PlanGateRequest(
                        plan_dir=plan_uri,
                        instance_id="kdb.sync-docs",
                        step_id="kdb.sync-docs",
                        param=None,
                        outputs=(),
                        ledger_steps=(
                            LedgerStepSnapshot(
                                instance_id="kdb.sync-docs",
                                step_id="kdb.sync-docs",
                                param=None,
                                state="passed",
                                summary=g2.summary or "",
                            ),
                        ),
                        prior_state="passed",
                    ),
                ),
            )
            self.assertEqual(g3.status, "PASS")

            # If a doc link actually breaks later -> gate catches it with FAIL and exact error issues
            _write_text(
                proj_root / "docs" / "README.md",
                (
                    "---\ndoc_type: \"readme\"\nstatus: \"active\"\n"
                    "source_paths:\n  - \"src/missing_now.py\"\n---\n# Broken\n"
                ),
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
                        ledger_steps=(
                            LedgerStepSnapshot(
                                instance_id="kdb.sync-docs",
                                step_id="kdb.sync-docs",
                                param=None,
                                state="passed",
                                summary="synced",
                            ),
                        ),
                    ),
                ),
            )
            self.assertEqual(g4.status, "FAIL")
            self.assertTrue(any(iss.category == "D2_SOURCE_PATH_MISSING" for iss in g4.issues))
            st_out = assert_outcome_ok(self, cli.call(KDB_STATUS_REF, KdbStatusInput()))
            self.assertTrue(st_out.db_exists)
