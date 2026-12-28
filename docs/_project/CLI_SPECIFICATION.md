---
doc_type: "coding.reference"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb/source/core/core/surface/cli/entrypoint.py"
  - "yscb/source/core/core/surface/cli/parser.py"
  - "yscb/source/core/core/surface/cli/caller_mode.py"
  - "yscb/source/core/core/surface/cli/approval.py"
related_docs:
  - "../README.md"
  - "./OVERVIEW.md"
  - "./ARCHITECTURE.md"
  - "./GUIDE.md"
last_updated: "2026-12-28"
---

# YS-Codebase 2.0 全域 CLI 介面規格 (`CLI_SPECIFICATION`)

本文件定義跨全生態系共用之 CLI 呼叫契約、全域旗標、`--json` 輸出封包、標準退出碼與環境變數守門規格。各模組專屬子命令與參數明細請查閱對應模組目錄（見 [`docs/README.md`](../README.md)）。

---

## 1. 呼叫入口與頂層命令群組

```text
python yscb.py <command> [subcommand...] [options] [args...]
```

- **零匯入靜態路由**：命令解析與 `-h`/`--help` 渲染由 `core.surface.cli` 直接讀取預編譯快取 `cache://core/tasks.index.json`（搭配 `WorkspaceTasksIndexCache`）完成，解析階段零匯入下游模組業務源碼。
- **頂層命令分流**：
  - **啟動器直屬命令（`yscb.py`）**：`init`（預設遠端 Provider `https://dl.ysnaive.com/yscb`，預設 `yscb_root: ".yscb"`）、`self-update`（預設通道 `https://dl.ysnaive.com/yscb/yscb.py`）；非互動環境寫入需顯式附加 `--allow-bootstrap-mutation`。
  - **核心內建命令（`core`）**：`doctor`、`status`、`list`、`install`、`update`、`remove`（別名 `rm`）、`reload`、`restore`、`purge`、`rollback`、`config`、`contributes`、`daemon`、`env`、`file-lock`、`fs`、`gitignore`、`schema`、`uri`。
  - **生態模組命令群組**：`dev`、`ast`、`knowledge-db`（別名 `kdb`）、`agents-workflow`（別名 `aw`）、`vscode-support`（別名 `vscode`）、`gcp-support`（別名 `gcp`）、`gdrive-workspace`。（`agents-workflow-coding` 透過 `Contributes` 掛載至 `aw` 與 `kdb`，不另設頂層 CLI 群組。）

---

## 2. 全域旗標規格 (Global Options)

全域旗標由 `extract_contextual_global_flags` 解析，適用於所有核心與模組指令：

| 旗標 | 類型 | 行為規格 |
| :--- | :--- | :--- |
| `-h`, `--help` | Bool | 以零匯入 `HelpRenderer` 輸出命令語法、`SecurityTier` 與子命令清單後以退出碼 `0` 結束 |
| `--json` | Bool | 將 `TaskOutcome` 編碼為嚴格單行 UTF-8 JSON 輸出至 `stdout`（剔除 `rendered_text` 與 `exit_code` 內部展示欄位） |
| `--cold` | Bool | 強制繞過每工作區常駐 `WorkspaceDaemon`，於獨立隔離冷進程執行本次呼叫（`COLD_ONLY` 任務一律自動冷跑） |
| `--approve=<token>` | String | 消費由非互動模式預簽之 300 秒單次審批權杖（綁定 `task_id` 與參數 SHA-256）；對 `CRITICAL` 任務無效且硬性拒絕 |
| `--host-dir=<path>` | Path | 顯式覆寫工作區宿主根目錄（未指定時由 `yscb.py` 向上探勘 `yscb.config.json`） |
| `--profile` | Bool | 啟用層級執行耗時剖析，將樹狀耗時報表輸出至 `stderr`（不污染 `--json` `stdout`） |
| `--profile-mem` | Bool | 啟用 `tracemalloc` 記憶體配置追蹤並將剖析樹輸出至 `stderr` |

---

## 3. `--json` 封包契約與標準退出碼

### 3.1 雙流分離與 `--json` 封包

- **標準輸出（`stdout`）**：未帶 `--json` 時輸出人類可讀渲染文字；附帶 `--json` 時**保證僅輸出單行 UTF-8 JSON 物件**（經 `DataclassCodec.encode_object` 序列化 `TaskOutcome`，含 `ok`、`value`、`error`、`executed_hot` 與事件／收尾診斷欄位，省略 `rendered_text` 與 `exit_code`）。
- **標準錯誤（`stderr`）**：承載互動提示、進度列、`--profile` 報表與非結構化診斷訊息；遇下游管道關閉（`BrokenPipeError` / `EPIPE`）時安全靜默收尾，不拋出未捕獲 traceback。

