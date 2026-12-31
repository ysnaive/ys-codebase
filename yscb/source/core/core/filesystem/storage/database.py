"""SQLite WAL MVCC 引擎：提供 SnapshotReader 唯讀池、WriteTransaction 與遷移。
職責：負責 storage.local:// 開庫、_yscb_* 世代／水位線與錯誤轉譯；不管大型二進位。
信任：ScopedVfs/值物件保配額與型別；SQL、參數、遷移與 DB/WAL 檔以 Authorizer/lstat 防禦。
並發：_write_conn 受 _write_lock、唯讀池受 _pool_lock 保護；嚴守 _write_lock->_pool_lock 禁重入。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import math
import os
import sqlite3
import stat
import threading
import time
from typing import Callable, ClassVar, Final, Iterator, Optional, Sequence, TypeAlias

if os.name == "posix":
    import fcntl

from core.filesystem.fs import has_symlink_raw_path, is_symlink_or_reparse
from core.filesystem.vfs import ScopedVfs, VfsCapabilities
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.observability import CancellationToken
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    HostPath,
    SemanticUri,
    SnapshotGen,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
)
from core.foundation.profiler import NullProfiler, Profiler

SqlParam: TypeAlias = None | bool | int | float | str | bytes
SqlParams: TypeAlias = Sequence[SqlParam]
SqlRow: TypeAlias = tuple[SqlParam, ...]

_STG_REQUIRED_CAPS: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.WRITABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.PHYSICAL_PATH
)

_STG_CREATE_GEN_TABLE_SQL: Final[str] = (
    "CREATE TABLE IF NOT EXISTS _yscb_generation ("
    "singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1), "
    "committed_gen INTEGER NOT NULL DEFAULT 0, "
    "updated_at_ns INTEGER NOT NULL DEFAULT 0"
    ")"
)

_STG_CREATE_WATERMARKS_TABLE_SQL: Final[str] = (
    "CREATE TABLE IF NOT EXISTS _yscb_watermarks ("
    "watermark_key TEXT PRIMARY KEY, "
    "watermark_value TEXT NOT NULL, "
    "updated_at_ns INTEGER NOT NULL DEFAULT 0"
    ")"
)

_STG_INIT_GEN_ROW_SQL: Final[str] = (
    "INSERT OR IGNORE INTO _yscb_generation (singleton_id, committed_gen, updated_at_ns) "
    "VALUES (1, 0, 0)"
)


def stg_verify_local_storage_target(
    vfs: ScopedVfs,
    raw_uri: SemanticUri | str,
    *,
    label: str,
    require_non_root: bool,
) -> tuple[SemanticUri, HostPath]:
    """vfs:ScopedVfs,raw_uri,label,require_non_root -> 驗讀寫能力、非 Git 與 storage.local:// 無 symlink -> 回傳 (SemanticUri,HostPath)；違規拋錯。"""
    if not isinstance(vfs, ScopedVfs):
        raise TypeError(f"{label} requires a ScopedVfs instance, got {type(vfs).__name__}")
    if not isinstance(raw_uri, SemanticUri):
        require_pure_str(raw_uri, f"{label} uri", non_empty=True)
    bound_uri = vfs.bind_uri(raw_uri)
    if require_non_root and not bound_uri.rel_path:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} target '{bound_uri}' must specify a concrete file path under 'storage.local://'.",
            remediation="Specify a file path such as 'storage.local://@/state.db'.",
        )
    try:
        caps = vfs.get_capabilities(bound_uri)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.URI_UNDEFINED:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"{label} target '{bound_uri}' is not an accessible persistent local storage space: {exc.detail.message}",
                remediation="Use 'storage.local://@/...' for ModuleDatabase and BlobVault persistence.",
            ) from exc
        raise
    if (caps & _STG_REQUIRED_CAPS) != _STG_REQUIRED_CAPS:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} target '{bound_uri}' lacks required persistent local capabilities ({caps!r}).",
            remediation="Use 'storage.local://@/...' for ModuleDatabase and BlobVault persistence.",
        )
    if bool(caps & VfsCapabilities.GIT_TRACKED):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} target '{bound_uri}' resides in a Git-tracked space and cannot host binary state.",
            remediation="Move databases and blob vaults to 'storage.local://@/...'.",
        )
    if not vfs.can_write(bound_uri):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{vfs.module_id}' is not authorized to write to storage target '{bound_uri}'.",
            remediation="Bind storage under the owning module's 'storage.local://@/...' namespace.",
        )
    try:
        phys = vfs.try_get_physical_path(bound_uri)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.URI_UNDEFINED:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"{label} target '{bound_uri}' has no configured local filesystem backing: {exc.detail.message}",
                remediation="Mount 'storage.local://' with PhysicalDirectoryProvider.",
            ) from exc
        raise
    if phys is None:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} target '{bound_uri}' is not backed by a physical host filesystem path.",
            remediation="Mount 'storage.local://' with PhysicalDirectoryProvider.",
        )
    try:
        storage_local_root = vfs.try_get_physical_path(SemanticUri("storage.local", ""))
    except YscbError as exc:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} requires a configured 'storage.local://' physical root: {exc.detail.message}",
            remediation="Mount 'storage.local://' with PhysicalDirectoryProvider.",
        ) from exc
    root_key = storage_local_root.comparison_key.rstrip("/\\") if storage_local_root is not None else ""
    phys_key = phys.comparison_key.rstrip("/\\")
    within_local = bool(root_key) and (
        (phys_key == root_key and not require_non_root) or phys_key.startswith(f"{root_key}{os.sep}")
    )
    if not within_local or has_symlink_raw_path(str(phys)):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"{label} target '{bound_uri}' must reside strictly within 'storage.local://'.",
            remediation="Use 'storage.local://@/...' instead of config.local:// or other schemes.",
        )
    return (bound_uri, phys)


_SQLITE_PRIMARY_BUSY: Final[int] = 5
_SQLITE_PRIMARY_LOCKED: Final[int] = 6
_SQLITE_PRIMARY_IOERR: Final[int] = 10
_SQLITE_PRIMARY_CORRUPT: Final[int] = 11
_SQLITE_PRIMARY_NOTADB: Final[int] = 26

_SQLITE_TIMEOUT_CODES: Final[frozenset[int]] = frozenset(
    {
        _SQLITE_PRIMARY_BUSY,
        _SQLITE_PRIMARY_LOCKED,
    }
)
_SQLITE_CORRUPT_CODES: Final[frozenset[int]] = frozenset(
    {
        _SQLITE_PRIMARY_IOERR,
        _SQLITE_PRIMARY_CORRUPT,
        _SQLITE_PRIMARY_NOTADB,
    }
)
_SQLITE_TIMEOUT_TOKENS: Final[tuple[str, ...]] = (
    "database is locked",
    "database table is locked",
    "is locked",
    "busy",
)
_SQLITE_CORRUPT_TOKENS: Final[tuple[str, ...]] = (
    "malformed",
    "not a database",
    "corrupt",
    "disk i/o error",
)


def _stg_sqlite_primary_errorcode(exc: sqlite3.Error) -> Optional[int]:
    """exc:sqlite3.Error -> 讀取正純 int sqlite_errorcode 並以 0xFF 取主碼，無 I/O -> 回傳 Optional[int]，無效 None。"""
    try:
        raw_code = exc.sqlite_errorcode
    except AttributeError:
        return None
    if type(raw_code) is int and raw_code > 0:
        return raw_code & 0xFF
    return None


def _stg_translate_db_error(exc: sqlite3.Error, uri_text: str) -> YscbError:
    """exc:sqlite3.Error,uri_text -> 依主碼與型別分類，無 I/O -> 回傳 YscbError(ACCESS_DENIED/TASK_TIMEOUT/BUSINESS_FAILURE/STORAGE_CORRUPT)。"""
    primary_code = _stg_sqlite_primary_errorcode(exc)
    msg_low = str(exc).lower()
    summary = safe_exception_summary(exc)

    if primary_code == sqlite3.SQLITE_AUTH or "not authorized" in msg_low:
        return YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Direct DDL/DML on reserved '_yscb_*' internal system tables is forbidden on '{uri_text}': {summary}",
            remediation="Use WriteTransaction watermark/generation APIs and avoid the reserved '_yscb_' table prefix.",
        )

    if primary_code in _SQLITE_TIMEOUT_CODES or (
        isinstance(exc, sqlite3.OperationalError)
        and any(tok in msg_low for tok in _SQLITE_TIMEOUT_TOKENS)
    ):
        return YscbError(
            ErrorCode.TASK_TIMEOUT,
            f"SQLite lock busy/timeout on '{uri_text}': {summary}",
            remediation="Retry after concurrent database lock clears or increase StorageOpenOptions.busy_timeout_ms.",
        )

    if isinstance(
        exc,
        (
            sqlite3.IntegrityError,
            sqlite3.ProgrammingError,
            sqlite3.DataError,
            sqlite3.NotSupportedError,
            sqlite3.InterfaceError,
        ),
    ):
        return YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"SQLite query or constraint error on '{uri_text}': {summary}",
            remediation="Inspect SQL statement syntax, parameter bindings, or schema constraints.",
        )

    if primary_code in _SQLITE_CORRUPT_CODES or (
        primary_code is None and any(tok in msg_low for tok in _SQLITE_CORRUPT_TOKENS)
    ):
        return YscbError(
            ErrorCode.STORAGE_CORRUPT,
            f"SQLite corruption or I/O error on '{uri_text}': {summary}",
            remediation="Verify disk health or rebuild the affected local storage database under 'storage.local://'.",
        )

    if isinstance(exc, sqlite3.OperationalError):
        return YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"SQLite operational error on '{uri_text}': {summary}",
            remediation="Inspect SQL statement, table schema, or available local disk space.",
        )

    return YscbError(
        ErrorCode.STORAGE_CORRUPT,
        f"SQLite error on '{uri_text}': {summary}",
        remediation="Verify disk health or rebuild the affected local storage database under 'storage.local://'.",
    )


