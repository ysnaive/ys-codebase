"""Integration tests for L1 selector resolution, queries, traversal, tri-state catch-up, and CLI surface."""

from __future__ import annotations

from core.surface.sdk.advanced import TaskId
from dev.testing import WorkspaceTestFixture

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


class TestS02S05QueriesAndSelectors(WorkspaceTestFixture):
    """End-to-end verification of S02 -m, S05 ambiguity, overload disambiguation, polymorphic callees, and bare slice."""

    def test_s02_s05_partial_merge_ambiguity_polymorphic_and_bare_slice(self) -> None:
        p = self.sandbox.project_dir
        (p / "ui").mkdir(parents=True, exist_ok=True)
        (p / "billing").mkdir(parents=True, exist_ok=True)
        (p / "core_a").mkdir(parents=True, exist_ok=True)

        # S02: C# partial class across 2 files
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

        # S05: Cross-type ambiguous 'close' + polymorphic PaymentGateway.charge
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

            # S02: outline -m folds sibling partial methods with source_file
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
            self.assertIn("[csharp, merged]", rendered_m)
            self.assertIn("Focus", rendered_m)
            self.assertIn("Window.Events.cs", rendered_m)
            self.assertIn("Measure", rendered_m)

            # S05: AMBIGUOUS bare 'close' -> exit_code=1
            amb_out = cli.call("ast.callers", {"seeds": ("close",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(amb_out.ok and amb_out.value is not None)
            amb_val = amb_out.value
            self.assertEqual(amb_val.resolution_status, ResolutionStatus.AMBIGUOUS)
            self.assertEqual(amb_val.exit_code(), 1)
            self.assertGreaterEqual(len(amb_val.ambiguous_candidates), 2)
            self.assertIn("[AMBIGUOUS]", amb_val.render_text())

            # S05: Overload disambiguation on Window.Open(string, int) vs Window.Open()
            res_ov = cli.call(
                AST_RESOLVE_REF,
                ResolveInput(selectors=("UITK.Window.Open(string, int)", "UITK.Window.Open()")),
            )
            self.assertTrue(res_ov.ok and res_ov.value is not None)
            self.assertEqual(res_ov.value.results[0].status, ResolutionStatus.RESOLVED)
            self.assertEqual(res_ov.value.results[1].status, ResolutionStatus.RESOLVED)
            self.assertNotEqual(res_ov.value.results[0].targets[0].id, res_ov.value.results[1].targets[0].id)

            # S05: callees on OrderService.checkout expands PaymentGateway.charge implementations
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


class TestS07S08CatchupAuditAndClean(WorkspaceTestFixture):
    """End-to-end verification of S07 tri-state catch-up, S08 audit/refs, and ast.clean."""

    def test_s07_s08_tristate_catchup_audit_refs_and_clean(self) -> None:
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
            # S07 cold start: query_nodes auto-creates DB without prior ast.sync
            q0 = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(min_lines=20, kinds=("function",)))
            self.assertTrue(q0.ok and q0.value is not None, f"q0 failed: {q0}")
            self.assertFalse(q0.value.is_stale, f"q0 stale: {q0.value}")
            if [n.name for n in q0.value.nodes] != ["long_compute"]:
                all_q = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(include_markup=True))
                st_dbg = cli.call(AST_STATUS_REF, StatusInput())
                self.fail(f"q0={q0.value} | all={all_q.value} | status={st_dbg.value}")

            # S08: find --orphans-only catches _orphan_recursive (ignores self-call, excludes exported)
            q_orph = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(orphans_only=True, kinds=("function",)))
            self.assertTrue(q_orph.ok and q_orph.value is not None)
            orph_names = {n.name for n in q_orph.value.nodes}
            self.assertIn("_orphan_recursive", orph_names)
            self.assertNotIn("long_compute", orph_names)

            # ast callers on self-recursive helper preserves self-call edge
            self_call = cli.call("ast.callers", {"seeds": ("_orphan_recursive",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(self_call.ok and self_call.value is not None)
            self.assertTrue(any(e.source_id == t for e in self_call.value.edges for t in e.resolved_target_ids))

            # S08: traverse --status-filter unresolved catches broken self._stack.close_all()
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

            # S08: ast refs detects cross-space Markdown reference to _orphan_recursive
            refs_out = cli.call("ast.refs", {"seeds": ("_orphan_recursive",)}, output_type=TraverseEdgesOutput)
            self.assertTrue(refs_out.ok and refs_out.value is not None)
            ref_files = {n.file_path for layer in refs_out.value.layers for n in layer.nodes}
            self.assertIn("docs/notes.md", ref_files)

            # S07: 2 dirty files (<= 5) -> auto catch-up sync inside lock=None query (zero lock reentrancy!)
            (p / "pkg" / "extra_1.py").write_text("def extra_one() -> int:\n    return 1\n", encoding="utf-8")
            (p / "pkg" / "extra_2.py").write_text("def extra_two() -> int:\n    return 2\n", encoding="utf-8")
            sc1 = cli.call("core.space.scan", {"space_id": "ast/source", "force": True})
            self.assertTrue(sc1.ok)
            q_auto = cli.call(AST_QUERY_NODES_REF, QueryNodesInput(query="extra_two"))
            self.assertTrue(q_auto.ok and q_auto.value is not None)
            self.assertFalse(q_auto.value.is_stale)
            self.assertEqual([n.name for n in q_auto.value.nodes], ["extra_two"])

            # S07: 7 dirty files (> 5) -> stale snapshot without sync; --sync catches up
            for idx in range(7):
                (p / "pkg" / f"bulk_{idx}.py").write_text(f"def bulk_fn_{idx}() -> int:\n    return {idx}\n", encoding="utf-8")
            sc2 = cli.call("core.space.scan", {"space_id": "ast/source", "force": True})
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

            # ast.clean requires GATED approval & removes DB cleanly, resets cursors, and status reports db_exists=False
            cl_denied = cli.call(AST_CLEAN_REF, CleanInput(), force_cold=True)
            self.assertFalse(cl_denied.ok)
            cl = cli.call(
                AST_CLEAN_REF,
                CleanInput(),
                force_cold=True,
                approval_scope=frozenset({TaskId("ast.clean")}),
            )
            self.assertTrue(cl.ok and cl.value is not None, f"clean failed: {cl}")
            self.assertTrue(cl.value.db_removed)
            st = cli.call(AST_STATUS_REF, StatusInput())
            self.assertTrue(st.ok and st.value is not None)
            self.assertFalse(st.value.db_exists)
            # Re-sync after clean rebuilds cleanly
            re_s = cli.call(AST_SYNC_REF, SyncInput())
            self.assertTrue(re_s.ok and re_s.value is not None)
            self.assertEqual(re_s.value.relink_mode, "rebuild")
