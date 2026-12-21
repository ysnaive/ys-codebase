# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：L1 確定性查詢、多跳圖譜遍歷、併發追平與 12 支 CLI 門面 (`sub_05_l1_query_traverse_and_cli_surface`)  
> 建立日期：2026-12-21  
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
| **FR-01** | 確定性選擇器解析 (`selector.py`) | 支援 `file_prefix`、`kind_filter`、`qualified_name`、`param_types`、`ordinal` 消歧，精準區分 `RESOLVED`、`OVERLOAD_GROUP`、`AMBIGUOUS` (`exit_code=1`) 與 `NOT_FOUND`。 | P0 | [P00:DR-01] |
| **FR-02** | L1 查詢、圖譜遍歷與多型展開 (`engine.py`) | 實作 `query_nodes`（含 `--min-lines`、`--orphans-only` 排除自呼叫與預設排除 `is_exported`、`--include-markup`）、`traverse_edges`（`WITH RECURSIVE` 去環 BFS、`expand_overrides` 具象實作展開、`--status-filter unresolved` 審計、保留遞迴自呼叫邊）。 | P0 | [P00:DR-01] |
| **FR-03** | 三態追平、`_bg_sync`、`ast.clean` 與 12 支 CLI 門面 | 實作查詢前置三態追平（`0` / `1..5` 無鎖重入自動追平 / `>5` 陳舊快照）、`_bg_sync` (`DAEMON_ONLY`, `PREEMPT`, `background_only=True`)、`ast.clean` (`COLD_ONLY`, `GATED`)、`outline -m`、裸選擇器 `slice` 與 5 支便利 CLI 子命令。 | P0 | [P00:DR-01], [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 跨型別撞名裸短名（如 `close`） | 回傳 `AMBIGUOUS` 與完整候選卡，`exit_code() == 1`，不作猜測。 |
| **EC-02** | 函式僅有自身遞迴呼叫（`source_id == target_id`） | `--orphans-only` 仍視為零外部入邊孤兒；`ast callers` 保留自呼叫邊。 |
| **EC-03** | `pending_dirty_files` 介於 `1..5` vs `>5` | `1..5` 自動呼叫 `AST_SYNC_REF`（零 `ILLEGAL_LOCK_REENTRANCY`）；`>5` 且 `sync=False` 秒回 `is_stale=True` 快照。 |
| **EC-04** | `ast.clean` 清除整庫 | 先關閉 `ModuleDatabase` 句柄再刪除 `index.db*`，並呼叫 `ctx.spaces.reset_cursor` 與發射 `action="cleaned"` 事件。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 靜態與資源安全 | `dev check ast` 0 FAIL / 0 WARN；`0 ResourceWarning`；`ast` CLI 12 子命令索引完整編譯。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** Core 2.0 `@on_event(..., mapper=...)` 接收 `Sequence[SpaceUpdatedEventPayload]` 直接展開 `ev.spaces`，並須設 `background_only=True` 避免阻塞前景掃描。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
CLI 12 subcommands / SDK 10 TaskRefs -> module_entry.py (lock=None for queries; ast:db PREEMPT for sync/clean/_bg_sync)
  -> engine.py (tri-state catchup -> db.read_snapshot -> selector.py / SQLite query & WITH RECURSIVE BFS / compile_dag overrides)
  -> HumanRenderable DTOs (compact grouped text / JSON purity)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/ast_engine/selector.py` | New | L1 符號選擇器確定性解析與資料庫行轉 `SymbolNode` |
| `core_v2/yscb/source/ast/ast_engine/engine.py` | New | `AstService`：三態追平、`query_nodes`、`traverse_edges`、多型展開、`outline -m`、裸選擇器 `slice` 與 `clean` |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | 掛載 `resolve`、`query_nodes` (`find`)、`traverse_edges` (`traverse`)、5 支便利 CLI 子命令、`_bg_sync` 與 `clean` |
| `core_v2/yscb/source/ast/tests/test_l1_queries_and_cli.py` | New | 覆蓋 `S02 -m`、`S05`、`S07`、`S08`、`ast.clean` 與 12 支 CLI 整合驗證 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `status_filter=UNRESOLVED` 時因 `target_id IS NULL`，針對 `direction=IN/BOTH` 同時比對 `target_expr` 符號名與 `source_id` 所在型別／檔案對種子型別之欄位引用，確保如 `traverse LifoResourceStack -d in --status-filter unresolved` 精準攔截懸空呼叫。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# ast_engine/selector.py
def resolve_selectors(reader: SnapshotReader, selectors: Sequence[str], *, spaces: tuple[str, ...] = ()) -> tuple[ResolvedSelectorItem, ...]: ...

# ast_engine/engine.py
class AstService:
    def resolve(self, ctx: TaskContext, req: ResolveInput, cfg: AstConfig) -> ResolveOutput: ...
    def query_nodes(self, ctx: TaskContext, req: QueryNodesInput, cfg: AstConfig) -> QueryNodesOutput: ...
    def traverse_edges(self, ctx: TaskContext, req: TraverseEdgesInput, cfg: AstConfig) -> TraverseEdgesOutput: ...
    def outline_merged(self, ctx: TaskContext, req: OutlineInput, cfg: AstConfig) -> OutlineOutput: ...
    def slice_parts(self, ctx: TaskContext, req: SlicePartsInput, cfg: AstConfig) -> SlicePartsOutput: ...
    def clean(self, ctx: TaskContext, req: CleanInput, cfg: AstConfig) -> CleanOutput: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`AMBIGUOUS` 與 `NOT_FOUND` 透過 `ExitCodeProvider.exit_code() == 1` 回傳結構化候選卡而非拋未捕捉例外。
- **階段決策紀錄**：`[P03:DR-01]` 5 支便利 CLI 子命令於 `module_entry.py` 定義最簡專屬 Input DTO（`CallersCliInput`、`CalleesCliInput`、`ImpactCliInput`、`HierarchyCliInput`、`RefsCliInput`），完全對齊 `ast.md §4.1` 參數簽名。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-03 完整覆蓋 `ast.md §4~5.4` 與 `S02/S05/S07/S08`。
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋歧義候選卡、自呼叫處理、三態追平零鎖重入與 Windows 安全清庫。
- [x] **依賴純淨**：多型展開直接復用 `core.surface.sdk.compile_dag`，零新增第三方依賴。
- **靈魂拷問與防護解法**：`_bg_sync` 收到無關空間之 `SPACE_UPDATED_EVENT` 時先與 `ast` 追蹤空間取交集，避免無意義寫鎖競爭。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `selector.py`、`engine.py`、`module_entry.py` | Modify | 清晰標註消歧優先序、三態追平邊界與 12 子命令語意 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_05` 規格定稿，立即進入實作。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ast_engine/selector.py`（SQLite 行重建 `SymbolNode` 與多條件確定性消歧）
- [x] **TASK-02**：實作 `ast_engine/engine.py`（`AstService`：三態追平、`query_nodes`、`traverse_edges`、`compile_dag` 多型展開、`outline -m`、裸選擇器 `slice` 與 `clean`）
- [x] **TASK-03**：更新 `module_entry.py`（掛載 12 支 CLI 子命令、10 支公開 SDK 任務與 `ast.bg_sync` 事件訂閱）
- [x] **TASK-04**：撰寫 `tests/test_l1_queries_and_cli.py`（覆蓋 `S02 -m`、`S05`、`S07`、`S08`、`ast.clean`）並通過 `dev check` + `/tmp` 全測

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Core 2.0 `TaskId` 語法禁止底線開頭之任務名，故將背景事件訂閱任務名由 `ast._bg_sync` 正名為 `ast.bg_sync`（`cli=None`, `DAEMON_ONLY`） | 已修正並通過合約編譯與 `dev check` |
| TASK-02 | Minor | `--orphans-only` 過濾條件補上 `e.is_code_edge = 1`，確保 Markdown 文件 `REFERENCES` 不會掩蓋零程式碼入邊之死碼，同時保留 `ast refs` 全引用檢出 | 已實作並經 `S08` 雙向驗證 |