def _stg_normalize_sql_param(val: object) -> SqlParam:
    """val:object -> type(val) 驗 None/bool/int64/float/UTF-8 str/bytes，無 I/O -> 回傳 SqlParam；違規拋 TypeError/ValueError。"""
    if val is None or type(val) is bool:
        return val
    if type(val) is int:
        if not (INT64_MIN <= val <= INT64_MAX):
            raise ValueError(f"SQL integer parameter out of int64 range: {val!r}")
        return val
    if type(val) is float:
        if not math.isfinite(val):
            raise ValueError(f"SQL float parameter must be finite: {val!r}")
        return val
    if type(val) is str:
        if not val.isascii():
            val.encode("utf-8")
        return val
    if type(val) is bytes:
        return val
    raise TypeError(f"Unsupported SQL parameter type {type(val).__name__}: {val!r}")


def _stg_normalize_sql_params(params: SqlParams) -> tuple[SqlParam, ...]:
    """params:SqlParams -> 驗非 str/bytes Sequence 逐一跑 _stg_normalize_sql_param，無 I/O -> 回傳 tuple[SqlParam,...]；違規拋錯。"""
    if isinstance(params, (str, bytes, bytearray, memoryview)) or not isinstance(params, Sequence):
        raise TypeError(f"SQL params must be a non-string Sequence, got {type(params).__name__}")
    return tuple(_stg_normalize_sql_param(item) for item in params)


def _stg_normalize_sql_row(raw_row: SqlRow) -> SqlRow:
    """raw_row:SqlRow -> 信任 SQLite C 層解碼之 UTF-8 文本與 int64 並確保回傳 tuple（免逐欄重編碼）-> 回傳 SqlRow。"""
    return raw_row if type(raw_row) is tuple else tuple(raw_row)


def _stg_exec_sql(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[SqlParam, ...],
    uri_text: str,
) -> int:
    """conn:Connection,sql,params,uri_text -> 跑 conn.execute 並於 finally 關 Cursor -> 回傳非負 int；sqlite3.Error 轉拋 YscbError。"""
    try:
        cur = conn.execute(sql, params)
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    try:
        rc = cur.rowcount
        return int(rc) if rc is not None and rc > 0 else 0
    finally:
        cur.close()


def _stg_validate_executemany_rows(param_seq: Sequence[SqlParams]) -> Sequence[SqlParams]:
    """param_seq -> 精確型別驗證每列每欄參數；若外層為 list/tuple 且全列為 tuple 則零拷貝直傳 -> 回傳驗證後序列。"""
    if isinstance(param_seq, (str, bytes, bytearray, memoryview)) or not isinstance(param_seq, Sequence):
        raise TypeError(f"param_seq must be a non-string Sequence, got {type(param_seq).__name__}")
    int_min = INT64_MIN
    int_max = INT64_MAX
    isfinite = math.isfinite
    direct_ok = type(param_seq) in (list, tuple)
    converted: Optional[list[tuple[SqlParam, ...]]] = None
    for idx, row_params in enumerate(param_seq):
        row_t = type(row_params)
        if row_t is tuple:
            for val in row_params:
                vt = type(val)
                if vt is str:
                    if not val.isascii():
                        val.encode("utf-8")
                elif val is None or vt is bool or vt is bytes:
                    continue
                elif vt is int:
                    if not (int_min <= val <= int_max):
                        raise ValueError(f"SQL integer parameter out of int64 range: {val!r}")
                elif vt is float:
                    if not isfinite(val):
                        raise ValueError(f"SQL float parameter must be finite: {val!r}")
                else:
                    raise TypeError(f"Unsupported SQL parameter type {vt.__name__}: {val!r}")
            if converted is not None:
                converted.append(row_params)
            continue
        norm_row = _stg_normalize_sql_params(row_params)
        if converted is None:
            direct_ok = False
            converted = [tuple(param_seq[i]) for i in range(idx)]
        converted.append(norm_row)
    if converted is not None:
        return converted
    if direct_ok:
        return param_seq
    return [tuple(r) for r in param_seq]


def _stg_exec_many_sql(
    conn: sqlite3.Connection,
    sql: str,
    param_rows: Sequence[SqlParams],
    uri_text: str,
) -> int:
    """conn:Connection,sql,param_rows,uri_text -> 空列回傳 0，否則跑 executemany 並關 Cursor -> 回傳 int；sqlite3.Error 轉拋 YscbError。"""
    if not param_rows:
        return 0
    try:
        cur = conn.executemany(sql, param_rows)
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    try:
        rc = cur.rowcount
        return int(rc) if rc is not None and rc > 0 else 0
    finally:
        cur.close()


def _stg_query_one_sql(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[SqlParam, ...],
    uri_text: str,
) -> Optional[SqlRow]:
    """conn:Connection,sql,params,uri_text -> 跑 fetchone() 並關 Cursor -> 回傳正規化 SqlRow 或 None；sqlite3.Error 轉拋 YscbError。"""
    try:
        cur = conn.execute(sql, params)
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    try:
        row = cur.fetchone()
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    finally:
        cur.close()
    if row is None:
        return None
    return _stg_normalize_sql_row(row)


def _stg_query_all_sql(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[SqlParam, ...],
    uri_text: str,
) -> list[SqlRow]:
    """conn:Connection,sql,params,uri_text -> 跑 fetchall() 並關 Cursor -> 回傳正規化 list[SqlRow]；sqlite3.Error 轉拋 YscbError。"""
    try:
        cur = conn.execute(sql, params)
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    try:
        rows = cur.fetchall()
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    finally:
        cur.close()
    if not rows or type(rows[0]) is tuple:
        return rows
    return [_stg_normalize_sql_row(r) for r in rows]


def _stg_safe_rollback(conn: sqlite3.Connection) -> None:
    """conn:sqlite3.Connection -> in_transaction 時執行 ROLLBACK 關游標並忽略 sqlite3.Error -> 回傳 None 且保證不拋錯。"""
    try:
        if conn.in_transaction:
            conn.execute("/*_yscb_int*/ ROLLBACK").close()
    except sqlite3.Error:
        pass


def _stg_safe_close_conn(conn: Optional[sqlite3.Connection]) -> None:
    """conn:Optional[Connection] -> None 直接返回，否則 _stg_safe_rollback 後 conn.close() 忽略 sqlite3.Error -> 回傳 None。"""
    if conn is None:
        return
    _stg_safe_rollback(conn)
    try:
        conn.close()
    except sqlite3.Error:
        pass


def _stg_read_committed_gen(conn: sqlite3.Connection, uri_text: str) -> SnapshotGen:
    """conn:Connection,uri_text -> 查 _yscb_generation(singleton_id=1) 驗非負純 int -> 回傳 SnapshotGen；損毀拋 STORAGE_CORRUPT。"""
    row = _stg_query_one_sql(
        conn,
        "/*_yscb_int*/ SELECT committed_gen FROM _yscb_generation WHERE singleton_id = 1",
        (),
        uri_text,
    )
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise YscbError(
            ErrorCode.STORAGE_CORRUPT,
            f"Missing or invalid _yscb_generation singleton row in '{uri_text}'.",
            remediation="Rebuild the corrupted local database under 'storage.local://'.",
        )
    return SnapshotGen(row[0])


def _stg_read_watermark(conn: sqlite3.Connection, key: str, uri_text: str) -> Optional[str]:
    """conn,key:str,uri_text -> 驗非空純 str 查 _yscb_watermarks -> 回傳 Optional[str]；違規或損毀拋 TypeError/ValueError/STORAGE_CORRUPT。"""
    clean_key = require_pure_str(key, "watermark key")
    if not clean_key:
        raise ValueError("watermark key must be a non-empty str.")
    row = _stg_query_one_sql(
        conn,
        "/*_yscb_int*/ SELECT watermark_value FROM _yscb_watermarks WHERE watermark_key = ?",
        (clean_key,),
        uri_text,
    )
    if row is None:
        return None
    if type(row[0]) is not str:
        raise YscbError(
            ErrorCode.STORAGE_CORRUPT,
            f"Corrupt non-text watermark value for key {clean_key!r} in '{uri_text}'.",
            remediation="Rebuild the corrupted local database under 'storage.local://'.",
        )
    return row[0]


def _stg_read_user_version(conn: sqlite3.Connection, uri_text: str) -> int:
    """conn:Connection,uri_text:str -> 跑 PRAGMA user_version 驗非負純 int -> 回傳 int；異常拋 YscbError(STORAGE_CORRUPT)。"""
    row = _stg_query_one_sql(conn, "/*_yscb_int*/ PRAGMA user_version", (), uri_text)
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise YscbError(
            ErrorCode.STORAGE_CORRUPT,
            f"Invalid PRAGMA user_version in '{uri_text}': {row!r}",
            remediation="Rebuild the corrupted local database under 'storage.local://'.",
        )
    return row[0]


def _stg_read_schema_version(conn: sqlite3.Connection, uri_text: str) -> int:
    """conn:Connection,uri_text:str -> 跑 PRAGMA schema_version 取當前結構修訂號 -> 回傳 int（異常或空回 -1）。"""
    row = _stg_query_one_sql(conn, "/*_yscb_int*/ PRAGMA schema_version", (), uri_text)
    if row is not None and type(row[0]) is int:
        return row[0]
    return -1


def _stg_has_initialized_system_tables(conn: sqlite3.Connection, uri_text: str) -> bool:
    """conn:Connection,uri_text -> 查 sqlite_master 雙 _yscb_* 表與單例世代非負 -> 完整 True、否則 False；DB 異常拋 YscbError。"""
    cnt_row = _stg_query_one_sql(
        conn,
        "/*_yscb_int*/ SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('_yscb_generation', '_yscb_watermarks')",
        (),
        uri_text,
    )
    if cnt_row is None or cnt_row[0] != 2:
        return False
    gen_row = _stg_query_one_sql(
        conn,
        "/*_yscb_int*/ SELECT committed_gen FROM _yscb_generation WHERE singleton_id = 1",
        (),
        uri_text,
    )
    return gen_row is not None and type(gen_row[0]) is int and gen_row[0] >= 0


