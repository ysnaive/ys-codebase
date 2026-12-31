"""Subsystem tests for SQLite WAL 3-table doc store, schema v4 migration, spaces, sync, and bg_sync."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
import sqlite3
from typing import ClassVar

from core.surface.sdk import (
    DispatchMode,
    ErrorCode,
    Module,
    ModuleEnv,
    SecurityTier,
    SemanticUri,
    SpaceId,
    SpaceSpec,
    SpaceStatusSnapshot,
    TaskContext,
    TaskOutcome,
    TaskRef,
    YscbError,
    task,
)
from core.surface.sdk.advanced import ErrorDetail, SnapshotGen
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, requires
from yscb.ast.sdk import (
    AST_CATCH_UP_SYNC_REF,
    AST_PARSE_FILES_REF,
    AST_STATUS_REF,
    AstIndexUpdatedPayload,
    StatusOutput,
    SyncOutput,
)

from knowledge_db.entry_dtos import BgSyncEventBatch
from knowledge_db.governance.frontmatter import make_doc_classifier
from knowledge_db.store import models as models_mod
from knowledge_db.store import repository as repo_mod
from knowledge_db.store import schema as schema_mod
from knowledge_db.sync import bg_sync as bg_sync_mod
from knowledge_db.sync import coordinator as sync_mod
from knowledge_db.sync import spaces as spaces_mod


class TestDocStoreAndClean(WorkspaceTestFixture):
    """Verify dual-table doc upserts, multi-space ref-counted clean, and watermark persistence."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_multi_space_doc_delta_and_ref_counted_clean(self) -> None:
        test_case = self

        class _ProbeMod(Module):
            id: ClassVar[str] = "kdbdocprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            def on_close(self) -> None:
                if self._db is not None:
                    self._db.close()
                    self._db = None

            @task(cli=None, name="run_checks", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def run_checks(self, _ctx: TaskContext) -> str:
                repo = repo_mod.KdbRepository(self._db)
                mdoc = models_mod.ManagedDocRow(
                    file_path="docs/shared.md",
                    doc_type="readme",
                    status="active",
                    source_paths_json='["src/core.py"]',
                    related_docs_json="[]",
                    last_updated="2026-12-30",
                    header_issues_json="[]",
                    doc_refs_json="[]",
                    content_hash="h_m1",
                )
                udoc = models_mod.UnmanagedDocRow(
                    file_path="plans/note.md",
                    title="Plan Note",
                    frontmatter_kind="none",
                    content_hash="h_u1",
                )
                m_cnt, u_cnt = repo.apply_doc_delta(
                    upserts=(
                        models_mod.FileDocDelta("docs/shared.md", ("/docs", "project/docs"), managed_doc=mdoc),
                        models_mod.FileDocDelta("plans/note.md", ("/plans",), unmanaged_doc=udoc),
                    ),
                    deleted_by_space={},
                    watermarks={schema_mod.WM_ACKED_AST_GEN: "5"},
                )
                test_case.assertEqual((m_cnt, u_cnt), (1, 1))
                test_case.assertEqual(repo.list_managed_doc_spaces(), frozenset({"/docs", "project/docs"}))
                test_case.assertEqual(repo.list_indexed_files(), frozenset({"docs/shared.md", "plans/note.md"}))

                removed_a = repo.clean_space("/docs", schema_mod.space_gen_watermark_key("/docs"))
                test_case.assertEqual(removed_a, 1)
                test_case.assertEqual(repo.read_summary().managed_doc_count, 1)

                removed_b = repo.clean_space("project/docs", schema_mod.space_gen_watermark_key("project/docs"))
                test_case.assertEqual(removed_b, 1)
                test_case.assertEqual(repo.read_summary().managed_doc_count, 0)
                test_case.assertEqual(repo.read_summary().unmanaged_doc_count, 1)

                test_case.assertEqual(repo.clean_all(), 1)
                test_case.assertEqual(repo.read_summary().unmanaged_doc_count, 0)
                return "ok"

        with self.client(_ProbeMod()) as cli:
            res = cli.call("kdbdocprobe.run_checks", {}, output_type=str)
            self.assertTrue(res.ok, f"Probe failed: {res.error}")
            self.assertEqual(res.value, "ok")


class TestSchemaV4PurgeMigration(LogicalTestFixture):
    """Verify migration v4 cleanly drops legacy BM25/ONNX tables while preserving managed_docs."""

    def test_v3_to_v4_drops_retired_tables_and_preserves_docs(self) -> None:
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE _yscb_watermarks (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for stmt in schema_mod.KDB_SCHEMA_MIGRATIONS[0].sql_statements:
            conn.execute(stmt)
        conn.execute("CREATE TABLE symbols (sym_rowid INTEGER PRIMARY KEY, symbol_id TEXT)")
        conn.execute("CREATE TABLE postings (term TEXT, sym_rowid INTEGER)")
        conn.execute("CREATE TABLE symbol_vectors (symbol_id TEXT PRIMARY KEY, vector_blob BLOB)")
        conn.execute(
            "INSERT INTO managed_docs (file_path, doc_type, status, source_paths_json, related_docs_json, "
            "last_updated, header_issues_json, doc_refs_json, content_hash) "
            "VALUES ('docs/keep.md', 'topic', 'active', '[]', '[]', '2026-12-30', '[]', '[]', 'hk')"
        )
        conn.execute("INSERT INTO file_spaces (file_path, space_id) VALUES ('docs/keep.md', '/docs')")
        for stmt in schema_mod.KDB_SCHEMA_MIGRATIONS[3].sql_statements:
            conn.execute(stmt)
        conn.commit()

        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertNotIn("symbols", tables)
        self.assertNotIn("postings", tables)
        self.assertNotIn("symbol_vectors", tables)
        self.assertIn("managed_docs", tables)

        class _MemTx:
            def query_one(self, sql: str, params: Sequence[object] = ()) -> object:
                return conn.execute(sql, tuple(params)).fetchone()

            def query_all(self, sql: str, params: Sequence[object] = ()) -> list[object]:
                return conn.execute(sql, tuple(params)).fetchall()

            def list_watermarks(self) -> dict[str, str]:
                return {}

        class _MemDb:
            @contextmanager
            def read_snapshot(self) -> Iterator[_MemTx]:
                yield _MemTx()

        repo = repo_mod.KdbRepository(_MemDb())  # type: ignore[arg-type]
        managed, _ = repo.list_docs(scope="managed")
        self.assertEqual(len(managed), 1)
        self.assertEqual(managed[0].file_path, "docs/keep.md")


class TestSpacesAndBgSync(LogicalTestFixture):
    """Verify sync/spaces.py normalization/resolution and sync/bg_sync.py event folding & dispatch."""

    def test_normalize_and_resolve_effective_spaces(self) -> None:
        self.assertEqual(spaces_mod.normalize_space_key("docs"), "/docs")
        self.assertEqual(spaces_mod.normalize_space_key("  project/docs  "), "project/docs")
        self.assertEqual(spaces_mod.normalize_space_key("   "), "")

        specs = (
            SpaceSpec(space_id=SpaceId.parse("knowledge-db/docs"), entries=(SemanticUri.parse("project://docs"),), description="KDB docs"),
            SpaceSpec(space_id=SpaceId.parse("project/docs"), entries=(SemanticUri.parse("project://extra_docs"),), description="Project docs"),
            SpaceSpec(space_id=SpaceId.parse("agents-workflow/plans"), entries=(SemanticUri.parse("project://plans"),), description="Plans"),
        )

        class _Ctx:
            class _Sp:
                def list_spaces(self) -> tuple[SpaceSpec, ...]:
                    return specs

            spaces = _Sp()

        eff_all = spaces_mod.resolve_effective_spaces(_Ctx(), ("/docs", "agents-workflow/plans", "/missing", "bad//id"))
        self.assertEqual([s.space_id for s in eff_all], ["/docs", "agents-workflow/plans"])

        eff_single = spaces_mod.resolve_effective_spaces(_Ctx(), ("/docs", "agents-workflow/plans"), single_space="plans")
        self.assertEqual([s.space_id for s in eff_single], ["agents-workflow/plans"])

        eff_invalid = spaces_mod.resolve_effective_spaces(_Ctx(), ("/docs",), single_space="bad//id")
        self.assertEqual(eff_invalid, ())

    def test_bg_sync_folds_events_filters_spaces_and_dispatches(self) -> None:
        folded = bg_sync_mod.fold_ast_events(
            (
                AstIndexUpdatedPayload(
                    ast_generation=4,
                    action="synced",
                    updated_files=("src/a.py", "docs/README.md", "docs/guide.MARKDOWN"),
                    deleted_files=("src/old.py", "docs/gone.md"),
                    spaces_cleaned=(),
                    space_generations={"project/docs": 2},
                ),
            )
        )
        self.assertEqual(folded.updated_files, ("docs/README.md", "docs/guide.MARKDOWN"))
        self.assertEqual(folded.deleted_files, ("docs/gone.md",))
        self.assertEqual(folded.touched_spaces, ("project/docs",))

        dispatched: list[tuple[str, object]] = []

        class _BgCtx:
            class _Sp:
                def list_spaces(self) -> tuple[SpaceSpec, ...]:
                    return (SpaceSpec(space_id=SpaceId.parse("project/docs"), entries=(SemanticUri.parse("project://docs"),)),)

            class _Agg:
                def has_point(self, name: str) -> bool:
                    return name == "spaces"

                def decode_point(self, _name: str, _tp: object) -> object:
                    return ("/docs",)

            spaces = _Sp()

            def load_contributes(self) -> object:
                return self._Agg()

            def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
                dispatched.append((ref.task_id.value, payload))
                return TaskOutcome(ok=True, value=None)

        ctx = _BgCtx()
        # Unrelated space is ignored
        bg_sync_mod.dispatch_bg_sync(BgSyncEventBatch(actions=("synced",), updated_files=("docs/a.md",), touched_spaces=("project/code",)), ctx)
        # Non-md empty update without rebuild/clean is ignored
        bg_sync_mod.dispatch_bg_sync(BgSyncEventBatch(actions=("synced",), touched_spaces=("project/docs",)), ctx)
        self.assertEqual(dispatched, [])

        # Matching doc space update dispatches bg_sync_exec
        bg_sync_mod.dispatch_bg_sync(folded, ctx)
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0][0], bg_sync_mod.BG_SYNC_EXEC_REF.task_id.value)

        # Full clean without specific cleaned_spaces also dispatches
        bg_sync_mod.dispatch_bg_sync(BgSyncEventBatch(actions=("cleaned",)), ctx)
        self.assertEqual(len(dispatched), 2)


