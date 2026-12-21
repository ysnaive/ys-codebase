---
name: yscb-cli-guide
description: 規範 yscb 命令列單行防呆、常駐 Daemon 與安全等級守門（SAFE/CONDITIONAL/GATED）及按需 -h 自省。觸發情境：透過終端工具執行任何 yscb CLI 指令前。
---

# YSCB 2.0 CLI 執行規範與安全守門 (YSCB CLI Guide)

## 1. 安全等級與授權鐵律

- **`[SAFE]`**：唯讀查詢或冪等檢查（如 `status`、`aw compile`、`aw plan status`、`aw plan check`），可直接執行。
- **`[CONDITIONAL]`**：具可逆副作用之常規操作（如 `aw target add|remove|set`），依當下任務授權執行。
- **`[GATED]`**：不可逆或破壞性寫入（如 `install`、`uninstall`、`aw plan override`、`aw plan archive`），**必須先取得開發者明確許可並使用單次 `--approve=<token>`**，嚴禁自行繞過。

## 2. 執行紀律

- 不確定子命令參數時，先執行 `yscb <group> <cmd> -h` 自省，嚴禁猜測旗標名稱。
- 需要背景常駐服務時依 Core 2.0 Daemon 機制透過 `@{locale}("agent_tool.shell_bg_daemon")` 執行 `yscb daemon start`（勿呼叫已廢棄之 1.x `server` 指令）。
- 執行 `yscb aw plan check` 等非零退出碼表示檢核未過之指令時，須詳閱 Fix Hint 就地修正而非忽略錯誤。

@{slot}("AGENTS_CLI_GUIDE")
