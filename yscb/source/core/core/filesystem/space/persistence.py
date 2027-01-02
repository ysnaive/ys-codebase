"""邏輯檔案空間 SQLite DDL、動態空間讀寫、逐出狀態清理與雜湊快取讀取。

職責邊界：
- 負責：冪等初始化五張空間表（`spc_ensure_space_tables`）、解析／讀取 `dynamic_spaces`、逐出空間掃描表清理與水位線推進、讀取 `space_files` 雜湊快取列。
- 不負責：四層編譯與 DAG 驗證（歸屬 `compiler.py`）、目錄探索與匹配（歸屬 `walker.py`）、無狀態唯讀工廠（歸屬 `readonly_factory.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Optional, Sequence

from core.filesystem.space.rules import SpaceSpec, spc_sort_owner_keys
from core.filesystem.storage import ModuleDatabase, WriteTransaction
from core.foundation.codec import DataclassCodec
from core.foundation.errors import YscbError
from core.foundation.json_strict import strict_parse_json_object
from core.foundation.primitives import SpaceId, require_pure_str

_SPACE_REQUIRED_TABLES: Final[frozenset[str]] = frozenset(
    {
        "dynamic_spaces",
        "space_snapshots",
        "space_files",
        "space_change_log",
        "consumer_cursors",
    }
)

_SPACE_DDL_STATEMENTS: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS dynamic_spaces (
        owner TEXT NOT NULL,
        name TEXT NOT NULL,
        spec_json TEXT NOT NULL,
        updated_at_ns INTEGER NOT NULL,
        PRIMARY KEY (owner, name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS space_snapshots (
        target_key TEXT PRIMARY KEY,
        generation INTEGER NOT NULL,
        config_hash TEXT NOT NULL,
        merkle_root TEXT NOT NULL,
        file_count INTEGER NOT NULL,
        updated_at_ns INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS space_files (
        target_key TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        abs_path TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        updated_gen INTEGER NOT NULL,
        PRIMARY KEY (target_key, rel_path)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_space_files_abs
    ON space_files (target_key, abs_path)
    """,
    """
    CREATE TABLE IF NOT EXISTS space_change_log (
        target_key TEXT NOT NULL,
        gen INTEGER NOT NULL,
        rel_path TEXT NOT NULL,
        op TEXT NOT NULL CHECK (op IN ('A', 'M', 'D')),
        PRIMARY KEY (target_key, gen, rel_path)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consumer_cursors (
        consumer_id TEXT NOT NULL,
        target_key TEXT NOT NULL,
        acked_gen INTEGER NOT NULL,
        config_hash TEXT NOT NULL,
        merkle_root TEXT NOT NULL,
        updated_at_ns INTEGER NOT NULL,
        PRIMARY KEY (consumer_id, target_key)
    )
    """,
)


def spc_ensure_space_tables(db: ModuleDatabase) -> None:
    """接收 ModuleDatabase -> 先以唯讀快照快速驗證五張空間表，缺失時始進寫交易冪等補建並 checkpoint -> 無回傳；db 型別錯拋 ValueError，SQL 異常上拋。"""
    if not isinstance(db, ModuleDatabase):
        raise ValueError(f"Expected ModuleDatabase, got {db!r}")
    with db.read_snapshot() as snap:
        snap_rows = snap.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('dynamic_spaces', 'space_snapshots', 'space_files', 'space_change_log', 'consumer_cursors')"
        )
        if _SPACE_REQUIRED_TABLES <= {require_pure_str(r[0], "table_name") for r in snap_rows}:
            return
    created = False
    with db.write_transaction() as tx:
        rows = tx.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('dynamic_spaces', 'space_snapshots', 'space_files', 'space_change_log', 'consumer_cursors')"
        )
        existing = {require_pure_str(r[0], "table_name") for r in rows}
        if not (_SPACE_REQUIRED_TABLES <= existing):
            for ddl in _SPACE_DDL_STATEMENTS:
                tx.execute(ddl)
            created = True
    if created:
        try:
            db.checkpoint(truncate=True)
        except YscbError:
            pass


def _parse_dynamic_spec_rows(rows: Sequence[Sequence[object]], *, skip_invalid: bool = False) -> tuple[SpaceSpec, ...]:
    """接收 dynamic_spaces 資料列與容錯旗標 skip_invalid -> 驗純字串、解 JSON 並以 DataclassCodec 解碼排序 -> 回傳有序 SpaceSpec tuple。"""
    by_owner_name: dict[tuple[str, str], SpaceSpec] = {}
    owners: set[str] = set()
    for row in rows:
        try:
            owner_str = require_pure_str(row[0], "dynamic_spaces.owner")
            name_str = require_pure_str(row[1], "dynamic_spaces.name")
            raw_json = require_pure_str(row[2], "dynamic_spaces.spec_json")
            spec_obj = DataclassCodec.decode(SpaceSpec, strict_parse_json_object(raw_json))
        except (TypeError, ValueError, YscbError):
            if skip_invalid:
                continue
            raise
        owners.add(owner_str)
        by_owner_name[(owner_str, name_str)] = spec_obj
    ordered_specs: list[SpaceSpec] = []
    for owner_k in spc_sort_owner_keys(tuple(owners)):
        for nm in sorted(nm for ow, nm in by_owner_name if ow == owner_k):
            ordered_specs.append(by_owner_name[(owner_k, nm)])
    return tuple(ordered_specs)


