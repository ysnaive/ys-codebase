# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_14_cli_progress_streaming_and_long_tasks  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：將 [roadmap.md](./roadmap.md)（`cli_progress_streaming_and_console_contract`）的 Stage 1 與 Stage 2 一次落地，建立由架構層統一託管的「以 Task 為單位之異步進度回報與終端呈現契約」，並為全倉所有預期可能執行超過 10 秒的 Task 補齊結構化進度回報。
- **核心目標**：
  1. **Stage 1（`core` 執行期歸屬 + `CliProgressRenderer`）**：
     - 執行期於 `report_progress` 自動附掛 `task_id` 與巢狀 `task_path`（呼叫棧麵包屑），並確保 SDK 端 `client.py::_forward_progress` 過濾額外包絡鍵以維持純 `ProgressEvent` 向下相容。
     - 於 `core/surface/cli/progress.py` 實作感知 `CallerMode` 與 `stderr.isatty()` 之 `CliProgressRenderer`，掛載於 `core/surface/cli/entrypoint.py`：
       - `HUMAN_TTY`（互動終端）：延遲啟動防閃爍、單行 `\r` 面包屑折疊覆寫（寬度自適應截斷、確定進度條／不確定 spinner、已耗時秒數）、靜默長任務自動心跳、結束輸出 `stdout`/`stderr` 前強制清行。
       - `AGENT` / `NON_TTY` / `CI_PIPELINE`（非互動終端）：零 `\r` 控制碼、零洗版；採固定低頻（預設 10s）純文字心跳＋Latest-Wins 槽位（期間有下游回報則忠實呈現最新一筆進度內容與已耗時，無新回報則輸出基礎活體心跳）。
       - `interactive_tty=True` 任務停用進度渲染以防破壞互動提問；`--json` 模式維持 `stdout` 嚴格單一 JSON 物件且進度嚴守 `stderr`。
  2. **Stage 2（全棧 >10s 長任務全面接入 `ctx.report_progress`）**：
     - **`core`**：套件交易引擎（`core.install` / `update` / `restore` / `remove` / `purge` / `rollback`：quiesce $\to$ solve $\to$ pip_sync $\to$ apply $\to$ migrate $\to$ resume）與 `core.space.scan`。
     - **`dev`**：`dev.test`（sandbox $\to$ discover $\to$ 逐測試單元 `(c/t)` 與累計通過/失敗 $\to$ finalize）、`dev.build`、`dev.check --all`、`dev.release` / `dev.release_check`。
     - **`ast`**：`ast.sync` / `ast.parse_files` / `ast.bg_sync_exec` 共用核心（scan $\to$ 批次 parse `(c/t)` $\to$ link $\to$ commit）。
     - **`knowledge-db`**：`kdb.index` / `kdb.search`（冷啟動透傳）/ `kdb.bg_sync_exec` 共用核心（Stage 1 檔案同步 `(c/t)` $\to$ Stage 2 ONNX 向量批次嵌入 `(c/t)`）、`kdb.model_download`、`kdb.docs_check`（批次文檔檢核 `(c/t)`）。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 既有 `ProgressEvent`（`phase`, `completed`, `total`, `message`）、`TaskContext.report_progress`、RPC `FrameKind.PROGRESS` 串流幀與 Tier-1 worker `emit_progress` 已全線打通，本次零新增 RPC 幀型別、零改動 `ProgressEvent` 簽名。
- **邊界排除 (Explicitly Excluded)**：
  - 不實作 Stage 3（全倉 ANSI 色彩主題與表格排版原語）；嚴守零觸碰 1.x 主線與 `.vscode/settings.json`；不執行 `git push` / `dev release` / `plan archive`。
- **架構影響範圍**：`core_v2/yscb/source/{core,dev,ast,knowledge-db}/` 與必要之 `core_v2/_meta/sub_module_design/` 活規格簽名同步。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 單行面包屑折疊（`HUMAN_TTY`）與固定低頻 Latest-Wins 心跳（`AGENT` / `NON_TTY`）**：
  - `HUMAN_TTY` 一律以單行 `\r` 覆寫（跨 Windows `cmd`/PowerShell 與 POSIX 100% 穩定），巢狀任務折疊為 `parent > child` 麵包屑；任務結束或報錯前強制清行不留殘影。
  - `AGENT`/`NON_TTY` 嚴禁 `\r` 與高頻洗版，以固定低頻計時器（預設 10s）輸出純文字行，並採 Latest-Wins 策略忠實印出下游最新進度回報；短於門檻之任務零輸出、零干擾既有 CLI 測試。
- **[P00:DR-02] 零破壞包絡附掛（Envelope Enrichment）**：
  - `ProgressEvent` 本體欄位保持不變（零破壞 `foundation.md` 與既有模組）；`module_slot.py::report_progress` 在編碼後的 `JsonObject` 外層附掛 `"task_id"` 與 `"task_path"`，SDK 端 `client.py::_forward_progress` 擷取純 `ProgressEvent` 四欄解碼，CLI 端 `CliProgressRenderer` 消費包絡鍵呈現來源與麵包屑。
- **[P00:DR-03] 批次節流上報防效能退化**：
  - 大倉迴圈（`ast` 2,700+ 檔、`kdb` 38k 符號向量、`core.space.scan`）一律以批次或時間節流呼叫 `ctx.report_progress`（例如每批次或每 64–128 筆），嚴禁逐檔案／逐符號高頻跨進程發送 IPC 幀，確保大倉效能零退化。

---

## 3. 開放議題與確認紀錄

- 2026-12-22：開發者確認一次落地 Stage 1 + Stage 2（全倉 >10s Task 進度回報），並直接接續 `sub_13` 實作，完成後統一進行 Windows 原生安裝與回歸驗收。
