---
doc_type: "coding.adr"
status: "active"
source_paths:
  - "yscb/source/knowledge-db/manifest.json"
  - "yscb/source/knowledge-db/sdk.py"
  - "yscb/source/knowledge-db/module_entry.py"
  - "yscb/source/knowledge-db/knowledge_db/store/schema.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/checker.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/ast_adapter.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/probe_cache.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/hooks.py"
  - "yscb/source/knowledge-db/knowledge_db/governance/gate.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/coordinator.py"
  - "yscb/source/knowledge-db/knowledge_db/sync/bg_sync.py"
related_docs:
  - "./README.md"
  - "./spec.md"
  - "./governance.md"
  - "./reference.md"
  - "../ast/README.md"
last_updated: "2026-12-30"
---

# `knowledge-db` 設計備忘與防坑邊界

本文件集中收錄 `knowledge-db 2.0` 中反直覺的架構取捨、不可打破之契約不變量與高風險防坑邊界；修改本模組核心邏輯前必讀。

## `DN-01`：退役 BM25 / ONNX 向量檢索與 RRF，收斂為純標準庫靜態治理

早期架構曾於 `knowledge-db` 維護四欄 Okapi BM25 倒排表、FastEmbed ONNX 離線向量推論、雙軌 RRF 融合排序及複寫 `symbols` 表，導致三大結構負擔：① 引入重型第三方依賴（`fastembed` / `onnxruntime` / `numpy` / `huggingface-hub`）與模型下載網路守門；② 與 `ast` SQLite 符號索引重複寫入與雙重同步放大；③ 跨檔探索由 [AST 模組](../ast/README.md) 的零鎖多字面值批次掃描（`ast grep`）搭配 `find` / `outline` / `slice` 已能以更低延遲與零幻覺完整覆蓋。

因此 `knowledge-db 2.0` 徹底剝離搜尋引擎職責：`manifest.json` 收斂為純 Python 標準庫（`pip_dependencies: {}`），`index.db` Schema v4 顯式執行 `DROP TABLE IF EXISTS postings / symbol_vectors / symbols`，僅保留 `file_spaces`、`managed_docs`、`unmanaged_docs` 三表聚焦文檔治理與領域詞典。

> [!CAUTION]
> 嚴禁在 `knowledge-db` 重新引入 `fastembed`、`onnxruntime`、向量快取或複寫 `symbols` 表，亦不得新增搜尋類 CLI 指令與 `ast` 重疊；`TestKdbConstitutionalAudit` 亦強制守門 `pip_dependencies == {}` 與 `venv_group` 缺席。

## `DN-02`：`kdb means` 查無詞條亦回傳退出碼 `0`（不實作 `ExitCodeProvider`）

`MeansOutput` 刻意僅繼承 `HumanRenderable` 而不實作 `ExitCodeProvider`（對照 `DocsCheckOutput` 於 `error_count > 0` 回傳退出碼 `1`）。當查詢單詞或多詞批次中包含詞典未收錄術語時，`means` 正常渲染已命中詞條、將未命中詞彙收入 `unmatched_terms` 並印出引導改用 `yscb ast grep` 的提示，但退出碼恆為 `0`。

這是為了保護 Agent 與開發者在終端以 `&&` 串接多步驟探索指令：術語未收錄屬正常探索結果，而非命令執行錯誤；唯有輸入 0 個有效術語時才拋出 `CODEC_VALIDATION_FAILED`。

> [!CAUTION]
> 切勿為 `MeansOutput` 補上 `ExitCodeProvider` 或在 `unmatched_terms` 非空時拋出業務錯誤，否則會破壞既有契約並導致所有 `kdb means ... && ...` 鏈式指令意外中斷。

## `DN-03`：`max_rendered_issues` 輸出摺疊與嚴格 `error_count == 0` 門禁解耦

大型知識庫一次改動可能暴露數十至數百筆 `D1`–`D4` 與 `CUSTOM_RULE` 診斷，若無上限輸出將撐爆終端與上下文視窗。因此 `DocsCheckOutput.render_text` 實作雙重呈現保護：① `ERROR` 優先於 `WARN` 再依 `(file_path, line)` 排序；② 達 `max_rendered_issues`（預設 `25`）或 `4,500` 字元預算後停止展開，剩餘問題按檔聚合計數；`gate_sync_docs` 於 `FAIL` 時亦以 `max_rendered_issues` 截斷錯誤並追加 `DOCS_CHECK_FOLDED`。

> [!CAUTION]
> 輸出摺疊**僅作用於呈現層**。`run_docs_check` 與 `run_enabled_checkers_and_merge` 必須完整掃描所有目標託管文檔並累積完整 `error_count`：`error_count > 0` 時退出碼必為 `1`、`last_docs_check_gen` 必歸零、`gate_sync_docs` 必回傳 `FAIL`。嚴禁為節省輸出而提前跳出檢核迴圈。

## `DN-04`：`kdb.docs://` 單一歸屬與「非純 `plans` 空間簽章」重驗快通

`knowledge-db` 透過 `contributes/core.json` 宣告 `kdb.docs://`（對應 `KnowledgeDBConfig.paths` 中 `KdbPathsConfig.docs`，預設 `project://docs`）與 `knowledge-db/docs` 空間，並於 `contributes/knowledge-db.json` 僅自註冊 `"spaces": ["/docs"]`（其餘業務空間如 `"/plans"` 由 `agents-workflow` 或專案 `config://knowledge-db/contribute.json` 注入）。

