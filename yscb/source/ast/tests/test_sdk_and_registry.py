"""Logical unit tests for `yscb.ast.sdk`, Span convergence, parse_selector, and GrammarRegistry."""

from __future__ import annotations

import ast as stdlib_ast

from core.surface.sdk import SemanticUri
from dev.testing import LogicalTestFixture, WorkspaceTestFixture, assert_outcome_ok

from ast_engine.grammar_registry import GrammarRegistry, normalize_space_id, parse_tree_bytes, run_query_matches
from ast_engine.models import (
    AstContributesSpec,
    CallableDetail,
    FileSymbolGraph,
    InlineGrammarSpec,
    LanguageSpec,
    SectionDetail,
    Span,
    SymbolNode,
    TypeDetail,
    ValueDetail,
    make_span_from_points,
    parse_selector,
)
import yscb.ast.sdk as ast_sdk


class TestSdkIdentityAndSpan(LogicalTestFixture):
    """Verify stdlib ast non-shadowing, SDK type identity parity, Span convergence, and DataclassCodec."""

    def test_stdlib_ast_not_shadowed_and_sdk_identity_matches(self) -> None:
        tree = stdlib_ast.parse("x = 1 + 2\n")
        self.assertIsInstance(tree, stdlib_ast.Module)
        self.assertIs(SymbolNode, ast_sdk.SymbolNode)
        self.assertIs(Span, ast_sdk.Span)
        self.assertIs(LanguageSpec, ast_sdk.LanguageSpec)

    def test_span_trailing_newline_convergence_and_ops(self) -> None:
        src = b"def foo():\n    return 1\n"
        sp = make_span_from_points(src, 0, len(src), (0, 0), (2, 0))
        self.assertEqual(sp.start_line, 1)
        self.assertEqual(sp.end_line, 2)
        self.assertEqual(sp.line_count, 2)
        self.assertEqual(sp.slice_text(src), "def foo():\n    return 1\n")
        inner = make_span_from_points(src, 4, 7, (0, 4), (0, 7))
        self.assertTrue(sp.contains(inner))
        self.assertEqual(sp.union(inner), sp)

    def test_symbol_detail_union_discriminators_and_immutability(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        nodes = (
            SymbolNode("a.py::f", "f", (), "f", "function", "python", sp, detail=CallableDetail(arg_count=2)),
            SymbolNode("a.py::C", "C", (), "C", "class", "python", sp, detail=TypeDetail(bases=("Base",))),
            SymbolNode("a.py::v", "v", (), "v", "field", "python", sp, detail=ValueDetail(type_expr="int")),
            SymbolNode("a.md::H", "H", (), "H", "section", "markdown", sp, detail=SectionDetail(level=2)),
        )
        graph = FileSymbolGraph("a.py", "python", "h1", "h2", "h3", root_nodes=nodes)
        self.assertEqual(len(graph.root_nodes), 4)
        self.assertIsInstance(graph.root_nodes[0].detail, CallableDetail)
        self.assertEqual(graph.root_nodes[0].detail.detail_kind, "callable")
        self.assertIsInstance(graph.root_nodes[1].detail, TypeDetail)
        self.assertEqual(graph.root_nodes[1].detail.detail_kind, "type")
        self.assertIsInstance(graph.root_nodes[2].detail, ValueDetail)
        self.assertEqual(graph.root_nodes[2].detail.detail_kind, "value")
        self.assertIsInstance(graph.root_nodes[3].detail, SectionDetail)
        self.assertEqual(graph.root_nodes[3].detail.detail_kind, "section")
        self.assertEqual(graph.root_nodes[0].file_path, "a.py")


class TestParseSelector(LogicalTestFixture):
    """Verify deterministic selector splitting across C++ '::', file prefixes, params, and ordinals."""

    def test_selector_matrix_cases(self) -> None:
        s1 = parse_selector("Outer::Inner::Step")
        self.assertIsNone(s1.file_prefix)
        self.assertEqual(s1.qualified_name, "Outer::Inner::Step")

        s2 = parse_selector("src/engine.cpp::Outer::Inner::Step")
        self.assertEqual(s2.file_prefix, "src/engine.cpp")
        self.assertEqual(s2.qualified_name, "Outer::Inner::Step")

        s3 = parse_selector("method Window.cs::UITK.Window.Open()")
        self.assertEqual(s3.kind_filter, "method")
        self.assertEqual(s3.file_prefix, "Window.cs")
        self.assertEqual(s3.qualified_name, "UITK.Window.Open")
        self.assertEqual(s3.param_types, ())

        s4 = parse_selector("UITK.Window.Open(string, int)")
        self.assertEqual(s4.param_types, ("string", "int"))

        s5 = parse_selector("docs/spec.md::Case.Input#2")
        self.assertEqual(s5.file_prefix, "docs/spec.md")
        self.assertEqual(s5.qualified_name, "Case.Input")
        self.assertEqual(s5.ordinal, 2)

    def test_selector_rejects_empty_or_missing_name(self) -> None:
        with self.assertRaises(ValueError):
            parse_selector("   ")
        with self.assertRaises(ValueError):
            parse_selector("src/a.py::")


class TestGrammarRegistry(LogicalTestFixture):
    """Verify lang_id vs extension indexing, inline-only dialects, SpaceId normalization, and QueryCursor."""

    def test_extension_vs_inline_only_dialect_and_space_norm(self) -> None:
        self.assertEqual(normalize_space_id("source"), "/source")
        self.assertEqual(normalize_space_id("/source"), "/source")
        self.assertEqual(normalize_space_id("mod/docs"), "mod/docs")
        with self.assertRaises(ValueError):
            normalize_space_id("   ")

        spec = AstContributesSpec(
            spaces=("/source",),
            languages={
                "python": LanguageSpec(
                    name="Python",
                    extensions=(".py",),
                    grammar="tree_sitter_python",
                    barrel_filenames=("__init__.py",),
                ),
                "typescript": LanguageSpec(
                    name="TypeScript",
                    extensions=(".ts", ".tsx"),
                    grammar="tree_sitter_typescript:language_typescript",
                    grammar_by_extension={".tsx": "tree_sitter_typescript:language_tsx"},
                ),
                "aw-markdown": LanguageSpec(
                    name="AW Markdown",
                    extensions=(),
                    is_code_domain=False,
                    grammar="tree_sitter_markdown",
                    inline=InlineGrammarSpec(
                        grammar="tree_sitter_markdown:inline_language",
                        region_query_files=(SemanticUri.parse("module://ast/assets/queries/m.scm"),),
                    ),
                ),
            },
        )
        reg = GrammarRegistry(spec)
        self.assertEqual(reg.indexed_extensions(), frozenset({".py", ".ts", ".tsx"}))
        self.assertIsNotNone(reg.get_language_by_id("aw-markdown"))
        self.assertIsNone(reg.match_extension("doc.md"))
        ts_reg = reg.match_extension("app/view.tsx")
        self.assertIsNotNone(ts_reg)
        if ts_reg is not None:
            self.assertEqual(ts_reg.grammar_ref_for_extension(".ts"), "tree_sitter_typescript:language_typescript")
            self.assertEqual(ts_reg.grammar_ref_for_extension(".tsx"), "tree_sitter_typescript:language_tsx")

    def test_lazy_grammar_load_and_query_cursor_execution(self) -> None:
        spec = AstContributesSpec(
            languages={
                "python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                "missing_demo": LanguageSpec(name="Missing", extensions=(".zzz",), grammar="nonexistent_ts_pkg_xyz"),
            }
        )
        reg = GrammarRegistry(spec)
        avail, missing = reg.probe_grammars()
        self.assertIn("python", avail)
        self.assertIn("missing_demo", missing)
        py_lang = reg.load_ts_language("tree_sitter_python")
        tree = parse_tree_bytes(py_lang, b"def hello():\n    return 42\n")
        _q, matches = run_query_matches(py_lang, "(function_definition name: (identifier) @name)", tree.root_node)
        self.assertEqual(len(matches), 1)
        self.assertIn("name", matches[0][1])

        # Compiled ts.Query and thread-local ts.Parser caching
        q_src = "(function_definition name: (identifier) @name)"
        q1 = reg.get_compiled_query("tree_sitter_python", q_src)
        q2 = reg.get_compiled_query("tree_sitter_python", q_src)
        self.assertIs(q1, q2)
        p1 = reg.get_parser("tree_sitter_python")
        p2 = reg.get_parser("tree_sitter_python")
        self.assertIs(p1, p2)

        # Space-scoped extension resolution via space_id / space_ids
        scoped_reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "docs_md": LanguageSpec(name="Docs MD", extensions=(".md",), spaces=("docs",), grammar="tree_sitter_markdown"),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), grammar="tree_sitter_markdown"),
                }
            )
        )
        self.assertTrue(scoped_reg.has_space_scoped_language("guide.md"))
        self.assertEqual(scoped_reg.match_extension("guide.md", space_id="docs").lang_id, "docs_md")
        self.assertEqual(scoped_reg.match_extension("guide.md", space_ids=("project/source", "/docs")).lang_id, "docs_md")
        self.assertEqual(scoped_reg.match_extension("guide.md", space_ids=("project/docs",)).lang_id, "docs_md")
        self.assertEqual(scoped_reg.match_extension("guide.md", space_id="project/source").lang_id, "markdown")

        # Exact owner/docs beats union /docs, and querying union /docs never mis-matches owner-specific alpha/docs
        tier_reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "alpha_md": LanguageSpec(name="Alpha MD", extensions=(".md",), spaces=("alpha/docs",), grammar="tree_sitter_markdown"),
                    "union_md": LanguageSpec(name="Union MD", extensions=(".md",), spaces=("docs",), grammar="tree_sitter_markdown"),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), grammar="tree_sitter_markdown"),
                }
            )
        )
        self.assertEqual(tier_reg.match_extension("g.md", space_id="alpha/docs").lang_id, "alpha_md")
        self.assertEqual(tier_reg.match_extension("g.md", space_id="beta/docs").lang_id, "union_md")
        owner_only_reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "alpha_md": LanguageSpec(name="Alpha MD", extensions=(".md",), spaces=("alpha/docs",), grammar="tree_sitter_markdown"),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), grammar="tree_sitter_markdown"),
                }
            )
        )
        self.assertEqual(owner_only_reg.match_extension("g.md", space_id="/docs").lang_id, "markdown")

    def test_selector_params_filtered_before_ordinal_and_query_cache_identity(self) -> None:
        from ast_engine.selector import _apply_ordinal_and_params

        sp = Span(0, 10, 1, 0, 1, 10)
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

        # Verify global query cache distinguishes distinct ts.Language objects without ABA pollution
        reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                    "javascript": LanguageSpec(name="JS", extensions=(".js",), grammar="tree_sitter_javascript"),
                }
            )
        )
        py_lang = reg.load_ts_language("tree_sitter_python")
        js_lang = reg.load_ts_language("tree_sitter_javascript")
        q_src = "(identifier) @id"
        py_tree = parse_tree_bytes(py_lang, b"alpha = 1\n")
        js_tree = parse_tree_bytes(js_lang, b"const beta = 2;\n")
        q_py, m_py = run_query_matches(py_lang, q_src, py_tree.root_node)
        q_js, m_js = run_query_matches(js_lang, q_src, js_tree.root_node)
        self.assertIsNot(q_py, q_js)
        self.assertGreaterEqual(len(m_py), 1)
        self.assertGreaterEqual(len(m_js), 1)


