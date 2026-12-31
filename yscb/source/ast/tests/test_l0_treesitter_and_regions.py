"""L0 Tree-sitter dual-layer driver, 7-language extraction, and SyntaxRegion tests."""

from __future__ import annotations

from core.surface.sdk import ErrorCode
from dev.testing import LogicalTestFixture, WorkspaceTestFixture, assert_outcome_error, assert_outcome_ok

import yscb.ast.sdk as ast_sdk


class TestL0TreeSitterAndRegions(WorkspaceTestFixture):
    """Verify 7-language L0 parsing, dual-layer Markdown regions, and orthogonal hashes."""

    def test_python_receiver_deduction_visibility_and_three_hashes(self) -> None:
        v1 = (
            '"""Module doc."""\n'
            "from .helpers import calc\n"
            "class Service:\n"
            '    """Service doc."""\n'
            "    def __init__(self, name: str) -> None:\n"
            "        self._name: str = name\n"
            "    def run(self, x: int) -> int:\n"
            "        return calc(x)\n"
            "    def _helper(self) -> None:\n"
            "        pass\n"
            "    def __secret(self) -> None:\n"
            "        pass\n"
        )
        v2_comment_only = v1 + "# trailing comment only\n\n"
        v3_body_change = v1.replace("return calc(x)", "return calc(x + 1)")
        v4_sig_change = v1.replace("def run(self, x: int) -> int:", "def run(self, x: int, y: int) -> int:")

        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("pkg/svc.py", inline_content=v1),
                            ast_sdk.FileParseItem("pkg/svc.py", inline_content=v2_comment_only),
                            ast_sdk.FileParseItem("pkg/svc.py", inline_content=v3_body_change),
                            ast_sdk.FileParseItem("pkg/svc.py", inline_content=v4_sig_change),
                        ),
                        include_parts=True,
                    ),
                ),
            )
            self.assertEqual(len(out.graphs), 4)
            g1, g2, g3, g4 = out.graphs
            self.assertEqual(g1.module_doc_summary, "Module doc.")
            self.assertEqual(len(g1.imports), 1)
            self.assertEqual(g1.imports[0].relative_level, 1)

            svc = g1.root_nodes[0]
            self.assertEqual(svc.fqn, "Service")
            methods = {c.name: c for c in svc.children}
            self.assertIn("run", methods)
            run_d = methods["run"].detail
            self.assertIsInstance(run_d, ast_sdk.CallableDetail)
            if isinstance(run_d, ast_sdk.CallableDetail):
                self.assertEqual(run_d.arg_count, 1)
                self.assertEqual(run_d.visibility, "public")
            self.assertIsInstance(methods["__init__"].detail, ast_sdk.CallableDetail)
            if isinstance(methods["__init__"].detail, ast_sdk.CallableDetail):
                self.assertEqual(methods["__init__"].detail.visibility, "public")
            self.assertIsInstance(methods["_helper"].detail, ast_sdk.CallableDetail)
            if isinstance(methods["_helper"].detail, ast_sdk.CallableDetail):
                self.assertEqual(methods["_helper"].detail.visibility, "protected")
            self.assertIsInstance(methods["__secret"].detail, ast_sdk.CallableDetail)
            if isinstance(methods["__secret"].detail, ast_sdk.CallableDetail):
                self.assertEqual(methods["__secret"].detail.visibility, "private")
            self.assertIn("body", methods["run"].parts)
            self.assertIn("signature", methods["run"].parts)

            # Orthogonal hash invariants
            self.assertNotEqual(g1.content_hash, g2.content_hash)
            self.assertEqual(g1.semantic_hash, g2.semantic_hash)
            self.assertEqual(g1.decl_sig_hash, g2.decl_sig_hash)
            self.assertNotEqual(g1.semantic_hash, g3.semantic_hash)
            self.assertEqual(g1.decl_sig_hash, g3.decl_sig_hash)
            self.assertNotEqual(g1.decl_sig_hash, g4.decl_sig_hash)

    def test_csharp_eof_namespace_overloads_and_cpp_out_of_line_visibility(self) -> None:
        cs_src = (
            "namespace UITK;\n"
            "public partial class Window {\n"
            "    private int _x;\n"
            "    public void Open() {}\n"
            "    public void Open(string title, int w) {}\n"
            "}\n"
        )
        cpp_hpp = (
            "namespace core {\n"
            "class Engine {\n"
            "public:\n"
            "    void Step(float dt);\n"
            "private:\n"
            "    int tick_;\n"
            "};\n"
            "}\n"
        )
        cpp_impl = "void core::Engine::Step(float dt) { return; }\n"
        tsx_src = "export const View = () => { return <div />; };\n"

        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("Window.cs", inline_content=cs_src),
                            ast_sdk.FileParseItem("engine.hpp", inline_content=cpp_hpp),
                            ast_sdk.FileParseItem("engine.cpp", inline_content=cpp_impl),
                            ast_sdk.FileParseItem("view.tsx", inline_content=tsx_src),
                        )
                    ),
                ),
            )
            g_cs, g_hpp, g_cpp, g_tsx = out.graphs
            ns = g_cs.root_nodes[0]
            self.assertEqual(ns.fqn, "UITK")
            win = ns.children[0]
            self.assertEqual(win.fqn, "UITK.Window")
            self.assertIsInstance(win.detail, ast_sdk.TypeDetail)
            if isinstance(win.detail, ast_sdk.TypeDetail):
                self.assertIn("partial", win.detail.modifiers)
            open_ids = [c.id for c in win.children if c.name == "Open"]
            self.assertEqual(len(open_ids), 2)
            self.assertIn("Window.cs::UITK.Window.Open()", open_ids)
            self.assertIn("Window.cs::UITK.Window.Open(string, int)", open_ids)

            eng_cls = g_hpp.root_nodes[0].children[0]
            eng_members = {c.name: c for c in eng_cls.children}
            self.assertIsInstance(eng_members["Step"].detail, ast_sdk.CallableDetail)
            if isinstance(eng_members["Step"].detail, ast_sdk.CallableDetail):
                self.assertEqual(eng_members["Step"].detail.visibility, "public")
            self.assertIsInstance(eng_members["tick_"].detail, ast_sdk.ValueDetail)
            if isinstance(eng_members["tick_"].detail, ast_sdk.ValueDetail):
                self.assertEqual(eng_members["tick_"].detail.visibility, "private")

            step_impl = g_cpp.root_nodes[0]
            self.assertEqual(step_impl.scope_path, ("core", "Engine"))
            self.assertEqual(step_impl.name, "Step")
            self.assertEqual(step_impl.fqn, "core::Engine::Step")
            self.assertEqual(step_impl.kind, "method")

            self.assertEqual(g_tsx.language, "typescript")
            self.assertEqual(g_tsx.root_nodes[0].name, "View")

    def test_markdown_dual_layer_regions_and_fence_inline_reparse(self) -> None:
        sample = (
            "---\ntitle: Demo\n---\n"
            "- [x] Verify `ScopedVfs.read_bytes` in [spec](./vfs.md)\n"
            "```python\ndef ping() -> int:\n    return 1\n```\n"
        )
        with self.client() as cli:
            q_out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_REGIONS_REF,
                    ast_sdk.QueryRegionsInput(
                        items=(ast_sdk.FileParseItem("inline_doc.md", inline_content=sample, language="markdown"),),
                    ),
                ),
            )
            self.assertEqual(len(q_out.results), 1)
            regs = q_out.results[0].regions
            kinds = [r.kind for r in regs]
            self.assertIn("frontmatter", kinds)
            self.assertIn("list_item", kinds)
            self.assertIn("task_checkbox", kinds)
            self.assertIn("code_span", kinds)
            self.assertIn("link_destination", kinds)
            self.assertIn("fenced_code_block", kinds)

            list_idx = kinds.index("list_item")
            self.assertNotIn("state", regs[list_idx].attributes)
            chk = regs[kinds.index("task_checkbox")]
            self.assertEqual(chk.attributes.get("state"), "x")
            self.assertEqual(chk.parent_index, list_idx)
            cs = regs[kinds.index("code_span")]
            self.assertEqual(cs.parent_index, list_idx)
            ld = regs[kinds.index("link_destination")]
            self.assertEqual(ld.parent_index, list_idx)

            # query_regions on parser_task language returns empty regions cleanly without error
            html_reg_out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_REGIONS_REF,
                    ast_sdk.QueryRegionsInput(items=(ast_sdk.FileParseItem("page.html", inline_content="<h1>Hi</h1>"),)),
                ),
            )
            self.assertEqual(html_reg_out.errors, {})
            self.assertEqual(len(html_reg_out.results), 1)
            self.assertEqual(html_reg_out.results[0].regions, ())

            fence = regs[kinds.index("fenced_code_block")]
            self.assertEqual(fence.attributes.get("info_string"), "python")
            c_start = fence.attributes.get("content_start_byte")
            c_end = fence.attributes.get("content_end_byte")
            self.assertIsInstance(c_start, int)
            self.assertIsInstance(c_end, int)
            if isinstance(c_start, int) and isinstance(c_end, int):
                py_code = sample.encode("utf-8")[c_start:c_end].decode("utf-8")
                p_out = assert_outcome_ok(
                    self,
                    cli.call(
                        ast_sdk.AST_PARSE_FILES_REF,
                        ast_sdk.ParseFilesInput(
                            items=(ast_sdk.FileParseItem("inline_doc.md#fence", inline_content=py_code, language="python"),),
                        ),
                    ),
                )
                self.assertEqual(p_out.graphs[0].root_nodes[0].name, "ping")

            # Batch size guard & unknown language error capture
            err_out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_QUERY_REGIONS_REF,
                    ast_sdk.QueryRegionsInput(items=(ast_sdk.FileParseItem("x.unknown", inline_content="hi"),)),
                ),
            )
            self.assertIn("x.unknown", err_out.errors)
            huge_items = tuple(ast_sdk.FileParseItem(f"f{i}.py", inline_content="x=1") for i in range(257))
            assert_outcome_error(
                self,
                cli.call(ast_sdk.AST_PARSE_FILES_REF, ast_sdk.ParseFilesInput(items=huge_items)),
                expected_code=ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(ast_sdk.AST_QUERY_REGIONS_REF, ast_sdk.QueryRegionsInput(items=huge_items)),
                expected_code=ErrorCode.CODEC_VALIDATION_FAILED,
            )
            huge_targets = tuple(f"f{i}.py::x" for i in range(257))
            assert_outcome_error(
                self,
                cli.call(ast_sdk.AST_SLICE_PARTS_REF, ast_sdk.SlicePartsInput(targets=huge_targets)),
                expected_code=ErrorCode.CODEC_VALIDATION_FAILED,
            )

    def test_cpp_prototypes_ts_js_parity_python_hoist_and_implements_edges(self) -> None:
        cpp_hdr = (
            "namespace ns {\n"
            "int proto(int a);\n"
            "int* ptr_proto(int a);\n"
            "int& ref_proto(int a);\n"
            "class Child : public ns::Base, public Vec<int>, Base2 {\n"
            "public:\n"
            "    int* method_proto();\n"
            "    using Alias = ns::Other<int>;\n"
            "};\n"
            "using GlobalAlias = int;\n"
            "}\n"
        )
        ts_src = (
            "export class Foo extends Bar implements Baz, Qux {\n"
            "    private x: number;\n"
            "    protected y: string;\n"
            "    #secret: number = 1;\n"
            "    private #hiddenMethod() {}\n"
            "}\n"
            "interface SubIface extends BaseIface {}\n"
            "export const arrowFn = (a: number): number => a + 1;\n"
            "export const funcExpr = function(a: number): number { return a; };\n"
            "const localHelper = () => 42;\n"
            'const cjs = require("./mod");\n'
            'const { a, b: c } = require("./other");\n'
            'export * from "./a";\n'
            'export * from "./b";\n'
        )
        py_src = (
            '__all__ = ["Svc"]\n'
            "import pkg.a\n"
            "import pkg.b\n"
            "from mod1 import *\n"
            "from mod2 import *\n"
            "class Svc:\n"
            "    @staticmethod\n"
            "    def sm(x: int) -> int:\n"
            "        return x\n"
            "    @classmethod\n"
            "    def cm(cls, y: str) -> None:\n"
            "        pass\n"
            "    def __init__(self) -> None:\n"
            "        self._gw: Gateway = Gateway()\n"
            "    def bare_str(self) -> int:\n"
            "        x = 1\n"
            '        "not a docstring"\n'
            "        return x\n"
        )
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("inc/api.hpp", inline_content=cpp_hdr),
                            ast_sdk.FileParseItem("src/app.ts", inline_content=ts_src),
                            ast_sdk.FileParseItem("pkg/svc.py", inline_content=py_src),
                        ),
                        include_parts=True,
                    ),
                ),
            )
            self.assertEqual(out.errors, {})
            g_cpp, g_ts, g_py = out.graphs

            # C++ prototypes, qualified/template bases, aliases
            ns_ch = {c.name: c for c in g_cpp.root_nodes[0].children}
            for sym_name in ("proto", "ptr_proto", "ref_proto", "Child", "GlobalAlias"):
                self.assertIn(sym_name, ns_ch)
            self.assertEqual(ns_ch["GlobalAlias"].kind, "type_alias")
            child_det = ns_ch["Child"].detail
            self.assertIsInstance(child_det, ast_sdk.TypeDetail)
            if isinstance(child_det, ast_sdk.TypeDetail):
                self.assertEqual(child_det.bases, ("ns::Base", "Vec<int>", "Base2"))

            # TS visibility, #private, IMPLEMENTS vs INHERITS, exports, CJS & wildcard imports
            ts_roots = {n.name: n for n in g_ts.root_nodes}
            foo_m = {c.name: c for c in ts_roots["Foo"].children}
            self.assertEqual(foo_m["x"].detail.visibility, "private")
            self.assertEqual(foo_m["y"].detail.visibility, "protected")
            self.assertEqual(foo_m["#secret"].detail.visibility, "private")
            self.assertEqual(foo_m["#hiddenMethod"].detail.visibility, "private")
            self.assertIn("arrowFn", g_ts.exported_names)
            self.assertIn("funcExpr", g_ts.exported_names)
            self.assertNotIn("localHelper", g_ts.exported_names)
            edge_kinds = {(e.source_id.split("::")[-1], e.target_expr): e.kind for e in g_ts.outgoing_edges}
            self.assertEqual(edge_kinds[("Foo", "Bar")], ast_sdk.EdgeKind.INHERITS)
            self.assertEqual(edge_kinds[("Foo", "Baz")], ast_sdk.EdgeKind.IMPLEMENTS)
            self.assertEqual(edge_kinds[("Foo", "Qux")], ast_sdk.EdgeKind.IMPLEMENTS)
            self.assertEqual(edge_kinds[("SubIface", "BaseIface")], ast_sdk.EdgeKind.INHERITS)
            ts_aliases = {i.local_alias for i in g_ts.imports}
            self.assertTrue({"cjs", "a", "c", "*:./a", "*:./b"}.issubset(ts_aliases))

            # Python @staticmethod/@classmethod, self._gw hoisted to class, anchored docstring, dotted/wildcard imports
            self.assertEqual(g_py.exported_names, ("Svc",))
            py_aliases = {i.local_alias for i in g_py.imports}
            self.assertTrue({"pkg.a", "pkg.b", "*:mod1", "*:mod2"}.issubset(py_aliases))
            svc_ch = {c.name: c for c in g_py.root_nodes[0].children}
            self.assertIn("static", svc_ch["sm"].detail.modifiers)
            self.assertIn("static", svc_ch["cm"].detail.modifiers)
            self.assertIn("_gw", svc_ch)
            self.assertEqual(svc_ch["_gw"].kind, "field")
            self.assertEqual(svc_ch["bare_str"].doc_summary, "")
            sm_sig = svc_ch["sm"].parts["signature"]
            self.assertEqual(sm_sig.start_line, sm_sig.end_line)

    def test_csharp_enum_member_extraction(self) -> None:
        block_ns_cs = (
            "namespace YsLib.Core {\n"
            "    public enum DagSolveStatus { Ok = 0, DuplicateNode = 1, MissingRequirement = 2 }\n"
            "}\n"
        )
        file_ns_cs = (
            "namespace YsLib.Core;\n"
            "[Flags]\n"
            "public enum AccessMask : byte {\n"
            "    /// <summary>No access.</summary>\n"
            "    None = 0,\n"
            "    Read = 1,\n"
            "    Write\n"
            "}\n"
            "public class Outer {\n"
            "    public enum Inner { Alpha, Beta = 2 }\n"
            "}\n"
        )
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("DagSolveStatus.cs", inline_content=block_ns_cs),
                            ast_sdk.FileParseItem("AccessMask.cs", inline_content=file_ns_cs),
                        ),
                    ),
                ),
            )
            self.assertEqual(out.errors, {})
            g_block, g_file = out.graphs

            ns = g_block.root_nodes[0]
            self.assertEqual(ns.fqn, "YsLib.Core")
            enum_node = ns.children[0]
            self.assertEqual(enum_node.name, "DagSolveStatus")
            self.assertEqual(enum_node.kind, "enum")
            self.assertEqual(enum_node.fqn, "YsLib.Core.DagSolveStatus")
            self.assertEqual(enum_node.id, "DagSolveStatus.cs::YsLib.Core.DagSolveStatus")
            members = {c.name: c for c in enum_node.children}
            self.assertEqual(set(members.keys()), {"Ok", "DuplicateNode", "MissingRequirement"})
            for m_name in ("Ok", "DuplicateNode", "MissingRequirement"):
                m = members[m_name]
                self.assertEqual(m.kind, "constant")
                self.assertEqual(m.fqn, f"YsLib.Core.DagSolveStatus.{m_name}")
                self.assertEqual(m.id, f"DagSolveStatus.cs::YsLib.Core.DagSolveStatus.{m_name}")
                self.assertIsInstance(m.detail, ast_sdk.ValueDetail)
                if isinstance(m.detail, ast_sdk.ValueDetail):
                    self.assertEqual(m.detail.visibility, "public")

            f_ns = g_file.root_nodes[0]
            f_children = {c.name: c for c in f_ns.children}
            mask = f_children["AccessMask"]
            self.assertEqual(mask.kind, "enum")
            mask_members = {c.name: c for c in mask.children}
            self.assertEqual(set(mask_members.keys()), {"None", "Read", "Write"})
            self.assertEqual(mask_members["None"].doc_summary, "No access.")
            self.assertEqual(mask_members["Write"].fqn, "YsLib.Core.AccessMask.Write")

            outer = f_children["Outer"]
            inner = {c.name: c for c in outer.children}["Inner"]
            self.assertEqual(inner.kind, "enum")
            self.assertEqual({c.name for c in inner.children}, {"Alpha", "Beta"})
            self.assertEqual(inner.children[0].fqn, "YsLib.Core.Outer.Inner.Alpha")

    def test_python_module_constants_pep257_docs_and_pep695_type_aliases(self) -> None:
        py_src = (
            "from typing import Annotated, Final\n"
            "__all__ = ['FileUrl', 'MAX_LEN', 'UserId']\n\n"
            "FileUrl = Annotated[str, 'file']\n"
            '"""A type that accepts file URLs."""\n\n'
            "MAX_LEN: Final[int] = 2083\n"
            "_PROTECTED_FLAG = True\n"
            "__PRIVATE_FLAG = False\n"
            "type UserId = int\n"
            "type Box[T] = list[T]\n"
        )
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(items=(ast_sdk.FileParseItem("pkg/networks.py", inline_content=py_src),)),
                ),
            )
            self.assertEqual(out.errors, {})
            roots = {n.name: n for n in out.graphs[0].root_nodes}
            self.assertNotIn("__all__", roots)
            self.assertEqual(roots["FileUrl"].kind, "constant")
            self.assertEqual(roots["FileUrl"].doc_summary, "A type that accepts file URLs.")
            self.assertEqual(roots["MAX_LEN"].kind, "constant")
            self.assertIsInstance(roots["MAX_LEN"].detail, ast_sdk.ValueDetail)
            if isinstance(roots["MAX_LEN"].detail, ast_sdk.ValueDetail):
                self.assertEqual(roots["MAX_LEN"].detail.visibility, "public")
                self.assertEqual(roots["MAX_LEN"].detail.type_expr, "Final[int]")
            self.assertEqual(roots["_PROTECTED_FLAG"].detail.visibility, "protected")
            self.assertEqual(roots["__PRIVATE_FLAG"].detail.visibility, "private")
            self.assertEqual(roots["UserId"].kind, "type_alias")
            self.assertEqual(roots["Box"].kind, "type_alias")

    def test_ts_inline_type_mixed_imports_csharp_using_and_multiline_doc_chain(self) -> None:
        ts_src = (
            "import DefaultComp, { type Alpha as AlphaT, type as TypeAlias, Beta } from './dep';\n"
            "// First line of leading comment doc\n"
            "// Second line of leading comment doc\n"
            "export function bootApp(): void {}\n"
        )
        cs_src = (
            "using System.IO;\n"
            "using MyApp.IO;\n"
            "/// <summary>\n"
            "/// Multi-line doc summary\n"
            "/// </summary>\n"
            "public class Widget {\n"
            "    public void Run() {}\n"
            "}\n"
        )
        cpp_src = "using namespace a::b;\nint main() { return 0; }\n"
        with self.client() as cli:
            out = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem("web/app.ts", inline_content=ts_src),
                            ast_sdk.FileParseItem("cs/Widget.cs", inline_content=cs_src),
                            ast_sdk.FileParseItem("cpp/main.cpp", inline_content=cpp_src),
                        ),
                        include_parts=True,
                    ),
                ),
            )
            self.assertEqual(out.errors, {})
            by_fp = {g.file_path: g for g in out.graphs}
            ts_g = by_fp["web/app.ts"]
            ts_imps = {(i.local_alias, i.target_expr) for i in ts_g.imports}
            self.assertEqual(
                ts_imps,
                {
                    ("DefaultComp", "./dep:default"),
                    ("AlphaT", "./dep:Alpha"),
                    ("TypeAlias", "./dep:type"),
                    ("Beta", "./dep:Beta"),
                },
            )
            boot_fn = next(n for n in ts_g.root_nodes if n.name == "bootApp")
            self.assertEqual(boot_fn.doc_summary, "First line of leading comment doc")
            self.assertEqual((boot_fn.parts["doc"].start_line, boot_fn.parts["doc"].end_line), (2, 3))
            cs_g = by_fp["cs/Widget.cs"]
            cs_imps = {(i.local_alias, i.target_expr) for i in cs_g.imports}
            self.assertEqual(cs_imps, {("*:System.IO", "System.IO"), ("*:MyApp.IO", "MyApp.IO")})
            widget = next(n for n in cs_g.root_nodes if n.name == "Widget")
            self.assertEqual(widget.doc_summary, "Multi-line doc summary")
            cpp_imps = {(i.local_alias, i.target_expr) for i in by_fp["cpp/main.cpp"].imports}
            self.assertEqual(cpp_imps, {("*:a::b", "a::b")})


