"""SQLite WAL 6-table repository operations with fqn vector reuse and ref-counted space cleanup."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from typing import Literal, Optional

from core.surface.sdk import ModuleDatabase
from core.surface.sdk.advanced import SnapshotReader, WriteTransaction

from ...sdk import ManagedDocRecord, UnmanagedDocRecord
from ..lexical.bm25 import Bm25CandidateDoc, FieldStats
from .models import (
    CorpusSummarySnapshot,
    FileStage1Delta,
    ManagedDocRow,
    MissingVectorInput,
    Stage2Phase,
    StoredSymbolRow,
    StoredVectorRow,
    VectorMatrixCorpusRow,
)
from .schema import (
    WM_ACKED_AST_GEN,
    WM_AVGDL_DOC,
    WM_AVGDL_MEMBERS,
    WM_AVGDL_NAME,
    WM_AVGDL_SIG,
    WM_CONFIG_HASH,
    WM_EMBEDDED_DIM,
    WM_EMBEDDED_MODEL,
    WM_EMBEDDED_SYMBOLS,
    WM_EMBEDDING_DIM,
    WM_EMBEDDING_MODEL,
    WM_LAST_DOCS_CHECK_GEN,
    WM_LAST_DOCS_CHECK_SIG,
    WM_MANAGED_DOCS,
    WM_STAGE2_HEARTBEAT_MS,
    WM_STAGE2_PHASE,
    WM_STAGE2_STARTED_AT_MS,
    WM_TOTAL_SYMBOLS,
    WM_TOTAL_TERMS,
    WM_UNMANAGED_DOCS,
    WM_VECTOR_DELTA_LOG,
    is_plans_space_id,
)

_MAX_VECTOR_DELTA_LOG_ENTRIES: int = 64
_MAX_INCREMENTAL_DELTA_FILES: int = 64


def _extract_file_ext(file_path: str) -> str:
    """Return canonical lowercase extension without leading dot, or '' for dotless/dotfile names."""
    base = file_path.rsplit("/", 1)[-1]
    if "." not in base:
        return ""
    if base.startswith(".") and base.count(".") == 1:
        return ""
    return base.rsplit(".", 1)[-1].lower()


def _strip_dot_slash(raw: str) -> str:
    s = raw.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def compute_symbol_text_hash(kind: str, fqn: str, signature: str, docstring: str) -> str:
    """Compute stable Blake2b 16-hex semantic fingerprint independent of line numbers."""
    payload = f"{kind}\0{fqn}\0{signature}\0{docstring[:400]}".encode("utf-8")
    return hashlib.blake2b(payload, digest_size=8).hexdigest()


def _parse_str_list_json(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(x) for x in parsed if isinstance(x, str))


def _refresh_avgdl_watermarks(tx: WriteTransaction) -> None:
    row = tx.query_one(
        "SELECT COUNT(*), COALESCE(AVG(len_name), 1.0), COALESCE(AVG(len_sig), 1.0), "
        "COALESCE(AVG(len_members), 1.0), COALESCE(AVG(len_doc), 1.0) FROM symbols"
    )
    if row is None or int(row[0] or 0) == 0:
        tx.set_watermark(WM_AVGDL_NAME, "1.0")
        tx.set_watermark(WM_AVGDL_SIG, "1.0")
        tx.set_watermark(WM_AVGDL_MEMBERS, "1.0")
        tx.set_watermark(WM_AVGDL_DOC, "1.0")
        return
    tx.set_watermark(WM_AVGDL_NAME, f"{max(1.0, float(row[1] or 1.0)):.6f}")
    tx.set_watermark(WM_AVGDL_SIG, f"{max(1.0, float(row[2] or 1.0)):.6f}")
    tx.set_watermark(WM_AVGDL_MEMBERS, f"{max(1.0, float(row[3] or 1.0)):.6f}")
    tx.set_watermark(WM_AVGDL_DOC, f"{max(1.0, float(row[4] or 1.0)):.6f}")


def _record_vector_delta_log(
    tx: WriteTransaction,
    new_gen: int,
    touched_files: Optional[Sequence[str]],
) -> None:
    """Append [new_gen, sorted_files] to bounded vector_delta_log watermark, or clear on rebuild/large delta."""
    if touched_files is None:
        tx.set_watermark(WM_VECTOR_DELTA_LOG, "")
        return
    uniq = sorted(set(touched_files))
    if len(uniq) > _MAX_INCREMENTAL_DELTA_FILES:
        tx.set_watermark(WM_VECTOR_DELTA_LOG, "")
        return
    entries: list[list[object]] = []
    raw_prev = tx.get_watermark(WM_VECTOR_DELTA_LOG)
    if raw_prev:
        try:
            parsed = json.loads(raw_prev)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, list) and len(item) == 2 and type(item[0]) is int and isinstance(item[1], list):
                        entries.append(item)
        except json.JSONDecodeError:
            entries = []
    entries.append([new_gen, uniq])
    if len(entries) > _MAX_VECTOR_DELTA_LOG_ENTRIES:
        entries = entries[-_MAX_VECTOR_DELTA_LOG_ENTRIES:]
    tx.set_watermark(WM_VECTOR_DELTA_LOG, json.dumps(entries, separators=(",", ":"), ensure_ascii=False))


def _refresh_corpus_count_watermarks(
    tx: WriteTransaction,
    active_model: str,
    *,
    known_term_cnt: Optional[int] = None,
    vectors_unchanged: bool = False,
) -> int:
    """Persist O(1) corpus & embedded count watermarks inside an active write transaction."""
    sym_cnt = int((tx.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
    term_cnt = (
        known_term_cnt
        if known_term_cnt is not None
        else int((tx.query_one("SELECT COUNT(DISTINCT term) FROM postings") or (0,))[0] or 0)
    )
    m_cnt = int((tx.query_one("SELECT COUNT(*) FROM managed_docs") or (0,))[0] or 0)
    u_cnt = int((tx.query_one("SELECT COUNT(*) FROM unmanaged_docs") or (0,))[0] or 0)
    tx.set_watermark(WM_TOTAL_SYMBOLS, str(sym_cnt))
    tx.set_watermark(WM_TOTAL_TERMS, str(term_cnt))
    tx.set_watermark(WM_MANAGED_DOCS, str(m_cnt))
    tx.set_watermark(WM_UNMANAGED_DOCS, str(u_cnt))
    if active_model:
        reuse_vec_wm = (
            vectors_unchanged
            and tx.get_watermark(WM_EMBEDDED_MODEL) == active_model
            and tx.get_watermark(WM_EMBEDDED_SYMBOLS) is not None
        )
        if not reuse_vec_wm:
            vec_row = tx.query_one(
                "SELECT COUNT(*), COALESCE(MAX(dim), 0) FROM symbol_vectors WHERE model_name = ?",
                (active_model,),
            )
            emb_cnt = int(vec_row[0] or 0) if vec_row else 0
            emb_dim = int(vec_row[1] or 0) if vec_row else 0
            tx.set_watermark(WM_EMBEDDED_MODEL, active_model)
            tx.set_watermark(WM_EMBEDDED_SYMBOLS, str(emb_cnt))
            tx.set_watermark(WM_EMBEDDED_DIM, str(emb_dim))
            if emb_dim > 0:
                tx.set_watermark(WM_EMBEDDING_DIM, str(emb_dim))
    return sym_cnt


def _purge_file_payload(
    tx: WriteTransaction,
    file_path: str,
    *,
    existing_vector_sids: Optional[frozenset[str]] = None,
    keep_vector_sids: Optional[frozenset[str]] = None,
    stale_sym_rowids: Optional[Sequence[int]] = None,
    has_managed_doc: bool = True,
    has_unmanaged_doc: bool = True,
) -> bool:
    """Purge per-file lexical/doc rows and only stale symbol_vectors rows; returns True if symbol_vectors changed."""
    if stale_sym_rowids is not None:
        if stale_sym_rowids:
            for start in range(0, len(stale_sym_rowids), 500):
                chunk = stale_sym_rowids[start : start + 500]
                ph = ",".join("?" for _ in chunk)
                tx.execute(f"DELETE FROM postings WHERE sym_rowid IN ({ph})", chunk)
                tx.execute(f"DELETE FROM symbols WHERE sym_rowid IN ({ph})", chunk)
    else:
        tx.execute(
            "DELETE FROM postings WHERE sym_rowid IN (SELECT sym_rowid FROM symbols WHERE file_path = ?)",
            (file_path,),
        )
        tx.execute("DELETE FROM symbols WHERE file_path = ?", (file_path,))
    vectors_mutated = False
    if existing_vector_sids is not None and keep_vector_sids is not None:
        stale_sids = tuple(sorted(existing_vector_sids - keep_vector_sids))
        if stale_sids:
            for start in range(0, len(stale_sids), 500):
                chunk = stale_sids[start : start + 500]
                ph = ",".join("?" for _ in chunk)
                tx.execute(
                    f"DELETE FROM symbol_vectors WHERE file_path = ? AND symbol_id IN ({ph})",
                    (file_path, *chunk),
                )
            vectors_mutated = True
    else:
        tx.execute("DELETE FROM symbol_vectors WHERE file_path = ?", (file_path,))
        vectors_mutated = True
    if has_managed_doc:
        tx.execute("DELETE FROM managed_docs WHERE file_path = ?", (file_path,))
    if has_unmanaged_doc:
        tx.execute("DELETE FROM unmanaged_docs WHERE file_path = ?", (file_path,))
    return vectors_mutated


@dataclass(frozen=True, slots=True)
class _IncrementalSymbolDiffPlan:
    """In-place symbol/posting diff plan eliminating B-tree churn on small incremental edits."""

    keep_sym_sids_by_file: dict[str, set[str]]
    stale_sym_rowids_by_file: dict[str, list[int]]
    sym_line_updates: list[tuple[int, int, int]]
    sym_full_updates: list[tuple[object, ...]]
    postings_to_delete: list[tuple[str, int]]
    postings_to_update: list[tuple[int, int, int, int, str, int]]
    postings_to_insert: list[tuple[str, int, int, int, int, int]]
    removed_diff_terms: set[str]
    added_diff_terms: set[str]
    has_len_change: bool


def _plan_incremental_symbol_diff(
    tx: WriteTransaction,
    deltas: Sequence[FileStage1Delta],
) -> _IncrementalSymbolDiffPlan:
    """Preserve unchanged symbols and diff modified same-symbol_id rows/postings in place."""
    delta_fps = tuple(d.file_path for d in deltas)
    existing_by_file: dict[str, dict[str, tuple[int, int, int, tuple[object, ...]]]] = {}
    for start in range(0, len(delta_fps), 200):
        chunk = delta_fps[start : start + 200]
        ph = ",".join("?" for _ in chunk)
        for row in tx.query_all(
            "SELECT sym_rowid, symbol_id, file_path, name, fqn, kind, language, "
            "start_line, end_line, signature, members_text, docstring, "
            "len_name, len_sig, len_members, len_doc, text_hash, file_ext "
            f"FROM symbols WHERE file_path IN ({ph})",
            chunk,
        ):
            r_fp = str(row[2])
            existing_by_file.setdefault(r_fp, {})[str(row[1])] = (
                int(row[0]),
                int(row[7]),
                int(row[8]),
                (
                    str(row[3]), str(row[4]), str(row[5]), str(row[6]),
                    str(row[9]), str(row[10]), str(row[11]),
                    int(row[12]), int(row[13]), int(row[14]), int(row[15]),
                    str(row[16]), str(row[17]),
                ),
            )

    matched: list[tuple[str, StoredSymbolRow, int, int, int, tuple[object, ...], tuple[object, ...], str]] = []
    matched_sids_by_file: dict[str, set[str]] = {}
    keep_rowids_by_file: dict[str, set[int]] = {}
    for delta in deltas:
        fp = delta.file_path
        ex_map = existing_by_file.get(fp)
        if not ex_map:
            continue
        f_ext = _extract_file_ext(fp)
        for sym in delta.symbols:
            if sym.file_path != fp:
                continue
            ex = ex_map.get(sym.symbol_id)
            if ex is None:
                continue
            rowid, old_s, old_e, ex_content = ex
            new_content = (
                sym.name, sym.fqn, sym.kind.lower(), sym.language.lower(),
                sym.signature, sym.members_text, sym.docstring,
                sym.len_name, sym.len_sig, sym.len_members, sym.len_doc,
                sym.text_hash, f_ext,
            )
            matched.append((fp, sym, rowid, old_s, old_e, ex_content, new_content, f_ext))
            matched_sids_by_file.setdefault(fp, set()).add(sym.symbol_id)
            keep_rowids_by_file.setdefault(fp, set()).add(rowid)

    ex_postings_by_rowid: dict[int, dict[str, tuple[int, int, int, int]]] = {}
    if matched:
        matched_rowids = [m[2] for m in matched]
        for start in range(0, len(matched_rowids), 500):
            chunk = matched_rowids[start : start + 500]
            ph = ",".join("?" for _ in chunk)
            for r in tx.query_all(
                f"SELECT sym_rowid, term, f_name, f_sig, f_members, f_doc FROM postings WHERE sym_rowid IN ({ph})",
                chunk,
            ):
                ex_postings_by_rowid.setdefault(int(r[0]), {})[str(r[1])] = (
                    int(r[2]), int(r[3]), int(r[4]), int(r[5]),
                )

    new_postings_by_file_sid: dict[tuple[str, str], dict[str, tuple[int, int, int, int]]] = {}
    for delta in deltas:
        m_sids = matched_sids_by_file.get(delta.file_path)
        if not m_sids:
            continue
        fp = delta.file_path
        for p in delta.postings:
            if p.symbol_id in m_sids:
                new_postings_by_file_sid.setdefault((fp, p.symbol_id), {})[p.term] = (
                    p.f_name, p.f_sig, p.f_members, p.f_doc,
                )

    sym_line_updates: list[tuple[int, int, int]] = []
    sym_full_updates: list[tuple[object, ...]] = []
    postings_to_delete: list[tuple[str, int]] = []
    postings_to_update: list[tuple[int, int, int, int, str, int]] = []
    postings_to_insert: list[tuple[str, int, int, int, int, int]] = []
    removed_diff_terms: set[str] = set()
    added_diff_terms: set[str] = set()
    has_len_change = False

    for fp, sym, rowid, old_s, old_e, ex_content, new_content, f_ext in matched:
        if ex_content != new_content:
            if ex_content[7:11] != new_content[7:11]:
                has_len_change = True
            sym_full_updates.append(
                (
                    sym.name, sym.fqn, sym.kind.lower(), sym.language.lower(),
                    sym.start_line, sym.end_line, sym.signature, sym.members_text, sym.docstring,
                    sym.len_name, sym.len_sig, sym.len_members, sym.len_doc, sym.text_hash, f_ext,
                    rowid,
                )
            )
        elif old_s != sym.start_line or old_e != sym.end_line:
            sym_line_updates.append((sym.start_line, sym.end_line, rowid))

        ex_p = ex_postings_by_rowid.get(rowid) or {}
        new_p = new_postings_by_file_sid.get((fp, sym.symbol_id)) or {}
        if ex_p != new_p:
            for term, ex_cnts in ex_p.items():
                new_cnts = new_p.get(term)
                if new_cnts is None:
                    postings_to_delete.append((term, rowid))
                    removed_diff_terms.add(term)
                elif new_cnts != ex_cnts:
                    postings_to_update.append((new_cnts[0], new_cnts[1], new_cnts[2], new_cnts[3], term, rowid))
            for term, new_cnts in new_p.items():
                if term not in ex_p:
                    postings_to_insert.append((term, rowid, new_cnts[0], new_cnts[1], new_cnts[2], new_cnts[3]))
                    added_diff_terms.add(term)

    stale_sym_rowids_by_file: dict[str, list[int]] = {}
    for delta in deltas:
        fp = delta.file_path
        ex_map = existing_by_file.get(fp)
        if not ex_map:
            stale_sym_rowids_by_file[fp] = []
            continue
        kept_rids = keep_rowids_by_file.get(fp)
        if kept_rids:
            stale_sym_rowids_by_file[fp] = [ex[0] for ex in ex_map.values() if ex[0] not in kept_rids]
        else:
            stale_sym_rowids_by_file[fp] = [ex[0] for ex in ex_map.values()]
    return _IncrementalSymbolDiffPlan(
        keep_sym_sids_by_file=matched_sids_by_file,
        stale_sym_rowids_by_file=stale_sym_rowids_by_file,
        sym_line_updates=sym_line_updates,
        sym_full_updates=sym_full_updates,
        postings_to_delete=postings_to_delete,
        postings_to_update=postings_to_update,
        postings_to_insert=postings_to_insert,
        removed_diff_terms=removed_diff_terms,
        added_diff_terms=added_diff_terms,
        has_len_change=has_len_change,
    )


class KdbRepository:
    """Typed data-access facade over ModuleDatabase for knowledge-db 2.0."""

    __slots__ = ("_db",)

    def __init__(self, db: ModuleDatabase) -> None:
        self._db = db

    @property
    def db(self) -> ModuleDatabase:
        return self._db

    def read_watermarks(self) -> dict[str, str]:
        """Lightweight <0.1ms snapshot read of _yscb_watermarks only (zero table scans)."""
        with self._db.read_snapshot() as snap:
            return snap.list_watermarks()

    def read_summary(self, active_model: str) -> CorpusSummarySnapshot:
        """Lock-free O(1) corpus and watermark snapshot read using persisted count watermarks."""
        with self._db.read_snapshot() as snap:
            wms = snap.list_watermarks()
            has_corpus_wms = (
                WM_TOTAL_SYMBOLS in wms
                and WM_TOTAL_TERMS in wms
                and WM_MANAGED_DOCS in wms
                and WM_UNMANAGED_DOCS in wms
            )
            if has_corpus_wms:
                sym_cnt = int(wms[WM_TOTAL_SYMBOLS] or 0)
                term_cnt = int(wms[WM_TOTAL_TERMS] or 0)
                m_cnt = int(wms[WM_MANAGED_DOCS] or 0)
                u_cnt = int(wms[WM_UNMANAGED_DOCS] or 0)
            else:
                sym_cnt = int((snap.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
                term_cnt = int((snap.query_one("SELECT COUNT(DISTINCT term) FROM postings") or (0,))[0] or 0)
                m_cnt = int((snap.query_one("SELECT COUNT(*) FROM managed_docs") or (0,))[0] or 0)
                u_cnt = int((snap.query_one("SELECT COUNT(*) FROM unmanaged_docs") or (0,))[0] or 0)

            if not active_model:
                emb_cnt = 0
                emb_dim = 0
            elif wms.get(WM_EMBEDDED_MODEL) == active_model and WM_EMBEDDED_SYMBOLS in wms:
                emb_cnt = int(wms[WM_EMBEDDED_SYMBOLS] or 0)
                emb_dim = int(wms.get(WM_EMBEDDED_DIM, "0") or 0)
            else:
                vec_row = snap.query_one(
                    "SELECT COUNT(*), COALESCE(MAX(dim), 0) FROM symbol_vectors WHERE model_name = ?",
                    (active_model,),
                )
                emb_cnt = int(vec_row[0] or 0) if vec_row else 0
                emb_dim = int(vec_row[1] or 0) if vec_row else 0
            return CorpusSummarySnapshot(
                total_symbols=sym_cnt,
                total_postings_terms=term_cnt,
                managed_doc_count=m_cnt,
                unmanaged_doc_count=u_cnt,
                embedded_symbols=emb_cnt,
                embedding_dim=emb_dim,
                watermarks=wms,
            )

    def read_all_space_counts(self, space_ids: Sequence[str]) -> dict[str, tuple[int, int, int, int]]:
        """Return {space_id: (files, symbols, managed_docs, unmanaged_docs)} via GROUP BY queries."""
        uniq = tuple(dict.fromkeys(space_ids))
        if not uniq:
            return {}
        f_map: dict[str, int] = {}
        s_map: dict[str, int] = {}
        m_map: dict[str, int] = {}
        u_map: dict[str, int] = {}
        ph = ",".join("?" for _ in uniq)
        with self._db.read_snapshot() as snap:
            for r in snap.query_all(
                f"SELECT space_id, COUNT(*) FROM file_spaces WHERE space_id IN ({ph}) GROUP BY space_id",
                uniq,
            ):
                f_map[str(r[0])] = int(r[1] or 0)
            for r in snap.query_all(
                "SELECT fs.space_id, COUNT(*) FROM symbols s "
                f"JOIN file_spaces fs ON s.file_path = fs.file_path WHERE fs.space_id IN ({ph}) GROUP BY fs.space_id",
                uniq,
            ):
                s_map[str(r[0])] = int(r[1] or 0)
            for r in snap.query_all(
                "SELECT fs.space_id, COUNT(*) FROM managed_docs d "
                f"JOIN file_spaces fs ON d.file_path = fs.file_path WHERE fs.space_id IN ({ph}) GROUP BY fs.space_id",
                uniq,
            ):
                m_map[str(r[0])] = int(r[1] or 0)
            for r in snap.query_all(
                "SELECT fs.space_id, COUNT(*) FROM unmanaged_docs d "
                f"JOIN file_spaces fs ON d.file_path = fs.file_path WHERE fs.space_id IN ({ph}) GROUP BY fs.space_id",
                uniq,
            ):
                u_map[str(r[0])] = int(r[1] or 0)
        return {
            sp_id: (f_map.get(sp_id, 0), s_map.get(sp_id, 0), m_map.get(sp_id, 0), u_map.get(sp_id, 0))
            for sp_id in uniq
        }

    def read_space_counts(self, space_id: str) -> tuple[int, int, int, int]:
        """Return (files, symbols, managed_docs, unmanaged_docs) for a single space_id."""
        with self._db.read_snapshot() as snap:
            f_cnt = int((snap.query_one("SELECT COUNT(*) FROM file_spaces WHERE space_id = ?", (space_id,)) or (0,))[0] or 0)
            s_cnt = int(
                (
                    snap.query_one(
                        "SELECT COUNT(*) FROM symbols s JOIN file_spaces fs ON s.file_path = fs.file_path WHERE fs.space_id = ?",
                        (space_id,),
                    )
                    or (0,)
                )[0]
                or 0
            )
            m_cnt = int(
                (
                    snap.query_one(
                        "SELECT COUNT(*) FROM managed_docs d JOIN file_spaces fs ON d.file_path = fs.file_path WHERE fs.space_id = ?",
                        (space_id,),
                    )
                    or (0,)
                )[0]
                or 0
            )
            u_cnt = int(
                (
                    snap.query_one(
                        "SELECT COUNT(*) FROM unmanaged_docs d JOIN file_spaces fs ON d.file_path = fs.file_path WHERE fs.space_id = ?",
                        (space_id,),
                    )
                    or (0,)
                )[0]
                or 0
            )
            return (f_cnt, s_cnt, m_cnt, u_cnt)


    def apply_stage1_delta(
        self,
        *,
        deltas: Sequence[FileStage1Delta],
        deleted_files: Sequence[str],
        active_model: str,
        watermarks: Mapping[str, str],
        full_rebuild: bool = False,
        target_spaces_only: Optional[tuple[str, ...]] = None,
        reuse_vectors: bool = True,
    ) -> tuple[int, int]:
        """Commit Stage 1 lexical/doc tables and fqn-keyed vector reuse via executemany."""
        reused_total = 0
        bulk_clean_rebuild = full_rebuild and not target_spaces_only
        with self._db.write_transaction() as tx:
            touched_fps = sorted({*deleted_files, *(d.file_path for d in deltas)})
            delta_fps = tuple(dict.fromkeys(d.file_path for d in deltas))
            use_inc_sym_diff = (
                (not bulk_clean_rebuild)
                and (not full_rebuild)
                and bool(deltas)
                and (len(deltas) <= _MAX_INCREMENTAL_DELTA_FILES)
                and (len(delta_fps) == len(deltas))
            )
            diff_plan: Optional[_IncrementalSymbolDiffPlan] = (
                _plan_incremental_symbol_diff(tx, deltas) if use_inc_sym_diff else None
            )
            keep_sym_sids_by_file = diff_plan.keep_sym_sids_by_file if diff_plan is not None else {}
            stale_sym_rowids_by_file = diff_plan.stale_sym_rowids_by_file if diff_plan is not None else {}

            use_inc_term_cnt = (not full_rebuild) and (len(touched_fps) <= _MAX_INCREMENTAL_DELTA_FILES)
            prev_term_raw = tx.get_watermark(WM_TOTAL_TERMS) if use_inc_term_cnt else None
            old_terms: set[str] = set()
            if prev_term_raw is not None and touched_fps:
                if diff_plan is not None:
                    old_terms.update(diff_plan.removed_diff_terms)
                    if deleted_files:
                        del_uniq = tuple(dict.fromkeys(deleted_files))
                        for start in range(0, len(del_uniq), 200):
                            chunk = del_uniq[start : start + 200]
                            ph = ",".join("?" for _ in chunk)
                            for r in tx.query_all(
                                "SELECT DISTINCT term FROM postings "
                                f"WHERE sym_rowid IN (SELECT sym_rowid FROM symbols WHERE file_path IN ({ph}))",
                                chunk,
                            ):
                                old_terms.add(str(r[0]))
                    all_stale_rids = [rid for rids in stale_sym_rowids_by_file.values() for rid in rids]
                    for start in range(0, len(all_stale_rids), 500):
                        chunk = all_stale_rids[start : start + 500]
                        ph = ",".join("?" for _ in chunk)
                        for r in tx.query_all(
                            f"SELECT DISTINCT term FROM postings WHERE sym_rowid IN ({ph})",
                            chunk,
                        ):
                            old_terms.add(str(r[0]))
                else:
                    for start in range(0, len(touched_fps), 200):
                        chunk = touched_fps[start : start + 200]
                        ph = ",".join("?" for _ in chunk)
                        for r in tx.query_all(
                            "SELECT DISTINCT term FROM postings "
                            f"WHERE sym_rowid IN (SELECT sym_rowid FROM symbols WHERE file_path IN ({ph}))",
                            chunk,
                        ):
                            old_terms.add(str(r[0]))

            existing_mdoc_fps: set[str] = set()
            existing_udoc_fps: set[str] = set()
            if not bulk_clean_rebuild and delta_fps:
                for start in range(0, len(delta_fps), 200):
                    chunk = delta_fps[start : start + 200]
                    ph = ",".join("?" for _ in chunk)
                    for r in tx.query_all(f"SELECT file_path FROM managed_docs WHERE file_path IN ({ph})", chunk):
                        existing_mdoc_fps.add(str(r[0]))
                    for r in tx.query_all(f"SELECT file_path FROM unmanaged_docs WHERE file_path IN ({ph})", chunk):
                        existing_udoc_fps.add(str(r[0]))
            delta_touched_prev_managed = (not full_rebuild) and (not deleted_files) and bool(existing_mdoc_fps)
            bulk_reuse_map: dict[tuple[str, str, str, str], tuple[int, bytes]] = {}
            if bulk_clean_rebuild:
                if reuse_vectors:
                    for row in tx.query_all(
                        "SELECT file_path, fqn, kind, text_hash, dim, vector_blob "
                        "FROM symbol_vectors WHERE model_name = ?",
                        (active_model,),
                    ):
                        bulk_reuse_map[(str(row[0]), str(row[1]), str(row[2]), str(row[3]))] = (
                            int(row[4]),
                            bytes(row[5]),
                        )
                tx.execute("DELETE FROM postings")
                tx.execute("DELETE FROM symbols")
                tx.execute("DELETE FROM file_spaces")
                tx.execute("DELETE FROM managed_docs")
                tx.execute("DELETE FROM unmanaged_docs")
                tx.execute("DELETE FROM symbol_vectors")
            elif full_rebuild and target_spaces_only:
                for sp_id in target_spaces_only:
                    self._remove_space_files_tx(tx, sp_id)

            vector_changed_fps: set[str] = set()
            keep_vec_sids_by_file: dict[str, set[str]] = {}
            existing_vec_sids_by_file: dict[str, set[str]] = {}
            if not bulk_clean_rebuild:
                for del_fp in deleted_files:
                    if target_spaces_only:
                        for sp_id in target_spaces_only:
                            tx.execute(
                                "DELETE FROM file_spaces WHERE file_path = ? AND space_id = ?",
                                (del_fp, sp_id),
                            )
                        rem = tx.query_one("SELECT COUNT(*) FROM file_spaces WHERE file_path = ?", (del_fp,))
                        if rem is None or int(rem[0] or 0) == 0:
                            _purge_file_payload(tx, del_fp)
                        vector_changed_fps.add(del_fp)
                    else:
                        tx.execute("DELETE FROM file_spaces WHERE file_path = ?", (del_fp,))
                        _purge_file_payload(tx, del_fp)
                        vector_changed_fps.add(del_fp)

                existing_spaces_by_file: dict[str, set[str]] = {}
                if deltas:
                    delta_fps = tuple(dict.fromkeys(d.file_path for d in deltas))
                    for start in range(0, len(delta_fps), 200):
                        chunk = delta_fps[start : start + 200]
                        ph = ",".join("?" for _ in chunk)
                        for r_fs in tx.query_all(
                            f"SELECT file_path, space_id FROM file_spaces WHERE file_path IN ({ph})",
                            chunk,
                        ):
                            existing_spaces_by_file.setdefault(str(r_fs[0]), set()).add(str(r_fs[1]))

                if reuse_vectors and deltas:
                    delta_fps = tuple(dict.fromkeys(d.file_path for d in deltas))
                    existing_meta_by_sid: dict[str, tuple[str, str, str, str, str]] = {}
                    existing_fqn_keys_by_file: dict[str, set[tuple[str, str, str]]] = {}
                    for start in range(0, len(delta_fps), 200):
                        chunk = delta_fps[start : start + 200]
                        ph = ",".join("?" for _ in chunk)
                        for row in tx.query_all(
                            "SELECT symbol_id, file_path, fqn, name, kind, text_hash, model_name "
                            f"FROM symbol_vectors WHERE file_path IN ({ph})",
                            chunk,
                        ):
                            r_sid = str(row[0])
                            r_fp = str(row[1])
                            r_fqn = str(row[2])
                            r_name = str(row[3])
                            r_kind = str(row[4])
                            r_hash = str(row[5])
                            r_model = str(row[6])
                            existing_vec_sids_by_file.setdefault(r_fp, set()).add(r_sid)
                            if r_model == active_model:
                                existing_meta_by_sid[r_sid] = (r_fp, r_fqn, r_name, r_kind, r_hash)
                                existing_fqn_keys_by_file.setdefault(r_fp, set()).add((r_fqn, r_kind, r_hash))

                    need_blob_fps: list[str] = []
                    seen_blob_fps: set[str] = set()
                    for delta in deltas:
                        fp = delta.file_path
                        keep_sids: set[str] = set()
                        fqn_keys = existing_fqn_keys_by_file.get(fp)
                        for sym in delta.symbols:
                            kind_low = sym.kind.lower()
                            prev_meta = existing_meta_by_sid.get(sym.symbol_id)
                            if prev_meta is not None and prev_meta == (fp, sym.fqn, sym.name, kind_low, sym.text_hash):
                                keep_sids.add(sym.symbol_id)
                            elif fqn_keys and (
                                (sym.fqn, sym.kind, sym.text_hash) in fqn_keys
                                or (sym.fqn, kind_low, sym.text_hash) in fqn_keys
                            ):
                                if fp not in seen_blob_fps:
                                    seen_blob_fps.add(fp)
                                    need_blob_fps.append(fp)
                        keep_vec_sids_by_file[fp] = keep_sids

                    for start in range(0, len(need_blob_fps), 200):
                        chunk = need_blob_fps[start : start + 200]
                        ph = ",".join("?" for _ in chunk)
                        for row in tx.query_all(
                            "SELECT file_path, fqn, kind, text_hash, dim, vector_blob "
                            f"FROM symbol_vectors WHERE model_name = ? AND file_path IN ({ph})",
                            (active_model, *chunk),
                        ):
                            bulk_reuse_map[(str(row[0]), str(row[1]), str(row[2]), str(row[3]))] = (
                                int(row[4]),
                                bytes(row[5]),
                            )

                fs_unchanged_fps: set[str] = set()
                for delta in deltas:
                    fp = delta.file_path
                    stale_rids = stale_sym_rowids_by_file.get(fp) if use_inc_sym_diff else None
                    if reuse_vectors:
                        mutated_v = _purge_file_payload(
                            tx,
                            fp,
                            existing_vector_sids=frozenset(existing_vec_sids_by_file.get(fp, ())),
                            keep_vector_sids=frozenset(keep_vec_sids_by_file.get(fp, ())),
                            stale_sym_rowids=stale_rids,
                            has_managed_doc=(fp in existing_mdoc_fps),
                            has_unmanaged_doc=(fp in existing_udoc_fps),
                        )
                    else:
                        mutated_v = _purge_file_payload(
                            tx,
                            fp,
                            stale_sym_rowids=stale_rids,
                            has_managed_doc=(fp in existing_mdoc_fps),
                            has_unmanaged_doc=(fp in existing_udoc_fps),
                        )
                    if mutated_v:
                        vector_changed_fps.add(fp)
                    old_sps = existing_spaces_by_file.get(fp, set())
                    new_sps = set(delta.spaces)
                    if target_spaces_only:
                        if not new_sps.issubset(old_sps):
                            vector_changed_fps.add(fp)
                        else:
                            fs_unchanged_fps.add(fp)
                    elif old_sps != new_sps:
                        vector_changed_fps.add(fp)
                        tx.execute("DELETE FROM file_spaces WHERE file_path = ?", (fp,))
                    else:
                        fs_unchanged_fps.add(fp)
            else:
                fs_unchanged_fps = set()

            fs_rows: list[tuple[str, str]] = []
            sym_rows: list[tuple[object, ...]] = []
            vec_rows: list[tuple[object, ...]] = []
            raw_postings: list[tuple[str, str, int, int, int, int]] = []
            mdoc_rows: list[tuple[object, ...]] = []
            udoc_rows: list[tuple[object, ...]] = []

            for delta in deltas:
                fp = delta.file_path
                f_ext = _extract_file_ext(fp)
                if fp not in fs_unchanged_fps:
                    for sp_id in delta.spaces:
                        fs_rows.append((fp, sp_id))
                keep_syms = keep_sym_sids_by_file.get(fp)
                for sym in delta.symbols:
                    kind_low = sym.kind.lower()
                    lang_low = sym.language.lower()
                    if not (keep_syms and sym.symbol_id in keep_syms):
                        sym_rows.append(
                            (
                                sym.symbol_id, sym.file_path, sym.name, sym.fqn, kind_low, lang_low,
                                sym.start_line, sym.end_line, sym.signature, sym.members_text, sym.docstring,
                                sym.len_name, sym.len_sig, sym.len_members, sym.len_doc, sym.text_hash, f_ext,
                            )
                        )
                    if not bulk_clean_rebuild and sym.symbol_id in keep_vec_sids_by_file.get(fp, ()):
                        reused_total += 1
                    else:
                        cached = bulk_reuse_map.get((sym.file_path, sym.fqn, sym.kind, sym.text_hash))
                        if cached is None and kind_low != sym.kind:
                            cached = bulk_reuse_map.get((sym.file_path, sym.fqn, kind_low, sym.text_hash))
                        if cached is not None:
                            dim, blob = cached
                            vec_rows.append(
                                (sym.symbol_id, sym.file_path, sym.fqn, sym.name, kind_low, sym.text_hash, active_model, dim, blob)
                            )
                            vector_changed_fps.add(fp)
                            reused_total += 1
                if keep_syms:
                    for p in delta.postings:
                        if p.symbol_id not in keep_syms:
                            raw_postings.append((p.term, p.symbol_id, p.f_name, p.f_sig, p.f_members, p.f_doc))
                else:
                    for p in delta.postings:
                        raw_postings.append((p.term, p.symbol_id, p.f_name, p.f_sig, p.f_members, p.f_doc))
                if delta.managed_doc is not None:
                    md = delta.managed_doc
                    mdoc_rows.append(
                        (
                            md.file_path, md.doc_type, md.status,
                            md.source_paths_json, md.related_docs_json, md.last_updated,
                            md.header_issues_json, md.doc_refs_json, md.content_hash,
                        )
                    )
                elif delta.unmanaged_doc is not None:
                    ud = delta.unmanaged_doc
                    udoc_rows.append((ud.file_path, ud.title, ud.frontmatter_kind, ud.content_hash))

            if diff_plan is not None:
                if diff_plan.sym_line_updates:
                    tx.executemany(
                        "UPDATE symbols SET start_line = ?, end_line = ? WHERE sym_rowid = ?",
                        diff_plan.sym_line_updates,
                    )
                if diff_plan.sym_full_updates:
                    tx.executemany(
                        "UPDATE symbols SET name = ?, fqn = ?, kind = ?, language = ?, "
                        "start_line = ?, end_line = ?, signature = ?, members_text = ?, docstring = ?, "
                        "len_name = ?, len_sig = ?, len_members = ?, len_doc = ?, text_hash = ?, file_ext = ? "
                        "WHERE sym_rowid = ?",
                        diff_plan.sym_full_updates,
                    )
                if diff_plan.postings_to_delete:
                    tx.executemany(
                        "DELETE FROM postings WHERE term = ? AND sym_rowid = ?",
                        diff_plan.postings_to_delete,
                    )
                if diff_plan.postings_to_update:
                    tx.executemany(
                        "UPDATE postings SET f_name = ?, f_sig = ?, f_members = ?, f_doc = ? "
                        "WHERE term = ? AND sym_rowid = ?",
                        diff_plan.postings_to_update,
                    )
            if fs_rows:
                tx.executemany("INSERT OR IGNORE INTO file_spaces (file_path, space_id) VALUES (?, ?)", fs_rows)
            if sym_rows:
                tx.executemany(
                    "INSERT INTO symbols (symbol_id, file_path, name, fqn, kind, language, "
                    "start_line, end_line, signature, members_text, docstring, "
                    "len_name, len_sig, len_members, len_doc, text_hash, file_ext) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    sym_rows,
                )
            if vec_rows:
                tx.executemany(
                    "INSERT OR REPLACE INTO symbol_vectors "
                    "(symbol_id, file_path, fqn, name, kind, text_hash, model_name, dim, vector_blob) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    vec_rows,
                )
            post_rows: list[tuple[str, int, int, int, int, int]] = []
            if raw_postings:
                sym_rowid_map: dict[str, int] = {}
                if bulk_clean_rebuild:
                    for r in tx.query_all("SELECT symbol_id, sym_rowid FROM symbols"):
                        sym_rowid_map[str(r[0])] = int(r[1])
                else:
                    posting_fps = tuple(dict.fromkeys(d.file_path for d in deltas if d.postings))
                    for start in range(0, len(posting_fps), 200):
                        chunk = posting_fps[start : start + 200]
                        ph = ",".join("?" for _ in chunk)
                        for r in tx.query_all(
                            f"SELECT symbol_id, sym_rowid FROM symbols WHERE file_path IN ({ph})",
                            chunk,
                        ):
                            sym_rowid_map[str(r[0])] = int(r[1])
                missing_sids = tuple(
                    dict.fromkeys(p[1] for p in raw_postings if p[1] not in sym_rowid_map)
                )
                for start in range(0, len(missing_sids), 200):
                    chunk = missing_sids[start : start + 200]
                    ph = ",".join("?" for _ in chunk)
                    for r in tx.query_all(
                        f"SELECT symbol_id, sym_rowid FROM symbols WHERE symbol_id IN ({ph})",
                        chunk,
                    ):
                        sym_rowid_map[str(r[0])] = int(r[1])
                post_rows = [
                    (term, sym_rowid_map[sid], fn, fs, fm, fd)
                    for term, sid, fn, fs, fm, fd in raw_postings
                    if sid in sym_rowid_map
                ]

            known_term_cnt: Optional[int] = None
            if prev_term_raw is not None:
                new_terms = {p[0] for p in post_rows}
                if diff_plan is not None and diff_plan.added_diff_terms:
                    new_terms.update(diff_plan.added_diff_terms)
                probe_terms = sorted(old_terms | new_terms)
                if not probe_terms:
                    known_term_cnt = max(0, int(prev_term_raw or 0))
                else:
                    still_present: set[str] = set()
                    for start in range(0, len(probe_terms), 500):
                        chunk = probe_terms[start : start + 500]
                        ph = ",".join("?" for _ in chunk)
                        for r in tx.query_all(f"SELECT DISTINCT term FROM postings WHERE term IN ({ph})", chunk):
                            still_present.add(str(r[0]))
                    known_term_cnt = max(
                        0,
                        int(prev_term_raw or 0) - len(old_terms - still_present) + len(new_terms - still_present),
                    )

            all_insert_postings = (
                [*post_rows, *diff_plan.postings_to_insert]
                if (diff_plan is not None and diff_plan.postings_to_insert)
                else post_rows
            )
            if all_insert_postings:
                tx.executemany(
                    "INSERT INTO postings (term, sym_rowid, f_name, f_sig, f_members, f_doc) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    all_insert_postings,
                )
            if mdoc_rows:
                tx.executemany(
                    "INSERT INTO managed_docs (file_path, doc_type, status, "
                    "source_paths_json, related_docs_json, last_updated, header_issues_json, "
                    "doc_refs_json, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    mdoc_rows,
                )
            if udoc_rows:
                tx.executemany(
                    "INSERT INTO unmanaged_docs (file_path, title, frontmatter_kind, content_hash) "
                    "VALUES (?, ?, ?, ?)",
                    udoc_rows,
                )

            syms_content_unchanged = (
                diff_plan is not None
                and (not diff_plan.has_len_change)
                and (not deleted_files)
                and (not sym_rows)
                and (not any(stale_sym_rowids_by_file.values()))
                and (tx.get_watermark(WM_AVGDL_NAME) is not None)
            )
            if not syms_content_unchanged:
                _refresh_avgdl_watermarks(tx)
            total_syms = _refresh_corpus_count_watermarks(
                tx,
                active_model,
                known_term_cnt=known_term_cnt,
                vectors_unchanged=(not bulk_clean_rebuild and not full_rebuild and not vector_changed_fps),
            )
            has_non_plan_change = bool(
                full_rebuild
                or deleted_files
                or delta_touched_prev_managed
                or any(
                    d.managed_doc is not None
                    or not d.spaces
                    or any(not is_plans_space_id(sp) for sp in d.spaces)
                    for d in deltas
                )
            )
            if has_non_plan_change:
                tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, "0")
                tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, "")
            for k, v in watermarks.items():
                tx.set_watermark(k, v)
            new_gen = int(tx.mark_generation_bumped().value)
            _record_vector_delta_log(tx, new_gen, None if full_rebuild else sorted(vector_changed_fps))
            return (reused_total, total_syms)

    def _remove_space_files_tx(self, tx: WriteTransaction, space_id: str) -> int:
        rows = tx.query_all("SELECT file_path FROM file_spaces WHERE space_id = ?", (space_id,))
        tx.execute("DELETE FROM file_spaces WHERE space_id = ?", (space_id,))
        purged = 0
        for row in rows:
            fp = str(row[0])
            rem = tx.query_one("SELECT COUNT(*) FROM file_spaces WHERE file_path = ?", (fp,))
            if rem is None or int(rem[0] or 0) == 0:
                _purge_file_payload(tx, fp)
                purged += 1
        return purged


    def clean_all(self) -> int:
        """Delete all indexed rows and reset all watermarks; returns removed symbol count."""
        with self._db.read_snapshot() as snap:
            all_wm_keys = tuple(snap.list_watermarks().keys())
        with self._db.write_transaction() as tx:
            removed = int((tx.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
            tx.execute("DELETE FROM postings")
            tx.execute("DELETE FROM symbols")
            tx.execute("DELETE FROM symbol_vectors")
            tx.execute("DELETE FROM file_spaces")
            tx.execute("DELETE FROM managed_docs")
            tx.execute("DELETE FROM unmanaged_docs")
            for k in all_wm_keys:
                if k.startswith("space_gen:"):
                    tx.delete_watermark(k)
            tx.delete_watermark(WM_CONFIG_HASH)
            tx.set_watermark(WM_EMBEDDING_DIM, "0")
            tx.set_watermark(WM_ACKED_AST_GEN, "0")
            tx.set_watermark(WM_STAGE2_STARTED_AT_MS, "0")
            tx.set_watermark(WM_STAGE2_HEARTBEAT_MS, "0")
            tx.set_watermark(WM_STAGE2_PHASE, "idle")
            tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, "0")
            tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, "")
            tx.set_watermark(WM_TOTAL_SYMBOLS, "0")
            tx.set_watermark(WM_TOTAL_TERMS, "0")
            tx.set_watermark(WM_MANAGED_DOCS, "0")
            tx.set_watermark(WM_UNMANAGED_DOCS, "0")
            tx.set_watermark(WM_EMBEDDED_SYMBOLS, "0")
            tx.set_watermark(WM_EMBEDDED_DIM, "0")
            tx.set_watermark(WM_EMBEDDED_MODEL, "")
            _refresh_avgdl_watermarks(tx)
            new_gen = int(tx.mark_generation_bumped().value)
            _record_vector_delta_log(tx, new_gen, None)
            return removed

    def clean_space(self, space_id: str, space_wm_key: str) -> int:
        """Remove a single space association and purge only zero-ref orphan files."""
        with self._db.write_transaction() as tx:
            had_managed_in_space = (
                tx.query_one(
                    "SELECT 1 FROM file_spaces fs JOIN managed_docs m ON m.file_path = fs.file_path "
                    "WHERE fs.space_id = ? LIMIT 1",
                    (space_id,),
                )
                is not None
            )
            purged_files = self._remove_space_files_tx(tx, space_id)
            tx.delete_watermark(space_wm_key)
            if not is_plans_space_id(space_id) or had_managed_in_space:
                tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, "0")
                tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, "")
            _refresh_avgdl_watermarks(tx)
            active_model = tx.get_watermark(WM_EMBEDDING_MODEL) or tx.get_watermark(WM_EMBEDDED_MODEL) or ""
            _refresh_corpus_count_watermarks(tx, active_model)
            new_gen = int(tx.mark_generation_bumped().value)
            _record_vector_delta_log(tx, new_gen, None)
            return purged_files

    def clear_vectors_for_model_switch(self, new_model: str) -> None:
        """Clear symbol_vectors when embedding_model changes without rebuilding lexical postings."""
        with self._db.write_transaction() as tx:
            tx.execute("DELETE FROM symbol_vectors WHERE model_name != ?", (new_model,))
            vec_row = tx.query_one(
                "SELECT COUNT(*), COALESCE(MAX(dim), 0) FROM symbol_vectors WHERE model_name = ?",
                (new_model,),
            )
            emb_cnt = int(vec_row[0] or 0) if vec_row else 0
            emb_dim = int(vec_row[1] or 0) if vec_row else 0
            tx.set_watermark(WM_EMBEDDING_MODEL, new_model)
            tx.set_watermark(WM_EMBEDDING_DIM, str(emb_dim))
            tx.set_watermark(WM_EMBEDDED_MODEL, new_model)
            tx.set_watermark(WM_EMBEDDED_SYMBOLS, str(emb_cnt))
            tx.set_watermark(WM_EMBEDDED_DIM, str(emb_dim))
            new_gen = int(tx.mark_generation_bumped().value)
            _record_vector_delta_log(tx, new_gen, None)

    def list_missing_vector_inputs(self, active_model: str, *, limit: int = 0) -> tuple[MissingVectorInput, ...]:
        """Return lightweight symbol inputs lacking a (symbol_id, model_name, text_hash) vector row."""
        sql = (
            "SELECT s.symbol_id, s.file_path, s.fqn, s.name, s.kind, "
            "s.signature, substr(s.docstring, 1, 400), s.text_hash "
            "FROM symbols s LEFT JOIN symbol_vectors v "
            "ON s.symbol_id = v.symbol_id AND v.model_name = ? AND v.text_hash = s.text_hash "
            "WHERE v.symbol_id IS NULL ORDER BY s.file_path, s.start_line"
        )
        params: tuple[object, ...] = (active_model,)
        if limit > 0:
            sql = f"{sql} LIMIT ?"
            params = (active_model, limit)
        with self._db.read_snapshot() as snap:
            rows = snap.query_all(sql, params)
            return tuple(
                MissingVectorInput(
                    symbol_id=str(r[0]), file_path=str(r[1]), fqn=str(r[2]), name=str(r[3]),
                    kind=str(r[4]), signature=str(r[5]), docstring_head=str(r[6]), text_hash=str(r[7]),
                )
                for r in rows
            )

    def list_symbols_missing_vectors(self, active_model: str, *, limit: int = 0) -> tuple[StoredSymbolRow, ...]:
        """Return symbols lacking a matching (symbol_id, model_name, text_hash) vector row."""
        sql = (
            "SELECT s.symbol_id, s.file_path, s.name, s.fqn, s.kind, s.language, "
            "s.start_line, s.end_line, s.signature, s.members_text, s.docstring, "
            "s.len_name, s.len_sig, s.len_members, s.len_doc, s.text_hash "
            "FROM symbols s LEFT JOIN symbol_vectors v "
            "ON s.symbol_id = v.symbol_id AND v.model_name = ? AND v.text_hash = s.text_hash "
            "WHERE v.symbol_id IS NULL ORDER BY s.file_path, s.start_line"
        )
        params: tuple[object, ...] = (active_model,)
        if limit > 0:
            sql = f"{sql} LIMIT ?"
            params = (active_model, limit)
        with self._db.read_snapshot() as snap:
            rows = snap.query_all(sql, params)
            return tuple(
                StoredSymbolRow(
                    symbol_id=str(r[0]), file_path=str(r[1]), name=str(r[2]), fqn=str(r[3]),
                    kind=str(r[4]), language=str(r[5]), start_line=int(r[6]), end_line=int(r[7]),
                    signature=str(r[8]), members_text=str(r[9]), docstring=str(r[10]),
                    len_name=int(r[11]), len_sig=int(r[12]), len_members=int(r[13]), len_doc=int(r[14]),
                    text_hash=str(r[15]),
                )
                for r in rows
            )

    def count_missing_vectors(self, active_model: str) -> tuple[int, int]:
        """Return (missing_count, total_symbols) in O(1)/indexed scan for DN-32 coverage check."""
        with self._db.read_snapshot() as snap:
            total = int((snap.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
            if total == 0:
                return (0, 0)
            matched = int(
                (
                    snap.query_one(
                        "SELECT COUNT(*) FROM symbols s JOIN symbol_vectors v "
                        "ON s.symbol_id = v.symbol_id AND v.model_name = ? AND v.text_hash = s.text_hash",
                        (active_model,),
                    )
                    or (0,)
                )[0]
                or 0
            )
            return (max(0, total - matched), total)

    def upsert_vectors_batch(
        self,
        rows: Sequence[StoredVectorRow],
        *,
        active_model: str,
        dim: int,
        heartbeat_ms: Optional[int] = None,
    ) -> int:
        """Persist a micro-batch of ONNX float16 vectors via executemany in a short write tx."""
        if not rows and heartbeat_ms is None:
            return 0
        with self._db.write_transaction() as tx:
            if rows:
                tx.executemany(
                    "INSERT OR REPLACE INTO symbol_vectors "
                    "(symbol_id, file_path, fqn, name, kind, text_hash, model_name, dim, vector_blob) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            row.symbol_id, row.file_path, row.fqn, row.name, row.kind.lower(),
                            row.text_hash, row.model_name, row.dim, row.vector_blob,
                        )
                        for row in rows
                    ],
                )
                vec_row = tx.query_one(
                    "SELECT COUNT(*), COALESCE(MAX(dim), 0) FROM symbol_vectors WHERE model_name = ?",
                    (active_model,),
                )
                emb_cnt = int(vec_row[0] or 0) if vec_row else 0
                emb_dim = int(vec_row[1] or 0) if vec_row else dim
                tx.set_watermark(WM_EMBEDDED_MODEL, active_model)
                tx.set_watermark(WM_EMBEDDED_SYMBOLS, str(emb_cnt))
                tx.set_watermark(WM_EMBEDDED_DIM, str(emb_dim))
                new_gen = int(tx.mark_generation_bumped().value)
                _record_vector_delta_log(tx, new_gen, sorted({row.file_path for row in rows}))
            if dim > 0:
                tx.set_watermark(WM_EMBEDDING_MODEL, active_model)
                tx.set_watermark(WM_EMBEDDING_DIM, str(dim))
            if heartbeat_ms is not None:
                tx.set_watermark(WM_STAGE2_HEARTBEAT_MS, str(heartbeat_ms))
        return len(rows)

    def set_stage2_state(
        self,
        *,
        phase: Stage2Phase,
        started_at_ms: Optional[int] = None,
        heartbeat_ms: Optional[int] = None,
    ) -> None:
        """Atomically update Stage 2 phase and heartbeat watermarks."""
        with self._db.write_transaction() as tx:
            tx.set_watermark(WM_STAGE2_PHASE, phase)
            if started_at_ms is not None:
                tx.set_watermark(WM_STAGE2_STARTED_AT_MS, str(started_at_ms))
            if heartbeat_ms is not None:
                tx.set_watermark(WM_STAGE2_HEARTBEAT_MS, str(heartbeat_ms))

    def stamp_docs_check_gen(self, ast_generation: int, *, spaces_sig: Optional[str] = None) -> None:
        """Stamp last_docs_check_gen (and optional non-plan space signature) after full docs check."""
        with self._db.write_transaction() as tx:
            tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, str(ast_generation))
            if ast_generation <= 0:
                tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, "")
            elif spaces_sig is not None:
                tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, spaces_sig)

    def _append_symbol_filters(
        self,
        where_parts: list[str],
        params: list[object],
        *,
        spaces: Sequence[str],
        langs: Sequence[str],
        kinds: Sequence[str],
        ftypes: Sequence[str],
    ) -> None:
        if spaces:
            sp_ph = ",".join("?" for _ in spaces)
            where_parts.append(
                f"EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = s.file_path AND fs.space_id IN ({sp_ph}))"
            )
            params.extend(spaces)
        if langs:
            l_ph = ",".join("?" for _ in langs)
            where_parts.append(f"s.language IN ({l_ph})")
            params.extend(x.lower() for x in langs)
        if kinds:
            k_ph = ",".join("?" for _ in kinds)
            where_parts.append(f"s.kind IN ({k_ph})")
            params.extend(x.lower() for x in kinds)
        if ftypes:
            simple_exts: list[str] = []
            dotted_exts: list[str] = []
            for raw_ext in ftypes:
                norm = raw_ext.lower().lstrip(".")
                if not norm:
                    continue
                if "." in norm:
                    dotted_exts.append(norm)
                else:
                    simple_exts.append(norm)
            ext_clauses: list[str] = []
            if simple_exts:
                e_ph = ",".join("?" for _ in simple_exts)
                ext_clauses.append(f"s.file_ext IN ({e_ph})")
                params.extend(simple_exts)
            for dext in dotted_exts:
                ext_clauses.append("lower(s.file_path) LIKE ?")
                params.append(f"%.{dext}")
            if ext_clauses:
                where_parts.append("(" + " OR ".join(ext_clauses) + ")")

    def query_bm25_inputs(
        self,
        *,
        terms: Sequence[str],
        spaces: Sequence[str] = (),
        langs: Sequence[str] = (),
        kinds: Sequence[str] = (),
        ftypes: Sequence[str] = (),
    ) -> tuple[tuple[Bm25CandidateDoc, ...], dict[str, int], FieldStats]:
        """Execute SARGable filter push-down selecting ONLY BM25 scoring columns (no large text blobs)."""
        if not terms:
            return ((), {}, FieldStats(total_docs=0))
        uniq_terms = tuple(dict.fromkeys(terms))
        with self._db.read_snapshot() as snap:
            wms = snap.list_watermarks()
            if WM_TOTAL_SYMBOLS in wms:
                total_docs = int(wms[WM_TOTAL_SYMBOLS] or 0)
            else:
                total_docs = int((snap.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
            stats = FieldStats(
                total_docs=total_docs,
                avgdl_name=max(1.0, float(wms.get(WM_AVGDL_NAME, "1.0") or 1.0)),
                avgdl_sig=max(1.0, float(wms.get(WM_AVGDL_SIG, "1.0") or 1.0)),
                avgdl_members=max(1.0, float(wms.get(WM_AVGDL_MEMBERS, "1.0") or 1.0)),
                avgdl_doc=max(1.0, float(wms.get(WM_AVGDL_DOC, "1.0") or 1.0)),
            )
            placeholders = ",".join("?" for _ in uniq_terms)
            df_rows = snap.query_all(
                f"SELECT term, COUNT(*) FROM postings WHERE term IN ({placeholders}) GROUP BY term",
                uniq_terms,
            )
            term_dfs = {str(r[0]): int(r[1]) for r in df_rows}

            where_parts: list[str] = [f"p.term IN ({placeholders})"]
            params: list[object] = list(uniq_terms)
            self._append_symbol_filters(where_parts, params, spaces=spaces, langs=langs, kinds=kinds, ftypes=ftypes)

            sql = (
                "SELECT p.term, s.symbol_id, p.f_name, p.f_sig, p.f_members, p.f_doc, "
                "s.name, s.fqn, s.len_name, s.len_sig, s.len_members, s.len_doc "
                "FROM postings p JOIN symbols s ON s.sym_rowid = p.sym_rowid "
                f"WHERE {' AND '.join(where_parts)}"
            )
            rows = snap.query_all(sql, tuple(params))
            meta_map: dict[str, tuple[str, str, int, int, int, int]] = {}
            tf_map: dict[str, dict[str, tuple[int, int, int, int]]] = {}
            for r in rows:
                sid = str(r[1])
                if sid not in meta_map:
                    meta_map[sid] = (str(r[6]), str(r[7]), int(r[8]), int(r[9]), int(r[10]), int(r[11]))
                tf_map.setdefault(sid, {})[str(r[0])] = (int(r[2]), int(r[3]), int(r[4]), int(r[5]))

            cands = tuple(
                Bm25CandidateDoc(
                    symbol_id=sid, name=m[0], fqn=m[1],
                    len_name=m[2], len_sig=m[3], len_members=m[4], len_doc=m[5],
                    term_field_freqs=tf_map[sid],
                )
                for sid, m in meta_map.items()
            )
            return (cands, term_dfs, stats)

    def load_symbols_by_ids(
        self,
        symbol_ids: Sequence[str],
        *,
        include_members: bool = True,
        include_docstring: bool = True,
        preloaded_file_spaces: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> tuple[dict[str, StoredSymbolRow], dict[str, tuple[str, ...]]]:
        """Hydrate StoredSymbolRow + file_spaces ONLY for final scored winner IDs."""
        uniq_ids = tuple(dict.fromkeys(symbol_ids))
        if not uniq_ids:
            return ({}, {})
        members_col = "members_text" if include_members else "''"
        doc_col = "docstring" if include_docstring else "''"
        sym_map: dict[str, StoredSymbolRow] = {}
        with self._db.read_snapshot() as snap:
            for start in range(0, len(uniq_ids), 900):
                chunk = uniq_ids[start : start + 900]
                ph = ",".join("?" for _ in chunk)
                rows = snap.query_all(
                    "SELECT symbol_id, file_path, name, fqn, kind, language, start_line, end_line, "
                    f"signature, {members_col}, {doc_col}, len_name, len_sig, len_members, len_doc, text_hash "
                    f"FROM symbols WHERE symbol_id IN ({ph})",
                    chunk,
                )
                for r in rows:
                    sid = str(r[0])
                    sym_map[sid] = StoredSymbolRow(
                        symbol_id=sid, file_path=str(r[1]), name=str(r[2]), fqn=str(r[3]),
                        kind=str(r[4]), language=str(r[5]), start_line=int(r[6]), end_line=int(r[7]),
                        signature=str(r[8]), members_text=str(r[9]), docstring=str(r[10]),
                        len_name=int(r[11]), len_sig=int(r[12]), len_members=int(r[13]), len_doc=int(r[14]),
                        text_hash=str(r[15]),
                    )
            uniq_fps = tuple({s.file_path for s in sym_map.values()})
            if preloaded_file_spaces is not None and all(fp in preloaded_file_spaces for fp in uniq_fps):
                file_spaces_map = {fp: tuple(sorted(preloaded_file_spaces[fp])) for fp in uniq_fps}
            else:
                file_spaces_map = self._load_file_spaces_map(snap, uniq_fps)
            return (sym_map, file_spaces_map)

    def load_filtered_vectors(
        self,
        *,
        active_model: str,
        spaces: Sequence[str] = (),
        langs: Sequence[str] = (),
        kinds: Sequence[str] = (),
        ftypes: Sequence[str] = (),
    ) -> tuple[tuple[tuple[str, int, bytes], ...], dict[str, StoredSymbolRow], dict[str, tuple[str, ...]]]:
        """Load filtered vector blobs and symbol rows for cosine similarity ranking."""
        where_parts: list[str] = ["v.model_name = ?"]
        params: list[object] = [active_model]
        self._append_symbol_filters(where_parts, params, spaces=spaces, langs=langs, kinds=kinds, ftypes=ftypes)
        sql = (
            "SELECT v.symbol_id, v.dim, v.vector_blob, "
            "s.file_path, s.name, s.fqn, s.kind, s.language, s.start_line, s.end_line, "
            "s.signature, s.members_text, s.docstring, s.len_name, s.len_sig, s.len_members, s.len_doc, s.text_hash "
            "FROM symbol_vectors v JOIN symbols s ON v.symbol_id = s.symbol_id "
            f"WHERE {' AND '.join(where_parts)}"
        )
        with self._db.read_snapshot() as snap:
            rows = snap.query_all(sql, tuple(params))
            vecs: list[tuple[str, int, bytes]] = []
            sym_map: dict[str, StoredSymbolRow] = {}
            for r in rows:
                sid = str(r[0])
                vecs.append((sid, int(r[1]), bytes(r[2])))
                sym_map[sid] = StoredSymbolRow(
                    symbol_id=sid, file_path=str(r[3]), name=str(r[4]), fqn=str(r[5]),
                    kind=str(r[6]), language=str(r[7]), start_line=int(r[8]), end_line=int(r[9]),
                    signature=str(r[10]), members_text=str(r[11]), docstring=str(r[12]),
                    len_name=int(r[13]), len_sig=int(r[14]), len_members=int(r[15]), len_doc=int(r[16]),
                    text_hash=str(r[17]),
                )
            file_spaces_map = self._load_file_spaces_map(snap, tuple({s.file_path for s in sym_map.values()}))
            return (tuple(vecs), sym_map, file_spaces_map)

    def read_vector_cache_state(self) -> tuple[int, str]:
        """Read (committed_gen, vector_delta_log_json) in a single lock-free snapshot."""
        with self._db.read_snapshot() as snap:
            gen_val = int(snap.committed_gen().value)
            log_raw = snap.get_watermark(WM_VECTOR_DELTA_LOG) or ""
            return (gen_val, log_raw)

    def load_vector_matrix_for_files(
        self,
        active_model: str,
        file_paths: Sequence[str],
    ) -> tuple[tuple[VectorMatrixCorpusRow, ...], dict[str, frozenset[str]]]:
        """Load vector blobs + filter metadata + file_spaces ONLY for the given file_paths."""
        uniq = tuple(dict.fromkeys(file_paths))
        if not uniq:
            return ((), {})
        vec_rows: list[VectorMatrixCorpusRow] = []
        fs_acc: dict[str, set[str]] = {}
        with self._db.read_snapshot() as snap:
            for start in range(0, len(uniq), 200):
                chunk = uniq[start : start + 200]
                ph = ",".join("?" for _ in chunk)
                rows = snap.query_all(
                    "SELECT v.symbol_id, s.file_path, s.language, s.kind, s.file_ext, v.dim, v.vector_blob "
                    "FROM symbol_vectors v JOIN symbols s ON v.symbol_id = s.symbol_id "
                    f"WHERE v.model_name = ? AND s.file_path IN ({ph})",
                    (active_model, *chunk),
                )
                for r in rows:
                    vec_rows.append(
                        VectorMatrixCorpusRow(
                            symbol_id=str(r[0]),
                            file_path=str(r[1]),
                            language=str(r[2]).lower(),
                            kind=str(r[3]).lower(),
                            file_ext=str(r[4]).lower(),
                            dim=int(r[5]),
                            vector_blob=bytes(r[6]),
                        )
                    )
                for r in snap.query_all(
                    f"SELECT file_path, space_id FROM file_spaces WHERE file_path IN ({ph})",
                    chunk,
                ):
                    fs_acc.setdefault(str(r[0]), set()).add(str(r[1]))
        return (tuple(vec_rows), {fp: frozenset(sps) for fp, sps in fs_acc.items()})

    def load_vector_matrix_corpus(
        self,
        active_model: str,
    ) -> tuple[tuple[VectorMatrixCorpusRow, ...], dict[str, frozenset[str]]]:
        """Load lightweight vector blobs + filter metadata + all file_spaces for in-memory matrix cache."""
        with self._db.read_snapshot() as snap:
            rows = snap.query_all(
                "SELECT v.symbol_id, s.file_path, s.language, s.kind, s.file_ext, v.dim, v.vector_blob "
                "FROM symbol_vectors v JOIN symbols s ON v.symbol_id = s.symbol_id "
                "WHERE v.model_name = ?",
                (active_model,),
            )
            vec_rows = tuple(
                VectorMatrixCorpusRow(
                    symbol_id=str(r[0]),
                    file_path=str(r[1]),
                    language=str(r[2]).lower(),
                    kind=str(r[3]).lower(),
                    file_ext=str(r[4]).lower(),
                    dim=int(r[5]),
                    vector_blob=bytes(r[6]),
                )
                for r in rows
            )
            fs_acc: dict[str, set[str]] = {}
            for r in snap.query_all("SELECT file_path, space_id FROM file_spaces"):
                fs_acc.setdefault(str(r[0]), set()).add(str(r[1]))
            return (vec_rows, {fp: frozenset(sps) for fp, sps in fs_acc.items()})


    def _load_file_spaces_map(self, snap: SnapshotReader, file_paths: Sequence[str]) -> dict[str, tuple[str, ...]]:
        if not file_paths:
            return {}
        out: dict[str, list[str]] = {}
        chunk_size = 200
        for start in range(0, len(file_paths), chunk_size):
            chunk = file_paths[start : start + chunk_size]
            ph = ",".join("?" for _ in chunk)
            rows = snap.query_all(
                f"SELECT file_path, space_id FROM file_spaces WHERE file_path IN ({ph}) ORDER BY space_id",
                tuple(chunk),
            )
            for r in rows:
                out.setdefault(str(r[0]), []).append(str(r[1]))
        return {k: tuple(v) for k, v in out.items()}

    def list_docs(
        self,
        *,
        scope: Literal["all", "managed", "unmanaged"] = "all",
        space_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> tuple[tuple[ManagedDocRecord, ...], tuple[UnmanagedDocRecord, ...]]:
        """Query managed_docs and unmanaged_docs joined with M:N file_spaces."""
        with self._db.read_snapshot() as snap:
            managed_out: list[ManagedDocRecord] = []
            unmanaged_out: list[UnmanagedDocRecord] = []

            if scope in ("all", "managed"):
                where_m: list[str] = []
                params_m: list[object] = []
                if space_id:
                    where_m.append(
                        "EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = d.file_path AND fs.space_id = ?)"
                    )
                    params_m.append(space_id)
                if status:
                    where_m.append("d.status = ?")
                    params_m.append(status)
                w_sql = f" WHERE {' AND '.join(where_m)}" if where_m else ""
                m_rows = snap.query_all(
                    "SELECT d.file_path, d.doc_type, d.status, d.source_paths_json, "
                    f"d.related_docs_json, d.last_updated, d.header_issues_json FROM managed_docs d{w_sql} "
                    "ORDER BY d.file_path",
                    tuple(params_m),
                )
                m_spaces = self._load_file_spaces_map(snap, tuple(str(r[0]) for r in m_rows))
                for r in m_rows:
                    fp = str(r[0])
                    issues = _parse_str_list_json(str(r[6]))
                    managed_out.append(
                        ManagedDocRecord(
                            file_path=fp,
                            spaces=m_spaces.get(fp, ()),
                            doc_type=str(r[1]),
                            status=str(r[2]),
                            source_paths=_parse_str_list_json(str(r[3])),
                            related_docs=_parse_str_list_json(str(r[4])),
                            last_updated=str(r[5]),
                            has_header_error=bool(issues) or (str(r[6]).strip() not in ("", "[]")),
                        )
                    )

            if scope in ("all", "unmanaged") and not status:
                where_u: list[str] = []
                params_u: list[object] = []
                if space_id:
                    where_u.append(
                        "EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = u.file_path AND fs.space_id = ?)"
                    )
                    params_u.append(space_id)
                w_sql = f" WHERE {' AND '.join(where_u)}" if where_u else ""
                u_rows = snap.query_all(
                    f"SELECT u.file_path, u.title, u.frontmatter_kind FROM unmanaged_docs u{w_sql} ORDER BY u.file_path",
                    tuple(params_u),
                )
                u_spaces = self._load_file_spaces_map(snap, tuple(str(r[0]) for r in u_rows))
                for r in u_rows:
                    fp = str(r[0])
                    fm_raw = str(r[2])
                    fm_kind: Literal["none", "other"] = "other" if fm_raw == "other" else "none"
                    unmanaged_out.append(
                        UnmanagedDocRecord(
                            file_path=fp,
                            spaces=u_spaces.get(fp, ()),
                            title=str(r[1]),
                            frontmatter_kind=fm_kind,
                        )
                    )
            return (tuple(managed_out), tuple(unmanaged_out))

    def load_managed_doc_rows(self, path_prefix: Optional[str] = None) -> tuple[tuple[ManagedDocRow, ...], int]:
        """Load full managed_docs rows (optionally prefix-filtered) and total unmanaged_docs count."""
        with self._db.read_snapshot() as snap:
            unmanaged_cnt = int((snap.query_one("SELECT COUNT(*) FROM unmanaged_docs") or (0,))[0] or 0)
            if path_prefix:
                norm_pref = _strip_dot_slash(path_prefix)
                rows = snap.query_all(
                    "SELECT file_path, doc_type, status, source_paths_json, related_docs_json, "
                    "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs "
                    "WHERE file_path = ? OR file_path LIKE ? ORDER BY file_path",
                    (norm_pref, f"{norm_pref.rstrip('/')}/%"),
                )
            else:
                rows = snap.query_all(
                    "SELECT file_path, doc_type, status, source_paths_json, related_docs_json, "
                    "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs "
                    "ORDER BY file_path"
                )
            out = tuple(
                ManagedDocRow(
                    file_path=str(r[0]), doc_type=str(r[1]), status=str(r[2]),
                    source_paths_json=str(r[3]), related_docs_json=str(r[4]), last_updated=str(r[5]),
                    header_issues_json=str(r[6]), doc_refs_json=str(r[7]), content_hash=str(r[8]),
                )
                for r in rows
            )
            return (out, unmanaged_cnt)

    def list_indexed_files(self) -> frozenset[str]:
        """Return the set of all file paths currently indexed in file_spaces."""
        with self._db.read_snapshot() as snap:
            rows = snap.query_all("SELECT DISTINCT file_path FROM file_spaces")
            return frozenset(str(r[0]) for r in rows)

    def list_indexed_files_by_space(self) -> dict[str, frozenset[str]]:
        """Return mapping from space_id to frozenset of indexed file_paths in file_spaces."""
        grouped: dict[str, list[str]] = {}
        with self._db.read_snapshot() as snap:
            for r in snap.query_all("SELECT space_id, file_path FROM file_spaces"):
                grouped.setdefault(str(r[0]), []).append(str(r[1]))
        return {sp_id: frozenset(fps) for sp_id, fps in grouped.items()}

    def list_managed_doc_spaces(self) -> frozenset[str]:
        """Return space_ids that currently contain at least one managed_docs entry."""
        with self._db.read_snapshot() as snap:
            rows = snap.query_all(
                "SELECT DISTINCT fs.space_id FROM file_spaces fs "
                "JOIN managed_docs m ON m.file_path = fs.file_path"
            )
            return frozenset(str(r[0]) for r in rows)

    def find_type_files_by_names(self, names: Sequence[str]) -> dict[str, tuple[str, ...]]:
        """Map exact type symbol names to defining file_paths via indexed lower(name) lookup."""
        want_exact = frozenset(n for n in names if n)
        if not want_exact:
            return {}
        lowers = tuple(sorted({n.lower() for n in want_exact}))
        type_kinds = ("class", "struct", "interface", "enum", "type_alias", "trait", "protocol")
        k_ph = ",".join("?" for _ in type_kinds)
        acc: dict[str, list[str]] = {}
        seen: dict[str, set[str]] = {}
        with self._db.read_snapshot() as snap:
            for start in range(0, len(lowers), 900):
                chunk = lowers[start : start + 900]
                n_ph = ",".join("?" for _ in chunk)
                rows = snap.query_all(
                    f"SELECT DISTINCT name, file_path FROM symbols "
                    f"WHERE lower(name) IN ({n_ph}) AND kind IN ({k_ph})",
                    (*chunk, *type_kinds),
                )
                for r in rows:
                    r0, r1 = r[0], r[1]
                    name = r0 if type(r0) is str else str(r0)
                    if name not in want_exact:
                        continue
                    fp = r1 if type(r1) is str else str(r1)
                    s_set = seen.setdefault(name, set())
                    if fp not in s_set:
                        s_set.add(fp)
                        acc.setdefault(name, []).append(fp)
        return {name: tuple(sorted(fps)) for name, fps in acc.items()}

    def load_file_symbol_index(
        self,
        file_paths: Sequence[str],
    ) -> dict[str, tuple[tuple[str, str, str, str], ...]]:
        """Load compact (symbol_id, name, fqn, kind) tuples for selected indexed file_paths."""
        uniq = tuple(dict.fromkeys(fp for fp in file_paths if fp))
        if not uniq:
            return {}
        acc: dict[str, list[tuple[str, str, str, str]]] = {fp: [] for fp in uniq}
        with self._db.read_snapshot() as snap:
            for start in range(0, len(uniq), 900):
                chunk = uniq[start : start + 900]
                ph = ",".join("?" for _ in chunk)
                rows = snap.query_all(
                    f"SELECT file_path, symbol_id, name, fqn, kind FROM symbols WHERE file_path IN ({ph})",
                    chunk,
                )
                for r in rows:
                    r0, r1, r2, r3, r4 = r[0], r[1], r[2], r[3], r[4]
                    fp = r0 if type(r0) is str else str(r0)
                    bucket = acc.get(fp)
                    if bucket is not None:
                        bucket.append(
                            (
                                r1 if type(r1) is str else str(r1),
                                r2 if type(r2) is str else str(r2),
                                r3 if type(r3) is str else str(r3),
                                (r4 if type(r4) is str else str(r4)).lower(),
                            )
                        )
        return {fp: tuple(items) for fp, items in acc.items()}
