"""Two-phase mathematically equivalent incremental sync engine for L1 SQLite WAL symbol graph."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath
import time
from typing import Literal

from core.surface.sdk import ErrorCode, SpaceDiffBatch, TaskContext, YscbError

from .grammar_registry import GrammarRegistry, normalize_space_ids
from .l0_service import L0Service
from .link_types import LinkFileRecord
from .linker import run_body_only_link, run_full_4pass_link
from .models import (
    AST_INDEX_UPDATED_EVENT,
    AstConfig,
    AstIndexUpdatedPayload,
    FileParseItem,
    FileSymbolGraph,
    ParseFilesInput,
    SpaceIndexStats,
    SyncInput,
    SyncOutput,
)
from .store import AstStore, graph_to_link_record

_CONSUMER_ID: str = "ast"


def _is_indexed_path(rel_path: str, allowed_exts: frozenset[str]) -> bool:
    ext = PurePosixPath(rel_path.replace("\\", "/")).suffix.lower()
    return bool(ext) and ext in allowed_exts


def _space_watermark_key(space_id: str) -> str:
    return f"space_gen:{space_id}"


def _read_space_dirty_counts(
    ctx: TaskContext,
    registry: GrammarRegistry,
    target_spaces: Sequence[str],
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Lock-free probe of (space_gen, pending_dirty_ast_files, space_file_count) per space."""
    allowed_exts = registry.indexed_extensions()
    space_gens: dict[str, int] = {}
    dirty_counts: dict[str, int] = {}
    space_files: dict[str, int] = {}
    for sp_id in target_spaces:
        try:
            st = ctx.spaces.status(sp_id)
            space_gens[sp_id] = int(st.generation.value)
            space_files[sp_id] = int(st.file_count)
            diff = ctx.spaces.diff(sp_id, consumer=_CONSUMER_ID)
            changed: set[str] = set()
            for entry in (*diff.added, *diff.modified, *diff.deleted):
                rel = str(entry).replace("\\", "/")
                if _is_indexed_path(rel, allowed_exts):
                    changed.add(rel)
            dirty_counts[sp_id] = len(changed)
        except YscbError:
            space_gens[sp_id] = 0
            dirty_counts[sp_id] = 0
            space_files[sp_id] = 0
    return (space_gens, dirty_counts, space_files)


def collect_status_stats(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    target_spaces: Sequence[str],
) -> tuple[int, bool, bool, int, int, int, tuple[SpaceIndexStats, ...]]:
    """Lock-free O(1) snapshot of AST generation, counts, and per-space watermarks."""
    space_gens, dirty_counts, _sf = _read_space_dirty_counts(ctx, registry, target_spaces)
    db_on_disk = store.db_exists(ctx.vfs)
    if not db_on_disk:
        stats = tuple(
            SpaceIndexStats(
                space_id=sp_id,
                space_generation=space_gens.get(sp_id, 0),
                indexed_space_generation=0,
                pending_dirty_files=dirty_counts.get(sp_id, 0),
                file_count=0,
                symbol_count=0,
            )
            for sp_id in target_spaces
        )
        return (0, False, True, 0, 0, 0, stats)

    db = store.get_or_open()
    with db.read_snapshot() as reader:
        ast_gen = int(reader.committed_gen().value)
        watermarks = reader.list_watermarks()
        f_row = reader.query_one("SELECT COUNT(*) FROM files")
        s_row = reader.query_one("SELECT COUNT(*) FROM symbols")
        e_row = reader.query_one("SELECT COUNT(*) FROM edges")
        total_files = int(f_row[0]) if f_row is not None else 0
        total_symbols = int(s_row[0]) if s_row is not None else 0
        total_edges = int(e_row[0]) if e_row is not None else 0

        f_by_sp = {str(r[0]): int(r[1]) for r in reader.query_all("SELECT space_key, COUNT(*) FROM files GROUP BY space_key")}
        s_by_sp = {
            str(r[0]): int(r[1])
            for r in reader.query_all(
                "SELECT f.space_key, COUNT(s.symbol_id) FROM files f LEFT JOIN symbols s ON s.file_path = f.file_path GROUP BY f.space_key"
            )
        }
    stats_list: list[SpaceIndexStats] = []
    any_stale = ast_gen == 0
    for sp_id in target_spaces:
        idx_gen = int(watermarks.get(_space_watermark_key(sp_id), "0"))
        sp_gen = space_gens.get(sp_id, 0)
        dirty_n = dirty_counts.get(sp_id, 0)
        if dirty_n > 0 or idx_gen < sp_gen:
            any_stale = True
        stats_list.append(
            SpaceIndexStats(
                space_id=sp_id,
                space_generation=sp_gen,
                indexed_space_generation=idx_gen,
                pending_dirty_files=dirty_n,
                file_count=f_by_sp.get(sp_id, 0),
                symbol_count=s_by_sp.get(sp_id, 0),
            )
        )
    return (ast_gen, True, any_stale, total_files, total_symbols, total_edges, tuple(stats_list))


