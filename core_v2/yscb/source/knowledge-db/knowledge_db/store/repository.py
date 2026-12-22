"""SQLite WAL 6-table repository operations with fqn vector reuse and ref-counted space cleanup."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    Stage2Phase,
    StoredSymbolRow,
    StoredVectorRow,
)
from .schema import (
    WM_ACKED_AST_GEN,
    WM_AVGDL_DOC,
    WM_AVGDL_MEMBERS,
    WM_AVGDL_NAME,
    WM_AVGDL_SIG,
    WM_CONFIG_HASH,
    WM_EMBEDDING_DIM,
    WM_EMBEDDING_MODEL,
    WM_LAST_DOCS_CHECK_GEN,
    WM_STAGE2_HEARTBEAT_MS,
    WM_STAGE2_PHASE,
    WM_STAGE2_STARTED_AT_MS,
)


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


def _purge_file_payload(tx: WriteTransaction, file_path: str) -> None:
    tx.execute(
        "DELETE FROM postings WHERE symbol_id IN (SELECT symbol_id FROM symbols WHERE file_path = ?)",
        (file_path,),
    )
    tx.execute("DELETE FROM symbols WHERE file_path = ?", (file_path,))
    tx.execute("DELETE FROM symbol_vectors WHERE file_path = ?", (file_path,))
    tx.execute("DELETE FROM managed_docs WHERE file_path = ?", (file_path,))
    tx.execute("DELETE FROM unmanaged_docs WHERE file_path = ?", (file_path,))


class KdbRepository:
    """Typed data-access facade over ModuleDatabase for knowledge-db 2.0."""

    __slots__ = ("_db",)

    def __init__(self, db: ModuleDatabase) -> None:
        self._db = db

    @property
    def db(self) -> ModuleDatabase:
        return self._db

    def read_summary(self, active_model: str) -> CorpusSummarySnapshot:
        """Lock-free O(1) corpus and watermark snapshot read."""
        with self._db.read_snapshot() as snap:
            wms = snap.list_watermarks()
            sym_cnt = int((snap.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
            term_cnt = int((snap.query_one("SELECT COUNT(DISTINCT term) FROM postings") or (0,))[0] or 0)
            m_cnt = int((snap.query_one("SELECT COUNT(*) FROM managed_docs") or (0,))[0] or 0)
            u_cnt = int((snap.query_one("SELECT COUNT(*) FROM unmanaged_docs") or (0,))[0] or 0)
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
        """Commit Stage 1 lexical/doc tables and fqn-keyed vector reuse in a single write tx.

        Returns (reused_vector_count, total_symbols_after_commit).
        """
        reused_total = 0
        with self._db.write_transaction() as tx:
            if full_rebuild:
                if target_spaces_only:
                    for sp_id in target_spaces_only:
                        self._remove_space_files_tx(tx, sp_id)
                else:
                    tx.execute("DELETE FROM postings")
                    tx.execute("DELETE FROM symbols")
                    tx.execute("DELETE FROM file_spaces")
                    tx.execute("DELETE FROM managed_docs")
                    tx.execute("DELETE FROM unmanaged_docs")
                    if not reuse_vectors:
                        tx.execute("DELETE FROM symbol_vectors")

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
                else:
                    tx.execute("DELETE FROM file_spaces WHERE file_path = ?", (del_fp,))
                    _purge_file_payload(tx, del_fp)

            for delta in deltas:
                fp = delta.file_path
                reuse_map: dict[tuple[str, str, str], tuple[int, bytes]] = {}
                if reuse_vectors:
                    old_vec_rows = tx.query_all(
                        "SELECT fqn, kind, text_hash, dim, vector_blob FROM symbol_vectors "
                        "WHERE file_path = ? AND model_name = ?",
                        (fp, active_model),
                    )
                    for row in old_vec_rows:
                        reuse_map[(str(row[0]), str(row[1]), str(row[2]))] = (int(row[3]), bytes(row[4]))

                _purge_file_payload(tx, fp)
                if target_spaces_only:
                    for sp_id in delta.spaces:
                        tx.execute(
                            "INSERT OR IGNORE INTO file_spaces (file_path, space_id) VALUES (?, ?)",
                            (fp, sp_id),
                        )
                else:
                    tx.execute("DELETE FROM file_spaces WHERE file_path = ?", (fp,))
                    for sp_id in delta.spaces:
                        tx.execute(
                            "INSERT OR IGNORE INTO file_spaces (file_path, space_id) VALUES (?, ?)",
                            (fp, sp_id),
                        )

                for sym in delta.symbols:
                    tx.execute(
                        "INSERT INTO symbols (symbol_id, file_path, name, fqn, kind, language, "
                        "start_line, end_line, signature, members_text, docstring, "
                        "len_name, len_sig, len_members, len_doc, text_hash) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            sym.symbol_id, sym.file_path, sym.name, sym.fqn, sym.kind, sym.language,
                            sym.start_line, sym.end_line, sym.signature, sym.members_text, sym.docstring,
                            sym.len_name, sym.len_sig, sym.len_members, sym.len_doc, sym.text_hash,
                        ),
                    )
                    cached = reuse_map.get((sym.fqn, sym.kind, sym.text_hash))
                    if cached is not None:
                        dim, blob = cached
                        tx.execute(
                            "INSERT OR REPLACE INTO symbol_vectors "
                            "(symbol_id, file_path, fqn, name, kind, text_hash, model_name, dim, vector_blob) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (sym.symbol_id, sym.file_path, sym.fqn, sym.name, sym.kind, sym.text_hash, active_model, dim, blob),
                        )
                        reused_total += 1

                for p in delta.postings:
                    tx.execute(
                        "INSERT INTO postings (term, symbol_id, f_name, f_sig, f_members, f_doc) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (p.term, p.symbol_id, p.f_name, p.f_sig, p.f_members, p.f_doc),
                    )

                if delta.managed_doc is not None:
                    md = delta.managed_doc
                    tx.execute(
                        "INSERT INTO managed_docs (file_path, target, doc_type, status, "
                        "source_paths_json, related_docs_json, last_updated, header_issues_json, "
                        "doc_refs_json, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            md.file_path, md.target, md.doc_type, md.status,
                            md.source_paths_json, md.related_docs_json, md.last_updated,
                            md.header_issues_json, md.doc_refs_json, md.content_hash,
                        ),
                    )
                elif delta.unmanaged_doc is not None:
                    ud = delta.unmanaged_doc
                    tx.execute(
                        "INSERT INTO unmanaged_docs (file_path, title, frontmatter_kind, content_hash) "
                        "VALUES (?, ?, ?, ?)",
                        (ud.file_path, ud.title, ud.frontmatter_kind, ud.content_hash),
                    )

            if full_rebuild and not target_spaces_only:
                tx.execute(
                    "DELETE FROM symbol_vectors WHERE symbol_id NOT IN (SELECT symbol_id FROM symbols)"
                )

            _refresh_avgdl_watermarks(tx)
            for k, v in watermarks.items():
                tx.set_watermark(k, v)
            total_syms = int((tx.query_one("SELECT COUNT(*) FROM symbols") or (0,))[0] or 0)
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
            _refresh_avgdl_watermarks(tx)
            return removed

    def clean_space(self, space_id: str, space_wm_key: str) -> int:
        """Remove a single space association and purge only zero-ref orphan files."""
        with self._db.write_transaction() as tx:
            purged_files = self._remove_space_files_tx(tx, space_id)
            tx.delete_watermark(space_wm_key)
            _refresh_avgdl_watermarks(tx)
            return purged_files

    def clear_vectors_for_model_switch(self, new_model: str) -> None:
        """Clear symbol_vectors when embedding_model changes without rebuilding lexical postings."""
        with self._db.write_transaction() as tx:
            tx.execute("DELETE FROM symbol_vectors WHERE model_name != ?", (new_model,))
            tx.set_watermark(WM_EMBEDDING_MODEL, new_model)
            tx.set_watermark(WM_EMBEDDING_DIM, "0")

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
        """Persist a micro-batch of ONNX float32 vectors in a short write transaction."""
        if not rows and heartbeat_ms is None:
            return 0
        with self._db.write_transaction() as tx:
            for row in rows:
                tx.execute(
                    "INSERT OR REPLACE INTO symbol_vectors "
                    "(symbol_id, file_path, fqn, name, kind, text_hash, model_name, dim, vector_blob) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        row.symbol_id, row.file_path, row.fqn, row.name, row.kind,
                        row.text_hash, row.model_name, row.dim, row.vector_blob,
                    ),
                )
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

    def stamp_docs_check_gen(self, ast_generation: int) -> None:
        """Stamp last_docs_check_gen watermark after full-workspace 0-ERROR docs check."""
        with self._db.write_transaction() as tx:
            tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, str(ast_generation))


    def query_bm25_inputs(
        self,
        *,
        terms: Sequence[str],
        spaces: Sequence[str] = (),
        langs: Sequence[str] = (),
        kinds: Sequence[str] = (),
        ftypes: Sequence[str] = (),
    ) -> tuple[tuple[Bm25CandidateDoc, ...], dict[str, int], FieldStats, dict[str, StoredSymbolRow], dict[str, tuple[str, ...]]]:
        """Execute filter push-down read snapshot for 4-field BM25 scoring."""
        if not terms:
            return ((), {}, FieldStats(total_docs=0), {}, {})
        uniq_terms = tuple(dict.fromkeys(terms))
        with self._db.read_snapshot() as snap:
            wms = snap.list_watermarks()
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
            if spaces:
                sp_ph = ",".join("?" for _ in spaces)
                where_parts.append(
                    f"EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = s.file_path AND fs.space_id IN ({sp_ph}))"
                )
                params.extend(spaces)
            if langs:
                l_ph = ",".join("?" for _ in langs)
                where_parts.append(f"lower(s.language) IN ({l_ph})")
                params.extend(x.lower() for x in langs)
            if kinds:
                k_ph = ",".join("?" for _ in kinds)
                where_parts.append(f"lower(s.kind) IN ({k_ph})")
                params.extend(x.lower() for x in kinds)
            if ftypes:
                ext_clauses = ["lower(s.file_path) LIKE ?" for _ in ftypes]
                where_parts.append("(" + " OR ".join(ext_clauses) + ")")
                params.extend(f"%.{ext.lower().lstrip('.')}" for ext in ftypes)

            sql = (
                "SELECT p.term, p.symbol_id, p.f_name, p.f_sig, p.f_members, p.f_doc, "
                "s.file_path, s.name, s.fqn, s.kind, s.language, s.start_line, s.end_line, "
                "s.signature, s.members_text, s.docstring, s.len_name, s.len_sig, s.len_members, s.len_doc, s.text_hash "
                "FROM postings p JOIN symbols s ON p.symbol_id = s.symbol_id "
                f"WHERE {' AND '.join(where_parts)}"
            )
            rows = snap.query_all(sql, tuple(params))
            sym_map: dict[str, StoredSymbolRow] = {}
            tf_map: dict[str, dict[str, tuple[int, int, int, int]]] = {}
            for r in rows:
                sid = str(r[1])
                if sid not in sym_map:
                    sym_map[sid] = StoredSymbolRow(
                        symbol_id=sid, file_path=str(r[6]), name=str(r[7]), fqn=str(r[8]),
                        kind=str(r[9]), language=str(r[10]), start_line=int(r[11]), end_line=int(r[12]),
                        signature=str(r[13]), members_text=str(r[14]), docstring=str(r[15]),
                        len_name=int(r[16]), len_sig=int(r[17]), len_members=int(r[18]), len_doc=int(r[19]),
                        text_hash=str(r[20]),
                    )
                tf_map.setdefault(sid, {})[str(r[0])] = (int(r[2]), int(r[3]), int(r[4]), int(r[5]))

            cands = tuple(
                Bm25CandidateDoc(
                    symbol_id=sid, name=sym.name, fqn=sym.fqn,
                    len_name=sym.len_name, len_sig=sym.len_sig,
                    len_members=sym.len_members, len_doc=sym.len_doc,
                    term_field_freqs=tf_map[sid],
                )
                for sid, sym in sym_map.items()
            )
            file_spaces_map = self._load_file_spaces_map(snap, tuple({s.file_path for s in sym_map.values()}))
            return (cands, term_dfs, stats, sym_map, file_spaces_map)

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
        if spaces:
            sp_ph = ",".join("?" for _ in spaces)
            where_parts.append(
                f"EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = s.file_path AND fs.space_id IN ({sp_ph}))"
            )
            params.extend(spaces)
        if langs:
            l_ph = ",".join("?" for _ in langs)
            where_parts.append(f"lower(s.language) IN ({l_ph})")
            params.extend(x.lower() for x in langs)
        if kinds:
            k_ph = ",".join("?" for _ in kinds)
            where_parts.append(f"lower(s.kind) IN ({k_ph})")
            params.extend(x.lower() for x in kinds)
        if ftypes:
            ext_clauses = ["lower(s.file_path) LIKE ?" for _ in ftypes]
            where_parts.append("(" + " OR ".join(ext_clauses) + ")")
            params.extend(f"%.{ext.lower().lstrip('.')}" for ext in ftypes)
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
                    "SELECT d.file_path, d.target, d.doc_type, d.status, d.source_paths_json, "
                    f"d.related_docs_json, d.last_updated, d.header_issues_json FROM managed_docs d{w_sql} "
                    "ORDER BY d.file_path",
                    tuple(params_m),
                )
                m_spaces = self._load_file_spaces_map(snap, tuple(str(r[0]) for r in m_rows))
                for r in m_rows:
                    fp = str(r[0])
                    issues = _parse_str_list_json(str(r[7]))
                    managed_out.append(
                        ManagedDocRecord(
                            file_path=fp,
                            spaces=m_spaces.get(fp, ()),
                            target=str(r[1]),
                            doc_type=str(r[2]),
                            status=str(r[3]),
                            source_paths=_parse_str_list_json(str(r[4])),
                            related_docs=_parse_str_list_json(str(r[5])),
                            last_updated=str(r[6]),
                            has_header_error=bool(issues) or (str(r[7]).strip() not in ("", "[]")),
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
                    "SELECT file_path, target, doc_type, status, source_paths_json, related_docs_json, "
                    "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs "
                    "WHERE file_path = ? OR file_path LIKE ? ORDER BY file_path",
                    (norm_pref, f"{norm_pref.rstrip('/')}/%"),
                )
            else:
                rows = snap.query_all(
                    "SELECT file_path, target, doc_type, status, source_paths_json, related_docs_json, "
                    "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs "
                    "ORDER BY file_path"
                )
            out = tuple(
                ManagedDocRow(
                    file_path=str(r[0]), target=str(r[1]), doc_type=str(r[2]), status=str(r[3]),
                    source_paths_json=str(r[4]), related_docs_json=str(r[5]), last_updated=str(r[6]),
                    header_issues_json=str(r[7]), doc_refs_json=str(r[8]), content_hash=str(r[9]),
                )
                for r in rows
            )
            return (out, unmanaged_cnt)
