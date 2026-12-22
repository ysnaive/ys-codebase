"""L3 two-stage incremental sync coordinator, L1+L0 chunked ingestion, and heartbeat tolerance."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import time
from typing import Final, Optional

from core.surface.sdk import ErrorCode, TaskContext, TaskOutcome, YscbError
from typing import TypeVar

_TOut = TypeVar("_TOut")


def _unwrap_call(outcome: TaskOutcome[_TOut], label: str) -> _TOut:
    if not outcome.ok or outcome.value is None:
        err = outcome.error
        code = err.code if err is not None else ErrorCode.INTERNAL_ERROR
        msg = err.message if err is not None else f"Downstream task '{label}' failed."
        raise YscbError(code, msg)
    return outcome.value
from yscb.ast.sdk import (
    AST_PARSE_FILES_REF,
    AST_QUERY_NODES_REF,
    AST_STATUS_REF,
    AST_SYNC_REF,
    CallableDetail,
    EdgeKind,
    FileParseItem,
    FileSymbolGraph,
    ParseFilesInput,
    QueryNodesInput,
    StatusInput,
    SymbolNode,
    SyncInput,
    TypeDetail,
    ValueDetail,
)

from ..config import KnowledgeDBConfig
from ..embedding.service import EmbeddingService, build_symbol_embedding_text
from ..lexical.tokenizer import count_field_terms
from ..store.models import (
    FileStage1Delta,
    ManagedDocRow,
    PostingEntry,
    StoredSymbolRow,
    StoredVectorRow,
    UnmanagedDocRow,
)
from ..store.repository import KdbRepository, compute_symbol_text_hash
from ..store.schema import (
    STAGE2_HEARTBEAT_TTL_MS,
    WM_ACKED_AST_GEN,
    WM_CONFIG_HASH,
    WM_EMBEDDING_MODEL,
    WM_STAGE2_HEARTBEAT_MS,
    WM_STAGE2_PHASE,
    WM_STAGE2_STARTED_AT_MS,
    space_gen_watermark_key,
)
from .spaces import ResolvedSpaceWeight, resolve_effective_spaces

AST_PARSE_BATCH_LIMIT: Final[int] = 256
COLD_PROBE_SYMBOL_COUNT: Final[int] = 10
DEGRADED_BUSY_NOTICE: Final[str] = "[後台向量資料庫更新中，已暫時降級為純 BM25 搜尋]"

DocClassifierFn = Callable[
    [str, str, Sequence[dict[str, object]]],
    tuple[Optional[ManagedDocRow], Optional[UnmanagedDocRow]],
]


@dataclass(frozen=True, slots=True)
class SyncResult:
    """Outcome summary of Stage 1 + optional Stage 2 sync execution."""

    acked_ast_generation: int
    updated_files: int
    deleted_files: int
    total_symbols: int
    reused_vectors: int
    computed_vectors: int
    managed_docs: int
    unmanaged_docs: int
    elapsed_ms: float
    vector_degraded: bool = False


@dataclass(frozen=True, slots=True)
class ToleranceDecision:
    """Foreground search decision after checking local model, heartbeat TTL, and DN-32 coverage."""

    use_vectors: bool
    guard_notice: str = ""
    degraded_notice: str = ""


def build_missing_model_guard_notice(model_name: str) -> str:
    """Build exact strict [GUARD] message when vector search is enabled without local weights."""
    return (
        f"[GUARD] 向量檢索已啟用但本地尚未下載模型 '{model_name}'，"
        "當前結果僅由純 BM25 產出（召回品質受限）；請停步詢問開發者是否執行 "
        "'yscb kdb model download' 或於組態將 enable_vector_search 設為 false。"
    )


def compute_config_hash(
    cfg: KnowledgeDBConfig,
    effective_spaces: Sequence[ResolvedSpaceWeight],
    doc_types: Sequence[str],
) -> str:
    """Compute deterministic fingerprint of space_weights and doc_types governing index layout."""
    payload = {
        "spaces": [(sp.space_id, round(sp.weight, 6)) for sp in effective_spaces],
        "doc_types": sorted(set(doc_types)),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=8).hexdigest()


def _wall_ms() -> int:
    return int(time.time() * 1000)


def _strip_dot_slash(raw: str) -> str:
    s = raw.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def _has_fresh_stage2_embedding(repo: KdbRepository, model_name: str) -> bool:
    summary = repo.read_summary(model_name)
    wms = summary.watermarks
    phase = wms.get(WM_STAGE2_PHASE, "idle")
    hb_ms = int(wms.get(WM_STAGE2_HEARTBEAT_MS, "0") or 0)
    return phase == "embedding" and hb_ms > 0 and (_wall_ms() - hb_ms) <= STAGE2_HEARTBEAT_TTL_MS


def _slice_span_text(node: SymbolNode, part_name: str, source_bytes: bytes) -> str:
    span = node.parts.get(part_name)
    if span is None:
        return ""
    return span.slice_text(source_bytes).strip()


def _extract_signature(node: SymbolNode, source_bytes: bytes) -> str:
    detail = node.detail
    if isinstance(detail, (CallableDetail, TypeDetail)) and detail.signature:
        return detail.signature.strip()
    sig_part = _slice_span_text(node, "signature", source_bytes)
    if sig_part:
        return sig_part.splitlines()[0].strip()
    if isinstance(detail, ValueDetail) and detail.type_expr:
        return f"{node.name}: {detail.type_expr}".strip()
    return node.name


def _extract_doc_text(node: SymbolNode, source_bytes: bytes) -> str:
    if node.kind in ("section", "doc_section"):
        body = _slice_span_text(node, "body", source_bytes)
        if body:
            return body
        return node.span.slice_text(source_bytes).strip()
    doc_part = _slice_span_text(node, "doc", source_bytes)
    if doc_part:
        return doc_part
    return node.doc_summary.strip()


def _extract_members_text(node: SymbolNode, source_bytes: bytes) -> str:
    if not node.children:
        return ""
    parts: list[str] = []
    for child in node.children:
        if child.file_path and child.file_path != node.file_path:
            continue
        c_sig = _extract_signature(child, source_bytes)
        c_doc = _extract_doc_text(child, source_bytes)[:240]
        parts.append(f"{child.name} {c_sig} {c_doc}".strip())
    return "\n".join(parts)


def _collect_symbol_rows_and_postings(
    graph: FileSymbolGraph,
    source_bytes: bytes,
) -> tuple[tuple[StoredSymbolRow, ...], tuple[PostingEntry, ...]]:
    sym_rows: list[StoredSymbolRow] = []
    postings: list[PostingEntry] = []
    seen_ids: set[str] = set()

    def _visit(node: SymbolNode) -> None:
        if node.kind != "file" and node.id not in seen_ids:
            seen_ids.add(node.id)
            sig = _extract_signature(node, source_bytes)
            members = _extract_members_text(node, source_bytes)
            doc_txt = _extract_doc_text(node, source_bytes)
            tf_name, len_name = count_field_terms(node.name)
            tf_sig, len_sig = count_field_terms(sig)
            tf_members, len_members = count_field_terms(members)
            tf_doc, len_doc = count_field_terms(doc_txt)
            thash = compute_symbol_text_hash(node.kind, node.fqn, sig, doc_txt)
            sym_rows.append(
                StoredSymbolRow(
                    symbol_id=node.id,
                    file_path=graph.file_path,
                    name=node.name,
                    fqn=node.fqn,
                    kind=node.kind,
                    language=graph.language,
                    start_line=node.span.start_line,
                    end_line=node.span.end_line,
                    signature=sig,
                    members_text=members,
                    docstring=doc_txt,
                    len_name=len_name,
                    len_sig=len_sig,
                    len_members=len_members,
                    len_doc=len_doc,
                    text_hash=thash,
                )
            )
            all_terms = set(tf_name) | set(tf_sig) | set(tf_members) | set(tf_doc)
            for term in sorted(all_terms):
                postings.append(
                    PostingEntry(
                        term=term,
                        symbol_id=node.id,
                        f_name=tf_name.get(term, 0),
                        f_sig=tf_sig.get(term, 0),
                        f_members=tf_members.get(term, 0),
                        f_doc=tf_doc.get(term, 0),
                    )
                )
        for ch in node.children:
            _visit(ch)

    for root in graph.root_nodes:
        _visit(root)
    return (tuple(sym_rows), tuple(postings))


def _extract_markdown_ref_edges(graph: FileSymbolGraph) -> tuple[dict[str, object], ...]:
    refs: list[dict[str, object]] = []
    for edge in graph.outgoing_edges:
        if edge.kind != EdgeKind.REFERENCES:
            continue
        refs.append(
            {
                "target_expr": edge.target_expr,
                "line": edge.span.start_line,
                "snippet": edge.snippet,
            }
        )
    return tuple(refs)


def _build_file_deltas(
    ctx: TaskContext,
    file_paths: Sequence[str],
    file_to_spaces: Mapping[str, tuple[str, ...]],
    file_to_uri: Mapping[str, str],
    doc_classifier: Optional[DocClassifierFn],
) -> tuple[tuple[FileStage1Delta, ...], tuple[str, ...]]:
    """Single-pass ScopedVfs read + <=256 chunked L0 AST_PARSE_FILES_REF(include_parts=True)."""
    live_texts: dict[str, str] = {}
    missing_files: list[str] = []
    for fp in sorted(set(file_paths)):
        uri = file_to_uri.get(fp) or f"project://{fp}"
        if not ctx.vfs.exists(uri):
            missing_files.append(fp)
            continue
        try:
            live_texts[fp] = ctx.vfs.read_bytes(uri).decode("utf-8", errors="replace")
        except Exception:
            missing_files.append(fp)

    ordered_fps = sorted(live_texts.keys())
    deltas: list[FileStage1Delta] = []
    for start in range(0, len(ordered_fps), AST_PARSE_BATCH_LIMIT):
        chunk = ordered_fps[start : start + AST_PARSE_BATCH_LIMIT]
        parse_items = tuple(FileParseItem(target=fp, inline_content=live_texts[fp]) for fp in chunk)
        parse_out = _unwrap_call(
            ctx.call(
                AST_PARSE_FILES_REF,
                ParseFilesInput(items=parse_items, include_parts=True),
            ),
            "ast.parse_files",
        )
        graph_by_path: dict[str, FileSymbolGraph] = {}
        for g in parse_out.graphs:
            graph_by_path[_strip_dot_slash(g.file_path)] = g

        for fp in chunk:
            raw_text = live_texts[fp]
            src_bytes = raw_text.encode("utf-8")
            graph = graph_by_path.get(fp)
            if graph is not None:
                sym_rows, postings = _collect_symbol_rows_and_postings(graph, src_bytes)
                ref_edges = _extract_markdown_ref_edges(graph) if fp.lower().endswith((".md", ".markdown")) else ()
            else:
                sym_rows, postings, ref_edges = (), (), ()
            m_doc: Optional[ManagedDocRow] = None
            u_doc: Optional[UnmanagedDocRow] = None
            if doc_classifier is not None and fp.lower().endswith((".md", ".markdown")):
                m_doc, u_doc = doc_classifier(fp, raw_text, ref_edges)
            deltas.append(
                FileStage1Delta(
                    file_path=fp,
                    spaces=file_to_spaces.get(fp, ()),
                    symbols=sym_rows,
                    postings=postings,
                    managed_doc=m_doc,
                    unmanaged_doc=u_doc,
                )
            )
    return (tuple(deltas), tuple(missing_files))


def _run_stage2_vectors(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    embedding_svc: EmbeddingService,
    *,
    is_cold_probe: bool,
    allow_foreground_yield: bool,
) -> tuple[int, bool]:
    """Compute missing ONNX vectors in micro-batches with heartbeat TTL and cold 10-symbol probe.

    Returns (computed_count, degraded).
    """
    if not cfg.enable_vector_search:
        return (0, False)
    if not embedding_svc.has_local_model():
        repo.set_stage2_state(phase="degraded_offline", started_at_ms=0, heartbeat_ms=0)
        return (0, True)

    missing = repo.list_symbols_missing_vectors(embedding_svc.model_name)
    if not missing:
        repo.set_stage2_state(phase="idle", started_at_ms=0, heartbeat_ms=0)
        return (0, False)

    total_missing = len(missing)
    batch_size = max(1, cfg.vector_batch_size)
    timeout_ms = max(0, cfg.jit_vector_timeout_ms)
    computed = 0
    yielded_fg = False
    started_wall = _wall_ms()
    repo.set_stage2_state(phase="embedding", started_at_ms=started_wall, heartbeat_ms=started_wall)

    try:
        offset = 0
        if is_cold_probe and total_missing > COLD_PROBE_SYMBOL_COUNT:
            probe_slice = missing[:COLD_PROBE_SYMBOL_COUNT]
            t0 = time.monotonic()
            texts = [
                build_symbol_embedding_text(s.kind, s.fqn, s.signature, s.docstring)
                for s in probe_slice
            ]
            vecs = embedding_svc.embed_texts(texts)
            if not vecs:
                return (0, True)
            probe_ms = (time.monotonic() - t0) * 1000.0
            dim = vecs[0][0]
            rows = tuple(
                StoredVectorRow(
                    symbol_id=s.symbol_id, file_path=s.file_path, fqn=s.fqn,
                    name=s.name, kind=s.kind, text_hash=s.text_hash,
                    model_name=embedding_svc.model_name, dim=v_dim, vector_blob=blob,
                )
                for s, (v_dim, blob) in zip(probe_slice, vecs)
            )
            computed += repo.upsert_vectors_batch(
                rows, active_model=embedding_svc.model_name, dim=dim, heartbeat_ms=_wall_ms()
            )
            offset = COLD_PROBE_SYMBOL_COUNT
            projected_total_ms = probe_ms * (total_missing / float(COLD_PROBE_SYMBOL_COUNT))
            if timeout_ms == 0 or projected_total_ms > timeout_ms:
                return (computed, True)

        while offset < total_missing:
            if ctx.cancel_token.is_cancelled:
                return (computed, True)
            if allow_foreground_yield and ctx.has_foreground_waiters():
                yielded_fg = True
                repo.set_stage2_state(
                    phase="yielded_to_foreground",
                    started_at_ms=0,
                    heartbeat_ms=_wall_ms(),
                )
                return (computed, True)

            chunk = missing[offset : offset + batch_size]
            texts = [
                build_symbol_embedding_text(s.kind, s.fqn, s.signature, s.docstring)
                for s in chunk
            ]
            vecs = embedding_svc.embed_texts(texts)
            if not vecs:
                return (computed, True)
            dim = vecs[0][0]
            rows = tuple(
                StoredVectorRow(
                    symbol_id=s.symbol_id, file_path=s.file_path, fqn=s.fqn,
                    name=s.name, kind=s.kind, text_hash=s.text_hash,
                    model_name=embedding_svc.model_name, dim=v_dim, vector_blob=blob,
                )
                for s, (v_dim, blob) in zip(chunk, vecs)
            )
            computed += repo.upsert_vectors_batch(
                rows, active_model=embedding_svc.model_name, dim=dim, heartbeat_ms=_wall_ms()
            )
            offset += len(chunk)
            if offset < total_missing:
                time.sleep(0.005)
        return (computed, False)
    finally:
        if not yielded_fg:
            repo.set_stage2_state(phase="idle", started_at_ms=0, heartbeat_ms=0)


def evaluate_stage2_tolerance(
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    embedding_svc: EmbeddingService,
    *,
    lexical_only: bool = False,
) -> ToleranceDecision:
    """Evaluate local model [GUARD], cross-process Stage 2 heartbeat TTL wait, and DN-32 coverage."""
    if lexical_only or not cfg.enable_vector_search:
        return ToleranceDecision(use_vectors=False)
    if not embedding_svc.has_local_model():
        return ToleranceDecision(
            use_vectors=False,
            guard_notice=build_missing_model_guard_notice(embedding_svc.model_name),
        )

    timeout_ms = max(0, cfg.jit_vector_timeout_ms)
    while True:
        summary = repo.read_summary(embedding_svc.model_name)
        phase = summary.watermarks.get(WM_STAGE2_PHASE, "idle")
        started_ms = int(summary.watermarks.get(WM_STAGE2_STARTED_AT_MS, "0") or 0)
        heartbeat_ms = int(summary.watermarks.get(WM_STAGE2_HEARTBEAT_MS, "0") or 0)
        now_ms = _wall_ms()
        heartbeat_fresh = heartbeat_ms > 0 and (now_ms - heartbeat_ms) <= STAGE2_HEARTBEAT_TTL_MS

        if phase == "embedding" and heartbeat_fresh and started_ms > 0:
            elapsed_ms = max(0, now_ms - started_ms)
            if elapsed_ms >= timeout_ms:
                return ToleranceDecision(use_vectors=False, degraded_notice=DEGRADED_BUSY_NOTICE)
            remain_ms = timeout_ms - elapsed_ms
            time.sleep(min(0.05, remain_ms / 1000.0))
            continue

        if phase == "yielded_to_foreground" and heartbeat_fresh:
            missing_cnt, _ = repo.count_missing_vectors(embedding_svc.model_name)
            if missing_cnt > 0:
                return ToleranceDecision(use_vectors=False, degraded_notice=DEGRADED_BUSY_NOTICE)
        break

    missing_cnt, total_syms = repo.count_missing_vectors(embedding_svc.model_name)
    if total_syms > 0 and missing_cnt > 0:
        return ToleranceDecision(use_vectors=False, degraded_notice=DEGRADED_BUSY_NOTICE)
    return ToleranceDecision(use_vectors=True)


def _collect_space_file_membership(
    ctx: TaskContext,
    effective_spaces: Sequence[ResolvedSpaceWeight],
) -> tuple[dict[str, tuple[str, ...]], dict[str, str], dict[str, int]]:
    """Map every workspace-relative POSIX file path to all effective spaces and readable URI."""
    fp_to_spaces: dict[str, list[str]] = {}
    fp_to_uri: dict[str, str] = {}
    space_gens: dict[str, int] = {}
    for sp in effective_spaces:
        st = ctx.spaces.status(sp.space_id)
        space_gens[sp.space_id] = int(st.generation.value)
        for entry in ctx.spaces.list_files(sp.space_id):
            rel = str(entry.rel_path).replace("\\", "/").lstrip("/")
            if rel:
                fp_to_spaces.setdefault(rel, []).append(sp.space_id)
                if rel not in fp_to_uri:
                    fp_to_uri[rel] = str(ctx.spaces.resolve_uri(sp.space_id, entry.rel_path))
    return (
        {fp: tuple(sorted(set(sps))) for fp, sps in fp_to_spaces.items()},
        fp_to_uri,
        space_gens,
    )


def sync_workspace(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    embedding_svc: EmbeddingService,
    *,
    raw_space_weights: Mapping[str, float],
    doc_types: Sequence[str],
    doc_classifier: Optional[DocClassifierFn] = None,
    single_space: Optional[str] = None,
    force: bool = False,
    run_vectors: bool = True,
    is_cold_probe: bool = False,
    allow_foreground_yield: bool = False,
    event_updated_files: Sequence[str] = (),
    event_deleted_files: Sequence[str] = (),
    event_force_rebuild: bool = False,
) -> SyncResult:
    """Coordinate Stage 1 lexical/doc delta commit and Stage 2 ONNX vector catch-up."""
    t_start = time.monotonic()
    effective_spaces = resolve_effective_spaces(ctx, raw_space_weights, single_space=single_space)
    if not effective_spaces:
        summary = repo.read_summary(embedding_svc.model_name)
        acked = int(summary.watermarks.get(WM_ACKED_AST_GEN, "0") or 0)
        return SyncResult(
            acked_ast_generation=acked,
            updated_files=0,
            deleted_files=0,
            total_symbols=summary.total_symbols,
            reused_vectors=0,
            computed_vectors=0,
            managed_docs=summary.managed_doc_count,
            unmanaged_docs=summary.unmanaged_doc_count,
            elapsed_ms=(time.monotonic() - t_start) * 1000.0,
        )

    sp_ids = tuple(sp.space_id for sp in effective_spaces)
    summary = repo.read_summary(embedding_svc.model_name)
    wms = summary.watermarks
    acked_ast_gen = int(wms.get(WM_ACKED_AST_GEN, "0") or 0)
    prev_cfg_hash = wms.get(WM_CONFIG_HASH, "")
    prev_model = wms.get(WM_EMBEDDING_MODEL, "")
    new_cfg_hash = compute_config_hash(cfg, effective_spaces, doc_types)

    if prev_model and prev_model != embedding_svc.model_name:
        repo.clear_vectors_for_model_switch(embedding_svc.model_name)

    ast_status = _unwrap_call(ctx.call(AST_STATUS_REF, StatusInput()), "ast.status")
    current_ast_gen = ast_status.ast_generation
    ast_tracked = {sp.space_id for sp in ast_status.spaces if sp.indexed_space_generation > 0}

    full_rebuild = (
        force
        or event_force_rebuild
        or (current_ast_gen < acked_ast_gen)
        or (not single_space and prev_cfg_hash != new_cfg_hash)
    )
    if full_rebuild or not all(sp_id in ast_tracked for sp_id in sp_ids):
        sync_out = _unwrap_call(ctx.call(AST_SYNC_REF, SyncInput(spaces=sp_ids, rebuild=False)), "ast.sync")
        current_ast_gen = sync_out.ast_generation

    file_to_spaces, file_to_uri, space_gens = _collect_space_file_membership(ctx, effective_spaces)
    diff_batches = []
    dirty_files: set[str] = set()
    deleted_files: set[str] = set()

    if full_rebuild:
        dirty_files.update(file_to_spaces.keys())
        for sp_id in sp_ids:
            diff_batches.append(ctx.spaces.diff(sp_id, consumer="knowledge-db"))
    else:
        dirty_files.update(_strip_dot_slash(fp) for fp in event_updated_files if fp)
        deleted_files.update(_strip_dot_slash(fp) for fp in event_deleted_files if fp)
        for sp_id in sp_ids:
            sp_wm_val = wms.get(space_gen_watermark_key(sp_id))
            if (sp_wm_val is None or int(sp_wm_val or 0) == 0) and space_gens.get(sp_id, 0) > 0:
                for fp, sps in file_to_spaces.items():
                    if sp_id in sps:
                        dirty_files.add(fp)
            batch = ctx.spaces.diff(sp_id, consumer="knowledge-db")
            diff_batches.append(batch)
            for p in batch.added:
                rel = _strip_dot_slash(str(p))
                if rel:
                    dirty_files.add(rel)
            for p in batch.modified:
                rel = _strip_dot_slash(str(p))
                if rel:
                    dirty_files.add(rel)
            for p in batch.deleted:
                rel = _strip_dot_slash(str(p))
                if rel:
                    deleted_files.add(rel)
        q_out = _unwrap_call(
            ctx.call(
                AST_QUERY_NODES_REF,
                QueryNodesInput(
                    spaces=sp_ids,
                    kinds=("file",),
                    include_markup=True,
                    since_gen=acked_ast_gen,
                    sync=True,
                    limit=0,
                ),
            ),
            "ast.query_nodes",
        )
        current_ast_gen = max(current_ast_gen, q_out.ast_generation)
        for node in q_out.nodes:
            rel = _strip_dot_slash(node.file_path)
            if rel in file_to_spaces:
                dirty_files.add(rel)

    still_live_deleted = {fp for fp in deleted_files if fp in file_to_spaces}
    dirty_files.update(still_live_deleted)
    deleted_files -= still_live_deleted
    live_dirty = sorted(fp for fp in dirty_files if fp in file_to_spaces)
    deltas, gone_during_read = _build_file_deltas(ctx, live_dirty, file_to_spaces, file_to_uri, doc_classifier)
    all_deleted = tuple(sorted(deleted_files | set(gone_during_read)))

    wm_updates: dict[str, str] = {WM_EMBEDDING_MODEL: embedding_svc.model_name}
    for sp_id, s_gen in space_gens.items():
        wm_updates[space_gen_watermark_key(sp_id)] = str(s_gen)
    if not single_space:
        wm_updates[WM_ACKED_AST_GEN] = str(current_ast_gen)
        wm_updates[WM_CONFIG_HASH] = new_cfg_hash

    reused_vecs = 0
    total_syms = summary.total_symbols
    if full_rebuild or deltas or all_deleted or current_ast_gen != acked_ast_gen:
        reused_vecs, total_syms = repo.apply_stage1_delta(
            deltas=deltas,
            deleted_files=all_deleted,
            active_model=embedding_svc.model_name,
            watermarks=wm_updates,
            full_rebuild=full_rebuild,
            target_spaces_only=sp_ids if single_space else None,
            reuse_vectors=not force,
        )
        for batch in diff_batches:
            ctx.spaces.ack_cursor(batch, consumer="knowledge-db")

    computed_vecs = 0
    vec_degraded = False
    if run_vectors and cfg.enable_vector_search:
        if is_cold_probe and _has_fresh_stage2_embedding(repo, embedding_svc.model_name):
            vec_degraded = True
        else:
            computed_vecs, vec_degraded = _run_stage2_vectors(
                ctx,
                repo,
                cfg,
                embedding_svc,
                is_cold_probe=is_cold_probe,
                allow_foreground_yield=allow_foreground_yield,
            )

    post_summary = repo.read_summary(embedding_svc.model_name)
    return SyncResult(
        acked_ast_generation=int(post_summary.watermarks.get(WM_ACKED_AST_GEN, str(current_ast_gen)) or current_ast_gen),
        updated_files=len(deltas),
        deleted_files=len(all_deleted),
        total_symbols=total_syms,
        reused_vectors=reused_vecs,
        computed_vectors=computed_vecs,
        managed_docs=post_summary.managed_doc_count,
        unmanaged_docs=post_summary.unmanaged_doc_count,
        elapsed_ms=(time.monotonic() - t_start) * 1000.0,
        vector_degraded=vec_degraded,
    )