# Why: 開庫前逐一 lstat 主檔與 -wal/-shm/-journal 旁路檔，阻擋攻擊者預置符號連結誘導 SQLite 覆寫外部檔案。
def _stg_verify_sqlite_files_safe(physical_path: HostPath, uri_text: str) -> None:
    """physical_path:HostPath,uri_text -> lstat 驗主檔與 -wal/-shm/-journal 無 symlink 一般檔 -> 回傳 None；違規拋 YscbError。"""
    raw_base = str(physical_path)
    if has_symlink_raw_path(raw_base):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Refusing SQLite path traversing symlink or reparse point for '{uri_text}': {raw_base}",
            remediation="Ensure 'storage.local://' contains only regular directories and files.",
        )
    for idx, cand in enumerate((raw_base, f"{raw_base}-wal", f"{raw_base}-shm", f"{raw_base}-journal")):
        if os.name != "posix" and is_symlink_or_reparse(cand):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Refusing symlink or reparse SQLite file for '{uri_text}': {cand}",
                remediation="Remove symbolic links or reparse points from 'storage.local://'.",
            )
        try:
            st = os.lstat(cand)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Refusing symlink or reparse SQLite file for '{uri_text}': {cand}",
                remediation="Remove symbolic links or reparse points from 'storage.local://'.",
            )
        if stat.S_ISDIR(st.st_mode) and idx == 0:
            raise YscbError(
                ErrorCode.STORAGE_CORRUPT,
                f"ModuleDatabase target '{uri_text}' points to a directory rather than a SQLite file.",
                remediation="Specify a database filename under 'storage.local://@/...'.",
            )
        if not stat.S_ISREG(st.st_mode):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Refusing non-regular SQLite node (FIFO/socket/device/dir) for '{uri_text}': {cand}",
                remediation="Ensure SQLite database and WAL/SHM files are regular host files.",
            )


def _stg_open_sqlite_conn(
    physical_path: HostPath,
    options: StorageOpenOptions,
    uri_text: str,
    *,
    writable: bool,
    verify_files: bool = True,
) -> sqlite3.Connection:
    """physical_path,options,uri_text,writable -> 驗檔後 isolation_level=None 開連線設 WAL/PRAGMA -> 回傳 Connection；失敗關檔拋錯。"""
    if verify_files:
        _stg_verify_sqlite_files_safe(physical_path, uri_text)
    try:
        if writable:
            conn = sqlite3.connect(
                str(physical_path),
                timeout=options.busy_timeout_ms / 1000.0,
                isolation_level=None,
                check_same_thread=False,
                cached_statements=128,
            )
        else:
            raw_uri = physical_path.path.as_uri()
            # Why: PureWindowsPath.as_uri() 對 UNC 產出 file://server/share/...，SQLite URI 解析器要求空 authority 之四斜線 file:////server/share/...
            if raw_uri.startswith("file://") and not raw_uri.startswith("file:///"):
                raw_uri = "file:////" + raw_uri[7:]
            # Why: virtiofs/FUSE 上 WAL 庫以 ?mode=ro 映射 -shm 會觸發 SIGBUS；先用 ?mode=rw 搭 PRAGMA query_only=ON 鎖定唯讀，僅 OS 唯讀拒寫時回退 ?mode=ro
            try:
                conn = sqlite3.connect(
                    f"{raw_uri}?mode=rw",
                    uri=True,
                    timeout=options.busy_timeout_ms / 1000.0,
                    isolation_level=None,
                    check_same_thread=False,
                    cached_statements=128,
                )
            except sqlite3.OperationalError:
                conn = sqlite3.connect(
                    f"{raw_uri}?mode=ro",
                    uri=True,
                    timeout=options.busy_timeout_ms / 1000.0,
                    isolation_level=None,
                    check_same_thread=False,
                    cached_statements=128,
                )
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, uri_text) from exc
    try:
        _stg_exec_sql(conn, f"/*_yscb_int*/ PRAGMA busy_timeout = {options.busy_timeout_ms}", (), uri_text)
        if writable:
            wal_deadline = time.monotonic() + (options.busy_timeout_ms / 1000.0)
            wal_sleep = 0.01
            mode_row: Optional[tuple[object, ...]] = None
            while True:
                try:
                    cur_mode = _stg_query_one_sql(conn, "/*_yscb_int*/ PRAGMA journal_mode", (), uri_text)
                    if cur_mode is not None and isinstance(cur_mode[0], str) and cur_mode[0].lower() == "wal":
                        mode_row = cur_mode
                        break
                    mode_row = _stg_query_one_sql(conn, "/*_yscb_int*/ PRAGMA journal_mode = WAL", (), uri_text)
                    break
                except YscbError as exc:
                    if exc.detail.code != ErrorCode.TASK_TIMEOUT or time.monotonic() >= wal_deadline:
                        raise
                    time.sleep(min(wal_sleep, max(0.0, wal_deadline - time.monotonic())))
                    wal_sleep = min(0.1, wal_sleep * 2.0)
            if mode_row is None or not isinstance(mode_row[0], str) or mode_row[0].lower() != "wal":
                raise YscbError(
                    ErrorCode.STORAGE_CORRUPT,
                    f"Failed to enable WAL mode for '{uri_text}' (got {mode_row!r}).",
                    remediation="Ensure 'storage.local://' resides on a local filesystem supporting SQLite WAL.",
                )
        _stg_exec_sql(conn, "/*_yscb_int*/ PRAGMA synchronous = NORMAL", (), uri_text)
        _stg_exec_sql(conn, "/*_yscb_int*/ PRAGMA foreign_keys = ON", (), uri_text)
        _stg_exec_sql(conn, "/*_yscb_int*/ PRAGMA temp_store = MEMORY", (), uri_text)
        _stg_exec_sql(conn, "/*_yscb_int*/ PRAGMA cache_size = -32768", (), uri_text)
        if writable:
            _stg_exec_sql(
                conn,
                f"/*_yscb_int*/ PRAGMA wal_autocheckpoint = {options.wal_autocheckpoint_pages}",
                (),
                uri_text,
            )
        else:
            _stg_exec_sql(conn, "/*_yscb_int*/ PRAGMA query_only = ON", (), uri_text)
    except BaseException:
        _stg_safe_close_conn(conn)
        raise
    return conn


@dataclass(frozen=True, slots=True)
class StorageOpenOptions:
    """逾時、WAL 與唯讀池設定。Post-init: 純 int(禁 bool)，timeout>=0、autocheckpoint>=0、1<=pool_size<=64。"""
    busy_timeout_ms: int = 5000
    wal_autocheckpoint_pages: int = 1000
    read_only_pool_size: int = 4

    def __post_init__(self) -> None:
        """StorageOpenOptions -> require_pure_int 驗 timeout>=0、autocheckpoint>=0、1<=pool<=64 -> 回傳 None；違規拋 TypeError/ValueError。"""
        require_pure_int(self.busy_timeout_ms, "StorageOpenOptions.busy_timeout_ms", min_val=0)
        require_pure_int(
            self.wal_autocheckpoint_pages,
            "StorageOpenOptions.wal_autocheckpoint_pages",
            min_val=0,
        )
        require_pure_int(
            self.read_only_pool_size,
            "StorageOpenOptions.read_only_pool_size",
            min_val=1,
            max_val=64,
        )


@dataclass(frozen=True, slots=True)
class SchemaMigration:
    """單向遷移規格。Post-init: version>=1 純 int、純 str 描述、tuple[str,...] SQL、callable/None 回呼。"""

    version: int
    description: str
    sql_statements: tuple[str, ...] = ()
    migrate_fn: Optional[Callable[[WriteTransaction], None]] = None

    def __post_init__(self) -> None:
        """SchemaMigration -> 驗 version>=1、純 str 描述、tuple SQL 與 callable 回呼 -> 回傳 None；違規拋 TypeError/ValueError。"""
        require_pure_int(self.version, "SchemaMigration.version", min_val=1)
        require_pure_str(self.description, "SchemaMigration.description")
        norm_stmts = require_typed_tuple(
            self.sql_statements,
            str,
            "SchemaMigration.sql_statements",
        )
        object.__setattr__(self, "sql_statements", norm_stmts)
        if self.migrate_fn is not None and not callable(self.migrate_fn):
            raise ValueError("SchemaMigration.migrate_fn must be callable or None.")


_STG_SAFE_USER_READ_PRAGMAS: Final[frozenset[str]] = frozenset(
    {
        "table_info",
        "table_xinfo",
        "index_list",
        "index_info",
        "foreign_key_list",
        "foreign_key_check",
        "integrity_check",
        "quick_check",
        "compile_options",
        "database_list",
        "data_version",
        "page_size",
        "page_count",
        "freelist_count",
        "user_version",
        "schema_version",
        "secure_delete",
    }
)
_STG_SAFE_ARG_READ_PRAGMAS: Final[frozenset[str]] = frozenset(
    {
        "table_info",
        "table_xinfo",
        "index_list",
        "index_info",
        "foreign_key_list",
        "foreign_key_check",
        "integrity_check",
        "quick_check",
    }
)
_STG_READONLY_USER_ACTIONS: Final[frozenset[int]] = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
)
_STG_DDL_AUTH_ACTIONS: Final[frozenset[int]] = frozenset(
    {
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_CREATE_TRIGGER,
        sqlite3.SQLITE_DROP_TRIGGER,
        sqlite3.SQLITE_CREATE_VIEW,
        sqlite3.SQLITE_DROP_VIEW,
        sqlite3.SQLITE_CREATE_TEMP_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_INDEX,
        sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
        sqlite3.SQLITE_CREATE_TEMP_VIEW,
        sqlite3.SQLITE_DROP_TEMP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_INDEX,
        sqlite3.SQLITE_DROP_TEMP_TRIGGER,
        sqlite3.SQLITE_DROP_TEMP_VIEW,
        sqlite3.SQLITE_CREATE_VTABLE,
        sqlite3.SQLITE_DROP_VTABLE,
    }
)
_STG_AUTH_MUTATION_ACTIONS: Final[frozenset[int]] = _STG_DDL_AUTH_ACTIONS | frozenset(
    {
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_REINDEX,
        sqlite3.SQLITE_ANALYZE,
    }
)
_STG_INTERNAL_SQL_MARKER: Final[str] = "/*_yscb_int*/"


