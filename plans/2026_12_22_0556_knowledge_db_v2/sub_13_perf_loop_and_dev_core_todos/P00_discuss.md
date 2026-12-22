# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_13_perf_loop_and_dev_core_todos  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `core_v2` 批次落地三項互補能力：(1) 借鑑兄弟倉 `yslib.net` 實戰驗證之「不變性效能優化閉環」，在 `agents-workflow-coding` 新增專屬工作流 `code.perf-loop`；(2) 完成 `TODO-33`（Core 2.0 Daemon 活體執行現場檢視：`in_flight_tasks` / `active_locks` / `quiesce_state`）；(3) 完成 `TODO-41`（`dev test -k` 支援 pytest 風格 `or` / `and` / `not` / `()` 布林篩選語法）。
- **核心目標**：
  1. **`code.perf-loop` 工作流（`agents-workflow-coding`）**：以 3 步專屬閉環（`code.perf-preflight` $\to$ `code.perf-run` $\to$ `code.perf-review`）提供純 SDK 註冊之不變性效能優化工作流，涵蓋專案 3 項硬自檢、雙出口不變性紅線（Exit A 內部等價閉環 / Exit B `deferred_audit.md`）、4 種可組合停止條件、KEEP/REVERT 保留門檻、宿主插槽 `CODE_PERF_LOOP_GUIDES` 與 3 支唯讀純 SDK Gate。
  2. **`TODO-33` Daemon 活體執行現場檢視（`core`）**：擴充 `DaemonStatusSnapshot` 與 `ResourceCoordinator` / `LifecycleReloadGate` / `DaemonService` 唯讀快照方法，讓線上卡住或慢跑時可即時透過 `CONTROL_STATUS` 與 `yscb status` 檢視在途 `trace_id`/`task_id`/耗時/階段、`resource_key` 持有者與 `SERIALIZE`/`PREEMPT` 等候明細、以及 `QUIESCE`/重載狀態。
  3. **`TODO-41` `dev test -k` 布林篩選器（`dev`）**：以純 stdlib 遞迴下降布林解析器（禁止 `eval`）升級 `dev/testing/worker.py` `_case_matches_filter`，並於 `dev/tester.py` 沙盒佈建前提前 fail-fast 校驗語法，支援 `or`/`and`/`not`/`()`、大小寫不敏感子字串匹配、獨立關鍵字 token 防誤傷，並 100% 向下相容單一關鍵字。
- **既有組件復用與查重 (Reuse Discovery)**：
  - `agents-workflow` 2.0 引擎已原生支援 `StepSpec.outputs` 宣告多載體（`experiment_log.md` + `deferred_audit.md`）與 `PlanGateResult(status="WAITING_APPROVAL")`，`code.perf-loop` 無須改動 `agents-workflow` 核心引擎。
  - `core` 既有 `ResourceCoordinator`（`_ActiveHolder` / `_QueuedWaiter`）、`LifecycleReloadGate`（`_GlobalQuiesceState`）與 `DaemonService.on_call` 已掌握所需狀態，僅補記時間戳與公開無副作用唯讀快照方法（遵守 `test_core_architecture.py` 跨協作者零私有存取規則）。
  - `dev` 既有 `dev/testing/worker.py` 與 `dev/tester.py` 共用新純 stdlib 解析輔助模組 `dev/testing/filter_expr.py`。
- **邊界排除 (Explicitly Excluded)**：
  - 零觸碰 1.x 主線（`ys_codebase/source/**`、`docs/**`、根目錄 `yscb.py`/`AGENTS.md`/`.agents/**`/`CHANGELOG.md`）與 `.vscode/settings.json`。
  - `code.perf-loop` 嚴禁硬編碼特定語言或兄弟倉指令；專案專屬壓測與探針指令一律經由 `CODE_PERF_LOOP_GUIDES` 插槽注入。
  - `TODO-33` 不引入敵對級鎖檢測黑魔法或額外控制指令，收斂於既有 `DaemonStatusSnapshot` 與 `yscb status` 向下相容擴充。
  - 嚴禁執行 `git push`、`dev release` 或 `plan archive`。
- **架構影響範圍**：`core_v2/yscb/source/agents-workflow-coding/`、`core_v2/yscb/source/core/`、`core_v2/yscb/source/dev/`，以及母倉 `core_v2/` 本機 `@build` 熱部署與 `aw release` 驗證。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] `code.perf-loop` 鎖定「不變性效能優化閉環」與 3 步專屬拓撲（方案 A）**：
  - 採用 `code.perf-preflight`（`perf_charter.md`）$\to$ `code.perf-run`（`experiment_log.md` + `deferred_audit.md`）$\to$ `code.perf-review`（`perf_summary.md`），避免硬套 `code.p06`/`code.p07` 產生新測試撰寫與單筆 Commit 儀式衝突。
  - 中途發現有效但涉及底層邏輯／語意／Public API／測試瑕疵之項目一律不動代碼，收錄至 `deferred_audit.md`（Exit B）。
- **[P00:DR-02] `code.perf-preflight` 三條硬自檢 + 四種可組合停止條件 + 雙向人工簽核守門**：
  - §1 必過 3 項前置自檢（自動化回歸測試網＋`tests/` 唯讀、可重現效能基準與探針盤點、Git 乾淨工作樹與隔離分支）；§3 至少啟用 1 項停止條件（時間上限／輪次上限／連續收斂／目標達標）；§4 未勾 `[授權啟動]` 前強制停靠 `WAITING_APPROVAL`。
- **[P00:DR-03] `code.perf-loop` 不強制掛載 `kdb.sync-docs` wire，改提供 `CODE_PERF_LOOP_GUIDES` 專案插槽**：
  - 因不變性優化預設不動 `docs/`，免除無謂步階開銷；各宿主專案可透過 `CODE_PERF_LOOP_GUIDES` 注入專屬壓測／Release／Profiling 慣例。
- **[P00:DR-04] `TODO-33` 活體現場檢視遵循既有鎖序與公開協作介面**：
  - `DaemonStatusSnapshot` 新增預設為空之 `in_flight_tasks`、`active_locks`、`quiesce_state` 三欄（向下相容既有關聯測試與 `CONTROL_STATUS` JSON）；跨協作者呼叫一律走公開方法（`ResourceCoordinator.snapshot_active_locks()`、`LifecycleReloadGate.snapshot_quiesce_state()`、`RuntimeDispatcher.snapshot_execution_state()`），鎖內僅複製純快照不觸發任何回呼。
  - `_render_daemon_status` 僅在有活躍任務／鎖／靜默狀態時渲染對應區塊，閒置時輸出維持零噪音。
- **[P00:DR-05] `TODO-41` `-k` 純 stdlib 遞迴下降布林解析與提前校驗**：
  - 支援優先序 `()` > `not` > `and` > `or`，僅將獨立詞邊界之 `or`/`and`/`not`（大小寫不敏感）視為運算子，一般識別字（如 `order`/`android`/`annotate`/`test_a.py::Foo.bar`）視作單純子字串匹配項；括號不匹配、空表達式、缺運算元、相鄰兩詞缺運算子等語法錯誤於 `dev/tester.py` 沙盒佈建前即拋 `YscbError(ErrorCode.INVALID_ARGUMENT)`。

---

## 3. 開放議題與確認紀錄

- 2026-12-22：開發者逐輪確認 `code.perf-loop` 定位、3 步拓撲（方案 A）、`code.perf-preflight` 契約、`code.perf-run`/`code.perf-review` 雙載體與插槽設計，並授權將 `TODO-33`、`TODO-41` 原子拔除併入 `sub_13` 立即立項實作。