def spc_load_dynamic_specs_from_db(db: ModuleDatabase) -> tuple[SpaceSpec, ...]:
    """接收 ModuleDatabase -> 開唯讀快照查 dynamic_spaces 全表並交 _parse_dynamic_spec_rows 解碼排序 -> 回傳 SpaceSpec tuple，壞資料拋錯。"""
    with db.read_snapshot() as snap:
        rows = snap.query_all("SELECT owner, name, spec_json FROM dynamic_spaces")
    return _parse_dynamic_spec_rows(rows)


SPC_RACY_CLEAN_WINDOW_NS: Final[int] = 20_000_000


def spc_raise_floor_and_delete_space_tables_tx(
    tx: WriteTransaction,
    snaps: Sequence[tuple[str, int]],
    *,
    single_target_key: Optional[str] = None,
    delete_all_when_single_none: bool = False,
) -> int:
    """於寫入交易內先將目標空間之最高世代墊高至 gen_floor 與 pruned_gen 水位，再刪除四張掃描表並視需要推進資料庫世代。"""
    for tk, sg in snaps:
        raw_fl = tx.get_watermark(f"gen_floor:{tk}")
        cur_fl = int(raw_fl) if isinstance(raw_fl, str) and raw_fl.isdigit() else 0
        raw_pr = tx.get_watermark(f"pruned_gen:{tk}")
        cur_pr = int(raw_pr) if isinstance(raw_pr, str) and raw_pr.isdigit() else 0
        new_floor = max(cur_fl, cur_pr, sg)
        if new_floor > 0:
            tx.set_watermark(f"gen_floor:{tk}", str(new_floor))
            tx.set_watermark(f"pruned_gen:{tk}", str(new_floor))
    if single_target_key is not None:
        removed = tx.execute("DELETE FROM consumer_cursors WHERE target_key = ?", (single_target_key,))
        removed += tx.execute("DELETE FROM space_change_log WHERE target_key = ?", (single_target_key,))
        removed += tx.execute("DELETE FROM space_files WHERE target_key = ?", (single_target_key,))
        removed += tx.execute("DELETE FROM space_snapshots WHERE target_key = ?", (single_target_key,))
    elif delete_all_when_single_none:
        removed = tx.execute("DELETE FROM consumer_cursors")
        removed += tx.execute("DELETE FROM space_change_log")
        removed += tx.execute("DELETE FROM space_files")
        removed += tx.execute("DELETE FROM space_snapshots")
    else:
        removed = 0
        for tk, _sg in snaps:
            removed += tx.execute("DELETE FROM consumer_cursors WHERE target_key = ?", (tk,))
            removed += tx.execute("DELETE FROM space_change_log WHERE target_key = ?", (tk,))
            removed += tx.execute("DELETE FROM space_files WHERE target_key = ?", (tk,))
            removed += tx.execute("DELETE FROM space_snapshots WHERE target_key = ?", (tk,))
    if removed > 0:
        tx.mark_generation_bumped()
    return removed


def spc_purge_evicted_space_scan_state_tx(tx: WriteTransaction, evicted_sids: Sequence[SpaceId]) -> None:
    """接收 WriteTransaction 與逐出 SpaceId 序列 -> 委派 spc_raise_floor_and_delete_space_tables_tx 墊高水位並清理四張掃描表。"""
    snaps: list[tuple[str, int]] = []
    for ev_sid in sorted(set(evicted_sids), key=str):
        tk = str(ev_sid)
        snap_row = tx.query_one("SELECT generation FROM space_snapshots WHERE target_key = ?", (tk,))
        snap_gen = int(snap_row[0] or 0) if snap_row is not None and isinstance(snap_row[0], int) else 0
        snaps.append((tk, snap_gen))
    if snaps:
        spc_raise_floor_and_delete_space_tables_tx(tx, snaps)


@dataclass(frozen=True, slots=True)
class _CachedSpaceFileHash:
    """space_files 雜湊快取列（供 iter_files 跳過未變更檔案重複雜湊）。"""

    abs_path: str
    size_bytes: int
    mtime_ns: int
    content_hash: str


def spc_load_cached_space_hashes(
    db: ModuleDatabase,
    target_key: str,
    expected_cfg_hash: str,
) -> tuple[int, dict[str, _CachedSpaceFileHash]]:
    """入db/target_key/config_hash->無鎖讀快照表雜湊快取（未建表回空）->回(updated_at_ns,快取表)"""
    try:
        with db.read_snapshot() as reader:
            snap_row = reader.query_one(
                "SELECT config_hash, updated_at_ns FROM space_snapshots WHERE target_key = ?",
                (target_key,),
            )
            if snap_row is None or str(snap_row[0]) != expected_cfg_hash:
                return (0, {})
            raw_updated = snap_row[1]
            updated_at_ns = raw_updated if type(raw_updated) is int else 0
            rows = reader.query_all(
                "SELECT rel_path, abs_path, size_bytes, mtime_ns, content_hash "
                "FROM space_files WHERE target_key = ?",
                (target_key,),
            )
    except YscbError:
        return (0, {})
    out: dict[str, _CachedSpaceFileHash] = {}
    for row in rows:
        rel_p, abs_p, sz, mt, ch = row
        if (
            type(rel_p) is str
            and type(abs_p) is str
            and type(ch) is str
            and type(sz) is int
            and type(mt) is int
            and ch
        ):
            out[rel_p] = _CachedSpaceFileHash(abs_p, sz, mt, ch)
    return (updated_at_ns, out)
