# 單步快速迭代契約 (`aw.revision`)

- **載體**：`revision_log.md` 內新增 `### [REV-0N]` 獨立修訂節（範本位於 `@{path}("template://revision_log.tmpl.md")`）。
- **適用邊界**：需求明確、單步可控、無須重型多階段規格拆解之修訂或收尾調整。
- **過站條件**：紀錄變更動機、異動檔案清單與實測驗證紀錄，清零佔位符後執行 `yscb aw plan check`。

@{slot}("WORKFLOW_REVISION_GUIDES")
