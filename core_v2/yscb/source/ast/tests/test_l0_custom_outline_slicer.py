"""L0 self-injected HTML/CSS/SPICE parsers, Markdown refiner, outline, and skeleton slicer tests."""

from __future__ import annotations

from dev.testing import WorkspaceTestFixture, assert_outcome_ok

import yscb.ast.sdk as ast_sdk


class TestL0CustomParsersOutlineAndSlicer(WorkspaceTestFixture):
    """Verify self-injected parser_task, post_parse_tasks, outline filters, and S01 skeleton slicing."""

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
            "See `ScopedVfs.read_bytes` and [spec](./vfs.md#L10).\n"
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
            self.assertNotIn("Ignored.InFence", ref_targets)

    def test_outline_filters_and_s01_skeleton_true_line_numbers(self) -> None:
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