在工作流通過 `kdb.sync-docs` 進入 `code.p07` 後，開發者與 Agent 必然持續編輯 `plans/` 結案檔。若已通過的 `kdb.sync-docs` 在每次 `aw plan check` 重驗時因 `/plans` 世代前進就重複全倉掃描，將造成無意義延遲。因此系統以 `WM_LAST_DOCS_CHECK_SIG` 記錄「治理策略指紋（`spaces`、`docs_root`、`doc_types`、啟用中 `checkers`）+ 所有非純 `plans` 空間之 `(space_gen, merkle_root)`」，重驗時一致即直接 `PASS`。

> [!CAUTION]
> 排除條件嚴格限定為「屬於 `plans` 空間 **且** `KdbRepository.list_managed_doc_spaces` 中該空間不含任何 `managed_docs`」。一旦 `/plans` 出現任何帶託管 Header 的 `.md`，或任何非 `plans` 空間之 `space_gen` / `merkle_root`、`docs_root`、`doc_types` 或啟用中 `checkers` 異動，快通必須立即失效。

## `DN-05`：單向事件接棒與 `D4` 靜態檢核不取代正文實讀

1. **禁止直接訂閱底層空間事件**：背景同步 `bg_sync` 僅訂閱 `AST_INDEX_UPDATED_EVENT`（經 `fold_ast_events` 過濾非 `.md` 與非納管空間事件後，始派發持 `kdb:db` 鎖之 `bg_sync_exec`），防止與 `ast` 背景索引競搶鎖或順序顛倒；此約束受 `TestKdbConstitutionalAudit` 靜態審計強制保護。
2. **`D4` 零誤報寧缺勿濫**：`D4_STALE_MEMBER_REF` 僅驗證單檔顯式定義型別及目錄內**唯一同名**型別，對重複同名型別、外部型別、檔名副檔名（`_FILENAME_EXTS`）與行號錨點主動略過，並以 `AST_TRAVERSE_EDGES_REF` 走訪 8 層祖先鏈避免誤報繼承成員。

> [!CAUTION]
> `yscb kdb docs check` 回傳 `0 ERROR` 僅保證結構、路徑、連結與綁定型別符號仍存在，**無法偵測自然語言規則過時**。這正是 `kdb.sync-docs` 首次進入必回傳 `NOT_STARTED` 並要求實讀候選文檔的根本原因，嚴禁簡化為單段自動直通門禁。

## `DN-06`：開放標籤 `doc_types`、探針快取與 `checkers` 隔離、雙水位指紋分離

1. **開放標籤與領域無關純度**：`knowledge-db` 預設 `doc_types: []`，未註冊 `doc_type` 不觸發 `D1` 報錯，使知識庫治理底座不耦合特定領域（如軟體工程 `coding.*`）；所有領域規則皆以可選 `contributes.knowledge-db.{doc_types,checkers}` 與 `STANDARDS_DOCS_DOMAIN_GUIDES` 插槽注入。
2. **探針快取與 `checkers` 嚴格分離**：`KnowledgeDbModule._docs_check_cache`（`DocsCheckCacheEntry`）僅快取純 `D1`–`D4` 結果與底層 VFS/AST 探針；`run_enabled_checkers_and_merge` 恆在快取命中判斷**之後**獨立執行並合併問題，且 `watermark_stamped` 必在合併後決定。原因在於下游 checker 可能讀取額外條件或組態，混入純 `D1`–`D4` 探針快取將造成靜默漏報。
3. **Fail-Closed 與 `lock=None` 防死鎖**：啟用中 checker 故障一律合成 `CUSTOM_RULE` `ERROR`（`checker_error:<id>`）防止靜默失靈；因 `docs_check` 與 `gate_sync_docs` 持 `kdb:db` 鎖派發，任何下游 checker `@task` 必須宣告 `lock=None` 並僅讀取 `DocCheckHookRequest`，嚴禁回呼持 `kdb:db` 鎖任務引發重入死鎖。
4. **`WM_CONFIG_HASH` 與 `WM_LAST_DOCS_CHECK_SIG` 職責分離**：`WM_CONFIG_HASH`（`compute_config_hash`）刻意**只包含 `effective_spaces`**，因為變更 `doc_types`、`docs_root` 或 `checkers` 並不影響 SQLite 三表的檔案解析內容，不應觸發無謂的全量 Markdown 重解析；相對地，`WM_LAST_DOCS_CHECK_SIG`（`compute_docs_check_policy_hash`）納入 `spaces`、`docs_root`、`doc_types` 與啟用中 `checkers`，確保任何治理策略異動都能精準使 `kdb.sync-docs` 快通失效並重新檢核。

> [!CAUTION]
> 切勿將 `doc_types` 或 `checkers` 塞入 `compute_config_hash`（會造成切換規則時無故重建整座 `index.db`），亦切勿從 `compute_docs_check_policy_hash` 移除 `docs_root` 或 `checkers`（會導致修改 `paths.docs` 或啟用新 checker 後仍命中舊快通）。
