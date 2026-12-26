---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/manifest.json"
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/knowledge_db/config.py"
  - "yscb/source/knowledge-db/contributes/core.json"
  - "yscb/source/knowledge-db/contributes/ast.json"
  - "yscb/source/knowledge-db/contributes/knowledge-db.json"
  - "yscb/source/knowledge-db/contributes/agents-workflow.json"
related_docs:
  - "../_project/OVERVIEW.md"
  - "../ast/README.md"
  - "./spec.md"
  - "./governance.md"
  - "./reference.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# `knowledge-db` 模組概覽 (`kdb`)

`knowledge-db 2.0`（CLI 短別名 `kdb`）是 YS-Codebase 2.0 生態系之 **Tier 0 純標準庫**（`pip_dependencies: {}`，零第三方依賴）文檔靜態治理與雙向領域詞典模組。本模組依單向無環依賴鏈 `core -> ast -> knowledge-db` 運作，並將 `agents-workflow` 宣告為選配依賴（缺席時由 `entry_dtos.py` 降級 DTO 隔離，不影響模組載入與核心 CLI 運作）。

## 1. 職責邊界與零號公理

| 維度 | 本模組負責（Do） | 本模組不負責（Do Not） |
| :--- | :--- | :--- |
| **文檔清冊與分流** | 依頂部 YAML Frontmatter 託管簽章鍵將納管空間 `.md` 分流至 `managed_docs` / `unmanaged_docs` 雙表，超量時按目錄自動摺疊 | 不硬編碼專案目錄結構，亦不對未託管文檔（如 `SKILL.md`）報錯 |
| **靜態一致性檢核** | 執行確定性 `D1`–`D4` 檢核與下游 `contributes.knowledge-db.checkers` 自訂規則派發（含 Fail-Closed 錯誤收斂） | 不檢核自然語言敘述是否過時（正文語意同步由 `kdb.sync-docs` 人工停靠承接） |
| **開放標籤與通用標準** | 持有 `kdb.docs://` 協議、`/docs` 空間與領域無關之 `standards-docs` 技能及 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽；`doc_types` 預設為 `[]` | 不預先綁定軟體工程或其他領域的 `doc_type` 分類與伴生規則（由下游領域模組注入） |
| **雙向領域詞典** | 合併唯讀 `Contributes 2.0` 基底與 Git 版控專案詞典，提供雙向同義詞／別名批次查詢（`means`）與 CRUD（`lexicon`） | 不收錄設計備忘編號或計畫決策編號（一律拒寫），不介入語意排序 |
| **跨檔全文檢索** | 無（2.0 已徹底退役 BM25 / ONNX 向量與 RRF，詳見 [設計備忘](./DESIGN_NOTES.md)） | 跨檔字面值與符號檢索統一委由 [AST 模組](../ast/README.md)（`ast grep` / `find` / `outline` / `slice`） |

> [!NOTE]
> **零號公理（100% 版控檔案衍生性）**：本模組絕不保存脫離 Git 版控的隱藏記憶。本機 SQLite WAL 索引庫 `storage.local://knowledge-db/index.db` 隨時可整包刪除，並由工作區 Markdown、模組 `Contributes 2.0`、專案組態與 Git 版控 `storage://knowledge-db/lexicon.json` 完整無損重建。

## 2. 原生資產與跨模組協同定位

- **原生協議與空間**：透過 `contributes/core.json` 宣告 `kdb.docs://`（綁定 `KnowledgeDBConfig.paths` 中 `KdbPathsConfig.docs`，預設 `project://docs`）與 `knowledge-db/docs` 空間，並於 `contributes/ast.json` 與 `contributes/knowledge-db.json` 註冊 `["/docs"]`。
- **可擴充治理契約**：暴露 4 個 `Contributes 2.0` 擴充點（`spaces`、`doc_types`、`checkers`、`lexicon`）與公開 SDK（`yscb.knowledge_db.sdk`，含 4 支 `TaskRef` 及 `DocCheckHookRequest` / `DocCheckHookResult` 鉤子契約）。
- **選配工作流掛載**：當專案安裝 `agents-workflow` 時，自動註冊 `manual-kdb` 與 `standards-docs` 技能，並將兩段式文檔同步門禁 `kdb.sync-docs` 織入 `code.full` 與 `code.iterate` 的 `code.p06` → `code.p07` 之間。

## 3. 文件導覽（依讀者視角分流）

| 閱讀目的 | 目標文檔 | 文檔類型 |
| :--- | :--- | :--- |
| **確認下游使用端行為、CLI 裁決與 BUG 判準** | [下游使用端規格書 (`spec.md`)](./spec.md) | `coding.spec` |
| **深入維護內部管線、探針快取、SQLite 與同步狀態機** | [文檔治理機制、詞典引擎與同步門禁 (`governance.md`)](./governance.md) | `coding.design` |
| **精確查詢 CLI 旗標、組態／Contributes Schema 與 SDK DTO** | [CLI、組態、擴充點與 SDK 參考 (`reference.md`)](./reference.md) | `coding.reference` |
| **修改前必讀之架構取捨與防坑不變量 (`DN-01`–`DN-06`)** | [設計備忘與防坑邊界 (`DESIGN_NOTES.md`)](./DESIGN_NOTES.md) | `coding.adr` |
| **跨模組全域拓撲與相依模組脈絡** | [專案全域總覽](../_project/OVERVIEW.md)｜[AST 模組概覽](../ast/README.md) | `coding.overview` |
