"""L0 Tree-sitter dual-layer driver, 7-language extraction, and SyntaxRegion tests."""

from __future__ import annotations

from core.surface.sdk import ErrorCode
from dev.testing import WorkspaceTestFixture, assert_outcome_error, assert_outcome_ok

import yscb.ast.sdk as ast_sdk


class TestL0TreeSitterAndRegions(WorkspaceTestFixture):
    """Verify 7-language L0 parsing, dual-layer Markdown regions (S03), and orthogonal hashes."""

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
            if isinstance(methods["_helper"].detail, ast_sdk.CallableDetail):
                self.assertEqual(methods["_helper"].detail.visibility, "protected")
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
            if isinstance(eng_members["Step"].detail, ast_sdk.CallableDetail):
                self.assertEqual(eng_members["Step"].detail.visibility, "public")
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
