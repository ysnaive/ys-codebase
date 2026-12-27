"""L2 SQLite WAL 3-table state store with read/write separation and rebind watermark fence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Optional, Sequence

from core.surface.sdk import (
    ErrorCode,
    ModuleDatabase,
    SchemaMigration,
    ScopedVfs,
    YscbError,
)

from .config import PENDING_DELETED_SENTINEL, STATE_DB_URI

WM_ROOT_FOLDER_ID: Final[str] = "root_folder_id"
WM_REPO_FOLDER_ID: Final[str] = "repo_folder_id"
WM_BASE_FOLDER_ID: Final[str] = "base_folder_id"
WM_DRIVE_ID: Final[str] = "drive_id"
WM_CHANGES_PAGE_TOKEN: Final[str] = "changes_page_token"
WM_LAST_FULL_SYNC_MS: Final[str] = "last_full_sync_ms"
WM_LAST_ACTIVE_BRANCH: Final[str] = "last_active_branch"

STATE_DB_MIGRATIONS: Final[tuple[SchemaMigration, ...]] = (
    SchemaMigration(
        version=1,
        description="Initialize gdrive-workspace 3-table WAL schema (local_hash_cache, branch_baselines, upload_sessions).",
        sql_statements=(
            """
            CREATE TABLE IF NOT EXISTS local_hash_cache (
                rel_path            TEXT PRIMARY KEY,
                local_size          INTEGER NOT NULL,
                local_mtime_ns      INTEGER NOT NULL,
                local_space_blake2b TEXT NOT NULL,
                cached_sha256       TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS branch_baselines (
                branch              TEXT NOT NULL,
                rel_path            TEXT NOT NULL,
                baseline_sha256     TEXT NOT NULL,
                seen_seq            INTEGER NOT NULL DEFAULT 0,
                remote_file_id      TEXT,
                remote_is_overlay   INTEGER NOT NULL DEFAULT 0,
                pending_pushed_sha  TEXT,
                PRIMARY KEY (branch, rel_path)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS upload_sessions (
                branch                  TEXT NOT NULL,
                rel_path                TEXT NOT NULL,
                local_sha256            TEXT NOT NULL,
                expected_remote_sha256  TEXT,
                remote_file_id          TEXT,
                session_uri             TEXT NOT NULL,
                created_at_ms           INTEGER NOT NULL,
                PRIMARY KEY (branch, rel_path)
            )
            """,
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class BaselineRow:
    """Single row in branch_baselines."""

    branch: str
    rel_path: str
    baseline_sha256: str
    seen_seq: int
    remote_file_id: Optional[str]
    remote_is_overlay: bool
    pending_pushed_sha: Optional[str]

    @property
    def is_pending_delete(self) -> bool:
        return self.pending_pushed_sha == PENDING_DELETED_SENTINEL


@dataclass(frozen=True, slots=True)
class UploadSessionRow:
    """Single row in upload_sessions."""

    branch: str
    rel_path: str
    local_sha256: str
    expected_remote_sha256: Optional[str]
    remote_file_id: Optional[str]
    session_uri: str
    created_at_ms: int


@dataclass(frozen=True, slots=True)
class WatermarkSnapshot:
    """Read-only snapshot of _yscb_watermarks keys."""

    root_folder_id: str
    drive_id: str
    changes_page_token: str
    last_full_sync_ms: int
    last_active_branch: str
    baseline_count: int
    repo_folder_id: str = ""
    base_folder_id: str = ""


def open_state_db(vfs: ScopedVfs, uri: str = STATE_DB_URI) -> ModuleDatabase:
    """Open gdrive-workspace ModuleDatabase with schema migrations."""
    return ModuleDatabase(vfs, uri, migrations=STATE_DB_MIGRATIONS)


def read_watermarks_snapshot(db: ModuleDatabase) -> WatermarkSnapshot:
    """Lock-free MVCC read of watermarks and baseline count (zero SQLite writes)."""
    with db.read_snapshot() as snap:
        root_id = snap.get_watermark(WM_ROOT_FOLDER_ID) or ""
        repo_id = snap.get_watermark(WM_REPO_FOLDER_ID) or ""
        base_id = snap.get_watermark(WM_BASE_FOLDER_ID) or ""
        drive_id = snap.get_watermark(WM_DRIVE_ID) or ""
        token = snap.get_watermark(WM_CHANGES_PAGE_TOKEN) or ""
        raw_ts = snap.get_watermark(WM_LAST_FULL_SYNC_MS) or "0"
        last_branch = snap.get_watermark(WM_LAST_ACTIVE_BRANCH) or "main"
        row = snap.query_one("SELECT COUNT(*) FROM branch_baselines")
        cnt = int(row[0]) if row is not None else 0
    try:
        last_ms = int(raw_ts)
    except ValueError:
        last_ms = 0
    return WatermarkSnapshot(
        root_folder_id=root_id,
        drive_id=drive_id,
        changes_page_token=token,
        last_full_sync_ms=last_ms,
        last_active_branch=last_branch,
        baseline_count=cnt,
        repo_folder_id=repo_id,
        base_folder_id=base_id,
    )


def enforce_rebind_fence(config_root_folder_id: str, wm: WatermarkSnapshot) -> bool:
    """Enforce fail-closed rebind watermark fence; returns True if watermark is already initialized."""
    cfg_root = config_root_folder_id.strip()
    if not cfg_root:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "gdrive-workspace.root_folder_id is not configured. Run 'yscb gdrive-workspace init <folder_id_or_url>'.",
        )
    if wm.root_folder_id and wm.root_folder_id != cfg_root:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"root_folder_id mismatch (config={cfg_root}, state.db={wm.root_folder_id}). "
            f"Run 'yscb gdrive-workspace init {cfg_root} --rebind' to safely reset baselines before syncing.",
        )
    if not wm.root_folder_id and wm.baseline_count > 0:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Orphaned baselines ({wm.baseline_count} rows) found with empty root_folder_id watermark. "
            f"Run 'yscb gdrive-workspace init {cfg_root} --rebind' to safely reset baselines.",
        )
    return bool(wm.root_folder_id)


def initialize_watermarks(
    db: ModuleDatabase,
    *,
    root_folder_id: str,
    drive_id: str,
    repo_folder_id: str = "",
    base_folder_id: str = "",
) -> None:
    """Persist initial (root_folder_id, drive_id, repo_folder_id, base_folder_id) watermarks in a write transaction."""
    with db.write_transaction() as tx:
        tx.set_watermark(WM_ROOT_FOLDER_ID, root_folder_id)
        tx.set_watermark(WM_DRIVE_ID, drive_id)
        if repo_folder_id:
            tx.set_watermark(WM_REPO_FOLDER_ID, repo_folder_id)
        if base_folder_id:
            tx.set_watermark(WM_BASE_FOLDER_ID, base_folder_id)


def rebind_watermarks(
    db: ModuleDatabase,
    *,
    new_root_folder_id: str,
    new_drive_id: str,
    new_repo_folder_id: str = "",
    new_base_folder_id: str = "",
) -> None:
    """Atomically reset baselines & upload sessions and bind new folder watermarks; keeps local_hash_cache."""
    with db.write_transaction() as tx:
        tx.execute("DELETE FROM branch_baselines")
        tx.execute("DELETE FROM upload_sessions")
        tx.set_watermark(WM_ROOT_FOLDER_ID, new_root_folder_id)
        tx.set_watermark(WM_DRIVE_ID, new_drive_id)
        tx.set_watermark(WM_REPO_FOLDER_ID, new_repo_folder_id)
        tx.set_watermark(WM_BASE_FOLDER_ID, new_base_folder_id)
        tx.set_watermark(WM_CHANGES_PAGE_TOKEN, "")
        tx.set_watermark(WM_LAST_FULL_SYNC_MS, "0")


def update_sync_watermarks(
    db: ModuleDatabase,
    *,
    changes_page_token: Optional[str] = None,
    last_full_sync_ms: Optional[int] = None,
    last_active_branch: Optional[str] = None,
    repo_folder_id: Optional[str] = None,
    base_folder_id: Optional[str] = None,
) -> None:
    """Update non-None watermark keys atomically."""
    with db.write_transaction() as tx:
        if changes_page_token is not None:
            tx.set_watermark(WM_CHANGES_PAGE_TOKEN, changes_page_token)
        if last_full_sync_ms is not None:
            tx.set_watermark(WM_LAST_FULL_SYNC_MS, str(last_full_sync_ms))
        if last_active_branch is not None:
            tx.set_watermark(WM_LAST_ACTIVE_BRANCH, last_active_branch)
        if repo_folder_id is not None:
            tx.set_watermark(WM_REPO_FOLDER_ID, repo_folder_id)
        if base_folder_id is not None:
            tx.set_watermark(WM_BASE_FOLDER_ID, base_folder_id)


def load_hash_cache_snapshot(db: ModuleDatabase) -> dict[str, tuple[int, int, str, str]]:
    """Read local_hash_cache via MVCC snapshot: rel_path -> (size, mtime_ns, space_blake2b, sha256)."""
    with db.read_snapshot() as snap:
        rows = snap.query_all(
            "SELECT rel_path, local_size, local_mtime_ns, local_space_blake2b, cached_sha256 FROM local_hash_cache"
        )
    return {str(r[0]): (int(r[1]), int(r[2]), str(r[3]), str(r[4])) for r in rows}


def upsert_hash_cache_entries(db: ModuleDatabase, entries: list[tuple[str, int, int, str, str]]) -> None:
    """Batch upsert local_hash_cache entries."""
    if not entries:
        return
    with db.write_transaction() as tx:
        for rel_path, size_b, mtime_ns, blake, sha256 in entries:
            tx.execute(
                "INSERT OR REPLACE INTO local_hash_cache(rel_path, local_size, local_mtime_ns, local_space_blake2b, cached_sha256) "
                "VALUES (?, ?, ?, ?, ?)",
                (rel_path, size_b, mtime_ns, blake, sha256),
            )


def load_baselines_snapshot(db: ModuleDatabase, branch: Optional[str] = None) -> dict[tuple[str, str], BaselineRow]:
    """Read branch_baselines via lock-free MVCC snapshot."""
    with db.read_snapshot() as snap:
        if branch is None:
            rows = snap.query_all(
                "SELECT branch, rel_path, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha "
                "FROM branch_baselines"
            )
        else:
            rows = snap.query_all(
                "SELECT branch, rel_path, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha "
                "FROM branch_baselines WHERE branch = ?",
                (branch,),
            )
    out: dict[tuple[str, str], BaselineRow] = {}
    for r in rows:
        row = BaselineRow(
            branch=str(r[0]),
            rel_path=str(r[1]),
            baseline_sha256=str(r[2]),
            seen_seq=int(r[3]),
            remote_file_id=str(r[4]) if r[4] is not None else None,
            remote_is_overlay=bool(r[5]),
            pending_pushed_sha=str(r[6]) if r[6] is not None else None,
        )
        out[(row.branch, row.rel_path)] = row
    return out


def upsert_baseline(db: ModuleDatabase, row: BaselineRow) -> None:
    """Insert or replace a single branch_baselines row."""
    with db.write_transaction() as tx:
        tx.execute(
            "INSERT OR REPLACE INTO branch_baselines"
            "(branch, rel_path, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row.branch,
                row.rel_path,
                row.baseline_sha256,
                row.seen_seq,
                row.remote_file_id,
                1 if row.remote_is_overlay else 0,
                row.pending_pushed_sha,
            ),
        )


def upsert_baselines_batch(db: ModuleDatabase, rows: Sequence[BaselineRow]) -> None:
    """Insert or replace multiple branch_baselines rows in a single ACID write transaction."""
    if not rows:
        return
    with db.write_transaction() as tx:
        for row in rows:
            tx.execute(
                "INSERT OR REPLACE INTO branch_baselines"
                "(branch, rel_path, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    row.branch,
                    row.rel_path,
                    row.baseline_sha256,
                    row.seen_seq,
                    row.remote_file_id,
                    1 if row.remote_is_overlay else 0,
                    row.pending_pushed_sha,
                ),
            )


def delete_baseline(db: ModuleDatabase, branch: str, rel_path: str) -> None:
    """Delete a baseline row (never called on pending-delete rows during --pull/--dry-run)."""
    with db.write_transaction() as tx:
        tx.execute("DELETE FROM branch_baselines WHERE branch = ? AND rel_path = ?", (branch, rel_path))


def delete_baselines_batch(db: ModuleDatabase, keys: Sequence[tuple[str, str]]) -> None:
    """Delete multiple baseline rows in a single ACID write transaction."""
    if not keys:
        return
    with db.write_transaction() as tx:
        for branch, rel_path in keys:
            tx.execute("DELETE FROM branch_baselines WHERE branch = ? AND rel_path = ?", (branch, rel_path))


def load_tracked_remote_file_ids(db: ModuleDatabase) -> frozenset[str]:
    """Return known remote_file_id set from branch_baselines for incremental Drive change filtering."""
    with db.read_snapshot() as snap:
        rows = snap.query_all(
            "SELECT DISTINCT remote_file_id FROM branch_baselines WHERE remote_file_id IS NOT NULL AND remote_file_id != ''"
        )
    return frozenset(str(r[0]) for r in rows if r[0])


def load_pending_baselines(db: ModuleDatabase) -> list[BaselineRow]:
    """Return all branch_baselines rows with pending_pushed_sha IS NOT NULL."""
    with db.read_snapshot() as snap:
        rows = snap.query_all(
            "SELECT branch, rel_path, baseline_sha256, seen_seq, remote_file_id, remote_is_overlay, pending_pushed_sha "
            "FROM branch_baselines WHERE pending_pushed_sha IS NOT NULL"
        )
    return [
        BaselineRow(
            branch=str(r[0]),
            rel_path=str(r[1]),
            baseline_sha256=str(r[2]),
            seen_seq=int(r[3]),
            remote_file_id=str(r[4]) if r[4] is not None else None,
            remote_is_overlay=bool(r[5]),
            pending_pushed_sha=str(r[6]) if r[6] is not None else None,
        )
        for r in rows
    ]


def clear_pending_after_verify(db: ModuleDatabase, committed: list[tuple[str, str, int, bool]]) -> None:
    """Authoritative WAL gate: clear pending_pushed_sha (or delete '__DELETED__' row) after post-write verify."""
    if not committed:
        return
    with db.write_transaction() as tx:
        for branch, rel_path, assigned_q, was_delete in committed:
            if was_delete:
                tx.execute(
                    "DELETE FROM branch_baselines WHERE branch = ? AND rel_path = ? AND pending_pushed_sha = ?",
                    (branch, rel_path, PENDING_DELETED_SENTINEL),
                )
            else:
                tx.execute(
                    "UPDATE branch_baselines SET pending_pushed_sha = NULL, seen_seq = MAX(seen_seq, ?) "
                    "WHERE branch = ? AND rel_path = ?",
                    (assigned_q, branch, rel_path),
                )


def load_upload_session(db: ModuleDatabase, branch: str, rel_path: str) -> Optional[UploadSessionRow]:
    """Fetch persisted resumable upload session if present."""
    with db.read_snapshot() as snap:
        r = snap.query_one(
            "SELECT branch, rel_path, local_sha256, expected_remote_sha256, remote_file_id, session_uri, created_at_ms "
            "FROM upload_sessions WHERE branch = ? AND rel_path = ?",
            (branch, rel_path),
        )
    if r is None:
        return None
    return UploadSessionRow(
        branch=str(r[0]),
        rel_path=str(r[1]),
        local_sha256=str(r[2]),
        expected_remote_sha256=str(r[3]) if r[3] is not None else None,
        remote_file_id=str(r[4]) if r[4] is not None else None,
        session_uri=str(r[5]),
        created_at_ms=int(r[6]),
    )


def save_upload_session(db: ModuleDatabase, row: UploadSessionRow) -> None:
    """Persist resumable upload session URI."""
    with db.write_transaction() as tx:
        tx.execute(
            "INSERT OR REPLACE INTO upload_sessions"
            "(branch, rel_path, local_sha256, expected_remote_sha256, remote_file_id, session_uri, created_at_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row.branch,
                row.rel_path,
                row.local_sha256,
                row.expected_remote_sha256,
                row.remote_file_id,
                row.session_uri,
                row.created_at_ms,
            ),
        )


def delete_upload_session(db: ModuleDatabase, branch: str, rel_path: str) -> None:
    """Delete upload session after completion, expiry, or local/remote drift."""
    with db.write_transaction() as tx:
        tx.execute("DELETE FROM upload_sessions WHERE branch = ? AND rel_path = ?", (branch, rel_path))


def clean_expired_upload_sessions(db: ModuleDatabase, *, cutoff_ms: int, dry_run: bool = False) -> int:
    """Remove (or count when dry_run=True) upload_sessions older than cutoff_ms and return row count."""
    with db.read_snapshot() as snap:
        row = snap.query_one("SELECT COUNT(*) FROM upload_sessions WHERE created_at_ms < ?", (cutoff_ms,))
        cnt = int(row[0]) if row is not None else 0
    if cnt > 0 and not dry_run:
        with db.write_transaction() as tx:
            tx.execute("DELETE FROM upload_sessions WHERE created_at_ms < ?", (cutoff_ms,))
    return cnt
