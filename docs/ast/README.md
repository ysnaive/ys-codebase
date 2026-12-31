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
  - "./spec.md"
  - "./engine.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
  - "../_project/OVERVIEW.md"
  - "../core/README.md"
last_updated: "2026-12-30"
---

# `ast 2.0` 靜態語法與確定性符號圖譜模組

`ast 2.0`（`yscb/source/ast/`）是運行於 `Core 2.0` 微內核之 **Tier 1 純唯讀多語言語法樹、無名語法區段擷取、跨空間多字面值直掃與確定性符號圖譜引擎**，配置獨立 Tree-sitter 虛擬環境（`venv_group: "ast"`），向上游工作流與 `knowledge-db` 提供零鎖讀碼原語與靜態影響面分析。

---

## 1. 核心定位與職責邊界

- **核心能力**：
  - **L0 無狀態即時原語**：經 `ScopedVfs` 或記憶體 `inline_content` 單檔解析，提供零索引鎖之階層符號大綱（`outline`）、8 槽位無損部位切片（`slice`，含真實行號 `skeleton`）與無名 CST 區段擷取（`ast.query_regions`）。
  - **跨空間多字面值直掃（`grep`）**：無鎖掃描全部納管空間（含源碼、測試與文檔）之精確字面值，內建二進位跳過與自適應輸出折疊。
  - **L1 SQLite WAL 確定性圖譜**：持久化於 `storage.local://ast/index.db`（7 表、`v1`–`v4` 遷移），執行零啟發式 4-Pass 跨檔連結、兩段式增量同步與多跳拓撲查詢（`find`、`callers`、`callees`、`impact`、`hierarchy`、`refs`、`traverse`）。
  - **零特例平權擴充**：內建 10 種格式 100% 透過 `contributes/ast.json` 自我注入，外部模組與專案 `config://ast/contribute.json` 享有完全對稱之擴充介面。
- **明確不做（嚴格邊界）**：
  - 零檔案修改或位元組寫入原語（純唯讀分析）。
  - 零內核語言特判分支（`ast_engine/` 嚴禁 `if language == ...`）。
  - 零模糊啟發式猜測（跨容器重名一律回報 `AMBIGUOUS` 並回傳 `exit_code=1`）。
  - 零 `networkx`、`pickle` 與執行期 `pip`；模組根目錄嚴禁 `__init__.py` 與 `ast/` 子目錄以防遮蔽 Python 標準庫 `import ast`。

---

## 2. 模組套件與單向依賴拓撲

```mermaid
flowchart TD
    SDK["sdk.py (yscb.ast.sdk 純唯讀契約 SSOT)"]
    MODELS["ast_engine/models.py (型別身分重匯出與 Span 收斂)"]
    ENTRY["module_entry.py (AstModule / 13 CLI + 內部 @task)"]
    ENG["ast_engine/engine.py & 查詢/走訪/清庫子模組 (AstService 協調核)"]
    GREP["ast_engine/grep_service.py (跨空間多字面值直掃)"]
    QH["ast_engine/query_helpers.py (find 折疊與 import/type_expr 補掃)"]
    L0["ast_engine/l0_service.py & parsers/ & slicer.py (L0 驅動與切片)"]
    SYNC["ast_engine/sync_engine.py (增量追平與兩段式重連)"]
    L1["ast_engine/linker.py & selector.py (4-Pass 連結與選擇器)"]
    DB["ast_engine/store*.py (SQLite WAL Schema/Codec/CRUD/Planner)"]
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

## 3. CLI 13 子命令一覽

| 分層 | CLI 子命令 | 綁定 `TaskId` | 安全 / 派發 | 核心定位 |
| :--- | :--- | :--- | :--- | :--- |
| **直掃** | `yscb ast grep` | `ast.grep` | `SAFE` / `HYBRID` | 零鎖跨空間多字面值精確掃描，自適應 4,000 字元折疊 |
| **L0** | `yscb ast outline` | `ast.outline` | `SAFE` / `HYBRID` | 零鎖階層符號大綱；支援 `-m` 合併跨檔分部宣告 |
| **L0** | `yscb ast slice` | `ast.slice_parts` | `SAFE` / `HYBRID` | 8 槽位無損切片（`<path>::<fqn>` 純 L0）；未命中提供迷你大綱 |
| **L1** | `yscb ast find` | `ast.query_nodes` | `SAFE` / `HYBRID` | 正交符號檢索、父容器折疊、零入邊死碼審計與行數門檻 |
| **L1** | `yscb ast callers` | `ast.callers` | `SAFE` / `HYBRID` | 上游程式碼呼叫者（保留遞迴自呼叫邊） |
| **L1** | `yscb ast callees` | `ast.callees` | `SAFE` / `HYBRID` | 下游被呼叫目標（預設展開抽象／介面具象實作） |
| **L1** | `yscb ast impact` | `ast.impact` | `SAFE` / `HYBRID` | 多跳上游影響面爆炸半徑（預設 `depth=3`） |
| **L1** | `yscb ast hierarchy` | `ast.hierarchy` | `SAFE` / `HYBRID` | 繼承、介面實作與 `partial`／標頭實作同體展開 |
| **L1** | `yscb ast refs` | `ast.refs` | `SAFE` / `HYBRID` | 刪碼前全引用防線（含顯式匯入與 `type_expr` 型別引用） |
| **L1** | `yscb ast traverse` | `ast.traverse_edges` | `SAFE` / `HYBRID` | 通用多邊種有向圖走訪（含 `unresolved` 斷鏈審計） |
| **L1** | `yscb ast status` | `ast.status` | `SAFE` / `HYBRID` | $O(1)$ 零鎖世代水位、空間髒檔數與語法可用狀態 |
| **L1** | `yscb ast sync` | `ast.sync` | `CONDITIONAL` / `HYBRID` | `ast:db` `PREEMPT` 兩段式增量同步或 `--rebuild` 全量重建 |
| **L1** | `yscb ast clean` | `ast.clean` | `CONDITIONAL` / `COLD_ONLY` | 冷啟動關閉句柄後安全清庫或按空間移除歸屬與游標 |

---

## 4. 知識庫導航（依讀者視角分流）

| 文檔 | 分類 | 適用讀者與內容焦點 |
| :--- | :--- | :--- |
| [下游使用端規格書](./spec.md) | `coding.spec` | CLI 13 指令預期行為、選擇器語意、折疊／截斷預算、退出碼與 SDK 契約判準 |
| [引擎內部架構設計](./engine.md) | `coding.design` | L0 Tree-sitter／Markdown 雙層驅動、L1 SQLite WAL 七表、4-Pass 連結與查詢規劃器 |
| [精確查表手冊](./reference.md) | `coding.reference` | 全量 CLI 旗標矩陣、選擇器文法、10 內建語言規格、`.scm` Capture、SDK DTO 與組態表 |
| [設計備忘與防坑邊界](./DESIGN_NOTES.md) | `coding.adr` | `DN-01`–`DN-09` 反直覺取捨與不可違反之系統不變量（修改 `yscb/source/ast/` 前必讀） |
| [專案全域總覽](../_project/OVERVIEW.md) | `coding.overview` | 生態系跨模組互動（如 `knowledge-db` 貢獻 `/docs`、`agents-workflow` 貢獻 `/plans`） |
