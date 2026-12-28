"""L1 SQLite WAL store, 4-Pass deterministic linker, and two-phase incremental relink tests."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

from core.surface.sdk import CancellationToken, ErrorCode, ProgressEvent, YscbError
from core.surface.sdk.advanced import TaskId
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, assert_outcome_ok, requires

from ast_engine.engine import (
    _expand_polymorphic_overrides,
    _query_unresolved_edges_for_seeds,
    _traverse_edges_from_snapshot,
)
from ast_engine.grammar_registry import GrammarRegistry, parse_tree_bytes
from ast_engine.hashing import build_cst_token_stream, compute_cst_semantic_hash, hash_cst_token_slice
from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
from ast_engine.linker import run_full_4pass_link
from ast_engine.models import (
    AstConfig,
    AstContributesSpec,
    CallableDetail,
    EdgeKind,
    ImportSpec,
    LanguageSpec,
    ReceiverAliasesSpec,
    ResolutionStatus,
    Span,
    SymbolFoldingSpec,
    SymbolNode,
    TraverseDirection,
    TraverseEdgesInput,
    TypeDetail,
    ValueDetail,
)
from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore, encode_detail_json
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

    def test_non_barrel_facade_reexport_and_inherited_partial_field_calls(self) -> None:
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
                        receiver_aliases=ReceiverAliasesSpec(self_aliases=("this",), super_aliases=("base",)),
                    ),
                }
            )
        )
        files = {
            "pkg/impl.py": LinkFileRecord(
                "pkg/impl.py", "/source", "python", True, False, "h1", (), (),
                (
                    LinkSymbolHeader("pkg/impl.py::Service", "pkg/impl.py", None, "Service", "Service", (), "class", "python", True, "public", True, False, sp),
                    LinkSymbolHeader("pkg/impl.py::Service.run", "pkg/impl.py", "pkg/impl.py::Service", "run", "Service.run", (), "method", "python", True, "public", True, False, sp, arg_count=0),
                ),
                (),
            ),
            # Non-__init__.py 2-hop facade chain: models.py -> sdk.py -> app.py
            "pkg/models.py": LinkFileRecord(
                "pkg/models.py", "/source", "python", True, False, "h2", (),
                (ImportSpec("Service", ".impl.Service", sp, relative_level=1),),
                (), (),
            ),
            "pkg/sdk.py": LinkFileRecord(
                "pkg/sdk.py", "/source", "python", True, False, "h3", (),
                (ImportSpec("PubSvc", ".models.Service", sp, relative_level=1),),
                (), (),
            ),
            "pkg/app.py": LinkFileRecord(
                "pkg/app.py", "/source", "python", True, False, "h4", (),
                (
                    ImportSpec("PubSvc", ".sdk.PubSvc", sp, relative_level=1),
                    ImportSpec("*", ".sdk.*", sp, relative_level=1, flags=("wildcard",)),
                ),
                (
                    LinkSymbolHeader("pkg/app.py::BaseCtrl", "pkg/app.py", None, "BaseCtrl", "BaseCtrl", (), "class", "python", True, "public", True, False, sp),
                    LinkSymbolHeader("pkg/app.py::BaseCtrl.svc", "pkg/app.py", "pkg/app.py::BaseCtrl", "svc", "BaseCtrl.svc", (), "field", "python", True, "public", True, False, sp, type_expr="PubSvc"),
                    LinkSymbolHeader("pkg/app.py::ChildCtrl", "pkg/app.py", None, "ChildCtrl", "ChildCtrl", (), "class", "python", True, "public", True, False, sp, bases=("BaseCtrl",)),
                    LinkSymbolHeader("pkg/app.py::ChildCtrl.go", "pkg/app.py", "pkg/app.py::ChildCtrl", "go", "ChildCtrl.go", (), "method", "python", True, "public", True, False, sp, arg_count=0),
                ),
                (
                    LinkRawEdge(0, "pkg/app.py::ChildCtrl.go", "self.svc.run", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
            # Partial class peers where field is declared in peer file and called via this.eng.Exec in first file
            "cs/worker.cs": LinkFileRecord(
                "cs/worker.cs", "/source", "csharp", True, False, "c1", ("App",), (),
                (
                    LinkSymbolHeader("cs/worker.cs::Engine", "cs/worker.cs", None, "Engine", "App.Engine", (), "class", "csharp", True, "public", True, False, sp),
                    LinkSymbolHeader("cs/worker.cs::Engine.Exec", "cs/worker.cs", "cs/worker.cs::Engine", "Exec", "App.Engine.Exec", (), "method", "csharp", True, "public", True, False, sp, arg_count=0),
                ),
                (),
            ),
            "cs/host_a.cs": LinkFileRecord(
                "cs/host_a.cs", "/source", "csharp", True, False, "c2", ("App",), (),
                (
                    LinkSymbolHeader("cs/host_a.cs::Host", "cs/host_a.cs", None, "Host", "App.Host", ("partial",), "class", "csharp", True, "public", True, True, sp),
                    LinkSymbolHeader("cs/host_a.cs::Host.Start", "cs/host_a.cs", "cs/host_a.cs::Host", "Start", "App.Host.Start", (), "method", "csharp", True, "public", True, False, sp, arg_count=0),
                ),
                (
                    LinkRawEdge(0, "cs/host_a.cs::Host.Start", "this.eng.Exec", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
            "cs/host_b.cs": LinkFileRecord(
                "cs/host_b.cs", "/source", "csharp", True, False, "c3", ("App",), (),
                (
                    LinkSymbolHeader("cs/host_b.cs::Host", "cs/host_b.cs", None, "Host", "App.Host", ("partial",), "class", "csharp", True, "public", True, True, sp),
                    LinkSymbolHeader("cs/host_b.cs::Host.eng", "cs/host_b.cs", "cs/host_b.cs::Host", "eng", "App.Host.eng", (), "field", "csharp", True, "public", True, False, sp, type_expr="Engine"),
                ),
                (),
            ),
        }
        out = run_full_4pass_link(files, reg)
        app_binds = {b.local_alias: b for b in out.import_bindings if b.source_file == "pkg/app.py"}
        self.assertEqual(app_binds["PubSvc"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(app_binds["PubSvc"].target_ids, ("pkg/impl.py::Service",))
        # Wildcard import from non-barrel sdk.py must not leak non-reexport bindings
        wild_bind = next(b for b in out.import_bindings if b.source_file == "pkg/app.py" and b.is_wildcard)
        self.assertEqual(wild_bind.target_ids, ())
        # Inherited self.svc.run resolved through MRO + facade-resolved field type
        py_calls = {e.target_expr: e.target_id for e in out.edges_by_file["pkg/app.py"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(py_calls["self.svc.run"], "pkg/impl.py::Service.run")
        # Partial-peer this.eng.Exec resolved across split partial class files
        cs_calls = {e.target_expr: e.target_id for e in out.edges_by_file["cs/host_a.cs"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(cs_calls["this.eng.Exec"], "cs/worker.cs::Engine.Exec")


class TestL1StoreAndLinkerPerf(LogicalTestFixture):
    """Performance and SQLite chunking regression tests for AST 2.0 linker, store, and traversal."""

    def test_large_scale_csharp_like_linker_perf(self) -> None:
        sp = Span(0, 20, 1, 0, 1, 20)
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "csharp": LanguageSpec(
                        extensions=(".cs",),
                        receiver_aliases=ReceiverAliasesSpec(self_aliases=("this",), super_aliases=("base",)),
                        symbol_folding=SymbolFoldingSpec(partial_modifier="partial"),
                    )
                }
            )
        )
        ext_usings = tuple(
            ImportSpec(ns.rsplit(".", 1)[-1], ns, sp, relative_level=0, flags=("wildcard",))
            for ns in (
                "System",
                "System.Collections.Generic",
                "System.Linq",
                "System.Text",
                "System.Threading.Tasks",
                "System.IO",
                "System.Net.Http",
                "System.Diagnostics",
                "System.Runtime.CompilerServices",
                "System.Text.Json",
            )
        )
        bcl_calls = (
            "Console.WriteLine", "String.IsNullOrEmpty", "Task.WhenAll", "JsonSerializer.Serialize",
            "Math.Max", "Enumerable.Range", "Path.Combine", "Debug.Assert", "Guid.NewGuid", "Convert.ToInt32",
        )
        files: dict[str, LinkFileRecord] = {}

        # 5-level MRO chain: Base0 <- Base1 <- Base2 <- Base3 <- Base4
        for depth in range(5):
            fp = f"src/Base{depth}.cs"
            cls_id = f"{fp}::App.Base{depth}"
            bases = (f"Base{depth - 1}",) if depth > 0 else ()
            syms = [
                LinkSymbolHeader(cls_id, fp, None, f"Base{depth}", f"App.Base{depth}", ("App",), "class", "csharp", True, "public", True, False, sp, bases=bases),
            ]
            if depth == 0:
                syms.append(
                    LinkSymbolHeader(f"{fp}::App.Base0.CoreRun", fp, cls_id, "CoreRun", "App.Base0.CoreRun", ("App", "Base0"), "method", "csharp", True, "public", False, False, sp, arg_count=0)
                )
            for k in range(8):
                syms.append(
                    LinkSymbolHeader(f"{fp}::App.Base{depth}.H{k}", fp, cls_id, f"H{k}", f"App.Base{depth}.H{k}", ("App", f"Base{depth}"), "method", "csharp", True, "public", False, False, sp, arg_count=1)
                )
            files[fp] = LinkFileRecord(fp, "/source", "csharp", True, False, f"db{depth}", (f"Base{depth}",), ext_usings, tuple(syms), ())

        # 1,495 C# files (~15,000 total symbols, 10 external usings/file, 30 unresolved BCL calls/file, partial classes)
        for i in range(1495):
            fp = f"src/Mod{i:04d}.cs"
            is_part = i < 20
            cls_name = "SharedHost" if is_part else f"Svc{i}"
            cls_fqn = f"App.{cls_name}"
            cls_id = f"{fp}::{cls_fqn}"
            syms = [
                LinkSymbolHeader(cls_id, fp, None, cls_name, cls_fqn, ("App",), "class", "csharp", True, "public", True, is_part, sp, bases=("Base4",)),
                LinkSymbolHeader(f"{fp}::{cls_fqn}._dep", fp, cls_id, "_dep", f"{cls_fqn}._dep", ("App", cls_name), "field", "csharp", True, "private", False, False, sp, type_expr="Base0"),
            ]
            for m in range(8):
                syms.append(
                    LinkSymbolHeader(f"{fp}::{cls_fqn}.M{m}", fp, cls_id, f"M{m}", f"{cls_fqn}.M{m}", ("App", cls_name), "method", "csharp", True, "public", False, False, sp, arg_count=1)
                )
            src_m = f"{fp}::{cls_fqn}.M0"
            raw_edges: list[LinkRawEdge] = [
                LinkRawEdge(0, src_m, "this.CoreRun", EdgeKind.CALLS, True, sp, arg_count=0),
                LinkRawEdge(1, src_m, "Base0.CoreRun", EdgeKind.CALLS, True, sp, arg_count=0),
            ]
            for c_idx in range(30):
                bcl = bcl_calls[c_idx % len(bcl_calls)]
                expr = bcl if c_idx < 15 else f"{bcl}Ex{c_idx}"
                raw_edges.append(LinkRawEdge(2 + c_idx, src_m, expr, EdgeKind.CALLS, True, sp, arg_count=1))
            files[fp] = LinkFileRecord(fp, "/source", "csharp", True, False, f"d{i}", (cls_name,), ext_usings, tuple(syms), tuple(raw_edges))

        t0 = time.monotonic()
        out = run_full_4pass_link(files, reg)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0, f"1,500-file C# 4-pass link took {elapsed:.3f}s (limit 5.0s)")

        # Verify edge resolution accuracy
        sample_edges = [e for e in out.edges_by_file["src/Mod0500.cs"] if e.edge_kind == EdgeKind.CALLS]
        by_expr = {e.target_expr: e for e in sample_edges}
        self.assertEqual(by_expr["this.CoreRun"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["this.CoreRun"].target_id, "src/Base0.cs::App.Base0.CoreRun")
        self.assertEqual(by_expr["Base0.CoreRun"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["Base0.CoreRun"].target_id, "src/Base0.cs::App.Base0.CoreRun")
        self.assertEqual(by_expr["Console.WriteLine"].resolution_status, ResolutionStatus.UNRESOLVED)
        self.assertEqual(len(out.folded_groups), 20)
        merges_0 = [e for e in out.edges_by_file["src/Mod0000.cs"] if e.edge_kind == EdgeKind.MERGES_WITH]
        self.assertEqual(len(merges_0), 19)

        # Verify cooperative cancellation inside run_full_4pass_link
        tok = CancellationToken()
        tok.cancel()
        with self.assertRaises(YscbError) as cm_cancel:
            run_full_4pass_link(files, reg, cancel_token=tok)
        self.assertEqual(cm_cancel.exception.detail.code, ErrorCode.TASK_CANCELLED)

    def test_traverse_and_body_only_over_1000_symbols_chunking(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            idx_rows = {
                str(r[0]): str(r[1] or "")
                for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'").fetchall()
            }
            self.assertIn("idx_folded_file", idx_rows)
            self.assertIn("idx_sym_file_byte", idx_rows)
            self.assertNotIn("idx_edges_src_file", idx_rows)
            self.assertNotIn("idx_edges_tgt_file", idx_rows)
            self.assertNotIn("idx_edges_status", idx_rows)
            self.assertIn("idx_edges_out", idx_rows)
            self.assertIn("WHERE target_id IS NOT NULL", idx_rows["idx_edges_out"])

            class _MemAdapter:
                def committed_gen(self) -> object:
                    return SimpleNamespace(value=1)

                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

                def query_one(self, sql: str, params: tuple[object, ...] = ()) -> tuple[object, ...] | None:
                    return conn.execute(sql, params).fetchone()

                def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
                    conn.execute(sql, params)

                def executemany(self, sql: str, seq: list[tuple[object, ...]]) -> None:
                    conn.executemany(sql, seq)

            n_targets = 1250
            file_rows: list[tuple[object, ...]] = [
                ("pkg/hub.py", "/source", "python", 1, "h_hub", "d_hub", "s_hub", 0, "", "[]", "[]", 1, 1)
            ]
            sym_rows: list[tuple[object, ...]] = [
                (
                    "pkg/hub.py::hub", "pkg/hub.py", None, "hub", "hub", "[]", "function", "python",
                    1, "public", 1, 0, 0, 20, 1, 0, 2, 0, 2, "", "", None,
                )
            ]
            edge_rows: list[tuple[object, ...]] = []
            raw_edges: list[LinkRawEdge] = []
            sp = Span(0, 10, 1, 0, 1, 10)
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
                raw_edges.append(LinkRawEdge(i, "pkg/hub.py::hub", fn, EdgeKind.CALLS, True, sp, arg_count=0))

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
            conn.commit()

            adapter = _MemAdapter()
            tr_out = _traverse_edges_from_snapshot(
                adapter,  # type: ignore[arg-type]
                TraverseEdgesInput(
                    seeds=("pkg/hub.py::hub",),
                    direction=TraverseDirection.OUT,
                    edge_kinds=(EdgeKind.CALLS,),
                    depth=2,
                    limit=1500,
                ),
                AstConfig(max_traverse_nodes=1500),
                (),
                is_stale=False,
                pending_dirty=0,
            )
            self.assertEqual(tr_out.resolution_status, ResolutionStatus.RESOLVED)
            self.assertFalse(tr_out.truncated)
            self.assertEqual(len(tr_out.layers), 1)
            self.assertEqual(len(tr_out.layers[0].nodes), n_targets)
            self.assertEqual(len(tr_out.edges), n_targets)

            hub_rec = LinkFileRecord(
                "pkg/hub.py",
                "/source",
                "python",
                True,
                False,
                "d_hub",
                ("hub",),
                (),
                (
                    LinkSymbolHeader(
                        "pkg/hub.py::hub", "pkg/hub.py", None, "hub", "hub", (), "function", "python",
                        True, "public", True, False, sp, arg_count=0,
                    ),
                ),
                tuple(raw_edges),
            )
            store = AstStore(lambda: None)  # type: ignore[arg-type, return-value]
            ctx_files, _ctx_binds, _peers, _pairs = store.load_body_only_context(
                adapter,  # type: ignore[arg-type]
                {"pkg/hub.py": hub_rec},
            )
            self.assertEqual(len(ctx_files), n_targets + 1)
        finally:
            conn.close()

    def test_polymorphic_bfs_unresolved_pushdown_and_cst_hash_parity(self) -> None:
        # 1. Verify single-pass CstTokenStream slicing is bit-identical to recursive compute_cst_semantic_hash
        py_src = (
            '"""Module doc."""\n'
            "class Svc:\n"
            '    """Class doc."""\n'
            "    def run(self, x: int) -> int:\n"
            '        """Method doc."""\n'
            "        # inline comment\n"
            "        return x + 1\n"
        ).encode("utf-8")
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={"python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python")}
            )
        )
        ts_lang = reg.load_ts_language("tree_sitter_python")
        tree = parse_tree_bytes(ts_lang, py_src, parser=reg.get_parser("tree_sitter_python"))
        stream = build_cst_token_stream(tree.root_node, py_src)
        self.assertIsNotNone(stream)
        assert stream is not None
        self.assertEqual(stream.full_hash(), compute_cst_semantic_hash(tree.root_node, py_src))
        cls_node = [ch for ch in tree.root_node.named_children if ch.type == "class_definition"][0]
        self.assertEqual(
            hash_cst_token_slice(stream, cls_node.start_byte, cls_node.end_byte),
            compute_cst_semantic_hash(cls_node, py_src),
        )

        # 2. Verify targeted polymorphic BFS and SQL-pushed unresolved audit on :memory: DB
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            sp = Span(0, 10, 1, 0, 1, 10)
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/source', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [("gw.py",), ("stripe.py",), ("svc.py",)],
            )
            abs_det = encode_detail_json(CallableDetail(arg_count=1, modifiers=("abstract",)))
            con_det = encode_detail_json(CallableDetail(arg_count=1))
            fld_det = encode_detail_json(ValueDetail(type_expr="PaymentGateway"))
            typ_det = encode_detail_json(TypeDetail(modifiers=("abstract",)))
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, ?, ?, ?, '[]', ?, 'python', 1, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', ?)",
                [
                    ("gw.py::PaymentGateway", "gw.py", None, "PaymentGateway", "PaymentGateway", "class", typ_det),
                    ("gw.py::PaymentGateway.charge", "gw.py", "gw.py::PaymentGateway", "charge", "PaymentGateway.charge", "method", abs_det),
                    ("stripe.py::StripeGateway", "stripe.py", None, "StripeGateway", "StripeGateway", "class", None),
                    ("stripe.py::StripeGateway.charge", "stripe.py", "stripe.py::StripeGateway", "charge", "StripeGateway.charge", "method", con_det),
                    ("svc.py::OrderService", "svc.py", None, "OrderService", "OrderService", "class", None),
                    ("svc.py::OrderService._gw", "svc.py", "svc.py::OrderService", "_gw", "OrderService._gw", "field", fld_det),
                    ("svc.py::OrderService.checkout", "svc.py", "svc.py::OrderService", "checkout", "OrderService.checkout", "method", con_det),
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

            reader = _MemReader()
            charge_node = SymbolNode(
                "gw.py::PaymentGateway.charge", "charge", ("PaymentGateway",), "PaymentGateway.charge",
                "method", "python", sp, detail=CallableDetail(arg_count=1, modifiers=("abstract",)),
            )
            poly = _expand_polymorphic_overrides(reader, (charge_node,))  # type: ignore[arg-type]
            self.assertIn("gw.py::PaymentGateway.charge", poly)
            self.assertEqual([n.id for n in poly["gw.py::PaymentGateway.charge"]], ["stripe.py::StripeGateway.charge"])

            gw_seed = SymbolNode("gw.py::PaymentGateway", "PaymentGateway", (), "PaymentGateway", "class", "python", sp)
            unres_in = _query_unresolved_edges_for_seeds(reader, (gw_seed,), TraverseDirection.IN, (EdgeKind.CALLS,), ())  # type: ignore[arg-type]
            self.assertEqual(len(unres_in), 1)
            self.assertEqual(unres_in[0].target_expr, "self._gw.charge_old")

            chk_seed = SymbolNode("svc.py::OrderService.checkout", "checkout", ("OrderService",), "OrderService.checkout", "method", "python", sp)
            unres_out = _query_unresolved_edges_for_seeds(reader, (chk_seed,), TraverseDirection.OUT, (EdgeKind.CALLS,), ())  # type: ignore[arg-type]
            self.assertEqual(len(unres_out), 1)
            self.assertEqual(unres_out[0].target_expr, "self._gw.charge_old")
        finally:
            conn.close()

    def test_cst_semantic_hash_c_query_parity_and_sql_in_chunking(self) -> None:
        from ast_engine.engine import _query_nodes_from_snapshot, _resolve_file_filters
        from ast_engine.selector import _load_symbol_group_keys

        # 1. C-level query vs TreeCursor parity, string whitespace preservation, leading comments before docstring, comment-gap join
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                    "csharp": LanguageSpec(name="C#", extensions=(".cs",), grammar="tree_sitter_c_sharp"),
                    "javascript": LanguageSpec(name="JS", extensions=(".js",), grammar="tree_sitter_javascript"),
                }
            )
        )
        py_lang = reg.load_ts_language("tree_sitter_python")
        py_parser = reg.get_parser("tree_sitter_python")
        py_a = b'# header comment\n"""Module doc."""\nclass A:\n    # leading cmt\n    """Class doc."""\n    def f(self):\n        return "hello   world"\n'
        py_b = b'class A:\n    def f(self):\n        return "hello   world"\n'
        py_ws_diff = b'class A:\n    def f(self):\n        return "hello world"\n'
        py_cmt_gap = b"x = a\n# mid\nb = 1\n"
        py_no_cmt = b"x = a\nb = 1\n"
        py_merged = b"x = ab = 1\n"

        for src in (py_a, py_b, py_ws_diff, py_cmt_gap):
            tr = parse_tree_bytes(py_lang, src, parser=py_parser)
            s_fast = build_cst_token_stream(tr.root_node, src, ts_lang=py_lang)
            s_slow = build_cst_token_stream(tr.root_node, src)
            assert s_fast is not None and s_slow is not None
            self.assertEqual(s_fast.full_hash(), s_slow.full_hash())
            self.assertEqual(s_fast.full_hash(), compute_cst_semantic_hash(tr.root_node, src))
            for ch in tr.root_node.named_children:
                self.assertEqual(
                    hash_cst_token_slice(s_fast, ch.start_byte, ch.end_byte),
                    compute_cst_semantic_hash(ch, src),
                )

        h_a = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_a, parser=py_parser).root_node, py_a, ts_lang=py_lang)
        h_b = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_b, parser=py_parser).root_node, py_b, ts_lang=py_lang)
        h_ws = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_ws_diff, parser=py_parser).root_node, py_ws_diff, ts_lang=py_lang)
        self.assertEqual(h_a, h_b)
        self.assertNotEqual(h_a, h_ws)

        h_gap = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_cmt_gap, parser=py_parser).root_node, py_cmt_gap, ts_lang=py_lang)
        h_noc = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_no_cmt, parser=py_parser).root_node, py_no_cmt, ts_lang=py_lang)
        h_mrg = compute_cst_semantic_hash(parse_tree_bytes(py_lang, py_merged, parser=py_parser).root_node, py_merged, ts_lang=py_lang)
        self.assertEqual(h_gap, h_noc)
        self.assertNotEqual(h_gap, h_mrg)

        # Non-Python grammars (C# & JS): C-level query compiles cleanly and matches TreeCursor fallback
        for gram_ref, src_a, src_b in (
            ("tree_sitter_c_sharp", b'class C { /*c*/ string s = "a   b"; }\n', b'class C { string s = "a b"; }\n'),
            ("tree_sitter_javascript", b'const s = "a   b"; // cmt\n', b'const s = "a b";\n'),
        ):
            t_lang = reg.load_ts_language(gram_ref)
            t_p = reg.get_parser(gram_ref)
            tr_a = parse_tree_bytes(t_lang, src_a, parser=t_p)
            tr_b = parse_tree_bytes(t_lang, src_b, parser=t_p)
            self.assertEqual(
                compute_cst_semantic_hash(tr_a.root_node, src_a, ts_lang=t_lang),
                compute_cst_semantic_hash(tr_a.root_node, src_a),
            )
            self.assertNotEqual(
                compute_cst_semantic_hash(tr_a.root_node, src_a, ts_lang=t_lang),
                compute_cst_semantic_hash(tr_b.root_node, src_b, ts_lang=t_lang),
            )

        # 2. W2-BUG-06: >1,000 SQL IN parameters chunk cleanly without sqlite3 OperationalError
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            n_items = 1100
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/source', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [(f"pkg/f{i}.py",) for i in range(n_items)],
            )
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, NULL, ?, ?, '[]', 'function', 'python', 1, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)",
                [(f"pkg/f{i}.py::fn{i}", f"pkg/f{i}.py", f"fn{i}", f"fn{i}") for i in range(n_items)],
            )
            conn.executemany(
                "INSERT INTO folded_groups (group_key, symbol_id, file_path, is_primary) VALUES (?, ?, ?, ?)",
                [("g0", "pkg/f0.py::fn0", "pkg/f0.py", 1), ("g1099", "pkg/f1099.py::fn1099", "pkg/f1099.py", 1)],
            )
            conn.commit()

            class _ChunkReader:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

            rd = _ChunkReader()
            all_paths = tuple(f"pkg/f{i}.py" for i in range(n_items))
            resolved, unmatched = _resolve_file_filters(rd, all_paths)  # type: ignore[arg-type]
            self.assertEqual(len(resolved), n_items)
            self.assertEqual(unmatched, ())
            total_m, nodes, *_ = _query_nodes_from_snapshot(rd, ast_sdk.QueryNodesInput(files=all_paths, limit=2000), ())  # type: ignore[arg-type]
            self.assertEqual(total_m, n_items)
            self.assertEqual(len(nodes), n_items)
            gkeys = _load_symbol_group_keys(rd, [f"pkg/f{i}.py::fn{i}" for i in range(n_items)])  # type: ignore[arg-type]
            self.assertEqual(set(gkeys.keys()), {"pkg/f0.py::fn0", "pkg/f1099.py::fn1099"})
        finally:
            conn.close()

    def test_w4_linker_named_type_member_priority_and_selector_params_before_ordinal(self) -> None:
        """Verify W4-BUG-01 (named type import MRO priority + module import intact) and W4-BUG-02 (params before #ordinal)."""
        from ast_engine.selector import _apply_ordinal_and_params, parse_selector

        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={"python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python")}
            )
        )
        sp = Span(0, 10, 1, 0, 1, 10)

        def _hdr(fp: str, name: str, fqn: str, kind: str, parent: Optional[str] = None, bases: tuple[str, ...] = ()) -> LinkSymbolHeader:
            return LinkSymbolHeader(
                symbol_id=f"{fp}::{fqn}", file_path=fp, parent_id=parent, name=name, fqn=fqn,
                scope_path=tuple(fqn.split(".")[:-1]), kind=kind, language="python",
                is_code_domain=True, visibility="public", is_exported=True, is_partial=False,
                span=sp, bases=bases,
            )

        base_rec = LinkFileRecord(
            "base.py", "/source", "python", True, False, "hb", ("Base",), (),
            (_hdr("base.py", "Base", "Base", "class"), _hdr("base.py", "bar", "Base.bar", "method", "base.py::Base")),
            (),
        )
        a_rec = LinkFileRecord(
            "a.py", "/source", "python", True, False, "ha", ("Child", "Other", "top_fn"),
            (ImportSpec(target_expr="base:Base", local_alias="Base", span=sp),),
            (
                _hdr("a.py", "Child", "Child", "class", bases=("Base",)),
                _hdr("a.py", "foo", "Child.foo", "method", "a.py::Child"),
                _hdr("a.py", "Other", "Other", "class"),
                _hdr("a.py", "foo", "Other.foo", "method", "a.py::Other"),
                _hdr("a.py", "bar", "Other.bar", "method", "a.py::Other"),
                _hdr("a.py", "top_fn", "top_fn", "function"),
            ),
            (LinkRawEdge(0, "a.py::Child", "Base", EdgeKind.INHERITS, True, sp),),
        )
        caller_rec = LinkFileRecord(
            "caller.py", "/source", "python", True, False, "hc", ("run",),
            (
                ImportSpec(target_expr="a:Child", local_alias="Child", span=sp),
                ImportSpec(target_expr="a", local_alias="a", span=sp),
            ),
            (_hdr("caller.py", "run", "run", "function"),),
            (
                LinkRawEdge(0, "caller.py::run", "Child.foo", EdgeKind.CALLS, True, sp),
                LinkRawEdge(1, "caller.py::run", "Child.bar", EdgeKind.CALLS, True, sp),
                LinkRawEdge(2, "caller.py::run", "a.top_fn", EdgeKind.CALLS, True, sp),
            ),
        )
        outcome = run_full_4pass_link({"base.py": base_rec, "a.py": a_rec, "caller.py": caller_rec}, reg)
        by_expr = {e.target_expr: e for e in outcome.edges_by_file["caller.py"] if not e.is_synthetic}
        self.assertEqual(by_expr["Child.foo"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["Child.foo"].target_id, "a.py::Child.foo")
        self.assertEqual(by_expr["Child.bar"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["Child.bar"].target_id, "base.py::Base.bar")
        self.assertEqual(by_expr["a.top_fn"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["a.top_fn"].target_id, "a.py::top_fn")

        # W4-BUG-02: param_types must filter BEFORE #ordinal is applied
        n_int = SymbolNode(
            "f.py::f(int)", "f", (), "f", "function", "python", sp,
            detail=CallableDetail(arg_count=1, signature="def f(x: int)"),
        )
        n_str = SymbolNode(
            "f.py::f(str)", "f", (), "f", "function", "python", sp,
            detail=CallableDetail(arg_count=1, signature="def f(x: str)"),
        )
        cands = [(n_int, "f.py", None), (n_str, "f.py", None)]
        picked = _apply_ordinal_and_params(cands, parse_selector("f(str)#1"))
        self.assertEqual([c[0].id for c in picked], ["f.py::f(str)"])
        picked_ord2 = _apply_ordinal_and_params(cands, parse_selector("f#2"))
        self.assertEqual([c[0].id for c in picked_ord2], ["f.py::f(str)"])

    def test_w5_load_body_only_context_reads_outgoing_edges(self) -> None:
        """Verify W5-BUG-01: load_body_only_context inspects outgoing_edges when raw_edges is empty."""
        from ast_engine.linker import run_body_only_link
        from ast_engine.models import RelationEdge

        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False, grammar="builtin_markdown"),
                }
            )
        )
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            sp = Span(0, 10, 1, 0, 1, 10)
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/source', ?, ?, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [("docs/spec.md", "markdown", 0), ("svc.py", "python", 1)],
            )
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, ?, ?, ?, '[]', ?, ?, ?, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)",
                [
                    ("docs/spec.md::Overview", "docs/spec.md", None, "Overview", "Overview", "heading", "markdown", 0),
                    ("svc.py::Service", "svc.py", None, "Service", "Service", "class", "python", 1),
                    ("svc.py::Service.run", "svc.py", "svc.py::Service", "run", "Service.run", "method", "python", 1),
                    ("svc.py::helper_fn", "svc.py", None, "helper_fn", "helper_fn", "function", "python", 1),
                ],
            )
            conn.commit()

            class _MemTx:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

            store = AstStore(None)  # type: ignore[arg-type]
            md_rec = LinkFileRecord(
                "docs/guide.md", "/source", "markdown", False, False, "hg", (), (),
                (),
                raw_edges=(),
                outgoing_edges=(
                    RelationEdge("docs/guide.md::__file__", "./spec.md#Overview", EdgeKind.REFERENCES, sp),
                    RelationEdge("docs/guide.md::__file__", "Service.run", EdgeKind.REFERENCES, sp),
                ),
            )
            code_rec = LinkFileRecord(
                "caller.py", "/source", "python", True, False, "hc", (), (),
                (
                    LinkSymbolHeader(
                        "caller.py::main", "caller.py", None, "main", "main", (), "function", "python",
                        True, "public", True, False, sp,
                    ),
                ),
                raw_edges=(),
                outgoing_edges=(
                    RelationEdge("caller.py::main", "helper_fn", EdgeKind.CALLS, sp, arg_count=0),
                ),
            )
            dirty = {"docs/guide.md": md_rec, "caller.py": code_rec}
            ctx_files, ctx_bindings, peers, pair_decls = store.load_body_only_context(_MemTx(), dirty)  # type: ignore[arg-type]
            self.assertIn("docs/spec.md", ctx_files)
            self.assertIn("svc.py", ctx_files)
            edges = run_body_only_link(
                frozenset(dirty.keys()), ctx_files, ctx_bindings, reg,
                preloaded_partial_peers=peers, preloaded_pair_decls=pair_decls,
            )
            md_by_expr = {e.target_expr: e for e in edges["docs/guide.md"]}
            self.assertEqual(md_by_expr["./spec.md#Overview"].target_id, "docs/spec.md::Overview")
            self.assertEqual(md_by_expr["Service.run"].target_id, "svc.py::Service.run")
            code_by_expr = {e.target_expr: e for e in edges["caller.py"]}
            self.assertEqual(code_by_expr["helper_fn"].target_id, "svc.py::helper_fn")
        finally:
            conn.close()

    def test_w6_linker_multi_segment_named_type_chains(self) -> None:
        """Verify W6-BUG-01: 3+ segment nested type & inherited typed-field chains resolve cleanly and broken chains stay UNRESOLVED."""
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={"python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python")}
            )
        )
        sp = Span(0, 10, 1, 0, 1, 10)

        def _hdr(
            fp: str,
            name: str,
            fqn: str,
            kind: str,
            parent: Optional[str] = None,
            bases: tuple[str, ...] = (),
            type_expr: str = "",
        ) -> LinkSymbolHeader:
            return LinkSymbolHeader(
                symbol_id=f"{fp}::{fqn}",
                file_path=fp,
                parent_id=parent,
                name=name,
                fqn=fqn,
                scope_path=tuple(fqn.split(".")[:-1]),
                kind=kind,
                language="python",
                is_code_domain=True,
                visibility="public",
                is_exported=True,
                is_partial=False,
                span=sp,
                bases=bases,
                type_expr=type_expr,
            )

        svc_rec = LinkFileRecord(
            "svc.py", "/source", "python", True, False, "hs", ("Service",), (),
            (
                _hdr("svc.py", "Service", "Service", "class"),
                _hdr("svc.py", "run", "Service.run", "method", "svc.py::Service"),
            ),
            (),
        )
        base_rec = LinkFileRecord(
            "base.py", "/source", "python", True, False, "hb", ("Base",),
            (ImportSpec(target_expr="svc:Service", local_alias="Service", span=sp),),
            (
                _hdr("base.py", "Base", "Base", "class"),
                _hdr("base.py", "svc", "Base.svc", "field", "base.py::Base", type_expr="Service"),
                _hdr("base.py", "raw", "Base.raw", "field", "base.py::Base"),
            ),
            (),
        )
        a_rec = LinkFileRecord(
            "a.py", "/source", "python", True, False, "ha", ("Outer", "Child"),
            (ImportSpec(target_expr="base:Base", local_alias="Base", span=sp),),
            (
                _hdr("a.py", "Outer", "Outer", "class"),
                _hdr("a.py", "Inner", "Outer.Inner", "class", "a.py::Outer"),
                _hdr("a.py", "build", "Outer.Inner.build", "method", "a.py::Outer.Inner"),
                _hdr("a.py", "Child", "Child", "class", bases=("Base",)),
            ),
            (LinkRawEdge(0, "a.py::Child", "Base", EdgeKind.INHERITS, True, sp),),
        )
        caller_rec = LinkFileRecord(
            "caller.py", "/source", "python", True, False, "hc", ("main",),
            (
                ImportSpec(target_expr="a:Outer", local_alias="Outer", span=sp),
                ImportSpec(target_expr="a:Child", local_alias="Child", span=sp),
            ),
            (_hdr("caller.py", "main", "main", "function"),),
            (
                LinkRawEdge(0, "caller.py::main", "Outer.Inner.build", EdgeKind.CALLS, True, sp),
                LinkRawEdge(1, "caller.py::main", "Child.svc.run", EdgeKind.CALLS, True, sp),
                LinkRawEdge(2, "caller.py::main", "Outer.Inner.missing", EdgeKind.CALLS, True, sp),
                LinkRawEdge(3, "caller.py::main", "Child.raw.run", EdgeKind.CALLS, True, sp),
            ),
        )
        outcome = run_full_4pass_link(
            {"svc.py": svc_rec, "base.py": base_rec, "a.py": a_rec, "caller.py": caller_rec},
            reg,
        )
        by_expr = {e.target_expr: e for e in outcome.edges_by_file["caller.py"] if not e.is_synthetic}
        self.assertEqual(by_expr["Outer.Inner.build"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["Outer.Inner.build"].target_id, "a.py::Outer.Inner.build")
        self.assertEqual(by_expr["Child.svc.run"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(by_expr["Child.svc.run"].target_id, "svc.py::Service.run")
        self.assertEqual(by_expr["Outer.Inner.missing"].resolution_status, ResolutionStatus.UNRESOLVED)
        self.assertIsNone(by_expr["Outer.Inner.missing"].target_id)
        self.assertEqual(by_expr["Child.raw.run"].resolution_status, ResolutionStatus.UNRESOLVED)
        self.assertIsNone(by_expr["Child.raw.run"].target_id)

    def test_w8_barrel_imports_parity_tsx_region_cache_and_bracket_selector(self) -> None:
        """Verify W8-BUG-01 (barrel IMPORTS parity), W8-BUG-02 (.ts/.tsx cache isolation), and W8-BUG-03 (case-sensitive literal suffix)."""
        from ast_engine.l0_service import L0Service
        from ast_engine.linker import run_body_only_link
        from ast_engine.selector import resolve_selectors

        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(
                        name="Python",
                        extensions=(".py",),
                        barrel_filenames=("__init__.py",),
                        grammar="tree_sitter_python",
                    ),
                    "typescript": LanguageSpec(
                        name="TypeScript",
                        extensions=(".ts", ".tsx"),
                        grammar="tree_sitter_typescript:language_typescript",
                        grammar_by_extension={".tsx": "tree_sitter_typescript:language_tsx"},
                        region_query_files=("module://ast/ts.regions.scm",),
                    ),
                }
            )
        )
        sp = Span(0, 10, 1, 0, 1, 10)
        impl_rec = LinkFileRecord(
            "pkg/impl.py", "/source", "python", True, False, "hi", ("ping",), (),
            (LinkSymbolHeader("pkg/impl.py::ping", "pkg/impl.py", None, "ping", "ping", (), "function", "python", True, "public", True, False, sp),),
            (),
        )
        barrel_rec = LinkFileRecord(
            "pkg/__init__.py", "/source", "python", True, True, "hb", ("ping",),
            (ImportSpec(target_expr=".impl:ping", local_alias="ping", span=sp, relative_level=1, flags=("reexport",)),),
            (), (),
        )
        app_rec = LinkFileRecord(
            "app.py", "/source", "python", True, False, "ha", (),
            (ImportSpec(target_expr="pkg:ping", local_alias="ping", span=sp),),
            (), (),
        )
        files = {"pkg/impl.py": impl_rec, "pkg/__init__.py": barrel_rec, "app.py": app_rec}
        full_out = run_full_4pass_link(files, reg)
        full_imp = [e for e in full_out.edges_by_file["app.py"] if e.edge_kind == EdgeKind.IMPORTS]
        self.assertEqual(len(full_imp), 1)
        self.assertEqual(full_imp[0].resolution_status, ResolutionStatus.RESOLVED)
        binds_by_f: dict[str, dict[str, object]] = {}
        for b in full_out.import_bindings:
            binds_by_f.setdefault(b.source_file, {})[b.local_alias] = b
        body_out = run_body_only_link(frozenset({"app.py"}), files, binds_by_f, reg)  # type: ignore[arg-type]
        body_imp = [e for e in body_out["app.py"] if e.edge_kind == EdgeKind.IMPORTS]
        self.assertEqual(body_imp[0].resolution_status, full_imp[0].resolution_status)

        # W8-BUG-02: identical content in .ts vs .tsx must not share L0Service._region_cache
        tsx_src = 'const el = <div>"hello" /* not comment */</div>;\n'

        class _RegVfs:
            def read_text(self, _u: str) -> str:
                return "(comment) @region.comment\n(string) @region.string_literal\n"

        class _RegCtx:
            vfs = _RegVfs()

        l0 = L0Service(reg)
        q_out = l0.query_regions(
            _RegCtx(),  # type: ignore[arg-type]
            ast_sdk.QueryRegionsInput(
                items=(
                    ast_sdk.FileParseItem(target="a.ts", inline_content=tsx_src, language="typescript"),
                    ast_sdk.FileParseItem(target="a.tsx", inline_content=tsx_src, language="typescript"),
                ),
                kinds=("string_literal", "comment"),
            ),
            ast_sdk.AstConfig(),
        )
        self.assertEqual(len(q_out.results), 2)
        self.assertTrue(len(q_out.results[0].regions) > 0)
        self.assertEqual(q_out.results[1].regions, ())

        # W8-BUG-03: bare file-path suffix must treat [...] literally and remain ASCII case-sensitive
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/source', 'typescript', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [("app/users/[id]/page.tsx",), ("app/users/i/page.tsx",), ("src/Foo.py",)],
            )
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, NULL, ?, '__file__', '[]', 'file', 'typescript', 1, 'public', 0, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)",
                [
                    ("app/users/[id]/page.tsx::__file__", "app/users/[id]/page.tsx", "page.tsx"),
                    ("app/users/i/page.tsx::__file__", "app/users/i/page.tsx", "page.tsx"),
                    ("src/Foo.py::__file__", "src/Foo.py", "Foo.py"),
                ],
            )
            conn.commit()

            class _MemRd:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

            res_bracket = resolve_selectors(_MemRd(), ("[id]/page.tsx",))  # type: ignore[arg-type]
            self.assertEqual(res_bracket[0].status, ResolutionStatus.RESOLVED)
            self.assertEqual([t.id for t in res_bracket[0].targets], ["app/users/[id]/page.tsx::__file__"])
            res_case = resolve_selectors(_MemRd(), ("foo.py",))  # type: ignore[arg-type]
            self.assertEqual(res_case[0].status, ResolutionStatus.NOT_FOUND)
        finally:
            conn.close()

    def test_body_only_context_resolves_imported_field_type_chain(self) -> None:
        """W9-BUG-02: load_body_only_context follows non-dirty imported field type_expr chains."""
        import json
        import sqlite3
        from ast_engine.linker import run_body_only_link, run_full_4pass_link
        from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore

        sp = Span(0, 10, 1, 0, 1, 10)
        b_cls = LinkSymbolHeader("b_mod.py::B", "b_mod.py", None, "B", "B", (), "class", "python", True, "public", True, False, sp)
        b_ping = LinkSymbolHeader("b_mod.py::B.ping", "b_mod.py", "b_mod.py::B", "ping", "B.ping", ("B",), "method", "python", True, "public", True, False, sp)
        other_b = LinkSymbolHeader("other.py::B", "other.py", None, "B", "B", (), "class", "python", True, "public", True, False, sp)
        a_cls = LinkSymbolHeader("a_mod.py::A", "a_mod.py", None, "A", "A", (), "class", "python", True, "public", True, False, sp)
        a_b = LinkSymbolHeader("a_mod.py::A.b", "a_mod.py", "a_mod.py::A", "b", "A.b", ("A",), "field", "python", True, "public", True, False, sp, type_expr="B")
        c_fn = LinkSymbolHeader("caller.py::run", "caller.py", None, "run", "run", (), "function", "python", True, "public", True, False, sp)
        call_edge = LinkRawEdge(edge_ord=0, source_id="caller.py::run", target_expr="A.b.ping", kind=EdgeKind.CALLS, is_code_edge=True, span=sp)

        files = {
            "b_mod.py": LinkFileRecord("b_mod.py", "/source", "python", True, False, "d", (), (), (b_cls, b_ping), ()),
            "other.py": LinkFileRecord("other.py", "/source", "python", True, False, "d", (), (), (other_b,), ()),
            "a_mod.py": LinkFileRecord("a_mod.py", "/source", "python", True, False, "d", (), (ImportSpec(local_alias="B", target_expr="b_mod.B", span=sp),), (a_cls, a_b), ()),
            "caller.py": LinkFileRecord("caller.py", "/source", "python", True, False, "d", (), (ImportSpec(local_alias="A", target_expr="a_mod.A", span=sp),), (c_fn,), (call_edge,)),
        }
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={"python": ast_sdk.LanguageSpec(name="python", extensions=(".py",), grammar="tree_sitter_python")}
            )
        )
        full_out = run_full_4pass_link(files, reg)
        full_calls = [e for e in full_out.edges_by_file["caller.py"] if e.edge_kind == EdgeKind.CALLS]
        self.assertEqual([(e.resolution_status, e.target_id) for e in full_calls], [(ResolutionStatus.RESOLVED, "b_mod.py::B.ping")])

        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            for fp, rec in files.items():
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, semantic_hash, "
                    "is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, '/source', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                    (fp,),
                )
                for s in rec.symbols:
                    detail = json.dumps({"detail_kind": "value", "type_expr": s.type_expr}) if s.type_expr else None
                    conn.execute(
                        "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                        "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                        "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 'python', 1, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', ?)",
                        (s.symbol_id, s.file_path, s.parent_id, s.name, s.fqn, json.dumps(list(s.scope_path)), s.kind, detail),
                    )
            for b in full_out.import_bindings:
                conn.execute(
                    "INSERT INTO import_bindings (source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                    "target_file, target_ids_json, resolution_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (b.source_file, b.local_alias, b.target_expr, int(b.is_wildcard), int(b.is_reexport), b.target_file, json.dumps(list(b.target_ids)), b.resolution_status.value),
                )
            conn.commit()

            class _MemTx:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

            store = AstStore(None)  # type: ignore[arg-type]
            ctx_files, ctx_binds, ctx_peers, ctx_pairs = store.load_body_only_context(
                _MemTx(), {"caller.py": files["caller.py"]}  # type: ignore[arg-type]
            )
            body_out = run_body_only_link(
                frozenset({"caller.py"}), ctx_files, ctx_binds, reg,
                preloaded_partial_peers=ctx_peers, preloaded_pair_decls=ctx_pairs,
            )
            body_calls = [e for e in body_out["caller.py"] if e.edge_kind == EdgeKind.CALLS]
            self.assertEqual([(e.resolution_status, e.target_id) for e in body_calls], [(ResolutionStatus.RESOLVED, "b_mod.py::B.ping")])
        finally:
            conn.close()

    def test_compute_ast_config_hash_tracks_all_l1_language_spec_fields(self) -> None:
        """W9-BUG-03: compute_ast_config_hash invalidates when any of the 6 L1 LanguageSpec fields change."""
        from ast_engine.sync_engine import compute_ast_config_hash
        from core.surface.sdk import SemanticUri

        base_spec = ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python")
        base_hash = compute_ast_config_hash(
            GrammarRegistry.from_contributes(AstContributesSpec(languages={"demo": base_spec})), ("/source",)
        )
        variants = (
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", spaces=("/source",)),
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", query_files=(SemanticUri.parse("module://ast/q.scm"),)),
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", inline=ast_sdk.InlineGrammarSpec(grammar="tree_sitter_markdown_inline")),
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", visibility_rules=ast_sdk.VisibilityRulesSpec(prefix_rules={"_": "private"})),
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", scope_rules=ast_sdk.ScopeRulesSpec(separator="::")),
            ast_sdk.LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", receiver_aliases=ast_sdk.ReceiverAliasesSpec(self_aliases=("self",))),
        )
        for spec in variants:
            h = compute_ast_config_hash(
                GrammarRegistry.from_contributes(AstContributesSpec(languages={"demo": spec})), ("/source",)
            )
            self.assertNotEqual(h, base_hash, f"Hash did not change for variant {spec!r}")

    def test_w13_bare_filename_include_markdown_and_no_cross_lang_hijack(self) -> None:
        """W13-BUG-01: bare C/C++/SPICE includes & Markdown links resolve cleanly without hijacking Python dotted imports."""
        import json
        import sqlite3
        from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
        from ast_engine.linker import run_body_only_link, run_full_4pass_link
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore

        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), barrel_filenames=("__init__.py",)),
                    "cpp": LanguageSpec(
                        name="C++",
                        extensions=(".cpp", ".h", ".hpp"),
                        symbol_folding=ast_sdk.SymbolFoldingSpec(
                            header_extensions=(".h", ".hpp"), impl_extensions=(".cpp",)
                        ),
                    ),
                    "spice": LanguageSpec(name="SPICE", extensions=(".cir", ".lib", ".inc")),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False),
                }
            )
        )
        sp = Span(0, 12, 1, 0, 1, 12)
        files = {
            "foo.h": LinkFileRecord("foo.h", "/src", "cpp", True, False, "h0", (), (), (), ()),
            "src/foo.h": LinkFileRecord("src/foo.h", "/src", "cpp", True, False, "h1", (), (), (), ()),
            "include/bar.h": LinkFileRecord("include/bar.h", "/src", "cpp", True, False, "h2", (), (), (), ()),
            "src/main.cpp": LinkFileRecord(
                "src/main.cpp", "/src", "cpp", True, False, "h3", (),
                (
                    ImportSpec("foo.h", "foo.h", sp, relative_level=1),
                    ImportSpec("bar.h", "bar.h", sp, relative_level=0),
                ),
                (), (),
            ),
            "sim/models.lib": LinkFileRecord("sim/models.lib", "/src", "spice", True, False, "h4", (), (), (), ()),
            "libs/common.inc": LinkFileRecord("libs/common.inc", "/src", "spice", True, False, "h5", (), (), (), ()),
            "sim/top.cir": LinkFileRecord(
                "sim/top.cir", "/src", "spice", True, False, "h6", (),
                (
                    ImportSpec("models.lib", "models.lib", sp, relative_level=1),
                    ImportSpec("common.inc", "common.inc", sp, relative_level=1),
                ),
                (), (),
            ),
            "config.md": LinkFileRecord("config.md", "/docs", "markdown", False, False, "h7", (), (), (), ()),
            "docs/sub/config.md": LinkFileRecord("docs/sub/config.md", "/docs", "markdown", False, False, "h8", (), (), (), ()),
            "docs/sub/spec.md": LinkFileRecord(
                "docs/sub/spec.md", "/docs", "markdown", False, False, "h9", (), (),
                (LinkSymbolHeader("docs/sub/spec.md::Overview", "docs/sub/spec.md", None, "Overview", "Overview", (), "section", "markdown", False, "public", True, False, sp),),
                (),
            ),
            "docs/sub/guide.md": LinkFileRecord(
                "docs/sub/guide.md", "/docs", "markdown", False, False, "h10", (), (), (),
                (
                    LinkRawEdge(edge_ord=0, source_id="docs/sub/guide.md::__file__", kind=EdgeKind.REFERENCES, is_code_edge=False, target_expr="spec.md", span=sp),
                    LinkRawEdge(edge_ord=1, source_id="docs/sub/guide.md::__file__", kind=EdgeKind.REFERENCES, is_code_edge=False, target_expr="spec.md#Overview", span=sp),
                ),
            ),
            "config.py": LinkFileRecord(
                "config.py", "/src", "python", True, False, "h11", ("md",), (),
                (LinkSymbolHeader("config.py::md", "config.py", None, "md", "md", (), "variable", "python", True, "public", True, False, sp),),
                (),
            ),
            "pkg/app.py": LinkFileRecord(
                "pkg/app.py", "/src", "python", True, False, "h12", (),
                (ImportSpec("md", "config.md", sp, relative_level=0),),
                (), (),
            ),
        }

        full = run_full_4pass_link(files, reg)
        by_src_alias = {(b.source_file, b.local_alias): b for b in full.import_bindings}
        # Same-dir src/foo.h beats root foo.h; angle-bracket <bar.h> finds include/bar.h
        self.assertEqual(by_src_alias[("src/main.cpp", "foo.h")].target_file, "src/foo.h")
        self.assertEqual(by_src_alias[("src/main.cpp", "bar.h")].target_file, "include/bar.h")
        # SPICE bare includes resolve same-dir and suffix
        self.assertEqual(by_src_alias[("sim/top.cir", "models.lib")].target_file, "sim/models.lib")
        self.assertEqual(by_src_alias[("sim/top.cir", "common.inc")].target_file, "libs/common.inc")
        # Python 'from config import md' must resolve to config.py::md, NOT config.md or docs/sub/config.md
        self.assertEqual(by_src_alias[("pkg/app.py", "md")].target_file, "config.py")
        self.assertEqual(by_src_alias[("pkg/app.py", "md")].target_ids, ("config.py::md",))
        # Markdown bare spec.md and spec.md#Overview resolve cleanly
        md_edges = {e.target_expr: e for e in full.edges_by_file["docs/sub/guide.md"]}
        self.assertEqual(md_edges["spec.md"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(md_edges["spec.md"].target_id, "docs/sub/spec.md::__file__")
        self.assertEqual(md_edges["spec.md#Overview"].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(md_edges["spec.md#Overview"].target_id, "docs/sub/spec.md::Overview")

        # Verify store.load_body_only_context parity for bare Markdown link docs/sub/guide.md -> docs/sub/spec.md
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            for fp_k, rec in files.items():
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, ?, ?, 'ch', ?, 'sh', 0, '', '[]', '[]', 1, 1)",
                    (fp_k, rec.space_key, rec.language, 1 if rec.is_code_domain else 0, rec.decl_sig_hash),
                )
                for s in rec.symbols:
                    conn.execute(
                        "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                        "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                        "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                        "VALUES (?, ?, NULL, ?, ?, '[]', ?, ?, ?, 'public', 1, 0, 0, 12, 1, 0, 1, 12, 1, '', '', ?)",
                        (s.symbol_id, s.file_path, s.name, s.fqn, s.kind, s.language, 1 if s.is_code_domain else 0, json.dumps({})),
                    )
            conn.commit()

            class _Tx:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, tuple(params)).fetchall()

            st = AstStore(lambda: None)  # type: ignore[arg-type,return-value]
            ctx_files, ctx_binds, ctx_peers, ctx_decls = st.load_body_only_context(
                _Tx(), {"docs/sub/guide.md": files["docs/sub/guide.md"]}  # type: ignore[arg-type]
            )
            self.assertIn("docs/sub/spec.md", ctx_files)
            body = run_body_only_link(
                frozenset({"docs/sub/guide.md"}), ctx_files, ctx_binds, reg,
                preloaded_partial_peers=ctx_peers, preloaded_pair_decls=ctx_decls,
            )
            body_md = {e.target_expr: e for e in body["docs/sub/guide.md"]}
            self.assertEqual(body_md["spec.md"].target_id, "docs/sub/spec.md::__file__")
            self.assertEqual(body_md["spec.md#Overview"].target_id, "docs/sub/spec.md::Overview")
        finally:
            conn.close()

    def test_w13_single_pass_hashing_arg_count_and_v4_15_index_parity(self) -> None:
        """W13-P1: single-pass combined query matches standalone hashing & arg_count bit-exact; drop/recreate yields exact 15 v4 indexes."""
        import sqlite3
        from pathlib import Path
        from ast_engine.hashing import build_cst_token_stream, compute_cst_semantic_hash, hash_cst_token_slice
        from ast_engine.parsers.treesitter_driver import TreeSitterDriver
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore

        queries_dir = Path(__file__).resolve().parent.parent / "assets" / "queries"
        samples = [
            (
                "python", "a.py", ".py", "tree_sitter_python", "python.scm",
                '"""mod doc"""\n# c1\nclass C:\n    """cls doc"""\n    def m(self, x):\n        return f(1, # mid\n            2) + g("a#b", 3)\n',
            ),
            (
                "cpp", "a.cpp", ".cpp", "tree_sitter_cpp", "cpp.scm",
                '// top\nint run(int a) {\n    /* cmt */\n    return foo(a, /* inline */ 2) + bar("x//y");\n}\n',
            ),
            (
                "javascript", "a.js", ".js", "tree_sitter_javascript", "javascript.scm",
                '// js\nfunction run(x) {\n  return f(x, /* c */ 1) + g(`hi ${x}`);\n}\n',
            ),
            (
                "typescript", "a.ts", ".ts", "tree_sitter_typescript:language_typescript", "typescript.scm",
                '// ts\nexport function run(x: number): number {\n  return f(x, /* c */ 1) + g("s", 2);\n}\n',
            ),
            (
                "csharp", "A.cs", ".cs", "tree_sitter_c_sharp", "csharp.scm",
                '// cs\npublic class A {\n  public int Run(int x) { return F(x, /* c */ 1) + G("s"); }\n}\n',
            ),
        ]
        langs = {
            lid: LanguageSpec(
                name=lid,
                extensions=(ext,),
                grammar=gram,
                query_files=(ast_sdk.SemanticUri.parse(f"module://ast/{qfile}"),),
            )
            for lid, _fn, ext, gram, qfile, _src in samples
        }
        reg = GrammarRegistry.from_contributes(AstContributesSpec(languages=langs))
        driver = TreeSitterDriver(reg, lambda u: (queries_dir / u.rsplit("/", 1)[-1]).read_text(encoding="utf-8"))
        for lid, fname, _ext, gram, _qfile, src in samples:
            src_b = src.encode("utf-8")
            rlang = reg.get_language_by_id(lid)
            assert rlang is not None
            graph = driver.parse_file(rlang, fname, src_b)
            ts_lang = reg.load_ts_language(gram)
            from ast_engine.grammar_registry import parse_tree_bytes
            tree = parse_tree_bytes(ts_lang, src_b, parser=reg.get_parser(gram))
            expected_stream = build_cst_token_stream(tree.root_node, src_b, ts_lang=ts_lang)
            assert expected_stream is not None
            self.assertEqual(graph.semantic_hash, expected_stream.full_hash(), f"file hash mismatch for {lid}")
            self.assertEqual(graph.semantic_hash, compute_cst_semantic_hash(tree.root_node, src_b, ts_lang=ts_lang))
            for rn in graph.root_nodes:
                self.assertEqual(
                    rn.semantic_hash,
                    hash_cst_token_slice(expected_stream, rn.span.start_byte, rn.span.end_byte),
                    f"symbol hash mismatch for {lid}:{rn.name}",
                )
            call_counts = {e.target_expr: e.arg_count for e in graph.outgoing_edges if e.kind == EdgeKind.CALLS}
            self.assertTrue(call_counts, f"expected calls for {lid}")
            for expr, cnt in call_counts.items():
                if expr.lower() in ("f", "foo"):
                    self.assertEqual(cnt, 2, f"comment-containing call arg_count mismatch for {lid}:{expr}")
                elif expr.lower() in ("g", "bar"):
                    self.assertIn(cnt, (1, 2), f"comment-free call arg_count mismatch for {lid}:{expr}")

        # Verify drop_secondary_indexes + recreate_secondary_indexes preserves EXACT 15 v4 indexes
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)

            def _index_map() -> dict[str, str]:
                rows = conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL ORDER BY name"
                ).fetchall()
                return {str(r[0]): str(r[1]) for r in rows}

            before = _index_map()
            self.assertEqual(len(before), 15)
            self.assertNotIn("idx_edges_src_file", before)
            self.assertNotIn("idx_edges_tgt_file", before)
            self.assertNotIn("idx_edges_status", before)

            class _DdlTx:
                def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
                    conn.execute(sql, params)

            st = AstStore(lambda: None)  # type: ignore[arg-type,return-value]
            st.drop_secondary_indexes(_DdlTx())  # type: ignore[arg-type]
            self.assertEqual(_index_map(), {})
            st.recreate_secondary_indexes(_DdlTx())  # type: ignore[arg-type]
            after = _index_map()
            self.assertEqual(set(after.keys()), set(before.keys()))
            self.assertEqual(len(after), 15)
            for name, sql in before.items():
                self.assertEqual(after[name], sql, f"recreated DDL mismatch for {name}")
        finally:
            conn.close()

    def test_w14_grep_bytes_parity_edge_fingerprint_and_config_drift_ready(self) -> None:
        """W14-P1a/BUG-01/BUG-02: byte-fast grep parity, edge_fingerprint line/col/snippet, and config_drifted snapshot guard."""
        from types import SimpleNamespace
        from ast_engine.engine import _ensure_snapshot_ready
        from ast_engine.grep_service import _can_use_bytes_fast_path, _has_special_splitlines_eol, _scan_bytes_literal_hits
        from ast_engine.link_types import ResolvedEdgeRow
        from ast_engine.store import edge_fingerprint

        # 1. W14-P1a: byte-fast grep matches text splitlines() bit-for-bit across CRLF, BOM, multi-hit, and special EOL fallback
        self.assertIsNotNone(_can_use_bytes_fast_path(("foo", "bar"), False))
        self.assertIsNone(_can_use_bytes_fast_path(("foo",), True))
        self.assertIsNone(_can_use_bytes_fast_path(("a\nb",), False))
        self.assertIsNone(_can_use_bytes_fast_path(("bad\ufffd",), False))
        for special_b in (b"a\rb\n", b"a\x0bb\n", b"a\x0cb\n", b"a\x1cb\n", b"a\xc2\x85b\n", b"a\xe2\x80\xa8b\n"):
            self.assertTrue(_has_special_splitlines_eol(special_b), f"missed special EOL in {special_b!r}")
        normal_b = b"\xef\xbb\xbfalpha foo foo\r\nsecond\r\n  third foo  \nfourth foo"
        self.assertFalse(_has_special_splitlines_eol(normal_b))
        cnt, lnos, smp = _scan_bytes_literal_hits(normal_b, b"foo")
        self.assertEqual((cnt, lnos, smp), (4, (1, 3, 4), "\ufeffalpha foo foo"))

        # 2. W14-BUG-01: edge_fingerprint detects same-byte line/col and snippet changes
        e_base = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 2, 4, 2, 12), "g(1)",
        )
        e_snip = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 2, 4, 2, 12), "g(2)",
        )
        e_line = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 3, 0, 3, 8), "g(1)",
        )
        self.assertNotEqual(edge_fingerprint([e_base]), edge_fingerprint([e_snip]))
        self.assertNotEqual(edge_fingerprint([e_base]), edge_fingerprint([e_line]))

        # 3. W14-BUG-02: config_drifted with 0 dirty files triggers stale/rebuild respecting configured_spaces & threshold
        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                spaces=("/small", "/huge"),
                languages={"python": LanguageSpec(name="Python", extensions=(".py",))},
            )
        )

        class _Snap:
            def __enter__(self) -> "_Snap":
                return self
            def __exit__(self, *_a: object) -> None:
                return None
            def committed_gen(self) -> object:
                return SimpleNamespace(value=1)
            def list_watermarks(self) -> dict[str, str]:
                return {}

        class _FakeStore:
            def db_exists(self, _vfs: object) -> bool:
                return True
            def get_or_open(self) -> object:
                return SimpleNamespace(read_snapshot=lambda: _Snap())
            def get_meta(self, _r: object, _k: str) -> str:
                return "stale_cfg_hash_0000"

        class _FakeSpaces:
            def __init__(self, counts: dict[str, int]) -> None:
                self._counts = counts
            def status(self, sp_id: str) -> object:
                return SimpleNamespace(generation=SimpleNamespace(value=1), file_count=self._counts[sp_id])
            def diff(self, _sp_id: str, **_kw: object) -> object:
                return SimpleNamespace(added=(), modified=(), deleted=())

        calls: list[object] = []

        class _FakeCtx:
            def __init__(self, counts: dict[str, int]) -> None:
                self.vfs = object()
                self.spaces = _FakeSpaces(counts)
            def call(self, ref: object, inp: object) -> object:
                calls.append((ref, inp))
                return SimpleNamespace(ok=True, error=None)

        # Subset -s /small (2 files) must still see /huge (500 files) and mark stale instead of blocking rebuild
        sp_out, is_stale, dirty = _ensure_snapshot_ready(
            _FakeCtx({"/small": 2, "/huge": 500}),  # type: ignore[arg-type]
            _FakeStore(),  # type: ignore[arg-type]
            reg,
            ast_sdk.AstConfig(auto_sync_max_dirty_files=5),
            ("/small",),
            force_sync=False,
        )
        self.assertEqual((sp_out, is_stale, dirty), (("/small",), True, 502))
        self.assertEqual(calls, [])

        # auto_sync_max_dirty_files=0 disables automatic catch-up even when small
        sp_out0, is_stale0, dirty0 = _ensure_snapshot_ready(
            _FakeCtx({"/small": 1, "/huge": 1}),  # type: ignore[arg-type]
            _FakeStore(),  # type: ignore[arg-type]
            reg,
            ast_sdk.AstConfig(auto_sync_max_dirty_files=0),
            ("/small",),
            force_sync=False,
        )
        self.assertEqual((sp_out0, is_stale0, dirty0), (("/small",), True, 2))
        self.assertEqual(calls, [])

        # Within threshold triggers full configured_spaces sync (spaces=())
        sp_ok, is_stale_ok, dirty_ok = _ensure_snapshot_ready(
            _FakeCtx({"/small": 2, "/huge": 2}),  # type: ignore[arg-type]
            _FakeStore(),  # type: ignore[arg-type]
            reg,
            ast_sdk.AstConfig(auto_sync_max_dirty_files=5),
            ("/small",),
            force_sync=False,
        )
        self.assertEqual((sp_ok, is_stale_ok, dirty_ok), (("/small",), False, 0))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], ast_sdk.SyncInput(spaces=(), rebuild=False))

    def test_w15_non_code_fast_relink_finds_symbol_name_and_fqn_referrers(self) -> None:
        """W15-BUG-01: find_non_code_affected_referrers catches exact symbol/FQN/generic referrers without substring false hits."""
        import sqlite3
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore
        from ast_engine.sync_engine import _expand_changed_symbol_lookup_keys

        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            for fp in ("docs/a.md", "docs/b.md", "docs/c.md", "docs/unrelated.md", "src/app.py"):
                is_c = 1 if fp.endswith(".py") else 0
                lang = "python" if is_c else "markdown"
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, '/docs', ?, ?, 'ch', 'dh', 'sh', 0, '', '[]', '[]', 1, 1)",
                    (fp, lang, is_c),
                )
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('docs/b.md::Guide.AlphaTarget', 'docs/b.md', NULL, 'AlphaTarget', 'Guide.AlphaTarget', '[\"Guide\"]', "
                "'section', 'markdown', 0, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)"
            )
            edge_rows = [
                ("docs/a.md", 0, "docs/a.md::__file__", None, None, "references", 0, "AlphaTarget", "unresolved"),
                ("docs/c.md", 0, "docs/c.md::__file__", None, None, "references", 0, "Guide::AlphaTarget", "unresolved"),
                ("src/app.py", 0, "src/app.py::__file__", None, None, "calls", 1, "AlphaTarget<int>", "unresolved"),
                ("docs/unrelated.md", 0, "docs/unrelated.md::__file__", None, None, "references", 0, "MyAlphaTargetExtra", "unresolved"),
            ]
            for sf, eord, sid, tid, tf, ek, ice, te, st_v in edge_rows:
                conn.execute(
                    "INSERT INTO edges (source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                    "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, start_byte, end_byte, "
                    "start_line, start_col, end_line, end_col, snippet) "
                    "VALUES (?, 0, ?, 0, ?, ?, ?, ?, ?, ?, NULL, ?, 0, 5, 1, 0, 1, 5, '')",
                    (sf, eord, sid, tid, tf, ek, ice, te, st_v),
                )
            conn.commit()

            class _Tx:
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, tuple(params)).fetchall()

            st = AstStore(lambda: None)  # type: ignore[arg-type,return-value]
            sigs = st.load_symbol_sigs_for_files(_Tx(), ["docs/b.md"])  # type: ignore[arg-type]
            self.assertEqual(sigs, {("docs/b.md::Guide.AlphaTarget", "AlphaTarget", "Guide.AlphaTarget", "section")})
            norm_keys, sql_keys = _expand_changed_symbol_lookup_keys(sigs)
            self.assertIn("AlphaTarget", norm_keys)
            self.assertIn("Guide::AlphaTarget", sql_keys)

            refs = st.find_non_code_affected_referrers(
                _Tx(),  # type: ignore[arg-type]
                ["docs/b.md"],
                exclude_files=frozenset({"docs/b.md"}),
                include_resolved_by_name=True,
                changed_norm_keys=norm_keys,
                changed_sql_keys=sql_keys,
            )
            self.assertEqual(refs, ("docs/a.md", "docs/c.md", "src/app.py"))
        finally:
            conn.close()

    def test_w16_balanced_sig_param_extraction_and_subset_clean_relink(self) -> None:
        """W16-BUG-02/03: balanced cross-language signature param extraction and subset-space clean relinking."""
        from ast_engine.selector import _extract_param_segments, extract_signature_param_inner
        from ast_engine.slicer import _callable_matches_param_types, _extract_sig_param_types

        # 1. W16-BUG-02: cross-language edge cases for extract_signature_param_inner & slicer
        cases = [
            ("def foo(a: int) -> tuple[()]:", "foo", 1, ("int",)),
            ("def f[T: (int, str)](x: T) -> None:", "f", 1, ("T",)),
            ("function make(x: number): (ev: string) => void", "make", 1, ("number",)),
            ("const make = <T extends (a: int) => void>(x: T): (b: string) => void", "make", 1, ("T",)),
            ("void foo(int x) noexcept(true)", "foo", 1, ("int",)),
            ("[Attr(Foo)] public (Foo a, int b) Foo(string s)", "Foo", 1, ("string",)),
            ("int operator () (int v) const", "operator()", 1, ("int",)),
            ("int (*get_cb(int a))(double)", "get_cb", 1, ("int",)),
            ('def g(s: str = ")") -> int:', "g", 1, ("str",)),
        ]
        for sig, name, argc, want_t in cases:
            inner = extract_signature_param_inner(sig, name)
            self.assertIsNotNone(inner, f"failed to extract params from {sig!r}")
            self.assertEqual(
                _extract_sig_param_types(sig, argc, name),
                want_t,
                f"param type mismatch for {sig!r} (segs={_extract_param_segments(sig, name)!r})",
            )

        # Nested parens inside overloaded node.id (e.g. tuple[()]) must not break backward paren matching
        sp = Span(0, 20, 1, 0, 1, 20)
        nd = SymbolNode(
            id="f.py::foo(tuple[()])",
            name="foo",
            scope_path=(),
            fqn="foo",
            kind="function",
            language="python",
            span=sp,
            detail=ast_sdk.CallableDetail(
                signature="def foo(x: tuple[()]) -> None:",
                arg_count=1,
            ),
        )
        self.assertTrue(_callable_matches_param_types(nd, ("tuple[()]",)))
        self.assertFalse(_callable_matches_param_types(nd, ("int",)))

        # 2. W16-BUG-03: subset clean_space + 4-pass relink clears dangling resolved cross-space edges & bindings
        import sqlite3
        from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
        from ast_engine.linker import run_full_4pass_link
        from ast_engine.store import AST_SCHEMA_MIGRATIONS, AstStore

        reg = GrammarRegistry.from_contributes(
            AstContributesSpec(
                languages={"python": LanguageSpec(name="Python", extensions=(".py",), barrel_filenames=("__init__.py",))}
            )
        )
        rec_a = LinkFileRecord(
            "a.py", "/sp_a", "python", True, False, "ha", (),
            (ImportSpec("foo", "b.foo", sp),),
            (LinkSymbolHeader("a.py::main", "a.py", None, "main", "main", (), "function", "python", True, "public", True, False, sp),),
            (LinkRawEdge(edge_ord=0, source_id="a.py::main", kind=EdgeKind.CALLS, is_code_edge=True, target_expr="foo", span=sp),),
        )
        rec_b = LinkFileRecord(
            "b.py", "/sp_b", "python", True, False, "hb", ("foo",), (),
            (LinkSymbolHeader("b.py::foo", "b.py", None, "foo", "foo", (), "function", "python", True, "public", True, False, sp),),
            (),
        )
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            conn.execute("PRAGMA foreign_keys = ON")

            class _MemTx:
                def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
                    conn.execute(sql, params)
                def executemany(self, sql: str, seq: list[tuple[object, ...]]) -> None:
                    conn.executemany(sql, seq)
                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, tuple(params)).fetchall()
                def query_one(self, sql: str, params: tuple[object, ...] = ()) -> Optional[tuple[object, ...]]:
                    return conn.execute(sql, tuple(params)).fetchone()

            tx = _MemTx()
            st = AstStore(lambda: None)  # type: ignore[arg-type,return-value]
            for fp, sp_id, rec in (("a.py", "/sp_a", rec_a), ("b.py", "/sp_b", rec_b)):
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, 'python', 1, 'ch', ?, 'sh', 0, '', '[]', ?, 1, 1)",
                    (fp, sp_id, rec.decl_sig_hash, "[]" if not rec.imports else '[{"a":"foo","t":"b.foo","r":0,"f":[],"s":[0,20,1,0,1,20]}]'),
                )
                conn.execute("INSERT INTO file_spaces (file_path, space_key) VALUES (?, ?)", (fp, sp_id))
                for s in rec.symbols:
                    conn.execute(
                        "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                        "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                        "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                        "VALUES (?, ?, NULL, ?, ?, '[]', ?, 'python', 1, 'public', 1, 0, 0, 20, 1, 0, 1, 20, 1, '', '', NULL)",
                        (s.symbol_id, s.file_path, s.name, s.fqn, s.kind),
                    )
            out0 = run_full_4pass_link({"a.py": rec_a, "b.py": rec_b}, reg)
            st.write_folded_and_bindings(tx, out0.folded_groups, out0.import_bindings)  # type: ignore[arg-type]
            st.write_edges_diff(tx, out0.edges_by_file, {})  # type: ignore[arg-type]
            # Now clean /sp_b and run exact engine.py clean relink path
            deleted = st.clean_space(tx, ("/sp_b",))  # type: ignore[arg-type]
            self.assertEqual(deleted, ("b.py",))
            rem_recs, prev_fps = st.load_link_projections(tx)  # type: ignore[arg-type]
            out1 = run_full_4pass_link(rem_recs, reg)
            st.write_folded_and_bindings(tx, out1.folded_groups, out1.import_bindings)  # type: ignore[arg-type]
            st.write_edges_diff(tx, out1.edges_by_file, prev_fps)  # type: ignore[arg-type]
            dangling_edges = conn.execute("SELECT COUNT(*) FROM edges WHERE target_file = 'b.py'").fetchone()[0]
            dangling_binds = conn.execute("SELECT COUNT(*) FROM import_bindings WHERE target_file = 'b.py'").fetchone()[0]
            call_row = conn.execute("SELECT resolution_status, target_id FROM edges WHERE source_id = 'a.py::main' AND target_expr = 'foo'").fetchone()
            self.assertEqual((dangling_edges, dangling_binds, call_row), (0, 0, (ResolutionStatus.EXTERNAL.value, None)))
        finally:
            conn.close()


