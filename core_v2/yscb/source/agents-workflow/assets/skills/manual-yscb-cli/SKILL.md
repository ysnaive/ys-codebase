---
name: manual-yscb-cli
description: 規範 yscb 命令列單行防呆、引號轉義、Core 2.0 常駐 Daemon 處置、-h 按需自省與三級安全等級守門（SAFE/CONDITIONAL/GATED）。觸發情境：透過終端工具執行任何 yscb CLI 指令前，或查詢子命令語法與授權等級時。
---

# YSCB 2.0 CLI 執行慣例與安全守門手冊 (Manual: YSCB CLI)

凡透過 `@{locale}("agent_tool.run_command")` 執行任何 `yscb` 指令前，必須遵守本手冊之單行防呆、雙軌自省與三級權限守門。

```markdown
manual-yscb-cli 執行前檢核表：
- [ ] Step 1：單行與引號防呆（無換行 \n、雙引號參數內無 " 或反引號）
- [ ] Step 2：雙軌分流（技能內建標準指令直跑；非常規指令或未知旗標先跑 -h 自省）
- [ ] Step 3：三級權限守門（[GATED] 紅線指令須獲當輪授權與 --approve=<token>）
```

---

## 1. CLI 啟動入口、終端防呆與 Core 2.0 常駐 Daemon 處置

1. **CLI 啟動入口 (`@{task}("core.status")` 範例)**：各技能已由編譯期 `cli_prefix` 自動解算當前工作區啟動入口（如 `@{task}("core.status")`；Linux/macOS 若環境僅有 `python3` 可將開頭 `python` 替換為 `python3`）。**嚴禁因裸指令 `yscb` 不在 PATH 就誤判為「CLI 未就緒」而降級手寫 `plan.md` 等計畫檔案**。
2. **指令單行化 (Single-Line Discipline)**：調用 `@{locale}("agent_tool.run_command")` **嚴禁夾帶換行（`\n`）或多行互動輸入**；多命令以 `&&`（Bash）或 `;`（PowerShell）串接，複雜腳本先落檔再執行，防止 PTY 次級提示字元卡死。
3. **引號與反引號防呆 (Quote & Backtick Safeguard)**：在雙引號包裹之文字參數（如 `--summary "..."`、`--note "..."`、`todo add "..."`）內，**嚴禁夾帶雙引號 `"` 或反引號 `` ` ``**，避免 Shell 命令替換或語法斷裂；需強調符號或檔名時一律改用單引號 `'...'` 或方括號 `[...]`。
4. **Core 2.0 常駐 Daemon 處置 (`@{task}("core.daemon.start")`)**：需啟動或重載背景常駐服務時，透過 `@{locale}("agent_tool.shell_bg_daemon")` 執行 `@{task}("core.daemon.start")`（支援子命令為 `start` / `stop` / `status` / `reload`）。若 CLI 提示需背景常駐而無法自動拉起，優先以背景常駐模式啟動後重試；失敗時回報開發者，**嚴禁自行竄改環境變數或安全組態繞過**。

---

## 2. 雙軌執行與 `-h` 按需自省 (2-Track Execution)

1. **軌跡 A — 技能內建指令直跑 (`Skill-Vetted Fast Pass`)**：各技能（如 @{skill}("plan")）步驟中已明文列出完整語法之標準指令（如 `@{task}("core.status")`、`@{task}("agents-workflow.compile_cmd")`、`@{task}("agents-workflow.plan_status")`、`@{task}("agents-workflow.plan_check")`、`@{task}("agents-workflow.list_cmd")`），均已完成安全審核或由技能內建卡點守門，可直接執行無須重複查 `-h`。
2. **軌跡 B — 非常規指令與未知旗標強制 `-h` 自省 (`JIT -h Inspection`)**：準備調用未於當前技能明文列出之子命令、嘗試非標準旗標或不確定權限等級時，**嚴禁猜測參數**，必須先沿用 `@{task}("core.status")` 同款專案啟動前綴執行 `<cli_prefix> <group> [subcommand] -h` 查閱 `Security` 等級、參數型別與守門限制。

---

## 3. 三級權限模型與 `[GATED]` 紅線家族

- **`[SAFE]`（自主安全）**：唯讀查詢、狀態檢核與試編譯（如 `@{task}("core.status")`、`@{task}("core.config.list")`、`@{task}("core.uri.check")`、`@{task}("agents-workflow.compile_cmd")`、`@{task}("agents-workflow.plan_status")`、`@{task}("agents-workflow.plan_check")`、`@{task}("agents-workflow.list_cmd")`），Agent 可自主執行。
- **`[CONDITIONAL]`（階段條件）**：具可逆副作用或時序前置約束之操作（如 `@{task}("agents-workflow.target_add")` / `@{task}("agents-workflow.target_remove")` / `@{task}("agents-workflow.target_set")`、`@{task}("agents-workflow.release_cmd")`），須在滿足任務授權與前置檢核條件下執行。
- **`[GATED]`（授權守門 — Default-Deny 紅線家族）**：未獲開發者於**當前對話輪次**明確許可前，**絕對禁止主動執行**；獲許可後依 CLI 提示帶入單次 `--approve=<token>` 執行，嚴禁嘗試繞過：
  - **環境與模組異動**：`@{task}("core.install")`（開發熱部署 `@build` 除外）、`@{task}("core.remove")`、`@{task}("core.purge")`、`@{task}("core.update")`、`@{task}("core.rollback")`
  - **工作流不可逆操作**：`@{task}("agents-workflow.plan_override")`、`@{task}("agents-workflow.plan_archive")`
  - **發布、清理與底層運維**：正式發布打包（@{if.begin}(module="dev")`@{task}("dev.release")`@{if.else}()`dev release`@{if.end}()）、快取與產物抹除（`* clean`）、所有 `op-*` 或 `--force-reset` 類破壞性指令

@{slot}("AGENTS_CLI_GUIDE")

---

## 常見踩坑指南 (Gotchas)

- **切勿因裸指令 `yscb` 不在 PATH 就誤判 CLI 未就緒**：專案工作區一律沿用編譯解算之 `python yscb.py <args...>`（Linux/macOS：`python3 yscb.py <args...>`）呼叫；未先嘗試腳本入口前嚴禁降級手寫 `plan.md`。
- **歷史授權不可跨任務沿用**：開發者在前一個任務或先前回合授權過的 `[GATED]` 操作，絕不可沿用至當前任務；每次觸及 `[GATED]` 指令均須重新取得當輪明確確認與新的 `--approve=<token>`。
- **切勿忽略 `@{task}("agents-workflow.plan_check")` 之非零退出碼與 Fix Hint**：`check` 回傳非零代表產物仍有缺漏或佔位符未清零，須逐項依 Fix Hint 修正後重驗，嚴禁繞過。
- **切勿在未自省 `-h` 時憑舊記憶猜測子命令**：2.0 已統一模組群組語法（如 `@{task}("core.daemon.status")`、`@{task}("agents-workflow.plan_check")`），不確定語法一律先跑 `-h`。
