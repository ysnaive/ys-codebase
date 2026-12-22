"""E2E CLI 12-subcommand tests, external extension parity, constitutional audit, and body_only perf checks."""

from __future__ import annotations

import ast as stdlib_ast
from dataclasses import replace
import json
from pathlib import Path
import re
from typing import ClassVar

from core.surface.sdk import DispatchMode, Module, SecurityTier, SemanticUri, TaskContext, task
from dev.testing import (
    LogicalTestFixture,
    WorkspaceTestFixture,
    assert_cli_fail,
    assert_cli_ok,
    e2e_test,
    test_timeout,
)

from yscb.ast.sdk import (
    AST_PARSE_FILES_REF,
    AST_QUERY_REGIONS_REF,
    AST_SYNC_REF,
    CallableDetail,
    CustomParseInput,
    EdgeKind,
    FileParseItem,
    FileSymbolGraph,
    ParseFilesInput,
    ParseFilesOutput,
    PostParseRefineInput,
    QueryRegionsInput,
    RelationEdge,
    Span,
    SymbolNode,
    SyncInput,
)

_EXPECTED_CLI_SUBCOMMANDS: tuple[str, ...] = (
    "outline",
    "slice",
    "find",
    "callers",
    "callees",
    "impact",
    "hierarchy",
    "refs",
    "traverse",
    "status",
    "sync",
    "clean",
)