from _ast_space_helper import configure_test_ast_space as _configure_test_ast_space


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

    @requires(TestRequirement.ISOLATED_SANDBOX)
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

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_csharp_enum_member_parent_id_outline_and_query_nodes(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        cs_dir = self.sandbox.project_dir / "src"
        cs_dir.mkdir(parents=True, exist_ok=True)
        (cs_dir / "DagSolveStatus.cs").write_text(
            "namespace YsLib.Core {\n"
            "    public enum DagSolveStatus { Ok = 0, DuplicateNode = 1, MissingRequirement = 2 }\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        with self.client() as cli:
            s_out = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertGreaterEqual(s_out.parsed_files, 1)

            # Verify SQLite parent_id wiring (D4 compatibility: member.parent_id == enum.symbol_id)
            db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
            conn = sqlite3.connect(str(db_p))
            try:
                enum_row = conn.execute(
                    "SELECT symbol_id, kind, fqn FROM symbols WHERE file_path = 'src/DagSolveStatus.cs' AND name = 'DagSolveStatus'"
                ).fetchone()
                self.assertIsNotNone(enum_row)
                enum_sid = str(enum_row[0])
                self.assertEqual(enum_row[1], "enum")
                self.assertEqual(enum_row[2], "YsLib.Core.DagSolveStatus")

                child_rows = conn.execute(
                    "SELECT name, kind, fqn, parent_id, visibility FROM symbols "
                    "WHERE file_path = 'src/DagSolveStatus.cs' AND parent_id = ? ORDER BY start_byte",
                    (enum_sid,),
                ).fetchall()
                self.assertEqual(
                    [(r[0], r[1], r[2], r[3], r[4]) for r in child_rows],
                    [
                        ("Ok", "constant", "YsLib.Core.DagSolveStatus.Ok", enum_sid, "public"),
                        ("DuplicateNode", "constant", "YsLib.Core.DagSolveStatus.DuplicateNode", enum_sid, "public"),
                        ("MissingRequirement", "constant", "YsLib.Core.DagSolveStatus.MissingRequirement", enum_sid, "public"),
                    ],
                )
            finally:
                conn.close()

            # Verify ast.outline exposes enum members under DagSolveStatus
            ol_out = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_OUTLINE_REF, ast_sdk.OutlineInput(files=("src/DagSolveStatus.cs",))),
            )
            self.assertEqual(len(ol_out.files), 1)
            ol_enum = ol_out.files[0].nodes[0].children[0]
            self.assertEqual(ol_enum.fqn, "YsLib.Core.DagSolveStatus")
            self.assertEqual(
                [c.name for c in ol_enum.children],
                ["Ok", "DuplicateNode", "MissingRequirement"],
            )

            # Verify ast.query_nodes locates DagSolveStatus.DuplicateNode
            q_out = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(query="DuplicateNode")),
            )
            matched = [n for n in q_out.nodes if n.fqn == "YsLib.Core.DagSolveStatus.DuplicateNode"]
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0].kind, "constant")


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

        db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s0.relink_mode, "rebuild")
            gen0 = s0.ast_generation

        # Verify is_exported=1 ONLY on top-level run, NOT on Worker.run (outside live client to avoid virtiofs -shm SIGBUS)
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
        with self.client() as cli:
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "body_only")
            gen1 = s1.ast_generation
            # since_gen filters strictly to files modified after gen0
            q_since = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen0)))
            since_files = {n.file_path for n in q_since.nodes}
            self.assertEqual(since_files, {"cs/Win.A.cs", "py/exp.py"})
            q_since_latest = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen1)))
            self.assertEqual(q_since_latest.nodes, ())

        conn = sqlite3.connect(str(db_p))
        try:
            folded_after = conn.execute("SELECT group_key, symbol_id FROM folded_groups ORDER BY group_key, symbol_id").fetchall()
            self.assertEqual(folded_after, folded_before, "body_only MUST preserve folded_groups!")
            imp_span_after = conn.execute(
                "SELECT start_line, end_byte FROM edges WHERE source_file = 'py/exp.py' AND edge_kind = 'imports'"
            ).fetchall()
            self.assertEqual(imp_span_after, imp_span_before, "body_only MUST preserve real IMPORTS spans!")
            # M:N file_spaces: add extra membership 'extra/sp' for py/exp.py and orphan 'extra/sp' file check via clean -s
            conn.execute("INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES ('py/exp.py', 'extra/sp')")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()

        with self.client() as cli:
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

        # W7-BUG-01: ast_config_hash invalidation with explicit req.spaces MUST still purge removed spaces
        conn = sqlite3.connect(str(db_p))
        try:
            conn.execute(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES ('orphan/gone.py', 'project/removed_sp', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)"
            )
            conn.execute("INSERT INTO file_spaces (file_path, space_key) VALUES ('orphan/gone.py', 'project/removed_sp')")
            conn.execute("UPDATE ast_meta SET value = 'stale_cfg_hash_00' WHERE key = 'ast_config_hash'")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        with self.client() as cli:
            s_inv = assert_outcome_ok(
                self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(spaces=("project/source",)))
            )
            self.assertEqual(s_inv.relink_mode, "rebuild")
            q_orphan = assert_outcome_ok(
                self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=("orphan/gone.py",)))
            )
            self.assertEqual(q_orphan.nodes, ())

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
        self.assertEqual(out.scanned_spaces, ())

        # 3. Failed scan (SPACE_NOT_FOUND) MUST NOT be recorded in SyncOutput.scanned_spaces
        class _FailScanSpaces(_FakeSpaces):
            def scan(self, sp_id: str) -> None:
                raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"missing {sp_id}")

        out_fail_scan = sync_index(
            SimpleNamespace(cancel_token=_CancelTok(False), spaces=_FailScanSpaces()),  # type: ignore[arg-type]
            fake_store,  # type: ignore[arg-type]
            reg,
            None,  # type: ignore[arg-type]
            ast_sdk.AstConfig(),
            ast_sdk.SyncInput(),
            skip_scan=False,
        )
        self.assertEqual(out_fail_scan.scanned_spaces, ())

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

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_sync_and_parse_files_emit_ordered_throttled_progress(self) -> None:
        from ast_engine.sync_engine import _parse_dirty_files

        _configure_test_ast_space(self.sandbox.yscb_root)
        prog_dir = self.sandbox.project_dir / "prog_pkg"
        prog_dir.mkdir(parents=True, exist_ok=True)
        (prog_dir / "alpha.py").write_text("def greet(name: str) -> str:\n    return name\n", encoding="utf-8", newline="\n")
        (prog_dir / "beta.py").write_text(
            "from prog_pkg.alpha import greet\n\ndef run() -> str:\n    return greet('ok')\n",
            encoding="utf-8",
            newline="\n",
        )
        (prog_dir / "gamma.py").write_text("class Box:\n    def size(self) -> int:\n        return 1\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            sync_events: list[ProgressEvent] = []
            s_out = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True), on_progress=sync_events.append),
            )
            self.assertGreaterEqual(s_out.parsed_files, 3)
            phases = [ev.phase for ev in sync_events]
            self.assertGreaterEqual(len(phases), 4, f"Expected scan/parse/link/commit events, got: {sync_events}")
            self.assertEqual(phases[0], "scan")
            self.assertIn("parse", phases)
            self.assertIn("link", phases)
            self.assertIn("commit", phases)
            self.assertLess(phases.index("scan"), phases.index("parse"))
            self.assertLess(phases.index("parse"), phases.index("link"))
            self.assertLess(phases.index("link"), phases.index("commit"))

            parse_events = [ev for ev in sync_events if ev.phase == "parse"]
            self.assertTrue(all(ev.total == s_out.parsed_files and ev.total > 0 for ev in parse_events))
            self.assertEqual(parse_events[-1].completed, s_out.parsed_files)
            self.assertEqual([ev.completed for ev in parse_events], sorted(ev.completed for ev in parse_events))

            commit_events = [ev for ev in sync_events if ev.phase == "commit"]
            self.assertEqual(commit_events[-1].completed, s_out.parsed_files)
            self.assertEqual(commit_events[-1].total, s_out.parsed_files)

            # ast.parse_files emits parse progress for multi-file batch and stays silent for 1-file call
            batch_events: list[ProgressEvent] = []
            assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem(target="a.py", inline_content="def a() -> int:\n    return 1\n"),
                            ast_sdk.FileParseItem(target="b.py", inline_content="def b() -> int:\n    return 2\n"),
                        ),
                    ),
                    on_progress=batch_events.append,
                ),
            )
            self.assertTrue(batch_events)
            self.assertTrue(all(ev.phase == "parse" and ev.total == 2 for ev in batch_events))
            self.assertEqual(batch_events[-1].completed, 2)

            single_events: list[ProgressEvent] = []
            assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(ast_sdk.FileParseItem(target="a.py", inline_content="def a() -> int:\n    return 1\n"),),
                    ),
                    on_progress=single_events.append,
                ),
            )
            self.assertEqual(single_events, [])

        # Batch-throttling check: 150 dirty files emit ~4 parse events, never per-file
        throttled: list[ProgressEvent] = []
        fake_ctx = SimpleNamespace(
            cancel_token=SimpleNamespace(raise_if_cancelled=lambda: None),
            vfs=SimpleNamespace(read_bytes=lambda _u: b"x = 1\n"),
        )

        class _StubL0:
            def parse_files(self, _ctx: object, req: ast_sdk.ParseFilesInput, _cfg: object, *, report_progress: object = None) -> ast_sdk.ParseFilesOutput:
                total = len(req.items)
                if callable(report_progress) and total > 1:
                    report_progress(ProgressEvent(phase="parse", completed=0, total=total, message=""))
                    for i in range(64, total, 64):
                        report_progress(ProgressEvent(phase="parse", completed=i, total=total, message=""))
                    report_progress(ProgressEvent(phase="parse", completed=total, total=total, message=""))
                return ast_sdk.ParseFilesOutput(graphs=(), errors={})

        targets = [("project/source", f"m/f{i}.py", f"project://m/f{i}.py") for i in range(150)]
        _parse_dirty_files(fake_ctx, _StubL0(), ast_sdk.AstConfig(), targets, report_progress=throttled.append)  # type: ignore[arg-type]
        self.assertLessEqual(len(throttled), 6)
        self.assertEqual([ev.completed for ev in throttled], [0, 64, 128, 150])
        self.assertTrue(all(ev.phase == "parse" and ev.total == 150 for ev in throttled))

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_catch_up_sync_serialized_preempt_degradation_and_concurrent_reads(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        import json as _json
        import threading
        from core.surface.sdk import TaskOutcome
        from core.surface.sdk.advanced import ErrorDetail
        from ast_engine.engine import AstService, _ensure_snapshot_ready
        from ast_engine.models import AST_CATCH_UP_SYNC_REF

        # 1. Verify compiled task lock/concurrency contracts: ast.catch_up_sync=SERIALIZE, ast.sync=PREEMPT
        self.assertEqual(AST_CATCH_UP_SYNC_REF.task_id, TaskId("ast.catch_up_sync"))
        idx_path = self.sandbox.yscb_root / ".modules" / "ast" / "tasks.index.json"
        self.assertTrue(idx_path.is_file(), f"Missing compiled tasks.index.json: {idx_path}")
        tasks_by_id = {
            str(t.get("task_id")): t
            for t in _json.loads(idx_path.read_text(encoding="utf-8")).get("tasks", [])
        }
        self.assertIn("ast.sync", tasks_by_id)
        self.assertIn("ast.catch_up_sync", tasks_by_id)
        sync_meta = tasks_by_id["ast.sync"]
        catch_up_meta = tasks_by_id["ast.catch_up_sync"]
        self.assertEqual(sync_meta.get("resource_key"), "ast:db")
        self.assertEqual(sync_meta.get("concurrency_mode"), "preempt")
        self.assertEqual(sync_meta.get("command_path"), ["sync"])
        self.assertEqual(catch_up_meta.get("resource_key"), "ast:db")
        self.assertEqual(catch_up_meta.get("concurrency_mode"), "serialize")
        self.assertFalse(catch_up_meta.get("command_path"))

        # 2. Verify read-path dispatches AST_CATCH_UP_SYNC_REF and gracefully degrades on TASK_PREEMPTED
        conn = sqlite3.connect(":memory:")
        try:
            for mig in AST_SCHEMA_MIGRATIONS:
                for stmt in mig.sql_statements:
                    conn.execute(stmt)
            conn.execute(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES ('pkg/snap.py', 'project/source', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)"
            )
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('pkg/snap.py::existing_fn', 'pkg/snap.py', NULL, 'existing_fn', 'existing_fn', '[]', "
                "'function', 'python', 1, 'public', 1, 0, 0, 20, 1, 0, 2, 0, 2, '', '', NULL)"
            )
            conn.commit()

            class _SnapReader:
                def __enter__(self) -> _SnapReader:
                    return self

                def __exit__(self, *args: object) -> None:
                    return None

                def committed_gen(self) -> object:
                    return SimpleNamespace(value=1)

                def list_watermarks(self) -> dict[str, str]:
                    return {"space_gen:project/source": "1"}

                def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
                    return conn.execute(sql, params).fetchall()

                def query_one(self, sql: str, params: tuple[object, ...] = ()) -> tuple[object, ...] | None:
                    return conn.execute(sql, params).fetchone()

            class _MemStore(AstStore):
                def db_exists(self, _vfs: object) -> bool:
                    return True

                def get_or_open(self) -> object:
                    return SimpleNamespace(read_snapshot=lambda: _SnapReader())

            dispatched: list[tuple[object, ast_sdk.SyncInput]] = []
            sim_err_code = ErrorCode.TASK_PREEMPTED

            class _FakeSpaces:
                def status(self, _sp_id: str) -> object:
                    return SimpleNamespace(generation=SimpleNamespace(value=2), file_count=2)

                def diff(self, _sp_id: str, *, consumer: str) -> object:
                    _ = consumer
                    return SimpleNamespace(added=("pkg/new.py",), modified=(), deleted=())

            class _FakeCtx:
                vfs = SimpleNamespace(exists=lambda _u: True)
                spaces = _FakeSpaces()

                def call(self, ref: object, req: ast_sdk.SyncInput) -> TaskOutcome[ast_sdk.SyncOutput]:
                    dispatched.append((ref, req))
                    return TaskOutcome(ok=False, error=ErrorDetail(sim_err_code, f"simulated {sim_err_code.value}"))

            reg = GrammarRegistry.from_contributes(
                AstContributesSpec(
                    spaces=("project/source",),
                    languages={"python": LanguageSpec(extensions=(".py",), grammar="tree_sitter_python")},
                )
            )
            store = _MemStore(lambda: None)  # type: ignore[arg-type, return-value]
            svc = AstService(store, reg, None)  # type: ignore[arg-type]
            q_deg = svc.query_nodes(_FakeCtx(), ast_sdk.QueryNodesInput(query="existing_fn"), ast_sdk.AstConfig())  # type: ignore[arg-type]
            self.assertEqual(len(dispatched), 1)
            self.assertIs(dispatched[0][0], AST_CATCH_UP_SYNC_REF)
            self.assertFalse(dispatched[0][1].rebuild)
            self.assertTrue(q_deg.is_stale)
            self.assertEqual(q_deg.pending_dirty_files, 1)
            self.assertEqual([n.name for n in q_deg.nodes], ["existing_fn"])

            sim_err_code = ErrorCode.TASK_CANCELLED
            with self.assertRaises(YscbError) as cm_cancel:
                _ensure_snapshot_ready(_FakeCtx(), store, reg, ast_sdk.AstConfig(), (), force_sync=False)  # type: ignore[arg-type]
            self.assertEqual(cm_cancel.exception.detail.code, ErrorCode.TASK_CANCELLED)
        finally:
            conn.close()

        # 3. Concurrent read queries triggering catch-up via online daemon all succeed cleanly without TASK_PREEMPTED
        _configure_test_ast_space(self.sandbox.yscb_root)
        pkg_dir = self.sandbox.project_dir / "conc"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "base.py").write_text("def base_sym() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            (pkg_dir / "added_a.py").write_text("def conc_alpha() -> int:\n    return 10\n", encoding="utf-8", newline="\n")
            (pkg_dir / "added_b.py").write_text("def conc_beta() -> int:\n    return 20\n", encoding="utf-8", newline="\n")
            sc = cli.call("core.space.scan", {"space_id": "project/source", "force": True})
            self.assertTrue(sc.ok, f"space scan failed: {sc}")
            st_res = cli.call("core.daemon.start", {})
            self.assertTrue(st_res.ok, f"daemon start failed: {st_res}")
            try:
                barrier = threading.Barrier(4)

                def _worker(query: str, force: bool) -> object:
                    with self.client() as w_cli:
                        barrier.wait(timeout=15.0)
                        return w_cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(query=query, sync=force))

                with ThreadPoolExecutor(max_workers=4) as pool:
                    futs = [
                        pool.submit(_worker, "conc_alpha", False),
                        pool.submit(_worker, "conc_beta", False),
                        pool.submit(_worker, "conc_alpha", True),
                        pool.submit(_worker, "conc_beta", True),
                    ]
                    outcomes = [f.result(timeout=45.0) for f in futs]

                for out in outcomes:
                    val = assert_outcome_ok(self, out)  # type: ignore[arg-type]
                    self.assertFalse(val.is_stale)
                    self.assertEqual(val.total_matched, 1)
            finally:
                cli.call("core.daemon.stop", {})

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_non_code_markdown_fast_relink_and_status_cache_parity(self) -> None:
        """Pure non-code Markdown add/heading-edit/delete uses targeted relink with exact rebuild parity and O(1) status stats."""
        _configure_test_ast_space(self.sandbox.yscb_root)
        docs_dir = self.sandbox.project_dir / "docs"
        src_dir = self.sandbox.project_dir / "src"
        docs_dir.mkdir(parents=True, exist_ok=True)
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "alpha.py").write_text("def greet() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (docs_dir / "guide.md").write_text("# Guide\n\nSee [Spec](./spec.md#Overview).\n", encoding="utf-8", newline="\n")
        (docs_dir / "spec.md").write_text("# Spec\n\n## Overview\n\nInitial.\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s0.relink_mode, "rebuild")

            # 1. Heading rename in spec.md triggers targeted non-code relink (re-links spec.md & guide.md, not alpha.py)
            (docs_dir / "spec.md").write_text("# Spec\n\n## Overview\n\n## Details\n\nAdded.\n", encoding="utf-8", newline="\n")
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "contract_relink")
            self.assertEqual(s1.parsed_files, 1)
            self.assertLessEqual(s1.rewritten_edge_files, 2)

            # Verify status stats cache matches exact counts
            st_fast = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(st_fast.total_files, s0.parsed_files)
            self.assertEqual(st_fast.total_symbols, s1.total_symbols)
            self.assertEqual(st_fast.total_edges, s1.total_edges)

            # Compare incremental snapshot against full rebuild parity
            q_inc = assert_outcome_ok(
                self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(include_markup=True))
            )
            tr_inc = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_TRAVERSE_EDGES_REF,
                    ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT),
                ),
            )
            s_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            q_reb = assert_outcome_ok(
                self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(include_markup=True))
            )
            tr_reb = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_TRAVERSE_EDGES_REF,
                    ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT),
                ),
            )
            self.assertEqual([n.id for n in q_inc.nodes], [n.id for n in q_reb.nodes])
            self.assertEqual(
                [(e.source_id, e.target_expr, e.status, e.resolved_target_ids) for e in tr_inc.edges],
                [(e.source_id, e.target_expr, e.status, e.resolved_target_ids) for e in tr_reb.edges],
            )
            self.assertEqual(s1.total_symbols, s_reb.total_symbols)
            self.assertEqual(s1.total_edges, s_reb.total_edges)

            # 2. Deleting spec.md re-links guide.md cleanly (previously resolved link becomes unresolved)
            (docs_dir / "spec.md").unlink()
            s2 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s2.deleted_files, 1)
            tr_del = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_TRAVERSE_EDGES_REF,
                    ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT),
                ),
            )
            self.assertTrue(all(e.status != ast_sdk.ResolutionStatus.RESOLVED for e in tr_del.edges))
            st_after = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(st_after.total_files, s0.parsed_files - 1)

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_w17_union_space_clean_and_sync_owned_space_parity(self) -> None:
        """W17-BUG-01: clean -s /union resets owned space watermarks/cursors; sync -s /union --rebuild expands to owned space."""
        from ast_engine.store import expand_union_target_spaces, space_key_matches_targets

        # 1. Pure helper edge cases (direct union preserved, ad-hoc preserved, owned space expanded)
        self.assertEqual(
            expand_union_target_spaces(("/module_source",), ("project/module_source", "project/docs")),
            ("project/module_source",),
        )
        self.assertEqual(
            expand_union_target_spaces(("/module_source",), ("/module_source", "project/module_source")),
            ("/module_source",),
        )
        self.assertEqual(
            expand_union_target_spaces(("/adhoc",), ("project/module_source",)),
            ("/adhoc",),
        )
        self.assertTrue(space_key_matches_targets("project/module_source", ("/module_source",)))
        self.assertFalse(space_key_matches_targets("project/other_module_source", ("/module_source",)))

        # 2. Live workspace with configured owned space 'project/source'
        _configure_test_ast_space(self.sandbox.yscb_root)
        src_dir = self.sandbox.project_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "w17_mod.py").write_text("class UnionCheck:\n    def ping(self) -> int:\n        return 42\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertGreaterEqual(s0.parsed_files, 1)
            st0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            src_stat0 = next((s for s in st0.spaces if s.space_id == "project/source"), None)
            self.assertIsNotNone(src_stat0)
            assert src_stat0 is not None
            self.assertGreaterEqual(src_stat0.file_count, 1)

            # clean -s /source (union) MUST reset project/source watermark & cursor while keeping purged_spaces=("/source",)
            cl = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_CLEAN_REF,
                    ast_sdk.CleanInput(spaces=("/source",)),
                    force_cold=True,
                    approval_scope=frozenset({TaskId("ast.clean")}),
                ),
            )
            self.assertEqual(cl.purged_spaces, ("/source",))

            st_clean = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertTrue(st_clean.is_stale, "clean -s /source MUST mark project/source stale instead of silent empty!")

            # Follow-up incremental sync MUST NOT noop; it must re-index project/source
            s_rec = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertNotEqual(s_rec.relink_mode, "noop")
            self.assertGreaterEqual(s_rec.parsed_files, 1)

            # sync -s /source --rebuild MUST expand to project/source so stats and owned-space queries stay populated
            s_reb = assert_outcome_ok(
                self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(spaces=("/source",), rebuild=True))
            )
            self.assertGreaterEqual(s_reb.parsed_files, 1)
            st_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            src_stat_reb = next((s for s in st_reb.spaces if s.space_id == "project/source"), None)
            self.assertIsNotNone(src_stat_reb)
            assert src_stat_reb is not None
            self.assertGreaterEqual(src_stat_reb.file_count, 1)
            self.assertGreaterEqual(src_stat_reb.symbol_count, 2)
            q_owned = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_NODES_REF,
                    ast_sdk.QueryNodesInput(spaces=("project/source",)),
                ),
            )
            self.assertTrue(any(n.name == "UnionCheck" for n in q_owned.nodes))

            # QueryNodesInput.names exact pushdown + >500 names SQLite chunking safety + SyncOutput.scanned_spaces
            self.assertIn("project/source", s_reb.scanned_spaces)
            q_exact = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_NODES_REF,
                    ast_sdk.QueryNodesInput(spaces=("project/source",), names=("UnionCheck", "")),
                ),
            )
            self.assertEqual([n.name for n in q_exact.nodes], ["UnionCheck"])
            many_names = tuple(f"NoSuchSym_{i:04d}" for i in range(520)) + ("UnionCheck",)
            q_chunked = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_NODES_REF,
                    ast_sdk.QueryNodesInput(spaces=("project/source",), names=many_names),
                ),
            )
            self.assertEqual([n.name for n in q_chunked.nodes], ["UnionCheck"])

            # Cartesian >500 files + >500 names chunking branch
            many_files = tuple(f"src/no_such_{i:04d}.py" for i in range(520)) + ("src/w17_mod.py",)
            q_both_chunked = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_NODES_REF,
                    ast_sdk.QueryNodesInput(files=many_files, names=many_names),
                ),
            )
            self.assertEqual([n.name for n in q_both_chunked.nodes], ["UnionCheck"])

    def test_url_encoded_markdown_link_and_cpp_using_namespace_linking(self) -> None:
        from ast_engine.grammar_registry import GrammarRegistry
        from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
        from ast_engine.linker import run_full_4pass_link

        reg = GrammarRegistry.from_contributes(ast_sdk.AstContributesSpec())
        sp = ast_sdk.Span(0, 10, 1, 0, 1, 10)
        f_idx = LinkFileRecord(
            file_path="docs/index.md",
            space_key="/docs",
            language="markdown",
            is_code_domain=False,
            is_barrel=False,
            decl_sig_hash="d1",
            symbols=(
                LinkSymbolHeader(
                    symbol_id="docs/index.md::__file__",
                    file_path="docs/index.md",
                    parent_id=None,
                    name="index.md",
                    fqn="index.md",
                    scope_path=(),
                    kind="file",
                    language="markdown",
                    is_code_domain=False,
                    visibility="public",
                    is_exported=True,
                    is_partial=False,
                    span=sp,
                ),
            ),
            imports=(),
            raw_edges=(
                LinkRawEdge(
                    edge_ord=0,
                    source_id="docs/index.md::__file__",
                    target_expr="./my%20doc.md",
                    kind=ast_sdk.EdgeKind.REFERENCES,
                    is_code_edge=False,
                    span=sp,
                    snippet="[link]",
                ),
            ),
            exported_names=(),
        )
        f_doc = LinkFileRecord(
            file_path="docs/my doc.md",
            space_key="/docs",
            language="markdown",
            is_code_domain=False,
            is_barrel=False,
            decl_sig_hash="d2",
            symbols=(
                LinkSymbolHeader(
                    symbol_id="docs/my doc.md::__file__",
                    file_path="docs/my doc.md",
                    parent_id=None,
                    name="my doc.md",
                    fqn="my doc.md",
                    scope_path=(),
                    kind="file",
                    language="markdown",
                    is_code_domain=False,
                    visibility="public",
                    is_exported=True,
                    is_partial=False,
                    span=sp,
                ),
            ),
            imports=(),
            raw_edges=(),
            exported_names=(),
        )
        f_cpp = LinkFileRecord(
            file_path="src/main.cpp",
            space_key="/code",
            language="cpp",
            is_code_domain=True,
            is_barrel=False,
            decl_sig_hash="d3",
            symbols=(
                LinkSymbolHeader(
                    symbol_id="src/main.cpp::__file__",
                    file_path="src/main.cpp",
                    parent_id=None,
                    name="main.cpp",
                    fqn="main.cpp",
                    scope_path=(),
                    kind="file",
                    language="cpp",
                    is_code_domain=True,
                    visibility="public",
                    is_exported=True,
                    is_partial=False,
                    span=sp,
                ),
            ),
            imports=(ast_sdk.ImportSpec("*:a::b", "a::b", sp, flags=("wildcard",)),),
            raw_edges=(),
            exported_names=(),
        )
        out = run_full_4pass_link({"docs/index.md": f_idx, "docs/my doc.md": f_doc, "src/main.cpp": f_cpp}, reg)
        idx_edges = out.edges_by_file["docs/index.md"]
        self.assertEqual(len(idx_edges), 1)
        self.assertEqual(idx_edges[0].resolution_status, ast_sdk.ResolutionStatus.RESOLVED)
        self.assertEqual(idx_edges[0].target_id, "docs/my doc.md::__file__")
        cpp_bind = [b for b in out.import_bindings if b.source_file == "src/main.cpp"]
        self.assertEqual(len(cpp_bind), 1)
        self.assertEqual(cpp_bind[0].local_alias, "*:a::b")
        self.assertEqual(cpp_bind[0].target_expr, "a::b")
