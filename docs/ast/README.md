---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/ast/manifest.json"
  - "yscb/source/ast/sdk.py"
  - "yscb/source/ast/module_entry.py"
  - "yscb/source/ast/contributes/ast.json"
  - "yscb/source/ast/configurable/config.project.json.tmpl"
related_docs:
  - "./engine.md"
  - "./DESIGN_NOTES.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-26"
---

# `ast 2.0` 靜態語法與確定性符號圖譜模組

`ast 2.0`（`yscb/source/ast/`）是運行於 `Core 2.0` 微內核之 **Tier 1 純唯讀多語言語法樹、無名語法區段擷取與跨檔確定性符號圖譜引擎**，配置獨立 Tree-sitter 虛擬環境（`venv_group: "ast"`），向上游工作流與 `knowledge-db` 提供毫秒級讀碼原語與靜態影響面分析。

---

## 1. 核心定位與職責邊界

- **核心能力**：
  - **L0 無狀態即時原語**：經 `ScopedVfs` 或記憶體 `inline_content` 單檔解析，提供零索引阻塞之符號大綱（`outline`）、8 槽位無損部位切片（`slice`，含真實行號 `skeleton`）與無名 CST 區段擷取（`ast.query_regions`）。
  - **跨空間多字面值直掃（`grep`）**：無鎖並發掃描全部納管空間之精確字面值，內建二進位跳過與自適應輸出折疊。
  - **L1 SQLite WAL 確定性圖譜**：持久化於 `storage.local://ast/index.db`（7 表、`v1`–`v4` 遷移），執行零啟發式 4-Pass 跨檔連結、兩段式等價增量同步與多跳拓撲查詢（`find`、`callers`、`callees`、`impact`、`hierarchy`、`refs`、`traverse`）。
  - **零特例平權擴充**：內建 10 種格式 100% 透過 `contributes/ast.json` 自我注入，外部模組享有完全對稱之擴充介面。
- **明確不做（嚴格邊界）**：
  - 零檔案修改或位元組寫入原語（純唯讀分析）。
  - 零內核語言特判分支（`ast_engine/` 嚴禁 `if language == ...`）。
  - 零模糊啟發式猜測（跨型別重名一律回報 `AMBIGUOUS` 與 `exit_code=1`）。
  - 零 `networkx`、`pickle` 與執行期 `pip`；根目錄嚴禁 `__init__.py` 與 `ast/` 子目錄以防遮蔽標準庫 `import ast`。

---

## 2. 模組套件與單向依賴拓撲

```mermaid
flowchart TD
    SDK["sdk.py (yscb.ast.sdk 純唯讀契約 SSOT)"]
    MODELS["ast_engine/models.py (型別身分重匯出與 Span 收斂)"]
    ENTRY["module_entry.py (AstModule / 13 CLI + 內部 @task)"]
    ENG["ast_engine/engine.py (AstService 協調核)"]
    GREP["ast_engine/grep_service.py (跨空間多字面值直掃)"]
    QH["ast_engine/query_helpers.py (find 折疊與 import/type_expr 補掃)"]
    L0["ast_engine/l0_service.py & parsers/ & slicer.py (L0 驅動與切片)"]
    SYNC["ast_engine/sync_engine.py (增量追平與兩段式重連)"]
    L1["ast_engine/linker.py & selector.py (4-Pass 連結與選擇器)"]
    DB["ast_engine/store.py (SQLite WAL 七表持久化)"]
    REG["ast_engine/grammar_registry.py (Contributes 聚合與懶載 Grammar)"]

    MODELS --> SDK
    ENTRY --> MODELS
    ENTRY --> ENG
    ENG --> GREP
    ENG --> QH
    ENG --> L0
    ENG --> L1
    ENG --> DB
    SYNC --> L0
    SYNC --> L1
    SYNC --> DB
    L0 --> REG
    L1 --> REG
```

---

## 3. CLI 13 子命令速查矩陣

