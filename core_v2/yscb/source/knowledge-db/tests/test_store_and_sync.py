"""Subsystem tests for SQLite WAL 6-table store, ref-counted clean, fqn vector reuse, and sync tolerance."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
import time
from types import ModuleType
from typing import ClassVar

from core.surface.sdk import DispatchMode, Empty, Module, ModuleEnv, ProgressEvent, SecurityTier, TaskContext, TaskRef, task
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

                # Regression: jit_vector_timeout_ms=0 immediately cuts off cold probe after 10 symbols
                zero_cfg = cfg_mod.KnowledgeDBConfig(enable_vector_search=True, embedding_model="m_zero", jit_vector_timeout_ms=0)
                fast_emb = emb_mod.EmbeddingService(ctx.vfs, model_name="m_zero", custom_embedder=_DeterministicEmbedder())
                comp0, deg0 = sync_mod._run_stage2_vectors(
                    ctx, repo, zero_cfg, fast_emb, is_cold_probe=True, allow_foreground_yield=False,
                )
                test_case.assertEqual(comp0, 10)
                test_case.assertTrue(deg0)

                # Regression: reuse_vectors=False (kdb index -f) clears old vectors instead of reusing
                reused_force, _ = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("m.py", ("/s",), many_syms[:1], ()),),
                    deleted_files=(),
                    active_model="m_zero",
                    watermarks={},
                    full_rebuild=True,
                    reuse_vectors=False,
                )
                test_case.assertEqual(reused_force, 0)
                miss_f, tot_f = repo.count_missing_vectors("m_zero")
                test_case.assertEqual((miss_f, tot_f), (1, 1))

                # Stage 2 multi-batch + cold ONNX load progress via real TaskContext.report_progress
                batch_syms = tuple(
                    models_mod.StoredSymbolRow(
                        f"b.py::bfn_{i}", "b.py", f"bfn_{i}", f"bfn_{i}", "function", "python", i + 1, i + 2,
                        f"def bfn_{i}()", "", "", 1, 1, 0, 0, f"bh_{i}",
                    )
                    for i in range(10)
                )
                repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("b.py", ("/s",), batch_syms, ()),),
                    deleted_files=(),
                    active_model="m_batch",
                    watermarks={},
                    full_rebuild=True,
                    reuse_vectors=False,
                )

                class _ColdTrackEmb(emb_mod.EmbeddingService):
                    def __init__(self) -> None:
                        super().__init__(ctx.vfs, model_name="m_batch")
                        self._loaded_flag = False
                        self._inner = _DeterministicEmbedder()

                    def has_local_model(self) -> bool:
                        return True

                    @property
                    def is_model_loaded(self) -> bool:
                        return self._loaded_flag

                    def embed_texts(self, texts: object) -> tuple[tuple[int, bytes], ...]:
                        self._loaded_flag = True
                        self._model = self._inner
                        return super().embed_texts(texts)

                cold_emb = _ColdTrackEmb()
                batch_cfg = cfg_mod.KnowledgeDBConfig(
                    enable_vector_search=True,
                    embedding_model="m_batch",
                    vector_batch_size=4,
                )
                comp_b, deg_b = sync_mod._run_stage2_vectors(
                    ctx, repo, batch_cfg, cold_emb, is_cold_probe=False, allow_foreground_yield=False,
                )
                test_case.assertEqual((comp_b, deg_b), (10, False))

                # Regression: ast_tracked extracts SpaceIndexStats.space_id (never triggers redundant ast.sync)
                from core.surface.sdk import SpaceDiffBatch, SpaceId, SpaceSpec, SpaceStatusSnapshot, TaskOutcome
                from core.surface.sdk.advanced import SnapshotGen
                from yscb.ast.sdk import AST_CATCH_UP_SYNC_REF, AST_QUERY_NODES_REF, AST_STATUS_REF, AST_SYNC_REF, QueryNodesOutput, SpaceIndexStats, StatusOutput

                sync_calls: list[str] = []
                query_calls: list[str] = []
                fake_progress: list[ProgressEvent] = []

                class _FakeSpaces:
                    def list_spaces(self) -> tuple[SpaceSpec, ...]:
                        return (SpaceSpec(space_id=SpaceId.parse("project/src"), description="src"),)

                    def status(self, space_id: str) -> SpaceStatusSnapshot:
                        return SpaceStatusSnapshot(
                            space_id=SpaceId.parse(space_id),
                            generation=SnapshotGen(1),
                            config_hash="cfg",
                            merkle_root="mr",
                            file_count=0,
                        )

                    def list_files(self, _space_id: str) -> tuple[object, ...]:
                        return ()

                    def diff(self, space_id: str, consumer: str = "") -> SpaceDiffBatch:
                        _ = consumer
                        return SpaceDiffBatch(
                            space_id=SpaceId.parse(space_id),
                            from_gen=SnapshotGen(1),
                            to_gen=SnapshotGen(1),
                            config_hash="cfg",
                            merkle_root="mr",
                        )

                    def ack_cursor(self, _batch: object, *, consumer: str = "") -> None:
                        _ = consumer

                class _FakeCtx:
                    spaces = _FakeSpaces()
                    vfs = ctx.vfs

                    def report_progress(self, progress: ProgressEvent) -> None:
                        fake_progress.append(progress)

                    def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                        if ref.task_id == AST_STATUS_REF.task_id:
                            return TaskOutcome(
                                ok=True,
                                value=StatusOutput(
                                    ast_generation=5,
                                    config_hash="h",
                                    db_exists=True,
                                    is_stale=False,
                                    total_files=0,
                                    total_symbols=0,
                                    total_edges=0,
                                    spaces=(
                                        SpaceIndexStats(
                                            space_id="project/src",
                                            space_generation=1,
                                            indexed_space_generation=1,
                                            pending_dirty_files=0,
                                            file_count=0,
                                            symbol_count=0,
                                        ),
                                    ),
                                    available_grammars=(),
                                ),
                            )
                        if ref.task_id == AST_QUERY_NODES_REF.task_id:
                            query_calls.append("ast.query_nodes")
                            return TaskOutcome(
                                ok=True,
                                value=QueryNodesOutput(
                                    ast_generation=5,
                                    is_stale=False,
                                    pending_dirty_files=0,
                                    total_matched=0,
                                    nodes=(),
                                ),
                            )
                        if ref.task_id in (AST_SYNC_REF.task_id, AST_CATCH_UP_SYNC_REF.task_id):
                            sync_calls.append(str(ref.task_id))
                            from yscb.ast.sdk import SyncOutput

                            return TaskOutcome(
                                ok=True,
                                value=SyncOutput(
                                    ast_generation=6,
                                    relink_mode="body_only",
                                    parsed_files=0,
                                    deleted_files=0,
                                    rewritten_edge_files=0,
                                    total_symbols=0,
                                    total_edges=0,
                                    elapsed_ms=0.1,
                                ),
                            )
                        raise AssertionError(f"Unexpected call: {ref.task_id}")

                repo.clean_all()
                fake_ctx: object = _FakeCtx()
                eff_sp = sync_mod.resolve_effective_spaces(fake_ctx, {"project/src": 1.0})
                cfg_hash = sync_mod.compute_config_hash(tight_cfg, eff_sp, ("readme",))
                repo.apply_stage1_delta(
                    deltas=(),
                    deleted_files=(),
                    active_model=tight_cfg.embedding_model,
                    watermarks={
                        schema_mod.WM_ACKED_AST_GEN: "5",
                        schema_mod.WM_CONFIG_HASH: cfg_hash,
                        schema_mod.WM_EMBEDDING_MODEL: tight_cfg.embedding_model,
                        schema_mod.space_gen_watermark_key("project/src"): "1",
                    },
                )
                sync_mod.sync_workspace(
                    fake_ctx,
                    repo,
                    tight_cfg,
                    slow_emb,
                    raw_space_weights={"project/src": 1.0},
                    doc_types=("readme",),
                    run_vectors=False,
                )
                test_case.assertEqual(sync_calls, [], "ast_tracked should match SpaceIndexStats.space_id without ast.sync")
                test_case.assertEqual(query_calls, [], "aligned watermarks should hit O(1) fast-path with 0 ast.query_nodes")
                test_case.assertEqual(fake_progress, [], "O(1) fast-path should emit zero progress events")

                # When ast_generation advances past acked_ast_gen, incremental path calls ast.query_nodes(sync=False)
                repo.apply_stage1_delta(
                    deltas=(),
                    deleted_files=(),
                    active_model=tight_cfg.embedding_model,
                    watermarks={
                        schema_mod.WM_ACKED_AST_GEN: "4",
                        schema_mod.WM_CONFIG_HASH: cfg_hash,
                        schema_mod.WM_EMBEDDING_MODEL: tight_cfg.embedding_model,
                        schema_mod.space_gen_watermark_key("project/src"): "1",
                    },
                )
                sync_mod.sync_workspace(
                    fake_ctx,
                    repo,
                    tight_cfg,
                    slow_emb,
                    raw_space_weights={"project/src": 1.0},
                    doc_types=("readme",),
                    run_vectors=False,
                )
                test_case.assertEqual(sync_calls, [], "incremental ast gen bump should not trigger redundant ast.sync")
                test_case.assertEqual(query_calls, ["ast.query_nodes"])
                test_case.assertEqual(
                    fake_progress,
                    [ProgressEvent(phase="sync_stage1", completed=0, total=0, message="Preparing Stage 1 lexical & symbol sync...")],
                )

                # Regression: _extract_signature handles ValueDetail (type_expr, no .signature attribute)
                from yscb.ast.sdk import Span, SymbolNode, ValueDetail

                val_node = SymbolNode(
                    id="v.py::MAX_ITEMS",
                    name="MAX_ITEMS",
                    scope_path=(),
                    fqn="MAX_ITEMS",
                    kind="constant",
                    language="python",
                    span=Span(0, 18, 1, 0, 1, 18),
                    detail=ValueDetail(type_expr="int"),
                )
                test_case.assertEqual(sync_mod._extract_signature(val_node, b"MAX_ITEMS: int = 5"), "MAX_ITEMS: int")
                return {"ok": True}

        with self.client(_ProbeMod()) as cli:
            stage2_events: list[ProgressEvent] = []
            res = assert_outcome_ok(
                self,
                cli.call(
                    TaskRef(TaskId("kdbprobe.run_checks"), Empty, dict),
                    Empty(),
                    on_progress=stage2_events.append,
                ),
            )
            self.assertTrue(res["ok"])
            self.assertIn(
                ProgressEvent(phase="embed_model", completed=0, total=0, message="Loading ONNX embedding model..."),
                stage2_events,
            )
            s2_batch_tuples = [
                (ev.completed, ev.total, ev.message)
                for ev in stage2_events
                if ev.phase == "sync_stage2" and ev.total == 10
            ]
            self.assertEqual(
                s2_batch_tuples,
                [
                    (4, 10, "Stage 2 embedded 4/10 vectors"),
                    (8, 10, "Stage 2 embedded 8/10 vectors"),
                    (10, 10, "Stage 2 embedded 10/10 vectors"),
                ],
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_cold_cursor_baseline_dedup_deleted_detection_and_plans_wm_preservation(self) -> None:
        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")
        cfg_mod = _import_kdb("knowledge_db.config")
        emb_mod = _import_kdb("knowledge_db.embedding.service")
        sync_mod = _import_kdb("knowledge_db.sync.coordinator")
        test_case = self

        class _ColdProbeMod(Module):
            id: ClassVar[str] = "kdbcoldprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            @task(name="run_cold_checks", security=SecurityTier.SAFE, dispatch_mode=DispatchMode.COLD_ONLY)
            def run_cold_checks(self, _req: Empty, ctx: TaskContext) -> dict[str, object]:
                from core.surface.sdk import SemanticUri, SpaceDiffBatch, SpaceId, SpacePath, SpaceSpec, SpaceStatusSnapshot, TaskOutcome
                from core.surface.sdk.advanced import SnapshotGen
                from yscb.ast.sdk import (
                    AST_PARSE_FILES_REF,
                    AST_QUERY_NODES_REF,
                    AST_STATUS_REF,
                    FileSymbolGraph,
                    ParseFilesOutput,
                    QueryNodesOutput,
                    SpaceIndexStats,
                    StatusOutput,
                )

                assert self._db is not None
                repo = repo_mod.KdbRepository(self._db)
                cfg = cfg_mod.KnowledgeDBConfig(enable_vector_search=False)
                emb = emb_mod.EmbeddingService(ctx.vfs, model_name="m-cold", custom_embedder=_DeterministicEmbedder())

                def _delta(fp: str, spaces: tuple[str, ...]) -> object:
                    return models_mod.FileStage1Delta(
                        file_path=fp, spaces=spaces, symbols=(), postings=(), managed_doc=None, unmanaged_doc=None
                    )

                parse_batches: list[tuple[str, ...]] = []
                acked_batches: list[tuple[str, int, int]] = []
                live_files = ["src/existing.py", "src/brand_new.py"]
                sp_gen_cur = 1

                class _Entry:
                    def __init__(self, rel: str) -> None:
                        self.rel_path = rel

                class _FakeSpaces:
                    def list_spaces(self) -> tuple[SpaceSpec, ...]:
                        return (SpaceSpec(space_id=SpaceId.parse("project/src"), description="src"),)

                    def status(self, space_id: str) -> SpaceStatusSnapshot:
                        return SpaceStatusSnapshot(
                            space_id=SpaceId.parse(space_id),
                            generation=SnapshotGen(sp_gen_cur),
                            config_hash="cfg",
                            merkle_root="mr",
                            file_count=len(live_files),
                        )

                    def list_files(self, _space_id: str) -> tuple[_Entry, ...]:
                        return tuple(_Entry(f) for f in live_files)

                    def resolve_uri(self, _space_id: str, rel: str) -> SemanticUri:
                        return SemanticUri.parse(f"project://{rel}")

                    def diff(self, space_id: str, consumer: str = "") -> SpaceDiffBatch:
                        _ = consumer
                        return SpaceDiffBatch(
                            space_id=SpaceId.parse(space_id),
                            from_gen=SnapshotGen(0),
                            to_gen=SnapshotGen(sp_gen_cur),
                            config_hash="cfg",
                            merkle_root="mr",
                            added=tuple(SpacePath(f) for f in live_files),
                            modified=(),
                            deleted=(),
                        )

                    def ack_cursor(self, batch: SpaceDiffBatch, consumer: str = "") -> bool:
                        acked_batches.append((consumer, batch.from_gen.value, batch.to_gen.value))
                        return True

                class _FakeVfs:
                    def exists(self, uri: str) -> bool:
                        return str(uri).replace("project://", "") in live_files

                    def read_bytes(self, uri: str) -> bytes:
                        return f"# {uri}\n".encode("utf-8")

                class _FakeCtx:
                    spaces = _FakeSpaces()
                    vfs = _FakeVfs()

                    def report_progress(self, _ev: ProgressEvent) -> None:
                        return

                    def call(self, ref: object, payload: object) -> TaskOutcome[object]:
                        if ref.task_id == AST_STATUS_REF.task_id:
                            return TaskOutcome(
                                ok=True,
                                value=StatusOutput(
                                    ast_generation=5,
                                    config_hash="h",
                                    db_exists=True,
                                    is_stale=False,
                                    total_files=len(live_files),
                                    total_symbols=0,
                                    total_edges=0,
                                    spaces=(
                                        SpaceIndexStats(
                                            space_id="project/src",
                                            space_generation=sp_gen_cur,
                                            indexed_space_generation=1,
                                            pending_dirty_files=0,
                                            file_count=len(live_files),
                                            symbol_count=0,
                                        ),
                                    ),
                                    available_grammars=(),
                                ),
                            )
                        if ref.task_id == AST_QUERY_NODES_REF.task_id:
                            return TaskOutcome(ok=True, value=QueryNodesOutput(ast_generation=5, is_stale=False, pending_dirty_files=0, total_matched=0, nodes=()))
                        if ref.task_id == AST_PARSE_FILES_REF.task_id:
                            targets = tuple(it.target for it in payload.items)
                            parse_batches.append(targets)
                            graphs = tuple(
                                FileSymbolGraph(
                                    file_path=t,
                                    language="python",
                                    content_hash="h",
                                    decl_sig_hash="h",
                                    semantic_hash="h",
                                    root_nodes=(),
                                    outgoing_edges=(),
                                )
                                for t in targets
                            )
                            return TaskOutcome(ok=True, value=ParseFilesOutput(graphs=graphs))
                        raise AssertionError(f"Unexpected call: {ref.task_id}")

                fake_ctx: object = _FakeCtx()
                eff_sp = sync_mod.resolve_effective_spaces(fake_ctx, {"project/src": 1.0})
                cfg_hash = sync_mod.compute_config_hash(cfg, eff_sp, ("readme",))

                # Seed kdb with existing + removed files and prior watermarks (simulating state.db cold cursor reset)
                repo.apply_stage1_delta(
                    deltas=(_delta("src/existing.py", ("project/src",)), _delta("src/removed.py", ("project/src",))),
                    deleted_files=(),
                    active_model="m-cold",
                    watermarks={
                        schema_mod.WM_ACKED_AST_GEN: "5",
                        schema_mod.WM_CONFIG_HASH: cfg_hash,
                        schema_mod.WM_EMBEDDING_MODEL: "m-cold",
                        schema_mod.space_gen_watermark_key("project/src"): "5",
                    },
                )
                # 1) Cold cursor (from_gen=0): must parse ONLY brand_new.py, purge removed.py, skip existing.py, and ack!
                res1 = sync_mod.sync_workspace(fake_ctx, repo, cfg, emb, raw_space_weights={"project/src": 1.0}, doc_types=("readme",), run_vectors=False)
                test_case.assertEqual(parse_batches, [("src/brand_new.py",)])
                test_case.assertEqual(res1.updated_files, 1)
                test_case.assertEqual(res1.deleted_files, 1)
                test_case.assertEqual(repo.list_indexed_files(), frozenset({"src/existing.py", "src/brand_new.py"}))
                test_case.assertEqual(acked_batches, [("knowledge-db", 0, 1)])

                # 2) Zero-change cold cursor (else branch: stage1_committed == False, space_gen already 1): 0 parses + still acks!
                parse_batches.clear()
                acked_batches.clear()
                sp_gen_cur = 1
                res2 = sync_mod.sync_workspace(
                    fake_ctx, repo, cfg, emb,
                    raw_space_weights={"project/src": 1.0}, doc_types=("readme",),
                    run_vectors=False, event_updated_files=("other/unrelated.py",),
                )
                test_case.assertEqual(parse_batches, [])
                test_case.assertEqual(res2.updated_files, 0)
                test_case.assertEqual(acked_batches, [("knowledge-db", 0, 1)])

                # 2b) Unscanned space (to_gen=0) must NOT purge indexed files or reset space_gen to 0!
                parse_batches.clear()
                sp_gen_cur = 0
                saved_files = list(live_files)
                live_files.clear()
                res_unscanned = sync_mod.sync_workspace(
                    fake_ctx, repo, cfg, emb,
                    raw_space_weights={"project/src": 1.0}, doc_types=("readme",), run_vectors=False,
                )
                live_files.extend(saved_files)
                sp_gen_cur = 1
                test_case.assertEqual(res_unscanned.deleted_files, 0)
                test_case.assertEqual(repo.list_indexed_files(), frozenset({"src/existing.py", "src/brand_new.py"}))
                test_case.assertEqual(repo.read_watermarks().get(schema_mod.space_gen_watermark_key("project/src")), "1")

                # 3) Unmanaged /plans delta preserves docs-check watermarks; non-plans delta resets them
                repo.stamp_docs_check_gen(5, spaces_sig="cfg|project/src=1")
                repo.apply_stage1_delta(
                    deltas=(_delta("plans/demo/P07_walkthrough.md", ("/plans",)),),
                    deleted_files=(), active_model="m-cold", watermarks={},
                )
                wms_after_plan = repo.read_watermarks()
                test_case.assertEqual(wms_after_plan.get(schema_mod.WM_LAST_DOCS_CHECK_GEN), "5")
                test_case.assertEqual(wms_after_plan.get(schema_mod.WM_LAST_DOCS_CHECK_SIG), "cfg|project/src=1")

                repo.apply_stage1_delta(
                    deltas=(_delta("src/existing.py", ("project/src",)),),
                    deleted_files=(), active_model="m-cold", watermarks={},
                )
                wms_after_src = repo.read_watermarks()
                test_case.assertEqual(wms_after_src.get(schema_mod.WM_LAST_DOCS_CHECK_GEN), "0")
                test_case.assertEqual(wms_after_src.get(schema_mod.WM_LAST_DOCS_CHECK_SIG), "")

                # 4) Inline upstream sync must call serialized ast.catch_up_sync (never preemptive ast.sync)
                from yscb.ast.sdk import AST_CATCH_UP_SYNC_REF, AST_SYNC_REF, SyncOutput

                upstream_calls: list[str] = []

                class _UpstreamSyncCtx(_FakeCtx):
                    def call(self, ref, req_obj, **_kw):
                        if ref.task_id == AST_STATUS_REF.task_id:
                            return TaskOutcome(
                                ok=True,
                                value=StatusOutput(
                                    ast_generation=0,
                                    config_hash="h",
                                    db_exists=True,
                                    is_stale=False,
                                    total_files=0,
                                    total_symbols=0,
                                    total_edges=0,
                                    spaces=(),
                                    available_grammars=(),
                                ),
                            )
                        if ref.task_id in (AST_SYNC_REF.task_id, AST_CATCH_UP_SYNC_REF.task_id):
                            upstream_calls.append(str(ref.task_id))
                            return TaskOutcome(
                                ok=True,
                                value=SyncOutput(
                                    ast_generation=2,
                                    relink_mode="body_only",
                                    parsed_files=0,
                                    deleted_files=0,
                                    rewritten_edge_files=0,
                                    total_symbols=0,
                                    total_edges=0,
                                    elapsed_ms=0.1,
                                ),
                            )
                        return super().call(ref, req_obj, **_kw)

                sync_mod.sync_workspace(
                    _UpstreamSyncCtx(),
                    repo,
                    cfg,
                    emb,
                    raw_space_weights={"project/src": 1.0},
                    doc_types=("readme",),
                    run_vectors=False,
                )
                test_case.assertEqual(upstream_calls, ["ast.catch_up_sync"])
                return {"ok": True}

        with self.client(_ColdProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbcoldprobe.run_cold_checks"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_incremental_term_count_and_vector_cache_patch_parity(self) -> None:
        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")
        emb_mod = _import_kdb("knowledge_db.embedding.service")
        ret_mod = _import_kdb("knowledge_db.retrieval.engine")
        test_case = self

        class _IncProbeMod(Module):
            id: ClassVar[str] = "kdbincprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            def on_close(self) -> None:
                if self._db is not None:
                    self._db.close()

            @task(name="run_inc_checks", security=SecurityTier.SAFE, dispatch_mode=DispatchMode.COLD_ONLY)
            def run_inc_checks(self, _req: Empty, ctx: TaskContext) -> dict[str, object]:
                assert self._db is not None
                repo = repo_mod.KdbRepository(self._db)
                model = "m-inc"
                emb = emb_mod.EmbeddingService(ctx.vfs, model_name=model, custom_embedder=_DeterministicEmbedder())

                def _mk_delta(fp: str, sym_name: str, terms: Sequence[str]) -> object:
                    sid = f"{fp}::{sym_name}"
                    th = repo_mod.compute_symbol_text_hash("function", sym_name, f"def {sym_name}()", "")
                    sym = models_mod.StoredSymbolRow(
                        symbol_id=sid, file_path=fp, name=sym_name, fqn=sym_name, kind="function",
                        language="python", start_line=1, end_line=3, signature=f"def {sym_name}()",
                        members_text="", docstring="", len_name=1, len_sig=2, len_members=0, len_doc=0, text_hash=th,
                    )
                    posts = tuple(models_mod.PostingEntry(t, sid, 1, 0, 0, 0) for t in terms)
                    return models_mod.FileStage1Delta(file_path=fp, spaces=("project/src",), symbols=(sym,), postings=posts)

                def _assert_exact_term_cnt() -> None:
                    summary = repo.read_summary(model)
                    with repo.db.read_snapshot() as snap:
                        live_terms = int((snap.query_one("SELECT COUNT(DISTINCT term) FROM postings") or (0,))[0] or 0)
                    test_case.assertEqual(summary.total_postings_terms, live_terms)

                def _embed_all_missing() -> None:
                    missing = repo.list_missing_vector_inputs(model)
                    if not missing:
                        return
                    vecs = emb.embed_texts([f"{m.name} {m.signature}" for m in missing])
                    rows = [
                        models_mod.StoredVectorRow(
                            symbol_id=m.symbol_id, file_path=m.file_path, fqn=m.fqn, name=m.name,
                            kind=m.kind, text_hash=m.text_hash, model_name=model, dim=dim,
                            vector_blob=blob,
                        )
                        for m, (dim, blob) in zip(missing, vecs)
                    ]
                    repo.upsert_vectors_batch(rows, active_model=model, dim=vecs[0][0])

                # 1. Seed 2 files + warm vector cache
                repo.apply_stage1_delta(
                    deltas=(_mk_delta("src/a.py", "alpha", ("shared", "alpha_only")), _mk_delta("src/b.py", "beta", ("shared", "beta_only"))),
                    deleted_files=(),
                    active_model=model,
                    watermarks={"acked_ast_gen": "1"},
                    full_rebuild=True,
                )
                _assert_exact_term_cnt()
                _embed_all_missing()

                eng_inc = ret_mod.HybridRetrievalEngine()
                c0 = eng_inc._get_or_load_vector_matrix(repo, model)
                test_case.assertIsNotNone(c0)
                test_case.assertEqual(len(c0.symbol_ids), 2)

                # 2. Incremental modify src/a.py (replaces alpha_only -> alpha_v2, keeps shared) + embed
                repo.apply_stage1_delta(
                    deltas=(_mk_delta("src/a.py", "alpha_v2", ("shared", "alpha_v2", "brand_new")),),
                    deleted_files=(),
                    active_model=model,
                    watermarks={"acked_ast_gen": "2"},
                    full_rebuild=False,
                )
                _assert_exact_term_cnt()
                _embed_all_missing()

                c_patched = eng_inc._get_or_load_vector_matrix(repo, model)
                eng_fresh = ret_mod.HybridRetrievalEngine()
                c_fresh = eng_fresh._get_or_load_vector_matrix(repo, model)
                test_case.assertIsNotNone(c_patched)
                test_case.assertIsNotNone(c_fresh)
                test_case.assertEqual(set(c_patched.symbol_ids), set(c_fresh.symbol_ids))
                q = emb.embed_query("alpha_v2")
                r_patched = emb_mod.rank_normalized_matrix(q, c_patched.symbol_ids, c_patched.matrix_f32, top_k=5)
                r_fresh = emb_mod.rank_normalized_matrix(q, c_fresh.symbol_ids, c_fresh.matrix_f32, top_k=5)
                test_case.assertEqual([s for s, _ in r_patched], [s for s, _ in r_fresh])

                # 3. Incremental delete src/b.py (drops beta_only, keeps shared)
                repo.apply_stage1_delta(
                    deltas=(),
                    deleted_files=("src/b.py",),
                    active_model=model,
                    watermarks={"acked_ast_gen": "3"},
                    full_rebuild=False,
                )
                _assert_exact_term_cnt()
                c_after_del = eng_inc._get_or_load_vector_matrix(repo, model)
                test_case.assertIsNotNone(c_after_del)
                test_case.assertEqual(c_after_del.symbol_ids, ("src/a.py::alpha_v2",))
                test_case.assertNotIn("src/b.py", c_after_del.file_spaces_map)
                return {"ok": True}

        with self.client(_IncProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbincprobe.run_inc_checks"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_zero_churn_symbol_posting_and_vector_preservation(self) -> None:
        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")
        emb_mod = _import_kdb("knowledge_db.embedding.service")
        ret_mod = _import_kdb("knowledge_db.retrieval.engine")
        test_case = self

        class _ZeroChurnProbeMod(Module):
            id: ClassVar[str] = "kdbzerochurn"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            @task(name="run_checks", security=SecurityTier.SAFE, dispatch_mode=DispatchMode.COLD_ONLY)
            def run_checks(self, _req: Empty, ctx: TaskContext) -> dict[str, object]:
                import json

                assert self._db is not None
                repo = repo_mod.KdbRepository(self._db)
                emb = emb_mod.EmbeddingService(ctx.vfs, model_name="m-zc", custom_embedder=_DeterministicEmbedder())
                model = "m-zc"

                def _mk_sym(fp: str, name: str, start: int, end: int, doc: str) -> object:
                    return models_mod.StoredSymbolRow(
                        symbol_id=f"{fp}::{name}", file_path=fp, name=name, fqn=name, kind="function",
                        language="python", start_line=start, end_line=end, signature=f"def {name}():",
                        members_text="", docstring=doc, len_name=1, len_sig=1, len_members=0, len_doc=1,
                        text_hash=repo_mod.compute_symbol_text_hash("function", name, f"def {name}():", doc),
                    )

                def _rowids() -> dict[str, tuple[int, int, int]]:
                    with repo.db.read_snapshot() as snap:
                        return {
                            str(r[0]): (int(r[1]), int(r[2]), int(r[3]))
                            for r in snap.query_all("SELECT symbol_id, sym_rowid, start_line, end_line FROM symbols")
                        }

                def _assert_term_parity() -> None:
                    summary = repo.read_summary(model)
                    with repo.db.read_snapshot() as snap:
                        live = int((snap.query_one("SELECT COUNT(DISTINCT term) FROM postings") or (0,))[0] or 0)
                    test_case.assertEqual(summary.total_postings_terms, live)

                s1 = _mk_sym("src/m.py", "keep_fn", 1, 5, "stable doc")
                s2 = _mk_sym("src/m.py", "edit_fn", 10, 15, "v1 doc")
                s3 = _mk_sym("src/m.py", "tail_fn", 20, 25, "tail doc")
                p1 = (
                    models_mod.PostingEntry("keep", "src/m.py::keep_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::keep_fn", 0, 0, 0, 1),
                    models_mod.PostingEntry("edit_v1", "src/m.py::edit_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::edit_fn", 0, 0, 0, 1),
                    models_mod.PostingEntry("tail", "src/m.py::tail_fn", 1, 0, 0, 0),
                )
                repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("src/m.py", ("project/src",), (s1, s2, s3), p1),),
                    deleted_files=(), active_model=model, watermarks={"acked_ast_gen": "1"}, full_rebuild=True,
                )
                vecs = emb.embed_texts(["keep_fn", "edit_fn", "tail_fn"])
                repo.upsert_vectors_batch(
                    [
                        models_mod.StoredVectorRow(s.symbol_id, s.file_path, s.fqn, s.name, s.kind, s.text_hash, model, d, b)
                        for s, (d, b) in zip((s1, s2, s3), vecs)
                    ],
                    active_model=model, dim=vecs[0][0],
                )
                # Inject a stale row from an older model_name on the same file to verify cleanup
                with repo.db.write_transaction() as tx:
                    tx.execute(
                        "INSERT INTO symbol_vectors (symbol_id, file_path, fqn, name, kind, text_hash, model_name, dim, vector_blob) "
                        "VALUES ('src/m.py::stale_old', 'src/m.py', 'stale_old', 'stale_old', 'function', 'h', 'old-model', 4, ?)",
                        (vecs[0][1],),
                    )
                eng = ret_mod.HybridRetrievalEngine()
                c0 = eng._get_or_load_vector_matrix(repo, model)
                test_case.assertIsNotNone(c0)
                before_rids = _rowids()

                # 1. Line-shift-only edit (identical content + postings, shifted start/end lines)
                s1_shift = _mk_sym("src/m.py", "keep_fn", 3, 7, "stable doc")
                s2_shift = _mk_sym("src/m.py", "edit_fn", 12, 17, "v1 doc")
                s3_shift = _mk_sym("src/m.py", "tail_fn", 22, 27, "tail doc")
                reused, total = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("src/m.py", ("project/src",), (s1_shift, s2_shift, s3_shift), p1),),
                    deleted_files=(), active_model=model, watermarks={"acked_ast_gen": "2"}, full_rebuild=False,
                )
                test_case.assertEqual((reused, total), (3, 3))
                after_shift = _rowids()
                test_case.assertEqual(after_shift["src/m.py::keep_fn"], (before_rids["src/m.py::keep_fn"][0], 3, 7))
                test_case.assertEqual(after_shift["src/m.py::edit_fn"], (before_rids["src/m.py::edit_fn"][0], 12, 17))
                test_case.assertEqual(after_shift["src/m.py::tail_fn"], (before_rids["src/m.py::tail_fn"][0], 22, 27))
                # Stale old-model row must be purged!
                with repo.db.read_snapshot() as snap:
                    stale_cnt = int((snap.query_one("SELECT COUNT(*) FROM symbol_vectors WHERE model_name = 'old-model'") or (0,))[0] or 0)
                test_case.assertEqual(stale_cnt, 0)
                _assert_term_parity()

                # 2. Pure no-op comment edit (zero vector changes -> empty vector_delta_log entry)
                reused2, _ = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("src/m.py", ("project/src",), (s1_shift, s2_shift, s3_shift), p1),),
                    deleted_files=(), active_model=model, watermarks={"acked_ast_gen": "3"}, full_rebuild=False,
                )
                test_case.assertEqual(reused2, 3)
                log_entries = json.loads(repo.read_watermarks()[schema_mod.WM_VECTOR_DELTA_LOG])
                test_case.assertEqual(log_entries[-1][1], [])
                c_noop = eng._get_or_load_vector_matrix(repo, model)
                test_case.assertIsNotNone(c_noop)
                test_case.assertEqual(set(c_noop.symbol_ids), {"src/m.py::keep_fn", "src/m.py::edit_fn", "src/m.py::tail_fn"})

                # 3. Partial-file edit: mutate edit_fn in place (same sym_rowid + term-level posting diff)
                s2_v2 = _mk_sym("src/m.py", "edit_fn", 12, 20, "v2 brand new doc")
                p2 = (
                    models_mod.PostingEntry("keep", "src/m.py::keep_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::keep_fn", 0, 0, 0, 1),
                    models_mod.PostingEntry("edit_v2", "src/m.py::edit_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::edit_fn", 0, 0, 0, 2),
                    models_mod.PostingEntry("tail", "src/m.py::tail_fn", 1, 0, 0, 0),
                )
                reused3, total3 = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("src/m.py", ("project/src",), (s1_shift, s2_v2, s3_shift), p2),),
                    deleted_files=(), active_model=model, watermarks={"acked_ast_gen": "4"}, full_rebuild=False,
                )
                test_case.assertEqual((reused3, total3), (2, 3))
                after_partial = _rowids()
                test_case.assertEqual(after_partial["src/m.py::keep_fn"][0], before_rids["src/m.py::keep_fn"][0])
                test_case.assertEqual(after_partial["src/m.py::tail_fn"][0], before_rids["src/m.py::tail_fn"][0])
                test_case.assertEqual(after_partial["src/m.py::edit_fn"], (before_rids["src/m.py::edit_fn"][0], 12, 20))
                with repo.db.read_snapshot() as snap:
                    terms = {str(r[0]) for r in snap.query_all("SELECT DISTINCT term FROM postings")}
                    ed_doc = str((snap.query_one("SELECT docstring FROM symbols WHERE symbol_id = 'src/m.py::edit_fn'") or ("",))[0])
                    sh_fdoc = int((snap.query_one("SELECT f_doc FROM postings WHERE term = 'shared' AND sym_rowid = ?", (after_partial["src/m.py::edit_fn"][0],)) or (0,))[0])
                test_case.assertEqual(terms, {"keep", "shared", "edit_v2", "tail"})
                test_case.assertEqual(ed_doc, "v2 brand new doc")
                test_case.assertEqual(sh_fdoc, 2)
                _assert_term_parity()
                log_entries2 = json.loads(repo.read_watermarks()[schema_mod.WM_VECTOR_DELTA_LOG])
                test_case.assertEqual(log_entries2[-1][1], ["src/m.py"])

                # 4. Delete tail_fn and add brand_new_fn -> stale symbol purged, new symbol inserted
                s4 = _mk_sym("src/m.py", "brand_new_fn", 30, 35, "brand new")
                p3 = (
                    models_mod.PostingEntry("keep", "src/m.py::keep_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::keep_fn", 0, 0, 0, 1),
                    models_mod.PostingEntry("edit_v2", "src/m.py::edit_fn", 1, 0, 0, 0),
                    models_mod.PostingEntry("shared", "src/m.py::edit_fn", 0, 0, 0, 2),
                    models_mod.PostingEntry("fresh", "src/m.py::brand_new_fn", 1, 0, 0, 0),
                )
                reused4, total4 = repo.apply_stage1_delta(
                    deltas=(models_mod.FileStage1Delta("src/m.py", ("project/src",), (s1_shift, s2_v2, s4), p3),),
                    deleted_files=(), active_model=model, watermarks={"acked_ast_gen": "5"}, full_rebuild=False,
                )
                test_case.assertEqual((reused4, total4), (1, 3))
                after_del_add = _rowids()
                test_case.assertNotIn("src/m.py::tail_fn", after_del_add)
                test_case.assertIn("src/m.py::brand_new_fn", after_del_add)
                with repo.db.read_snapshot() as snap:
                    terms2 = {str(r[0]) for r in snap.query_all("SELECT DISTINCT term FROM postings")}
                test_case.assertEqual(terms2, {"keep", "shared", "edit_v2", "fresh"})
                _assert_term_parity()
                return {"ok": True}

        with self.client(_ZeroChurnProbeMod()) as cli:
            res = assert_outcome_ok(self, cli.call(TaskRef(TaskId("kdbzerochurn.run_checks"), Empty, dict), Empty()))
            self.assertTrue(res["ok"])