def _parse_dirty_files(
    ctx: TaskContext,
    l0: L0Service,
    cfg: AstConfig,
    dirty_targets: list[tuple[str, str, str]],
) -> dict[str, tuple[str, FileSymbolGraph]]:
    """Parse dirty files in max_batch_size chunks via L0Service, returning path -> (space_id, graph)."""
    parsed_map: dict[str, tuple[str, FileSymbolGraph]] = {}
    batch_sz = max(1, cfg.max_batch_size)
    for start in range(0, len(dirty_targets), batch_sz):
        chunk = dirty_targets[start : start + batch_sz]
        items: list[FileParseItem] = []
        space_by_path: dict[str, str] = {}
        for sp_id, rel_path, uri_str in chunk:
            space_by_path[rel_path] = sp_id
            try:
                raw_text = ctx.vfs.read_bytes(uri_str).decode("utf-8", errors="replace")
            except YscbError:
                continue
            items.append(FileParseItem(target=rel_path, inline_content=raw_text))
        if not items:
            continue
        out = l0.parse_files(ctx, ParseFilesInput(items=tuple(items), include_parts=False), cfg)
        for g in out.graphs:
            sp = space_by_path.get(g.file_path, chunk[0][0])
            parsed_map[g.file_path] = (sp, g)
    return parsed_map