def _stg_reject_internal_sql_marker(clean_sql: str, uri_text: str) -> None:
    """clean_sql,uri_text -> 拒絕業務 SQL 夾帶內部語句快取隔離前綴 -> 違規拋 YscbError(ACCESS_DENIED)。"""
    if _STG_INTERNAL_SQL_MARKER in clean_sql:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Reserved internal SQL marker forbidden in user statement on '{uri_text}'.",
            remediation="Remove reserved '/*_yscb_int*/' comments from user SQL statements.",
        )


@dataclass(slots=True)
class _StgWriteAuthGate:
    """Authorizer 閘門與連線級元資料快取。Post-init: 預設 allow_internal=True，user_sql_scope 切 False 擋 _yscb_* 與交易指令。"""
    allow_internal: bool = True
    ddl_seen: bool = False
    cached_schema_version: int = -1

    @contextmanager
    def internal_scope(self) -> Iterator[None]:
        """_StgWriteAuthGate -> 暫設 allow_internal=True 放行內部 _yscb_* 與交易 SQL，finally 還原 -> 回傳 Iterator[None] 不拋錯。"""
        prev = self.allow_internal
        self.allow_internal = True
        try:
            yield
        finally:
            self.allow_internal = prev

    @contextmanager
    def user_sql_scope(self) -> Iterator[None]:
        """_StgWriteAuthGate -> 暫設 allow_internal=False 使業務與遷移 SQL 受 Authorizer 管制，finally 還原 -> 回傳 Iterator[None] 不拋錯。"""
        prev = self.allow_internal
        self.allow_internal = False
        try:
            yield
        finally:
            self.allow_internal = prev


@dataclass(slots=True)
class _StgSnapshotLease:
    """唯讀 Connection、SnapshotGen 與游標租約。Post-init: read_snapshot() 內 active=True，退出關游標。"""
    conn: sqlite3.Connection
    uri_text: str
    snapshot_gen: SnapshotGen
    auth_gate: _StgWriteAuthGate = field(default_factory=_StgWriteAuthGate)
    active: bool = True
    open_cursors: list[sqlite3.Cursor] = field(default_factory=list)


def _stg_is_allowed_user_pragma(arg1: Optional[str], arg2: Optional[str]) -> bool:
    """arg1:Optional[str],arg2:Optional[str] -> 比對 _STG_SAFE_USER_READ_PRAGMAS 與帶參白名單，無 I/O -> 允許 True、否則 False。"""
    if not isinstance(arg1, str):
        return False
    p_name = arg1.strip().lower()
    if p_name not in _STG_SAFE_USER_READ_PRAGMAS:
        return False
    if arg2 is not None and p_name not in _STG_SAFE_ARG_READ_PRAGMAS:
        return False
    return True


# Why: 透過 SQLite set_authorizer 在 user_sql_scope 下攔截業務 SQL 私自竄改 _yscb_* 系統表、交易邊界或 ATTACH 外部庫。
def _stg_install_write_authorizer(conn: sqlite3.Connection, gate: _StgWriteAuthGate) -> None:
    """conn,gate -> set_authorizer 於 user_sql_scope 拒 TRANSACTION/SAVEPOINT/ATTACH/DETACH、PRAGMA 與 _yscb_* -> 回傳 None。"""
    def _auth(
        action: int,
        arg1: Optional[str],
        arg2: Optional[str],
        dbname: Optional[str],
        source: Optional[str],
    ) -> int:
        _ = (dbname, source)
        if gate.allow_internal:
            return sqlite3.SQLITE_OK
        if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT, sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA:
            return sqlite3.SQLITE_OK if _stg_is_allowed_user_pragma(arg1, arg2) else sqlite3.SQLITE_DENY
        if action in _STG_AUTH_MUTATION_ACTIONS:
            a1 = arg1.lower() if isinstance(arg1, str) else ""
            a2 = arg2.lower() if isinstance(arg2, str) else ""
            if a1.startswith("_yscb_") or a2.startswith("_yscb_"):
                return sqlite3.SQLITE_DENY
            if action in _STG_DDL_AUTH_ACTIONS:
                gate.ddl_seen = True
        return sqlite3.SQLITE_OK

    conn.set_authorizer(_auth)


def _stg_install_read_authorizer(conn: sqlite3.Connection, gate: _StgWriteAuthGate) -> None:
    """conn,gate -> set_authorizer 於 user_sql_scope 僅許 SELECT/READ/FUNCTION/RECURSIVE 與白名單 PRAGMA -> 回傳 None。"""
    def _ro_auth(
        action: int,
        arg1: Optional[str],
        arg2: Optional[str],
        dbname: Optional[str],
        source: Optional[str],
    ) -> int:
        _ = (dbname, source)
        if gate.allow_internal:
            return sqlite3.SQLITE_OK
        if action in _STG_READONLY_USER_ACTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA and _stg_is_allowed_user_pragma(arg1, arg2):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(_ro_auth)


@dataclass(slots=True)
class _StgWriteLease:
    """寫入連線、SnapshotGen 與 bumped 租約。Post-init: 僅交易內 active=True，退場立即失效。"""
    conn: sqlite3.Connection
    uri_text: str
    initial_gen: SnapshotGen
    current_gen: SnapshotGen
    auth_gate: _StgWriteAuthGate = field(default_factory=_StgWriteAuthGate)
    bumped: bool = False
    saw_temp_ddl: bool = False
    active: bool = True


def _stg_iter_cursor_batches(
    lease: _StgSnapshotLease,
    sql: str,
    params: tuple[SqlParam, ...],
    batch_size: int,
) -> Iterator[SqlRow]:
    """_StgSnapshotLease,sql,params,batch_size -> 登錄 Cursor 以 fetchmany 拉取驗 active，finally 關游標 -> 產出 SqlRow；失效拋錯。"""
    if not lease.active:
        raise YscbError(
            ErrorCode.TEARDOWN_ERROR,
            f"SnapshotReader for '{lease.uri_text}' is no longer active.",
        )
    try:
        cur = lease.conn.execute(sql, params)
    except sqlite3.Error as exc:
        raise _stg_translate_db_error(exc, lease.uri_text) from exc
    lease.open_cursors.append(cur)
    try:
        while True:
            if not lease.active:
                raise YscbError(
                    ErrorCode.TEARDOWN_ERROR,
                    f"SnapshotReader for '{lease.uri_text}' closed during row iteration.",
                )
            try:
                batch = cur.fetchmany(batch_size)
            except sqlite3.Error as exc:
                raise _stg_translate_db_error(exc, lease.uri_text) from exc
            if not batch:
                return
            for raw_row in batch:
                if not lease.active:
                    raise YscbError(
                        ErrorCode.TEARDOWN_ERROR,
                        f"SnapshotReader for '{lease.uri_text}' closed during row iteration.",
                    )
                yield _stg_normalize_sql_row(raw_row)
    finally:
        if cur in lease.open_cursors:
            lease.open_cursors.remove(cur)
        try:
            cur.close()
        except sqlite3.Error:
            pass


class SnapshotReader:
    """WAL 快照唯讀介面。Post-init: 要求 _lease.active 且受唯讀 Authorizer 保護；退出釋放快照。"""

    _lease: Optional[_StgSnapshotLease] = None

    def _active_lease(self) -> _StgSnapshotLease:
        """SnapshotReader -> 驗 self._lease 非 None 且 active 為 True，無 I/O -> 回傳 _StgSnapshotLease；失效拋 YscbError(TEARDOWN_ERROR)。"""
        lease = self._lease
        if lease is None or not lease.active:
            raise YscbError(
                ErrorCode.TEARDOWN_ERROR,
                "SnapshotReader is inactive outside ModuleDatabase.read_snapshot().",
            )
        return lease

    def committed_gen(self) -> SnapshotGen:
        """SnapshotReader -> 經 _active_lease() 取 BEGIN DEFERRED 鎖定之 snapshot_gen，無 SQL I/O -> 回傳 SnapshotGen；失效拋 TEARDOWN_ERROR。"""
        return self._active_lease().snapshot_gen

    def get_watermark(self, key: str) -> Optional[str]:
        """SnapshotReader,key:str -> 驗租約於 internal_scope 查 _yscb_watermarks -> 回傳 Optional[str]；違規拋 TypeError/ValueError/YscbError。"""
        lease = self._active_lease()
        with lease.auth_gate.internal_scope():
            return _stg_read_watermark(lease.conn, key, lease.uri_text)

    def list_watermarks(self) -> dict[str, str]:
        """SnapshotReader -> internal_scope 升冪查 _yscb_watermarks 驗純 str -> 回傳 dict[str,str]；失效損毀拋 TEARDOWN_ERROR/STORAGE_CORRUPT。"""
        lease = self._active_lease()
        with lease.auth_gate.internal_scope():
            rows = _stg_query_all_sql(
                lease.conn,
                "/*_yscb_int*/ SELECT watermark_key, watermark_value FROM _yscb_watermarks ORDER BY watermark_key ASC",
                (),
                lease.uri_text,
            )
        out: dict[str, str] = {}
        for row in rows:
            if len(row) != 2 or type(row[0]) is not str or type(row[1]) is not str:
                raise YscbError(
                    ErrorCode.STORAGE_CORRUPT,
                    f"Corrupt row in _yscb_watermarks of '{lease.uri_text}'.",
                    remediation="Rebuild the corrupted local database under 'storage.local://'.",
                )
            out[row[0]] = row[1]
        return out

    def _prepare_read_query(self, sql: str, params: SqlParams) -> tuple[_StgSnapshotLease, str, tuple[SqlParam, ...]]:
        """SnapshotReader,sql,params -> 統一驗證活躍唯讀租約、非空純 SQL 字串與綁定參數正規化 -> 回傳 (lease, clean_sql, norm_params)。"""
        lease = self._active_lease()
        clean_sql = require_pure_str(sql, "sql", non_empty=True)
        _stg_reject_internal_sql_marker(clean_sql, lease.uri_text)
        return (lease, clean_sql, _stg_normalize_sql_params(params))

    def query_one(self, sql: str, params: SqlParams = ()) -> Optional[SqlRow]:
        """SnapshotReader,sql:str,params -> 經 _prepare_read_query 驗租約與參數後於唯讀 Authorizer 查首列 -> 回傳 SqlRow 或 None。"""
        lease, clean_sql, norm_params = self._prepare_read_query(sql, params)
        return _stg_query_one_sql(lease.conn, clean_sql, norm_params, lease.uri_text)

    def query_all(self, sql: str, params: SqlParams = ()) -> list[SqlRow]:
        """SnapshotReader,sql:str,params -> 經 _prepare_read_query 驗租約與參數後於唯讀 Authorizer 查全列 -> 回傳 list[SqlRow]。"""
        lease, clean_sql, norm_params = self._prepare_read_query(sql, params)
        return _stg_query_all_sql(lease.conn, clean_sql, norm_params, lease.uri_text)

    def iter_rows(self, sql: str, params: SqlParams = (), *, batch_size: int = 256) -> Iterator[SqlRow]:
        """SnapshotReader,sql,params,batch_size>=1 -> 經 _prepare_read_query 與批大小校驗後建立游標生成器 -> 回傳 Iterator[SqlRow]。"""
        lease, clean_sql, norm_params = self._prepare_read_query(sql, params)
        safe_batch = require_pure_int(batch_size, "batch_size", min_val=1)
        return _stg_iter_cursor_batches(lease, clean_sql, norm_params, safe_batch)


