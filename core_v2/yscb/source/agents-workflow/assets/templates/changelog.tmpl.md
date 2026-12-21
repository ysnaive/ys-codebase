# 計畫狀態與變更帳本 (Plan Changelog)

> **計畫名稱**：`[計畫目錄名稱]`  
> **建立日期**：[YYYY-MM-DD HH:MM]  

> **單一前線帳本說明**：本檔為計畫生命週期之唯一真理來源（SSOT），由 `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")` / `@{task}("agents-workflow.plan_check")` / `@{task}("agents-workflow.plan_override")` / `@{task}("agents-workflow.plan_resume")` / `@{task}("agents-workflow.plan_archive")` 自動維護步階狀態（`[x]` 已通過、`[/]` 當前前線、`[ ]` 待執行、`[-]` 已略過）。  
> **模型紀錄鐵律**：「模型」欄一律透過 `--model` 填入當輪平台明確宣告之模型名稱（原樣照抄、不改寫、不反推），無法確認時填 `Unknown`；接手既有計畫時嚴禁篡改歷史紀錄列。

## 1. 工作流步階清單 (Workflow Steps)

- [/] `aw.discuss@init` — 需求釐清與決策對齊 (`discuss_init.md`)

## 2. 變更與過站紀錄 (Audit Log)

| 日期時間 | 動作 / 步階 | 模型 | 摘要 |
| :--- | :--- | :--- | :--- |
| [YYYY-MM-DD HH:MM] | PLAN_NEW | [Model] | 初始化計畫帳本 |
