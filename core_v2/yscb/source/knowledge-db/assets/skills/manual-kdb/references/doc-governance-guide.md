# 託管文檔治理與 `kdb.sync-docs` 同步指引

## 1. 託管文檔分流規則（Frontmatter Schema 詳見 @{skill}("standards-docs")）

- 具正式 YAML Frontmatter（`doc_type` 由 `contributes.knowledge-db.doc_types` 聚合、`status`、`source_paths`、`related_docs`、`last_updated`）之 `.md`（不限目錄位置）歸入 `managed_docs` 並受 `D1`~`D4` 靜態檢核。
- 僅含 `name`/`description`（如 `SKILL.md`）或無 Frontmatter 的 `.md` 自動歸入 `unmanaged_docs`，可正常檢索且零報錯。
- `status: deprecated | archived` 僅檢查 `D1` 標頭結構，豁免 `D2`~`D4` 漂移阻斷。

## 2. `kdb.sync-docs` 兩段式過關流程（`code.full` / `code.iterate`：`code.p06` → `kdb.sync-docs` → `code.p07`）

1. **第 1 次 `@{task}("agents-workflow.plan_check")`（斷點提示）**：`code.p06` 過關後前沿停靠於 `kdb.sync-docs`（`[ADVANCE]` / `NOT_STARTED`），自動掃描本計畫規格檔提及之路徑並列出受波及託管文檔候選清單；請依 @{skill}("standards-docs") 逐篇實讀並更新過時正文、欄位表、`source_paths`、`related_docs` 與 `last_updated`（核實程式碼符號錨點時搭配 @{skill}("manual-ast")）。
2. **詞典補錄**：若本次導入新領域專有名詞或核心縮寫，透過 `@{task}("knowledge-db.lexicon_add")` 或 `@{task}("knowledge-db.lexicon_set")` 補錄至 `storage://knowledge-db/lexicon.json`（嚴禁寫入 `DN-XX` / `DR-XX`）。
3. **第 2+ 次 `@{task}("agents-workflow.plan_check")`（連結與錨點有效性檢核）**：自動執行全倉 `D1`~`D4` 靜態檢核；凡存在任何 `ERROR`（斷鏈、斷錨、失效 `source_paths` 或標頭錯誤）即回傳 `FAIL` 阻斷進入 `code.p07`，`0 ERROR` 時即時 `PASS` 推進至 `code.p07`（後續撰寫 `P07_walkthrough.md` 僅命中 `plans/` 排除簽章快通，不重觸發斷點）。