class TestAstStatusWorkspace(WorkspaceTestFixture):
    """Verify Tier 1 shadow .venv zero-default-space behavior inside an isolated WorkspaceTestFixture."""

    def test_ast_status_runs_in_tier1_sandbox(self) -> None:
        sample = self.sandbox.project_dir / "zero_space_demo.py"
        sample.write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8", newline="\n")
        with self.client() as cli:
            out = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(out.ast_generation, 0)
            self.assertFalse(out.db_exists)
            self.assertFalse(out.is_stale)
            self.assertEqual(out.spaces, ())
            self.assertEqual(len(out.config_hash), 16)
            self.assertIn("none configured", out.render_text())

            # Zero-space L1 sync/find must gracefully noop/empty without creating index.db
            sy = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(sy.relink_mode, "noop")
            q = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(query="greet")))
            self.assertEqual(q.total_matched, 0)
            self.assertFalse(q.is_stale)
            self.assertFalse((self.sandbox.yscb_root / "storage.local" / "ast" / "index.db").exists())

            # L0 outline still works zero-config without L1 spaces
            ol = assert_outcome_ok(self, cli.call(ast_sdk.AST_OUTLINE_REF, ast_sdk.OutlineInput(files=("zero_space_demo.py",))))
            self.assertIn("greet", ol.render_text())