| 分層 | CLI 子命令 | 綁定 `TaskId` | 安全 / 派發 | 核心定位 |
| :--- | :--- | :--- | :--- | :--- |
| **L0** | `yscb ast outline <files...> [-v] [-b] [-k] [-m] [--no-doc]` | `ast.outline` | `SAFE` / `HYBRID` | 零鎖階層符號大綱；`index.db` 存在時附註 `[Partial Siblings]`，`-m` 合併跨檔分部宣告 |
| **L0** | `yscb ast slice <targets...> [-p <slot>] [--raw]` | `ast.slice_parts` | `SAFE` / `HYBRID` | 8 槽位無損切片（`<path>::<fqn>` 純 L0）；未命中提供類別迷你大綱建議 |
| **直掃** | `yscb ast grep <patterns...> [-g] [-f] [--ftype] [-s] [-i]` | `ast.grep` | `SAFE` / `HYBRID` | 零鎖跨空間多字面值精確掃描，自適應 4,000 字元預算折疊 |
| **L1** | `yscb ast find [query] [-f] [-s] [-l] [-k] [-v] [--orphans-only] [--min-lines]` | `ast.query_nodes` | `SAFE` / `HYBRID` | 正交符號檢索、向上父容器折疊、零入邊死碼審計與行數門檻篩選 |
| **L1** | `yscb ast callers <seeds...> [--depth 1] [--include-refs] [-s] [--sync]` | `ast.callers` | `SAFE` / `HYBRID` | 反向查上游程式碼呼叫者（保留遞迴自呼叫邊） |
| **L1** | `yscb ast callees <seeds...> [--depth 1] [--no-expand-overrides] [-s] [--sync]` | `ast.callees` | `SAFE` / `HYBRID` | 正向查下游被呼叫目標，預設展開抽象／介面具象實作 |
| **L1** | `yscb ast impact <seeds...> [--depth 3] [--include-refs] [-s] [--sync]` | `ast.impact` | `SAFE` / `HYBRID` | 多跳上游影響面爆炸半徑（`CALLS`/`INHERITS`/`IMPLEMENTS`） |
| **L1** | `yscb ast hierarchy <seeds...> [-d both\|in\|out] [--depth 4] [-s] [--sync]` | `ast.hierarchy` | `SAFE` / `HYBRID` | 型別繼承、介面實作與 `partial` / 標頭實作同體關係展開 |
| **L1** | `yscb ast refs <seeds...> [-s] [--sync]` | `ast.refs` | `SAFE` / `HYBRID` | 刪碼前全引用防線：含呼叫、繼承、匯入、文檔引用與 `type_expr` 欄位型別 |
| **L1** | `yscb ast traverse <seeds...> [-d] [-k] [--depth] [--status-filter] [-s]` | `ast.traverse_edges` | `SAFE` / `HYBRID` | 通用多邊種有向圖走訪（含 `--status-filter unresolved` 斷鏈審計） |
| **L1** | `yscb ast status [-s]` | `ast.status` | `SAFE` / `HYBRID` | $O(1)$ 零鎖查詢世代水位、空間髒檔數與已安裝語法清單 |
| **L1** | `yscb ast sync [-s] [--rebuild]` | `ast.sync` | `CONDITIONAL` / `HYBRID` | `ast:db` `PREEMPT` 寫鎖執行兩段式增量同步或全量重建 |
| **L1** | `yscb ast clean [-s]` | `ast.clean` | `CONDITIONAL` / `COLD_ONLY` | 冷啟動關閉句柄後安全清庫或按空間移除 M:N 歸屬並重設游標 |

---

## 4. 組態與擴充點速查

- **模組組態 `AstConfig`（`config://ast`）**：
  - `default_spaces: ()`（預設空值，由專案或模組透過 `contributes` 宣告 L1 空間）
  - `auto_sync_max_dirty_files: 5`（查詢前置自動追平髒檔上限）
  - `max_batch_size: 256`（單次 `parse_files` / `query_regions` 批次上限）
  - `max_traverse_depth: 16`、`max_traverse_nodes: 2000`（圖譜遍歷上限）
- **雙扁平擴充點（`AST_EXTENSION_POINTS`）**：
  - `spaces`（`EXTEND`）：納管 `core.space` ID 清單（裸名自動補前導 `/`）。
  - `languages`（`MERGE`）：以 `lang_id` 為鍵宣告 `LanguageSpec`。內建 10 格式：`python`、`csharp`、`cpp`、`c`、`typescript`（含 `.tsx` 覆寫）、`javascript`、`markdown`（區塊＋行內雙層 Grammar ＋ `ast.refine_markdown`）、`html`（`ast.parse_html`）、`css`（`ast.parse_css`）、`spice`（`ast.parse_spice`）。

---

## 5. 延伸閱讀

- [引擎內部架構與查詢語意](./engine.md)：L0 雙原語與 Markdown 雙層區段、L1 七表 Schema、4-Pass 連結器、各指令行為與 `sdk.py` 契約。
- [設計備忘與防坑邊界](./DESIGN_NOTES.md)：`DN-01`–`DN-08` 反直覺妥協與不可打破之不變量（異動 `ast` 前必讀）。
- [專案全域總覽](../_project/OVERVIEW.md) 與 [Core 2.0 微內核總覽](../core/README.md)。