### 3.2 標準退出碼矩陣 (`_map_error_exit_code`)

| 退出碼 | 對應條件 / `ErrorCode` | 語意說明 |
| :---: | :--- | :--- |
| **`0`** | 成功（或任務實作 `ExitCodeProvider` 回傳 `0`） | 任務成功完成（註：特定檢核任務如 `kdb docs check`、`dev check`、`aw plan check` 在發現錯誤時可依 `ExitCodeProvider` 回傳非零碼） |
| **`1`** | 一般 `YscbError` 或未分類執行失敗 | 業務失敗、相依衝突、I/O 錯誤或未知例外 |
| **`2`** | `ErrorCode.CODEC_VALIDATION_FAILED` | 命令列參數語法錯誤、必填旗標缺失或輸入 DTO Schema 驗證失敗 |
| **`3`** | `ErrorCode.TASK_NOT_FOUND` | 未知頂層命令、子命令或目標模組未安裝 |
| **`4`** | `ErrorCode.SECURITY_GATED` / `ErrorCode.ACCESS_DENIED` / `ErrorCode.TTY_REQUIRED` | 安全守門攔截（待簽發或無效 `--approve`）、VFS 權限拒絕、或 `CRITICAL` 指令於非互動終端遭硬性阻斷 |
| **`124`** | `ErrorCode.TASK_TIMEOUT` | 任務執行逾時（含 RPC 或子進程逾時） |
| **`130`** | `ErrorCode.TASK_CANCELLED` | 收到中斷訊號（`SIGINT` / `SIGTERM` / Windows `SIGBREAK`）並透過 `CancellationToken` 優雅取消 |

---

## 4. `CallerMode` 偵測與控制環境變數

執行前 `detect_caller_environment` 依 5 層防降級規則判定呼叫者身分（嚴格度序：`AGENT` > `CI_PIPELINE` > `NON_TTY` > `HUMAN_TTY`），詳見 [`ARCHITECTURE.md` §5](./ARCHITECTURE.md#5-四級權限安全模型與-gated_allow_rules)：

| 環境變數 | 接受值 | 作用與防降級規則 |
| :--- | :--- | :--- |
| `YSCB_CALLER_MODE` | `agent` / `ai_agent`、`ci` / `ci_pipeline`、`non_tty` / `noninteractive`、`human` / `human_tty` | 顯式宣告呼叫模式；若環境已具更嚴格特徵（如偵測到 AI Agent 或 CI 環境變數、或非真實 TTY），系統禁止透過此變數降級為 `HUMAN_TTY` |
| `YSCB_CI_APPROVE_GATED` | `1` / `true` / `yes` / `on` | 僅於 `CI_PIPELINE` 模式下放行 `GATED` 任務（等效 `core` 組態 `security.ci_approve_gated=true`）；**對 `CRITICAL` 任務無效** |
| 宿主自動偵測鍵 | `ANTIGRAVITY_*`、`CLAUDECODE`、`CODEX_*`、`OPENCODE`、`GEMINI_CLI`、`CURSOR_AGENT`、`CI`、`GITHUB_ACTIONS` 等 | 自動識別 `AGENT`（附帶宿主方言 `dialect`）或 `CI_PIPELINE` 模式，無需手動設定 |

---

## 5. 各模組 CLI 參考規格入口

| 模組／群組 | 查表文檔 |
| :--- | :--- |
| **`core`（核心命令）** | [`docs/core/reference.md`](../core/reference.md) |
| **`dev`（研發工具鏈）** | [`docs/dev/reference.md`](../dev/reference.md) |
| **`ast`（語法樹與符號圖譜）** | [`docs/ast/reference.md`](../ast/reference.md) |
| **`knowledge-db` / `kdb`** | [`docs/knowledge-db/reference.md`](../knowledge-db/reference.md) |
| **`agents-workflow` / `aw`（含 `agents-workflow-coding`）** | [`docs/agents-workflow/reference.md`](../agents-workflow/reference.md) |
| **`vscode-support` / `vscode`** | [`docs/vscode-support/reference.md`](../vscode-support/reference.md) |
| **`gcp-support` / `gcp`** | [`docs/gcp-support/spec.md`](../gcp-support/spec.md) |
| **`gdrive-workspace`** | [`docs/gdrive-workspace/spec.md`](../gdrive-workspace/spec.md) |
