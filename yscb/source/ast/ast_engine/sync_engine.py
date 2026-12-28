"""Two-phase mathematically equivalent incremental sync engine for L1 SQLite WAL symbol graph."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
from pathlib import PurePosixPath
import time
from typing import Literal, Optional

from core.surface.sdk import ErrorCode, ProgressEvent, SpaceDiffBatch, TaskContext, YscbError
from core.surface.sdk.advanced import WriteTransaction

from .grammar_registry import GrammarRegistry, normalize_space_ids
from ._prof import get_ctx_profiler, prof_scope
from .l0_service import L0Service
from .link_types import LinkFileRecord, LinkOutcome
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
from .store import AstStore, build_space_key_match, expand_union_target_spaces, graph_to_link_record

_CONSUMER_ID: str = "ast"
_META_CONFIG_HASH_KEY: str = "ast_config_hash"
_PARSE_PROGRESS_STEP: int = 64
_NON_CODE_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})
_NON_CODE_FAST_MAX_SYM_KEYS: int = 512
_NON_CODE_FAST_MAX_REFERRERS: int = 128


def _collect_graph_symbol_sigs(graph: FileSymbolGraph) -> set[tuple[str, str, str, str]]:
    """Collect (symbol_id, name, fqn, kind) for all non-file SymbolNodes in a parsed graph."""
    out: set[tuple[str, str, str, str]] = set()
    stack = list(graph.root_nodes)
    while stack:
        nd = stack.pop()
        if nd.kind != "file":
            out.add((nd.id, nd.name, nd.fqn, nd.kind))
        if nd.children:
            stack.extend(nd.children)
    return out


def _expand_changed_symbol_lookup_keys(
    changed_sigs: set[tuple[str, str, str, str]],
) -> tuple[set[str], set[str]]:
    """Expand changed symbol (name, fqn) into exact normalized & SQL lookup keys matching _WorkspaceIndex Tier 4."""
    exact_norm: set[str] = set()
    for _sid, name, fqn, _kind in changed_sigs:
        if name:
            exact_norm.add(name)
        if fqn:
            exact_norm.add(fqn)
            norm_fqn = fqn.replace("::", ".") if "::" in fqn else fqn
            exact_norm.add(norm_fqn)
            d_pos = norm_fqn.find(".")
            while d_pos >= 0:
                dsuf = norm_fqn[d_pos + 1 :]
                if dsuf:
                    exact_norm.add(dsuf)
                d_pos = norm_fqn.find(".", d_pos + 1)
            c_pos = fqn.find("::")
            while c_pos >= 0:
                csuf = fqn[c_pos + 2 :]
                if csuf:
                    exact_norm.add(csuf)
                c_pos = fqn.find("::", c_pos + 2)
    sql_keys = set(exact_norm)
    for k in exact_norm:
        if "." in k:
            sql_keys.add(k.replace(".", "::"))
    return (exact_norm, sql_keys)


def compute_ast_config_hash(
    registry: GrammarRegistry,
    configured_spaces: Sequence[str],
) -> str:
    """Compute deterministic config hash over spaces, languages, grammars, and post_parse_tasks."""
    lang_entries = [
        {
            "id": r.lang_id,
            "extensions": list(r.spec.extensions),
            "is_code_domain": r.spec.is_code_domain,
            "spaces": sorted(normalize_space_ids(r.spec.spaces, fallback=())),
            "grammar": r.spec.grammar,
            "grammar_by_extension": dict(sorted(r.spec.grammar_by_extension.items())),
            "query_files": [str(u) for u in r.spec.query_files],
            "inline": (
                None
                if r.spec.inline is None
                else {
                    "grammar": r.spec.inline.grammar,
                    "query_files": [str(u) for u in r.spec.inline.query_files],
                }
            ),
            "visibility_rules": {
                "default_top_level": r.spec.visibility_rules.default_top_level,
                "default_by_parent_kind": dict(sorted(r.spec.visibility_rules.default_by_parent_kind.items())),
                "sibling_access_node": r.spec.visibility_rules.sibling_access_node,
                "prefix_rules": dict(sorted(r.spec.visibility_rules.prefix_rules.items())),
                "preserve_dunder_public": r.spec.visibility_rules.preserve_dunder_public,
            },
            "scope_rules": {
                "separator": r.spec.scope_rules.separator,
                "out_of_line_qualified_defs": r.spec.scope_rules.out_of_line_qualified_defs,
                "eof_container_nodes": list(r.spec.scope_rules.eof_container_nodes),
            },
            "receiver_aliases": {
                "self_aliases": list(r.spec.receiver_aliases.self_aliases),
                "super_aliases": list(r.spec.receiver_aliases.super_aliases),
            },
            "parser_task": r.spec.parser_task.value if r.spec.parser_task is not None else "",
            "post_parse_tasks": [t.value for t in r.spec.post_parse_tasks],
            "barrel_filenames": list(r.spec.barrel_filenames),
            "partial_modifier": r.spec.symbol_folding.partial_modifier,
            "header_extensions": list(r.spec.symbol_folding.header_extensions),
            "impl_extensions": list(r.spec.symbol_folding.impl_extensions),
        }
        for r in registry.all_languages()
    ]
    payload = json.dumps(
        {"spaces": sorted(normalize_space_ids(configured_spaces, fallback=())), "languages": lang_entries},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _is_indexed_path(rel_path: str, allowed_exts: frozenset[str]) -> bool:
    ext = PurePosixPath(rel_path.replace("\\", "/")).suffix.lower()
    return bool(ext) and ext in allowed_exts


def _space_watermark_key(space_id: str) -> str:
    return f"space_gen:{space_id}"


def _read_space_dirty_counts(
    ctx: TaskContext,
    registry: GrammarRegistry,
    target_spaces: Sequence[str],
    *,
    indexed_watermarks: Optional[Mapping[str, int]] = None,
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Lock-free probe of (space_gen, pending_dirty_ast_files, space_file_count) per space."""
    allowed_exts = registry.indexed_extensions()
    space_gens: dict[str, int] = {}
    dirty_counts: dict[str, int] = {}
    space_files: dict[str, int] = {}
    for sp_id in target_spaces:
        try:
            st = ctx.spaces.status(sp_id)
            sp_gen = int(st.generation.value)
            space_gens[sp_id] = sp_gen
            space_files[sp_id] = int(st.file_count)
            if indexed_watermarks is not None and sp_gen > 0 and indexed_watermarks.get(sp_id, 0) == sp_gen:
                dirty_counts[sp_id] = 0
                continue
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
    db_on_disk = store.db_exists(ctx.vfs)
    if not db_on_disk:
        space_gens, dirty_counts, _sf = _read_space_dirty_counts(ctx, registry, target_spaces)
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
        return (0, False, bool(target_spaces), 0, 0, 0, stats)

    db = store.get_or_open()
    with db.read_snapshot() as reader:
        ast_gen = int(reader.committed_gen().value)
        watermarks = reader.list_watermarks()
        stored_cfg_hash = store.get_meta(reader, _META_CONFIG_HASH_KEY)
        cached_stats = store.load_status_stats_cache(reader, ast_gen) if ast_gen > 0 else None
        f_by_sp: dict[str, int] = {}
        s_by_sp: dict[str, int] = {}

        def _populate_space_counts(sp_id: str) -> None:
            cond, sp_params = build_space_key_match((sp_id,), "fs.space_key")
            fr = reader.query_one(
                f"SELECT COUNT(DISTINCT fs.file_path) FROM file_spaces fs WHERE {cond}",
                sp_params,
            )
            sr = reader.query_one(
                "SELECT COUNT(DISTINCT s.symbol_id) FROM file_spaces fs "
                "JOIN symbols s ON s.file_path = fs.file_path AND s.kind != 'file' "
                f"WHERE {cond}",
                sp_params,
            )
            f_by_sp[sp_id] = int(fr[0]) if fr is not None else 0
            s_by_sp[sp_id] = int(sr[0]) if sr is not None else 0

        if cached_stats is not None:
            total_files, total_symbols, total_edges, cached_by_space = cached_stats
            for sp_id in target_spaces:
                if sp_id.startswith("/"):
                    matched_keys = [k for k in cached_by_space if k == sp_id or k.endswith(sp_id)]
                    if not matched_keys:
                        f_by_sp[sp_id] = 0
                        s_by_sp[sp_id] = 0
                        continue
                    if len(matched_keys) == 1:
                        f_by_sp[sp_id], s_by_sp[sp_id] = cached_by_space[matched_keys[0]]
                        continue
                else:
                    f_by_sp[sp_id], s_by_sp[sp_id] = cached_by_space.get(sp_id, (0, 0))
                    continue
                _populate_space_counts(sp_id)
        else:
            f_row = reader.query_one("SELECT COUNT(*) FROM files")
            s_row = reader.query_one("SELECT COUNT(*) FROM symbols WHERE kind != 'file'")
            e_row = reader.query_one("SELECT COUNT(*) FROM edges")
            total_files = int(f_row[0]) if f_row is not None else 0
            total_symbols = int(s_row[0]) if s_row is not None else 0
            total_edges = int(e_row[0]) if e_row is not None else 0
            for sp_id in target_spaces:
                _populate_space_counts(sp_id)

    cur_cfg_hash = compute_ast_config_hash(registry, registry.spaces or target_spaces)
    cfg_matches = stored_cfg_hash is None or stored_cfg_hash == cur_cfg_hash
    indexed_gens: Optional[dict[str, int]] = (
        {sp_id: int(watermarks.get(_space_watermark_key(sp_id), "0")) for sp_id in target_spaces}
        if (ast_gen > 0 and cfg_matches)
        else None
    )
    space_gens, dirty_counts, _sf = _read_space_dirty_counts(
        ctx, registry, target_spaces, indexed_watermarks=indexed_gens
    )
    stats_list: list[SpaceIndexStats] = []
    any_stale = bool(target_spaces) and (
        (ast_gen == 0) or (stored_cfg_hash is not None and stored_cfg_hash != cur_cfg_hash)
    )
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
    *,
    report_progress: Optional[Callable[[ProgressEvent], None]] = None,
) -> tuple[dict[str, tuple[tuple[str, ...], FileSymbolGraph]], dict[str, set[str]]]:
    """Parse deduplicated dirty files via L0Service, reporting vanished unreadable files as deleted."""
    spaces_by_path: dict[str, list[str]] = {}
    uri_by_path: dict[str, str] = {}
    ordered_paths: list[str] = []
    for sp_id, rel_path, uri_str in dirty_targets:
        sp_list = spaces_by_path.setdefault(rel_path, [])
        if sp_id not in sp_list:
            sp_list.append(sp_id)
        if rel_path not in uri_by_path:
            uri_by_path[rel_path] = uri_str
            ordered_paths.append(rel_path)

    parsed_map: dict[str, tuple[tuple[str, ...], FileSymbolGraph]] = {}
    vanished_by_space: dict[str, set[str]] = {}
    total_files = len(ordered_paths)
    if total_files == 0:
        return (parsed_map, vanished_by_space)
    if report_progress is not None:
        report_progress(
            ProgressEvent(
                phase="parse",
                completed=0,
                total=total_files,
                message=f"Parsing files (0/{total_files})",
            )
        )
    batch_sz = max(1, cfg.max_batch_size)
    last_reported = 0
    for start in range(0, total_files, batch_sz):
        ctx.cancel_token.raise_if_cancelled()
        chunk_paths = ordered_paths[start : start + batch_sz]
        items: list[FileParseItem] = []
        raw_bytes_map: dict[str, bytes] = {}
        for rel_path in chunk_paths:
            ctx.cancel_token.raise_if_cancelled()
            uri_str = uri_by_path[rel_path]
            try:
                raw_bytes = ctx.vfs.read_bytes(uri_str)
            except YscbError:
                try:
                    still_exists = ctx.vfs.exists(uri_str)
                except YscbError:
                    still_exists = False
                if not still_exists:
                    for sp_id in spaces_by_path[rel_path]:
                        vanished_by_space.setdefault(sp_id, set()).add(rel_path)
                continue
            raw_bytes_map[rel_path] = raw_bytes
            if isinstance(l0, L0Service):
                items.append(FileParseItem(target=rel_path))
            else:
                items.append(FileParseItem(target=rel_path, inline_content=raw_bytes.decode("utf-8", errors="replace")))
        done_after_chunk = min(start + len(chunk_paths), total_files)
        if items:
            chunk_cb: Optional[Callable[[ProgressEvent], None]] = None
            if report_progress is not None and len(items) > _PARSE_PROGRESS_STEP:
                emit_fn = report_progress

                def _forward_chunk_progress(ev: ProgressEvent, base: int = start) -> None:
                    if ev.completed <= 0 or ev.completed >= ev.total:
                        return
                    done_now = min(base + ev.completed, total_files)
                    emit_fn(
                        ProgressEvent(
                            phase="parse",
                            completed=done_now,
                            total=total_files,
                            message=f"Parsing files ({done_now}/{total_files})",
                        )
                    )

                chunk_cb = _forward_chunk_progress
            req_parse = ParseFilesInput(items=tuple(items), include_parts=False)
            if isinstance(l0, L0Service):
                out = l0.parse_files(
                    ctx,
                    req_parse,
                    cfg,
                    raw_bytes_by_target=raw_bytes_map,
                    report_progress=chunk_cb,
                )
            else:
                out = l0.parse_files(
                    ctx,
                    req_parse,
                    cfg,
                    report_progress=chunk_cb,
                )
            for g in out.graphs:
                sp_keys = tuple(spaces_by_path.get(g.file_path, ()))
                if sp_keys:
                    parsed_map[g.file_path] = (sp_keys, g)
        if report_progress is not None and (
            done_after_chunk == total_files or (done_after_chunk - last_reported) >= _PARSE_PROGRESS_STEP
        ):
            report_progress(
                ProgressEvent(
                    phase="parse",
                    completed=done_after_chunk,
                    total=total_files,
                    message=f"Parsing files ({done_after_chunk}/{total_files})",
                )
            )
            last_reported = done_after_chunk
    return (parsed_map, vanished_by_space)


