---
name: manual-yscb-cli
description: 規範 yscb 通用命令列法則：單行與引號防呆、常駐 Daemon 與 warm/cold 派發處置、-h/--help 按需自省、四級權限守門（SAFE/CONDITIONAL/GATED/CRITICAL）與並發批次通則。觸發情境：透過終端工具執行任何 yscb CLI 指令前，或查詢子命令語法與授權等級時。
---

# YSCB 2.0 通用 CLI 法則與安全守門 (`manual-yscb-cli`)

透過 `@{locale}("agent_tool.run_command")` 執行任何 `yscb` 指令前必遵本手冊。

## 1. 啟動入口、防呆與 Daemon / Warm-Cold 派發

1. **啟動入口**：各技能已解算當前啟動前綴（例：`@{task}("core.status")`；無 `python` 時改 `python3`）。嚴禁因裸指令 `yscb` 不在 PATH 而誤判 CLI 未就緒或降級手寫 `plan.md`。
2. **單行化與引號防呆**：嚴禁夾帶換行 `\n` 或多行互動輸入（多命令用 `&&` 或 `;` 串接）；雙引號參數內嚴禁再含 `"` 或反引號 `` ` ``（強調符號改用 `'...'` 或 `[...]`）。
3. **Daemon 與 `warm` / `cold` 派發**：預設 `warm`（經常駐背景服務高速熱派發，可自動拉起）；`@{task}("core.daemon.start")` 預設自動背景分離即時返回（僅附 `--console` 須由終端背景常駐啟動），`stop` / `status` / `reload` 均為同步控制指令；附 `--cold` 走單次冷啟動隔離程序（維護類 `[GATED]`/`[CRITICAL]` 指令預設 `COLD_ONLY`）。啟動失敗即回報開發者，嚴禁竄改環境變數或安全組態繞過。

## 2. 雙軌執行與 `-h` / `--help` 按需自省

- **技能內建標準指令直跑**：各技能明文列出的標準指令直接執行，無須重查 `-h`。
- **非常規指令與未知旗標強制自省**：不確定子命令、旗標或安全等級時，嚴禁猜測，先以相同啟動入口執行 `<prefix> <group> [subcommand] -h` 查閱語法與 `Security` 等級。

## 3. 四級權限模型與 `[GATED]` / `[CRITICAL]` 紅線

- **`[SAFE]`**：唯讀查詢、狀態、編譯發布與門禁檢核（如 `status`、`aw compile`、`aw release`、`aw plan status/check`），可自主執行。
- **`[CONDITIONAL]`**：具可逆副作用之組態、投影目標、快取清庫與結案歸檔操作（如 `aw target add/remove/set`、`config set`、`fs/ast/kdb clean`、`aw plan archive`），須滿足任務授權與前置條件。
- **`[GATED]`（Default-Deny 紅線）**：未獲開發者**當輪**明確許可嚴禁主動執行；獲准後依 CLI 提示帶單次 `--approve=<token>`（不可跨任務沿用；命中工作區 `gated_allow_rules` / `security.gated_allow_patterns` 正則白名單之受控子模式如 `@build` 熱部署與 `dev release --dry-run` 則自動降級視同 `[CONDITIONAL]` 直通）。涵蓋：
  - 套件異動：非 `@build` 之 `install`、`remove`、`update`、`restore`；
  - 不可逆工作流與破鎖操作：`aw plan override`、`file-lock unlock`；
  - 擴充模組之 `[GATED]` 發布與帳本修補指令（詳見 §5 與各模組手冊）。
- **`[CRITICAL]`（人類終端專屬紅線）**：如 `purge`、`rollback` 等高破壞性回復／清除操作，**引擎明文禁止 `--approve=<token>` 並於非 TTY／AI 模式硬阻斷**；嚴禁嘗試繞過，必請人類開發者於互動終端親自執行。

## 4. 批次與並發優先通則

面對多目標唯讀探索，優先順序為：**① 單指令原生多目標／批次參數 → ② 同輪並發 2～5 條獨立唯讀指令**，避免逐條輪詢拖長輪次與重送成本。各模組專屬批次查詢語法見對應領域手冊。

## 5. 已安裝模組 CLI 補充

@{slot}("AGENTS_CLI_GUIDE")

## 常見踩坑指南 (Gotchas)

- **忽略非零退出碼與 Fix Hint**：`@{task}("agents-workflow.plan_check")` 回傳非零即存在缺漏或佔位符，必依 Fix Hint 修正後重驗，嚴禁繞過。