class _StgSnapshotReader(SnapshotReader):
    """注入 _StgSnapshotLease 之 SnapshotReader 子類。Post-init: _lease 綁定活躍租約。"""
    def __init__(self, lease: _StgSnapshotLease) -> None:
        """lease:_StgSnapshotLease -> 綁定至 self._lease 啟用 SnapshotReader 快照查詢介面，無鎖無 SQLite I/O -> 回傳 None 且不拋錯。"""
        self._lease = lease


class WriteTransaction:
    """BEGIN IMMEDIATE 寫入介面。Post-init: 持 _write_lock 受 Authorizer/Savepoint 守門；退出提交或回滾。"""

    _lease: Optional[_StgWriteLease] = None

    def _active_lease(self) -> _StgWriteLease:
        """WriteTransaction -> 驗 self._lease 非 None 且 active 為 True，無 I/O -> 回傳 _StgWriteLease；失效拋 YscbError(TEARDOWN_ERROR)。"""
        lease = self._lease
        if lease is None or not lease.active:
            raise YscbError(
                ErrorCode.TEARDOWN_ERROR,
                "WriteTransaction is inactive outside ModuleDatabase.write_transaction().",
            )
        return lease

    @property
    def current_gen(self) -> SnapshotGen:
        """WriteTransaction -> 經 _active_lease() 取當前 SnapshotGen(initial_gen 或下一代)，無 I/O -> 回傳 SnapshotGen；失效拋 TEARDOWN_ERROR。"""
        return self._active_lease().current_gen

    def _prepare_write_sql(self, sql: str) -> tuple[_StgWriteLease, str]:
        """WriteTransaction,sql:str -> 統一驗證活躍寫入租約與非空純 SQL 字串 -> 回傳 (lease, clean_sql)；失效拋 TEARDOWN_ERROR。"""
        lease = self._active_lease()
        clean_sql = require_pure_str(sql, "sql", non_empty=True)
        _stg_reject_internal_sql_marker(clean_sql, lease.uri_text)
        if "temp" in clean_sql.lower():
            lease.saw_temp_ddl = True
        return (lease, clean_sql)

    def execute(self, sql: str, params: SqlParams = ()) -> int:
        """WriteTransaction,sql:str,params -> 經 _prepare_write_sql 與 _stg_guard_ddl_savepoint 守門執行寫入 -> 回傳異動列數 int。"""
        lease, clean_sql = self._prepare_write_sql(sql)
        norm_params = _stg_normalize_sql_params(params)
        with _stg_guard_ddl_savepoint(lease, clean_sql):
            return _stg_exec_sql(lease.conn, clean_sql, norm_params, lease.uri_text)

    def executemany(self, sql: str, param_seq: Sequence[SqlParams]) -> int:
        """WriteTransaction,sql:str,param_seq -> 經 _prepare_write_sql 正規化參數列並於 _stg_guard_ddl_savepoint 執行批次寫入 -> 回傳 int。"""
        lease, clean_sql = self._prepare_write_sql(sql)
        norm_rows = _stg_validate_executemany_rows(param_seq)
        with _stg_guard_ddl_savepoint(lease, clean_sql):
            return _stg_exec_many_sql(lease.conn, clean_sql, norm_rows, lease.uri_text)

    def query_one(self, sql: str, params: SqlParams = ()) -> Optional[SqlRow]:
        """WriteTransaction,sql:str,params -> 經 _prepare_write_sql 與 _stg_guard_ddl_savepoint 查首列（支援 RETURNING）-> 回傳 SqlRow 或 None。"""
        lease, clean_sql = self._prepare_write_sql(sql)
        norm_params = _stg_normalize_sql_params(params)
        with _stg_guard_ddl_savepoint(lease, clean_sql):
            return _stg_query_one_sql(lease.conn, clean_sql, norm_params, lease.uri_text)

    def query_all(self, sql: str, params: SqlParams = ()) -> list[SqlRow]:
        """WriteTransaction,sql:str,params -> 經 _prepare_write_sql 與 _stg_guard_ddl_savepoint 查全列（支援 RETURNING）-> 回傳 list[SqlRow]。"""
        lease, clean_sql = self._prepare_write_sql(sql)
        norm_params = _stg_normalize_sql_params(params)
        with _stg_guard_ddl_savepoint(lease, clean_sql):
            return _stg_query_all_sql(lease.conn, clean_sql, norm_params, lease.uri_text)

    def get_watermark(self, key: str) -> Optional[str]:
        """WriteTransaction,key:str -> 驗非空鍵查寫連線 _yscb_watermarks(含未提交) -> 回傳 Optional[str]；違規拋 TypeError/ValueError/YscbError。"""
        lease = self._active_lease()
        return _stg_read_watermark(lease.conn, key, lease.uri_text)

    def set_watermark(self, key: str, value: str) -> None:
        """WriteTransaction,key:str,value:str -> 驗鍵值於 internal_scope UPSERT _yscb_watermarks -> 回傳 None；違規拋錯。"""
        lease = self._active_lease()
        clean_key = require_pure_str(key, "watermark key")
        if not clean_key:
            raise ValueError("watermark key must be a non-empty str.")
        clean_val = require_pure_str(value, "watermark value")
        with lease.auth_gate.internal_scope():
            _stg_exec_sql(
                lease.conn,
                "/*_yscb_int*/ INSERT INTO _yscb_watermarks (watermark_key, watermark_value, updated_at_ns) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(watermark_key) DO UPDATE SET "
                "watermark_value = excluded.watermark_value, "
                "updated_at_ns = excluded.updated_at_ns",
                (clean_key, clean_val, time.time_ns()),
                lease.uri_text,
            )

    def delete_watermark(self, key: str) -> None:
        """WriteTransaction,key:str -> 驗鍵於 internal_scope 刪 _yscb_watermarks(冪等) -> 回傳 None；違規拋 TypeError/ValueError/YscbError。"""
        lease = self._active_lease()
        clean_key = require_pure_str(key, "watermark key")
        if not clean_key:
            raise ValueError("watermark key must be a non-empty str.")
        with lease.auth_gate.internal_scope():
            _stg_exec_sql(
                lease.conn,
                "/*_yscb_int*/ DELETE FROM _yscb_watermarks WHERE watermark_key = ?",
                (clean_key,),
                lease.uri_text,
            )

    def mark_generation_bumped(self) -> SnapshotGen:
        """WriteTransaction -> 未遞增時以 initial_gen.next() 更新 _yscb_generation(冪等) -> 回傳 SnapshotGen；溢位拋 OverflowError/YscbError。"""
        lease = self._active_lease()
        if lease.bumped:
            return lease.current_gen
        next_gen = lease.initial_gen.next()
        with lease.auth_gate.internal_scope():
            _stg_exec_sql(
                lease.conn,
                "/*_yscb_int*/ UPDATE _yscb_generation SET committed_gen = ?, updated_at_ns = ? WHERE singleton_id = 1",
                (next_gen.value, time.time_ns()),
                lease.uri_text,
            )
        lease.bumped = True
        lease.current_gen = next_gen
        return next_gen


class _StgWriteTransaction(WriteTransaction):
    """注入 _StgWriteLease 之 WriteTransaction 子類。Post-init: _lease 綁定寫入租約。"""
    def __init__(self, lease: _StgWriteLease) -> None:
        """lease:_StgWriteLease -> 綁定至 self._lease 啟用 WriteTransaction 寫入介面，不取鎖無 SQLite I/O -> 回傳 None 且不拋錯。"""
        self._lease = lease


# Why: SQLite ALTER TABLE RENAME TO 可能繞過一般表名攔截，故外包 SAVEPOINT 事後掃描 sqlite_master 驗證無非法 _yscb_* 物件。
@contextmanager
def _stg_guard_ddl_savepoint(lease: _StgWriteLease, sql: str) -> Iterator[None]:
    """_StgWriteLease,sql:str -> 含 'alter'/'_yscb_' 設 SAVEPOINT 稽核 sqlite_master，違規回滾 -> 回傳 Iterator[None]；越權拋 ACCESS_DENIED。"""
    low = sql.lower()
    if "alter" not in low and "_yscb_" not in low:
        yield
        return
    with lease.auth_gate.internal_scope():
        _stg_exec_sql(lease.conn, "/*_yscb_int*/ SAVEPOINT _yscb_stmt_guard", (), lease.uri_text)
    ok = False
    try:
        yield
        with lease.auth_gate.internal_scope():
            _stg_assert_no_unauthorized_internal_objects(lease.conn, lease.uri_text)
            _stg_exec_sql(lease.conn, "/*_yscb_int*/ RELEASE SAVEPOINT _yscb_stmt_guard", (), lease.uri_text)
        ok = True
    finally:
        if not ok:
            with lease.auth_gate.internal_scope():
                try:
                    lease.conn.execute("/*_yscb_int*/ ROLLBACK TO SAVEPOINT _yscb_stmt_guard")
                    lease.conn.execute("/*_yscb_int*/ RELEASE SAVEPOINT _yscb_stmt_guard")
                except sqlite3.Error:
                    pass


