"""L1 SQLite WAL 5-table store, 4-Pass deterministic linker, and S06 two-phase relink tests."""

from __future__ import annotations

import sqlite3

from dev.testing import LogicalTestFixture, WorkspaceTestFixture, assert_outcome_ok

from ast_engine.grammar_registry import GrammarRegistry
from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
from ast_engine.linker import run_full_4pass_link
from ast_engine.models import (
    AstContributesSpec,
    EdgeKind,
    ImportSpec,
    LanguageSpec,
    ReceiverAliasesSpec,
    ResolutionStatus,
    Span,
    SymbolFoldingSpec,
)
import yscb.ast.sdk as ast_sdk


class TestLinker4PassLogical(LogicalTestFixture):
    """Logical tests for Pass 1 folding, Pass 2 multi-hop barrels, Pass 3 cyclic DAG, and Pass 4."""

    def test_cyclic_inheritance_barrel_and_partial_folding(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(
                        extensions=(".py",),
                        barrel_filenames=("__init__.py",),
                        receiver_aliases=ReceiverAliasesSpec(self_aliases=("self",), super_aliases=("super",)),
                    ),
                    "csharp": LanguageSpec(
                        extensions=(".cs",),
                        symbol_folding=SymbolFoldingSpec(partial_modifier="partial"),
                    ),
                }
            )
        )
        # Cyclic inheritance A(B) <-> B(A) + multi-hop barrel pkg/__init__.py -> pkg/impl.py
        files = {
            "pkg/impl.py": LinkFileRecord(
                "pkg/impl.py", "/source", "python", True, False, "d1", ("ping",), (),
                (LinkSymbolHeader("pkg/impl.py::ping", "pkg/impl.py", None, "ping", "ping", (), "function", "python", True, "public", True, False, sp, arg_count=0),),
                (),
            ),
            "pkg/__init__.py": LinkFileRecord(
                "pkg/__init__.py", "/source", "python", True, True, "d2", ("ping",),
                (ImportSpec("ping", ".impl.ping", sp, relative_level=1, flags=("reexport",)),),
                (), (),
            ),
            "app.py": LinkFileRecord(
                "app.py", "/source", "python", True, False, "d3", ("A", "B"),
                (ImportSpec("ping", "pkg.ping", sp, relative_level=0),),
                (
                    LinkSymbolHeader("app.py::A", "app.py", None, "A", "A", (), "class", "python", True, "public", True, False, sp, bases=("B",)),
                    LinkSymbolHeader("app.py::B", "app.py", None, "B", "B", (), "class", "python", True, "public", True, False, sp, bases=("A",)),
                    LinkSymbolHeader("app.py::B.run", "app.py", "app.py::B", "run", "B.run", ("B",), "method", "python", True, "public", False, False, sp, arg_count=0),
                ),
                (
                    LinkRawEdge(0, "app.py::A", "B", EdgeKind.INHERITS, True, sp),
                    LinkRawEdge(1, "app.py::B", "A", EdgeKind.INHERITS, True, sp),
                    LinkRawEdge(2, "app.py::B.run", "ping", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
            "WinA.cs": LinkFileRecord(
                "WinA.cs", "/source", "csharp", True, False, "d4", ("Win",), (),
                (LinkSymbolHeader("WinA.cs::Win", "WinA.cs", None, "Win", "Win", (), "class", "csharp", True, "public", True, True, sp),),
                (),
            ),
            "WinB.cs": LinkFileRecord(
                "WinB.cs", "/source", "csharp", True, False, "d5", ("Win",), (),
                (LinkSymbolHeader("WinB.cs::Win", "WinB.cs", None, "Win", "Win", (), "class", "csharp", True, "public", True, True, sp),),
                (),
            ),
        }
        out = run_full_4pass_link(files, reg)
        # Barrel resolved ping from app.py -> pkg/impl.py::ping
        app_calls = [e for e in out.edges_by_file["app.py"] if e.edge_kind == EdgeKind.CALLS]
        self.assertEqual(len(app_calls), 1)
        self.assertEqual(app_calls[0].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(app_calls[0].target_id, "pkg/impl.py::ping")
        # Partial folding generated folded_groups + bidirectional MERGES_WITH
        self.assertEqual(len(out.folded_groups), 2)
        merges_a = [e for e in out.edges_by_file["WinA.cs"] if e.edge_kind == EdgeKind.MERGES_WITH]
        self.assertEqual(len(merges_a), 1)
        self.assertEqual(merges_a[0].target_id, "WinB.cs::Win")


class TestL1SyncAndS06Healing(WorkspaceTestFixture):
    """End-to-end S06 two-phase relinking, UNRESOLVED->RESOLVED healing, and --rebuild parity."""

    def _read_db_edges(self) -> list[tuple[object, ...]]:
        db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
        conn = sqlite3.connect(str(db_p))
        try:
            return conn.execute(
                "SELECT source_file, is_synthetic, source_id, target_id, edge_kind, target_expr, resolution_status "
                "FROM edges ORDER BY source_file, is_synthetic, source_id, edge_kind, target_expr, target_id"
            ).fetchall()
        finally:
            conn.close()

    def test_s06_body_only_contract_relink_healing_and_rebuild_parity(self) -> None:
        app_dir = self.sandbox.project_dir / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "metrics.py").write_text("def other() -> None:\n    pass\n", encoding="utf-8", newline="\n")
        (app_dir / "runner.py").write_text(
            "from app.metrics import record_latency\n\ndef run(ms: float) -> None:\n    record_latency(ms)\n",
            encoding="utf-8",
            newline="\n",
        )
        # Binary file should be skipped by extension filter
        (app_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        # Same-filename different-dir isolation
        (self.sandbox.project_dir / "a").mkdir(parents=True, exist_ok=True)
        (self.sandbox.project_dir / "b").mkdir(parents=True, exist_ok=True)
        (self.sandbox.project_dir / "a" / "util.py").write_text("def a_fn() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (self.sandbox.project_dir / "b" / "util.py").write_text("def b_fn() -> int:\n    return 2\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            # T0: initial cold rebuild -> unresolved call edge
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s0.relink_mode, "rebuild")
            self.assertEqual(s0.ast_generation, 1)
            edges_t0 = self._read_db_edges()
            unres = [e for e in edges_t0 if e[5] == "record_latency" and e[4] == "calls"]
            self.assertEqual(len(unres), 1, f"s0={s0}, edges_t0={edges_t0}")
            self.assertEqual(unres[0][6], "unresolved")

            # Noop check
            s_noop = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s_noop.relink_mode, "noop")
            self.assertEqual(s_noop.ast_generation, 1)

            # T1: body-only edit to runner.py -> body_only fast path
            (app_dir / "runner.py").write_text(
                "from app.metrics import record_latency\n\ndef run(ms: float) -> None:\n    # log comment\n    record_latency(ms + 1.0)\n",
                encoding="utf-8",
                newline="\n",
            )
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "body_only")
            self.assertEqual(s1.parsed_files, 1)
            self.assertEqual(s1.rewritten_edge_files, 1)
            self.assertEqual(s1.ast_generation, 2)

            # T2: add record_latency in app/metrics.py + delete a/util.py -> contract_relink heals UNRESOLVED -> RESOLVED
            (app_dir / "metrics.py").write_text(
                "def other() -> None:\n    pass\n\ndef record_latency(ms: float) -> None:\n    pass\n",
                encoding="utf-8",
                newline="\n",
            )
            (self.sandbox.project_dir / "a" / "util.py").unlink()
            s2 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s2.relink_mode, "contract_relink")
            self.assertEqual(s2.parsed_files, 1)
            self.assertEqual(s2.deleted_files, 1)
            self.assertEqual(s2.ast_generation, 3)

            edges_t2 = self._read_db_edges()
            healed = [e for e in edges_t2 if e[5] == "record_latency" and e[4] == "calls"]
            self.assertEqual(len(healed), 1)
            self.assertEqual(healed[0][6], "resolved")
            self.assertEqual(healed[0][3], "app/metrics.py::record_latency")
            # b/util.py must remain intact while a/util.py is gone
            self.assertFalse(any(e[0] == "a/util.py" for e in edges_t2))
            st_after = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(st_after.total_files, 3)

            # T3: full --rebuild must produce bit-for-bit identical edges table
            s3 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s3.relink_mode, "rebuild")
            self.assertEqual(self._read_db_edges(), edges_t2)