class TestL0HashingAndRegionCacheLogical(LogicalTestFixture):
    """Verify CST semantic hash parity, single-pass hashing, and concurrent region cache eviction."""

    def test_cst_semantic_hash_parity_and_single_pass_arg_count(self) -> None:
        from pathlib import Path
        from ast_engine.grammar_registry import GrammarRegistry, parse_tree_bytes
        from ast_engine.hashing import build_cst_token_stream, compute_cst_semantic_hash, hash_cst_token_slice
        from ast_engine.parsers.treesitter_driver import TreeSitterDriver

        reg = GrammarRegistry(
            ast_sdk.AstContributesSpec(
                languages={
                    "python": ast_sdk.LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                    "csharp": ast_sdk.LanguageSpec(name="C#", extensions=(".cs",), grammar="tree_sitter_c_sharp"),
                    "javascript": ast_sdk.LanguageSpec(name="JS", extensions=(".js",), grammar="tree_sitter_javascript"),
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
            self.assertIsNotNone(s_fast)
            self.assertIsNotNone(s_slow)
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

        queries_dir = Path(__file__).resolve().parent.parent / "assets" / "queries"
        samples = [
            ("python", "a.py", ".py", "tree_sitter_python", "python.scm", '"""mod doc"""\n# c1\nclass C:\n    def m(self, x):\n        return f(1, # mid\n            2) + g("a#b", 3)\n'),
            ("cpp", "a.cpp", ".cpp", "tree_sitter_cpp", "cpp.scm", '// top\nint run(int a) {\n    return foo(a, /* inline */ 2) + bar("x//y");\n}\n'),
            ("javascript", "a.js", ".js", "tree_sitter_javascript", "javascript.scm", '// js\nfunction run(x) { return f(x, /* c */ 1) + g(`hi ${x}`); }\n'),
            ("typescript", "a.ts", ".ts", "tree_sitter_typescript:language_typescript", "typescript.scm", '// ts\nexport function run(x: number): number { return f(x, /* c */ 1) + g("s", 2); }\n'),
            ("csharp", "A.cs", ".cs", "tree_sitter_c_sharp", "csharp.scm", '// cs\npublic class A { public int Run(int x) { return F(x, /* c */ 1) + G("s"); } }\n'),
        ]
        driver_reg = GrammarRegistry(
            ast_sdk.AstContributesSpec(
                languages={
                    lid: ast_sdk.LanguageSpec(
                        name=lid,
                        extensions=(ext,),
                        grammar=gram,
                        query_files=(ast_sdk.SemanticUri.parse(f"module://ast/{qfile}"),),
                    )
                    for lid, _fn, ext, gram, qfile, _src in samples
                }
            )
        )
        driver = TreeSitterDriver(driver_reg, lambda u: (queries_dir / u.rsplit("/", 1)[-1]).read_text(encoding="utf-8"))
        for lid, fname, _ext, gram, _qfile, src in samples:
            src_b = src.encode("utf-8")
            rlang = driver_reg.get_language_by_id(lid)
            self.assertIsNotNone(rlang)
            assert rlang is not None
            graph = driver.parse_file(rlang, fname, src_b)
            ts_lang = driver_reg.load_ts_language(gram)
            tree = parse_tree_bytes(ts_lang, src_b, parser=driver_reg.get_parser(gram))
            expected_stream = build_cst_token_stream(tree.root_node, src_b, ts_lang=ts_lang)
            self.assertIsNotNone(expected_stream)
            assert expected_stream is not None
            self.assertEqual(graph.semantic_hash, expected_stream.full_hash(), f"file hash mismatch for {lid}")
            for rn in graph.root_nodes:
                self.assertEqual(rn.semantic_hash, hash_cst_token_slice(expected_stream, rn.span.start_byte, rn.span.end_byte))
            call_counts = {e.target_expr: e.arg_count for e in graph.outgoing_edges if e.kind == ast_sdk.EdgeKind.CALLS}
            self.assertTrue(call_counts)
            for expr, cnt in call_counts.items():
                if expr.lower() in ("f", "foo"):
                    self.assertEqual(cnt, 2)

    def test_region_cache_extension_isolation_and_concurrent_eviction(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        from ast_engine.grammar_registry import GrammarRegistry
        from ast_engine.l0_service import _REGION_CACHE_MAX_ENTRIES, L0Service

        reg = GrammarRegistry(
            ast_sdk.AstContributesSpec(
                languages={
                    "typescript": ast_sdk.LanguageSpec(
                        name="TypeScript",
                        extensions=(".ts", ".tsx"),
                        grammar="tree_sitter_typescript:language_typescript",
                        grammar_by_extension={".tsx": "tree_sitter_typescript:language_tsx"},
                        region_query_files=(ast_sdk.SemanticUri.parse("module://ast/ts.regions.scm"),),
                    ),
                }
            )
        )

        class _RegVfs:
            def read_text(self, _u: str) -> str:
                return "(comment) @region.comment\n(string) @region.string_literal\n"

        class _RegCtx:
            vfs = _RegVfs()

        l0 = L0Service(reg)
        tsx_src = 'const el = <div>"hello" /* not comment */</div>;\n'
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
        self.assertGreater(len(q_out.results[0].regions), 0)
        self.assertEqual(q_out.results[1].regions, ())

        # Stress concurrent eviction well above _REGION_CACHE_MAX_ENTRIES (512) under lock=None
        cfg = ast_sdk.AstConfig()

        def _worker(tid: int) -> int:
            ok = 0
            for idx in range(180):
                src = f"// cmt {tid}_{idx}\nconst s = 'v{tid}_{idx}';\n"
                res = l0.query_regions(
                    _RegCtx(),  # type: ignore[arg-type]
                    ast_sdk.QueryRegionsInput(
                        items=(ast_sdk.FileParseItem(target=f"w{tid}_{idx}.ts", inline_content=src, language="typescript"),),
                        kinds=("comment",),
                    ),
                    cfg,
                )
                if len(res.results) == 1 and len(res.results[0].regions) == 1:
                    ok += 1
            return ok

        with ThreadPoolExecutor(max_workers=4) as pool:
            counts = list(pool.map(_worker, range(4)))
        self.assertEqual(counts, [180, 180, 180, 180])
        self.assertLessEqual(len(l0._region_cache), _REGION_CACHE_MAX_ENTRIES)