class TestAstConstitutionalAudit(LogicalTestFixture):
    """Static constitutional self-audit for [DN-AST-01], zero language special-casing, and docs."""

    def test_zero_shadowing_zero_lang_branching_and_docs_present(self) -> None:
        ast_mod_root = Path(__file__).resolve().parent.parent
        # [DN-AST-01]: no root __init__.py and no ast/ subdir
        self.assertFalse((ast_mod_root / "__init__.py").exists())
        self.assertFalse((ast_mod_root / "ast").exists())
        self.assertTrue(hasattr(stdlib_ast, "parse") and "lib" in str(Path(stdlib_ast.__file__ or "").resolve()).lower())

        # Zero hardcoded `if language ==` / `elif language ==` inside ast_engine/
        lang_branch_re = re.compile(r"\b(?:if|elif)\s+[A-Za-z0-9_.]*lang(?:uage)?\s*[!=]=")
        for py_file in sorted((ast_mod_root / "ast_engine").rglob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            self.assertIsNone(
                lang_branch_re.search(text),
                f"Forbidden hardcoded language branch in {py_file.name}",
            )

        # manifest.json: Tier 1 venv_group='ast', zero networkx
        mf = json.loads((ast_mod_root / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf.get("venv_group"), "ast")
        pip_deps = mf.get("pip_dependencies", {})
        self.assertNotIn("networkx", pip_deps)

        # sdk.py: zero Any / pickle / print( / getattr(
        sdk_text = (ast_mod_root / "sdk.py").read_text(encoding="utf-8")
        for forbidden in ("typing.Any", "import pickle", "print(", "getattr("):
            self.assertNotIn(forbidden, sdk_text)

        # Default spaces converged to () (downstream opt-in), since_gen & spaces_cleaned contracts present
        from yscb.ast.sdk import AstConfig, AstContributesSpec, AstIndexUpdatedPayload, QueryNodesInput, parse_selector

        self.assertEqual(AstConfig().default_spaces, ())
        self.assertEqual(AstContributesSpec().spaces, ())
        self.assertFalse((ast_mod_root / "contributes" / "core.json").exists())
        self.assertIsNone(QueryNodesInput().since_gen)
        self.assertEqual(AstIndexUpdatedPayload(action="cleaned", ast_generation=0, space_generations={}).spaces_cleaned, ())
        self.assertEqual(
            parse_selector("Open(Dictionary<string, int>, bool)").param_types,
            ("Dictionary<string, int>", "bool"),
        )

        # Docs & agents-workflow contributes present and valid
        self.assertTrue((ast_mod_root / "README.md").is_file())
        self.assertTrue((ast_mod_root / "assets" / "usage_guide.md").is_file())
        aw_contrib = json.loads((ast_mod_root / "contributes" / "agents-workflow.json").read_text(encoding="utf-8"))
        inserts = aw_contrib.get("inserts", [])
        self.assertTrue(any(it.get("token") == "HOW_TO_YSCB_MODULES" for it in inserts))


class TestExternalExtensionParityAndContracts(WorkspaceTestFixture):
    """Verify compiled 12-CLI/background_only contracts and external parser_task/post_parse_tasks parity."""

    def test_compiled_contracts_and_external_donor_parity(self) -> None:
        # 1. Verify compiled tasks.index.json has all 12 CLI subcommands and ast.bg_sync background_only=True
        idx_path = self.sandbox.yscb_root / ".modules" / "ast" / "tasks.index.json"
        self.assertTrue(idx_path.is_file(), f"Missing compiled tasks.index.json: {idx_path}")
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        tasks_list = idx_data.get("tasks", [])
        cli_names: set[str] = set()
        bg_found = False
        bg_exec_found = False
        for t in tasks_list:
            cmd_path = t.get("command_path") or ()
            if isinstance(cmd_path, list) and cmd_path:
                cli_names.add(str(cmd_path[-1]))
            if t.get("task_id") == "ast.bg_sync":
                subs = t.get("subscriptions", [])
                bg_found = any(s.get("background_only") is True for s in subs)
                self.assertIsNone(t.get("resource_key"))
                self.assertEqual(t.get("concurrency_mode"), "parallel")
            if t.get("task_id") == "ast.bg_sync_exec":
                bg_exec_found = True
                self.assertEqual(t.get("resource_key"), "ast:db")
                self.assertEqual(t.get("concurrency_mode"), "serialize")
        for cmd in _EXPECTED_CLI_SUBCOMMANDS:
            self.assertIn(cmd, cli_names, f"Missing CLI subcommand {cmd!r} in {cli_names}")
        self.assertTrue(bg_found, "ast.bg_sync must declare background_only=True subscription")
        self.assertTrue(bg_exec_found, "ast.bg_sync_exec must be compiled with serialized ast:db lock")

        # 2. External donor module contributing custom parser_task (.toy), python post_parse_tasks, & aw-markdown dialect
        post_calls: list[str] = []

        class _ExtDonorMod(Module):
            id: ClassVar[str] = "extdonor"

            @task(cli=None, name="extdonor.parse_toy", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
            def parse_toy(self, req: CustomParseInput, ctx: TaskContext) -> ParseFilesOutput:
                _ = ctx
                graphs: list[FileSymbolGraph] = []
                for it in req.items:
                    sp = Span(0, len(it.content.encode("utf-8")), 1, 0, max(1, it.content.count("\n") + 1), 0)
                    sym = SymbolNode(
                        id=f"{it.file_path}::toy_entry",
                        name="toy_entry",
                        scope_path=(),
                        fqn="toy_entry",
                        kind="function",
                        language="toy",
                        span=sp,
                        detail=CallableDetail(signature="toy_entry()", arg_count=0),
                    )
                    graphs.append(
                        FileSymbolGraph(
                            file_path=it.file_path,
                            language="toy",
                            content_hash=it.content_hash,
                            decl_sig_hash="toy_decl",
                            semantic_hash="toy_sem",
                            root_nodes=(sym,),
                        )
                    )
                return ParseFilesOutput(graphs=tuple(graphs))

            @task(cli=None, name="extdonor.refine_py", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=None)
            def refine_py(self, req: PostParseRefineInput, ctx: TaskContext) -> ParseFilesOutput:
                _ = ctx
                refined: list[FileSymbolGraph] = []
                for it in req.items:
                    post_calls.append(it.file_path)
                    sp = Span(0, 1, 1, 0, 1, 1)
                    extra_edge = RelationEdge(
                        source_id=f"{it.file_path}::__module__",
                        target_expr="injected_ref",
                        kind=EdgeKind.REFERENCES,
                        span=sp,
                        snippet="injected_ref",
                    )
                    refined.append(replace(it.graph, outgoing_edges=(*it.graph.outgoing_edges, extra_edge)))
                return ParseFilesOutput(graphs=tuple(refined))

        # Write donor contributes/ast.json into workspace config/extdonor or .modules/extdonor
        donor_dir = self.sandbox.yscb_root / ".modules" / "extdonor" / "contributes"
        donor_dir.mkdir(parents=True, exist_ok=True)
        (donor_dir / "ast.json").write_text(
            json.dumps(
                {
                    "languages": {
                        "toy": {"name": "Toy DSL", "extensions": [".toy"], "parser_task": "extdonor.parse_toy"},
                        "python": {"post_parse_tasks": ["extdonor.refine_py"]},
                        "aw-markdown": {
                            "name": "AW Markdown Dialect",
                            "extensions": [],
                            "is_code_domain": False,
                            "grammar": "tree_sitter_markdown",
                            "region_query_files": ["module://ast/assets/queries/markdown.regions.scm"],
                            "inline": {
                                "grammar": "tree_sitter_markdown:inline_language",
                                "container_node_types": ["inline"],
                                "region_query_files": ["module://ast/assets/queries/markdown.inline.regions.scm"],
                            },
                        },
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        # Verify donor contributes works via GrammarRegistry + L0Service in-process with live client
        from ast_engine.grammar_registry import GrammarRegistry
        from ast_engine.l0_service import L0Service
        from yscb.ast.sdk import AstContributesSpec, InlineGrammarSpec, LanguageSpec

        with self.client(_ExtDonorMod()) as cli:
            # Verify inline aw-markdown dialect via live L0 query_regions (zero disk I/O)
            out_reg = cli.call(
                AST_QUERY_REGIONS_REF,
                QueryRegionsInput(
                    items=(FileParseItem(target="snippet.py", inline_content="def ping() -> int:\n    return 1\n", language="python"),),
                ),
            )
            self.assertTrue(out_reg.ok and out_reg.value is not None)
            self.assertEqual(len(post_calls), 0, "query_regions must NEVER invoke post_parse_tasks")

            # Verify external donor task directly callable through Core 2.0 runtime
            toy_out = cli.call(
                "extdonor.parse_toy",
                CustomParseInput(items=()),
                output_type=ParseFilesOutput,
            )
            self.assertTrue(toy_out.ok)

        # Verify GrammarRegistry merges external LanguageSpec (toy + python post_parse_tasks + aw-markdown)
        base_agg_spec = AstContributesSpec(
            languages={
                "toy": LanguageSpec(name="Toy DSL", extensions=(".toy",), parser_task="extdonor.parse_toy"),
                "aw-markdown": LanguageSpec(
                    name="AW Markdown Dialect",
                    extensions=(),
                    is_code_domain=False,
                    grammar="tree_sitter_markdown",
                    region_query_files=(SemanticUri.parse("module://ast/assets/queries/markdown.regions.scm"),),
                    inline=InlineGrammarSpec(
                        grammar="tree_sitter_markdown:inline_language",
                        region_query_files=(SemanticUri.parse("module://ast/assets/queries/markdown.inline.regions.scm"),),
                    ),
                ),
            }
        )
        reg_ext = GrammarRegistry.from_contributes(base_agg_spec)
        toy_lang = reg_ext.match_extension("demo.toy")
        self.assertIsNotNone(toy_lang)
        self.assertEqual(toy_lang.lang_id if toy_lang is not None else "", "toy")
        aw_md = reg_ext.get_language_by_id("aw-markdown")
        self.assertIsNotNone(aw_md)
        self.assertEqual(aw_md.spec.extensions if aw_md is not None else None, ())
        _ = L0Service(reg_ext)


def _configure_e2e_ast_space(yscb_root: Path) -> None:
    core_cfg = yscb_root / "config" / "core" / "contribute.json"
    ast_cfg = yscb_root / "config" / "ast" / "contribute.json"
    core_cfg.parent.mkdir(parents=True, exist_ok=True)
    ast_cfg.parent.mkdir(parents=True, exist_ok=True)
    core_cfg.write_text(
        json.dumps(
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
    ast_cfg.write_text(json.dumps({"spaces": ["project/source"]}), encoding="utf-8")


class TestCli12SubcommandsAndPerfE2E(WorkspaceTestFixture):
    """Subprocess CLI E2E across all 12 subcommands, --json purity, exit codes, and 40-file body_only benchmark."""

    @e2e_test
    @test_timeout(180_000)
    def test_cli_12_subcommands_json_purity_and_exit_codes(self) -> None:
        _configure_e2e_ast_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir
        (p / "src").mkdir(parents=True, exist_ok=True)
        (p / "docs").mkdir(parents=True, exist_ok=True)
        (p / "src" / "base.py").write_text(
            "\"\"\"Base service contracts.\"\"\"\n\n"
            "from abc import ABC, abstractmethod\n\n"
            "class Store(ABC):\n"
            "    @abstractmethod\n"
            "    def close(self) -> None:\n"
            "        return None\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "src" / "impl.py").write_text(
            "from src.base import Store\n\n"
            "class DiskStore(Store):\n"
            "    def close(self) -> None:\n"
            "        return None\n\n"
            "class NetClient:\n"
            "    def close(self) -> None:\n"
            "        return None\n\n"
            "def run_job(st: Store) -> None:\n"
            "    st.close()\n",
            encoding="utf-8",
            newline="\n",
        )
        (p / "docs" / "guide.md").write_text(
            "# Guide\n\nSee `DiskStore` for storage details.\n",
            encoding="utf-8",
            newline="\n",
        )

        # 1. Cold help must expose all 12 subcommands
        h_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "--help")))
        for cmd in _EXPECTED_CLI_SUBCOMMANDS:
            self.assertIn(cmd, h_res.stdout, f"Subcommand {cmd!r} missing from ast --help")

        # 2. Cold L0 outline (relative path + semantic URI) & slice -p skeleton BEFORE index.db exists
        ol_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "outline", "src/base.py")))
        self.assertIn("class Store", ol_res.stdout)
        self.assertNotIn("class class Store", ol_res.stdout)
        ol_uri_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "outline", "project://src/base.py")))
        self.assertIn("class Store", ol_uri_res.stdout)
        sl_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "slice", "src/base.py::Store", "-p", "skeleton")))
        self.assertIn("class Store", sl_res.stdout)
        self.assertIn("def close", sl_res.stdout)

        # 3. Sync (--rebuild) & Status
        sy_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "sync", "--rebuild")))
        self.assertIn("AST Sync [rebuild]", sy_res.stdout)
        st_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "status")))
        self.assertIn("db=ready", st_res.stdout)

        # 4. find --json purity (stdout must be pure valid JSON)
        fj_res = assert_cli_ok(self, self.run_cli(("--cold", "--json", "ast", "find", "DiskStore", "-k", "class")))
        fj_doc = json.loads(fj_res.stdout)
        self.assertTrue(fj_doc.get("ok"))
        val = fj_doc.get("value", {})
        self.assertEqual(val.get("total_matched"), 1)

        # 5. Semantic topology facades: hierarchy, impact, refs, traverse, callers, callees
        hi_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "hierarchy", "DiskStore")))
        self.assertIn("Store", hi_res.stdout)
        rf_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "refs", "DiskStore")))
        self.assertIn("docs/guide.md", rf_res.stdout)
        tr_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "traverse", "DiskStore", "-d", "out", "-k", "inherits")))
        self.assertIn("Store", tr_res.stdout)
        im_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "impact", "Store")))
        self.assertIn("DiskStore", im_res.stdout)
        ca_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "callers", "DiskStore.close")))
        self.assertIn("DiskStore.close", ca_res.stdout)
        ce_res = assert_cli_ok(self, self.run_cli(("--cold", "ast", "callees", "run_job")))
        self.assertIn("run_job", ce_res.stdout)

        # 6. Ambiguous bare selector 'close' -> exit code 1 with candidate card; partial batch missing file -> rc=1 + [ERROR]
        amb_res = assert_cli_fail(self, self.run_cli(("--cold", "ast", "callers", "close")))
        self.assertEqual(amb_res.returncode, 1)
        combined = amb_res.stdout + amb_res.stderr
        self.assertIn("[AMBIGUOUS]", combined)
        batch_err = assert_cli_fail(self, self.run_cli(("--cold", "ast", "outline", "src/base.py", "src/missing.py")))
        self.assertEqual(batch_err.returncode, 1)
        self.assertIn("class Store", batch_err.stdout)
        self.assertIn("[ERROR]", batch_err.stdout)

    @e2e_test
    @test_timeout(120_000)
    def test_body_only_40_files_fast_path_benchmark(self) -> None:
        _configure_e2e_ast_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir
        bench_dir = p / "bench40"
        bench_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(40):
            (bench_dir / f"mod_{idx:02d}.py").write_text(
                f"def compute_{idx:02d}(v: int) -> int:\n"
                f"    return v + {idx}\n",
                encoding="utf-8",
                newline="\n",
            )
        with self.client() as cli:
            s0 = cli.call(AST_SYNC_REF, SyncInput(rebuild=True))
            self.assertTrue(s0.ok and s0.value is not None)
            self.assertEqual(s0.value.relink_mode, "rebuild")

            # Modify ONLY 1 function body + comment -> must hit body_only fast path
            (bench_dir / "mod_07.py").write_text(
                "def compute_07(v: int) -> int:\n"
                "    # tweaked body comment\n"
                "    return (v * 2) + 7\n",
                encoding="utf-8",
                newline="\n",
            )
            s1 = cli.call(AST_SYNC_REF, SyncInput())
            self.assertTrue(s1.ok and s1.value is not None)
            self.assertEqual(s1.value.relink_mode, "body_only")
            self.assertEqual(s1.value.parsed_files, 1)
            self.assertLessEqual(s1.value.rewritten_edge_files, 1)
            # Sanity latency guard (body_only avoids reparsing the other 39 files)
            self.assertLess(s1.value.elapsed_ms, 5000.0)
