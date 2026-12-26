---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/manifest.json"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/knowledge_db/store/schema.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/checker.py"
related_docs:
  - "./README.md"
  - "./governance.md"
  - "../ast/README.md"
last_updated: "2026-12-26"
---

# `knowledge-db` 設計備忘與防坑邊界

本文件集中收錄 `knowledge-db 2.0` 中反直覺的架構取捨、不可打破之契約不變量與高風險防坑邊界；修改本模組核心邏輯前必讀。

## `DN-01`：退役 BM25 / ONNX 向量檢索與 RRF，收斂為純標準庫靜態治理

早期設計曾規劃於 `knowledge-db` 內維護四欄 Okapi BM25 倒排表、FastEmbed ONNX 離線向量推論、雙軌 RRF 融合排序及複寫 `symbols` 表。該架構在實戰中造成三大結構負擔：① 引入重型第三方依賴（`fastembed` / `onnxruntime` / `numpy` / `huggingface-hub`）與模型下載網路守門；② 與 `ast` 的 SQLite 符號索引重複寫入與雙重同步放大；③ 實際跨檔探索由 [AST 模組](../ast/README.md) 的零鎖多字面值批次掃描（`ast grep`）搭配 `find` / `outline` / `slice` 已能以更低延遲與零幻覺完整覆蓋。

因此 `knowledge-db 2.0` 徹底剝離搜尋引擎職責：`manifest.json` 收斂為純 Python 標準庫（`pip_dependencies: {}`），`index.db` Schema v4 顯式執行 `DROP TABLE IF EXISTS postings / symbol_vectors / symbols`，僅保留 `file_spaces`、`managed_docs`、`unmanaged_docs` 三表聚焦文檔治理與領域詞典。

> [!CAUTION]
> 嚴禁在 `knowledge-db` 重新引入 `fastembed`、`onnxruntime`、向量快取或複寫 `symbols` 表，亦不得新增搜尋類 CLI 指令與 `ast` 重疊；`TestKdbConstitutionalAudit` 亦強制守門 `pip_dependencies == {}` 與 `venv_group` 缺席。

## `DN-02`：`kdb means` 查無詞條亦回傳退出碼 `0`（不實作 `ExitCodeProvider`）

`MeansOutput` 刻意僅繼承 `HumanRenderable` 而不實作 `ExitCodeProvider`（對照 `DocsCheckOutput` 於 `error_count > 0` 回傳退出碼 `1`）。當查詢單詞或多詞批次中包含詞典未收錄的術語時，`means` 會正常渲染已命中詞條、將未命中詞彙收入 `unmatched_terms` 並印出引導改用 `yscb ast grep` 的提示，但退出碼恆為 `0`。

這是為了保護 Agent 與開發者在終端以 `&&` 串接多步驟探索指令（例如先查術語定義再接續查詢符號或清單）：術語未收錄屬正常資訊探索結果，而非命令執行錯誤；唯有輸入參數為空（0 個有效詞彙）時才拋出 `CODEC_VALIDATION_FAILED`。

> [!CAUTION]
> 切勿為 `MeansOutput` 補上 `ExitCodeProvider` 或在 `unmatched_terms` 非空時拋出業務錯誤，否則會破壞既有 E2E 契約並導致所有 `kdb means ... && ...` 鏈式指令意外中斷。

## `DN-03`：`max_rendered_issues` 輸出摺疊與嚴格 `error_count == 0` 門禁解耦

大型知識庫一次改動可能同時暴露數十至數百筆 `D1`–`D4` 診斷，若毫無上限地輸出至終端會直接撐爆上下文視窗。因此 `DocsCheckOutput.render_text()` 實作了雙重呈現保護：

1. **錯誤優先排序**：先將 `ERROR` 全數排於 `WARN` 之前，再依 `(file_path, line)` 排序，確保少量致命斷鏈不會被大量 `D4` 警告擠出視窗。
2. **條數與字元雙預算摺疊**：達 `max_rendered_issues`（預設 `25`）或 `4,500` 字元預算後停止逐條展開，將剩餘問題按檔案聚合計數並提示縮小 `path_prefixes`；`gate_sync_docs` 在 `FAIL` 時亦以 `max_rendered_issues` 截斷錯誤清單並追加 `DOCS_CHECK_FOLDED` 摘要項。

