"""Subsystem tests for embedding preprocessing/probe, selector guard, RRF, [GUARD], and formatter."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
from types import ModuleType

from dev.testing import LogicalTestFixture, WorkspaceTestFixture


def _import_kdb(dotted: str) -> ModuleType:
    pkg_name = "_kdb_unit_pkg"
    kdb_root = Path(__file__).resolve().parent.parent
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(kdb_root)]
        sys.modules[pkg_name] = pkg
    full_name = f"{pkg_name}.{dotted}"
    return sys.modules[full_name] if full_name in sys.modules else importlib.import_module(full_name)


class TestEmbeddingSelectorRrfAndFormatter(LogicalTestFixture):
    """Verify embedding text prep, selector NL guard, 0.5/0.5 RRF, [GUARD], and dual redundancy filter."""

    def test_embedding_preprocess_and_docstring_cap_only(self) -> None:
        emb_mod = _import_kdb("knowledge_db.embedding.service")
        self.assertEqual(emb_mod.canonicalize_model_name("bge-small-zh-v1.5"), "BAAI/bge-small-zh-v1.5")
        self.assertEqual(emb_mod.preprocess_embedding_text("HTMLParser.parse_node"), "html parser parse node")
        long_sig = "def very_long_signature(" + ", ".join(f"arg_{i}: int" for i in range(40)) + ") -> None"
        built = emb_mod.build_symbol_embedding_text("method", "MyClass.very_long_signature", long_sig, "doc_marker " + ("x" * 600))
        self.assertIn("doc marker", built)
        self.assertLess(len(built), len(long_sig) + 520)

    def test_embed_query_and_texts_degrade_to_empty_on_runtime_error(self) -> None:
        emb_mod = _import_kdb("knowledge_db.embedding.service")

        class _ExplodingEmbedder:
            def embed(self, texts: object) -> object:
                raise RuntimeError("simulated onnx runtime inference failure")

        svc = emb_mod.EmbeddingService(
            None,  # type: ignore[arg-type]
            model_name="BAAI/bge-small-zh-v1.5",
            custom_embedder=_ExplodingEmbedder(),
        )
        self.assertEqual(svc.embed_query("hello world"), ())
        self.assertEqual(svc.embed_texts(("hello world",)), ())

    def test_guarded_selector_avoids_natural_language_misfires(self) -> None:
        sel_mod = _import_kdb("knowledge_db.retrieval.selector")
        s1 = sel_mod.infer_query_selector("class ScopedVfs")
        self.assertEqual(s1.effective_query, "ScopedVfs")
        self.assertEqual(s1.inferred_kinds, ("class",))

        s2 = sel_mod.infer_query_selector("resolve_uri()")
        self.assertEqual(s2.effective_query, "resolve_uri")
        self.assertEqual(s2.inferred_kinds, ("function", "method"))

        s3 = sel_mod.infer_query_selector("fn compute_score")
        self.assertEqual(s3.effective_query, "compute_score")
        self.assertEqual(s3.inferred_kinds, ("function", "method", "constructor"))

        # Multi-word NL queries starting with kind keywords must NOT strip prefix
        for nl in ("model download", "section header layout", "type safety design"):
            res = sel_mod.infer_query_selector(nl)
            self.assertEqual(res.effective_query, nl)
            self.assertEqual(res.inferred_kinds, ())

    def test_rrf_cosine_floor_file_group_formula_and_guard_render(self) -> None:
        rrf_mod = _import_kdb("knowledge_db.retrieval.rrf")
        bm_mod = _import_kdb("knowledge_db.lexical.bm25")
        models_mod = _import_kdb("knowledge_db.store.models")
        sdk_mod = _import_kdb("sdk")

        s1 = models_mod.StoredSymbolRow("a.py::fn1", "a.py", "fn1", "fn1", "function", "python", 1, 5, "def fn1()", "", "", 1, 1, 0, 0, "h1")
        s2 = models_mod.StoredSymbolRow("a.py::fn2", "a.py", "fn2", "fn2", "function", "python", 7, 12, "def fn2()", "", "", 1, 1, 0, 0, "h2")
        s3 = models_mod.StoredSymbolRow("b.py::noise", "b.py", "noise", "noise", "function", "python", 1, 3, "def noise()", "", "", 1, 1, 0, 0, "h3")

        bm_hits = (
            bm_mod.Bm25ScoredHit("a.py::fn1", 5.0, ("fn1",), True, False),
            bm_mod.Bm25ScoredHit("a.py::fn2", 3.0, ("fn2",), False, False),
        )
        # b.py::noise has vector-only cosine 0.65 < 0.70 -> must be filtered out
        vec_hits = (("a.py::fn1", 0.91), ("b.py::noise", 0.65), ("a.py::fn2", 0.80))
        fused = rrf_mod.fuse_rrf_rankings(
            bm_hits,
            vec_hits,
            symbols_by_id={s1.symbol_id: s1, s2.symbol_id: s2, s3.symbol_id: s3},
            file_spaces_map={"a.py": ("/docs",), "b.py": ("/docs",)},
            effective_weights={"/docs": 1.2},
            use_hybrid=True,
        )
        self.assertEqual(tuple(h.symbol.symbol_id for h in fused), ("a.py::fn1", "a.py::fn2"))
        groups = rrf_mod.aggregate_file_groups(fused)
        self.assertEqual(len(groups), 1)
        expected_total = fused[0].score + 0.2 * fused[1].score
        self.assertAlmostEqual(groups[0].total_score, expected_total, places=6)

        # [GUARD] renders at top of SearchOutput.render_text()
        out = sdk_mod.SearchOutput(
            query="q", tier="simple", retrieval_mode="lexical_bm25_degraded",
            ast_generation=1, total=0, results=(),
            guard_notice="[GUARD] missing model",
        )
        rendered = out.render_text()
        self.assertTrue(rendered.startswith("[GUARD] missing model\n"))

    def test_dual_redundancy_filter_score_drop_and_stepped_budget(self) -> None:
        red_mod = _import_kdb("knowledge_db.formatter.redundancy")
        ren_mod = _import_kdb("knowledge_db.formatter.renderer")
        rrf_mod = _import_kdb("knowledge_db.retrieval.rrf")
        models_mod = _import_kdb("knowledge_db.store.models")

        # Layer 1: intra-snippet purification removes SPDX, duplicate docstring, and consecutive blanks
        raw_lines = (
            "def f():",
            "# SPDX-License-Identifier: MIT",
            '    """Validate input."""',
            "",
            "",
            "    return 1",
        )
        purified = red_mod.purify_snippet_lines(raw_lines, language="python", summary="Validate input.")
        self.assertNotIn("# SPDX-License-Identifier: MIT", purified)
        self.assertNotIn('    """Validate input."""', purified)
        self.assertEqual(purified[-1], "    return 1")

        # Markdown heading at idx == 0 matching summary is stripped while preserving 1-based line numbers
        md_purified = red_mod.purify_numbered_snippet_lines(
            ((10, "## Architecture Overview"), (11, "Core data flow description.")),
            language="markdown",
            summary="Architecture Overview",
        )
        self.assertEqual(md_purified, ((11, "Core data flow description."),))

        # SearchOutput renders omission footer when 8,000-char budget omits groups
        sdk_mod = _import_kdb("sdk")
        omitted_out = sdk_mod.SearchOutput(
            query="q",
            tier="preview",
            retrieval_mode="lexical_bm25_only",
            ast_generation=1,
            total=7,
            results=(
                sdk_mod.FileSearchGroup(
                    "a.py",
                    1.0,
                    "python",
                    (sdk_mod.SearchMatchItem("f", "function", 1, 2, 1.0, "def f()"),),
                ),
            ),
            omitted_groups=2,
        )
        self.assertIn("omitted 2 file group(s)", omitted_out.render_text())

        # Layer 2: parent container wrapping higher-scoring focused child is dropped
        parent = models_mod.StoredSymbolRow("p.py::C", "p.py", "C", "C", "class", "python", 1, 50, "class C", "", "", 1, 1, 0, 0, "hp")
        child = models_mod.StoredSymbolRow("p.py::C.m", "p.py", "m", "C.m", "method", "python", 10, 20, "def m(self)", "", "", 1, 1, 0, 0, "hc")
        dedup = red_mod.deduplicate_file_hits(
            (rrf_mod.FusedSymbolHit(child, 0.016, (), ()), rrf_mod.FusedSymbolHit(parent, 0.015, (), ()))
        )
        self.assertEqual(tuple(h.symbol.symbol_id for h in dedup), ("p.py::C.m",))

        # Stepped decay budget across 3500 / 6000 / 7000
        self.assertEqual(ren_mod.compute_stepped_line_budget(1000, user_cap=40), 30)
        self.assertLess(ren_mod.compute_stepped_line_budget(5000, user_cap=40), 30)
        self.assertEqual(ren_mod.compute_stepped_line_budget(6500, user_cap=40), 10)
        self.assertEqual(ren_mod.compute_stepped_line_budget(7500, user_cap=40), 0)

        # Auto score-drop cutoff drops tail below top * 0.38 after index 3
        grps = tuple(
            rrf_mod.RankedFileGroup(f"f{i}.py", "python", sc, (), ())
            for i, sc in enumerate((10.0, 9.0, 8.0, 7.0, 2.0, 1.0))
        )
        kept = ren_mod.apply_auto_score_drop_cutoff(grps)
        self.assertEqual(len(kept), 4)


class TestEmbeddingOfflineProbeCache(WorkspaceTestFixture):
    """Verify <1ms offline probe and corrupt .onnx negative cache."""

    def test_offline_probe_missing_and_corrupt_negative_cache(self) -> None:
        from typing import ClassVar
        from core.surface.sdk import DispatchMode, Empty, Module, ModuleEnv, SecurityTier, TaskContext, TaskRef, task
        from core.surface.sdk.advanced import TaskId
        from dev.testing import assert_outcome_ok

        emb_mod = _import_kdb("knowledge_db.embedding.service")
        schema_mod = _import_kdb("knowledge_db.store.schema")
        test_case = self

        class _EmbProbeMod(Module):
            id: ClassVar[str] = "kdbembprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            @task(cli=None, name="probe", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def probe(self, ctx: TaskContext) -> dict[str, bool]:
                svc = emb_mod.EmbeddingService(ctx.vfs, model_name="BAAI/bge-small-zh-v1.5")
                test_case.assertFalse(svc.has_local_model())
                test_case.assertEqual(svc.embed_query("hello"), ())
                bad_uri = "storage.local://@/models/baai--bge-small-zh-v1.5/model.onnx"
                ctx.vfs.write_bytes(bad_uri, b"not-a-valid-onnx-binary")
                test_case.assertTrue(svc.has_local_model())
                test_case.assertEqual(svc.embed_query("hello"), ())
                test_case.assertFalse(svc.has_local_model())
                probe_res = svc.probe_status()
                test_case.assertFalse(probe_res.downloaded)
                test_case.assertIn("failed initialization", probe_res.error_message)

                # Empty effective spaces emits friendly [GUARD] guidance instead of silent 0 results
                cfg_mod = _import_kdb("knowledge_db.config")
                lex_mod = _import_kdb("knowledge_db.lexicon.engine")
                ret_mod = _import_kdb("knowledge_db.retrieval.engine")
                repo_mod = _import_kdb("knowledge_db.store.repository")
                sdk_mod = _import_kdb("sdk")
                test_case.assertIsNotNone(self._db)
                repo = repo_mod.KdbRepository(self._db)
                out_empty = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(query=("hello",)),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={},
                    doc_types=("readme",),
                )
                test_case.assertEqual(out_empty.total, 0)
                test_case.assertIs(type(out_empty.guard_notice), str)
                test_case.assertIn("space_weights", out_empty.guard_notice)
                test_case.assertIn("[GUARD]", out_empty.render_text())
                out_blank = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(query=()),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={},
                    doc_types=("readme",),
                )
                test_case.assertEqual(out_blank.guard_notice, "")
                return {"ok": True}

        with self.client(_EmbProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbembprobe.probe"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])
