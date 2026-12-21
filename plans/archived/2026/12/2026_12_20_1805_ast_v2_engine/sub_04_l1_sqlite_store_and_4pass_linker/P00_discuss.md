# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：L1 SQLite WAL 五表持久化、4-Pass 確定性連結與兩段式增量重連 (`sub_04_l1_sqlite_store_and_4pass_linker`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：推進 Umbrella 第四子計畫 `sub_04`，實作 `storage.local://ast/index.db` SQLite WAL 五表正規化持久化（`store.py`）、接入 `core.surface.sdk.compile_dag` 之零啟發式 4-Pass 確定性連結器（`linker.py`），以及與 `--rebuild` 100% 數學等價之兩段式增量重連與 `ast.sync` 任務（`sync_engine.py`）。
- **核心目標**：
  1. `ast_engine/store.py`：建立 `SchemaMigration` v1 五表正規化 Schema（`files`、`symbols`、`folded_groups`、`import_bindings`、`edges` 與 14 組索引）、`read_snapshot()` / `write_transaction()` / `mark_generation_bumped()` 封裝、SQLite 差量邊寫回，以及零鎖 `[Partial Siblings]` 查詢輔助。
  2. `ast_engine/linker.py`：實作零語言特判 4-Pass 確定性連結（Pass 1 同體折疊與標頭/實作配對 $\to$ Pass 2 匯入綁定與最多 8 輪 Barrel 定點展開 $\to$ Pass 3 `compile_dag` 無環 Type DAG 與欄位型別表 $\to$ Pass 4 四階作用域瀑布消歧與整數 `arg_count` 多載群解析）。
  3. `ast_engine/sync_engine.py` 與 `ast.sync`：實作前置副檔名白名單過濾（二進位檔零讀盤）、冷庫游標自癒（空庫自動 `reset_cursor` + `list_files`）、兩段式增量重連（`body_only` 快路徑 vs `contract_relink` 免重解析未改檔並自動癒合 `UNRESOLVED/AMBIGUOUS -> RESOLVED`）與 `AST_INDEX_UPDATED_EVENT` 零空轉發射守衛。
- **邊界排除 (Explicitly Excluded)**：不含 L1 查詢任務（`resolve`/`find`/`traverse`/5 CLI 語意命令）與 `_bg_sync`/`ast.clean`（屬 `sub_05`）；人工 Windows UX 遞延至 `sub_06 P06`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `contract_relink` 嚴格自 SQLite 投影未改檔之輕量符號頭、`raw_imports_json` 與原邊（`WHERE is_synthetic = 0 AND target_ord = 0`）進行記憶體 Pass 1～4，確保與 `--rebuild` 100% 數學等價且僅差量改寫邊指紋變動檔案。
- **[P00:DR-02]** `ast.sync` 偵測 `ast_generation == 0`（首次建庫或外部手動刪庫）時先重設 `SpaceScanner` 游標或以 `list_files` 全量枚舉並 `ack_cursor`，根除游標漂移導致空同步風險。

---

## 3. 開放議題與確認紀錄

- 承續主計畫長任務授權，無未決開放議題。
