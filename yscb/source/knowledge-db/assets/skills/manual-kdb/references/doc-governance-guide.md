# 託管文檔治理與 `kdb.sync-docs` 同步指引

## 1. 託管文檔分流規則、`D1`~`D4` 與下游 `checkers`

- 具正式 YAML Frontmatter 託管簽章鍵（`doc_type`、`source_paths`、`related_docs` 任一）之 `.md`（不限目錄位置）歸入 `managed_docs`，並受 `@{task}("knowledge-db.docs_check")` 執行 **`D1`~`D4`**（標頭必填 `doc_type`/`status` 與格式、有效 `source_paths`、`related_docs` 與正文連結／錨點、AST 符號錨點）及**已註冊之下游 `contributes.knowledge-db.checkers`** 檢核。
- **`doc_type` 開放標籤模型**：`knowledge-db` 不預設任何領域 `doc_type`（`doc_types: []`），`doc_type` 僅需為非空合法字串；標準分類由下游領域模組或專案 `config://knowledge-db/contribute.json` 貢獻，未註冊之值照實當作標籤載入（0 ERROR / 0 WARN）。
- 僅含 `name`/`description`（如 `SKILL.md`）或無 Frontmatter 的 `.md` 自動歸入 `unmanaged_docs`，可正常檢索且零報錯。
- `status: deprecated | archived` 僅檢查 `D1` 標頭結構，豁免 `D2`~`D4` 與下游伴生檢核。

## 2. `kdb.sync-docs` 兩段式過關流程@{if.begin}(module="agents-workflow-coding")（`code.full` / `code.iterate`：`code.p06` → `kdb.sync-docs` → `code.p07`）@{if.end}()

1. **第 1 次 `@{task}("agents-workflow.plan_check")`（斷點提示）**：進入 `kdb.sync-docs` 時回傳 `NOT_STARTED`，自動掃描計畫規格檔提及之路徑並列出受波及託管文檔候選（若 0 篇託管文檔則另提示相關未託管文檔候選）；請依 @{skill}("standards-docs") 逐篇實讀並更新過時正文、欄位表、`source_paths`、`related_docs` 與 `last_updated`（核實程式碼符號錨點時搭配 @{skill}("manual-ast")）。
2. **詞典補錄**：若本次導入新領域專有名詞或核心縮寫，透過 `@{task}("knowledge-db.lexicon_add")` 或 `@{task}("knowledge-db.lexicon_set")` 補錄至 `storage://knowledge-db/lexicon.json`（嚴禁寫入 `DN-XX` / `DR-XX`）。
3. **第 2+ 次 `@{task}("agents-workflow.plan_check")`（連結、錨點與下游 `checkers` 檢核）**：自動執行全倉 `D1`~`D4` 與已啟用之下游 `checkers`；凡存在任何 `ERROR` 即回傳 `FAIL` 阻斷，`0 ERROR` 時即時 `PASS`（若有 `WARN` 則於過站摘要透傳提示）並推進下一步（後續僅異動 `@{path}("aw.plans://")` 下檔案且組態／檢核器不變時命中快通，不重觸發斷點）。
