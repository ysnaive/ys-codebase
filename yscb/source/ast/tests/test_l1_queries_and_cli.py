"""Integration tests for L1 selector resolution, queries, traversal, tri-state catch-up, and CLI surface."""

from __future__ import annotations

import json

from core.surface.sdk import CancellationToken, ErrorCode, SemanticUri
from core.surface.sdk.advanced import TaskId
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, requires, test_timeout

from yscb.ast.sdk import (
    AST_CLEAN_REF,
    AST_OUTLINE_REF,
    AST_QUERY_NODES_REF,
    AST_RESOLVE_REF,
    AST_SLICE_PARTS_REF,
    AST_STATUS_REF,
    AST_SYNC_REF,
    AST_TRAVERSE_EDGES_REF,
    CleanInput,
    EdgeKind,
    OutlineInput,
    QueryNodesInput,
    ResolutionStatus,
    ResolveInput,
    SlicePartKind,
    SlicePartsInput,
    StatusInput,
    SyncInput,
    TraverseDirection,
    TraverseEdgesInput,
    TraverseEdgesOutput,
)


from _ast_space_helper import configure_test_ast_space as _configure_l1_query_space


class TestL1QueriesAndSelectors(WorkspaceTestFixture):
    """End-to-end verification of merged partial outline, ambiguity, overload disambiguation, polymorphic callees, and bare slice."""

    def test_partial_merge_ambiguity_polymorphic_and_bare_slice(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir
        (p / "ui").mkdir(parents=True, exist_ok=True)
        (p / "billing").mkdir(parents=True, exist_ok=True)
        (p / "core_a").mkdir(parents=True, exist_ok=True)

        # C# partial class across 2 files
        (p / "ui" / "Window.Layout.cs").write_text(
            "namespace UITK;\n"
            "public partial class Window {\n"
            "    private int _bounds;\n"
            "    public int Measure() { return _bounds; }\n"
            "    public void Open() {}\n"
            "    public void Open(string title, int flags) {}\n"
            "}\n",
            encoding="utf-8",
        )
        (p / "ui" / "Window.Events.cs").write_text(
            "namespace UITK;\n"
            "public partial class Window {\n"
            "    public bool Focus() { return true; }\n"
            "    public void Close() {}\n"
            "}\n",
            encoding="utf-8",
        )

        # Cross-type ambiguous 'close' + polymorphic PaymentGateway.charge
        (p / "core_a" / "vfs.py").write_text(
            "class ScopedVfs:\n"
            "    def close(self) -> None:\n"
            "        return None\n",
            encoding="utf-8",
        )
        (p / "core_a" / "storage.py").write_text(
            "class ModuleDatabase:\n"
            "    def close(self) -> None:\n"
            "        return None\n",
            encoding="utf-8",
        )
        (p / "billing" / "gateway.py").write_text(
            "from abc import ABC, abstractmethod\n\n"
            "class PaymentGateway(ABC):\n"
            "    @abstractmethod\n"
            "    def charge(self, amount: int) -> int:\n"
            "        return 0\n",
            encoding="utf-8",
        )
        (p / "billing" / "stripe_gw.py").write_text(
            "from billing.gateway import PaymentGateway\n\n"
            "class StripeGateway(PaymentGateway):\n"
            "    def charge(self, amount: int) -> int:\n"
            "        return amount + 1\n",
            encoding="utf-8",
        )
        (p / "billing" / "mock_gw.py").write_text(
            "from billing.gateway import PaymentGateway\n\n"
            "class MockGateway(PaymentGateway):\n"
            "    def charge(self, amount: int) -> int:\n"
            "        return amount\n",
            encoding="utf-8",
        )
        (p / "billing" / "service.py").write_text(
            "from billing.gateway import PaymentGateway\n\n"
            "class OrderService:\n"
            "    _gw: PaymentGateway\n\n"
            "    def checkout(self, total: int) -> int:\n"
            "        return self._gw.charge(total)\n",
            encoding="utf-8",
        )

        with self.client() as cli:
            # Initial sync
            s0 = cli.call(AST_SYNC_REF, SyncInput())
            self.assertTrue(s0.ok and s0.value is not None)

            # outline -m folds sibling partial methods with source_file
            out_m = cli.call(
                AST_OUTLINE_REF,
                OutlineInput(
                    files=("ui/Window.Layout.cs",),
                    visibility="public",
                    kind="methods",
                    merged=True,
                ),
            )
            self.assertTrue(out_m.ok and out_m.value is not None)
            rendered_m = out_m.value.render_text()
            self.assertIn("[csharp, 7L, merged]", rendered_m)
            self.assertIn("Focus", rendered_m)
            self.assertIn("Window.Events.cs", rendered_m)
            self.assertIn("Measure", rendered_m)

            # AMBIGUOUS bare 'close' -> exit_code=1
            amb_out = cli.call("ast.callers", {"seeds": ("close",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(amb_out.ok and amb_out.value is not None)
            amb_val = amb_out.value
            self.assertEqual(amb_val.resolution_status, ResolutionStatus.AMBIGUOUS)
            self.assertEqual(amb_val.exit_code(), 1)
            self.assertGreaterEqual(len(amb_val.ambiguous_candidates), 2)
            self.assertIn("[AMBIGUOUS]", amb_val.render_text())

            # Overload disambiguation on Window.Open(string, int) vs Window.Open()
            res_ov = cli.call(
                AST_RESOLVE_REF,
                ResolveInput(selectors=("UITK.Window.Open(string, int)", "UITK.Window.Open()")),
            )
            self.assertTrue(res_ov.ok and res_ov.value is not None)
            self.assertEqual(res_ov.value.results[0].status, ResolutionStatus.RESOLVED)
            self.assertEqual(res_ov.value.results[1].status, ResolutionStatus.RESOLVED)
            self.assertNotEqual(res_ov.value.results[0].targets[0].id, res_ov.value.results[1].targets[0].id)

            # callees on OrderService.checkout expands PaymentGateway.charge implementations
            cal_out = cli.call("ast.callees", {"seeds": ("OrderService.checkout",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(cal_out.ok and cal_out.value is not None, f"cal_out failed: {cal_out}")
            cal_val = cal_out.value
            self.assertEqual(cal_val.resolution_status, ResolutionStatus.RESOLVED)
            self.assertEqual(cal_val.exit_code(), 0)
            rendered_cal = cal_val.render_text()
            self.assertIn("[Implementations: 2]", rendered_cal)
            self.assertIn("StripeGateway.charge", rendered_cal)
            self.assertIn("MockGateway.charge", rendered_cal)

            # Bare selector slice_parts falls back to L1 resolve then L0 slice
            sl_out = cli.call(
                AST_SLICE_PARTS_REF,
                SlicePartsInput(targets=("OrderService.checkout",), part=SlicePartKind.BODY),
            )
            self.assertTrue(sl_out.ok and sl_out.value is not None)
            self.assertEqual(sl_out.value.exit_code(), 0)
            self.assertIn("self._gw.charge(total)", sl_out.value.items[0].content)


class TestL1CatchupAuditAndClean(WorkspaceTestFixture):
    """End-to-end verification of tri-state catch-up, orphan/unresolved audit, refs, and ast.clean."""

    @test_timeout(90_000)
    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_tristate_catchup_audit_refs_and_clean(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        with self.client() as cli_init:
            cl0 = cli_init.call(
                AST_CLEAN_REF,
                CleanInput(),
                force_cold=True,
                approval_scope=frozenset({TaskId("ast.clean")}),
            )
            self.assertTrue(cl0.ok, f"init clean failed: {cl0}")
        p = self.sandbox.project_dir
        for stale_dir in ("ui", "billing", "core_a", "pkg", "docs"):
            target_d = p / stale_dir
            if target_d.exists():
                for child in sorted(target_d.rglob("*"), reverse=True):
                    if child.is_file():
                        child.unlink()
                    elif child.is_dir():
                        child.rmdir()
                target_d.rmdir()
        (p / "pkg").mkdir(parents=True, exist_ok=True)
        (p / "docs").mkdir(parents=True, exist_ok=True)

        big_body = "\n".join(f"    x += {i}" for i in range(1, 25))
        (p / "pkg" / "core_ops.py").write_text(
            "def long_compute(n: int) -> int:\n"
            "    x = n\n"
            f"{big_body}\n"
            "    return x\n\n"
            "def _orphan_recursive(k: int) -> int:\n"
            "    if k <= 0:\n"
            "        return 0\n"
            "    return _orphan_recursive(k - 1)\n\n"
            "class LifoResourceStack:\n"
            "    def close_all_lifo(self) -> None:\n"
            "        return None\n",
            encoding="utf-8",
        )
        (p / "pkg" / "worker.py").write_text(
            "from pkg.core_ops import LifoResourceStack, long_compute\n\n"
            "class WorkerHost:\n"
            "    _stack: LifoResourceStack\n\n"
            "    def run(self) -> int:\n"
            "        return long_compute(1)\n\n"
            "    def shutdown(self) -> None:\n"
            "        self._stack.close_all()\n",
            encoding="utf-8",
        )
        (p / "docs" / "notes.md").write_text(
            "# Legacy Notes\n\n"
            "## Migration\n"
            "Keep `_orphan_recursive` documented until cleanup.\n",
            encoding="utf-8",
        )

        with self.client() as cli:
            # Cold start: query_nodes auto-creates DB without prior ast.sync
            q0 = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(min_lines=20, kinds=("function",)))
            self.assertTrue(q0.ok and q0.value is not None, f"q0 failed: {q0}")
            self.assertFalse(q0.value.is_stale, f"q0 stale: {q0.value}")
            if [n.name for n in q0.value.nodes] != ["long_compute"]:
                all_q = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(include_markup=True))
                st_dbg = cli.call(AST_STATUS_REF, StatusInput())
                self.fail(f"q0={q0.value} | all={all_q.value} | status={st_dbg.value}")

            # find --orphans-only catches _orphan_recursive (ignores self-call, excludes exported)
            q_orph = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(orphans_only=True, kinds=("function",)))
            self.assertTrue(q_orph.ok and q_orph.value is not None, f"q_orph failed: {q_orph}")
            orph_names = {n.name for n in q_orph.value.nodes}
            self.assertIn("_orphan_recursive", orph_names)
            self.assertNotIn("long_compute", orph_names)

            # ast callers on self-recursive helper preserves self-call edge
            self_call = cli.call("ast.callers", {"seeds": ("_orphan_recursive",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(self_call.ok and self_call.value is not None)
            self.assertTrue(any(e.source_id == t for e in self_call.value.edges for t in e.resolved_target_ids))

            # traverse --status-filter unresolved catches broken self._stack.close_all()
            unres = cli.call(
                AST_TRAVERSE_EDGES_REF,
                TraverseEdgesInput(
                    seeds=("LifoResourceStack",),
                    direction=TraverseDirection.IN,
                    edge_kinds=(EdgeKind.CALLS,),
                    status_filter=ResolutionStatus.UNRESOLVED,
                ),
            )
            self.assertTrue(unres.ok and unres.value is not None)
            self.assertGreaterEqual(len(unres.value.edges), 1)
            self.assertTrue(any("close_all" in e.target_expr for e in unres.value.edges))
            self.assertIn("status=unresolved", unres.value.render_text())

            # ast refs detects cross-space Markdown reference to _orphan_recursive
            refs_out = cli.call("ast.refs", {"seeds": ("_orphan_recursive",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(refs_out.ok and refs_out.value is not None)
            ref_files = {n.file_path for layer in refs_out.value.layers for n in layer.nodes}
            self.assertIn("docs/notes.md", ref_files)

            # 2 dirty files (<= 5) -> auto catch-up sync inside lock=None query (zero lock reentrancy!)
            (p / "pkg" / "extra_1.py").write_text("def extra_one() -> int:\n    return 1\n", encoding="utf-8")
            (p / "pkg" / "extra_2.py").write_text("def extra_two() -> int:\n    return 2\n", encoding="utf-8")
            sc1 = cli.call("core.space.scan", {"space_id": "project/source", "force": True})
            self.assertTrue(sc1.ok)
            q_auto = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="extra_two"))
            self.assertTrue(q_auto.ok and q_auto.value is not None)
            self.assertFalse(q_auto.value.is_stale)
            self.assertEqual([n.name for n in q_auto.value.nodes], ["extra_two"])

            # 7 dirty files (> 5) -> stale snapshot without sync; --sync catches up
            for idx in range(7):
                (p / "pkg" / f"bulk_{idx}.py").write_text(f"def bulk_fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8")
            sc2 = cli.call("core.space.scan", {"space_id": "project/source", "force": True})
            self.assertTrue(sc2.ok)
            q_stale = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_6", sync=False))
            self.assertTrue(q_stale.ok and q_stale.value is not None)
            self.assertTrue(q_stale.value.is_stale)
            self.assertEqual(q_stale.value.pending_dirty_files, 7)
            self.assertIn("[STALE SNAPSHOT:", q_stale.value.render_text())
            self.assertEqual(q_stale.value.nodes, ())

            q_fresh = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_6", sync=True))
            self.assertTrue(q_fresh.ok and q_fresh.value is not None)
            self.assertFalse(q_fresh.value.is_stale)
            self.assertEqual([n.name for n in q_fresh.value.nodes], ["bulk_fn_6"])

            # ast.clean is CONDITIONAL + COLD_ONLY: runs directly with force_cold=True without GATED approval_scope
            idx_doc = json.loads((self.sandbox.yscb_root / ".modules" / "ast" / "tasks.index.json").read_text(encoding="utf-8"))
            clean_entry = next(t for t in idx_doc["tasks"] if t["task_id"] == "ast.clean")
            self.assertEqual(clean_entry["security_tier"], "conditional")
            cl = cli.call(
                AST_CLEAN_REF,
                CleanInput(),
                force_cold=True,
            )
            self.assertTrue(cl.ok and cl.value is not None, f"clean failed: {cl}")
            self.assertTrue(cl.value.db_removed)
            st = cli.call(AST_STATUS_REF, StatusInput())
            self.assertTrue(st.ok and st.value is not None)
            self.assertFalse(st.value.db_exists)
            # Re-sync after clean rebuilds cleanly
            re_s = cli.call(AST_SYNC_REF, SyncInput())
            self.assertTrue(re_s.ok and re_s.value is not None, f"re_s failed: {re_s}")
            self.assertEqual(re_s.value.relink_mode, "rebuild")

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_file_traversal_internal_vis_fn_alias_overload_slice_and_direction_filter(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        from yscb.ast.sdk import parse_selector

        # Bracket-aware parse_selector
        sel_gen = parse_selector("UITK.Window.Open(Dictionary<string, int>, bool)")
        self.assertEqual(sel_gen.param_types, ("Dictionary<string, int>", "bool"))

        p = self.sandbox.project_dir
        (p / "part_ns").mkdir(parents=True, exist_ok=True)
        (p / "part_ns" / "provider.py").write_text(
            "def helper_top() -> int:\n    return 1\n\n"
            "def self_rec(n: int) -> int:\n    return self_rec(n - 1) if n > 0 else 0\n\n"
            "def ping(n: int) -> int:\n    return pong(n - 1) if n > 0 else 0\n\n"
            "def pong(n: int) -> int:\n    return ping(n - 1) if n > 0 else 0\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "part_ns" / "consumer.py").write_text(
            "from part_ns.provider import helper_top\n\n"
            "RESULT = helper_top()\n"
            "helper_top()\n",
            encoding="utf-8",
            newline="\n",
        )
        # Headingless Markdown referencing helper_top
        (p / "part_ns" / "headless.md").write_text(
            "This doc has no heading and mentions `helper_top` directly.\n",
            encoding="utf-8",
            newline="\n",
        )
        # C# internal class + partial class where primary has ONLY private method and sibling has public method + overloads
        (p / "part_ns" / "PartA.cs").write_text(
            "namespace PartNs;\n"
            "internal class InternalBox {\n"
            "    internal void HiddenWork() {}\n"
            "}\n"
            "public partial class Panel {\n"
            "    private void InitPriv() {}\n"
            "    public void Open() { int x = 1; }\n"
            "    public void Open(string title, int flags) { int y = flags; }\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "part_ns" / "PartB.cs").write_text(
            "namespace PartNs;\n"
            "public partial class Panel {\n"
            "    public void ShowPublic() {}\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )

        with self.client() as cli:
            s0 = cli.call(AST_SYNC_REF, SyncInput(rebuild=True))
            self.assertTrue(s0.ok and s0.value is not None)

            # __file__ excluded from default find, included when kind='file'
            q_def = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(files=("part_ns/consumer.py",)))
            self.assertTrue(q_def.ok and q_def.value is not None)
            self.assertFalse(any(n.kind == "file" for n in q_def.value.nodes))
            q_file = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(files=("part_ns/consumer.py",), kinds=("file",)))
            self.assertTrue(q_file.ok and q_file.value is not None)
            self.assertEqual([n.id for n in q_file.value.nodes], ["part_ns/consumer.py::__file__"])

            # __file__ IMPORTS traversal from bare file path
            tr_imp = cli.call(
                AST_TRAVERSE_EDGES_REF,
                TraverseEdgesInput(
                    seeds=("part_ns/consumer.py",),
                    direction=TraverseDirection.OUT,
                    edge_kinds=(EdgeKind.IMPORTS,),
                ),
            )
            self.assertTrue(tr_imp.ok and tr_imp.value is not None)
            self.assertEqual(tr_imp.value.resolution_status, ResolutionStatus.RESOLVED)
            imp_targets = {n.id for layer in tr_imp.value.layers for n in layer.nodes}
            self.assertIn("part_ns/provider.py::__file__", imp_targets)

            # Top-level CALLS (__file__) and headingless Markdown REFERENCES both resolve cleanly
            refs_top = cli.call("ast.refs", {"seeds": ("helper_top",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(refs_top.ok and refs_top.value is not None)
            ref_ids = {n.id for layer in refs_top.value.layers for n in layer.nodes}
            ref_files = {n.file_path for layer in refs_top.value.layers for n in layer.nodes}
            self.assertIn("part_ns/consumer.py::RESULT", ref_ids)
            self.assertIn("part_ns/consumer.py::__file__", ref_ids)
            self.assertIn("part_ns/headless.md", ref_files)

            # -v internal filter
            q_int = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(files=("part_ns/PartA.cs",), visibility="internal"))
            self.assertTrue(q_int.ok and q_int.value is not None)
            int_names = {n.name for n in q_int.value.nodes}
            self.assertIn("InternalBox", int_names)
            self.assertIn("HiddenWork", int_names)
            self.assertNotIn("Panel", int_names)

            # fn / def selector kind alias
            res_fn = cli.call(AST_RESOLVE_REF, ResolveInput(selectors=("fn helper_top", "def helper_top")))
            self.assertTrue(res_fn.ok and res_fn.value is not None)
            self.assertEqual(res_fn.value.results[0].status, ResolutionStatus.RESOLVED)
            self.assertEqual(res_fn.value.results[1].status, ResolutionStatus.RESOLVED)

            # Bare-selector overload slicing slices both overloads distinctly
            sl_ov = cli.call(AST_SLICE_PARTS_REF, SlicePartsInput(targets=("PartNs.Panel.Open",), part=SlicePartKind.OUTER))
            self.assertTrue(sl_ov.ok and sl_ov.value is not None)
            self.assertEqual(len(sl_ov.value.items), 2)
            self.assertNotEqual(sl_ov.value.items[0].symbol_id, sl_ov.value.items[1].symbol_id)
            self.assertNotEqual(sl_ov.value.items[0].content, sl_ov.value.items[1].content)

            # Self-call appears in layers at depth=1
            sc_out = cli.call("ast.callers", {"seeds": ("self_rec",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(sc_out.ok and sc_out.value is not None)
            self.assertTrue(any(l.depth == 1 and any(n.name == "self_rec" for n in l.nodes) for l in sc_out.value.layers))

            # Direction filter: callers(pong) must NOT leak reverse pong -> ping edge
            cal_in = cli.call("ast.callers", {"seeds": ("pong",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(cal_in.ok and cal_in.value is not None)
            for edge in cal_in.value.edges:
                self.assertEqual(edge.resolved_target_ids, ("part_ns/provider.py::pong",))

            # outline -m with filters keeps partial sibling ShowPublic even when PartA only has private InitPriv
            out_m = cli.call(
                AST_OUTLINE_REF,
                OutlineInput(files=("part_ns/PartA.cs",), visibility="public", kind="methods", merged=True),
            )
            self.assertTrue(out_m.ok and out_m.value is not None)
            self.assertIn("ShowPublic", out_m.value.render_text())
            self.assertNotIn("InitPriv", out_m.value.render_text())

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_cold_large_dirty_nonblocking_returns_stale_until_explicit_sync(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir / "bulk"
        p.mkdir(parents=True, exist_ok=True)
        for i in range(7):
            (p / f"m_{i}.py").write_text(f"def bulk_fn_{i}() -> int:\n    return {i}\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            # Cold empty DB with 7 > auto_sync_max_dirty_files(5): foreground find MUST NOT block or build DB
            q_stale = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_0"))
            self.assertTrue(q_stale.ok and q_stale.value is not None, f"q_stale failed: {q_stale}")
            self.assertTrue(q_stale.value.is_stale)
            self.assertGreaterEqual(q_stale.value.pending_dirty_files, 7)
            self.assertEqual(q_stale.value.ast_generation, 0)
            self.assertEqual(q_stale.value.total_matched, 0)
            self.assertIn("[INDEX NOT BUILT:", q_stale.value.render_text())
            self.assertFalse((self.sandbox.yscb_root / "storage.local" / "ast" / "index.db").exists())

            # Pure read-only ast.health_check reports db_missing without creating index.db
            from core.surface.sdk import HealthCheckInput, HealthCheckResult, TaskRef
            from core.surface.sdk.advanced import TaskId

            hc_ref = TaskRef(TaskId("ast.health_check"), HealthCheckInput, HealthCheckResult)
            hc_missing = cli.call(hc_ref, HealthCheckInput())
            self.assertTrue(hc_missing.ok and hc_missing.value is not None)
            self.assertEqual(hc_missing.value.status, "warn")
            self.assertEqual(hc_missing.value.items[0].code, "ast.db_missing")
            self.assertFalse((self.sandbox.yscb_root / "storage.local" / "ast" / "index.db").exists())

            # Explicit --sync catches up and resolves all 7 files
            q_fresh = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_0", sync=True))
            self.assertTrue(q_fresh.ok and q_fresh.value is not None, f"q_fresh failed: {q_fresh}")
            self.assertFalse(q_fresh.value.is_stale)
            self.assertEqual(q_fresh.value.total_matched, 1)
            self.assertGreaterEqual(q_fresh.value.ast_generation, 1)

            # After sync, ast.health_check reports ok
            hc_ok = cli.call(hc_ref, HealthCheckInput())
            self.assertTrue(hc_ok.ok and hc_ok.value is not None)
            self.assertEqual(hc_ok.value.status, "ok")

            # Comma-separated kinds filter (-k function,class) splits cleanly
            q_csv = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_0", kinds=("function,class",)))
            self.assertTrue(q_csv.ok and q_csv.value is not None, f"q_csv failed: {q_csv}")
            self.assertEqual(q_csv.value.total_matched, 1)
            self.assertEqual(q_csv.value.nodes[0].kind, "function")

            # Single-pass window pagination parity: limit, offset, offset >= total, limit=0, case-insensitive ASCII, since_gen
            q_page1 = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="BULK_FN_", limit=3, offset=0))
            self.assertTrue(q_page1.ok and q_page1.value is not None)
            self.assertEqual(q_page1.value.total_matched, 7)
            self.assertEqual(len(q_page1.value.nodes), 3)

            q_page2 = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="BULK_FN_", limit=3, offset=6))
            self.assertTrue(q_page2.ok and q_page2.value is not None)
            self.assertEqual(q_page2.value.total_matched, 7)
            self.assertEqual(len(q_page2.value.nodes), 1)

            q_past = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="BULK_FN_", limit=3, offset=99))
            self.assertTrue(q_past.ok and q_past.value is not None)
            self.assertEqual(q_past.value.total_matched, 7)
            self.assertEqual(len(q_past.value.nodes), 0)

            q_all = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_", limit=0, offset=0))
            self.assertTrue(q_all.ok and q_all.value is not None)
            self.assertEqual(q_all.value.total_matched, 7)
            self.assertEqual(len(q_all.value.nodes), 7)

            q_since_0 = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_", since_gen=0, limit=5))
            self.assertTrue(q_since_0.ok and q_since_0.value is not None)
            self.assertEqual(q_since_0.value.total_matched, 7)
            self.assertEqual(len(q_since_0.value.nodes), 5)

            q_since_hi = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="bulk_fn_", since_gen=999999, limit=5))
            self.assertTrue(q_since_hi.ok and q_since_hi.value is not None)
            self.assertEqual(q_since_hi.value.total_matched, 0)
            self.assertEqual(len(q_since_hi.value.nodes), 0)

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_cli_ux_like_escape_bare_name_progressive_disclosure_and_invalid_space(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir / "ux"
        p.mkdir(parents=True, exist_ok=True)
        long_doc = "A" * 140
        (p / "alpha.py").write_text(
            f"class FakeFilesystem:\n"
            f'    """{long_doc}"""\n'
            f"    def exists(self) -> bool:\n"
            f"        return True\n\n"
            f"class WidgetBox:\n"
            f"    def __init__(self) -> None:\n"
            f"        self._filesystem = None\n"
            f"    def render(self) -> int:\n"
            f"        return 1\n"
            f"    def close(self) -> None:\n"
            f"        pass\n"
            f"    def unused_leaf(self) -> None:\n"
            f"        pass\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "beta.py").write_text(
            "from ux.alpha import WidgetBox\n\n"
            "class Other:\n"
            "    def render(self) -> int:\n"
            "        return 2\n\n"
            "def driver() -> int:\n"
            "    box1 = WidgetBox()\n"
            "    box2 = WidgetBox()\n"
            "    x = len([1, 2])\n"
            "    return box1.render() + box2.render() + x\n",
            encoding="utf-8",
            newline="\n",
        )

        with self.client() as cli:
            # 1) LIKE wildcard '_' escaped + bare query matches s.name only (not s.fqn children)
            q_under = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="_filesystem"))
            self.assertTrue(q_under.ok and q_under.value is not None)
            self.assertEqual([n.name for n in q_under.value.nodes], ["_filesystem"])

            q_bare = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="WidgetBox"))
            self.assertTrue(q_bare.ok and q_bare.value is not None)
            self.assertEqual([n.name for n in q_bare.value.nodes], ["WidgetBox"])

            q_qual = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="WidgetBox."))
            self.assertTrue(q_qual.ok and q_qual.value is not None)
            self.assertGreaterEqual(q_qual.value.total_matched, 4)

            # 2) Progressive disclosure when truncated by limit
            q_trunc = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="", limit=2))
            self.assertTrue(q_trunc.ok and q_trunc.value is not None)
            txt_trunc = q_trunc.value.render_text()
            self.assertIn("showing 2 of", txt_trunc)
            self.assertIn("Top files by hits:", txt_trunc)
            self.assertIn("yscb ast outline <file>", txt_trunc)

            # 3) Unknown -s space emits explicit [WARNING] with available spaces (find + callers)
            q_bad_sp = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="WidgetBox", spaces=("pyfakefs",)))
            self.assertTrue(q_bad_sp.ok and q_bad_sp.value is not None)
            self.assertEqual(q_bad_sp.value.total_matched, 0)
            self.assertIn("[WARNING] Unknown space(s): pyfakefs", q_bad_sp.value.render_text())
            self.assertIn("project/source", q_bad_sp.value.render_text())

            c_bad_sp = cli.call("ast.callers", {"seeds": ("WidgetBox",), "spaces": ("pyfakefs",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(c_bad_sp.ok and c_bad_sp.value is not None)
            self.assertIn("[WARNING] Unknown space(s): pyfakefs", c_bad_sp.value.render_text())

            # 3b) -f file substring fallback & unmatched -f warning
            q_fsub = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="render", files=("alpha",)))
            self.assertTrue(q_fsub.ok and q_fsub.value is not None)
            self.assertEqual([n.file_path for n in q_fsub.value.nodes], ["ux/alpha.py"])

            q_fbad = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="render", files=("no_such_file_xyz",)))
            self.assertTrue(q_fbad.ok and q_fbad.value is not None)
            self.assertEqual(q_fbad.value.total_matched, 0)
            self.assertIn("[WARNING] File filter(s) matched 0 indexed files: no_such_file_xyz", q_fbad.value.render_text())

            # 4) 0-relation explicit message & multi-call-site collapse + --limit exposure
            c_zero = cli.call("ast.callers", {"seeds": ("WidgetBox.unused_leaf",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(c_zero.ok and c_zero.value is not None)
            self.assertIn("(0 matching relations found)", c_zero.value.render_text())

            c_multi = cli.call("ast.callers", {"seeds": ("WidgetBox",), "limit": 50}, output_type=TraverseEdgesOutput)
            self.assertTrue(c_multi.ok and c_multi.value is not None)
            txt_multi = c_multi.value.render_text()
            self.assertIn("Reached: 1 symbols across 1 files:", txt_multi)
            self.assertIn("L8, L9", txt_multi)

            # 5) Unresolved filter does not explode on unrelated builtins when ref_field_names is empty
            u_res = cli.call(
                AST_TRAVERSE_EDGES_REF,
                TraverseEdgesInput(
                    seeds=("WidgetBox",),
                    direction=TraverseDirection.IN,
                    edge_kinds=(EdgeKind.CALLS,),
                    status_filter=ResolutionStatus.UNRESOLVED,
                    limit=5,
                ),
            )
            self.assertTrue(u_res.ok and u_res.value is not None)
            self.assertFalse(any(e.target_expr == "len" for e in u_res.value.edges))

            # 6) Outline caps long doc_summary & slice formats ambiguous candidates line-by-line
            ol = cli.call(AST_OUTLINE_REF, OutlineInput(files=("ux/alpha.py",)))
            self.assertTrue(ol.ok and ol.value is not None)
            ol_txt = ol.value.render_text()
            self.assertIn("…", ol_txt)
            self.assertNotIn("A" * 120, ol_txt)

            sl_amb = cli.call(AST_SLICE_PARTS_REF, SlicePartsInput(targets=("render",)))
            self.assertTrue(sl_amb.ok and sl_amb.value is not None)
            sl_txt = sl_amb.value.render_text()
            self.assertIn("Ambiguous selector 'render'", sl_txt)
            self.assertIn("\n  - ", sl_txt)
            self.assertIn("Hint: re-run with '<file>::<fqn>'.", sl_txt)

    @test_timeout(45000)
    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_outline_folding_find_bottom_up_collapse_and_refs_imports_type_expr(self) -> None:
        _configure_l1_query_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir / "ux"
        p.mkdir(parents=True, exist_ok=True)
        (p / "defs.py").write_text(
            'MY_CONST = "const_val"\n'
            "class Profile:\n"
            "    def __init__(self):\n"
            "        self.alpha = 1\n"
            "        self.beta = 2\n"
            "    def profile_load(self):\n"
            "        return self.alpha\n"
            "    def profile_dump(self):\n"
            "        return self.beta\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "consumer.py").write_text(
            "from ux.defs import MY_CONST, Profile\n"
            "class Holder:\n"
            "    active: Profile\n"
            "    def load_profile(self):\n"
            "        return MY_CONST\n",
            encoding="utf-8",
            newline="\n",
        )
        # Large file (>150L) to test large: slice header & 8K lossless budget compaction
        big_lines = ["class BigClass:"]
        for i in range(1, 200):
            big_lines.append(f"    def method_{i:03d}(self, arg_alpha_{i}=1, arg_beta_{i}=2):")
            big_lines.append(f'        """Docstring for method {i}."""')
            big_lines.append("        return 1")
        (p / "big.py").write_text("\n".join(big_lines) + "\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            sync_res = cli.call(AST_SYNC_REF, SyncInput())
            self.assertTrue(sync_res.ok)

            # 1) Outline: total_lines tag, lossless field folding, and 8K lossless compaction preserving all symbols
            ol_small = cli.call(AST_OUTLINE_REF, OutlineInput(files=("ux/defs.py",)))
            self.assertTrue(ol_small.ok and ol_small.value is not None)
            txt_small = ol_small.value.render_text()
            self.assertIn("[python, 9L]", txt_small)
            self.assertIn("fields: alpha(L4), beta(L5)", txt_small)

            ol_big = cli.call(AST_OUTLINE_REF, OutlineInput(files=("ux/big.py",)))
            self.assertTrue(ol_big.ok and ol_big.value is not None)
            txt_big = ol_big.value.render_text()
            self.assertIn("-> large: slice]", txt_big)
            self.assertIn("method_001", txt_big)
            self.assertIn("method_199", txt_big)

            # 2) ast find: exact name ranks first + bottom-up collapse folds child matches into matched parent
            q_prof = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="Profile"))
            self.assertTrue(q_prof.ok and q_prof.value is not None)
            self.assertEqual(q_prof.value.nodes[0].name, "Profile")
            self.assertEqual(q_prof.value.nodes[0].kind, "class")
            txt_prof = q_prof.value.render_text()
            self.assertIn("(+2 methods)", txt_prof)
            # Holder is NOT matched, so its child method load_profile stays standalone
            self.assertIn("load_profile", txt_prof)
            self.assertNotIn("def profile_load", txt_prof)

            # Explicit -k method disables collapse and lists individual methods
            q_methods = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="profile", kinds=("method",)))
            self.assertTrue(q_methods.ok and q_methods.value is not None)
            m_names = {n.name for n in q_methods.value.nodes}
            self.assertTrue({"profile_load", "profile_dump", "load_profile"}.issubset(m_names))

            # 3) ast refs: discovers Python import_bindings for constant & type_expr field annotation for class
            r_const = cli.call("ast.refs", {"seeds": ("ux/defs.py::MY_CONST",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(r_const.ok and r_const.value is not None)
            self.assertTrue(
                any(n.file_path == "ux/consumer.py" for layer in r_const.value.layers for n in layer.nodes),
                f"Expected consumer.py import ref for MY_CONST: {r_const.value.render_text()}",
            )

            r_cls = cli.call("ast.refs", {"seeds": ("ux/defs.py::Profile",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(r_cls.ok and r_cls.value is not None)
            reached_names = {(n.file_path, n.name) for layer in r_cls.value.layers for n in layer.nodes}
            self.assertIn(("ux/consumer.py", "active"), reached_names)

            # 4) ast slice not-found hints return compact mini-outline (methods first + line spans)
            s_miss = cli.call(
                AST_SLICE_PARTS_REF,
                SlicePartsInput(targets=("ux/defs.py::Profile.nonexistent", "ux/defs.py::NoSuchSym")),
            )
            self.assertTrue(s_miss.ok and s_miss.value is not None)
            self.assertEqual(s_miss.value.exit_code(), 1)
            err_cls = s_miss.value.items[0].error
            self.assertIn("not found in 'ux/defs.py'", err_cls)
            self.assertIn("Available in Profile", err_cls)
            self.assertIn("methods:", err_cls)
            self.assertIn("profile_load(L", err_cls)
            self.assertIn("profile_dump(L", err_cls)
            self.assertIn("members:", err_cls)
            err_file = s_miss.value.items[1].error
            self.assertIn("Available in 'ux/defs.py':", err_file)
            self.assertIn("class Profile(L", err_file)

            # 5) ast grep: lock-free batch multi-literal scan across registered spaces (+ negative empty pattern)
            from yscb.ast.sdk import AST_GREP_REF, GrepInput

            g_out = cli.call(
                AST_GREP_REF,
                GrepInput(patterns=("MY_CONST",), grep=("profile_load", "NONEXISTENT_TOKEN_XYZ", r"\.tab")),
            )
            self.assertTrue(g_out.ok and g_out.value is not None)
            g_txt = g_out.value.render_text()
            self.assertIn("Literal 'MY_CONST' (2 files /", g_txt)
            self.assertIn("Literal 'profile_load' (1 files /", g_txt)
            self.assertIn("Literal 'NONEXISTENT_TOKEN_XYZ': 0 matches ===\n=== [4/4] Literal '\\.tab': 0 matches ===", g_txt)
            self.assertIn("exact literal substring matching (not regex)", g_txt)

            g_flt = cli.call(
                AST_GREP_REF,
                GrepInput(patterns=("my_const",), files=("consumer",), ftype=("py",), ignore_case=True),
            )
            self.assertTrue(g_flt.ok and g_flt.value is not None)
            self.assertEqual(g_flt.value.results[0].total_files, 1)
            self.assertEqual(g_flt.value.results[0].hits[0].file_path, "ux/consumer.py")

            g_empty = cli.call(AST_GREP_REF, GrepInput())
            self.assertFalse(g_empty.ok)
            self.assertEqual(g_empty.error.code, ErrorCode.CODEC_VALIDATION_FAILED)


class TestL1QueryAndGrepLogical(LogicalTestFixture):
    """Logical unit tests for L1 query/traversal chunking, polymorphic BFS, selector edge cases, and multi-space grep."""

    def test_traverse_and_query_nodes_over_1000_symbols_chunking(self) -> None:
        import sqlite3
        from types import SimpleNamespace
        from ast_engine.find_query import _resolve_file_filters, query_nodes_from_snapshot
        from ast_engine.graph_traversal import traverse_edges_from_snapshot
        from ast_engine.models import AstConfig
        from ast_engine.selector import _load_symbol_group_keys
        from ast_engine.store import AST_SCHEMA_MIGRATIONS

        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            n_targets = 1150
            file_rows = [("pkg/hub.py", "/source", "python", 1, "h_hub", "d_hub", "s_hub", 0, "", "[]", "[]", 1, 1)]
            sym_rows = [
                ("pkg/hub.py::hub", "pkg/hub.py", None, "hub", "hub", "[]", "function", "python",
                 1, "public", 1, 0, 0, 20, 1, 0, 2, 0, 2, "", "", None)
            ]
            edge_rows = []
            for i in range(n_targets):
                fp = f"pkg/f{i:04d}.py"
                fn = f"fn_{i}"
                sid = f"{fp}::{fn}"
                file_rows.append((fp, "/source", "python", 1, f"h{i}", f"d{i}", f"s{i}", 0, "", "[]", "[]", 1, 1))
                sym_rows.append(
                    (sid, fp, None, fn, fn, "[]", "function", "python", 1, "public", 1, 0, 0, 10, 1, 0, 1, 10, 1, "", "", None)
                )
                edge_rows.append(
                    ("pkg/hub.py", 0, i, 0, "pkg/hub.py::hub", sid, fp, "calls", 1, fn, 0, "resolved", 0, 10, 1, 0, 1, 10, fn)
                )
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                file_rows,
            )
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                sym_rows,
            )
            conn.executemany(
                "INSERT INTO edges (source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, start_byte, end_byte, start_line, "
                "start_col, end_line, end_col, snippet) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                edge_rows,
            )
            conn.executemany(
                "INSERT INTO folded_groups (group_key, symbol_id, file_path, is_primary) VALUES (?, ?, ?, ?)",
                [("g0", "pkg/f0000.py::fn_0", "pkg/f0000.py", 1), ("g_last", f"pkg/f{n_targets - 1:04d}.py::fn_{n_targets - 1}", f"pkg/f{n_targets - 1:04d}.py", 1)],
            )
            conn.commit()

            class _MemReader:
                def committed_gen(self) -> object:
                    return SimpleNamespace(value=1)

                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

                def query_one(self, sql: str, params: tuple[object, ...] = ()) -> tuple[object, ...] | None:
                    return conn.execute(sql, params).fetchone()

            rd = _MemReader()
            tr_out = traverse_edges_from_snapshot(
                rd,  # type: ignore[arg-type]
                TraverseEdgesInput(seeds=("pkg/hub.py::hub",), direction=TraverseDirection.OUT, edge_kinds=(EdgeKind.CALLS,), depth=2, limit=1500),
                AstConfig(max_traverse_nodes=1500),
                (),
                is_stale=False,
                pending_dirty=0,
            )
            self.assertEqual(tr_out.resolution_status, ResolutionStatus.RESOLVED)
            self.assertFalse(tr_out.truncated)
            self.assertEqual(len(tr_out.layers[0].nodes), n_targets)
            self.assertEqual(len(tr_out.edges), n_targets)

            all_paths = tuple(f"pkg/f{i:04d}.py" for i in range(n_targets))
            resolved, unmatched = _resolve_file_filters(rd, all_paths)  # type: ignore[arg-type]
            self.assertEqual(len(resolved), n_targets)
            self.assertEqual(unmatched, ())
            total_m, nodes, *_ = query_nodes_from_snapshot(rd, QueryNodesInput(files=all_paths, limit=2000), ())  # type: ignore[arg-type]
            self.assertEqual(total_m, n_targets)
            self.assertEqual(len(nodes), n_targets)
            gkeys = _load_symbol_group_keys(rd, [f"pkg/f{i:04d}.py::fn_{i}" for i in range(n_targets)])  # type: ignore[arg-type]
            self.assertEqual(set(gkeys.keys()), {"pkg/f0000.py::fn_0", f"pkg/f{n_targets - 1:04d}.py::fn_{n_targets - 1}"})
        finally:
            conn.close()

    def test_polymorphic_bfs_unresolved_pushdown_and_literal_bracket_selector(self) -> None:
        import sqlite3
        from ast_engine.graph_traversal import expand_polymorphic_overrides, query_unresolved_edges_for_seeds
        from ast_engine.models import CallableDetail, Span, SymbolNode, TypeDetail, ValueDetail
        from ast_engine.selector import resolve_selectors
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, encode_detail_json

        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            sp = Span(0, 10, 1, 0, 1, 10)
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/source', ?, 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [
                    ("gw.py", "python"), ("stripe.py", "python"), ("svc.py", "python"),
                    ("app/users/[id]/page.tsx", "typescript"), ("app/users/i/page.tsx", "typescript"), ("src/Foo.py", "python"),
                ],
            )
            abs_det = encode_detail_json(CallableDetail(arg_count=1, modifiers=("abstract",)))
            con_det = encode_detail_json(CallableDetail(arg_count=1))
            fld_det = encode_detail_json(ValueDetail(type_expr="PaymentGateway"))
            typ_det = encode_detail_json(TypeDetail(modifiers=("abstract",)))
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, ?, ?, ?, '[]', ?, ?, 1, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', ?)",
                [
                    ("gw.py::PaymentGateway", "gw.py", None, "PaymentGateway", "PaymentGateway", "class", "python", typ_det),
                    ("gw.py::PaymentGateway.charge", "gw.py", "gw.py::PaymentGateway", "charge", "PaymentGateway.charge", "method", "python", abs_det),
                    ("stripe.py::StripeGateway", "stripe.py", None, "StripeGateway", "StripeGateway", "class", "python", None),
                    ("stripe.py::StripeGateway.charge", "stripe.py", "stripe.py::StripeGateway", "charge", "StripeGateway.charge", "method", "python", con_det),
                    ("svc.py::OrderService", "svc.py", None, "OrderService", "OrderService", "class", "python", None),
                    ("svc.py::OrderService._gw", "svc.py", "svc.py::OrderService", "_gw", "OrderService._gw", "field", "python", fld_det),
                    ("svc.py::OrderService.checkout", "svc.py", "svc.py::OrderService", "checkout", "OrderService.checkout", "method", "python", con_det),
                    ("app/users/[id]/page.tsx::__file__", "app/users/[id]/page.tsx", None, "page.tsx", "__file__", "file", "typescript", None),
                    ("app/users/i/page.tsx::__file__", "app/users/i/page.tsx", None, "page.tsx", "__file__", "file", "typescript", None),
                    ("src/Foo.py::__file__", "src/Foo.py", None, "Foo.py", "__file__", "file", "python", None),
                ],
            )
            conn.execute(
                "INSERT INTO import_bindings (source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                "target_file, target_ids_json, resolution_status) "
                "VALUES ('svc.py', 'PaymentGateway', 'gw.PaymentGateway', 0, 0, 'gw.py', '[\"gw.py::PaymentGateway\"]', 'resolved')"
            )
            conn.executemany(
                "INSERT INTO edges (source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, start_byte, end_byte, start_line, "
                "start_col, end_line, end_col, snippet) VALUES (?, 0, ?, 0, ?, ?, ?, ?, 1, ?, 1, ?, 0, 10, 1, 0, 1, 10, '')",
                [
                    ("stripe.py", 0, "stripe.py::StripeGateway", "gw.py::PaymentGateway", "gw.py", "inherits", "PaymentGateway", "resolved"),
                    ("svc.py", 0, "svc.py::OrderService.checkout", None, None, "calls", "self._gw.charge_old", "unresolved"),
                ],
            )
            conn.commit()

            class _MemReader:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

            rd = _MemReader()
            charge_node = SymbolNode(
                "gw.py::PaymentGateway.charge", "charge", ("PaymentGateway",), "PaymentGateway.charge",
                "method", "python", sp, detail=CallableDetail(arg_count=1, modifiers=("abstract",)),
            )
            poly = expand_polymorphic_overrides(rd, (charge_node,))  # type: ignore[arg-type]
            self.assertEqual([n.id for n in poly["gw.py::PaymentGateway.charge"]], ["stripe.py::StripeGateway.charge"])

            gw_seed = SymbolNode("gw.py::PaymentGateway", "PaymentGateway", (), "PaymentGateway", "class", "python", sp)
            unres_in = query_unresolved_edges_for_seeds(rd, (gw_seed,), TraverseDirection.IN, (EdgeKind.CALLS,), ())  # type: ignore[arg-type]
            self.assertEqual([e.target_expr for e in unres_in], ["self._gw.charge_old"])
            chk_seed = SymbolNode("svc.py::OrderService.checkout", "checkout", ("OrderService",), "OrderService.checkout", "method", "python", sp)
            unres_out = query_unresolved_edges_for_seeds(rd, (chk_seed,), TraverseDirection.OUT, (EdgeKind.CALLS,), ())  # type: ignore[arg-type]
            self.assertEqual([e.target_expr for e in unres_out], ["self._gw.charge_old"])

            res_bracket = resolve_selectors(rd, ("[id]/page.tsx",))  # type: ignore[arg-type]
            self.assertEqual(res_bracket[0].status, ResolutionStatus.RESOLVED)
            self.assertEqual([t.id for t in res_bracket[0].targets], ["app/users/[id]/page.tsx::__file__"])
            res_case = resolve_selectors(rd, ("foo.py",))  # type: ignore[arg-type]
            self.assertEqual(res_case[0].status, ResolutionStatus.NOT_FOUND)
        finally:
            conn.close()

    def test_grep_bytes_fast_path_and_multi_space_same_rel_parity(self) -> None:
        from types import SimpleNamespace
        from ast_engine.grep_service import (
            _can_use_bytes_fast_path,
            _has_special_splitlines_eol,
            _scan_bytes_literal_hits,
            execute_space_grep,
        )
        from yscb.ast.sdk import GrepInput

        self.assertIsNotNone(_can_use_bytes_fast_path(("foo", "bar"), False))
        self.assertIsNone(_can_use_bytes_fast_path(("foo",), True))
        self.assertIsNone(_can_use_bytes_fast_path(("a\nb",), False))
        self.assertIsNone(_can_use_bytes_fast_path(("bad\ufffd",), False))
        for special_b in (b"a\rb\n", b"a\x0bb\n", b"a\x0cb\n", b"a\x1cb\n", b"a\xc2\x85b\n", b"a\xe2\x80\xa8b\n"):
            self.assertTrue(_has_special_splitlines_eol(special_b))
        normal_b = b"\xef\xbb\xbfalpha foo foo\r\nsecond\r\n  third foo  \nfourth foo"
        self.assertFalse(_has_special_splitlines_eol(normal_b))
        self.assertEqual(_scan_bytes_literal_hits(normal_b, b"foo"), (4, (1, 3, 4), "\ufeffalpha foo foo"))

        # Multi-space identical relative path ('README.md') across two distinct spaces must NEVER silently drop the second
        file_contents = {
            "project://sp_a/README.md": b"SHARED_TOKEN in space A\n",
            "project://sp_b/README.md": b"SHARED_TOKEN in space B\n",
        }
        entries_by_space = {
            "mod_a/docs": [SimpleNamespace(rel_path="README.md", abs_path="/ws/sp_a/README.md", size_bytes=24)],
            "mod_b/docs": [SimpleNamespace(rel_path="README.md", abs_path="/ws/sp_b/README.md", size_bytes=24)],
            "alias_a/docs": [SimpleNamespace(rel_path="README.md", abs_path="/ws/sp_a/README.md", size_bytes=24)],
        }
        abs_to_uri = {
            "/ws/sp_a": SemanticUri.parse("project://sp_a"),
            "/ws/sp_b": SemanticUri.parse("project://sp_b"),
            "/ws/sp_a/README.md": SemanticUri.parse("project://sp_a/README.md"),
            "/ws/sp_b/README.md": SemanticUri.parse("project://sp_b/README.md"),
        }

        class _MultiSpaceCtx:
            def __init__(self) -> None:
                self.cancel_token = CancellationToken()
                self.spaces = SimpleNamespace(
                    list_files=lambda sp, include_hashes=False: entries_by_space[sp],
                    list_files_many=lambda sps, include_hashes=False: tuple(entries_by_space[sp] for sp in sps),
                    resolve_uri=lambda sp, rel: SemanticUri.parse(f"project://{sp}/{rel}"),
                )
                self.vfs = SimpleNamespace(read_bytes=lambda uri: file_contents[str(uri)])

            def resolve_uri(self, raw: str) -> SemanticUri:
                return abs_to_uri[raw]

        g_out = execute_space_grep(
            _MultiSpaceCtx(),  # type: ignore[arg-type]
            GrepInput(patterns=("SHARED_TOKEN",)),
            ("mod_a/docs", "mod_b/docs", "alias_a/docs"),
            (),
        )
        # Distinct physical files from mod_a/docs and mod_b/docs are both scanned; duplicate abs_path in alias_a/docs deduped
        self.assertEqual(g_out.scanned_files, 2)
        self.assertEqual(g_out.results[0].total_files, 2)
        self.assertEqual(g_out.results[0].total_matches, 2)
        hit_paths = {h.file_path for h in g_out.results[0].hits}
        self.assertEqual(hit_paths, {"mod_a/docs:README.md", "mod_b/docs:README.md"})

    def test_grep_cache_vfs_generation_racy_clean_binary_and_fallback(self) -> None:
        import time
        from types import SimpleNamespace
        from core.surface.sdk import ErrorCode, YscbError
        from ast_engine.grep_service import GrepCache, execute_space_grep
        from yscb.ast.sdk import GrepInput

        old_mtime = time.time_ns() - 10_000_000_000
        fresh_mtime = time.time_ns()
        file_contents: dict[str, bytes] = {
            "project://sp/a.py": b"ALPHA_TOKEN = 1\n",
            "project://sp/bin.dat": b"\x00\x01ALPHA_TOKEN\x00",
            "project://sp/racy.py": b"RACY_TOKEN = 1\n",
            "fallback://sp/sub.py": b"FALLBACK_TOKEN = 1\n",
        }
        entries: list[SimpleNamespace] = [
            SimpleNamespace(rel_path="a.py", abs_path="/ws/sp/a.py", size_bytes=len(file_contents["project://sp/a.py"]), mtime_ns=old_mtime),
            SimpleNamespace(rel_path="bin.dat", abs_path="/ws/sp/bin.dat", size_bytes=len(file_contents["project://sp/bin.dat"]), mtime_ns=old_mtime),
            SimpleNamespace(rel_path="racy.py", abs_path="/ws/sp/racy.py", size_bytes=len(file_contents["project://sp/racy.py"]), mtime_ns=fresh_mtime),
            SimpleNamespace(rel_path="sub.py", abs_path="/ws/sp/sub.py", size_bytes=len(file_contents["fallback://sp/sub.py"]), mtime_ns=old_mtime),
        ]
        read_calls: list[str] = []
        resolve_calls: list[str] = []

        def _make_vfs() -> SimpleNamespace:
            def _read(uri: SemanticUri) -> bytes:
                s = str(uri)
                read_calls.append(s)
                if s == "project://sp/sub.py":
                    raise YscbError(ErrorCode.ACCESS_DENIED, "submount denied via root prefix")
                return file_contents[s]

            return SimpleNamespace(read_bytes=_read)

        class _CachedCtx:
            def __init__(self, vfs_obj: SimpleNamespace) -> None:
                self.cancel_token = CancellationToken()
                self.vfs = vfs_obj
                self.spaces = SimpleNamespace(
                    list_files=lambda sp, include_hashes=False: entries,
                    list_files_many=lambda sps, include_hashes=False: tuple(entries for _ in sps),
                    resolve_uri=lambda sp, rel: SemanticUri.parse(f"project://{sp}/{rel}"),
                )

            def resolve_uri(self, raw: str) -> SemanticUri:
                resolve_calls.append(raw)
                if raw == "/ws/sp":
                    return SemanticUri.parse("project://sp")
                if raw == "/ws/sp/sub.py":
                    return SemanticUri.parse("fallback://sp/sub.py")
                raise YscbError(ErrorCode.URI_UNDEFINED, raw)

        cache = GrepCache(max_files=8, max_bytes=1024)
        vfs1 = _make_vfs()
        ctx1 = _CachedCtx(vfs1)

        # Cold run: reads all 4 files (+ fallback retry for sub.py)
        out1 = execute_space_grep(
            ctx1,  # type: ignore[arg-type]
            GrepInput(patterns=("ALPHA_TOKEN", "RACY_TOKEN", "FALLBACK_TOKEN")),
            ("sp",),
            (),
            cache=cache,
        )
        self.assertEqual(out1.scanned_files, 4)
        self.assertEqual([r.total_matches for r in out1.results], [1, 1, 1])
        self.assertEqual(len(read_calls), 5)

        # Warm run on same VFS: only racy.py (< 2s mtime) re-reads; a.py, bin.dat, and fallback sub.py hit cache
        read_calls.clear()
        resolve_calls.clear()
        out2 = execute_space_grep(
            ctx1,  # type: ignore[arg-type]
            GrepInput(patterns=("ALPHA_TOKEN", "RACY_TOKEN", "FALLBACK_TOKEN")),
            ("sp",),
            (),
            cache=cache,
        )
        self.assertEqual(out2, out1)
        self.assertEqual(read_calls, ["project://sp/racy.py"])
        self.assertEqual(resolve_calls, [])

        # Modify a.py with new mtime_ns -> cache invalidates and reads fresh content
        file_contents["project://sp/a.py"] = b"ALPHA_TOKEN = 2\nALPHA_TOKEN = 3\n"
        entries[0] = SimpleNamespace(
            rel_path="a.py",
            abs_path="/ws/sp/a.py",
            size_bytes=len(file_contents["project://sp/a.py"]),
            mtime_ns=old_mtime + 1_000_000_000,
        )
        read_calls.clear()
        out3 = execute_space_grep(
            ctx1,  # type: ignore[arg-type]
            GrepInput(patterns=("ALPHA_TOKEN",)),
            ("sp",),
            (),
            cache=cache,
        )
        self.assertEqual(out3.results[0].total_matches, 2)
        self.assertIn("project://sp/a.py", read_calls)
        self.assertNotIn("project://sp/bin.dat", read_calls)

        # New ScopedVfs generation invalidates entire URI + blob cache atomically
        vfs2 = _make_vfs()
        ctx2 = _CachedCtx(vfs2)
        read_calls.clear()
        resolve_calls.clear()
        out4 = execute_space_grep(
            ctx2,  # type: ignore[arg-type]
            GrepInput(patterns=("ALPHA_TOKEN", "FALLBACK_TOKEN")),
            ("sp",),
            (),
            cache=cache,
        )
        self.assertEqual([r.total_matches for r in out4.results], [2, 1])
        self.assertEqual(len(read_calls), 5)
        self.assertTrue(len(resolve_calls) >= 2)

        # Byte-cap eviction and size-mismatch TOCTOU guard
        tiny_cache = GrepCache(max_files=2, max_bytes=20)
        file_contents["project://sp/a.py"] = b"ALPHA_TOKEN = 2\n"  # 16 bytes
        entries[:] = [
            SimpleNamespace(rel_path="a.py", abs_path="/ws/sp/a.py", size_bytes=16, mtime_ns=old_mtime),
            SimpleNamespace(rel_path="racy.py", abs_path="/ws/sp/racy.py", size_bytes=999, mtime_ns=old_mtime),
        ]
        read_calls.clear()
        execute_space_grep(ctx2, GrepInput(patterns=("ALPHA_TOKEN",)), ("sp",), (), cache=tiny_cache)  # type: ignore[arg-type]
        read_calls.clear()
        execute_space_grep(ctx2, GrepInput(patterns=("ALPHA_TOKEN",)), ("sp",), (), cache=tiny_cache)  # type: ignore[arg-type]
        # a.py hit cache (len==entry_size==16<=20); racy.py had size mismatch (len!=999) so not cached
        self.assertEqual(read_calls, ["project://sp/racy.py"])

    def test_grep_cache_state_overwrite_eviction_max_files_and_drift_recovery(self) -> None:
        from ast_engine.grep_service import _CachedFileBlob, _GrepCacheState

        def _blob(name: str, size: int) -> _CachedFileBlob:
            return _CachedFileBlob(
                file_uri=SemanticUri.parse(f"project://sp/{name}"),
                size_bytes=size,
                mtime_ns=1,
                raw_bytes=b"x" * size,
            )

        # Overwrite inflation must keep the overwritten key tracked in FIFO order
        st = _GrepCacheState(object(), max_files=4, max_bytes=100)
        st.put_blob("A", _blob("a.py", 60))
        st.put_blob("B", _blob("b.py", 30))
        self.assertEqual(set(st.blobs.keys()), {"A", "B"})
        self.assertEqual(list(st._blob_order), ["A", "B"])
        self.assertEqual(st._approx_bytes, 90)

        # Growing A to 80B evicts B, retains A, and re-enqueues A in _blob_order
        st.put_blob("A", _blob("a.py", 80))
        self.assertEqual(set(st.blobs.keys()), {"A"})
        self.assertEqual(list(st._blob_order), ["A"])
        self.assertEqual(st._approx_bytes, 80)

        # Subsequent C(30B) evicts A cleanly instead of hitting IndexError and wiping C
        st.put_blob("C", _blob("c.py", 30))
        self.assertEqual(set(st.blobs.keys()), {"C"})
        self.assertEqual(list(st._blob_order), ["C"])
        self.assertEqual(st._approx_bytes, 30)

        # Single-key overwrite exceeding max_bytes evicts the key without leaving residue
        st.put_blob("C", _blob("c.py", 120))
        self.assertEqual(st.blobs, {})
        self.assertEqual(st._approx_bytes, 0)

        # max_files cap evicts oldest entry in FIFO order
        st_files = _GrepCacheState(object(), max_files=2, max_bytes=1000)
        st_files.put_blob("F1", _blob("f1.py", 10))
        st_files.put_blob("F2", _blob("f2.py", 10))
        st_files.put_blob("F3", _blob("f3.py", 10))
        self.assertEqual(set(st_files.blobs.keys()), {"F2", "F3"})
        self.assertEqual(list(st_files._blob_order), ["F2", "F3"])
        self.assertEqual(st_files._approx_bytes, 20)

        st_files.put_blob("F2", _blob("f2.py", 15))
        self.assertEqual(set(st_files.blobs.keys()), {"F2", "F3"})
        self.assertEqual(st_files._approx_bytes, 25)
        st_files.put_blob("F4", _blob("f4.py", 10))
        self.assertEqual(set(st_files.blobs.keys()), {"F3", "F4"})
        self.assertEqual(list(st_files._blob_order), ["F3", "F4"])
        self.assertEqual(st_files._approx_bytes, 20)

        # Positive _approx_bytes drift recalculates exact bytes and preserves the newly written key
        st_drift = _GrepCacheState(object(), max_files=4, max_bytes=100)
        st_drift.put_blob("D1", _blob("d1.py", 20))
        st_drift.put_blob("D2", _blob("d2.py", 20))
        st_drift._approx_bytes = 500
        st_drift.put_blob("D3", _blob("d3.py", 30))
        self.assertEqual(set(st_drift.blobs.keys()), {"D3"})
        self.assertEqual(list(st_drift._blob_order), ["D3"])
        self.assertEqual(st_drift._approx_bytes, 30)

        # Drift combined with orphaned keys still over max_bytes evicts non-target keys and resyncs FIFO
        st_orphan = _GrepCacheState(object(), max_files=4, max_bytes=100)
        st_orphan.put_blob("O1", _blob("o1.py", 60))
        st_orphan.put_blob("O2", _blob("o2.py", 30))
        st_orphan._blob_order.clear()
        st_orphan._approx_bytes = 300
        st_orphan.put_blob("O3", _blob("o3.py", 50))
        self.assertIn("O3", st_orphan.blobs)
        self.assertEqual(set(st_orphan.blobs.keys()), {"O2", "O3"})
        self.assertEqual(list(st_orphan._blob_order), ["O2", "O3"])
        self.assertEqual(st_orphan._approx_bytes, 80)

    def test_grep_stage_helpers_collect_cached_read_and_scan_boundaries(self) -> None:
        from types import SimpleNamespace
        from core.surface.sdk import ErrorCode, YscbError
        from ast_engine.grep_service import (
            _MAX_GREP_FILE_BYTES,
            _CachedFileBlob,
            _GrepCacheState,
            _build_grep_results,
            _collect_grep_targets,
            _read_file_bytes_cached,
            _scan_file_patterns,
        )

        # 1. _collect_grep_targets: multi-dir/ext/prefix filters, size bounds, missing space skip, URI fallbacks
        resolve_log: list[str] = []
        entries_map = {
            "sp_main": [
                SimpleNamespace(rel_path="pkg\\keep.py", abs_path="/ws/root/pkg\\keep.py", size_bytes=20, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/empty.py", abs_path="/ws/root/pkg/empty.py", size_bytes=0, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/huge.py", abs_path="/ws/root/pkg/huge.py", size_bytes=_MAX_GREP_FILE_BYTES + 1, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/skip.md", abs_path="/ws/root/pkg/skip.md", size_bytes=12, mtime_ns=100),
                SimpleNamespace(rel_path="other/drop.py", abs_path="/ws/root/other/drop.py", size_bytes=12, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/dir_fb1.py", abs_path="/alt/sub/dir_fb1.py", size_bytes=15, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/dir_fb2.py", abs_path="/alt/sub/dir_fb2.py", size_bytes=15, mtime_ns=100),
                SimpleNamespace(rel_path="pkg/space_fb.py", abs_path="/unmapped/space_fb.py", size_bytes=15, mtime_ns=100),
            ],
        }

        def _list_files(sp: str, include_hashes: bool = False) -> list[SimpleNamespace]:
            if sp == "sp_missing":
                raise YscbError(ErrorCode.SPACE_NOT_FOUND, sp)
            return entries_map[sp]

        def _resolve_uri(raw: str) -> SemanticUri:
            resolve_log.append(raw)
            if raw == "/ws/root":
                return SemanticUri.parse("project://root")
            if raw == "/alt/sub":
                return SemanticUri.parse("project://alt_sub")
            raise YscbError(ErrorCode.URI_UNDEFINED, raw)

        ctx = SimpleNamespace(
            cancel_token=CancellationToken(),
            spaces=SimpleNamespace(
                list_files=_list_files,
                list_files_many=lambda sps, include_hashes=False: tuple(_list_files(sp, include_hashes=include_hashes) for sp in sps),
                resolve_uri=lambda sp, rel: SemanticUri.parse(f"project://{sp}/{rel}"),
            ),
            vfs=SimpleNamespace(read_bytes=lambda uri: b""),
            resolve_uri=_resolve_uri,
        )
        cache_state = _GrepCacheState(ctx.vfs, max_files=16, max_bytes=4096)
        targets = _collect_grep_targets(
            ctx,  # type: ignore[arg-type]
            ("sp_missing", "sp_main"),
            ("pkg/",),
            ("py",),
            cache_state,
        )
        self.assertEqual(
            set(targets.keys()),
            {
                ("sp_main", "pkg/keep.py"),
                ("sp_main", "pkg/dir_fb1.py"),
                ("sp_main", "pkg/dir_fb2.py"),
                ("sp_main", "pkg/space_fb.py"),
            },
        )
        self.assertEqual(str(targets[("sp_main", "pkg/keep.py")][0]), "project://root/pkg/keep.py")
        self.assertTrue(targets[("sp_main", "pkg/keep.py")][5])
        self.assertEqual(str(targets[("sp_main", "pkg/dir_fb1.py")][0]), "project://alt_sub/dir_fb1.py")
        self.assertFalse(targets[("sp_main", "pkg/dir_fb1.py")][5])
        self.assertEqual(resolve_log.count("/alt/sub"), 1)
        self.assertEqual(str(targets[("sp_main", "pkg/space_fb.py")][0]), "project://sp_main/pkg/space_fb.py")

        # 2. _read_file_bytes_cached: binary cache hit, late NUL (>4096B), racy-clean eviction, TOCTOU & read-error eviction
        vfs_reads: list[str] = []
        payloads: dict[str, bytes] = {
            "project://sp/bin.dat": b"abc\x00def",
            "project://sp/late_nul.txt": (b"a" * 4100) + b"\x00tail",
            "project://sp/racy.py": b"fresh_racy",
            "project://sp/toctou.py": b"changed_size",
        }

        def _vfs_read(uri: SemanticUri) -> bytes:
            s = str(uri)
            vfs_reads.append(s)
            if s == "project://sp/gone.py":
                raise YscbError(ErrorCode.URI_UNDEFINED, s)
            return payloads[s]

        read_ctx = SimpleNamespace(
            vfs=SimpleNamespace(read_bytes=_vfs_read),
            resolve_uri=lambda raw: SemanticUri.parse(f"project://{raw}"),
        )
        r_state = _GrepCacheState(read_ctx.vfs, max_files=16, max_bytes=16384)
        cutoff = 10_000

        bin_target = (SemanticUri.parse("project://sp/bin.dat"), "/ws/bin.dat", "/ws/bin.dat", 7, 5_000, False)
        self.assertIsNone(_read_file_bytes_cached(read_ctx, "sp", "bin.dat", bin_target, r_state, r_state.blobs, cutoff))  # type: ignore[arg-type]
        self.assertIn("/ws/bin.dat", r_state.blobs)
        self.assertIsNone(r_state.blobs["/ws/bin.dat"].raw_bytes)
        vfs_reads.clear()
        self.assertIsNone(_read_file_bytes_cached(read_ctx, "sp", "bin.dat", bin_target, r_state, r_state.blobs, cutoff))  # type: ignore[arg-type]
        self.assertEqual(vfs_reads, [])

        late_target = (SemanticUri.parse("project://sp/late_nul.txt"), "/ws/late.txt", "/ws/late.txt", 4105, 5_000, False)
        late_bytes = _read_file_bytes_cached(read_ctx, "sp", "late_nul.txt", late_target, r_state, r_state.blobs, cutoff)  # type: ignore[arg-type]
        self.assertEqual(late_bytes, payloads["project://sp/late_nul.txt"])

        r_state.put_blob("/ws/racy.py", _CachedFileBlob(SemanticUri.parse("project://sp/racy.py"), 10, 5_000, b"stale_racy"))
        racy_target = (SemanticUri.parse("project://sp/racy.py"), "/ws/racy.py", "/ws/racy.py", 10, 15_000, False)
        self.assertEqual(_read_file_bytes_cached(read_ctx, "sp", "racy.py", racy_target, r_state, r_state.blobs, cutoff), b"fresh_racy")  # type: ignore[arg-type]
        self.assertNotIn("/ws/racy.py", r_state.blobs)

        r_state.put_blob("/ws/toctou.py", _CachedFileBlob(SemanticUri.parse("project://sp/toctou.py"), 5, 5_000, b"stale"))
        toctou_target = (SemanticUri.parse("project://sp/toctou.py"), "/ws/toctou.py", "/ws/toctou.py", 99, 5_000, False)
        self.assertEqual(_read_file_bytes_cached(read_ctx, "sp", "toctou.py", toctou_target, r_state, r_state.blobs, cutoff), b"changed_size")  # type: ignore[arg-type]
        self.assertNotIn("/ws/toctou.py", r_state.blobs)

        r_state.put_blob("/ws/gone.py", _CachedFileBlob(SemanticUri.parse("project://sp/gone.py"), 4, 4_000, b"old!"))
        gone_target = (SemanticUri.parse("project://sp/gone.py"), "/ws/gone.py", "/ws/gone.py", 4, 5_000, False)
        self.assertIsNone(_read_file_bytes_cached(read_ctx, "sp", "gone.py", gone_target, r_state, r_state.blobs, cutoff))  # type: ignore[arg-type]
        self.assertNotIn("/ws/gone.py", r_state.blobs)

        # 3. _scan_file_patterns (special bare-CR multi-pattern + ignore_case) & _build_grep_results limit
        per_pat = {"Alpha": 0, "Beta": 0}
        raw_hits: dict[str, list[object]] = {"Alpha": [], "Beta": []}
        _scan_file_patterns(
            b"Alpha one\rBeta two\rAlpha Beta",
            "sp",
            "cr.py",
            {"cr.py": 1},
            None,
            (("Alpha", b"Alpha"), ("Beta", b"Beta")),
            (("Alpha", "Alpha"), ("Beta", "Beta")),
            False,
            per_pat,
            raw_hits,  # type: ignore[arg-type]
        )
        self.assertEqual(per_pat, {"Alpha": 2, "Beta": 2})
        self.assertEqual(raw_hits["Alpha"][0].lines, (1, 3))  # type: ignore[attr-defined]
        self.assertEqual(raw_hits["Beta"][0].lines, (2, 3))  # type: ignore[attr-defined]

        per_ic = {"Alpha": 0}
        hits_ic: dict[str, list[object]] = {"Alpha": []}
        _scan_file_patterns(
            b"alpha line\nALPHA line\n",
            "sp",
            "ic.py",
            {"ic.py": 2},
            None,
            None,
            (("Alpha", "alpha"),),
            True,
            per_ic,
            hits_ic,  # type: ignore[arg-type]
        )
        self.assertEqual(per_ic["Alpha"], 2)
        self.assertEqual(hits_ic["Alpha"][0].file_path, "sp:ic.py")  # type: ignore[attr-defined]
        res = _build_grep_results(("Alpha", "Beta"), raw_hits, per_pat, limit=1)  # type: ignore[arg-type]
        self.assertEqual([r.total_matches for r in res], [2, 2])
        self.assertEqual([r.omitted_files for r in res], [0, 0])
