# 託管文檔治理與 `kdb.sync-docs` 同步指引

## 1. 託管文檔 YAML Frontmatter 契約

凡屬專案正式知識庫文檔（不限目錄位置，寫作體例與三層結構準則依循 @{skill}("standards-docs")），於第 1 行維護 YAML Frontmatter：

```yaml
---
doc_type: "readme" # 允許值由 contributes.knowledge-db.doc_types 聚合
status: "active" # draft | active | deprecated | archived
source_paths:
  - "path/to/file.py"
related_docs:
  - "./architecture.md"
last_updated: "2026-12-22"
---
```

- 僅含 `name`/`description`（如 `SKILL.md`）或無 Frontmatter 的 `.md` 自動歸入 `unmanaged_docs`，可正常檢索且零報錯。
- `status: deprecated | archived` 僅檢查 `D1` 標頭結構，豁免 `D2`~`D4` 漂移阻斷。

## 2. `kdb.sync-docs` 過關流程（`code.full` / `code.iterate`：`code.p06` → `kdb.sync-docs` → `code.p07`）

1. `kdb.sync-docs` 為無狀態靜態檢核門禁：執行 `@{task}("agents-workflow.plan_check")` 時自動同步工作區並執行全倉 `D1`~`D4` 檢核（無變更時自動命中 `last_docs_check_gen` 透明快取快速放行）；凡存在任何 `ERROR`（斷鏈、斷錨、失效 `source_paths` 或標頭錯誤）即回傳 `FAIL` 阻斷進入 `code.p07`。
2. `0 ERROR` 時門禁即時 `PASS`，並自動掃描本計畫規格檔（`P01-05_auto.md` / `P04_implementation_plan.md` / `P02_architecture_plan.md`）提及之路徑，於 `PASS` 摘要列出本計畫受波及之託管文檔候選；請於撰寫 `P07_walkthrough.md` 前依 @{skill}("standards-docs") 審視更新受波及文檔正文、`source_paths`、`related_docs` 與 `last_updated`（核實程式碼符號錨點時搭配 @{skill}("manual-ast")）。
3. 若本次導入新領域專有名詞或核心縮寫，透過 `@{task}("knowledge-db.lexicon_add")` 或 `@{task}("knowledge-db.lexicon_set")` 補錄至 `storage://knowledge-db/lexicon.json`（嚴禁寫入 `DN-XX` / `DR-XX`），更新文檔後可執行 `@{task}("knowledge-db.docs_check")` 確認零錯誤。
