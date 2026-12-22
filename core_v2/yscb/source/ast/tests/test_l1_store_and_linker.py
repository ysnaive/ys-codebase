"""L1 SQLite WAL 5-table store, 4-Pass deterministic linker, and S06 two-phase relink tests."""

from __future__ import annotations

from pathlib import Path
import sqlite3

from core.surface.sdk.advanced import TaskId
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, assert_outcome_ok, requires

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

    def test_generics_rel_init_2hop_wildcard_barrel_and_cpp_dir_pair(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(extensions=(".py",), barrel_filenames=("__init__.py",)),
                    "typescript": LanguageSpec(extensions=(".ts",), barrel_filenames=("index.ts",)),
                    "cpp": LanguageSpec(
                        extensions=(".h", ".cpp"),
                        symbol_folding=SymbolFoldingSpec(header_extensions=(".h",), impl_extensions=(".cpp",)),
                    ),
                }
            )
        )
        files = {
            # Python from . import Helper & from .. import TopSym against __init__.py
            "pkg/__init__.py": LinkFileRecord(
                "pkg/__init__.py", "/source", "python", True, True, "p0", ("TopSym",), (),
                (LinkSymbolHeader("pkg/__init__.py::TopSym", "pkg/__init__.py", None, "TopSym", "TopSym", (), "function", "python", True, "public", True, False, sp, arg_count=0),),
                (),
            ),
            "pkg/sub/__init__.py": LinkFileRecord(
                "pkg/sub/__init__.py", "/source", "python", True, True, "p1", ("Helper",), (),
                (LinkSymbolHeader("pkg/sub/__init__.py::Helper", "pkg/sub/__init__.py", None, "Helper", "Helper", (), "function", "python", True, "public", True, False, sp, arg_count=0),),
                (),
            ),
            "pkg/sub/worker.py": LinkFileRecord(
                "pkg/sub/worker.py", "/source", "python", True, False, "p2", (),
                (
                    ImportSpec("Helper", ".Helper", sp, relative_level=1),
                    ImportSpec("TopSym", "..TopSym", sp, relative_level=2),
                ),
                (LinkSymbolHeader("pkg/sub/worker.py::run", "pkg/sub/worker.py", None, "run", "run", (), "function", "python", True, "public", False, False, sp, arg_count=0),),
                (
                    LinkRawEdge(0, "pkg/sub/worker.py::run", "Helper", EdgeKind.CALLS, True, sp, arg_count=0),
                    LinkRawEdge(1, "pkg/sub/worker.py::run", "TopSym", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
            # 2-hop TS export * wildcard barrels + multiple export * disambiguation
            "ts/a.ts": LinkFileRecord(
                "ts/a.ts", "/source", "typescript", True, False, "t1", ("alpha",), (),
                (LinkSymbolHeader("ts/a.ts::alpha", "ts/a.ts", None, "alpha", "alpha", (), "function", "typescript", True, "public", True, False, sp, arg_count=0),),
                (),
            ),
            "ts/b.ts": LinkFileRecord(
                "ts/b.ts", "/source", "typescript", True, False, "t2", ("beta",), (),
                (LinkSymbolHeader("ts/b.ts::beta", "ts/b.ts", None, "beta", "beta", (), "function", "typescript", True, "public", True, False, sp, arg_count=0),),
                (),
            ),
            "ts/mid/index.ts": LinkFileRecord(
                "ts/mid/index.ts", "/source", "typescript", True, True, "t3", (),
                (
                    ImportSpec("*", "../a:*", sp, relative_level=2, flags=("reexport", "wildcard")),
                    ImportSpec("*", "../b:*", sp, relative_level=2, flags=("reexport", "wildcard")),
                ),
                (), (),
            ),
            "ts/top/index.ts": LinkFileRecord(
                "ts/top/index.ts", "/source", "typescript", True, True, "t4", (),
                (ImportSpec("*", "../mid:*", sp, relative_level=2, flags=("reexport", "wildcard")),),
                (), (),
            ),
            "ts/app.ts": LinkFileRecord(
                "ts/app.ts", "/source", "typescript", True, False, "t5", (),
                (
                    ImportSpec("alpha", "./top:alpha", sp, relative_level=1),
                    ImportSpec("beta", "./top:beta", sp, relative_level=1),
                ),
                (LinkSymbolHeader("ts/app.ts::main", "ts/app.ts", None, "main", "main", (), "function", "typescript", True, "public", True, False, sp, arg_count=0),),
                (
                    LinkRawEdge(0, "ts/app.ts::main", "alpha<User>", EdgeKind.CALLS, True, sp, arg_count=0),
                    LinkRawEdge(1, "ts/app.ts::main", "beta<int>", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
            # C++ header-impl pairing: same-dir + arg_count matching, NO cross-directory false pairing
            "mod_a/util.h": LinkFileRecord(
                "mod_a/util.h", "/source", "cpp", True, False, "c1", (), (),
                (
                    LinkSymbolHeader("mod_a/util.h::go(int)", "mod_a/util.h", None, "go", "go", (), "function", "cpp", True, "public", True, False, sp, arg_count=1),
                    LinkSymbolHeader("mod_a/util.h::go(int, int)", "mod_a/util.h", None, "go", "go", (), "function", "cpp", True, "public", True, False, sp, arg_count=2),
                ),
                (),
            ),
            "mod_a/util.cpp": LinkFileRecord(
                "mod_a/util.cpp", "/source", "cpp", True, False, "c2", (), (),
                (
                    LinkSymbolHeader("mod_a/util.cpp::go(int)", "mod_a/util.cpp", None, "go", "go", (), "function", "cpp", True, "public", True, False, sp, arg_count=1),
                    LinkSymbolHeader("mod_a/util.cpp::go(int, int)", "mod_a/util.cpp", None, "go", "go", (), "function", "cpp", True, "public", True, False, sp, arg_count=2),
                ),
                (),
            ),
            "mod_b/util.cpp": LinkFileRecord(
                "mod_b/util.cpp", "/source", "cpp", True, False, "c3", (), (),
                (LinkSymbolHeader("mod_b/util.cpp::go(int)", "mod_b/util.cpp", None, "go", "go", (), "function", "cpp", True, "public", True, False, sp, arg_count=1),),
                (),
            ),
        }
        out = run_full_4pass_link(files, reg)
        # Python relative __init__.py imports resolved
        py_calls = {e.target_expr: e.target_id for e in out.edges_by_file["pkg/sub/worker.py"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(py_calls["Helper"], "pkg/sub/__init__.py::Helper")
        self.assertEqual(py_calls["TopSym"], "pkg/__init__.py::TopSym")
        # Disambiguated wildcard aliases preserved both ../a and ../b in mid/index.ts
        mid_aliases = {b.local_alias for b in out.import_bindings if b.source_file == "ts/mid/index.ts"}
        self.assertIn("*:../a", mid_aliases)
        self.assertIn("*:../b", mid_aliases)
        # 2-hop export * + generic <T> stripping resolved both alpha<User> and beta<int>
        ts_calls = {e.target_expr: e.target_id for e in out.edges_by_file["ts/app.ts"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(ts_calls["alpha<User>"], "ts/a.ts::alpha")
        self.assertEqual(ts_calls["beta<int>"], "ts/b.ts::beta")
        # C++ DECLARES matched same-dir & arg_count only (zero pairing with mod_b/util.cpp)
        decl_pairs = {(e.source_id, e.target_id) for e in out.edges_by_file["mod_a/util.h"] if e.edge_kind == EdgeKind.DECLARES}
        self.assertEqual(
            decl_pairs,
            {
                ("mod_a/util.h::go(int)", "mod_a/util.cpp::go(int)"),
                ("mod_a/util.h::go(int, int)", "mod_a/util.cpp::go(int, int)"),
            },
        )


def _configure_test_ast_space(yscb_root: Path) -> None:
    import json as _json
    core_cfg = yscb_root / "config" / "core" / "contribute.json"
    ast_cfg = yscb_root / "config" / "ast" / "contribute.json"
    core_cfg.parent.mkdir(parents=True, exist_ok=True)
    ast_cfg.parent.mkdir(parents=True, exist_ok=True)
    core_cfg.write_text(
        _json.dumps(
            {
                "spaces": {
                    "source": {
                        "entries": ["project://"],
                        "include": ["*"],
                        "exclude": [".git", "__pycache__", ".venv", ".agents", ".vscode"],
                        "watch": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    ast_cfg.write_text(_json.dumps({"spaces": ["project/source"]}), encoding="utf-8")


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
        _configure_test_ast_space(self.sandbox.yscb_root)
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


class TestTrack8BStoreAndSync(WorkspaceTestFixture):
    """Regression tests for body_only folded_groups preservation, M:N file_spaces, since_gen, and config hash."""

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_body_only_preserves_folded_groups_file_spaces_since_gen_and_config_hash(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir
        (p / "cs").mkdir(parents=True, exist_ok=True)
        (p / "py").mkdir(parents=True, exist_ok=True)
        (p / "cs" / "Win.A.cs").write_text(
            "namespace UI;\npublic partial class Win {\n    public int Calc() { return 1; }\n}\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "cs" / "Win.B.cs").write_text(
            "namespace UI;\npublic partial class Win {\n    public int Ping() { return 2; }\n}\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "py" / "lib.py").write_text("def helper() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (p / "py" / "exp.py").write_text(
            "__all__ = ['run']\n\nfrom py.lib import helper\n\n"
            "def run() -> int:\n    return helper()\n\n"
            "class Worker:\n    def run(self) -> int:\n        return 0\n",
            encoding="utf-8",
            newline="\n",
        )

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s0.relink_mode, "rebuild")
            gen0 = s0.ast_generation
            db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"

            # Verify is_exported=1 ONLY on top-level run, NOT on Worker.run
            conn = sqlite3.connect(str(db_p))
            try:
                exp_rows = dict(
                    conn.execute("SELECT fqn, is_exported FROM symbols WHERE file_path = 'py/exp.py' AND name = 'run'").fetchall()
                )
                self.assertEqual(exp_rows.get("run"), 1)
                self.assertEqual(exp_rows.get("Worker.run"), 0)
                folded_before = conn.execute("SELECT group_key, symbol_id FROM folded_groups ORDER BY group_key, symbol_id").fetchall()
                self.assertEqual(len(folded_before), 2)
                imp_span_before = conn.execute(
                    "SELECT start_line, end_byte FROM edges WHERE source_file = 'py/exp.py' AND edge_kind = 'imports'"
                ).fetchall()
                self.assertTrue(imp_span_before and imp_span_before[0][0] == 3 and imp_span_before[0][1] > 0)
            finally:
                conn.close()

            # Body-only edit to Win.A.cs and py/exp.py -> folded_groups & real IMPORTS span preserved!
            (p / "cs" / "Win.A.cs").write_text(
                "namespace UI;\npublic partial class Win {\n    public int Calc() { return 42; }\n}\n",
                encoding="utf-8",
                newline="\n",
            )
            (p / "py" / "exp.py").write_text(
                "__all__ = ['run']\n\nfrom py.lib import helper\n\n"
                "def run() -> int:\n    # body edit\n    return helper() + 1\n\n"
                "class Worker:\n    def run(self) -> int:\n        return 1\n",
                encoding="utf-8",
                newline="\n",
            )
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "body_only")
            gen1 = s1.ast_generation

            conn = sqlite3.connect(str(db_p))
            try:
                folded_after = conn.execute("SELECT group_key, symbol_id FROM folded_groups ORDER BY group_key, symbol_id").fetchall()
                self.assertEqual(folded_after, folded_before, "body_only MUST preserve folded_groups!")
                imp_span_after = conn.execute(
                    "SELECT start_line, end_byte FROM edges WHERE source_file = 'py/exp.py' AND edge_kind = 'imports'"
                ).fetchall()
                self.assertEqual(imp_span_after, imp_span_before, "body_only MUST preserve real IMPORTS spans!")
            finally:
                conn.close()

            # since_gen filters strictly to files modified after gen0
            q_since = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen0)))
            since_files = {n.file_path for n in q_since.nodes}
            self.assertEqual(since_files, {"cs/Win.A.cs", "py/exp.py"})
            q_since_latest = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen1)))
            self.assertEqual(q_since_latest.nodes, ())

            # M:N file_spaces: add extra membership 'extra/sp' for py/exp.py and orphan 'extra/sp' file check via clean -s
            conn = sqlite3.connect(str(db_p))
            try:
                conn.execute("INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES ('py/exp.py', 'extra/sp')")
                conn.commit()
            finally:
                conn.close()

            cl_sub = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_CLEAN_REF,
                    ast_sdk.CleanInput(spaces=("extra/sp",)),
                    force_cold=True,
                    approval_scope=frozenset({TaskId("ast.clean")}),
                ),
            )
            self.assertEqual(cl_sub.purged_spaces, ("extra/sp",))
            # py/exp.py still belongs to default space so it MUST survive clean -s extra/sp
            q_survive = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=("py/exp.py",))))
            self.assertGreaterEqual(len(q_survive.nodes), 2)

            # ast_config_hash invalidation triggers rebuild instead of noop
            conn = sqlite3.connect(str(db_p))
            try:
                conn.execute("UPDATE ast_meta SET value = 'stale_cfg_hash_00' WHERE key = 'ast_config_hash'")
                conn.commit()
            finally:
                conn.close()
            s_inv = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s_inv.relink_mode, "rebuild")

    def test_sync_skip_scan_and_cooperative_cancel(self) -> None:
        from types import SimpleNamespace
        from core.surface.sdk import ErrorCode, YscbError
        from ast_engine.sync_engine import _parse_dirty_files, sync_index

        class _CancelTok:
            def __init__(self, cancelled: bool) -> None:
                self._c = cancelled

            def raise_if_cancelled(self) -> None:
                if self._c:
                    raise YscbError(ErrorCode.TASK_PREEMPTED, "preempted")

        # 1. Pre-cancelled token immediately aborts sync_index and _parse_dirty_files cooperatively
        fake_ctx_cancel = SimpleNamespace(cancel_token=_CancelTok(True))
        with self.assertRaises(YscbError) as cm1:
            sync_index(fake_ctx_cancel, None, GrammarRegistry.from_contributes(AstContributesSpec()), None, ast_sdk.AstConfig(), ast_sdk.SyncInput())  # type: ignore[arg-type]
        self.assertEqual(cm1.exception.detail.code, ErrorCode.TASK_PREEMPTED)
        with self.assertRaises(YscbError) as cm2:
            _parse_dirty_files(fake_ctx_cancel, None, ast_sdk.AstConfig(), [("project/source", "a.py", "project://a.py")])  # type: ignore[arg-type]
        self.assertEqual(cm2.exception.detail.code, ErrorCode.TASK_PREEMPTED)

        # 2. skip_scan=True in sync_index must NEVER invoke ctx.spaces.scan (prevents core.space_updated cycle)
        scan_calls: list[str] = []

        class _FakeSpaces:
            def scan(self, sp_id: str) -> None:
                scan_calls.append(sp_id)

            def diff(self, sp_id: str, *, consumer: str) -> object:
                return SimpleNamespace(from_gen=SimpleNamespace(value=1), to_gen=SimpleNamespace(value=1), added=(), modified=(), deleted=())

            def ack_cursor(self, batch: object, *, consumer: str) -> None:
                return None

        class _FakeReader:
            def __enter__(self) -> _FakeReader:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def committed_gen(self) -> object:
                return SimpleNamespace(value=1)

            def list_watermarks(self) -> dict[str, str]:
                return {"space_gen:project/source": "1"}

            def query_all(self, *args: object) -> list[tuple[object, ...]]:
                return []

            def query_one(self, *args: object) -> tuple[int]:
                return (0,)

        class _FakeStore:
            def get_or_open(self) -> object:
                return SimpleNamespace(read_snapshot=lambda: _FakeReader())

            def get_meta(self, reader: object, key: str) -> str:
                return "stub"

        reg = GrammarRegistry.from_contributes(AstContributesSpec(spaces=("project/source",)))
        fake_ctx = SimpleNamespace(cancel_token=_CancelTok(False), spaces=_FakeSpaces())
        from ast_engine.sync_engine import compute_ast_config_hash

        cfg_h = compute_ast_config_hash(reg, ("project/source",))
        fake_store = _FakeStore()
        fake_store.get_meta = lambda r, k: cfg_h  # type: ignore[method-assign]
        out = sync_index(
            fake_ctx,  # type: ignore[arg-type]
            fake_store,  # type: ignore[arg-type]
            reg,
            None,  # type: ignore[arg-type]
            ast_sdk.AstConfig(),
            ast_sdk.SyncInput(),
            skip_scan=True,
        )
        self.assertEqual(out.relink_mode, "noop")
        self.assertEqual(scan_calls, [])

    def test_bg_sync_ignores_untracked_spaces_and_delegates_serialized_exec(self) -> None:
        import importlib.util
        import sys
        import types
        from core.surface.sdk import ErrorCode, TaskOutcome, YscbError
        from core.surface.sdk.advanced import ErrorDetail

        ast_root = Path(__file__).resolve().parent.parent
        pkg_name = "_ast_mod_test_pkg"
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(ast_root)]
        sys.modules[pkg_name] = pkg
        try:
            spec = importlib.util.spec_from_file_location(f"{pkg_name}.module_entry", ast_root / "module_entry.py")
            assert spec is not None and spec.loader is not None
            me = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = me
            spec.loader.exec_module(me)
            AstModule = me.AstModule
            bg_sync_exec_ref = me._AST_BG_SYNC_EXEC_REF
        finally:
            for k in list(sys.modules):
                if k == pkg_name or k.startswith(f"{pkg_name}."):
                    sys.modules.pop(k, None)

        mod = AstModule()
        mod._registry = GrammarRegistry.from_contributes(AstContributesSpec(spaces=("project/source",)))
        self.assertEqual(str(bg_sync_exec_ref.task_id), "ast.bg_sync_exec")

        exec_calls: list[tuple[object, tuple[str, ...]]] = []
        fail_code: ErrorCode | None = None

        class _FakeCtx:
            def load_config(self, _cls: object) -> ast_sdk.AstConfig:
                return ast_sdk.AstConfig()

            def call(self, ref: object, req: ast_sdk.SyncInput) -> TaskOutcome[ast_sdk.SyncOutput]:
                exec_calls.append((ref, tuple(req.spaces)))
                if fail_code is not None:
                    return TaskOutcome(
                        ok=False,
                        error=ErrorDetail(fail_code, f"simulated {fail_code.value}"),
                    )
                return TaskOutcome(
                    ok=True,
                    value=ast_sdk.SyncOutput(
                        ast_generation=len(exec_calls),
                        relink_mode="rebuild",
                        parsed_files=1,
                        deleted_files=0,
                        rewritten_edge_files=1,
                        total_symbols=2,
                        total_edges=1,
                        elapsed_ms=1.0,
                    ),
                )

        ctx = _FakeCtx()

        # 1. Irrelevant space (e.g., agents-workflow/plans) returns noop WITHOUT calling ast.bg_sync_exec
        out_irr = mod._bg_sync(ast_sdk.SyncInput(spaces=("agents-workflow/plans",)), ctx)  # type: ignore[arg-type]
        self.assertEqual(out_irr.relink_mode, "noop")
        self.assertEqual(exec_calls, [])

        # 2. Mixed batch filters out untracked spaces and delegates ONLY tracked space to exact bg_sync_exec_ref
        out_mix = mod._bg_sync(ast_sdk.SyncInput(spaces=("agents-workflow/plans", "project/source")), ctx)  # type: ignore[arg-type]
        self.assertEqual(out_mix.relink_mode, "rebuild")
        self.assertEqual(exec_calls, [(bg_sync_exec_ref, ("project/source",))])

        # 3. Daemon shutdown cancellation returns noop cleanly without raising noise
        fail_code = ErrorCode.TASK_CANCELLED
        out_cancel = mod._bg_sync(ast_sdk.SyncInput(spaces=("project/source",)), ctx)  # type: ignore[arg-type]
        self.assertEqual(out_cancel.relink_mode, "noop")

        # 4. Non-cancellation errors (e.g., DAEMON_UNAVAILABLE) propagate as YscbError
        fail_code = ErrorCode.DAEMON_UNAVAILABLE
        with self.assertRaises(YscbError) as cm_err:
            mod._bg_sync(ast_sdk.SyncInput(spaces=("project/source",)), ctx)  # type: ignore[arg-type]
        self.assertEqual(cm_err.exception.detail.code, ErrorCode.DAEMON_UNAVAILABLE)
