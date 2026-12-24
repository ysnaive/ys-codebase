# 託管文檔治理與 `kdb.sync-docs` 同步指引

## 1. 託管文檔分流規則與 `D1`~`D4` 檢核範圍

- 具正式 YAML Frontmatter（`doc_type` 由已註冊 `contributes.knowledge-db.doc_types` 動態聚合、`status`、`source_paths`、`related_docs`、`last_updated`；通用欄位骨架見 @{skill}("standards-docs")）之 `.md`（不限目錄位置）歸入 `managed_docs` 並受 `@{task}("knowledge-db.docs_check")` `D1`~`D4` 靜態檢核（標頭格式、有效 `source_paths`、`related_docs` 與正文連結／錨點）。
- 僅含 `name`/`description`（如 `SKILL.md`）或無 Frontmatter 的 `.md` 自動歸入 `unmanaged_docs`，可正常檢索且零報錯。
- `status: deprecated | archived` 僅檢查 `D1` 標頭結構，豁免 `D2`~`D4` 漂移阻斷。

## 2. `kdb.sync-docs` 兩段式過關流程@{if.begin}(module="agents-workflow-coding")（`code.full` / `code.iterate`：`code.p06` → `kdb.sync-docs` → `code.p07`）@{if.end}()

1. **第 1 次 `@{task}("agents-workflow.plan_check")`（斷點提示）**：進入 `kdb.sync-docs` 時回傳 `NOT_STARTED`，自動掃描計畫規格檔提及之路徑並列出受波及託管文檔候選（若 0 篇託管文檔則另提示相關未託管文檔候選）；請依 @{skill}("standards-docs") 逐篇實讀並更新過時正文、欄位表、`source_paths`、`related_docs` 與 `last_updated`@{if.begin}(has_skill="manual-ast")（核實程式碼符號錨點時搭配 @{skill}("manual-ast")）@{if.end}()。
2. **詞典補錄**：若本次導入新領域專有名詞或核心縮寫，透過 `@{task}("knowledge-db.lexicon_add")` 或 `@{task}("knowledge-db.lexicon_set")` 補錄至 `storage://knowledge-db/lexicon.json`（嚴禁寫入 `DN-XX` / `DR-XX`）。
3. **第 2+ 次 `@{task}("agents-workflow.plan_check")`（連結與錨點有效性檢核）**：自動執行全倉 `D1`~`D4` 靜態檢核；凡存在任何 `ERROR`（斷鏈、斷錨、失效 `source_paths` 或標頭錯誤）即回傳 `FAIL` 阻斷，`0 ERROR` 時即時 `PASS` 推進下一步（後續僅異動 `@{path}("workflow.plans://")` 下檔案時命中排除簽章快通，不重觸發斷點）。