_STG_ALLOWED_INTERNAL_TABLES: Final[frozenset[str]] = frozenset({"_yscb_generation", "_yscb_watermarks"})


def _stg_assert_no_unauthorized_internal_objects(conn: sqlite3.Connection, uri_text: str) -> None:
    """conn,uri_text -> 查 sqlite_master/temp_master '_yscb_' 僅限兩系統表 -> 回傳 None；違規拋 YscbError(ACCESS_DENIED)。"""
    rows = _stg_query_all_sql(
        conn,
        "/*_yscb_int*/ SELECT name, tbl_name FROM sqlite_master "
        "WHERE substr(lower(name), 1, 6) = '_yscb_' OR substr(lower(tbl_name), 1, 6) = '_yscb_' "
        "UNION ALL "
        "SELECT name, tbl_name FROM sqlite_temp_master "
        "WHERE substr(lower(name), 1, 6) = '_yscb_' OR substr(lower(tbl_name), 1, 6) = '_yscb_'",
        (),
        uri_text,
    )
    for row in rows:
        obj_name = str(row[0]).lower() if isinstance(row[0], str) else ""
        tbl_name = str(row[1]).lower() if isinstance(row[1], str) else ""
        if tbl_name not in _STG_ALLOWED_INTERNAL_TABLES or (
            obj_name.startswith("_yscb_") and obj_name not in _STG_ALLOWED_INTERNAL_TABLES
        ):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Unauthorized reserved '_yscb_*' schema object '{row[0]}' in '{uri_text}'.",
                remediation="Rename user tables, triggers, views, and indices to avoid the reserved '_yscb_' prefix.",
            )


def _stg_validate_migration_plan(migrations: Sequence[SchemaMigration]) -> tuple[SchemaMigration, ...]:
    """migrations:Sequence[SchemaMigration] -> 轉 tuple 驗 version 由 1 連續遞增 -> 回傳 tuple；違規拋 TypeError/SCHEMA_MIGRATION_ERROR。"""
    steps = require_typed_tuple(migrations, SchemaMigration, "migrations")
    for expected_ver, step in enumerate(steps, start=1):
        if step.version != expected_ver:
            raise YscbError(
                ErrorCode.SCHEMA_MIGRATION_ERROR,
                f"SchemaMigration versions must increase contiguously from 1; expected {expected_ver}, got {step.version}.",
                remediation="Supply SchemaMigration steps ordered strictly as 1, 2, ..., N without gaps or duplicates.",
            )
    return steps


def _stg_bootstrap_and_migrate(
    write_conn: sqlite3.Connection,
    steps: tuple[SchemaMigration, ...],
    uri_text: str,
    auth_gate: _StgWriteAuthGate,
) -> tuple[int, bool]:
    """write_conn,steps,uri_text,auth_gate -> 先快查版本已就緒則免寫鎖，否則 BEGIN IMMEDIATE 建表、遷移稽核後 COMMIT -> 回傳 (ver, did_migrate)；失敗回滾拋錯。"""
    target_ver = len(steps)
    fast_ver = _stg_read_user_version(write_conn, uri_text)
    if fast_ver > target_ver:
        raise YscbError(
            ErrorCode.SCHEMA_MIGRATION_ERROR,
            f"Database '{uri_text}' schema version ({fast_ver}) exceeds supported version ({target_ver}).",
            remediation="Upgrade the module/runtime rather than downgrading a newer local database.",
        )
    if fast_ver == target_ver and _stg_has_initialized_system_tables(write_conn, uri_text):
        return (target_ver, False)
    _stg_exec_sql(write_conn, "/*_yscb_int*/ BEGIN IMMEDIATE", (), uri_text)
    committed = False
    try:
        db_ver = _stg_read_user_version(write_conn, uri_text)
        if db_ver > target_ver:
            raise YscbError(
                ErrorCode.SCHEMA_MIGRATION_ERROR,
                f"Database '{uri_text}' schema version ({db_ver}) exceeds supported version ({target_ver}).",
                remediation="Upgrade the module/runtime rather than downgrading a newer local database.",
            )
        if db_ver == target_ver and _stg_has_initialized_system_tables(write_conn, uri_text):
            return (target_ver, False)
        _stg_exec_sql(write_conn, f"/*_yscb_int*/ {_STG_CREATE_GEN_TABLE_SQL}", (), uri_text)
        _stg_exec_sql(write_conn, f"/*_yscb_int*/ {_STG_CREATE_WATERMARKS_TABLE_SQL}", (), uri_text)
        _stg_exec_sql(write_conn, f"/*_yscb_int*/ {_STG_INIT_GEN_ROW_SQL}", (), uri_text)
        init_gen = _stg_read_committed_gen(write_conn, uri_text)
        lease = _StgWriteLease(
            conn=write_conn,
            uri_text=uri_text,
            initial_gen=init_gen,
            current_gen=init_gen,
            auth_gate=auth_gate,
        )
        tx: WriteTransaction = _StgWriteTransaction(lease)
        try:
            for step in steps:
                if step.version <= db_ver:
                    continue
                try:
                    with auth_gate.user_sql_scope():
                        for stmt_sql in step.sql_statements:
                            if stmt_sql.strip():
                                _stg_reject_internal_sql_marker(stmt_sql, uri_text)
                                _stg_exec_sql(write_conn, stmt_sql, (), uri_text)
                        if step.migrate_fn is not None:
                            step.migrate_fn(tx)
                    _stg_assert_no_unauthorized_internal_objects(write_conn, uri_text)
                    _stg_exec_sql(write_conn, f"/*_yscb_int*/ PRAGMA user_version = {step.version}", (), uri_text)
                except YscbError as exc:
                    if exc.detail.code != ErrorCode.BUSINESS_FAILURE:
                        raise
                    cause = exc.__cause__ if exc.__cause__ is not None else exc
                    raise YscbError(
                        ErrorCode.SCHEMA_MIGRATION_ERROR,
                        f"Migration to version {step.version} ({step.description}) failed on '{uri_text}': "
                        f"{safe_exception_summary(cause)}",
                        remediation="Inspect the migration SQL/callback logic or rebuild the local database.",
                    ) from cause
                except Exception as exc:
                    raise YscbError(
                        ErrorCode.SCHEMA_MIGRATION_ERROR,
                        f"Migration to version {step.version} ({step.description}) failed on '{uri_text}': "
                        f"{safe_exception_summary(exc)}",
                        remediation="Inspect the migration logic or rebuild the local database.",
                    ) from exc
        finally:
            lease.active = False
        _stg_exec_sql(write_conn, "/*_yscb_int*/ COMMIT", (), uri_text)
        committed = True
        # Why: 新建或遷移 WAL 庫後立刻執行一次 checkpoint，將初始 schema 頁刷入主檔並截斷 -wal，
        # 避免 virtiofs/FUSE 上緊接開啟之唯讀連線映射剛初始化之 -shm 觸發 SIGBUS。
        try:
            _stg_query_one_sql(write_conn, "/*_yscb_int*/ PRAGMA wal_checkpoint(TRUNCATE)", (), uri_text)
        except YscbError:
            pass
        return (target_ver, True)
    finally:
        if not committed:
            _stg_safe_rollback(write_conn)


class _OpenDbPathState:
    """全進程已開啟之 SQLite 實體路徑參照計數器；避免跨實例誤刪活躍 -shm 檔。"""

    _INSTANCE: ClassVar[Optional[_OpenDbPathState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self) -> None:
        """入self -> 建立互斥鎖與路徑參照計數表 -> 回None。"""
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}

    @classmethod
    def instance(cls) -> _OpenDbPathState:
        """入cls -> 雙重檢查鎖取得全進程單例 -> 回_OpenDbPathState。"""
        if cls._INSTANCE is not None:
            return cls._INSTANCE
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = cls()
            return cls._INSTANCE

    def acquire_and_clean(self, path_key: str, physical_path: HostPath) -> bool:
        """入path_key與physical_path -> 若無同進程活躍開啟則清除無主殘留 -shm 並遞增參照計數 -> 回是否已有活躍同/跨進程持有者。"""
        with self._lock:
            cur = self._counts.get(path_key, 0)
            shared_live = cur > 0
            if cur == 0:
                shared_live = _stg_unlink_stale_shm_before_open(physical_path)
            self._counts[path_key] = cur + 1
            return shared_live

    def clean_if_sole_holder(self, path_key: str, physical_path: HostPath) -> None:
        """入path_key與physical_path -> 僅在同進程唯一持有者時清除剛關閉寫連線之殘留 -shm -> 回None。"""
        with self._lock:
            if self._counts.get(path_key, 0) == 1:
                _stg_unlink_stale_shm_before_open(physical_path)

    def release(self, path_key: str, *, clean_path: Optional[HostPath] = None) -> None:
        """入path_key與選配clean_path -> 遞減參照計數，歸零時移除項目並選擇性清除無主 -shm -> 回None。"""
        with self._lock:
            cur = self._counts.get(path_key, 0)
            if cur <= 1:
                self._counts.pop(path_key, None)
                if clean_path is not None:
                    _stg_unlink_stale_shm_before_open(clean_path)
            else:
                self._counts[path_key] = cur - 1


