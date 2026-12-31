"""Unit tests for constitutional invariants, GFM/frontmatter, D1-D4 checker, probe cache, hooks, gate, and status."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

from core.surface.sdk import (
    ErrorCode,
    HealthCheckInput,
    ProgressEvent,
    SemanticUri,
    SpaceDiffBatch,
    SpaceId,
    SpaceSpec,
    SpaceStatusSnapshot,
    TaskOutcome,
    TaskRef,
    YscbError,
)
from core.surface.sdk.advanced import ErrorDetail, SnapshotGen, TaskId, VfsStat
from dev.testing import LogicalTestFixture
from yscb.ast.sdk import (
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
    StatusOutput,
    SymbolNode,
    TraverseEdgesOutput,
)
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocCheckHookResult,
    DocIssueSeverity,
    DocsCheckInput,
    DocsCheckOutput,
    DocValidationIssue,
    KdbStatusInput,
    KdbStatusOutput,
    ManagedDocRecord,
    SpaceCorpusStats,
)

from knowledge_db import config as cfg_mod
from knowledge_db import entry_dtos as dto_mod
from knowledge_db.governance import ast_adapter as ast_mod
from knowledge_db.governance import checker as checker_mod
from knowledge_db.governance import frontmatter as fm_mod
from knowledge_db.governance import gate as gate_mod
from knowledge_db.governance import gfm as gfm_mod
from knowledge_db.governance import hooks as hooks_mod
from knowledge_db.governance import probe_cache as probe_mod
from knowledge_db.store import models as models_mod
from knowledge_db.store import schema as schema_mod
from knowledge_db.sync import coordinator as sync_mod
from knowledge_db.sync import spaces as spaces_mod
import module_entry as entry_mod


class TestKdbConstitutionalAudit(LogicalTestFixture):
    """Static verification of pure stdlib zero-dep isolation, Axiom-0, and fallback DTO parity."""

    def test_pure_stdlib_zero_default_business_spaces_and_contributes(self) -> None:
        kdb_root = Path(__file__).resolve().parent.parent
        manifest = json.loads((kdb_root / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("pip_dependencies"), {})
        self.assertNotIn("venv_group", manifest)

        contrib_kdb = json.loads((kdb_root / "contributes" / "knowledge-db.json").read_text(encoding="utf-8"))
        self.assertEqual(contrib_kdb.get("spaces"), ["/docs"])
        self.assertEqual(contrib_kdb.get("doc_types"), [])

        contrib_core = json.loads((kdb_root / "contributes" / "core.json").read_text(encoding="utf-8"))
        self.assertIn("kdb.docs", contrib_core.get("uri_schemes", {}))
        self.assertIn("docs", contrib_core.get("spaces", {}))
        contrib_ast = json.loads((kdb_root / "contributes" / "ast.json").read_text(encoding="utf-8"))
        self.assertEqual(contrib_ast.get("spaces"), ["/docs"])

        contrib_aw = json.loads((kdb_root / "contributes" / "agents-workflow.json").read_text(encoding="utf-8"))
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
            self.assertNotIn("yscb kdb ", str(ins.get("const", "")))
        skill_md = (kdb_root / "assets" / "skills" / "manual-kdb" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: manual-kdb", skill_md)

        forbidden_re = re.compile(
            r"\b(?:SPACE_UPDATED_EVENT|pickle|os\.environ|pathlib\.Path|threading\.Lock)\b|#\s*type\s*:\s*ignore\b"
        )
        for py_file in sorted((kdb_root / "knowledge_db").rglob("*.py")) + [kdb_root / "module_entry.py", kdb_root / "sdk.py"]:
            txt = py_file.read_text(encoding="utf-8")
            self.assertIsNone(forbidden_re.search(txt), f"Forbidden symbol in {py_file.name}")

    def test_optional_agents_workflow_fallback_loadable_and_full_dto_parity(self) -> None:
        kdb_root = Path(__file__).resolve().parent.parent
        fb_mod_name = "_kdb_entry_dtos_fallback_probe"
        with patch.dict(sys.modules, {"yscb.agents_workflow": None, "yscb.agents_workflow.sdk": None}):
            spec = importlib.util.spec_from_file_location(
                fb_mod_name, str(kdb_root / "knowledge_db" / "entry_dtos.py")
            )
            assert spec is not None and spec.loader is not None
            fb_mod = importlib.util.module_from_spec(spec)
            sys.modules[fb_mod_name] = fb_mod
            try:
                spec.loader.exec_module(fb_mod)
            finally:
                sys.modules.pop(fb_mod_name, None)

        req = fb_mod.AwPlanGateRequest(
            plan_dir="project://plans/demo",
            instance_id="kdb.sync-docs",
            step_id="kdb.sync-docs",
            param=None,
            outputs=(),
            ledger_steps=(),
        )
        self.assertEqual(req.step_id, "kdb.sync-docs")
        self.assertEqual(fb_mod.AwPlanGateResult(status="PASS", summary="ok").status, "PASS")

        try:
            import yscb.agents_workflow.sdk as real_aw_sdk
        except ImportError:
            return

        parity_pairs = (
            ("AwLedgerStepSnapshot", "LedgerStepSnapshot"),
            ("AwPlanGateIssue", "PlanGateIssue"),
            ("AwStepOutputSpec", "StepOutputSpec"),
            ("AwPlanGateRequest", "PlanGateRequest"),
            ("AwPlanGateResult", "PlanGateResult"),
        )
        for fb_attr, real_attr in parity_pairs:
            fb_cls = getattr(fb_mod, fb_attr)
            real_cls = getattr(real_aw_sdk, real_attr)
            fb_fields = [(f.name, f.default) for f in dataclasses.fields(fb_cls)]
            real_fields = [(f.name, f.default) for f in dataclasses.fields(real_cls)]
            self.assertEqual(fb_fields, real_fields, f"Fallback DTO mismatch for {fb_attr} vs {real_attr}")


class TestGfmAndFrontmatterUnit(LogicalTestFixture):
    """Unit verification of gfm.py slugging and frontmatter.py quote/inline-list/negative diagnostics."""

    def test_gfm_slug_and_heading_extraction_edges(self) -> None:
        self.assertEqual(gfm_mod.compute_gfm_slug("Hello, World! 2.0"), "hello-world-20")
        self.assertEqual(gfm_mod.compute_gfm_slug("`kdb.sync-docs` 門禁 & [SDK](./sdk.md)"), "kdbsync-docs-門禁--sdk")
        self.assertEqual(gfm_mod.compute_gfm_slug("snake_case_name"), "snake_case_name")

        md = (
            "\ufeff---\r\n"
            "doc_type: topic\r\n"
            "# Heading Inside Frontmatter\r\n"
            "---\r\n"
            "# Overview\r\n"
            "## Repeat\r\n"
            "```python\r\n"
            "# Not A Heading\r\n"
            "```\r\n"
            "~~~\r\n"
            "## Also Inside Tilde Fence\r\n"
            "~~~\r\n"
            "## Repeat\r\n"
            "### Repeat\r\n"
        )
        slugs = gfm_mod.extract_markdown_heading_slugs(md)
        self.assertEqual(slugs, frozenset({"overview", "repeat", "repeat-1", "repeat-2"}))

    def test_frontmatter_quotes_inline_lists_and_negative_cases(self) -> None:
        # Open-tag doc_type + inline comment + escaped backslash + single-quote escapes + quoted commas in inline list
        md_ok = (
            "---\n"
            'doc_type: "custom.unregistered" # open tag\n'
            "status: 'active' # live\n"
            "source_paths: # core files\n"
            "  - src/a.py#MyClass\n"
            "  - 'src/b.py' # trailing note\n"
            "related_docs: ['a,b.md', \"c,d.md\", ./e.md] # inline with commas\n"
            'last_updated: "2026-12-30"\n'
            "---\n# Title\n"
        )
        res_ok = fm_mod.classify_markdown_document("docs/a.md", md_ok, ())
        self.assertIsNotNone(res_ok.managed)
        assert res_ok.managed is not None
        self.assertEqual(res_ok.managed.doc_type, "custom.unregistered")
        self.assertEqual(json.loads(res_ok.managed.header_issues_json), [])
        self.assertEqual(json.loads(res_ok.managed.source_paths_json), ["src/a.py#MyClass", "src/b.py"])
        self.assertEqual(json.loads(res_ok.managed.related_docs_json), ["a,b.md", "c,d.md", "./e.md"])

        # Escaped backslash before closing quote, apostrophe in unquoted scalar, and escaped single quotes
        self.assertEqual(fm_mod._unquote_scalar('"dir\\\\" # comment'), "dir\\")
        self.assertEqual(fm_mod._unquote_scalar("'it''s ok' # comment"), "it's ok")
        self.assertEqual(fm_mod._unquote_scalar("user's_doc # trailing"), "user's_doc")

        # Non-signature frontmatter -> unmanaged with frontmatter_kind="other"
        res_other = fm_mod.classify_markdown_document("docs/leg.md", '---\ntarget: "LegacyOnly"\n---\n# Legacy\n', ())
        self.assertIsNone(res_other.managed)
        assert res_other.unmanaged is not None
        self.assertEqual(res_other.unmanaged.frontmatter_kind, "other")
        self.assertEqual(res_other.unmanaged.title, "Legacy")

        # Unclosed frontmatter -> unmanaged with frontmatter_kind="none"
        res_unclosed = fm_mod.classify_markdown_document("docs/u.md", "---\ndoc_type: topic\n# No Closing Fence\n", ())
        self.assertIsNone(res_unclosed.managed)
        assert res_unclosed.unmanaged is not None
        self.assertEqual(res_unclosed.unmanaged.frontmatter_kind, "none")

        # Negative cases: missing required fields, bad status, bad date, non-string inline list, unclosed list, orphan item
        md_bad = (
            "---\n"
            "  - orphan_item\n"
            "doc_type: ''\n"
            "status: bogus\n"
            "source_paths: [123, true]\n"
            'related_docs: ["unclosed\n'
            "last_updated: 2026/12/30\n"
            "---\n# Bad\n"
        )
        res_bad = fm_mod.classify_markdown_document("docs/bad.md", md_bad, ())
        self.assertIsNotNone(res_bad.managed)
        assert res_bad.managed is not None
        errs = json.loads(res_bad.managed.header_issues_json)
        self.assertTrue(any("doc_type" in e for e in errs))
        self.assertTrue(any("bogus" in e for e in errs))
        self.assertTrue(any("source_paths" in e for e in errs))
        self.assertTrue(any("related_docs" in e for e in errs))
        self.assertTrue(any("last_updated" in e for e in errs))
        self.assertTrue(any("Unexpected list item" in e for e in errs))


class TestGovernanceCheckerUnit(LogicalTestFixture):
    """Unit verification of checker.py/ast_adapter.py/probe_cache.py D1-D4 rules and caching."""

    def test_docs_check_batches_ast_queries_traversals_and_folds_excess_warnings(self) -> None:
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
                    last_updated="2026-12-30",
                    header_issues_json="[]",
                    doc_refs_json=json.dumps(refs),
                    content_hash=f"h{i}",
                )
            )

        query_batches: list[tuple[str, ...]] = []
        traverse_batches: list[tuple[str, ...]] = []

        class _FakeVfs:
            def exists(self, uri: str) -> bool:
                return uri in existing_uris

            def stat(self, _uri: str) -> VfsStat:
                return VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=10, mtime_ns=1, ino=1)

        class _FakeCtx:
            vfs = _FakeVfs()

            def report_progress(self, _progress: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    query_batches.append(files)
                    out_nodes = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(ok=True, value=QueryNodesOutput(7, False, 0, len(out_nodes), out_nodes))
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
            def load_managed_doc_rows(self, *, path_prefixes: object = ()) -> tuple[tuple[object, ...], int]:
                _ = path_prefixes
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
            issues=out.issues + (err_iss,),
            max_rendered_issues=4,
        )
        txt = folded_dto.render_text()
        self.assertIn("[ERROR] docs/z_last.md:L99", txt)
        self.assertIn("[folded 9 issue(s) across 9 file(s):", txt)

    def test_phase1_names_pushdown_resolve_overload_and_suffix_rejection(self) -> None:
        seen_names: list[tuple[str, ...]] = []

        class _NamesCtx:
            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    seen_names.append(tuple(payload.names))  # type: ignore[attr-defined]
                    return TaskOutcome(ok=True, value=QueryNodesOutput(1, False, 0, 0, ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        ast_mod._batch_query_file_type_map(_NamesCtx(), ("src/a.py",), type_names=("Foo", "Bar", "Foo", ""))
        self.assertEqual(seen_names, [("Foo", "Bar")])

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
                    f"docs/d{i:02d}.md", "topic", "active", json.dumps([fp]), "[]", "2026-12-30", "[]", json.dumps(refs), f"h{i}"
                )
            )
        resolve_calls = 0
        full_query_files: list[str] = []

        class _P1Ctx:
            class _V:
                def exists(self, u: str) -> bool:
                    return u in existing

                def stat(self, _u: str) -> VfsStat:
                    return VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=10, mtime_ns=1, ino=1)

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
                            items.append(ResolvedSelectorItem(sel, ResolutionStatus.OVERLOAD_GROUP, targets=(full_by_fp[fp_p][1],)))
                        else:
                            items.append(ResolvedSelectorItem(sel, ResolutionStatus.NOT_FOUND))
                    return TaskOutcome(ok=True, value=ResolveOutput(5, False, 0, tuple(items)))
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    seeds = tuple(payload.seeds)  # type: ignore[attr-defined]
                    edges = tuple(
                        RelationEdge(s, "Base", EdgeKind.INHERITS, sp, status=ResolutionStatus.RESOLVED, resolved_target_ids=(base_type.id,))
                        for s in seeds
                    )
                    return TaskOutcome(
                        ok=True,
                        value=TraverseEdgesOutput(5, False, 0, ResolutionStatus.RESOLVED, (), layers=(ReachedNodeLayer(1, (base_type,)),), edges=edges),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _P1Repo:
            def load_managed_doc_rows(self, *, path_prefixes: object = ()) -> tuple[tuple[object, ...], int]:
                _ = path_prefixes
                return (tuple(rows_18), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "5"}

        p1_out = checker_mod.run_docs_check(_P1Ctx(), _P1Repo(), strict=True, stamp_watermark=False)
        self.assertEqual(resolve_calls, 1)
        self.assertEqual((p1_out.error_count, p1_out.warn_count), (0, 0))
        self.assertEqual(set(full_query_files), {"src/m00.py", "src/base.py"})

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

        hits, ok_flag = ast_mod._batch_resolve_direct_members(_SuffixCtx(), [("src/a.py", "Foo", ".", "stale")])
        self.assertTrue(ok_flag)
        self.assertEqual(hits, frozenset())

    def test_d4_same_name_types_duplicate_dirs_and_rust_double_colon(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        cfg_a = SymbolNode("src/a.py::Config", "Config", (), "Config", "class", "python", sp)
        cfg_a_alpha = SymbolNode("src/a.py::Config.alpha", "alpha", ("Config",), "Config.alpha", "field", "python", sp)
        cfg_b = SymbolNode("src/b.py::Config", "Config", (), "Config", "class", "python", sp)
        cfg_b_beta = SymbolNode("src/b.py::Config.beta", "beta", ("Config",), "Config.beta", "field", "python", sp)
        uniq_cls = SymbolNode("src/pkg/sub/u.py::UniqueSub", "UniqueSub", (), "UniqueSub", "class", "python", sp)
        uniq_ok = SymbolNode("src/pkg/sub/u.py::UniqueSub.alive", "alive", ("UniqueSub",), "UniqueSub.alive", "method", "python", sp)
        rs_struct = SymbolNode("src/lib.rs::RustBox", "RustBox", (), "RustBox", "struct", "rust", sp)
        rs_new = SymbolNode("src/lib.rs::RustBox::new", "new", ("RustBox",), "RustBox::new", "method", "rust", sp)

        nodes_by_file: dict[str, tuple[SymbolNode, ...]] = {
            "src/a.py": (cfg_a, cfg_a_alpha),
            "src/b.py": (cfg_b, cfg_b_beta),
            "src/pkg/sub/u.py": (uniq_cls, uniq_ok),
            "src/lib.rs": (rs_struct, rs_new),
        }
        dir_map: dict[str, tuple[SemanticUri, ...]] = {
            "project://src/pkg": (SemanticUri.parse("project://src/pkg/sub/u.py"),),
            "project://src/pkg/sub": (SemanticUri.parse("project://src/pkg/sub/u.py"),),
        }
        existing_files = {f"project://{fp}" for fp in nodes_by_file}

        class _Vfs:
            def exists(self, uri: object) -> bool:
                s = str(uri)
                return s in existing_files or s in dir_map

            def stat(self, uri: object) -> VfsStat:
                s = str(uri)
                if s in dir_map:
                    return VfsStat(exists=True, is_dir=True, is_readonly=False, size_bytes=0, mtime_ns=1, ino=1)
                if s in existing_files:
                    return VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=10, mtime_ns=1, ino=1)
                return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)

            def iter_entries(self, uri: object, *, recursive: bool = False) -> object:
                _ = recursive
                return iter(dir_map.get(str(uri), ()))

        class _Ctx:
            vfs = _Vfs()

            def report_progress(self, _p: ProgressEvent) -> None:
                return

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_QUERY_NODES_REF.task_id:
                    files = tuple(payload.files)  # type: ignore[attr-defined]
                    out_n = tuple(n for f in files for n in nodes_by_file.get(f, ()))
                    return TaskOutcome(ok=True, value=QueryNodesOutput(5, False, 0, len(out_n), out_n))
                if ref.task_id == AST_TRAVERSE_EDGES_REF.task_id:
                    return TaskOutcome(ok=True, value=TraverseEdgesOutput(5, False, 0, ResolutionStatus.RESOLVED, (), layers=(), edges=()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        # Same-name explicit single-file types + overlapping directories + Rust :: refs
        doc_row = models_mod.ManagedDocRow(
            file_path="docs/dual.md",
            doc_type="topic",
            status="active",
            source_paths_json=json.dumps(["src/a.py", "src/b.py", "src/pkg", "src/pkg/sub", "src/lib.rs"]),
            related_docs_json="[]",
            last_updated="2026-12-30",
            header_issues_json="[]",
            doc_refs_json=json.dumps(
                [
                    {"target_expr": "Config.alpha", "line": 2, "snippet": "`Config.alpha`"},
                    {"target_expr": "Config.beta", "line": 3, "snippet": "`Config.beta`"},
                    {"target_expr": "Config.missing", "line": 4, "snippet": "`Config.missing`"},
                    {"target_expr": "UniqueSub.alive", "line": 5, "snippet": "`UniqueSub.alive`"},
                    {"target_expr": "UniqueSub.deleted_fn", "line": 6, "snippet": "`UniqueSub.deleted_fn`"},
                    {"target_expr": "RustBox::new", "line": 7, "snippet": "`RustBox::new`"},
                    {"target_expr": "RustBox::removed_fn", "line": 8, "snippet": "`RustBox::removed_fn`"},
                ]
            ),
            content_hash="hdual",
        )

        class _Repo:
            def load_managed_doc_rows(self, *, path_prefixes: object = ()) -> tuple[tuple[object, ...], int]:
                _ = path_prefixes
                return ((doc_row,), 0)

            def read_watermarks(self) -> dict[str, str]:
                return {"acked_ast_gen": "5"}

        out = checker_mod.run_docs_check(_Ctx(), _Repo(), strict=False, stamp_watermark=False)
        self.assertEqual(out.error_count, 0)
        self.assertEqual([(i.line, i.category) for i in out.issues], [
            (4, DocCheckCategory.D4_STALE_MEMBER_REF),
            (6, DocCheckCategory.D4_STALE_MEMBER_REF),
            (8, DocCheckCategory.D4_STALE_MEMBER_REF),
        ])

    def test_d3_host_absolute_display_text_unc_drive_relative_and_url_unquote(self) -> None:
        # Display text containing file:/// MUST NOT trigger false positive when destination is relative
        self.assertFalse(checker_mod._is_host_absolute("./guide.md", "[never use file:/// paths](./guide.md)"))
        self.assertFalse(checker_mod._is_host_absolute("project://src/a.py", ""))
        # Host absolute targets, UNC, file://, and drive-relative Windows paths MUST be rejected
        self.assertTrue(checker_mod._is_host_absolute("./guide.md", "[bad](file:///tmp/x.md)"))
        self.assertTrue(checker_mod._is_host_absolute("file://server/share/x.md", ""))
        self.assertTrue(checker_mod._is_host_absolute("\\\\server\\share\\x.md", ""))
        self.assertTrue(checker_mod._is_host_absolute("C:foo.py", ""))
        self.assertTrue(checker_mod._is_host_absolute("C:\\Users\\a.py", ""))
        self.assertTrue(checker_mod._is_host_absolute("/etc/passwd", ""))

        existing = {"project://docs/my guide.md", "project://docs/guide.md"}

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
            last_updated="2026-12-30",
            header_issues_json="[]",
            doc_refs_json=json.dumps(
                [
                    {"target_expr": "./my%20guide.md", "line": 3, "snippet": "[g](./my%20guide.md)"},
                    {"target_expr": "./guide.md", "line": 4, "snippet": "[avoid file:/// links](./guide.md)"},
                    {"target_expr": "%2Fetc%2Fpasswd", "line": 5, "snippet": "[bad](%2Fetc%2Fpasswd)"},
                    {"target_expr": "..%2F..%2Foutside.md", "line": 6, "snippet": "[esc](..%2F..%2Foutside.md)"},
                    {"target_expr": "\\\\server\\share\\doc.md", "line": 7, "snippet": "[unc](\\\\server\\share\\doc.md)"},
                    {"target_expr": "C:foo.py", "line": 8, "snippet": "[drv](C:foo.py)"},
                ]
            ),
            content_hash="h1",
        )
        issues = checker_mod._validate_doc_links_and_members(
            _Ctx(), row, strict=False, slug_cache={}, file_sym_cache={}, ancestor_cache={}, vfs_exists_cache={}, dir_files_cache={}
        )
        self.assertEqual([i.line for i in issues], [5, 6, 7, 8])
        self.assertTrue(all(i.category == DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR for i in issues))

    def test_docs_check_probe_cache_revalidation_and_invalidation(self) -> None:
        """Verify docs_check probe cache hits and invalidates cleanly using deterministic mocked clock."""
        fixed_now_ns = 500_000_000_000
        files: dict[str, tuple[bytes, int]] = {
            "project://src/a.py": (b"class Foo:\n    pass\n", fixed_now_ns - 10_000_000_000),
            "project://docs/other.md": (b"# Heading\n\nBody text.\n", fixed_now_ns),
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
            last_updated="2026-12-30",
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
        with patch.object(probe_mod.time, "time_ns", return_value=fixed_now_ns):
            rep, entry = checker_mod.run_docs_check_with_probes(
                _FakeCtx(), _FakeRepo(),
                strict=False, stamp_watermark=False, trust_indexed_paths=False,
                kdb_db_gen=2, ast_sync_ok=True, ast_total_symbols=10, ast_total_edges=20,
                space_ids=("/docs",), space_merkles=(("/docs", "m1"),),
            )
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(rep.error_count, 1)
            self.assertTrue(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
            self.assertFalse(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "ast_relink_mode": "body_only"}))
            self.assertFalse(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "ast_total_symbols": 11}))
            self.assertFalse(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **{**common_kw, "kdb_db_gen": 3}))
            # Same-mtime, same-size racy-clean edit invalidates via content hash
            files["project://docs/other.md"] = (b"# Changed\n\nBody text.\n", fixed_now_ns)
            self.assertFalse(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
            files["project://docs/other.md"] = (b"# Heading\n\nBody text.\n", fixed_now_ns)
            self.assertTrue(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
            # Creating previously missing file invalidates
            files["project://src/missing.py"] = (b"x = 1\n", fixed_now_ns - 5_000_000_000)
            self.assertFalse(probe_mod.revalidate_docs_check_cache_entry(_MemVfs(), entry, **common_kw))
            del files["project://src/missing.py"]
            # Any failed AST RPC prevents caching
            rpc_should_fail = True
            _rep_fail, entry_fail = checker_mod.run_docs_check_with_probes(
                _FakeCtx(), _FakeRepo(),
                strict=False, stamp_watermark=False, trust_indexed_paths=False,
                kdb_db_gen=2, ast_sync_ok=True, ast_total_symbols=10, ast_total_edges=20,
                space_ids=("/docs",), space_merkles=(("/docs", "m1"),),
            )
            self.assertIsNone(entry_fail)


class TestGovernanceHooksGateAndStatusUnit(LogicalTestFixture):
    """Unit verification of checkers hooks, gate_sync_docs fast-pass/ast_sync guards, union sigs, and status."""

    def test_checkers_dispatch_fail_closed_override_warn_summary_and_reverify(self) -> None:
        doc_a = ManagedDocRecord("custom/docs/core/README.md", ("/docs",), "coding.overview", "active", ("src/a.py",))
        doc_b = ManagedDocRecord("custom/docs/core/spec.md", ("/docs",), "coding.spec", "active", ("src/a.py",))
        seen_reqs: list[tuple[str, object]] = []

        class _HookRepo:
            def list_docs(self, *, scope: str = "all", path_prefixes: tuple[str, ...] = ()) -> tuple[tuple[object, ...], tuple[object, ...]]:
                assert scope == "all" and path_prefixes == ()
                return ((doc_a, doc_b), ())

        warn_iss = DocValidationIssue(
            file_path="custom/docs/core/README.md",
            line=1,
            category=DocCheckCategory.CUSTOM_RULE,
            severity=DocIssueSeverity.WARN,
            message="missing companion spec",
            fix_hint="add spec.md",
            rule_id="coding.missing_spec",
        )

        class _HookCtx:
            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                seen_reqs.append((ref.task_id.value, payload))
                if ref.task_id.value == "mod.ok_warn":
                    return TaskOutcome(ok=True, value=DocCheckHookResult(issues=(warn_iss,)))
                return TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.BUSINESS_FAILURE, message="crashed"))

        base_rep = DocsCheckOutput(10, 1, 0, 0, 0, False, ())
        cfg_custom = cfg_mod.KnowledgeDBConfig(paths=cfg_mod.KdbPathsConfig(docs=SemanticUri.parse("project://custom/docs")))
        checkers_map = {
            "disabled_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.never"), enabled=False),
            "warn_one": cfg_mod.DocCheckerSpec(task=TaskId("mod.ok_warn"), enabled=True),
            "missing_task": cfg_mod.DocCheckerSpec(task=None, enabled=True),
            "broken_task": cfg_mod.DocCheckerSpec(task=TaskId("mod.broken"), enabled=True),
        }
        merged = hooks_mod.run_enabled_checkers_and_merge(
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
        self.assertEqual(
            {i.rule_id for i in merged.issues},
            {"coding.missing_spec", "checker_error:missing_task", "checker_error:broken_task"},
        )
        self.assertIn("CUSTOM_RULE:coding.missing_spec", merged.render_text())
        self.assertIn("CUSTOM_RULE:checker_error:missing_task", merged.render_text())

        cfg_root = cfg_mod.KnowledgeDBConfig(paths=cfg_mod.KdbPathsConfig(docs=SemanticUri.parse("project://")))
        seen_reqs.clear()
        merged_strict = hooks_mod.run_enabled_checkers_and_merge(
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
                return TaskOutcome(ok=True, value=DocCheckHookResult(issues=(warn_iss,) if emit_warn else ()))

        mod = entry_mod.KnowledgeDbModule()
        mod._repo = _GateRepo()
        with (
            patch.object(gate_mod, "sync_docs_workspace", side_effect=lambda *_a, **_kw: sync_mod.SyncResult(10, 0, 0, 1, 0, 1.0, {"/docs": docs_merkle}, ast_sync_ok=True)),
            patch.object(gate_mod, "run_docs_check", side_effect=lambda *_a, **_kw: DocsCheckOutput(10, 2, 0, 0, 0, False, ())),
            patch.object(gate_mod, "find_plan_affected_managed_docs", return_value=()),
        ):
            req_act = dto_mod.AwPlanGateRequest("project://plans/d", "kdb.sync-docs", "kdb.sync-docs", None, (), (dto_mod.AwLedgerStepSnapshot("kdb.sync-docs", "kdb.sync-docs", state="active"),), prior_state="active")
            r_warn = mod.gate_sync_docs(req_act, _GateCtx())
            self.assertEqual(r_warn.status, "PASS")
            self.assertIn("coding.missing_spec", r_warn.summary or "")
            self.assertEqual(len(r_warn.issues), 1)
            self.assertEqual(r_warn.issues[0].severity, "WARN")
            docs_merkle = "mk-2"
            emit_warn = False
            req_re = dto_mod.AwPlanGateRequest("project://plans/d", "kdb.sync-docs", "kdb.sync-docs", None, (), (dto_mod.AwLedgerStepSnapshot("kdb.sync-docs", "kdb.sync-docs", state="passed", summary=r_warn.summary or ""),), prior_state="passed")
            r_clean = mod.gate_sync_docs(req_re, _GateCtx())
            self.assertEqual(r_clean.status, "PASS")
            self.assertNotIn("WARN", r_clean.summary or "")
            self.assertEqual(r_clean.issues, ())

    def test_gate_sync_docs_fast_pass_and_ast_sync_ok_false_watermark_block(self) -> None:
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

            def read_committed_gen(self) -> int:
                return 2

            def list_managed_doc_spaces(self) -> frozenset[str]:
                return frozenset({"/docs"})

            def load_managed_doc_rows(self, **_kw: object) -> tuple[tuple[object, ...], int]:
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
        mod._repo = _FakeRepo()

        ast_ok_flag = True
        ast_warn_text = ""

        def _fake_sync(*_a: object, **_kw: object) -> sync_mod.SyncResult:
            nonlocal sync_calls
            sync_calls += 1
            wms[schema_mod.space_gen_watermark_key("/docs")] = str(docs_gen)
            wms[schema_mod.space_gen_watermark_key("/plans")] = str(plans_gen)
            return sync_mod.SyncResult(
                10, 0, 0, 1, 0, 1.0, {"/docs": docs_merkle},
                ast_sync_ok=ast_ok_flag, ast_sync_warning=ast_warn_text,
            )

        def _fake_docs_check(*_a: object, **_kw: object) -> DocsCheckOutput:
            nonlocal docs_check_calls
            docs_check_calls += 1
            return DocsCheckOutput(10, 5, 0, 0, 0, False, ())

        def _make_req(state: str, prior_state: str, summary: str = "") -> dto_mod.AwPlanGateRequest:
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
            patch.object(gate_mod, "sync_docs_workspace", side_effect=_fake_sync),
            patch.object(gate_mod, "run_docs_check", side_effect=_fake_docs_check),
            patch.object(gate_mod, "find_plan_affected_managed_docs", return_value=("docs/README.md",)),
            patch.object(entry_mod, "sync_docs_workspace", side_effect=_fake_sync),
            patch.object(entry_mod, "run_docs_check_with_probes", side_effect=lambda *_a, **_kw: (_fake_docs_check(), None)),
        ):
            # 1. ast_sync_ok=False MUST block writing WM_LAST_DOCS_CHECK_SIG in BOTH docs_check and gate_sync_docs
            ast_ok_flag = False
            ast_warn_text = "AST catch-up sync failed (busy)"
            chk_fail_ast = mod.docs_check(DocsCheckInput(), _FakeCtx())
            self.assertFalse(chk_fail_ast.watermark_stamped)
            self.assertEqual(wms[schema_mod.WM_LAST_DOCS_CHECK_SIG], "")
            self.assertIn(ast_warn_text, chk_fail_ast.warnings)

            g_fail_ast = mod.gate_sync_docs(_make_req("active", "active"), _FakeCtx())
            self.assertEqual(g_fail_ast.status, "PASS")
            self.assertEqual(wms[schema_mod.WM_LAST_DOCS_CHECK_SIG], "")
            self.assertIn(ast_warn_text, g_fail_ast.summary or "")
            self.assertTrue(any(i.category == "AST_SYNC_WARNING" and i.severity == "WARN" for i in g_fail_ast.issues))

            # 2. ast_sync_ok=True stamps WM_LAST_DOCS_CHECK_SIG and enables /plans-immune fast-pass
            ast_ok_flag = True
            ast_warn_text = ""
            sync_calls = docs_check_calls = 0
            r0 = mod.gate_sync_docs(_make_req("active", "pending"), _FakeCtx())
            self.assertEqual(r0.status, "NOT_STARTED")
            self.assertEqual((sync_calls, docs_check_calls), (1, 0))
            r1 = mod.gate_sync_docs(_make_req("active", "active"), _FakeCtx())
            self.assertEqual(r1.status, "PASS")
            self.assertNotEqual(wms[schema_mod.WM_LAST_DOCS_CHECK_SIG], "")
            plans_gen = 99
            r2 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r2.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (2, 1))
            docs_merkle = "m-docs-edited"
            r3 = mod.gate_sync_docs(_make_req("passed", "passed", r1.summary or ""), _FakeCtx())
            self.assertEqual(r3.status, "PASS")
            self.assertEqual((sync_calls, docs_check_calls), (3, 2))

    def test_union_docs_sig_parity_and_status_union_and_error_handling(self) -> None:
        # 1. Union /docs signature must NOT blindly take scan_batches[0]; must match build_stored_non_plan_docs_sig
        eff_union = (spaces_mod.ResolvedDocSpace("/docs", "Union docs"),)

        class _UnionSpaces:
            def scan(self, _sid: str) -> tuple[SpaceDiffBatch, ...]:
                return (
                    SpaceDiffBatch(SpaceId.parse("knowledge-db/docs"), SnapshotGen(2), SnapshotGen(2), "c1", "m-kdb", (), (), ()),
                    SpaceDiffBatch(SpaceId.parse("project/docs"), SnapshotGen(4), SnapshotGen(4), "c2", "m-proj", (), (), ()),
                )

            def status(self, sid: str) -> SpaceStatusSnapshot:
                return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(6), "c-union", "m-union", 2)

        class _UnionRepo:
            def list_managed_doc_spaces(self) -> frozenset[str]:
                return frozenset({"/docs"})

            def read_watermarks(self) -> dict[str, str]:
                return {schema_mod.space_gen_watermark_key("/docs"): "6"}

        class _UnionCtx:
            spaces = _UnionSpaces()

        stored_sig = hooks_mod.build_stored_non_plan_docs_sig(
            _UnionCtx(), _UnionRepo(), eff_union, (), {}, pre_merkles={"/docs": "m-union"}
        )
        live_sig = hooks_mod.scan_non_plan_space_sig(_UnionCtx(), _UnionRepo(), eff_union, (), {})
        self.assertEqual(live_sig, stored_sig)
        self.assertIn("/docs=6:m-union", live_sig)

        # 2. status() handles /docs union owned keys, SpaceId.parse, and SPACE_NOT_FOUND / ACCESS_DENIED
        class _StatusSpaces:
            def list_spaces(self) -> tuple[SpaceSpec, ...]:
                return (
                    SpaceSpec(space_id=SpaceId.parse("knowledge-db/docs"), entries=(SemanticUri.parse("project://docs"),)),
                    SpaceSpec(space_id=SpaceId.parse("project/docs"), entries=(SemanticUri.parse("project://extra"),)),
                    SpaceSpec(space_id=SpaceId.parse("project/secret"), entries=(SemanticUri.parse("project://secret"),)),
                )

            def status(self, sid: str) -> SpaceStatusSnapshot:
                if sid == "project/secret":
                    raise YscbError(ErrorCode.ACCESS_DENIED, "denied")
                return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(3), "cfg", "mk", 1)

            def status_many(self, sids: Sequence[str]) -> tuple[SpaceStatusSnapshot, ...]:
                return tuple(self.status(sid) for sid in sids)

        class _StatusVfs:
            def exists(self, u: str) -> bool:
                return u.endswith(".db")

            def stat(self, _u: str) -> VfsStat:
                return VfsStat(exists=False, is_dir=False, is_readonly=False, size_bytes=0, mtime_ns=0, ino=0)

        class _StatusAgg:
            def has_point(self, name: str) -> bool:
                return name == "spaces"

            def decode_point(self, _name: str, _tp: object) -> object:
                return ("/docs", "project/secret")

        class _AstSpace:
            def __init__(self, space_id: str, space_generation: int) -> None:
                self.space_id = space_id
                self.space_generation = space_generation

        class _StatusCtx:
            spaces = _StatusSpaces()
            vfs = _StatusVfs()

            def load_contributes(self) -> object:
                return _StatusAgg()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_STATUS_REF.task_id:
                    ast_sps = (_AstSpace("knowledge-db/docs", 2), _AstSpace("project/docs", 1))
                    return TaskOutcome(ok=True, value=StatusOutput(7, "h", True, False, 1, 1, 0, ast_sps, ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _StatusRepo:
            def read_summary(self) -> models_mod.CorpusSummarySnapshot:
                return models_mod.CorpusSummarySnapshot(
                    managed_doc_count=2,
                    unmanaged_doc_count=1,
                    watermarks={
                        schema_mod.WM_ACKED_AST_GEN: "7",
                        schema_mod.WM_LAST_DOCS_CHECK_GEN: "7",
                        schema_mod.space_gen_watermark_key("/docs"): "3",
                    },
                )

            def read_all_space_counts(self, space_ids: list[str]) -> dict[str, tuple[int, int, int]]:
                return {sp: (2, 2, 0) for sp in space_ids}

        mod = entry_mod.KnowledgeDbModule()
        mod._repo = _StatusRepo()
        st_out = mod.status(KdbStatusInput(all_spaces=True), _StatusCtx())
        # /docs is covered because both live owners (knowledge-db/docs and project/docs) are indexed by ast;
        # project/secret raised ACCESS_DENIED and was skipped cleanly without crashing status()
        self.assertEqual([sp.space_id for sp in st_out.spaces], ["/docs"])
        self.assertNotIn("/docs", st_out.unwatched_spaces)
        self.assertTrue(st_out.spaces[0].in_sync)

        # 3. Rendering warnings/unwatched hints and pure read-only health_check when DB is missing
        warn_out = DocsCheckOutput(2, 1, 0, 0, 0, False, warnings=("AST catch-up sync failed (busy).",))
        self.assertIn("[WARN] AST catch-up sync failed", warn_out.render_text())
        rendered_st = KdbStatusOutput(
            True, 3, 2, 2, 1, 2, 0,
            spaces=(SpaceCorpusStats("custom/docs", 3, 2, False, 2, 2, 0),),
            unwatched_spaces=("custom/docs",),
        ).render_text()
        self.assertIn("[STALE]", rendered_st)
        self.assertIn("not indexed by ast", rendered_st)

        class _MissingDbCtx:
            class _V:
                def exists(self, _u: str) -> bool:
                    return False

            vfs = _V()

        hc = entry_mod.KnowledgeDbModule().health_check(HealthCheckInput(), _MissingDbCtx())
        self.assertEqual(hc.status, "warn")
        self.assertEqual(hc.items[0].code, "kdb.db_missing")
