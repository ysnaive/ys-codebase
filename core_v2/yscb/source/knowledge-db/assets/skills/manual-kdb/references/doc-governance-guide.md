# 託管文檔治理與 `kdb.sync-docs` 同步指引

## 1. 託管文檔 YAML Frontmatter 契約

凡屬專案正式知識庫文檔（不限目錄位置，寫作體例與三層結構準則依循 @{skill}("standards-docs")），於第 1 行維護 YAML Frontmatter：

```yaml
---
target: "模組或子系統名稱"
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

1. 對照計畫 `plan.md`（步階推進規範見 @{skill}("plan")）盤點本次異動受波及之託管文檔，依 @{skill}("standards-docs") 更新正文、`source_paths`、`related_docs` 與 `last_updated`（需核實程式碼符號錨點時可搭配 @{skill}("manual-ast")）。
2. 若本次導入新領域專有名詞或核心縮寫，透過 `@{task}("knowledge-db.lexicon_add")` 或 `@{task}("knowledge-db.lexicon_set")` 補錄至 `storage://knowledge-db/lexicon.json`（嚴禁寫入 `DN-XX` / `DR-XX`）。
3. 執行全倉 `@{task}("knowledge-db.docs_check")` 確認 `0 ERROR` 並簽章最新世代 `last_docs_check_gen`，再執行 `@{task}("agents-workflow.plan_check")` 更新 `plan.md` 步階狀態，過關進入 `code.p07` 結案。
