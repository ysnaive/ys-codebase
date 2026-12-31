"""L0 self-injected HTML/CSS/SPICE parsers, Markdown refiner, outline, and skeleton slicer tests."""

from __future__ import annotations

from dev.testing import WorkspaceTestFixture, assert_outcome_ok

import yscb.ast.sdk as ast_sdk


class TestL0CustomParsersOutlineAndSlicer(WorkspaceTestFixture):
    """Verify self-injected parser_task, post_parse_tasks, outline filters, and skeleton slicing."""

    def test_html_css_spice_and_markdown_refiner(self) -> None:
        html_src = "<title>Portal</title>\n<h1>Overview</h1>\n<div id=\"app\"></div>\n<main></main>\n"
        css_src = "/* Primary button */\n.btn-primary {\n  --accent: #09f;\n}\n@keyframes fadeIn {}\n"
        spice_src = (
            ".include 'models.lib'\n"
            "* Amplifier subcircuit\n"
            ".subckt AMP in out\n"
            "+ vdd vss\n"
            ".param GAIN=10\n"
            "X1 in out STAGE1\n"
            ".ends\n"
            ".model NMOS1 NMOS\n"
        )
        md_src = (
            "# Architecture\n"
            "See `ScopedVfs.read_bytes`, [`CodeLink`](./real.md#sec), and [spec](./vfs.md#L10).\n"
            "Regex `^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$` and `` `[fake](./nope.md)` `` must NOT emit links.\n"
            "```python\n"
            "# `Ignored.InFence` should not be extracted\n"
            "```\n"
        )

        with self.client() as cli:
            st = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(len(st.available_grammars), 10)
            self.assertEqual(st.missing_grammars, ())

            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("web/index.html", inline_content=html_src),
                            ast_sdk.FileParseItem("web/theme.css", inline_content=css_src),
                            ast_sdk.FileParseItem("ckt/amp.cir", inline_content=spice_src),
                            ast_sdk.FileParseItem("docs/arch.md", inline_content=md_src),
                        )
                    ),
                ),
            )
            self.assertEqual(out.errors, {})
            g_html, g_css, g_spice, g_md = out.graphs

            html_names = [n.name for n in g_html.root_nodes]
            self.assertIn("Portal", html_names)
            self.assertIn("Overview", html_names)
            self.assertIn("#app", html_names)

            css_names = [n.name for n in g_css.root_nodes]
            self.assertIn(".btn-primary", css_names)
            self.assertIn("--accent", css_names)
            self.assertIn("@keyframes fadeIn", css_names)

            self.assertEqual(len(g_spice.imports), 1)
            self.assertEqual(g_spice.imports[0].target_expr, "models.lib")
            subckt = g_spice.root_nodes[0]
            self.assertEqual(subckt.kind, "subcircuit")
            self.assertEqual(subckt.name, "AMP")
            self.assertEqual(subckt.doc_summary, "Amplifier subcircuit")
            self.assertEqual([c.name for c in subckt.children], ["GAIN"])
            self.assertEqual(len(g_spice.outgoing_edges), 1)
            self.assertEqual(g_spice.outgoing_edges[0].target_expr, "STAGE1")

            ref_targets = [e.target_expr for e in g_md.outgoing_edges if e.kind == ast_sdk.EdgeKind.REFERENCES]
            self.assertIn("ScopedVfs.read_bytes", ref_targets)
            self.assertIn("./vfs.md#L10", ref_targets)
            self.assertIn("./real.md#sec", ref_targets)
            self.assertNotIn("?:[a-z0-9._-]*[a-z0-9]", ref_targets)
            self.assertNotIn("./nope.md", ref_targets)
            self.assertNotIn("Ignored.InFence", ref_targets)

    def test_outline_filters_and_skeleton_true_line_numbers(self) -> None:
        sample_py = (
            '"""Scoped VFS demo."""\n'
            "class ScopedVfs:\n"
            '    """Enforce permissions."""\n'
            "\n"
            "    def __init__(self) -> None:\n"
            "        self._x = 1\n"
            "        self._y = 2\n"
            "\n"
            "    def read_bytes(self, uri: str) -> bytes:\n"
            '        """Read raw bytes."""\n'
            "        a = uri.strip()\n"
            "        return a.encode('utf-8')\n"
            "\n"
            "    def __internal_secret(self) -> None:\n"
            "        pass\n"
        )
        target_p = self.sandbox.project_dir / "core" / "scoped.py"
        target_p.parent.mkdir(parents=True, exist_ok=True)
        target_p.write_text(sample_py, encoding="utf-8", newline="\n")

        with self.client() as cli:
            out_outline = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_OUTLINE_REF,
                    ast_sdk.OutlineInput(files=("core/scoped.py",), visibility="non-private"),
                ),
            )
            self.assertEqual(out_outline.exit_code(), 0)
            rendered_outline = out_outline.render_text()
            self.assertIn("ScopedVfs", rendered_outline)
            self.assertIn("read_bytes", rendered_outline)
            self.assertNotIn("__internal_secret", rendered_outline)

            out_nodoc = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_OUTLINE_REF,
                    ast_sdk.OutlineInput(files=("core/scoped.py",), doc=False),
                ),
            )
            self.assertNotIn("Read raw bytes.", out_nodoc.render_text())

            out_skel = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_SLICE_PARTS_REF,
                    ast_sdk.SlicePartsInput(targets=("core/scoped.py::ScopedVfs",), part=ast_sdk.SlicePartKind.SKELETON),
                ),
            )
            self.assertEqual(out_skel.exit_code(), 0)
            skel_txt = out_skel.render_text()
            self.assertIn("5 |     def __init__(self) -> None: ...", skel_txt)
            self.assertIn("9 |     def read_bytes(self, uri: str) -> bytes:", skel_txt)
            self.assertIn('10 |         """Read raw bytes."""', skel_txt)
            self.assertIn("11 |         ...", skel_txt)
            self.assertNotIn("self._y = 2", skel_txt)

            out_body = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_SLICE_PARTS_REF,
                    ast_sdk.SlicePartsInput(
                        targets=("core/scoped.py::ScopedVfs.read_bytes",),
                        part=ast_sdk.SlicePartKind.BODY,
                        raw=True,
                    ),
                ),
            )
            self.assertIn("return a.encode('utf-8')", out_body.render_text())

            out_missing = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_SLICE_PARTS_REF,
                    ast_sdk.SlicePartsInput(targets=("core/scoped.py::DoesNotExist",)),
                ),
            )
            self.assertEqual(out_missing.exit_code(), 1)

    def test_dotfile_markdown_section_headingless_multiline_skeleton_and_overloads(self) -> None:
        # 1. Dotfile path (.agents/...) + Markdown full section span + headingless fallback
        dot_md = self.sandbox.project_dir / ".agents" / "skills" / "auto" / "SKILL.md"
        dot_md.parent.mkdir(parents=True, exist_ok=True)
        dot_md.write_text("# Auto Skill\nLine two\n## Details\nBody line\n", encoding="utf-8", newline="\n")

        plain_md = self.sandbox.project_dir / "docs" / "headingless.md"
        plain_md.parent.mkdir(parents=True, exist_ok=True)
        plain_md.write_text("Plain doc referencing `ScopedVfs.read_bytes`.\nSecond line.\n", encoding="utf-8", newline="\n")

        # 2. Multi-line signature without docstring + @staticmethod/@classmethod + non-UTF-8 bytes
        multi_py = self.sandbox.project_dir / "core" / "multi.py"
        multi_py.parent.mkdir(parents=True, exist_ok=True)
        multi_py.write_bytes(
            b"# raw non-utf8 \xff\xfe comment\n"
            b"class Worker:\n"
            b"    @staticmethod\n"
            b"    def static_op(x: int) -> int:\n"
            b"        return x\n\n"
            b"    def long_sig(\n"
            b"        self,\n"
            b"        a: int,\n"
            b"        b: str,\n"
            b"    ) -> int:\n"
            b"        return a\n"
        )

        # 3. C# overloads + non-callable same-name field for strict overload matching
        ov_cs = self.sandbox.project_dir / "core" / "Overloads.cs"
        ov_cs.write_text(
            "class Box {\n"
            "    public int Open;\n"
            "    public void Open(string s) {}\n"
            "    public void Open(int x) {}\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )

        with self.client() as cli:
            # Dotfile path preserved (both bare and './' prefixed)
            ol_dot = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_OUTLINE_REF,
                    ast_sdk.OutlineInput(files=(".agents/skills/auto/SKILL.md", "./.agents/skills/auto/SKILL.md")),
                ),
            )
            self.assertEqual(ol_dot.exit_code(), 0)
            self.assertEqual(ol_dot.files[0].file_path, ".agents/skills/auto/SKILL.md")
            self.assertEqual(ol_dot.files[1].file_path, ".agents/skills/auto/SKILL.md")
            top_sec = ol_dot.files[0].nodes[0]
            self.assertEqual(top_sec.span.start_line, 1)
            self.assertEqual(top_sec.span.end_line, 4)

            # Headingless Markdown emits fallback doc_section covering full document
            hl_parse = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(items=(ast_sdk.FileParseItem("docs/headingless.md"),)),
                ),
            )
            self.assertEqual(len(hl_parse.graphs[0].root_nodes), 1)
            fb = hl_parse.graphs[0].root_nodes[0]
            self.assertEqual(fb.kind, "doc_section")
            self.assertEqual(fb.span.start_line, 1)
            self.assertEqual(fb.span.end_line, 2)

            # outline -b static finds @staticmethod; multi-line SKELETON preserves full signature + trimmed signature slice
            ol_static = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_OUTLINE_REF, ast_sdk.OutlineInput(files=("core/multi.py",), binding="static")),
            )
            self.assertIn("static_op", ol_static.render_text())
            self.assertNotIn("long_sig", ol_static.render_text())

            sl_skel = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_SLICE_PARTS_REF,
                    ast_sdk.SlicePartsInput(targets=("core/multi.py::Worker",), part=ast_sdk.SlicePartKind.SKELETON),
                ),
            )
            skel_out = sl_skel.render_text()
            self.assertIn("def long_sig(", skel_out)
            self.assertIn("b: str,", skel_out)
            self.assertIn(") -> int: ...", skel_out)

            sl_sig = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_SLICE_PARTS_REF,
                    ast_sdk.SlicePartsInput(targets=("core/multi.py::Worker.static_op",), part=ast_sdk.SlicePartKind.SIGNATURE, raw=True),
                ),
            )
            self.assertEqual(sl_sig.items[0].content, "def static_op(x: int) -> int:")
            self.assertEqual(sl_sig.items[0].span.start_line, sl_sig.items[0].span.end_line)

            # Strict overload matching rejects wrong param type on arg_count tie; bare overload slices all overloads in L0
            sl_ok = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_SLICE_PARTS_REF, ast_sdk.SlicePartsInput(targets=("core/Overloads.cs::Box.Open(int)",))),
            )
            self.assertEqual(sl_ok.exit_code(), 0)
            self.assertIn("Open(int x)", sl_ok.items[0].content)
            sl_bad = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_SLICE_PARTS_REF, ast_sdk.SlicePartsInput(targets=("core/Overloads.cs::Box.Open(float)",))),
            )
            self.assertEqual(sl_bad.exit_code(), 1)
            sl_all_ov = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_SLICE_PARTS_REF, ast_sdk.SlicePartsInput(targets=("method core/Overloads.cs::Box.Open",))),
            )
            self.assertEqual(sl_all_ov.exit_code(), 0)
            self.assertEqual(len(sl_all_ov.items), 2)
            self.assertNotEqual(sl_all_ov.items[0].symbol_id, sl_all_ov.items[1].symbol_id)

            # outline -k properties & comma-separated multi-category filter + negative invalid choice rejection
            props_cs = self.sandbox.project_dir / "core" / "Props.cs"
            props_cs.write_text(
                "namespace Demo;\n"
                "public class Panel {\n"
                "    public int RawField;\n"
                "    public string Title { get; set; }\n"
                "    public void Draw() {}\n"
                "}\n",
                encoding="utf-8",
                newline="\n",
            )
            ol_prop = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_OUTLINE_REF, ast_sdk.OutlineInput(files=("core/Props.cs",), kind="properties")),
            )
            prop_txt = ol_prop.render_text()
            self.assertIn("Title", prop_txt)
            self.assertNotIn("Draw", prop_txt)
            self.assertNotIn("RawField", prop_txt)

            ol_multi = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_OUTLINE_REF,
                    ast_sdk.OutlineInput(files=("core/Props.cs",), kind="methods,properties"),
                ),
            )
            multi_txt = ol_multi.render_text()
            self.assertIn("Title", multi_txt)
            self.assertIn("Draw", multi_txt)
            self.assertNotIn("RawField", multi_txt)

            with self.assertRaises(ValueError):
                ast_sdk.OutlineInput(files=("core/Props.cs",), kind="bogus")
            with self.assertRaises(ValueError):
                ast_sdk.OutlineInput(files=("core/Props.cs",), kind=" , ")

    def test_parenthesized_section_selector_and_docstring_only_skeleton(self) -> None:
        from ast_engine.selector import _apply_ordinal_and_params
        from ast_engine.slicer import _build_skeleton, find_symbols_in_graph

        sp_sec = ast_sdk.Span(0, 20, 1, 0, 2, 0)
        sec_node = ast_sdk.SymbolNode(
            id="docs/guide.md::Overview (v2)",
            name="Overview (v2)",
            scope_path=(),
            fqn="Overview (v2)",
            kind="section",
            language="markdown",
            span=sp_sec,
            detail=ast_sdk.SectionDetail(level=2),
        )
        graph = ast_sdk.FileSymbolGraph(
            file_path="docs/guide.md",
            language="markdown",
            content_hash="h1",
            decl_sig_hash="h2",
            semantic_hash="h3",
            root_nodes=(sec_node,),
            total_lines=2,
        )
        sel = ast_sdk.parse_selector("docs/guide.md::Overview (v2)")
        self.assertEqual(sel.param_types, ("v2",))
        matched = find_symbols_in_graph(graph, sel)
        self.assertEqual([n.id for n in matched], ["docs/guide.md::Overview (v2)"])
        res = _apply_ordinal_and_params([(sec_node, "docs/guide.md", None)], sel)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0][0].id, "docs/guide.md::Overview (v2)")

        # Docstring-only method skeleton must not emit duplicate line numbers
        src = b'class Box:\n    def doc_only(self) -> None:\n        """Only doc."""\n'
        doc_sp = ast_sdk.Span(48, 63, 3, 8, 3, 23)
        meth_node = ast_sdk.SymbolNode(
            id="box.py::Box.doc_only",
            name="doc_only",
            scope_path=("Box",),
            fqn="Box.doc_only",
            kind="method",
            language="python",
            span=ast_sdk.Span(11, 63, 2, 4, 3, 23),
            parts={"body": doc_sp, "doc": doc_sp, "signature": ast_sdk.Span(15, 39, 2, 4, 2, 31)},
            detail=ast_sdk.CallableDetail(signature="def doc_only(self) -> None:", arg_count=0),
        )
        cls_node = ast_sdk.SymbolNode(
            id="box.py::Box",
            name="Box",
            scope_path=(),
            fqn="Box",
            kind="class",
            language="python",
            span=ast_sdk.Span(0, 63, 1, 0, 3, 23),
            children=(meth_node,),
            detail=ast_sdk.TypeDetail(signature="class Box:"),
        )
        _skel, _sp, line_nums = _build_skeleton(src, cls_node)
        self.assertEqual(line_nums, (1, 2, 3))
        self.assertEqual(len(line_nums), len(set(line_nums)))


    def test_balanced_sig_param_extraction_and_non_lf_custom_parser_offsets(self) -> None:
        from ast_engine.parsers.custom_parsers import (
            parse_css_items,
            parse_html_items,
            parse_spice_items,
            refine_markdown_items,
        )
        from ast_engine.selector import _extract_param_segments, extract_signature_param_inner
        from ast_engine.slicer import _callable_matches_param_types, _extract_sig_param_types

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

        sp = ast_sdk.Span(0, 20, 1, 0, 1, 20)
        nd = ast_sdk.SymbolNode(
            id="f.py::foo(tuple[()])",
            name="foo",
            scope_path=(),
            fqn="foo",
            kind="function",
            language="python",
            span=sp,
            detail=ast_sdk.CallableDetail(signature="def foo(x: tuple[()]) -> None:", arg_count=1),
        )
        self.assertTrue(_callable_matches_param_types(nd, ("tuple[()]",)))
        self.assertFalse(_callable_matches_param_types(nd, ("int",)))

        # Non-LF line terminators (\r and \u2028) must produce exact UTF-8 byte offsets
        html_text = "<h1>First</h1>\r<h2>Second</h2>\u2028<h3>Third</h3>"
        html_bytes = html_text.encode("utf-8")
        html_out = parse_html_items(
            ast_sdk.CustomParseInput(
                items=(ast_sdk.CustomParseItem("a.html", "html", html_text, "", include_parts=True),)
            )
        )
        html_by_name = {n.name: n for n in html_out.graphs[0].root_nodes}
        self.assertEqual(set(html_by_name.keys()), {"First", "Second", "Third"})
        self.assertIn("<h2>Second</h2>", html_by_name["Second"].span.slice_text(html_bytes))
        self.assertEqual(html_by_name["Third"].span.slice_text(html_bytes), "<h3>Third</h3>")

        css_text = ".alpha {\r}\u2028.beta { color: red; }"
        css_bytes = css_text.encode("utf-8")
        css_out = parse_css_items(
            ast_sdk.CustomParseInput(items=(ast_sdk.CustomParseItem("a.css", "css", css_text, ""),))
        )
        css_by_name = {n.name: n for n in css_out.graphs[0].root_nodes}
        self.assertIn(".beta", css_by_name)
        self.assertEqual(css_by_name[".beta"].span.slice_text(css_bytes), ".beta { color: red; }")

        spice_text = ".subckt A in out\r.param K=1\u2028.ends"
        spice_bytes = spice_text.encode("utf-8")
        spice_out = parse_spice_items(
            ast_sdk.CustomParseInput(items=(ast_sdk.CustomParseItem("a.cir", "spice", spice_text, ""),))
        )
        sub_a = spice_out.graphs[0].root_nodes[0]
        self.assertEqual(sub_a.span.slice_text(spice_bytes), spice_text)
        self.assertIn(".param K=1", sub_a.children[0].span.slice_text(spice_bytes))

        md_text = "# Intro\nLine\u2028Split\nSee `MyService.run` and [Spec](./spec.md)\n"
        md_bytes = md_text.encode("utf-8")
        intro_sp = ast_sdk.Span(0, 7, 1, 0, 1, 7)
        base_md_graph = ast_sdk.FileSymbolGraph(
            file_path="docs/nonlf.md",
            language="markdown",
            content_hash="h",
            decl_sig_hash="d",
            semantic_hash="s",
            root_nodes=(
                ast_sdk.SymbolNode(
                    id="docs/nonlf.md::Intro",
                    name="Intro",
                    scope_path=(),
                    fqn="Intro",
                    kind="section",
                    language="markdown",
                    span=intro_sp,
                    detail=ast_sdk.SectionDetail(level=1),
                ),
            ),
        )
        md_ref = refine_markdown_items(
            ast_sdk.PostParseRefineInput(items=(ast_sdk.PostParseRefineItem("docs/nonlf.md", md_text, base_md_graph),))
        )
        ref_edges = {e.target_expr: e for e in md_ref.graphs[0].outgoing_edges}
        self.assertIn("MyService.run", ref_edges)
        self.assertIn("./spec.md", ref_edges)
        self.assertEqual(ref_edges["MyService.run"].source_id, "docs/nonlf.md::Intro")
        self.assertEqual(
            ref_edges["MyService.run"].span.slice_text(md_bytes),
            "See `MyService.run` and [Spec](./spec.md)\n",
        )
