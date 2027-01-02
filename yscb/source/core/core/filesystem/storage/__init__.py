"""持久化門面：匯出 ModuleDatabase(SQLite WAL) 與 BlobVault。
職責：重匯出公開型別與交易介面；不管連線或 OS I/O。
信任：外部參數委派 ScopedVfs 與值物件驗 storage.local://。
並發：無全域狀態，鎖序與原子寫入由各匯出類別維護。
"""

from core.filesystem.storage.blob_vault import BlobVault
from core.filesystem.storage.database import (
    ModuleDatabase,
    SchemaMigration,
    SnapshotReader,
    SqlParam,
    SqlParams,
    SqlRow,
    StorageOpenOptions,
    WriteTransaction,
    stg_open_readonly_connection,
)

__all__ = (
    "BlobVault",
    "ModuleDatabase",
    "SchemaMigration",
    "SnapshotReader",
    "SqlParam",
    "SqlParams",
    "SqlRow",
    "StorageOpenOptions",
    "WriteTransaction",
    "stg_open_readonly_connection",
)
