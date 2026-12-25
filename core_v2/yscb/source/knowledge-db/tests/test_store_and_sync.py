"""Subsystem tests for SQLite WAL 3-table doc store, schema v4 migration, and ref-counted space clean."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
import importlib
from pathlib import Path
import sqlite3
import sys
from types import ModuleType
from typing import ClassVar

from core.surface.sdk import DispatchMode, Module, ModuleEnv, SecurityTier, TaskContext, task
from core.surface.sdk.advanced import SnapshotGen
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, requires


def _import_kdb(dotted: str) -> ModuleType:
    pkg_name = "_kdb_unit_pkg"
    kdb_root = Path(__file__).resolve().parent.parent
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(kdb_root)]
        sys.modules[pkg_name] = pkg
    full_name = f"{pkg_name}.{dotted}"
    return sys.modules[full_name] if full_name in sys.modules else importlib.import_module(full_name)


class TestDocStoreAndClean(WorkspaceTestFixture):
    """Verify dual-table doc upserts, multi-space ref-counted clean, and watermark persistence."""

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_multi_space_doc_delta_and_ref_counted_clean(self) -> None:
        schema_mod = _import_kdb("knowledge_db.store.schema")
        models_mod = _import_kdb("knowledge_db.store.models")
        repo_mod = _import_kdb("knowledge_db.store.repository")
        test_case = self

        class _ProbeMod(Module):
            id: ClassVar[str] = "kdbdocprobe"

            def __init__(self) -> None:
                self._db = None

            def on_init(self, env: ModuleEnv) -> None:
                self._db = env.open_database(schema_mod.DB_NAME, migrations=schema_mod.KDB_SCHEMA_MIGRATIONS)

            @task(cli=None, name="run_checks", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def run_checks(self, _ctx: TaskContext) -> str:
                repo = repo_mod.KdbRepository(self._db)
                mdoc = models_mod.ManagedDocRow(
                    file_path="docs/shared.md",
                    doc_type="readme",
                    status="active",
                    source_paths_json='["src/core.py"]',
                    related_docs_json="[]",
                    last_updated="2026-12-25",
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

                # Cleaning /docs keeps docs/shared.md alive because project/docs still references it
                removed_a = repo.clean_space("/docs", schema_mod.space_gen_watermark_key("/docs"))
                test_case.assertEqual(removed_a, 1)
                test_case.assertEqual(repo.read_summary().managed_doc_count, 1)

                # Cleaning project/docs reclaims the now-unreferenced managed_doc row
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
        schema_mod = _import_kdb("knowledge_db.store.schema")
        repo_mod = _import_kdb("knowledge_db.store.repository")

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE _yscb_watermarks (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for stmt in schema_mod.KDB_SCHEMA_MIGRATIONS[0].sql_statements:
            conn.execute(stmt)
        # Simulate legacy v3 tables existing prior to v4 upgrade
        conn.execute("CREATE TABLE symbols (sym_rowid INTEGER PRIMARY KEY, symbol_id TEXT)")
        conn.execute("CREATE TABLE postings (term TEXT, sym_rowid INTEGER)")
        conn.execute("CREATE TABLE symbol_vectors (symbol_id TEXT PRIMARY KEY, vector_blob BLOB)")
        conn.execute(
            "INSERT INTO managed_docs (file_path, doc_type, status, source_paths_json, related_docs_json, "
            "last_updated, header_issues_json, doc_refs_json, content_hash) "
            "VALUES ('docs/keep.md', 'topic', 'active', '[]', '[]', '2026-12-25', '[]', '[]', 'hk')"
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