class TestSyncCoordinatorGuards(LogicalTestFixture):
    """Verify sync_docs_workspace error guards: list_files abort, read_bytes watermark block, and scan dedup."""

    def test_list_files_error_aborts_without_deleting_or_advancing_watermarks(self) -> None:
        applied = False

        class _FailListCtx:
            class _Sp:
                def scan(self, _sid: str) -> tuple[object, ...]:
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(5), "cfg", "mk", 2)

                def list_files(self, _sid: str, *, include_hashes: bool = True) -> tuple[object, ...]:
                    raise YscbError(ErrorCode.STORAGE_CORRUPT, "transient list_files failure")

            spaces = _Sp()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_STATUS_REF.task_id:
                    return TaskOutcome(ok=True, value=StatusOutput(3, "h", True, False, 1, 1, 0, (), ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _Repo:
            def read_watermarks(self) -> dict[str, str]:
                return {
                    schema_mod.WM_CONFIG_HASH: sync_mod.compute_config_hash((spaces_mod.ResolvedDocSpace("/docs", ""),)),
                    schema_mod.space_gen_watermark_key("/docs"): "2",
                }

            def list_indexed_files_by_space(self) -> dict[str, tuple[str, ...]]:
                return {"/docs": ("docs/existing.md",)}

            def apply_doc_delta(self, **_kw: object) -> tuple[int, int]:
                nonlocal applied
                applied = True
                return (0, 0)

        with self.assertRaises(YscbError) as err_ctx:
            sync_mod.sync_docs_workspace(
                _FailListCtx(),
                _Repo(),
                raw_spaces=("/docs",),
                doc_classifier=make_doc_classifier(),
                sync_ast=False,
                pre_resolved_spaces=(spaces_mod.ResolvedDocSpace("/docs", ""),),
            )
        self.assertEqual(err_ctx.exception.detail.code, ErrorCode.STORAGE_CORRUPT)
        self.assertFalse(applied)

    def test_read_bytes_failure_does_not_advance_space_gen_or_config_hash(self) -> None:
        captured_wms: dict[str, str] = {}
        captured_full_replace: list[bool] = []

        class _FailReadCtx:
            class _Sp:
                def scan(self, _sid: str) -> tuple[object, ...]:
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(6), "cfg", "mk", 1)

                def list_files(self, _sid: str, *, include_hashes: bool = True) -> tuple[object, ...]:
                    class _Ent:
                        rel_path = "docs/unreadable.md"

                    return (_Ent(),)

                def resolve_uri(self, _sid: str, rel: str) -> str:
                    return f"project://{rel}"

            class _Vfs:
                def read_bytes(self, _uri: str) -> bytes:
                    raise OSError("locked file")

            spaces = _Sp()
            vfs = _Vfs()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_STATUS_REF.task_id:
                    return TaskOutcome(ok=True, value=StatusOutput(4, "h", True, False, 1, 1, 0, (), ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _Repo:
            class _Db:
                @contextmanager
                def read_snapshot(self) -> Iterator[object]:
                    class _R:
                        def query_all(self, _sql: str) -> list[object]:
                            return []

                    yield _R()

            db = _Db()

            def read_watermarks(self) -> dict[str, str]:
                return {}

            def list_indexed_files_by_space(self) -> dict[str, tuple[str, ...]]:
                return {}

            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)

            def apply_doc_delta(
                self,
                *,
                upserts: object,
                deleted_by_space: object,
                watermarks: dict[str, str],
                full_replace: bool = False,
            ) -> tuple[int, int]:
                _ = (upserts, deleted_by_space)
                captured_wms.update(watermarks)
                captured_full_replace.append(full_replace)
                return (0, 0)

        sync_mod.sync_docs_workspace(
            _FailReadCtx(),
            _Repo(),
            raw_spaces=("/docs",),
            doc_classifier=make_doc_classifier(),
            sync_ast=False,
            pre_resolved_spaces=(spaces_mod.ResolvedDocSpace("/docs", ""),),
        )
        self.assertNotIn(schema_mod.space_gen_watermark_key("/docs"), captured_wms)
        self.assertNotIn(schema_mod.WM_CONFIG_HASH, captured_wms)
        self.assertEqual(captured_full_replace, [False])

    def test_scanned_spaces_dedup_parse_abort_and_ast_sync_warning(self) -> None:
        # 1. Exact space_id match in ast_scanned_spaces skips rescan; union/owned mismatch still scans
        scanned_by_kdb: list[str] = []
        pre_sps = (
            spaces_mod.ResolvedDocSpace("project/docs", ""),
            spaces_mod.ResolvedDocSpace("mod/shared", ""),
            spaces_mod.ResolvedDocSpace("/docs", ""),
            spaces_mod.ResolvedDocSpace("project/kdb_only", ""),
        )

        class _DedupCtx:
            class _Sp:
                def scan(self, sid: str) -> tuple[object, ...]:
                    scanned_by_kdb.append(sid)
                    return ()

                def scan_many(self, sids: Sequence[str]) -> tuple[object, ...]:
                    for sid in sids:
                        scanned_by_kdb.append(sid)
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(1), "cfg", "mk", 0)

                def status_many(self, sids: Sequence[str]) -> tuple[SpaceStatusSnapshot, ...]:
                    return tuple(self.status(sid) for sid in sids)

                def list_files(self, _sid: str, *, include_hashes: bool = True) -> tuple[object, ...]:
                    return ()

                def list_files_many(
                    self, sids: Sequence[str], *, include_hashes: bool = True
                ) -> tuple[tuple[object, ...], ...]:
                    return tuple(self.list_files(sid, include_hashes=include_hashes) for sid in sids)

            spaces = _Sp()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_CATCH_UP_SYNC_REF.task_id:
                    return TaskOutcome(
                        ok=True,
                        value=SyncOutput(
                            ast_generation=4, relink_mode="noop", parsed_files=0, deleted_files=0,
                            rewritten_edge_files=0, total_symbols=0, total_edges=0, elapsed_ms=1.0,
                            scanned_spaces=("project/docs", "/shared"),
                        ),
                    )
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _NoopRepo:
            def read_watermarks(self) -> dict[str, str]:
                return {
                    schema_mod.WM_CONFIG_HASH: sync_mod.compute_config_hash(pre_sps),
                    schema_mod.space_gen_watermark_key("project/docs"): "1",
                    schema_mod.space_gen_watermark_key("mod/shared"): "1",
                    schema_mod.space_gen_watermark_key("/docs"): "1",
                    schema_mod.space_gen_watermark_key("project/kdb_only"): "1",
                    schema_mod.WM_ACKED_AST_GEN: "4",
                }

            def read_summary(self) -> object:
                class _S:
                    managed_doc_count = 0
                    unmanaged_doc_count = 0

                return _S()

        sync_mod.sync_docs_workspace(
            _DedupCtx(),
            _NoopRepo(),
            raw_spaces=("/docs",),
            doc_classifier=make_doc_classifier(),
            sync_ast=True,
            pre_resolved_spaces=pre_sps,
        )
        self.assertEqual(scanned_by_kdb, ["mod/shared", "/docs", "project/kdb_only"])

        # 2. Failed AST_PARSE_FILES_REF aborts before apply_doc_delta
        applied = False
        status_called = False

        class _FailParseCtx:
            class _Sp:
                def scan(self, _sid: str) -> tuple[object, ...]:
                    return ()

                def status(self, sid: str) -> SpaceStatusSnapshot:
                    return SpaceStatusSnapshot(SpaceId.parse(sid), SnapshotGen(3), "cfg", "mk", 1)

                def list_files(self, _sid: str, *, include_hashes: bool = True) -> tuple[object, ...]:
                    class _Ent:
                        rel_path = "docs/a.md"

                    return (_Ent(),)

                def resolve_uri(self, _sid: str, rel: str) -> str:
                    return f"project://{rel}"

            class _Vfs:
                def read_bytes(self, _u: str) -> bytes:
                    return b"---\ndoc_type: topic\nstatus: active\n---\n# Title\n"

            spaces = _Sp()
            vfs = _Vfs()

            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                nonlocal status_called
                if ref.task_id == AST_CATCH_UP_SYNC_REF.task_id:
                    return TaskOutcome(ok=True, value=SyncOutput(9, "noop", 0, 0, 0, 1, 0, 1.0))
                if ref.task_id == AST_STATUS_REF.task_id:
                    status_called = True
                    return TaskOutcome(ok=True, value=None)
                if ref.task_id == AST_PARSE_FILES_REF.task_id:
                    return TaskOutcome(ok=False, error=ErrorDetail(code=ErrorCode.BUSINESS_FAILURE, message="boom"))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        class _StubRepo:
            class _Db:
                @contextmanager
                def read_snapshot(self) -> Iterator[object]:
                    class _R:
                        def query_all(self, _sql: str) -> list[object]:
                            return []

                    yield _R()

            db = _Db()

            def read_watermarks(self) -> dict[str, str]:
                return {}

            def list_indexed_files_by_space(self) -> dict[str, tuple[str, ...]]:
                return {}

            def load_managed_doc_rows(self) -> tuple[tuple[object, ...], int]:
                return ((), 0)

            def apply_doc_delta(self, **_kw: object) -> tuple[int, int]:
                nonlocal applied
                applied = True
                return (0, 0)

        with self.assertRaises(YscbError):
            sync_mod.sync_docs_workspace(
                _FailParseCtx(),
                _StubRepo(),
                raw_spaces=("/docs",),
                doc_classifier=make_doc_classifier(),
                sync_ast=True,
                pre_resolved_spaces=(spaces_mod.ResolvedDocSpace("/docs", ""),),
            )
        self.assertFalse(applied)
        self.assertFalse(status_called)

        # 3. Failed AST_CATCH_UP_SYNC_REF sets ast_sync_ok=False and populates ast_sync_warning
        class _FailAstCtx:
            def call(self, ref: TaskRef[object, object], _payload: object) -> TaskOutcome[object]:
                if ref.task_id == AST_CATCH_UP_SYNC_REF.task_id:
                    return TaskOutcome(ok=False, error=ErrorDetail(ErrorCode.TASK_PREEMPTED, "preempted"))
                if ref.task_id == AST_STATUS_REF.task_id:
                    return TaskOutcome(ok=True, value=StatusOutput(7, "h", True, False, 1, 1, 0, (), ()))
                raise AssertionError(f"Unexpected RPC: {ref.task_id}")

        sr = sync_mod.sync_docs_workspace(
            _FailAstCtx(),
            _NoopRepo(),
            raw_spaces=(),
            doc_classifier=lambda *_: (None, None),
            sync_ast=True,
            pre_resolved_spaces=(),
        )
        self.assertFalse(sr.ast_sync_ok)
        self.assertIn("preempted", sr.ast_sync_warning)
        self.assertEqual(sr.acked_ast_generation, 7)
