# Phase 05：任務實作與偏差紀錄契約 (`code.P05`)

- **載體**：逐項推進寫 `P05_task.md`；連續推進寫 `P{XX}-{YY}_auto.md` `§5`。
- **實作紀律**：嚴守 `@{path}("standard://CodeQualityStandards.md")` 與 @{skill}("testing-sop")，維護公開 API Docstrings 與 Why-Driven 動機註解（嚴禁於生產註解留存工單編號）。
- **偏差三級處置**：`Critical` 停手 `yscb aw plan insert aw.discuss@<topic>`；`Major` 請示確認並回寫前置規格後於偏差列明確標註 **`已回寫`**；`Minor` 記錄偏差表即可。
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **平行委派**：涉及跨模組或正交子系統實作時，可依 `@{path}("standard://SubagentStandards.md")` 拆派知情實作子代理協作。
@{if.end}()

@{slot}("CODE_P05_GUIDES")