def _stg_unlink_stale_shm_before_open(physical_path: HostPath) -> bool:
    """physical_path -> 若 POSIX 上無同/跨進程持有 WAL-index 鎖則移除殘留 -shm，防 virtiofs ftruncate+mmap SIGBUS -> 回傳是否有活躍跨進程鎖持有者。"""
    if os.name != "posix":
        return False
    shm_str = f"{physical_path}-shm"
    try:
        st = os.lstat(shm_str)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return False
    try:
        fd = os.open(shm_str, os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            return exc.errno in (errno.EAGAIN, errno.EACCES)
        try:
            os.unlink(shm_str)
        except OSError:
            pass
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _stg_checkpoint_residual_wal_on_open(
    write_conn: sqlite3.Connection,
    physical_path: HostPath,
    uri_text: str,
) -> bool:
    """write_conn,physical_path,uri_text -> 僅偵測非空殘留 -wal 時執行安全 wal_checkpoint(TRUNCATE) 防 virtiofs SIGBUS -> 回傳是否完成無阻塞 checkpoint。"""
    base_str = str(physical_path)
    needs_cp = False
    try:
        wal_st = os.stat(f"{base_str}-wal")
        if wal_st.st_size > 0:
            needs_cp = True
    except OSError:
        pass
    if not needs_cp:
        return False
    # Why: 已遷移之既有 WAL 庫（崩潰復原或外部快照還原）若殘留未刷平之 -wal/-shm，
    # 在 virtiofs/FUSE 上緊接開啟唯讀連線映射 -shm 會觸發 SIGBUS 秒殺 worker；先以寫連線安全截斷。
    try:
        row = _stg_query_one_sql(write_conn, "/*_yscb_int*/ PRAGMA wal_checkpoint(TRUNCATE)", (), uri_text)
        return row is not None and len(row) >= 1 and row[0] == 0
    except YscbError:
        return False


class ModuleDatabase:
    """storage.local:// SQLite WAL 引擎。Post-init: 嚴守 _write_lock->_pool_lock 禁重入；close() 排空讀者關檔。"""

    def __init__(
        self,
        vfs: ScopedVfs,
        db_uri: SemanticUri | str,
        *,
        migrations: Sequence[SchemaMigration] = (),
        options: StorageOpenOptions = StorageOpenOptions(),
        profiler: Optional[Profiler] = None,
    ) -> None:
        """vfs:ScopedVfs,db_uri,migrations,options,profiler -> 驗無 symlink、開 WAL 寫連線裝 Authorizer 並遷移，建鎖池 -> 回傳 None；失敗關檔拋錯。"""
        if not isinstance(options, StorageOpenOptions):
            raise TypeError(f"options must be StorageOpenOptions, got {type(options).__name__}")
        steps = _stg_validate_migration_plan(migrations)
        bound_uri, phys = stg_verify_local_storage_target(
            vfs,
            db_uri,
            label="ModuleDatabase",
            require_non_root=True,
        )
        parent_uri = bound_uri.parent
        if parent_uri is not None and vfs.can_write(parent_uri):
            vfs.mkdir(parent_uri, parents=True)
        else:
            os.makedirs(phys.path.parent, exist_ok=True)
        active_profiler: Profiler = profiler if profiler is not None else NullProfiler()
        uri_text = str(bound_uri)
        _stg_verify_sqlite_files_safe(phys, uri_text)
        db_path_key = str(phys)
        shared_live = _OpenDbPathState.instance().acquire_and_clean(db_path_key, phys)
        write_auth_gate = _StgWriteAuthGate()
        try:
            with active_profiler.scope_relative("Storage/Open"):
                write_conn = _stg_open_sqlite_conn(phys, options, uri_text, writable=True, verify_files=False)
                _stg_install_write_authorizer(write_conn, write_auth_gate)
            try:
                with active_profiler.scope_relative("Storage/Migrate"):
                    final_ver, did_migrate = _stg_bootstrap_and_migrate(write_conn, steps, uri_text, write_auth_gate)
                    did_residual_cp = False
                    if not did_migrate and not shared_live:
                        did_residual_cp = _stg_checkpoint_residual_wal_on_open(write_conn, phys, uri_text)
                if (did_migrate or did_residual_cp) and os.name == "posix":
                    # Why: virtiofs/FUSE 上新建遷移或截斷殘留 WAL 後若沿用同條連線直接掛唯讀池，首次讀寫會因 -shm 頁快取不同步觸發 SIGBUS；
                    # 關閉寫連線、清除殘留無主 -shm 後重開已就緒之 WAL 庫即可 100% 根治。
                    _stg_safe_close_conn(write_conn)
                    _OpenDbPathState.instance().clean_if_sole_holder(db_path_key, phys)
                    write_conn = _stg_open_sqlite_conn(phys, options, uri_text, writable=True)
                    _stg_install_write_authorizer(write_conn, write_auth_gate)
            except BaseException:
                _stg_safe_close_conn(write_conn)
                raise
        except BaseException:
            _OpenDbPathState.instance().release(db_path_key)
            raise

        self._write_auth_gate: _StgWriteAuthGate = write_auth_gate
        self._db_uri: SemanticUri = bound_uri
        self._uri_text: str = uri_text
        self._physical_path: HostPath = phys
        self._open_path_key: str = db_path_key
        self._open_path_released: bool = False
        self._options: StorageOpenOptions = options
        self._profiler: Profiler = active_profiler
        self._schema_version: int = final_ver
        self._write_lock = threading.Lock()
        self._pool_lock = threading.Lock()
        self._pool_cond = threading.Condition(self._pool_lock)
        self._write_owner_tid: Optional[int] = None
        self._write_conn: Optional[sqlite3.Connection] = write_conn
        self._idle_readers: list[tuple[sqlite3.Connection, _StgWriteAuthGate]] = []
        self._borrowed_readers: int = 0
        self._reader_counts_by_tid: dict[int, int] = {}
        self._closed: bool = False

    @staticmethod
    def open_readonly_connection(
        physical_path: HostPath,
        uri_text: str,
        *,
        busy_timeout_ms: int = 5000,
    ) -> sqlite3.Connection:
        """physical_path,uri_text -> 經 -wal/-shm/-journal symlink 核驗以 ?mode=rw 搭 PRAGMA query_only=ON 唯讀開啟 -> 回傳 Connection。"""
        return _stg_open_sqlite_conn(
            physical_path,
            StorageOpenOptions(busy_timeout_ms=busy_timeout_ms),
            uri_text,
            writable=False,
            verify_files=True,
        )

    @property
    def db_uri(self) -> SemanticUri:
        """ModuleDatabase -> 無鎖無 I/O 讀取經 ScopedVfs 綁定之不可變 self._db_uri -> 回傳 storage.local:// SemanticUri 且不拋錯。"""
        return self._db_uri

    @property
    def physical_path(self) -> HostPath:
        """ModuleDatabase -> 無鎖無 I/O 讀取驗證無 symlink 之不可變 self._physical_path -> 回傳 SQLite 主檔 HostPath 且不拋錯。"""
        return self._physical_path

    @property
    def schema_version(self) -> int:
        """ModuleDatabase -> 無鎖無 I/O 讀取啟動引導與遷移提交後之 self._schema_version -> 回傳非負 int 結構版本號且不拋錯。"""
        return self._schema_version

    @property
    def is_closed(self) -> bool:
        """ModuleDatabase -> 於 self._pool_lock 保護下讀 self._closed 旗標，無 I/O -> 已呼叫 close() 回傳 True、否則 False 不拋錯。"""
        with self._pool_lock:
            return self._closed

    def _ensure_open(self) -> None:
        """ModuleDatabase -> 於 self._pool_lock 保護下驗 self._closed 旗標，無 I/O -> 未關回傳 None，已關拋 YscbError(TEARDOWN_ERROR)。"""
        with self._pool_lock:
            if self._closed:
                raise YscbError(
                    ErrorCode.TEARDOWN_ERROR,
                    f"ModuleDatabase '{self._uri_text}' is already closed.",
                )

    def _decrement_reader_locked(self, borrower_tid: int) -> None:
        """持 _pool_lock/_pool_cond 傳 borrower_tid:int -> 減借出與執行緒計數，_closed 歸零則 notify_all() -> 回傳 None 不拋錯。"""
        self._borrowed_readers = max(0, self._borrowed_readers - 1)
        prev_cnt = self._reader_counts_by_tid.get(borrower_tid, 0)
        if prev_cnt <= 1:
            self._reader_counts_by_tid.pop(borrower_tid, None)
        else:
            self._reader_counts_by_tid[borrower_tid] = prev_cnt - 1
        if self._closed and self._borrowed_readers == 0:
            self._pool_cond.notify_all()

    def _borrow_read_conn(self) -> tuple[sqlite3.Connection, _StgWriteAuthGate, int]:
        """ModuleDatabase -> _pool_lock 增計數取閒置連線，池空鎖外開 ?mode=ro 裝 Authorizer -> 回傳 (conn,gate,tid)；失敗關檔回退拋 YscbError。"""
        tid = threading.get_ident()
        with self._pool_lock:
            if self._closed:
                raise YscbError(
                    ErrorCode.TEARDOWN_ERROR,
                    f"ModuleDatabase '{self._uri_text}' is already closed.",
                )
            self._borrowed_readers += 1
            self._reader_counts_by_tid[tid] = self._reader_counts_by_tid.get(tid, 0) + 1
            if self._idle_readers:
                r_conn, r_gate = self._idle_readers.pop()
                return (r_conn, r_gate, tid)
        conn: Optional[sqlite3.Connection] = None
        read_gate = _StgWriteAuthGate()
        try:
            conn = _stg_open_sqlite_conn(
                self._physical_path,
                self._options,
                self._uri_text,
                writable=False,
            )
            _stg_install_read_authorizer(conn, read_gate)
            with self._pool_lock:
                if not self._closed:
                    return (conn, read_gate, tid)
        except BaseException:
            _stg_safe_close_conn(conn)
            with self._pool_cond:
                self._decrement_reader_locked(tid)
            raise
        _stg_safe_close_conn(conn)
        with self._pool_cond:
            self._decrement_reader_locked(tid)
        raise YscbError(
            ErrorCode.TEARDOWN_ERROR,
            f"ModuleDatabase '{self._uri_text}' closed while opening snapshot reader.",
        )

    def _return_read_conn(self, conn: sqlite3.Connection, read_gate: _StgWriteAuthGate, borrower_tid: int) -> None:
        """conn,read_gate,borrower_tid -> internal_scope 回滾，_pool_lock 未滿回收否則關檔，_pool_cond 減計數 -> 回傳 None 不拋錯。"""
        with read_gate.internal_scope():
            _stg_safe_rollback(conn)
        close_outside = False
        with self._pool_lock:
            if not self._closed and len(self._idle_readers) < self._options.read_only_pool_size:
                self._idle_readers.append((conn, read_gate))
            else:
                close_outside = True
        if close_outside:
            _stg_safe_close_conn(conn)
        with self._pool_cond:
            self._decrement_reader_locked(borrower_tid)

    def _acquire_write_lock(self, cancel_token: Optional[CancellationToken]) -> None:
        """cancel_token -> _pool_lock 拒同執行緒讀寫重入，10ms 輪詢 _write_lock 驗取消與關閉 -> 回傳 None；重入、取消或關閉拋錯。"""
        tid = threading.get_ident()
        with self._pool_lock:
            if self._closed:
                raise YscbError(
                    ErrorCode.TEARDOWN_ERROR,
                    f"ModuleDatabase '{self._uri_text}' is already closed.",
                )
            if self._write_owner_tid == tid or self._reader_counts_by_tid.get(tid, 0) > 0:
                raise YscbError(
                    ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                    f"Nested or read-upgraded write operation on the same thread is forbidden for '{self._uri_text}'.",
                )
        while not self._write_lock.acquire(timeout=0.01):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            self._ensure_open()

    @contextmanager
    def read_snapshot(self) -> Iterator[SnapshotReader]:
        """ModuleDatabase -> 借唯讀連線 BEGIN DEFERRED 讀 SnapshotGen 產 SnapshotReader；finally 關游標還連線 -> 回傳 Iterator；異常拋錯。"""
        with self._profiler.scope_relative("Storage/ReadSnap"):
            conn, read_gate, borrower_tid = self._borrow_read_conn()
            lease: Optional[_StgSnapshotLease] = None
            try:
                with read_gate.internal_scope():
                    _stg_exec_sql(conn, "/*_yscb_int*/ BEGIN DEFERRED", (), self._uri_text)
                    snap_gen = _stg_read_committed_gen(conn, self._uri_text)
                    cur_sv = _stg_read_schema_version(conn, self._uri_text)
                    if cur_sv != read_gate.cached_schema_version:
                        vt_rows = _stg_query_all_sql(
                            conn,
                            "/*_yscb_int*/ SELECT name FROM sqlite_master WHERE type = 'table' AND upper(sql) LIKE 'CREATE VIRTUAL TABLE%'",
                            (),
                            self._uri_text,
                        )
                        vtabs = tuple(
                            vt_row[0] for vt_row in vt_rows if vt_row and type(vt_row[0]) is str and vt_row[0]
                        )
                        for vt_name in vtabs:
                            q_vt = vt_name.replace('"', '""')
                            _stg_query_all_sql(conn, f'/*_yscb_int*/ SELECT 1 FROM "{q_vt}" WHERE 0', (), self._uri_text)
                        read_gate.cached_schema_version = cur_sv
                lease = _StgSnapshotLease(
                    conn=conn,
                    uri_text=self._uri_text,
                    snapshot_gen=snap_gen,
                    auth_gate=read_gate,
                )
                reader: SnapshotReader = _StgSnapshotReader(lease)
                with read_gate.user_sql_scope():
                    yield reader
            finally:
                if lease is not None:
                    lease.active = False
                    for cur in list(lease.open_cursors):
                        try:
                            cur.close()
                        except sqlite3.Error:
                            pass
                    lease.open_cursors.clear()
                self._return_read_conn(conn, read_gate, borrower_tid)

    @contextmanager
    def write_transaction(
        self,
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> Iterator[WriteTransaction]:
        """cancel_token -> 取 _write_lock 開 BEGIN IMMEDIATE 產 WriteTransaction；驗取消與 _yscb_* 後 COMMIT，遇錯回滾 -> 回傳 Iterator。"""
        if cancel_token is not None and not isinstance(cancel_token, CancellationToken):
            raise TypeError(f"cancel_token must be CancellationToken or None, got {type(cancel_token).__name__}")
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        with self._profiler.scope_relative("Storage/WriteTx"):
            self._acquire_write_lock(cancel_token)
            try:
                with self._pool_lock:
                    if self._closed or self._write_conn is None:
                        raise YscbError(
                            ErrorCode.TEARDOWN_ERROR,
                            f"ModuleDatabase '{self._uri_text}' is already closed.",
                        )
                    write_conn = self._write_conn
                    self._write_owner_tid = threading.get_ident()
                try:
                    if cancel_token is not None:
                        cancel_token.raise_if_cancelled()
                    _stg_exec_sql(write_conn, "/*_yscb_int*/ BEGIN IMMEDIATE", (), self._uri_text)
                    committed = False
                    lease: Optional[_StgWriteLease] = None
                    try:
                        init_gen = _stg_read_committed_gen(write_conn, self._uri_text)
                        sv_before = _stg_read_schema_version(write_conn, self._uri_text)
                        self._write_auth_gate.ddl_seen = False
                        lease = _StgWriteLease(
                            conn=write_conn,
                            uri_text=self._uri_text,
                            initial_gen=init_gen,
                            current_gen=init_gen,
                            auth_gate=self._write_auth_gate,
                        )
                        tx: WriteTransaction = _StgWriteTransaction(lease)
                        with self._write_auth_gate.user_sql_scope():
                            yield tx
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        sv_after = _stg_read_schema_version(write_conn, self._uri_text)
                        if sv_after != sv_before or self._write_auth_gate.ddl_seen or lease.saw_temp_ddl:
                            _stg_assert_no_unauthorized_internal_objects(write_conn, self._uri_text)
                        lease.active = False
                        _stg_exec_sql(write_conn, "/*_yscb_int*/ COMMIT", (), self._uri_text)
                        committed = True
                    finally:
                        if lease is not None:
                            lease.active = False
                        if not committed:
                            _stg_safe_rollback(write_conn)
                finally:
                    with self._pool_lock:
                        self._write_owner_tid = None
            finally:
                self._write_lock.release()

    def committed_gen(self) -> SnapshotGen:
        """ModuleDatabase -> 開啟 read_snapshot() 讀取鎖定之已提交世代並歸還連線 -> 回傳 SnapshotGen；已關閉或損毀拋 YscbError。"""
        with self.read_snapshot() as reader:
            return reader.committed_gen()

    def get_watermark(self, key: str) -> Optional[str]:
        """ModuleDatabase,key:str -> 開 read_snapshot() 查 _yscb_watermarks 還連線 -> 回傳 Optional[str]；違規拋 TypeError/ValueError/YscbError。"""
        with self.read_snapshot() as reader:
            return reader.get_watermark(key)

    def checkpoint(self, *, truncate: bool = False) -> tuple[int, int]:
        """truncate:bool -> 驗純 bool 後取 _write_lock 執行 PRAGMA wal_checkpoint(TRUNCATE|PASSIVE) -> 回傳 (total_frames,checkpointed_frames) 二元組；已關閉拋 TEARDOWN_ERROR。"""
        require_pure_bool(truncate, "truncate")
        with self._profiler.scope_relative("Storage/Checkpoint"):
            self._acquire_write_lock(None)
            try:
                with self._pool_lock:
                    if self._closed or self._write_conn is None:
                        raise YscbError(
                            ErrorCode.TEARDOWN_ERROR,
                            f"ModuleDatabase '{self._uri_text}' is already closed.",
                        )
                    write_conn = self._write_conn
                mode = "TRUNCATE" if truncate else "PASSIVE"
                row = _stg_query_one_sql(write_conn, f"/*_yscb_int*/ PRAGMA wal_checkpoint({mode})", (), self._uri_text)
                if row is None or len(row) < 3 or type(row[1]) is not int or type(row[2]) is not int:
                    return (0, 0)
                total_frames = max(0, row[1])
                checkpointed_frames = max(0, row[2])
                return (total_frames, checkpointed_frames)
            finally:
                self._write_lock.release()

    def verify_integrity(self) -> bool:
        """ModuleDatabase -> 開 read_snapshot() 依序執行 PRAGMA integrity_check 與 foreign_key_check -> 全數通過回傳 True，否則回傳 False。"""
        with self.read_snapshot() as reader:
            integrity_rows = reader.query_all("PRAGMA integrity_check")
            if len(integrity_rows) != 1 or integrity_rows[0] != ("ok",):
                return False
            fk_rows = reader.query_all("PRAGMA foreign_key_check")
            return len(fk_rows) == 0

    def close(self) -> None:
        """ModuleDatabase -> 攔截活躍讀寫重入後標記 _closed，於 _pool_cond 等待在途讀者歸零並關閉唯讀池與 _write_conn -> 回傳 None；重入拋 ILLEGAL_LOCK_REENTRANCY。"""
        tid = threading.get_ident()
        with self._pool_cond:
            if self._write_owner_tid == tid:
                raise YscbError(
                    ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                    f"Cannot close ModuleDatabase '{self._uri_text}' from inside an active write_transaction().",
                )
            if self._reader_counts_by_tid.get(tid, 0) > 0:
                raise YscbError(
                    ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                    f"Cannot close ModuleDatabase '{self._uri_text}' from inside an active read_snapshot().",
                )
            self._closed = True
            idle_conns = list(self._idle_readers)
            self._idle_readers.clear()
            # Why: close() 先於 _pool_cond 等待在途唯讀連線歸還後再依 _write_lock -> _pool_lock 鎖序關閉寫連線，杜絕死鎖與懸空控制代碼。
            while self._borrowed_readers > 0:
                self._pool_cond.wait()
        for r_conn, _r_gate in idle_conns:
            _stg_safe_close_conn(r_conn)
        with self._write_lock:
            with self._pool_lock:
                write_conn = self._write_conn
                self._write_conn = None
                need_release = not self._open_path_released
                self._open_path_released = True
            _stg_safe_close_conn(write_conn)
            if need_release:
                _OpenDbPathState.instance().release(self._open_path_key, clean_path=self._physical_path)

    def __enter__(self) -> ModuleDatabase:
        """ModuleDatabase -> 呼叫 _ensure_open() 驗證未關閉後回傳 self -> 已關閉拋 YscbError(TEARDOWN_ERROR)。"""
        self._ensure_open()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """exc_type,exc,tb -> 離開區塊時呼叫 self.close() 排空讀者並釋放所有 SQLite 連線控制代碼 -> 回傳 None（不吞沒業務例外）。"""
        _ = (exc_type, exc, tb)
        self.close()
