"""Lightweight incremental Markdown doc-table sync coordinator for knowledge-db."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Final, Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from yscb.ast.sdk import (
    AST_CATCH_UP_SYNC_REF,
    AST_PARSE_FILES_REF,
    AST_STATUS_REF,
    EdgeKind,
    FileParseItem,
    ParseFilesInput,
    StatusInput,
    SyncInput,
)

from .._prof import prof_scope
from ..store.models import FileDocDelta, ManagedDocRow, UnmanagedDocRow
from ..store.repository import KdbRepository
from ..store.schema import WM_ACKED_AST_GEN, WM_CONFIG_HASH, space_gen_watermark_key
from .spaces import ResolvedDocSpace, resolve_effective_spaces

_MD_EXTS: Final[tuple[str, ...]] = (".md", ".markdown")
_PARSE_BATCH_SIZE: Final[int] = 128

DocClassifierFn = Callable[
    [str, str, Sequence[dict[str, object]]],
    tuple[Optional[ManagedDocRow], Optional[UnmanagedDocRow]],
]


@dataclass(frozen=True, slots=True)
class SyncResult:
    """Outcome summary of Markdown doc-table synchronization."""

    acked_ast_generation: int
    updated_files: int
    deleted_files: int
    managed_docs: int
    unmanaged_docs: int
    elapsed_ms: float
    space_merkles: Mapping[str, str] = field(default_factory=dict)
    ast_sync_ok: bool = False
    ast_relink_mode: str = ""
    ast_total_symbols: int = 0
    ast_total_edges: int = 0
    ast_sync_warning: str = ""


def compute_config_hash(effective_spaces: Sequence[ResolvedDocSpace]) -> str:
    """Compute deterministic SQLite rebuild fingerprint of effective doc spaces."""
    payload = {"spaces": [sp.space_id for sp in effective_spaces]}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=8).hexdigest()


def sync_docs_workspace(
    ctx: TaskContext,
    repo: KdbRepository,
    *,
    raw_spaces: Sequence[str],
    doc_classifier: DocClassifierFn,
    force: bool = False,
    scan_spaces: bool = True,
    sync_ast: bool = False,
    pre_resolved_spaces: Optional[Sequence[ResolvedDocSpace]] = None,
) -> SyncResult:
    """Incrementally synchronize managed_docs and unmanaged_docs across registered doc spaces."""
    t0 = time.monotonic()
    eff_spaces = tuple(pre_resolved_spaces) if pre_resolved_spaces is not None else resolve_effective_spaces(ctx, raw_spaces)
    ast_gen = 0
    ast_sync_ok = False
    ast_relink_mode = ""
    ast_total_symbols = 0
    ast_total_edges = 0
    ast_sync_warning = ""
    ast_scanned_spaces: frozenset[str] = frozenset()
    with prof_scope(ctx, "Kdb/SyncAst"):
        if sync_ast:
            sync_out = ctx.call(AST_CATCH_UP_SYNC_REF, SyncInput())
            if sync_out.ok and sync_out.value is not None:
                ast_gen = int(sync_out.value.ast_generation)
                ast_sync_ok = True
                ast_relink_mode = str(sync_out.value.relink_mode)
                ast_total_symbols = int(sync_out.value.total_symbols)
                ast_total_edges = int(sync_out.value.total_edges)
                ast_scanned_spaces = frozenset(sync_out.value.scanned_spaces)
            else:
                ast_st = ctx.call(AST_STATUS_REF, StatusInput())
                ast_gen = int(ast_st.value.ast_generation) if (ast_st.ok and ast_st.value is not None) else 0
                err_msg = sync_out.error.message if sync_out.error is not None else "AST catch-up sync returned error"
                ast_sync_warning = (
                    f"AST catch-up sync failed ({err_msg}); doc checks ran against existing AST gen={ast_gen}. "
                    "Run 'python yscb.py ast sync' to refresh symbol graph."
                )
        else:
            ast_st = ctx.call(AST_STATUS_REF, StatusInput())
            ast_gen = int(ast_st.value.ast_generation) if (ast_st.ok and ast_st.value is not None) else 0
    if not eff_spaces:
        summ = repo.read_summary()
        return SyncResult(
            ast_gen,
            0,
            0,
            summ.managed_doc_count,
            summ.unmanaged_doc_count,
            round((time.monotonic() - t0) * 1000.0, 2),
            ast_sync_ok=ast_sync_ok,
            ast_relink_mode=ast_relink_mode,
            ast_total_symbols=ast_total_symbols,
            ast_total_edges=ast_total_edges,
            ast_sync_warning=ast_sync_warning,
        )

    wms = repo.read_watermarks()
    cfg_hash = compute_config_hash(eff_spaces)
    full_rebuild = force or (wms.get(WM_CONFIG_HASH, "") != cfg_hash)

    space_merkles: dict[str, str] = {}
    live_gens: dict[str, int] = {}
    changed_spaces: set[str] = set()
    with prof_scope(ctx, "Kdb/ScanDocSpaces"):
        for sp in eff_spaces:
            try:
                if scan_spaces and sp.space_id not in ast_scanned_spaces:
                    ctx.spaces.scan(sp.space_id)
                st = ctx.spaces.status(sp.space_id)
                live_gen = int(st.generation.value)
                live_gens[sp.space_id] = live_gen
                space_merkles[sp.space_id] = str(st.merkle_root or "")
                acked_gen = int(wms.get(space_gen_watermark_key(sp.space_id), "0") or 0)
                if full_rebuild or acked_gen != live_gen:
                    changed_spaces.add(sp.space_id)
            except YscbError as exc:
                if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                    continue
                raise

    if not changed_spaces and not full_rebuild:
        if int(wms.get(WM_ACKED_AST_GEN, "0") or 0) != ast_gen:
            repo.apply_doc_delta(upserts=(), deleted_by_space={}, watermarks={WM_ACKED_AST_GEN: str(ast_gen)})
        summ = repo.read_summary()
        return SyncResult(
            ast_gen,
            0,
            0,
            summ.managed_doc_count,
            summ.unmanaged_doc_count,
            round((time.monotonic() - t0) * 1000.0, 2),
            space_merkles,
            ast_sync_ok=ast_sync_ok,
            ast_relink_mode=ast_relink_mode,
            ast_total_symbols=ast_total_symbols,
            ast_total_edges=ast_total_edges,
            ast_sync_warning=ast_sync_warning,
        )

    live_md_by_space: dict[str, dict[str, str]] = {}
    all_spaces_for_file: dict[str, list[str]] = {}
    with prof_scope(ctx, "Kdb/CollectDirtyDocs"):
        for sp in eff_spaces:
            md_map: dict[str, str] = {}
            try:
                for entry in ctx.spaces.list_files(sp.space_id):
                    rel = str(entry.rel_path).replace("\\", "/")
                    if not rel.lower().endswith(_MD_EXTS):
                        continue
                    uri = str(ctx.spaces.resolve_uri(sp.space_id, entry.rel_path))
                    md_map[rel] = uri
                    all_spaces_for_file.setdefault(rel, []).append(sp.space_id)
            except YscbError:
                pass
            live_md_by_space[sp.space_id] = md_map

        prev_by_space = repo.list_indexed_files_by_space()
        deleted_by_space: dict[str, list[str]] = {}
        dirty_uris: dict[str, str] = {}
        for sp_id in changed_spaces:
            live_map = live_md_by_space.get(sp_id, {})
            prev_set = set(prev_by_space.get(sp_id, ()))
            vanished = sorted(prev_set - set(live_map.keys()))
            if vanished:
                deleted_by_space[sp_id] = vanished
            for rel, uri in live_map.items():
                dirty_uris[rel] = uri
        if full_rebuild:
            for sp in eff_spaces:
                dirty_uris.update(live_md_by_space.get(sp.space_id, {}))

    return _ingest_dirty_markdown(
        ctx, repo, dirty_uris, all_spaces_for_file, deleted_by_space,
        doc_classifier=doc_classifier, ast_gen=ast_gen, cfg_hash=cfg_hash,
        live_gens=live_gens, space_merkles=space_merkles, full_rebuild=full_rebuild, t0=t0,
        ast_sync_ok=ast_sync_ok, ast_relink_mode=ast_relink_mode,
        ast_total_symbols=ast_total_symbols, ast_total_edges=ast_total_edges,
        ast_sync_warning=ast_sync_warning,
    )



def _load_existing_content_hashes(repo: KdbRepository) -> dict[str, str]:
    out: dict[str, str] = {}
    with repo.db.read_snapshot() as r:
        for row in r.query_all("SELECT file_path, content_hash FROM managed_docs"):
            out[str(row[0])] = str(row[1])
        for row in r.query_all("SELECT file_path, content_hash FROM unmanaged_docs"):
            out[str(row[0])] = str(row[1])
    return out


def _quick_md_hash(raw_text: str) -> str:
    norm = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.blake2b(norm.encode("utf-8"), digest_size=8).hexdigest()


def _ingest_dirty_markdown(
    ctx: TaskContext,
    repo: KdbRepository,
    dirty_uris: Mapping[str, str],
    all_spaces_for_file: Mapping[str, Sequence[str]],
    deleted_by_space: Mapping[str, Sequence[str]],
    *,
    doc_classifier: DocClassifierFn,
    ast_gen: int,
    cfg_hash: str,
    live_gens: Mapping[str, int],
    space_merkles: Mapping[str, str],
    full_rebuild: bool,
    t0: float,
    ast_sync_ok: bool = False,
    ast_relink_mode: str = "",
    ast_total_symbols: int = 0,
    ast_total_edges: int = 0,
    ast_sync_warning: str = "",
) -> SyncResult:
    prev_hashes = {} if full_rebuild else _load_existing_content_hashes(repo)
    prev_by_space = {} if full_rebuild else repo.list_indexed_files_by_space()
    prev_spaces_for_file: dict[str, set[str]] = {}
    for sp_id, fps in prev_by_space.items():
        for fp in fps:
            prev_spaces_for_file.setdefault(fp, set()).add(sp_id)

    to_parse: list[tuple[str, str]] = []
    space_only_updates: list[FileDocDelta] = []
    managed_by_fp = {m.file_path: m for m in repo.load_managed_doc_rows()[0]} if not full_rebuild else {}
    unmanaged_by_fp: dict[str, UnmanagedDocRow] = {}
    if not full_rebuild:
        with repo.db.read_snapshot() as r:
            for ur in r.query_all("SELECT file_path, title, frontmatter_kind, content_hash FROM unmanaged_docs"):
                fm_k = "other" if str(ur[2]) == "other" else "none"
                unmanaged_by_fp[str(ur[0])] = UnmanagedDocRow(str(ur[0]), str(ur[1]), fm_k, str(ur[3]))

    with prof_scope(ctx, "Kdb/HashDirtyDocs"):
        for rel in sorted(dirty_uris.keys()):
            uri = dirty_uris[rel]
            try:
                raw_text = ctx.vfs.read_bytes(uri).decode("utf-8", errors="replace")
            except (YscbError, OSError):
                continue
            new_sps = tuple(sorted(set(all_spaces_for_file.get(rel, ()))))
            if not full_rebuild and prev_hashes.get(rel) == _quick_md_hash(raw_text):
                if prev_spaces_for_file.get(rel, set()) != set(new_sps):
                    space_only_updates.append(
                        FileDocDelta(
                            file_path=rel,
                            spaces=new_sps,
                            managed_doc=managed_by_fp.get(rel),
                            unmanaged_doc=unmanaged_by_fp.get(rel),
                        )
                    )
                continue
            to_parse.append((rel, raw_text))

    upserts: list[FileDocDelta] = list(space_only_updates)
    if to_parse:
        with prof_scope(ctx, "Kdb/ParseAndClassifyDocs"):
            for start in range(0, len(to_parse), _PARSE_BATCH_SIZE):
                chunk = to_parse[start : start + _PARSE_BATCH_SIZE]
                parse_items = tuple(FileParseItem(target=rel, inline_content=txt) for rel, txt in chunk)
                p_out = ctx.call(AST_PARSE_FILES_REF, ParseFilesInput(items=parse_items, include_parts=False))
                if not p_out.ok or p_out.value is None:
                    err_code = p_out.error.code if p_out.error is not None else ErrorCode.BUSINESS_FAILURE
                    err_msg = p_out.error.message if p_out.error is not None else "ast.parse_files failed"
                    raise YscbError(err_code, f"Markdown AST parse failed during knowledge-db sync: {err_msg}")
                if p_out.value.errors:
                    sample = next(iter(p_out.value.errors.items()))
                    raise YscbError(
                        ErrorCode.BUSINESS_FAILURE,
                        f"Markdown AST parse reported {len(p_out.value.errors)} file error(s), e.g. '{sample[0]}': {sample[1]}",
                    )
                graphs_by_fp = {g.file_path: g for g in p_out.value.graphs}
                for rel, txt in chunk:
                    g = graphs_by_fp.get(rel)
                    ref_edges: list[dict[str, object]] = []
                    if g is not None:
                        for edge in g.outgoing_edges:
                            if edge.kind == EdgeKind.REFERENCES:
                                ref_edges.append(
                                    {
                                        "target_expr": edge.target_expr,
                                        "snippet": edge.snippet,
                                        "line": edge.span.start_line,
                                    }
                                )
                    m_doc, u_doc = doc_classifier(rel, txt, ref_edges)
                    upserts.append(
                        FileDocDelta(
                            file_path=rel,
                            spaces=tuple(sorted(set(all_spaces_for_file.get(rel, ())))),
                            managed_doc=m_doc,
                            unmanaged_doc=u_doc,
                        )
                    )

    wm_updates: dict[str, str] = {
        WM_CONFIG_HASH: cfg_hash,
        WM_ACKED_AST_GEN: str(ast_gen),
    }
    for sp_id, gen_val in live_gens.items():
        wm_updates[space_gen_watermark_key(sp_id)] = str(gen_val)

    del_count = sum(len(v) for v in deleted_by_space.values())
    with prof_scope(ctx, "Kdb/ApplyDocDelta"):
        m_cnt, u_cnt = repo.apply_doc_delta(
            upserts=upserts,
            deleted_by_space=deleted_by_space,
            watermarks=wm_updates,
            full_replace=full_rebuild,
        )
    return SyncResult(
        acked_ast_generation=ast_gen,
        updated_files=len(to_parse),
        deleted_files=del_count,
        managed_docs=m_cnt,
        unmanaged_docs=u_cnt,
        elapsed_ms=round((time.monotonic() - t0) * 1000.0, 2),
        space_merkles=space_merkles,
        ast_sync_ok=ast_sync_ok,
        ast_relink_mode=ast_relink_mode,
        ast_total_symbols=ast_total_symbols,
        ast_total_edges=ast_total_edges,
        ast_sync_warning=ast_sync_warning,
    )
