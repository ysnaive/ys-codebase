"""L2 SQLite WAL 3-table repository for managed/unmanaged Markdown document governance."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Optional

from core.surface.sdk import ModuleDatabase

from ...sdk import DocScopeFilter, DocStatus, ManagedDocRecord, UnmanagedDocRecord
from .models import CorpusSummarySnapshot, FileDocDelta, ManagedDocRow
from .schema import (
    WM_ACKED_AST_GEN,
    WM_LAST_DOCS_CHECK_GEN,
    WM_LAST_DOCS_CHECK_SIG,
    WM_MANAGED_DOCS,
    WM_UNMANAGED_DOCS,
)


def _normalize_prefixes(path_prefix: Optional[str], path_prefixes: Sequence[str]) -> tuple[str, ...]:
    raw_items: list[str] = []
    if path_prefix:
        raw_items.append(path_prefix)
    raw_items.extend(path_prefixes)
    out: list[str] = []
    for item in raw_items:
        norm = item.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.strip("/")
        if norm and norm not in out:
            out.append(norm)
    return tuple(out)


def _matches_prefixes(file_path: str, prefixes: tuple[str, ...]) -> bool:
    if not prefixes:
        return True
    return any(file_path == pref or file_path.startswith(f"{pref}/") for pref in prefixes)


def parse_json_str_tuple(raw: str) -> tuple[str, ...]:
    if not raw or raw == "[]":
        return ()
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(loaded, list):
        return ()
    return tuple(str(x) for x in loaded if isinstance(x, str))


class KdbRepository:
    """Thread-safe SQLite WAL repository over file_spaces, managed_docs, and unmanaged_docs."""

    def __init__(self, db: ModuleDatabase) -> None:
        self._db = db

    @property
    def db(self) -> ModuleDatabase:
        """Return the underlying Core 2.0 ModuleDatabase handle."""
        return self._db

    def read_watermarks(self) -> dict[str, str]:
        """Read all key-value watermarks in a lock-free WAL read snapshot."""
        with self._db.read_snapshot() as r:
            return dict(r.list_watermarks())

    def read_committed_gen(self) -> int:
        """Read the current SQLite WAL committed generation number."""
        with self._db.read_snapshot() as r:
            return int(r.committed_gen().value)

    def read_summary(self) -> CorpusSummarySnapshot:
        """Return O(1) managed/unmanaged document counts and all watermarks."""
        with self._db.read_snapshot() as r:
            wms = dict(r.list_watermarks())
            m_row = r.query_one("SELECT COUNT(*) FROM managed_docs")
            u_row = r.query_one("SELECT COUNT(*) FROM unmanaged_docs")
            m_cnt = int(m_row[0]) if m_row is not None else 0
            u_cnt = int(u_row[0]) if u_row is not None else 0
        return CorpusSummarySnapshot(managed_doc_count=m_cnt, unmanaged_doc_count=u_cnt, watermarks=wms)

    def read_all_space_counts(self, space_ids: Sequence[str]) -> dict[str, tuple[int, int, int]]:
        """Return per-space (indexed_files, managed_docs, unmanaged_docs) counts."""
        out: dict[str, tuple[int, int, int]] = {sp: (0, 0, 0) for sp in space_ids}
        if not space_ids:
            return out
        placeholders = ",".join("?" for _ in space_ids)
        params = tuple(space_ids)
        with self._db.read_snapshot() as r:
            rows = r.query_all(
                f"SELECT fs.space_id, COUNT(DISTINCT fs.file_path), "
                f"COUNT(DISTINCT md.file_path), COUNT(DISTINCT ud.file_path) "
                f"FROM file_spaces fs "
                f"LEFT JOIN managed_docs md ON md.file_path = fs.file_path "
                f"LEFT JOIN unmanaged_docs ud ON ud.file_path = fs.file_path "
                f"WHERE fs.space_id IN ({placeholders}) GROUP BY fs.space_id",
                params,
            )
        for row in rows:
            out[str(row[0])] = (int(row[1]), int(row[2]), int(row[3]))
        return out

    def list_indexed_files(self) -> frozenset[str]:
        """Return the deduplicated set of all file paths tracked in file_spaces."""
        with self._db.read_snapshot() as r:
            rows = r.query_all("SELECT DISTINCT file_path FROM file_spaces")
        return frozenset(str(row[0]) for row in rows)

    def list_indexed_files_by_space(self) -> dict[str, tuple[str, ...]]:
        """Return sorted indexed file paths grouped by space_id."""
        grouped: dict[str, list[str]] = {}
        with self._db.read_snapshot() as r:
            for row in r.query_all("SELECT space_id, file_path FROM file_spaces ORDER BY space_id, file_path"):
                grouped.setdefault(str(row[0]), []).append(str(row[1]))
        return {sp: tuple(fps) for sp, fps in grouped.items()}

    def list_managed_doc_spaces(self) -> frozenset[str]:
        """Return all space_ids containing at least one header-governed managed_doc."""
        with self._db.read_snapshot() as r:
            rows = r.query_all(
                "SELECT DISTINCT fs.space_id FROM file_spaces fs "
                "JOIN managed_docs md ON md.file_path = fs.file_path"
            )
        return frozenset(str(row[0]) for row in rows)

    def load_managed_doc_rows(
        self,
        *,
        path_prefix: Optional[str] = None,
        path_prefixes: Sequence[str] = (),
    ) -> tuple[tuple[ManagedDocRow, ...], int]:
        """Load managed_docs rows and matching unmanaged_docs count filtered by optional path prefixes."""
        norm_prefs = _normalize_prefixes(path_prefix, path_prefixes)
        with self._db.read_snapshot() as r:
            m_rows = r.query_all(
                "SELECT file_path, doc_type, status, source_paths_json, related_docs_json, "
                "last_updated, header_issues_json, doc_refs_json, content_hash FROM managed_docs ORDER BY file_path"
            )
            if norm_prefs:
                m_rows = [mr for mr in m_rows if _matches_prefixes(str(mr[0]), norm_prefs)]
                u_rows = r.query_all("SELECT file_path FROM unmanaged_docs")
                u_cnt = sum(1 for ur in u_rows if _matches_prefixes(str(ur[0]), norm_prefs))
            else:
                u_row = r.query_one("SELECT COUNT(*) FROM unmanaged_docs")
                u_cnt = int(u_row[0]) if u_row is not None else 0
        managed = tuple(
            ManagedDocRow(
                file_path=str(r[0]), doc_type=str(r[1]), status=str(r[2]),
                source_paths_json=str(r[3]), related_docs_json=str(r[4]),
                last_updated=str(r[5]), header_issues_json=str(r[6]),
                doc_refs_json=str(r[7]), content_hash=str(r[8]),
            )
            for r in m_rows
        )
        return (managed, u_cnt)

    def list_docs(
        self,
        *,
        scope: DocScopeFilter = "all",
        space_id: Optional[str] = None,
        status: Optional[DocStatus] = None,
        path_prefixes: Sequence[str] = (),
    ) -> tuple[tuple[ManagedDocRecord, ...], tuple[UnmanagedDocRecord, ...]]:
        """Query managed and unmanaged document records joined with M:N file_spaces memberships."""
        norm_prefs = _normalize_prefixes(None, path_prefixes)
        spaces_by_file: dict[str, list[str]] = {}
        with self._db.read_snapshot() as r:
            for row in r.query_all("SELECT file_path, space_id FROM file_spaces ORDER BY file_path, space_id"):
                spaces_by_file.setdefault(str(row[0]), []).append(str(row[1]))

            managed_out: list[ManagedDocRecord] = []
            if scope in ("all", "managed"):
                m_rows = r.query_all(
                    "SELECT file_path, doc_type, status, source_paths_json, related_docs_json, "
                    "last_updated, header_issues_json FROM managed_docs ORDER BY file_path"
                )
                for mr in m_rows:
                    fp = str(mr[0])
                    if not _matches_prefixes(fp, norm_prefs):
                        continue
                    sps = tuple(spaces_by_file.get(fp, ()))
                    if space_id and space_id not in sps:
                        continue
                    st_val = str(mr[2])
                    if status and st_val != status:
                        continue
                    h_issues = parse_json_str_tuple(str(mr[6]))
                    managed_out.append(
                        ManagedDocRecord(
                            file_path=fp,
                            spaces=sps,
                            doc_type=str(mr[1]),
                            status=st_val,
                            source_paths=parse_json_str_tuple(str(mr[3])),
                            related_docs=parse_json_str_tuple(str(mr[4])),
                            last_updated=str(mr[5]),
                            has_header_error=bool(h_issues),
                        )
                    )

            unmanaged_out: list[UnmanagedDocRecord] = []
            if scope in ("all", "unmanaged") and status is None:
                u_rows = r.query_all(
                    "SELECT file_path, title, frontmatter_kind FROM unmanaged_docs ORDER BY file_path"
                )
                for ur in u_rows:
                    fp = str(ur[0])
                    if not _matches_prefixes(fp, norm_prefs):
                        continue
                    sps = tuple(spaces_by_file.get(fp, ()))
                    if space_id and space_id not in sps:
                        continue
                    fm_raw = str(ur[2])
                    fm_kind = "other" if fm_raw == "other" else "none"
                    unmanaged_out.append(
                        UnmanagedDocRecord(
                            file_path=fp,
                            spaces=sps,
                            title=str(ur[1]),
                            frontmatter_kind=fm_kind,
                        )
                    )
        return (tuple(managed_out), tuple(unmanaged_out))

    def apply_doc_delta(
        self,
        *,
        upserts: Sequence[FileDocDelta],
        deleted_by_space: Mapping[str, Sequence[str]],
        watermarks: Mapping[str, str],
        full_replace: bool = False,
    ) -> tuple[int, int]:
        """Atomically apply doc upserts, ref-counted space deletions, and watermark updates; returns (managed, unmanaged) counts."""
        with self._db.write_transaction() as tx:
            if full_replace:
                tx.execute("DELETE FROM file_spaces")
                tx.execute("DELETE FROM managed_docs")
                tx.execute("DELETE FROM unmanaged_docs")
            else:
                for sp_id, fps in deleted_by_space.items():
                    for fp in fps:
                        tx.execute("DELETE FROM file_spaces WHERE space_id = ? AND file_path = ?", (sp_id, fp))
                tx.execute(
                    "DELETE FROM managed_docs WHERE NOT EXISTS "
                    "(SELECT 1 FROM file_spaces fs WHERE fs.file_path = managed_docs.file_path)"
                )
                tx.execute(
                    "DELETE FROM unmanaged_docs WHERE NOT EXISTS "
                    "(SELECT 1 FROM file_spaces fs WHERE fs.file_path = unmanaged_docs.file_path)"
                )

            for delta in upserts:
                fp = delta.file_path
                tx.execute("DELETE FROM file_spaces WHERE file_path = ?", (fp,))
                for sp_id in delta.spaces:
                    tx.execute("INSERT OR IGNORE INTO file_spaces (file_path, space_id) VALUES (?, ?)", (fp, sp_id))
                tx.execute("DELETE FROM managed_docs WHERE file_path = ?", (fp,))
                tx.execute("DELETE FROM unmanaged_docs WHERE file_path = ?", (fp,))
                if delta.managed_doc is not None:
                    md = delta.managed_doc
                    tx.execute(
                        "INSERT INTO managed_docs (file_path, doc_type, status, source_paths_json, "
                        "related_docs_json, last_updated, header_issues_json, doc_refs_json, content_hash) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            md.file_path, md.doc_type, md.status, md.source_paths_json,
                            md.related_docs_json, md.last_updated, md.header_issues_json,
                            md.doc_refs_json, md.content_hash,
                        ),
                    )
                elif delta.unmanaged_doc is not None:
                    ud = delta.unmanaged_doc
                    tx.execute(
                        "INSERT INTO unmanaged_docs (file_path, title, frontmatter_kind, content_hash) VALUES (?, ?, ?, ?)",
                        (ud.file_path, ud.title, ud.frontmatter_kind, ud.content_hash),
                    )

            m_row = tx.query_one("SELECT COUNT(*) FROM managed_docs")
            u_row = tx.query_one("SELECT COUNT(*) FROM unmanaged_docs")
            m_cnt = int(m_row[0]) if m_row is not None else 0
            u_cnt = int(u_row[0]) if u_row is not None else 0
            for wk, wv in watermarks.items():
                tx.set_watermark(wk, wv)
            tx.set_watermark(WM_MANAGED_DOCS, str(m_cnt))
            tx.set_watermark(WM_UNMANAGED_DOCS, str(u_cnt))
            tx.mark_generation_bumped()
        return (m_cnt, u_cnt)

    def stamp_docs_check_gen(self, ast_gen: int, *, spaces_sig: str = "") -> None:
        """Persist or reset last_docs_check_gen and non-plans space signature watermarks."""
        target_gen = str(max(0, int(ast_gen)))
        target_sig = spaces_sig if ast_gen > 0 else ""
        cur = self.read_watermarks()
        if cur.get(WM_LAST_DOCS_CHECK_GEN) == target_gen and cur.get(WM_LAST_DOCS_CHECK_SIG) == target_sig:
            return
        with self._db.write_transaction() as tx:
            tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, target_gen)
            tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, target_sig)

    def clean_space(self, space_id: str, space_wm_key: str) -> int:
        """Unlink a single space from file_spaces, prune unreferenced doc rows, and reset check watermarks."""
        with self._db.write_transaction() as tx:
            c_row = tx.query_one("SELECT COUNT(*) FROM file_spaces WHERE space_id = ?", (space_id,))
            removed = int(c_row[0]) if c_row is not None else 0
            tx.execute("DELETE FROM file_spaces WHERE space_id = ?", (space_id,))
            tx.execute(
                "DELETE FROM managed_docs WHERE NOT EXISTS "
                "(SELECT 1 FROM file_spaces fs WHERE fs.file_path = managed_docs.file_path)"
            )
            tx.execute(
                "DELETE FROM unmanaged_docs WHERE NOT EXISTS "
                "(SELECT 1 FROM file_spaces fs WHERE fs.file_path = unmanaged_docs.file_path)"
            )
            tx.set_watermark(space_wm_key, "0")
            tx.set_watermark(WM_ACKED_AST_GEN, "0")
            tx.set_watermark(WM_LAST_DOCS_CHECK_GEN, "0")
            tx.set_watermark(WM_LAST_DOCS_CHECK_SIG, "")
            tx.mark_generation_bumped()
        return removed

    def clean_all(self) -> int:
        """Truncate all 3 doc-stewardship tables and delete every stored watermark."""
        wm_keys = tuple(self.read_watermarks().keys())
        with self._db.write_transaction() as tx:
            c_row = tx.query_one("SELECT COUNT(DISTINCT file_path) FROM file_spaces")
            removed = int(c_row[0]) if c_row is not None else 0
            tx.execute("DELETE FROM file_spaces")
            tx.execute("DELETE FROM managed_docs")
            tx.execute("DELETE FROM unmanaged_docs")
            for k in wm_keys:
                tx.delete_watermark(k)
            tx.mark_generation_bumped()
        return removed
