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

    def test_rank_normalized_matrix_38k_accuracy_and_latency(self) -> None:
        import time
        import numpy as np

        emb_mod = _import_kdb("knowledge_db.embedding.service")
        rng = np.random.default_rng(42)
        n_vecs = 38_476
        dim = 512
        raw = rng.standard_normal((n_vecs, dim)).astype(np.float32)
        norms = np.linalg.norm(raw, axis=1, keepdims=True)
        mat = np.ascontiguousarray(raw / norms, dtype="<f4")
        q_raw = rng.standard_normal(dim).astype(np.float32)
        q_unit = q_raw / float(np.linalg.norm(q_raw))
        q_tuple = tuple(float(x) for x in q_unit)
        sym_ids = tuple(f"f{i // 15}.cs::Sym{i}" for i in range(n_vecs))

        # Unmasked 38k ranking latency < 200ms and exact Top-20 match vs brute-force
        t0 = time.monotonic()
        top20 = emb_mod.rank_normalized_matrix(q_tuple, sym_ids, mat, top_k=20)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(elapsed_ms, 200.0, f"38k rank_normalized_matrix took {elapsed_ms:.1f}ms")
        self.assertEqual(len(top20), 20)

        brute_dots = mat @ q_unit
        brute_top20 = sorted(
            ((sym_ids[i], float(brute_dots[i])) for i in range(n_vecs)),
            key=lambda p: (-p[1], p[0]),
        )[:20]
        self.assertEqual([s for s, _ in top20], [s for s, _ in brute_top20])
        for (_, sc_fast), (_, sc_ref) in zip(top20, brute_top20):
            self.assertAlmostEqual(sc_fast, sc_ref, places=5)

        # Masked ranking (sparse <25% mask and dense >=25% mask) matches brute-force exactly
        for ratio in (0.05, 0.60):
            mask = [bool((i * 17) % 100 < int(ratio * 100)) for i in range(n_vecs)]
            masked_top = emb_mod.rank_normalized_matrix(q_tuple, sym_ids, mat, top_k=15, mask=mask)
            brute_masked = sorted(
                ((sym_ids[i], float(brute_dots[i])) for i in range(n_vecs) if mask[i]),
                key=lambda p: (-p[1], p[0]),
            )[:15]
            self.assertEqual([s for s, _ in masked_top], [s for s, _ in brute_masked])

        # Exact tie-break determinism (all-identical rows sort lexicographically by symbol_id)
        tie_mat = np.repeat(q_unit.reshape(1, dim), 25, axis=0).astype("<f4")
        tie_ids = tuple(f"sym_{i:02d}" for i in range(25))
        tie_top = emb_mod.rank_normalized_matrix(q_tuple, tie_ids, tie_mat, top_k=10)
        self.assertEqual([s for s, _ in tie_top], [f"sym_{i:02d}" for i in range(10)])

        # Pure-Python fallback matches numpy path
        py_rows = tuple(tuple(float(v) for v in mat[i]) for i in range(30))
        py_top = emb_mod.rank_normalized_matrix(q_tuple, sym_ids[:30], py_rows, top_k=5)
        np_top = emb_mod.rank_normalized_matrix(q_tuple, sym_ids[:30], mat[:30], top_k=5)
        self.assertEqual([s for s, _ in py_top], [s for s, _ in np_top])

    def test_tokenizer_cache_isascii_parity_and_lexicon_cached_expansion(self) -> None:
        import time

        tok_mod = _import_kdb("knowledge_db.lexical.tokenizer")
        cfg_mod = _import_kdb("knowledge_db.config")
        lex_eng = _import_kdb("knowledge_db.lexicon.engine")

        tok = tok_mod.MultilingualTokenizer()
        sample = "解析HTMLParser與scoped_vfs的HttpClientFactory與雙緩衝交換"
        first = tok.tokenize(sample)
        second = tok.tokenize(sample)
        self.assertEqual(first, second)
        self.assertIn("html", first)
        self.assertIn("parser", first)
        self.assertIn("htmlparser", first)
        self.assertIn("httpclientfactory", first)
        self.assertIn("雙緩", first)

        # Speed sanity on 20k repeated identifier tokenizations with cache
        idents = ["HybridRetrievalEngine", "ScopedVfsAdapter", "ASTQueryNodesInput", "KnowledgeDBConfig"] * 5000
        t0 = time.monotonic()
        for ident in idents:
            tok.tokenize(ident)
        self.assertLess((time.monotonic() - t0) * 1000.0, 500.0)

        # LexiconIndex precompiled regex + memoized expansion parity
        idx = lex_eng.build_lexicon_index(
            {
                "RRF": cfg_mod.LexiconContribSpec(
                    definition="Reciprocal Rank Fusion",
                    synonyms=("倒數排名融合",),
                    aliases=("rank_fusion",),
                    related=("BM25",),
                ),
                "ast": cfg_mod.LexiconContribSpec(
                    definition="Abstract Syntax Tree",
                    synonyms=("語法樹",),
                ),
            },
            {},
        )
        exp1 = idx.expand_query("查詢 倒數排名融合 與 RRF")
        exp2 = idx.expand_query("查詢 倒數排名融合 與 RRF")
        self.assertIs(exp1, exp2)
        self.assertEqual(exp1.term_weights.get("rrf"), 1.0)
        self.assertEqual(exp1.term_weights.get("bm25"), 0.25)
        # Word-boundary guard: 'ast' must not expand inside 'fastembed'
        self.assertEqual(idx.expand_query("fastembed").expanded_terms, ())
        self.assertIn("語法樹", idx.expand_query("ast parser").expanded_terms)

    def test_sqlite_inmemory_repo_v2_migration_watermarks_and_sargable_queries(self) -> None:
        from contextlib import contextmanager
        import sqlite3
        from collections.abc import Iterator, Sequence
        from core.surface.sdk.advanced import SnapshotGen

        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE _yscb_watermarks (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for mig in schema_mod.KDB_SCHEMA_MIGRATIONS:
            for stmt in mig.sql_statements:
                conn.execute(stmt)
        conn.commit()

        class _MemTx:
            def execute(self, sql: str, params: Sequence[object] = ()) -> int:
                return conn.execute(sql, tuple(params)).rowcount

            def executemany(self, sql: str, param_seq: Sequence[Sequence[object]]) -> int:
                return conn.executemany(sql, [tuple(p) for p in param_seq]).rowcount

            def query_one(self, sql: str, params: Sequence[object] = ()) -> object:
                return conn.execute(sql, tuple(params)).fetchone()

            def query_all(self, sql: str, params: Sequence[object] = ()) -> list[object]:
                return conn.execute(sql, tuple(params)).fetchall()

            def set_watermark(self, key: str, value: str) -> None:
                conn.execute("INSERT OR REPLACE INTO _yscb_watermarks(key, value) VALUES (?, ?)", (key, value))

            def delete_watermark(self, key: str) -> None:
                conn.execute("DELETE FROM _yscb_watermarks WHERE key = ?", (key,))

            def get_watermark(self, key: str) -> str | None:
                row = conn.execute("SELECT value FROM _yscb_watermarks WHERE key = ?", (key,)).fetchone()
                return str(row[0]) if row is not None else None

            def list_watermarks(self) -> dict[str, str]:
                return {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM _yscb_watermarks").fetchall()}

            def mark_generation_bumped(self) -> SnapshotGen:
                db_box.gen += 1
                return SnapshotGen(db_box.gen)

        class _MemDb:
            gen = 0

            def committed_gen(self) -> SnapshotGen:
                return SnapshotGen(self.gen)

            @contextmanager
            def read_snapshot(self) -> Iterator[_MemTx]:
                yield _MemTx()

            @contextmanager
            def write_transaction(self) -> Iterator[_MemTx]:
                yield _MemTx()
                conn.commit()

        db_box = _MemDb()
        repo = repo_mod.KdbRepository(db_box)  # type: ignore[arg-type]
        s_py = models_mod.StoredSymbolRow(
            "src/a.py::Alpha", "src/a.py", "Alpha", "Alpha", "Class", "Python", 1, 10,
            "class Alpha", "m1", "Alpha doc", 1, 2, 1, 2, "ha",
        )
        s_cs = models_mod.StoredSymbolRow(
            "src/b.cs::Beta", "src/b.cs", "Beta", "Beta", "Class", "CSharp", 1, 10,
            "class Beta", "m2", "Beta doc", 1, 2, 1, 2, "hb",
        )
        p_py = (models_mod.PostingEntry("alpha", s_py.symbol_id, f_name=1),)
        p_cs = (models_mod.PostingEntry("beta", s_cs.symbol_id, f_name=1),)
        reused, tot = repo.apply_stage1_delta(
            deltas=(
                models_mod.FileStage1Delta("src/a.py", ("project/py",), (s_py,), p_py),
                models_mod.FileStage1Delta("src/b.cs", ("project/cs",), (s_cs,), p_cs),
            ),
            deleted_files=(), active_model="m1", watermarks={"acked_ast_gen": "3"}, full_rebuild=True,
        )
        self.assertEqual((reused, tot), (0, 2))
        self.assertEqual(db_box.committed_gen().value, 1)
        wms = repo.read_watermarks()
        self.assertEqual(wms[schema_mod.WM_TOTAL_SYMBOLS], "2")
        self.assertEqual(wms[schema_mod.WM_TOTAL_TERMS], "2")
        self.assertEqual(repo.read_summary("m1").total_symbols, 2)
        self.assertEqual(len(repo.list_missing_vector_inputs("m1", limit=1)), 1)

        vec_blob = models_mod.encode_float32_blob((1.0, 0.0, 0.0, 0.0))
        repo.upsert_vectors_batch(
            (models_mod.StoredVectorRow(s_py.symbol_id, "src/a.py", "Alpha", "Alpha", "class", "ha", "m1", 4, vec_blob),),
            active_model="m1", dim=4,
        )
        self.assertEqual(repo.read_summary("m1").embedded_symbols, 1)
        self.assertEqual(repo.read_summary("m1").embedding_dim, 4)

        # Full rebuild bulk reuse preserves m1 vector in 1 query
        reused2, tot2 = repo.apply_stage1_delta(
            deltas=(
                models_mod.FileStage1Delta("src/a.py", ("project/py",), (s_py,), p_py),
                models_mod.FileStage1Delta("src/b.cs", ("project/cs",), (s_cs,), p_cs),
            ),
            deleted_files=(), active_model="m1", watermarks={"acked_ast_gen": "4"}, full_rebuild=True, reuse_vectors=True,
        )
        self.assertEqual((reused2, tot2), (1, 2))

        # SARGable BM25 filter by ftype=cs + lazy symbol hydration + GROUP BY space counts + vector matrix corpus
        cands, dfs, stats = repo.query_bm25_inputs(terms=("alpha", "beta"), ftypes=("cs",), langs=("csharp",), kinds=("class",))
        self.assertEqual(tuple(c.symbol_id for c in cands), (s_cs.symbol_id,))
        self.assertEqual(dfs["beta"], 1)
        self.assertEqual(stats.total_docs, 2)
        hydrated, fs_map = repo.load_symbols_by_ids((s_cs.symbol_id,))
        self.assertEqual(hydrated[s_cs.symbol_id].members_text, "m2")
        self.assertEqual(fs_map["src/b.cs"], ("project/cs",))
        all_counts = repo.read_all_space_counts(("project/py", "project/cs"))
        self.assertEqual(all_counts["project/py"], (1, 1, 0, 0))
        self.assertEqual(all_counts["project/cs"], (1, 1, 0, 0))
        corpus_rows, corpus_fs = repo.load_vector_matrix_corpus("m1")
        self.assertEqual(len(corpus_rows), 1)
        self.assertEqual(corpus_rows[0].file_ext, "py")
        self.assertEqual(corpus_fs["src/a.py"], frozenset({"project/py"}))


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

                # Invalid --space when valid spaces exist emits Unknown space guard with available spaces
                live_spaces = ctx.spaces.list_spaces()
                test_case.assertGreater(len(live_spaces), 0)
                live_sp_id = str(live_spaces[0].space_id)
                out_bad_sp = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(query=("hello",), space="nonexistent_space_xyz"),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={live_sp_id: 1.0},
                    doc_types=("readme",),
                )
                test_case.assertEqual(out_bad_sp.total, 0)
                test_case.assertIn("Unknown space 'nonexistent_space_xyz'", out_bad_sp.guard_notice)
                test_case.assertIn(live_sp_id, out_bad_sp.guard_notice)
                test_case.assertNotIn("space_weights 為空", out_bad_sp.guard_notice)

                # Repeatable -q/--query mutual exclusion with positional query
                from core.surface.sdk import ErrorCode, YscbError

                with test_case.assertRaises(YscbError) as err_ctx:
                    ret_mod.HybridRetrievalEngine().search(
                        ctx,
                        sdk_mod.SearchInput(query=("alpha",), queries=("beta",)),
                        repo=repo,
                        cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                        embedding_svc=svc,
                        lexicon=lex_mod.LexiconIndex(()),
                        raw_space_weights={live_sp_id: 1.0},
                        doc_types=("readme",),
                        skip_jit_sync=True,
                    )
                test_case.assertEqual(err_ctx.exception.detail.code, ErrorCode.CONFIG_INVALID)

                # Batch multi-query (-q A -q B) renders per-query sections under shared budget
                out_batch = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(queries=("alpha_missing_1", "beta_missing_2")),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={live_sp_id: 1.0},
                    doc_types=("readme",),
                    skip_jit_sync=True,
                )
                test_case.assertEqual(len(out_batch.batch_results), 2)
                batch_txt = out_batch.render_text()
                test_case.assertIn("批次查詢 (2 queries", batch_txt)
                test_case.assertIn("[1/2]", batch_txt)
                test_case.assertIn("[2/2]", batch_txt)

                # Single -q query returns standard single-query SearchOutput (batch_results empty)
                out_single_q = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(queries=("alpha_missing_1",)),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={live_sp_id: 1.0},
                    doc_types=("readme",),
                    skip_jit_sync=True,
                )
                test_case.assertEqual(out_single_q.batch_results, ())
                test_case.assertEqual(out_single_q.query, "alpha_missing_1")

                # Exact literal -g/--grep, single-identifier exact fan-out, -f/--file filter, and adaptive tiers
                grep_mod = _import_kdb("knowledge_db.retrieval.grep_scan")

                test_case.assertTrue(grep_mod.is_single_identifier_query("RECIPE_SYSTEM_TOOL"))
                test_case.assertTrue(grep_mod.is_single_identifier_query("core:skip_warnings"))
                test_case.assertTrue(grep_mod.is_single_identifier_query("UrlConstraints"))
                test_case.assertFalse(grep_mod.is_single_identifier_query("profile replace requires"))
                flts = grep_mod.parse_file_filters(("src/a.py,src/b.py", "c.py"))
                test_case.assertEqual(flts, ("src/a.py", "src/b.py", "c.py"))
                test_case.assertTrue(grep_mod.matches_file_filters("src/a.py", flts))
                test_case.assertFalse(grep_mod.matches_file_filters("src/z.py", flts))

                # Adaptive tier threshold verification + explicit overrides
                test_case.assertEqual(
                    ret_mod._resolve_adaptive_tier(sdk_mod.SearchInput(query=("x",)), 2, is_batch=False),
                    "preview",
                )
                test_case.assertEqual(
                    ret_mod._resolve_adaptive_tier(sdk_mod.SearchInput(query=("x",)), 7, is_batch=False),
                    "simple",
                )
                test_case.assertEqual(
                    ret_mod._resolve_adaptive_tier(sdk_mod.SearchInput(query=("x",)), 12, is_batch=False),
                    "files",
                )
                test_case.assertEqual(
                    ret_mod._resolve_adaptive_tier(sdk_mod.SearchInput(query=("x",), files_only=True), 2, is_batch=False),
                    "files",
                )
                test_case.assertEqual(
                    ret_mod._resolve_adaptive_tier(sdk_mod.SearchInput(query=("x",), simple=True), 2, is_batch=False),
                    "simple",
                )

                # Pure -g/--grep scan works standalone without positional query
                out_grep = ret_mod.HybridRetrievalEngine().search(
                    ctx,
                    sdk_mod.SearchInput(greps=("NONEXISTENT_LITERAL_XYZ",)),
                    repo=repo,
                    cfg=cfg_mod.KnowledgeDBConfig(enable_vector_search=False),
                    embedding_svc=svc,
                    lexicon=lex_mod.LexiconIndex(()),
                    raw_space_weights={live_sp_id: 1.0},
                    doc_types=("readme",),
                    skip_jit_sync=True,
                )
                test_case.assertEqual(len(out_grep.grep_results), 1)
                test_case.assertIn("精確字面值 'NONEXISTENT_LITERAL_XYZ': 0 命中", out_grep.render_text())
                return {"ok": True}

        with self.client(_EmbProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbembprobe.probe"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])
