"""L1 SQLite WAL store, planner, schema migration, and two-phase incremental sync tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import threading
import types
from types import SimpleNamespace
from typing import Optional

from core.surface.sdk import ErrorCode, ProgressEvent, SemanticUri, TaskOutcome, YscbError
from core.surface.sdk.advanced import ErrorDetail, TaskId
from dev.testing import LogicalTestFixture, TestRequirement, WorkspaceTestFixture, assert_outcome_ok, requires

from ast_engine.engine import AstService
from ast_engine.grammar_registry import GrammarRegistry
from ast_engine.link_types import LinkFileRecord, LinkRawEdge, LinkSymbolHeader, ResolvedEdgeRow
from ast_engine.linker import run_body_only_link, run_full_4pass_link
from ast_engine.models import (
    AST_CATCH_UP_SYNC_REF,
    AstConfig,
    AstContributesSpec,
    EdgeKind,
    FileSymbolGraph,
    ImportSpec,
    LanguageSpec,
    RelationEdge,
    ResolutionStatus,
    Span,
    SymbolFoldingSpec,
    SymbolNode,
)
from ast_engine.snapshot_ready import ensure_snapshot_ready
from ast_engine.store import (
    AST_SCHEMA_MIGRATIONS,
    AstStore,
    build_space_key_match,
    clean_space,
    drop_secondary_indexes,
    edge_fingerprint,
    expand_union_target_spaces,
    recreate_secondary_indexes,
    space_key_matches_targets,
    write_edges_diff,
    write_folded_and_bindings,
)
from ast_engine.store_planner import (
    find_non_code_affected_referrers,
    is_pure_non_code_delta,
    load_body_only_context,
    load_link_projections,
    load_symbol_sigs_for_files,
)
from ast_engine.sync_engine import (
    _SpaceDeltaCollection,
    _collect_space_deltas,
    _expand_changed_symbol_lookup_keys,
    _is_body_only_eligible,
    _parse_dirty_files,
    _plan_non_code_fast_referrers,
    compute_ast_config_hash,
    sync_index,
)
from _ast_space_helper import configure_test_ast_space as _configure_test_ast_space
import yscb.ast.sdk as ast_sdk


class _SqliteMemTx:
    """Complete in-memory WriteTransaction / SnapshotReader adapter backed by sqlite3."""

    def __init__(self, conn: sqlite3.Connection, *, gen: int = 1, watermarks: Optional[dict[str, str]] = None) -> None:
        self._conn = conn
        self._gen = gen
        self._wms = dict(watermarks or {})

    def __enter__(self) -> _SqliteMemTx:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def committed_gen(self) -> object:
        return SimpleNamespace(value=self._gen)

    def list_watermarks(self) -> dict[str, str]:
        return dict(self._wms)

    def set_watermark(self, key: str, value: str) -> None:
        self._wms[key] = value

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
        self._conn.execute(sql, tuple(params))

    def executemany(self, sql: str, seq: list[tuple[object, ...]]) -> None:
        self._conn.executemany(sql, seq)

    def query_all(self, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return self._conn.execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: tuple[object, ...] = ()) -> Optional[tuple[object, ...]]:
        return self._conn.execute(sql, tuple(params)).fetchone()


def _init_mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for mig in AST_SCHEMA_MIGRATIONS:
        for stmt in mig.sql_statements:
            conn.execute(stmt)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


class TestL1StoreAndPlannerLogical(LogicalTestFixture):
    """Logical unit tests for v4 DDL, store CRUD, body-only SQL planner, and non-code delta chunking."""

    def test_v4_schema_and_secondary_index_drop_recreate_parity(self) -> None:
        conn = _init_mem_db()
        try:
            def _index_map() -> dict[str, str]:
                rows = conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL ORDER BY name"
                ).fetchall()
                return {str(r[0]): str(r[1]) for r in rows}

            before = _index_map()
            self.assertEqual(len(before), 15)
            self.assertIn("idx_folded_file", before)
            self.assertIn("idx_sym_file_byte", before)
            self.assertIn("WHERE target_id IS NOT NULL", before["idx_edges_out"])
            self.assertNotIn("idx_edges_src_file", before)
            self.assertNotIn("idx_edges_tgt_file", before)
            self.assertNotIn("idx_edges_status", before)

            tx = _SqliteMemTx(conn)
            drop_secondary_indexes(tx)  # type: ignore[arg-type]
            self.assertEqual(_index_map(), {})
            recreate_secondary_indexes(tx)  # type: ignore[arg-type]
            after = _index_map()
            self.assertEqual(after, before)
        finally:
            conn.close()

    def test_store_storage_corrupt_adds_remediation_hint(self) -> None:
        def _fail_corrupt() -> object:
            raise YscbError(ErrorCode.STORAGE_CORRUPT, "database disk image is malformed")

        store = AstStore(_fail_corrupt)  # type: ignore[arg-type]
        with self.assertRaises(YscbError) as cm:
            store.get_or_open()
        self.assertEqual(cm.exception.detail.code, ErrorCode.STORAGE_CORRUPT)
        self.assertIn("ast clean", cm.exception.detail.remediation)

    def test_is_pure_non_code_delta_over_500_files_chunking(self) -> None:
        conn = _init_mem_db()
        try:
            n_files = 560
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/docs', 'markdown', 0, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [(f"docs/d{i:04d}.md",) for i in range(n_files)],
            )
            conn.commit()
            tx = _SqliteMemTx(conn)
            touched = [f"docs/d{i:04d}.md" for i in range(n_files)]
            # Must chunk dual IN (source_file IN (...) OR target_file IN (...)) <= 500 params without SQLite error
            self.assertTrue(is_pure_non_code_delta(tx, touched))  # type: ignore[arg-type]

            # Adding an import_binding targeting the last file must flip result to False
            conn.execute(
                "INSERT INTO import_bindings (source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                "target_file, target_ids_json, resolution_status) "
                "VALUES ('docs/d0000.md', 'ref', 'd0559', 0, 0, 'docs/d0559.md', '[]', 'resolved')"
            )
            conn.commit()
            self.assertFalse(is_pure_non_code_delta(tx, touched))  # type: ignore[arg-type]
        finally:
            conn.close()

    def test_space_key_glob_metachar_escaping_and_unmatched_ref_over_64(self) -> None:
        conn = _init_mem_db()
        try:
            # 1. GLOB metacharacters (*, ?, [) in union space names must match literally
            for sp_k, fp in (
                ("owner/docs[1]", "a.md"),
                ("owner/docs1", "b.md"),
                ("owner/d*cs", "c.md"),
                ("owner/dXcs", "d.md"),
                ("owner/d?cs", "e.md"),
            ):
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, 'markdown', 0, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                    (fp, sp_k),
                )
                conn.execute("INSERT INTO file_spaces (file_path, space_key) VALUES (?, ?)", (fp, sp_k))
            for want_sp, expect_files in (
                ("/docs[1]", ["a.md"]),
                ("/d*cs", ["c.md"]),
                ("/d?cs", ["e.md"]),
            ):
                cond, params = build_space_key_match((want_sp,), "space_key")
                hits = [str(r[0]) for r in conn.execute(f"SELECT file_path FROM file_spaces WHERE {cond}", params).fetchall()]
                self.assertEqual(hits, expect_files)

            # 2. load_body_only_context must match ALL >64 unmatched relative suffix references (zero [:64] truncation)
            sp = Span(0, 10, 1, 0, 1, 10)
            n_refs = 80
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, '/docs', 'markdown', 0, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                [(f"nested/sub/doc_{i:03d}.md",) for i in range(n_refs)],
            )
            conn.commit()
            outgoing = tuple(
                RelationEdge("docs/index.md::__file__", f"doc_{i:03d}.md", EdgeKind.REFERENCES, sp)
                for i in range(n_refs)
            )
            dirty_idx = LinkFileRecord(
                "docs/index.md", "/docs", "markdown", False, False, "di", (), (), (), raw_edges=(), outgoing_edges=outgoing
            )
            ctx_files, _b, _p, _pd = load_body_only_context(_SqliteMemTx(conn), {"docs/index.md": dirty_idx})  # type: ignore[arg-type]
            for i in range(n_refs):
                self.assertIn(f"nested/sub/doc_{i:03d}.md", ctx_files)
        finally:
            conn.close()

    def test_body_only_context_over_1000_symbols_and_outgoing_edges(self) -> None:
        conn = _init_mem_db()
        try:
            sp = Span(0, 10, 1, 0, 1, 10)
            n_targets = 1100
            file_rows = [("pkg/hub.py", "/source", "python", 1, "h", "d", "s", 0, "", "[]", "[]", 1, 1)]
            sym_rows = [
                ("pkg/hub.py::hub", "pkg/hub.py", None, "hub", "hub", "[]", "function", "python",
                 1, "public", 1, 0, 0, 20, 1, 0, 2, 0, 2, "", "", None)
            ]
            raw_edges: list[LinkRawEdge] = []
            for i in range(n_targets):
                fp = f"pkg/f{i:04d}.py"
                fn = f"fn_{i}"
                file_rows.append((fp, "/source", "python", 1, f"h{i}", f"d{i}", f"s{i}", 0, "", "[]", "[]", 1, 1))
                sym_rows.append(
                    (f"{fp}::{fn}", fp, None, fn, fn, "[]", "function", "python", 1, "public", 1, 0, 0, 10, 1, 0, 1, 10, 1, "", "", None)
                )
                raw_edges.append(LinkRawEdge(i, "pkg/hub.py::hub", fn, EdgeKind.CALLS, True, sp, arg_count=0))
            conn.executemany(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                file_rows,
            )
            conn.executemany(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                sym_rows,
            )
            conn.commit()
            hub_rec = LinkFileRecord(
                "pkg/hub.py", "/source", "python", True, False, "d", ("hub",), (),
                (LinkSymbolHeader("pkg/hub.py::hub", "pkg/hub.py", None, "hub", "hub", (), "function", "python", True, "public", True, False, sp, arg_count=0),),
                tuple(raw_edges),
            )
            ctx_files, _b, _p, _pd = load_body_only_context(_SqliteMemTx(conn), {"pkg/hub.py": hub_rec})  # type: ignore[arg-type]
            self.assertEqual(len(ctx_files), n_targets + 1)

            # Outgoing edges (when raw_edges is empty) also drive context loading cleanly
            conn.execute(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES ('docs/spec.md', '/docs', 'markdown', 0, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)"
            )
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('docs/spec.md::Overview', 'docs/spec.md', NULL, 'Overview', 'Overview', '[]', 'section', 'markdown', "
                "0, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)"
            )
            conn.commit()
            md_rec = LinkFileRecord(
                "docs/guide.md", "/docs", "markdown", False, False, "hg", (), (), (), raw_edges=(),
                outgoing_edges=(RelationEdge("docs/guide.md::__file__", "./spec.md#Overview", EdgeKind.REFERENCES, sp),),
            )
            reg = GrammarRegistry(
                AstContributesSpec(
                    languages={"markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False)}
                )
            )
            md_ctx, md_b, md_p, md_pd = load_body_only_context(_SqliteMemTx(conn), {"docs/guide.md": md_rec})  # type: ignore[arg-type]
            self.assertIn("docs/spec.md", md_ctx)
            edges = run_body_only_link(
                frozenset({"docs/guide.md"}), md_ctx, md_b, reg,
                preloaded_partial_peers=md_p, preloaded_pair_decls=md_pd,
            )
            self.assertEqual(edges["docs/guide.md"][0].target_id, "docs/spec.md::Overview")
        finally:
            conn.close()

    def test_body_only_context_resolves_imported_field_type_chain_and_bare_md_links(self) -> None:
        sp = Span(0, 10, 1, 0, 1, 10)
        b_cls = LinkSymbolHeader("b_mod.py::B", "b_mod.py", None, "B", "B", (), "class", "python", True, "public", True, False, sp)
        b_ping = LinkSymbolHeader("b_mod.py::B.ping", "b_mod.py", "b_mod.py::B", "ping", "B.ping", ("B",), "method", "python", True, "public", True, False, sp)
        a_cls = LinkSymbolHeader("a_mod.py::A", "a_mod.py", None, "A", "A", (), "class", "python", True, "public", True, False, sp)
        a_b = LinkSymbolHeader("a_mod.py::A.b", "a_mod.py", "a_mod.py::A", "b", "A.b", ("A",), "field", "python", True, "public", True, False, sp, type_expr="B")
        c_fn = LinkSymbolHeader("caller.py::run", "caller.py", None, "run", "run", (), "function", "python", True, "public", True, False, sp)
        files = {
            "b_mod.py": LinkFileRecord("b_mod.py", "/source", "python", True, False, "d", (), (), (b_cls, b_ping), ()),
            "a_mod.py": LinkFileRecord("a_mod.py", "/source", "python", True, False, "d", (), (ImportSpec(local_alias="B", target_expr="b_mod.B", span=sp),), (a_cls, a_b), ()),
            "caller.py": LinkFileRecord(
                "caller.py", "/source", "python", True, False, "d", (), (ImportSpec(local_alias="A", target_expr="a_mod.A", span=sp),),
                (c_fn,), (LinkRawEdge(0, "caller.py::run", "A.b.ping", EdgeKind.CALLS, True, sp),),
            ),
            "docs/sub/spec.md": LinkFileRecord(
                "docs/sub/spec.md", "/docs", "markdown", False, False, "h9", (), (),
                (LinkSymbolHeader("docs/sub/spec.md::Overview", "docs/sub/spec.md", None, "Overview", "Overview", (), "section", "markdown", False, "public", True, False, sp),),
                (),
            ),
            "docs/sub/guide.md": LinkFileRecord(
                "docs/sub/guide.md", "/docs", "markdown", False, False, "h10", (), (), (),
                (LinkRawEdge(0, "docs/sub/guide.md::__file__", "spec.md#Overview", EdgeKind.REFERENCES, False, sp),),
            ),
        }
        reg = GrammarRegistry(
            AstContributesSpec(
                languages={
                    "python": LanguageSpec(name="Python", extensions=(".py",), grammar="tree_sitter_python"),
                    "markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False),
                }
            )
        )
        full_out = run_full_4pass_link(files, reg)
        conn = _init_mem_db()
        try:
            for fp, rec in files.items():
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, semantic_hash, "
                    "is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, ?, ?, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)",
                    (fp, rec.space_key, rec.language, 1 if rec.is_code_domain else 0),
                )
                for s in rec.symbols:
                    detail = json.dumps({"detail_kind": "value", "type_expr": s.type_expr}) if s.type_expr else None
                    conn.execute(
                        "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                        "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                        "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', ?)",
                        (s.symbol_id, s.file_path, s.parent_id, s.name, s.fqn, json.dumps(list(s.scope_path)), s.kind, s.language, 1 if s.is_code_domain else 0, detail),
                    )
            for b in full_out.import_bindings:
                conn.execute(
                    "INSERT INTO import_bindings (source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                    "target_file, target_ids_json, resolution_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (b.source_file, b.local_alias, b.target_expr, int(b.is_wildcard), int(b.is_reexport), b.target_file, json.dumps(list(b.target_ids)), b.resolution_status.value),
                )
            conn.commit()
            tx = _SqliteMemTx(conn)
            ctx_files, ctx_binds, ctx_peers, ctx_pairs = load_body_only_context(
                tx, {"caller.py": files["caller.py"], "docs/sub/guide.md": files["docs/sub/guide.md"]}  # type: ignore[arg-type]
            )
            body_out = run_body_only_link(
                frozenset({"caller.py", "docs/sub/guide.md"}), ctx_files, ctx_binds, reg,
                preloaded_partial_peers=ctx_peers, preloaded_pair_decls=ctx_pairs,
            )
            body_calls = [e for e in body_out["caller.py"] if e.edge_kind == EdgeKind.CALLS]
            self.assertEqual([(e.resolution_status, e.target_id) for e in body_calls], [(ResolutionStatus.RESOLVED, "b_mod.py::B.ping")])
            self.assertEqual(body_out["docs/sub/guide.md"][0].target_id, "docs/sub/spec.md::Overview")
        finally:
            conn.close()

    def test_edge_fingerprint_config_hash_and_config_drift_ready_guard(self) -> None:
        e_base = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 2, 4, 2, 12), "g(1)",
        )
        e_snip = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 2, 4, 2, 12), "g(2)",
        )
        e_line = ResolvedEdgeRow(
            "a.py", False, 0, 0, "a.py::f", "a.py::g", "a.py", EdgeKind.CALLS, True, "g", 1,
            ResolutionStatus.RESOLVED, Span(10, 18, 3, 0, 3, 8), "g(1)",
        )
        self.assertNotEqual(edge_fingerprint([e_base]), edge_fingerprint([e_snip]))
        self.assertNotEqual(edge_fingerprint([e_base]), edge_fingerprint([e_line]))

        base_spec = LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python")
        base_hash = compute_ast_config_hash(GrammarRegistry(AstContributesSpec(languages={"demo": base_spec})), ("/source",))
        variants = (
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", spaces=("/source",)),
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", query_files=(SemanticUri.parse("module://ast/q.scm"),)),
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", inline=ast_sdk.InlineGrammarSpec(grammar="tree_sitter_markdown_inline")),
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", visibility_rules=ast_sdk.VisibilityRulesSpec(prefix_rules={"_": "private"})),
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", scope_rules=ast_sdk.ScopeRulesSpec(separator="::")),
            LanguageSpec(name="demo", extensions=(".dm",), grammar="tree_sitter_python", receiver_aliases=ast_sdk.ReceiverAliasesSpec(self_aliases=("self",))),
        )
        for spec in variants:
            h = compute_ast_config_hash(GrammarRegistry(AstContributesSpec(languages={"demo": spec})), ("/source",))
            self.assertNotEqual(h, base_hash)

        reg = GrammarRegistry(
            AstContributesSpec(
                spaces=("/small", "/huge"),
                languages={"python": LanguageSpec(name="Python", extensions=(".py",))},
            )
        )
        conn = _init_mem_db()
        try:
            conn.execute("INSERT INTO ast_meta (key, value) VALUES ('ast_config_hash', 'stale_cfg_hash_0000')")
            conn.commit()

            class _FakeStore:
                def db_exists(self, _vfs: object) -> bool:
                    return True

                def get_or_open(self) -> object:
                    return SimpleNamespace(read_snapshot=lambda: _SqliteMemTx(conn))

            class _FakeSpaces:
                def __init__(self, counts: dict[str, int]) -> None:
                    self._counts = counts

                def status(self, sp_id: str) -> object:
                    return SimpleNamespace(generation=SimpleNamespace(value=1), file_count=self._counts[sp_id])

                def diff(self, _sp_id: str, **_kw: object) -> object:
                    return SimpleNamespace(added=(), modified=(), deleted=())

            calls: list[tuple[object, object]] = []

            class _FakeCtx:
                def __init__(self, counts: dict[str, int]) -> None:
                    self.vfs = object()
                    self.spaces = _FakeSpaces(counts)

                def call(self, ref: object, inp: object) -> object:
                    calls.append((ref, inp))
                    return SimpleNamespace(ok=True, error=None)

            sp_out, is_stale, dirty = ensure_snapshot_ready(
                _FakeCtx({"/small": 2, "/huge": 500}), _FakeStore(), reg, AstConfig(auto_sync_max_dirty_files=5), ("/small",), force_sync=False  # type: ignore[arg-type]
            )
            self.assertEqual((sp_out, is_stale, dirty), (("/small",), True, 502))
            self.assertEqual(calls, [])

            sp_out0, is_stale0, dirty0 = ensure_snapshot_ready(
                _FakeCtx({"/small": 1, "/huge": 1}), _FakeStore(), reg, AstConfig(auto_sync_max_dirty_files=0), ("/small",), force_sync=False  # type: ignore[arg-type]
            )
            self.assertEqual((sp_out0, is_stale0, dirty0), (("/small",), True, 2))
            self.assertEqual(calls, [])

            sp_ok, is_stale_ok, dirty_ok = ensure_snapshot_ready(
                _FakeCtx({"/small": 2, "/huge": 2}), _FakeStore(), reg, AstConfig(auto_sync_max_dirty_files=5), ("/small",), force_sync=False  # type: ignore[arg-type]
            )
            self.assertEqual((sp_ok, is_stale_ok, dirty_ok), (("/small",), False, 0))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][1], ast_sdk.SyncInput(spaces=(), rebuild=False))
        finally:
            conn.close()

    def test_non_code_referrers_and_subset_clean_relink(self) -> None:
        conn = _init_mem_db()
        try:
            for fp in ("docs/a.md", "docs/b.md", "docs/c.md", "docs/unrelated.md", "src/app.py"):
                is_c = 1 if fp.endswith(".py") else 0
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, '/docs', ?, ?, 'ch', 'dh', 'sh', 0, '', '[]', '[]', 1, 1)",
                    (fp, "python" if is_c else "markdown", is_c),
                )
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('docs/b.md::Guide.AlphaTarget', 'docs/b.md', NULL, 'AlphaTarget', 'Guide.AlphaTarget', '[\"Guide\"]', "
                "'section', 'markdown', 0, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)"
            )
            for sf, eord, sid, ek, ice, te in (
                ("docs/a.md", 0, "docs/a.md::__file__", "references", 0, "AlphaTarget"),
                ("docs/c.md", 0, "docs/c.md::__file__", "references", 0, "Guide::AlphaTarget"),
                ("src/app.py", 0, "src/app.py::__file__", "calls", 1, "AlphaTarget<int>"),
                ("docs/unrelated.md", 0, "docs/unrelated.md::__file__", "references", 0, "MyAlphaTargetExtra"),
            ):
                conn.execute(
                    "INSERT INTO edges (source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                    "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, start_byte, end_byte, "
                    "start_line, start_col, end_line, end_col, snippet) "
                    "VALUES (?, 0, ?, 0, ?, NULL, NULL, ?, ?, ?, NULL, 'unresolved', 0, 5, 1, 0, 1, 5, '')",
                    (sf, eord, sid, ek, ice, te),
                )
            conn.commit()
            tx = _SqliteMemTx(conn)
            sigs = load_symbol_sigs_for_files(tx, ["docs/b.md"])  # type: ignore[arg-type]
            norm_keys, sql_keys = _expand_changed_symbol_lookup_keys(sigs)
            refs = find_non_code_affected_referrers(
                tx, ["docs/b.md"], exclude_files=frozenset({"docs/b.md"}), include_resolved_by_name=True,  # type: ignore[arg-type]
                changed_norm_keys=norm_keys, changed_sql_keys=sql_keys,
            )
            self.assertEqual(refs, ("docs/a.md", "docs/c.md", "src/app.py"))
        finally:
            conn.close()

        # Subset clean_space + 4-pass relink clears dangling resolved cross-space edges & bindings
        sp = Span(0, 20, 1, 0, 1, 20)
        reg = GrammarRegistry(AstContributesSpec(languages={"python": LanguageSpec(name="Python", extensions=(".py",), barrel_filenames=("__init__.py",))}))
        rec_a = LinkFileRecord(
            "a.py", "/sp_a", "python", True, False, "ha", (), (ImportSpec("foo", "b.foo", sp),),
            (LinkSymbolHeader("a.py::main", "a.py", None, "main", "main", (), "function", "python", True, "public", True, False, sp),),
            (LinkRawEdge(0, "a.py::main", "foo", EdgeKind.CALLS, True, sp),),
        )
        rec_b = LinkFileRecord(
            "b.py", "/sp_b", "python", True, False, "hb", ("foo",), (),
            (LinkSymbolHeader("b.py::foo", "b.py", None, "foo", "foo", (), "function", "python", True, "public", True, False, sp),),
            (),
        )
        conn2 = _init_mem_db()
        try:
            tx2 = _SqliteMemTx(conn2)
            for fp, sp_id, rec in (("a.py", "/sp_a", rec_a), ("b.py", "/sp_b", rec_b)):
                conn2.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, 'python', 1, 'ch', ?, 'sh', 0, '', '[]', ?, 1, 1)",
                    (fp, sp_id, rec.decl_sig_hash, "[]" if not rec.imports else '[{"a":"foo","t":"b.foo","r":0,"f":[],"s":[0,20,1,0,1,20]}]'),
                )
                conn2.execute("INSERT INTO file_spaces (file_path, space_key) VALUES (?, ?)", (fp, sp_id))
                for s in rec.symbols:
                    conn2.execute(
                        "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                        "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                        "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                        "VALUES (?, ?, NULL, ?, ?, '[]', ?, 'python', 1, 'public', 1, 0, 0, 20, 1, 0, 1, 20, 1, '', '', NULL)",
                        (s.symbol_id, s.file_path, s.name, s.fqn, s.kind),
                    )
            out0 = run_full_4pass_link({"a.py": rec_a, "b.py": rec_b}, reg)
            write_folded_and_bindings(tx2, out0.folded_groups, out0.import_bindings)  # type: ignore[arg-type]
            write_edges_diff(tx2, out0.edges_by_file, {})  # type: ignore[arg-type]
            self.assertEqual(clean_space(tx2, ("/sp_b",)), ("b.py",))  # type: ignore[arg-type]
            rem_recs, prev_fps = load_link_projections(tx2)  # type: ignore[arg-type]
            out1 = run_full_4pass_link(rem_recs, reg)
            write_folded_and_bindings(tx2, out1.folded_groups, out1.import_bindings)  # type: ignore[arg-type]
            write_edges_diff(tx2, out1.edges_by_file, prev_fps)  # type: ignore[arg-type]
            dangling_edges = conn2.execute("SELECT COUNT(*) FROM edges WHERE target_file = 'b.py'").fetchone()[0]
            dangling_binds = conn2.execute("SELECT COUNT(*) FROM import_bindings WHERE target_file = 'b.py'").fetchone()[0]
            call_row = conn2.execute("SELECT resolution_status, target_id FROM edges WHERE source_id = 'a.py::main' AND target_expr = 'foo'").fetchone()
            self.assertEqual((dangling_edges, dangling_binds, call_row), (0, 0, (ResolutionStatus.EXTERNAL.value, None)))
        finally:
            conn2.close()

    def test_sync_skip_scan_cancel_and_atomic_watermark_order(self) -> None:
        class _CancelTok:
            def __init__(self, cancelled: bool) -> None:
                self._c = cancelled

            def raise_if_cancelled(self) -> None:
                if self._c:
                    raise YscbError(ErrorCode.TASK_PREEMPTED, "preempted")

        fake_ctx_cancel = SimpleNamespace(cancel_token=_CancelTok(True))
        with self.assertRaises(YscbError) as cm1:
            sync_index(fake_ctx_cancel, None, GrammarRegistry(AstContributesSpec()), None, AstConfig(), ast_sdk.SyncInput())  # type: ignore[arg-type]
        self.assertEqual(cm1.exception.detail.code, ErrorCode.TASK_PREEMPTED)
        with self.assertRaises(YscbError) as cm2:
            _parse_dirty_files(fake_ctx_cancel, None, AstConfig(), [("project/source", "a.py", "project://a.py")])  # type: ignore[arg-type]
        self.assertEqual(cm2.exception.detail.code, ErrorCode.TASK_PREEMPTED)

        reg = GrammarRegistry(AstContributesSpec(spaces=("project/source",)))
        cfg_h = compute_ast_config_hash(reg, ("project/source",))
        conn = _init_mem_db()
        try:
            conn.execute("INSERT INTO ast_meta (key, value) VALUES ('ast_config_hash', ?)", (cfg_h,))
            conn.commit()
            events: list[str] = []
            scan_calls: list[str] = []
            wms: dict[str, str] = {"space_gen:project/source": "1"}

            class _TrackedTx(_SqliteMemTx):
                def set_watermark(self, key: str, value: str) -> None:
                    events.append(f"wm:{key}={value}")
                    wms[key] = value

            class _FakeSpaces:
                def __init__(self, to_gen: int) -> None:
                    self._to_gen = to_gen

                def scan(self, sp_id: str) -> None:
                    scan_calls.append(sp_id)

                def diff(self, sp_id: str, *, consumer: str) -> object:
                    return SimpleNamespace(
                        from_gen=SimpleNamespace(value=1),
                        to_gen=SimpleNamespace(value=self._to_gen),
                        added=(),
                        modified=(),
                        deleted=(),
                    )

                def ack_cursor(self, batch: object, *, consumer: str) -> None:
                    events.append(f"ack:{batch.to_gen.value}")  # type: ignore[attr-defined]

            class _FakeDb:
                def read_snapshot(self) -> _SqliteMemTx:
                    return _SqliteMemTx(conn, gen=1, watermarks=wms)

                def write_transaction(self, *, cancel_token: object = None) -> _TrackedTx:
                    return _TrackedTx(conn, gen=1, watermarks=wms)

            fake_store = SimpleNamespace(get_or_open=lambda: _FakeDb())

            # 1. skip_scan=True never calls scan; noop writes lagging watermark BEFORE ack_cursor
            out = sync_index(
                SimpleNamespace(cancel_token=_CancelTok(False), spaces=_FakeSpaces(to_gen=2)),  # type: ignore[arg-type]
                fake_store, reg, None, AstConfig(), ast_sdk.SyncInput(), skip_scan=True,  # type: ignore[arg-type]
            )
            self.assertEqual(out.relink_mode, "noop")
            self.assertEqual(scan_calls, [])
            self.assertEqual(out.scanned_spaces, ())
            self.assertEqual(events, ["wm:space_gen:project/source=2", "ack:2"])

            # 2. Failed scan (SPACE_NOT_FOUND) MUST NOT be recorded in SyncOutput.scanned_spaces
            class _FailScanSpaces(_FakeSpaces):
                def scan(self, sp_id: str) -> None:
                    raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"missing {sp_id}")

            out_fail = sync_index(
                SimpleNamespace(cancel_token=_CancelTok(False), spaces=_FailScanSpaces(to_gen=2)),  # type: ignore[arg-type]
                fake_store, reg, None, AstConfig(), ast_sdk.SyncInput(), skip_scan=False,  # type: ignore[arg-type]
            )
            self.assertEqual(out_fail.scanned_spaces, ())
        finally:
            conn.close()

    def test_sync_phase_helpers_delta_body_only_and_non_code_fast_boundaries(self) -> None:
        conn = _init_mem_db()
        try:
            for fp, sp_k, lang, is_c, ch, dh in (
                ("src/ghost.py", "project/source", "python", 1, "h0", "d0"),
                ("src/live.py", "project/source", "python", 1, "h1", "d1"),
                ("docs/spec.md", "project/docs", "markdown", 0, "hm", "dm"),
                ("docs/guide.md", "project/docs", "markdown", 0, "hg", "dg"),
            ):
                conn.execute(
                    "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                    "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'sh', 0, '', '[]', '[]', 1, 1)",
                    (fp, sp_k, lang, is_c, ch, dh),
                )
                conn.execute("INSERT INTO file_spaces (file_path, space_key) VALUES (?, ?)", (fp, sp_k))
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('docs/spec.md::Intro', 'docs/spec.md', NULL, 'Intro', 'Intro', '[]', "
                "'section', 'markdown', 0, 'public', 1, 0, 0, 10, 1, 0, 1, 10, 1, '', '', NULL)"
            )
            conn.execute(
                "INSERT INTO edges (source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, start_byte, end_byte, "
                "start_line, start_col, end_line, end_col, snippet) "
                "VALUES ('docs/guide.md', 0, 0, 0, 'docs/guide.md::__file__', 'docs/spec.md::Intro', 'docs/spec.md', "
                "'references', 0, 'docs/spec.md#Intro', NULL, 'resolved', 0, 5, 1, 0, 1, 5, '')"
            )
            conn.commit()

            resolve_uris_calls: list[list[object]] = []

            class _FakeSpaces:
                def scan(self, sp_id: str) -> None:
                    if sp_id == "project/missing":
                        raise YscbError(ErrorCode.SPACE_NOT_FOUND, "missing")

                def scan_many(self, sp_ids: Sequence[str]) -> tuple[object, ...]:
                    for sp_id in sp_ids:
                        self.scan(sp_id)
                    return ()

                def diff(self, sp_id: str, *, consumer: str) -> object:
                    if sp_id == "project/missing":
                        raise YscbError(ErrorCode.SPACE_NOT_FOUND, "missing")
                    return SimpleNamespace(
                        from_gen=SimpleNamespace(value=0),
                        to_gen=SimpleNamespace(value=3),
                        added=("src/new.py", "assets/ignore.bin"),
                        modified=("src/live.py",),
                        deleted=("src/deleted.py", "assets/gone.bin"),
                    )

                def diff_many(self, sp_ids: Sequence[str], *, consumer: str) -> tuple[object, ...]:
                    return tuple(self.diff(sp_id, consumer=consumer) for sp_id in sp_ids)

                def list_files(self, sp_id: str, *, include_hashes: bool = False) -> tuple[object, ...]:
                    return (
                        SimpleNamespace(rel_path="src/live.py", abs_path="/abs/live.py"),
                        SimpleNamespace(rel_path="README.bin", abs_path="/abs/README.bin"),
                    )

                def list_files_many(
                    self, sp_ids: Sequence[str], *, include_hashes: bool = False
                ) -> tuple[tuple[object, ...], ...]:
                    return tuple(self.list_files(sp_id, include_hashes=include_hashes) for sp_id in sp_ids)

                def resolve_uris(self, sp_id: str, rels: list[object]) -> list[str]:
                    resolve_uris_calls.append(list(rels))
                    return [f"project://{r}" for r in rels]

                def resolve_uri(self, sp_id: str, rel: object) -> str:
                    return f"project://fallback/{rel}"

            class _FakeDb:
                def read_snapshot(self) -> _SqliteMemTx:
                    return _SqliteMemTx(conn, gen=1)

            def _resolve_uri(abs_path: str) -> str:
                if abs_path == "/abs/live.py":
                    raise YscbError(ErrorCode.ACCESS_DENIED, "fallback")
                return f"project://{abs_path}"

            ctx = SimpleNamespace(
                cancel_token=SimpleNamespace(raise_if_cancelled=lambda: None),
                spaces=_FakeSpaces(),
                resolve_uri=_resolve_uri,
            )
            delta = _collect_space_deltas(
                ctx, _FakeDb(), ("project/source", "project/missing"), frozenset({".py"}),  # type: ignore[arg-type]
                full_rebuild=False, skip_scan=False,
            )
            self.assertEqual(delta.scanned_spaces, ("project/source",))
            self.assertEqual(delta.added, {"src/new.py"})
            self.assertEqual(delta.modified, {"src/live.py"})
            self.assertEqual(delta.deleted_by_space, {"project/source": {"src/ghost.py", "src/deleted.py"}})
            self.assertEqual(resolve_uris_calls, [["src/new.py"]])
            self.assertEqual(
                delta.dirty_targets,
                [
                    ("project/source", "src/live.py", "project://fallback/src/live.py"),
                    ("project/source", "src/new.py", "project://src/new.py"),
                ],
            )

            tx = _SqliteMemTx(conn, gen=1)
            empty_delta = _SpaceDeltaCollection((), [], set(), {"src/live.py"}, {}, [], {})
            same_graph = FileSymbolGraph("src/live.py", "python", "h1", "d1", "sh")
            diff_graph = FileSymbolGraph("src/live.py", "python", "h2", "d_changed", "sh")
            self.assertTrue(_is_body_only_eligible(tx, False, empty_delta, {"src/live.py": (("project/source",), same_graph)}))  # type: ignore[arg-type]
            self.assertFalse(_is_body_only_eligible(tx, True, empty_delta, {"src/live.py": (("project/source",), same_graph)}))  # type: ignore[arg-type]
            self.assertFalse(_is_body_only_eligible(tx, False, delta, {"src/live.py": (("project/source",), same_graph)}))  # type: ignore[arg-type]
            self.assertFalse(_is_body_only_eligible(tx, False, empty_delta, {"src/live.py": (("project/source",), diff_graph)}))  # type: ignore[arg-type]

            reg = GrammarRegistry(
                AstContributesSpec(
                    languages={
                        "markdown": LanguageSpec(name="Markdown", extensions=(".md",), is_code_domain=False),
                    }
                )
            )
            sp = Span(0, 5, 1, 0, 1, 5)
            md_delta = _SpaceDeltaCollection((), [], set(), {"docs/spec.md"}, {}, [], {})
            md_ok = FileSymbolGraph(
                "docs/spec.md", "markdown", "hm2", "dm2", "sh2",
                root_nodes=(SymbolNode("docs/spec.md::Intro", "Intro", (), "Intro", "section", "markdown", sp),),
            )
            self.assertEqual(
                _plan_non_code_fast_referrers(tx, reg, False, md_delta, {"docs/spec.md": (("project/docs",), md_ok)}),  # type: ignore[arg-type]
                ("docs/guide.md",),
            )
            self.assertIsNone(
                _plan_non_code_fast_referrers(tx, reg, True, md_delta, {"docs/spec.md": (("project/docs",), md_ok)})  # type: ignore[arg-type]
            )
            md_with_import = FileSymbolGraph(
                "docs/spec.md", "markdown", "hm2", "dm2", "sh2", imports=(ImportSpec("other", "other", sp),)
            )
            self.assertIsNone(
                _plan_non_code_fast_referrers(tx, reg, False, md_delta, {"docs/spec.md": (("project/docs",), md_with_import)})  # type: ignore[arg-type]
            )
            md_with_type = FileSymbolGraph(
                "docs/spec.md", "markdown", "hm2", "dm2", "sh2",
                root_nodes=(SymbolNode("docs/spec.md::Foo", "Foo", (), "Foo", "class", "markdown", sp),),
            )
            self.assertIsNone(
                _plan_non_code_fast_referrers(tx, reg, False, md_delta, {"docs/spec.md": (("project/docs",), md_with_type)})  # type: ignore[arg-type]
            )
        finally:
            conn.close()

    def test_bg_sync_ignores_untracked_spaces_and_delegates_serialized_exec(self) -> None:
        ast_root = Path(__file__).resolve().parent.parent
        pkg_name = "_ast_mod_test_pkg"
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(ast_root)]
        sys.modules[pkg_name] = pkg
        try:
            spec = importlib.util.spec_from_file_location(f"{pkg_name}.module_entry", ast_root / "module_entry.py")
            assert spec is not None and spec.loader is not None
            me = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = me
            spec.loader.exec_module(me)
            AstModule = me.AstModule
            bg_sync_exec_ref = me._AST_BG_SYNC_EXEC_REF
        finally:
            for k in list(sys.modules):
                if k == pkg_name or k.startswith(f"{pkg_name}."):
                    sys.modules.pop(k, None)

        mod = AstModule()
        mod._registry = GrammarRegistry(AstContributesSpec(spaces=("project/source",)))
        self.assertEqual(str(bg_sync_exec_ref.task_id), "ast.bg_sync_exec")
        exec_calls: list[tuple[object, tuple[str, ...]]] = []
        fail_code: Optional[ErrorCode] = None

        class _FakeCtx:
            def load_config(self, _cls: object) -> AstConfig:
                return AstConfig()

            def call(self, ref: object, req: ast_sdk.SyncInput) -> TaskOutcome[ast_sdk.SyncOutput]:
                exec_calls.append((ref, tuple(req.spaces)))
                if fail_code is not None:
                    return TaskOutcome(ok=False, error=ErrorDetail(fail_code, f"simulated {fail_code.value}"))
                return TaskOutcome(
                    ok=True,
                    value=ast_sdk.SyncOutput(len(exec_calls), "rebuild", 1, 0, 1, 2, 1, 1.0),
                )

        ctx = _FakeCtx()
        self.assertEqual(mod._bg_sync(ast_sdk.SyncInput(spaces=("agents-workflow/plans",)), ctx).relink_mode, "noop")  # type: ignore[arg-type]
        self.assertEqual(exec_calls, [])
        self.assertEqual(mod._bg_sync(ast_sdk.SyncInput(spaces=("agents-workflow/plans", "project/source")), ctx).relink_mode, "rebuild")  # type: ignore[arg-type]
        self.assertEqual(exec_calls, [(bg_sync_exec_ref, ("project/source",))])
        fail_code = ErrorCode.TASK_CANCELLED
        self.assertEqual(mod._bg_sync(ast_sdk.SyncInput(spaces=("project/source",)), ctx).relink_mode, "noop")  # type: ignore[arg-type]
        fail_code = ErrorCode.DAEMON_UNAVAILABLE
        with self.assertRaises(YscbError) as cm_err:
            mod._bg_sync(ast_sdk.SyncInput(spaces=("project/source",)), ctx)  # type: ignore[arg-type]
        self.assertEqual(cm_err.exception.detail.code, ErrorCode.DAEMON_UNAVAILABLE)


class TestL1SyncWorkspace(WorkspaceTestFixture):
    """End-to-end L1 two-phase incremental sync, healing, progress, catch-up, and union-space parity."""

    def _read_db_edges_closed(self) -> list[tuple[object, ...]]:
        """Read persisted edges strictly outside active client() WAL sessions."""
        db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
        conn = sqlite3.connect(str(db_p))
        try:
            return conn.execute(
                "SELECT source_file, is_synthetic, source_id, target_id, edge_kind, target_expr, resolution_status "
                "FROM edges ORDER BY source_file, is_synthetic, source_id, edge_kind, target_expr, target_id"
            ).fetchall()
        finally:
            conn.close()

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_body_only_contract_relink_healing_and_rebuild_parity(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        app_dir = self.sandbox.project_dir / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "metrics.py").write_text("def other() -> None:\n    pass\n", encoding="utf-8", newline="\n")
        (app_dir / "runner.py").write_text(
            "from app.metrics import record_latency\n\ndef run(ms: float) -> None:\n    record_latency(ms)\n",
            encoding="utf-8",
            newline="\n",
        )
        (app_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        (self.sandbox.project_dir / "a").mkdir(parents=True, exist_ok=True)
        (self.sandbox.project_dir / "b").mkdir(parents=True, exist_ok=True)
        (self.sandbox.project_dir / "a" / "util.py").write_text("def a_fn() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (self.sandbox.project_dir / "b" / "util.py").write_text("def b_fn() -> int:\n    return 2\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s0.relink_mode, "rebuild")
            self.assertEqual(s0.ast_generation, 1)
            unres0 = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_TRAVERSE_EDGES_REF,
                    ast_sdk.TraverseEdgesInput(
                        seeds=("app/runner.py::run",),
                        direction=ast_sdk.TraverseDirection.OUT,
                        edge_kinds=(EdgeKind.CALLS,),
                        status_filter=ResolutionStatus.UNRESOLVED,
                    ),
                ),
            )
            self.assertEqual([e.target_expr for e in unres0.edges], ["record_latency"])

            s_noop = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s_noop.relink_mode, "noop")
            self.assertEqual(s_noop.ast_generation, 1)

            (app_dir / "runner.py").write_text(
                "from app.metrics import record_latency\n\ndef run(ms: float) -> None:\n    # log comment\n    record_latency(ms + 1.0)\n",
                encoding="utf-8",
                newline="\n",
            )
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "body_only")
            self.assertEqual(s1.parsed_files, 1)
            self.assertEqual(s1.rewritten_edge_files, 1)
            self.assertEqual(s1.ast_generation, 2)

            (app_dir / "metrics.py").write_text(
                "def other() -> None:\n    pass\n\ndef record_latency(ms: float) -> None:\n    pass\n",
                encoding="utf-8",
                newline="\n",
            )
            (self.sandbox.project_dir / "a" / "util.py").unlink()
            s2 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s2.relink_mode, "contract_relink")
            self.assertEqual(s2.parsed_files, 1)
            self.assertEqual(s2.deleted_files, 1)
            self.assertEqual(s2.ast_generation, 3)

            healed = assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_TRAVERSE_EDGES_REF,
                    ast_sdk.TraverseEdgesInput(
                        seeds=("app/runner.py::run",),
                        direction=ast_sdk.TraverseDirection.OUT,
                        edge_kinds=(EdgeKind.CALLS,),
                    ),
                ),
            )
            self.assertEqual([(e.status, e.resolved_target_ids) for e in healed.edges], [(ResolutionStatus.RESOLVED, ("app/metrics.py::record_latency",))])
            q_gone = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=("a/util.py",))))
            self.assertEqual(q_gone.nodes, ())
            st_after = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(st_after.total_files, 3)

        edges_t2 = self._read_db_edges_closed()
        with self.client() as cli:
            s3 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s3.relink_mode, "rebuild")
        self.assertEqual(self._read_db_edges_closed(), edges_t2)

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_csharp_enum_member_parent_id_outline_and_query_nodes(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        cs_dir = self.sandbox.project_dir / "src"
        cs_dir.mkdir(parents=True, exist_ok=True)
        (cs_dir / "DagSolveStatus.cs").write_text(
            "namespace YsLib.Core {\n"
            "    public enum DagSolveStatus { Ok = 0, DuplicateNode = 1, MissingRequirement = 2 }\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        with self.client() as cli:
            s_out = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertGreaterEqual(s_out.parsed_files, 1)
            ol_out = assert_outcome_ok(self, cli.call(ast_sdk.AST_OUTLINE_REF, ast_sdk.OutlineInput(files=("src/DagSolveStatus.cs",))))
            ol_enum = ol_out.files[0].nodes[0].children[0]
            self.assertEqual(ol_enum.fqn, "YsLib.Core.DagSolveStatus")
            self.assertEqual([c.name for c in ol_enum.children], ["Ok", "DuplicateNode", "MissingRequirement"])
            q_out = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(query="DuplicateNode")))
            matched = [n for n in q_out.nodes if n.fqn == "YsLib.Core.DagSolveStatus.DuplicateNode"]
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0].kind, "constant")

        # Inspect SQLite parent_id wiring strictly after client() WAL session is closed
        db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
        conn = sqlite3.connect(str(db_p))
        try:
            enum_row = conn.execute(
                "SELECT symbol_id, kind, fqn FROM symbols WHERE file_path = 'src/DagSolveStatus.cs' AND name = 'DagSolveStatus'"
            ).fetchone()
            self.assertIsNotNone(enum_row)
            enum_sid = str(enum_row[0])
            child_rows = conn.execute(
                "SELECT name, kind, fqn, parent_id, visibility FROM symbols "
                "WHERE file_path = 'src/DagSolveStatus.cs' AND parent_id = ? ORDER BY start_byte",
                (enum_sid,),
            ).fetchall()
            self.assertEqual(
                [(r[0], r[1], r[2], r[3], r[4]) for r in child_rows],
                [
                    ("Ok", "constant", "YsLib.Core.DagSolveStatus.Ok", enum_sid, "public"),
                    ("DuplicateNode", "constant", "YsLib.Core.DagSolveStatus.DuplicateNode", enum_sid, "public"),
                    ("MissingRequirement", "constant", "YsLib.Core.DagSolveStatus.MissingRequirement", enum_sid, "public"),
                ],
            )
        finally:
            conn.close()

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_body_only_preserves_folded_groups_file_spaces_since_gen_and_config_hash(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        p = self.sandbox.project_dir
        (p / "cs").mkdir(parents=True, exist_ok=True)
        (p / "py").mkdir(parents=True, exist_ok=True)
        (p / "cs" / "Win.A.cs").write_text("namespace UI;\npublic partial class Win {\n    public int Calc() { return 1; }\n}\n", encoding="utf-8", newline="\n")
        (p / "cs" / "Win.B.cs").write_text("namespace UI;\npublic partial class Win {\n    public int Ping() { return 2; }\n}\n", encoding="utf-8", newline="\n")
        (p / "py" / "lib.py").write_text("def helper() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (p / "py" / "exp.py").write_text(
            "__all__ = ['run']\n\nfrom py.lib import helper\n\ndef run() -> int:\n    return helper()\n\nclass Worker:\n    def run(self) -> int:\n        return 0\n",
            encoding="utf-8",
            newline="\n",
        )
        db_p = self.sandbox.yscb_root / "storage.local" / "ast" / "index.db"
        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s0.relink_mode, "rebuild")
            gen0 = s0.ast_generation

        conn = sqlite3.connect(str(db_p))
        try:
            exp_rows = dict(conn.execute("SELECT fqn, is_exported FROM symbols WHERE file_path = 'py/exp.py' AND name = 'run'").fetchall())
            self.assertEqual(exp_rows.get("run"), 1)
            self.assertEqual(exp_rows.get("Worker.run"), 0)
            folded_before = conn.execute("SELECT group_key, symbol_id FROM folded_groups ORDER BY group_key, symbol_id").fetchall()
            self.assertEqual(len(folded_before), 2)
            imp_span_before = conn.execute("SELECT start_line, end_byte FROM edges WHERE source_file = 'py/exp.py' AND edge_kind = 'imports'").fetchall()
            self.assertTrue(imp_span_before and imp_span_before[0][0] == 3 and imp_span_before[0][1] > 0)
        finally:
            conn.close()

        (p / "cs" / "Win.A.cs").write_text("namespace UI;\npublic partial class Win {\n    public int Calc() { return 42; }\n}\n", encoding="utf-8", newline="\n")
        (p / "py" / "exp.py").write_text(
            "__all__ = ['run']\n\nfrom py.lib import helper\n\ndef run() -> int:\n    # body edit\n    return helper() + 1\n\nclass Worker:\n    def run(self) -> int:\n        return 1\n",
            encoding="utf-8",
            newline="\n",
        )
        with self.client() as cli:
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "body_only")
            gen1 = s1.ast_generation
            q_since = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen0)))
            self.assertEqual({n.file_path for n in q_since.nodes}, {"cs/Win.A.cs", "py/exp.py"})
            q_since_latest = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(since_gen=gen1)))
            self.assertEqual(q_since_latest.nodes, ())

        conn = sqlite3.connect(str(db_p))
        try:
            self.assertEqual(conn.execute("SELECT group_key, symbol_id FROM folded_groups ORDER BY group_key, symbol_id").fetchall(), folded_before)
            self.assertEqual(conn.execute("SELECT start_line, end_byte FROM edges WHERE source_file = 'py/exp.py' AND edge_kind = 'imports'").fetchall(), imp_span_before)
            conn.execute("INSERT OR IGNORE INTO file_spaces (file_path, space_key) VALUES ('py/exp.py', 'extra/sp')")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()

        with self.client() as cli:
            cl_sub = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_CLEAN_REF, ast_sdk.CleanInput(spaces=("extra/sp",)), force_cold=True, approval_scope=frozenset({TaskId("ast.clean")})),
            )
            self.assertEqual(cl_sub.purged_spaces, ("extra/sp",))
            q_survive = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=("py/exp.py",))))
            self.assertGreaterEqual(len(q_survive.nodes), 2)

        conn = sqlite3.connect(str(db_p))
        try:
            conn.execute(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES ('orphan/gone.py', 'project/removed_sp', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)"
            )
            conn.execute("INSERT INTO file_spaces (file_path, space_key) VALUES ('orphan/gone.py', 'project/removed_sp')")
            conn.execute("UPDATE ast_meta SET value = 'stale_cfg_hash_00' WHERE key = 'ast_config_hash'")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        with self.client() as cli:
            s_inv = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(spaces=("project/source",))))
            self.assertEqual(s_inv.relink_mode, "rebuild")
            q_orphan = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=("orphan/gone.py",))))
            self.assertEqual(q_orphan.nodes, ())

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_sync_and_parse_files_emit_ordered_throttled_progress(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        prog_dir = self.sandbox.project_dir / "prog_pkg"
        prog_dir.mkdir(parents=True, exist_ok=True)
        (prog_dir / "alpha.py").write_text("def greet(name: str) -> str:\n    return name\n", encoding="utf-8", newline="\n")
        (prog_dir / "beta.py").write_text("from prog_pkg.alpha import greet\n\ndef run() -> str:\n    return greet('ok')\n", encoding="utf-8", newline="\n")
        (prog_dir / "gamma.py").write_text("class Box:\n    def size(self) -> int:\n        return 1\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            sync_events: list[ProgressEvent] = []
            s_out = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True), on_progress=sync_events.append))
            phases = [ev.phase for ev in sync_events]
            self.assertEqual(phases[0], "scan")
            self.assertLess(phases.index("scan"), phases.index("parse"))
            self.assertLess(phases.index("parse"), phases.index("link"))
            self.assertLess(phases.index("link"), phases.index("commit"))
            parse_events = [ev for ev in sync_events if ev.phase == "parse"]
            self.assertEqual(parse_events[-1].completed, s_out.parsed_files)

            batch_events: list[ProgressEvent] = []
            assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(
                        items=(
                            ast_sdk.FileParseItem(target="a.py", inline_content="def a() -> int:\n    return 1\n"),
                            ast_sdk.FileParseItem(target="b.py", inline_content="def b() -> int:\n    return 2\n"),
                        ),
                    ),
                    on_progress=batch_events.append,
                ),
            )
            self.assertEqual(batch_events[-1].completed, 2)
            single_events: list[ProgressEvent] = []
            assert_outcome_ok(
                self,
                cli.call(
                    ast_sdk.AST_PARSE_FILES_REF,
                    ast_sdk.ParseFilesInput(items=(ast_sdk.FileParseItem(target="a.py", inline_content="def a() -> int:\n    return 1\n"),)),
                    on_progress=single_events.append,
                ),
            )
            self.assertEqual(single_events, [])

        throttled: list[ProgressEvent] = []
        fake_ctx = SimpleNamespace(
            cancel_token=SimpleNamespace(raise_if_cancelled=lambda: None),
            vfs=SimpleNamespace(read_bytes=lambda _u: b"x = 1\n"),
        )

        class _StubL0:
            def parse_files(
                self,
                _ctx: object,
                req: ast_sdk.ParseFilesInput,
                _cfg: object,
                *,
                raw_bytes_by_target: object = None,
                report_progress: object = None,
            ) -> ast_sdk.ParseFilesOutput:
                _ = raw_bytes_by_target
                total = len(req.items)
                if callable(report_progress) and total > 1:
                    report_progress(ProgressEvent(phase="parse", completed=0, total=total, message=""))
                    for i in range(64, total, 64):
                        report_progress(ProgressEvent(phase="parse", completed=i, total=total, message=""))
                    report_progress(ProgressEvent(phase="parse", completed=total, total=total, message=""))
                return ast_sdk.ParseFilesOutput(graphs=(), errors={})

        targets = [("project/source", f"m/f{i}.py", f"project://m/f{i}.py") for i in range(150)]
        _parse_dirty_files(fake_ctx, _StubL0(), AstConfig(), targets, report_progress=throttled.append)  # type: ignore[arg-type]
        self.assertEqual([ev.completed for ev in throttled], [0, 64, 128, 150])

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_catch_up_sync_serialized_preempt_degradation_and_concurrent_reads(self) -> None:
        self.assertEqual(AST_CATCH_UP_SYNC_REF.task_id, TaskId("ast.catch_up_sync"))
        idx_path = self.sandbox.yscb_root / ".modules" / "ast" / "tasks.index.json"
        self.assertTrue(idx_path.is_file())
        tasks_by_id = {str(t.get("task_id")): t for t in json.loads(idx_path.read_text(encoding="utf-8")).get("tasks", [])}
        self.assertEqual(tasks_by_id["ast.sync"].get("concurrency_mode"), "preempt")
        self.assertEqual(tasks_by_id["ast.catch_up_sync"].get("concurrency_mode"), "serialize")
        self.assertEqual(tasks_by_id["ast.catch_up_sync"].get("resource_key"), "ast:db")

        conn = _init_mem_db()
        try:
            conn.execute(
                "INSERT INTO files (file_path, space_key, language, is_code_domain, content_hash, decl_sig_hash, "
                "semantic_hash, is_barrel, module_doc_summary, exported_json, raw_imports_json, file_gen, updated_at_ns) "
                "VALUES ('pkg/snap.py', 'project/source', 'python', 1, 'h', 'd', 's', 0, '', '[]', '[]', 1, 1)"
            )
            conn.execute(
                "INSERT INTO symbols (symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
                "is_code_domain, visibility, is_exported, is_partial, start_byte, end_byte, start_line, start_col, "
                "end_line, end_col, line_count, doc_summary, semantic_hash, detail_json) "
                "VALUES ('pkg/snap.py::existing_fn', 'pkg/snap.py', NULL, 'existing_fn', 'existing_fn', '[]', "
                "'function', 'python', 1, 'public', 1, 0, 0, 20, 1, 0, 2, 0, 2, '', '', NULL)"
            )
            conn.commit()

            class _MemStore(AstStore):
                def db_exists(self, _vfs: object) -> bool:
                    return True

                def get_or_open(self) -> object:
                    return SimpleNamespace(read_snapshot=lambda: _SqliteMemTx(conn, gen=1, watermarks={"space_gen:project/source": "1"}))

            dispatched: list[tuple[object, ast_sdk.SyncInput]] = []
            sim_err_code = ErrorCode.TASK_PREEMPTED

            class _FakeSpaces:
                def status(self, _sp_id: str) -> object:
                    return SimpleNamespace(generation=SimpleNamespace(value=2), file_count=2)

                def diff(self, _sp_id: str, *, consumer: str) -> object:
                    _ = consumer
                    return SimpleNamespace(added=("pkg/new.py",), modified=(), deleted=())

            class _FakeCtx:
                vfs = SimpleNamespace(exists=lambda _u: True)
                spaces = _FakeSpaces()

                def call(self, ref: object, req: ast_sdk.SyncInput) -> TaskOutcome[ast_sdk.SyncOutput]:
                    dispatched.append((ref, req))
                    return TaskOutcome(ok=False, error=ErrorDetail(sim_err_code, f"simulated {sim_err_code.value}"))

            reg = GrammarRegistry(
                AstContributesSpec(spaces=("project/source",), languages={"python": LanguageSpec(extensions=(".py",), grammar="tree_sitter_python")})
            )
            store = _MemStore(lambda: None)  # type: ignore[arg-type, return-value]
            svc = AstService(store, reg, None)  # type: ignore[arg-type]
            q_deg = svc.query_nodes(_FakeCtx(), ast_sdk.QueryNodesInput(query="existing_fn"), AstConfig())  # type: ignore[arg-type]
            self.assertEqual(len(dispatched), 1)
            self.assertIs(dispatched[0][0], AST_CATCH_UP_SYNC_REF)
            self.assertTrue(q_deg.is_stale)
            self.assertEqual([n.name for n in q_deg.nodes], ["existing_fn"])

            sim_err_code = ErrorCode.TASK_CANCELLED
            with self.assertRaises(YscbError) as cm_cancel:
                ensure_snapshot_ready(_FakeCtx(), store, reg, AstConfig(), (), force_sync=False)  # type: ignore[arg-type]
            self.assertEqual(cm_cancel.exception.detail.code, ErrorCode.TASK_CANCELLED)
        finally:
            conn.close()

        _configure_test_ast_space(self.sandbox.yscb_root)
        pkg_dir = self.sandbox.project_dir / "conc"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "base.py").write_text("def base_sym() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            (pkg_dir / "added_a.py").write_text("def conc_alpha() -> int:\n    return 10\n", encoding="utf-8", newline="\n")
            (pkg_dir / "added_b.py").write_text("def conc_beta() -> int:\n    return 20\n", encoding="utf-8", newline="\n")
            self.assertTrue(cli.call("core.space.scan", {"space_id": "project/source", "force": True}).ok)
            self.assertTrue(cli.call("core.daemon.start", {}).ok)
            try:
                barrier = threading.Barrier(4)

                def _worker(query: str, force: bool) -> object:
                    with self.client() as w_cli:
                        barrier.wait(timeout=15.0)
                        return w_cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(query=query, sync=force))

                with ThreadPoolExecutor(max_workers=4) as pool:
                    futs = [
                        pool.submit(_worker, "conc_alpha", False),
                        pool.submit(_worker, "conc_beta", False),
                        pool.submit(_worker, "conc_alpha", True),
                        pool.submit(_worker, "conc_beta", True),
                    ]
                    outcomes = [f.result(timeout=45.0) for f in futs]
                for out in outcomes:
                    val = assert_outcome_ok(self, out)  # type: ignore[arg-type]
                    self.assertFalse(val.is_stale)
                    self.assertEqual(val.total_matched, 1)
            finally:
                cli.call("core.daemon.stop", {})

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_non_code_markdown_fast_relink_and_status_cache_parity(self) -> None:
        _configure_test_ast_space(self.sandbox.yscb_root)
        docs_dir = self.sandbox.project_dir / "docs"
        src_dir = self.sandbox.project_dir / "src"
        docs_dir.mkdir(parents=True, exist_ok=True)
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "alpha.py").write_text("def greet() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        (docs_dir / "guide.md").write_text("# Guide\n\nSee [Spec](./spec.md#Overview).\n", encoding="utf-8", newline="\n")
        (docs_dir / "spec.md").write_text("# Spec\n\n## Overview\n\nInitial.\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertEqual(s0.relink_mode, "rebuild")

            (docs_dir / "spec.md").write_text("# Spec\n\n## Overview\n\n## Details\n\nAdded.\n", encoding="utf-8", newline="\n")
            s1 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s1.relink_mode, "contract_relink")
            self.assertEqual(s1.parsed_files, 1)
            self.assertLessEqual(s1.rewritten_edge_files, 2)

            st_fast = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual((st_fast.total_files, st_fast.total_symbols, st_fast.total_edges), (s0.parsed_files, s1.total_symbols, s1.total_edges))

            q_inc = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(include_markup=True)))
            tr_inc = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_TRAVERSE_EDGES_REF, ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT)),
            )
            s_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            q_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(include_markup=True)))
            tr_reb = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_TRAVERSE_EDGES_REF, ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT)),
            )
            self.assertEqual([n.id for n in q_inc.nodes], [n.id for n in q_reb.nodes])
            self.assertEqual(
                [(e.source_id, e.target_expr, e.status, e.resolved_target_ids) for e in tr_inc.edges],
                [(e.source_id, e.target_expr, e.status, e.resolved_target_ids) for e in tr_reb.edges],
            )
            self.assertEqual((s1.total_symbols, s1.total_edges), (s_reb.total_symbols, s_reb.total_edges))

            (docs_dir / "spec.md").unlink()
            s2 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertEqual(s2.deleted_files, 1)
            tr_del = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_TRAVERSE_EDGES_REF, ast_sdk.TraverseEdgesInput(seeds=("docs/guide.md",), direction=ast_sdk.TraverseDirection.OUT)),
            )
            self.assertTrue(all(e.status != ResolutionStatus.RESOLVED for e in tr_del.edges))
            st_after = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertEqual(st_after.total_files, s0.parsed_files - 1)

    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_union_space_clean_and_sync_owned_space_parity(self) -> None:
        self.assertEqual(expand_union_target_spaces(("/module_source",), ("project/module_source", "project/docs")), ("project/module_source",))
        self.assertEqual(expand_union_target_spaces(("/module_source",), ("/module_source", "project/module_source")), ("/module_source",))
        self.assertEqual(expand_union_target_spaces(("/adhoc",), ("project/module_source",)), ("/adhoc",))
        self.assertTrue(space_key_matches_targets("project/module_source", ("/module_source",)))
        self.assertFalse(space_key_matches_targets("project/other_module_source", ("/module_source",)))

        _configure_test_ast_space(self.sandbox.yscb_root)
        src_dir = self.sandbox.project_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "union_mod.py").write_text("class UnionCheck:\n    def ping(self) -> int:\n        return 42\n", encoding="utf-8", newline="\n")

        with self.client() as cli:
            s0 = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(rebuild=True)))
            self.assertGreaterEqual(s0.parsed_files, 1)
            cl = assert_outcome_ok(
                self,
                cli.call(ast_sdk.AST_CLEAN_REF, ast_sdk.CleanInput(spaces=("/source",)), force_cold=True, approval_scope=frozenset({TaskId("ast.clean")})),
            )
            self.assertEqual(cl.purged_spaces, ("/source",))
            st_clean = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            self.assertTrue(st_clean.is_stale)

            s_rec = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput()))
            self.assertNotEqual(s_rec.relink_mode, "noop")
            self.assertGreaterEqual(s_rec.parsed_files, 1)

            s_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_SYNC_REF, ast_sdk.SyncInput(spaces=("/source",), rebuild=True)))
            self.assertIn("project/source", s_reb.scanned_spaces)
            st_reb = assert_outcome_ok(self, cli.call(ast_sdk.AST_STATUS_REF, ast_sdk.StatusInput()))
            src_stat_reb = next((s for s in st_reb.spaces if s.space_id == "project/source"), None)
            self.assertIsNotNone(src_stat_reb)
            assert src_stat_reb is not None
            self.assertGreaterEqual(src_stat_reb.symbol_count, 2)

            q_exact = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(spaces=("project/source",), names=("UnionCheck", ""))))
            self.assertEqual([n.name for n in q_exact.nodes], ["UnionCheck"])
            many_names = tuple(f"NoSuchSym_{i:04d}" for i in range(520)) + ("UnionCheck",)
            q_chunked = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(spaces=("project/source",), names=many_names)))
            self.assertEqual([n.name for n in q_chunked.nodes], ["UnionCheck"])
            many_files = tuple(f"src/no_such_{i:04d}.py" for i in range(520)) + ("src/union_mod.py",)
            q_both = assert_outcome_ok(self, cli.call(ast_sdk.AST_QUERY_NODES_REF, ast_sdk.QueryNodesInput(files=many_files, names=many_names)))
            self.assertEqual([n.name for n in q_both.nodes], ["UnionCheck"])