def _link_and_write_dirty_edges(
    ctx: TaskContext,
    tx: WriteTransaction,
    store: AstStore,
    registry: GrammarRegistry,
    dirty_records: Mapping[str, LinkFileRecord],
    prev_fps: Mapping[str, str],
    force_files: frozenset[str],
    *,
    parsed_count: int,
    link_label: str,
    report_progress: Optional[Callable[[ProgressEvent], None]] = None,
    edge_delta_out: Optional[list[int]] = None,
) -> int:
    """Load bounded linking context for dirty records, relink edges, and persist diff."""
    with prof_scope(ctx, "Ast/LoadBodyOnlyContext"):
        ctx_files, ctx_bindings, partial_peers, pair_decls = store.load_body_only_context(tx, dirty_records)
    if report_progress is not None:
        report_progress(
            ProgressEvent(
                phase="link",
                completed=0,
                total=0,
                message=f"{link_label} ({len(dirty_records)} files)...",
            )
        )
    with prof_scope(ctx, "Ast/LinkBodyOnly"):
        dirty_edges = run_body_only_link(
            frozenset(dirty_records.keys()),
            ctx_files,
            ctx_bindings,
            registry,
            preloaded_partial_peers=partial_peers,
            preloaded_pair_decls=pair_decls,
            cancel_token=ctx.cancel_token,
        )
    if report_progress is not None:
        report_progress(
            ProgressEvent(
                phase="commit",
                completed=parsed_count,
                total=parsed_count,
                message="Persisting AST graph...",
            )
        )
    with prof_scope(ctx, "Ast/WriteEdgesDiff"):
        return store.write_edges_diff(
            tx,
            dirty_edges,
            prev_fps,
            force_files=force_files,
            edge_delta_out=edge_delta_out,
        )


