# 已註冊工作流目錄與進階計畫 CLI (`workflow-catalog`)

本手冊供 @{skill}("plan") 按需查閱：需要比對已註冊工作流與獨立步階全表，或執行進階／`[GATED]` 計畫指令時讀取（各階段細則請直讀 @{skill}("plan") 所列之對應階段手冊）。

## 1. 已註冊工作流與獨立步階目錄

@{aw.workflows_catalog}()

## 2. 進階計畫指令與 `[GATED]` 守門指令

- **焦點與工作流自省**：`@{task}("agents-workflow.plan_current")`、`@{task}("agents-workflow.plan_set_active", detail="usage")`、`@{task}("agents-workflow.workflow_list")`、`@{task}("agents-workflow.workflow_show", detail="usage")`
- **歷史與跨計畫檢索**：`@{task}("agents-workflow.plan_search", detail="usage")`
- **授權覆寫與歸檔（`[GATED]`，須當輪顯式許可並附 `--approve=<token>`）**：
  - `@{task}("agents-workflow.plan_override", detail="usage")`（跳站 `--skip` 或截斷 `--truncate`，必附理由 `-m`）
  - `@{task}("agents-workflow.plan_archive", detail="usage")`（僅 `CLOSED` 計畫可封存至 `@{path}("workflow.archived://")`）
