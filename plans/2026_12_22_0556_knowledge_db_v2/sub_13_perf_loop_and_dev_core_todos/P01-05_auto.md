# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_13_perf_loop_and_dev_core_todos  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `code.perf-loop` 工作流與三步階註冊 | 於 `agents-workflow-coding/contributes/agents-workflow.json` 宣告 `code.perf-preflight`、`code.perf-run`、`code.perf-review` 三個 `standalone: false` 步階與 `code.perf-loop` 工作流（含 `CODE_PERF_LOOP_GUIDES` token 及 `PLAN_SELECTION_HINTS`/`HOW_TO_YSCB_MODULES` 選型提示），編譯與 `aw workflow list` 0 警告。 | P0 | [P00:DR-01], [P00:DR-03] |
| **FR-02** | `code.perf-loop` 四範本與三手冊資產 | 新增 `perf_charter.tmpl.md`、`perf_experiment_log.tmpl.md`、`perf_deferred_audit.tmpl.md`、`perf_summary.tmpl.md` 四範本與 `code_perf_preflight.md`、`code_perf_run.md`、`code_perf_review.md` 三參考手冊，完整承載 3 項硬自檢、雙出口分流、4 種可組合停止條件與 KEEP/REVERT 門檻。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-03** | 三支純 SDK 唯讀效能閉環門禁 | 於 `agents_workflow_coding/gates.py` 與 `module_entry.py` 新增 `gate_perf_preflight`、`gate_perf_run`、`gate_perf_review`：`preflight` 檢核 3 項自檢皆勾選＋至少 1 項停止條件＋§4 雙態簽核（未簽核 `WAITING_APPROVAL`）；`run` 檢核雙載體無佔位符＋Step 0＋有效實驗／收斂紀錄＋§3 停機宣告（未填回 `IN_PROGRESS`）；`review` 檢核回歸證據＋量化總覽＋§4 雙態簽核（`WAITING_APPROVAL`/`PASS`/`FAIL`）。 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-04** | `TODO-33` Daemon 活體執行快照契約 | 擴充 `DaemonStatusSnapshot` 新增預設為空之 `in_flight_tasks`、`active_locks`、`quiesce_state` 凍結欄位；實作 `ResourceCoordinator.snapshot_active_locks()`、`LifecycleReloadGate.snapshot_quiesce_state()`、`RuntimeDispatcher.snapshot_execution_state()` 與 `DaemonService` 活躍 RPC 呼叫追蹤表，於 `snapshot_status()` / `CONTROL_STATUS` 回傳完整活體快照。 | P0 | [P00:DR-04] |
| **FR-05** | `TODO-33` `yscb status` 活體現場渲染 | 擴充 `system_render.py::_render_daemon_status`：閒置空陣列／未靜默時不輸出冗餘行；存在 `in_flight_tasks`、`active_locks` 或 `quiesce_state` 靜默／重載中時，輸出精簡可讀之任務 `trace_id`/`task_id`/耗時、鎖持有者與等候人數、靜默狀態。 | P0 | [P00:DR-04] |
| **FR-06** | `TODO-41` `-k` 純 stdlib 布林篩選解析器 | 新增 `dev/testing/filter_expr.py` 實作無 `eval` 之詞法＋遞迴下降解析器，支援 `or`/`and`/`not`/`()` 優先序與大小寫不敏感子字串匹配、獨立關鍵字 token 防誤傷；接線至 `dev/testing/worker.py::_case_matches_filter`（單次編譯重複求值）與 `dev/tester.py`（沙盒佈建前 fail-fast 校驗）。 | P0 | [P00:DR-05] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `code.perf-preflight` 任一前置自檢未勾選卻勾了 `[授權啟動]` | `gate_perf_preflight` 立即回報 `FAIL` 並指出未通過之自檢項，嚴禁放行進 `code.perf-run`。 |
| **EC-02** | `code.perf-run` 進行中尚未觸發停止條件（§3 停機宣告留空） | `gate_perf_run` 回報 `IN_PROGRESS` 而非 `PASS`，防止中途誤通關進 `code.perf-review`。 |
| **EC-03** | `DaemonStatusSnapshot` 並發讀取鎖／任務快照時遭遇任務退場或搶佔 | 遵循 `_map_lock -> bucket.cond` 與 `_cond` 單向鎖序，鎖內僅複製純基本型別 dict，不呼叫任何外部回呼，零死鎖且不漏清 `_active_rpc_calls`（`try/finally`）。 |
| **EC-04** | `-k` 傳入含 `or`/`and`/`not` 子字串之識別字（如 `order`/`android`/`annotate`/`test_not_found`） | 詞法僅將空白或括號界定之獨立詞 `or`/`and`/`not` 辨識為運算子，其餘字元序列保留為字面子字串項。 |
| **EC-05** | `-k` 傳入無效布林語法（未閉合括號、空括號 `()`、結尾 `and`、雙元相鄰欠運算子 `a b`） | `parse_filter_expr` 拋出明確 `ValueError`；`dev/tester.py` 轉換為 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)` 於沙盒建立前即刻失敗回報。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 架構合規與零私有越界 | `core_v2/yscb.py dev check --all --strict` 6/6 0 fails / 0 warns；`test_core_architecture.py` 零跨協作者私有存取違規；`verify_repo_meta.py` 2/2 PASS。 |
| **NFR-02** | 向下相容性與零資源洩漏 | 既有 `DaemonStatusSnapshot` 建構呼叫與單一關鍵字 `-k foo` 100% 向下相容；全模組測試於 `-W error::ResourceWarning` 0 錯誤 0 警告。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `test_core_architecture.py` 強制零跨協作者私有存取；`verify_repo_meta.py` 強制檢查 `execution/{runtime,daemon}.md` 活規格 1:1 簽名一致；`markdown_verifier.py` 會將非反引號包裹之 `[標籤]` 視為未替換佔位符，固定簽核標籤需以反引號包裹。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
code.perf-loop: code.perf-preflight (perf_charter.md) -> code.perf-run (experiment_log.md + deferred_audit.md) -> code.perf-review (perf_summary.md)
TODO-33: ResourceCoordinator + LifecycleReloadGate -> RuntimeDispatcher.snapshot_execution_state() + DaemonService._active_rpc_calls -> DaemonStatusSnapshot -> _render_daemon_status()
TODO-41: dev/tester.py (fail-fast compile) + dev/testing/worker.py (_run_discover) -> dev/testing/filter_expr.py (pure-stdlib lexer + recursive descent)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 註冊 `code.perf-loop`、3 steps、4 templates、3 plan references、`CODE_PERF_LOOP_GUIDES` token 與選型提示 |
| `core_v2/yscb/source/agents-workflow-coding/assets/templates/perf_*.tmpl.md` (4 檔) | New | `perf_charter`、`perf_experiment_log`、`perf_deferred_audit`、`perf_summary` 範本 |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/plan/code_perf_*.md` (3 檔) | New | `code_perf_preflight`、`code_perf_run`、`code_perf_review` 步階作業手冊 |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` + `module_entry.py` + `manifest.json` | Modify | 新增 3 支純 SDK 門禁與 `@task` 註冊，更新描述（不變版號） |
| `core_v2/yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 新增 `code.perf-loop` 3 支 Gate 單元與全流程 E2E 測試 |
| `core_v2/yscb/source/core/core/execution/runtime/{coordinator,gates,dispatcher}.py` | Modify | 補記時間戳與公開唯讀快照方法 `snapshot_active_locks` / `snapshot_quiesce_state` / `snapshot_execution_state` |
| `core_v2/yscb/source/core/core/execution/daemon/service.py` | Modify | 追蹤 `_active_rpc_calls`，擴充 `DaemonStatusSnapshot` 與 `snapshot_status()` |
| `core_v2/yscb/source/core/core/surface/bootstrap/system_render.py` | Modify | `_render_daemon_status` 條件渲染活體任務、資源鎖與靜默狀態 |
| `core_v2/yscb/source/core/tests/_runtime_daemon_suite.py` | Modify | 新增 `TODO-33` 活體任務、鎖持有與等候佇列、QUIESCE 快照測試 |
| `core_v2/yscb/source/dev/dev/testing/filter_expr.py` | New | 純 stdlib 詞法＋遞迴下降布林篩選解析與求值器 |
| `core_v2/yscb/source/dev/dev/testing/worker.py` + `dev/tester.py` | Modify | 接線新篩選器並於沙盒建立前提前語法驗證 |
| `core_v2/yscb/source/dev/tests/test_testing_kit.py` + `test_runner.py` | Modify | 新增 `TODO-41` 語法解析、優先序、詞邊界防誤傷與 fail-fast 錯誤測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `code.perf-loop` 以純 SDK 貢獻註冊於 `agents-workflow-coding`，利用 2.0 引擎既有 `StepSpec.outputs` 多載體支援，零改動 `agents-workflow` 核心。
- **[P02:DR-02]** `TODO-33` 嚴守 `_map_lock -> bucket.cond` 與公開唯讀快照介面，不於鎖內執行任何回呼；閒置時 `_render_daemon_status` 維持零額外行輸出。
- **[P02:DR-03]** `TODO-41` 以純 stdlib 遞迴下降解析器取代單純子字串比對，並於沙盒建立前即刻拋出 `ErrorCode.CODEC_VALIDATION_FAILED`。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# agents-workflow-coding (pure SDK @task gates)
def gate_perf_preflight(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...
def gate_perf_run(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...
def gate_perf_review(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult: ...

# core (public read-only live inspection snapshots)
def ResourceCoordinator.snapshot_active_locks(self) -> tuple[JsonObject, ...]: ...
def LifecycleReloadGate.snapshot_quiesce_state(self) -> JsonObject: ...
def RuntimeDispatcher.snapshot_execution_state(self) -> tuple[tuple[JsonObject, ...], JsonObject]: ...
# DaemonStatusSnapshot additions (default empty, frozen):
#   in_flight_tasks: tuple[JsonObject, ...] = ()
#   active_locks: tuple[JsonObject, ...] = ()
#   quiesce_state: JsonObject = field(default_factory=dict)

# dev (pure-stdlib boolean -k filter)
def compile_filter_expr(expr: Optional[str]) -> Optional[FilterExpr]: ...
def match_filter_expr(node_id: str, expr: Optional[str]) -> bool: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`-k` 語法錯誤拋出 `ValueError`，於 `dev/tester.py` 轉換為 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED)`；`code.perf-loop` 三支 Gate 皆為唯讀純 SDK 回報 `PlanGateResult`。
- **階段決策紀錄**：`[P03:DR-01]` `DaemonStatusSnapshot` 新欄位全附預設值並於 `__post_init__` 深度凍結。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 皆已於介面簽名與實作中完整對齊
- [x] **邊界防護**：EC-01 ~ EC-05 與 Pre-UX 盲審檢出之 3 P1 + 5 P2 均已完成防護與測試鎖定
- [x] **依賴純淨**：100% 符合 NFR-01 / NFR-02（零 `eval`、零跨協作者私有存取、零外部新增依賴）
- **靈魂拷問與防護解法**：透過 Pre-UX 盲審補齊 `gate_perf_review` 非零失敗計數／空表攔截與 `gate_perf_run` 精確裁決欄比對，避免假綠燈。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格簽名** | `core_v2/_meta/sub_module_design/execution/{runtime,daemon}.md` | Modify | 同步 `LifecycleReloadGate`、`ResourceCoordinator`、`RuntimeDispatcher` 與 `DaemonStatusSnapshot` 1:1 簽名 |
| **工作流手冊** | `core_v2/yscb/source/agents-workflow-coding/assets/references/plan/code_perf_*.md` | New | 落地三步階作業手冊與 `CODE_PERF_LOOP_GUIDES` 插槽 |
| **微觀註解** | 受異動源碼檔案 Docstrings | Modify | 同步新增公開方法、Gate 與解析器 Docstrings |
| **1.x 主線文檔** | `docs/**`, `CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線紅線 |

- **決策定稿**：**[P04:DR-01]** 經 ext4 全棧驗證與 Pre-UX 盲審清零後交由開發者執行 Windows 原生 `P06` 實機驗收。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01 (`agents-workflow-coding`)**：落地 `code.perf-loop` 3 步階、4 範本、3 手冊、3 支純 SDK Gate、插槽與測試
- [x] **TASK-02 (`core`, `TODO-33`)**：落地 Daemon 活體任務／鎖／靜默快照與 `yscb status` 渲染及自動化測試
- [x] **TASK-03 (`dev`, `TODO-41`)**：落地 `-k` 純 stdlib 布林篩選解析器、提前校驗與自動化測試
- [x] **TASK-04 (整合驗證與盲審)**：於 ext4 執行全棧 `@build` 打包安裝、`dev check --all --strict`、`verify_repo_meta.py`、受影響模組全量測試與 Pre-UX 盲審（已清零 3 P1 + 5 P2）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | 同步更新 `core_v2/_meta/sub_module_design/execution/{runtime,daemon}.md` 活規格簽名以維持 `verify_repo_meta.py` 1:1 稽核通過 | 已落檔並通過 2/2 稽核 |
| TASK-03 | Minor | Core 2.0 錯誤碼採 `ErrorCode.CODEC_VALIDATION_FAILED`（對齊既有 `--jobs`/`--timeout` 參數檢核，無 `INVALID_ARGUMENT` 枚舉） | 已同步更新規格書 EC-05 |