def sync_index(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    l0: L0Service,
    cfg: AstConfig,
    req: SyncInput,
    *,
    skip_scan: bool = False,
    report_progress: Optional[Callable[[ProgressEvent], None]] = None,
) -> SyncOutput:
    """Execute mathematically equivalent two-phase incremental sync or full rebuild under ast:db lock."""
    t0 = time.monotonic()
    ctx.cancel_token.raise_if_cancelled()
    configured_spaces = normalize_space_ids((), fallback=registry.spaces or cfg.default_spaces)
    target_spaces = expand_union_target_spaces(
        normalize_space_ids(req.spaces, fallback=configured_spaces),
        configured_spaces,
    )
    if not target_spaces:
        cur_gen = 0
        total_syms = 0
        total_edges = 0
        if store.db_exists(ctx.vfs):
            with store.get_or_open().read_snapshot() as r_empty:
                cur_gen = int(r_empty.committed_gen().value)
                s_row = r_empty.query_one("SELECT COUNT(*) FROM symbols WHERE kind != 'file'")
                e_row = r_empty.query_one("SELECT COUNT(*) FROM edges")
                total_syms = int(s_row[0]) if s_row is not None else 0
                total_edges = int(e_row[0]) if e_row is not None else 0
        return SyncOutput(
            ast_generation=cur_gen,
            relink_mode="noop",
            parsed_files=0,
            deleted_files=0,
            rewritten_edge_files=0,
            total_symbols=total_syms,
            total_edges=total_edges,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 3),
        )
    allowed_exts = registry.indexed_extensions()
    cur_cfg_hash = compute_ast_config_hash(registry, configured_spaces)
    db = store.get_or_open()

    existing_by_space: dict[str, set[str]] = {}
    with db.read_snapshot() as r_init:
        cur_gen = int(r_init.committed_gen().value)
        cur_wms = r_init.list_watermarks()
        prev_cfg_hash = store.get_meta(r_init, _META_CONFIG_HASH_KEY)
        db_has_zero_files = r_init.query_one("SELECT 1 FROM files LIMIT 1") is None
    is_cold_db = cur_gen == 0 or not cur_wms
    config_changed = prev_cfg_hash is not None and prev_cfg_hash != cur_cfg_hash
    full_rebuild = req.rebuild or is_cold_db or config_changed
    if config_changed:
        target_spaces = configured_spaces

    # Ensure SpaceScanner has fresh state for foreground sync; skip in event-driven bg_sync to prevent causal cycles.
    if report_progress is not None:
        report_progress(
            ProgressEvent(phase="scan", completed=0, total=0, message="Scanning workspace spaces...")
        )
    with prof_scope(ctx, "Ast/SyncScanDiff"):
        scanned_spaces_list: list[str] = []
        if not skip_scan:
            for sp_id in target_spaces:
                ctx.cancel_token.raise_if_cancelled()
                try:
                    ctx.spaces.scan(sp_id)
                    scanned_spaces_list.append(sp_id)
                except YscbError as exc:
                    if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                        continue
                    raise
        scanned_spaces_tuple = tuple(dict.fromkeys(scanned_spaces_list))

        ack_batches: list[SpaceDiffBatch] = []
        added_set: set[str] = set()
        modified_set: set[str] = set()
        deleted_by_space: dict[str, set[str]] = {}
        dirty_targets: list[tuple[str, str, str]] = []
        space_to_gen: dict[str, int] = {}

        def _resolve_space_file_uri(sp_id: str, rel_path: object, abs_path: Optional[object] = None) -> str:
            if abs_path is not None:
                try:
                    return str(ctx.resolve_uri(str(abs_path)))
                except YscbError:
                    pass
            return str(ctx.spaces.resolve_uri(sp_id, rel_path))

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
                for entry in ctx.spaces.list_files(sp_id, include_hashes=False):
                    rel = str(entry.rel_path).replace("\\", "/")
                    if _is_indexed_path(rel, allowed_exts):
                        added_set.add(rel)
                        dirty_targets.append((sp_id, rel, _resolve_space_file_uri(sp_id, entry.rel_path, entry.abs_path)))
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
                abs_by_rel: dict[str, object] = {}
                if int(batch.from_gen.value) == 0:
                    if sp_id not in existing_by_space:
                        with db.read_snapshot() as r_sp:
                            rows_sp = r_sp.query_all("SELECT file_path FROM file_spaces WHERE space_key = ?", (sp_id,))
                            existing_by_space[sp_id] = {str(r[0]) for r in rows_sp}
                    present_in_space: set[str] = set()
                    for entry in ctx.spaces.list_files(sp_id, include_hashes=False):
                        rel = str(entry.rel_path).replace("\\", "/")
                        if _is_indexed_path(rel, allowed_exts):
                            present_in_space.add(rel)
                            abs_by_rel[rel] = entry.abs_path
                    ghosts = existing_by_space.get(sp_id, set()) - present_in_space
                    if ghosts:
                        deleted_by_space.setdefault(sp_id, set()).update(ghosts)
                pending_batch_rels: list[tuple[str, object]] = []
                for p in batch.added:
                    rel = str(p).replace("\\", "/")
                    if _is_indexed_path(rel, allowed_exts):
                        added_set.add(rel)
                        cached_abs = abs_by_rel.get(rel)
                        if cached_abs is not None:
                            dirty_targets.append((sp_id, rel, _resolve_space_file_uri(sp_id, p, cached_abs)))
                        else:
                            pending_batch_rels.append((rel, p))
                for p in batch.modified:
                    rel = str(p).replace("\\", "/")
                    if _is_indexed_path(rel, allowed_exts):
                        modified_set.add(rel)
                        cached_abs = abs_by_rel.get(rel)
                        if cached_abs is not None:
                            dirty_targets.append((sp_id, rel, _resolve_space_file_uri(sp_id, p, cached_abs)))
                        else:
                            pending_batch_rels.append((rel, p))
                if pending_batch_rels:
                    resolved_uris = ctx.spaces.resolve_uris(sp_id, [p for _, p in pending_batch_rels])
                    for (rel, _p), resolved_uri in zip(pending_batch_rels, resolved_uris):
                        dirty_targets.append((sp_id, rel, str(resolved_uri)))
                for p in batch.deleted:
                    rel = str(p).replace("\\", "/")
                    if _is_indexed_path(rel, allowed_exts):
                        deleted_by_space.setdefault(sp_id, set()).add(rel)

    if not full_rebuild and not added_set and not modified_set and not deleted_by_space:
        for b in ack_batches:
            if b.from_gen != b.to_gen:
                ctx.spaces.ack_cursor(b, consumer=_CONSUMER_ID)
        lagging_wms: list[tuple[str, str]] = []
        with db.read_snapshot() as r_noop:
            gen_now = int(r_noop.committed_gen().value)
            cur_wms_noop = r_noop.list_watermarks()
            for sp_id, g_val in space_to_gen.items():
                wm_key = _space_watermark_key(sp_id)
                if cur_wms_noop.get(wm_key) != str(g_val):
                    lagging_wms.append((wm_key, str(g_val)))
            cached = (
                store.load_status_stats_cache(r_noop, gen_now)
                if gen_now > 0 and isinstance(store, AstStore)
                else None
            )
            if cached is not None:
                _tf, total_syms_noop, total_edges_noop, _by_sp = cached
            else:
                s_row = r_noop.query_one("SELECT COUNT(*) FROM symbols WHERE kind != 'file'")
                e_row = r_noop.query_one("SELECT COUNT(*) FROM edges")
                total_syms_noop = int(str(s_row[0])) if s_row is not None else 0
                total_edges_noop = int(str(e_row[0])) if e_row is not None else 0
        if lagging_wms:
            with db.write_transaction() as tx_wm:
                for wm_key, wm_val in lagging_wms:
                    tx_wm.set_watermark(wm_key, wm_val)
        return SyncOutput(
            ast_generation=gen_now, relink_mode="noop", parsed_files=0, deleted_files=0,
            rewritten_edge_files=0,
            total_symbols=total_syms_noop,
            total_edges=total_edges_noop,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 3),
            scanned_spaces=scanned_spaces_tuple,
        )

    with prof_scope(ctx, "Ast/ParseDirtyFiles"):
        parsed_map, vanished_by_space = _parse_dirty_files(
            ctx,
            l0,
            cfg,
            dirty_targets,
            report_progress=report_progress,
        )
    for sp_id, vanished_paths in vanished_by_space.items():
        deleted_by_space.setdefault(sp_id, set()).update(vanished_paths)

    relink_mode: Literal["noop", "body_only", "contract_relink", "rebuild"] = "rebuild" if full_rebuild else "contract_relink"
    rewritten_edge_files = 0
    actually_deleted: set[str] = set()

    # For full-DB rebuilds, run the CPU-bound 4-pass linker BEFORE acquiring the exclusive SQLite WriteTx.
    prelinked_full_rebuild = full_rebuild and (db_has_zero_files or config_changed or not req.spaces)
    precomputed_records: dict[str, LinkFileRecord] = {}
    precomputed_meta: dict[str, tuple[tuple[str, ...], FileSymbolGraph, bool, str]] = {}
    precomputed_outcome: Optional[LinkOutcome] = None
    if prelinked_full_rebuild:
        for fp in sorted(parsed_map.keys()):
            sp_keys, graph = parsed_map[fp]
            reg_lang = registry.get_language_by_id(graph.language)
            is_code = reg_lang.spec.is_code_domain if reg_lang is not None else True
            part_mod = reg_lang.spec.symbol_folding.partial_modifier if reg_lang is not None else ""
            precomputed_meta[fp] = (sp_keys, graph, is_code, part_mod)
            precomputed_records[fp] = graph_to_link_record(graph, sp_keys[0], is_code, part_mod)
        if report_progress is not None:
            report_progress(
                ProgressEvent(
                    phase="link",
                    completed=0,
                    total=0,
                    message=f"Linking cross-file symbols ({len(precomputed_records)} files)...",
                )
            )
        precomputed_outcome = run_full_4pass_link(
            precomputed_records,
            registry,
            cancel_token=ctx.cancel_token,
            profiler=get_ctx_profiler(ctx),
        )

    with db.write_transaction(cancel_token=ctx.cancel_token) as tx:
        next_gen_preview = int(tx.current_gen.value) + 1
        if not full_rebuild and not added_set and not deleted_by_space and parsed_map:
            old_decl_hashes = store.load_file_decl_hashes(tx, sorted(parsed_map.keys()))
            if all(old_decl_hashes.get(fp) == g.decl_sig_hash for fp, (_sps, g) in parsed_map.items()):
                relink_mode = "body_only"

        body_stats_out: list[tuple[tuple[str, ...], int, bool]] = []
        body_edge_deltas: list[int] = []
        if relink_mode == "body_only":
            dirty_records: dict[str, LinkFileRecord] = {}
            for fp in sorted(parsed_map.keys()):
                sp_keys, graph = parsed_map[fp]
                reg_lang = registry.get_language_by_id(graph.language)
                is_code = reg_lang.spec.is_code_domain if reg_lang is not None else True
                part_mod = reg_lang.spec.symbol_folding.partial_modifier if reg_lang is not None else ""
                store.upsert_file_and_symbols(
                    tx, sp_keys[0], graph, is_code, part_mod, next_gen_preview,
                    space_keys=sp_keys, preserve_folded=True, stats_out=body_stats_out,
                )
                dirty_records[fp] = graph_to_link_record(graph, sp_keys[0], is_code, part_mod)
            rewritten_edge_files = _link_and_write_dirty_edges(
                ctx,
                tx,
                store,
                registry,
                dirty_records,
                {},
                frozenset(dirty_records.keys()),
                parsed_count=len(parsed_map),
                link_label="Linking cross-file symbols",
                report_progress=report_progress,
                edge_delta_out=body_edge_deltas,
            )
        else:
            all_deleted_paths = sorted({fp for paths in deleted_by_space.values() for fp in paths})
            touched_non_code = sorted(set(parsed_map.keys()) | set(all_deleted_paths))
            all_parsed_non_code = all(
                (reg_lang := registry.get_language_by_id(g.language)) is not None
                and not reg_lang.spec.is_code_domain
                and not g.imports
                for _sps, g in parsed_map.values()
            )
            use_non_code_fast = (
                not full_rebuild
                and bool(touched_non_code)
                and all_parsed_non_code
                and store.is_pure_non_code_delta(tx, touched_non_code)
            )
            affected_referrers: tuple[str, ...] = ()
            if use_non_code_fast:
                old_sym_sigs = store.load_symbol_sigs_for_files(tx, touched_non_code)
                new_sym_sigs: set[tuple[str, str, str, str]] = set()
                for _sps, graph in parsed_map.values():
                    new_sym_sigs.update(_collect_graph_symbol_sigs(graph))
                changed_sigs = old_sym_sigs ^ new_sym_sigs
                if any(kind in _NON_CODE_TYPE_KINDS for _sid, _nm, _fqn, kind in changed_sigs):
                    use_non_code_fast = False
                else:
                    exact_norm_keys, sql_exact_keys = _expand_changed_symbol_lookup_keys(changed_sigs)
                    if len(sql_exact_keys) > _NON_CODE_FAST_MAX_SYM_KEYS:
                        use_non_code_fast = False
                    else:
                        affected_referrers = store.find_non_code_affected_referrers(
                            tx,
                            touched_non_code,
                            exclude_files=frozenset(parsed_map.keys()),
                            include_resolved_by_name=bool(added_set or all_deleted_paths),
                            changed_norm_keys=exact_norm_keys,
                            changed_sql_keys=sql_exact_keys,
                        )
                        if len(affected_referrers) > _NON_CODE_FAST_MAX_REFERRERS:
                            use_non_code_fast = False
            if use_non_code_fast:
                for sp_id, del_paths in sorted(deleted_by_space.items()):
                    actually_deleted.update(store.delete_files_for_space(tx, sp_id, sorted(del_paths)))
                dirty_records: dict[str, LinkFileRecord] = {}
                for fp in sorted(parsed_map.keys()):
                    sp_keys, graph = parsed_map[fp]
                    actually_deleted.discard(fp)
                    store.upsert_file_and_symbols(
                        tx, sp_keys[0], graph, False, "", next_gen_preview,
                        space_keys=sp_keys, preserve_folded=False,
                    )
                    dirty_records[fp] = graph_to_link_record(graph, sp_keys[0], False, "")
                live_referrers = [fp for fp in affected_referrers if fp not in actually_deleted]
                extra_records, extra_prev_fps = store.load_file_records_by_paths(tx, live_referrers)
                dirty_records.update(extra_records)
                if dirty_records:
                    rewritten_edge_files = _link_and_write_dirty_edges(
                        ctx,
                        tx,
                        store,
                        registry,
                        dirty_records,
                        extra_prev_fps,
                        frozenset(parsed_map.keys()),
                        parsed_count=len(parsed_map),
                        link_label="Linking non-code references",
                        report_progress=report_progress,
                    )
            elif prelinked_full_rebuild and precomputed_outcome is not None:
                tx.execute("DELETE FROM files")
                store.drop_secondary_indexes(tx)
                if report_progress is not None:
                    parsed_count = len(parsed_map)
                    report_progress(
                        ProgressEvent(
                            phase="commit",
                            completed=parsed_count,
                            total=parsed_count,
                            message="Persisting AST graph...",
                        )
                    )
                with prof_scope(ctx, "Ast/PersistSymbols"):
                    store.bulk_insert_fresh_files_and_symbols(
                        tx,
                        [precomputed_meta[fp] for fp in sorted(precomputed_meta.keys())],
                        next_gen_preview,
                    )
                with prof_scope(ctx, "Ast/PersistEdgesAndIndexes"):
                    store.write_folded_and_bindings(
                        tx, precomputed_outcome.folded_groups, precomputed_outcome.import_bindings
                    )
                    rewritten_edge_files = store.write_edges_diff(
                        tx,
                        precomputed_outcome.edges_by_file,
                        {},
                        force_files=frozenset(parsed_map.keys()),
                    )
                    store.recreate_secondary_indexes(tx)
            else:
                with prof_scope(ctx, "Ast/LoadLinkProjections"):
                    if full_rebuild:
                        if req.spaces and not config_changed:
                            actually_deleted.update(store.clean_space(tx, target_spaces))
                            all_records, prev_fps = store.load_link_projections(tx)
                        else:
                            tx.execute("DELETE FROM files")
                            all_records, prev_fps = {}, {}
                    else:
                        for sp_id, del_paths in sorted(deleted_by_space.items()):
                            actually_deleted.update(store.delete_files_for_space(tx, sp_id, sorted(del_paths)))
                        all_records, prev_fps = store.load_link_projections(tx)

                with prof_scope(ctx, "Ast/PersistSymbols"):
                    for fp in sorted(parsed_map.keys()):
                        sp_keys, graph = parsed_map[fp]
                        actually_deleted.discard(fp)
                        reg_lang = registry.get_language_by_id(graph.language)
                        is_code = reg_lang.spec.is_code_domain if reg_lang is not None else True
                        part_mod = reg_lang.spec.symbol_folding.partial_modifier if reg_lang is not None else ""
                        store.upsert_file_and_symbols(
                            tx, sp_keys[0], graph, is_code, part_mod, next_gen_preview,
                            space_keys=sp_keys, preserve_folded=False,
                        )
                        all_records[fp] = graph_to_link_record(graph, sp_keys[0], is_code, part_mod)

                if report_progress is not None:
                    report_progress(
                        ProgressEvent(
                            phase="link",
                            completed=0,
                            total=0,
                            message=f"Linking cross-file symbols ({len(all_records)} files)...",
                        )
                    )
                outcome = run_full_4pass_link(
                    all_records,
                    registry,
                    cancel_token=ctx.cancel_token,
                    profiler=get_ctx_profiler(ctx),
                )
                if report_progress is not None:
                    parsed_count = len(parsed_map)
                    report_progress(
                        ProgressEvent(
                            phase="commit",
                            completed=parsed_count,
                            total=parsed_count,
                            message="Persisting AST graph...",
                        )
                    )
                with prof_scope(ctx, "Ast/PersistEdgesAndIndexes"):
                    store.write_folded_and_bindings(tx, outcome.folded_groups, outcome.import_bindings)
                    rewritten_edge_files = store.write_edges_diff(
                        tx,
                        outcome.edges_by_file,
                        prev_fps,
                        force_files=frozenset(parsed_map.keys()) if full_rebuild else frozenset(),
                    )

        for sp_id, g_val in space_to_gen.items():
            tx.set_watermark(_space_watermark_key(sp_id), str(g_val))
        store.set_meta(tx, _META_CONFIG_HASH_KEY, cur_cfg_hash)
        new_gen = int(tx.mark_generation_bumped().value)
        with prof_scope(ctx, "Ast/SaveStatsCache"):
            if (
                relink_mode == "body_only"
                and isinstance(store, AstStore)
                and not any(sp_changed for _sps, _sd, sp_changed in body_stats_out)
            ):
                total_sym_delta = sum(sd for _sps, sd, _sc in body_stats_out)
                space_sym_deltas: dict[str, int] = {}
                for sps, sd, _sc in body_stats_out:
                    if sd != 0:
                        for sk in sps:
                            space_sym_deltas[sk] = space_sym_deltas.get(sk, 0) + sd
                _total_files, total_syms, total_edges = store.save_status_stats_cache_incremental(
                    tx,
                    cur_gen,
                    new_gen,
                    sym_delta=total_sym_delta,
                    edge_delta=sum(body_edge_deltas),
                    space_sym_deltas=space_sym_deltas,
                )
            else:
                _total_files, total_syms, total_edges = store.save_status_stats_cache(tx, new_gen)

    for b in ack_batches:
        ctx.spaces.ack_cursor(b, consumer=_CONSUMER_ID)

    deleted_tuple = tuple(sorted(actually_deleted))
    ctx.emit(
        AST_INDEX_UPDATED_EVENT,
        AstIndexUpdatedPayload(
            action="rebuilt" if full_rebuild else "synced",
            ast_generation=new_gen,
            space_generations=space_to_gen,
            updated_files=tuple(sorted(parsed_map.keys())),
            deleted_files=deleted_tuple,
        ),
    )
    return SyncOutput(
        ast_generation=new_gen,
        relink_mode=relink_mode,
        parsed_files=len(parsed_map),
        deleted_files=len(deleted_tuple),
        rewritten_edge_files=rewritten_edge_files,
        total_symbols=total_syms,
        total_edges=total_edges,
        elapsed_ms=round((time.monotonic() - t0) * 1000.0, 3),
        scanned_spaces=scanned_spaces_tuple,
    )