> [!CAUTION]
> 輸出摺疊**僅作用於呈現層**。`run_docs_check` 必須完整掃描所有目標託管文檔並累積完整 `error_count`：`error_count > 0` 時退出碼必為 `1`、`last_docs_check_gen` 必歸零、`gate_sync_docs` 必回傳 `FAIL`。嚴禁為節省輸出而提前跳出檢核迴圈。

## `DN-04`：`kdb.docs://` 單一歸屬與「非純 `plans` 空間簽章」重驗快通

`knowledge-db` 透過 `contributes/core.json` 宣告 `kdb.docs://`（對應 `KnowledgeDBConfig.paths.docs`，預設 `project://docs`）與 `knowledge-db/docs` 空間，並於 `contributes/knowledge-db.json` 僅自註冊 `"spaces": ["/docs"]`（其餘業務空間如 `"/plans"` 由 `agents-workflow` 或宿主專案 `config://knowledge-db/contribute.json` 按需注入）。

同時，在工作流通過 `kdb.sync-docs` 並進入 `code.p07` 後，開發者與 Agent 必然會持續編輯 `plans/` 下的結案摘要檔（例如 `P07_walkthrough.md`）。若已通過的 `kdb.sync-docs` 在每次 `aw plan check` 重驗時，因 `/plans` 空間世代前進就重複觸發全倉同步與 `D1`–`D4` 掃描，會帶來無意義的延遲。因此系統以 `last_docs_check_sig` 記錄「治理策略指紋（`spaces`、`docs_root`、`doc_types`、啟用中 `checkers`）+ 所有非純 `plans` 空間之 `(space_gen, merkle_root)`」，重驗時簽章一致即直接 `PASS`。

> [!CAUTION]
> 排除條件嚴格限定為「屬於 `plans` 空間 **且** `list_managed_doc_spaces()` 中該空間不含任何 `managed_docs`」。一旦 `/plans` 空間內出現任何帶託管 Header 的 `.md`，或任何非 `plans` 空間的 `space_gen` / `merkle_root`、`docs_root`、`doc_types` 或啟用中 `checkers` 變動，快通必須立即失效並執行完整同步、`D1`–`D4` 與下游 `checkers` 檢核。

## `DN-05`：單向事件接棒與 `D4` 靜態檢核不取代正文實讀

1. **禁止直接訂閱底層空間事件**：背景同步 `bg_sync` 僅訂閱 `AST_INDEX_UPDATED_EVENT`（並經 `_fold_ast_events` 折疊過濾非 `.md` 與非納管空間事件後，才呼叫持 `kdb:db` 鎖的 `bg_sync_exec`），防止與 `ast` 背景索引競搶鎖資源或出現順序顛倒；此約束受 `TestKdbConstitutionalAudit` 靜態審計強制保護。
2. **`D4` 零誤報寧缺勿濫**：`D4_STALE_MEMBER_REF` 僅驗證「`source_paths` 單檔顯式定義型別」及「`source_paths` 目錄內**唯一同名**型別」，遇到目錄內重複同名型別、外部函式庫型別、檔名副檔名（`_FILENAME_EXTS`）或行內正則表達式時主動略過；並透過 `AST_TRAVERSE_EDGES_REF` 走訪 8 層繼承／實作／合併鏈避免誤報繼承成員。

> [!CAUTION]
> `yscb kdb docs check` 回傳 `0 ERROR` 僅保證 Frontmatter、檔案路徑、相對連結、GFM 標題與綁定型別符號仍存在，**無法偵測自然語言規則或架構描述過時**。這正是 `kdb.sync-docs` 首次進入必回傳 `NOT_STARTED` 並列出受波及候選文檔要求實讀的根本原因，嚴禁把 `kdb.sync-docs` 簡化為單段自動直通門禁。
