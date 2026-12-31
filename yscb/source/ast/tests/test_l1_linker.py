"""Logical unit tests for the L1 4-Pass deterministic linker (`ast_engine/linker.py`)."""

from __future__ import annotations

from typing import Optional

from core.surface.sdk import CancellationToken, ErrorCode, YscbError
from dev.testing import LogicalTestFixture

from ast_engine.grammar_registry import GrammarRegistry
from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader
from ast_engine.linker import run_body_only_link, run_full_4pass_link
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


def _sym_hdr(
    fp: str,
    name: str,
    fqn: str,
    kind: str,
    parent: Optional[str] = None,
    *,
    bases: tuple[str, ...] = (),
    type_expr: str = "",
) -> LinkSymbolHeader:
    sp = Span(0, 10, 1, 0, 1, 10)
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


class TestLinker4PassLogical(LogicalTestFixture):
    """Logical tests for Pass 1 folding, Pass 2 multi-hop barrels, Pass 3 cyclic DAG, and Pass 4 resolution."""

    def test_cyclic_inheritance_barrel_and_partial_folding(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        reg = GrammarRegistry(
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
        app_calls = [e for e in out.edges_by_file["app.py"] if e.edge_kind == EdgeKind.CALLS]
        self.assertEqual(len(app_calls), 1)
        self.assertEqual(app_calls[0].resolution_status, ResolutionStatus.RESOLVED)
        self.assertEqual(app_calls[0].target_id, "pkg/impl.py::ping")
        self.assertEqual(len(out.folded_groups), 2)
        merges_a = [e for e in out.edges_by_file["WinA.cs"] if e.edge_kind == EdgeKind.MERGES_WITH]
        self.assertEqual(len(merges_a), 1)
        self.assertEqual(merges_a[0].target_id, "WinB.cs::Win")

    def test_generics_rel_init_2hop_wildcard_barrel_and_cpp_dir_pair(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        reg = GrammarRegistry(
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
                (ImportSpec("Helper", ".Helper", sp, relative_level=1), ImportSpec("TopSym", "..TopSym", sp, relative_level=2)),
                (LinkSymbolHeader("pkg/sub/worker.py::run", "pkg/sub/worker.py", None, "run", "run", (), "function", "python", True, "public", False, False, sp, arg_count=0),),
                (
                    LinkRawEdge(0, "pkg/sub/worker.py::run", "Helper", EdgeKind.CALLS, True, sp, arg_count=0),
                    LinkRawEdge(1, "pkg/sub/worker.py::run", "TopSym", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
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
                (ImportSpec("alpha", "./top:alpha", sp, relative_level=1), ImportSpec("beta", "./top:beta", sp, relative_level=1)),
                (LinkSymbolHeader("ts/app.ts::main", "ts/app.ts", None, "main", "main", (), "function", "typescript", True, "public", True, False, sp, arg_count=0),),
                (
                    LinkRawEdge(0, "ts/app.ts::main", "alpha<User>", EdgeKind.CALLS, True, sp, arg_count=0),
                    LinkRawEdge(1, "ts/app.ts::main", "beta<int>", EdgeKind.CALLS, True, sp, arg_count=0),
                ),
            ),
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
        py_calls = {e.target_expr: e.target_id for e in out.edges_by_file["pkg/sub/worker.py"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(py_calls["Helper"], "pkg/sub/__init__.py::Helper")
        self.assertEqual(py_calls["TopSym"], "pkg/__init__.py::TopSym")
        mid_aliases = {b.local_alias for b in out.import_bindings if b.source_file == "ts/mid/index.ts"}
        self.assertIn("*:../a", mid_aliases)
        self.assertIn("*:../b", mid_aliases)
        ts_calls = {e.target_expr: e.target_id for e in out.edges_by_file["ts/app.ts"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(ts_calls["alpha<User>"], "ts/a.ts::alpha")
        self.assertEqual(ts_calls["beta<int>"], "ts/b.ts::beta")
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
        reg = GrammarRegistry(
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
                (LinkRawEdge(0, "pkg/app.py::ChildCtrl.go", "self.svc.run", EdgeKind.CALLS, True, sp, arg_count=0),),
            ),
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
                (LinkRawEdge(0, "cs/host_a.cs::Host.Start", "this.eng.Exec", EdgeKind.CALLS, True, sp, arg_count=0),),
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
        wild_bind = next(b for b in out.import_bindings if b.source_file == "pkg/app.py" and b.is_wildcard)
        self.assertEqual(wild_bind.target_ids, ())
        py_calls = {e.target_expr: e.target_id for e in out.edges_by_file["pkg/app.py"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(py_calls["self.svc.run"], "pkg/impl.py::Service.run")
        cs_calls = {e.target_expr: e.target_id for e in out.edges_by_file["cs/host_a.cs"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(cs_calls["this.eng.Exec"], "cs/worker.cs::Engine.Exec")

    def test_named_type_member_priority_and_multi_segment_chains(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        reg = GrammarRegistry(
            AstContributesSpec(
                languages={"python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python")}
            )
        )
        svc_rec = LinkFileRecord(
            "svc.py", "/source", "python", True, False, "hs", ("Service",), (),
            (_sym_hdr("svc.py", "Service", "Service", "class"), _sym_hdr("svc.py", "run", "Service.run", "method", "svc.py::Service")),
            (),
        )
        base_rec = LinkFileRecord(
            "base.py", "/source", "python", True, False, "hb", ("Base",),
            (ImportSpec(target_expr="svc:Service", local_alias="Service", span=sp),),
            (
                _sym_hdr("base.py", "Base", "Base", "class"),
                _sym_hdr("base.py", "bar", "Base.bar", "method", "base.py::Base"),
                _sym_hdr("base.py", "svc", "Base.svc", "field", "base.py::Base", type_expr="Service"),
                _sym_hdr("base.py", "raw", "Base.raw", "field", "base.py::Base"),
            ),
            (),
        )
        a_rec = LinkFileRecord(
            "a.py", "/source", "python", True, False, "ha", ("Outer", "Child", "Other", "top_fn"),
            (ImportSpec(target_expr="base:Base", local_alias="Base", span=sp),),
            (
                _sym_hdr("a.py", "Outer", "Outer", "class"),
                _sym_hdr("a.py", "Inner", "Outer.Inner", "class", "a.py::Outer"),
                _sym_hdr("a.py", "build", "Outer.Inner.build", "method", "a.py::Outer.Inner"),
                _sym_hdr("a.py", "Child", "Child", "class", bases=("Base",)),
                _sym_hdr("a.py", "foo", "Child.foo", "method", "a.py::Child"),
                _sym_hdr("a.py", "Other", "Other", "class"),
                _sym_hdr("a.py", "foo", "Other.foo", "method", "a.py::Other"),
                _sym_hdr("a.py", "bar", "Other.bar", "method", "a.py::Other"),
                _sym_hdr("a.py", "top_fn", "top_fn", "function"),
            ),
            (LinkRawEdge(0, "a.py::Child", "Base", EdgeKind.INHERITS, True, sp),),
        )
        caller_rec = LinkFileRecord(
            "caller.py", "/source", "python", True, False, "hc", ("main",),
            (
                ImportSpec(target_expr="a:Outer", local_alias="Outer", span=sp),
                ImportSpec(target_expr="a:Child", local_alias="Child", span=sp),
                ImportSpec(target_expr="a", local_alias="a", span=sp),
            ),
            (_sym_hdr("caller.py", "main", "main", "function"),),
            (
                LinkRawEdge(0, "caller.py::main", "Child.foo", EdgeKind.CALLS, True, sp),
                LinkRawEdge(1, "caller.py::main", "Child.bar", EdgeKind.CALLS, True, sp),
                LinkRawEdge(2, "caller.py::main", "a.top_fn", EdgeKind.CALLS, True, sp),
                LinkRawEdge(3, "caller.py::main", "Outer.Inner.build", EdgeKind.CALLS, True, sp),
                LinkRawEdge(4, "caller.py::main", "Child.svc.run", EdgeKind.CALLS, True, sp),
                LinkRawEdge(5, "caller.py::main", "Outer.Inner.missing", EdgeKind.CALLS, True, sp),
                LinkRawEdge(6, "caller.py::main", "Child.raw.run", EdgeKind.CALLS, True, sp),
            ),
        )
        out = run_full_4pass_link({"svc.py": svc_rec, "base.py": base_rec, "a.py": a_rec, "caller.py": caller_rec}, reg)
        by_expr = {e.target_expr: e for e in out.edges_by_file["caller.py"] if not e.is_synthetic}
        self.assertEqual(by_expr["Child.foo"].target_id, "a.py::Child.foo")
        self.assertEqual(by_expr["Child.bar"].target_id, "base.py::Base.bar")
        self.assertEqual(by_expr["a.top_fn"].target_id, "a.py::top_fn")
        self.assertEqual(by_expr["Outer.Inner.build"].target_id, "a.py::Outer.Inner.build")
        self.assertEqual(by_expr["Child.svc.run"].target_id, "svc.py::Service.run")
        self.assertEqual(by_expr["Outer.Inner.missing"].resolution_status, ResolutionStatus.UNRESOLVED)
        self.assertEqual(by_expr["Child.raw.run"].resolution_status, ResolutionStatus.UNRESOLVED)

    def test_barrel_imports_body_only_parity_bare_includes_and_url_encoded_md(self) -> None:
        sp = Span(0, 12, 1, 0, 1, 12)
        reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), barrel_filenames=("__init__.py",)),
                    "cpp": LanguageSpec(
                        name="C++",
                        extensions=(".cpp", ".h", ".hpp"),
                        symbol_folding=SymbolFoldingSpec(header_extensions=(".h", ".hpp"), impl_extensions=(".cpp",)),
                    ),
                    "spice": LanguageSpec(name="SPICE", extensions=(".cir", ".lib", ".inc")),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False),
                }
            )
        )
        # 1. Barrel IMPORTS parity between full 4-pass and body_only link
        b_files = {
            "pkg/impl.py": LinkFileRecord(
                "pkg/impl.py", "/source", "python", True, False, "hi", ("ping",), (),
                (LinkSymbolHeader("pkg/impl.py::ping", "pkg/impl.py", None, "ping", "ping", (), "function", "python", True, "public", True, False, sp),),
                (),
            ),
            "pkg/__init__.py": LinkFileRecord(
                "pkg/__init__.py", "/source", "python", True, True, "hb", ("ping",),
                (ImportSpec(target_expr=".impl:ping", local_alias="ping", span=sp, relative_level=1, flags=("reexport",)),),
                (), (),
            ),
            "app.py": LinkFileRecord(
                "app.py", "/source", "python", True, False, "ha", (),
                (ImportSpec(target_expr="pkg:ping", local_alias="ping", span=sp),),
                (), (),
            ),
        }
        full_b = run_full_4pass_link(b_files, reg)
        full_imp = [e for e in full_b.edges_by_file["app.py"] if e.edge_kind == EdgeKind.IMPORTS]
        self.assertEqual(full_imp[0].resolution_status, ResolutionStatus.RESOLVED)
        binds_by_f: dict[str, dict[str, object]] = {}
        for b in full_b.import_bindings:
            binds_by_f.setdefault(b.source_file, {})[b.local_alias] = b
        body_b = run_body_only_link(frozenset({"app.py"}), b_files, binds_by_f, reg)  # type: ignore[arg-type]
        body_imp = [e for e in body_b["app.py"] if e.edge_kind == EdgeKind.IMPORTS]
        self.assertEqual(body_imp[0].resolution_status, full_imp[0].resolution_status)

        # 2. Bare C++/SPICE includes, Markdown links, URL-encoded paths, and zero cross-language hijack
        files = {
            "foo.h": LinkFileRecord("foo.h", "/src", "cpp", True, False, "h0", (), (), (), ()),
            "src/foo.h": LinkFileRecord("src/foo.h", "/src", "cpp", True, False, "h1", (), (), (), ()),
            "include/bar.h": LinkFileRecord("include/bar.h", "/src", "cpp", True, False, "h2", (), (), (), ()),
            "src/main.cpp": LinkFileRecord(
                "src/main.cpp", "/src", "cpp", True, False, "h3", (),
                (
                    ImportSpec("foo.h", "foo.h", sp, relative_level=1),
                    ImportSpec("bar.h", "bar.h", sp, relative_level=0),
                    ImportSpec("*:a::b", "a::b", sp, flags=("wildcard",)),
                ),
                (), (),
            ),
            "sim/models.lib": LinkFileRecord("sim/models.lib", "/src", "spice", True, False, "h4", (), (), (), ()),
            "libs/common.inc": LinkFileRecord("libs/common.inc", "/src", "spice", True, False, "h5", (), (), (), ()),
            "sim/top.cir": LinkFileRecord(
                "sim/top.cir", "/src", "spice", True, False, "h6", (),
                (ImportSpec("models.lib", "models.lib", sp, relative_level=1), ImportSpec("common.inc", "common.inc", sp, relative_level=1)),
                (), (),
            ),
            "config.md": LinkFileRecord("config.md", "/docs", "markdown", False, False, "h7", (), (), (), ()),
            "docs/sub/config.md": LinkFileRecord("docs/sub/config.md", "/docs", "markdown", False, False, "h8", (), (), (), ()),
            "docs/sub/my doc.md": LinkFileRecord("docs/sub/my doc.md", "/docs", "markdown", False, False, "h9a", (), (), (), ()),
            "docs/sub/spec.md": LinkFileRecord(
                "docs/sub/spec.md", "/docs", "markdown", False, False, "h9", (), (),
                (LinkSymbolHeader("docs/sub/spec.md::Overview", "docs/sub/spec.md", None, "Overview", "Overview", (), "section", "markdown", False, "public", True, False, sp),),
                (),
            ),
            "docs/sub/guide.md": LinkFileRecord(
                "docs/sub/guide.md", "/docs", "markdown", False, False, "h10", (), (), (),
                (
                    LinkRawEdge(0, "docs/sub/guide.md::__file__", "spec.md", EdgeKind.REFERENCES, False, sp),
                    LinkRawEdge(1, "docs/sub/guide.md::__file__", "spec.md#Overview", EdgeKind.REFERENCES, False, sp),
                    LinkRawEdge(2, "docs/sub/guide.md::__file__", "./my%20doc.md", EdgeKind.REFERENCES, False, sp),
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
        self.assertEqual(by_src_alias[("src/main.cpp", "foo.h")].target_file, "src/foo.h")
        self.assertEqual(by_src_alias[("src/main.cpp", "bar.h")].target_file, "include/bar.h")
        self.assertEqual(by_src_alias[("src/main.cpp", "*:a::b")].target_expr, "a::b")
        self.assertEqual(by_src_alias[("sim/top.cir", "models.lib")].target_file, "sim/models.lib")
        self.assertEqual(by_src_alias[("sim/top.cir", "common.inc")].target_file, "libs/common.inc")
        self.assertEqual(by_src_alias[("pkg/app.py", "md")].target_file, "config.py")
        self.assertEqual(by_src_alias[("pkg/app.py", "md")].target_ids, ("config.py::md",))
        md_edges = {e.target_expr: e for e in full.edges_by_file["docs/sub/guide.md"]}
        self.assertEqual(md_edges["spec.md"].target_id, "docs/sub/spec.md::__file__")
        self.assertEqual(md_edges["spec.md#Overview"].target_id, "docs/sub/spec.md::Overview")
        self.assertEqual(md_edges["./my%20doc.md"].target_id, "docs/sub/my doc.md::__file__")

    def test_large_scale_csharp_like_linker_and_cancellation(self) -> None:
        sp = Span(0, 20, 1, 0, 1, 20)
        reg = GrammarRegistry(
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
            for ns in ("System", "System.Collections.Generic", "System.Linq", "System.Text", "System.IO")
        )
        files: dict[str, LinkFileRecord] = {}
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
            files[fp] = LinkFileRecord(fp, "/source", "csharp", True, False, f"db{depth}", (f"Base{depth}",), ext_usings, tuple(syms), ())

        for i in range(400):
            fp = f"src/Mod{i:04d}.cs"
            is_part = i < 20
            cls_name = "SharedHost" if is_part else f"Svc{i}"
            cls_fqn = f"App.{cls_name}"
            cls_id = f"{fp}::{cls_fqn}"
            syms = [
                LinkSymbolHeader(cls_id, fp, None, cls_name, cls_fqn, ("App",), "class", "csharp", True, "public", True, is_part, sp, bases=("Base4",)),
                LinkSymbolHeader(f"{fp}::{cls_fqn}.M0", fp, cls_id, "M0", f"{cls_fqn}.M0", ("App", cls_name), "method", "csharp", True, "public", False, False, sp, arg_count=1),
            ]
            src_m = f"{fp}::{cls_fqn}.M0"
            raw_edges = (
                LinkRawEdge(0, src_m, "this.CoreRun", EdgeKind.CALLS, True, sp, arg_count=0),
                LinkRawEdge(1, src_m, "Base0.CoreRun", EdgeKind.CALLS, True, sp, arg_count=0),
                LinkRawEdge(2, src_m, "Console.WriteLine", EdgeKind.CALLS, True, sp, arg_count=1),
            )
            files[fp] = LinkFileRecord(fp, "/source", "csharp", True, False, f"d{i}", (cls_name,), ext_usings, tuple(syms), raw_edges)

        out = run_full_4pass_link(files, reg)
        by_expr = {e.target_expr: e for e in out.edges_by_file["src/Mod0200.cs"] if e.edge_kind == EdgeKind.CALLS}
        self.assertEqual(by_expr["this.CoreRun"].target_id, "src/Base0.cs::App.Base0.CoreRun")
        self.assertEqual(by_expr["Base0.CoreRun"].target_id, "src/Base0.cs::App.Base0.CoreRun")
        self.assertEqual(by_expr["Console.WriteLine"].resolution_status, ResolutionStatus.UNRESOLVED)
        self.assertEqual(len(out.folded_groups), 20)
        self.assertEqual(len([e for e in out.edges_by_file["src/Mod0000.cs"] if e.edge_kind == EdgeKind.MERGES_WITH]), 19)

        tok = CancellationToken()
        tok.cancel()
        with self.assertRaises(YscbError) as cm_cancel:
            run_full_4pass_link(files, reg, cancel_token=tok)
        self.assertEqual(cm_cancel.exception.detail.code, ErrorCode.TASK_CANCELLED)
