"""Subsystem tests for SQLite WAL 6-table store, ref-counted clean, fqn vector reuse, and sync tolerance."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
import time
from types import ModuleType
from typing import ClassVar

from core.surface.sdk import DispatchMode, Empty, Module, ModuleEnv, SecurityTier, TaskContext, TaskRef, task
from core.surface.sdk.advanced import TaskId
from dev.testing import TestRequirement, WorkspaceTestFixture, assert_outcome_ok, requires


def _import_kdb(dotted: str) -> ModuleType:
    pkg_name = "_kdb_unit_pkg"
    kdb_root = Path(__file__).resolve().parent.parent
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(kdb_root)]
        sys.modules[pkg_name] = pkg
    full_name = f"{pkg_name}.{dotted}"
    return sys.modules[full_name] if full_name in sys.modules else importlib.import_module(full_name)


class _DeterministicEmbedder:
    """Offline deterministic 4-dim unit embedder differentiating ClassA.run vs ClassB.run."""

    def embed(self, documents: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for doc in documents:
            low = doc.lower()
            v0 = 1.0 if "classa" in low else 0.1
            v1 = 1.0 if "classb" in low else 0.1
            v2 = 1.0 if "vfs" in low or "isolation" in low else 0.2
            out.append([v0, v1, v2, 0.5])
        return out


class TestStoreVectorsAndTolerance(WorkspaceTestFixture):
    """Verify fqn collision-free vector reuse, multi-space ref-counted clean, and heartbeat TTL tolerance."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_fqn_vector_reuse_ref_counted_clean_and_heartbeat_tolerance(self) -> None:
        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")
        cfg_mod = _import_kdb("knowledge_db.config")
        emb_mod = _import_kdb("knowledge_db.embedding.service")
        sync_mod = _import_kdb("knowledge_db.sync.coordinator")
        test_case = self

        class _ProbeMod(Module):
            id: ClassVar[str] = "kdbprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            @task(cli=None, name="run_checks", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def run_checks(self, ctx: TaskContext) -> dict[str, object]:
                repo = repo_mod.KdbRepository(self._db)
                fp = "src/dual.py"
                hash_a = repo_mod.compute_symbol_text_hash("method", "ClassA.run", "def run(self)", "Run A")
                hash_b = repo_mod.compute_symbol_text_hash("method", "ClassB.run", "def run(self)", "Run B")
                sym_a = models_mod.StoredSymbolRow(
                    f"{fp}::ClassA.run@10", fp, "run", "ClassA.run", "method", "python", 10, 14,
                    "def run(self)", "", "Run A", 1, 2, 0, 2, hash_a,
                )
                sym_b = models_mod.StoredSymbolRow(
                    f"{fp}::ClassB.run@20", fp, "run", "ClassB.run", "method", "python", 20, 24,
                    "def run(self)", "", "Run B", 1, 2, 0, 2, hash_b,
                )
                reused1, total1 = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta(fp, ("/space_a", "/space_b"), (sym_a, sym_b), ()),),
                    deleted_files=(), active_model="m1", watermarks={"acked_ast_gen": "1"},
                )
                test_case.assertEqual((reused1, total1), (0, 2))

                vec_a = models_mod.encode_float32_blob((1.0, 0.0, 0.0, 0.0))
                vec_b = models_mod.encode_float32_blob((0.0, 1.0, 0.0, 0.0))
                repo.upsert_vectors_batch(
                    (
                        models_mod.StoredVectorRow(sym_a.symbol_id, fp, "ClassA.run", "run", "method", hash_a, "m1", 4, vec_a),
                        models_mod.StoredVectorRow(sym_b.symbol_id, fp, "ClassB.run", "run", "method", hash_b, "m1", 4, vec_b),
                    ),
                    active_model="m1", dim=4,
                )

                # Shift line numbers by +30 -> 100% zero-collision fqn vector reuse
                sym_a2 = models_mod.StoredSymbolRow(
                    f"{fp}::ClassA.run@40", fp, "run", "ClassA.run", "method", "python", 40, 44,
                    "def run(self)", "", "Run A", 1, 2, 0, 2, hash_a,
                )
                sym_b2 = models_mod.StoredSymbolRow(
                    f"{fp}::ClassB.run@50", fp, "run", "ClassB.run", "method", "python", 50, 54,
                    "def run(self)", "", "Run B", 1, 2, 0, 2, hash_b,
                )
                reused2, total2 = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta(fp, ("/space_a", "/space_b"), (sym_a2, sym_b2), ()),),
                    deleted_files=(), active_model="m1", watermarks={"acked_ast_gen": "2"},
                )
                test_case.assertEqual((reused2, total2), (2, 2))
                vecs, _, _ = repo.load_filtered_vectors(active_model="m1")
                blob_by_id = {sid: blob for sid, _, blob in vecs}
                test_case.assertEqual(blob_by_id[sym_a2.symbol_id], vec_a)
                test_case.assertEqual(blob_by_id[sym_b2.symbol_id], vec_b)

                # Single-space clean preserves shared file still referenced by /space_b
                test_case.assertEqual(repo.clean_space("/space_a", schema_mod.space_gen_watermark_key("/space_a")), 0)
                test_case.assertEqual(repo.read_summary("m1").total_symbols, 2)
                test_case.assertEqual(repo.clean_space("/space_b", schema_mod.space_gen_watermark_key("/space_b")), 1)
                test_case.assertEqual(repo.read_summary("m1").total_symbols, 0)

                # Heartbeat TTL remaining-budget 0ms degrade + DN-32 missing-vector degrade
                cfg = cfg_mod.KnowledgeDBConfig(enable_vector_search=True, jit_vector_timeout_ms=3000)
                emb = emb_mod.EmbeddingService(ctx.vfs, model_name=cfg.embedding_model, custom_embedder=_DeterministicEmbedder())
                now_ms = int(time.time() * 1000)
                repo.set_stage2_state(phase="embedding", started_at_ms=now_ms - 3500, heartbeat_ms=now_ms)
                t0 = time.monotonic()
                dec = sync_mod.evaluate_stage2_tolerance(repo, cfg, emb)
                test_case.assertFalse(dec.use_vectors)
                test_case.assertIn("純 BM25", dec.degraded_notice)
                test_case.assertLess((time.monotonic() - t0) * 1000.0, 500.0)

                sym = models_mod.StoredSymbolRow(
                    "x.py::f", "x.py", "f", "f", "function", "python", 1, 2,
                    "def f()", "", "", 1, 1, 0, 0, "abc",
                )
                repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("x.py", ("/s",), (sym,), ()),),
                    deleted_files=(), active_model=emb.model_name, watermarks={},
                )
                repo.set_stage2_state(phase="embedding", started_at_ms=now_ms - 40_000, heartbeat_ms=now_ms - 30_000)
                dec_dn32 = sync_mod.evaluate_stage2_tolerance(repo, cfg, emb)
                test_case.assertFalse(dec_dn32.use_vectors)
                test_case.assertIn("純 BM25", dec_dn32.degraded_notice)

                # Cold 10-symbol probe cutoff: 14 missing symbols + slow embedder -> persists 10, aborts rest
                many_syms = tuple(
                    models_mod.StoredSymbolRow(
                        f"m.py::fn_{i}", "m.py", f"fn_{i}", f"fn_{i}", "function", "python", i + 1, i + 2,
                        f"def fn_{i}()", "", "", 1, 1, 0, 0, f"h_{i}",
                    )
                    for i in range(14)
                )
                repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("m.py", ("/s",), many_syms, ()),),
                    deleted_files=(), active_model="m_probe", watermarks={},
                )

                class _SlowEmbedder:
                    def embed(self, documents: list[str]) -> list[list[float]]:
                        time.sleep(0.04)
                        return [[1.0, 0.0, 0.0, 0.0] for _ in documents]

                slow_emb = emb_mod.EmbeddingService(ctx.vfs, model_name="m_probe", custom_embedder=_SlowEmbedder())
                tight_cfg = cfg_mod.KnowledgeDBConfig(enable_vector_search=True, embedding_model="m_probe", jit_vector_timeout_ms=25)
                comp, deg = sync_mod._run_stage2_vectors(
                    ctx, repo, tight_cfg, slow_emb, is_cold_probe=True, allow_foreground_yield=False,
                )
                test_case.assertEqual(comp, 10)
                test_case.assertTrue(deg)
                miss_after, tot_after = repo.count_missing_vectors("m_probe")
                test_case.assertEqual((miss_after, tot_after), (5, 15))
                return {"ok": True}

        with self.client(_ProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbprobe.run_checks"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])