def sync_index(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    l0: L0Service,
    cfg: AstConfig,
    req: SyncInput,
) -> SyncOutput:
    """Execute mathematically equivalent two-phase incremental sync or full rebuild under ast:db lock."""
    t0 = time.monotonic()
    target_spaces = normalize_space_ids(req.spaces, fallback=registry.spaces or cfg.default_spaces)
    allowed_exts = registry.indexed_extensions()
    db = store.get_or_open()

    with db.read_snapshot() as r_init:
        cur_gen = int(r_init.committed_gen().value)
        cur_wms = r_init.list_watermarks()
    is_cold_db = cur_gen == 0 or not cur_wms
    full_rebuild = req.rebuild or is_cold_db

    # Ensure SpaceScanner has fresh state for target spaces (skip scan on foreign read-only spaces)
    for sp_id in target_spaces:
        try:
            ctx.spaces.scan(sp_id)
        except YscbError as exc:
            if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                continue
            raise

    ack_batches: list[SpaceDiffBatch] = []
    added_set: set[str] = set()
    modified_set: set[str] = set()
    deleted_set: set[str] = set()
    dirty_targets: list[tuple[str, str, str]] = []
    space_to_gen: dict[str, int] = {}

    if full_rebuild:
        for sp_id in target_spaces:
            try:
                batch = ctx.spaces.diff(sp_id, consumer=_CONSUMER_ID)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                    continue
                raise
            ack_batches.append(batch)
            space_to_gen[sp_id] = int(batch.to_gen.value)
            for entry in ctx.spaces.list_files(sp_id):
                rel = str(entry.rel_path).replace("\\", "/")
                if _is_indexed_path(rel, allowed_exts):
                    added_set.add(rel)
                    uri = str(ctx.spaces.resolve_uri(sp_id, entry.rel_path))
                    dirty_targets.append((sp_id, rel, uri))
    else:
        for sp_id in target_spaces:
            try:
                batch = ctx.spaces.diff(sp_id, consumer=_CONSUMER_ID)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                    continue
                raise
            ack_batches.append(batch)
            space_to_gen[sp_id] = int(batch.to_gen.value)
            for p in batch.added:
                rel = str(p).replace("\\", "/")
                if _is_indexed_path(rel, allowed_exts):
                    added_set.add(rel)
                    dirty_targets.append((sp_id, rel, str(ctx.spaces.resolve_uri(sp_id, p))))
            for p in batch.modified:
                rel = str(p).replace("\\", "/")
                if _is_indexed_path(rel, allowed_exts) and rel not in added_set:
                    modified_set.add(rel)
                    dirty_targets.append((sp_id, rel, str(ctx.spaces.resolve_uri(sp_id, p))))
            for p in batch.deleted:
                rel = str(p).replace("\\", "/")
                if _is_indexed_path(rel, allowed_exts):
                    deleted_set.add(rel)

    if not full_rebuild and not added_set and not modified_set and not deleted_set:
        for b in ack_batches:
            ctx.spaces.ack_cursor(b, consumer=_CONSUMER_ID)
        with db.read_snapshot() as r_noop:
            gen_now = int(r_noop.committed_gen().value)
            s_row = r_noop.query_one("SELECT COUNT(*) FROM symbols")
            e_row = r_noop.query_one("SELECT COUNT(*) FROM edges")
        return SyncOutput(
            ast_generation=gen_now,
            relink_mode="noop",
            parsed_files=0,
            deleted_files=0,
            rewritten_edge_files=0,
            total_symbols=int(s_row[0]) if s_row is not None else 0,
            total_edges=int(e_row[0]) if e_row is not None else 0,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 3),
        )

    parsed_map = _parse_dirty_files(ctx, l0, cfg, dirty_targets)
    relink_mode: Literal["noop", "body_only", "contract_relink", "rebuild"] = "rebuild" if full_rebuild else "contract_relink"
    rewritten_edge_files = 0

    with db.write_transaction(cancel_token=ctx.cancel_token) as tx:
        old_hashes = store.load_file_hashes(tx)
        if full_rebuild:
            if req.spaces:
                store.purge_spaces(tx, target_spaces)
            else:
                tx.execute("DELETE FROM files")
            prev_fps: dict[str, str] = {}
            all_records: dict[str, LinkFileRecord] = {}
        else:
            all_records, prev_fps = store.load_link_projections(tx)
            if deleted_set:
                store.delete_files(tx, sorted(deleted_set))
                for dp in deleted_set:
                    all_records.pop(dp, None)

        # Determine body_only vs contract_relink
        if not full_rebuild and not added_set and not deleted_set and parsed_map:
            decl_unchanged = all(
                (fp in old_hashes and old_hashes[fp][2] == g.decl_sig_hash)
                for fp, (_sp, g) in parsed_map.items()
            )
            if decl_unchanged:
                relink_mode = "body_only"

        next_gen_preview = int(tx.current_gen.value) + 1
        for fp in sorted(parsed_map.keys()):
            sp_key, graph = parsed_map[fp]
            reg_lang = registry.get_language_by_id(graph.language)
            is_code = reg_lang.spec.is_code_domain if reg_lang is not None else True
            part_mod = reg_lang.spec.symbol_folding.partial_modifier if reg_lang is not None else ""
            store.upsert_file_and_symbols(tx, sp_key, graph, is_code, part_mod, next_gen_preview)
            all_records[fp] = graph_to_link_record(graph, sp_key, is_code, part_mod)

        if relink_mode == "body_only":
            existing_bindings = store.load_import_bindings_map(tx)
            dirty_edges = run_body_only_link(frozenset(parsed_map.keys()), all_records, existing_bindings, registry)
            rewritten_edge_files = store.write_edges_diff(tx, dirty_edges, prev_fps, force_files=frozenset(parsed_map.keys()))
        else:
            outcome = run_full_4pass_link(all_records, registry)
            store.write_folded_and_bindings(tx, outcome.folded_groups, outcome.import_bindings)
            rewritten_edge_files = store.write_edges_diff(
                tx, outcome.edges_by_file, prev_fps, force_files=frozenset(parsed_map.keys()) if full_rebuild else frozenset()
            )

        for sp_id, g_val in space_to_gen.items():
            tx.set_watermark(_space_watermark_key(sp_id), str(g_val))
        new_gen = int(tx.mark_generation_bumped().value)
        s_row = tx.query_one("SELECT COUNT(*) FROM symbols")
        e_row = tx.query_one("SELECT COUNT(*) FROM edges")
        total_syms = int(s_row[0]) if s_row is not None else 0
        total_edges = int(e_row[0]) if e_row is not None else 0

    for b in ack_batches:
        ctx.spaces.ack_cursor(b, consumer=_CONSUMER_ID)

    ctx.emit(
        AST_INDEX_UPDATED_EVENT,
        AstIndexUpdatedPayload(
            action="rebuilt" if full_rebuild else "synced",
            ast_generation=new_gen,
            space_generations=space_to_gen,
            updated_files=tuple(sorted(parsed_map.keys())),
            deleted_files=tuple(sorted(deleted_set)),
        ),
    )
    return SyncOutput(
        ast_generation=new_gen,
        relink_mode=relink_mode,
        parsed_files=len(parsed_map),
        deleted_files=len(deleted_set),
        rewritten_edge_files=rewritten_edge_files,
        total_symbols=total_syms,
        total_edges=total_edges,
        elapsed_ms=round((time.monotonic() - t0) * 1000.0, 3),
    )
