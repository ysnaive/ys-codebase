# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：L1 SQLite WAL 五表持久化、4-Pass 確定性連結與兩段式增量重連 (`sub_04_l1_sqlite_store_and_4pass_linker`)  
> 建立日期：2026-12-20  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | SQLite WAL 五表持久化 (`store.py`) | 實作 `files`、`symbols`、`folded_groups`、`import_bindings`、`edges` 五表與 14 組索引之 `SchemaMigration`、批次讀寫、差量邊寫回與零鎖 `[Partial Siblings]` 讀取。 | P0 | [P00:DR-01] |
| **FR-02** | 4-Pass 確定性連結器 (`linker.py`) | 實作 Pass 1（`partial` 折疊 `MERGES_WITH` 與標頭/實作 `DECLARES`）、Pass 2（匯入綁定 + 8 輪 Barrel 展開）、Pass 3（`compile_dag` Type DAG + 欄位型別表）與 Pass 4（四階作用域瀑布 + `arg_count` 多載群消歧）。 | P0 | [P00:DR-01] |
| **FR-03** | 兩段式增量重連與 `ast.sync` (`sync_engine.py`) | 實作 `noop` / `body_only` / `contract_relink` / `rebuild` 四模式分流、前置副檔名過濾、冷庫游標自癒、單交易 `mark_generation_bumped()` 與 `AST_INDEX_UPDATED_EVENT` 零空轉守衛。 | P0 | [P00:DR-01], [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 同名不同目錄檔案（如 `a/util.py` 與 `b/util.py`）單側修改或刪除 | 全程以完整正規化 `file_path` 索引與比對，另一側零連坐誤刪。 |
| **EC-02** | 工作區含二進位或未註冊副檔名異動（如 `.png`、`.bin`） | 前置副檔名過濾直接跳過，零觸發 `ScopedVfs.read_bytes`。 |
| **EC-03** | 循環繼承（`class A(B): ...; class B(A): ...`）或 Barrel 循環再匯出 | `compile_dag(..., on_cycle="append_remaining")` 與 Pass 2 防環 8 輪上限安全收斂不崩潰。 |
| **EC-04** | `UNRESOLVED` 斷鏈或 `AMBIGUOUS` 歧義於後續補齊／移除衝突符號後同步 | `contract_relink` 自動癒合為 `RESOLVED`，與 `--rebuild` 100% 數學等價。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態與資源安全 | `dev check ast` 0 FAIL / 0 WARN；`0 ResourceWarning`；`body_only` 零讀取未改檔。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `WriteTransaction` 必須顯式呼叫 `tx.mark_generation_bumped()` 才會推進 `_yscb_generation`；禁止直接對 `_yscb_*` 系統表執行 SQL。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
SpaceClient.diff -> ext filter -> L0Service.parse_files(dirty only) ->
  [body_only: single-file Pass 4] | [contract_relink: SQLite projection + full Pass 1..4 + diff edge writeback]
  -> ModuleDatabase.write_transaction -> mark_generation_bumped -> emit AST_INDEX_UPDATED_EVENT
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/ast_engine/store.py` | New | 五表 `SchemaMigration`、`AstStore` 讀寫投影、差量邊寫回與 `[Partial Siblings]` 查詢 |
| `core_v2/yscb/source/ast/ast_engine/linker.py` | New | 4-Pass 確定性連結器（含 `compile_dag` Type DAG 與 `body_only` 快路徑） |
| `core_v2/yscb/source/ast/ast_engine/sync_engine.py` | New | `SpaceClient` 協調、冷庫游標自癒、兩段式增量重連與事件發射守衛 |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | 接入 `AstStore` 生命週期、掛載 `ast.sync` 與 `ast.outline` 零鎖 `[Partial Siblings]` |
| `core_v2/yscb/source/ast/tests/test_l1_store_and_linker.py` | New | `S06` 兩段重連等價性、斷鏈癒合、`partial`/`.hpp-.cpp` 折疊、Barrel、循環繼承與同名檔隔離測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `ModuleDatabase` 於 `AstModule.on_init` 採延遲開啟（lazy open on first L1 access），確保純 L0 `outline` / `slice` / `parse_files` / `query_regions` 在冷工作區零建立 `index.db`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# ast_engine/store.py
AST_SCHEMA_MIGRATIONS: Final[tuple[SchemaMigration, ...]]
class AstStore:
    def db_exists(self, vfs: ScopedVfs) -> bool: ...
    def get_or_open(self) -> ModuleDatabase: ...
    def close(self) -> None: ...
    def read_partial_siblings(self, reader: SnapshotReader, file_path: str) -> dict[str, tuple[PartialSiblingHint, ...]]: ...

# ast_engine/linker.py
def run_full_4pass_link(files: Mapping[str, LinkFileRecord], registry: GrammarRegistry) -> LinkOutcome: ...
def run_body_only_link(dirty_paths: frozenset[str], files: Mapping[str, LinkFileRecord], existing_bindings: Mapping[str, Mapping[str, ImportBindingRow]], registry: GrammarRegistry) -> dict[str, tuple[ResolvedEdgeRow, ...]]: ...

# ast_engine/sync_engine.py
def sync_index(ctx: TaskContext, store: AstStore, registry: GrammarRegistry, l0: L0Service, cfg: AstConfig, req: SyncInput) -> SyncOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：任何取消透過 `WriteTransaction(cancel_token=ctx.cancel_token)` 自動回滾並拋 `TaskCancelledException`。
- **階段決策紀錄**：`[P03:DR-01]` `edges` 表唯一鍵 `(source_file, is_synthetic, edge_ord, target_ord)` 確保單一 `ORDER BY` 即可重現完全確定的原邊與多載展開序。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-03 完整覆蓋 `ast.md §5.1~5.3` 與 `S06` 場景。
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋同名檔隔離、二進位過濾、循環繼承／Barrel 與斷鏈自動癒合。
- [x] **依賴純淨**：直接復用 `core.surface.sdk.compile_dag` 與 `ModuleDatabase`，零 `networkx`。
- **靈魂拷問與防護解法**：透過 `ast_generation == 0` 判定冷庫並自動重設游標，防止外部刪除 `index.db` 後增量同步靜默空轉。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `store.py`、`linker.py`、`sync_engine.py` | Modify | 清晰標註五表契約、4-Pass 消歧層級與兩段式等價性 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_04` 規格定稿，立即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ast_engine/store.py` 五表 `SchemaMigration`、讀寫投影、差量邊寫回與 `[Partial Siblings]`
- [x] **TASK-02**：實作 `ast_engine/linker.py` 4-Pass 確定性連結器（`compile_dag` Type DAG + `body_only` 快路徑）
- [x] **TASK-03**：實作 `ast_engine/sync_engine.py` 兩段式增量重連、冷庫自癒與 `module_entry.py` 掛載 `ast.sync`
- [x] **TASK-04**：撰寫 `test_l1_store_and_linker.py`（驗證 `S06` 等價性與斷鏈癒合），通過 `dev check` 與 `/tmp` 測試

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | 配合 Core 2.0 跨空間隔離策略，改由 `contributes/core.json` 宣告獨立 `ast/source` 空間（`compose: []`），避免遞移引用 `/workspace` 觸發 `ACCESS_DENIED` | 已實作並將預設 `default_spaces` 對齊 `ast/source` |
| TASK-04 | Major (Authorized) | S06 刪檔測試揭露 Core 2.0 `system_module.py:2889` 誤取 `rel_sp.value`（應為 `rel_sp.rel_path`）；觸發熔斷紅線 #2 並獲開發者授權選項 A 順手修復並補 `test_surface_sdk.py` 刪檔回歸測試 | 已修復並通過 `core` Gate 0 + 回歸測試 |
