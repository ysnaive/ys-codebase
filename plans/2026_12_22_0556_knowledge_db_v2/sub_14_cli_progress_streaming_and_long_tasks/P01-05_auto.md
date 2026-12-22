# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_14_cli_progress_streaming_and_long_tasks  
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
| **FR-01** | Runtime 進度包絡自動附掛與 SDK 相容 | `module_slot.py::report_progress` 於編碼後 `JsonObject` 自動附掛 `task_id` 與 `task_path`（由 `LocalStepExecutionSpec.task_path` 透傳巢狀呼叫鏈）；`sdk/client.py::_forward_progress` 過濾非 `ProgressEvent` 鍵確保既有 SDK 回呼 100% 相容。 | P0 | [P00:DR-02] |
| **FR-02** | `CliProgressRenderer` 雙模終端渲染器 | 於 `core/surface/cli/progress.py` 實作 `CliProgressRenderer` 並掛載於 `entrypoint.py`：`HUMAN_TTY` 單行 `\r` 麵包屑覆寫＋延遲防閃爍＋靜默心跳＋結束清行；`AGENT`/`NON_TTY` 固定低頻 Latest-Wins 純文字心跳（無 `\r`）；`interactive_tty` 停用；`--json` `stdout` 純淨不汙染。 | P0 | [P00:DR-01] |
| **FR-03** | `core` >10s 任務接入進度回報 | `_execute_package_transaction_locked`（涵蓋 `install`/`update`/`restore`/`remove`/`purge`/`rollback` 之 quiesce/solve/pip_sync/apply/migrate/resume）與 `core.space.scan` 接入 `ctx.report_progress`。 | P0 | [P00:DR-03] |
| **FR-04** | `dev` >10s 任務接入進度回報 | `dev.test`（sandbox/discover/逐測試單元完成 `(c/t)`/finalize）、`dev.build`、`dev.check`（多模組）、`dev.release` / `dev.release_check` 接入 `ctx.report_progress`。 | P0 | [P00:DR-03] |
| **FR-05** | `ast` >10s 任務接入進度回報 | `ast.sync` / `ast.parse_files` / `ast.bg_sync_exec` 共用核心於 scan $\to$ 批次 parse `(c/t)` $\to$ link $\to$ commit 階段節流上報 `ctx.report_progress`。 | P0 | [P00:DR-03] |
| **FR-06** | `knowledge-db` >10s 任務接入進度回報 | `kdb.index`（及 `search` 冷啟動 / `bg_sync_exec` 共用核心：Stage 1 檔案同步 `(c/t)`、Stage 2 ONNX 向量批次嵌入 `(c/t)`）、`kdb.model_download`、`kdb.docs_check` 批次檢核接入 `ctx.report_progress`。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 任務執行失敗、拋出異常或遭 Ctrl+C 取消 | `CliProgressRenderer` 透過 `with` / `try...finally` 必先停止背景計時器並於 `HUMAN_TTY` 清除當前 `\r` 行，再印出錯誤或結束，絕不殘留半行文字或殭屍執行緒。 |
| **EC-02** | 短耗時命令（`< 1s`）或 `--json` 模式 | `HUMAN_TTY` 受延遲門檻（0.4s）保護零閃爍；`AGENT`/`NON_TTY` 未滿心跳週期（預設 10s）零輸出；`--json` 僅可能寫 `stderr`，`stdout` 恆為嚴格單一 JSON。 |
| **EC-03** | 業務高頻發送進度或 `stderr` 寫入發生 `OSError`/`BrokenPipeError` | `CliProgressRenderer` 鎖內以 Latest-Wins 覆寫槽位並節流繪製（`HUMAN_TTY` 最低間隔 ~100ms），寫入透過安全包裝吞除串流關閉異常，絕不中斷主任務。 |
| **EC-04** | 大倉批次進度（2,700+ 檔 / 38k 符號）避免 IPC 風暴 | `ast`/`kdb`/`core.space.scan` 僅按批次或階段切換呼叫 `report_progress`（單次全量索引總事件數控制在數十筆級別），零可測效能退化。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 架構與活規格合規 | `dev check --all --strict` 6/6 0 fails/0 warns；`verify_repo_meta.py` 2/2 PASS；`test_core_architecture.py` 零跨協作者私有存取違規。 |
| **NFR-02** | 零執行緒／資源洩漏 | 背景計時器為 daemon 執行緒且 `close()` 確保 `stop_event.set()` 與 `join()` 收乾淨；全棧 6 模組 `-W error::ResourceWarning` 0 錯誤 0 警告。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `core/surface/sdk/client.py::_forward_progress` 直接呼叫 `DataclassCodec.decode(ProgressEvent, payload)`，因此在包絡加入 `task_id`/`task_path` 時必須於 `_forward_progress` 過濾至純 `ProgressEvent` 四欄；`core/surface/cli/entrypoint.py` 使用 `guard_standard_streams` 時需將原始 `eff_err` 傳給 `CliProgressRenderer` 確保安全寫入 `stderr`。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Business Task (core/dev/ast/kdb) -> ctx.report_progress(ProgressEvent)
  -> module_slot.py (enrich task_id + task_path) -> dispatcher / RPC FrameKind.PROGRESS
  -> CLI entrypoint.py -> CliProgressRenderer (stderr only)
     ├─ HUMAN_TTY : delay 0.4s -> single-line \r breadcrumb + bar/spinner + elapsed -> clear on close
     └─ AGENT/NON_TTY : 10s timer -> plain-text Latest-Wins heartbeat (zero \r, zero spam)
  -> SDK client.py -> _forward_progress (strip envelope keys -> pure ProgressEvent)
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/surface/cli/progress.py` | New | `CliProgressRenderer`（雙模渲染、單行 `\r` 麵包屑、低頻 Latest-Wins 心跳、靜默計時與清行） |
| `core_v2/yscb/source/core/core/surface/cli/entrypoint.py` | Modify | 掛載 `CliProgressRenderer` 生命週期並取代原型 `_on_progress` |
| `core_v2/yscb/source/core/core/execution/runtime/{module_slot,step_host}.py` | Modify | 附掛 `task_id` 與 `task_path` 進度包絡 |
| `core_v2/yscb/source/core/core/surface/sdk/client.py` | Modify | `_forward_progress` 濾除包絡擴充鍵保持純 `ProgressEvent` 解碼 |
| `core_v2/yscb/source/core/core/surface/bootstrap/{system_pkg_ops,system_module}.py` | Modify | 套件交易引擎與 `core.space.scan` 接入進度回報 |
| `core_v2/yscb/source/core/tests/` | Modify | 新增 `CliProgressRenderer`、包絡歸屬與套件進度測試 |
| `core_v2/yscb/source/dev/dev/{tester,builder,checker,releaser,module_entry}.py` + `tests/` | Modify | `dev.test`/`build`/`check`/`release`/`release_check` 接入進度回報與測試 |
| `core_v2/yscb/source/ast/` + `tests/` | Modify | `ast.sync`/`parse_files`/`bg_sync_exec` 共用核心接入批次進度與測試 |
| `core_v2/yscb/source/knowledge-db/` + `tests/` | Modify | `kdb.index`/`model_download`/`docs_check` 接入批次進度與測試 |
| `core_v2/_meta/sub_module_design/execution/runtime.md` (若需) | Modify | 若調整公開 DTO 欄位則同步 1:1 活規格 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `CliProgressRenderer` 採獨立純 stdlib 模組 `core/surface/cli/progress.py`，不更動 `core/surface/cli/__init__.py` 公開契約集合，避免非必要破壞 `surface/cli.md` 簽名穩定性。
- **[P02:DR-02]** `task_path` 以 `LocalStepExecutionSpec.task_path: tuple[str, ...] = ()` 由 `step_host.py` 依 `request.propagation.call_stack` 自動填入，Tier-0 與 Tier-1 跨進程呼叫一致適用。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# Wire progress payload (JsonObject emitted on FrameKind.PROGRESS)
# {"phase": str, "completed": int, "total": int, "message": str,
#  "task_id": str, "task_path": list[str]}

class CliProgressRenderer:
    def __init__(
        self, stream: TextIO, *, root_task_id: str, caller_mode: CallerMode,
        is_tty: bool, enabled: bool = True,
        tty_delay_sec: float = 0.4, tty_min_interval_sec: float = 0.1,
        tty_heartbeat_sec: float = 1.5, non_tty_interval_sec: float = 10.0,
    ) -> None: ...
    def start(self) -> None: ...
    def on_progress(self, payload: JsonObject) -> None: ...
    def close(self) -> None: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`on_progress` 與背景計時器一律內部捕獲串流寫入 `OSError`/`ValueError` 並靜默保護主任務執行。
- **階段決策紀錄**：`[P03:DR-01]` 固定心跳間隔可由建構參數覆寫，使自動化單元測試在數十毫秒內確定性驗證心跳與清行行為。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-06 覆蓋 Stage 1 契約與全棧 4 模組 >10s 任務
- [x] **邊界防護**：EC-01 ~ EC-04 覆蓋異常清行、短任務零噪音、`--json` 純淨與批次節流
- [x] **依賴純淨**：純 stdlib（`threading`/`time`/`shutil`），零新增第三方依賴
- **靈魂拷問與防護解法**：透過 `LocalStepExecutionSpec.task_path` 與 `_forward_progress` 過濾同時保證 CLI 麵包屑完整與 SDK 零破壞。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格簽名** | `core_v2/_meta/sub_module_design/execution/runtime.md` | Modify (按需) | 若擴充公開 dataclass 欄位則同步 1:1 簽名 |
| **微觀註解** | 新增與異動源碼檔案 Docstrings | Modify | 同步 `CliProgressRenderer` 與各模組進度回報註解 |
| **1.x 主線文檔** | `docs/**`, `CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線紅線 |

- **決策定稿**：**[P04:DR-01]** 四組模組（`core`/`dev`/`ast`/`knowledge-db`）檔案完全正交，平行實作後統一於隔離 ext4 執行全棧 6 模組驗證與 Pre-UX 盲審。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01 (`core`)**：實作 Runtime 進度包絡附掛（Tier-0 + Tier-1）、SDK 過濾、`CliProgressRenderer`、`entrypoint.py` 掛載與 `core` 套件交易／`space.scan` 進度回報及測試
- [x] **TASK-02 (`dev`)**：為 `dev.test`/`build`/`check`/`release`/`release_check` 接入進度回報及測試
- [x] **TASK-03 (`ast`)**：為 `ast.sync`/`parse_files`/`bg_sync_exec` 共用核心接入批次進度回報及測試
- [x] **TASK-04 (`knowledge-db`)**：為 `kdb.index`/`model_download`/`docs_check`（及冷啟動同步透傳）接入批次進度回報及測試
- [x] **TASK-05 (全棧驗證與盲審)**：隔離 ext4 5 模組打包安裝、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、224/224 全量回歸與 Pre-UX 盲審 PASS（0 P0 / 0 P1）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | 同步於 `core_v2/yscb/config/dev/config.project.json` 的 `core.FORBIDDEN_UNMANAGED_THREAD` 登記 `core/surface/cli/progress.py`（對齊既有 `core` 內核背景執行緒白名單），並同步更新 `core_v2/_meta/sub_module_design/execution/runtime.md` 之 `LocalStepExecutionSpec.task_path` | 已通過 `dev check --all --strict` 6/6 與 `verify_repo_meta.py` 2/2 |
